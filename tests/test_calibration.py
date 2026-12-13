"""calibration.scan 的离线测试: 用 tmp_path 造假事件流,验证"决策-结果"配对与分桶。

覆盖场景(对应校准方法论):
  sharp 后成功 / sharp 后升档失败 / split 后成功 / 无终局不计入
  边界值(p=0.8 记 sharp、p=0.5 记 split) / 非 Jev 决策一律忽略 /
  打回与 run.failed 的失败优先语义 / 空 data 根不炸 / CLI 样本不足提示。
"""
import json
import os
import subprocess
import sys

from app.calibration import scan

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _write_run(base, run_id, events):
    """在 base/runs/<run_id>/events.jsonl 落一份假事件流(带 ts/seq, 契约同 app.events)。"""
    d = os.path.join(str(base), "runs", run_id)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "events.jsonl"), "w", encoding="utf-8") as fh:
        for i, fields in enumerate(events, 1):
            evt = {"ts": 1790000000.0 + i, "run_id": run_id, "seq": i}
            evt.update(fields)
            fh.write(json.dumps(evt, ensure_ascii=False) + "\n")


def _main_fixture(base):
    """六个假 run,合计 8 条计入样本 + 1 条未定局。

    r-a: sharp 派活(p=0.9)→完成; sharp 定档(0.85)→run.completed   → 2 成功
    r-b: sharp 派活(p=0.85)→升档失败; run.failed                  → 1 失败
    r-c: split 技能直派(p=0.65)→完成; split 定档(0.6)→run.completed → 2 成功
    r-d: sharp 派活(p=0.95)→流结束无终局                          → 未定不计入
    r-e: 边界 p=0.80(sharp)→完成; p=0.50(split 下界)→完成          → 2 成功
    r-g: split 派活(p=0.55)→升档失败; run.failed                  → 1 失败
    """
    _write_run(base, "r-a", [
        {"type": "run.started", "template": "t"},
        {"type": "jev.note", "difficulty": "mid", "provider": "jev:systemone",
         "confidence": 0.85, "reason": "常规模块"},
        {"type": "step.started", "step": "s1"},
        {"type": "step.routed", "step": "s1", "provider": "glm-flash", "by": "jev", "p": 0.9},
        {"type": "step.completed", "step": "s1"},
        {"type": "run.completed", "chars": 10},
    ])
    _write_run(base, "r-b", [
        {"type": "run.started", "template": "t"},
        {"type": "jev.note", "difficulty": "heavy", "provider": "demo-planner-light",
         "confidence": 0.95, "reason": "兜底重判, 不算 Jev 决策"},
        {"type": "step.started", "step": "s2"},
        {"type": "step.routed", "step": "s2", "provider": "glm-deep", "by": "jev", "p": 0.85},
        {"type": "step.escalated", "step": "s2", "from_tier": "mid", "to_tier": "heavy"},
        {"type": "run.failed", "error": "x"},
    ])
    _write_run(base, "r-c", [
        {"type": "run.started", "template": "t"},
        {"type": "jev.note", "difficulty": "mid", "provider": "jev:systemone",
         "confidence": 0.6, "reason": "拿不准"},
        {"type": "step.started", "step": "s3"},
        {"type": "skill.activated", "skill": "pack-x", "routed_by": "jev",
         "p": 0.65, "step": "s3"},
        {"type": "step.completed", "step": "s3"},
        {"type": "run.completed", "chars": 10},
    ])
    _write_run(base, "r-d", [
        {"type": "run.started", "template": "t"},
        {"type": "step.started", "step": "s4"},
        {"type": "step.routed", "step": "s4", "provider": "glm-flash", "by": "jev", "p": 0.95},
        # 到流结束: 没有 completed / escalated / rework / run.failed → 未定
    ])
    _write_run(base, "r-e", [
        {"type": "run.started", "template": "t"},
        {"type": "step.started", "step": "s5"},
        {"type": "step.routed", "step": "s5", "provider": "glm-deep", "by": "jev", "p": 0.80},
        {"type": "step.completed", "step": "s5"},
        {"type": "step.started", "step": "s6"},
        {"type": "step.routed", "step": "s6", "provider": "glm-flash", "by": "jev", "p": 0.50},
        {"type": "step.completed", "step": "s6"},
        {"type": "run.completed", "chars": 10},
    ])
    _write_run(base, "r-g", [
        {"type": "run.started", "template": "t"},
        {"type": "step.started", "step": "s7"},
        {"type": "step.routed", "step": "s7", "provider": "glm-flash", "by": "jev", "p": 0.55},
        {"type": "step.escalated", "step": "s7", "from_tier": "light", "to_tier": "mid"},
        {"type": "run.failed", "error": "x"},
    ])


