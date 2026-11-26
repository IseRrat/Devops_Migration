"""Broker downstream operations into the immutable image produced by DRAFT."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import uuid

ROOT = Path(__file__).resolve().parents[2]
IMAGE_ID = re.compile(r'^sha256:[0-9a-f]{64}$')


class RuntimeFailure(ValueError):
    pass


def _run(argv, timeout=120, check=True):
    process = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    if check and process.returncode:
        detail = (process.stderr or process.stdout).strip()
        raise RuntimeFailure(f"RUNTIME_CONTAINER_FAILED: {argv[1] if len(argv) > 1 else argv[0]}: {detail}")
    return process


def _copy_tooling(destination):
    destination.mkdir(parents=True)
    shutil.copy2(ROOT / 'labs/e8e10/lab.py', destination / 'lab.py')
    shutil.copy2(ROOT / 'labs/e11e12/project.py', destination / 'project.py')
    shutil.copy2(ROOT / 'labs/e11e12/runtime_stage.py', destination / 'runtime_stage.py')
    source = ROOT / 'labs/e11e12/environment/services/buildchecker/buildchecker'
    shutil.copytree(source, destination / 'buildchecker',
                    ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))


def run_stage(image, operation, project, output, request, *, old=None, report=None,
              patchfile=None, timeout=360):
    """Run a supported operation in *image* and copy auditable evidence back."""
    if not IMAGE_ID.fullmatch(str(image)):
        raise RuntimeFailure('INVALID_RUNTIME_IMAGE: expected immutable sha256 image ID')
    project, output = Path(project).resolve(), Path(output).resolve()
    if not project.is_dir():
        raise RuntimeFailure('RUNTIME_PROJECT_MISSING')
    if output.exists() and any(output.iterdir()):
        raise RuntimeFailure('RUNTIME_OUTPUT_EXISTS: use a fresh evidence directory')
    if operation not in {'full', 'scan', 'patch', 'validate'}:
        raise RuntimeFailure('INVALID_RUNTIME_OPERATION')

    name = 'draft-runtime-' + uuid.uuid4().hex
    created = False
    with tempfile.TemporaryDirectory(prefix='draft-runtime-') as temporary:
        staging = Path(temporary)
        shutil.copytree(project, staging / 'project',
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc', 'work'))
        control = staging / 'control'
        control.mkdir()
        (control / 'request.json').write_text(
            json.dumps(request, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        if old is not None:
            (control / 'old.json').write_text(
                json.dumps(old, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        if report is not None:
            (control / 'report.json').write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        if patchfile is not None:
            shutil.copy2(patchfile, control / 'candidate.patch')
        _copy_tooling(staging / 'tooling')
        (staging / 'result').mkdir()
        try:
            _run(['docker', 'image', 'inspect', image], timeout=30)
            create = _run([
                'docker', 'create', '--name', name, '--network', 'none',
                '--cpus', '1', '--memory', '768m', '--pids-limit', '128',
                '--cap-add', 'SYS_PTRACE', '--user', '0:0', '-e', 'HOME=/tmp',
                '-e', 'PYTHONPATH=/runtime/tooling', '-e', f'DRAFT_RUNTIME_IMAGE={image}',
                image, 'python3', '/runtime/tooling/runtime_stage.py',
                '--operation', operation,
            ], timeout=30)
            container = create.stdout.strip()
            created = True
            _run(['docker', 'cp', str(staging) + os.sep + '.', container + ':/runtime'], timeout=120)
            execution = _run(['docker', 'start', '-a', container], timeout=timeout, check=False)
            output.mkdir(parents=True, exist_ok=True)
            (output / 'container-stdout.log').write_text(execution.stdout, encoding='utf-8')
            (output / 'container-stderr.log').write_text(execution.stderr, encoding='utf-8')
            _run(['docker', 'cp', container + ':/runtime/result/.', str(output)], timeout=120,
                 check=False)
            if execution.returncode:
                raise RuntimeFailure(
                    f'RUNTIME_STAGE_FAILED: {operation} exited {execution.returncode}; '
                    f'see {output / "container-stderr.log"}')
        finally:
            if created:
                _run(['docker', 'rm', '-f', name], timeout=30, check=False)

    metadata = output / 'runtime-execution.json'
    if not metadata.is_file():
        raise RuntimeFailure('RUNTIME_EVIDENCE_MISSING')
    observed = json.loads(metadata.read_text(encoding='utf-8'))
    if observed.get('runtime_image_id') != image or observed.get('operation') != operation:
        raise RuntimeFailure('RUNTIME_EVIDENCE_MISMATCH')
    if operation == 'full':
        return json.loads((output / 'findings.json').read_text(encoding='utf-8'))
    if operation == 'scan':
        return json.loads((output / 'report.json').read_text(encoding='utf-8'))
    if operation == 'patch':
        return ((output / 'candidate.patch').read_text(encoding='utf-8'),
                json.loads((output / 'repair-plan.json').read_text(encoding='utf-8')))
    verdict = json.loads((output / 'validation.json').read_text(encoding='utf-8'))
    if verdict.get('accepted'):
        accepted = output / 'accepted.Makefile'
        if not accepted.is_file():
            raise RuntimeFailure('ACCEPTED_MAKEFILE_MISSING')
        (project / 'Makefile').write_bytes(accepted.read_bytes())
    return verdict


def candidate_image_id(draft):
    attempts = draft.get('attempts', [])
    image = attempts[-1].get('image_id') if attempts else None
    if not image or not IMAGE_ID.fullmatch(image):
        raise RuntimeFailure('DRAFT_IMAGE_MISSING: successful candidate has no immutable image ID')
    return image
