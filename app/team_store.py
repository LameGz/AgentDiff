"""Per-checkout private plans and an opt-in, portable TEAM/ interchange format."""
from __future__ import annotations

from collections import defaultdict
import heapq
import json
import os
from pathlib import Path
import re
import stat
from tempfile import NamedTemporaryFile

from .handoff_git import _git, _OID
from .handoff_impact import project_tasks
from .core_utils import digest, safe_relative
from .team_updates import MAX_UPDATE_BYTES, parse_update, valid_id, validate_assumptions, validate_text

MAX_EVENTS = 512
PLAN_BYTES = 256 * 1024
BOARD_FILES = ('TEAM/plan.json', 'TEAM/README.md')
NOTES = ('updates', 'audits')
EXCLUDE = ([f':(exclude,literal){name}' for name in BOARD_FILES]
           + [f':(exclude,glob)TEAM/{folder}/*.md' for folder in NOTES])


def metadata(path):
    return path in BOARD_FILES or any(re.fullmatch(f'TEAM/{folder}/[^/]+[.]md', path) for folder in NOTES)


def _regular(path):
    try:
        info = path.lstat()  # Do not follow dangling links or junctions.
    except FileNotFoundError:
        return path
    # Cloud Files placeholders also carry FILE_ATTRIBUTE_REPARSE_POINT. Only
    # symlinks and mount points redirect the path among these known tags.
    tag = getattr(info, 'st_reparse_tag', None)
    if (stat.S_ISLNK(info.st_mode) or tag in (0xA000000C, 0xA0000003)
            or (tag is None and getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)):
        raise ValueError('协作目录和文件不能是链接或联接点')
    return path


def read(path, size):
    if not _regular(path).is_file() or path.stat().st_size > size:
        raise ValueError(f'缺少文件或文件过大，最多 {size} 字节')
    with path.open('rb') as f:
        raw = f.read(size + 1)
    if len(raw) > size:
        raise ValueError('文件过大')
    return raw.decode('utf-8-sig').replace('\r\n', '\n')


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError('JSON 有重复字段')
    return result


def load(path):
    try:
        return json.loads(read(Path(path), PLAN_BYTES), object_pairs_hook=_unique)
    except (json.JSONDecodeError, RecursionError, UnicodeError):
        raise ValueError('计划应为 UTF-8 JSON') from None


def _fields(value, keys):
    if not isinstance(value, dict) or not set(value).issubset(keys):
        raise ValueError(f'请使用团队计划格式，允许的字段为 {", ".join(keys)}')


def _strings(items, limit):
    if not isinstance(items, list):
        raise ValueError('任务需要字符串列表')
    return [validate_text(item, limit) for item in items]


def _topo_sort_tasks(tasks: list[dict]) -> list[dict]:
    """Stably topologically sort tasks so hand-authored plans need not pre-order dependencies."""
    by_id = {}
    order = {}
    for idx, node in enumerate(tasks):
        nid = node['id']
        if nid in by_id:
            raise ValueError('交接计划任务重复、依赖悬空或顺序不合法')
        by_id[nid] = node
        order[nid] = idx
    indegree = {nid: 0 for nid in by_id}
    children: dict[str, list[str]] = defaultdict(list)
    for node in tasks:
        nid = node['id']
        seen_dep: set[str] = set()
        for dep in node['needs']:
            if dep == nid or dep in seen_dep or dep not in by_id:
                raise ValueError('交接计划任务重复、依赖悬空或顺序不合法')
            seen_dep.add(dep)
            children[dep].append(nid)
            indegree[nid] += 1
    heap = [order[nid] for nid, deg in indegree.items() if deg == 0]
    heapq.heapify(heap)
    ordered = []
    while heap:
        idx = heapq.heappop(heap)
        node = tasks[idx]
        ordered.append(node)
        for child in children[node['id']]:
            indegree[child] -= 1
            if indegree[child] == 0:
                heapq.heappush(heap, order[child])
    if len(ordered) != len(tasks):
        raise ValueError('交接计划任务重复、依赖悬空或顺序不合法')
    return ordered


