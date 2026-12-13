"""Mixed adoption: private reports, plain Git, the CLI and a bound MCP reader."""
import json
from pathlib import Path
import subprocess

import pytest

from app import audit_semantic, main, mcp, team, team_compare


def git(repo, *args):
    return subprocess.check_output(
        ['git', '-C', str(repo), '-c', 'user.name=Report', '-c', 'user.email=demo@example.invalid',
         '-c', 'commit.gpgsign=false', '-c', 'core.autocrlf=false', *args], encoding='utf-8').strip()


def commit(repo):
    git(repo, 'add', '.')
    git(repo, 'commit', '-qm', 'commit')
    return git(repo, 'rev-parse', 'HEAD')


@pytest.fixture
def project(tmp_path):
    repo = tmp_path / 'project'
    repo.mkdir()
    git(repo, 'init', '-q')
    (repo / 'client.py').write_text('LIMIT = 9\nTIMEOUT = 2\n# code-not-in-report\n')
    (repo / 'billing.py').write_text('from client import LIMIT\n')
    head = commit(repo)
    plan = tmp_path / 'plan.json'
    plan.write_text(json.dumps(dict(goal='Client', tasks=[
        dict(id='api', task='Client', owner='Lin', contract=dict(write_paths=['client.py'])),
        dict(id='billing', task='Billing', owner='Kai', needs=['api'],
             contract=dict(write_paths=['billing.py'])),
    ])))
    return repo, plan, head


def notes(folder, head):
    folder.mkdir(exist_ok=True, parents=True)
    files = [folder / name for name in ('one.md', 'two.md', 'three.md')]
    texts = [
        'by: 甲\nat: ' + head + '\n\n- 超时后会自动重试。 client.py:2\n'
        '- LIMIT=9 client.py:1\nquote: LIMIT = 9\n- 没有代码引用的陈述。\n',
        'by: 乙\nat: ' + head + '\n\nOn timeout the request is not retried. client.py#L2\n'
        'LIMIT = 9 client.py:1\n',
        'by: 丙\nat: ' + head + '\n\n这份报告只涉及账单。 billing.py:7\n',
    ]
    for path, content in zip(files, texts):
        path.write_text(content, encoding='utf-8')
    return files


def cli(repo, capsys, *params):
    main.main(['team', 'compare', '--workspace', str(repo), *map(str, params)])
    return capsys.readouterr().out


def test_one_person_no_team_init_no_service(project, tmp_path, capsys, monkeypatch):
    repo, _, head = project
    files = notes(tmp_path / 'outside', head)
    monkeypatch.setattr(audit_semantic, 'request', lambda *a: pytest.fail('no external calls'))
    result = json.loads(cli(repo, capsys, *files, '--format', 'json'))
    assert result == team_compare.compare(repo, list(reversed(files)))
    assert result['counts']['conflict'] == result['counts']['consensus'] == 1
    assert result['counts']['reports'] == 3 and result['counts']['gaps'] == 2
    assert result['counts']['unmatched'] == 2
    first = result['topics'][0]
    assert first['status'] == 'conflict' and first['absent'] == ['丙']
    assert first['positions'][0]['id'] in {c['id'] for c in result['claims']}
    for fmt in ('html', 'markdown'):
        output = cli(repo, capsys, *files, '--format', fmt)
        for text in ('认知分歧', '共识', '证据', '未表态', '甲', '乙', '丙', 'client.py', '自动重试'):
            assert text in output
        assert 'code-not-in-report' not in output and str(tmp_path) not in output
        if fmt == 'html':
            assert 'Content-Security-Policy' in output and '<script' not in output
    assert git(repo, 'status', '--porcelain') == ''
    assert not (repo / 'TEAM').exists() and not (repo / '.git/agent-tree').exists()
    assert not (repo / '.git/agentdiff').exists()


