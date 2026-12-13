"""Required references are all-or-nothing; no automatic model summaries."""
from __future__ import annotations

import hashlib
import json
import os
import math
from pathlib import Path

from .cli_observation import redact_text
from .project_check_registry import digest, safe_path

SENSITIVE = {'.env', 'secrets.env', 'credentials.json', 'providers.json', 'jev.json',
             '.ssh', '.aws', '.git', '.gnupg'}
MAX_REF_BYTES = 4 << 20
AUTO_REFS = ('project:requirements', 'project:invariants', 'project:baseline', 'instruction:current', 'feedback:review')


def _sensitive(path):
    return any(part.lower() in SENSITIVE or part.lower().startswith('.env.')
               or part.lower().endswith(('.pem', '.key', '.p12', '.pfx')) for part in path.replace('\\', '/').split('/'))


def _safe_text(text):
    if not isinstance(text, str) or redact_text(text, len(text) + 100) != text:
        return False
    from .project_store import _check_secret_values
    try:
        _check_secret_values(text, 'context reference')
    except ValueError:
        return False
    return not ('-----BEGIN ' in text and 'PRIVATE KEY-----' in text)


def resolve_refs(contract, seeds, workspace, outputs):
    refs = {}
    wanted = list(dict.fromkeys(contract['required_context_refs'] + contract['optional_context_refs']))
    wanted += [key for key in seeds if key in AUTO_REFS or key.startswith('skill:')]
    for ident in wanted:
        if not ident.startswith(('file:', 'task:')) and ident in seeds:
            value = seeds[ident]
            refs[ident] = value if _safe_text(value) else {'unavailable': 'sensitive_content'}
    for ident in contract['input_from']:
        value = outputs.get('t-' + ident)
        refs['task:' + ident] = value if _safe_text(value) else {'unavailable': 'missing_or_sensitive_dependency'}
    files = list(contract['read_paths'])
    files += [ref.removeprefix('file:') for ref in wanted if ref.startswith('file:')]
    # Existing target content is necessary for safe incremental editing.
    for relative in contract['write_paths']:
        try:
            if os.path.isfile(safe_path(workspace, relative)):
                files.append(relative)
        except ValueError:
            files.append(relative)
    for relative in dict.fromkeys(files):
        ident = 'file:' + relative
        try:
            path = safe_path(workspace, relative)
            # Reject symlinks even when their current target is inside the root.
            lexical = Path(workspace) / relative.replace('\\', '/')
            current = lexical
            while current != Path(workspace) and current != current.parent:
                if current.is_symlink():
                    raise ValueError('symlink reference')
                current = current.parent
            if _sensitive(relative):
                raise ValueError('sensitive_file')
            if not os.path.isfile(path) or os.path.getsize(path) > MAX_REF_BYTES:
                raise ValueError('missing_or_oversize_file')
            text = Path(path).read_text(encoding='utf-8')
            if not _safe_text(text):
                raise ValueError('sensitive_content')
            refs[ident] = text
        except (OSError, ValueError, UnicodeError) as exc:
            # Persist a reason, never credential contents or file snippets.
            refs[ident] = {'unavailable': type(exc).__name__}
    return refs


