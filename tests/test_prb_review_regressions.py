"""PR-B boundary reproductions; local subprocesses/fake events, no model calls."""
import json
import sys
from types import SimpleNamespace

import pytest
from app.cli_observation import run_cli_observed
from app.orchestrator import Runner
from app.project_execution import ProjectStepCaller
from app.project_costs import price_call
from app.router import Router

TARIFF = {'currency':'CNY','input_per_mtok':'2','output_per_mtok':'8',
          'cached_input_per_mtok':'0.4','cache_included_in_input':True,
          'reasoning_included_in_output':True,'source':'verified-tariff'}


def test_stdout_terminal_error_is_observed_before_total_timeout(tmp_path):
    script=tmp_path/'stdout_terminal.py'
    script.write_text('import json,time\n' +
        'print(json.dumps({"type":"error","terminal":True,"message":"Rate limit exceeded"}),flush=True)\n' +
        'time.sleep(20)\n',encoding='utf-8')
    outcome=run_cli_observed([sys.executable,str(script)],b'prompt',timeout_s=2)
    assert outcome.terminal is not None
    assert outcome.timed_out is False, 'stdout is flushed but read(65536) waits for EOF/full block'


@pytest.mark.parametrize('has_prior',[False,True])
def test_risk_observer_is_fully_restored_after_step(tmp_path,has_prior):
    rows=[];old_rows=[]
    client=SimpleNamespace()
    previous=old_rows.append
    if has_prior: client.on_event=previous
    runner=Runner(str(tmp_path),Router({}));runner._jev_client=client
    caller=ProjectStepCaller(runner,str(tmp_path),'r')
    token=caller._attach_risk_jev_observer(rows.append,{'id':'old-step'})
    runner._jev()
    caller._detach_risk_jev_observer(token)
    if has_prior:
        assert client.on_event is previous, 'existing observer must not be overwritten permanently'
    else:
        assert not hasattr(client,'on_event'), 'old project callback must not remain attached'


@pytest.mark.parametrize('usage',[{'total_tokens':120},{'prompt_tokens':100},{'completion_tokens':40}])
def test_incomplete_billable_counts_do_not_become_complete_amount(usage):
    result=price_call({'usage':usage},TARIFF,None)
    assert result['original_amount'] is None and result['unknown_components'], result


def test_unpriced_cache_writes_are_not_free():
    usage={'prompt_tokens':0,'completion_tokens':0,'cache_write_tokens':1000}
    result=price_call({'usage':usage},{**TARIFF,'cache_included_in_input':False},None)
    assert result['original_amount'] is None and result['unknown_components'], result


def test_stdout_final_line_without_newline_is_observed(tmp_path):
    payload = json.dumps({'usage': {'input_tokens': 8, 'output_tokens': 3}})
    script = tmp_path / 'final_line.py'
    script.write_text(f'import sys\nsys.stdout.write({payload!r})\n', encoding='utf-8')
    result = run_cli_observed([sys.executable, str(script)], b'', timeout_s=5)
    assert result.stdout == payload
    assert result.usage_messages == [json.loads(payload)]


@pytest.mark.parametrize('included,input_tokens,expected', [
    (False, 1000, '0.0049'), (True, 2000, '0.0049'),
])
def test_cache_creation_and_read_are_priced_once(included, input_tokens, expected):
    usage = {'input_tokens': input_tokens, 'output_tokens': 0,
             'cache_read_input_tokens': 500, 'cache_creation_input_tokens': 500}
    tariff = {**TARIFF, 'cache_included_in_input': included,
              'cache_write_included_in_input': included, 'cache_write_per_mtok': '5.4'}
    result = price_call({'usage': usage}, tariff, None)
    assert result['unknown_components'] == []
    assert result['original_amount'] == expected


def test_cache_creation_requires_explicit_inclusion_semantics():
    usage = {'input_tokens': 1000, 'output_tokens': 0, 'cache_write_tokens': 500}
    result = price_call({'usage': usage}, {**TARIFF, 'cache_write_per_mtok': '5'}, None)
    assert result['original_amount'] is None
    assert 'cache_write_semantics_missing' in result['unknown_components']


def test_cache_read_and_write_together_cannot_exceed_inclusive_input():
    usage = {'input_tokens': 1000, 'output_tokens': 0,
             'cache_read_tokens': 600, 'cache_write_tokens': 600}
    result = price_call({'usage': usage}, {**TARIFF,
                        'cache_write_included_in_input': True,
                        'cache_write_per_mtok': '5'}, None)
    assert result['original_amount'] is None
    assert 'cache_exceeds_input' in result['unknown_components']


def test_native_anthropic_cache_creation_is_preserved():
    from app.cli_observation import normalize_native_usage
    result = normalize_native_usage({'usage': {
        'input_tokens': 0, 'output_tokens': 0,
        'cache_creation_input_tokens': 500, 'cache_read_input_tokens': 100}}, 'c1')
    assert result['cache_write_tokens'] == 500
    assert result['cached_input_tokens'] == 100


