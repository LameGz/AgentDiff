"""Project collaboration as a view over a plan, explicit updates and committed code.

No checkout mutation on read, no service, model, Git push, identity inference or
access to personal handoff events. The shared README is a disposable snapshot.
"""
from __future__ import annotations

from collections import defaultdict
from graphlib import TopologicalSorter
from itertools import combinations
from uuid import uuid4

from . import handoff_discovery, team_store as store
from .handoff_git import changed_paths
from .handoff_impact import project_tasks
from .core_utils import digest
from .team_updates import format_update, parse_update, reduce_updates, validate_text

_DIVERGED = '提交历史已分叉（history_diverged，可能经过 squash 或 rebase）'


def _changes(repo, before, after):
    if before == after == repo.head:
        return []
    return [p for p in changed_paths(repo.root, before, after) if not store.metadata(p)]


class _Review:
    """Amortize snapshot scans across tasks sharing the same evidence revision."""
    def __init__(self, repo, plan):
        self.repo = repo
        self.scope = digest(plan['base'])
        self.graph = project_tasks(plan, self.scope, discover=True)
        self.revisions = {}
        self.comparisons = {}

    def impact(self, before, ident):
        if before not in self.revisions:
            if len(self.revisions) >= 16 and before != self.repo.head:
                return dict(status='unavailable')
            try:
                changes = _changes(self.repo, before, self.repo.head)
                result = {}
                if changes:
                    packet = dict(graph=self.graph, head=before, scope=self.scope,
                                  project=handoff_discovery.directory_key(self.scope, '.'))
                    report = handoff_discovery.review(self.repo.root, packet, self.repo.head,
                                                      changes, inspect=True)
                    result = {r['id']: r for r in report['tasks']}
                    changed = set(changes)
                    for row in result.values():
                        paths = set(row.get('declared_matches', []))
                        for field in ('evidence', 'import_chain'):
                            paths.update(e['target'] for e in row.get(field, []) if e['target'] in changed)
                        row['changed_paths'] = sorted(paths)
                self.revisions[before] = result, None
            except ValueError as exc:
                reason = 'history_diverged' if str(exc) == 'history_diverged' else 'unavailable'
                self.revisions[before] = None, reason
        found, reason = self.revisions[before]
        if found is None:
            return dict(status='unavailable', reason=reason)
        return found.get(ident, dict(status='unchanged'))

    def comparison_issue(self, earlier, later):
        if not earlier or not later:
            return 'unavailable'
        key = (earlier, later)
        if key not in self.comparisons:
            if len(self.comparisons) >= 32:
                return 'unavailable'
            try:
                self.comparisons[key] = 'changed' if _changes(self.repo, earlier, later) else None
            except ValueError as exc:
                self.comparisons[key] = 'history_diverged' if str(exc) == 'history_diverged' else 'unavailable'
        return self.comparisons[key]


def _claims(plan, events, heads):
    """Deltas survive later updates. A merge must explicitly settle differing values."""
    initial = {t['id']: t['assumptions'] for t in plan['tasks']}
    claims = {}
    for name in TopologicalSorter({k: e['after'] for k, e in events.items()}).static_order():
        event = events[name]
        values = dict(initial[event['task']])
        parents = [claims[p] for p in event['after']]
        for parent in parents:
            for key, value in parent.items():
                if key not in event['assumptions'] and any(other.get(key) != value for other in parents):
                    raise ValueError('合并并行更新时请显式确认各方不同的 assume 值')
                values[key] = value
        values.update(event['assumptions'])
        claims[name] = values

    effective, grouped = {}, defaultdict(lambda: defaultdict(set))
    for ident, default in initial.items():
        versions = [claims[name] for name in heads[ident]] or [default]
        effective[ident] = {k: v for k, v in versions[0].items()
                            if all(other.get(k) == v for other in versions)}
        for version in versions:
            for key, value in version.items():
                grouped[key][ident].add(value)
    disagreements = []
    for key, values in grouped.items():
        confirmed = plan['decisions'].get(key)
        if confirmed is None and len(set.union(*values.values())) == 1:
            continue
        unresolved = [k for k, v in values.items() if v != {confirmed}]
        if unresolved:
            proposals = {k: ' / '.join(sorted(v)) for k, v in values.items()}
            disagreements.append(dict(key=key, confirmed=confirmed, proposals=proposals, unresolved=unresolved))
    return effective, disagreements, claims


def _overlaps(tasks):
    """Only intersect declared writes. Reading a shared module is normal."""
    for a, b in combinations(tasks, 2):
        for left in a['contract']['write_paths']:
            for right in b['contract']['write_paths']:
                x, y = sorted((left, right), key=len)
                if (y.casefold() + '/').startswith(x.casefold() + '/'):
                    yield dict(tasks=[a['id'], b['id']], path=y)
                    break
            else:
                continue
            break


def _basis(plan, node, claims, upstream):
    relevant = {k: v for k, v in plan['decisions'].items() if k in claims}
    return digest([plan['goal'], plan['base'], relevant, node, claims, upstream])


