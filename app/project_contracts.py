"""Versioned work packages: deterministic validation, no model calls or commands."""
from __future__ import annotations

import copy
import json

from .project_planning import _scan_reused
from .project_check_registry import safe_relative as _safe_rel
from .project_tree import expand_tasks

FAMILIES = {'extraction', 'bounded_edit', 'local_feature', 'cross_module',
            'frontend', 'long_context', 'writing', 'integration', 'unclassified'}
LIST_LIMITS = {'read_paths': (32, 256), 'write_paths': (32, 256),
               'interfaces': (32, 1000), 'invariants': (32, 1000),
               'required_context_refs': (32, 200), 'optional_context_refs': (32, 200),
               'input_from': (32, 40), 'check_ids': (32, 80), 'preferred_profile_ids': (3, 160)}
FIELDS = set(LIST_LIMITS) | {'schema_version', 'task_family', 'objective', 'output_contract',
                            'risk', 'coupling', 'max_input_tokens', 'max_output_tokens'}


def planning_instructions(incremental, registry):
    example = {'schema_version': 1, 'task_family': 'bounded_edit', 'objective': '本任务目标',
               'read_paths': [], 'write_paths': ['实际交付文件'], 'interfaces': [], 'invariants': [],
               'required_context_refs': ['requirement:current'], 'optional_context_refs': [],
               'input_from': [], 'output_contract': '具体交付约束',
               'check_ids': [], 'risk': 'normal', 'coupling': 'low',
               'max_input_tokens': 8000, 'max_output_tokens': 2000, 'preferred_profile_ids': []}
    shell = {'schema_version': 2, 'mode': 'incremental' if incremental else 'first_build',
             'base_revision': '从已接受基线读取整数' if incremental else None,
             'change_summary': '本轮变化', 'affected_paths': [], 'reused_tasks': [],
             'acceptance_targets': ['交付目标'], 'strategies': [
                 {'id': 'direct', 'rationale': '足够完成的单工作包', 'tasks': [
                     {'id': 'impl', 'task': '具体任务', 'needs': [], 'contract': example}],
                  'integration_check_ids': []}]}
    return ('你是项目主脑，负责项目任务拆解。' + ('本轮是项目增量规划。' if incremental else '') +
            '只返回 schema_version=2 的 JSON，所有任务必须有完整 contract。必须含一个 worker 的 direct 方案，'
            '可另给 split 分层方案，但不要为了使用更多模型拆分。计划禁止提供命令、价格、可信哈希或实测通过率。'
            'check_ids 只引用已注册 node 检查，integration_check_ids 只引用 integration 检查；'
            'input_from 是显式 needs 子集。注册引用内容由调用方提供，不可伪造接口。'
            '新增需求延续已接受 base_revision；no_change 必须有可信复用引用且 strategies=[]。'
            '\n外壳示例（替换示例内容）：' + json.dumps(shell, ensure_ascii=False) +
            '\n可引用检查：' + json.dumps({k: {'scope': v['scope'], 'check_version': v['check_version']}
                                              for k, v in registry['checks'].items()}, ensure_ascii=False) +
            '\n调用方接口记录：' + json.dumps(registry['context_refs'], ensure_ascii=False))


def _text(value, path, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f'{path}: expected nonempty string <= {limit} chars')
    return value.strip()


def _strings(value, path, count, length):
    if not isinstance(value, list) or len(value) > count:
        raise ValueError(f'{path}: expected array <= {count} items')
    out = [_text(item, f'{path}[{i}]', length) for i, item in enumerate(value)]
    if len(set(out)) != len(out):
        raise ValueError(f'{path}: duplicate entries')
    return out


def checks_of(registry):
    return registry.get('checks', {}) if 'checks' in registry else registry


