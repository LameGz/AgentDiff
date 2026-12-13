"""Three independent Markdown audits of a tiny committed project, with no model calls."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app import audit_render, team, team_compare


REPORTS = {
    'album.md': """by: 林岚
task: album

## 现状
- 没收到回执时，队列先暂停，等待人工确认。 src/album.py:4-5
quote: return 'hold'
- MAX_JOBS=4 src/album.py:1
- 默认超时为 3 秒。 src/album.py:2
""",
    'queue.md': """by: 陈默
task: resume

- 响应丢失时会自动重试。 src/resume.py:3-4
- MAX_JOBS=7 src/album.py:1
- Timeout is 3000 ms. src/album.py#L2
""",
    'screen.md': """by: 许宁
task: ui

界面会显示等待用户确认的提示。
""",
}


def demo(root):
    def git(*args):
        return subprocess.check_output(
            ['git', '-C', str(root), '-c', 'user.name=Team', '-c', 'user.email=demo@example.invalid',
             '-c', 'core.autocrlf=false', *args], timeout=20, encoding='utf8').strip()

    git('init', '-q')
    src = root / 'src'
    src.mkdir()
    (src / 'album.py').write_text(
        "MAX_JOBS = 4\nTIMEOUT = 3\n\ndef on_missing_receipt():\n    return 'hold'\n", encoding='utf8')
    (src / 'resume.py').write_text(
        'from .album import on_missing_receipt\n\ndef resume():\n    return on_missing_receipt()\n',
        encoding='utf8')
    (src / 'ui.py').touch()
    git('add', 'src')
    git('commit', '-qm', 'Snapshot for three reports')
    head = git('rev-parse', 'HEAD')

    # Only the ownership and dependency edges are supplied. No shared assumption keys.
    plan = json.loads((ROOT / 'docs/examples/team-five.json').read_text(encoding='utf8'))
    plan['tasks'] = [t for t in plan['tasks'] if t['id'] in ('album', 'resume', 'ui')]
    for task in plan['tasks']:
        task.pop('assumptions', None)
    source = root / '.git' / 'source-plan.json'
    source.write_text(json.dumps(plan), encoding='utf8')
    team.init(root, shared=True, plan=source)
    folder = root / 'TEAM' / 'audits'
    folder.mkdir()
    for filename, body in REPORTS.items():
        text = body.replace('\n\n', f'\nat: {head}\n\n', 1)
        (folder / filename).write_text(text, encoding='utf8')
    return team_compare.compare(root, mode='shared')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--json', action='store_true', help='输出可机器读取的完整对照')
    parser.add_argument('--html', type=Path, metavar='FILE', help='另存离线交互报告')
    args = parser.parse_args()
    for key in list(os.environ):
        if key.startswith('GIT_'):
            del os.environ[key]
    os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1',
                      GIT_ALLOW_PROTOCOL='', GIT_TERMINAL_PROMPT='0')
    with tempfile.TemporaryDirectory(prefix='at-compare-') as temp:
        report = demo(Path(temp))
    if args.html:
        args.html.write_text(audit_render.html(report), encoding='utf8')
    print(json.dumps(report) if args.json else audit_render.markdown(report))


if __name__ == '__main__':
    main()
