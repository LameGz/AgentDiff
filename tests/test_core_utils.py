"""Shared validation must be deterministic and safe on untrusted report and plan data."""
from copy import deepcopy
import hashlib

import pytest

from app.core_utils import digest, expand_tasks, is_sensitive_path, safe_relative, safe_text


def test_digest_uses_sorted_compact_utf8_json():
    expected = hashlib.sha256('{"a":[1,"文"],"b":true}'.encode()).hexdigest()
    assert digest({'b': True, 'a': [1, '文']}) == expected
    assert digest({'a': [1, '文'], 'b': True}) == expected
    assert digest({'b': True, 'a': ['文', 1]}) != expected


@pytest.mark.parametrize('path', [
    None, '', '.', '..', '/root', r'C:\folder', r'\\host\file', 'file:stream',
    'path/../file', r'path\..\file', 'path/./file', 'x//y', 'x/', 'x\n', 'x\0', 'a' * 257,
])
def test_unsafe_paths(path):
    assert safe_relative(path) is None


def test_paths_are_normalized_before_classifying_sensitive_parts():
    assert safe_relative(r'项目\foo [1].py') == '项目/foo [1].py'
    assert safe_relative('a' * 256) == 'a' * 256
    for path in (None, '.env', '.ENV.local', r'x\.Git\config', 'x/.ssh/key', 'credentials.json',
                 'providers.json', 'keys/key.PEM', 'tls/server.key', '.aws/config', 'private.p12'):
        assert is_sensitive_path(path)
    for path in ('src/environment.py', '.github/workflows/test.yml', 'private.keys.txt'):
        assert not is_sensitive_path(path)


@pytest.mark.parametrize('text', [
    'risk-assessment', 'task-scheduler', 'disk-space', 'risk-assessment-implementation',
    'task-scheduler-integration', 'disk-space-monitoring', 'api_key=os.environ',
    'Bearer token_from_config', 'password=get_password()', 'token=process.env.SERVICE_TOKEN',
    'password=settings.DATABASE_PASSWORD', 'api_key=my_secret_variable_name',
    'Authorization: Bearer token_from_configuration', 'https://example.org/user@host',
    'Use Bearer token_from_config.', 'Set api_key=process.env.OPENAI_API_KEY.',
])
def test_normal_prose_and_references(text):
    assert safe_text(text)


@pytest.mark.parametrize('text', [
    None, 'sk-' + 'a' * 32, 'sk-proj-' + 'a' * 32, 'ghp_' + 'b' * 36, 'github_pat_' + 'c' * 42,
    '密钥AKIA' + 'Z' * 16 + '请保密', 'AIza' + 'X' * 35, 'eyJhbGciOiJIUzI1NiJ9.e30.signature',
    'xoxb-123456789012-9876543210-test', '-----BEGIN OPENSSH PRIVATE KEY-----',
    '-----BEGIN PRIVATE KEY-----', 'https://user:p@host', 'postgresql://user:p@host/db',
    'Bearer A23bc56de89FG012', 'Authorization: Bearer C1dEfGhIjK2mN3opQ4rsT',
    'password="D9!23abK@dfg890x"', 'api_key=abcD12345efg67890',
    '{"access_token": "AbcDef0123GHijKl456789"}', 'secret=' + 'x' * 20,
    'token=\nAbcDef0123GHijKl456789', 'CLIENT_SECRET=abcdefghijklmnopqrstuv',
])
def test_credential_material(text):
    assert not safe_text(text)


def test_expand_tasks_preserves_order_adds_parent_once_and_does_not_mutate_input():
    raw = [dict(id='lead', task='Plan', role='coordinator', children=[
        dict(id='first', task='First', contract={'write_paths': ['one']}),
        dict(id='second', task='Second', needs=['lead', 'first'])])]
    original = deepcopy(raw)
    result = expand_tasks(raw, max_nodes=3, max_depth=2)
    assert [(row['id'], row['depth'], row['needs']) for row in result] == [
        ('lead', 1, []), ('first', 2, ['lead']), ('second', 2, ['lead', 'first'])]
    result[1]['contract']['write_paths'].append('new')
    assert raw == original
    assert expand_tasks(raw, max_nodes=2) is None
    assert expand_tasks(raw, max_depth=1) is None


def test_reject_invalid_graphs_and_meta():
    a = dict(id='a', task='A')
    assert expand_tasks([a]) == [dict(a, title='a', needs=[])]
    for raw in (None, [], [a, a], [dict(a, id='plan')], [dict(a, needs=['a'])],
                [dict(a, needs=['b']), dict(id='b', task='later')], [dict(a, task=' ')],
                [dict(a, children=[dict(id='b', task='child')])], [dict(a, context_tokens=True)],
                [dict(a, difficulty='unknown')], [dict(a, skills=['x'] * 13)]):
        assert expand_tasks(raw) is None
