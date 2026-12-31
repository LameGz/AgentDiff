"""A Git-only participant must be as visible as a tool user, without sharing private notes."""
import json
from pathlib import Path
import stat
import subprocess
from types import SimpleNamespace

import pytest

from app import main, mcp, team, team_render, team_store


def git(root, *args):
    return subprocess.check_output(
        ['git', '-C', str(root), '-c', 'user.name=Git Only', '-c', 'user.email=git@example.invalid',
         '-c', 'commit.gpgsign=false', *args], encoding='utf-8').strip()


def commit(root):
    git(root, 'add', '.')
    git(root, 'commit', '-qm', 'ordinary change')
    return git(root, 'rev-parse', 'HEAD')


@pytest.fixture
def repo(tmp_path):
    folder = tmp_path / 'project'
    folder.mkdir()
    git(folder, 'init', '-q')
    for name in ('album', 'resume', 'win'):
        (folder / f'{name}.py').write_text('version = 1\n')
    commit(folder)
    return folder


@pytest.fixture
def plan(tmp_path):
    tasks = [dict(id=name, task=name, owner=name.title(), needs=['album'] if name == 'resume' else [],
                  contract=dict(write_paths=[name + '.py'])) for name in ('album', 'resume', 'win')]
    filename = tmp_path / 'plan.json'
    filename.write_text(json.dumps(dict(goal='Export', tasks=tasks)))
    return filename


def rows(repo, **kwargs):
    return {row['id']: row for row in team.brief(repo, **kwargs)['tasks']}


def edit(path, change):
    obj = json.loads(path.read_text(encoding='utf-8'))
    change(obj)
    path.write_text(json.dumps(obj), encoding='utf-8')


def test_local_is_invisible_and_git_only_change_reaches_dependents(repo, plan, monkeypatch):
    team.init(repo, plan=plan)
    assert team.brief(repo)['ready'] == ['album', 'win']
    team.update(repo, task='win', by='Me', state='doing', note='private-note')
    assert git(repo, 'status', '--porcelain') == ''
    monkeypatch.setenv('AGENT_TREE_WORKSPACE', str(repo))
    with pytest.raises(ValueError):
        mcp._dispatch('agenttree_team', {})
    (repo / 'album.py').write_text('version = 2\n')
    commit(repo)
    result = rows(repo)
    assert result['album']['status'] == 'review'
    assert result['album']['changed_paths'] == ['album.py']
    assert result['resume']['impact'] == 'downstream'
    assert result['win']['status'] == 'doing'
    assert result['win']['impact'] == 'unaffected'
    team.share(repo)
    assert 'private-note' not in (repo / 'TEAM/README.md').read_text(encoding='utf-8')
    assert not rows(repo)['win']['heads']
    assert rows(repo, mode='local')['win']['tips'][0]['note'] == 'private-note'
    assert any(t['name'] == 'agentdiff_team' for t in mcp.TOOLS)
    result = mcp._dispatch('agenttree_team', {'member': 'Win'})
    assert 'private-note' not in result and json.loads(result)['mode'] == 'shared'
    assert json.loads(result)['my_tasks'] == ['win']
    assert json.loads(result)['tasks'][0]['handoff_to'] == ['resume（Resume）']
    for args in ({'workspace': '.'}, {'mode': 'local'}, {'action': 'update'}, {'member': []}):
        with pytest.raises(ValueError):
            mcp._dispatch('agenttree_team', args)
    with pytest.raises(ValueError):
        team.share(repo)


