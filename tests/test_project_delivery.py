"""Package C offline tests: revision-specific delivery history and honest
snapshot coverage. Zero network.
"""
from __future__ import annotations

import hashlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import run_control
from app.project_delivery import snapshot_report

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_projects import _mk_service, env  # noqa: F401,E402


def _staged(env):
    svc = _mk_service(env)
    p = svc.create("Deliver checked code",
                   test_commands=[[sys.executable, "-c", "print('ok')"]])
    workspace = p["workspace"]
    with open(os.path.join(workspace, "one.py"), "w", encoding="utf-8") as fh:
        fh.write("one=1\n")
    with open(os.path.join(workspace, "two.py"), "w", encoding="utf-8") as fh:
        fh.write("two=2\n")
    svc._capture_baseline(workspace, "run-1")
    svc.store.record(p["id"], "project.run.associated", run_id="run-1", revision=1)
    with open(os.path.join(workspace, "one.py"), "w", encoding="utf-8") as fh:
        fh.write("one=2\n")
    run_control.write_state(env["base"], "run-1", {
        "status": "completed", "steps": [{"id": "review", "kind": "review"}],
        "outputs": {"review": "PASS"}})
    return svc, p, workspace


def test_snapshot_report_marks_oversize_and_truncation_explicitly(env):
    workspace = env["tmp"] + "/ws-snap"
    os.makedirs(workspace, exist_ok=True)
    with open(os.path.join(workspace, "small.txt"), "w", encoding="utf-8") as fh:
        fh.write("hello")
    with open(os.path.join(workspace, "big.bin"), "wb") as fh:
        fh.write(b"x" * 64)
    os.makedirs(os.path.join(workspace, "node_modules"), exist_ok=True)
    with open(os.path.join(workspace, "node_modules", "dep.js"), "w") as fh:
        fh.write("dep")
    report = snapshot_report(workspace, max_files=10, max_bytes=16,
                             skip_dirs={"node_modules"})
    assert report["files"]["small.txt"] == hashlib.sha256(b"hello").hexdigest()
    assert "big.bin" not in report["files"]
    skipped = {s["path"]: s["reason"] for s in report["skipped"]}
    assert skipped.get("big.bin") == "oversize"
    assert "node_modules/dep.js" not in report["files"]
    assert report["complete"] is False
    tight = snapshot_report(workspace, max_files=1, max_bytes=16,
                            skip_dirs={"node_modules"})
    assert tight["truncated"] is True and tight["complete"] is False
    assert tight["scanned"] == 1


def test_snapshot_files_dict_compat(env):
    from app import projects as project_module
    workspace = env["tmp"] + "/ws-compat"
    os.makedirs(workspace, exist_ok=True)
    with open(os.path.join(workspace, "a.py"), "w", encoding="utf-8") as fh:
        fh.write("a=1\n")
    files, complete = project_module._snapshot_files(workspace)
    assert isinstance(files, dict) and complete is True
    with open(os.path.join(workspace, "a.py"), "rb") as fh:
        assert files["a.py"] == hashlib.sha256(fh.read()).hexdigest()


def test_accepted_delivery_is_revision_bound_in_history(env):
    svc, p, workspace = _staged(env)
    svc._settle(p["id"], "run-1", 1, p["test_commands"], workspace)
    project = svc.get(p["id"])
    delivery = project["history"][0]["delivery"]
    assert delivery["run_id"] == "run-1"
    assert delivery["revision"] == 1
    assert delivery["changed"] == ["one.py"]
    assert delivery["removed"] == []
    assert delivery["checks"] and delivery["checks"][0]["ok"] is True
    with open(os.path.join(workspace, "one.py"), "rb") as fh:
        assert delivery["files"]["one.py"] == hashlib.sha256(fh.read()).hexdigest()
    assert project["acceptance"]["status"] == "accepted"


