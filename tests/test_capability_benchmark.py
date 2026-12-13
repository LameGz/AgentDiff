"""四组能力实验(离线链)回归: 零出站/B=C 同拆法/V2 门槛/manifest 确定性/
live 拒绝门。真实 ProjectService 编排, 供应商全部替身。"""
from __future__ import annotations

import json
import os

import pytest

from benchmarks import capability_report as cap_report
from benchmarks import capability_run as cap
from benchmarks.capability_cases import CASES_BY_ID


@pytest.fixture(autouse=True)
def _no_outbound(monkeypatch):
    """任何出站 HTTP 都是失败: dry-run 链零真实模型调用。"""
    def explode(*a, **k):
        raise AssertionError('dry-run 不得发起出站请求')
    monkeypatch.setattr('urllib.request.urlopen', explode)


def test_manifest_freezes_order_and_hashes_deterministically(tmp_path):
    first = cap.build_manifest(seed=7, repeats=1)
    second = cap.build_manifest(seed=7, repeats=1)
    assert first['case_order'] == second['case_order'], '同种子必得同顺序'
    assert first['code_sha'], '代码 SHA 必须记录(unknown 也算)'
    other = cap.build_manifest(seed=8, repeats=1)
    assert first['arms']['B']['plan_digests'] == second['arms']['B']['plan_digests']
    # B 与 C 冻结同一拆法: 计划逐字节相同(仅 worker 路由不同)
    assert first['arms']['B']['plan_digests'] == first['arms']['C']['plan_digests']
    assert first['arms']['A']['plan_digests'] != first['arms']['B']['plan_digests']
    assert len(first['case_order']) == 4 * 3  # 4 组 × 3 用例 × 1 重复
    assert {c['holdout_id'] for c in first['cases'].values()} and \
        all('registry_digest' in c for c in first['cases'].values())


def test_run_live_gate_refuses_without_budget_or_manifest(capsys):
    with pytest.raises(SystemExit):
        cap.main(['--run-live', '--output', os.path.join(str(0), 'x')])
    err = capsys.readouterr().err
    assert 'manifest' in err and '预算' in err, err
    with pytest.raises(SystemExit):
        cap.main(['--run-live', '--manifest', 'm.json',
                  '--budget-currency', 'CNY', '--max-known-cost', '0',
                  '--output', '/tmp/x'])
    assert '预算' in capsys.readouterr().err


def test_dry_run_full_chain_zero_live_calls(tmp_path):
    output = str(tmp_path / 'cap-out')
    summary = cap.run_dry(output, seed=7, repeats=1,
                          case_ids=['writing', 'warehouse', 'revision'])
    assert summary['live_calls'] == 0
    rows = summary['results']
    # 每组 writing/warehouse 走完整链并 accepted
    for arm in ('A', 'B', 'C', 'D'):
        cell = next(r for r in rows if r['arm'] == arm and r['case'] == 'writing')
        assert cell['status'] == 'accepted', cell
        assert cell['model_calls'] >= 1, '真实编排应有模型调用事实(替身)'
        assert cell['run_dir']
    # revision(V2) 在本组 V1(warehouse) 验收后才执行
    for arm in ('A', 'B', 'C', 'D'):
        v2 = next(r for r in rows if r['arm'] == arm and r['case'] == 'revision')
        v1 = next(r for r in rows if r['arm'] == arm and r['case'] == 'warehouse')
        assert (v2['status'] == 'accepted') == (v1['status'] == 'accepted'), (arm, v1, v2)
    manifest = json.load(open(os.path.join(output, 'manifest.json'), encoding='utf-8'))
    assert manifest['seed'] == 7


def test_v2_blocked_when_v1_not_accepted(tmp_path):
    """V1 失败(检查不过)的组, 其 V2 标 blocked_by_baseline, 不混入成功率。"""
    import copy
    output = str(tmp_path / 'cap-blocked')
    # 让 warehouse 的 node 检查必然失败(深拷贝留存原值, 用例注册表不被污染)
    case = CASES_BY_ID['warehouse']
    original = copy.deepcopy(case['registry'])
    case['registry']['checks']['node']['argv'] = [
        __import__('sys').executable, '-c', 'assert False, "V1 must fail"']
    try:
        summary = cap.run_dry(output, seed=3, repeats=1,
                              case_ids=['warehouse', 'revision'])
    finally:
        case['registry'].clear()
        case['registry'].update(original)
    for arm in ('A', 'B', 'C', 'D'):
        v1 = next(r for r in summary['results']
                  if r['arm'] == arm and r['case'] == 'warehouse')
        v2 = next(r for r in summary['results']
                  if r['arm'] == arm and r['case'] == 'revision')
        assert v1['status'] == 'failed', (arm, v1)
        assert v2['status'] == 'blocked_by_baseline', (arm, v2)
        assert 'not accepted' in v2['reason']


def test_report_separates_blocked_and_keeps_unknown_visible(tmp_path):
    output = str(tmp_path / 'cap-report')
    summary = cap.run_dry(output, seed=7, repeats=1,
                          case_ids=['writing'])
    assert all(r['status'] == 'accepted' for r in summary['results'])
    report = cap_report.build_report(output)
    for arm in ('A', 'B', 'C', 'D'):
        row = report['arms'][arm]
        assert row['accepted'] == 1 and row['blocked_by_baseline'] == 0
        # 替身通道无价: 未知费用可见, 不归零成"免费"
        assert row['model_calls'] >= 1
    assert report['live_calls'] == 0
    assert '不可单独宣传' in report['paired_survivorship_bias']
    md = cap_report.render_markdown(report)
    assert '| A |' in md and 'blocked' in md
    path = cap_report.write_markdown(output)
    assert os.path.isfile(path)


def test_cli_dry_run_writes_outputs(tmp_path, capsys):
    out = str(tmp_path / 'cli-out')
    code = cap.main(['--dry-run', '--output', out, '--repeats', '1',
                     '--seed', '5'])
    assert code == 0
    stdout = capsys.readouterr().out
    assert '真实模型调用=0' in stdout
    assert os.path.isfile(os.path.join(out, 'manifest.json'))
    assert os.path.isfile(os.path.join(out, 'summary.json'))
    with pytest.raises(SystemExit):
        cap.main(['--dry-run', '--output', 'relative-dir'])
