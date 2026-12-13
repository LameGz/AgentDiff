"""Offline regressions for the second repository audit."""
import base64
import json
import threading
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient

from app import events, orchestrator, run_control, server, session
from app.router import Provider, Router, image_markdown


class OfflineRouter(Router):
    def __init__(self, respond):
        super().__init__({'fake': Provider('fake', '', 'synthetic', 'fake', price_in=1, price_out=2)})
        self.respond, self.calls = respond, []

    def call(self, provider, system, user, on_event=None):
        self.calls.append((system, user))
        if on_event:
            on_event({'type': 'model.call', 'provider': 'fake',
                      'usage': {'prompt_tokens': 100, 'completion_tokens': 20}})
        return self.respond(system, user)


def engine(base, respond=lambda s, u: 'output'):
    result = orchestrator.Runner(str(base), OfflineRouter(respond))
    result._jev_client, result._skills_reg = False, {}
    return result


def flow(*ids):
    return {'name': 'audit', 'tier': 'mid', 'jev': False, 'steps': [
        {'id': ident, 'kind': 'prompt', 'system': ident, 'no_pack': True,
         'provider': 'fake'} for ident in ids]}


@pytest.mark.parametrize('ident', ['..\\jev', '../jev', 'a/b', 'a\\b', 'a.json', '', 'x' * 161])
def test_session_rejects_invalid_ids(tmp_path, ident):
    with pytest.raises(ValueError):
        session._path(str(tmp_path), ident)


def test_invalid_session_http_returns_400(tmp_path, monkeypatch):
    (tmp_path / 'sessions').mkdir()
    (tmp_path / 'jev.json').write_text('{"api_key":"synthetic"}', encoding='utf-8')
    monkeypatch.setattr(server, 'DATA_BASE', str(tmp_path))
    response = TestClient(server.app).get('/api/session/..%5Cjev')
    assert response.status_code == 400
    assert 'synthetic' not in response.text


def test_cli_send_boundary_checks_system_before_subprocess(monkeypatch):
    called = Mock(return_value=SimpleNamespace(returncode=0, stdout=b'ok', stderr=b''))
    monkeypatch.setattr('subprocess.run', called)
    provider = Provider('cli', '', '', '', kind='cli', cmd='synthetic-cli')
    with pytest.raises(RuntimeError, match='风险闸'):
        Router({'cli': provider}).call(provider, 'git reset --hard', 'write a report')
    called.assert_not_called()


def test_step_gate_includes_system_with_router_substitute(tmp_path):
    current = engine(tmp_path)
    cli = Provider('cli', '', '', '', kind='cli', cmd='not-executed')
    current.router.pick = lambda *a, **k: cli
    step = {'id': 'work', 'system': 'git reset --hard', 'no_pack': True}
    with pytest.raises(RuntimeError, match='风险闸'):
        current._call_step('risk', step, 'mid', 'write a report', lambda e: None)
    assert not current.router.calls


def test_duplicate_resume_is_rejected_before_clearing_cancel(tmp_path):
    entered, release, done = threading.Event(), threading.Event(), threading.Event()
    def respond(*args):
        entered.set()
        assert release.wait(5)
        return 'output'
    current = engine(tmp_path, respond)
    original = current._execute
    def execute(*args):
        try:
            original(*args)
        finally:
            done.set()
    current._execute = execute
    rid = current._start_with_tpl(flow('a'), 'demo', None)
    assert entered.wait(5)
    try:
        run_control.request_cancel(str(tmp_path), rid)
        with pytest.raises(RuntimeError, match='执行|运行|busy'):
            engine(tmp_path)._start_with_tpl(flow('a'), 'demo', rid)
        assert run_control.read_state(str(tmp_path), rid)['cancelled'] is True
        with pytest.raises(RuntimeError):
            engine(tmp_path).revise(rid, 'a', 'update')
    finally:
        release.set()
        assert done.wait(5)
    assert len(current.router.calls) == 1


