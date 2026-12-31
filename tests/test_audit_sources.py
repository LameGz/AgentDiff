"""Independent Markdown reports are data. References are checked in committed Git blobs."""
from pathlib import Path
import subprocess

import pytest

from app import audit_sources as sources
from app import audit_render, team_compare, team_store


def git(repo, *args):
    return subprocess.check_output(
        ['git', '-C', str(repo), '-c', 'user.name=Report', '-c', 'user.email=demo@example.invalid',
         '-c', 'commit.gpgsign=false', '-c', 'core.autocrlf=false', *args], encoding='utf-8').strip()


def commit(repo):
    git(repo, 'add', '.')
    git(repo, 'commit', '-qm', 'version')
    return git(repo, 'rev-parse', 'HEAD')


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / 'project'
    root.mkdir()
    git(root, 'init', '-q')
    (root / 'src').mkdir()
    (root / 'src/worker.py').write_text('def retry():\n    return False\n\n# private code\n')
    (root / 'src/binary.dat').write_bytes(b'\x00\xff')
    (root / 'other').mkdir()
    (root / 'other/binary.dat').write_text('other\n')
    commit(root)
    return root


def check(repo, body, head=None):
    header = 'by: Mira\n' + (f'at: {head}\n' if head else '')
    report = sources.parse(f'{header}\n{body}', 'mira.md')
    sources.verify(team_store.Checkout(repo), [report])
    return report['claims']


def test_markdown_keeps_traceable_lines_ignores_code_and_quotes():
    raw = ('by: 齐\ntask: sync\n\n# 现状\n- 会在超时后重试。 ' + chr(96) + 'src/a.py:2–5' + chr(96)
           + '\n~~~py\nassert False\n~~~\n> quoted: ignore me\n'
             '2. 两份结果不一致。[依据](src/b.ts#L8-L9)\n')
    report = sources.parse(raw, 'notes.md')
    assert report['by'] == '齐' and report['task'] == 'sync'
    first, second = report['claims']
    assert first['line'] == 5 and second['line'] == 10
    assert first['section'] == '现状'
    assert first['evidence'][0]['path'] == 'src/a.py'
    assert first['evidence'][0]['end'] == 5
    assert second['evidence'][0]['start'] == 8 and second['evidence'][0]['end'] == 9
    assert first['id'] != second['id']
    assert report == sources.parse(raw.replace('\n', '\r\n'), 'notes.md')
    assert sources.parse('一句话即可。', '晓明.md')['by'] == '晓明'


@pytest.mark.parametrize('body', [
    '', '# heading only', 'by: A\nby: B\n\nno', 'at: main\n\nno',
    'task: ../tmp\n\nno', '我\u202e同意', pytest.param('x' * 100_000, id='oversize'),
    'api_key=' + 'sk-' + 'a' * 32, 'one\nquote: short\nquote: repeated',
])
def test_invalid_input_does_not_echo_report(body):
    with pytest.raises(ValueError) as err:
        sources.parse(body, 'test.md')
    assert 'sk-' not in str(err.value)


@pytest.mark.parametrize('body', ['by: A\r\n\r\n> {}', 'safe\n~~~\n{}\n~~~', 'by: A\napi_key=\n{}'])
def test_credential_error_names_line_but_never_value(body):
    secret = 'sk-' + 'x' * 30
    with pytest.raises(ValueError, match='第 3 行含疑似凭据') as err:
        sources.parse(body.format(secret), 'test.md')
    assert secret not in str(err.value)


