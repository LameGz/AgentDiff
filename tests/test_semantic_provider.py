"""Exercise the stdlib API boundary without credentials, a local server or network access."""
from dataclasses import replace
from io import BytesIO
import json
import urllib.error
import urllib.request

import pytest

from app import semantic_provider as provider


API = provider.ApiProvider('chosen', 'https://example.invalid/v1/', 'private-key-value', 'review')


@pytest.mark.parametrize('url', [
    'https://example.invalid/v1', 'https://127.0.0.1:8080', 'https://[2001:db8::1]:443/v1',
    'http://localhost:1234/v1', 'http://127.0.0.1', 'http://[::1]:8000/v1',
])
def test_strict_transport_and_loopback_exceptions(url):
    assert provider._valid_base_url(url + '/') == url
    assert replace(API, base_url=url).usable


@pytest.mark.parametrize('url', [
    None, '', 'file:///local', 'ftp://localhost', 'https:///v1', 'http://example.invalid',
    'http://0.0.0.0', 'http://127.0.0.2', 'http://127.1', 'http://localhost.example.org',
    'http://localhost@remote.invalid', 'http://remote.invalid@localhost', 'http://[::1].example.org',
    'http://[::1%25eth0]', 'http://localhost:65536', 'http://localhost:bad', 'https://[::1',
    'https://host:', 'https://host:0', 'https://host?key=value', 'https://host/path#fragment',
    'https://user:private-key-value@host', 'https://host%40example.invalid', 'https://host\\@other',
    'https://host\n.example.invalid', 'https://host/with space', 'http://localhost\t.example.org',
])
def test_invalid_transport_is_rejected_before_open(url, monkeypatch):
    monkeypatch.setattr(urllib.request, 'build_opener', lambda *a: pytest.fail('unexpected network'))
    with pytest.raises(ValueError) as exc:
        provider._valid_base_url(url)
    assert API.api_key not in str(exc.value)
    with pytest.raises(ValueError):
        provider.call_api(replace(API, base_url=url), 'system', 'prompt')


def test_json_only_config_env_priority_and_api_only(tmp_path, monkeypatch):
    file = tmp_path / 'models.json'
    spec = dict(base_url=API.base_url, model=API.model, api_key='fallback', key_env='TEST_API_KEY')
    entries = dict(one=spec, cli=dict(spec, kind='cli', cmd='invalid'), deleted=dict(spec, deleted=True),
                   broken=dict(spec, max_tokens='private-key-value'), unsupported=dict(spec, api='unknown'))
    file.write_text(json.dumps(dict(providers=entries)), encoding='utf-8')
    monkeypatch.setenv('AGENTDIFF_PROVIDERS', str(file))
    monkeypatch.setenv('TEST_API_KEY', API.api_key)
    assert provider.load_providers() == {'one': replace(API, name='one')}
    assert API.api_key not in repr(API)
    monkeypatch.delenv('TEST_API_KEY')
    assert not provider.load_providers()['one'].usable
    file.write_text(json.dumps({'two': dict(spec, key_env='', api='anthropic')}), encoding='utf-8')
    assert provider.load_providers(str(file))['two'].api == 'anthropic'


@pytest.mark.parametrize('content', ['private-key-value: invalid', '{"providers": null}',
                                     '{"one": {}, "one": {"api_key": "private-key-value"}}'])
def test_invalid_config_is_never_echoed(tmp_path, content):
    file = tmp_path / 'config.yaml'
    file.write_text(content, encoding='utf-8')
    with pytest.raises(ValueError) as err:
        provider.load_providers(str(file))
    assert API.api_key not in str(err.value)


@pytest.mark.parametrize('invalid', [
    dict(kind='cli'), dict(api='custom'), dict(model=''), dict(api_key=''), dict(api_key='bad\r\nvalue'),
])
def test_only_valid_apis_can_call(invalid, monkeypatch):
    monkeypatch.setattr(urllib.request, 'build_opener', lambda *a: pytest.fail('unexpected network'))
    with pytest.raises(ValueError):
        provider.call_api(replace(API, **invalid), 'system', 'prompt')


