"""Pytest configuration for AgentDiff Core offline test suite."""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


@pytest.fixture(autouse=True)
def _clean_agentdiff_env(monkeypatch):
    """Isolate tests from host API keys and AgentDiff environment overrides."""
    keys = {
        key
        for key in os.environ
        if key.endswith("_API_KEY")
        or key.startswith("AGENTDIFF_")
        or key.startswith("AGENT_TREE_")
    }
    for key in keys:
        monkeypatch.delenv(key, raising=False)
