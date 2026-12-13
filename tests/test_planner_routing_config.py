"""Offline contracts for the configured large planner and visible Jev choices."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app import events, orchestrator
from app.router import Provider, Router
from app.accounting import UsageLedger


def test_automatic_planner_can_be_configured_without_pinning_workers(tmp_path, monkeypatch):
    monkeypatch.setenv('AGENT_TREE_PLANNER_PROVIDER', 'large')
    small = Provider('small', '', 'synthetic', 'small', tier='light')
    large = Provider('large', '', 'synthetic', 'large', tier='heavy')
    runner = orchestrator.Runner(str(tmp_path), Router({'small': small, 'large': large}))
    runner._start_with_tpl = Mock(return_value='demo')
    assert runner.start_auto('task') == 'demo'
    template = runner._start_with_tpl.call_args.args[0]
    assert template['steps'][0]['provider'] == 'large'
    assert runner._parse_plan('{"steps":[{"skill":"work","needs":[]}]}',
        {'work': {'id': 'work', 'role': 'worker', 'task': 'implement'}}, [], [])[0][0]['provider'] is None


def test_invalid_configured_planner_fails_before_starting_worker(tmp_path, monkeypatch):
    monkeypatch.setenv('AGENT_TREE_PLANNER_PROVIDER', 'missing')
    runner = orchestrator.Runner(str(tmp_path), Router({}))
    runner._start_with_tpl = Mock(return_value='demo')
    with pytest.raises(ValueError, match='missing'):
        runner.start_auto('task')
    runner._start_with_tpl.assert_not_called()


def test_jev_choice_is_visible_even_when_it_matches_default(tmp_path):
    first = Provider('small', '', 'synthetic', 'small', tier='light')
    second = Provider('large', '', 'synthetic', 'large', tier='heavy')
    router = Router({'small': first, 'large': second})
    router.call = Mock(return_value='code')
    runner = orchestrator.Runner(str(tmp_path), router)
    runner._jev_client = SimpleNamespace(batch=lambda *a: {'route': {
        'choice': 'small', 'probabilities': {'small': 0.95, 'large': 0.05}}})
    runner._call_step('demo', {'id': 'work', 'system': 'implement', 'role': 'worker', 'kind': 'prompt', 'no_pack': True}, 'light', 'task', lambda e: None)
    route = [row for row in events.replay(str(tmp_path), 'demo') if row['type'] == 'step.routed']
    assert len(route) == 1
    assert route[0]['provider'] == 'small' and route[0]['by'] == 'jev'
    assert route[0]['changed'] is False


def test_provider_reported_cost_is_preferred_over_catalog_estimate():
    router = Router({'large': Provider('large', '', 'synthetic', 'large', price_in=100, price_out=100)})
    ledger = UsageLedger(router)
    event = ledger.record({'type': 'model.call', 'provider': 'large', 'usage': {
        'prompt_tokens': 100, 'completion_tokens': 10, 'cost': 0.00012345}})
    assert event['cost_usd'] == pytest.approx(0.00012345)
    assert event['cost_source'] == 'provider'


def test_router_preserves_reported_cost_for_the_run_ledger(monkeypatch):
    import json
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self): return json.dumps({'choices': [{'message': {'content': 'OK'}}], 'usage': {
            'prompt_tokens': 100, 'completion_tokens': 10, 'cost': 0.00012345}}).encode()
    monkeypatch.setattr('urllib.request.urlopen', lambda *a, **k: Response())
    provider = Provider('large', 'https://api.example/v1', 'synthetic', 'large')
    calls = []
    Router({'large': provider}).call(provider, 'system', 'user', calls.append)
    assert calls[0]['usage']['cost'] == pytest.approx(0.00012345)


def test_quality_escalation_cannot_be_routed_back_to_failed_model(tmp_path):
    cheap = Provider('cheap', '', 'synthetic', 'cheap', tier='light')
    medium = Provider('medium', '', 'synthetic', 'medium', tier='mid')
    router = Router({'cheap': cheap, 'medium': medium})
    calls = []
    def call(provider, **kwargs):
        calls.append(provider.name)
        if provider.name == 'cheap':
            raise RuntimeError('空返回')
        return 'valid implementation'
    router.call = call
    runner = orchestrator.Runner(str(tmp_path), router)
    runner._jev_client = SimpleNamespace(batch=lambda *a: {'route': {
        'choice': 'cheap', 'probabilities': {'cheap': 1.0, 'medium': 0.0}}})
    result = runner._call_step('demo', {'id': 'work', 'system': 'implement', 'no_pack': True}, 'light', 'task', lambda e: None)
    assert result[0] == 'valid implementation'
    assert calls == ['cheap', 'medium']


def test_step_router_receives_actual_task_context(tmp_path):
    a = Provider('a', '', 'synthetic', 'a', tier='light')
    b = Provider('b', '', 'synthetic', 'b', tier='light')
    router = Router({'a': a, 'b': b})
    router.call = Mock(return_value='code')
    observed = []
    runner = orchestrator.Runner(str(tmp_path), router)
    runner._jev_client = SimpleNamespace(batch=lambda state, questions: observed.append(state) or {})
    runner._call_step('demo', {'id':'work','system':'generic implement','task':'write Python','no_pack':True},
        'light', 'ACTUAL_REQUIREMENT: strict duration parser with ordered units', lambda e: None)
    assert 'ACTUAL_REQUIREMENT' in observed[0]['context']


def test_charged_empty_responses_are_recorded_before_retry(monkeypatch):
    import json
    class Response:
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def read(self): return json.dumps({'choices':[{'message':{'content':None}}],
            'usage':{'prompt_tokens':20,'completion_tokens':4096,'cost':0.02}}).encode()
    monkeypatch.setattr('urllib.request.urlopen',lambda *a,**k:Response())
    monkeypatch.setattr('time.sleep',lambda *a:None)
    p=Provider('large','https://api.example/v1','synthetic','large')
    observed=[]
    with pytest.raises(RuntimeError,match='空返回'):
        Router({'large':p}).call(p,'system','task',observed.append)
    assert len(observed)==3
    assert sum(row['usage']['completion_tokens'] for row in observed)==12288
    assert sum(row['usage']['cost'] for row in observed)==pytest.approx(0.06)