def test_only_real_source_lines_match_and_source_never_echoed(repo):
    head = git(repo, 'rev-parse', 'HEAD')
    claims = check(repo, '实现不重试。 src/worker.py:2\nquote: return False\n'
                         '不存在的引文。 src/worker.py#L2\nquote: return True\n'
                         '越界。 src/worker.py:99\n'
                         '空行。 src/worker.py:3\n'
                         '没这个文件。 src/fake.py:1\n'
                         '二进制。 src/binary.dat:1\n'
                         '模糊短名。 binary.dat:1\n'
                         '无证据。\n'
                         '同名唯一。 worker.py:1\n'
                         '反向范围。 src/worker.py:3-2', head)
    assert [c['evidence'][0]['status'] if c['evidence'] else 'missing' for c in claims] == [
        'matched', 'quote_mismatch', 'out_of_range', 'blank', 'missing_file',
        'unreadable', 'ambiguous', 'missing', 'located', 'out_of_range']
    assert 'private code' not in str(claims)
    assert claims[8]['evidence'][0]['path'] == 'src/worker.py'
    assert all(not row['stale'] for row in claims)


def test_recheck_invalidates_only_the_changed_source_or_unknown_version(repo):
    head = git(repo, 'rev-parse', 'HEAD')
    body = '不自动重试。 src/worker.py:2'
    assert check(repo, body)[0]['evidence'][0]['status'] == 'unpinned'
    (repo / 'news.txt').write_text('new file')
    commit(repo)
    assert check(repo, body, head)[0]['evidence'][0]['status'] == 'located'
    (repo / 'src/worker.py').write_text('def retry():\n    return True\n')
    # Working-tree edits do not change the target snapshot.
    assert check(repo, body, head)[0]['evidence'][0]['status'] == 'located'
    commit(repo)
    changed, = check(repo, body, head)
    assert changed['stale'] and changed['evidence'][0]['status'] == 'changed'
    missing, = check(repo, body, '9' * 40)
    assert missing['stale'] and missing['evidence'][0]['status'] == 'unavailable'
    assert 'history_diverged' not in str(missing)


def test_rewritten_history_never_confirms_evidence_until_report_is_rechecked(repo, tmp_path):
    before = git(repo, 'rev-parse', 'HEAD')
    git(repo, 'commit', '--amend', '-qm', 'squash')
    path = tmp_path / 'report.md'
    body = 'at: {}\n\nretry disabled src/worker.py:2\nno reference'
    path.write_text(body.format(before), encoding='utf-8')
    result = team_compare.compare(repo, [path])
    assert result['counts']['stale'] == 2
    assert all(c['reason'] == 'history_diverged' for c in result['claims'])
    assert result['claims'][0]['evidence'][0]['status'] == 'unavailable'
    assert not team_compare.compare(repo, [path], prompt=True)['claims']
    for text in (audit_render.markdown(result), audit_render.html(result)):
        assert 'squash' in text and 'rebase' in text and 'at: &lt;HEAD&gt;' in text
    path.write_text(body.format(git(repo, 'rev-parse', 'HEAD')), encoding='utf-8')
    assert not team_compare.compare(repo, [path])['stale']


def test_no_sensitive_files_or_arbitrary_paths(repo):
    for name in ('../private.py', '/src/worker.py', '.env.local', 'TEAM/plan.json', 'C:/src/worker.py'):
        item, = check(repo, '不能读取。 ' + name + ':2')
        assert not any(e['status'] in ('located', 'matched', 'unpinned') for e in item['evidence'])


def test_reports_have_independent_authors_and_bounded_sources(tmp_path):
    a, b = tmp_path / 'a.md', tmp_path / 'b.md'
    a.write_text('by: LIN\n\nReady.')
    b.write_text('by: lin\n\nReady.')
    with pytest.raises(ValueError):
        sources.load([a, b])
    with pytest.raises(ValueError):
        sources.load([a] * 30)
    with pytest.raises(ValueError):
        sources.load([Path(tmp_path)])


def test_direct_literal_checks_do_not_evaluate_expressions_or_echo_source(repo):
    (repo / 'defaults.py').write_text('MAX_JOBS = 4\nCACHE = False\nLIMIT = 1 + 2\n')
    head = commit(repo)
    rows = check(repo, 'MAX_JOBS=4 defaults.py:1\nMAX_JOBS=7 defaults.py:1\n'
                       'CACHE=true defaults.py:2\nLIMIT=3 defaults.py:3\n'
                       'OTHER=1 defaults.py:1\nMAX_JOBS=4 defaults.py:1-3', head)
    assert [r['evidence'][0].get('literal') for r in rows] == [
        'same', 'different', 'different', None, None, None]
    assert 'MAX_JOBS = 4' not in str(rows)