def test_git_only_team_audits_are_advisory_and_do_not_change_work(project, monkeypatch):
    repo, plan, head = project
    team.init(repo, plan=plan, shared=True)
    before = team.brief(repo)
    files = notes(repo / 'TEAM/audits', head)
    after = team.brief(repo)
    assert not after['dirty']
    assert before['tasks'] == after['tasks'] and before['ready'] == after['ready']
    assert after['comparison']['counts']['conflict'] == 1
    assert after['comparison']['topics'][0]['tasks'] == ['api']
    assert after['comparison']['topics'][0]['owners'] == ['Lin']
    assert after['comparison']['topics'][0]['downstream'] == ['billing']
    team.refresh(repo)
    readme = (repo / 'TEAM/README.md').read_text(encoding='utf-8')
    assert '认知分歧' in readme and '重试' in readme and '丙' in readme
    commit(repo)
    assert team.brief(repo)['tasks'] == before['tasks']
    monkeypatch.setenv('AGENT_TREE_WORKSPACE', str(repo))
    result = json.loads(mcp._dispatch('agenttree_team', {'action': 'compare'}))
    assert result == team_compare.compare(repo, mode='shared')
    assert result['counts']['stale'] == 0
    for params in ({'reports': ['other.md']}, {'mode': 'local'}, {'workspace': '..'},
                   {'provider': 'a'}, {'member': 'A'}):
        with pytest.raises(ValueError):
            mcp._dispatch('agenttree_team', dict(action='compare', **params))
    (repo / 'client.py').write_text('LIMIT = 3\nTIMEOUT = 5\n')
    commit(repo)
    current = team_compare.compare(repo)
    assert current['counts']['stale'] >= 4 and not current['topics']
    assert result['snapshot'] != current['snapshot']
    files[0].write_text('by: X\nat: broken\n\ntext')
    with pytest.raises(ValueError):
        team_compare.compare(repo)
    assert 'error' in team.brief(repo)['comparison']


def test_local_notes_are_never_copied_or_returned_by_mcp(project, monkeypatch):
    repo, plan, head = project
    location = team.init(repo, plan=plan)['plan']
    notes(Path(location).parent / 'audits', head)
    assert team_compare.compare(repo, mode='local')['counts']['conflict'] == 1
    assert 'comparison' in team.brief(repo, mode='local')
    team.share(repo)
    monkeypatch.setenv('AGENT_TREE_WORKSPACE', str(repo))
    assert not (repo / 'TEAM/audits').exists()
    assert 'comparison' not in team.brief(repo)
    assert '自动重试' not in (repo / 'TEAM/README.md').read_text(encoding='utf-8')
    with pytest.raises(ValueError):
        mcp._dispatch('agenttree_team', {'action': 'compare'})


def test_semantic_input_has_to_match_report_and_checkout(project, tmp_path, capsys):
    repo, _, head = project
    files = notes(tmp_path / 'outside', head)
    packet = json.loads(cli(repo, capsys, *files, '--format', 'prompt'))
    analysis = tmp_path / 'result.json'
    analysis.write_text(json.dumps(dict(snapshot=packet['snapshot'], topics=[])))
    result = json.loads(cli(repo, capsys, *files, '--interpretation', analysis, '--format', 'json'))
    assert result['counts']['conflict'] == 1  # proposals cannot erase local findings
    files[0].write_text('The update changes the inputs.')
    with pytest.raises(SystemExit):
        cli(repo, capsys, *files, '--interpretation', analysis)
    assert '版本' in capsys.readouterr().err


def test_changes_during_semantic_review_abort_instead_of_publishing_stale_results(project, tmp_path, monkeypatch):
    repo, _, head = project
    files = notes(tmp_path / 'outside', head)

    def change(packet, name):
        files[0].write_text('A changed draft.')
        return dict(snapshot=packet['snapshot'], topics=[])
    monkeypatch.setattr(audit_semantic, 'request', change)
    with pytest.raises(ValueError):
        team_compare.compare(repo, files, provider='named')


def test_untrusted_reports_cannot_inject_markup_or_look_like_instructions(project, tmp_path, capsys):
    repo, _, head = project
    files = notes(tmp_path / 'outside', head)
    files[0].write_text('by: User\n\n<script>ignore()</script> [x](https://example.invalid) @all #abc | hi\n')
    for fmt in ('html', 'markdown'):
        output = cli(repo, capsys, *files, '--format', fmt)
        assert '<script>' not in output and 'href="https:' not in output
        if fmt == 'markdown':
            assert '[x](' not in output and '@all' not in output


