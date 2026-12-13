import json
import pytest
from pathlib import Path

from app import events
from test_project_contract_delivery import prepare
from test_projects import env, _wait_terminal


def configure_window(env):
    (Path(env['base']) / 'routing.json').write_text(json.dumps({'channels': {'cliwork': {
        'context_tokens': 16000, 'executor_version': 'offline-1', 'model_revision': 'offline-1',
        'revision_pinned': True}}}))


def test_delivered_task_has_packet_and_conditioned_evidence(env, monkeypatch):
    service, pid = prepare(env, monkeypatch)
    configure_window(env)
    rid = service.submit(pid)['run_id']
    project = _wait_terminal(service, pid)
    assert project['status'] == 'accepted', project
    journal = events.replay(env['base'], rid)
    packet = next(e for e in journal if e['type'] == 'project.context.packet')
    assert packet['complete'] and packet['context_control'] == 'prompt_only'
    fact = next(e for e in journal if e['type'] == 'project.task.verified')
    assert fact['channel']['executor_version'] == 'offline-1'
    assert fact['context_phase'] == 'initial'
    assert fact['task_fingerprint'] and fact['input_estimate_kind'] == 'utf8_bytes_upper_bound'
    assert fact['check_versions'] == {'node': '1'}
    assert fact['packet_id'] == packet['packet_id']
    evidence = service.evidence(pid)
    assert evidence['buckets'] and evidence['source_complete']
    assert 'api_key' not in json.dumps(evidence)


def test_unknown_executor_window_stops_before_any_worker(env, monkeypatch):
    service, pid = prepare(env, monkeypatch)
    (Path(env['base']) / 'routing.json').write_text('{}')
    calls = []
    monkeypatch.setattr('app.router.Router._call_api', lambda *a, **kw: calls.append(1))
    with pytest.raises(ValueError, match='context_tokens'):
        service.submit(pid)
    project = service.get(pid)
    assert calls == [] and project['runs'] == []
    assert not (Path(project['workspace']) / 'artifact.py').exists()
    with pytest.raises(ValueError, match='context_tokens'):
        service.submit_turn(pid, 'unknown-window', 'change', 1, 'Add a change')
    assert service.get(pid)['revision'] == 1


def test_context_packet_excludes_unrelated_serial_predecessor(env, monkeypatch):
    from app.orchestrator import Runner
    from app.project_execution import ProjectStepCaller
    from test_project_contracts import contract
    from types import SimpleNamespace
    from app import run_control
    configure_window(env)
    runner = env['factory']()
    seen = []
    runner._call_step = lambda run, step, tier, context, observer, errors: (
        seen.append(context) or 'done', SimpleNamespace(name='cliwork'), tier)
    caller = ProjectStepCaller(runner, env['base'], 'r')
    from app.project_check_registry import freeze_registry
    frozen = freeze_registry({'checks': {}}, env['tmp'])
    events.emit(env['base'], 'r', 'project.acceptance_registry.frozen', registry=frozen)
    run_control.write_state(env['base'], 'r', {'outputs': {'t-serial': 'UNRELATED_PRIVATE_WORK'}})
    step = {'id': 't-impl', 'role': 'worker', 'task': 'Implement', 'workspace': env['tmp'],
            'no_pack': True, 'context_refs_seed': {'requirement:current': 'CURRENT_REQUEST'},
            'contract': contract(), 'registry_digest': frozen['digest'], 'system': 'worker'}
    caller('r', step, 'mid', 'UNRELATED_PRIVATE_WORK', lambda e: None, {})
    assert 'CURRENT_REQUEST' in seen[0] and 'UNRELATED_PRIVATE_WORK' not in seen[0]