def validate_contract(raw: dict, registry: dict) -> dict:
    if not isinstance(raw, dict):
        raise ValueError('contract: expected object')
    extra = set(raw) - FIELDS
    if extra:
        raise ValueError(f'contract.{sorted(extra)[0]}: unsupported field')
    if type(raw.get('schema_version')) is not int or raw['schema_version'] != 1:
        raise ValueError('contract.schema_version: expected integer 1')
    out = {'schema_version': 1}
    family = _text(raw.get('task_family'), 'contract.task_family', 80)
    out['task_family'] = family if family in FAMILIES else 'unclassified'
    for field in ('objective', 'output_contract'):
        out[field] = _text(raw.get(field), f'contract.{field}', 2000)
    for field, (count, length) in LIST_LIMITS.items():
        out[field] = _strings(raw.get(field), f'contract.{field}', count, length)
    for field in ('read_paths', 'write_paths'):
        normalized = [_safe_rel(p) for p in out[field]]
        if None in normalized or len(set(normalized)) != len(normalized):
            raise ValueError(f'contract.{field}: unsafe or duplicate relative path')
        out[field] = normalized
    for field, choices in (('risk', ('normal', 'high')), ('coupling', ('low', 'medium', 'high'))):
        if raw.get(field) not in choices:
            raise ValueError(f'contract.{field}: expected one of {choices}')
        out[field] = raw[field]
    for field in ('max_input_tokens', 'max_output_tokens'):
        value = raw.get(field)
        if type(value) is not int or not 1 <= value <= 2_000_000:
            raise ValueError(f'contract.{field}: expected integer 1..2000000')
        out[field] = value
    known_refs = {'requirement:current'} | set(registry.get('context_refs', {}))
    for ref in out['required_context_refs'] + out['optional_context_refs']:
        if ref.startswith('file:'):
            path = _safe_rel(ref.removeprefix('file:'))
            if path is None or not any(path == p or path.startswith(p + '/') for p in out['read_paths'] + out['write_paths']):
                raise ValueError('contract.read_paths: file reference outside declared read scope')
            known_refs.add(ref)
        elif ref.startswith('task:') and ref.removeprefix('task:') in out['input_from']:
            known_refs.add(ref)
    for ref in out['required_context_refs']:
        if ref not in known_refs:
            raise ValueError(f'contract.required_context_refs: unresolved {ref}')
    checks = checks_of(registry)
    for ident in out['check_ids']:
        if ident not in checks or checks[ident].get('scope') != 'node':
            raise ValueError(f'contract.check_ids: unregistered node check {ident}')
    return out


def validate_strategy(raw: dict, registry: dict) -> dict:
    if not isinstance(raw, dict) or raw.get('id') not in ('direct', 'split'):
        raise ValueError('strategy.id: expected direct or split')
    if set(raw) - {'id', 'rationale', 'tasks', 'integration_check_ids'}:
        raise ValueError('strategy: unsupported fields (commands and evidence are caller owned)')
    tasks = expand_tasks(raw.get('tasks'))
    if tasks is None:
        raise ValueError('strategy.tasks: invalid task topology')
    if raw['id'] == 'direct' and (len(tasks) != 1 or tasks[0].get('role', 'worker') != 'worker'):
        raise ValueError('strategy.direct: exactly one worker required')
    if not any(t.get('role', 'worker') == 'worker' for t in tasks):
        raise ValueError('strategy.tasks: requires a worker')
    # Soft limits stay conservative until a caller explicitly enables larger plans.
    limits = registry.get('limits', {})
    max_workers, max_depth = limits.get('max_workers', 8), limits.get('max_depth', 3)
    if sum(t.get('role', 'worker') == 'worker' for t in tasks) > max_workers:
        raise ValueError('strategy.tasks: worker soft limit exceeded')
    if any(t.get('depth', 1) > max_depth for t in tasks):
        raise ValueError('strategy.tasks: depth soft limit exceeded')
    for i, task in enumerate(tasks):
        try:
            task['contract'] = validate_contract(task.get('contract'), registry)
            if not set(task['contract']['input_from']) <= set(task['needs']):
                raise ValueError('contract.input_from: must be explicit needs subset')
        except ValueError as exc:
            raise ValueError(f'strategy.tasks[{i}].{exc}') from exc
    ids = _strings(raw.get('integration_check_ids'), 'strategy.integration_check_ids', 64, 80)
    checks = checks_of(registry)
    if any(i not in checks or checks[i].get('scope') != 'integration' for i in ids):
        raise ValueError('strategy.integration_check_ids: unregistered integration check')
    return {'id': raw['id'], 'rationale': _text(raw.get('rationale'), 'strategy.rationale', 1000),
            'tasks': tasks, 'integration_check_ids': ids}


