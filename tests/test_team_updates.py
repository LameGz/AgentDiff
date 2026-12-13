"""Team events work offline and survive concurrent changes in different clones."""
from copy import deepcopy

import pytest

from app.team_updates import (format_update, parse_update, reduce_updates, valid_id,
                              validate_assumptions, validate_text)


FIRST = 'task: album\nby: Lin\nstate: doing\nafter: start'
COMMIT = 'a' * 40


def event(*after, **fields):
    return {'task': 'album', 'by': 'Lin', 'state': 'doing', 'after': list(after),
            'assumptions': {}, 'note': '实现接口', **fields}


def test_handwritten_markdown_and_generated_events_share_one_format():
    assert parse_update(FIRST + '\n\n实现接口\n') == event()
    text = ('by: 林同学\r\ntask: album\r\nafter: first, other\r\nstate: blocked\r\n'
            'assume: api.version = v2\r\nassume: 时区=UTC+8\r\nevidence: test.py:5\r\n'
            '\r\n# 根因\r\n\r\nstate: accepted\r\n')
    data = parse_update(text)
    assert data == event('first', 'other', by='林同学', state='blocked', evidence='test.py:5',
                         assumptions={'api.version': 'v2', '时区': 'UTC+8'},
                         note='# 根因\n\nstate: accepted')
    assert parse_update(format_update(data)) == data
    assert format_update(event()) == FIRST + '\n\n实现接口\n'


@pytest.mark.parametrize('parents', ['Kai,Lin', 'Kai, Lin'])
def test_handwritten_reconciliation_accepts_optional_spaces(parents):
    assert parse_update(FIRST.replace('start', parents) + '\n\nconfirmed')['after'] == ['Kai', 'Lin']


def test_plan_assumptions_and_update_assumptions_use_the_same_rules():
    values = {' 时区 ': ' UTC+8 ', 'query': 'id=2'}
    assert validate_assumptions(values) == {'时区': 'UTC+8', 'query': 'id=2'}
    assert parse_update(format_update(event(assumptions=values)))['assumptions'] == validate_assumptions(values)
    for invalid in [None, {' x ': 'a', 'x': 'b'}, {'secret': 'x' * 20}, {'x': 'y\nby: Kai'}]:
        with pytest.raises(ValueError):
            validate_assumptions(invalid)


@pytest.mark.parametrize('size', [40, 64])
def test_normalize_full_commit_hash(size):
    update = event('proof', state='accepted', at='F' * size, by='Bo', evidence='pytest passed')
    assert parse_update(format_update(update)) == {**update, 'at': 'f' * size}


@pytest.mark.parametrize('state', ['submitted', 'accepted'])
def test_optional_plan_fingerprint_round_trip(state):
    update = event('proof', state=state, at=COMMIT, evidence='pytest passed')
    assert 'basis' not in parse_update(format_update(update))
    update['basis'] = '0123456789abcdef' * 4
    assert parse_update(format_update(update)) == update


@pytest.mark.parametrize('basis', ['', 'a' * 40, 'b' * 65, 'F' * 64, 'g' * 64, None])
def test_invalid_plan_fingerprint(basis):
    with pytest.raises(ValueError):
        format_update(event(basis=basis))
    with pytest.raises(ValueError):
        parse_update(FIRST + f'\nbasis: {basis}\n\nnote')


@pytest.mark.parametrize('name', ['start', '', 'a' * 65, 'a/b', '..', '测试', 'ok\n', 1, None])
def test_invalid_event_names(name):
    assert valid_id('a_1-' * 16)
    assert not valid_id(name)
    with pytest.raises(ValueError):
        reduce_updates({name: event()}, {'album'})


@pytest.mark.parametrize('value', ['\tLin', 'Lin\n', 'Lin\r', '\u202eLin', '\u2028', '\x7f',
                                   '  ', None, 42, 'x' * 201, 'sk-' + 'a' * 32])
def test_single_line_values(value):
    assert validate_text('  林  ', 8) == '林'
    with pytest.raises(ValueError):
        validate_text(value)


@pytest.mark.parametrize('extra', [
    'state: doing', 'other: X', 'by: Bo', 'at: HEAD', 'at: ' + 'a' * 41, 'at: ' + 'g' * 40,
    'evidence: ', 'assume: key', 'assume: a=1\nassume: a=2', 'assume: =1', 'assume: k=',
    'assume: secret=' + 'x' * 20, 'bad header', 'assume: a=b\n' * 2000,
])
def test_bad_headers_never_print_input(extra):
    with pytest.raises(ValueError) as error:
        parse_update(FIRST + '\n' + extra + '\n\nPRIVATE NOTE')
    assert 'PRIVATE' not in str(error.value)
    assert extra not in str(error.value)