def test_failed_propagation_invalidates_all_descendants(tmp_path):
    phase = ['initial']
    def respond(system, user):
        if phase[0] == 'initial':
            return system + '-v1'
        if '修订工' in system:
            return 'a-v2'
        if system == 'b' and phase[0] == 'fail':
            raise RuntimeError('401 synthetic')
        return system + '-v2'
    current = engine(tmp_path, respond)
    tpl = flow('a', 'b', 'c')
    current._execute('propagate', tpl, 'demo', {})
    phase[0] = 'fail'
    current._revise_run('propagate', tpl, tpl['steps'][0], 'update', 'demo',
                        run_control.read_state(str(tmp_path), 'propagate'), 'mid', 'fake', True)
    failed = run_control.read_state(str(tmp_path), 'propagate')
    assert failed['status'] == 'failed'
    assert failed['outputs'] == {'a': 'a-v2'}
    assert {e['step'] for e in events.replay(str(tmp_path), 'propagate')
            if e['type'] == 'step.invalidated'} == {'b', 'c'}
    phase[0] = 'resume'
    current._execute('propagate', tpl, 'demo', failed['outputs'])
    assert run_control.read_state(str(tmp_path), 'propagate')['outputs'] == {
        'a': 'a-v2', 'b': 'b-v2', 'c': 'c-v2'}


def test_resume_ignores_invalidated_untested_output(tmp_path):
    current = engine(tmp_path)
    events.emit(str(tmp_path), 'invalidated', 'step.invalidated', step='a')
    current._execute('invalidated', flow('a', 'b'), 'demo', {'a': 'old', 'b': 'old'})
    assert len(current.router.calls) == 2


def test_stable_jev_still_calls_main_to_deliver(tmp_path):
    current = engine(tmp_path, lambda system, user: 'finding' if system == 'explore' else 'final deliverable')
    current._skills_reg = {'explorer': {'id': 'explorer', 'name': 'Explorer',
                                     'system': 'explore', 'task': 'research'}}
    current._jev_client = SimpleNamespace(pick_skill=lambda *a: ('explorer', 0.95))
    tpl = flow('boss')
    tpl['steps'][0].update(kind='agent', role='planner', max_rounds=1)
    current._execute('jev', tpl, 'demo', {})
    assert run_control.read_state(str(tmp_path), 'jev')['outputs']['boss'] == 'final deliverable'
    assert len(current.router.calls) == 2


def test_cancel_during_jev_worker_stops_before_main_model(tmp_path):
    def respond(system, user):
        if system == 'explore':
            run_control.request_cancel(str(tmp_path), 'jev-cancel')
        return 'finding'
    current = engine(tmp_path, respond)
    current._skills_reg = {'explorer': {'id': 'explorer', 'name': 'Explorer',
                                     'system': 'explore', 'task': 'research'}}
    current._jev_client = SimpleNamespace(pick_skill=lambda *a: ('explorer', 0.95))
    tpl = flow('boss')
    tpl['steps'][0].update(kind='agent', role='planner')
    current._execute('jev-cancel', tpl, 'demo', {})
    assert len(current.router.calls) == 1
    assert run_control.read_state(str(tmp_path), 'jev-cancel')['status'] == 'cancelled'


def test_cancel_is_available_before_initial_judge_finishes(tmp_path, monkeypatch):
    entered, release, done = threading.Event(), threading.Event(), threading.Event()
    current = engine(tmp_path)
    def judge(*args):
        entered.set()
        assert release.wait(5)
        return 'light', 'offline judgment', 'fake', 1.0, 1.0
    current._judge = judge
    original = current._execute
    def execute(*args):
        try:
            original(*args)
        finally:
            done.set()
    current._execute = execute
    tpl = flow('a')
    tpl.pop('tier')
    tpl['jev'] = True
    rid = current._start_with_tpl(tpl, 'demo', None)
    assert entered.wait(5)
    monkeypatch.setattr(server, 'DATA_BASE', str(tmp_path))
    try:
        assert not (tmp_path / 'runs' / rid / 'state.json').exists()
        response = TestClient(server.app).post(f'/api/runs/{rid}/kill', json={})
        assert response.status_code == 200
    finally:
        release.set()
        assert done.wait(5)
    assert run_control.read_state(str(tmp_path), rid)['status'] == 'cancelled'
    assert current.router.calls == []


