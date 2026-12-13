"""ProjectService/offline tests for app/projects.py: zero network.

Real Runner machinery + real Router; API calls replaced with local fakes (offline),
CLI worker is a local python script that actually writes files in the workspace.
"""
from __future__ import annotations

import json
import os
import sys
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import events, run_control
from app.projects import ProjectService, make_router
from app.project_store import ProjectStore
from app.router import Provider, Router
from fastapi import FastAPI
from fastapi.testclient import TestClient

TERMINAL = ("accepted", "failed", "needs_acceptance", "interrupted", "cancelled")

CLI_HELPER = """
import os, sys
sys.stdin.read()
with open(os.path.join(os.getcwd(), "artifact.py"), "a", encoding="utf-8") as fh:
    fh.write("# delivered\\n")
print("done")
"""

PLAN_TASKS = [
    {"id": "a", "title": "Part A", "task": "implement part a", "needs": []},
    {"id": "b", "title": "Part B", "task": "implement part b", "needs": ["a"]},
]


def _fake_api(self, provider, system, user, on_event=None):
    if "项目任务拆解" in system:
        return json.dumps(PLAN_TASKS, ensure_ascii=False)
    return "审查通过, 无需返工。"


@pytest.fixture()
def env(tmp_path, monkeypatch):
    """Offline environment: base dir, real Router, faked API backend."""
    from app import router as router_mod

    base = str(tmp_path / "base")
    os.makedirs(base, exist_ok=True)
    helper = tmp_path / "cli_helper.py"
    helper.write_text(CLI_HELPER, encoding="utf-8")
    py = sys.executable.replace("\\", "/")

    def factory():
        from app.orchestrator import Runner

        providers = {
            "plan-api": Provider(name="plan-api", base_url="http://x", api_key="k",
                                 model="fake-planner", tier="mid", kind="api"),
            "review-api": Provider(name="review-api", base_url="http://x", api_key="k",
                                   model="fake-reviewer", tier="mid", kind="api"),
            "cliwork": Provider(name="cliwork", base_url="", api_key="", model="",
                                kind="cli", cmd=f"{py} {helper.as_posix()}", timeout=60),
        }
        router = Router(providers)
        return Runner(base, router)

    monkeypatch.setattr(router_mod.Router, "_call_api", _fake_api)
    return {"base": base, "factory": factory, "tmp": str(tmp_path)}


