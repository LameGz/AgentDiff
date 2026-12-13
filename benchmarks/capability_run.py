"""四组能力消融实验入口(设计§11; 实施计划 T11)。

四组路径:
  A 强模型单执行者(direct) — 单执行者基线
  B 冻结拆法, 全强模型(split) — 拆分/协调开销
  C 与 B 完全相同的契约/拓扑/上下文规则与检查, 仅 worker 由混合池路由
  D 按能力记录重拆(允许 direct), 再混合路由 — 能力适配拆包

铁律:
- 默认只 dry-run(离线替身, 零出站模型调用); 没有 --run-live + 冻结
  manifest + 预算上限参数时拒绝任何真实派发。
- dry-run 也走真实 Runner/ProjectService 编排(替身只替换供应商侧),
  事件落输出目录, 报告由事件重放生成(不是内存断言)。
- manifest 冻结: 四组定义/精确通道/计划与检查哈希/证据 cutoff/随机
  种子/顺序/缓存条件/代码 SHA/重复数; 同种子同清单必得同顺序。
- V1 未验收的组, 其 V2 标 blocked_by_baseline, 不混入正常成功率。
- 旧 benchmark 冻结结果不改动; 本入口与旧 runner 相互独立。

用法:
  python -m benchmarks.capability_run --dry-run --output <绝对目录>
  python -m benchmarks.capability_run --run-live --manifest <冻结清单.json> \
      --budget-currency CNY --max-known-cost <本轮获准金额> --output <新目录>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import subprocess
import sys
import tempfile
import time

from . import capability_cases as cases

ARMS = ('A', 'B', 'C', 'D')

ARM_POLICY = {
    # 组定义: 拆法(direct/split)与 worker 路由(固定强模型/混合池)
    'A': {'strategy': 'direct', 'routing': 'legacy', 'workers': ['strong']},
    'B': {'strategy': 'split', 'routing': 'legacy', 'workers': ['strong', 'strong']},
    'C': {'strategy': 'split', 'routing': 'active', 'workers': ['cheap', 'cheap']},
    'D': {'strategy': 'direct', 'routing': 'active', 'workers': ['strong']},
}


def _sha(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False,
                                     sort_keys=True).encode('utf-8')).hexdigest()[:16]


def _contract(case_id, files):
    return {
        'schema_version': 1,
        'task_family': 'writing' if case_id == 'writing' else 'bounded_edit',
        'objective': f'完成冻结用例 {case_id} 的离线链交付',
        'read_paths': [], 'write_paths': files,
        'interfaces': ['deliver(n) -> int'] if case_id != 'writing' else [],
        'invariants': ['不修改检查脚本; 只写声明路径'],
        'required_context_refs': ['requirement:current'],
        'optional_context_refs': [], 'input_from': [],
        'output_contract': '只提交声明文件',
        'check_ids': ['node'], 'risk': 'normal', 'coupling': 'low',
        'max_input_tokens': 4000, 'max_output_tokens': 2000,
        'preferred_profile_ids': [],
    }


def arm_plan(arm: str, case: dict) -> dict:
    """按组定义生成冻结 v2 计划(direct/split); B 与 C 共用同一拆法。"""
    policy = ARM_POLICY[arm]
    direct_strategy = {'id': 'direct', 'rationale': 'frozen single-worker direct plan',
                       'tasks': [{'id': 'impl', 'title': '单包实现',
                                  'task': case['requirement'], 'needs': [],
                                  'contract': _contract(case['id'],
                                                        case['write_paths'])}],
                       'integration_check_ids': ['integration']}
    if policy['strategy'] == 'direct':
        strategies = [direct_strategy]
    else:
        # 冻结拆法: 主实现 + 备注文件(无内容依赖, 串行); direct 仍必须在场(D1)
        split_tasks = [
            {'id': 'impl', 'title': '主实现', 'task': case['requirement'],
             'needs': [], 'contract': _contract(case['id'], ['chain.py', 'summary.txt'])},
            {'id': 'notes', 'title': '实现备注', 'task': '写 notes.md 实现说明',
             'needs': ['impl'],
             'contract': {**_contract(case['id'], ['notes.md']),
                          'task_family': 'writing'}},
        ]
        strategies = [direct_strategy,
                      {'id': 'split',
                       'rationale': 'frozen split plan shared by arms B and C',
                       'tasks': split_tasks,
                       'integration_check_ids': ['integration']}]
    return {'schema_version': 2, 'mode': 'first_build', 'base_revision': None,
            'change_summary': ('frozen split plan (B=C shared)'
                               if policy['strategy'] == 'split'
                               else 'frozen direct plan'),
            'affected_paths': [],
            'reused_tasks': [], 'selected_strategy': policy['strategy'],
            'strategies': strategies,
            'acceptance_targets': ['独立检查全部通过']}


def build_manifest(seed: int, repeats: int, case_ids=None) -> dict:
    """冻结清单: 同 seed 必得同顺序; 代码 SHA 记录可复现基点。"""
    rng = random.Random(seed)
    selected = [cid for cid in (case_ids or [c['id'] for c in cases.CASES])]
    order = sorted([(arm, cid, rep)
                    for arm in ARMS for cid in selected for rep in range(repeats)])
    rng.shuffle(order)  # 顺序随机化: 限流/缓存位置不偏向某组
    manifest = {
        'manifest_version': 1, 'seed': seed, 'repeats': repeats,
        'case_order': [[a, c, r] for a, c, r in order],
        'cases': {c['id']: {'title': c['title'], 'holdout_id': c['holdout_id'],
                            'depends_on': c['depends_on'],
                            'registry_digest': _sha(c['registry']),
                            'requirement_digest': _sha(c['requirement'])}
                  for c in cases.CASES if c['id'] in selected},
        'arms': {arm: {**ARM_POLICY[arm],
                       'plan_digests': {cid: _sha(arm_plan(arm, cases.CASES_BY_ID[cid]))
                                        for cid in selected}}
                 for arm in ARMS},
        'cache_conditions': 'cold-workspace-per-run',
        'evidence_cutoff_ts': None,  # live 前由调用方冻结(离线链不依赖)
        'code_sha': _code_sha(),
    }
    return manifest


def _code_sha() -> str:
    try:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        out = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=root,
                             capture_output=True, text=True, timeout=10)
        if out.returncode == 0:
            return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return 'unknown'


def _worker_env(case_id, files):
    here = os.path.dirname(os.path.abspath(__file__))
    stub = os.path.join(tempfile.gettempdir(), f'bench-cap-stub-{os.getpid()}.py')
    with open(stub, 'w', encoding='utf-8') as fh:
        fh.write(cases.WORKER_STUB)
    return stub, {'BENCH_CASE_ID': case_id, 'BENCH_TASK_FILES': json.dumps(files)}


def run_dry(output: str, seed: int = 7, repeats: int = 1,
            case_ids=None) -> dict:
    """离线替身跑四组完整链: 真实 ProjectService 编排, 零出站模型调用。"""
    from app.projects import ProjectService
    from app.router import Provider, Router

    manifest = build_manifest(seed, repeats, case_ids)
    os.makedirs(output, exist_ok=True)
    with open(os.path.join(output, 'manifest.json'), 'w', encoding='utf-8') as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=1, sort_keys=True)

    base = os.path.join(output, 'data')
    os.makedirs(base, exist_ok=True)
    results = []
    accepted: set[tuple] = set()  # (arm, case) V1 验收状态 → V2 门槛
    for arm, case_id, rep in manifest['case_order']:
        case = cases.CASES_BY_ID[case_id]
        dep = case.get('depends_on')
        if dep and (arm, dep, rep) not in accepted:
            results.append({'arm': arm, 'case': case_id, 'repeat': rep,
                            'status': 'blocked_by_baseline',
                            'reason': f'V1 {dep} not accepted in this arm'})
            continue
        run_dir = os.path.join(output, 'runs', f'{arm}-{case_id}-r{rep}')
        os.makedirs(run_dir, exist_ok=True)
        record = _run_arm_case(base, run_dir, arm, case)
        record.update(arm=arm, case=case_id, repeat=rep)
        results.append(record)
        if record['status'] == 'accepted':
            accepted.add((arm, case_id, rep))
    summary = {'mode': 'dry-run', 'manifest': manifest, 'results': results,
               'live_calls': 0, 'generated_at': round(time.time(), 3)}
    with open(os.path.join(output, 'summary.json'), 'w', encoding='utf-8') as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=1, sort_keys=True)
    return summary


def _run_arm_case(base: str, run_dir: str, arm: str, case: dict) -> dict:
    """一组×一用例: 本地 ProjectService + 替身供应商, 事件落 run_dir。"""
    import threading

    from app import events as events_mod
    from app.projects import ProjectService
    from app.router import Provider, Router

    plan = arm_plan(arm, case)
    plan_json = json.dumps(plan, ensure_ascii=False)
    started = time.time()
    stub, worker_env = _worker_env(case['id'], case['write_paths'])
    # C/D 混合池: cheap 可用(seed 证据由 routing 配置声明; 离线链不依赖
    # 实测资格 — active 改派不可得时回落 legacy 强模型, 链仍完整)
    channels = {
        'strong-cli': {'context_tokens': 32000},
        'cheap-cli': {'context_tokens': 32000,
                      'model_revision': 'dry-r1', 'executor_version': 'dry-e1',
                      'revision_pinned': True},
    }
    routing = {'channels': channels, 'policy': {
        'delivery': {'mode': 'active' if ARM_POLICY[arm]['routing'] == 'active'
                     else 'legacy'}}}
    with open(os.path.join(base, 'routing.json'), 'w', encoding='utf-8') as fh:
        json.dump(routing, fh)

    def factory():
        from app.orchestrator import Runner
        py = sys.executable.replace('\\', '/')
        providers = {
            'brain-api': Provider('brain-api', 'http://dry.invalid', 'k',
                                  'dry-planner', tier='mid', kind='api'),
            'strong-cli': Provider('strong-cli', '', '', 'dry-strong',
                                   kind='cli', cmd=f'"{py}" "{stub}"',
                                   role='worker', timeout=60),
            'cheap-cli': Provider('cheap-cli', '', '', 'dry-cheap',
                                  kind='cli', cmd=f'"{py}" "{stub}"',
                                  role='worker', tier='light', timeout=60),
        }
        return Runner(base, Router(providers))

    # 替身 planner/reviewer: 只回冻结计划或 PASS — 出站请求在此即失败。
    # 类级替换必须恢复, 不许污染调用方进程里的其他 Router 用户。
    from app.router import Router as _Router
    original_api = _Router.__dict__.get('_call_api')

    def fake_api(self, provider, system, user, on_event=None):
        if '项目任务拆解' in system:
            return plan_json
        return 'PASS'

    _Router._call_api = fake_api
    os.environ.update(worker_env)

    svc = ProjectService(base, factory)
    project = svc.create(case['requirement'][:4000], workspace=run_dir)
    svc.store.update_acceptance_registry(project['id'], case['registry'])
    record = {'plan_digest': _sha(plan), 'run_dir': run_dir}
    try:
        reply = svc.submit(project['id'])
        run_id = reply['run_id']
        terminal = None
        for _ in range(240):
            terminal = svc.get(project['id'])
            if terminal['status'] in ('accepted', 'failed',
                                      'cancelled', 'interrupted'):
                break
            time.sleep(0.5)
        record['status'] = terminal['status'] if terminal else 'timeout'
        record['run_id'] = run_id
        acceptance = (terminal or {}).get('acceptance') or {}
        record['checks'] = acceptance.get('checks')
        rows = events_mod.replay(base, run_id)
        calls = [e for e in rows if e.get('type') == 'model.call']
        record['model_calls'] = len(calls)
        record['known_cost_usd'] = sum(e.get('cost_usd') or 0 for e in calls)
        record['unknown_cost_calls'] = sum(
            1 for e in calls if e.get('cost_usd') is None)
        record['verified'] = [e.get('outcome') for e in rows
                              if e.get('type') == 'project.task.verified']
        record['duration_s'] = round(time.time() - started, 2)
    except Exception as exc:  # noqa: BLE001 — 链路失败也是实验结果
        record['status'] = 'error'
        record['error'] = f'{type(exc).__name__}: {str(exc)[:200]}'
    finally:
        if original_api is not None:
            _Router._call_api = original_api
        else:
            _Router.__dict__.pop('_call_api', None)
        for key in worker_env:
            os.environ.pop(key, None)
    return record


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--dry-run', action='store_true', help='离线替身链(默认)')
    parser.add_argument('--run-live', action='store_true',
                        help='真实供应商实验(需冻结 manifest 与预算)')
    parser.add_argument('--manifest', help='冻结清单 JSON 路径(--run-live 必填)')
    parser.add_argument('--budget-currency', help='本轮预算币种(--run-live 必填)')
    parser.add_argument('--max-known-cost', type=float,
                        help='本轮获准的已知费用上限(--run-live 必填)')
    parser.add_argument('--seed', type=int, default=7)
    parser.add_argument('--repeats', type=int, default=1)
    parser.add_argument('--output', required=True, help='输出目录(绝对路径)')
    args = parser.parse_args(argv)

    if args.run_live:
        # 预算与清单是硬前提: 缺一即拒, 不允许"先跑起来再说"
        missing = [name for name, value in (
            ('--manifest', args.manifest),
            ('--budget-currency', args.budget_currency),
            ('--max-known-cost', args.max_known_cost)) if not value]
        if missing:
            parser.error('run-live 拒绝启动, 缺少: ' + ', '.join(missing)
                         + '(未获预算授权不得发起付费实验)')
        if args.max_known_cost <= 0:
            parser.error('max-known-cost 必须为正; 未获预算授权不得发起付费实验')
        print('run-live 需要: 冻结清单核对 + 供应商凭据 + 停止条件;'
              ' 当前交付仅含 dry-run 实现。', file=sys.stderr)
        return 2
    if not os.path.isabs(args.output):
        parser.error('--output 必须是新的绝对目录')
    summary = run_dry(args.output, seed=args.seed, repeats=args.repeats)
    accepted = sum(1 for r in summary['results'] if r['status'] == 'accepted')
    blocked = sum(1 for r in summary['results']
                  if r['status'] == 'blocked_by_baseline')
    print(f"dry-run 完成: {len(summary['results'])} 项, accepted={accepted}, "
          f"blocked_by_baseline={blocked}, 真实模型调用=0")
    print(f"输出: {args.output}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