def test_partial_jev_usage_remains_incomplete():
    from app.jev import JevClient
    rows = []
    client = JevClient()
    client.on_event = rows.append
    client._observe_usage({'usage': {'total_tokens': 120}}, 'offline', 'c1')
    result = price_call(rows[0], TARIFF, None)
    assert result['original_amount'] is None
    assert result['unknown_components']


def test_overlapping_risk_observers_keep_run_and_step_attribution(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from app.jev import JevClient

    barrier = Barrier(2)
    prior = []
    client = JevClient()
    client.on_event = prior.append
    runner = Runner(str(tmp_path), Router({}))
    runner._jev_client = client

    def invoke(step_id):
        rows = []
        caller = ProjectStepCaller(runner, str(tmp_path), step_id)
        token = caller._attach_risk_jev_observer(rows.append, {'id': step_id})
        try:
            risk = runner._jev()
            barrier.wait(timeout=5)
            risk._observe_usage({'usage': {'input_tokens': 1, 'output_tokens': 0}},
                                'offline', step_id)
            barrier.wait(timeout=5)
        finally:
            caller._detach_risk_jev_observer(token)
        return rows

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(invoke, 'run-a-step')
        second = pool.submit(invoke, 'run-b-step')
        a, b = first.result(), second.result()
    assert [(row['call_id'], row['step']) for row in a] == [('run-a-step', 'run-a-step')]
    assert [(row['call_id'], row['step']) for row in b] == [('run-b-step', 'run-b-step')]
    client._observe_failure('outside', 'offline', RuntimeError('test'))
    assert [row['call_id'] for row in prior] == ['outside']


@pytest.mark.parametrize('error_kind', ['failure', 'cancellation'])
def test_project_call_unwinds_routing_and_risk_observers(monkeypatch, tmp_path, error_kind):
    from app.jev import JevClient
    from app.run_control import RunCancelled

    rows, prior = [], []
    client = JevClient()
    previous = prior.append
    client.on_event = previous
    runner = Runner(str(tmp_path), Router({}))
    runner._jev_client = client
    error = RunCancelled('cancelled') if error_kind == 'cancellation' else ValueError('failed')

    def invoke(*args):
        runner._jev()._observe_failure('risk', 'offline', error)
        raise error

    def select(*args, **kwargs):
        client._observe_usage({'usage': {'input_tokens': 1, 'output_tokens': 0}},
                              'offline', 'route')
        return SimpleNamespace(name='worker'), {
            'estimated_cost_usd': 0, 'by': 'test', 'decision': {}}

    runner._call_step = invoke
    monkeypatch.setattr('app.project_execution.select_provider', select)
    caller = ProjectStepCaller(runner, str(tmp_path), 'r', jev=client)
    caller.max_attempts = 1
    with pytest.raises(type(error)):
        caller('r', {'id': 'step-1'}, 'mid', '', rows.append)
    assert [(row['call_id'], row['step']) for row in rows] == [
        ('route', 'step-1'), ('risk', 'step-1')]
    assert client.on_event is previous
    assert '_jev' not in runner.__dict__
    client._observe_failure('outside', 'offline', error)
    assert [row['call_id'] for row in prior] == ['outside']


def test_nested_observation_restores_outer_scope(tmp_path):
    from app.jev import JevClient
    runner = Runner(str(tmp_path), Router({}))
    client = JevClient()
    runner._jev_client = client
    caller = ProjectStepCaller(runner, str(tmp_path), 'r')
    outer, inner = [], []
    token = caller._attach_risk_jev_observer(outer.append, {'id': 'outer'})
    try:
        nested = caller._attach_risk_jev_observer(inner.append, {'id': 'inner'})
        try:
            client._observe_failure('inner', 'offline', RuntimeError('test'))
        finally:
            caller._detach_risk_jev_observer(nested)
        client._observe_failure('outer', 'offline', RuntimeError('test'))
    finally:
        caller._detach_risk_jev_observer(token)
    assert [row['step'] for row in inner] == ['inner']
    assert [row['step'] for row in outer] == ['outer']
    assert not hasattr(client, 'on_event')


def test_oversized_stdout_line_is_skipped_whole_and_result_is_preserved(tmp_path):
    from app.cli_observation import _MAX_OBSERVED_LINE_BYTES
    error = json.dumps({'type': 'error', 'terminal': True, 'message': 'rate limit'})
    usage = {'usage': {'input_tokens': 1, 'output_tokens': 0}}
    # A suffix of an oversized line must not become a new fake JSON error line.
    payload = 'x' * (_MAX_OBSERVED_LINE_BYTES + 8) + error + '\n' + json.dumps(usage)
    script = tmp_path / 'long_line.py'
    script.write_text(f'import sys\nsys.stdout.buffer.write({payload.encode()!r})\n',
                      encoding='utf-8')
    result = run_cli_observed([sys.executable, str(script)], b'', timeout_s=5)
    assert result.stdout == payload
    assert result.terminal is None
    assert result.usage_messages == [usage]
