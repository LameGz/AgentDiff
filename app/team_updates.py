"""Handwritten and CLI-created team updates share one Markdown format.

Each file names its direct predecessors. Files are unordered, so concurrent
updates stay visible until a later event explicitly names both predecessors.
"""
from __future__ import annotations

import re
import unicodedata
from graphlib import CycleError, TopologicalSorter

from .core_utils import safe_text as _safe_text


MAX_UPDATE_BYTES = 16 * 1024
_ID = re.compile(r'[A-Za-z0-9_-]{1,64}')
_REQUIRED = {'task', 'by', 'state', 'after'}
_OPTIONAL = {'at', 'basis', 'evidence'}
_STATES = {'open', 'doing', 'blocked', 'submitted', 'accepted'}


def valid_id(name) -> bool:
    """Check the filename stem. The virtual root never has a file."""
    return (isinstance(name, str) and name != 'start'
            and bool(_ID.fullmatch(name)) and _safe_text(name))


def _check_chars(text: str) -> None:
    if any(unicodedata.category(c) in {'Cc', 'Cf', 'Cs', 'Zl', 'Zp'} for c in text):
        raise ValueError('团队更新不能含控制字符或隐藏换行')


def validate_text(value: str, limit: int = 200) -> str:
    """Validate a single non-empty field without echoing its contents."""
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f'团队更新字段须为 1–{limit} 个字符')
    _check_chars(value)
    if not _safe_text(value):
        raise ValueError('团队更新含疑似凭据')
    return value.strip()


def _check_size(text: str) -> None:
    if len(text) > MAX_UPDATE_BYTES or len(text.encode('utf-8')) > MAX_UPDATE_BYTES:
        raise ValueError('团队更新不能超过 16 KiB')


def validate_assumptions(value: dict) -> dict:
    """Use identical claim names and values in the plan and updates."""
    if not isinstance(value, dict):
        raise ValueError('assumptions 须为键值对')
    confirmed = {}
    for raw_key, raw_value in value.items():
        key = validate_text(raw_key, 64)
        if key in confirmed or re.search(r'[\s=]', key):
            raise ValueError('assume 名称重复或格式无效')
        item = validate_text(raw_value)
        if not _safe_text(f'{key}={item}'):
            raise ValueError('assume 含疑似凭据')
        confirmed[key] = item
    return confirmed


def _normalize(event: dict) -> dict:
    if (not isinstance(event, dict) or not (_REQUIRED | {'note'}) <= event.keys()
            or event.keys() - _REQUIRED - _OPTIONAL - {'note', 'assumptions'}):
        raise ValueError('团队更新缺少必要字段或含未知字段')
    task = validate_text(event['task'], 64)
    if not _ID.fullmatch(task):
        raise ValueError('团队更新的 task 无效')
    author = validate_text(event['by'], 80)
    state = validate_text(event['state'])
    if state not in _STATES:
        raise ValueError('团队更新的 state 无效')
    after = event['after']
    if (not isinstance(after, list) or not all(valid_id(i) for i in after)
            or len(set(after)) != len(after)):
        raise ValueError('after 须为 start 或不重复的事件 ID 列表')
    if state in {'submitted', 'accepted'}:
        if len(after) > 1:
            raise ValueError('并发更新须先用 open、doing 或 blocked 确认分歧')
        if 'evidence' not in event:
            raise ValueError('提交与验收须附 evidence')
    if state == 'accepted' and ('at' not in event or len(after) != 1):
        raise ValueError('验收须指定 at 和一条待验收的更新')

    confirmed = validate_assumptions(event.get('assumptions', {}))
    note = event['note']
    if not isinstance(note, str) or not note.strip() or len(note) > 2000:
        raise ValueError('更新正文须为 1–2000 个字符')
    note = note.replace('\r\n', '\n')
    _check_chars(note.replace('\n', ''))
    if not _safe_text(note):
        raise ValueError('更新正文含疑似凭据')
    result = {'task': task, 'by': author, 'state': state, 'after': list(after),
              'assumptions': confirmed, 'note': note.strip()}
    if 'at' in event:
        commit = validate_text(event['at'], 64)
        if not re.fullmatch(r'[0-9a-fA-F]{40}(?:[0-9a-fA-F]{24})?', commit):
            raise ValueError('at 须为完整的 40 或 64 位 Git 提交 ID')
        result['at'] = commit.lower()
    if 'basis' in event:
        basis = validate_text(event['basis'], 64)
        if not re.fullmatch(r'[0-9a-f]{64}', basis):
            raise ValueError('basis 须为 64 位小写十六进制计划指纹')
        result['basis'] = basis
    if 'evidence' in event:
        result['evidence'] = validate_text(event['evidence'], 500)
    _check_size(_render(result))
    return result


