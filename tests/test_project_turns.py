"""Package A offline tests: durable idempotent project turns (change/question),
idempotent creation, cross-project workspace writer protection. Zero network.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import run_control
from app.projects import ProjectService, make_router

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_projects import _mk_service, _wait_terminal, env  # noqa: F401,E402


def client_for(env):
    app = FastAPI()
    app.include_router(make_router(env["base"], env["factory"]))
    return TestClient(app)


def create(client, **extra):
    r = client.post("/api/projects", json={
        "requirement": "Build a local task manager",
        "test_commands": [[sys.executable, "-c", "print('caller checks')"]],
        **extra})
    assert r.status_code == 200, r.text
    return r.json()


def test_change_turn_is_durable_idempotent(env):
    c = client_for(env)
    p = create(c)
    body = {"request_id": "chg-01", "kind": "change",
            "expected_revision": 1, "text": "Add CSV export"}
    a = c.post(f"/api/projects/{p['id']}/turns", json=body)
    assert a.status_code == 200, a.text
    b = c.post(f"/api/projects/{p['id']}/turns", json=body)
    assert b.status_code == 200, b.text
    assert a.json()["run_id"] == b.json()["run_id"]
    assert a.json()["revision"] == 2
    assert a.json()["kind"] == "change"
    project = _wait_terminal(_mk_service(env), p["id"])
    assert project["revision"] == 2
    assert len(project["runs"]) == 1
    # new service instance (process recreation) replays the same reply
    again = client_for(env).post(f"/api/projects/{p['id']}/turns", json=body)
    assert again.status_code == 200
    assert again.json()["run_id"] == a.json()["run_id"]


def test_conflicting_payload_same_request_id_is_409(env):
    c = client_for(env)
    p = create(c)
    first = c.post(f"/api/projects/{p['id']}/turns", json={
        "request_id": "chg-02", "kind": "change",
        "expected_revision": 1, "text": "Add CSV export"})
    assert first.status_code == 200, first.text
    _wait_terminal(_mk_service(env), p["id"])
    r = c.post(f"/api/projects/{p['id']}/turns", json={
        "request_id": "chg-02", "kind": "change",
        "expected_revision": 2, "text": "Different payload"})
    assert r.status_code == 409, r.text


def test_duplicate_checked_before_expected_revision(env):
    c = client_for(env)
    p = create(c)
    body = {"request_id": "chg-03", "kind": "change",
            "expected_revision": 1, "text": "Retry me"}
    first = c.post(f"/api/projects/{p['id']}/turns", json=body)
    assert first.status_code == 200, first.text
    _wait_terminal(_mk_service(env), p["id"])
    # expected_revision=1 is now stale, but exact duplicate must win first
    replay = c.post(f"/api/projects/{p['id']}/turns", json=body)
    assert replay.status_code == 200, replay.text
    assert replay.json()["run_id"] == first.json()["run_id"]


def test_stale_expected_revision_is_409_without_writes(env):
    c = client_for(env)
    p = create(c)
    r = c.post(f"/api/projects/{p['id']}/turns", json={
        "request_id": "stale-01", "kind": "change",
        "expected_revision": 0, "text": "stale"})
    assert r.status_code == 409, r.text
    project = c.get(f"/api/projects/{p['id']}").json()
    assert project["revision"] == 1
    assert project["runs"] == []


def test_unknown_kind_is_400(env):
    c = client_for(env)
    p = create(c)
    r = c.post(f"/api/projects/{p['id']}/turns", json={
        "request_id": "bad-01", "kind": "explode",
        "expected_revision": 1, "text": "x"})
    assert r.status_code == 400, r.text
    project = c.get(f"/api/projects/{p['id']}").json()
    assert project["revision"] == 1 and project["runs"] == []


def test_question_is_readonly_durable_and_answered(env):
    c = client_for(env)
    p = create(c)
    body = {"request_id": "q-01", "kind": "question",
            "expected_revision": 1, "text": "What is the project status?"}
    r = c.post(f"/api/projects/{p['id']}/turns", json=body)
    assert r.status_code == 200, r.text
    assert r.json().get("run_id") is None
    deadline = time.time() + 15
    turn = None
    while time.time() < deadline:
        project = client_for(env).get(f"/api/projects/{p['id']}").json()
        turn = next((t for t in project.get("turns", [])
                     if t.get("request_id") == "q-01"), None)
        if turn and turn.get("status") in ("answered", "failed"):
            break
        time.sleep(0.05)
    assert project["revision"] == 1
    assert project["runs"] == []
    assert turn is not None and turn["status"] == "answered", turn
    assert turn.get("answer")
    # durable: duplicate after service recreation returns single turn
    again = client_for(env).post(f"/api/projects/{p['id']}/turns", json=body)
    assert again.status_code == 200
    final = client_for(env).get(f"/api/projects/{p['id']}").json()
    assert len([t for t in final["turns"]
                if t.get("request_id") == "q-01"]) == 1


def test_question_works_while_project_running(env):
    svc = _mk_service(env)
    p = svc.create("Initial request")
    lease = svc.store.acquire_lease(p["id"])
    try:
        r = client_for(env).post(f"/api/projects/{p['id']}/turns", json={
            "request_id": "q-busy", "kind": "question",
            "expected_revision": 1, "text": "Show progress"})
        assert r.status_code == 200, r.text
        assert r.json().get("run_id") is None
    finally:
        lease.close()


def test_create_with_request_id_is_durable_idempotent(env):
    c = client_for(env)
    a = create(c, request_id="create-01")
    b = create(client_for(env), request_id="create-01")
    assert a["id"] == b["id"]
    assert len(c.get("/api/projects").json()["projects"]) == 1
    r = c.post("/api/projects", json={
        "request_id": "create-01", "requirement": "A different project"})
    assert r.status_code == 409, r.text


def test_change_configuration_refusal_leaves_no_facts(env, monkeypatch):
    svc = _mk_service(env)
    p = svc.create("initial")

    def unavailable():
        raise ValueError("provider configuration unavailable")

    monkeypatch.setattr(svc, "_require_config", unavailable)
    with pytest.raises(ValueError):
        svc.submit_turn(p["id"], "config-refusal", "change", 1, "next")
    current = svc.store.get(p["id"])
    assert current["requirements"] == ["initial"]
    assert current["revision"] == 1 and current["runs"] == []
    assert not any(t.get("request_id") == "config-refusal"
                   for t in current["turns"])


def test_completed_change_turn_projects_run_terminal_state(env):
    svc = _mk_service(env)
    p = svc.create("initial", test_commands=[[sys.executable, "-c", "print('ok')"]])
    reply = svc.submit_turn(p["id"], "terminal-state", "change", 1, "next")
    current = _wait_terminal(svc, p["id"])
    assert current["status"] == "accepted", current
    turn = next(t for t in current["turns"]
                if t.get("request_id") == "terminal-state")
    assert turn["run_id"] == reply["run_id"]
    assert turn["status"] == "completed"


def test_synchronous_launch_failure_records_terminal_turn_and_replays(env,
                                                                      monkeypatch):
    svc = _mk_service(env)
    p = svc.create("initial")

    def fail(*args, **kwargs):
        raise OSError("simulated launch failure")

    monkeypatch.setattr(svc, "submit", fail)
    with pytest.raises(OSError):
        svc.submit_turn(p["id"], "launch-failure", "change", 1, "next")
    restored = _mk_service(env).get(p["id"])
    turn = next(t for t in restored["turns"]
                if t.get("request_id") == "launch-failure")
    assert turn["status"] in ("failed", "interrupted")
    assert turn["error"] and "launch" in turn["error"]
    replay = _mk_service(env).submit_turn(p["id"], "launch-failure",
                                          "change", 1, "next")
    assert replay["status"] in ("failed", "interrupted")
    after = _mk_service(env).get(p["id"])
    assert after["revision"] == 2  # no duplicate requirement append
    assert len(after["runs"]) == 0  # no phantom pending run


def test_workspace_busy_at_turn_does_not_leak_project_lease(env, monkeypatch):
    svc = _mk_service(env)
    ws = os.path.join(env["tmp"], "busy-turn-ws")
    os.makedirs(ws, exist_ok=True)
    p = svc.create("initial", workspace=ws)
    real_acquire = run_control.acquire_execution

    def busy_ws_only(base, key):
        if key.startswith("ws-"):
            raise run_control.RunBusy(key)
        return real_acquire(base, key)

    monkeypatch.setattr(run_control, "acquire_execution", busy_ws_only)
    with pytest.raises(run_control.RunBusy):
        svc.submit_turn(p["id"], "busy-lease", "change", 1, "next")
    # project lease must have been released: a fresh writer can acquire it
    lease = svc.store.acquire_lease(p["id"])
    lease.close()


def test_synthetic_initial_turn_uses_actual_run_outcome(env):
    svc = _mk_service(env)
    p = svc.create("initial",
                   test_commands=[[sys.executable, "-c", "import sys; sys.exit(1)"]])
    svc.submit(p["id"])
    current = _wait_terminal(svc, p["id"])
    assert current["status"] == "failed", current
    # the synthetic first change turn must reflect the real run outcome,
    # not say completed merely because a run exists
    assert current["turns"][0]["status"] == "failed", current["turns"][0]


def test_rejected_reserved_id_plan_preserves_evidence_and_reason(env, monkeypatch):
    from app.router import Router

    raw = '[{"id":"review","title":"extra review","task":"read only","needs":[]}]'
    monkeypatch.setattr(Router, "_call_api", lambda *args, **kwargs: raw)
    svc = _mk_service(env)
    p = svc.create("build",
                   test_commands=[[sys.executable, "-c", "print('ok')"]])
    reply = svc.submit(p["id"])
    current = _wait_terminal(svc, p["id"])
    assert current["status"] == "failed", current
    assert current["turns"][0]["status"] == "failed", current["turns"][0]
    reason = current["acceptance"]["reason"]
    assert reason and reason != "run failed"
    assert any(w in reason.lower() for w in ("plan", "计划", "reserved", "规划")), reason
    evidence = run_control.run_path(env["base"], reply["run_id"]) / "plan.rejected.txt"
    assert evidence.is_file()
    assert raw in evidence.read_text(encoding="utf-8")


def test_workspace_writer_conflict_refusal_leaves_no_run(env, monkeypatch):
    entered = threading.Event()
    release = threading.Event()
    original = ProjectService._plan_and_launch

    def held(self, *args):
        entered.set()
        release.wait(10)
        return original(self, *args)

    monkeypatch.setattr(ProjectService, "_plan_and_launch", held)
    workspace = os.path.join(env["tmp"], "shared-ws")
    os.makedirs(workspace, exist_ok=True)
    svc = _mk_service(env)
    a = svc.create("First project", workspace=workspace)
    b = svc.create("Second project", workspace=workspace)
    first = svc.submit(a["id"])
    try:
        assert entered.wait(5)
        with pytest.raises(run_control.RunBusy):
            svc.submit(b["id"])
        assert svc.store.get(b["id"])["runs"] == []
        assert svc.store.get(b["id"])["revision"] == 1
    finally:
        release.set()
        _wait_terminal(svc, a["id"])
