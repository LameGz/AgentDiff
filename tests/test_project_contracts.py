import copy
import json

import pytest

from app.project_contracts import parse_plan_v2, validate_contract, validate_strategy


def contract(**overrides):
    return {"schema_version": 1, "task_family": "bounded_edit", "objective": "Implement",
            "read_paths": [], "write_paths": ["artifact.py"], "interfaces": [],
            "invariants": [], "required_context_refs": ["requirement:current"],
            "optional_context_refs": [], "input_from": [], "output_contract": "Python file",
            "check_ids": [], "risk": "normal", "coupling": "low", "max_input_tokens": 4000,
            "max_output_tokens": 1000, "preferred_profile_ids": [], **overrides}


def plan(mode="first_build", **overrides):
    return {"schema_version": 2, "mode": mode,
            "base_revision": None if mode == "first_build" else 1,
            "change_summary": "Implement requested change", "affected_paths": ["artifact.py"],
            "reused_tasks": [], "acceptance_targets": ["Tests pass"],
            "strategies": [{"id": "direct", "rationale": "Small bounded edit",
                            "tasks": [{"id": "impl", "task": "Implement", "needs": [],
                                       "contract": contract()}], "integration_check_ids": []}],
            **overrides}


@pytest.mark.parametrize('key,value', [('max_input_tokens', True), ('schema_version', 9),
                                      ('write_paths', ['../escape']), ('write_paths', ['C:\\tmp']),
                                      ('check_ids', ['invented']),
                                      ('required_context_refs', ['interface:invented'])])
def test_invalid_contract_has_field_path(key, value):
    with pytest.raises(ValueError, match=key):
        validate_contract(contract(**{key: value}), {})


def test_contract_round_trip_and_unknown_family_are_conservative():
    raw = contract(task_family='unknown-future')
    normalized = validate_contract(raw, {})
    assert normalized['task_family'] == 'unclassified'
    assert raw['task_family'] == 'unknown-future'


def test_direct_strategy_cannot_hide_two_workers():
    strategy = plan()['strategies'][0]
    strategy['tasks'].append({'id': 'two', 'task': 'Other', 'needs': ['impl'], 'contract': contract()})
    with pytest.raises(ValueError, match='direct'):
        validate_strategy(strategy, {})


def test_input_from_must_be_an_explicit_dependency():
    strategy = plan()['strategies'][0]
    strategy['tasks'][0]['contract']['input_from'] = ['missing']
    with pytest.raises(ValueError, match='input_from'):
        validate_strategy(strategy, {})


@pytest.mark.parametrize('mode', ['first_build', 'incremental'])
def test_v2_contract_survives_parser_tree_and_step_builder(mode, tmp_path):
    from app.projects import ProjectService, _validate_task_list
    from app.project_planning import parse_plan
    raw = plan(mode)
    original = copy.deepcopy(raw)
    parsed = parse_plan(json.dumps(raw), mode != 'first_build', _validate_task_list, registry={})
    assert parsed['tasks'][0]['contract'] == contract()
    steps = ProjectService._build_steps(parsed['tasks'], [None], 'request', str(tmp_path))
    assert steps[0]['contract'] == contract()
    assert steps[0]['contract']['input_from'] == []
    assert raw == original


def test_explicit_unknown_plan_version_is_never_legacy():
    from app.project_planning import parse_plan
    from app.projects import _validate_task_list
    with pytest.raises(ValueError, match='schema_version'):
        parse_plan(json.dumps(plan(schema_version=3)), False, _validate_task_list)


def test_no_change_has_no_workers_and_requires_reuse():
    raw = plan('no_change', strategies=[])
    with pytest.raises(ValueError, match='reused_tasks'):
        parse_plan_v2(json.dumps(raw), True, {})
    raw['reused_tasks'] = [{'task_id': 'old', 'source_run': 'r1',
                            'paths': ['artifact.py'], 'reason': 'unchanged'}]
    assert parse_plan_v2(json.dumps(raw), True, {})['tasks'] == []


def test_plan_cannot_inject_a_check_command():
    raw = plan()
    raw['strategies'][0]['tasks'][0]['contract']['argv'] = ['evil']
    with pytest.raises(ValueError, match='argv'):
        parse_plan_v2(json.dumps(raw), False, {})


def test_v2_reuse_cannot_duplicate_task_identity():
    raw = plan('no_change', strategies=[])
    reused = {'task_id': 'old', 'source_run': 'r1', 'paths': ['artifact.py'], 'reason': 'unchanged'}
    raw['reused_tasks'] = [reused, reused]
    with pytest.raises(ValueError, match='reused_tasks'):
        parse_plan_v2(json.dumps(raw), True, {})


# ── T11: 显式策略选择(direct 必须在场, 冻结实验选 split 执行) ──────

def test_selected_strategy_split_executes_split_tasks():
    plan_obj = plan()
    plan_obj['strategies'].append({
        'id': 'split', 'rationale': 'two bounded workers',
        'tasks': [
            {'id': 'impl', 'task': 'a', 'needs': [], 'contract': contract()},
            {'id': 'notes', 'task': 'b', 'needs': ['impl'],
             'contract': contract(write_paths=['notes.md'])}],
        'integration_check_ids': []})
    plan_obj['selected_strategy'] = 'split'
    parsed = parse_plan_v2(json.dumps(plan_obj), False, {'checks': {}, 'context_refs': {}})
    assert parsed['selected_strategy'] == 'split'
    assert [t['id'] for t in parsed['tasks']] == ['impl', 'notes']


def test_selected_strategy_defaults_to_direct_and_rejects_unknown():
    parsed = parse_plan_v2(json.dumps(plan()), False,
                           {'checks': {}, 'context_refs': {}})
    assert parsed['selected_strategy'] == 'direct'
    plan_obj = plan()
    plan_obj['selected_strategy'] = 'hybrid'
    with pytest.raises(ValueError, match='selected_strategy'):
        parse_plan_v2(json.dumps(plan_obj), False, {'checks': {}, 'context_refs': {}})
    plan_obj['selected_strategy'] = 'split'  # 计划里没有 split
    with pytest.raises(ValueError, match='split not among'):
        parse_plan_v2(json.dumps(plan_obj), False, {'checks': {}, 'context_refs': {}})
