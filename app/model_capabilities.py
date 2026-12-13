"""Sourced model priors, distinct from supplier/account facts and measured quality."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from .env import setting


def _read(path):
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def profile_for(model_id: str, data_base: str | None = None) -> dict:
    """Exact model or explicit supplier-prefix match; never match a whole family.

    Existing settings store flat models.json; also accept the older {models:...}.
    Local user descriptions remain labelled overrides, not promoted to evidence.
    """
    seed = _read(Path(__file__).with_name('model_capabilities.json'))
    models = seed.get('models', {})
    mid = str(model_id or '')
    candidates = [mid]
    namespace, sep, suffix = mid.partition('/')
    if sep and namespace in {'bigmodel','zai','z-ai','opencode','commandcode',
                             'deepseek','moonshot','anthropic','google','qwen','minimax','openrouter'}:
        candidates.append(suffix)
    # The free CLI alias is a channel alias, not an independent model release.
    if mid == 'opencode/glm-5.3-flash-free':
        candidates.append('glm-5.3-flash')
    result = {}
    for name in candidates:
        info = models.get(name) if isinstance(models, dict) else None
        if isinstance(info, dict):
            result = {**info, 'model_id': name, 'checked_at': seed.get('checked_at'),
                      'review_after': seed.get('review_after')}
            break
    base = data_base if data_base is not None else setting('DATA', 'data')
    local = _read(Path(base)/'models.json')
    local = local.get('models', local)
    if isinstance(local, dict):
        info = next((local.get(n) for n in candidates if isinstance(local.get(n), dict)), {})
        if info:
            result['model_id'] = mid
            strengths = info.get('strengths')
            if isinstance(strengths, list):
                result['user_strengths'] = [s[:80] for s in strengths[:12] if isinstance(s, str)]
            desc = info.get('desc') or info.get('summary')
            if isinstance(desc, str):
                result['user_description'] = desc[:500]
    return result


def capability_view(provider, base, index, config=None, contract=None, policy=None):
    """Official/user priors and measured outcomes are separate, labelled fields."""
    from .project_evidence import channel_evidence, channel_identity, evidence_for
    channel = channel_identity(provider, config)
    measured = (evidence_for(index, channel, contract, policy or {}) if contract is not None
                else channel_evidence(index, channel, policy))
    return {'prior': profile_for(provider.model, base), 'channel': channel, 'measured': measured}


def model_brief(provider, data_base: str | None = None, task: dict | None = None,
                include_price: bool = True) -> str:
    info = profile_for(provider.model, data_base)
    strengths = info.get('strengths', [])
    relevant = set((task or {}).get('skills') or [])
    tags = sorted(strengths, key=lambda s: s not in relevant)
    checked = info.get('checked_at', 'unknown')
    stale = bool(info.get('review_after') and str(info['review_after']) < date.today().isoformat())
    price_in, price_out = provider.price_in, provider.price_out
    price = (f'channel USD {price_in}/{price_out} per 1M input/output (configured estimate)'
             if price_in > 0 and price_out > 0 else 'channel price unknown; zero is not proof of free')
    parts = [f'model={provider.model}', 'strengths='+('/'.join(tags) or 'unknown'),
             'input='+('/'.join(info.get('input_modalities', [])) or 'unknown'),
             f"context={info.get('context_tokens', 'unknown')}",
             str(info.get('summary', 'No verified model capability profile.')),
             f'evidence={info.get("evidence_kind", "unknown")}; checked={checked}; stale={stale}']
    if info.get('user_strengths') or info.get('user_description'):
        parts.append('user prior (unverified): '+ '/'.join(info.get('user_strengths', []))
                     +'; '+info.get('user_description', ''))
    if include_price:
        parts.append(price)
    return '; '.join(parts)
