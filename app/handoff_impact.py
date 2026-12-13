"""Project a pre-scheduling task DAG. This is a review aid, never acceptance evidence."""
from __future__ import annotations

from collections import defaultdict, deque
import json
from pathlib import Path
import re

from .project_check_registry import digest, safe_relative
from .project_context import _safe_text
from .project_tree import expand_tasks


def _fingerprint(scope, path):
    # Hash each scope separately. Case-folding may over-report on case-sensitive systems.
    return digest([scope, path.casefold()])


def validate_graph(graph, *, discover=False):
    """Only IDs, explicit DAG edges and path digests may cross the device boundary."""
    if not isinstance(graph, list) or not 1 <= len(graph) <= 96:
        raise ValueError('交接计划需要 1–96 个任务')
    topology = []
    keys = {'id', 'needs', 'paths', 'writes'} if discover else {'id', 'needs', 'paths'}
    for row in graph:
        if (not isinstance(row, dict) or set(row) != keys
                or not _safe_text(row['id']) or not isinstance(row['paths'], list)
                or len(row['paths']) > 64 or not all(isinstance(p, str) and re.fullmatch(
                    '[0-9a-f]{64}', p) for p in row['paths'])):
            raise ValueError('交接任务标识、字段或路径摘要无效')
        if discover and (not isinstance(row['writes'], list) or len(row['writes']) > 32
                         or not all(isinstance(p, str) and p in row['paths'] for p in row['writes'])):
            raise ValueError('交接写入范围必须属于任务声明范围')
        topology.append(dict(id=row['id'], needs=row['needs'], task=row['id']))
    if expand_tasks(topology) is None:
        raise ValueError('交接计划任务重复、依赖悬空或顺序不合法')


def project_tasks(plan, scope, prefix=Path(), *, discover=False):
    if not isinstance(plan, dict) or not isinstance(plan.get('tasks'), list):
        raise ValueError('需要 AgentDiff 保存的 plan.json，包含顶层 tasks')
    tasks = expand_tasks(plan['tasks']) if plan['tasks'] else []
    reused = plan.get('reused_tasks', [])
    if tasks is None or not isinstance(reused, list) or len(tasks) + len(reused) > 96:
        raise ValueError('计划拓扑或复用条目无效')
    graph = []
    for task in tasks:
        contract = task.get('contract', {})
        paths, writes = set(), set()
        for field in ('read_paths', 'write_paths'):
            values = contract.get(field, [])
            if not isinstance(values, list) or len(values) > 32:
                raise ValueError(f'contract.{field} 需要至多 32 个相对路径')
            for raw in values:
                path = safe_relative(raw)
                if not path or any(c in path for c in '*?'):
                    raise ValueError(f'contract.{field} 需要明确的文件或目录相对路径')
                qualified = (prefix / path).as_posix()
                if safe_relative(qualified) != qualified:
                    raise ValueError('工作区与任务路径组合无效')
                key = _fingerprint(scope, qualified)
                paths.add(key)
                if field == 'write_paths':
                    writes.add(key)
        graph.append(dict(id=task['id'], needs=task['needs'], paths=sorted(paths)))
        if discover:
            graph[-1]['writes'] = sorted(writes)
    # Reuse evidence identifies earlier outputs, not all inputs or their dependency edges.
    for entry in reused:
        if not isinstance(entry, dict):
            raise ValueError('复用任务格式无效')
        graph.append(dict(id=entry.get('task_id'), needs=[], paths=[]))
        if discover:
            graph[-1]['writes'] = []
    validate_graph(graph, discover=discover)
    return graph


def load_plan(filename, scope, prefix, *, discover=False):
    path = Path(filename)
    if not path.is_file() or path.stat().st_size > 4 * 1024 * 1024:
        raise ValueError('需要不超过 4 MiB 的 plan.json')
    try:
        plan = json.loads(path.read_text(encoding='utf-8-sig'))
    except (ValueError, RecursionError) as exc:
        raise ValueError('无法读取交接计划 JSON') from exc
    return project_tasks(plan, scope, prefix, discover=discover)


def path_index(graph, field='paths'):
    owners = defaultdict(set)
    for node in graph:
        for fingerprint in node[field]:
            owners[fingerprint].add(node['id'])
    return owners


def path_owners(owners, scope, path):
    matched = set()
    while path:
        matched.update(owners.get(_fingerprint(scope, path), ()))
        path = path.rpartition('/')[0]
    return matched


def _distances(starts, dependents):
    """Inferred edges can point backwards or form cycles. Keep a finite explanation."""
    distance = {ident: 0 for ident in starts}
    queue = deque(distance)
    while queue:
        ident = queue.popleft()
        for child in dependents[ident]:
            if child not in distance:
                distance[child] = distance[ident] + 1
                queue.append(child)
    return distance


def analyze(graph, scope, changes, *, readers=None, inferred=None, incomplete=(),
            depths=None, indirect=()):
    """Combine declared paths with exact local imports without changing the scheduling DAG."""
    readers, inferred, depths = readers or {}, inferred or {}, depths or {}
    owners = path_index(graph)
    hits, imported = defaultdict(int), defaultdict(int)
    uncovered = 0
    for path in changes:
        matched = path_owners(owners, scope, path)
        extra = readers.get(path, set()) - matched
        for ident in extra:
            imported[ident] += 1
        matched.update(extra)
        if not matched and path not in indirect:
            uncovered += 1
        for ident in matched:
            hits[ident] += 1

    dependents = defaultdict(set)
    for node in graph:
        for parent in set(node['needs']).union(inferred.get(node['id'], ())):
            dependents[parent].add(node['id'])
    affected = _distances(hits.keys() | depths.keys(), dependents)
    uncertain = _distances(set(incomplete) | {n['id'] for n in graph if not n['paths']}, dependents)
    rows = {}
    for node in graph:
        ident = node['id']
        extra = sorted(set(inferred.get(ident, ())) - set(node['needs']))
        deps = node['needs'] + extra
        if ident in hits:
            row = dict(status='direct', matches=hits[ident])
            if ident in imported:
                row['import_matches'] = imported[ident]
        elif ident in depths:
            row = dict(status='downstream', via=[], import_depth=depths[ident])
        elif ident in affected:
            via = [p for p in deps if p in affected and (not inferred or affected[p] < affected[ident])]
            row = dict(status='downstream', via=via)
        elif not node['paths']:
            row = dict(status='unknown', reason='scope_missing')
        elif ident in incomplete:
            row = dict(status='unknown', reason='discovery_incomplete')
        elif ident in uncertain or uncovered:
            # A declared plan is topologically ordered. For inferred cycles, show
            # only upstream nodes closer to an uncertainty source.
            if inferred:
                via = [p for p in deps if p in uncertain and uncertain[p] < uncertain.get(ident, 0)]
            else:
                via = [p for p in deps if rows[p]['status'] == 'unknown']
            row = (dict(status='unknown', reason='upstream_unknown', via=via) if via
                   else dict(status='unknown', reason='unmapped_changes'))
        else:
            row = dict(status='unaffected')
        if any(p in extra for p in row.get('via', ())):
            row['inferred_via'] = [p for p in row['via'] if p in extra]
        rows[ident] = dict(id=ident, **row)
    return dict(status='analyzed', changed_count=len(changes), unmapped_count=uncovered,
                tasks=list(rows.values()))