def parse_plan_v2(raw: str, incremental: bool, registry: dict) -> dict:
    try:
        data = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise ValueError('plan: invalid JSON') from exc
    if not isinstance(data, dict) or type(data.get('schema_version')) is not int or data['schema_version'] != 2:
        raise ValueError('schema_version: expected integer 2')
    allowed = {'schema_version', 'mode', 'base_revision', 'change_summary', 'affected_paths',
               'reused_tasks', 'strategies', 'acceptance_targets', 'selected_strategy'}
    if set(data) - allowed:
        raise ValueError(f'plan.{sorted(set(data) - allowed)[0]}: unsupported field')
    mode = data.get('mode')
    if mode not in (('incremental', 'no_change') if incremental else ('first_build',)):
        raise ValueError('mode: incompatible with accepted baseline')
    base = data.get('base_revision')
    if (incremental and (type(base) is not int or base < 1)) or (not incremental and base is not None):
        raise ValueError('base_revision: invalid baseline revision')
    reused, error = _scan_reused(data.get('reused_tasks'))
    if error:
        raise ValueError(error)
    if len({r['task_id'] for r in reused}) != len(reused):
        raise ValueError('reused_tasks: duplicate task identity')
    if not incremental and reused:
        raise ValueError('reused_tasks: first build has no accepted source')
    strategies = data.get('strategies')
    if not isinstance(strategies, list) or len(strategies) > 2:
        raise ValueError('strategies: expected at most direct and split')
    if mode == 'no_change':
        if strategies or not reused:
            raise ValueError('reused_tasks: no_change needs evidence and no strategies')
        normalized = []
    else:
        normalized = [validate_strategy(s, registry) for s in strategies]
        ids = [s['id'] for s in normalized]
        if 'direct' not in ids or len(set(ids)) != len(ids):
            raise ValueError('strategies: exactly one direct and optional split required')
    for strategy in normalized:
        if {t['id'] for t in strategy['tasks']} & {r['task_id'] for r in reused}:
            raise ValueError('reused_tasks: overlaps new task id')
    affected = _strings(data.get('affected_paths'), 'affected_paths', 64, 256)
    if any(_safe_rel(p) is None for p in affected):
        raise ValueError('affected_paths: unsafe relative path')
    chosen = next((s for s in normalized if s['id'] == 'direct'), None)
    # 显式策略选择(T8/T11): direct 必须在场(D1 不拆保证不变), 调用方可
    # 显式选 split 执行(冻结实验/经估算比较后的 active 决策); 缺省保守 direct。
    selected = data.get('selected_strategy') or 'direct'
    if selected not in ('direct', 'split'):
        raise ValueError('selected_strategy: expected direct or split')
    if selected == 'split' and not any(s['id'] == 'split' for s in normalized):
        raise ValueError('selected_strategy: split not among strategies')
    execute = next((s for s in normalized if s['id'] == selected), chosen)
    return {'schema_version': 2, 'mode': mode, 'base_revision': base,
            'change_summary': _text(data.get('change_summary'), 'change_summary', 2000),
            'affected_paths': [_safe_rel(p) for p in affected], 'reused_tasks': reused,
            'acceptance_targets': _strings(data.get('acceptance_targets'), 'acceptance_targets', 64, 2000),
            'strategies': normalized, 'selected_strategy': selected,
            'tasks': copy.deepcopy(execute['tasks']) if execute else [], 'legacy': False}
