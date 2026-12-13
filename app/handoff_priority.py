"""Optional Python hints order a review. File findings and the review gate are immutable."""
from __future__ import annotations

from collections import defaultdict
from pathlib import PurePosixPath

from .handoff_symbols import changed_symbols, imported_symbols


def _references(scan, targets):
    """Keep all import sites, including opaque ones. Bound AST work per snapshot."""
    references = defaultdict(dict)
    cache = {}
    budget = 4 * 1024 * 1024
    for task, edges in scan.evidence.items():
        for edge in edges:
            path, site = edge['target'], (edge['source'], edge['line'])
            if path not in targets:
                continue
            if site not in cache:
                source = scan.python.get(site[0])
                names = None
                if source and len(cache) < 128 and len(source) <= budget:
                    budget -= len(source)
                    names = imported_symbols(source, site[1])
                cache[site] = names
            references[task, path][site] = cache[site]
    return references


def prioritize(report, graph, scans, changed, incomplete, chains, inspect):
    """Compare stable named imports on both sides. Never remove a task from review."""
    before, after = scans['before'], scans['after']
    targets = {}
    for path in sorted(changed & before.python.keys() & after.python.keys()):
        if PurePosixPath(path).name == '__init__.py':
            continue
        affected = changed_symbols(before.python[path], after.python[path])
        if affected:
            targets[path] = affected
    if not targets:
        return

    old, new = _references(before, targets), _references(after, targets)
    proofs = defaultdict(list)
    for (task, path), sites in old.items():
        if sites != new.get((task, path)) or not all(sites.values()):
            continue
        names = set().union(*sites.values())
        # "from pkg import submodule" names the module, not a function inside it.
        if PurePosixPath(path).stem in names:
            continue
        proofs[task].append(dict(path=path, changed=sorted(targets[path]), imported=sorted(names),
                                 matched=sorted(targets[path] & names)))
    if not proofs:
        return

    rows = {row['id']: row for row in report['tasks']}
    first, later, matched = [], [], []
    for node in graph:
        task = node['id']
        row = rows[task]
        if row['status'] == 'unaffected':
            continue
        first.append(task)
        evidence = proofs.get(task)
        if not evidence or row['status'] != 'direct':
            continue
        if inspect:
            row['symbol_evidence'] = evidence
        if any(item['matched'] for item in evidence):
            matched.append(task)
            row['symbol_status'] = 'matched'
            continue
        # Additional declared, indirect, ambiguous or unaccounted changes override a hint.
        if (task in incomplete or task in chains or report['unmapped_count']
                or row.get('import_matches') != len(evidence) or row['matches'] != len(evidence)
                or any(rows[parent]['status'] != 'unaffected' for parent in node['needs'])):
            continue
        row['symbol_status'] = 'other_symbols'
        later.append(first.pop())
    if matched or later:
        report['symbol_review'] = dict(matched=matched, review_first=first, review_later=later)
