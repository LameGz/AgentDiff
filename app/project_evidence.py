"""Rebuildable, case-deduplicated observations. Jev scores are never labels."""
from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
import time
from pathlib import Path

CHANNEL_KEYS = ('provider', 'model', 'model_revision', 'executor_kind', 'executor_version', 'prompt_version')
PASS = {'pass_first', 'pass_after_repair'}
SERVICE_FAILURES = {'rate_limited', 'unavailable', 'tool_error', 'timeout'}
DELIVERY_FAILURES = SERVICE_FAILURES | {'context_insufficient', 'contract_invalid', 'scope_violation', 'quality_fail'}


def channel_identity(provider, config=None):
    channels = (config or {}).get('channels') or {}
    info = channels.get(provider.name, {}) if isinstance(channels, dict) else {}
    info = info if isinstance(info, dict) else {}
    revision, executor = info.get('model_revision'), info.get('executor_version')
    return {'provider': provider.name, 'model': provider.model, 'model_revision': revision,
            'executor_kind': provider.kind, 'executor_version': executor,
            'prompt_version': 'task-packet/1',
            'version_status': 'pinned' if revision and executor and info.get('revision_pinned') is True else 'alias_unpinned',
            'version_source': 'caller_explicit_pin' if info.get('revision_pinned') is True else 'unknown'}


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':')).encode()).hexdigest()


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def wilson_lower(successes: int, total: int, z: float = 1.645) -> float | None:
    if (type(successes) is not int or type(total) is not int or not 0 <= successes <= total
            or not _number(z) or z <= 0):
        raise ValueError('wilson: require 0 <= integer successes <= total and positive finite z')
    if total == 0:
        return None
    p = successes / total
    return max(0.0, (p + z*z/(2*total) - z*math.sqrt(p*(1-p)/total + z*z/(4*total*total))) / (1 + z*z/total))


def input_band(tokens):
    if not _number(tokens) or tokens < 0:
        return 'unknown'
    return 'le4k' if tokens <= 4000 else '4k-12k' if tokens <= 12000 else '12k-32k' if tokens <= 32000 else 'gt32k'


def _conditions(record, query=False):
    count = len(record.get('write_paths', [])) if query else record.get('write_path_count', 0)
    tokens = record.get('input_tokens', record.get('estimated_input_tokens', record.get('max_input_tokens')))
    return {'task_family': record.get('task_family', 'unclassified'),
            'input_band': input_band(tokens), 'input_estimate_kind': record.get('input_estimate_kind', 'declared'),
            'coupling': record.get('coupling', 'unknown'),
            'file_count': str(count) if type(count) is int and 0 <= count <= 3 else 'many',
            'interfaces_complete': bool(record.get('interfaces')) if query else record.get('interfaces_complete') is True,
            'check_versions': record.get('check_versions', {}),
            'check_fingerprints': record.get('check_fingerprints', {}),
            'risk': record.get('risk', 'normal'), 'experimental': record.get('experimental') is True,
            'context_control': record.get('context_control', 'prompt_only'),
            'context_phase': record.get('context_phase', 'initial')}


def _key(channel, conditions):
    return _hash({'channel': {k: channel.get(k) for k in CHANNEL_KEYS}, 'conditions': conditions})


def _quality(event):
    checks, versions = event.get('checks'), event.get('check_versions')
    if (event.get('evidence_grade') != 'independent' or event.get('coverage_complete') is False
            or not isinstance(checks, list) or not checks or not isinstance(versions, dict) or not versions
            or not isinstance(event.get('attempt_id'), str) or not event['attempt_id']
            or not isinstance(event.get('call_ids'), list) or not event['call_ids']
            or not all(isinstance(ident, str) and ident for ident in event['call_ids'])):
        return None
    fingerprints = event.get('check_fingerprints') or {}
    if fingerprints and any(not isinstance(value, str) or not value for value in fingerprints.values()):
        return None
    valid = [c for c in checks if isinstance(c, dict) and c.get('trusted') is True
             and c.get('check_id') in versions and c.get('check_version') == versions[c['check_id']]
             and (not event.get('check_fingerprints') or
                  c.get('definition_digest') == event['check_fingerprints'].get(c['check_id']))]
    if event.get('outcome') == 'quality_fail' and any(c.get('ok') is False for c in valid):
        return False
    if event.get('outcome') in PASS and {c['check_id'] for c in valid if c.get('ok') is True} == set(versions):
        return True
    return None


