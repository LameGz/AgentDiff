"""Gateway compatibility from the live API smoke test; no network in regressions."""
import json

import pytest

from app import jev
from app.router import Provider, Router, probe_models


@pytest.mark.parametrize('dialect', ['openai', 'anthropic', 'systemone', 'models'])
def test_gateway_requests_identify_the_application(monkeypatch, dialect):
    captured = []
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self):
            return json.dumps({'choices': [{'message': {'content': 'OK'}}],
                'content': [{'type': 'text', 'text': 'OK'}], 'data': [{'id': 'fake'}],
                'answers': {}}).encode()
    def open_request(request, **kwargs):
        captured.append(request)
        return Response()
    monkeypatch.setattr('urllib.request.urlopen', open_request)
    provider = Provider('gateway', 'https://gateway.example/v1', 'synthetic', 'fake', api=dialect)
    if dialect == 'systemone':
        client = jev.JevClient()
        client.api_key = 'synthetic'
        client.ask({}, {})
    elif dialect == 'models':
        probe_models(provider.base_url, provider.api_key)
    else:
        assert Router({'gateway': provider}).call(provider, 'system', 'user') == 'OK'
    assert captured
    assert all('agentdiff/' in request.get_header('User-agent', '') for request in captured)