def test_before_code_disagreement_overlap_and_explicit_resolution(repo, plan):
    def different_views(obj):
        a, b, c = obj['tasks']
        a['assumptions'] = {'receipt': 'hold'}
        b['assumptions'] = {'receipt': 'retry'}
        c['contract']['write_paths'] = ['src']
        b['contract']['write_paths'] += ['src/x.py']
        a['contract']['read_paths'] = ['src/x.py']
    edit(plan, different_views)
    team.init(repo, plan=plan, shared=True)
    report = team.brief(repo)
    assert report['overlaps'] == [dict(tasks=['resume', 'win'], path='src/x.py')]
    assert report['disagreements'][0]['unresolved'] == ['album', 'resume']
    assert report['ready'] == ['win']
    edit(repo / 'TEAM/plan.json', lambda obj: obj.update(decisions={'receipt': 'hold'}))
    assert rows(repo)['album']['status'] == 'ready'
    assert rows(repo)['resume']['status'] == 'align'
    folder = repo / 'TEAM/updates'
    folder.mkdir(exist_ok=True)
    (folder / 'manual.md').write_text(
        'task: resume\nby: Pat\nstate: open\nafter: start\nassume: receipt=hold\n\nNo retries.\n')
    assert rows(repo)['resume']['status'] == 'waiting'
    assert not team.brief(repo)['disagreements']
    with pytest.raises(ValueError):
        team.update(repo, task='resume', by='Pat', state='doing', note='local only')
    team.refresh(repo)
    readme = repo / 'TEAM/README.md'
    assert 'manual' in readme.read_text(encoding='utf-8')
    readme.write_text('Hand edited')
    with pytest.raises(ValueError):
        team.refresh(repo)
    assert readme.read_text() == 'Hand edited'


def test_parallel_claims_and_explicit_merge(repo, plan):
    team.init(repo, plan=plan, shared=True)
    folder = repo / 'TEAM/updates'
    folder.mkdir(exist_ok=True)
    for name in ('Kai', 'Lin'):
        (folder / f'{name}.md').write_text(
            f'task: album\nby: {name}\nstate: doing\nafter: start\n\nPicked it up.\n')
    assert rows(repo)['album']['status'] == 'conflict'
    fields = dict(task='album', shared=True, by='Lin', state='doing', note='Kai reviews')
    with pytest.raises(ValueError):
        team.update(repo, **fields, after=['Kai'])
    team.update(repo, **fields, after=['Kai', 'Lin'])
    assert rows(repo)['album']['status'] == 'doing'


def test_review_chain_dirty_and_outdated_evidence(repo, plan):
    team.init(repo, plan=plan, shared=True)
    submit = dict(shared=True, task='album', by='Kai', state='submitted', note='ready', evidence='test passed')
    accept = dict(shared=True, task='album', by='Lin', state='accepted', note='checked', evidence='ran test')
    first = team.update(repo, **submit)['id']
    with pytest.raises(ValueError):
        team.update(repo, **{**accept, 'by': 'Kai'}, after=[first])
    commit(repo)  # shared records alone must not invalidate the submission
    (repo / 'album.py').write_text('version = 2\n')
    assert team.brief(repo)['dirty']
    with pytest.raises(ValueError):
        team.update(repo, **accept, after=[first])
    commit(repo)
    with pytest.raises(ValueError):
        team.update(repo, **accept, after=[first])
    second = team.update(repo, **submit, after=[first])['id']
    team.update(repo, **accept, after=[second])
    # The provider was checked against v2. The consumer still needs to look at v2 itself.
    result = rows(repo)
    assert result['album']['status'] == 'accepted'
    assert not result['resume']['waiting_for']
    assert result['resume']['status'] == 'review'
    team.update(repo, shared=True, task='resume', state='open', by='Pat',
                note='Checked the new album contract and updated the plan.')
    assert 'resume' in team.brief(repo)['ready']
    (repo / 'album.py').write_text('version = 3\n')
    commit(repo)
    assert rows(repo)['album']['status'] == 'review'
    assert 'resume' not in team.brief(repo)['ready']