def _report(repo, mode, plan, events, member=''):
    nodes = plan['tasks']
    heads = reduce_updates(events, {t['id'] for t in nodes})
    assumptions, disagreements, history = _claims(plan, events, heads)
    overlaps = list(_overlaps(nodes))
    dirty = repo.dirty()
    review = _Review(repo, plan)
    accepted, rows, ready = set(), [], []
    dependents = defaultdict(list)
    for node in nodes:
        for dependency in node['needs']:
            dependents[dependency].append(node['id'] + '（' + (node['owner'] or '未分配') + '）')
    for node in nodes:
        ident = node['id']
        tips = [dict(id=name, **events[name]) for name in heads[ident]]
        tip = tips[0] if len(tips) == 1 else {}
        state = tip.get('state', 'open')
        issues = []
        waiting = [dep for dep in node['needs'] if dep not in accepted]
        align = [d['key'] for d in disagreements if ident in d['unresolved']]
        if align:
            issues.append('先确认约定 ' + '、'.join(align))
        if waiting:
            issues.append('等待验收 ' + '、'.join(waiting))
        for overlap in overlaps:
            if ident in overlap['tasks']:
                other = next(t for t in overlap['tasks'] if t != ident)
                issues.append(f'与 {other} 协调写入 {overlap["path"]}')
        if len(tips) > 1:
            issues.append('有并行更新，核对后同时引用所有版本')
        baseline = review.impact(plan['base'], ident)
        revision = tip.get('at', plan['base'])
        hit = baseline if baseline['status'] == 'unavailable' else review.impact(revision, ident)
        impact = hit['status']
        diverged = hit.get('reason') == 'history_diverged'
        stale = impact not in ('unchanged', 'unaffected')
        if impact == 'unavailable' and not diverged:
            issues.append('历史不可核对或超出分析上限，请核对基线和提交')
        elif impact == 'unknown':
            issues.append('改动范围无法完整关联，请人工复核')
        elif impact == 'downstream':
            issues.append('上游有改动，请复核依赖' + '、'.join(hit.get('via', [])))
        elif impact == 'direct':
            issues.append('代码改动直接涉及此任务，请复核')
        basis = _basis(plan, node, assumptions[ident], {k: heads[k] for k in node['needs']})
        if state in ('submitted', 'accepted'):
            if not tip.get('at'):
                stale = True
                issues.append('证据缺少对应提交，请补全 at')
            if state == 'accepted':
                parent = events[tip['after'][0]]
                if not (tip.get('basis') or parent.get('basis')):
                    stale = True
                    issues.append('提交和验收都缺少计划指纹，请核对当前要求后重新提交')
                issue = review.comparison_issue(parent.get('at'), tip['at'])
                if issue:
                    stale = True
                    if issue == 'history_diverged':
                        diverged = True
                    else:
                        issues.append('提交与验收的代码无法确认为同一版本，请重新提交')
                if history[tip['after'][0]] != assumptions[ident]:
                    stale = True
                    issues.append('验收不能改写提交时的假设')
            else:
                parent = tip
            if any(item.get('basis', basis) != basis for item in (parent, tip)):
                stale = True
                issues.append('任务、约定或上游证据已变化，请重新提交')
        if diverged:
            guidance = [_DIVERGED]
            if baseline.get('reason') == 'history_diverged':
                guidance.append('请先复核整个计划，将 plan.json 的 base 更新为当前分支已核对的完整提交 ID')
            if tips:
                shared = '，共享计划加 --shared' if mode == 'shared' else ''
                guidance.append('请在当前 HEAD 重新验证，用 team update --after 引用每个当前更新 ID'
                                + shared + '，重新提交证据后再验收')
            issues.append('。'.join(guidance))
        if len(tips) > 1:
            status = 'conflict'
        elif align:
            status = 'align'
        elif stale:
            status = 'review'
        elif state == 'blocked':
            status = 'blocked'
        elif waiting:
            status = 'waiting'
        else:
            status = 'ready' if state == 'open' else state
        if status == 'accepted':
            accepted.add(ident)
        if status == 'ready':
            ready.append(ident)
        row = {k: v for k, v in node.items() if k != 'contract'}
        if diverged:
            row['reason'] = 'history_diverged'
        row.update(node['contract'], status=status, heads=heads[ident], tips=tips,
                   waiting_for=waiting, issues=issues, impact=impact, changed_paths=hit.get('changed_paths', []),
                   handoff_to=dependents[ident], via=hit.get('via', []),
                   assumptions=assumptions[ident], basis=basis, compared_from=revision)
        rows.append(row)
    return dict(goal=plan['goal'], mode=mode, head=repo.head, base=plan['base'], dirty=dirty,
                decisions=plan['decisions'], disagreements=disagreements, overlaps=overlaps,
                tasks=rows, ready=ready, member=member,
                my_tasks=[r['id'] for r in rows if member and r['owner'].casefold() == member.casefold()])


