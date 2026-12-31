"""Live working-tree snapshot, reverse import impact graph, test-integrity audit, and worktree radar.

Pure Python 3.10+ standard library. Read-only against Git and the local checkout.
"""
from __future__ import annotations

from collections import defaultdict, deque
import hashlib
import os
from pathlib import Path
import posixpath
import re

from . import handoff_git as git, handoff_imports, handoff_symbols, team_store as store
from .core_utils import digest, is_sensitive_path, safe_relative

_MAX_SCAN_FILES = 512
_MAX_FILE_BYTES = 256 * 1024
_MAX_SCAN_BYTES = 8 * 1024 * 1024
_MAX_HOPS = 4
_MAX_WORKTREES = 16

_ASSERT_LINE = re.compile(
    r'^\s*(?:assert\b|self\.assert[A-Z]\w*\s*\(|expect\s*\(|pytest\.raises\s*\()'
)
_SKIP_LINE = re.compile(
    r'@pytest\.mark\.(?:skip|skipif|xfail)\b|@unittest\.skip|\bpytest\.(?:skip|xfail)\s*\(|'
    r'\bpytestmark\s*=.*\b(?:skip|skipif|xfail)\b|'
    r'\b(?:test|it|describe)\.(?:skip|only)(?:\.each)?\s*\(|\b(?:xit|xdescribe|xtest|fit|fdescribe)\s*\(|'
    r'\bskip\s*:\s*true\b'
)
_CONFTEST_SKIP = re.compile(r'\bcollect_ignore(?:_glob)?\s*=')
_ALWAYS_ARTIFACT_DIRS = frozenset({'__pycache__', '.pytest_cache', '.mypy_cache', '.ruff_cache'})
_UNTRACKED_ARTIFACT_DIRS = _ALWAYS_ARTIFACT_DIRS | frozenset({
    '.tox', '.nox', 'node_modules', '.dart_tool', '.next', 'dist', 'build',
})
_ARTIFACT_SUFFIXES = ('.pyc', '.pyo', '.pyd', '.class', '.o', '.obj')
_NON_TEST_PY_NAMES = frozenset({'conftest.py', '__init__.py', 'setup.py', 'helpers.py', 'fixtures.py'})
_JS_TEST_RE = re.compile(r'\.(?:test|spec)\.[cm]?[jt]sx?$', re.I)


def is_ignored_artifact(path: str, *, tracked: bool = False) -> bool:
    if not isinstance(path, str):
        return True
    parts = path.replace('\\', '/').split('/')
    blocked_dirs = _ALWAYS_ARTIFACT_DIRS if tracked else _UNTRACKED_ARTIFACT_DIRS
    if any(part in blocked_dirs for part in parts):
        return True
    low = parts[-1].lower()
    return low.endswith(_ARTIFACT_SUFFIXES)


def is_test_path(path: str) -> bool:
    if not isinstance(path, str) or is_ignored_artifact(path):
        return False
    low = path.replace('\\', '/').lower()
    base = posixpath.basename(low)
    suffix = posixpath.splitext(base)[1]
    if suffix not in handoff_imports.SUPPORTED:
        return False
    if suffix == '.py':
        if base in _NON_TEST_PY_NAMES:
            return False
        return base.startswith('test_') or base.endswith('_test.py')
    if suffix == '.dart':
        return base.endswith('_test.dart')
    if _JS_TEST_RE.search(base):
        return True
    return '/__tests__/' in ('/' + low) and not base.startswith(('setup.', 'index.', 'helpers.'))


def file_sha256(path: Path, limit: int = _MAX_FILE_BYTES) -> str | None:
    """Bounded Python 3.10-compatible SHA-256 of a regular file (never follows symlinks)."""
    try:
        store._regular(path)
        if not path.is_file():
            return None
        if path.stat().st_size > limit:
            return None
        h = hashlib.sha256()
        total = 0
        with path.open('rb') as fh:
            while chunk := fh.read(65536):
                total += len(chunk)
                if total > limit:
                    return None
                h.update(chunk)
        return h.hexdigest()
    except (OSError, ValueError):
        return None