def test_unsafe_input_and_collisions(repo, plan):
    for field in (dict(unknown='personal'), dict(tasks=[dict(id='a', task='x', needs=['z'])]),
                  dict(tasks=[dict(id='a', task='x', contract={'write_paths': ['../x']})])):
        plan.write_text(json.dumps(dict(goal='Export', **field)))
        with pytest.raises(ValueError):
            team.init(repo, plan=plan, shared=True)
        assert not (repo / 'TEAM').exists()
    (repo / 'TEAM').mkdir()
    with pytest.raises(ValueError):
        team.init(repo, goal='solo', watch=['win.py'], shared=True)
    assert not list((repo / 'TEAM').iterdir())


def test_cli_missing_history_and_local_defaults(repo, capsys):
    def run(*args):
        main.main(['team', *args, '--workspace', str(repo)])
        return capsys.readouterr().out
    run('init', '--goal', 'Solo', '--watch', 'album.py', '--owner', 'Me')
    assert 'Solo' in run('brief')
    assert '<html' in run('brief', '--format', 'html').lower()
    assert json.loads(run('brief', '--format', 'json'))['mode'] == 'local'
    run('share')
    run('update', '--shared', '--task', 'work', '--by', 'Me', '--state', 'doing',
        '--note', 'Busy', '--assume', 'receipt=hold')
    assert rows(repo)['work']['assumptions'] == {'receipt': 'hold'}
    edit(repo / 'TEAM/plan.json', lambda obj: obj.update(base='f' * 40))
    row = rows(repo)['work']
    assert row['status'] == 'review' and row['impact'] == 'unavailable'
    assert 'history_diverged' not in str(row)


@pytest.mark.parametrize('tag,allowed', [
    (0x9000001A, True), (0x9000301A, True), (0xA000000C, False), (0xA0000003, False),
])
def test_windows_cloud_files_allowed_but_junctions_and_links_rejected(tag, allowed):
    info = SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT,
                           st_reparse_tag=tag)
    path = SimpleNamespace(lstat=lambda: info)
    if allowed:
        assert team_store._regular(path) is path
    else:
        with pytest.raises(ValueError):
            team_store._regular(path)


def test_dangling_links_still_rejected(tmp_path):
    link = tmp_path / 'dangling'
    try:
        link.symlink_to(tmp_path / 'absent')
    except OSError as exc:
        if getattr(exc, 'winerror', None) == 1314:
            pytest.skip('Windows symlink privilege unavailable')
        raise
    with pytest.raises(ValueError):
        team_store._regular(link)


def test_squashed_submission_requires_new_evidence_even_with_same_tree(repo, plan):
    team.init(repo, plan=plan)
    git(repo, 'commit', '--allow-empty', '-qm', 'topic')
    submission = dict(task='album', by='Kai', state='submitted', note='done', evidence='tested')
    old = team.update(repo, **submission)['id']
    git(repo, 'commit', '--amend', '--allow-empty', '-qm', 'squash')
    report = team.brief(repo)
    row = report['tasks'][0]
    assert (row['status'], row['impact'], row['reason']) == ('review', 'unavailable', 'history_diverged')
    for text in (team_render.markdown(report), team_render.html(report)):
        assert 'squash' in text and 'rebase' in text and 'team update --after' in text
    with pytest.raises(ValueError, match='history_diverged'):
        team.update(repo, task='album', by='Lin', state='accepted', note='checked',
                    evidence='test', after=[old])
    new = team.update(repo, **submission, after=[old])
    assert new['status'] == 'submitted' and new['at'] == git(repo, 'rev-parse', 'HEAD')


def test_rewritten_plan_baseline_requires_explicit_recheck(repo, plan):
    team.init(repo, plan=plan)
    git(repo, 'commit', '--amend', '-qm', 'rewrite root')
    row = rows(repo)['album']
    assert row['status'] == 'review' and row['reason'] == 'history_diverged'
    assert 'plan.json' in str(row['issues']) and 'base' in str(row['issues'])
    assert '--after' not in str(row['issues'])
    with pytest.raises(ValueError, match='history_diverged'):
        team.share(repo)


