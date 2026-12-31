"""Compare independent reports without changing ownership, decisions or acceptance."""
from __future__ import annotations

from collections import Counter
from pathlib import Path

from . import audit_match, audit_semantic, audit_sources, team_store as store
from .team_updates import validate_text

_ORDER = {'conflict': 0, 'review': 1, 'consensus': 2}


def _reconcile(rules, semantic):
    """A model's reading cannot hide a contrary comparison of the same quotations."""
    result = list(rules)
    known = {t['id'] for t in rules}
    for item in semantic:
        if item['id'] in known:
            continue
        if item['status'] == 'consensus' or item.get('reason') == 'polarity_suspect':
            for rule in rules:
                if rule['kind'] != item['kind'] or rule['status'] == 'consensus':
                    continue
                # One paragraph can contain both a disputed feature and an
                # unrelated agreement. Compare the cited spans, not just line IDs.
                values = {r['value'] for r in rule['positions'] for s in item['positions']
                          if audit_match.cited_fact(rule, r, s)}
                if len(values) > 1:
                    item.update(status='review', reason='method_mismatch')
                    break
        result.append(item)
    return result


def _assign(group, entries, plan):
    """Route questions to the owners of reported tasks or cited paths, then to consumers."""
    related = [entries[p['id']] for p in group['positions']]
    ids = {c['task'] for c in related}
    files = {ref['path'] for c in related for ref in c['evidence']
             if ref['status'] in ('located', 'matched', 'unpinned')}
    direct, owners, downstream = [], [], []
    for task in plan.get('tasks', []):
        contract = task['contract']
        paths = contract['read_paths'] + contract['write_paths']
        if task['id'] in ids or any(f == p or f.startswith(p + '/') for f in files for p in paths):
            direct.append(task['id'])
            if task['owner'] and task['owner'] not in owners:
                owners.append(task['owner'])
        elif any(dep in direct or dep in downstream for dep in task['needs']):
            downstream.append(task['id'])
    group.update(tasks=direct, owners=owners, downstream=downstream)


def _view(repo, mode, reports, plan, provider=None, interpretation=None, prompt=False):
    audit_sources.verify(repo, reports)
    packet = audit_semantic.packet(repo.head, reports)
    if prompt:
        if provider is not None or interpretation is not None:
            raise ValueError('prompt 仅预览输入，请勿同时指定语义结果或模型')
        return packet
    claims = [c for report in reports for c in report['claims']]
    for c in claims:
        c['kind'] = audit_match.kind_of(c)
    topics = audit_match.discover(claims)
    if provider is not None:
        if interpretation is not None:
            raise ValueError('指定模型与导入结果只能选择一个')
        interpretation = audit_semantic.request(packet, validate_text(provider, 100))
        if not isinstance(interpretation, dict):
            raise ValueError('语义结果不是 JSON 对象')
    if interpretation is not None:
        topics = _reconcile(topics, audit_semantic.validate(packet, interpretation, claims))
    topics += list(audit_match.location_candidates(claims, topics))
    topics.sort(key=lambda t: (_ORDER[t['status']], t['question'], t['id']))
    entries = {c['id']: c for c in claims}
    for t in topics:
        _assign(t, entries, plan)
    used = {p['id'] for t in topics for p in t['positions']}
    unmatched = [c['id'] for c in claims if c['id'] not in used and not c['stale']]
    stale = [c['id'] for c in claims if c['stale']]
    gaps = [c['id'] for c in claims if (not c['evidence'] and c['kind'] == 'current')
            or any(e['status'] not in ('matched', 'located') or e.get('literal') == 'different'
                   for e in c['evidence'])]
    counts = Counter(t['status'] for t in topics)
    summary = {key: counts[key] for key in _ORDER}
    summary.update(reports=len(reports), claims=len(claims), gaps=len(gaps),
                   unmatched=len(unmatched), stale=len(stale))
    return dict(mode=mode, head=repo.head, dirty=repo.dirty(), snapshot=packet['snapshot'],
                reports=[{k: v for k, v in report.items() if k != 'claims'} for report in reports],
                counts=summary, topics=topics, claims=claims, gaps=gaps, unmatched=unmatched, stale=stale,
                semantic=interpretation is not None)


def compare(workspace='.', reports=None, *, mode=None, provider=None, interpretation=None, prompt=False):
    """Explicit paths never imply permission to read a private plan or its updates."""
    repo = store.Checkout(workspace)
    plan = {}
    if reports:
        if mode is not None:
            raise ValueError('显式报告路径不可与 --local 或 --shared 同时使用')
        mode = 'files'
        folder = None
        files = [Path(p) for p in reports]
    else:
        mode = mode or 'shared'
        folder = repo.location(mode)
        files = audit_sources.directory(folder)
        if (folder / 'plan.json').exists():
            plan = store.normalize(store.load(folder / 'plan.json'))
    sources = audit_sources.load(files)
    result = _view(repo, mode, sources, plan, provider, interpretation, prompt)
    if provider is not None:
        # An API call may take minutes. Recheck both input sets including additions/removals.
        current = audit_sources.load(audit_sources.directory(folder) if folder else files)
        now = store.Checkout(workspace)
        if (now.root != repo.root or now.head != repo.head
                or [r['version'] for r in current] != [r['version'] for r in sources]
                or (folder and (folder / 'plan.json').exists() != bool(plan))
                or (plan and plan != store.normalize(store.load(folder / 'plan.json')))):
            raise ValueError('报告、计划或代码已更新，请重新比较')
    return result


def summary(repo, mode, folder, plan):
    """The board is advisory. A malformed attachment cannot break existing task updates."""
    try:
        files = audit_sources.directory(folder)
        if not files:
            return None
        report = _view(repo, mode, audit_sources.load(files), plan)
    except (ValueError, OSError):
        return dict(error='审计报告无法完整比较，请运行 team compare 检查输入')
    topics = []
    for t in report['topics'][:12]:
        row = {key: t[key] for key in ('question', 'kind', 'status', 'absent', 'tasks', 'owners', 'downstream')}
        row['positions'] = [dict(by=p['by'], value=p['value']) for p in t['positions'][:16]]
        topics.append(row)
    result = dict(snapshot=report['snapshot'], counts=report['counts'], topics=topics, mode=mode)
    if any(c.get('reason') == 'history_diverged' for c in report['claims']):
        result['guidance'] = audit_sources.REANCHOR
    return result
