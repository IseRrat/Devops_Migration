"""Keep runtime generation distinct from hardcoded credentials in all gates."""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCANNERS = (
    'labs/B-draft/scripts/secret_scan.py',
    'labs/e8e10/environment/scripts/secret_scan.py',
    'labs/e11e12/environment/scripts/secret_scan.py',
)


@pytest.fixture(params=SCANNERS)
def scanner(request):
    spec = importlib.util.spec_from_file_location('scanner_under_test', ROOT/request.param)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def assignment(value):
    return 'GRAFANA_ADMIN_PASS' + 'WORD=' + value


def test_course_runtime_generation_and_history_are_not_credentials(scanner):
    generated = '{secrets.' + 'token_urlsafe(20)}'
    assert not scanner.scan_text(assignment(generated), 'source')
    assert not scanner.scan_text('+ f.write(f\'' + assignment(generated) + '\\n\')', 'git-history')


def test_literal_credential_remains_blocked(scanner):
    literal = 'fixed-' + 'credential-value-123456'
    assert scanner.scan_text(assignment(literal), 'source')


def test_generation_with_literal_suffix_is_not_exempt(scanner):
    value = '{secrets.' + 'token_urlsafe(20)}-' + 'fixed-credential-value'
    assert scanner.scan_text(assignment(value), 'source')


def test_api_key_and_private_key_remain_blocked(scanner):
    assert scanner.scan_text('sk-' + 'A'*24, 'source')
    assert scanner.scan_text('-----BEGIN ' + 'PRIVATE KEY-----', 'source')
