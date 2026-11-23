"""Create the B04-maintained C/Make project and reproducible A04 exchange input."""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'labs/e8e10'))
from lab import fixture, commit, run, save, scan


def main():
    root = ROOT / 'data/b04-owned'
    if root.exists():
        raise SystemExit('Preserve existing project; use a new workspace')
    project = root / 'repo'
    fixture(project, 'mixed')
    run(['git', 'config', 'user.name', '241830086'], project)
    run(['git', 'config', 'user.email', '241830086@nju.edu.cn'], project)
    broken = 'FROM python:3.13-slim\nWORKDIR /work\nCOPY . .\nRUN make app\nCMD ["./app"]\n'
    (project / 'Dockerfile.broken').write_text(broken)
    base = commit(project, 'B04 E13 baseline: mixed-style C/Make project')
    (project / 'b04-settings.h').write_text('#define B04_BONUS 0\n')
    (project / 'helper.c').write_text('#include "b04-settings.h"\nint helper(void){return B04_BONUS;}\n')
    target = commit(project, 'B04 E13: helper reads group settings without declared prerequisite')
    pin = 'python:3.13-slim@sha256:70729b46c69b4f1e97c4822c1af3df53a1476cf5ddc6c087c0c10bc3a5678c2f'
    install = "RUN sed -i 's|deb.debian.org|mirrors.aliyun.com|g' /etc/apt/sources.list.d/debian.sources\nRUN apt-get update && apt-get install -y --no-install-recommends build-essential && rm -rf /var/lib/apt/lists/*\n"
    candidate = broken.replace('python:3.13-slim', pin).replace('RUN make app', install + 'RUN make app')
    (root / 'candidate.Dockerfile').write_text(candidate)
    report = scan(project)
    expected = {('main.o', 'config.h'), ('helper.o', 'b04-settings.h')}
    assert {(f['target'], f['dependency']) for f in report['findings'] if f['type'] == 'MISSING'} == expected
    save(root / 'expected-findings.json', report)
    request = {'mode': 'e11-a', 'repo': '/course/data/b04-owned/repo',
               'base': base, 'target': target, 'candidate': '/course/data/b04-owned/candidate.Dockerfile',
               'expected_output': '1', 'build_timeout': 600}
    save(root / 'request-e11-a.json', request)
    save(root / 'request-e12.json', dict(request, mode='e12'))
    save(root / 'provenance.json', {
        'group': 'B04', 'maintainer': '241830086', 'source': 'course fixture, mixed style',
        'student_change': 'helper.c reads new b04-settings.h; helper.o lacks its prerequisite',
        'base': base, 'target': target, 'expected_output': '1',
        'build_command': 'make app', 'clean_command': 'make clean',
        'candidate_sha256': hashlib.sha256(candidate.encode()).hexdigest(),
        'receiver_action': 'Clone b04.bundle and remap repo/candidate paths to receiver workspace'})
    run(['git', 'bundle', 'create', str(root / 'b04.bundle'), 'main'], project)
    print(json.dumps({'base': base, 'target': target}), flush=True)


if __name__ == '__main__':
    main()
