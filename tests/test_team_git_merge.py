"""A clean Git merge can still leave two people claiming the same task."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


ROOT = Path(__file__).resolve().parents[1]


def test_cli_and_markdown_claims_on_separate_branches(tmp_path):
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1', GIT_ALLOW_PROTOCOL='',
               GIT_TERMINAL_PROMPT='0')

    def git(*args):
        return subprocess.check_output(
            ['git', '-c', 'user.name=Team', '-c', 'user.email=team@example.invalid',
             '-c', 'core.autocrlf=false', *args],
            cwd=tmp_path, env=env, encoding='utf-8', timeout=20).strip()

    def cli(action, *args):
        return json.loads(subprocess.check_output(
            [sys.executable, '-B', '-X', 'utf8', '-m', 'app.main', 'team', action,
             '--workspace', str(tmp_path), *args],
            cwd=ROOT, env=env, stderr=subprocess.PIPE, encoding='utf-8', timeout=30))

    def commit(message, author='Team'):
        git('add', '.')
        git('commit', '-qm', message, '--author', f'{author} <{author}@example.invalid>')

    git('init', '-qb', 'main')
    (tmp_path / 'album.py').write_text('version = 1\n', encoding='utf-8')
    commit('Initial code')
    cli('init', '--shared', '--goal', '处理相册回执', '--watch', 'album.py')
    commit('Share plan')
    readme = tmp_path / 'TEAM' / 'README.md'
    snapshot = readme.read_bytes()

    git('switch', '-qc', 'lin')
    claim = ['--shared', '--task', 'work', '--by', '林岚', '--state', 'doing']
    first = cli('update', *claim, '--note', '回执未知时暂停。', '--assume', 'receipt=hold')['id']
    commit('Claim from CLI', 'Lin')
    assert git('diff', '--name-only', 'main', 'HEAD') == f'TEAM/updates/{first}.md'

    # Chen starts at the same commit, with only an editor and Git.
    git('switch', '-qc', 'chen', 'main')
    updates = tmp_path / 'TEAM' / 'updates'
    updates.mkdir(exist_ok=True)
    (updates / 'chen.md').write_text(
        'task: work\nby: 陈默\nstate: doing\nafter: start\nassume: receipt=retry\n\n回执未知时重试。\n',
        encoding='utf-8')
    commit('Claim from Markdown', 'Chen')
    assert git('diff', '--name-only', 'main', 'HEAD') == 'TEAM/updates/chen.md'

    git('switch', '-q', 'main')
    git('merge', '--ff-only', 'lin')
    git('merge', '--no-ff', '-m', 'Combine offline work', 'chen')
    assert git('status', '--porcelain') == ''
    assert readme.read_bytes() == snapshot
    row, = cli('brief', '--format', 'json')['tasks']
    assert row['status'] == 'conflict'
    assert set(row['heads']) == {first, 'chen'}
    assert {tip['by'] for tip in row['tips']} == {'林岚', '陈默'}

    # No last-writer-wins. Both previous versions and the agreed value are needed.
    resolve = [*claim, '--note', '林岚负责暂停写入，陈默负责复核。', '--after', first]
    with pytest.raises(subprocess.CalledProcessError) as missing:
        cli('update', *resolve, '--assume', 'receipt=hold')
    assert '--after' in missing.value.stderr
    resolve.extend(['--after', 'chen'])
    with pytest.raises(subprocess.CalledProcessError) as undecided:
        cli('update', *resolve)
    assert 'assume' in undecided.value.stderr
    assert git('status', '--porcelain') == ''

    agreed = cli('update', *resolve, '--assume', 'receipt=hold')['id']
    commit('Agree on one owner and one receipt policy', 'Lin')
    row, = cli('brief', '--format', 'json')['tasks']
    assert row['status'] == 'doing'
    assert row['heads'] == [agreed]
    assert set(row['tips'][0]['after']) == {first, 'chen'}
    assert row['assumptions'] == {'receipt': 'hold'}
    assert readme.read_bytes() == snapshot
