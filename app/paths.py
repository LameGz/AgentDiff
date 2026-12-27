"""Local storage directory helpers for AgentDiff Core."""
from __future__ import annotations

import os

from .env import setting

HERE = os.path.dirname(os.path.abspath(__file__))
_REPO = os.path.join(HERE, "..")


def first_existing(*paths: str) -> str:
    """Return the first existing path, or the last candidate as fallback."""
    for p in paths:
        if p and os.path.exists(p):
            return p
    return paths[-1]


def repo_root() -> str | None:
    """Return the source checkout root when running from a clone, else None."""
    if os.path.exists(os.path.join(_REPO, "pyproject.toml")):
        return os.path.abspath(_REPO)
    return None


def user_home() -> str:
    """Use the existing local installation in place. Never silently relocate user data."""
    env = setting("HOME")
    if env:
        return env
    appdata = os.environ.get("APPDATA")
    current = os.path.join(appdata, "agentdiff") if appdata else os.path.expanduser("~/.agentdiff")
    legacy = os.path.join(appdata, "agent-tree") if appdata else os.path.expanduser("~/.agent-tree")
    if not os.path.exists(current) and os.path.isdir(legacy):
        return legacy
    return current


def default_home() -> str:
    """Return source checkout root in source mode, otherwise user_home()."""
    return repo_root() or user_home()