def _wait_terminal(service, pid, timeout=30.0):
    """等到验收结算落地(acceptance 出现)或明确终局, 避免监督线程结算前的瞬态。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        project = service.get(pid)
        acc, runs = project["acceptance"], project["runs"]
        if (project["status"] in ("interrupted", "cancelled")
                or (acc is not None and runs and acc.get("run_id") == runs[-1]["run_id"])):
            return project
        time.sleep(0.1)
    return service.get(pid)


def _mk_service(env):
    return ProjectService(env["base"], env["factory"])


# ── full lifecycle ────────────────────────────────────
def test_initial_run_accepted(env):
    svc = _mk_service(env)
    ok_cmd = [sys.executable, "-c", "print('ok')"]
    p = svc.create("Build a tool", test_commands=[ok_cmd])
    res = svc.submit(p["id"])
    assert res["run_id"]
    project = _wait_terminal(svc, p["id"])
    assert project["status"] == "accepted", project
    acc = project["acceptance"]
    assert acc["status"] == "accepted"
    assert acc["checks"] and acc["checks"][0]["ok"] is True
    assert acc["files"], "artifact hash snapshot required for acceptance"
    # baseline fingerprint captured at association + changed-path evidence
    journal = events.replay(env["base"], "project-" + p["id"])
    baseline = [e for e in journal if e["type"] == "project.baseline.recorded"]
    assert baseline and baseline[-1]["run"] == res["run_id"]
    assert "artifact.py" in (acc.get("changed") or []), \
        "a no-op worker must not be accepted; changed paths are delivery evidence"
    assert len(acc["files"]["artifact.py"]) == 64, "full hashes required"
    assert os.path.isfile(os.path.join(project["workspace"], "artifact.py"))
    # association persisted before launch, revision retained
    assert project["runs"][-1]["run_id"] == res["run_id"]
    assert project["runs"][-1]["revision"] == 1
    # plan durably recorded in project journal, review step ran via API
    journal = events.replay(env["base"], "project-" + p["id"])
    plan_ev = [e for e in journal if e["type"] == "project.plan.recorded"]
    assert plan_ev and [t["id"] for t in plan_ev[-1]["tasks"]] == ["a", "b"]
    brain = [e for e in journal if e["type"] == "project.brain.selected"]
    assert brain and brain[-1]["by"] in ("default", "jev")
    # run.started records workspace
    run_events = events.replay(env["base"], res["run_id"])
    started = [e for e in run_events if e["type"] == "run.started"]
    assert started and started[0]["workspace"] == project["workspace"]


def test_append_change_runs_new_revision(env):
    svc = _mk_service(env)
    p = svc.create("R0", test_commands=[[sys.executable, "-c", "print('ok')"]])
    svc.submit(p["id"])
    first = _wait_terminal(svc, p["id"])
    assert first["status"] == "accepted"
    res = svc.submit(p["id"], text="add CSV export")
    project = _wait_terminal(svc, p["id"])
    assert project["revision"] == 2
    assert project["requirements"] == ["R0", "add CSV export"]
    assert len(project["runs"]) == 2
    assert project["status"] == "accepted"
    assert project["acceptance"]["revision"] == 2
    # history preserved
    assert first["requirements"] == ["R0"]


def test_acceptance_invalidated_by_append_without_run(env):
    svc = _mk_service(env)
    p = svc.create("R0", test_commands=[[sys.executable, "-c", "print('ok')"]])
    svc.submit(p["id"])
    accepted = _wait_terminal(svc, p["id"])
    assert accepted["status"] == "accepted"
    svc.store.append_message(p["id"], "R1 delta")
    got = svc.get(p["id"])
    assert got["acceptance"]["status"] == "invalidated"
    assert got["status"] != "accepted"


# ── failure paths ─────────────────────────────────────
def test_failing_checks_mark_project_failed(env):
    svc = _mk_service(env)
    bad = [sys.executable, "-c", "import sys; sys.exit(3)"]
    p = svc.create("must fail", test_commands=[bad])
    svc.submit(p["id"])
    project = _wait_terminal(svc, p["id"])
    assert project["status"] == "failed"
    assert project["acceptance"]["status"] == "failed"
    assert project["acceptance"]["checks"][0]["ok"] is False
    assert project["acceptance"]["checks"][0]["returncode"] == 3


def test_missing_checks_means_needs_acceptance(env):
    svc = _mk_service(env)
    p = svc.create("no checks")
    svc.submit(p["id"])
    project = _wait_terminal(svc, p["id"])
    assert project["status"] == "needs_acceptance"


def test_missing_config_fails_synchronously(env):
    from app.orchestrator import Runner

    svc = _mk_service(env)
    p = svc.create("R0")

    def no_api_factory():
        py = sys.executable.replace("\\", "/")
        helper = env["tmp"] + "/cli_helper.py"
        return Runner(env["base"], Router({"cliwork": Provider(
            name="cliwork", base_url="", api_key="", model="",
            kind="cli", cmd=f"{py} {helper}", timeout=60)}))

    svc2 = ProjectService(env["base"], no_api_factory)
    with pytest.raises(RuntimeError):
        svc2.submit(p["id"])
    assert svc2.get(p["id"])["runs"] == []  # nothing launched

    def no_cli_factory():
        return Runner(env["base"], Router({"plan-api": Provider(
            name="plan-api", base_url="http://x", api_key="k", model="m",
            kind="api")}))

    svc3 = ProjectService(env["base"], no_cli_factory)
    with pytest.raises(RuntimeError):
        svc3.submit(p["id"])


# ── concurrency ───────────────────────────────────────
def test_concurrent_launch_blocked_by_lease(env):
    svc = _mk_service(env)
    p = svc.create("R0")
    lease = svc.store.acquire_lease(p["id"])
    try:
        with pytest.raises(run_control.RunBusy):
            svc.submit(p["id"])
    finally:
        lease.close()
    res = svc.submit(p["id"])  # released → allowed
    assert res["run_id"]


def test_second_submit_while_running_is_rejected(env):
    svc = _mk_service(env)
    p = svc.create("R0", test_commands=[[sys.executable, "-c", "print('ok')"]])
    res = svc.submit(p["id"])
    assert res["run_id"]
    with pytest.raises(run_control.RunBusy):
        svc.submit(p["id"], text="too fast")
    _wait_terminal(svc, p["id"])


# ── planner DAG validation ────────────────────────────
def test_invalid_plans_are_rejected_before_cli(env, monkeypatch):
    cyclic = [
        {"id": "a", "title": "A", "task": "x", "needs": ["b"]},
        {"id": "b", "title": "B", "task": "y", "needs": ["a"]},
    ]
    invalid_plans = [
        cyclic,
        [cyclic[0] | {"needs": ["a"]}],            # self-dangling
        [{"id": "a", "title": "A", "task": "x", "needs": ["ghost"]}],  # dangling
        [{"id": "a", "title": "A", "task": "x", "needs": []},
         {"id": "a", "title": "dup", "task": "y", "needs": []}],    # duplicate
    ]

    def fake_api(self, provider, system, user, on_event=None):
        if "项目任务拆解" in system:
            return json.dumps(invalid_plans[cases[0]])
        return "ok"

    cases = [0]
    from app import router as router_mod
    for i, _plan in enumerate(invalid_plans):
        cases[0] = i
        monkeypatch.setattr(router_mod.Router, "_call_api", fake_api)
        svc = _mk_service(env)
        p = svc.create("R0", test_commands=[[sys.executable, "-c", "print('ok')"]])
        res = svc.submit(p["id"])  # 提交先返回预留 run id, 规划在监督 worker 内
        assert res["run_id"]
        project = _wait_terminal(svc, p["id"])
        assert project["status"] == "failed"
        journal = events.replay(env["base"], "project-" + p["id"])
        plan_ev = [e for e in journal if e["type"] == "project.plan.rejected"]
        assert plan_ev and plan_ev[-1]["reason"], "durable failure evidence required"
        run_events = events.replay(env["base"], res["run_id"])
        assert not any(e["type"] == "step.started" and str(e.get("step", "")).startswith("t-")
                       for e in run_events), "must stop before CLI, no worker launch"
        assert not any(e["type"] == "model.call" and e.get("provider") == "cliwork"
                       for e in run_events), "CLI worker must never be called"
        assert not os.path.exists(
            os.path.join(svc.get(p["id"])["workspace"], "artifact.py"))


# ── PR#5 审查回归(2026-10-20): 非数组 tasks 不许让拒因/证据失踪 ────

@pytest.mark.parametrize("tasks", [42, True, "do things", {"id": "a"}])
def test_rejection_diagnostic_handles_non_array_tasks(tasks):
    """tasks=42/true/字符串/对象: parse_plan 拒绝且 explain_rejection 给出
    含 'tasks' 的具体拒因 — 拒因生成器对任意非法输出必须是全函数。"""
    from app import project_planning
    from app.projects import _validate_task_list
    raw = json.dumps({"mode": "incremental", "base_revision": 1,
                      "affected_paths": [], "reused_tasks": [], "tasks": tasks})
    assert project_planning.parse_plan(raw, True, _validate_task_list) is None
    reason = project_planning.explain_rejection(raw, _validate_task_list)
    assert "tasks" in reason, reason


def test_non_array_tasks_rejection_still_persists_evidence(env, monkeypatch):
    """端到端: 增量规划回 tasks=42 时, plan.rejected.txt 原文与
    project.plan.rejected 事件必须照常落盘 — 诊断与证据保存解耦。"""
    from pathlib import Path
    state = {}

    def call(self, provider, system, user, on_event=None):
        if "项目增量规划" in system:
            return json.dumps({"mode": "incremental",
                               "base_revision": state["revision"],
                               "affected_paths": [], "reused_tasks": [],
                               "tasks": 42})
        if "项目任务拆解" in system:
            return json.dumps([{"id": "original", "task": "Build original feature",
                                "needs": []}])
        return "PASS"

    monkeypatch.setattr(Router, "_call_api", call)
    svc = _mk_service(env)
    p = svc.create("Build original feature",
                   test_commands=[[sys.executable, "-c", "print('ok')"]])
    svc.submit(p["id"])
    baseline = _wait_terminal(svc, p["id"])
    assert baseline["status"] == "accepted"
    state["revision"] = baseline["revision"]
    reply = svc.submit(p["id"], "Add export")
    settled = _wait_terminal(svc, p["id"])
    assert settled["status"] == "failed", settled
    journal = events.replay(env["base"], "project-" + p["id"])
    rejected = [e for e in journal if e["type"] == "project.plan.rejected"
                and e.get("run") == reply["run_id"]]
    raw_path = (Path(env["base"]) / "runs" / reply["run_id"]
                / "plan.rejected.txt")
    assert raw_path.exists() and rejected, \
        "拒因诊断异常也不许丢原文与拒绝事件"
    assert "tasks" in rejected[-1]["reason"], rejected[-1]["reason"]


# ── restart recovery ──────────────────────────────────
def test_get_marks_orphaned_running_run_interrupted(env):
    svc = _mk_service(env)
    p = svc.create("R0")
    store = ProjectStore(env["base"])
    store.record(p["id"], "project.run.associated", run_id="ghost-run", revision=1)
    run_control.write_state(env["base"], "ghost-run", {"status": "running"})
    got = svc.get(p["id"])
    assert got["runs"][-1]["status"] == "interrupted"


def test_get_settles_completed_run_without_acceptance(env):
    svc = _mk_service(env)
    p = svc.create("R0", test_commands=[[sys.executable, "-c", "print('ok')"]])
    store = ProjectStore(env["base"])
    store.record(p["id"], "project.run.associated", run_id="done-run", revision=1)
    run_control.write_state(env["base"], "done-run", {"status": "completed",
                                                      "steps": [], "outputs": {}})
    # strict contract: a historical run may only settle on real delivery evidence
    baseline_dir = run_control.run_path(env["base"], "done-run")
    baseline_dir.mkdir(parents=True, exist_ok=True)
    (baseline_dir / "baseline.json").write_text(
        json.dumps({"files": {}}), encoding="utf-8")  # workspace was empty before run
    run_control.write_state(env["base"], "done-run", {
        "status": "completed",
        "steps": [{"id": "review", "kind": "review"}],
        "outputs": {"review": "审查通过, 无需返工。"}})
    # workspace has an artifact from a "previous process"
    with open(os.path.join(p["workspace"], "artifact.py"), "w", encoding="utf-8") as fh:
        fh.write("# x\n")
    got = svc.get(p["id"])
    assert got["status"] == "accepted"
    assert got["acceptance"]["run_id"] == "done-run"
    assert "artifact.py" in (got["acceptance"].get("changed") or [])


def test_restart_settle_needs_acceptance_without_baseline(env):
    svc = _mk_service(env)
    p = svc.create("R0", test_commands=[[sys.executable, "-c", "print('ok')"]])
    store = ProjectStore(env["base"])
    store.record(p["id"], "project.run.associated", run_id="done-run", revision=1)
    run_control.write_state(env["base"], "done-run", {
        "status": "completed",
        "steps": [{"id": "review", "kind": "review"}],
        "outputs": {"review": "PASS"}})
    with open(os.path.join(p["workspace"], "artifact.py"), "w", encoding="utf-8") as fh:
        fh.write("# x\n")
    got = svc.get(p["id"])
    assert got["status"] == "needs_acceptance", (
        "unknown historical baseline must not invent delivery evidence")


def test_live_running_run_not_marked_interrupted(env):
    svc = _mk_service(env)
    p = svc.create("R0")
    store = ProjectStore(env["base"])
    store.record(p["id"], "project.run.associated", run_id="live-run", revision=1)
    run_control.write_state(env["base"], "live-run", {"status": "running"})
    lease = run_control.acquire_execution(env["base"], "live-run")  # live worker
    try:
        got = svc.get(p["id"])
        assert got["runs"][-1]["status"] == "running"
    finally:
        lease.close()


# ── HTTP router ───────────────────────────────────────
def _wait_settled(client, pid, timeout=30.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        got = client.get(f"/api/projects/{pid}").json()
        acc, runs = got["acceptance"], got["runs"]
        if (got["status"] in ("interrupted", "cancelled")
                or (acc is not None and runs and acc.get("run_id") == runs[-1]["run_id"])):
            return got
        time.sleep(0.1)
    return client.get(f"/api/projects/{pid}").json()


def test_api_endpoints(env):
    app = FastAPI()
    app.include_router(make_router(env["base"], env["factory"]))
    client = TestClient(app)
    r = client.post("/api/projects", json={
        "requirement": "Build it", "test_commands": [[sys.executable, "-c", "print(1)"]]})
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    assert client.get("/api/projects").json()["projects"]
    r = client.post(f"/api/projects/{pid}/run")
    assert r.status_code == 200 and r.json()["run_id"]
    _wait_settled(client, pid)  # 上一个 run 结算释放租约后才能追加
    r = client.post(f"/api/projects/{pid}/messages", json={"text": "add more"})
    assert r.status_code == 200 and r.json()["run_id"]
    assert client.get(f"/api/projects/{pid}").json()["revision"] == 2
    assert client.get("/api/projects/nope-xyz").status_code == 404
    assert client.post(f"/api/projects/{pid}/messages", json={"text": ""}).status_code == 400