@pytest.mark.parametrize('doc', [
    None, '', FIRST, FIRST + '\n\n  ', 'task: album\n\nhello',
    FIRST.replace('doing', 'done') + '\n\nx', FIRST.replace('doing', 'submitted') + '\n\nx',
    FIRST.replace('start', 'start,a') + '\n\nx', FIRST.replace('start', 'a,a') + '\n\nx',
    FIRST.replace('start', 'a,') + '\n\nx', FIRST + '\n\ntext\x00',
    FIRST + '\n\n' + 'x' * 2001, FIRST + '\n\n-----BEGIN RSA PRIVATE KEY-----',
])
def test_reject_malformed_markdown(doc):
    with pytest.raises(ValueError):
        parse_update(doc)


@pytest.mark.parametrize('fields', [
    {'task': '../album'}, {'by': 'Lin\nstate: accepted'}, {'state': 'submitted'},
    {'state': 'accepted', 'evidence': 'tests passed'}, {'state': 'accepted', 'at': COMMIT},
    {'after': ['x', 'x']}, {'after': 'x'}, {'note': '  '}, {'note': 'x\x00z'},
    {'assumptions': []}, {'assumptions': {'x=y': 'z'}}, {'assumptions': {'x': 'a\nby: Bo'}},
    {'evidence': 'sk-' + 'b' * 32}, {'unknown': 'x'},
])
def test_programmatic_inputs_cannot_bypass_markdown_validation(fields):
    invalid = event(**fields)
    with pytest.raises(ValueError):
        format_update(invalid)
    with pytest.raises(ValueError):
        reduce_updates({'a': invalid}, {'album'})


def test_all_parallel_tips_remain_until_explicit_reconciliation():
    updates = {'base': event(), 'z': event('base', assumptions={'unit': 'yuan'}),
               'a': event('base', by='Bo', assumptions={'unit': 'cent'}),
               'unseen': event(by='Qin')}
    original = deepcopy(updates)
    assert reduce_updates(dict(reversed(updates.items())), {'album', 'ui'}) == {
        'album': ['a', 'unseen', 'z'], 'ui': []}
    assert updates == original
    updates['agree'] = event('a', 'z', state='blocked', assumptions={'unit': 'cent'})
    assert reduce_updates(updates, {'album'}) == {'album': ['agree', 'unseen']}
    updates['sync'] = event('agree', 'unseen', state='open')
    assert reduce_updates(updates, {'album'}) == {'album': ['sync']}


def test_separate_reviewer_accepts_one_submission_and_concurrency_is_visible():
    updates = {'proposal': event(state='submitted', evidence='PR #2'),
               'review': event('proposal', state='accepted', by='Bo', at=COMMIT, evidence='pytest')}
    assert reduce_updates(updates, {'album'}) == {'album': ['review']}
    updates['feedback'] = event('proposal', by='Cy', state='blocked')
    assert reduce_updates(updates, {'album'}) == {'album': ['feedback', 'review']}


@pytest.mark.parametrize('updates', [
    {'x': event('x')}, {'x': event('y'), 'y': event('x')}, {'x': event('missing')},
    {'x': event(), 'y': event('x', task='ui')}, {'x': event(task='unknown')},
    {'x': event(), 'y': event(), 'z': event('x', 'y', state='submitted', evidence='pytest')},
    {'x': event(state='accepted', at=COMMIT, by='Bo', evidence='pytest')},
    {'x': event(), 'y': event('x', state='accepted', at=COMMIT, by='Bo', evidence='pytest')},
    {'x': event(state='submitted', evidence='PR'),
     'y': event('x', state='accepted', at=COMMIT, by=' lin ', evidence='pytest')},
    {'x': event(state='submitted', evidence='PR'), 'z': event(state='submitted', evidence='PR2'),
     'y': event('x', 'z', state='accepted', at=COMMIT, by='Bo', evidence='pytest')},
])
def test_invalid_history_is_not_partially_rendered(updates):
    with pytest.raises(ValueError):
        reduce_updates(updates, {'album', 'ui'})


def test_deep_histories_need_no_recursion():
    updates = {str(i): event(str(i - 1)) for i in range(1500, 0, -1)}
    updates['0'] = event()
    assert reduce_updates(updates, {'album'}) == {'album': ['1500']}
