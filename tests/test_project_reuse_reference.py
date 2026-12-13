"""引用式复用声明回归(2026-10-20 修复: 模型不转写密码学摘要)。

背景: 统一池先导的同项目追加修改场景, planner 把上下文里的 sha256 复制成
65 位被 _parse_reused 拒绝, explain_rejection 却泛化报成拓扑问题, 工作区
未进入实现(公开证据: docs/benchmarks/pool-pilot-evidence-2026-10-19/
plan.rejected.txt)。修复后契约:
  - 引用式(新): reused_tasks 用 paths 引用沿用文件, sha256 由后端从来源 run
    的已验收交付证据解析, 再对照当前磁盘; 模型输出里不出现任何摘要。
  - 逐字式(旧, 兼容): files:{路径:sha256} 继续接受, 64 位小写 hex 不放宽,
    仍须与证据逐一对照。
  - 拒因必须落到具体字段(字段名/期望/实际), 不再泛化。
零网络(FakeRouter 语义: Router._call_api 由测试替身接管)。
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_projects import env, _mk_service, _wait_terminal  # noqa: E402,F401
from app import events, project_planning  # noqa: E402
from app.router import Router  # noqa: E402

_REPO_ROOT = Path(__file__).resolve().parents[1]
_REAL_REJECTED = (_REPO_ROOT / "docs" / "benchmarks"
                  / "pool-pilot-evidence-2026-10-19" / "plan.rejected.txt")

INITIAL_PLAN = json.dumps(
    [{"id": "original", "title": "Original feature",
      "task": "Build CRUD and JSON export", "needs": []}])


def _install(monkeypatch, responder):
    def call(self, provider, system, user, on_event=None):
        if ("项目任务拆解" not in system and "项目增量规划" not in system):
            return "PASS"
        return responder(system, user)
    monkeypatch.setattr(Router, "_call_api", call)


def _initial(svc):
    p = svc.create("Build original CRUD and JSON export",
                   test_commands=[[sys.executable, "-c", "print('ok')"]])
    svc.submit(p["id"])
    p = _wait_terminal(svc, p["id"])
    assert p["status"] == "accepted", p
    return p


def _validate_tasks(raw, allow_empty=False):
    from app.projects import _validate_task_list
    return _validate_task_list(raw, allow_empty)


# ── 1. 真实失败证据的离线回归 ──────────────────────────────────────


def test_real_rejected_plan_specific_error_names_field_and_length():
    """先导实验原样被拒计划: 拒绝不放松, 拒因必须指向具体字段而非拓扑。"""
    raw = _REAL_REJECTED.read_text(encoding="utf-8")
    assert project_planning.parse_plan(raw, True, _validate_tasks) is None, \
        "65 位摘要必须仍然被拒(不许放宽摘要正则)"
    reason = project_planning.explain_rejection(raw, _validate_tasks)
    assert "reused_tasks[0]" in reason, reason
    assert "files['warehouse/__main__.py']" in reason, reason
    assert "64 lowercase hex" in reason and "65" in reason, reason
    assert "paths" in reason, f"拒因须给出引用式的正确出路: {reason}"


def test_real_rejected_plan_would_parse_with_reference_form():
    """同一计划改用引用式声明(去掉模型转写的摘要)即可解析 — 修复的就是这个失败模式。"""
    raw = _REAL_REJECTED.read_text(encoding="utf-8")
    data = json.loads(raw)
    data["reused_tasks"] = [{
        "task_id": item["task_id"], "source_run": item["source_run"],
        "paths": sorted(item["files"]), "reason": item["reason"]}
        for item in data["reused_tasks"]]
    plan = project_planning.parse_plan(json.dumps(data, ensure_ascii=False),
                                       True, _validate_tasks)
    assert plan is not None
    entry = plan["reused_tasks"][0]
    assert entry["paths"] and "files" not in entry, \
        "引用式条目不得携带模型转写的摘要"


# ── 2. 引用式的解析与证据解析(单元) ────────────────────────────────


def _journal(tmp_path):
    (tmp_path / "artifact.py").write_bytes(b"accepted")
    digest = hashlib.sha256(b"accepted").hexdigest()
    return [
        {"type": "project.plan.recorded", "run": "run-1",
         "tasks": [{"id": "original"}]},
        {"type": "project.acceptance.recorded", "run": "run-1",
         "revision": 1, "status": "accepted",
         "files": {"artifact.py": digest}}], digest


def _ref_plan(paths, base_revision=1, mode="incremental"):
    return {"mode": mode, "base_revision": base_revision,
            "reused_tasks": [{"task_id": "original", "source_run": "run-1",
                              "paths": paths, "reason": "kept"}],
            "tasks": [] if mode == "no_change"
            else [{"id": "w", "title": "W", "task": "do", "needs": []}]}


def test_reference_form_parses_and_backend_resolves_digests(tmp_path):
    journal, digest = _journal(tmp_path)
    raw = json.dumps(_ref_plan(["artifact.py"]))
    plan = project_planning.parse_plan(raw, True, _validate_tasks)
    assert plan is not None
    verified, err = project_planning.verify_reuse(plan, journal, str(tmp_path))
    assert err is None, err
    # 模型没有提供任何摘要, verified 的 files 完全来自已验收证据
    assert verified[0]["files"] == {"artifact.py": digest}
    assert verified[0]["task_id"] == "original"


def test_reference_form_stale_disk_rejected_before_worker(tmp_path):
    journal, _digest = _journal(tmp_path)
    (tmp_path / "artifact.py").write_bytes(b"drifted")
    plan = dict(_ref_plan(["artifact.py"]))
    _, err = project_planning.verify_reuse(plan, journal, str(tmp_path))
    assert err and "stale file hash" in err, err


def test_reference_form_path_outside_delivery_rejected(tmp_path):
    journal, _digest = _journal(tmp_path)
    (tmp_path / "other.py").write_bytes(b"new")
    _, err = project_planning.verify_reuse(
        dict(_ref_plan(["other.py"])), journal, str(tmp_path))
    assert err and "not in accepted delivery" in err, err


def test_reference_form_source_must_have_accepted_delivery(tmp_path):
    journal, _digest = _journal(tmp_path)
    no_delivery = [e for e in journal
                   if e["type"] != "project.acceptance.recorded"]
    _, err = project_planning.verify_reuse(
        dict(_ref_plan(["artifact.py"])), no_delivery, str(tmp_path))
    assert err and ("no accepted delivery" in err
                    or "no accepted baseline" in err), err


def test_reference_form_task_must_belong_to_source_run(tmp_path):
    """引用式的 task_id 必须能在来源 run 的已记录计划中找到归属 —
    不允许借别人交付的文件冒充本任务的复用证据。"""
    journal, _digest = _journal(tmp_path)
    plan = dict(_ref_plan(["artifact.py"]))
    plan["reused_tasks"][0]["task_id"] = "task-never-planned"
    _, err = project_planning.verify_reuse(plan, journal, str(tmp_path))
    assert err and "task not in recorded plan" in err, err


def test_reference_form_source_without_recorded_plan_rejected(tmp_path):
    """来源 run 没有任何已记录计划(凭空 run id)时拒绝, 不猜测归属。"""
    journal, _digest = _journal(tmp_path)
    plan = dict(_ref_plan(["artifact.py"]))
    plan["reused_tasks"][0]["source_run"] = "run-never-existed"
    _, err = project_planning.verify_reuse(plan, journal, str(tmp_path))
    assert err and "no recorded plan" in err, err


def test_reference_form_wrong_base_revision_rejected(tmp_path):
    """引用式同样受 base_revision 对齐约束: 错版本拒绝(与逐字式同口径)。"""
    journal, _digest = _journal(tmp_path)
    _, err = project_planning.verify_reuse(
        dict(_ref_plan(["artifact.py"], base_revision=999)),
        journal, str(tmp_path))
    assert err and "base_revision" in err, err


def test_malformed_reference_shapes_report_specific_fields():
    def err_of(reused):
        raw = json.dumps({"mode": "incremental", "base_revision": 1,
                          "change_summary": "s", "affected_paths": [],
                          "reused_tasks": reused,
                          "tasks": [{"id": "w", "title": "W", "task": "do",
                                     "needs": []}],
                          "acceptance_targets": ["t"]})
        assert project_planning.parse_plan(raw, True, _validate_tasks) is None
        return project_planning.explain_rejection(raw, _validate_tasks)

    reason = err_of([{"task_id": "original", "source_run": "run-1",
                      "paths": [], "reason": "kept"}])
    assert "paths must be a non-empty array" in reason, reason
    reason = err_of([{"task_id": "original", "source_run": "run-1",
                      "paths": ["a.py"],
                      "files": {"a.py": "b" * 64}, "reason": "kept"}])
    assert "both files and paths" in reason, reason
    reason = err_of([{"task_id": "original", "source_run": "run-1",
                      "paths": ["../escape.py"], "reason": "kept"}])
    assert "not a safe workspace-relative path" in reason, reason
    reason = err_of([{"task_id": "original", "source_run": "run-1",
                      "paths": ["a.py", "a.py"], "reason": "kept"}])
    assert "duplicate paths" in reason, reason
    reason = err_of([{"task_id": "original", "source_run": "run-1",
                      "files": {"a.py": "a" * 65}, "reason": "kept"}])
    assert "64 lowercase hex" in reason and "65" in reason, reason


def test_no_change_reference_evidence_requires_non_empty_paths():
    raw = json.dumps({"mode": "no_change", "base_revision": 1,
                      "change_summary": "fine", "affected_paths": [],
                      "reused_tasks": [{"task_id": "original",
                                        "source_run": "run-1",
                                        "paths": ["artifact.py"],
                                        "reason": "kept"}],
                      "tasks": [], "acceptance_targets": ["t"]})
    plan = project_planning.parse_plan(raw, True, _validate_tasks)
    assert plan is not None, "引用式证据支撑的 no_change 应可解析"


# ── 3. 逐字式(旧)兼容: 行为不回退 ─────────────────────────────────


def test_legacy_files_form_still_parses_and_verifies(tmp_path):
    journal, digest = _journal(tmp_path)
    raw = json.dumps({"mode": "incremental", "base_revision": 1,
                      "change_summary": "s", "affected_paths": [],
                      "reused_tasks": [{"task_id": "original",
                                        "source_run": "run-1",
                                        "files": {"artifact.py": digest},
                                        "reason": "kept"}],
                      "tasks": [{"id": "w", "title": "W", "task": "do",
                                 "needs": []}],
                      "acceptance_targets": ["t"]})
    plan = project_planning.parse_plan(raw, True, _validate_tasks)
    assert plan is not None, "旧 files 形态必须继续兼容(冻结契约依赖)"
    verified, err = project_planning.verify_reuse(plan, journal, str(tmp_path))
    assert err is None and verified[0]["files"] == {"artifact.py": digest}


def test_legacy_wrong_digest_still_rejected_at_evidence_check(tmp_path):
    journal, _digest = _journal(tmp_path)
    (tmp_path / "artifact.py").write_bytes(b"accepted")
    plan = {"mode": "incremental", "base_revision": 1,
            "reused_tasks": [{"task_id": "original", "source_run": "run-1",
                              "files": {"artifact.py": "c" * 64},
                              "reason": "kept"}], "tasks": []}
    _, err = project_planning.verify_reuse(plan, journal, str(tmp_path))
    assert err and "digest does not match accepted delivery" in err, err


# ── 4. 端到端: 引用式追加修改轮与真实失败场景 ──────────────────────


def _reference_incremental(old):
    return json.dumps({
        "mode": "incremental", "base_revision": old["revision"],
        "change_summary": "Add CSV export", "affected_paths": ["artifact.py"],
        "reused_tasks": [{"task_id": "original",
                          "source_run": old["runs"][-1]["run_id"],
                          "paths": sorted(old["acceptance"]["files"]),
                          "reason": "unchanged validated original feature"}],
        "tasks": [{"id": "csv_export", "title": "CSV export",
                   "task": "Add CSV export only; retain existing behavior",
                   "needs": [], "output_paths": ["artifact.py"]}],
        "acceptance_targets": ["CSV export plus original regression checks"]})


def test_incremental_reference_reuse_end_to_end(env, monkeypatch):
    state = {}

    def responder(system, user):
        if "项目增量规划" not in system:
            return INITIAL_PLAN
        state.setdefault("prompt", user)
        return _reference_incremental(state["old"])

    _install(monkeypatch, responder)
    svc = _mk_service(env)
    old = _initial(svc)
    state["old"] = old
    reply = svc.submit(old["id"], "Add CSV export")
    current = _wait_terminal(svc, old["id"])
    assert current["status"] == "accepted", current
    # 规划提示不再携带任何 sha256: 引用式模型输出里不该出现摘要
    prompt = state["prompt"]
    assert sorted(old["acceptance"]["files"])[0] in prompt, "沿用路径须在上下文"
    for digest in (old["acceptance"]["files"] or {}).values():
        assert digest not in prompt, "上下文不得诱导模型转写摘要"
    # 事件里的复用证据由后端解析, 与已验收交付完全一致
    journal = events.replay(env["base"], "project-" + old["id"])
    reused = [e for e in journal if e["type"] == "project.task.reused"
              and e.get("run") == reply["run_id"]]
    assert reused, "复用事件必须落事件流"
    assert reused[0]["files"] == old["acceptance"]["files"]
    assert reused[0]["task_id"] == "original"


def test_transcribed_digest_failure_is_reported_specifically(env, monkeypatch):
    """先导失败模式的端到端回归: 模型转写 65 位摘要 → 计划被拒、无 worker 写盘、
    拒因指向具体字段。"""
    state = {}

    def responder(system, user):
        if "项目增量规划" not in system:
            return INITIAL_PLAN
        old = state["old"]
        plan = json.loads(_reference_incremental(old))
        plan["reused_tasks"][0]["files"] = {
            rel: ("8" + digest) if i == 0 else digest  # 首个摘要多复制一位
            for i, (rel, digest) in enumerate(old["acceptance"]["files"].items())}
        plan["reused_tasks"][0].pop("paths")
        return json.dumps(plan, ensure_ascii=False)

    _install(monkeypatch, responder)
    svc = _mk_service(env)
    old = _initial(svc)
    state["old"] = old
    before = (Path(old["workspace"]) / "artifact.py").read_bytes()
    reply = svc.submit(old["id"], "Add CSV export")
    current = _wait_terminal(svc, old["id"])
    assert current["status"] in ("failed", "needs_acceptance"), current
    assert (Path(old["workspace"]) / "artifact.py").read_bytes() == before, \
        "计划被拒后不得有任何 worker 写盘"
    run_events = events.replay(env["base"], reply["run_id"])
    assert not any(e["type"] == "step.started"
                   and str(e.get("step", "")).startswith("t-")
                   for e in run_events), "被拒计划不得派发实现步骤"
    journal = events.replay(env["base"], "project-" + old["id"])
    rejected = [e for e in journal if e["type"] == "project.plan.rejected"
                and e.get("run") == reply["run_id"]]
    assert rejected, "拒因必须持久化"
    reason = rejected[-1]["reason"]
    assert "reused_tasks[0]" in reason and "64 lowercase hex" in reason, reason


def test_no_change_reference_reuse_end_to_end(env, monkeypatch):
    state = {}

    def responder(system, user):
        if "项目增量规划" not in system:
            return INITIAL_PLAN
        old = state["old"]
        return json.dumps({
            "mode": "no_change", "base_revision": old["revision"],
            "change_summary": "Already satisfied", "affected_paths": [],
            "reused_tasks": [{"task_id": "original",
                              "source_run": old["runs"][-1]["run_id"],
                              "paths": sorted(old["acceptance"]["files"]),
                              "reason": "unchanged validated feature"}],
            "tasks": [], "acceptance_targets": ["Existing checks"]})

    _install(monkeypatch, responder)
    svc = _mk_service(env)
    old = _initial(svc)
    state["old"] = old
    before = (Path(old["workspace"]) / "artifact.py").read_bytes()
    reply = svc.submit(old["id"], "Verify existing export; nothing new")
    current = _wait_terminal(svc, old["id"])
    assert (Path(old["workspace"]) / "artifact.py").read_bytes() == before
    assert current["acceptance"]["status"] == "no_change", current
    assert current["acceptance"]["checks"] \
        and all(c["ok"] for c in current["acceptance"]["checks"])
    journal = events.replay(env["base"], "project-" + old["id"])
    assert [e for e in journal if e["type"] == "project.task.reused"
            and e.get("run") == reply["run_id"]]
