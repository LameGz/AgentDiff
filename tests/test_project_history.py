"""Package B offline tests: turn/history projections restored from the event
journal (no process caches). Zero network.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import run_control

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_projects import _mk_service, env  # noqa: F401,E402


def _seed_two_revisions(env):
    svc = _mk_service(env)
    p = svc.create("Initial requirement")
    pid = p["id"]
    svc.store.record(pid, "project.run.associated", run_id="first-run", revision=1)
    run_control.write_state(env["base"], "first-run",
                            {"status": "completed", "steps": []})
    svc.store.record(pid, "project.acceptance.recorded", run_id="first-run",
                     revision=1, status="accepted", files={"a.py": "a" * 64},
                     changed=["a.py"], checks=[{"ok": True}])
    svc.store.append_message(pid, "Additional requirement")
    svc.store.record(pid, "project.run.associated", run_id="second-run", revision=2)
    run_control.write_state(env["base"], "second-run", {"status": "failed"})
    svc.store.record(pid, "project.acceptance.recorded", run_id="second-run",
                     revision=2, status="failed", reason="test failed")
    return svc.get(pid)


def test_history_keeps_each_attempts_own_acceptance(env):
    project = _seed_two_revisions(env)
    history = project["history"]
    first = next(h for h in history if h["revision"] == 1)
    second = next(h for h in history if h["revision"] == 2)
    assert first["attempts"][0]["run_id"] == "first-run"
    assert first["attempts"][0]["acceptance"]["status"] == "accepted"
    assert second["attempts"][0]["run_id"] == "second-run"
    assert second["attempts"][0]["acceptance"]["status"] == "failed"
    # top-level current acceptance semantics unchanged
    assert project["acceptance"]["status"] == "failed"


def test_history_survives_service_recreation_from_journal(env):
    _seed_two_revisions(env)
    # brand-new service instance: projections rebuilt from events only
    svc2 = _mk_service(env)
    journal_project = svc2.list()[0]
    first = next(h for h in journal_project["history"] if h["revision"] == 1)
    assert first["attempts"][0]["acceptance"]["status"] == "accepted"
    second = next(h for h in journal_project["history"] if h["revision"] == 2)
    assert second["attempts"][0]["acceptance"]["status"] == "failed"


def test_initial_requirement_is_synthetic_first_change_turn(env):
    project = _seed_two_revisions(env)
    turns = project["turns"]
    head = turns[0]
    assert head["kind"] == "change"
    assert head["text"] == "Initial requirement"
    assert head["revision"] == 1
    assert head["id"] and head["ts"]
    assert len([t for t in turns if t["kind"] == "change"]) == 1


def test_turn_projection_has_full_contract_fields(env):
    project = _seed_two_revisions(env)
    turn = project["turns"][0]
    for field in ("id", "request_id", "kind", "text", "revision", "run_id",
                  "status", "answer", "evidence_refs", "ts"):
        assert field in turn, field
    assert turn["run_id"] == "first-run"  # synthetic turn links its own run


def test_delivery_history_keeps_revision_bound_run_after_v2_failure(env):
    project = _seed_two_revisions(env)
    first = next(h for h in project["history"] if h["revision"] == 1)
    delivery = first["delivery"]
    assert delivery is not None
    assert delivery["run_id"] == "first-run"
    assert delivery["revision"] == 1
    assert delivery["files"] == {"a.py": "a" * 64}
    assert delivery["checks"] == [{"ok": True}]
    # V1 delivery stays visible even though V2 failed
    assert project["acceptance"]["status"] == "failed"