def _read_regular_bytes(path: Path, limit: int = _MAX_FILE_BYTES) -> bytes | None:
    try:
        store._regular(path)
        if not path.is_file() or path.stat().st_size > limit:
            return None
        with path.open('rb') as fh:
            raw = fh.read(limit + 1)
        return raw if len(raw) <= limit else None
    except (OSError, ValueError):
        return None


def _parse_porcelain_z(raw: bytes) -> dict[str, set[str]]:
    modified, added, deleted, untracked, staged, unstaged = set(), set(), set(), set(), set(), set()
    if not raw:
        return dict(modified=modified, added=added, deleted=deleted,
                    untracked=untracked, staged=staged, unstaged=unstaged)
    for item in raw.split(b'\0'):
        if len(item) < 4:
            continue
        x = chr(item[0])
        y = chr(item[1])
        try:
            rel = item[3:].decode('utf-8')
        except UnicodeDecodeError:
            continue
        rel = safe_relative(rel)
        is_untracked = (x == '?' and y == '?')
        if not rel or store.metadata(rel) or is_sensitive_path(rel) or is_ignored_artifact(rel, tracked=not is_untracked):
            continue
        if x == '?' and y == '?':
            untracked.add(rel)
            added.add(rel)
            unstaged.add(rel)
            continue
        if x not in (' ', '?'):
            staged.add(rel)
        if y not in (' ', '?'):
            unstaged.add(rel)
        if 'D' in (x, y):
            deleted.add(rel)
        elif 'A' in (x, y):
            added.add(rel)
        else:
            modified.add(rel)
    return dict(modified=modified, added=added, deleted=deleted,
                untracked=untracked, staged=staged, unstaged=unstaged)


def working_snapshot(workspace: str | Path = '.', *, base: str | None = None) -> dict:
    """Inspect a Git checkout including uncommitted staged, unstaged, and untracked changes."""
    cwd = Path(workspace).resolve()
    root = Path(os.fsdecode(git._git(cwd, 'rev-parse', '--show-toplevel').rstrip(b'\r\n'))).resolve()
    gitdir = Path(os.fsdecode(git._git(root, 'rev-parse', '--absolute-git-dir').rstrip(b'\r\n'))).resolve()
    head_res = git._run(root, 'rev-parse', '--verify', 'HEAD')
    head = head_res.stdout.strip().decode('ascii') if head_res.returncode == 0 else ''
    branch_res = git._run(root, 'rev-parse', '--abbrev-ref', 'HEAD')
    branch = os.fsdecode(branch_res.stdout.strip()) if branch_res.returncode == 0 else '(unborn)'
    if branch == 'HEAD':
        branch = '(detached)'

    raw_status = git._git(
        root, 'status', '--porcelain=v1', '-z', '--no-renames',
        '--untracked-files=all', '--ignore-submodules=none',
    )
    parsed = _parse_porcelain_z(raw_status)
    ls_hidden = git._git(root, 'ls-files', '-v', '-z')
    hidden_dirty = bool(re.search(rb'(?:^|\x00)[Sa-z] ', ls_hidden))

    base_oid = None
    committed_changes: list[str] = []
    committed_deleted: set[str] = set()
    if base:
        if not head:
            raise ValueError('当前仓库尚无提交，无法按 --base 比较')
        resolved = git._run(root, 'rev-parse', '--verify', f'{base}^{{commit}}')
        if resolved.returncode != 0:
            raise ValueError(f'无法解析基线提交：{base}')
        base_oid = resolved.stdout.strip().decode('ascii')
        committed_changes = [
            p for p in git.changed_paths(root, base_oid, head)
            if not store.metadata(p) and not is_sensitive_path(p) and not is_ignored_artifact(p, tracked=True)
        ]
        for p in committed_changes:
            if not (root / p).exists() and p not in parsed['added']:
                committed_deleted.add(p)

    dirty_files = sorted(parsed['modified'] | parsed['added'] | parsed['deleted'])
    all_deleted = sorted(parsed['deleted'] | committed_deleted)
    changed_files = sorted(set(dirty_files) | set(committed_changes))
    file_hashes: dict[str, str] = {}
    fingerprint_uncertain = hidden_dirty
    for rel in dirty_files:
        if rel in parsed['deleted']:
            file_hashes[rel] = '<deleted>'
        else:
            sha = file_sha256(root / rel)
            if sha is not None:
                file_hashes[rel] = sha
            else:
                fingerprint_uncertain = True
                try:
                    st = (root / rel).lstat()
                    file_hashes[rel] = f'<unreadable:{st.st_size}:{st.st_mtime_ns}>'
                except OSError:
                    file_hashes[rel] = '<unreadable>'

    dirty = bool(dirty_files) or hidden_dirty
    fingerprint = digest([head, sorted(file_hashes.items()), hidden_dirty])
    return dict(
        root=root,
        gitdir=gitdir,
        head=head,
        branch=branch,
        base=base_oid,
        dirty=dirty,
        hidden_dirty=hidden_dirty,
        fingerprint_uncertain=fingerprint_uncertain,
        fingerprint=fingerprint,
        modified=sorted(parsed['modified']),
        added=sorted(parsed['added']),
        deleted=all_deleted,
        untracked=sorted(parsed['untracked']),
        staged=sorted(parsed['staged']),
        unstaged=sorted(parsed['unstaged']),
        committed_changes=committed_changes,
        dirty_files=dirty_files,
        changed_files=changed_files,
        file_hashes=file_hashes,
    )