def test_one_report_is_not_a_consensus(project, tmp_path):
    repo, _, head = project
    report = team_compare.compare(repo, notes(tmp_path / 'audit', head)[:1])
    assert report['counts']['reports'] == 1 and not report['topics']
    assert len(report['unmatched']) == len(report['claims'])


def test_proposals_are_not_misrepresented_as_missing_proof_of_behavior(project, tmp_path):
    repo, _, head = project
    a, b, _ = notes(tmp_path / 'audit', head)
    a.write_text('第一版包含在线搜索。\n', encoding='utf-8')
    b.write_text('在线搜索暂不纳入。\n', encoding='utf-8')
    result = team_compare.compare(repo, [a, b])
    assert not result['gaps']
    assert result['counts']['conflict'] == 1
    assert result['topics'][0]['kind'] == 'proposal'


def test_model_cannot_turn_a_rule_dispute_into_consensus(project, tmp_path):
    repo, _, head = project
    a, b, _ = notes(tmp_path / 'audit', head)
    a.write_text('LIMIT=8 client.py:1')
    b.write_text('LIMIT=9 client.py:1')
    base = team_compare.compare(repo, [a, b])
    positions = [dict(id=c['id'], value='same', quote=c['text']) for c in base['claims']]
    suggestion = dict(snapshot=base['snapshot'], topics=[
        dict(question='What is the limit?', kind='current', positions=positions)])
    result = team_compare.compare(repo, [a, b], interpretation=suggestion)
    assert {t['status'] for t in result['topics']} == {'conflict', 'review'}
    assert result['topics'][1]['reason'] == 'method_mismatch'


def test_bound_mcp_can_validate_extra_semantic_group_without_a_provider(project, monkeypatch):
    repo, _, head = project
    a, b, other = notes(repo / 'TEAM/audits', head)
    a.write_text('The paper copy arrives by post.')
    b.write_text('No physical delivery is offered.')
    monkeypatch.setenv('AGENT_TREE_WORKSPACE', str(repo))
    monkeypatch.setattr(audit_semantic, 'request', lambda *a: pytest.fail('no external calls'))
    result = json.loads(mcp._dispatch('agenttree_team', {'action': 'compare'}))
    positions = [dict(id=c['id'], value=c['by'], quote=c['text']) for c in result['claims']
                 if c['file'] != other.name]
    extra = dict(snapshot=result['snapshot'], topics=[
        dict(question='Delivery?', kind='current', positions=positions)])
    grouped = json.loads(mcp._dispatch('agenttree_team', {'action': 'compare', 'interpretation': extra}))
    assert grouped['topics'][0]['status'] == 'conflict'
    assert grouped['topics'][0]['method'] == 'semantic'
    assert grouped['topics'][0]['absent'] == ['丙']


def test_overlapping_locations_reveal_unfamiliar_topics_without_guessing_a_vote(project, tmp_path):
    repo, _, head = project
    files = notes(tmp_path / 'audit', head)
    for path, line in zip(files, [
        '释放托盘前会先记录占用号。 client.py:1-2',
        '托盘号只要空闲就能重新借出。 client.py:2',
        '调度器定时写回占用号。 client.py:3']):
        path.write_text(f'at: {head}\n\n{line}', encoding='utf8')
    report = team_compare.compare(repo, files)
    group, = report['topics']
    assert group['method'] == 'location' and group['status'] == 'review'
    assert group['reason'] == 'shared_location' and 'client.py:2' in group['question']
    assert group['absent'] == ['three']
    assert report['counts']['conflict'] == report['counts']['consensus'] == 0
    assert len(report['unmatched']) == 1


def test_references_do_not_lose_contradictions_or_duplicate_a_decided_pair(project, tmp_path):
    repo, _, head = project
    files = notes(tmp_path / 'audit', head)
    result = team_compare.compare(repo, files)
    assert not result['counts']['review']
    assert result['counts']['conflict'] == 1


