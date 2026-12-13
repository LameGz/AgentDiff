"""项目存储(ProjectStore)单元测试: 零网络, 日志(events.jsonl)是唯一事实。

覆盖: 创建/校验/投影/追加修订/验收失效/租约/持久化重放/非法 ID。"""
from __future__ import annotations

import os
import sys
import threading

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import run_control
from app.events import replay
from app.project_store import ProjectStore


@pytest.fixture()
def base(tmp_path):
    return str(tmp_path / "base")


@pytest.fixture()
def store(base):
    return ProjectStore(base)


# ── 创建 ──────────────────────────────────────────────
def test_create_defaults(store, base):
    p = store.create("做一个登录页", title="登录页")
    assert p["id"] and p["title"] == "登录页"
    assert p["requirements"] == ["做一个登录页"]
    assert p["revision"] == 1
    assert p["messages"] == []
    assert p["runs"] == []
    assert p["status"] == "draft"
    assert p["workspace"] == os.path.join(base, "projects", p["id"], "workspace")
    assert os.path.isdir(p["workspace"])


def test_create_explicit_workspace_must_exist(store, tmp_path):
    existing = tmp_path / "ws"
    existing.mkdir()
    p = store.create("需求", workspace=str(existing))
    assert p["workspace"] == str(existing)

    with pytest.raises(ValueError):
        store.create("需求", workspace=str(tmp_path / "nope"))
    # 文件也不算目录
    f = tmp_path / "afile"
    f.write_text("x", encoding="utf-8")
    with pytest.raises(ValueError):
        store.create("需求", workspace=str(f))


def test_create_invalid_inputs(store, tmp_path):
    with pytest.raises(ValueError):
        store.create("")
    with pytest.raises(ValueError):
        store.create("   ")
    with pytest.raises(ValueError):
        store.create("需求", test_commands=["python -m pytest"])
    # 合法形式: 每条是非空 argv 列表
    p = store.create("需求", test_commands=[["python", "-m", "pytest"]])
    assert p["test_commands"] == [["python", "-m", "pytest"]]


# ── 投影 / 持久化 ──────────────────────────────────────
def test_journal_is_authoritative_and_replayable(base):
    s1 = ProjectStore(base)
    p = s1.create("R0", title="T")
    s2 = ProjectStore(base)
    got = s2.get(p["id"])
    assert got["title"] == "T"
    assert got["requirements"] == ["R0"]
    assert got["revision"] == 1
    # 实际事件在 base/runs/project-<id>/events.jsonl
    events = replay(base, "project-" + p["id"])
    assert any(e["type"] == "project.created" for e in events)


def test_list_projects(base):
    s = ProjectStore(base)
    a = s.create("A")
    b = s.create("B")
    ids = {p["id"] for p in s.list()}
    assert {a["id"], b["id"]} <= ids


def test_get_unknown_and_invalid_id(store):
    with pytest.raises(KeyError):
        store.get("nope-not-created")
    for bad in ("../escape", "a/b", "有中文", "", "x" * 200):
        with pytest.raises(ValueError):
            store.get(bad)


# ── 追加修订 / 验收失效 ────────────────────────────────
def test_append_message_bumps_revision_and_retains_history(store):
    p = store.create("R0")
    msg = store.append_message(p["id"], "R1 追加需求")
    assert msg["text"] == "R1 追加需求"
    got = store.get(p["id"])
    assert got["revision"] == 2
    assert got["requirements"] == ["R0", "R1 追加需求"]
    assert [m["text"] for m in got["messages"]] == ["R1 追加需求"]
    assert got["runs"] == []  # 没跑过
    # 再收敛一版: 只能整版追加, 历史永远不压缩
    store.append_message(p["id"], "R2")
    got = store.get(p["id"])
    assert got["revision"] == 3
    assert len(got["requirements"]) == 3


def test_append_invalidates_prior_acceptance(base):
    s = ProjectStore(base)
    p = s.create("R0")
    s.record(p["id"], "project.acceptance.recorded",
             run_id="r-1", status="accepted")
    assert s.get(p["id"])["acceptance"]["status"] == "accepted"
    s.append_message(p["id"], "R1")
    got = s.get(p["id"])
    assert got["acceptance"]["status"] == "invalidated"
    # 历史保留: 验收事件不会被删除
    events = replay(base, "project-" + p["id"])
    assert any(e["type"] == "project.acceptance.recorded" for e in events)


