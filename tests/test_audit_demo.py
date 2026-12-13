"""Exercise the published example with no service, credentials or ambient Git config."""
import json
from pathlib import Path
import subprocess
import sys


SCRIPT = Path(__file__).resolve().parents[1] / 'examples' / 'audit_demo.py'


def test_three_plain_markdown_reports(tmp_path, monkeypatch):
    monkeypatch.setenv('GIT_DIR', str(tmp_path / 'ignore-git-env'))
    target = tmp_path / '审计对照.html'
    result = json.loads(subprocess.check_output(
        [sys.executable, '-B', '-X', 'utf8', str(SCRIPT), '--json', '--html', str(target)],
        cwd=tmp_path, encoding='utf-8', timeout=60))
    counts = result['counts']
    assert counts['reports'] == 3 and not result['dirty']
    assert counts['consensus'] == 1 and counts['conflict'] == 2 and counts['review'] == 0
    assert counts['gaps'] == 2 and counts['unmatched'] == 1
    retry = next(t for t in result['topics'] if '重试' in t['question'])
    assert retry['status'] == 'conflict' and retry['absent'] == ['许宁']
    assert retry['tasks'] == ['album', 'resume'] and retry['downstream'] == ['ui']
    assert all(t['method'] == 'rules' for t in result['topics'])
    assert 'assume:' not in str(result)
    html = target.read_text(encoding='utf8')
    assert all(key in html for key in ('林岚', '陈默', '许宁', '与该行常量不符', '引文匹配', '未附代码位置'))
    assert html.count('<article ') == 3
    assert not any(v in html for v in ('<script', str(tmp_path), 'file://', 'http://'))
    assert list(tmp_path.iterdir()) == [target]
