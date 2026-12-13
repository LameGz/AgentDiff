"""工作层修订(revise)仿真: 低档修订 / propagate 下游刷新 / 运行中拒改 / 未知步骤。"""

import json
import os
import time

import pytest

from app.orchestrator import Runner
from test_pipeline_fake import (MINI_TPL, FakeRouter, read_events, wait_done,
                                write_tpl)


def wait_event(base, run_id, evt_type, timeout=15):
    path = os.path.join(base, "runs", run_id, "events.jsonl")
    for _ in range(int(timeout * 20)):
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                for line in fh:
                    if line.strip() and json.loads(line).get("type") == evt_type:
                        return json.loads(line)
        time.sleep(0.05)
    raise AssertionError(f"等不到事件 {evt_type}")


def _completed_run(tmp_path, script, tpl=None, requirement="做一个编排工作台"):
    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "mini", tpl or MINI_TPL)
    router = FakeRouter(script)
    runner = Runner(base, router, tdir)
    rid = runner.start("mini", requirement)
    wait_done(base, rid)
    return base, tdir, router, runner, rid


def test_revise_uses_lower_tier_and_no_rejudge(tmp_path):
    def script(system, user, provider):
        if "Jev" in system:
            return '{"difficulty":"heavy","reason":"跨模块"}'
        if "修订工" in system:
            return "# 架构v1.1(已加缓存层)"
        return f"# {system[:6]}的产物"

    base, tdir, router, runner, rid = _completed_run(tmp_path, script)
    jev_calls_before = len([c for c in router.calls if "Jev" in c["system"]])
    arch_calls_before = len([c for c in router.calls if "架构师" in c["system"]])

    ack = runner.revise(rid, "architecture", "加上缓存层设计")
    assert ack["tier"] == "mid"  # heavy 档的 run,修订自动降一档
    wait_event(base, rid, "run.revised")

    revised = [e for e in read_events(base, rid) if e["type"] == "step.revised"]
    assert len(revised) == 1 and revised[0]["step"] == "architecture"
    assert revised[0]["tier"] == "mid"

    # 修订只调一次修订工: 不重新研判、不重跑任何正式步骤
    revise_calls = [c for c in router.calls if "修订工" in c["system"]]
    assert len(revise_calls) == 1
    assert "加上缓存层" in revise_calls[0]["user"]
    assert len([c for c in router.calls if "Jev" in c["system"]]) == jev_calls_before
    assert len([c for c in router.calls if "架构师" in c["system"]]) == arch_calls_before

    with open(os.path.join(base, "runs", rid, "result.md"), encoding="utf-8") as fh:
        assert "缓存层" in fh.read()


def test_revise_propagate_reflows_downstream(tmp_path):
    tpl = dict(MINI_TPL, jev=False)  # 默认 mid → 修订用 light

    def script(system, user, provider):
        if "修订工" in system:
            return "# 需求v2"
        if "系统架构师" in system:
            return "# 架构-基于v2" if "需求v2" in user else "# 架构-基于v1"
        if "审查员" in system:
            return "通过"
        if "前端设计师" in system:
            return "# 前端-基于v2" if "需求v2" in user else "# 前端-基于v1"
        return "# 需求v1"

    base, tdir, router, runner, rid = _completed_run(tmp_path, script, tpl=tpl)
    ack = runner.revise(rid, "requirement", "用户角色改成企业内部员工",
                        propagate=True)
    assert ack["tier"] == "light"  # mid 档的 run,修订降到 light
    done = wait_event(base, rid, "run.revised")

    assert done["propagated"] == ["architecture", "review-arch", "frontend"]
    rd = os.path.join(base, "runs", rid)
    with open(os.path.join(rd, "architecture.md"), encoding="utf-8") as fh:
        assert "v2" in fh.read()
    with open(os.path.join(rd, "frontend.md"), encoding="utf-8") as fh:
        assert "v2" in fh.read()


def test_revise_rejects_running_run(tmp_path):
    base = str(tmp_path / "data")
    runner = Runner(base, FakeRouter(lambda s, u, p: "x"), str(tmp_path))
    from app import events
    rd = events.runs_dir(base, "fake-running")
    with open(os.path.join(rd, "state.json"), "w", encoding="utf-8") as fh:
        json.dump({"status": "running", "outputs": {"x": "y"}, "tier": "mid"}, fh)

    with pytest.raises(RuntimeError, match="还在跑"):
        runner.revise("fake-running", "x", "改一下")


def test_revise_unknown_step(tmp_path):
    base, tdir, router, runner, rid = _completed_run(
        tmp_path, lambda s, u, p: '{"difficulty":"light","reason":"小"}' if "Jev" in s else "# 产物")
    with pytest.raises(ValueError, match="没有产物"):
        runner.revise(rid, "no-such-step", "改一下")


def test_revise_needs_none_counts_as_dependency(tmp_path):
    # needs 缺省的步骤吃全部前置产物, 修订其上游时必须被传播到
    tpl = {"name": "t", "title": "t", "jev": False, "steps": [
        {"id": "a", "kind": "prompt", "role": "worker", "system": "甲"},
        {"id": "b", "kind": "prompt", "role": "worker", "system": "乙"},  # needs 缺省
        {"id": "c", "kind": "prompt", "role": "worker", "system": "丙", "needs": []},  # 显式不依赖
    ]}

    def script(system, user, provider):
        if "修订工" in system:
            return "# a-v2"
        if "乙" in system:
            return "# b-基于v2" if "a-v2" in user else "# b-基于v1"
        return "# a-v1" if "甲" in system else "# c"

    base, tdir, router, runner, rid = _completed_run(tmp_path, script, tpl=tpl)
    runner.revise(rid, "a", "改一版", propagate=True)
    done = wait_event(base, rid, "run.revised")
    assert done["propagated"] == ["b"]  # c 显式 needs=[],不被传播
