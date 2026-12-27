"""Portable, task-scoped, immutable handoff events. Never push Git or invoke an agent."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import tempfile
import time
from urllib.parse import urlsplit

from .env import setting

from . import handoff_discovery, handoff_impact, paths
from .core_utils import digest, safe_text as _safe_text
from .handoff_git import _git, changed_paths


_ID = re.compile(r'[0-9a-f]{64}')
_FIELDS = ('done', 'next', 'decision', 'blocker')


def _origin(value: str) -> str:
    """Only conventional SSH and HTTPS URLs share a key. Do not persist credentials."""
    if os.path.isabs(value):
        return 'local:' + os.path.normcase(os.path.realpath(value))
    scp = '://' not in value and re.fullmatch(r'((?:[^@/]+@)?[^/:]+):([^/].*)', value)
    if scp:
        value = 'ssh://' + scp[1] + '/' + scp[2]
    url = urlsplit(value)
    if url.scheme not in ('ssh', 'https', 'http', 'git') or not url.hostname:
        raise ValueError('origin 需要 Git 网络地址或绝对路径')
    repo = url.path.strip('/').removesuffix('.git')
    if not repo or url.query or url.fragment:
        raise ValueError('origin 仓库路径无效或含有额外参数')
    host = url.hostname if url.port is None else f'{url.hostname}:{url.port}'
    # scp-style paths on a personal SSH account are relative to that user's home.
    # Only the shared Git service account has the usual HTTPS namespace.
    if url.scheme == 'ssh' and url.username != 'git':
        return 'ssh:' + digest([url.username, host, repo, bool(scp)])
    return f'git:{host}/{repo}'


def _snapshot(workspace, task):
    if not isinstance(task, str) or not re.fullmatch(r'[\w-][\w.-]{0,79}', task):
        raise ValueError('task 需要 1–80 位字母、数字、下划线、点或短划线，首字符不能为点')
    path = Path(workspace).resolve()
    root = Path(os.fsdecode(_git(path, 'rev-parse', '--show-toplevel').rstrip(b'\r\n'))).resolve()
    # Require a repository-local remote. Git resolves insteadOf and fetches from
    # the first URL, whereas config --get returns the last, unexpanded value.
    _git(root, 'config', '--local', '--get', 'remote.origin.url')
    origin = _origin(os.fsdecode(_git(root, 'remote', 'get-url', 'origin').rstrip(b'\r\n')))
    lines = _git(root, 'status', '--porcelain=v2', '--branch', '--no-ahead-behind',
                 '-z', '--untracked-files=normal', '--ignore-submodules=none').split(b'\0')
    # With -z a rename has a second record containing the old name verbatim.
    # Only the leading records can be headers, even if a filename starts with "# ".
    headers, dirty = {}, False
    for line in lines:
        if not line.startswith(b'# '):
            dirty = bool(line)
            break
        key, _, value = line[2:].partition(b' ')
        headers[key] = value
    head = headers.get(b'branch.oid', b'').decode('ascii')
    branch = os.fsdecode(headers.get(b'branch.head', b''))
    if not re.fullmatch('[0-9a-f]{40}|[0-9a-f]{64}', head) or branch in ('', '(detached)'):
        raise ValueError('交接需要有提交的具名分支')
    if not dirty:
        # A clean status can hide edits to assume-unchanged (lowercase)
        # and skip-worktree (S) entries. Do not change the user's index.
        entries = _git(root, 'ls-files', '-v', '-z')
        dirty = bool(re.search(rb'(?:^|\x00)[Sa-z] ', entries))
    return root, digest([origin, branch, task]), head, dirty


def _notes(fields):
    if not isinstance(fields, dict) or set(fields) - set(_FIELDS):
        raise ValueError('交接字段不受支持')
    notes = {}
    for key in _FIELDS:
        if key not in fields and key in ('decision', 'blocker'):
            continue
        value = fields.get(key)
        if not isinstance(value, str) or not value.strip() or len(value) > 2000 or not _safe_text(value):
            raise ValueError(f'{key} 需要非空、无敏感内容的文本，最长 2000 字符')
        notes[key] = value.strip()
    return notes


def _storage_path(resolved: Path) -> Path:
    """Use the same absolute spelling for the containment check and deep event paths."""
    if os.name != 'nt':
        return resolved
    name = str(resolved)
    if name.startswith('\\\\?\\'):
        return resolved
    if name.startswith('\\\\'):
        return Path('\\\\?\\UNC\\' + name[2:])
    return Path('\\\\?\\' + name)


def _plain_path(path: Path):
    if path.resolve() != path or path.is_symlink():
        raise ValueError('交接目录中不能使用链接')
    return path


def _tips(base, scope):
    """Read one complete event per version. An incomplete replica must not select an older tip."""
    runs = _plain_path(base / 'runs')
    if not runs.exists():
        return {}
    packets, referenced = {}, set()
    for folder in runs.iterdir():
        ident = folder.name
        if not _ID.fullmatch(ident):
            raise ValueError('发现异常交接版本目录，请检查同步冲突')
        file = _plain_path(_plain_path(folder) / 'events.jsonl')
        if not file.is_file() or file.stat().st_size > 1024 * 1024:
            raise ValueError('交接版本不完整，请等待同步')
        # The normal replay path skips broken lines, which would mask incomplete transfers.
        try:
            event = json.loads(file.read_text(encoding='utf-8'))
        except (UnicodeError, ValueError, RecursionError) as exc:
            raise ValueError('交接版本无法读取，请检查同步') from exc
        packet = event.get('packet') if isinstance(event, dict) else None
        version = packet.get('version') if isinstance(packet, dict) else None
        keys = {'scope', 'head', 'dirty', 'parents', 'version', 'notes'}
        if version in (2, 3):
            keys.add('graph')
        if version == 3:
            keys.add('project')
        if (not isinstance(packet, dict) or event.get('type') != 'handoff.saved'
                or event.get('run_id') != ident or digest(packet) != ident
                or packet.get('scope') != scope or type(version) is not int or version not in (1, 2, 3)
                or set(packet) != keys or (version == 1 and file.stat().st_size > 65536)
                or type(packet['dirty']) is not bool or not isinstance(packet['head'], str)
                or not re.fullmatch('[0-9a-f]{40}|[0-9a-f]{64}', packet['head'])
                or not isinstance(packet['parents'], list)
                or not all(isinstance(p, str) and _ID.fullmatch(p) for p in packet['parents'])
                or _notes(packet['notes']) != packet['notes']):
            raise ValueError('交接记录的内容、范围或版本不匹配')
        if version == 3 and (not isinstance(packet['project'], str) or not _ID.fullmatch(packet['project'])):
            raise ValueError('交接项目目录摘要无效')
        if version in (2, 3):
            handoff_impact.validate_graph(packet['graph'], discover=version == 3)
        packets[ident] = packet
        referenced.update(packet['parents'])
    if referenced - packets.keys():
        raise ValueError('缺少交接历史，请先完成同步')
    return {i: packets[i] for i in sorted(packets.keys() - referenced)}


def _publish(base, packet):
    ident = digest(packet)
    runs = _plain_path(base / 'runs')
    runs.mkdir(parents=True, exist_ok=True)
    # The exchange transports immutable event directories, never a shared mutable latest pointer.
    with tempfile.TemporaryDirectory(dir=base, prefix='.pending-') as staging:
        staged = Path(staging) / 'runs' / ident
        staged.mkdir(parents=True, exist_ok=True)
        record = {'packet': packet, 'ts': round(time.time(), 3), 'run_id': ident,
                  'seq': 1, 'type': 'handoff.saved'}
        (staged / 'events.jsonl').write_text(
            json.dumps(record, ensure_ascii=False) + '\n', encoding='utf-8', newline='\n')
        try:
            staged.rename(runs / ident)
        except OSError:
            # Two identical concurrent writes have the same content ID.
            if _tips(base, packet['scope']).get(ident) != packet:
                raise
    return ident


def _impact(root, packet, head, reasons, inspect):
    # No source or diff text in results. Only local CLI inspection may see file names.
    if reasons != ['head_changed']:
        return dict(status='unavailable', reason=reasons[0])
    try:
        changes = changed_paths(root, packet['head'], head)
    except ValueError as exc:
        return dict(status='unavailable', reason=str(exc))
    if packet['version'] == 3:
        return handoff_discovery.review(root, packet, head, changes, inspect)
    return handoff_impact.analyze(packet['graph'], packet['scope'], changes)


def handoff(workspace, action, task, *, after=None, inspect=False, plan=None,
            declared_only=False, **fields):
    root, scope, head, dirty = _snapshot(workspace, task)
    prefix = Path(workspace).resolve().relative_to(root)
    key = handoff_discovery.directory_key(scope, prefix.as_posix())
    if declared_only and (not plan or action != 'save'):
        raise ValueError('--declared-only 需配合 save --plan 使用')
    if action == 'discover':
        if not plan or fields or after is not None or inspect:
            raise ValueError('discover 需要 --plan，仅能通过本地 CLI 预览')
        graph = handoff_impact.load_plan(plan, scope, prefix, discover=True)
        scan = handoff_discovery.scan(root, head, graph, scope, key)
        return dict(scan.preview(graph, prefix.as_posix()), head=head, dirty=dirty)
    exchange = Path(setting('HANDOFF_DIR') or
                    Path(paths.user_home()) / 'handoffs').expanduser().resolve()
    exchange = _storage_path(exchange)
    if exchange.is_relative_to(_storage_path(root)):
        raise ValueError('请将 AGENTDIFF_HANDOFF_DIR 放在工作区以外的私有目录')
    # Keep Windows paths short. The full scope digest is always verified inside each event.
    base = _plain_path(exchange / scope[:32])
    tips = _tips(base, scope)
    # The repository root can review all its tasks. A sibling subproject must
    # not see notes or version IDs, even through --inspect or a conflict.
    if prefix.parts and any(tip.get('project', key) != key for tip in tips.values()):
        if action == 'save':
            raise ValueError('交接已绑定其他子项目，请使用原工作区或独立任务名')
        tips = {}
    heads = list(tips)
    if action == 'save':
        if inspect or (after is not None and (not isinstance(after, list)
                       or not all(isinstance(p, str) for p in after))):
            raise ValueError('save 只接受交接内容和 after 列表')
        if sorted(after or []) != heads:
            raise ValueError('交接版本已变化，请先 resume，核对后用 --after 指明全部当前版本')
        packet = dict(version=1, scope=scope, head=head, dirty=dirty, parents=heads, notes=_notes(fields))
        graph = project = None
        if plan is not None:
            graph = handoff_impact.load_plan(plan, scope, prefix, discover=not declared_only)
            if not declared_only:
                project = key
        elif tips:
            graph = tips[heads[0]].get('graph')
            project = tips[heads[0]].get('project')
            if any(tip.get('graph') != graph or tip.get('project') != project for tip in tips.values()):
                raise ValueError('交接绑定了不同计划，请用 --plan 指明合并后的任务计划')
        if graph is not None:
            packet.update(version=2, graph=graph)
        if project is not None:
            packet.update(version=3, project=project)
            discovery = handoff_discovery.scan(root, head, graph, scope, project).summary()
        ident = _publish(base, packet)
        saved = dict(status='saved', id=ident, scope=scope, head=head, dirty=dirty)
        if graph is not None:
            saved['task_count'] = len(graph)
        if project is not None:
            saved['discovery'] = discovery
        return saved
    if action != 'resume' or fields or after is not None or plan is not None:
        raise ValueError('resume 只接受项目和任务')
    result = dict(scope=scope, heads=heads, head=head, dirty=dirty)
    if not tips:
        return dict(result, status='missing')
    if len(tips) > 1:
        result.update(status='conflict')
    else:
        packet = tips[heads[0]]
        reasons = [why for flag, why in ((packet['dirty'], 'source_dirty'), (dirty, 'target_dirty'),
                                        (packet['head'] != head, 'head_changed')) if flag]
        if not reasons:
            return dict(result, status='ready', notes=packet['notes'])
        result.update(status='review', reasons=reasons, source_head=packet['head'])
        if 'graph' in packet:
            result['impact'] = _impact(root, packet, head, reasons, inspect)
    if inspect:
        result['candidates'] = {ident: {k: v for k, v in tip.items() if k not in ('graph', 'project')}
                                for ident, tip in tips.items()}
    return result
