"""四组实验报告(事件重放生成, 不是内存断言)。"""
from __future__ import annotations

import json
import os

ARM_TITLES = {
    'A': '强模型单执行者(direct)',
    'B': '冻结拆法·全强模型(split)',
    'C': '同 B 拆法·worker 混合池路由',
    'D': '按能力记录重拆·允许 direct',
}


def load_summary(output: str) -> dict:
    with open(os.path.join(output, 'summary.json'), encoding='utf-8') as fh:
        return json.load(fh)


def build_report(output: str) -> dict:
    """summary + manifest → 分组报告。

    - 全样本总费用/成功数与配对双成功样本分开(后者有幸存偏差, 单列);
    - blocked_by_baseline 独立计数, 不进成功率分母(§11);
    - B/C 共用冻结计划: 计划生成成本按相同规则计入各组逻辑成本, 实际
      支付账本只记一次(离线 dry-run 费用为 0, 机制先行);
    - 未知费用只计数不归零。
    """
    summary = load_summary(output)
    results = summary['results']
    arms = {}
    for row in results:
        arm = arms.setdefault(row['arm'], {
            'title': ARM_TITLES[row['arm']], 'cases': {}, 'accepted': 0,
            'failed': 0, 'blocked_by_baseline': 0, 'model_calls': 0,
            'known_cost_usd': 0.0, 'unknown_cost_calls': 0, 'errors': 0})
        entry = dict(row)
        arm = arms[row['arm']]
        key = f"{row['case']}#r{row['repeat']}"
        arm['cases'][key] = {k: entry.get(k) for k in (
            'status', 'model_calls', 'known_cost_usd', 'unknown_cost_calls',
            'duration_s', 'verified', 'reason', 'error')}
        if row['status'] == 'accepted':
            arm['accepted'] += 1
        elif row['status'] == 'blocked_by_baseline':
            arm['blocked_by_baseline'] += 1
        elif row['status'] == 'error':
            arm['errors'] += 1
        else:
            arm['failed'] += 1
        arm['model_calls'] += row.get('model_calls') or 0
        arm['known_cost_usd'] += row.get('known_cost_usd') or 0.0
        arm['unknown_cost_calls'] += row.get('unknown_cost_calls') or 0

    # 配对双成功(B/C 同用例都成功)样本成本 — 单列, 标注幸存偏差
    paired = {}
    by_key = {}
    for row in results:
        by_key.setdefault((row['case'], row['repeat']), {})[row['arm']] = row
    for (case, rep), cells in sorted(by_key.items()):
        for left, right in (('A', 'B'), ('B', 'C'), ('A', 'D')):
            a, b = cells.get(left), cells.get(right)
            if a and b and a['status'] == b['status'] == 'accepted':
                key = f'{left}{right}:{case}#r{rep}'
                paired[key] = {
                    'known_cost_usd': [a.get('known_cost_usd') or 0,
                                       b.get('known_cost_usd') or 0],
                    'model_calls': [a.get('model_calls') or 0,
                                    b.get('model_calls') or 0]}

    report = {
        'mode': summary['mode'], 'live_calls': summary.get('live_calls', 0),
        'manifest_seed': summary['manifest']['seed'],
        'code_sha': summary['manifest']['code_sha'],
        'arms': arms,
        'paired_double_success': paired,
        'paired_survivorship_bias': ('只含两组都成功的样本, 不可单独宣传; '
                                     '失败费用已计入各组全样本'),
        'declared_limits': '离线替身链: 质量结论仅证明链路, 不评模型能力; '
                           '真实费用与质量结论需 --run-live 冻结实验',
    }
    with open(os.path.join(output, 'report.json'), 'w', encoding='utf-8') as fh:
        json.dump(report, fh, ensure_ascii=False, indent=1, sort_keys=True)
    return report


def render_markdown(report: dict) -> str:
    lines = ['# 四组能力实验报告(dry-run)',
             '',
             f"模式: {report['mode']} · 真实模型调用: {report['live_calls']}"
             f" · 代码 SHA: `{report['code_sha']}`",
             '', '| 组 | 路径 | accepted | failed | blocked | 调用 | 已知费用($) | 未知费用 |',
             '|---|---|---|---|---|---|---|---|']
    for arm, row in sorted(report['arms'].items()):
        lines.append(
            f"| {arm} | {row['title']} | {row['accepted']} | {row['failed']} "
            f"| {row['blocked_by_baseline']} | {row['model_calls']} "
            f"| {row['known_cost_usd']:.4f} | {row['unknown_cost_calls']} |")
    lines += ['', f"> {report['declared_limits']}",
              f"> {report['paired_survivorship_bias']}"]
    return '\n'.join(lines) + '\n'


def write_markdown(output: str, report: dict | None = None) -> str:
    report = report or build_report(output)
    path = os.path.join(output, 'report.md')
    with open(path, 'w', encoding='utf-8', newline='\n') as fh:
        fh.write(render_markdown(report))
    return path