def test_resume_and_revision_preserve_cumulative_bill(tmp_path):
    current = engine(tmp_path)
    tpl = flow('a')
    current._execute('bill', tpl, 'demo', {})
    first = run_control.read_state(str(tmp_path), 'bill')
    current._execute('bill', tpl, 'demo', first['outputs'])
    resumed = run_control.read_state(str(tmp_path), 'bill')
    assert resumed['usage'] == first['usage']
    assert resumed['cost_usd'] == first['cost_usd']
    current._revise_run('bill', tpl, tpl['steps'][0], 'update', 'demo', resumed, 'mid', 'fake', False)
    revised = run_control.read_state(str(tmp_path), 'bill')
    assert revised['usage']['prompt'] == 200
    assert revised['cost_usd'] >= first['cost_usd']
    settlement = events.replay(str(tmp_path), 'bill')[-1]
    assert settlement['type'] == 'run.revised'
    assert settlement['usage'] == revised['usage']
    assert settlement['cost_usd'] == revised['cost_usd']


def test_auto_request_keeps_preferences_and_packs(tmp_path, monkeypatch):
    fake = SimpleNamespace(start_auto=Mock(return_value='auto'))
    provider = Provider('fake', '', 'synthetic', 'fake')
    monkeypatch.setattr(server, 'runner', lambda: fake)
    monkeypatch.setattr(server.router_mod, 'load_providers', lambda *a: {'fake': provider})
    server.start_run({'requirement': 'demo', 'preferences': ['research'], 'packs': ['style']})
    fake.start_auto.assert_called_once_with('demo', preferences=['research'], pinned_packs=['style'])


def test_auto_runner_passes_pinned_packs(tmp_path, monkeypatch):
    current = engine(tmp_path)
    start = Mock(return_value='auto')
    monkeypatch.setattr(current, '_start_with_tpl', start)
    current.start_auto('demo', preferences=['research'], pinned_packs=['style'])
    assert start.call_args.kwargs['pinned_packs'] == ['style']


def test_generated_image_url_serves_only_generated_images(tmp_path, monkeypatch):
    monkeypatch.setenv('AGENT_TREE_DATA', str(tmp_path))
    monkeypatch.setattr(server, 'DATA_BASE', str(tmp_path))
    raw = b'\x89PNG\r\n\x1a\nfixture'
    md = image_markdown({'data': [{'b64_json': base64.b64encode(raw).decode()}]}, 'fake')
    url = md.split('](', 1)[1][:-1]
    response = TestClient(server.app).get(url)
    assert response.status_code == 200
    assert response.content == raw
    assert response.headers['content-type'].startswith('image/png')
    assert TestClient(server.app).get('/data/images/..%5Cproviders.json').status_code in (400, 404)


def test_execution_lease_blocks_another_process_and_releases(tmp_path):
    lease = run_control.acquire_execution(str(tmp_path), 'shared')
    script = (
        "import sys; from app.run_control import acquire_execution, RunBusy; "
        "\ntry:\n lease=acquire_execution(sys.argv[1], 'shared')"
        "\nexcept RunBusy:\n print('busy')"
        "\nelse:\n lease.close(); print('acquired')"
    )
    def child():
        return subprocess.run([sys.executable, '-c', script, str(tmp_path)],
            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, check=True).stdout.strip()
    try:
        assert child() == 'busy'
    finally:
        lease.close()
    assert child() == 'acquired'


def test_failed_launch_releases_execution_lease(tmp_path, monkeypatch):
    current = engine(tmp_path)
    monkeypatch.setattr(orchestrator, 'new_run_id', lambda: 'launch')
    monkeypatch.setattr(run_control, 'start_worker', Mock(side_effect=RuntimeError('synthetic launch failure')))
    with pytest.raises(RuntimeError, match='launch failure'):
        current._start_with_tpl(flow('a'), 'demo', None)
    lease = run_control.acquire_execution(str(tmp_path), 'launch')
    lease.close()


def test_recorded_bill_is_not_repriced_after_configuration_change(tmp_path):
    current = engine(tmp_path)
    tpl = flow('a')
    current._execute('prices', tpl, 'demo', {})
    first = run_control.read_state(str(tmp_path), 'prices')
    current.router.providers['fake'].price_in = 1000
    current._execute('prices', tpl, 'demo', first['outputs'])
    assert run_control.read_state(str(tmp_path), 'prices')['cost_usd'] == first['cost_usd']


def test_compose_only_publishes_loopback():
    import yaml
    root = Path(__file__).resolve().parents[1]
    config = yaml.safe_load((root / 'compose.yaml').read_text(encoding='utf-8'))
    assert config['services']['agentdiff']['ports'] == ['127.0.0.1:18096:8000']