def test_scan_pairs_decisions_with_outcomes(tmp_path):
    """主场景: 总量 / 对照组 / 分桶 / 建议阈值 全部对得上。"""
    _main_fixture(tmp_path)
    r = scan(str(tmp_path))

    assert r["decisions"] == 8          # 8 条有结果的决策-结果对
    assert r["undecided"] == 1          # r-d 的 p=0.95 无终局, 未计入
    assert r["runs"] == 6               # 6 个 run 都被扫过

    # 对照组: sharp(≥0.8): r-a 派活/定档, r-b 派活, r-e p=0.8 → 4 样本 3 成功
    assert r["sharp"] == {"total": 4, "ok": 3, "rate": 0.75}
    # split(0.5≤p<0.8): r-c 技能/定档, r-e p=0.5, r-g → 4 样本 3 成功
    assert r["split"] == {"total": 4, "ok": 3, "rate": 0.75}

    # 分桶: 边界归左(左闭右开); 空桶 rate=None
    by_range = {b["range"]: b for b in r["buckets"]}
    assert by_range["[0.5,0.6)"] == {"range": "[0.5,0.6)", "total": 2, "ok": 1, "rate": 0.5}
    assert by_range["[0.6,0.7)"] == {"range": "[0.6,0.7)", "total": 2, "ok": 2, "rate": 1.0}
    assert by_range["[0.7,0.8)"] == {"range": "[0.7,0.8)", "total": 0, "ok": 0, "rate": None}
    assert by_range["[0.8,0.9)"] == {"range": "[0.8,0.9)", "total": 3, "ok": 2, "rate": 0.667}
    assert by_range["[0.9,1.01)"] == {"range": "[0.9,1.01)", "total": 1, "ok": 1, "rate": 1.0}

    # 建议阈值: 从低到高第一个成功率≥0.9 的桶 → [0.6,0.7) 的下界 0.6
    assert r["suggested"]["threshold"] == 0.6
    assert isinstance(r["suggested"]["reason"], str) and r["suggested"]["reason"]

    # 按决策种类切片: route 5(成功3, r-b/r-g 败) / skill 1(成功1) / tier 2(成功2)
    assert r["by_kind"]["route"] == {"total": 5, "ok": 3, "rate": 0.6}
    assert r["by_kind"]["skill"] == {"total": 1, "ok": 1, "rate": 1.0}
    assert r["by_kind"]["tier"] == {"total": 2, "ok": 2, "rate": 1.0}


def test_non_jev_events_are_ignored(tmp_path):
    """by=price 的派活 / routed_by=main 的派遣 / 兜底 LLM 的定档都不是 Jev 决策。"""
    _write_run(tmp_path, "r-f", [
        {"type": "run.started", "template": "t"},
        {"type": "step.routed", "step": "s1", "provider": "glm-deep", "by": "price", "p": 0.99},
        {"type": "skill.activated", "skill": "pack-x", "routed_by": "main",
         "p": 1.0, "step": "s1"},
        {"type": "jev.note", "difficulty": "mid", "provider": "demo-planner-heavy",
         "confidence": 0.99, "reason": "兜底重判"},
        {"type": "step.completed", "step": "s1"},
        {"type": "run.completed", "chars": 10},
    ])
    r = scan(str(tmp_path))
    assert r["decisions"] == 0
    assert r["undecided"] == 0
    assert r["suggested"]["threshold"] is None


def test_jev_decision_without_p_is_skipped(tmp_path):
    """没有数值 p 的决策进不了曲线(旧版本事件/主模型派遣), 只能跳过。"""
    _write_run(tmp_path, "r-h", [
        {"type": "run.started", "template": "t"},
        {"type": "skill.activated", "skill": "pack-x", "routed_by": "jev", "step": "s1"},
        {"type": "step.completed", "step": "s1"},
        {"type": "run.completed", "chars": 10},
    ])
    r = scan(str(tmp_path))
    assert r["decisions"] == 0