def build_context_packet(contract: dict, refs: dict, channel: dict, estimator=None) -> dict:
    estimate_kind = 'provided_estimator' if estimator else 'utf8_bytes_upper_bound'
    estimate = estimator or (lambda text: len(text.encode('utf-8')))
    def tokens(text):
        value = estimate(text)
        if type(value) is not int or value < 0:
            raise ValueError('estimator: expected nonnegative integer')
        return value
    instructions = {key: contract[key] for key in ('objective', 'interfaces', 'invariants', 'output_contract', 'check_ids', 'risk')}
    required_refs = list(contract['required_context_refs'])
    required_refs += ['task:' + ident for ident in contract['input_from']]
    optional_refs = list(contract['optional_context_refs'])
    required_refs += ['file:' + p for p in contract['read_paths'] if 'file:' + p not in optional_refs]
    required_refs += [key for key in refs if key in AUTO_REFS or key.startswith('skill:')
                      or (key.startswith('file:') and key not in optional_refs)]
    required_refs = list(dict.fromkeys(required_refs))
    optional_refs = [key for key in dict.fromkeys(optional_refs) if key not in required_refs]
    missing = [key for key in required_refs if not isinstance(refs.get(key), str)]
    system = str(channel.get('system_prompt') or '')
    prefix = '[工作包契约]\n' + json.dumps(instructions, ensure_ascii=False, sort_keys=True)
    prompt = prefix
    required_items, optional_items = [], []
    def add_item(key, content):
        return {'ref': key, 'hash': hashlib.sha256(content.encode()).hexdigest(),
                'bytes': len(content.encode()), 'token_estimate': tokens(content), 'estimator': estimate_kind}
    for key in required_refs:
        if key not in missing:
            content = refs[key]
            required_items.append(add_item(key, content))
            prompt += '\n\n[' + key + ']\n' + content
    window, output_cap = channel.get('context_tokens'), channel.get('max_output_tokens')
    for key in ('max_input_tokens', 'max_output_tokens'):
        if type(contract.get(key)) is not int or contract[key] < 1:
            raise ValueError(f'contract.{key}: positive integer required')
    reason = None
    budget = contract['max_input_tokens']
    if missing:
        reason = 'missing_required_refs'
    elif not isinstance(window, (int, float)) or isinstance(window, bool) or not math.isfinite(window) or window <= 0:
        reason = 'channel_window_unknown'
    elif type(output_cap) is not int or output_cap < contract['max_output_tokens']:
        reason = 'output_window_insufficient'
    else:
        budget = min(budget, int(window) - contract['max_output_tokens'])
        if tokens(system + '\n' + prompt) + 32 > budget:
            reason = 'context_insufficient'
    for key in optional_refs:
        content = refs.get(key)
        if not isinstance(content, str):
            optional_items.append({'ref': key, 'included': False, 'omission_reason': 'unavailable'})
            continue
        item = add_item(key, content)
        extended = prompt + '\n\n[' + key + ']\n' + content
        include = reason is None and tokens(system + '\n' + extended) + 32 <= budget
        item.update(included=include, omission_reason=None if include else 'input_budget')
        optional_items.append(item)
        if include:
            prompt = extended
    payload = {'contract_hash': digest(contract), 'baseline_revision': channel.get('baseline_revision'),
               'required_items': required_items, 'optional_items': optional_items,
               'instructions': instructions, 'estimated_input_tokens': tokens(system + '\n' + prompt) + 32,
               'estimate_kind': estimate_kind, 'complete': reason is None, 'reason': reason,
               'missing_required_refs': missing, 'context_control': 'prompt_only', 'input_budget': budget,
               'prompt_hash': hashlib.sha256(prompt.encode()).hexdigest(),
               'system_hash': hashlib.sha256(system.encode()).hexdigest()}
    return {**payload, 'packet_id': digest(payload), 'prompt': prompt if reason is None else None}


def prepare_candidates(caller, run_id, step, providers, cfg, excluded):
    from . import events, run_control
    from .execution import StepIncomplete
    from .project_routing import channel_facts
    seeds = dict(step['context_refs_seed'])
    runner = getattr(caller, 'runner', None)
    pinned = getattr(runner, '_pinned_packs', [])
    if pinned:
        skills = runner._skills()
        for ident in pinned:
            skill = skills.get(ident)
            if not isinstance(skill, dict) or skill.get('mode') != 'pack':
                raise StepIncomplete(f'context_insufficient: pinned skill unavailable: {ident}')
            seeds['skill:' + ident] = skill.get('system') or skill.get('task') or ''
    state = run_control.read_state(caller.base, run_id)
    outputs = state.get('outputs') or {}
    # Machine-recorded rework is required feedback, not inferred from free text.
    journal = events.replay(caller.base, run_id)
    rework = next((e for e in reversed(journal) if e['type'] == 'step.rework' and e.get('step') == step['id']), None)
    if rework:
        step['has_repair_feedback'] = True
        review = rework.get('review')
        if review == 'selftest':
            tests = next((e for e in reversed(journal) if e['type'] == 'step.tests' and e.get('step') == step['id']), {})
            seeds['feedback:review'] = tests.get('output', '')
        elif review in outputs:
            seeds['feedback:review'] = outputs[review]
    refs = resolve_refs(step['contract'], seeds, step['workspace'], outputs)
    packets, rejected = {}, {}
    channels = cfg.get('channels') or {}
    for provider in providers:
        if provider.name in excluded or not provider.usable:
            continue
        role_kind = 'cli' if step.get('node_role', step.get('role', 'worker')) == 'worker' else 'api'
        if provider.kind != role_kind:
            continue
        facts = channel_facts(provider, caller.base, step, cfg)
        if facts['availability'] == 'unavailable':
            continue
        channel = channels.get(provider.name, {}) if isinstance(channels, dict) else {}
        channel = channel if isinstance(channel, dict) else {}
        packet = build_context_packet(step['contract'], refs, {
            'context_tokens': facts['context_tokens'],
            'max_output_tokens': channel.get('max_output_tokens', provider.max_tokens),
            'system_prompt': step.get('system', ''), 'baseline_revision': step.get('baseline_revision')})
        if packet['complete']:
            packets[provider.name] = packet
        else:
            rejected[provider.name] = {'reason': packet['reason'], 'missing_required_refs': packet['missing_required_refs']}
    if not packets:
        events.emit(caller.base, run_id, 'project.context.rejected', step=step['id'], candidates=rejected)
        raise StepIncomplete(f'context_insufficient: no channel can receive complete required context: {rejected}')
    return packets, rejected
