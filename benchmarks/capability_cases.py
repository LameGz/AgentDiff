"""四组能力实验的用例注册(设计§11): dry 链检查与冻结 holdout 分离。

- requirement 复用旧 benchmark 的冻结文案(benchmark/cases.py), 不复制
  不改写, 保证与历史先导可比。
- dryrun: 离线替身链验证用 — 本地 CLI 替身写盘, 检查是轻量确定性断言,
  只验证编排/证据/费用链路, 不评模型质量。
- holdout: 冻结的独立验收命令(真实跑 live 时由调用方预置到工作区),
  不进模型上下文; dry-run 只把其摘要进 manifest, 不执行。
- V1→V2 链: revision 以 warehouse 的已验收 V1 为前提, V1 未过则
  blocked_by_baseline(§11), 不混入正常增量成功率。
"""
from __future__ import annotations

import sys

from .cases import COMMON, LEDGER, RESERVATIONS, WAREHOUSE

# ── dry 链检查(离线确定性; [python -c ...] 形式, 与注册表 argv 兼容) ──

_WRITING_CHECK = (
    "from pathlib import Path;"
    "t=Path('summary.txt').read_text(encoding='utf-8');"
    "assert 'BENCH-WRITING' in t and len(t.split())>=20, t")

_CHAIN_OK = (
    "from pathlib import Path;"
    "t=Path('chain.py').read_text(encoding='utf-8');"
    "assert 'def deliver' in t and 'return 42' in t, t")

_CHAIN_INTEGRATION = (
    "import chain;"
    "assert chain.deliver(2)==44, chain.deliver(2)")

_V2_CHECK = (
    "from pathlib import Path;"
    "t=Path('chain.py').read_text(encoding='utf-8');"
    "assert 'def extra' in t, t; import chain; assert chain.extra()=='v2'")

# CLI 替身: 读掉 stdin, 按任务声明的文件清单写盘(确定性, 满足 dry 检查)。
# 只写 BENCH_TASK_FILES(json 数组)里且属于本用例产物的文件 — 越出契约
# write_paths 会被独立验收判 scope_violation, 替身必须守约。
WORKER_STUB = r'''
import json, os, sys
sys.stdin.read()
ws = os.environ['AGENT_TREE_EXECUTION_WORKSPACE']
case = os.environ.get('BENCH_CASE_ID', 'writing')
task_files = set(json.loads(os.environ.get('BENCH_TASK_FILES', '[]')))
artifacts = {
  'summary.txt': ('worker-marker\nBENCH-WRITING offline chain summary written '
                  'by the deterministic stub worker with clearly more than '
                  'twenty words so the bounded check passes every single time.\n'),
  'chain.py': ('def deliver(n):\n    return n + 42\n'
               + ('def extra():\n    return "v2"\n' if case == 'revision' else '')),
  'notes.md': 'implementation notes for the offline split chain\n',
}
for name in sorted(task_files & set(artifacts)):
    with open(os.path.join(ws, name), 'w', encoding='utf-8') as fh:
        fh.write(artifacts[name])
print('done')
'''

_DRY_WRITE_PATHS = ['summary.txt', 'chain.py', 'notes.md']


def _registry(dry_check, integration_check):
    return {
        'checks': {
            'node': {'argv': [sys.executable, '-c', dry_check], 'cwd': '.',
                     'timeout': 30, 'scope': 'node', 'check_version': 'dry-1'},
            'integration': {'argv': [sys.executable, '-c', integration_check],
                            'cwd': '.', 'timeout': 30, 'scope': 'integration',
                            'check_version': 'dry-1'},
        },
        'context_refs': {},
    }


def _case(case_id, title, requirement, node, integration, holdout_id,
          depends_on=None, write_paths=None):
    return {
        'id': case_id, 'title': title, 'requirement': requirement,
        'registry': _registry(node, integration),
        'holdout_id': holdout_id,  # 冻结真实验收的标识(manifest 摘要用)
        'depends_on': depends_on,  # 同组内先决用例(V2 依赖 V1 验收)
        'write_paths': write_paths or _DRY_WRITE_PATHS,
    }


CASES = [
    _case('writing', '有约束写作(离线链)', COMMON + (
        '写一份 summary.txt: 首行是执行者标记, 随后包含 BENCH-WRITING 标记的'
        '不少于二十个词的交付说明。只写这一个文件。'),
        _WRITING_CHECK, _WRITING_CHECK, 'holdout:writing-v1',
        write_paths=['summary.txt']),
    _case('warehouse', '库存跨模块 V1(离线链)', COMMON + WAREHOUSE,
          _CHAIN_OK, _CHAIN_INTEGRATION, 'holdout:warehouse-v1'),
    _case('revision', '同项目追加修改 V2(离线链)', COMMON + RESERVATIONS,
          _V2_CHECK, _V2_CHECK, 'holdout:revision-v1',
          depends_on='warehouse'),
]

CASES_BY_ID = {case['id']: case for case in CASES}
