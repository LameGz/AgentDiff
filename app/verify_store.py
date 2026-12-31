"""Local auto-invalidating verification ledger stored inside <gitdir>/agentdiff/verifications.json.

Commands are executed ONLY via explicit local CLI `agentdiff verify -- <cmd>`.
MCP and read-only checks never execute arbitrary commands.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
from tempfile import NamedTemporaryFile
import time

from . import team_store as store, workspace_graph as wgraph
from .core_utils import digest, is_sensitive_path, safe_relative, safe_text
from .team_updates import validate_text

MAX_RECORDS = 128
MAX_STORE_BYTES = 1024 * 1024
_SPEC_REF = re.compile(r'^(?P<path>[^:\r\n]+):(?P<start>\d{1,7})(?:-(?P<end>\d{1,7}))?$')


def _store_path(gitdir: Path) -> Path:
    folder = store._regular(gitdir / 'agentdiff')
    return store._regular(folder / 'verifications.json')


def load_records(gitdir: Path) -> list[dict]:
    path = _store_path(gitdir)
    if not path.exists():
        return []
    raw = store.read(path, MAX_STORE_BYTES)
    data = json.loads(raw, object_pairs_hook=store._unique)
    if not isinstance(data, dict) or not isinstance(data.get('records'), list):
        raise ValueError('verifications.json 格式无效')
    return data['records']


def _save_records(gitdir: Path, records: list[dict]) -> None:
    folder = store._regular(gitdir / 'agentdiff')
    folder.mkdir(parents=True, exist_ok=True)
    path = store._regular(folder / 'verifications.json')
    payload = json.dumps({'version': 1, 'records': records}, ensure_ascii=False, indent=2) + '\n'
    if len(payload.encode('utf-8')) > MAX_STORE_BYTES:
        raise ValueError('验证记录文件超过 1 MiB 上限，请清理旧记录')
    with NamedTemporaryFile(mode='w', encoding='utf-8', newline='\n', dir=folder, delete=False) as fh:
        temp = Path(fh.name)
        fh.write(payload)
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def _read_spec_ref(root: Path, spec_ref: str) -> dict:
    spec_ref = validate_text(spec_ref, 260)
    m = _SPEC_REF.fullmatch(spec_ref)
    if not m:
        raise ValueError('--spec 格式应为 路径:行号 或 路径:起始行-结束行，例如 SPEC.md:18')
    rel = safe_relative(m['path'])
    if not rel or is_sensitive_path(rel):
        raise ValueError('--spec 必须指向仓库内常规文本文件')
    start, end = int(m['start']), int(m['end'] or m['start'])
    if start < 1 or end < start:
        raise ValueError('--spec 行号范围无效')
    raw = wgraph._read_regular_bytes(root / rel, 256 * 1024)
    if raw is None or b'\0' in raw:
        raise ValueError(f'无法读取 --spec 文件：{rel}')
    lines = raw.decode('utf-8-sig').splitlines()
    if end > len(lines):
        raise ValueError(f'--spec 行号越界：{rel} 共 {len(lines)} 行')
    excerpt = '\n'.join(lines[start - 1:end]).strip()
    if not excerpt:
        raise ValueError('--spec 指定行仅有空行')
    if not safe_text(excerpt):
        raise ValueError('--spec 指定行含疑似凭据')
    return dict(
        ref=f'{rel}:{start}' + (f'-{end}' if end != start else ''),
        path=rel,
        start=start,
        end=end,
        excerpt=excerpt[:160],
        excerpt_hash=digest(excerpt),
    )


def _extract_command_targets(root: Path, command: list[str], repo_files: set[str]) -> list[str]:
    targets: list[str] = []
    for arg in command[1:]:
        if not arg or arg.startswith('-'):
            continue
        # Strip pytest node selector like tests/test_a.py::test_fn
        candidate = arg.split('::', 1)[0].replace('\\', '/').removeprefix('./')
        rel = safe_relative(candidate)
        if not rel or is_sensitive_path(rel):
            continue
        if rel in repo_files:
            targets.append(rel)
            continue
        prefix = rel.rstrip('/') + '/'
        dir_hits = sorted(f for f in repo_files if f.startswith(prefix) and wgraph.is_test_path(f))
        if dir_hits:
            targets.extend(dir_hits[:32])
    return sorted(set(targets))


def run_and_record(
    workspace: str | Path = '.',
    command: list[str] | None = None,
    *,
    name: str | None = None,
    spec_ref: str | None = None,
    timeout: int = 300,
    capture_output: bool = False,
) -> dict:
    """Execute an explicit user-supplied CLI command and persist its covered-file fingerprints."""
    if not isinstance(command, list) or not command or not all(isinstance(c, str) and c for c in command):
        raise ValueError('请提供要执行的验证命令，例如：agentdiff verify -- pytest tests/test_a.py')
    joined = ' '.join(command)
    if not safe_text(joined):
        raise ValueError('验证命令含疑似凭据，拒绝记录')

    snap = wgraph.working_snapshot(workspace)
    root = snap['root']
    spec_info = _read_spec_ref(root, spec_ref) if spec_ref else None
    label = validate_text(name, 120) if name else (spec_info['ref'] if spec_info else joined[:120])

    started = time.time()
    try:
        proc = subprocess.run(
            command,
            cwd=str(root),
            shell=False,
            timeout=timeout,
            stdout=subprocess.PIPE if capture_output else None,
            stderr=subprocess.PIPE if capture_output else None,
        )
        exit_code = proc.returncode
    except subprocess.TimeoutExpired:
        raise ValueError(f'验证命令超时（>{timeout}s）') from None
    except OSError as exc:
        raise ValueError(f'无法启动验证命令：{exc.strerror or exc}') from None
    duration_ms = int((time.time() - started) * 1000)

    # Re-snapshot after execution in case tests generated or touched files.
    after_snap = wgraph.working_snapshot(root)
    graph = wgraph.build_import_graph(root, after_snap)
    cmd_targets = _extract_command_targets(root, command, graph['files'])
    if cmd_targets:
        covered_paths, complete = wgraph.forward_closure(graph, cmd_targets)
    else:
        # Broad command (e.g. bare `pytest`): bind current non-deleted dirty files and their forward closure.
        seeds = [p for p in after_snap['dirty_files'] if p not in set(after_snap['deleted'])]
        covered_paths, complete = wgraph.forward_closure(graph, seeds)
        for rel in seeds:
            if rel in graph['files']:
                covered_paths.add(rel)

    covered_files: dict[str, str] = {}
    for rel in sorted(covered_paths):
        sha = wgraph.file_sha256(root / rel)
        if sha is not None:
            covered_files[rel] = sha
        else:
            complete = False

    record_id = digest([label, command])[:16]
    record = dict(
        id=record_id,
        label=label,
        command=list(command),
        exit_code=exit_code,
        ts=round(time.time(), 3),
        duration_ms=duration_ms,
        head=after_snap['head'],
        branch=after_snap['branch'],
        dirty=after_snap['dirty'],
        targets=cmd_targets,
        covered_files=covered_files,
        coverage_complete=complete,
    )
    if spec_info:
        record['spec'] = spec_info

    records = [r for r in load_records(after_snap['gitdir']) if r.get('id') != record_id]
    records.append(record)
    if len(records) > MAX_RECORDS:
        records = records[-MAX_RECORDS:]
    _save_records(after_snap['gitdir'], records)
    return dict(record, status='fresh' if exit_code == 0 else 'failed')


def evaluate(workspace: str | Path = '.', snap: dict | None = None) -> list[dict]:
    """Evaluate every saved verification record against the live working tree."""
    if snap is None:
        snap = wgraph.working_snapshot(workspace)
    root = snap['root']
    records = load_records(snap['gitdir'])
    evaluated: list[dict] = []
    for rec in records:
        covered = rec.get('covered_files') or {}
        changed: list[str] = []
        for rel, expected_sha in covered.items():
            if not safe_relative(rel) or is_sensitive_path(rel):
                changed.append(rel)
                continue
            current_sha = wgraph.file_sha256(root / rel)
            if current_sha != expected_sha:
                changed.append(rel)
        spec_changed = False
        spec = rec.get('spec')
        if isinstance(spec, dict) and spec.get('ref'):
            try:
                now_spec = _read_spec_ref(root, spec['ref'])
                if now_spec['excerpt_hash'] != spec.get('excerpt_hash'):
                    spec_changed = True
            except ValueError:
                spec_changed = True

        if rec.get('exit_code') != 0:
            status = 'failed'
        elif changed:
            status = 'stale'
        elif spec_changed:
            status = 'spec_changed'
        else:
            status = 'fresh'

        evaluated.append(dict(
            id=rec.get('id', ''),
            label=rec.get('label', ''),
            command=rec.get('command', []),
            exit_code=rec.get('exit_code'),
            ts=rec.get('ts'),
            duration_ms=rec.get('duration_ms'),
            head=rec.get('head', ''),
            branch=rec.get('branch', ''),
            dirty=rec.get('dirty', False),
            targets=rec.get('targets', []),
            covered_count=len(covered),
            coverage_complete=rec.get('coverage_complete', False),
            spec=spec,
            status=status,
            changed_files=sorted(changed),
            spec_changed=spec_changed,
        ))
    order = {'stale': 0, 'spec_changed': 1, 'failed': 2, 'fresh': 3}
    evaluated.sort(key=lambda r: (order.get(r['status'], 9), -(r.get('ts') or 0)))
    return evaluated


def clear(workspace: str | Path = '.', *, record_id: str | None = None) -> dict:
    snap = wgraph.working_snapshot(workspace)
    records = load_records(snap['gitdir'])
    if record_id:
        kept = [r for r in records if r.get('id') != record_id]
        removed = len(records) - len(kept)
    else:
        kept = []
        removed = len(records)
    _save_records(snap['gitdir'], kept)
    return dict(removed=removed, remaining=len(kept))