def test_one_unambiguous_constant_can_have_surrounding_prose(repo):
    (repo / 'src/album.py').write_text('MAX_JOBS = 4  # private\n')
    head = commit(repo)
    statements = ['默认并发 MAX_JOBS=4', '采用 MAX_JOBS = 3 开始处理', 'OTHER=4',
                  'MAX_JOBS=4 OTHER=5', 'MAX_JOBS=4 MAX_JOBS=4', 'MAX_JOBS=4.5',
                  'MAX_JOBS=4 + 1', 'obj.MAX_JOBS=4', 'MAX_JOBS==4', 'MAX_JOBS=4ms']
    claims = check(repo, '\n'.join(f'{s} src/album.py:1' for s in statements), head)
    assert [c['evidence'][0].get('literal') for c in claims] == ['same', 'different'] + [None] * 8
    assert 'private' not in str(claims)


def test_markdown_source_headings_and_inherited_location(repo):
    body = '## 现状\n- 读取配置 src/worker.py:1\n- 同文件第 2 行会停止。\n- 同文件 2-3 重试已停用。'
    a, b, c = check(repo, body, git(repo, 'rev-parse', 'HEAD'))
    assert [item['evidence'][0]['status'] for item in (a, b, c)] == ['located'] * 3
    assert c['evidence'][0]['start'] == 2 and c['evidence'][0]['end'] == 3


def test_version_headers_are_not_unsupported_findings(repo):
    head = git(repo, 'rev-parse', 'HEAD')
    body = f'版本核对：HEAD 为 {head[:8]}。\n\n批次不写入磁盘。'
    only, = check(repo, body, head)
    assert only['line'] == 6 and '批次' in only['text']


def test_same_line_citations_can_reuse_the_file_but_not_arbitrary_numbers(repo):
    tick = chr(96)
    claims = check(repo, f'实现 src/worker.py:1。同文件 {tick}2-4{tick} 无重试。\n'
                         f'src/worker.py:1 已定义。{tick}2–3{tick} 返回 False。\n'
                         f'src/worker.py:1 版本号 {tick}2-3{tick}。\n'
                         'src/worker.py:1。other/binary.dat:2。同文件 4-7。',
                   git(repo, 'rev-parse', 'HEAD'))
    assert [[(e['start'], e['end']) for e in c['evidence']] for c in claims] == [
        [(1, 1), (2, 4)], [(1, 1), (2, 3)], [(1, 1)], [(1, 1), (2, 2), (4, 7)]]
    assert claims[-1]['evidence'][-1]['path'] == 'other/binary.dat'


def test_removed_or_reassigned_short_name_cannot_be_used_as_confirmed_evidence(repo):
    head = git(repo, 'rev-parse', 'HEAD')
    git(repo, 'mv', 'src/worker.py', 'other/worker.py')
    commit(repo)
    only, = check(repo, '实现 worker.py:1', head)
    assert only['stale']
    git(repo, 'mv', 'other/worker.py', 'other/scheduler.py')
    commit(repo)
    only, = check(repo, '实现 worker.py:1', head)
    assert only['stale']


def test_chinese_headers_quotes_and_comma_ranges_parse_cleanly(repo):
    head = git(repo, 'rev-parse', 'HEAD')
    raw = (
        f'由：GLM-5.4\n提交：{head}\n\n'
        '## 现状\n'
        '- 多段引用核验 — src/worker.py:1, 2\n'
        '引用：`return False`\n'
    )
    report = sources.parse(raw, 'glm.md')
    assert report['by'] == 'GLM-5.4' and report['at'] == head
    sources.verify(team_store.Checkout(repo), [report])
    claim, = report['claims']
    assert [(e['start'], e['end'], e['status']) for e in claim['evidence']] == [
        (1, 1, 'located'), (2, 2, 'matched'),
    ]