def _repo_file_set(root: Path, snap: dict) -> set[str]:
    tracked_raw = git._git(root, 'ls-files', '-z')
    files: set[str] = set()
    for item in tracked_raw.split(b'\0'):
        if not item:
            continue
        try:
            rel = item.decode('utf-8')
        except UnicodeDecodeError:
            continue
        if (safe_relative(rel) == rel and not store.metadata(rel)
                and not is_sensitive_path(rel) and not is_ignored_artifact(rel, tracked=True)):
            files.add(rel)
    files.update(snap['untracked'])
    files.difference_update(snap['deleted'])
    return files


def _ancestor_in(source: str, files: set[str], target_name: str) -> str | None:
    directory = posixpath.dirname(source)
    while True:
        candidate = posixpath.join(directory, target_name) if directory else target_name
        if candidate in files:
            return candidate
        if not directory:
            return None
        directory = posixpath.dirname(directory)


def build_import_graph(root: Path, snap: dict) -> dict:
    """Scan supported live files in the checkout to build forward & reverse import graphs."""
    files = _repo_file_set(root, snap)
    # Include deleted paths in the resolution table so importers of a deleted module stay visible.
    known_files = files | set(snap['deleted'])
    supported = sorted(
        p for p in files
        if posixpath.splitext(p)[1].lower() in handoff_imports.SUPPORTED
    )
    budget_truncated = False
    if len(supported) > _MAX_SCAN_FILES:
        # Prioritize changed files and tests first so budgets cover the hot path.
        changed_set = set(snap['changed_files'])
        supported.sort(key=lambda p: (0 if p in changed_set else 1 if is_test_path(p) else 2, p))
        supported = supported[:_MAX_SCAN_FILES]
        budget_truncated = True

    config_cache: dict[str, bytes | None] = {}

    def get_config(rel: str | None) -> tuple[str, bytes] | None:
        if not rel:
            return None
        if rel not in config_cache:
            config_cache[rel] = _read_regular_bytes(root / rel, 65536)
        raw = config_cache[rel]
        return (rel, raw) if raw is not None else None

    forward: dict[str, list[tuple[str, int]]] = {}
    reverse: dict[str, list[tuple[str, int]]] = defaultdict(list)
    partial_files: list[str] = []
    oversize_files: list[str] = []
    python_bytes: dict[str, bytes] = {}
    total_bytes = 0
    scanned = 0

    for rel in supported:
        raw = _read_regular_bytes(root / rel, _MAX_FILE_BYTES)
        if raw is None:
            oversize_files.append(rel)
            continue
        if total_bytes + len(raw) > _MAX_SCAN_BYTES:
            budget_truncated = True
            continue
        total_bytes += len(raw)
        scanned += 1
        if rel.endswith('.py'):
            python_bytes[rel] = raw
        try:
            source = raw.decode('utf-8-sig')
        except UnicodeError:
            partial_files.append(rel)
            continue
        suffix = posixpath.splitext(rel)[1].lower()
        tsconfig = get_config(_ancestor_in(rel, files, 'tsconfig.json')) if suffix not in ('.py', '.dart') else None
        pubspec = get_config(_ancestor_in(rel, files, 'pubspec.yaml')) if suffix == '.dart' else None
        edges, partial = handoff_imports.imports(rel, source, known_files, '', tsconfig=tsconfig, pubspec=pubspec)
        forward[rel] = edges
        if partial:
            partial_files.append(rel)
        for target, line in edges:
            reverse[target].append((rel, line))

    for target in reverse:
        reverse[target].sort()

    return dict(
        files=files,
        known_files=known_files,
        scanned=scanned,
        truncated=budget_truncated,
        oversize_files=sorted(set(oversize_files)),
        forward=forward,
        reverse=dict(reverse),
        partial_files=sorted(set(partial_files)),
        python_bytes=python_bytes,
    )


