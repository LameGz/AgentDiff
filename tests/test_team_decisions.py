"""Check the projection independently of file order and without requiring Git."""
import pytest

from app import team


class Clean:
    head = 'a' * 40

    def dirty(self):
        return False


def plan():
    return team.store.normalize(dict(goal='Export', tasks=[
        dict(id='album', task='album', assumptions={'receipt': 'hold'}),
        dict(id='resume', task='resume', needs=['album']),
        dict(id='other', task='other'),
    ]), Clean.head)


def event(by, state='doing', after=None, task='album', **claims):
    return dict(task=task, note='record', state=state, by=by, assumptions=claims,
                after=after or [], evidence='checked', at=Clean.head)


def report(data, events):
    return team._report(Clean(), 'shared', data, events)


def test_parallel_updates_preserve_other_tasks_disagreements():
    data = plan()
    data['tasks'][0]['assumptions'] = {}
    events = {'a': event('A', receipt='hold'), 'b': event('B', receipt='hold'),
              'c': event('C', task='other', receipt='retry')}
    result = report(data, events)
    assert result['tasks'][0]['status'] == 'conflict'
    assert result['tasks'][2]['status'] == 'align'
    events['b']['assumptions']['receipt'] = 'ask'
    assert report(data, events)['tasks'][2]['status'] == 'align'
    events['both'] = event('A', after=['a', 'b'])
    with pytest.raises(ValueError):
        report(data, events)
    events['both']['assumptions'] = {'receipt': 'retry'}
    assert not report(data, events)['disagreements']


def test_handwritten_acceptance_and_plan_changes():
    data = plan()
    events = {'a': event('A', 'submitted'), 'b': event('B', 'accepted', ['a'])}
    assert report(data, events)['tasks'][0]['status'] == 'review'
    events['b']['basis'] = report(data, events)['tasks'][0]['basis']
    assert 'resume' in report(data, events)['ready']
    data['decisions']['unrelated'] = 'yes'
    assert 'resume' in report(data, events)['ready']
    data['tasks'][0]['acceptance'] = ['new requirement']
    assert 'resume' not in report(data, events)['ready']
    data['tasks'][0]['acceptance'] = []
    data['decisions']['receipt'] = 'retry'
    assert report(data, events)['tasks'][0]['status'] == 'align'
