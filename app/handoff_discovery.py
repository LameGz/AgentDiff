"""Local, commit-bound import evidence for review. Never changes the scheduler's plan."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import posixpath

from . import handoff_git as git, handoff_impact as impact, handoff_imports, handoff_priority
from .core_utils import digest


def directory_key(scope, directory):
    return digest([scope, 'project', directory])


def _prefix(files, scope, key):
    if directory_key(scope, '.') == key:
        return ''
    # Reconstruct a nested project's boundary without putting its name in the event.
    checked = set()
    for name in files:
        directory = posixpath.dirname(name)
        while directory and directory not in checked:
            if directory_key(scope, directory) == key:
                return directory
            checked.add(directory)
            directory = posixpath.dirname(directory)
    raise ValueError('workspace_missing')


@dataclass
class Scan:
    scanned: int = 0
    declared_only: set = field(default_factory=set)
    issues: dict = field(default_factory=lambda: defaultdict(set))
    reads: dict = field(default_factory=lambda: defaultdict(set))
    needs: dict = field(default_factory=lambda: defaultdict(set))
    evidence: dict = field(default_factory=lambda: defaultdict(list))
    chains: dict = field(default_factory=dict)
    python: dict = field(default_factory=dict, repr=False)

    def mark(self, tasks, reason):
        for task in tasks:
            self.issues[task].add(reason)

    def summary(self):
        return dict(status='partial' if self.issues else 'scanned', files=self.scanned,
                    declared_only=sorted(self.declared_only),
                    suggested_reads=sum(map(len, self.reads.values())),
                    suggested_needs=sum(map(len, self.needs.values())),
                    issues={k: sorted(v) for k, v in sorted(self.issues.items())})

    def preview(self, graph, prefix):
        tasks = [dict(id=k, suggested_reads=sorted(posixpath.relpath(p, prefix)
                                                   for p in self.reads.get(k, ())),
                      suggested_needs=sorted(self.needs.get(k, ())),
                      evidence=self.evidence.get(k, [])) for k in (node['id'] for node in graph)]
        return dict(self.summary(), tasks=tasks)


def _ancestor(source, files, target_name):
    directory = posixpath.dirname(source)
    while True:
        config = posixpath.join(directory, target_name)
        if config in files:
            return config
        if not directory:
            return None
        directory = posixpath.dirname(directory)


def _tsconfig(source, files):
    return _ancestor(source, files, 'tsconfig.json')


def _pubspec(source, files):
    return _ancestor(source, files, 'pubspec.yaml')


class _Sources:
    """Cache one endpoint, sharing the same budgets across all breadth-first batches."""
    def __init__(self, root, head, scope, key):
        self.root = root
        self.tree = git.tree_blobs(root, head)
        # Git has no directory entry for a yet-empty project. An empty tree
        # cannot contain any import edges, even for a nested workspace.
        self.prefix = _prefix(self.tree, scope, key) if self.tree else ''
        self.files = {p for p in self.tree if not self.prefix or p.startswith(self.prefix + '/')}
        self.raw, self.parsed = {}, {}
        self.total = 0

    def load(self, names):
        selected = {}
        for path in names:
            if path in self.raw:
                continue
            size = self.tree[path][1]
            if (size > git._MAX_BLOB_BYTES or self.total + size > git._MAX_BATCH_BYTES
                    or len(self.raw) + len(selected) >= git._MAX_BLOBS):
                continue
            selected[path] = self.tree[path]
            self.total += size
        self.raw.update(git.read_blobs(self.root, selected))

    def batch(self, names):
        requested = sorted(set(names) - self.parsed.keys())
        if not requested:
            return
        configs = {name: _tsconfig(name, self.files) for name in requested
                   if not name.lower().endswith(('.py', '.dart'))}
        pubspecs = {name: _pubspec(name, self.files) for name in requested
                    if name.lower().endswith('.dart')}
        self.load([*requested, *sorted((set(configs.values()) | set(pubspecs.values())) - {None})])
        for name in requested:
            config = configs.get(name)
            pubspec = pubspecs.get(name)
            if (name not in self.raw or (config and config not in self.raw)
                    or (pubspec and pubspec not in self.raw)):
                self.parsed[name] = ([], 'snapshot_limit')
                continue
            try:
                targets, partial = handoff_imports.imports(
                    name, self.raw[name].decode('utf-8-sig'), self.files, self.prefix,
                    tsconfig=(config, self.raw[config]) if config else None,
                    pubspec=(pubspec, self.raw[pubspec]) if pubspec else None)
                self.parsed[name] = (targets, 'unresolved_import' if partial else '')
            except (UnicodeError, ValueError, SyntaxError, RecursionError):
                self.parsed[name] = ([], 'parse_error')


_MAX_HOPS = 4
_MAX_EDGES = 4096


def _supported(name):
    return posixpath.splitext(name)[1].lower() in handoff_imports.SUPPORTED


def scan(root, head, graph, scope, key, changes=None):
    """Preview direct imports. On review also trace unassigned intermediate files."""
    result = Scan(declared_only={n['id'] for n in graph if n['paths']})
    nodes = {n['id']: n for n in graph}
    declared = impact.path_index(graph)
    outputs = impact.path_index(graph, 'writes')
    try:
        sources = _Sources(root, head, scope, key)
    except ValueError as exc:
        result.mark(nodes, str(exc))
        return result

    frontier = {}
    for name in sorted(sources.files):
        if not _supported(name):
            continue
        # A declared input can import a shared module even when the output is unrelated.
        tasks = impact.path_owners(declared, scope, name)
        result.declared_only.difference_update(tasks)
        for task in sorted(tasks):
            if len(frontier) >= _MAX_EDGES:
                result.mark(tasks, 'evidence_limit')
                break
            frontier[task, name] = ()
    seen = set(frontier)
    remaining = _MAX_EDGES
    while frontier:
        try:
            sources.batch(name for _, name in frontier)
        except ValueError as exc:
            result.mark({task for task, _ in frontier}, str(exc))
            break
        following = {}
        for (task, name), chain in frontier.items():
            targets, issue = sources.parsed[name]
            if issue:
                result.mark([task], issue)
            for target, line in targets:
                if not remaining:
                    result.mark([task], 'evidence_limit')
                    break
                remaining -= 1
                owners = impact.path_owners(outputs, scope, target)
                edge = dict(source=name, line=line, target=target)
                if not chain:
                    providers = owners - {task} - set(nodes[task]['needs'])
                    missing = task not in impact.path_owners(declared, scope, target)
                    if missing:
                        result.reads[task].add(target)
                    if providers:
                        result.needs[task].update(providers)
                    if missing or providers:
                        result.evidence[task].append(dict(edge, providers=sorted(providers)))
                if not changes or (task, target) in seen:
                    continue
                seen.add((task, target))
                path = (*chain, edge)
                if target in changes:
                    if chain:
                        result.chains.setdefault((task, target), path)
                    continue
                # An imported implementation with a named producer already supplies a task edge.
                if not _supported(target) or (not chain and owners):
                    continue
                if len(path) >= _MAX_HOPS:
                    result.mark([task], 'depth_limit')
                else:
                    following[task, target] = path
        frontier = following
    result.scanned = sum(issue != 'snapshot_limit' for _, issue in sources.parsed.values())
    if changes:
        # Load only changed modules reached by direct imports. Never let optional
        # symbol analysis displace the file-level evidence from the batch budget.
        targets = {e['target'] for rows in result.evidence.values() for e in rows
                   if e['target'] in changes and e['target'].endswith('.py')}
        if targets:
            try:
                sources.load(sorted(targets))
            except ValueError:
                return result
            result.python = {k: v for k, v in sources.raw.items() if k.endswith('.py')}
    return result


def review(root, packet, head, changes, inspect=False):
    """Union both snapshots so deletions and newly resolvable imports retain witnesses."""
    graph, scope = packet['graph'], packet['scope']
    readers, inferred = defaultdict(set), defaultdict(set)
    incomplete, summaries, scans = set(), {}, {}
    changed, chains, indirect = set(changes), {}, set()
    for side, revision in [('before', packet['head']), ('after', head)]:
        result = scan(root, revision, graph, scope, packet['project'], changed)
        summaries[side] = result.summary()
        incomplete.update(result.issues)
        for task, paths in result.reads.items():
            for path in paths:
                readers[path].add(task)
        for task, providers in result.needs.items():
            inferred[task].update(providers)
        for (task, path), chain in result.chains.items():
            indirect.add(path)
            if task not in chains or len(chain) < len(chains[task][1]):
                chains[task] = (side, chain)
        scans[side] = result
    depths = {task: len(chain) for task, (_, chain) in chains.items()}
    report = impact.analyze(graph, scope, changes, readers=readers, inferred=inferred,
                            incomplete=incomplete, depths=depths, indirect=indirect)
    report['discovery'] = summaries
    handoff_priority.prioritize(report, graph, scans, changed, incomplete, chains, inspect)
    if inspect:
        # Explicit local CLI only. Retain witnesses for actionable findings, not source text.
        owners = impact.path_index(graph)
        matches, unmapped = defaultdict(list), []
        for path in changes:
            declared = impact.path_owners(owners, scope, path)
            if not declared and not readers.get(path) and path not in indirect:
                unmapped.append(path)
            for ident in declared:
                matches[ident].append(path)
        for task in report['tasks']:
            ident = task['id']
            if ident in matches:
                task['declared_matches'] = matches[ident]
            if ident in chains:
                side, chain = chains[ident]
                task['import_chain'] = [dict(edge, at=side) for edge in chain]
            via = set(task.get('inferred_via', ()))
            proof = [dict(row, at=side) for side, scan_result in scans.items()
                     for row in scan_result.evidence.get(ident, ())
                     if row['target'] in changed or via.intersection(row['providers'])]
            if proof:
                task['evidence'] = proof
        report['unmapped_paths'] = unmapped
    return report