@pytest.mark.parametrize('api', ['openai', 'anthropic'])
def test_post_uses_correct_protocol_and_does_not_forward_credentials_in_payload(monkeypatch, api):
    calls = []

    class FakeOpener:
        def open(self, req, timeout):
            calls.append(req.full_url)
            assert timeout == 12 and req.get_method() == 'POST'
            payload = json.loads(req.data)
            assert API.api_key not in str(payload)
            assert payload['model'] == API.model
            assert payload['messages'][-1] == {'role': 'user', 'content': 'prompt'}
            if api == 'anthropic':
                assert req.get_header('X-api-key') == API.api_key
                assert payload['system'] == 'instructions'
                return BytesIO(b'{"content":[{"type":"text","text":"ok"}]}')
            assert req.get_header('Authorization') == 'Bearer ' + API.api_key
            assert payload['messages'][0] == {'role': 'system', 'content': 'instructions'}
            return BytesIO(b'{"choices":[{"message":{"content":"ok"}}]}')

    def build(*handlers):
        assert any(isinstance(h, provider._NoRedirect) for h in handlers)
        assert any(isinstance(h, urllib.request.ProxyHandler) and h.proxies == {} for h in handlers)
        return FakeOpener()

    monkeypatch.setattr(urllib.request, 'build_opener', build)
    model = replace(API, api=api, base_url='http://localhost:8000/v1/')
    assert provider.call_api(model, 'instructions', 'prompt', 12) == 'ok'
    assert calls == [model.base_url + ('messages' if api == 'anthropic' else 'chat/completions')]


@pytest.mark.parametrize('code', [301, 302, 303, 307, 308])
def test_redirect_denied(code):
    request = urllib.request.Request(API.base_url, method='POST')
    with pytest.raises(urllib.error.HTTPError, match='Redirect denied'):
        provider._NoRedirect().redirect_request(request, None, code, '', {}, 'https://other.invalid')


@pytest.mark.parametrize('raw', [None, b'private-key-value', b'{}', b'[]', b'{"choices":[]}', b'x' * 129],
                         ids=['transport', 'malformed', 'empty', 'list', 'no-result', 'oversize'])
def test_errors_are_bounded_and_never_echo_secrets(monkeypatch, raw):
    class FakeOpener:
        def open(self, req, timeout):
            if raw is None:
                raise urllib.error.URLError(API.api_key)
            return BytesIO(raw)

    monkeypatch.setattr(provider, '_MAX_RESPONSE_BYTES', 128)
    monkeypatch.setattr(urllib.request, 'build_opener', lambda *args: FakeOpener())
    with pytest.raises(ValueError) as exc:
        provider.call_api(API, 'instructions', 'private prompt')
    assert API.api_key not in str(exc.value)
    assert 'private prompt' not in str(exc.value)
    assert exc.value.__suppress_context__


def test_http_and_timeout_errors_report_safe_category_without_leaking_secrets(monkeypatch):
    class HttpFail:
        def open(self, req, timeout):
            raise urllib.error.HTTPError(req.full_url, 401, API.api_key, {}, BytesIO(b'secret'))

    class TimeFail:
        def open(self, req, timeout):
            raise TimeoutError(API.api_key)

    monkeypatch.setattr(urllib.request, 'build_opener', lambda *args: HttpFail())
    with pytest.raises(ValueError, match='HTTP 401') as exc:
        provider.call_api(API, 'sys', 'prompt')
    assert API.api_key not in str(exc.value) and exc.value.__suppress_context__

    monkeypatch.setattr(urllib.request, 'build_opener', lambda *args: TimeFail())
    with pytest.raises(ValueError, match='超时') as exc:
        provider.call_api(API, 'sys', 'prompt')
    assert API.api_key not in str(exc.value) and exc.value.__suppress_context__
