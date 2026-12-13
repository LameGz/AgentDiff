"""Real local Git repositories and isolated exchange directories. No provider or network."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import pytest

from app import main, mcp


def git(path, *args):
    return subprocess.check_output(
        ['git', '-C', str(path), '-c', 'user.name=test', '-c', 'user.email=test@example.invalid',
         '-c', 'commit.gpgSign=false', *args], text=True, encoding='utf-8').strip()


@pytest.fixture
def repos(tmp_path, monkeypatch):
    monkeypatch.setenv('AGENT_TREE_HANDOFF_DIR', str(tmp_path / 'exchange'))
    monkeypatch.setenv('AGENT_TREE_DATA', str(tmp_path / 'private'))
    desk, home, other = [tmp_path / machine / 'app' for machine in ('desk', 'home', 'other')]
    desk.mkdir(parents=True)
    git(desk, 'init', '-q', '-b', 'main')
    (desk / 'app.txt').write_text('file contents never shared', encoding='utf-8')
    git(desk, 'add', 'app.txt')
    git(desk, 'commit', '-qm', 'initial')
    for target in (home, other):
        target.parent.mkdir()
        git(target.parent, 'clone', '-q', '--no-local', str(desk), target.name)
    git(desk, 'remote', 'add', 'origin', 'https://user:private-value@example.org/team/app.git')
    git(home, 'remote', 'set-url', 'origin', 'git@example.org:team/app.git')
    git(other, 'remote', 'set-url', 'origin', 'git@example.org:other/app.git')
    return desk, home, other


def cli(capsys, repo, action='resume', *flags, task='export', fails=False):
    cmd = ['handoff', action, '--workspace', str(repo), '--task', task, *flags]
    if fails:
        with pytest.raises(SystemExit) as exc:
            main.main(cmd)
        output = capsys.readouterr()
        assert exc.value.code != 0 and not output.out
        return output.err
    main.main(cmd)
    return json.loads(capsys.readouterr().out)


def save(capsys, repo, msg='批次快照已完成', *flags, **kwargs):
    return cli(capsys, repo, 'save', '--done', msg, '--next', '核对相册', *flags, **kwargs)


def test_registered_as_cli_and_mcp():
    assert 'handoff' in main.build_parser()._subparsers._group_actions[0].choices
    assert any(t['name'] == 'agentdiff_handoff' for t in mcp.TOOLS)


def test_across_paths_clients_and_transports(repos, capsys, monkeypatch, tmp_path):
    desk, home, _ = repos
    assert cli(capsys, home)['status'] == 'missing'
    packet = save(capsys, desk, '完成快照', '--decision', '不含切图', '--blocker', '相册状态未知')
    assert packet['status'] == 'saved'
    monkeypatch.setenv('AGENT_TREE_WORKSPACE', str(home))
    result = json.loads(mcp._dispatch('agenttree_handoff', {'action': 'resume', 'task': 'export', '_meta': {}}))
    assert result['status'] == 'ready' and result['heads'] == [packet['id']]
    assert result['notes'] == dict(done='完成快照', next='核对相册', decision='不含切图', blocker='相册状态未知')
    events = list((tmp_path / 'exchange').rglob('events.jsonl'))
    assert len(events) == 1
    raw = events[0].read_text(encoding='utf-8')
    assert json.loads(raw)['type'] == 'handoff.saved'
    assert not any(item in raw for item in ('private-value', 'example.org', 'file contents', 'desk', str(tmp_path)))
    assert not git(home, 'status', '--porcelain') and not git(desk, 'status', '--porcelain')


def test_same_name_fork_task_branch_and_mcp_do_not_mix(repos, capsys, monkeypatch):
    desk, home, other = repos
    save(capsys, desk)
    assert cli(capsys, other)['status'] == 'missing'  # identical commit, different owner
    assert cli(capsys, home, task='another')['status'] == 'missing'
    git(home, 'switch', '-qc', 'lab')
    assert cli(capsys, home)['status'] == 'missing'
    monkeypatch.setenv('AGENT_TREE_WORKSPACE', str(other))
    with pytest.raises(ValueError):
        mcp._dispatch('agenttree_handoff', {'action': 'resume', 'task': 'export', 'workspace': str(desk)})
    assert '批次快照' not in mcp._dispatch('agenttree_handoff', {'action': 'resume', 'task': 'export'})


@pytest.mark.parametrize('case,reason', [('dirty_source','source_dirty'), ('staged','target_dirty'),
                                         ('untracked','target_dirty'), ('advanced','head_changed')])
def test_uncertain_code_needs_review(repos, capsys, case, reason):
    desk, home, _ = repos
    if case == 'dirty_source':
        (desk / 'app.txt').write_text('changed', encoding='utf-8')
    save(capsys, desk)
    if case in ('staged','untracked'):
        (home / 'new.txt').write_text('local work', encoding='utf-8')
        if case == 'staged':
            git(home, 'add', 'new.txt')
    if case == 'advanced':
        git(home, 'commit', '-qm', 'next', '--allow-empty')
    result = cli(capsys, home)
    assert result['status'] == 'review' and reason in result['reasons']
    assert '批次快照' not in str(result) and 'notes' not in result
    assert '批次快照' in str(cli(capsys, home, 'resume', '--inspect'))


def test_handoff_respects_git_fetch_url_rewrites(repos, capsys):
    desk, home, other = repos
    for repo, server in ((desk, 'one'), (home, 'two')):
        git(repo, 'remote', 'set-url', 'origin', 'https://alias.invalid/team/app.git')
        git(repo, 'config', f'url.https://{server}.invalid/.insteadOf', 'https://alias.invalid/')
        assert git(repo, 'remote', 'get-url', 'origin') == f'https://{server}.invalid/team/app.git'
    git(other, 'remote', 'set-url', 'origin', 'git@one.invalid:team/app.git')
    save(capsys, desk)
    result = cli(capsys, home)
    assert result['status'] == 'missing' and 'notes' not in result
    assert cli(capsys, other)['status'] == 'ready'


def test_handoff_uses_first_fetch_url_when_backup_is_shared(repos, capsys):
    desk, home, other = repos
    for repo in (desk, other):
        git(repo, 'remote', 'set-url', '--add', 'origin', 'https://mirror.invalid/shared.git')
    save(capsys, desk)
    result = cli(capsys, other)
    assert result['status'] == 'missing' and 'notes' not in result
    assert cli(capsys, home)['status'] == 'ready'


@pytest.mark.parametrize('flag', ['--assume-unchanged', '--skip-worktree'])
def test_hidden_index_changes_do_not_resume_as_ready(repos, capsys, flag):
    desk, home, _ = repos
    save(capsys, desk)
    git(home, 'update-index', flag, 'app.txt')
    (home / 'app.txt').write_text('hidden local change', encoding='utf-8')
    assert git(home, 'status', '--porcelain') == ''
    result = cli(capsys, home)
    assert result['status'] == 'review' and 'target_dirty' in result['reasons']
    assert 'notes' not in result
    assert save(capsys, home, task='other')['dirty'] is True
    assert 'source_dirty' in cli(capsys, desk, task='other')['reasons']


def test_deep_exchange_path_supports_save_and_resume(repos, capsys, monkeypatch, tmp_path):
    desk, home, _ = repos
    # Let the test clean up long paths even on Windows hosts with MAX_PATH enabled.
    parent = str(tmp_path.resolve())
    if os.name == 'nt' and not parent.startswith('\\\\'):
        parent = '\\\\?\\' + parent
    with tempfile.TemporaryDirectory(dir=parent) as folder:
        exchange = Path(folder.removeprefix('\\\\?\\')) / ('sync-' * 25)
        monkeypatch.setenv('AGENT_TREE_HANDOFF_DIR', str(exchange))
        first = save(capsys, desk)
        assert cli(capsys, home)['heads'] == [first['id']]
        second = save(capsys, home, '复核完成', '--after', first['id'])
        assert cli(capsys, desk)['heads'] == [second['id']]


def test_later_save_requires_observed_head(repos, capsys, monkeypatch):
    desk, home, _ = repos
    previous = save(capsys, desk)
    monkeypatch.setenv('AGENT_TREE_WORKSPACE', str(home))
    res = mcp._dispatch('agenttree_handoff', {'action': 'save', 'task': 'export', 'done': '确认完成',
                                             'next': '验收', 'after': [previous['id']]})
    assert json.loads(res)['status'] == 'saved'
    assert 'after' in save(capsys, desk, '已过时', '--after', previous['id'], fails=True)
    assert 'after' in save(capsys, desk, '覆盖', fails=True)
    assert cli(capsys, desk)['notes']['done'] == '确认完成'


def test_two_offline_writers_require_explicit_merge(repos, capsys, monkeypatch, tmp_path):
    desk, home, _ = repos
    first = save(capsys, desk)
    left, right = tmp_path / 'exchange', tmp_path / 'copy'
    shutil.copytree(left, right)
    a = save(capsys, desk, '方向一', '--after', first['id'])
    monkeypatch.setenv('AGENT_TREE_HANDOFF_DIR', str(right))
    b = save(capsys, home, '方向二', '--after', first['id'])
    shutil.copytree(left, right, dirs_exist_ok=True)
    result = cli(capsys, home)
    assert result['status'] == 'conflict' and sorted(result['heads']) == sorted([a['id'], b['id']])
    assert '方向' not in str(result)
    inspect = str(cli(capsys, home, 'resume', '--inspect'))
    assert '方向一' in inspect and '方向二' in inspect
    monkeypatch.setenv('AGENT_TREE_WORKSPACE', str(home))
    with pytest.raises(ValueError, match='CLI'):
        mcp._dispatch('agenttree_handoff', {'action': 'save', 'task': 'export', 'done': '自动合并',
                                            'next': '验收', 'after': result['heads']})
    save(capsys, home, '人工合并', '--after', a['id'], '--after', b['id'])
    assert cli(capsys, home)['notes']['done'] == '人工合并'


def test_malformed_or_incomplete_replica_never_falls_back(repos, capsys, tmp_path):
    desk, home, _ = repos
    first = save(capsys, desk)
    event = next((tmp_path / 'exchange').rglob('events.jsonl'))
    save(capsys, desk, 'second', '--after', first['id'])
    original = event.read_text(encoding='utf-8')
    event.write_text(original.replace('批次快照', '被修改'), encoding='utf-8')
    assert cli(capsys, home, fails=True)
    event.unlink()
    assert cli(capsys, home, fails=True)


def test_no_project_guessing_or_sensitive_notes(repos, capsys, tmp_path):
    desk, home, _ = repos
    assert save(capsys, desk, 'sk-' + 'a' * 30, fails=True)
    assert save(capsys, desk, ' ', fails=True)
    assert save(capsys, desk, task='../app', fails=True)
    git(desk, 'remote', 'remove', 'origin')
    assert 'origin' in save(capsys, desk, fails=True)
    git(home, 'checkout', '-q', '--detach')
    assert cli(capsys, home, fails=True)
    assert not list(tmp_path.rglob('events.jsonl'))


def test_mcp_keeps_launch_scope_when_service_changes_directory(repos, monkeypatch):
    desk, _, other = repos
    monkeypatch.chdir(desk.parent)
    monkeypatch.setenv('AGENT_TREE_WORKSPACE', desk.name)
    monkeypatch.setenv('AGENT_TREE_HANDOFF_DIR', '../private-sync')
    monkeypatch.setattr(main, '_prepare_home', lambda: os.chdir(other))
    seen = {}
    def observe():
        seen['repo'] = Path(os.environ['AGENT_TREE_WORKSPACE']).resolve()
        seen['exchange'] = Path(os.environ['AGENT_TREE_HANDOFF_DIR']).resolve()
    monkeypatch.setattr(mcp, 'main', observe)
    main.main(['mcp'])
    assert seen == {'repo': desk, 'exchange': desk.parents[1] / 'private-sync'}


def test_reject_project_local_exchange_and_copied_scope(repos, capsys, tmp_path, monkeypatch):
    desk, _, other = repos
    exchange = tmp_path / 'exchange'
    saved = save(capsys, desk)
    different = cli(capsys, other)
    shutil.copytree(exchange / saved['scope'][:32], exchange / different['scope'][:32])
    assert '范围' in cli(capsys, other, fails=True)
    monkeypatch.setenv('AGENT_TREE_HANDOFF_DIR', str(desk / 'shared'))
    assert '私有目录' in save(capsys, desk, task='another', fails=True)
    assert not (desk / 'shared').exists()


def test_nested_workspace_and_rename_with_header_like_name(repos, capsys):
    desk, home, _ = repos
    (desk / 'component').mkdir()
    git(desk, 'mv', 'app.txt', '# a')
    git(desk, 'commit', '-qm', 'rename')
    git(desk, 'mv', '# a', 'new.txt')
    saved = save(capsys, desk / 'component')
    assert saved['dirty'] and cli(capsys, home)['scope'] == saved['scope']


def plan_file(tmp_path, name='source'):
    path = tmp_path / (name + '.json')
    path.write_text(json.dumps({'tasks': [
        {'id': name, 'task': 'private plan details', 'needs': [], 'contract': {'write_paths': ['app.txt']}},
        {'id': 'independent', 'task': 'other', 'needs': [], 'contract': {'read_paths': ['other.txt']}},
        {'id': 'consumer', 'task': 'reads response', 'needs': [name], 'contract': {'write_paths': ['ui']}}
    ]}), encoding='utf-8')
    return str(path)


def test_plan_bound_across_clients_and_kept_after_existing_save(repos, tmp_path, capsys, monkeypatch):
    desk, home, other = repos
    previous = save(capsys, desk)
    packet = save(capsys, desk, '已绑定', '--plan', plan_file(tmp_path), '--after', previous['id'])
    assert packet['task_count'] == 3
    assert cli(capsys, home)['status'] == 'ready'
    assert cli(capsys, other)['status'] == 'missing'
    raw = ''.join(p.read_text(encoding='utf-8') for p in (tmp_path / 'exchange').rglob('events.jsonl'))
    assert 'private plan details' not in raw and 'app.txt' not in raw and 'other.txt' not in raw
    monkeypatch.setenv('AGENT_TREE_WORKSPACE', str(home))
    with pytest.raises(ValueError):
        mcp._dispatch('agenttree_handoff', {'action': 'save', 'task': 'export', 'plan': plan_file(tmp_path)})
    save(capsys, home, '新摘要', '--after', packet['id'])
    (home / 'app.txt').write_text('new contract', encoding='utf-8')
    git(home, 'commit', '-qam', 'change')
    res = cli(capsys, home)
    assert 'notes' not in res and '新摘要' not in str(res)
    assert res['status'] == 'review' and res['reasons'] == ['head_changed']
    assert [(t['id'], t['status']) for t in res['impact']['tasks']] == [
        ('source', 'direct'), ('independent', 'unaffected'), ('consumer', 'downstream')]
    assert json.loads(mcp._dispatch('agenttree_handoff', {'action':'resume','task':'export'})) == res
    (home / 'untracked').write_text('local work', encoding='utf-8')
    dirty = cli(capsys, home)
    assert dirty['impact'] == {'status': 'unavailable', 'reason': 'target_dirty'}
    assert 'notes' not in dirty


def test_plan_rejects_missing_history_and_bad_inputs(repos, tmp_path, capsys):
    desk, home, _ = repos
    git(desk, 'commit', '--allow-empty', '-qm', 'not transferred')
    bad = tmp_path / 'wrong.json'
    bad.write_text('not a plan', encoding='utf-8')
    assert 'JSON' in save(capsys, desk, '测试', '--plan', str(bad), fails=True)
    assert cli(capsys, home)['status'] == 'missing'
    save(capsys, desk, '测试', '--plan', plan_file(tmp_path))
    result = cli(capsys, home)
    assert result['impact'] == {'status': 'unavailable', 'reason': 'history_unavailable'}
    assert result['status'] == 'review' and 'notes' not in result


def test_plan_conflicts_require_explicit_choice(repos, tmp_path, monkeypatch, capsys):
    desk, home, _ = repos
    first_store, second_store = tmp_path / 'exchange', tmp_path / 'other-store'
    left = save(capsys, desk, 'A', '--plan', plan_file(tmp_path, 'alpha'))
    monkeypatch.setenv('AGENT_TREE_HANDOFF_DIR', str(second_store))
    right = save(capsys, home, 'B', '--plan', plan_file(tmp_path, 'beta'))
    shutil.copytree(first_store, second_store, dirs_exist_ok=True)
    conflict = cli(capsys, home)
    assert conflict['status'] == 'conflict' and 'impact' not in conflict and 'alpha' not in str(conflict)
    inspected = cli(capsys, home, 'resume', '--inspect')
    assert all('graph' not in row for row in inspected['candidates'].values())
    parents = ['--after', left['id'], '--after', right['id']]
    assert '--plan' in save(capsys, home, 'merge', *parents, fails=True)
    save(capsys, home, 'merge', *parents, '--plan', plan_file(tmp_path, 'chosen'))
    assert cli(capsys, home)['status'] == 'ready'


def test_bound_plan_uses_workspace_relative_paths(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv('AGENT_TREE_HANDOFF_DIR', str(tmp_path / 'share'))
    repo = tmp_path / 'repo'
    component = repo / 'component'
    component.mkdir(parents=True)
    git(repo, 'init', '-q', '-b', 'main')
    git(repo, 'remote', 'add', 'origin', 'git@example.org:team/app.git')
    git(repo, 'commit', '--allow-empty', '-qm', 'start')
    save(capsys, component, 'in component', '--plan', plan_file(tmp_path))
    (component / 'app.txt').write_text('new', encoding='utf-8')
    git(repo, 'add', 'component/app.txt')
    git(repo, 'commit', '-qm', 'next')
    report = cli(capsys, repo)['impact']
    assert [r['status'] for r in report['tasks']] == ['direct', 'unaffected', 'downstream']


def test_ssh_home_directories_do_not_share_a_scope():
    from app.handoff import _origin
    web = _origin('https://user:private@example.org/team/app.git')
    assert web == _origin('git@example.org:team/app.git')
    assert web == _origin('ssh://git@example.org/team/app.git')
    assert len({web, _origin('alice@example.org:team/app.git'),
                _origin('bob@example.org:team/app.git'),
                _origin('ssh://bob@example.org/team/app.git')}) == 4