def parse_update(text: str) -> dict:
    """Parse one Markdown file. Only the first paragraph is metadata."""
    if not isinstance(text, str):
        raise ValueError('团队更新须为文本')
    _check_size(text)
    text = text.replace('\r\n', '\n')
    _check_chars(text.replace('\n', ''))
    headers, sep, note = text.partition('\n\n')
    if not sep:
        raise ValueError('头部和正文之间须留一个空行')
    event = {'assumptions': {}, 'note': note.strip()}
    for line in headers.split('\n'):
        field, colon, value = line.partition(':')
        field, value = field.strip(), value.strip()
        if not colon or field in event or field not in _REQUIRED | _OPTIONAL | {'assume'}:
            raise ValueError('团队更新头部字段重复或无效')
        if field == 'assume':
            key, equals, item = value.partition('=')
            key = key.strip()
            if not equals or key in event['assumptions']:
                raise ValueError('assume 须为不重复的 key=value')
            event['assumptions'][key] = item.strip()
        elif field == 'after':
            event[field] = [] if value == 'start' else [i.strip() for i in value.split(',')]
        else:
            event[field] = value
    return _normalize(event)


def _render(event: dict) -> str:
    lines = [f'{field}: {event[field]}' for field in ('task', 'by', 'state')]
    lines.append('after: ' + (', '.join(event['after']) or 'start'))
    lines.extend(f'{k}: {event[k]}' for k in ('at', 'basis', 'evidence') if k in event)
    lines.extend(f'assume: {k}={v}' for k, v in sorted(event['assumptions'].items()))
    return '\n'.join([*lines, '', event['note'], ''])


def format_update(event: dict) -> str:
    """Serialize an event into a standalone Markdown file."""
    return _render(_normalize(event))


def reduce_updates(events: dict[str, dict], task_ids: set[str]) -> dict[str, list[str]]:
    """Return all tips per task. An unresolved fork never silently picks a winner."""
    if not isinstance(events, dict) or not all(valid_id(name) for name in events):
        raise ValueError('团队更新的事件 ID 无效')
    updates = {name: _normalize(event) for name, event in events.items()}
    tips = {task: set() for task in sorted(task_ids)}
    graph = TopologicalSorter()
    for name, update in updates.items():
        task = update['task']
        if task not in tips:
            raise ValueError('团队更新引用了未知任务')
        tips[task].add(name)
        graph.add(name, *update['after'])
    for update in updates.values():
        task = update['task']
        for parent_id in update['after']:
            parent = updates.get(parent_id)
            if not parent or parent['task'] != task:
                raise ValueError('after 引用不存在或属于其他任务')
            if update['state'] == 'accepted':
                if parent['state'] != 'submitted' or parent['by'].casefold() == update['by'].casefold():
                    raise ValueError('验收须由其他人复核一条 submitted 更新')
            tips[task].discard(parent_id)
    try:
        graph.prepare()
    except CycleError:
        raise ValueError('团队更新存在循环引用') from None
    return {task: sorted(ids) for task, ids in tips.items()}