def forward_closure(graph: dict, seeds: list[str], *, max_hops: int = _MAX_HOPS) -> tuple[set[str], bool]:
    """Return all files transitively imported by `seeds`, with per-closure completeness."""
    visited: set[str] = set()
    queue: deque[tuple[str, int]] = deque()
    for seed in seeds:
        if seed in graph['files'] and seed not in visited:
            visited.add(seed)
            queue.append((seed, 0))
    partial_set = set(graph['partial_files']) | set(graph.get('oversize_files', ()))
    complete = not graph['truncated']
    while queue:
        current, hop = queue.popleft()
        if current in partial_set:
            complete = False
        if hop >= max_hops:
            if graph['forward'].get(current):
                complete = False
            continue
        for target, _ in graph['forward'].get(current, ()):
            if target not in visited:
                visited.add(target)
                queue.append((target, hop + 1))
    return visited, complete


def _changed_python_symbols(root: Path, snap: dict, graph: dict) -> dict[str, set[str]]:
    """Compute changed top-level Python functions for modified files against HEAD/base."""
    if not snap['head']:
        return {}
    ref = snap['base'] or snap['head']
    try:
        blobs = git.tree_blobs(root, ref)
    except ValueError:
        return {}
    candidates = {}
    for rel in snap['changed_files']:
        if rel.endswith('.py') and posixpath.basename(rel) != '__init__.py':
            if rel in blobs and rel in graph['python_bytes']:
                candidates[rel] = blobs[rel]
    if not candidates:
        return {}
    try:
        old_raw = git.read_blobs(root, candidates)
    except ValueError:
        return {}
    changed: dict[str, set[str]] = {}
    for rel, before in old_raw.items():
        syms = handoff_symbols.changed_symbols(before, graph['python_bytes'][rel])
        if syms:
            changed[rel] = syms
    return changed


