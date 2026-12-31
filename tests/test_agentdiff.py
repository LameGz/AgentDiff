"""The core package has one public name, with compatibility at the input boundaries."""
import io
import json
from pathlib import Path
import subprocess
import sys

import pytest

from app import audit_render, main, mcp, paths, team_compare, team_store
from app.core_utils import digest

ROOT = Path(__file__).resolve().parents[1]


def test_distribution_and_both_commands():
    try:
        import tomllib
    except ImportError:  # Python 3.10 fallback
        tomllib = None
    pyproject_text = (ROOT / 'pyproject.toml').read_text(encoding='utf8')
    if tomllib is not None:
        project = tomllib.loads(pyproject_text)['project']
        assert project['name'] == 'agentdiff'
        assert project['dependencies'] == []
        assert project['scripts']['agentdiff'] == project['scripts']['agent-tree'] == 'app.main:main'
    else:
        assert 'name = "agentdiff"' in pyproject_text
        assert 'dependencies = []' in pyproject_text
    parser = main.build_parser()
    assert parser.prog == 'agentdiff'
    assert 'AgentDiff' in parser.format_help() and '分歧' in parser.format_help()
    version = subprocess.check_output([sys.executable, '-B', '-m', 'app.main', '--version'],
                                      cwd=ROOT, encoding='utf8')
    assert version.startswith('agentdiff ')


@pytest.mark.parametrize('executable,prefix', [
    ('agentdiff', 'agentdiff_'), ('agentdiff.exe', 'agentdiff_'),
    ('agent-tree', 'agenttree_'), ('agent-tree.exe', 'agenttree_'),
    ('mcp_server.py', 'agenttree_'),
])
def test_mcp_registration_lists_one_set_of_tools(monkeypatch, capsys, executable, prefix):
    monkeypatch.setattr(sys, 'argv', [executable, 'mcp'])
    monkeypatch.setattr(sys, 'stdin', io.StringIO(
        '{"id":1,"method":"initialize"}\n{"id":2,"method":"tools/list"}\n'))
    mcp.main()
    info, listing = [json.loads(line)['result'] for line in capsys.readouterr().out.splitlines()]
    assert info['serverInfo']['name'] == ('agentdiff' if prefix == 'agentdiff_' else 'agent-tree')
    names = [t['name'] for t in listing['tools']]
    assert len(names) == len(set(names)) == len(mcp.TOOLS) == 4
    assert set(names) == {prefix + 'check', prefix + 'continue', prefix + 'team', prefix + 'handoff'}


def test_both_mcp_names_observe_the_current_binding_and_reject_path_input(tmp_path, monkeypatch):
    repo = tmp_path / 'project'
    monkeypatch.setenv('AGENTDIFF_WORKSPACE', str(repo))
    monkeypatch.setenv('AGENT_TREE_WORKSPACE', str(tmp_path / 'other'))
    monkeypatch.setattr(team_compare, 'compare', lambda workspace, mode: [workspace, mode])
    for prefix in ('agentdiff_', 'agenttree_'):
        assert json.loads(mcp._dispatch(prefix + 'team', {'action': 'compare'})) == [str(repo), 'shared']
        with pytest.raises(ValueError):
            mcp._dispatch(prefix + 'team', {'action': 'compare', 'workspace': '..'})


def test_home_precedence_and_existing_install(tmp_path, monkeypatch):
    monkeypatch.setenv('APPDATA', str(tmp_path))
    for key in ('AGENTDIFF_HOME', 'AGENT_TREE_HOME'):
        monkeypatch.delenv(key, raising=False)
    assert Path(paths.user_home()) == tmp_path / 'agentdiff'
    (tmp_path / 'agent-tree').mkdir()
    assert Path(paths.user_home()) == tmp_path / 'agent-tree'
    (tmp_path / 'agentdiff').mkdir()
    assert Path(paths.user_home()) == tmp_path / 'agentdiff'
    monkeypatch.setenv('AGENT_TREE_HOME', 'old-override')
    assert paths.user_home() == 'old-override'
    monkeypatch.setenv('AGENTDIFF_HOME', 'new-override')
    assert paths.user_home() == 'new-override'


def test_personal_plans_stay_within_one_checkout(tmp_path):
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    subprocess.run(['git', '-C', str(tmp_path), '-c', 'user.name=Test', '-c', 'commit.gpgsign=false',
                    '-c', 'user.email=test@example.invalid', 'commit', '--allow-empty', '-qm', 'init'], check=True)
    repo = team_store.Checkout(tmp_path)
    assert repo.location('local') == tmp_path / '.git/agentdiff/team'
    legacy = tmp_path / '.git/agent-tree/team'
    legacy.mkdir(parents=True)
    assert repo.location('local') == legacy
    assert repo.location('shared') == tmp_path / 'TEAM'


def test_refresh_valid_legacy_snapshot_but_preserve_hand_edits(tmp_path):
    previous = '# Last snapshot\n'
    old = f'<!-- agent-tree generated {digest(previous)} -->\n{previous}'
    path = tmp_path / 'README.md'
    path.write_text(old, encoding='utf8')
    team_store.refresh_snapshot(tmp_path, '# New\n')
    assert path.read_text(encoding='utf8').startswith('<!-- agentdiff generated ')
    path.write_text(old + 'Manual change', encoding='utf8')
    with pytest.raises(ValueError):
        team_store.refresh_snapshot(tmp_path, 'not applied')
    assert path.read_text(encoding='utf8').endswith('Manual change')


def test_public_documents_and_report_labels():
    for name in ('README.md', 'README.en.md'):
        body = (ROOT / name).read_text(encoding='utf8')
        assert body.startswith('# AgentDiff\n')
        assert 'github.com/LameGz/AgentDiff.git' in body
        assert 'agentdiff team compare' in body and 'docs/assets/agentdiff.svg' in body
    assert (ROOT / 'skills/agentdiff/SKILL.md').is_file()
    assert 'AgentDiff' in (ROOT / 'docs/assets/agentdiff.svg').read_text(encoding='utf8')
    counts = dict(reports=1, conflict=0, review=0, consensus=0, gaps=0)
    report = dict(head='a' * 40, dirty=False, semantic=False, topics=[], claims=[],
                  counts=counts, gaps=[], unmatched=[], stale=[])
    for render in (audit_render.markdown, audit_render.html):
        assert 'AgentDiff' in render(report) and 'Agent Tree' not in render(report)
