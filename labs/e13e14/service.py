"""One HTTP boundary per E14 teaching capability, using the existing implementations."""
import hashlib
import json
import os
import sys
import time
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

sys.path[:0] = ['/course/labs/e8e10', '/course/labs/e11e12', '/course/labs/e11e12/vendor', '/app']
from project import targets
from draft.autobuild import auto_build
from runtime_image import candidate_image_id, run_stage

ROOT = Path('/course').resolve()
ROLE = os.environ['E14_ROLE']
WORKER_LOCK = threading.Lock()


def local(value, area='work'):
    path = Path(value).resolve()
    allowed = ROOT / area
    if not path.is_relative_to(allowed):
        raise ValueError(f'Path must be inside {allowed}')
    return path


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def runtime_call(operation, project, out, request, image, **extra):
    body = {'operation': operation, 'project': str(project), 'out': str(out),
            'request': request, 'runtime_image_id': image, **extra}
    req = Request(os.environ.get('DRAFT_RUNTIME_URL', 'http://draft:8080') + '/v1/runtime',
                  data=json.dumps(body).encode(), headers={'Content-Type': 'application/json'})
    try:
        with urlopen(req, timeout=720) as response:
            result = json.load(response)
    except HTTPError as exc:
        raise ValueError('DRAFT_RUNTIME_BROKER: ' + exc.read().decode(errors='replace')) from exc
    if result.get('status') != 'SUCCEEDED':
        raise ValueError('DRAFT_RUNTIME_BROKER_FAILED: ' + str(result))
    return result['result']


def run_runtime(data):
    if ROLE != 'draft':
        raise ValueError('Runtime broker is available only on DRAFT')
    operation = data['operation']
    project = local(data['project'])
    out = local(data['out'])
    request = data.get('request', {})
    image = data['runtime_image_id']
    kwargs = {}
    if data.get('old') is not None:
        kwargs['old'] = data['old']
    if data.get('report') is not None:
        kwargs['report'] = data['report']
    if data.get('patchfile') is not None:
        kwargs['patchfile'] = local(data['patchfile'])
    value = run_stage(image, operation, project, out, request, **kwargs)
    if operation == 'patch':
        diff, edits = value
        value = {'diff': diff, 'edits': edits}
    return {'status': 'SUCCEEDED', 'result': value,
            'runtime_image_id': image, 'operation': operation}


