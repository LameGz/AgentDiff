"""T8/T9 接线回归: shadow 零额外调用、active 改派、预算预留/结算/恢复、
策略快照与只读证据端点。零网络(替身执行器/假 API)。"""
from __future__ import annotations

import json
import sys
import os
import time
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_projects import env, _mk_service, _wait_terminal  # noqa: E402
from app import events  # noqa: E402
from app.project_execution import ProjectStepCaller  # noqa: E402
from app.router import Provider, Router  # noqa: E402


def _providers(price_map):
    return {name: Provider(name, '', '', f'm-{name}', kind='cli', cmd='local',
                           price_in=price, price_out=price, tier='mid')
            for name, price in price_map.items()}


def _caller(tmp_path, original, routing_cfg):
    import pathlib
    pathlib.Path(tmp_path, 'routing.json').write_text(json.dumps(routing_cfg))
    providers = _providers({'a': 1, 'b': 2, 'c': 3})
    rows = []
    runner = SimpleNamespace(router=Router(providers), _call_step=original)
    caller = ProjectStepCaller(runner, str(tmp_path), 'r',
                               lambda t, **k: rows.append({'type': t, **k}),
                               jev=None)
    return caller, rows


# ── T8: shadow 只记录, 零额外模型调用 ─────────────────────────────


def test_shadow_records_deterministic_choice_without_extra_calls(tmp_path):
    invoked = []

    def original(*a):
        invoked.append(a[1].get('provider'))
        return 'done', SimpleNamespace(name=a[1].get('provider')), 'mid'

    cfg = {'policy': {'delivery': {'mode': 'shadow'}}}
    caller, rows = _caller(tmp_path, original, cfg)
    result = caller('r', {'id': 't-a', 'role': 'worker', 'task': 'x'},
                    'mid', '', lambda e: None, {})
    assert result[0] == 'done'
    assert invoked == ['a'], 'shadow 不得改变派发(legacy 仍选 a)'
    evaluated = [e for e in rows if e['type'] == 'project.routing.evaluated']
    assert evaluated and evaluated[0]['mode'] == 'shadow'
    assert evaluated[0]['legacy_selected'] == 'a'
    assert evaluated[0]['calibrated'] is False, '无实测资格时不伪装校准'
    stream = events.replay(str(tmp_path), 'r')
    # 零额外调用: 若 shadow 偷偷问 Jev/模型, 流里会出现 jev 的调用事实
    assert not [e for e in stream if e['type'] == 'model.call'
                and e.get('provider') == 'jev']


def test_legacy_mode_emits_no_evaluated_events(tmp_path):
    def original(*a):
        return 'done', SimpleNamespace(name='a'), 'mid'

    caller, _ = _caller(tmp_path, original, {})
    caller('r', {'id': 't-a', 'role': 'worker', 'task': 'x'}, 'mid', '',
           lambda e: None, {})
    stream = events.replay(str(tmp_path), 'r')
    assert not [e for e in stream if e['type'] == 'project.routing.evaluated']


# ── T8: active 在 calibrated 时改派 ───────────────────────────────


def _seed_measured_evidence(base, provider, model, count=6, families=3):
    """按当前证据模型播种历史 run 的 verified 事件(pinned 渠道, 全首过)。"""
    now = time.time()
    for i in range(count):
        events.emit(base, f'evidence-run-{i}', 'project.task.verified',
                    step=f't-{i}', task_id=str(i), attempt_id=f'att-{i}',
                    task_fingerprint=f'case-{provider}-{i}',
                    project_family=f'family-{i % families}',
                    outcome='pass_first', evidence_grade='independent',
                    coverage_complete=True, attempt_index=1,
                    channel={'provider': provider, 'model': model,
                             'model_revision': 'r1', 'executor_kind': 'cli',
                             'executor_version': 'e1',
                             'prompt_version': 'task-packet/1',
                             'version_status': 'pinned',
                             'version_source': 'caller_explicit_pin'},
                    task_family='bounded_edit', risk='normal', coupling='low',
                    estimated_input_tokens=4000, input_estimate_kind='declared',
                    write_path_count=0, interfaces_complete=False,
                    check_versions={'chk': '1'}, check_fingerprints={},
                    experimental=False, context_control='prompt_only',
                    context_phase='initial',
                    checks=[{'check_id': 'chk', 'check_version': '1',
                             'trusted': True, 'ok': True}],
                    call_ids=[f'call-{i}'])


