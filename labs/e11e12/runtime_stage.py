"""Execute one downstream operation inside the exact DRAFT candidate image.

The host-side broker copies this script, the supported teaching modules and a
Git snapshot into an isolated container.  No Docker socket or network is
available inside that container.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess

from lab import patch, save
from project import full, scan, validate


def version(command):
    try:
        process = subprocess.run(command, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"RUNTIME_CONTRACT_FAILED: {command[0]} unavailable: {exc}") from exc
    if process.returncode:
        raise ValueError(f"RUNTIME_CONTRACT_FAILED: {command[0]} exited {process.returncode}")
    return (process.stdout or process.stderr).splitlines()[0]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--operation', required=True,
                        choices=('full', 'scan', 'patch', 'validate'))
    args = parser.parse_args()
    root = Path('/runtime')
    project = root / 'project'
    control = root / 'control'
    result = root / 'result'
    if args.operation == 'validate' and result.exists():
        result.rmdir()  # validate() intentionally requires a fresh evidence directory.
    else:
        result.mkdir(parents=True, exist_ok=True)
    request = json.loads((control / 'request.json').read_text(encoding='utf-8'))
    tools = {
        'python': version(['python3', '--version']),
        'git': version(['git', '--version']),
        'make': version(['make', '--version']),
        'gcc': version(['gcc', '--version']),
        'strace': version(['strace', '--version']),
    }
    subprocess.run(['git', 'config', '--global', '--add', 'safe.directory', str(project)],
                   check=True, capture_output=True, text=True, timeout=20)

    if args.operation == 'full':
        report = full(project, result, request)
        if report.get('status') != 'SUCCEEDED':
            raise ValueError('FULL_CHECK_FAILED: ' + str(report.get('error', report.get('error_code'))))
    elif args.operation == 'scan':
        old_path = control / 'old.json'
        old = json.loads(old_path.read_text(encoding='utf-8')) if old_path.exists() else None
        save(result / 'report.json', scan(project, old, request=request))
    elif args.operation == 'patch':
        report = json.loads((control / 'report.json').read_text(encoding='utf-8'))
        diff, edits = patch(project, report)
        if not diff:
            raise ValueError('NO_MISSING_DEPENDENCY: no patch generated')
        (result / 'candidate.patch').write_text(diff, encoding='utf-8')
        save(result / 'repair-plan.json', edits)
    else:
        verdict = validate(project, control / 'candidate.patch', result, request=request)
        if verdict.get('accepted'):
            (result / 'accepted.Makefile').write_bytes((project / 'Makefile').read_bytes())

    save(result / 'runtime-execution.json', {
        'runtime_image_id': os.environ['DRAFT_RUNTIME_IMAGE'],
        'operation': args.operation,
        'network': 'none',
        'tools': tools,
    })


if __name__ == '__main__':
    main()