def brief(workspace='.', *, mode=None, member=''):
    if member != '':
        member = validate_text(member, 80)
    repo = store.Checkout(workspace)
    if mode is None:
        mode = 'shared' if (repo.location('shared') / 'plan.json').exists() else 'local'
    folder = repo.location(mode)
    if not folder.is_dir():
        raise ValueError('没有对应计划，请先 team init 或获取同事提交的 TEAM/plan.json')
    plan = store.normalize(store.load(folder / 'plan.json'))
    result = _report(repo, mode, plan, store.load_events(folder), member)
    from .team_compare import summary
    comparison = summary(repo, mode, folder, plan)
    if comparison:
        result['comparison'] = comparison
    return result


def _create(repo, plan, shared):
    mode = 'shared' if shared else 'local'
    folder = repo.location(mode)
    try:
        _changes(repo, plan['base'], repo.head)
    except ValueError as exc:
        if str(exc) == 'history_diverged':
            raise ValueError(_DIVERGED + '。请复核后改用当前分支上的完整基线提交 ID') from None
        raise
    text = None
    if shared:
        from .team_render import markdown
        text = markdown(_report(repo, mode, plan, {}))
    store.create(folder, plan, text)
    return dict(mode=mode, base=plan['base'], tasks=len(plan['tasks']), plan=str(folder / 'plan.json'))


def init(workspace='.', *, plan=None, goal=None, owner='', watch=None, base=None, shared=False):
    repo = store.Checkout(workspace)
    if plan is not None:
        if goal is not None or watch or owner:
            raise ValueError('--plan 与 --goal、--watch、--owner 分开使用')
        data = store.load(plan)
    else:
        if not goal or not watch:
            raise ValueError('请提供 --plan 或 --goal 和 --watch')
        data = dict(goal=goal, tasks=[dict(id='work', task=goal, owner=owner,
                                           contract=dict(write_paths=watch))])
    return _create(repo, store.normalize(data, base or repo.head), shared)


def share(workspace='.'):
    repo = store.Checkout(workspace)
    # Never load private updates, chat transcripts or personal handoff records.
    plan = store.normalize(store.load(repo.location('local') / 'plan.json'))
    return _create(repo, plan, True)


def refresh(workspace='.'):
    from .team_render import markdown
    report = brief(workspace, mode='shared')
    store.refresh_snapshot(store.Checkout(workspace).location('shared'), markdown(report))
    return dict(snapshot='TEAM/README.md', head=report['head'], dirty=report['dirty'])


def update(workspace='.', *, task, by, state, note, shared=False, after=None,
           evidence=None, assumptions=None):
    repo = store.Checkout(workspace)
    mode = 'shared' if shared else 'local'
    folder = repo.location(mode)
    if not folder.is_dir():
        raise ValueError('没有对应计划。写入 TEAM 需要显式 --shared')
    plan = store.normalize(store.load(folder / 'plan.json'))
    events = store.load_events(folder)
    if len(events) >= store.MAX_EVENTS:
        raise ValueError('更新数达到上限，请归档并新建计划')
    heads = reduce_updates(events, {t['id'] for t in plan['tasks']})
    if task not in heads or sorted(after or []) != heads[task]:
        raise ValueError('任务或前序不符，请先 team brief，逐个用 --after 引用当前版本')
    event = dict(task=task, by=by, state=state, note=note, at=repo.head, after=after or [],
                 assumptions=assumptions or {})
    if evidence is not None:
        event['evidence'] = evidence
    ident = uuid4().hex[:16]
    events[ident] = parse_update(format_update(event))
    if state == 'accepted':
        # Bind a CLI review of a handwritten submission to the current task contract.
        assumptions, _, _ = _claims(plan, events, reduce_updates(events, set(heads)))
        node = next(n for n in plan['tasks'] if n['id'] == task)
        events[ident]['basis'] = _basis(plan, node, assumptions[task], {k: heads[k] for k in node['needs']})
    candidate = _report(repo, mode, plan, events)
    row = next(t for t in candidate['tasks'] if t['id'] == task)
    if state in ('submitted', 'accepted'):
        if repo.dirty():
            raise ValueError('暂不能提交或验收。工作区有未提交或隐藏的改动，请先提交后再记录证据')
        if row['status'] != state:
            raise ValueError('暂不能提交或验收。' + '。'.join(row['issues']))
        event['basis'] = row['basis']
    store.save_update(folder, ident, format_update(event))
    return dict(id=ident, task=task, mode=mode, state=state, status=row['status'], at=repo.head)


def decide(workspace='.', *, decisions, shared=False):
    """Confirm one or more key=value team decisions without hand-editing plan.json."""
    if not isinstance(decisions, dict) or not decisions:
        raise ValueError('请提供至少一项 key=value 决定')
    repo = store.Checkout(workspace)
    mode = 'shared' if shared else 'local'
    folder = repo.location(mode)
    if not folder.is_dir():
        raise ValueError('没有对应计划。写入 TEAM 需要显式 --shared')
    plan = store.normalize(store.load(folder / 'plan.json'))
    merged = dict(plan['decisions'])
    merged.update(decisions)
    plan['decisions'] = store.validate_assumptions(merged)
    store.save_plan(folder, plan)
    report = _report(repo, mode, plan, store.load_events(folder))
    return dict(mode=mode, decisions=plan['decisions'],
                unresolved_disagreements=len(report['disagreements']))
