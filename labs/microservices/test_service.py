"""Protocol tests: bounded outage handling and deduplicated execution."""
import importlib.util
from pathlib import Path
import time
from unittest.mock import Mock

import pytest

spec = importlib.util.spec_from_file_location('microservice', Path(__file__).with_name('service.py'))
svc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(svc)


def test_outage_has_terminal_state_and_three_attempts(tmp_path, monkeypatch):
    calls = []
    def unavailable(*args, **kwargs):
        calls.append(args[0])
        raise OSError('worker unavailable')
    monkeypatch.setattr(svc, 'fetch', unavailable)
    metrics = svc.Metrics()
    store = svc.RemoteStore(tmp_path, 'http://worker:8080', metrics)
    request = dict(mode='e12', repo='/course/data/project', base='a'*40, target='b'*40)
    first = store.submit(request, 'same-key')
    repeated = store.submit(request, 'same-key')
    assert first['job_id'] == repeated['job_id']
    store.pool.shutdown(wait=True)
    state = store.jobs[first['job_id']]
    assert state['status'] == 'FAILED'
    assert state['error']['code'] == 'DOWNSTREAM_UNAVAILABLE'
    assert state['attempts'] == 3 and len(calls) == 3
    assert 'devops_jobs_total{status="FAILED"} 1' in metrics.render()
    assert state['duration_ms'] < 5000


def test_worker_deduplicates_and_rejects_changed_input(tmp_path, monkeypatch):
    monkeypatch.setattr(svc, 'JOBS', tmp_path)
    worker = svc.Worker(svc.Metrics())
    worker.pool.shutdown(wait=True)
    worker.pool = Mock()
    request = dict(mode='e12', repo=str(svc.ROOT/'data/project'), candidate=str(svc.ROOT/'data/candidate'))
    body = dict(job_id='job-'+'a'*32, trace_id='trace-'+'b'*32, input=request)
    assert worker.submit(body)['job_id'] == worker.submit(body)['job_id']
    assert worker.pool.submit.call_count == 1
    changed = dict(body, input=dict(request, base='c'*40))
    with pytest.raises(ValueError, match='IDEMPOTENCY_CONFLICT'):
        worker.submit(changed)


def test_worker_rejects_path_outside_course_data(tmp_path, monkeypatch):
    monkeypatch.setattr(svc, 'JOBS', tmp_path)
    worker = svc.Worker(svc.Metrics())
    with pytest.raises(ValueError, match='under /course/data'):
        worker.submit(dict(job_id='job-'+'a'*32, trace_id='trace-'+'b'*32,
                           input=dict(mode='e12', repo='/etc', candidate='/etc/passwd')))
    worker.pool.shutdown(wait=True)