def reverse_impact(root: Path, snap: dict, graph: dict | None = None) -> dict:
    """Compute reverse dependents, affected tests, and optional Python symbol hints for changed files."""
    if graph is None:
        graph = build_import_graph(root, snap)
    changed_set = set(snap['changed_files'])
    changed_syms = _changed_python_symbols(root, snap, graph)

    direct: list[dict] = []
    transitive: list[dict] = []
    seen_hop: dict[str, int] = {p: 0 for p in changed_set}
    queue: deque[tuple[str, list[dict]]] = deque((p, []) for p in sorted(changed_set))
    depth_limited = False

    while queue:
        target, chain = queue.popleft()
        hop = len(chain) + 1
        for importer, line in graph['reverse'].get(target, ()):
            if importer in changed_set:
                continue
            edge = dict(file=importer, imports=target, line=line)
            if hop == 1:
                row = dict(edge)
                if target in changed_syms and importer in graph['python_bytes']:
                    imp_syms = handoff_symbols.imported_symbols(graph['python_bytes'][importer], line)
                    target_stem = posixpath.splitext(posixpath.basename(target))[0]
                    if imp_syms is not None and target_stem not in imp_syms:
                        matched = sorted(changed_syms[target] & imp_syms)
                        row['symbol_status'] = 'matched' if matched else 'other_symbols'
                        if matched:
                            row['matched_symbols'] = matched
                direct.append(row)
            elif importer not in seen_hop:
                transitive.append(dict(file=importer, hop=hop, via=[e['imports'] for e in (*chain, edge)]))
            if importer not in seen_hop:
                seen_hop[importer] = hop
                if hop < _MAX_HOPS:
                    queue.append((importer, [*chain, edge]))
                elif graph['reverse'].get(importer):
                    depth_limited = True

    direct.sort(key=lambda r: (
        0 if r.get('symbol_status') == 'matched' else 1 if r.get('symbol_status') is None else 2,
        r['file'], r['line'],
    ))
    transitive.sort(key=lambda r: (r['hop'], r['file']))

    direct_code = [r for r in direct if not is_test_path(r['file'])]
    transitive_code = [r for r in transitive if not is_test_path(r['file'])]

    affected_tests: list[dict] = []
    seen_tests: set[str] = set()
    for rel in sorted(p for p in changed_set if is_test_path(p) and p not in set(snap['deleted'])):
        seen_tests.add(rel)
        affected_tests.append(dict(file=rel, relation='modified', priority='first'))
    for r in direct:
        if is_test_path(r['file']) and r['file'] not in seen_tests:
            seen_tests.add(r['file'])
            prio = 'later' if r.get('symbol_status') == 'other_symbols' else 'first'
            entry = dict(file=r['file'], relation='direct', via=r['imports'], line=r['line'], priority=prio)
            if r.get('matched_symbols'):
                entry['matched_symbols'] = r['matched_symbols']
            affected_tests.append(entry)
    for r in transitive:
        if is_test_path(r['file']) and r['file'] not in seen_tests:
            seen_tests.add(r['file'])
            affected_tests.append(dict(file=r['file'], relation='transitive', hop=r['hop'],
                                       via=r['via'][0], priority='first'))

    affected_tests.sort(key=lambda r: (0 if r['priority'] == 'first' else 1, r['file']))

    return dict(
        scanned_files=graph['scanned'],
        truncated=graph['truncated'],
        oversize_files=graph.get('oversize_files', []),
        depth_limited=depth_limited,
        partial_files=graph['partial_files'],
        changed_symbols={k: sorted(v) for k, v in sorted(changed_syms.items())},
        direct_importers=direct_code,
        transitive_importers=transitive_code,
        affected_tests=affected_tests,
        all_affected_files=sorted(set(seen_hop) - changed_set),
    )


def test_integrity_warnings(root: Path, snap: dict) -> list[dict]:
    """Inspect deleted, untracked, and modified test files for dropped assertions or skips/only."""
    deleted_set = set(snap['deleted'])
    untracked_set = set(snap['untracked'])
    warnings: list[dict] = []

    for rel in sorted(p for p in snap['changed_files'] if is_test_path(p) or posixpath.basename(p).lower() == 'conftest.py'):
        is_conftest = posixpath.basename(rel).lower() == 'conftest.py'
        if rel in deleted_set:
            if is_conftest:
                continue
            warnings.append(dict(
                file=rel,
                deleted_file=True,
                removed_assertions=0,
                added_assertions=0,
                added_skips=0,
                summary='测试文件被整文件删除，请确认并非绕过回归',
            ))
            continue

        if rel in untracked_set:
            raw = _read_regular_bytes(root / rel, _MAX_FILE_BYTES)
            if raw is None or b'\0' in raw:
                continue
            text = raw.decode('utf-8-sig', errors='replace')
            added_skips = sum(
                1 for line in text.splitlines()
                if _SKIP_LINE.search(line) or (is_conftest and _CONFTEST_SKIP.search(line))
            )
            if added_skips:
                warnings.append(dict(
                    file=rel,
                    deleted_file=False,
                    removed_assertions=0,
                    added_assertions=0,
                    added_skips=added_skips,
                    summary=f'新增未跟踪测试含 {added_skips} 处 skip/xfail/only',
                ))
            continue

        if snap['base']:
            # Single diff from base directly against the live working tree avoids double-counting.
            spec = ['diff', '--no-ext-diff', '--no-textconv', '--unified=0', snap['base'], '--']
        elif snap['head']:
            spec = ['diff', '--no-ext-diff', '--no-textconv', '--unified=0', 'HEAD', '--']
        else:
            spec = ['diff', '--no-ext-diff', '--no-textconv', '--unified=0', '--cached', '--']

        try:
            res = git._run(root, *spec, rel)
        except ValueError:
            continue
        if res.returncode != 0 or not res.stdout:
            continue
        removed_asserts = 0
        added_asserts = 0
        added_skips = 0
        for line in res.stdout.decode('utf-8', errors='replace').splitlines():
            if line.startswith(('+++', '---', '@@')):
                continue
            if line.startswith('-'):
                if not is_conftest and _ASSERT_LINE.search(line[1:]):
                    removed_asserts += 1
            elif line.startswith('+'):
                if not is_conftest and _ASSERT_LINE.search(line[1:]):
                    added_asserts += 1
                if _SKIP_LINE.search(line[1:]) or (is_conftest and _CONFTEST_SKIP.search(line[1:])):
                    added_skips += 1
        reasons = []
        if removed_asserts > added_asserts:
            reasons.append(f'断言净减少 {removed_asserts - added_asserts} 处（删 {removed_asserts} / 增 {added_asserts}）')
        if added_skips:
            reasons.append(f'新增 {added_skips} 处 skip/xfail/only' + ('（含 collect_ignore）' if is_conftest else ''))
        if reasons:
            warnings.append(dict(
                file=rel,
                deleted_file=False,
                removed_assertions=removed_asserts,
                added_assertions=added_asserts,
                added_skips=added_skips,
                summary='；'.join(reasons),
            ))
    return warnings


