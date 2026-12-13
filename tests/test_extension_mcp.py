import json

import pytest

from app import mcp


@pytest.fixture
def calls(monkeypatch):
    seen = []
    monkeypatch.setattr(mcp, 'ensure_service', lambda: True)
    def http(method, path, body=None, timeout=30):
        seen.append((method, path, body))
        return {'ok': True}
    monkeypatch.setattr(mcp, '_http', http)
    return seen


def test_memory_record_uses_ingestion_contract(calls):
    mcp._dispatch('agenttree_memory', {'action': 'record', 'run_id': 'r1', 'kind': 'operation', 'text': 'edited component', 'step': 'ui', 'paths': ['web/src/Box.tsx']})
    assert calls[-1] == ('POST', '/api/memory/r1/record', {'kind': 'operation', 'text': 'edited component', 'step': 'ui', 'paths': ['web/src/Box.tsx']})


def test_dream_never_runs_unless_requested(calls):
    mcp._dispatch('agenttree_dream', {'action': 'status'})
    assert calls == [('GET', '/api/dream/status', None)]
    mcp._dispatch('agenttree_dream', {'action': 'run', 'run_id': 'r1', 'fake': True})
    assert calls[-1] == ('POST', '/api/dream/r1/run', {'fake': True})


def test_prd_define_forwards_items(calls):
    items = [{'id': 'R1', 'title': 'Component', 'acceptance': 'Keyboard', 'steps': ['ui']}]
    mcp._dispatch('agenttree_prd', {'action': 'define', 'run_id': 'r1', 'items': items})
    assert calls[-1] == ('POST', '/api/prd/r1/define', {'items': items})


def test_free_adopt_is_explicit(calls):
    mcp._dispatch('agenttree_free_channels', {'action': 'catalog'})
    assert calls[-1][0] == 'GET'
    mcp._dispatch('agenttree_free_channels', {'action': 'adopt', 'ids': ['test/free']})
    assert calls[-1] == ('POST', '/api/free-channels/adopt', {'ids': ['test/free']})


def test_actions_and_run_ids_cannot_inject_routes(calls):
    with pytest.raises(ValueError):
        mcp._dispatch('agenttree_memory', {'action': 'arbitrary', 'run_id': 'r1'})
    with pytest.raises(ValueError):
        mcp._dispatch('agenttree_prd', {'action': 'report', 'run_id': '../providers'})
    assert calls == []