def build_evidence_index(events: list[dict], cutoff_ts: float) -> dict:
    if not _number(cutoff_ts):
        raise ValueError('cutoff_ts: expected finite timestamp')
    buckets = {}
    unattributed = 0
    # Sorting makes duplicate handling and JSON snapshots independent of scan order.
    ordered = sorted((e for e in events if isinstance(e, dict)),
                     key=lambda e: (str(e.get('run_id', '')), str(e.get('attempt_id', '')),
                                    e.get('seq') if type(e.get('seq')) is int else 0))
    for event in ordered:
        if event.get('type') != 'project.task.verified' or not _number(event.get('ts')) or event['ts'] > cutoff_ts:
            continue
        channel = event.get('channel')
        if not isinstance(channel, dict) or not channel.get('provider'):
            unattributed += 1
            continue  # Old records have no version attribution; never invent it.
        if any(event.get(key) is not None and not isinstance(event[key], str)
               for key in ('attempt_id', 'task_fingerprint', 'project_id', 'project_family', 'task_id')):
            unattributed += 1
            continue
        conditions = _conditions(event)
        key = _key(channel, conditions)
        bucket = buckets.setdefault(key, {'channel': {k: channel.get(k) for k in CHANNEL_KEYS},
                                          'conditions': conditions, 'observations': {}})
        run = str(event.get('run_id', ''))
        identity = run + ':' + str(event.get('attempt_id') or event.get('seq'))
        outcome = event.get('outcome')
        quality = _quality(event)
        delivery = True if quality is True else False if quality is False or outcome in DELIVERY_FAILURES else None
        row = {'case': event.get('task_fingerprint') or run + ':' + str(event.get('task_id')),
               'project': event.get('project_family') or event.get('project_id'),
               'ts': event['ts'], 'quality': quality, 'delivery': delivery,
               'first': quality is True and outcome == 'pass_first',
               'outcome': outcome, 'evidence_id': run + ':' + str(event.get('seq')),
               'call_ids': [ident for ident in (event.get('call_ids') or []) if isinstance(ident, str)]
                           if isinstance(event.get('call_ids'), list) else []}
        existing = bucket['observations'].get(identity)
        if existing:
            for metric in ('quality', 'delivery'):
                values = (existing[metric], row[metric])
                row[metric] = False if False in values else True if True in values else None
            row['first'] = existing['first'] and row['first']
            row['ts'] = min(existing['ts'], row['ts'])
            row['call_ids'] = sorted(set(existing['call_ids'] + row['call_ids']))
        row['evidence_ids'] = sorted(set((existing.get('evidence_ids', []) if existing else []) + [row['evidence_id']]))
        bucket['observations'][identity] = row
    return {'schema_version': 1, 'cutoff_ts': cutoff_ts, 'source_complete': True,
            'unattributed_observations': unattributed,
            'buckets': {key: buckets[key] for key in sorted(buckets)}}


def evidence_for(index: dict, channel: dict, contract: dict, policy: dict) -> dict:
    def option(name, default, integer=False):
        value = policy.get(name, default)
        if not _number(value) or value < 0 or (integer and type(value) is not int):
            raise ValueError(f'policy.{name}: invalid value')
        return value
    age = option('evidence_max_age_days', 30) * 86400
    minimum = max(1, option('min_distinct_cases', 20, True))
    diversity = max(1, option('min_project_families', 3, True))
    threshold = option('first_pass_lower_bound', .8)
    if threshold > 1:
        raise ValueError('policy.first_pass_lower_bound: exceeds 1')
    bucket = index.get('buckets', {}).get(_key(channel, _conditions(contract, True)), {})
    all_rows = list(bucket.get('observations', {}).values())
    rows = [r for r in all_rows if index['cutoff_ts'] - r['ts'] <= age]
    cases = {}
    for row in rows:
        cases.setdefault(row['case'], []).append(row)
    quality, delivered, first = [], [], []
    projects = set()
    for case in cases.values():
        qs = [r['quality'] for r in case if r['quality'] is not None]
        ds = [r['delivery'] for r in case if r['delivery'] is not None]
        if qs:
            quality.append(all(qs))
            first.append(all(r['first'] for r in case if r['quality'] is not None))
            projects.update(r['project'] for r in case if r['project'])
        if ds:
            delivered.append(all(ds))
    lower = wilson_lower(sum(first), len(first))
    pinned = channel.get('version_status') == 'pinned' and all(channel.get(k) for k in CHANNEL_KEYS)
    enough = len(quality) >= minimum and len(projects) >= diversity
    status = 'stale' if all_rows and not rows else 'sufficient' if enough else 'insufficient'
    eligible = (enough and lower is not None and lower >= threshold and pinned
                and contract.get('risk', 'normal') == 'normal'
                and contract.get('context_phase', 'initial') == 'initial'
                and index.get('source_complete') is True
                and contract.get('experimental') is not True
                and _conditions(contract, True)['input_band'] != 'unknown'
                and contract.get('task_family') not in (None, 'unclassified'))
    return {'status': status, 'empirical_eligible': bool(eligible),
            'version_status': 'pinned' if pinned else 'alias_unpinned',
            'distinct_cases': len(cases), 'project_families': len(projects),
            'observations': len(rows), 'repeats': len(rows) - len(cases),
            'quality_cases': len(quality), 'quality_rate': sum(quality)/len(quality) if quality else None,
            'first_pass_lower': lower, 'delivery_cases': len(delivered),
            'delivery_rate': sum(delivered)/len(delivered) if delivered else None,
            'unverified': sum(r['quality'] is None for r in rows),
            'evidence_ids': sorted({ident for r in rows for ident in r.get('evidence_ids', [r['evidence_id']])}),
            'conditions': _conditions(contract, True), 'cutoff_ts': index['cutoff_ts']}