def test_unlisted_consumer_found_from_git_imports(repo, plan):
    (repo / 'resume.py').write_text('from album import version\n')
    commit(repo)
    edit(plan, lambda data: data['tasks'][1].update(needs=[]))
    team.init(repo, plan=plan)
    (repo / 'album.py').write_text('version = 2\n')
    commit(repo)
    result = rows(repo)
    assert result['resume']['needs'] == []  # inferred impact does not assign work
    assert result['resume']['impact'] in ('direct', 'downstream')
    assert result['resume']['status'] == 'review'
    assert result['resume']['changed_paths'] == ['album.py']
    assert result['win']['status'] == 'ready'


def test_five_independent_clients_see_the_same_shared_plan(repo, tmp_path, monkeypatch):
    example = Path(__file__).resolve().parents[1] / 'docs/examples/team-five.json'
    team.init(repo, goal='Private plan A', watch=['album.py'])
    team.init(repo, plan=example, shared=True)
    commit(repo)
    reports = []
    for task in json.loads(example.read_text(encoding='utf-8'))['tasks']:
        # Five independent copies have different private plans and one common Git history.
        target = tmp_path / task['id']
        git(tmp_path, 'clone', '-q', '--no-local', str(repo), target.name)
        with pytest.raises(ValueError):
            team.brief(target, mode='local')
        private = 'Private plan ' + task['id']
        team.init(target, goal=private, watch=['album.py'])
        assert team.brief(target, mode='local')['goal'] == private
        monkeypatch.setenv('AGENT_TREE_WORKSPACE', str(target))
        current = json.loads(mcp._dispatch('agenttree_team', {'member': task['owner']}))
        assert 'Private plan' not in str(current)
        assert current['my_tasks'] == [task['id']]
        reports.append(current['tasks'])
    assert all(rows == reports[0] for rows in reports)
    assert reports[0][0]['handoff_to'] == ['resume（陈默）']
    assert team.brief(repo, mode='local')['goal'] == 'Private plan A'


def test_plan_auto_topo_sort_team_decide_and_dirty_decoupling(repo, tmp_path, capsys):
    # Reverse order: consumer listed BEFORE its dependency.
    unordered = tmp_path / 'unordered.json'
    unordered.write_text(json.dumps(dict(goal='Ordered automatically', tasks=[
        dict(id='resume', task='Resume', owner='Chen', needs=['album'],
             assumptions={'receipt': 'retry'}, contract=dict(write_paths=['resume.py'])),
        dict(id='album', task='Album', owner='Lin', needs=[],
             assumptions={'receipt': 'hold'}, contract=dict(write_paths=['album.py'])),
        dict(id='win', task='Win', owner='Zhou', needs=[],
             contract=dict(write_paths=['win.py'])),
    ])), encoding='utf-8')
    team.init(repo, plan=unordered, shared=True)
    brief = team.brief(repo)
    assert [t['id'] for t in brief['tasks']] == ['album', 'resume', 'win']
    assert brief['disagreements'][0]['key'] == 'receipt'

    # Confirm decision via CLI without hand-editing TEAM/plan.json.
    main.main(['team', 'decide', '--workspace', str(repo), '--shared', 'receipt=hold'])
    out = json.loads(capsys.readouterr().out)
    assert out['decisions'] == {'receipt': 'hold'}
    assert out['unresolved_disagreements'] == 1
    assert rows(repo)['album']['status'] == 'ready'
    assert rows(repo)['resume']['status'] == 'align'

    # Dirty checkout warns at top level without flipping unrelated ready tasks to review,
    # while still blocking new submissions/acceptances.
    (repo / 'untracked.txt').write_text('wip\n', encoding='utf-8')
    dirty_brief = team.brief(repo)
    assert dirty_brief['dirty'] is True
    assert {r['id']: r['status'] for r in dirty_brief['tasks']}['win'] == 'ready'
    with pytest.raises(ValueError, match='未提交'):
        team.update(repo, shared=True, task='win', by='Zhou', state='submitted',
                    note='done', evidence='ok')
