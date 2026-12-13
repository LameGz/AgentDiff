"""用临时 Git 仓库演示五位开发者如何处理相册回执分歧、验收和变更复核。"""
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
from app import team, team_render


PLAN = ROOT / 'docs' / 'examples' / 'team-five.json'
STAGES = (
    ('local', '发现分歧', '林岚在本地发现分歧，回执丢失时相册主张暂停，恢复队列却准备重试。'),
    ('aligned', '确认约定', '团队决定暂停，陈默无需安装工具，通过 Git 提交一份 Markdown 确认约定。'),
    ('submitted', '提交证据', '林岚提交回执检查结果，陈默的恢复任务仍需等待他人验收。'),
    ('accepted', '独立验收', '叶青独立复跑检查并验收，陈默可以开始恢复任务。'),
    ('changed', '变更复核', '许宁只用 Git 把 unknown 改成 pending，相册和两项下游任务需要复核，另两项可照常开工。'),
)
ALBUM = """def classify(receipt):
    if receipt is None:
        return 'unknown'
    return 'saved' if receipt else 'failed'
"""
CHECK = """from src.album import classify

assert classify(True) == 'saved'
assert classify(False) == 'failed'
assert classify(None) == 'unknown'
"""
REPLY = """task: resume
by: 陈默
state: open
after: start
assume: receipt=hold

同意暂停。没有收到回执时照片可能已经写入，恢复队列先等用户确认。
"""


def git(repo, *args):
    subprocess.run(['git', '-C', str(repo), '-c', 'core.autocrlf=false', *args],
                   check=True, timeout=20, stdout=subprocess.DEVNULL)


def commit(repo, author, summary):
    git(repo, 'add', '.')
    git(repo, '-c', f'user.name={author}', '-c', 'user.email=demo@example.invalid',
        'commit', '-qm', summary)


def walkthrough(repo):
    git(repo, 'init', '-qb', 'main')
    src = repo / 'src'
    src.mkdir()
    album = src / 'album.py'
    album.write_text(ALBUM, encoding='utf-8')
    for module in ('resume', 'ui', 'windows', 'preview'):
        (src / f'{module}.py').touch()
    (repo / 'check_album.py').write_text(CHECK, encoding='utf-8')
    commit(repo, '周航', '导入相册导出项目和回执检查')

    # 林岚先在自己的 Git 目录里整理计划，再主动共享给团队。
    team.init(repo, plan=PLAN)
    steps = {'local': team.brief(repo)}
    team.share(repo)
    board = repo / 'TEAM'
    path = board / 'plan.json'
    plan = json.loads(path.read_text(encoding='utf-8'))
    plan['decisions']['receipt'] = 'hold'
    path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    team.refresh(repo)
    commit(repo, '林岚', '约定回执未知时暂停写入')

    # 陈默没有安装 AgentDiff，只写一个 Markdown 文件并提交。
    (board / 'updates' / 'resume-hold.md').write_text(REPLY, encoding='utf-8')
    commit(repo, '陈默', '恢复队列采用暂停策略')
    steps['aligned'] = team.brief(repo)

    # 提交和验收各自运行一次示例检查，记录绑定到同一份代码。
    check = [sys.executable, '-B', '-E', '-S', 'check_album.py']
    subprocess.run(check, cwd=repo, check=True, timeout=15)
    submitted = team.update(repo, shared=True, task='album', by='林岚', state='submitted',
                            note='已区分相册写入的三种结果。', after=[], assumptions={},
                            evidence='python check_album.py 通过，回执丢失时返回 unknown')
    steps['submitted'] = team.brief(repo)
    subprocess.run(check, cwd=repo, check=True, timeout=15)
    team.update(repo, shared=True, task='album', by='叶青', state='accepted',
                note='确认回执未知与明确失败分开处理。', after=[submitted['id']], assumptions={},
                evidence='独立重跑 python check_album.py，三个断言全部通过')
    steps['accepted'] = team.brief(repo)
    team.refresh(repo)
    commit(repo, '叶青', '记录相册检查与验收')

    # 许宁只提交代码。即使无人再填表，原先的验收也需要重新核对。
    album.write_text(ALBUM.replace("'unknown'", "'pending'"), encoding='utf-8')
    commit(repo, '许宁', '将相册回执未知状态改名为 pending')
    steps['changed'] = team.brief(repo)
    team.refresh(repo)
    return steps


def show(steps):
    print('五人协作演示 · 相册收到照片却没有返回回执，重启后要再写一次吗？')
    for index, (key, _, title) in enumerate(STAGES, 1):
        report = steps[key]
        print(f'\n{index}. {title}')
        print('   可以开工  ' + '、'.join(report['ready']))
    print('\n负责人    任务         状态          变更影响')
    for row in steps['changed']['tasks']:
        print(f"{row['owner']}      {row['id']:<12} {row['status']:<13} {row['impact']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--json', action='store_true', help='输出五个阶段的完整报告')
    parser.add_argument('--html', type=Path, metavar='FILE', help='保存五个阶段的离线网页，默认显示变更复核')
    args = parser.parse_args()
    # The example runs as a separate process. Ignore any enclosing checkout or hooks.
    for key in list(os.environ):
        if key.startswith('GIT_'):
            del os.environ[key]
    os.environ.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1',
                      GIT_ALLOW_PROTOCOL='', GIT_TERMINAL_PROMPT='0')
    with tempfile.TemporaryDirectory(prefix='at-team-') as directory:
        steps = walkthrough(Path(directory))
    if args.html:
        stages = [(title, caption, steps[key]) for key, title, caption in STAGES]
        args.html.write_text(team_render.timeline(stages), encoding='utf-8')
    if args.json:
        print(json.dumps(steps))
    else:
        show(steps)
        if args.html:
            print(f'\n已保存到 {args.html}')


if __name__ == '__main__':
    main()