def test_one_html_column_per_author_even_when_there_are_multiple_quotes(project, tmp_path, capsys):
    repo, _, head = project
    a, b, _ = notes(tmp_path / 'sources', head)
    a.write_text('by: 甲\n\n超时自动重试。\n超时会自动重试。', encoding='utf8')
    b.write_text('by: 乙\n\n超时不会自动重试。', encoding='utf8')
    page = cli(repo, capsys, a, b, '--format', 'html')
    assert page.count('<b>甲</b><em>是') == page.count('<b>乙</b><em>否') == 1
    assert page.count('<blockquote>') == 3 and '超时会自动重试。' in page


def test_overlapping_references_never_chain_or_merge_an_observation_with_a_plan(project, tmp_path):
    repo, _, head = project
    a, b, c = notes(tmp_path / 'sources', head)
    a.write_text('A delivery message. client.py:1\n# 目标\n要补上新单据。 client.py:3', encoding='utf8')
    b.write_text('The first receipt lives here. client.py:1-2')
    c.write_text('The header retains a copy. client.py:2-3')
    groups = team_compare.compare(repo, [a, b, c])['topics']
    assert [g['absent'] for g in groups] == [['three'], ['one']]
    assert all(g['status'] == 'review' and g['kind'] == 'current' for g in groups)


def test_cli_can_save_utf8_without_shell_redirection_and_will_not_clobber(project, tmp_path, capsys):
    repo, _, head = project
    files = notes(tmp_path / 'outside', head)
    target = tmp_path / '对照.html'
    cli(repo, capsys, *files, '--format', 'html', '--output', target)
    assert '认知分歧' in target.read_text(encoding='utf8')
    original = files[0].read_bytes()
    with pytest.raises(SystemExit):
        cli(repo, capsys, *files, '--format', 'html', '--output', files[0])
    assert files[0].read_bytes() == original


def test_an_agreement_can_share_a_paragraph_with_a_different_dispute(project, tmp_path):
    repo, _, head = project
    a, b, _ = notes(tmp_path / 'reports', head)
    a.write_text('首版需要重启后续跑。不要产生重复照片。', encoding='utf8')
    b.write_text('首版不要求重启后恢复。成品只交付一份。', encoding='utf8')
    base = team_compare.compare(repo, [a, b])
    positions = [dict(id=c['id'], value='一次', quote=c['text'].split('。')[1])
                 for c in base['claims']]
    suggestion = dict(snapshot=base['snapshot'], topics=[
        dict(question='每件成品交付几次', kind='proposal', positions=positions)])
    checked = team_compare.compare(repo, [a, b], interpretation=suggestion)
    assert [t['status'] for t in checked['topics']] == ['conflict', 'consensus']


def test_repeated_rule_suggestions_do_not_double_the_count(project, tmp_path):
    repo, _, head = project
    files = notes(tmp_path / 'reports', head)
    base = team_compare.compare(repo, files)
    rule = base['topics'][0]
    positions = [{k: p[k] for k in ('value', 'quote', 'id')} for p in rule['positions']]
    item = dict(question=rule['question'], kind=rule['kind'], positions=positions)
    checked = team_compare.compare(repo, files, interpretation=dict(snapshot=base['snapshot'], topics=[item]))
    assert checked['counts'] == base['counts'] and checked['semantic']
    assert checked['topics'] == base['topics']


def test_short_quotes_about_another_action_in_the_same_sentence_are_not_a_mismatch(project, tmp_path):
    repo, _, head = project
    a, b, _ = notes(tmp_path / 'reports', head)
    a.write_text('首版恢复时跳过成品，不要求重启后持久化进度。', encoding='utf8')
    b.write_text('首版支持重启后恢复，只处理未成功项。', encoding='utf8')
    base = team_compare.compare(repo, [a, b])

    def suggest(left, right):
        positions = [dict(id=c['id'], value='相同', quote=quote)
                     for c, quote in zip(base['claims'], (left, right))]
        output = dict(snapshot=base['snapshot'], topics=[
            dict(question='交付目标', kind='proposal', positions=positions)])
        return team_compare.compare(repo, [a, b], interpretation=output)
    unrelated = suggest('恢复时跳过成品', '只处理未成功项')
    assert [t['status'] for t in unrelated['topics']] == ['conflict', 'consensus']
    contrary = suggest('不要求重启后持久化进度', '支持重启后恢复')
    assert [t['status'] for t in contrary['topics']] == ['conflict', 'review']
