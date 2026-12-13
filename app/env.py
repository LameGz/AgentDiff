"""AgentDiff environment settings, with input compatibility for Agent Tree."""
from __future__ import annotations

import os


def setting(name: str, default: str | None = None) -> str | None:
    """Prefer an explicit new setting. Never copy a credential into another variable."""
    return os.environ.get('AGENTDIFF_' + name, os.environ.get('AGENT_TREE_' + name, default))


def set_default(name: str, value: str) -> str:
    current = setting(name)
    if current is not None:
        return current
    os.environ['AGENTDIFF_' + name] = value
    return value