def run(data):
    project = local(data['project'])
    out = local(data['out'])
    request = data.get('request', {})
    if out.exists():
        raise ValueError('Output already exists')
    if ROLE == 'draft':
        candidate = local(data['candidate'], 'data')
        result = auto_build(project, candidate, out, data.get('expected_output', '1'),
                            timeout=float(data.get('build_timeout', 600)))
        if result['status'] != 'SUCCEEDED':
            raise ValueError('DRAFT_' + result['status'] + ': ' + str(result.get('error')))
        return {'status': 'SUCCEEDED', 'result': result, 'artifact': str(out / 'result.json'),
                'runtime_image_id': candidate_image_id(result)}
    if ROLE == 'buildchecker':
        image = data['runtime_image_id']
        result = runtime_call('full', project, out, request, image)
        if result['status'] != 'SUCCEEDED':
            raise ValueError('BUILDCHECKER_' + result['status'] + ': ' + str(result.get('error')))
        return {'status': 'SUCCEEDED', 'result': result, 'artifact': str(out / 'findings.json')}
    if ROLE == 'echecker':
        image = data['runtime_image_id']
        base = local(data['base'])
        baseline_graph = local(data['baseline_graph'])
        target_findings = local(data['target_findings'])
        old = runtime_call('scan', base, out / 'base-runtime', request, image)
        graph = json.loads(baseline_graph.read_text())
        projected = {t: sorted({e['dependency'] for e in graph if e['target'] == t})
                     for t in targets(request)}
        if old['actual'] != projected:
            raise ValueError('Baseline BuildChecker/GCC graph mismatch')
        old['actual'] = projected
        current = runtime_call('scan', project, out / 'target-runtime', request, image, old=old)
        reference = json.loads(target_findings.read_text())
        normalize = lambda fs: sorted((x['type'], x['target'], x['dependency']) for x in fs
                                      if x['target'] in targets(request))
        if reference['status'] != 'SUCCEEDED' or normalize(current['findings']) != normalize(reference['findings']):
            raise ValueError('Incremental/full findings mismatch')
        out.mkdir(parents=True, exist_ok=True)
        save(out / 'baseline-cache.json', old)
        envelope = {'schema_version': 'e11e12-1', 'kind': 'incremental-check',
                    'status': 'SUCCEEDED', 'commit': data['target_commit'],
                    'job_id': data['job_id'], 'trace_id': data['trace_id'], 'data': current}
        if current['commit'] != data['target_commit']:
            raise ValueError('Target commit mismatch')
        save(out / 'incremental-check.json', envelope)
        return {'status': 'SUCCEEDED', 'report': str(out / 'incremental-check.json'),
                'sha256': sha(out / 'incremental-check.json'), 'findings': current['findings']}
    if ROLE == 'mdfixer':
        image = data['runtime_image_id']
        report = local(data['report'])
        if sha(report) != data['report_sha256']:
            raise ValueError('Report transfer hash mismatch')
        envelope = json.loads(report.read_text())
        if (envelope['schema_version'], envelope['kind'], envelope['status'],
            envelope['commit'], envelope['job_id'], envelope['trace_id']) != (
                'e11e12-1', 'incremental-check', 'SUCCEEDED', data['target_commit'],
                data['job_id'], data['trace_id']):
            raise ValueError('Report identity mismatch')
        generated = runtime_call('patch', project, out, request, image, report=envelope['data'])
        diff, edits = generated['diff'], generated['edits']
        if not diff:
            raise ValueError('No missing dependency to repair')
        candidate = out / 'candidate.patch'
        verdict = runtime_call('validate', project, out / 'validation', request, image,
                               patchfile=str(candidate))
        if not verdict['accepted']:
            raise ValueError('Patch rejected: ' + str(verdict))
        return {'status': 'SUCCEEDED', 'patch': str(candidate),
                'sha256': sha(candidate), 'validation': verdict}
    raise ValueError('Unknown role')


class Handler(BaseHTTPRequestHandler):
    def reply(self, code, data):
        body = (json.dumps(data, ensure_ascii=False) + '\n').encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == '/health':
            self.reply(200, {'status': 'ok', 'role': ROLE})
        else:
            self.reply(404, {'error': 'NOT_FOUND'})

    def do_POST(self):
        if self.path not in {'/v1/run', '/v1/runtime'}:
            self.reply(404, {'error': 'NOT_FOUND'})
            return
        start = time.monotonic()
        data = {}
        try:
            length = int(self.headers.get('Content-Length', '0'))
            limit = 1000000 if self.path == '/v1/runtime' else 100000
            if length < 1 or length > limit:
                raise ValueError('Invalid request size')
            data = json.loads(self.rfile.read(length))
            with WORKER_LOCK:
                result = run_runtime(data) if self.path == '/v1/runtime' else run(data)
            print(json.dumps({'role': ROLE, 'job_id': data.get('job_id'),
                              'trace_id': data.get('trace_id'), 'status': 'SUCCEEDED',
                              'elapsed_ms': round((time.monotonic()-start)*1000)}), flush=True)
            self.reply(200, result)
        except Exception as exc:
            traceback.print_exc()
            code = 'TIMEOUT' if 'TIMED_OUT' in str(exc) else type(exc).__name__.upper()
            print(json.dumps({'role': ROLE, 'job_id': data.get('job_id'),
                              'trace_id': data.get('trace_id'), 'status': 'FAILED',
                              'error_code': code, 'elapsed_ms': round((time.monotonic()-start)*1000)}), flush=True)
            self.reply(422, {'status': 'FAILED', 'role': ROLE, 'error_code': code, 'error': str(exc)})


if __name__ == '__main__':
    if ROLE not in {'draft', 'buildchecker', 'echecker', 'mdfixer'}:
        raise SystemExit('Invalid E14_ROLE')
    ThreadingHTTPServer(('0.0.0.0', 8080), Handler).serve_forever()
