"""Offline regressions for execution truth and versioned evidence."""
import json
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app import events, orchestrator, server, prd_audit, graph_memory, dream_bridge
from app.router import Provider, Router
from test_machine_loop import MiniRouter, FakeProvider


def flow(*ids):
    return {'name': 'audit', 'jev': False, 'steps': [
        {'id': ident, 'kind': 'prompt', 'system': 'synthetic', 'task': ident, 'no_pack': True} for ident in ids]}


def runner(base, router):
    result = orchestrator.Runner(str(base), router)
    result._jev = lambda: None
    return result


def test_cancel_prevents_next_step_and_survives_state_save(tmp_path, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    def respond(*args):
        entered.set()
        assert release.wait(5)
        return 'output'
    router = MiniRouter(respond)
    engine = runner(tmp_path, router)
    thread = threading.Thread(target=engine._execute, args=('cancel', flow('one', 'two'), 'demo', {}))
    thread.start()
    assert entered.wait(5)
    monkeypatch.setattr(server, 'DATA_BASE', str(tmp_path))
    server.kill_run('cancel')
    release.set()
    thread.join(5)
    assert not thread.is_alive()
    state = json.loads((tmp_path / 'runs/cancel/state.json').read_text(encoding='utf-8'))
    assert state['status'] == 'cancelled'
    assert state['cancelled'] is True
    assert len(router.calls) == 1
    assert events.replay(str(tmp_path), 'cancel')[-1]['type'] == 'run.cancelled'


def test_resume_does_not_skip_failed_test_or_its_dependents(tmp_path, monkeypatch):
    router = MiniRouter(lambda *a: 'output')
    engine = runner(tmp_path, router)
    tpl = flow('build', 'review')
    tpl['steps'][0].update(test_cmd='synthetic', test_retries=0)
    monkeypatch.setattr('subprocess.run', lambda *a, **k: SimpleNamespace(returncode=1, stdout='failed', stderr=''))
    engine._execute('resume', tpl, 'demo', {})
    path = tmp_path / 'runs/resume/state.json'
    first = json.loads(path.read_text(encoding='utf-8'))
    assert first['status'] == 'failed'
    engine._execute('resume', tpl, 'demo', first['outputs'])
    assert json.loads(path.read_text(encoding='utf-8'))['status'] == 'failed'
    assert len(router.calls) == 2


def test_revision_runs_tests_and_reports_failed_state(tmp_path, monkeypatch):
    tpl = flow('build')
    tpl['steps'][0].update(test_cmd='synthetic', test_retries=0)
    rd = Path(events.runs_dir(str(tmp_path), 'revision'))
    state = {'status': 'completed', 'steps': tpl['steps'], 'outputs': {'build': 'old'}}
    (rd / 'state.json').write_text(json.dumps(state), encoding='utf-8')
    router = MiniRouter(lambda *a: 'new')
    monkeypatch.setattr('subprocess.run', lambda *a, **k: SimpleNamespace(returncode=1, stdout='failed', stderr=''))
    runner(tmp_path, router)._revise_run('revision', tpl, tpl['steps'][0], 'change', 'demo', state, 'light', None, False)
    history = events.replay(str(tmp_path), 'revision')
    assert any(e['type'] == 'step.tests' and not e['ok'] for e in history)
    assert not any(e['type'] == 'run.revised' for e in history)
    assert json.loads((rd / 'state.json').read_text(encoding='utf-8'))['status'] == 'failed'


def test_revision_cli_passes_deterministic_gate(tmp_path):
    tpl = flow('build')
    rd = Path(events.runs_dir(str(tmp_path), 'risk'))
    state = {'status': 'completed', 'steps': tpl['steps'], 'outputs': {'build': 'old'}}
    (rd / 'state.json').write_text(json.dumps(state), encoding='utf-8')
    router = MiniRouter(lambda *a: 'must not be called')
    router.pick = lambda *a, **k: FakeProvider('cli', 'light', 'cli')
    runner(tmp_path, router)._revise_run('risk', tpl, tpl['steps'][0], 'rm -rf /', 'demo', state, 'light', None, False)
    assert router.calls == []
    assert any(e['type'] == 'step.risk_gate' and e['verdict'] == 'blocked' for e in events.replay(str(tmp_path), 'risk'))


@pytest.mark.parametrize('role', ['planner', 'reviewer'])
def test_explicit_cli_cannot_take_readonly_role(role):
    cli = Provider(name='cli', base_url='', api_key='', model='', kind='cli', cmd='not-executed')
    with pytest.raises(RuntimeError, match='CLI'):
        Router({'cli': cli}).pick('cli', role=role)


@pytest.mark.parametrize('change', ['definition', 'artifact', 'execution'])
def test_old_review_rejected_when_inputs_change(tmp_path, change):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    rd = Path(events.runs_dir(str(tmp_path), 'prd'))
    (rd / 'state.json').write_text(json.dumps({'steps': [{'id': 'build'}]}), encoding='utf-8')
    (rd / 'build.md').write_text('proof', encoding='utf-8')
    events.emit(str(tmp_path), 'prd', 'step.completed', step='build')
    item = {'id': 'R1', 'title': 'old', 'acceptance': 'old', 'steps': ['build']}
    prd_audit.define(str(tmp_path), 'prd', [item])
    def answer(*args):
        if change == 'definition':
            prd_audit.define(str(tmp_path), 'prd', [{**item, 'acceptance': 'new'}])
        elif change == 'artifact':
            (rd / 'build.md').write_text('proof has changed', encoding='utf-8')
        else:
            events.emit(str(tmp_path), 'prd', 'step.started', step='build')
        return json.dumps({'results': [{'item_id': 'R1', 'status': 'passed', 'reason': 'old', 'evidence': [{'step': 'build', 'quote': 'proof'}]}]})
    fake = SimpleNamespace(pick=lambda *a, **k: Provider(name='fake', base_url='', api_key='synthetic', model='fake'), call=answer)
    app = FastAPI()
    app.include_router(prd_audit.make_router(str(tmp_path), lambda: fake))
    response = TestClient(app).post('/api/prd/prd/review', json={})
    assert response.status_code == 409
    assert prd_audit.view(str(tmp_path), 'prd')['passed'] == 0


def test_successful_test_recovers_execution():
    history = [{'type': typ, 'step': 'build', **fields} for typ, fields in [
        ('step.completed', {}), ('step.tests', {'ok': False}), ('step.rework', {}),
        ('step.started', {}), ('step.tests', {'ok': True})]]
    assert prd_audit._execution(history, ['build']) == 'completed'


def test_graph_does_not_observe_unrecorded_file_changes(tmp_path):
    rd = Path(events.runs_dir(str(tmp_path), 'graph'))
    (rd / 'state.json').write_text('{"steps":[]}', encoding='utf-8')
    path = rd / 'requirement.txt'
    path.write_text('recorded', encoding='utf-8')
    events.emit(str(tmp_path), 'graph', 'memory.snapshot', steps=[], requirement='recorded', artifacts=[])
    before = graph_memory.build_graph(str(tmp_path), 'graph')
    path.write_text('unrecorded', encoding='utf-8')
    assert graph_memory.build_graph(str(tmp_path), 'graph') == before


def test_failure_events_generate_rem_material():
    fragments = dream_bridge._fragments([{'type': 'step.tests', 'step': 'build', 'ok': False, 'output': 'assertion failed'},
                                         {'type': 'run.failed', 'error': 'provider error'}], {}, 'run')
    assert {f['text'] for f in fragments} == {'assertion failed', 'provider error'}


def test_dream_boundaries_redact_bearer_and_configured_secret(tmp_path, monkeypatch):
    value = 'AUDIT_SYNTHETIC_VALUE_0123456789'
    monkeypatch.setenv('SYNTHETIC_API_KEY', value)
    text = 'Authorization: Bearer ' + value
    assert value not in dream_bridge._safe_excerpt(text)
    data = tmp_path / 'morning'
    data.mkdir()
    (data / '2026-10-16.md').write_text(text, encoding='utf-8')
    assert value not in dream_bridge._morning(tmp_path, '2026-10-16')[0]


def test_projection_reads_only_new_event_bytes(tmp_path, monkeypatch):
    events.emit(str(tmp_path), 'incremental', 'step.started', step='build')
    graph_memory.build_graph(str(tmp_path), 'incremental')
    original = graph_memory._rows
    offsets = []
    def tracked(rd, offset=0, index=0):
        offsets.append(offset)
        return original(rd, offset, index)
    monkeypatch.setattr(graph_memory, '_rows', tracked)
    graph_memory.search_graph(str(tmp_path), 'incremental', 'build')
    assert offsets == []
    events.emit(str(tmp_path), 'incremental', 'step.completed', step='build')
    assert graph_memory.search_graph(str(tmp_path), 'incremental', 'build')['event_count'] == 2
    assert len(offsets) == 1 and offsets[0] > 0
    graph_memory.search_graph(str(tmp_path), 'incremental', 'build')
    assert len(offsets) == 1


def test_synapse_export_preserves_traversable_edges_and_relation_labels(tmp_path, monkeypatch):
    monkeypatch.delenv('SYNAPSE_HOME', raising=False)
    events.emit(str(tmp_path), 'export', 'memory.snapshot', steps=[{'id': 'build', 'needs': []}],
                artifacts=[{'step': 'build', 'path': 'build.md', 'text': 'output', 'version': '1:6'}], requirement='demo')
    events.emit(str(tmp_path), 'export', 'step.completed', step='build')
    graph = graph_memory.build_graph(str(tmp_path), 'export')
    result = graph_memory.export_synapse(str(tmp_path), 'export')
    project = Path(result['project_dir'])
    topology = json.loads((project / 'TOPOLOGY.json').read_text(encoding='utf-8'))
    assert topology['edges'] == graph['edges']
    mapping = topology['nodes']
    import re
    for edge in graph['edges']:
        text = (project / 'meta' / (mapping[edge['source']] + '.md')).read_text(encoding='utf-8')
        field = 'depends_on' if edge['relation'] == 'needs' else 'auto_linked'
        links = json.loads(re.search(r'^' + field + r': (.+)$', text, re.M)[1])
        assert 'meta/' + mapping[edge['target']] + '.md' in links


def test_dream_new_attempt_id_and_legacy_lookup(tmp_path):
    archive = tmp_path / 'dreams/attempts/2026-10-16'
    archive.mkdir(parents=True)
    ident = '2026-10-16-abcdef012345-01'
    (archive / 'abcdef012345.jsonl').write_text(json.dumps({'dream_id': ident}) + '\n', encoding='utf-8')
    assert dream_bridge._dream_exists(tmp_path, ident)
    (archive / 'legacy.jsonl').write_text(json.dumps({'dream_id': '2026-10-16-01'}) + '\n', encoding='utf-8')
    assert dream_bridge._dream_exists(tmp_path, '2026-10-16-01')


def test_state_atomic_replace_retries_windows_reader_conflict(tmp_path, monkeypatch):
    from app import run_control
    original = run_control.os.replace
    attempts = []
    def replace(source, target):
        attempts.append(1)
        if len(attempts) == 1:
            error = PermissionError('synthetic Windows sharing violation')
            error.winerror = 32
            raise error
        return original(source, target)
    monkeypatch.setattr(run_control.os, 'replace', replace)
    monkeypatch.setattr(run_control.time, 'sleep', lambda _: None)
    run_control.write_state(str(tmp_path), 'state', {'status': 'running'})
    assert run_control.read_state(str(tmp_path), 'state')['status'] == 'running'
    assert len(attempts) == 2


def test_stale_revision_state_cannot_clear_cancellation(tmp_path):
    from app import run_control
    base, ident = str(tmp_path), 'state'
    stale = dict(status='running', cancelled=False)
    run_control.write_state(base, ident, stale)
    run_control.request_cancel(base, ident)
    run_control.write_state(base, ident, stale)
    assert run_control.read_state(base, ident)['cancelled'] is True
    with pytest.raises(run_control.RunCancelled):
        run_control.check_cancelled(base, ident)
    run_control.clear_cancel(base, ident)
    run_control.check_cancelled(base, ident)
