"""Project configuration shared by the local pipeline and four HTTP services."""
import json
import re
import shlex
import shutil
import subprocess
import time
from pathlib import Path

from lab import scan as classroom_scan, validate as classroom_validate
from lab import run, save, commit


def targets(request):
    return ('sds-test',) if request.get('link_target') == 'sds-test' else ('main.o', 'helper.o')


def check_project(project, request):
    names = {p.name for p in project.glob('*.c')}
    if request.get('link_target') == 'sds-test':
        if names != {'sds.c'} or not (project / 'sds.h').is_file():
            raise ValueError('UNSUPPORTED_PROJECT: expected SDS source and header')
        if request.get('build_command') != 'make sds-test' or request.get('clean_command') != 'make clean':
            raise ValueError('UNSUPPORTED_PROJECT: unsupported SDS build commands')
    elif names != {'main.c', 'helper.c'} or not (project / 'config.h').is_file():
        raise ValueError('UNSUPPORTED_PROJECT: configure link_target=sds-test for SDS')


def full(project, folder, request):
    from buildchecker.fullcheck import full_check
    return full_check(project, folder,
                      clean_command=request.get('clean_command', 'make clean'),
                      build_command=request.get('build_command', 'make app'))


def scan(project, old=None, request=None):
    request = request or {}
    if request.get('link_target') != 'sds-test':
        return classroom_scan(project, old)
    check_project(project, request)
    start = time.perf_counter()
    text = (project / 'Makefile').read_text()
    rule = re.search(r'^sds-test:[ \t]*(.*)$', text, re.M)
    if not rule or any(c in rule[1] for c in '$%|;'):
        raise ValueError('UNSUPPORTED_PROJECT: SDS needs explicit prerequisites')
    declared = {'sds-test': sorted(set(rule[1].split()))}
    commands = run(['make', '-B', '-n', 'sds-test'], project).splitlines()
    compilers = [shlex.split(line) for line in commands
                 if shlex.split(line) and Path(shlex.split(line)[0]).name in ('cc', 'gcc')]
    if len(compilers) != 1:
        raise ValueError('UNSUPPORTED_PROJECT: expected one direct C compiler invocation')
    argv = compilers[0]
    if argv[1:3] != ['-o', 'sds-test'] or 'sds.c' not in argv:
        raise ValueError('UNSUPPORTED_PROJECT: unsupported SDS compiler output')
    flags = [x for x in argv[3:] if x != 'sds.c']
    files = {p.name: p.read_text() for p in sorted(project.iterdir())
             if p.is_file() and p.suffix in ('.c', '.h')}
    key = {'directives': {n: [line for line in value.splitlines() if line.lstrip().startswith('#')]
                          for n, value in files.items()},
           'recipes': [line for line in text.splitlines() if line.startswith('\t')],
           'compiler_command': argv, 'compiler': run([argv[0], '--version'], project).splitlines()[0]}
    reused = bool(old and old.get('key') == key and 'sds-test' in old.get('actual', {}))
    if reused:
        actual = old['actual']
    else:
        output = run([argv[0], *flags, '-MM', '-MT', 'sds-test', 'sds.c'], project)
        actual = {'sds-test': sorted(set(output.replace('\\\n', ' ').split(':', 1)[1].split()))}
    findings = []
    for kind, edges in [('MISSING', set(actual['sds-test']) - set(declared['sds-test'])),
                        ('REDUNDANT', set(declared['sds-test']) - set(actual['sds-test']))]:
        findings.extend({'type': kind, 'target': 'sds-test', 'dependency': d} for d in sorted(edges))
    current = {(f['type'], f['target'], f['dependency']) for f in findings}
    previous = {(f['type'], f['target'], f['dependency']) for f in old['findings']} if old else set()
    return {'schema_version': 'e8e10-1', 'profile': 'SDS_EXPLICIT_MAKE',
            'commit': run(['git', 'rev-parse', 'HEAD'], project).strip(),
            'key': key, 'actual': actual, 'declared': declared, 'findings': findings,
            'added': sorted(current - previous), 'resolved': sorted(previous - current),
            'reused': ['sds-test'] if reused else [], 'refreshed': [] if reused else ['sds-test'],
            'elapsed_s': time.perf_counter() - start}


def validate(project, patchfile, evidence, request=None, fail_test=False):
    request = request or {}
    if request.get('link_target') != 'sds-test':
        return classroom_validate(project, patchfile, evidence, fail_test)
    check_project(project, request)
    evidence.mkdir(parents=True)
    before = (project / 'Makefile').read_bytes()
    sandbox = evidence / 'sandbox'
    shutil.copytree(project, sandbox, ignore=shutil.ignore_patterns('.git', '*.o', 'sds-test'))
    run(['git', 'init', '-b', 'main'], sandbox)
    run(['git', 'config', 'user.name', 'ValidationSandbox'], sandbox)
    run(['git', 'config', 'user.email', 'fixture@localhost'], sandbox)
    commit(sandbox, 'SDS validation input')
    checks, error = {}, None
    try:
        run(['git', 'apply', '--check', str(patchfile.resolve())], sandbox)
        checks['patch_applies'] = True
        run(['git', 'apply', str(patchfile.resolve())], sandbox)
        log = run(shlex.split(request['clean_command']), sandbox) + run(shlex.split(request['build_command']), sandbox)
        (evidence / 'build.log').write_text(log)
        checks['build'] = True
        output = run(['./sds-test'], sandbox).rstrip('\r\n')
        (evidence / 'test.log').write_text(output + '\n')
        checks['test'] = output == ('99' if fail_test else request['expected_output'])
        header = (sandbox / request['header']).resolve()
        if not header.is_relative_to(sandbox.resolve()) or not header.is_file():
            raise ValueError('UNSAFE_PATH: header')
        changed = header.read_text()
        edits = request.get('header_edits', [])
        if not edits:
            raise ValueError('Header-change test needs explicit edits')
        for old, new in edits:
            if old == new or old not in changed:
                raise ValueError('Header edit did not match input')
            changed = changed.replace(old, new)
        binary_time = (sandbox / 'sds-test').stat().st_mtime_ns
        time.sleep(1.05)
        header.write_text(changed)
        (evidence / 'incremental.log').write_text(run(shlex.split(request['build_command']), sandbox))
        output = run(['./sds-test'], sandbox).rstrip('\r\n')
        (evidence / 'header-test.log').write_text(output + '\n')
        checks['header_change'] = (output == request['header_expected'] and
                                   (sandbox / 'sds-test').stat().st_mtime_ns > binary_time)
        recheck = scan(sandbox, request=request)
        save(evidence / 'recheck.json', recheck)
        checks['no_missing'] = not any(f['type'] == 'MISSING' for f in recheck['findings'])
    except (ValueError, OSError, KeyError, subprocess.TimeoutExpired) as exc:
        error = str(exc)
    accepted = len(checks) == 5 and all(checks.values()) and error is None
    if accepted:
        (project / 'Makefile').write_bytes((sandbox / 'Makefile').read_bytes())
    unchanged = (project / 'Makefile').read_bytes() == before
    result = {'accepted': accepted, 'checks': checks, 'error': error,
              'source_unchanged': unchanged, 'rollback': not accepted and unchanged}
    save(evidence / 'validation.json', result)
    return result