def test_no_acceptance_by_default(store):
    p = store.create("R0")
    assert store.get(p["id"])["acceptance"] is None


def test_append_empty_text_rejected(store):
    p = store.create("R0")
    with pytest.raises(ValueError):
        store.append_message(p["id"], "")


# ── record 校验: 密钥/落盘上限 ────────────────────────
def test_record_rejects_secret_like_fields(store):
    p = store.create("R0")
    with pytest.raises(ValueError):
        store.record(p["id"], "project.note", api_token="sk-abcdefghijklmnop1234")
    with pytest.raises(ValueError):
        store.record(p["id"], "project.note", password="hunter2")
    # token 形如真密钥的长串也要拒绝
    with pytest.raises(ValueError):
        store.record(p["id"], "project.note", note="ghp_" + "a" * 30)


def test_record_bounded_size_and_requires_project_prefix(store):
    p = store.create("R0")
    with pytest.raises(ValueError):
        store.record(p["id"], "run.started")
    big = "x" * 5000
    with pytest.raises(ValueError):
        store.record(p["id"], "project.note", detail=big)


def test_record_returns_event(store):
    p = store.create("R0")
    evt = store.record(p["id"], "project.run.associated", run_id="run-abc", revision=1)
    assert evt["type"] == "project.run.associated"
    got = store.get(p["id"])
    assert got["runs"] == [{"run_id": "run-abc", "revision": 1, "status": "pending"}]


# ── 租约: 防跨实例/进程并发编辑与启动 ──────────────────
def test_lease_blocks_second_instance(base):
    s1 = ProjectStore(base)
    p = s1.create("R0")
    lease = s1.acquire_lease(p["id"])
    try:
        s2 = ProjectStore(base)
        with pytest.raises(run_control.RunBusy):
            s2.acquire_lease(p["id"])
        with pytest.raises(run_control.RunBusy):
            s2.append_message(p["id"], "并发追加必须被挡住")
    finally:
        lease.close()
    # 释放后可再次获取
    lease2 = ProjectStore(base).acquire_lease(p["id"])
    lease2.close()


def test_lease_auto_release_on_close_then_edit(store):
    p = store.create("R0")
    lease = store.acquire_lease(p["id"])
    lease.close()
    store.append_message(p["id"], "R1")


# ── 运行关联 / 终态刷新(轻量, 由 get 现读 state.json) ──
def test_run_status_refreshed_from_state(base):
    s = ProjectStore(base)
    p = s.create("R0")
    s.record(p["id"], "project.run.associated", run_id="r-1", revision=1)
    assert s.get(p["id"])["runs"][-1]["status"] == "pending"
    # 终态 promise 不许有假设 — 直接用 run_control 落 state.json 模拟
    run_control.write_state(base, "r-1", {"status": "completed"})
    assert s.get(p["id"])["runs"][-1]["status"] == "completed"
    assert s.get(p["id"])["status"] == "needs_acceptance"


def test_running_run_reflects_in_status(base):
    s = ProjectStore(base)
    p = s.create("R0")
    s.record(p["id"], "project.run.associated", run_id="r-1", revision=1)
    run_control.write_state(base, "r-1", {"status": "running"})
    got = s.get(p["id"])
    assert got["status"] == "running"


def test_failed_status_from_acceptance(base):
    s = ProjectStore(base)
    p = s.create("R0")
    run_control.write_state(base, "r-1", {"status": "completed"})
    s.record(p["id"], "project.run.associated", run_id="r-1", revision=1)
    s.record(p["id"], "project.acceptance.recorded",
             run_id="r-1", status="failed")
    assert s.get(p["id"])["status"] == "failed"


def test_no_hidden_in_memory_state(base):
    """断电重放: Novel ProjectStore 实例对同一 base 读出同项目。"""
    s1 = ProjectStore(base)
    p = s1.create("R0")
    s1.append_message(p["id"], "R1")
    s2 = ProjectStore(base)
    got = s2.get(p["id"])
    assert got["revision"] == 2
    assert got["requirements"] == ["R0", "R1"]
