"""Local Git snapshots and conservative, repository-relative handoff diffs."""
from __future__ import annotations

from contextlib import nullcontext
from io import BytesIO
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading

from .project_check_registry import safe_relative


_OID = re.compile('[0-9a-f]{40}|[0-9a-f]{64}')
_MAX_PATHS = 4096
_MAX_TREE_ENTRIES = 50_000
_MAX_TREE_BYTES = 16 * 1024 * 1024
_MAX_BLOBS = 256
_MAX_BLOB_BYTES = 256 * 1024
_MAX_BATCH_BYTES = 4 * 1024 * 1024


def _git_env():
    env = {k: v for k, v in os.environ.items() if k not in (
        'GIT_DIR', 'GIT_WORK_TREE', 'GIT_COMMON_DIR', 'GIT_INDEX_FILE', 'GIT_OBJECT_DIRECTORY')}
    # Partial clones must report missing objects, even on Git versions without no-lazy-fetch.
    env.update(GIT_NO_LAZY_FETCH='1', GIT_ALLOW_PROTOCOL='', GIT_NO_REPLACE_OBJECTS='1')
    return env


def _command(path: Path, *args: str):
    return ['git', '--no-optional-locks', '-C', str(path), '-c', 'core.fsmonitor=false', *args]


def _run(path: Path, *args: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            _command(path, *args), env=_git_env(),
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=15)
    except (subprocess.SubprocessError, OSError):
        raise ValueError('无法读取本地 Git 仓库') from None


def _git(path: Path, *args: str) -> bytes:
    result = _run(path, *args)
    if result.returncode:
        raise ValueError('需要可读取的 Git 工作区、origin 和已提交的本地分支')
    return result.stdout


