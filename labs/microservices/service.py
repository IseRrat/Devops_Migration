"""Run the existing E12 pipeline behind an observable, idempotent HTTP worker.

The task API and artifact format remain those of labs/e11e12/server.py.
Metrics follow the course sample's Prometheus text exposition, with bounded labels.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'labs/e11e12'))
import server as legacy
from pipeline import execute, save

JOBS = ROOT / 'work/microservices/jobs'
TERMINAL = ('SUCCEEDED', 'FAILED', 'TIMED_OUT', 'CANCELLED')


def log(service, event, job_id='', trace_id='', stage='pipeline', **fields):
    print(json.dumps(dict(timestamp=datetime.now(timezone.utc).isoformat(),
                          service=service, level=fields.pop('level', 'INFO'),
                          event=event, job_id=job_id, trace_id=trace_id,
                          stage=stage, **fields), sort_keys=True), flush=True)


class Metrics:
    def __init__(self):
        self.lock = threading.Lock()
        self.counts = {s: 0 for s in TERMINAL}
        self.seconds = {s: 0.0 for s in TERMINAL}

    def observe(self, status, seconds):
        with self.lock:
            self.counts[status] += 1
            self.seconds[status] += seconds

    def render(self):
        with self.lock:
            lines = ['# TYPE devops_jobs_total counter',
                     '# TYPE devops_job_duration_seconds summary']
            for status in TERMINAL:
                label = '{status="' + status + '"}'
                lines += [f'devops_jobs_total{label} {self.counts[status]}',
                          f'devops_job_duration_seconds_count{label} {self.counts[status]}',
                          f'devops_job_duration_seconds_sum{label} {self.seconds[status]}']
            return '\n'.join(lines) + '\n'


def fetch(url, body=None, timeout=5):
    req = Request(url, data=None if body is None else json.dumps(body).encode(),
                  headers={'Content-Type': 'application/json'})
    with urlopen(req, timeout=timeout) as response:
        return json.load(response)


class RemoteStore(legacy.Store):
    def __init__(self, root, worker_url, metrics):
        self.worker_url = worker_url.rstrip('/')
        self.metrics = metrics
        super().__init__(root)

    def work(self, jid, request):
        trace = 'trace-' + uuid.uuid4().hex
        started = time.monotonic()
        state = self.jobs[jid]
        with self.lock:
            state.update(status='RUNNING', trace_id=trace, attempts=0,
                         started_at=datetime.now(timezone.utc).isoformat())
            save(self.root / jid / 'state.json', state)
        log('api', 'job_started', jid, trace)
        result = None
        payload = dict(job_id=jid, trace_id=trace, input=request)
        for attempt in range(1, 4):
            state['attempts'] = attempt
            log('api', 'worker_call', jid, trace, attempt=attempt)
            try:
                fetch(self.worker_url + '/execute', payload)
                break
            except HTTPError as exc:
                result = dict(status='FAILED', error=dict(code='WORKER_REJECTED', message=str(exc)))
                break
            except (OSError, URLError, TimeoutError) as exc:
                log('api', 'worker_error', jid, trace, level='WARN', attempt=attempt,
                    error_code='DOWNSTREAM_UNAVAILABLE', message=str(exc))
                if attempt == 3:
                    result = dict(status='FAILED', error=dict(code='DOWNSTREAM_UNAVAILABLE', message=str(exc)))
                else:
                    time.sleep(0.5)
        if result is None:
            deadline = started + 900
            connection_errors = 0
            while time.monotonic() < deadline:
                try:
                    result = fetch(self.worker_url + '/jobs/' + jid)
                    connection_errors = 0
                    if result['status'] in TERMINAL:
                        break
                except (OSError, URLError, TimeoutError) as exc:
                    connection_errors += 1
                    log('api', 'worker_poll_error', jid, trace, level='WARN',
                        attempt=connection_errors, error_code='DOWNSTREAM_UNAVAILABLE')
                    if connection_errors == 3:
                        result = dict(status='FAILED', error=dict(code='DOWNSTREAM_UNAVAILABLE', message=str(exc)))
                        break
                time.sleep(1)
            else:
                result = dict(status='TIMED_OUT', error=dict(code='DOWNSTREAM_TIMEOUT', message='900 second task deadline'))
        seconds = time.monotonic() - started
        with self.lock:
            state.update({k: result[k] for k in ('status', 'error') if k in result})
            state.update(duration_ms=round(seconds * 1000), finished_at=datetime.now(timezone.utc).isoformat())
            save(self.root / jid / 'state.json', state)
        self.metrics.observe(state['status'], seconds)
        log('api', 'job_finished', jid, trace, status=state['status'],
            duration_ms=state['duration_ms'], attempts=state['attempts'],
            error_code=state.get('error', {}).get('code'),
            level='INFO' if state['status'] == 'SUCCEEDED' else 'ERROR')


class Worker:
    def __init__(self, metrics):
        self.metrics = metrics
        self.lock = threading.Lock()
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.states = {}
        for path in JOBS.glob('job-*/worker-state.json'):
            state = json.loads(path.read_text())
            if state['status'] not in TERMINAL:
                state.update(status='FAILED', error=dict(code='WORKER_RESTARTED', message='Submit a new job'))
                save(path, state)
            self.states[state['job_id']] = state

    def submit(self, body):
        jid, trace, request = body['job_id'], body['trace_id'], body['input']
        if not re.fullmatch(r'job-[0-9a-f]{32}', jid) or not re.fullmatch(r'trace-[0-9a-f]{32}', trace):
            raise ValueError('Invalid job or trace ID')
        if request.get('mode') != 'e12':
            raise ValueError('This deployment accepts the E12 pipeline')
        for field in ('repo', 'candidate'):
            if not Path(request[field]).resolve().is_relative_to((ROOT / 'data').resolve()):
                raise ValueError('Project inputs must be under /course/data')
        digest = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
        with self.lock:
            if jid in self.states:
                old = self.states[jid]
                if old['request_hash'] != digest or old['trace_id'] != trace:
                    raise ValueError('IDEMPOTENCY_CONFLICT')
                return dict(old)
            state = dict(job_id=jid, trace_id=trace, request_hash=digest, status='QUEUED')
            self.states[jid] = state
            save(JOBS / jid / 'worker-state.json', state)
            self.pool.submit(self.work, jid, request)
            return dict(state)

    def work(self, jid, request):
        state = self.states[jid]
        trace = state['trace_id']
        started = time.monotonic()
        state['status'] = 'RUNNING'
        save(JOBS / jid / 'worker-state.json', state)
        log('worker', 'job_started', jid, trace,
            environment=os.environ.get('COURSE_IMAGE', 'unrecorded'),
            toolchain_sha256=hashlib.sha256(Path('/opt/toolchain.lock').read_bytes()).hexdigest())
        def completed(stage, commit):
            log('worker', 'stage_finished', jid, trace, stage=stage, commit=commit,
                environment=os.environ.get('COURSE_IMAGE', 'unrecorded'),
                duration_ms=round((time.monotonic() - started) * 1000))
        try:
            result = execute(request, JOBS / jid / 'evidence', jid, trace_id=trace, observer=completed)
        except Exception as exc:
            result = dict(status='FAILED', error=dict(code='WORKER_FAILED', message=str(exc)))
        seconds = time.monotonic() - started
        with self.lock:
            state.update({k: result[k] for k in ('status', 'error') if k in result})
            state['duration_ms'] = round(seconds * 1000)
            save(JOBS / jid / 'worker-state.json', state)
        self.metrics.observe(state['status'], seconds)
        log('worker', 'job_finished', jid, trace, status=state['status'],
            duration_ms=state['duration_ms'], error_code=state.get('error', {}).get('code'))


def serve_worker(metrics):
    worker = Worker(metrics)
    class Handler(BaseHTTPRequestHandler):
        def reply(self, code, body, content_type='application/json'):
            data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
            self.send_response(code)
            self.send_header('Content-Type', content_type)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == '/health':
                return self.reply(200, dict(status='ok', service='worker'))
            if self.path == '/metrics':
                return self.reply(200, metrics.render(), 'text/plain; version=0.0.4; charset=utf-8')
            jid = self.path.removeprefix('/jobs/')
            with worker.lock:
                state = dict(worker.states[jid]) if jid in worker.states else None
            self.reply(200, state) if state else self.reply(404, dict(error='NOT_FOUND'))

        def do_POST(self):
            if self.path != '/execute':
                return self.reply(404, dict(error='NOT_FOUND'))
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= 65536:
                    raise ValueError('Request size must be 1..65536')
                state = worker.submit(json.loads(self.rfile.read(size)))
                self.reply(202, state)
            except (ValueError, KeyError, TypeError) as exc:
                self.reply(409 if str(exc) == 'IDEMPOTENCY_CONFLICT' else 400, dict(error=str(exc)))
    ThreadingHTTPServer(('0.0.0.0', 8080), Handler).serve_forever()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('role', choices=('api', 'worker'))
    args = parser.parse_args()
    metrics = Metrics()
    if args.role == 'api':
        store = RemoteStore(JOBS, os.environ['WORKER_URL'], metrics)
        legacy.serve('0.0.0.0', 8080, store=store, metrics=metrics.render)
    else:
        serve_worker(metrics)