def normalize(data, base=None):
    _fields(data, ('goal', 'decisions', 'tasks', 'base'))
    base = base or data.get('base')
    if not isinstance(base, str) or not _OID.fullmatch(base):
        raise ValueError('需要完整的 Git 基线提交 ID')
    tasks = data.get('tasks')
    if not isinstance(tasks, list) or not 1 <= len(tasks) <= 96:
        raise ValueError('需要 1–96 个任务')
    plan = dict(goal=validate_text(data.get('goal'), 500), base=base,
                decisions=validate_assumptions(data.get('decisions', {})), tasks=[])
    for node in tasks:
        _fields(node, ('id', 'task', 'owner', 'needs', 'assumptions', 'skills', 'acceptance', 'contract'))
        raw = node.get('contract', {})
        _fields(raw, ('read_paths', 'write_paths'))
        contract = {}
        for key in ('read_paths', 'write_paths'):
            paths = _strings(raw.get(key, []), 300)
            if any(safe_relative(p) != p or metadata(p) or p.casefold().split('/')[0] == '.git'
                   for p in paths):
                raise ValueError('需提供仓库内的代码相对路径')
            contract[key] = paths
        owner = node.get('owner', '')
        plan['tasks'].append(dict(
            id=validate_text(node.get('id'), 40), task=validate_text(node.get('task'), 1000),
            owner=validate_text(owner, 80) if owner != '' else '',
            needs=_strings(node.get('needs', []), 40), skills=_strings(node.get('skills', []), 80),
            acceptance=_strings(node.get('acceptance', []), 400), contract=contract,
            assumptions=validate_assumptions(node.get('assumptions', {}))))
    plan['tasks'] = _topo_sort_tasks(plan['tasks'])
    project_tasks(plan, digest(base), discover=True)
    return plan


class Checkout:
    def __init__(self, workspace):
        cwd = Path(workspace).resolve()
        self.root = Path(os.fsdecode(_git(cwd, 'rev-parse', '--show-toplevel').rstrip(b'\r\n'))).resolve()
        self.head = _git(self.root, 'rev-parse', '--verify', 'HEAD').strip().decode('ascii')

    def location(self, mode):
        if mode == 'shared':
            return _regular(self.root / 'TEAM')
        if mode != 'local':
            raise ValueError('需要 local 或 shared')
        gitdir = Path(os.fsdecode(_git(self.root, 'rev-parse', '--absolute-git-dir').rstrip(b'\r\n')))
        current = _regular(_regular(gitdir / 'agentdiff') / 'team')
        if current.exists():
            return current
        legacy = _regular(_regular(gitdir / 'agent-tree') / 'team')
        return legacy if legacy.exists() else current

    def dirty(self):
        if _git(self.root, 'status', '--porcelain=v1', '-z', '--no-renames', '--untracked-files=normal',
                '--ignore-submodules=none', '--', '.', *EXCLUDE):
            return True
        entries = _git(self.root, 'ls-files', '-v', '-z', '--', '.', *EXCLUDE)
        return bool(re.search(rb'(?:^|\x00)[Sa-z] ', entries))


def load_events(folder):
    updates = _regular(folder / 'updates')
    if not updates.exists():
        return {}
    events, seen = {}, set()
    for path in updates.iterdir():
        name = path.stem
        if (path.suffix != '.md' or not valid_id(name) or name.casefold() in seen
                or len(events) >= MAX_EVENTS):
            raise ValueError('updates 仅允许至多 512 份名称唯一的 ID.md')
        seen.add(name.casefold())
        try:
            events[name] = parse_update(read(path, MAX_UPDATE_BYTES))
        except ValueError as exc:
            raise ValueError(f'{name}.md 更新无效，{exc}') from None
    return events


def save_update(folder, ident, text):
    updates = _regular(folder / 'updates')
    updates.mkdir(exist_ok=True)
    with (updates / (ident + '.md')).open('x', encoding='utf-8', newline='\n') as file:
        file.write(text)


def snapshot(text):
    return f'<!-- agentdiff generated {digest(text)} -->\n{text}'


def refresh_snapshot(folder, text):
    path = _regular(folder / 'README.md')
    if path.exists():
        current = read(path, 8 * 1024 * 1024)
        expected = snapshot(current.partition('\n')[2])
        if current not in (expected, expected.replace('agentdiff generated', 'agent-tree generated', 1)):
            raise ValueError('TEAM/README.md 含手动修改，请先保留改动再重新生成')
    with NamedTemporaryFile(mode='w', encoding='utf-8', newline='\n', dir=folder, delete=False) as f:
        temp = Path(f.name)
        f.write(snapshot(text))
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def save_plan(folder, plan):
    """Atomically write a validated plan.json back into an existing team folder."""
    path = _regular(folder / 'plan.json')
    if not path.is_file():
        raise ValueError('找不到计划文件 plan.json')
    data = json.dumps(plan, ensure_ascii=False, indent=2) + '\n'
    if len(data.encode('utf-8')) > PLAN_BYTES:
        raise ValueError('计划超过 256 KiB')
    with NamedTemporaryFile(mode='w', encoding='utf-8', newline='\n', dir=folder, delete=False) as f:
        temp = Path(f.name)
        f.write(data)
    try:
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def create(folder, plan, text=None):
    data = json.dumps(plan, ensure_ascii=False, indent=2) + '\n'
    if len(data.encode()) > PLAN_BYTES:
        raise ValueError('计划超过 256 KiB')
    try:
        folder.mkdir(parents=True)
    except FileExistsError:
        raise ValueError('目标已存在，不覆盖已有目录。请先运行 team brief') from None
    (folder / 'plan.json').write_text(data, encoding='utf-8', newline='\n')
    if text is not None:
        (folder / 'updates').mkdir()
        refresh_snapshot(folder, text)
