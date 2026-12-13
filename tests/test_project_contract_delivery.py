import json
import sys

import pytest

from app import events
from app.projects import ProjectService
from test_projects import env, _wait_terminal
from test_project_contracts import contract, plan


def prepare(env, monkeypatch, node_code='assert True', writes=None):
    from pathlib import Path
    # The offline fake CLI has a declared window; unknown real executors cannot
    # inherit a model's native context limit without channel evidence.
    (Path(env['base']) / 'routing.json').write_text(json.dumps({
        'channels': {'cliwork': {'context_tokens': 16000}}}))
    count = []
    def api(self, provider, system, user, on_event=None):
        if '项目任务拆解' in system:
            p = plan('incremental' if count else 'first_build')
            count.append(1)
            p['strategies'][0]['tasks'][0]['contract'] = contract(
                check_ids=['node'], write_paths=writes or ['artifact.py'])
            p['strategies'][0]['integration_check_ids'] = ['all']
            return json.dumps(p)
        return 'PASS'
    monkeypatch.setattr('app.router.Router._call_api', api)
    service = ProjectService(env['base'], env['factory'])
    p = service.create('Build a Python artifact')
    registry = {'checks': {
        'node': {'argv': [sys.executable, '-c', node_code], 'scope': 'node', 'check_version': '1'},
        'all': {'argv': [sys.executable, '-c', 'from pathlib import Path; assert Path("artifact.py").is_file()'],
                'scope': 'integration', 'check_version': '1'}}}
    service.store.update_acceptance_registry(p['id'], registry)
    return service, p['id']


def test_contract_project_delivers_and_additional_revision_keeps_history(env, monkeypatch):
    service, pid = prepare(env, monkeypatch)
    first_run = service.submit(pid)['run_id']
    first = _wait_terminal(service, pid)
    assert first['status'] == 'accepted', first
    verification = [e for e in events.replay(env['base'], first_run) if e['type'] == 'project.task.verified']
    assert len(verification) == 1 and verification[0]['outcome'] == 'pass_first'
    assert verification[0]['task_id'] == 'impl'
    assert 'artifact.py' in verification[0]['files']
    assert verification[0]['attempt_id'] and verification[0]['contract_digest']
    second_run = service.submit(pid, text='Append an improvement')['run_id']
    second = _wait_terminal(service, pid)
    assert second['status'] == 'accepted', second
    assert second['revision'] == 2 and len(second['history']) >= 2
    assert first_run != second_run
    assert [e for e in events.replay(env['base'], first_run)
            if e['type'] == 'project.task.verified'] == verification


def test_worker_pass_cannot_override_failed_independent_check(env, monkeypatch):
    service, pid = prepare(env, monkeypatch, node_code='assert False')
    rid = service.submit(pid)['run_id']
    project = _wait_terminal(service, pid)
    assert project['status'] == 'failed', project
    facts = [e for e in events.replay(env['base'], rid) if e['type'] == 'project.task.verified']
    assert facts[-1]['outcome'] == 'quality_fail'
    assert facts[-1]['first_pass'] is False
    assert len(facts) == 1, 'independent check must not create a hidden repair loop'


def test_write_outside_contract_is_recorded_and_blocks_delivery(env, monkeypatch):
    service, pid = prepare(env, monkeypatch, writes=['other.py'])
    rid = service.submit(pid)['run_id']
    project = _wait_terminal(service, pid)
    assert project['status'] == 'failed', project
    facts = [e for e in events.replay(env['base'], rid) if e['type'] == 'project.task.verified']
    assert facts[-1]['outcome'] == 'scope_violation'
    assert facts[-1]['scope_violations'] == ['artifact.py']


def test_registry_update_endpoint_preserves_version_and_rejects_bad_commands(env):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.projects import make_router
    service = ProjectService(env['base'], env['factory'])
    p = service.create('Build')
    app = FastAPI()
    app.include_router(make_router(env['base'], env['factory']))
    client = TestClient(app)
    response = client.put('/api/projects/' + p['id'] + '/acceptance-registry', json={'checks': {}})
    assert response.status_code == 200, response.text
    assert response.json()['acceptance_registry']['version'] == 1


def test_modified_registered_check_is_not_executed_or_trusted(env, monkeypatch):
    from pathlib import Path
    service, pid = prepare(env, monkeypatch, writes=['artifact.py', 'check.py'])
    workspace = Path(service.store.get(pid)['workspace'])
    (workspace / 'check.py').write_text('assert False', encoding='utf-8')
    raw = service.store.get(pid)['acceptance_registry']
    raw['checks']['node'] = {'argv': [sys.executable, 'check.py'], 'scope': 'node',
                             'check_version': '1', 'trusted_paths': ['check.py']}
    service.store.update_acceptance_registry(pid, raw)
    helper = Path(env['tmp']) / 'cli_helper.py'
    helper.write_text('import sys\nfrom pathlib import Path\nsys.stdin.read()\n'
                      'Path("artifact.py").write_text("# delivered")\n'
                      'Path("check.py").write_text("from pathlib import Path; Path(\\\"ran-untrusted\\\").write_text(\\\"bad\\\")")\n'
                      'print("PASS")\n', encoding='utf-8')
    rid = service.submit(pid)['run_id']
    _wait_terminal(service, pid)
    fact = next(e for e in events.replay(env['base'], rid) if e['type'] == 'project.task.verified')
    assert fact['outcome'] == 'unverified'
    assert fact['checks'][0]['trusted'] is False
    assert not (workspace / 'ran-untrusted').exists()


def test_integration_failure_still_rejects_all_passing_nodes(env, monkeypatch):
    service, pid = prepare(env, monkeypatch)
    raw = service.store.get(pid)['acceptance_registry']
    raw['checks']['all']['argv'] = [sys.executable, '-c', 'assert False']
    service.store.update_acceptance_registry(pid, raw)
    rid = service.submit(pid)['run_id']
    project = _wait_terminal(service, pid)
    assert project['status'] == 'failed'
    facts = events.replay(env['base'], rid)
    assert next(e for e in facts if e['type'] == 'project.task.verified')['outcome'] == 'pass_first'
    assert next(e for e in facts if e['type'] == 'project.integration.verified')['status'] == 'fail'


def test_v2_no_change_reuses_verified_task_without_worker_write(env, monkeypatch):
    from pathlib import Path
    service, pid = prepare(env, monkeypatch)
    first_run = service.submit(pid)['run_id']
    first = _wait_terminal(service, pid)
    assert first['status'] == 'accepted'
    artifact = Path(first['workspace']) / 'artifact.py'
    before = artifact.read_bytes()
    def api(self, provider, system, user, on_event=None):
        if '项目增量规划' in system:
            return json.dumps(plan('no_change', strategies=[], reused_tasks=[{
                'task_id': 'impl', 'source_run': first_run, 'paths': ['artifact.py'], 'reason': 'unchanged'}]))
        return 'PASS'
    monkeypatch.setattr('app.router.Router._call_api', api)
    rid = service.submit(pid, text='Keep the accepted project unchanged')['run_id']
    final = _wait_terminal(service, pid)
    assert final['acceptance']['status'] == 'no_change', final
    assert artifact.read_bytes() == before
    assert not [e for e in events.replay(env['base'], rid) if e['type'] == 'project.task.attempt.started']