def test_active_overrides_to_measured_cheapest(tmp_path):
    """b 有实测 eligible 证据且更便宜 → active 改派 b; legacy 仍会选 a。"""
    _seed_measured_evidence(str(tmp_path), 'b', 'm-b')
    # 本 run 冻结的注册检查版本与历史证据一致
    events.emit(str(tmp_path), 'r', 'project.acceptance_registry.frozen',
                registry={'version': 1, 'digest': 'd1',
                          'checks': {'chk': {'argv': [sys.executable, '-c',
                                                      'assert True'], 'cwd': '.', 'timeout': 30,
                                             'scope': 'node',
                                             'check_version': '1'}},
                          'context_refs': {}})
    invoked = []

    def original(*a):
        invoked.append(a[1].get('provider'))
        return 'done', SimpleNamespace(name=a[1].get('provider')), 'mid'

    cfg = {'channels': {'b': {'model_revision': 'r1', 'executor_version': 'e1',
                              'revision_pinned': True, 'context_tokens': 32000}},
           'policy': {'delivery': {'mode': 'active', 'min_distinct_cases': 5,
                                   'min_project_families': 3,
                                   'first_pass_lower_bound': 0.5}}}
    caller, rows = _caller(tmp_path, original, cfg)
    contract = {'task_family': 'bounded_edit', 'risk': 'normal',
                'coupling': 'low', 'max_input_tokens': 4000,
                'read_paths': [], 'write_paths': [], 'interfaces': [],
                'check_ids': ['chk']}
    caller('r', {'id': 't-a', 'role': 'worker', 'task': 'x',
                 'workspace': str(tmp_path), 'registry_digest': 'd1',
                 'contract': contract}, 'mid', '', lambda e: None, {})
    assert invoked == ['b'], 'active 应改派到实测 eligible 且更便宜的 b'
    evaluated = [e for e in rows if e['type'] == 'project.routing.evaluated']
    assert evaluated and evaluated[0]['override'] is True
    assert evaluated[0]['legacy_selected'] == 'a'
    assert evaluated[0]['deterministic_selected'] == 'b'


def test_shadow_with_measured_evidence_still_keeps_legacy(tmp_path):
    """同一份证据在 shadow 下: 记录 deterministic=b, 实际仍派 legacy a。"""
    _seed_measured_evidence(str(tmp_path), 'b', 'm-b')
    events.emit(str(tmp_path), 'r', 'project.acceptance_registry.frozen',
                registry={'version': 1, 'digest': 'd1',
                          'checks': {'chk': {'argv': [sys.executable, '-c',
                                                      'assert True'], 'cwd': '.', 'timeout': 30,
                                             'scope': 'node',
                                             'check_version': '1'}},
                          'context_refs': {}})
    invoked = []

    def original(*a):
        invoked.append(a[1].get('provider'))
        return 'done', SimpleNamespace(name=a[1].get('provider')), 'mid'

    cfg = {'channels': {'b': {'model_revision': 'r1', 'executor_version': 'e1',
                              'revision_pinned': True, 'context_tokens': 32000}},
           'policy': {'delivery': {'mode': 'shadow', 'min_distinct_cases': 5,
                                   'min_project_families': 3,
                                   'first_pass_lower_bound': 0.5}}}
    caller, rows = _caller(tmp_path, original, cfg)
    contract = {'task_family': 'bounded_edit', 'risk': 'normal',
                'coupling': 'low', 'max_input_tokens': 4000,
                'read_paths': [], 'write_paths': [], 'interfaces': [],
                'check_ids': ['chk']}
    caller('r', {'id': 't-a', 'role': 'worker', 'task': 'x',
                 'workspace': str(tmp_path), 'registry_digest': 'd1',
                 'contract': contract}, 'mid', '', lambda e: None, {})
    assert invoked == ['a'], 'shadow 不改派发'
    evaluated = [e for e in rows if e['type'] == 'project.routing.evaluated']
    assert evaluated and evaluated[0]['deterministic_selected'] == 'b'
    assert not evaluated[0].get('override')


# ── T9: 预算闸(预留→结算→重放恢复) ────────────────────────────────


