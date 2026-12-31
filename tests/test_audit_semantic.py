"""Optional semantic proposals are untrusted, versioned and source-bound."""
import copy
import json

import pytest

from app import audit_semantic, audit_sources, semantic_provider


@pytest.fixture
def data():
    docs = [
        audit_sources.parse('by: 林岚\n\n住客离开当天还可以使用泳池。', 'desk.md'),
        audit_sources.parse('by: Leo\n\nGuest passes expire at checkout.', 'pool.md'),
        audit_sources.parse('by: Jin\n\n只检查了健身房流程。', 'gym.md'),
    ]
    claims = [c for doc in docs for c in doc['claims']]
    for c in claims:
        c['stale'] = False
    packet = audit_semantic.packet('a' * 40, docs)
    response = {'snapshot': packet['snapshot'], 'topics': [
        dict(question='退房后能否使用泳池', kind='current', positions=[
            dict(id=c['id'], quote=c['text'], value=v)
            for c, v in zip(claims, ['可以', '不可以'])
        ])
    ]}
    return docs, claims, packet, response


def test_no_author_names_or_local_paths_in_packet_and_no_model_votes(data):
    docs, claims, packet, response = data
    text = json.dumps(packet, ensure_ascii=False)
    assert '林岚' not in text and 'desk.md' not in text and 'Leo' not in text
    assert all(c['id'] in text for c in claims)
    result, = audit_semantic.validate(packet, response, claims)
    assert result['status'] == 'conflict' and result['method'] == 'semantic'
    assert result['absent'] == ['Jin']
    assert {p['by'] for p in result['positions']} == {'林岚', 'Leo'}
    assert audit_semantic.packet('b' * 40, docs)['snapshot'] != packet['snapshot']
    updated = copy.deepcopy(docs)
    updated[0] = audit_sources.parse('by: 林岚\n\n住客需要先预约。', 'desk.md')
    assert audit_semantic.packet('a' * 40, updated)['snapshot'] != packet['snapshot']


@pytest.mark.parametrize('fault', ['forged_id', 'fake_quote', 'short_quote', 'foreign_author', 'same_author',
                                    'missing', 'extra', 'old', 'stale', 'override', 'too_many'])
def test_hallucinations_are_not_rendered_as_team_positions(data, fault):
    docs, claims, packet, response = data
    group = response['topics'][0]
    first, second = group['positions']
    if fault == 'forged_id':
        first['id'] = 'unknown'
    elif fault == 'fake_quote':
        first['quote'] = '在报告里查不到的原话'
    elif fault == 'short_quote':
        first['quote'] = '住'
    elif fault == 'foreign_author':
        first['by'] = 'forged'
    elif fault == 'same_author':
        second.update(first)
    elif fault == 'missing':
        del group['kind']
    elif fault == 'extra':
        response['commands'] = ['run a script']
    elif fault == 'old':
        response['snapshot'] = '0' * 64
    elif fault == 'stale':
        claims[0]['stale'] = True
    elif fault == 'override':
        group['status'] = 'accepted'
    elif fault == 'too_many':
        response['topics'] *= 100
    with pytest.raises(ValueError):
        audit_semantic.validate(packet, response, claims)


def test_explicit_provider_only_and_no_automatic_fallback(data, monkeypatch):
    _, _, packet, output = data
    api = semantic_provider.ApiProvider('chosen', 'https://example.invalid', 'dummy', 'review-model')
    shell = semantic_provider.ApiProvider('shell', api.base_url, 'dummy', api.model, kind='cli')
    monkeypatch.setattr(semantic_provider, 'load_providers', lambda *args: {'chosen': api, 'shell': shell})
    calls = []

    def fake(provider, system, prompt):
        assert provider is api and 'quote' in system
        assert '林岚' not in prompt and 'Guest passes' in prompt
        calls.append(provider.name)
        return json.dumps(output)
    monkeypatch.setattr(semantic_provider, 'call_api', fake)
    for name in ('shell', 'not-configured'):
        with pytest.raises(ValueError):
            audit_semantic.request(packet, name)
    assert not calls
    assert audit_semantic.request(packet, 'chosen') == output
    assert calls == ['chosen']


def test_provider_failure_never_echoes_context_or_returns_empty_consensus(data, monkeypatch):
    _, _, packet, _ = data
    api = semantic_provider.ApiProvider('chosen', 'https://example.invalid', 'dummy', 'review-model')
    monkeypatch.setattr(semantic_provider, 'load_providers', lambda *args: {'chosen': api})

    def fake(*args, **kwargs):
        raise RuntimeError('private failure text')
    monkeypatch.setattr(semantic_provider, 'call_api', fake)
    with pytest.raises(ValueError) as err:
        audit_semantic.request(packet, 'chosen')
    assert 'private failure' not in str(err.value)


def test_invalid_provider_configuration_is_not_echoed(data, monkeypatch):
    _, _, packet, _ = data

    def invalid():
        raise ValueError('sensitive provider configuration')

    monkeypatch.setattr(semantic_provider, 'load_providers', invalid)
    with pytest.raises(ValueError) as exc:
        audit_semantic.request(packet, 'chosen')
    assert 'sensitive provider configuration' not in str(exc.value)


@pytest.mark.parametrize('answer', ['{"snapshot":"first","snapshot":"last","topics":[]}',
                                    'private model output', 'x' * (256 * 1024 + 1)],
                         ids=['duplicate', 'malformed', 'oversize'])
def test_unsafe_provider_output_fails_closed(data, monkeypatch, answer):
    _, _, packet, _ = data
    api = semantic_provider.ApiProvider('chosen', 'https://example.invalid', 'dummy', 'review-model')
    monkeypatch.setattr(semantic_provider, 'load_providers', lambda: {'chosen': api})
    monkeypatch.setattr(semantic_provider, 'call_api', lambda *a: answer)
    with pytest.raises(ValueError) as exc:
        audit_semantic.request(packet, 'chosen')
    assert answer not in str(exc.value)


def test_semantic_consensus_on_contradictory_quotes_downgrades_to_review():
    docs = [
        audit_sources.parse('by: 甲\n\n当前启用双签流程。', 'a.md'),
        audit_sources.parse('by: 乙\n\n当前禁用双签流程。', 'b.md'),
    ]
    claims = [c for doc in docs for c in doc['claims']]
    for c in claims:
        c['stale'] = False
    packet = audit_semantic.packet('a' * 40, docs)
    output = {'snapshot': packet['snapshot'], 'topics': [
        dict(question='双签流程状态', kind='current', positions=[
            dict(id=c['id'], quote=c['text'], value='启用') for c in claims
        ])
    ]}
    topic, = audit_semantic.validate(packet, output, claims)
    assert topic['status'] == 'review' and topic['reason'] == 'polarity_suspect'
