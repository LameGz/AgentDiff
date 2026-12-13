"""Public snapshots must stand alone in a PR and in an offline browser."""
from html.parser import HTMLParser

import pytest

from app.team_updates import parse_update


@pytest.fixture
def board():
    common = dict(skills=[], acceptance=[], needs=[], read_paths=[], write_paths=[],
                  assumptions={}, heads=[], tips=[], waiting_for=[], issues=[], changed_paths=[])
    return dict(
        goal='改进导出', mode='shared', base='1122abc', head='3344def', dirty=True, member='Lin',
        decisions={'receipt': 'hold'}, ready=['album'],
        disagreements=[dict(key='receipt', confirmed='hold', proposals={'album': 'hold', 'ui': 'retry'},
                            unresolved=['ui'])],
        overlaps=[dict(tasks=['ui', 'api'], path='src/shared.py')],
        tasks=[
            dict(common, id='album', task='写入相册', owner='Lin', handoff_to=['ui（陈）'],
                 assumptions={'receipt': 'hold'},
                 skills=['Android'], acceptance=['断网时能重试'], status='ready', impact='unchanged'),
            dict(common, id='ui', task='显示结果', owner='陈', needs=['album'], waiting_for=['album'],
                 read_paths=['src/record.py'], write_paths=['src/view.py'], impact='downstream',
                 status='conflict', issues=['并行声明'], heads=['one', 'two'], tips=[
                     dict(id='one', by='陈', state='doing', note='准备联调', assumptions={'receipt': 'retry'}),
                     dict(id='two', by='Bo', state='submitted', note='请验收', evidence='report-89',
                          at='aaffdde', assumptions={})]),
            dict(common, id='api', task='核对接口', owner='Bo', status='review',
                 impact='direct', changed_paths=['src/api.py']),
        ])


def render(board, kind):
    from app import team_render
    return getattr(team_render, kind)(board)


@pytest.mark.parametrize('kind', ['markdown', 'html'])
def test_snapshot_keeps_teammates_evidence_and_dependencies(board, kind):
    page = render(board, kind)
    assert page == render(board, kind)
    for value in ('快照', '共享', '1122abc', '3344def', '未提交', '改进导出', '下一步',
                  'Lin', '清单', '写入相册', 'Android', '断网时能重试', '显示结果', '依赖',
                  '下游', 'ui（陈）', '并行声明', 'one', 'two', '陈', '准备联调', 'Bo', '请验收', '证据',
                  'report-89', 'aaffdde', '核对接口', '直接', 'src/api.py', 'src/record.py',
                  'src/view.py', 'src/shared.py', '分歧', 'receipt', 'hold', 'retry'):
        assert value in page
    assert 'TEAM/updates/' in page and '不执行' in page
    assert 'task: album\nby: Lin\nstate: doing\nafter: start\nassume: receipt=hold\n\n' in page


def test_follow_up_example_names_all_current_heads_for_the_member(board):
    board['member'] = '陈'
    page = render(board, 'markdown')
    update = parse_update(page.split('~~~text\n')[1].split('~~~')[0])
    assert update['task'] == 'ui' and update['by'] == '陈'
    assert update['after'] == ['one', 'two']
    assert '写入相册' in page


@pytest.mark.parametrize('kind', ['markdown', 'html'])
def test_a_declaration_can_name_a_revision_even_without_evidence(board, kind):
    board['tasks'][1]['tips'][0]['at'] = 'eda57e9'
    board['tasks'][1]['compared_from'] = '4fec65b'
    page = render(board, kind)
    assert 'eda57e9' in page and '4fec65b' in page


def test_owner_selection_matches_report_and_preserves_other_members(board):
    board['tasks'][1]['owner'] = 'lin'
    board['my_tasks'] = ['album', 'ui']
    page = render(board, 'html')
    assert page.count(' mine">') == 2
    assert '核对接口' in page


def test_large_plan_still_gives_a_copyable_example(board):
    board['tasks'][0]['assumptions'] = {f'k{i}': 'a' * 200 for i in range(100)}
    page = render(board, 'markdown')
    sample = parse_update(page.split('~~~text\n')[1].split('~~~')[0])
    assert sample['task'] == 'album' and sample['by'] == 'Lin'


def test_shared_snapshot_explains_when_to_refresh(board):
    assert 'team refresh' in render(board, 'markdown')
    board['mode'] = 'local'
    assert 'team refresh' not in render(board, 'markdown')


@pytest.mark.parametrize('kind', ['markdown', 'html'])
def test_local_snapshot_has_no_fabricated_confirmations(board, kind):
    board.update(mode='local', member='', disagreements=[], overlaps=[], decisions={}, base=None,
                 ready=[], dirty=False)
    board['tasks'] = [dict(board['tasks'][0], id='other', assumptions={}, status='review',
                          impact='unavailable', owner='')]
    page = render(board, kind)
    assert '本地' in page and '未分配' in page and '无法' in page
    assert 'None' not in page and '未提交' not in page and 'task: other' in page
    assert 'receipt=hold' not in page


@pytest.mark.parametrize('kind', ['markdown', 'html'])
def test_external_fields_cannot_escape_as_links_elements_or_fences(board, kind):
    attack = '</style><script>alert(1)</script>\r\n~~~\n![x](https://bad) | @all #123\u202e'
    board.update(goal=attack, member=attack, decisions={attack: attack})
    board['tasks'][0].update(owner=attack, task=attack, assumptions={'key': attack})
    board['tasks'][1]['tips'][0]['note'] = attack
    page = render(board, kind)
    assert '<script' not in page and '&lt;script&gt;' in page and '\u202e' not in page
    if kind == 'markdown':
        assert '![x](' not in page and '@all' not in page and page.count('~~~') == 2
        assert '#123' not in page


def test_html_offers_offline_keyboard_filters_and_renders_every_task(board):
    class Elements(HTMLParser):
        def handle_starttag(self, tag, attrs):
            assert tag not in ('script', 'iframe', 'link', 'img')
            if tag == 'input' and dict(attrs).get('type') == 'radio':
                controls.append(dict(attrs)['id'])
            if tag == 'label':
                labels.add(dict(attrs)['for'])

    controls, labels = [], set()
    page = render(board, 'html')
    Elements().feed(page)
    assert len(controls) >= 3 and labels.issuperset(controls)
    assert 'viewport' in page and '@media' in page and ':checked' in page
    assert page.count('<article') == len(board['tasks'])


def test_timeline_defaults_to_latest_with_independent_filters(board):
    from app import team_render

    ids, labels, checked = [], [], {}

    class Elements(HTMLParser):
        def handle_starttag(self, tag, attrs):
            attributes = dict(attrs)
            assert tag not in ('script', 'iframe', 'link', 'img')
            if 'id' in attributes:
                ids.append(attributes['id'])
            if tag == 'label':
                labels.append(attributes['for'])
            if tag == 'input' and 'checked' in attributes:
                assert attributes['name'] not in checked
                checked[attributes['name']] = attributes['id']

    attack = '</label><script>alert(1)</script>'
    page = team_render.timeline([(attack, '发现分歧', board), ('验收', attack, board)])
    Elements().feed(page)
    assert len(ids) == len(set(ids)) and set(labels) <= set(ids)
    assert checked['stage'] == 'stage-2'
    assert len(checked) == 3  # One stage switcher, two independent task filters.
    assert page.count('&lt;script&gt;') >= 2 and page.count('我的清单') == 2
    assert page.count('<!doctype html>') == 1 and 'default-src \'none\'' in page