def test_incomplete_snapshot_coverage_flows_through_projection(env, monkeypatch):
    svc, p, workspace = _staged(env)
    from app import projects as project_module
    monkeypatch.setattr(project_module, "_SNAPSHOT_MAX_FILES", 1)
    svc._settle(p["id"], "run-1", 1, p["test_commands"], workspace)
    project = svc.get(p["id"])
    assert project["acceptance"]["coverage"]["complete"] is False
    assert not project["acceptance"].get("removed")
    attempt = project["history"][0]["attempts"][0]
    assert attempt["acceptance"]["coverage"]["complete"] is False
    assert project["status"] == "needs_acceptance"


def test_next_build_outputs_and_tsbuildinfo_are_not_evidence(env):
    from app import projects as project_module
    workspace = env["tmp"] + "/ws-next"
    os.makedirs(workspace, exist_ok=True)
    with open(os.path.join(workspace, "app.py"), "w", encoding="utf-8") as fh:
        fh.write("app=1\n")
    for folder in (".next", "out"):
        os.makedirs(os.path.join(workspace, folder), exist_ok=True)
        with open(os.path.join(workspace, folder, "bundle.js"), "w") as fh:
            fh.write("build output")
    with open(os.path.join(workspace, "tsconfig.tsbuildinfo"), "w") as fh:
        fh.write("incremental cache")
    for kwargs in ({}, {"skip_dirs": project_module._SKIP_DIRS}):
        report = snapshot_report(workspace, max_files=10, max_bytes=1 << 20,
                                 **kwargs)
        assert set(report["files"]) == {"app.py"}, report
        assert report["complete"] is True and report["truncated"] is False


def test_exact_max_files_complete_but_extra_eligible_is_truncated(env):
    workspace = env["tmp"] + "/ws-limit"
    os.makedirs(workspace, exist_ok=True)
    with open(os.path.join(workspace, "one.py"), "w", encoding="utf-8") as fh:
        fh.write("one")
    report = snapshot_report(workspace, max_files=1, max_bytes=1 << 20)
    assert report["complete"] is True and report["truncated"] is False
    assert set(report["files"]) == {"one.py"}
    with open(os.path.join(workspace, "two.py"), "w", encoding="utf-8") as fh:
        fh.write("two")
    report = snapshot_report(workspace, max_files=1, max_bytes=1 << 20)
    assert report["complete"] is False and report["truncated"] is True
    assert set(report["files"]) == {"one.py"}


def test_truncated_snapshot_selection_is_traversal_order_independent(env, monkeypatch):
    """CI 回归(Ubuntu): os.walk 次序由文件系统决定, 截断保留哪些文件必须
    与遍历顺序无关 — 模拟反序遍历, 保留集合仍须一致(排序采证)。"""
    workspace = env["tmp"] + "/ws-order"
    os.makedirs(workspace, exist_ok=True)
    for name in ("a.py", "b.py", "c.py", "d.py", "e.py"):
        with open(os.path.join(workspace, name), "w", encoding="utf-8") as fh:
            fh.write(name)
    normal = snapshot_report(workspace, max_files=3, max_bytes=1 << 20)
    assert set(normal["files"]) == {"a.py", "b.py", "c.py"}

    real_walk = os.walk

    def reversed_walk(top, **kwargs):
        for root, dirs, names in real_walk(top, **kwargs):
            yield root, dirs, list(reversed(names))  # 模拟目录哈希序等乱序

    monkeypatch.setattr(os, "walk", reversed_walk)
    shuffled = snapshot_report(workspace, max_files=3, max_bytes=1 << 20)
    assert set(shuffled["files"]) == {"a.py", "b.py", "c.py"}, \
        "截断选择必须确定: 不得依赖文件系统遍历次序"


def test_delivery_fact_survives_service_recreation(env):
    svc, p, workspace = _staged(env)
    svc._settle(p["id"], "run-1", 1, p["test_commands"], workspace)
    project = _mk_service(env).get(p["id"])
    delivery = project["history"][0]["delivery"]
    assert delivery["run_id"] == "run-1" and delivery["revision"] == 1
    assert delivery["files"]["one.py"]