def test_rework_counts_as_failure_even_after_completion(tmp_path):
    """打回(指向该 step)记失败——即使它发生在 step.completed 之后。

    编排器的真实事件序是 completed 先落、tests/rework 后落;校准取失败优先
    (宁可保守), 否则低置信决策常被打回这件事曲线看不出来。
    """
    _write_run(tmp_path, "r-i", [
        {"type": "run.started", "template": "t"},
        {"type": "step.started", "step": "s1"},
        {"type": "step.routed", "step": "s1", "provider": "glm-deep", "by": "jev", "p": 0.9},
        {"type": "step.completed", "step": "s1"},
        {"type": "step.rework", "step": "s1", "review": "review", "budget_left": 1},
        {"type": "run.completed", "chars": 10},
    ])
    r = scan(str(tmp_path))
    assert r["decisions"] == 1
    assert r["sharp"]["total"] == 1
    assert r["sharp"]["ok"] == 0
    assert r["sharp"]["rate"] == 0.0


def test_run_failed_is_the_fallback_outcome(tmp_path):
    """决策的 step 完成了, 但 run 后来挂了 → 该决策记失败(run.failed 兜底)。"""
    _write_run(tmp_path, "r-j", [
        {"type": "run.started", "template": "t"},
        {"type": "step.started", "step": "s1"},
        {"type": "step.routed", "step": "s1", "provider": "glm-deep", "by": "jev", "p": 0.9},
        {"type": "step.completed", "step": "s1"},
        {"type": "step.started", "step": "s2"},
        {"type": "run.failed", "error": "boom"},
    ])
    r = scan(str(tmp_path))
    assert r["decisions"] == 1
    assert r["sharp"]["ok"] == 0


def test_no_qualifying_bucket_suggests_none(tmp_path):
    """所有桶成功率都不达标 → 建议阈值为 None(维持现值继续积累)。"""
    _write_run(tmp_path, "r-k", [
        {"type": "run.started", "template": "t"},
        {"type": "step.started", "step": "s1"},
        {"type": "step.routed", "step": "s1", "provider": "glm-deep", "by": "jev", "p": 0.95},
        {"type": "step.escalated", "step": "s1", "from_tier": "mid", "to_tier": "heavy"},
        {"type": "run.failed", "error": "x"},
    ])
    r = scan(str(tmp_path))
    assert r["decisions"] == 1
    assert r["suggested"]["threshold"] is None
    assert "维持现值" in r["suggested"]["reason"]


def test_empty_data_root_is_safe(tmp_path):
    """没有 runs 目录 / 空 data 根: 全零统计, 不炸, 建议阈值为 None。"""
    r = scan(str(tmp_path))
    assert r["decisions"] == 0
    assert r["runs"] == 0
    assert r["sharp"]["total"] == 0
    assert [b["total"] for b in r["buckets"]] == [0, 0, 0, 0, 0]
    assert r["suggested"]["threshold"] is None


def test_cli_reports_insufficient_sample(tmp_path):
    """python -m app.calibration --data <tmp>: 样本不足时明说, 退出码 0。"""
    _write_run(tmp_path, "r-a", [
        {"type": "run.started", "template": "t"},
        {"type": "step.started", "step": "s1"},
        {"type": "step.routed", "step": "s1", "provider": "glm-deep", "by": "jev", "p": 0.9},
        {"type": "step.completed", "step": "s1"},
        {"type": "run.completed", "chars": 10},
    ])
    env = dict(os.environ, PYTHONPATH=REPO_ROOT, PYTHONIOENCODING="utf-8")
    proc = subprocess.run(
        [sys.executable, "-m", "app.calibration", "--data", str(tmp_path)],
        capture_output=True, text=True, encoding="utf-8",
        cwd=REPO_ROOT, env=env, timeout=120)
    assert proc.returncode == 0, proc.stderr
    assert "样本不足" in proc.stdout
    assert "阈值维持现值" in proc.stdout
    assert "p-成功率曲线" in proc.stdout