def channel_evidence(index, channel, policy=None):
    """Show exact condition buckets; never invent one blended model success rate."""
    views = []
    for bucket in index.get('buckets', {}).values():
        if any(bucket['channel'].get(k) != channel.get(k) for k in CHANNEL_KEYS):
            continue
        c = bucket['conditions']
        count = 4 if c['file_count'] == 'many' else int(c['file_count'])
        query = {**c, 'write_paths': ['path'] * count,
                 'interfaces': ['declared'] if c['interfaces_complete'] else [],
                 'input_tokens': {'le4k': 4000, '4k-12k': 12000, '12k-32k': 32000,
                                  'gt32k': 32001}.get(c['input_band'])}
        views.append(evidence_for(index, channel, query, policy or {}))
    return {'status': 'observed' if views else 'insufficient', 'buckets': views,
            'cutoff_ts': index['cutoff_ts'], 'source_complete': index.get('source_complete') is True}


def load_evidence_index(base: str, cutoff_ts=None) -> dict:
    cutoff_ts = time.time() if cutoff_ts is None else cutoff_ts
    root = Path(base)
    rows, cursors, errors, project_ids = [], {}, [], {}
    runs = sorted((root / 'runs').iterdir()) if (root / 'runs').is_dir() else []
    for run in runs:
        path = run / 'events.jsonl'
        if run.is_symlink() or path.is_symlink():
            errors.append({'stream': run.name, 'reason': 'symlink_stream'})
            continue
        if not path.is_file():
            continue
        try:
            blob = path.read_bytes()
        except OSError:
            errors.append({'stream': run.name, 'reason': 'unreadable'})
            continue
        cursors[run.name] = hashlib.sha256(blob).hexdigest()
        for number, line in enumerate(blob.splitlines(), 1):
            try:
                event = json.loads(line)
                if not isinstance(event, dict):
                    raise ValueError('not object')
            except (ValueError, UnicodeError):
                errors.append({'stream': run.name, 'line': number, 'reason': 'invalid_record'})
                continue
            if event.get('type') == 'project.run.associated' and run.name.startswith('project-'):
                project_ids[event.get('run')] = run.name.removeprefix('project-')
            if event.get('type') == 'project.task.verified':
                rows.append({**event, 'run_id': run.name})
    rows = [{**r, 'project_id': r.get('project_id') or project_ids.get(r['run_id'])} for r in rows]
    cursor = _hash(cursors)
    cache = root / 'capability-index-v1.json'
    try:
        saved = json.loads(cache.read_text(encoding='utf-8'))
        if (saved.get('source_cursor') == cursor and saved.get('cutoff_ts') == cutoff_ts
                and saved.get('index_digest') == _hash(saved.get('index'))):
            return saved['index']
    except (OSError, ValueError, AttributeError):
        pass
    index = {**build_evidence_index(rows, cutoff_ts), 'source_cursor': cursor,
             'source_cursors': cursors, 'source_complete': not errors, 'source_errors': errors}
    root.mkdir(parents=True, exist_ok=True)
    name = None
    try:
        fd, name = tempfile.mkstemp(prefix='.capability-', suffix='.tmp', dir=root)
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump({'source_cursor': cursor, 'cutoff_ts': cutoff_ts, 'index': index,
                       'index_digest': _hash(index)}, stream, ensure_ascii=False, sort_keys=True)
        os.replace(name, cache)
    except OSError:
        pass  # Cache is disposable; source observations above remain authoritative.
    finally:
        if name is not None and os.path.exists(name):
            try:
                os.unlink(name)
            except OSError:
                pass
    return index