def worktree_collisions(root: Path, snap: dict, graph: dict, impact: dict) -> tuple[list[dict], bool]:
    """Check sibling Git worktrees on this machine for direct or dependency-level file overlaps."""
    try:
        res = git._run(root, 'worktree', 'list', '--porcelain')
    except ValueError:
        return [], True
    if res.returncode != 0:
        return [], True
    if not res.stdout:
        return [], False
    worktrees: list[dict] = []
    current: dict = {}
    for line in res.stdout.decode('utf-8', errors='replace').splitlines():
        if not line.strip():
            if current.get('path'):
                worktrees.append(current)
            current = {}
            continue
        key, _, value = line.partition(' ')
        if key == 'worktree':
            current['path'] = value
        elif key == 'branch':
            current['branch'] = value.removeprefix('refs/heads/')
        elif key == 'detached':
            current['branch'] = '(detached)'
    if current.get('path'):
        worktrees.append(current)

    changed_set = set(snap['changed_files'])
    affected_set = set(impact['all_affected_files'])
    our_deps: set[str] = set()
    for rel in changed_set:
        deps, _ = forward_closure(graph, [rel], max_hops=2)
        our_deps.update(deps - {rel})

    collisions: list[dict] = []
    checked = 0
    truncated = False
    for wt in worktrees:
        try:
            wt_path = Path(wt['path']).resolve()
        except OSError:
            continue
        if wt_path == root or not wt_path.is_dir():
            continue
        if checked >= _MAX_WORKTREES:
            truncated = True
            break
        checked += 1
        try:
            st = git._run(
                wt_path, 'status', '--porcelain=v1', '-z', '--no-renames',
                '--untracked-files=all', '--ignore-submodules=none',
            )
        except ValueError:
            truncated = True
            continue
        if st.returncode != 0:
            truncated = True
            continue
        if not st.stdout:
            continue
        parsed = _parse_porcelain_z(st.stdout)
        other_dirty = parsed['modified'] | parsed['added'] | parsed['deleted']
        if not other_dirty:
            continue
        direct = sorted(other_dirty & changed_set)
        downstream = sorted((other_dirty & affected_set) - changed_set)
        upstream = sorted((other_dirty & our_deps) - changed_set - set(downstream))
        if direct or downstream or upstream:
            collisions.append(dict(
                worktree=wt_path.name,
                branch=wt.get('branch', '(unknown)'),
                direct_overlap=direct,
                downstream_overlap=downstream,
                upstream_overlap=upstream,
            ))
    return collisions, truncated