def test_budget_reserves_settles_and_recovers_across_restart(tmp_path):
    invoked = []

    def original(*a):
        invoked.append(1)
        events.emit(str(tmp_path), 'r', 'model.call', provider='a',
                    call_id='c1', cost_usd=0.006)
        return 'done', SimpleNamespace(name='a'), 'mid'

    cfg = {'policy': {'delivery': {'mode': 'legacy',
                                   'budget': {'currency': 'USD',
                                              'limit': '0.015'}}}}
    caller, _ = _caller(tmp_path, original, cfg)
    caller('r', {'id': 't-a', 'role': 'worker', 'task': 'x'}, 'mid', '',
           lambda e: None, {})
    stream = events.replay(str(tmp_path), 'r')
    reserved = [e for e in stream if e['type'] == 'project.cost.reserved']
    settled = [e for e in stream if e['type'] == 'project.cost.settled']
    assert reserved and float(reserved[0]['amount']) == pytest.approx(0.01)
    assert settled and float(settled[0]['amount']) == pytest.approx(0.006), \
        '结算替换预留(实际成本权威)'
    assert settled[0]['unknown'] is False

    def original2(*a):
        invoked.append(2)
        return 'done', SimpleNamespace(name='a'), 'mid'

    caller2, _ = _caller(tmp_path, original2, cfg)
    with pytest.raises(RuntimeError, match='budget'):
        caller2('r', {'id': 't-a', 'role': 'worker', 'task': 'x'}, 'mid', '',
                lambda e: None, {})
    assert invoked == [1], '超支后不得派发第二次'


def test_unknown_settlement_stays_outstanding(tmp_path):
    """失败尝试没有 usage(费用未知): 结算 amount=None, 持续占用预算。"""

    def original(*a):
        events.emit(str(tmp_path), 'r', 'model.call', provider='a',
                    call_id='c9', usage_missing=True)
        raise RuntimeError('boom')

    cfg = {'policy': {'delivery': {'budget': {'currency': 'USD',
                                              'limit': '0.02'}}}}
    caller, _ = _caller(tmp_path, original, cfg)
    # attempt1 失败(boom) → 接手尝试被未知结算的预算闸拦下
    with pytest.raises(RuntimeError, match='budget'):
        caller('r', {'id': 't-a', 'role': 'worker', 'task': 'x'}, 'mid', '',
               lambda e: None, {})
    stream = events.replay(str(tmp_path), 'r')
    settled = [e for e in stream if e['type'] == 'project.cost.settled']
    assert settled and settled[0]['amount'] is None
    assert settled[0]['unknown'] is True

    def ok(*a):
        return 'done', SimpleNamespace(name='a'), 'mid'

    caller2, _ = _caller(tmp_path, ok, cfg)
    with pytest.raises(RuntimeError, match='budget'):
        caller2('r', {'id': 't-a', 'role': 'worker', 'task': 'x'}, 'mid', '',
                lambda e: None, {})
    # 未知结算不释放, 继续花被拒


def test_invalid_delivery_config_fails_fast(tmp_path):
    import pathlib
    pathlib.Path(tmp_path, 'routing.json').write_text(
        json.dumps({'policy': {'delivery': {'mode': 'turbo'}}}))
    providers = _providers({'a': 1})
    runner = SimpleNamespace(router=Router(providers),
                             _call_step=lambda *a: None)
    with pytest.raises(ValueError, match='mode'):
        ProjectStepCaller(runner, str(tmp_path), 'r')


def test_cny_budget_without_fx_skips_gate_with_event(tmp_path):
    """CNY 预算但估算口径是 USD 且无汇率快照: 记录 skipped, 不装作已闸。"""

    def original(*a):
        return 'done', SimpleNamespace(name='a'), 'mid'

    cfg = {'policy': {'delivery': {'budget': {'currency': 'CNY',
                                              'limit': '10'}}}}
    caller, _ = _caller(tmp_path, original, cfg)
    caller('r', {'id': 't-a', 'role': 'worker', 'task': 'x'}, 'mid', '',
           lambda e: None, {})
    stream = events.replay(str(tmp_path), 'r')
    skipped = [e for e in stream if e['type'] == 'project.budget.skipped']
    assert skipped and skipped[0]['reason'] == 'estimate_currency_not_convertible'


# ── T9: 策略快照与只读端点(v2 契约项目端到端) ─────────────────────