def _snapshot_git(root: Path, *args: str, limit: int, requests: bytes = b'') -> bytes:
    """Bound Git's output during the read, even for incorrect size metadata."""
    try:
        # Feed only object IDs through a temporary handle to avoid blocking on
        # small stdin pipes while Git waits for us to consume a large blob.
        with tempfile.TemporaryFile() if requests else nullcontext(subprocess.DEVNULL) as source:
            if requests:
                source.write(requests)
                source.seek(0)
            with subprocess.Popen(_command(root, *args), env=_git_env(), stdin=source,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
                timer = threading.Timer(15, proc.kill)
                timer.start()
                try:
                    raw = proc.stdout.read(limit + 1)
                    if len(raw) > limit:
                        # A batch over its declared size implies wrong object metadata.
                        raise ValueError('snapshot_unavailable' if requests else 'snapshot_limit')
                    if proc.wait():
                        raise ValueError('snapshot_unavailable')
                    return raw
                finally:
                    timer.cancel()
                    if proc.poll() is None:
                        proc.kill()
    except (subprocess.SubprocessError, OSError):
        raise ValueError('snapshot_unavailable') from None


def tree_blobs(root: Path, head: str) -> dict[str, tuple[str, int]]:
    """Index regular files in a committed tree without reading the checkout."""
    try:
        if (not isinstance(head, str) or not _OID.fullmatch(head)
                or _git(root, 'rev-list', '--no-walk', head, '--').strip() != head.encode()):
            raise ValueError
    except ValueError:
        raise ValueError('history_unavailable') from None
    raw = _snapshot_git(root, 'ls-tree', '-r', '-l', '-z', '--full-tree', head, '--',
                        limit=_MAX_TREE_BYTES)
    if raw and not raw.endswith(b'\0'):
        raise ValueError('snapshot_unavailable')
    if raw.count(b'\0') > _MAX_TREE_ENTRIES:
        raise ValueError('snapshot_limit')
    files = {}
    for item in raw.split(b'\0')[:-1]:
        header, sep, name = item.partition(b'\t')
        fields = header.split()
        if not sep or len(fields) != 4:
            raise ValueError('snapshot_unavailable')
        mode, kind, oid, size = fields
        if mode not in (b'100644', b'100755'):  # symlinks and gitlinks
            continue
        if (kind != b'blob' or not re.fullmatch(rb'[0-9a-f]{40}|[0-9a-f]{64}', oid)
                or not size.isdigit() or len(size) > 20):
            raise ValueError('snapshot_unavailable')
        try:
            path = name.decode('utf-8')
        except UnicodeDecodeError:
            continue
        if safe_relative(path) == path:
            files[path] = (oid.decode('ascii'), int(size))
    return files


def read_blobs(root: Path, blobs: dict[str, tuple[str, int]]) -> dict[str, bytes]:
    """Read a bounded selection with one cat-file process and verify every response."""
    if not isinstance(blobs, dict):
        raise ValueError('snapshot_unavailable')
    if len(blobs) > _MAX_BLOBS:
        raise ValueError('snapshot_limit')
    if not blobs:
        return {}
    total = 0
    for path, entry in blobs.items():
        if (not isinstance(path, str) or safe_relative(path) != path
                or not isinstance(entry, tuple) or len(entry) != 2):
            raise ValueError('snapshot_unavailable')
        oid, size = entry
        if (not isinstance(oid, str) or not _OID.fullmatch(oid)
                or type(size) is not int or size < 0):
            raise ValueError('snapshot_unavailable')
        total += size
        if size > _MAX_BLOB_BYTES or total > _MAX_BATCH_BYTES:
            raise ValueError('snapshot_limit')
    requests = ''.join(oid + '\n' for oid, _ in blobs.values()).encode('ascii')
    stream = BytesIO(_snapshot_git(root, 'cat-file', '--batch', requests=requests,
                                   limit=total + 128 * len(blobs)))
    result = {}
    for path, (oid, size) in blobs.items():
        if stream.readline() != f'{oid} blob {size}\n'.encode('ascii'):
            raise ValueError('snapshot_unavailable')
        result[path] = stream.read(size)
        if stream.read(1) != b'\n':
            raise ValueError('snapshot_unavailable')
    if stream.read(1):
        raise ValueError('snapshot_unavailable')
    return result


def _paths(raw: bytes) -> list[str]:
    if not raw:
        return []
    if not raw.endswith(b'\0') or raw.count(b'\0') > 2 * _MAX_PATHS or len(raw) > 4 * 1024 * 1024:
        raise ValueError('diff_unavailable')
    # --raw -z --no-renames yields one header and one name per delta.
    # A gitlink gives us no list of the changed paths inside a submodule.
    records = raw[:-1].split(b'\0')
    if len(records) % 2:
        raise ValueError('diff_unavailable')
    for header in records[::2]:
        if not re.fullmatch(rb':[0-7]{6} [0-7]{6} [0-9a-f]+ [0-9a-f]+ [ADMT]', header):
            raise ValueError('diff_unavailable')
        if b'160000' in header[:14]:
            raise ValueError('diff_unavailable')
    try:
        paths = [name.decode('utf-8') for name in records[1::2]]
    except UnicodeDecodeError:
        raise ValueError('diff_unavailable') from None
    if any(safe_relative(name) != name for name in paths):
        raise ValueError('diff_unavailable')
    return sorted(set(paths))


def changed_paths(root: Path, before: str, after: str) -> list[str]:
    """Compare committed endpoints only. Unavailable or divergent history requires review."""
    if not all(isinstance(oid, str) and _OID.fullmatch(oid) for oid in (before, after)):
        raise ValueError('history_unavailable')
    try:
        # Reject missing objects, abbreviations in SHA-256 repos and tags that peel to commits.
        ids = _git(root, 'rev-list', '--no-walk', before, after, '--').decode('ascii').splitlines()
        if set(ids) != {before, after}:
            raise ValueError
        if before == after:
            return []
        status = _run(root, 'merge-base', '--is-ancestor', before, after).returncode
        # A shallow boundary can hide a real ancestor, so it cannot prove divergence.
        diverged = status == 1 and _git(root, 'rev-parse', '--is-shallow-repository').strip() == b'false'
    except ValueError:
        raise ValueError('history_unavailable') from None
    if status:
        raise ValueError('history_diverged' if diverged else 'history_unavailable')
    try:
        # With rename detection off, the old name is a deletion and the new name an addition.
        raw = _git(root, 'diff', '--no-ext-diff', '--no-textconv', '--no-renames', '--no-relative',
                   '--ignore-submodules=none', '--raw', '-z', before, after, '--')
    except ValueError:
        raise ValueError('diff_unavailable') from None
    return _paths(raw)
