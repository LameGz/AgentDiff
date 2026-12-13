"""增量规划回归测试(后台增量规划/复用验证/no_change — Package B)。零网络。

补充 tests/test_journey_incremental_acceptance.py(调用方契约, 不可改)之外的
确定性回归: 复用证据校验的单元语义、旧式数组在增量请求上的保守适配(不许虚称
复用)、规划元数据投影、复用哈希过期不被新 worker 写盘"救活"。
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


def _incremental_plan(old):
    return json.dumps({
        "mode": "incremental", "base_revision": old["revision"],
        "change_summary": "Add CSV export", "affected_paths": ["artifact.py"],
        "reused_tasks": [{"task_id": "original",
                          "source_run": old["runs"][-1]["run_id"],
                          "files": old["acceptance"]["files"],
                          "reason": "unchanged validated original feature"}],
        "tasks": [{"id": "csv_export", "title": "CSV export",
                   "task": "Add CSV export only; retain existing behavior",
                   "needs": [], "output_paths": ["artifact.py"]}],
        "acceptance_targets": ["CSV export plus original regression checks"]})


def test_incremental_reuse_metadata_is_projected(env, monkeypatch):
    state = {}

    def responder(system, user):
        if "项目增量规划" not in system:
            return INITIAL_PLAN
        return _incremental_plan(state["old"])

    _install(monkeypatch, responder)
    svc = _mk_service(env)
    old = _initial(svc)
    state["old"] = old
    reply = svc.submit(old["id"], "Add CSV export")
    current = _wait_terminal(svc, old["id"])
    assert current["status"] == "accepted", current
    got = svc.get(old["id"])
    # UI 可读元数据: 项目详情 + 历史 attempt 均带规划/复用摘要
    assert got["planning"] and got["planning"]["mode"] == "incremental"
    assert got["planning"]["run"] == reply["run_id"]
    assert got["planning"]["reused_tasks"][0]["task_id"] == "original"
    group = next(h for h in got["history"] if h["revision"] == 2)
    attempt = group["attempts"][-1]
    assert attempt["run_id"] == reply["run_id"]
    assert attempt["planning"]["mode"] == "incremental"
    assert attempt["reused_tasks"][0]["source_run"] == old["runs"][-1]["run_id"]


def test_legacy_array_on_incremental_request_does_not_claim_reuse(env, monkeypatch):
    # 增量请求上模型回了旧式任务数组: 保守适配为普通实施轮, 不得虚称证据复用
    _install(monkeypatch, lambda system, user: json.dumps(
        [{"id": "a", "title": "A", "task": "redo the work", "needs": []}]))
    svc = _mk_service(env)
    old = _initial(svc)
    reply = svc.submit(old["id"], "Add CSV export")
    current = _wait_terminal(svc, old["id"])
    assert current["status"] == "accepted", current
    journal = events.replay(env["base"], "project-" + old["id"])
    assert not [e for e in journal if e["type"] == "project.task.reused"]
    analyzed = [e for e in journal if e["type"] == "project.change.analyzed"]
    assert analyzed and analyzed[-1]["run"] == reply["run_id"]
    assert analyzed[-1]["mode"] == "incremental"
    assert analyzed[-1]["legacy"] is True


def test_no_change_plan_without_reuse_evidence_is_rejected():
    def validate_tasks(raw, allow_empty=False):
        return [] if allow_empty and not raw else None
    raw = json.dumps({"mode": "no_change", "base_revision": 1,
                      "change_summary": "already fine", "affected_paths": [],
                      "reused_tasks": [], "tasks": [],
                      "acceptance_targets": ["x"]})
    assert project_planning.parse_plan(raw, True, validate_tasks) is None, \
        "no_change without verifiable reuse evidence must not be accepted"


def test_reuse_verification_rejects_traversal_stale_and_missing_source(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "artifact.py").write_text("# delivered\n", encoding="utf-8")
    body = (ws / "artifact.py").read_bytes()
    good = hashlib.sha256(body).hexdigest()
    journal = [
        {"type": "project.plan.recorded", "run": "run-1",
         "tasks": [{"id": "original"}]},
        {"type": "project.acceptance.recorded", "run": "run-1",
         "revision": 1, "status": "accepted",
         "files": {"artifact.py": good}}]

    def plan(files, source_run="run-1"):
        return {"mode": "incremental", "base_revision": 1,
                "reused_tasks": [{"task_id": "original",
                                  "source_run": source_run,
                                  "files": files, "reason": "r"}],
                "tasks": []}

    verified, err = project_planning.verify_reuse(
        plan({"artifact.py": good}), journal, str(ws))
    assert err is None and verified[0]["task_id"] == "original"
    _, err = project_planning.verify_reuse(plan({"../escape": good}),
                                           journal, str(ws))
    assert err and "escape" in err, "traversal must stop before worker writes"
    _, err = project_planning.verify_reuse(plan({"artifact.py": "0" * 64}),
                                            journal, str(ws))
    assert err and ("stale" in err or "accepted delivery" in err)
    _, err = project_planning.verify_reuse(
        plan({"artifact.py": good}, source_run="ghost-run"), journal, str(ws))
    assert err and "no recorded plan" in err
    _, err = project_planning.verify_reuse(
        plan({"artifact.py": good}),
        [e for e in journal if e["type"] != "project.acceptance.recorded"],
        str(ws))
    assert err and ("no accepted delivery" in err
                    or "no accepted baseline" in err)


def test_reuse_requires_delivery_backed_evidence_and_base_revision(tmp_path):
    # 审计回归: 空文件表/新哈希冒充/未交付路径/基线错位 都不是可验证复用证据
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "artifact.py").write_bytes(b"accepted")
    good = hashlib.sha256(b"accepted").hexdigest()
    journal = [
        {"type": "project.plan.recorded", "run": "source",
         "tasks": [{"id": "original"}]},
        {"type": "project.acceptance.recorded", "run": "source",
         "revision": 1, "status": "accepted",
         "files": {"artifact.py": good}}]

    def plan(files, base_revision=1):
        return {"mode": "no_change", "base_revision": base_revision,
                "reused_tasks": [{"task_id": "original", "source_run": "source",
                                  "files": files, "reason": "r"}],
                "tasks": []}

    _, err = project_planning.verify_reuse(plan({}), journal, str(ws))
    assert err and "empty" in err
    _, err = project_planning.verify_reuse(
        plan({"artifact.py": hashlib.sha256(b"changed").hexdigest()}),
        journal, str(ws))
    assert err and "accepted delivery" in err
    (ws / "other.py").write_bytes(b"new")
    _, err = project_planning.verify_reuse(
        plan({"other.py": hashlib.sha256(b"new").hexdigest()}),
        journal, str(ws))
    assert err and "accepted delivery" in err
    _, err = project_planning.verify_reuse(plan({"artifact.py": good},
                                                base_revision=999),
                                           journal, str(ws))
    assert err and "base_revision" in err
    verified, err = project_planning.verify_reuse(plan({"artifact.py": good}),
                                                  journal, str(ws))
    assert err is None and verified[0]["task_id"] == "original"


def test_stale_reuse_not_saved_by_later_worker_write(env, monkeypatch):
    # 哈希过期后, 即使新 worker 稍后会改同一路径, 复用也必须在写盘前被拒
    state = {}

    def responder(system, user):
        if "项目增量规划" not in system:
            return INITIAL_PLAN
        return _incremental_plan(state["old"])

    _install(monkeypatch, responder)
    svc = _mk_service(env)
    old = _initial(svc)
    state["old"] = old
    artifact = Path(old["workspace"]) / "artifact.py"
    artifact.write_text("# changed externally\n", encoding="utf-8")
    reply = svc.submit(old["id"], "Add CSV export")
    current = _wait_terminal(svc, old["id"])
    assert current["status"] in ("failed", "needs_acceptance"), current
    assert artifact.read_text(encoding="utf-8") == "# changed externally\n"
    run_events = events.replay(env["base"], reply["run_id"])
    assert not any(e["type"] == "step.started" and e.get("step") == "t-csv_export"
                   for e in run_events)
    journal = events.replay(env["base"], "project-" + old["id"])
    rejected = [e for e in journal if e["type"] == "project.plan.rejected"
                and e.get("run") == reply["run_id"]]
    assert rejected and rejected[-1]["reason"], "durable failure reason required"


def test_incremental_planner_context_supplies_real_reuse_facts(env, monkeypatch):
    # JSON prompt 要求模型给出真实 previous task_id/source_run/沿用路径,
    # 上下文必须供给这些事实; 摘要由后端解析, 上下文不再携带 sha256
    # (诱导转写是先导实验 65 位错摘要的根因); 且增量轮不回放全量历史需求。
    state = {}
    prompts = {}

    def responder(system, user):
        if "项目增量规划" not in system:
            prompts.setdefault("first", user)
            return INITIAL_PLAN
        prompts.setdefault("incr", user)
        return _incremental_plan(state["old"])

    _install(monkeypatch, responder)
    svc = _mk_service(env)
    old = _initial(svc)
    state["old"] = old
    svc.submit(old["id"], "Add CSV export")
    current = _wait_terminal(svc, old["id"])
    assert current["status"] == "accepted", current
    assert "Build original CRUD and JSON export" in prompts["first"], \
        "初始提示保持兼容(首轮仍给全部需求)"
    incr = prompts["incr"]
    assert "Add CSV export" in incr
    assert "Build original CRUD and JSON export" not in incr, \
        "增量上下文不许回放全量历史需求"
    assert old["runs"][-1]["run_id"] in incr, "缺少 source_run 事实"
    assert "original" in incr, "缺少台账里的已有 task_id"
    assert "artifact.py" in incr and "revision=1" in incr
    for rel, digest in (old["acceptance"]["files"] or {}).items():
        assert digest not in incr, \
            f"上下文不得携带 {rel} 的 sha256(摘要由后端解析, 不给模型转写)"


def test_incremental_context_lines_are_bounded():
    # 纯函数语义: 基线/台账/失败各有界, 不随历史无限膨胀
    files = {f"f{i:03}.py": "a" * 60 + str(i).zfill(4) for i in range(100)}
    journal = [{"type": "project.plan.recorded", "run": f"run-{i}",
                "tasks": [{"id": f"t{i}"}]} for i in range(20)]
    journal += [
        {"type": "project.acceptance.recorded", "run": "run-19",
         "revision": 19, "status": "accepted", "files": files},
        {"type": "project.plan.rejected", "run": "run-x",
         "reason": "stale hash " + "r" * 400}]
    journal += [{"type": "project.plan.rejected", "run": f"run-f{i}",
                 "reason": f"why{i}"} for i in range(8)]
    lines = project_planning.incremental_context_lines(
        [f"需求{i}" for i in range(50)], journal)
    text = "\n".join(lines)
    assert "需求49" in text and "需求48" not in text and "需求0" not in text
    assert "revision=19" in text and "run-19" in text
    assert "t12" in text and "t11" not in text  # 台账只留最近若干 run
    assert "f000.py" in text and "f063.py" in text and "f064.py" not in text
    assert "why7" in text and "why0" not in text  # 失败只留最近几条
    assert len([l for l in lines if l.startswith("- run=")]) <= 8


def test_incremental_context_reports_baseline_ledger_and_failures():
    # 上下文内容语义: 基线(含 no_change 终局)/台账(含复用记录)/失败(计划被拒
    # + 验收失败)逐类渲染; 无基线时明示而非编造。
    journal = [
        {"type": "project.plan.recorded", "run": "run-a",
         "tasks": [{"id": "alpha"}, {"id": "beta"}]},
        {"type": "project.acceptance.recorded", "run": "run-a",
         "revision": 1, "status": "accepted",
         "files": {"alpha.py": "f" * 64}},
        {"type": "project.plan.rejected", "run": "run-b",
         "reason": "bad plan shape"},
        {"type": "project.acceptance.recorded", "run": "run-b",
         "revision": 2, "status": "failed", "reason": "checks failed"},
        {"type": "project.task.reused", "run": "run-c",
         "task_id": "alpha", "source_run": "run-a"},
        {"type": "project.acceptance.recorded", "run": "run-c",
         "revision": 2, "status": "no_change"},
    ]
    lines = project_planning.incremental_context_lines(["需求一", "需求二"],
                                                       journal)
    text = "\n".join(lines)
    # 当前请求: 只给最新一条, 并声明历史已并入基线
    assert "需求二" in text and "需求一" not in text
    assert "已并入" in text
    # 基线: no_change 终局也构成基线; 文件快照取自最近 accepted 交付
    # (只给路径不给摘要 — 引用式复用, 摘要由后端从证据解析)
    assert "revision=2" in text and "run-c" in text
    assert "alpha.py" in text and "f" * 64 not in text
    # 台账: 记录的计划任务 + 复用关系都要可引用
    assert "run-a" in text and "alpha" in text and "beta" in text
    assert "复用自run-a" in text
    # 失败: 计划被拒与验收失败都出现, 且标注来源 run
    assert "计划被拒" in text and "run-b" in text
    assert "验收失败" in text and "checks failed" in text
    # 无基线: 明示没有, 不虚构事实
    empty = project_planning.incremental_context_lines(
        ["唯一需求"], [{"type": "project.plan.recorded", "run": "r",
                       "tasks": []}])
    assert any("无" in l for l in empty if l.startswith("[已接受基线]"))


def test_verify_reuse_legal_and_illegal_evidence_paths(tmp_path):
    # 合法路径: 多文件证据全部对上来源 run 交付且与当前字节一致 → 通过;
    # 非法路径: 磁盘漂移/文件缺失/来源 run 只有失败终局 → 硬停。
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "alpha.py").write_bytes(b"alpha")
    (ws / "beta.py").write_bytes(b"beta")
    h_alpha = hashlib.sha256(b"alpha").hexdigest()
    h_beta = hashlib.sha256(b"beta").hexdigest()
    journal = [
        {"type": "project.plan.recorded", "run": "src-ok",
         "tasks": [{"id": "alpha"}, {"id": "beta"}]},
        {"type": "project.acceptance.recorded", "run": "src-ok",
         "revision": 1, "status": "accepted",
         "files": {"alpha.py": h_alpha, "beta.py": h_beta}},
        {"type": "project.plan.recorded", "run": "src-fail",
         "tasks": [{"id": "gamma"}]},
        {"type": "project.acceptance.recorded", "run": "src-fail",
         "revision": 2, "status": "failed", "reason": "checks failed"}]

    def plan(reused, base_revision=2):
        return {"mode": "incremental", "base_revision": base_revision,
                "reused_tasks": reused, "tasks": []}

    # 注意: baseline 取成功终局最大 revision; src-fail 是 failed, 不构成基线,
    # 但其 revision=2 会作为最新修订号存在吗? — 只统计 accepted/no_change,
    # 故基线仍是 1。
    ok, err = project_planning.verify_reuse(
        plan([{"task_id": "alpha", "source_run": "src-ok",
               "files": {"alpha.py": h_alpha}, "reason": "kept"},
              {"task_id": "beta", "source_run": "src-ok",
               "files": {"beta.py": h_beta}, "reason": "kept"}],
             base_revision=1),
        journal, str(ws))
    assert err is None and {r["task_id"] for r in ok} == {"alpha", "beta"}
    # 磁盘漂移: 证据与交付快照一致, 但当前字节已变
    (ws / "beta.py").write_bytes(b"drifted")
    _, err = project_planning.verify_reuse(
        plan([{"task_id": "beta", "source_run": "src-ok",
               "files": {"beta.py": h_beta}, "reason": "kept"}],
             base_revision=1),
        journal, str(ws))
    assert err and "stale file hash" in err
    # 文件缺失: 路径在交付内但工作区已无此文件
    (ws / "beta.py").unlink()
    _, err = project_planning.verify_reuse(
        plan([{"task_id": "beta", "source_run": "src-ok",
               "files": {"beta.py": h_beta}, "reason": "kept"}],
             base_revision=1),
        journal, str(ws))
    assert err and "missing" in err
    # 来源 run 只有失败终局: 无已接受交付, 不得复用
    (ws / "gamma.py").write_bytes(b"gamma")
    _, err = project_planning.verify_reuse(
        plan([{"task_id": "gamma", "source_run": "src-fail",
               "files": {"gamma.py": hashlib.sha256(b"gamma").hexdigest()},
               "reason": "kept"}], base_revision=1),
        journal, str(ws))
    assert err and "no accepted delivery" in err


def test_no_change_round_records_distinct_terminal_success(env, monkeypatch):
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
                              "files": old["acceptance"]["files"],
                              "reason": "unchanged validated original feature"}],
            "tasks": [], "acceptance_targets": ["Existing configured checks"]})

    _install(monkeypatch, responder)
    svc = _mk_service(env)
    old = _initial(svc)
    state["old"] = old
    before = (Path(old["workspace"]) / "artifact.py").read_bytes()
    reply = svc.submit(old["id"], "Verify the existing JSON export; nothing new")
    current = _wait_terminal(svc, old["id"])
    assert (Path(old["workspace"]) / "artifact.py").read_bytes() == before
    assert current["acceptance"]["status"] == "no_change", current
    assert current["acceptance"]["checks"] and all(c["ok"] for c in current["acceptance"]["checks"])
    run_events = events.replay(env["base"], reply["run_id"])
    assert not any(e["type"] == "step.started" and str(e.get("step", "")).startswith("t-")
                   for e in run_events)
    journal = events.replay(env["base"], "project-" + old["id"])
    assert [e for e in journal if e["type"] == "project.task.reused"
            and e.get("run") == reply["run_id"]]