def _contract_env(env, monkeypatch, delivery_mode='shadow'):
    import pathlib
    pathlib.Path(env['base'], 'routing.json').write_text(json.dumps(
        {'channels': {'cliwork': {'context_tokens': 32000}},
         'policy': {'delivery': {'mode': delivery_mode}}}))
    from app.projects import ProjectService
    from test_project_contracts import contract, plan
    count = []

    def api(self, provider, system, user, on_event=None):
        if '项目任务拆解' in system:
            p = plan('incremental' if count else 'first_build')
            count.append(1)
            c = contract(check_ids=['node'], write_paths=['artifact.py'])
            p['strategies'][0]['tasks'][0]['contract'] = c
            p['strategies'][0]['integration_check_ids'] = ['all']
            return json.dumps(p)
        return 'PASS'

    monkeypatch.setattr('app.router.Router._call_api', api)
    svc = ProjectService(env['base'], env['factory'])
    p = svc.create('Delivery policy wiring')
    svc.store.update_acceptance_registry(p['id'], {'checks': {
        'node': {'argv': [sys.executable, '-c', 'assert True'],
                 'scope': 'node', 'check_version': '1'},
        'all': {'argv': [sys.executable, '-c', 'assert True'],
                'scope': 'integration', 'check_version': '1'}}})
    return svc, p


def test_policy_snapshot_frozen_per_run(env, monkeypatch):
    svc, p = _contract_env(env, monkeypatch, delivery_mode='shadow')
    rid = svc.submit(p['id'])['run_id']
    project = _wait_terminal(svc, p['id'])
    assert project['status'] == 'accepted', project
    stream = events.replay(env['base'], rid)
    snapshot = [e for e in stream if e['type'] == 'project.policy.snapshot']
    assert snapshot and snapshot[0]['mode'] == 'shadow'
    assert snapshot[0]['min_savings_ratio'] == '0.15'
    assert 'evidence_cutoff_ts' in snapshot[0]
    validated = [e for e in stream
                 if e['type'] == 'project.contract.plan.validated']
    assert validated, 'v2 计划校验事件必须存在'
    decision = validated[0].get('strategy_decision') or {}
    assert decision.get('strategy_id') == 'direct', '无区间估算时保守保 direct'
    evaluated = [e for e in stream if e['type'] == 'project.routing.evaluated']
    assert evaluated, 'shadow 必须记录确定性比较'


def test_routing_evidence_endpoint_paginated_and_scoped(env, monkeypatch):
    svc, p = _contract_env(env, monkeypatch, delivery_mode='shadow')
    rid = svc.submit(p['id'])['run_id']
    project = _wait_terminal(svc, p['id'])
    assert project['status'] == 'accepted', project
    other = svc.create('Another project')['id']
    other_rid = svc.submit(other)['run_id']
    _wait_terminal(svc, other)
    with pytest.raises(KeyError):
        svc.routing_evidence(p['id'], run_id=other_rid)
    result = svc.routing_evidence(p['id'], run_id=rid, limit=3)
    assert result['run_id'] == rid
    assert 1 <= len(result['items']) <= 3
    types = {i['type'] for i in result['items']}
    assert types <= {'model.routing.decision', 'project.routing.evaluated',
                     'project.cost.reserved', 'project.cost.settled',
                     'project.budget.exhausted', 'step.routed',
                     'project.provider.unavailable'}
    if result['next_cursor'] is not None:
        page2 = svc.routing_evidence(p['id'], run_id=rid,
                                     cursor=result['next_cursor'])
        assert page2['items'], 'cursor 翻页继续'
        assert page2['items'][0]['seq'] > result['items'][-1]['seq']
    latest = svc.routing_evidence(p['id'])
    assert latest['run_id'] == rid, '缺省 run=最新关联 run'


# ── 自审回归(2026-10-24): F1 索引按 run 冻结 / F3 空名候选 ─────────


def test_evidence_index_loaded_once_per_caller_not_per_dispatch(tmp_path, monkeypatch):
    """F1: 证据索引在首个 shadow/active 评估时加载一次并冻结 —
    防"本轮前面的结果喂给后面的评分", 也免去每次派发全量重扫。"""
    import app.project_evidence as pevidence
    real_load = pevidence.load_evidence_index
    loads = []
    monkeypatch.setattr(pevidence, 'load_evidence_index',
                        lambda base='': (loads.append(1), real_load(base))[1])
    invoked = []

    def original(*a):
        invoked.append(1)
        return 'done', SimpleNamespace(name='a'), 'mid'

    cfg = {'policy': {'delivery': {'mode': 'shadow'}}}
    caller, rows = _caller(tmp_path, original, cfg)
    # 同一 caller 两次派发(两个步骤)
    caller('r', {'id': 't-a', 'role': 'worker', 'task': 'x'}, 'mid', '',
           lambda e: None, {})
    caller('r', {'id': 't-b', 'role': 'worker', 'task': 'y'}, 'mid', '',
           lambda e: None, {})
    assert len(invoked) == 2
    assert len(loads) == 1, '索引必须按 run 冻结, 不是每次派发重建'
