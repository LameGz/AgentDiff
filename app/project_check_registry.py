"""Caller-owned checks and frozen source hashes. Plans can only reference IDs."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re

from .exec_risk import assess_exec_risk
from .project_planning import _safe_rel


def safe_relative(value):
    if not isinstance(value, str) or ':' in value or any(ord(c) < 32 for c in value):
        return None
    return _safe_rel(value)


def safe_path(workspace, relative, allow_root=False):
    if relative == '.' and allow_root:
        return os.path.realpath(workspace)
    clean = safe_relative(relative)
    if clean is None:
        raise ValueError(f'path: unsafe relative path {relative!r}')
    root = os.path.realpath(workspace)
    target = os.path.realpath(os.path.join(root, clean))
    try:
        contained = os.path.commonpath([root, target]) == root
    except ValueError:
        contained = False
    if not contained:
        raise ValueError(f'path escapes workspace: {relative}')
    return target


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':')).encode()).hexdigest()


def validate_registry(raw):
    from .project_store import _validate_test_commands
    if not isinstance(raw, dict) or set(raw) - {'checks', 'context_refs', 'limits', 'version'}:
        raise ValueError('acceptance_registry: invalid object or fields')
    checks = raw.get('checks', {})
    if not isinstance(checks, dict) or len(checks) > 64:
        raise ValueError('acceptance_registry.checks: at most 64 checks')
    out = {}
    for ident, check in checks.items():
        where = f'acceptance_registry.checks.{ident}'
        if not isinstance(ident, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', ident):
            raise ValueError(f'{where}: invalid check_id')
        if not isinstance(check, dict) or set(check) - {'argv', 'cwd', 'timeout', 'scope', 'check_version', 'trusted_paths'}:
            raise ValueError(f'{where}: invalid check object')
        argv = _validate_test_commands([check.get('argv')])[0]
        if assess_exec_risk(' '.join(argv))[0] == 'blocked':
            raise ValueError(f'{where}.argv: deterministic risk gate blocked')
        cwd = check.get('cwd', '.')
        if cwd != '.' and safe_relative(cwd) is None:
            raise ValueError(f'{where}.cwd: unsafe path')
        timeout = check.get('timeout', 120)
        if type(timeout) is not int or not 1 <= timeout <= 120:
            raise ValueError(f'{where}.timeout: expected integer 1..120')
        if check.get('scope') not in ('node', 'integration'):
            raise ValueError(f'{where}.scope: expected node or integration')
        version = check.get('check_version')
        if not isinstance(version, str) or not version.strip() or len(version) > 80:
            raise ValueError(f'{where}.check_version: required')
        paths = check.get('trusted_paths', [])
        if not isinstance(paths, list) or len(paths) > 32 or any(safe_relative(p) is None for p in paths):
            raise ValueError(f'{where}.trusted_paths: invalid paths')
        out[ident] = {'argv': argv, 'cwd': cwd, 'timeout': timeout, 'scope': check['scope'],
                      'check_version': version, 'trusted_paths': list(paths)}
    refs = raw.get('context_refs', {})
    if not isinstance(refs, dict) or len(refs) > 64 or any(
        not isinstance(k, str) or len(k) > 200 or not isinstance(v, str) or not v.strip() or len(v) > 2000
        for k, v in refs.items()):
        raise ValueError('acceptance_registry.context_refs: invalid verified references')
    limits = raw.get('limits', {})
    if not isinstance(limits, dict) or set(limits) - {'max_workers', 'max_depth'}:
        raise ValueError('acceptance_registry.limits: invalid limits')
    for key, maximum in (('max_workers', 96), ('max_depth', 4)):
        if key in limits and (type(limits[key]) is not int or not 1 <= limits[key] <= maximum):
            raise ValueError(f'acceptance_registry.limits.{key}: invalid limit')
    from .project_store import _check_secret_values
    _check_secret_values(json.dumps(raw, ensure_ascii=False), 'acceptance_registry')
    return {'checks': out, 'context_refs': copy.deepcopy(refs), 'limits': dict(limits)}


def hash_file(path):
    try:
        if not os.path.isfile(path) or os.path.getsize(path) > 4 << 20:
            return None
        with open(path, 'rb') as stream:
            return hashlib.file_digest(stream, 'sha256').hexdigest()
    except OSError:
        return None


def freeze_registry(raw, workspace, test_commands=None):
    normalized = validate_registry(raw)
    normalized['version'] = raw.get('version', 0)
    from .project_store import _validate_test_commands
    for index, argv in enumerate(_validate_test_commands(test_commands) or []):
        ident = f'legacy-integration-{index + 1}'
        if ident in normalized['checks']:
            raise ValueError(f'acceptance_registry.checks.{ident}: reserved legacy ID')
        normalized['checks'][ident] = {'argv': argv, 'cwd': '.', 'timeout': 120,
                                      'scope': 'integration', 'check_version': digest(argv),
                                      'trusted_paths': []}
    for check in normalized['checks'].values():
        safe_path(workspace, check['cwd'], allow_root=True)
        check['files'] = {p: hash_file(safe_path(workspace, p)) for p in check['trusted_paths']}
        if any(v is None for v in check['files'].values()):
            raise ValueError('acceptance_registry.trusted_paths: missing or unreadable check source')
        # An inline Python assertion has immutable source in the frozen argv.
        # File-based checks need caller-declared trusted_paths; a PASS alone is insufficient.
        argv = check['argv']
        check['trusted'] = bool(check['files']) or (
            len(argv) >= 3 and re.fullmatch(r'python(?:\d+(?:\.\d+)*)?(?:\.exe)?',
                                           os.path.basename(argv[0]).lower()) is not None and argv[1] == '-c')
        check['definition_digest'] = digest(check)
    normalized['digest'] = digest(normalized)
    return normalized
