"""Reproduce B04's visible E13 matrix on the received project in Linux."""
import argparse
import copy
import hashlib
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'labs/e11e12'), str(ROOT / 'labs/e8e10')]
from pipeline import execute, snapshot, save
from project import validate
from lab import patch


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_result(result, folder):
    assert result['status'] == 'SUCCEEDED', result.get('error')
    for item in result['artifacts']:
        prefix = 'artifact://' + result['job_id'] + '/'
        assert item['uri'].startswith(prefix)
        path = (folder / item['uri'][len(prefix):]).resolve()
        assert path.is_relative_to(folder.resolve()) and path.is_file()
        assert digest(path) == item['sha256'] and path.stat().st_size == item['bytes']
    assert not any(f['type'] == 'MISSING' for f in json.loads((folder / 'recheck.json').read_text())['data']['findings'])


def matrix(request, out):
    out.mkdir(parents=True)
    rows = []
    source = Path(request['repo'])
    source_before = subprocess.check_output(['git', 'status', '--porcelain'], cwd=source)
    source_head = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=source).decode().strip()
    source_hash = digest(source / 'Makefile')
    envelope = json.loads(Path(request['fixed_report']).read_text())

    def rejected(code, changed, folder):
        result = execute(changed, out / folder)
        assert result['status'] == 'FAILED' and result['error']['code'] == code, result
        assert not (out / folder / 'candidate.patch').exists()
        return result

    stale = copy.deepcopy(envelope)
    stale['commit'] = request['base']
    stale_path = out / 'stale-report.json'
    save(stale_path, stale)
    result = rejected('STALE_REPORT', dict(request, fixed_report=str(stale_path),
                                         fixed_report_sha256=digest(stale_path)), 'c2-stale')
    rows.append({'case': 'C2', 'passed': True, 'job_id': result['job_id'], 'error': result['error']})

    tampered = out / 'tampered-report.json'
    tampered.write_bytes(Path(request['fixed_report']).read_bytes() + b'\n')
    result = rejected('ARTIFACT_HASH_MISMATCH', dict(request, fixed_report=str(tampered)), 'c3-tamper')
    rows.append({'case': 'C3', 'passed': True, 'original_sha256': request['fixed_report_sha256'],
                 'changed_sha256': digest(tampered), 'job_id': result['job_id']})

    timed = execute(dict(request, build_timeout=0.01), out / 'c4-timeout')
    draft = json.loads((out / 'c4-timeout/draft-build/result.json').read_text())
    assert timed['status'] == 'FAILED' and draft['status'] == 'TIMED_OUT'
    processes = []
    for entry in Path('/proc').iterdir():
        if entry.name.isdigit():
            try:
                command = (entry / 'cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace')
                processes.append(entry.name + ' ' + command)
            except (OSError, ProcessLookupError):
                continue
    clients = '\n'.join(processes)
    assert not any('docker build' in line and 'c4-timeout' in line for line in clients.splitlines())
    (out / 'c4-processes.txt').write_text(clients)
    (out / 'c4-containers.txt').write_text(subprocess.check_output(['docker', 'ps', '--no-trunc'], text=True))
    assert not (out / 'c4-timeout/draft-build/verify-container-id.txt').exists()
    rows.append({'case': 'C4', 'passed': True, 'job_id': timed['job_id'], 'draft_status': draft['status']})

    sample = out / 'c5-project'
    snapshot(source, request['target'], sample, out / 'c5-logs', request)
    before = (sample / 'Makefile').read_bytes()
    (out / 'c5-source-before.Makefile').write_bytes(before)
    candidate = out / 'c5-bad.patch'
    candidate.write_text('invalid patch\n')
    bad = validate(sample, candidate, out / 'c5-bad-patch', request=request)
    assert not bad['accepted'] and bad['rollback'] and bad['source_unchanged']
    diff, edits = patch(sample, envelope['data'])
    candidate = out / 'c5-valid.patch'
    candidate.write_text(diff)
    verdict = validate(sample, candidate, out / 'c5-bad-test', request=request, fail_test=True)
    assert not verdict['accepted'] and not verdict['checks']['test'] and verdict['rollback']
    assert (sample / 'Makefile').read_bytes() == before
    rows.append({'case': 'C5', 'passed': True, 'before_sha256': hashlib.sha256(before).hexdigest(),
                 'after_sha256': digest(sample / 'Makefile'), 'head': request['target']})

    probe = out / 'c6-probe.log'
    probe.write_text('api_key = "' + 'sk-' + 'demo1234567890abcdefghijk' + '"\n')
    hit_hash = digest(probe)
    scan = [sys.executable, str(ROOT / 'labs/e13e14/scan_runtime_logs.py'), str(probe)]
    hit = subprocess.run(scan, capture_output=True, text=True)
    (out / 'c6-hit-scan.txt').write_text(hit.stdout + hit.stderr)
    probe.write_text('probe completed; clean content\n')
    clean = subprocess.run(scan, capture_output=True, text=True)
    (out / 'c6-clean-scan.txt').write_text(clean.stdout + clean.stderr)
    assert (hit.returncode, clean.returncode) == (1, 0)
    rows.append({'case': 'C6', 'passed': True, 'hit_exit': 1, 'clean_exit': 0,
                 'before_sha256': hit_hash, 'after_sha256': digest(probe)})

    failed = rejected('COMMAND_FAILED', dict(request, base='0' * 40), 'c7-failed')
    good_dir = out / 'c7-success'
    good = execute(request, good_dir)
    verify_result(good, good_dir)
    assert failed['job_id'] != good['job_id'] and failed['trace_id'] != good['trace_id']
    rows.append({'case': 'C7', 'passed': True, 'failed_job': failed['job_id'], 'success_job': good['job_id']})

    # A separate real HTTP server and real worker exercise duplicate submissions.
    api_log = (out / 'c8-server.log').open('w')
    process = subprocess.Popen([sys.executable, str(ROOT / 'labs/e11e12/server.py'),
                                '--host', '127.0.0.1', '--port', '18286'], stdout=api_log, stderr=api_log)
    url = 'http://127.0.0.1:18286'

    def http(path, body=None):
        req = urllib.request.Request(url + path, data=json.dumps(body).encode() if body else None,
                                     headers={'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status, json.load(response)

    try:
        for _ in range(30):
            try:
                http('/health')
                break
            except (OSError, urllib.error.URLError):
                time.sleep(0.2)
        body = {'input': request, 'idempotency_key': 'b04-e13-' + out.name}
        first_code, first = http('/v1/jobs', body)
        second_code, second = http('/v1/jobs', body)
        assert first_code == second_code == 202 and first['job_id'] == second['job_id']
        different = dict(body, input=dict(request, target=request['base']))
        try:
            http('/v1/jobs', different)
            raise AssertionError('Conflicting input accepted')
        except urllib.error.HTTPError as error:
            conflict = json.load(error)
            assert error.code == 409 and conflict['error'] == 'IDEMPOTENCY_CONFLICT'
        for _ in range(180):
            _, state = http('/v1/jobs/' + first['job_id'])
            if state['status'] not in ('QUEUED', 'RUNNING'):
                break
            time.sleep(2)
        assert state['status'] == 'SUCCEEDED', state
        _, result = http('/v1/jobs/' + first['job_id'] + '/artifacts')
        verify_result(result, ROOT / 'work/api-jobs' / first['job_id'] / 'evidence')
        save(out / 'c8-responses.json', {'first': first, 'second': second, 'conflict': conflict, 'final': state})
        rows.append({'case': 'C8', 'passed': True, 'job_id': first['job_id'], 'conflict_http': 409})
    finally:
        process.terminate()
        process.wait(timeout=15)
        api_log.close()

    assert subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=source).decode().strip() == source_head
    assert subprocess.check_output(['git', 'status', '--porcelain'], cwd=source) == source_before
    assert digest(source / 'Makefile') == source_hash
    save(out / 'visible-matrix.json', {'passed': True, 'rows': rows,
                                      'source_commit': source_head, 'source_makefile_sha256': source_hash})
    print(json.dumps({'passed': True, 'cases': [r['case'] for r in rows]}), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--request', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    if args.out.exists():
        parser.error('Use a new output directory')
    matrix(json.loads(args.request.read_text()), args.out.resolve())
