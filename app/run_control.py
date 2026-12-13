"""Serialized run control and atomic state projection; facts are recorded as events."""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
from pathlib import Path

from . import events

_GUARD = threading.Lock()
_LOCKS: dict[str, threading.RLock] = {}
_ACTIVE: set[str] = set()


class RunCancelled(RuntimeError):
    pass


class RunBusy(RuntimeError):
    pass


class ExecutionLease:
    """Exclusive run ownership, released on close or automatically on process exit."""
    def __init__(self, key: str, stream):
        self.key, self.stream = key, stream

    def close(self):
        with _GUARD:
            if self.stream is None:
                return
            # Closing releases flock/locking on both platforms. Keep the file:
            # unlinking it would let a third process lock a different inode.
            self.stream.close()
            self.stream = None
            _ACTIVE.discard(self.key)


def acquire_execution(base: str, run_id: str) -> ExecutionLease:
    directory = run_path(base, run_id)
    key = os.path.normcase(str(directory))
    with _GUARD:
        if key in _ACTIVE:
            raise RunBusy('该运行正在执行，不能重复续跑或修订')
        directory.mkdir(parents=True, exist_ok=True)
        stream = (directory / 'execution.lock').open('a+b')
        try:
            if os.fstat(stream.fileno()).st_size == 0:
                stream.write(b'0')
                stream.flush()
            stream.seek(0)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            stream.close()
            raise RunBusy('该运行正在执行，不能重复续跑或修订') from exc
        _ACTIVE.add(key)
        return ExecutionLease(key, stream)


def start_worker(lease: ExecutionLease, target, args):
    def work():
        try:
            target(*args)
        finally:
            lease.close()
    worker = threading.Thread(target=work, daemon=True)
    try:
        worker.start()
    except BaseException:
        lease.close()
        raise


def run_path(base: str, run_id: str) -> Path:
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,160}', run_id):
        raise ValueError('Invalid run id')
    root = Path(base).resolve()
    target = (root / 'runs' / run_id).resolve()
    if not target.is_relative_to(root):
        raise ValueError('Run path escapes data root')
    return target


def lock(base: str, run_id: str):
    key = os.path.normcase(str(run_path(base, run_id)))
    with _GUARD:
        return _LOCKS.setdefault(key, threading.RLock())


def read_state(base: str, run_id: str) -> dict:
    try:
        return json.loads((run_path(base, run_id) / 'state.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def write_state(base: str, run_id: str, payload: dict, *, clear_cancel=False) -> None:
    with lock(base, run_id):
        previous = read_state(base, run_id)
        merged = dict(payload)
        for key in ('cancelled', 'archived'):
            if key not in merged and key in previous:
                merged[key] = previous[key]
        if previous.get('cancelled') and not clear_cancel:
            merged['cancelled'] = True
        if merged.get('cancelled') and merged.get('status') in ('running', 'completed'):
            merged['status'] = 'cancelling'
        path = run_path(base, run_id) / 'state.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(prefix='state.', suffix='.tmp', dir=path.parent)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as stream:
                json.dump(merged, stream, ensure_ascii=False, indent=1)
            # Windows readers may briefly deny FILE_SHARE_DELETE. Keep replacement
            # atomic and retry only that observed sharing conflict, never truncate.
            for attempt in range(8):
                try:
                    os.replace(temporary, path)
                    break
                except PermissionError as exc:
                    if getattr(exc, 'winerror', None) not in (5, 32) or attempt == 7:
                        raise
                    time.sleep(0.01 * (attempt + 1))
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)


def check_cancelled(base: str, run_id: str):
    if read_state(base, run_id).get('cancelled'):
        raise RunCancelled('运行已取消')


def request_cancel(base: str, run_id: str):
    with lock(base, run_id):
        state = read_state(base, run_id)
        if state.get('status') in ('completed', 'failed', 'cancelled'):
            return
        events.emit(base, run_id, 'run.cancel_requested')
        state.update(cancelled=True, status='cancelling')
        write_state(base, run_id, state)


def clear_cancel(base: str, run_id: str):
    with lock(base, run_id):
        state = read_state(base, run_id)
        if state.get('cancelled'):
            state['cancelled'] = False
            write_state(base, run_id, state, clear_cancel=True)
