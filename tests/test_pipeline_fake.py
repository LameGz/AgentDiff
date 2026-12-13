"""流水线全链路仿真: FakeRouter 零网络跑通 Jev 研判 / review 打回复审 /
失败升级 / CLI 不重试 / 指定 provider 不升级 / 幂等续跑 / 波次并行。"""

import json
import os
import threading
import time

import pytest
import yaml

from app.orchestrator import Runner


class FakeProvider:
    def __init__(self, name, tier="mid", kind="api", allow_risky=False):
        self.name, self.tier, self.kind = name, tier, kind
        self.allow_risky = allow_risky
        self.usable = True
        self.model = name
        self.price_in = 0.3 if "light" in tier else (1.3 if "heavy" in tier else 0.5)
        self.price_out = 1.2 if "light" in tier else (4.0 if "heavy" in tier else 1.5)


class FakeRouter:
    """script(system, user, provider) -> str,可抛异常模拟失败。"""

    def __init__(self, script, cli_roles=(), cli_allow_risky=False):
        self.script = script
        self.cli_roles = cli_roles
        self.cli_allow_risky = cli_allow_risky
        self.calls = []

    def pick(self, requested=None, role="worker", tier=None):
        name = requested or f"fake-{role}-{tier or 'mid'}"
        kind = "cli" if (requested or role) in self.cli_roles else "api"
        return FakeProvider(name, tier or "mid", kind,
                            allow_risky=self.cli_allow_risky and kind == "cli")

    def candidates(self, role="worker", tier=None):
        """协议面: 主选 + heavy 副选(供 Jev 步骤级派活的池)。"""
        main = self.pick(None, role, tier)
        out = [main]
        if tier != "heavy":
            out.append(FakeProvider("fake-worker-heavy", "heavy", "api"))
        return out

    def call(self, provider, system, user, on_event=None):
        self.calls.append({"provider": provider.name, "tier": provider.tier,
                           "system": system, "user": user})
        return self.script(system, user, provider)


def write_skills(base, skills):
    """SEED 出厂为空: 测试要用的技能自己写进库(等价于用户/agent 添加)。"""
    os.makedirs(base, exist_ok=True)
    with open(os.path.join(base, "skills.json"), "w", encoding="utf-8") as fh:
        json.dump({s["id"]: s for s in skills}, fh, ensure_ascii=False)


FE_PACK = {"id": "pack-frontend-style", "name": "前端视觉规范包", "cat": "前端",
           "role": "worker", "mode": "pack", "triggers": ["前端", "frontend"],
           "task": "注入: 视觉与组件规范", "system": "设计页面时遵守: 色板给色值。"}
GW_PACK = {"id": "pack-gongwen-format", "name": "公文格式包", "cat": "交付",
           "role": "worker", "mode": "pack", "triggers": ["公文", "通知"],
           "task": "注入: 公文格式要素", "system": "写公文时遵守: 标题=机关+事由+文种。"}


# ── 工具 ──────────────────────────────────────────────────

def write_tpl(tmp_path, name, tpl):
    tdir = tmp_path / "templates"
    tdir.mkdir(exist_ok=True)
    (tdir / f"{name}.yaml").write_text(
        yaml.safe_dump(tpl, allow_unicode=True), encoding="utf-8")
    return str(tdir)


def wait_done(base, run_id, timeout=15):
    path = os.path.join(base, "runs", run_id, "state.json")
    for _ in range(int(timeout * 20)):
        try:
            with open(path, encoding="utf-8") as fh:
                st = json.load(fh)
            if st.get("status") in ("completed", "failed"):
                return st
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.05)
    raise AssertionError("run 未在超时内结束")


def read_events(base, run_id):
    path = os.path.join(base, "runs", run_id, "events.jsonl")
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


MINI_TPL = {
    "name": "mini", "title": "迷你流", "max_rework": 2,
    "steps": [
        {"id": "requirement", "kind": "prompt", "role": "planner",
         "system": "你是需求分析师"},
        {"id": "architecture", "kind": "prompt", "role": "planner",
         "needs": ["requirement"], "system": "你是系统架构师"},
        {"id": "review-arch", "kind": "review", "role": "reviewer",
         "needs": ["requirement", "architecture"], "system": "你是只读架构审查员"},
        {"id": "frontend", "kind": "prompt", "role": "worker",
         "needs": ["requirement", "architecture", "review-arch"],
         "system": "你是前端设计师"},
    ],
}


# ── 主链路: Jev 定档 + 打回复审 ───────────────────────────

def test_full_pipeline_jev_and_rework(tmp_path):
    def script(system, user, provider):
        if "Jev" in system:
            return '{"difficulty":"heavy","reason":"跨模块架构"}'
        if "需求分析师" in system:
            return "# 需求v1"
        if "系统架构师" in system:
            return "# 架构v2 已吸收意见" if "审查意见·必须吸收" in user else "# 架构v1"
        if "审查员" in system:
            if "架构v2" in user:
                return "复审通过,无硬伤"
            return "三个问题...\n⟦rework:architecture⟧"
        return "# 前端设计"

    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "mini", MINI_TPL)
    router = FakeRouter(script)
    runner = Runner(base, router, tdir)

    rid = runner.start("mini", "做一个多智能体编排工作台")
    st = wait_done(base, rid)

    assert st["status"] == "completed"
    assert st["tier"] == "heavy"

    evts = read_events(base, rid)
    types = [e["type"] for e in evts]
    assert "jev.note" in types and "step.rework" in types

    jev = next(e for e in evts if e["type"] == "jev.note")
    assert jev["difficulty"] == "heavy" and "跨模块" in jev["reason"]

    rework = next(e for e in evts if e["type"] == "step.rework")
    assert rework["step"] == "architecture" and rework["budget_left"] == 1

    # 架构师被调两次(初版+打回), 审查员被调两次(初审+复审)
    arch_calls = [c for c in router.calls if "架构师" in c["system"]]
    review_calls = [c for c in router.calls if "审查员" in c["system"]]
    assert len(arch_calls) == 2 and len(review_calls) == 2
    # 打回重跑必须带审查意见
    assert "审查意见·必须吸收" in arch_calls[1]["user"]
    # 整流按 heavy 档 pick
    assert all(c["tier"] == "heavy" for c in router.calls if "Jev" not in c["system"])

    with open(os.path.join(base, "runs", rid, "result.md"), encoding="utf-8") as fh:
        result = fh.read()
    assert "架构v2" in result and "架构v1" not in result


def test_rework_budget_exhausted_passes_through(tmp_path):
    def script(system, user, provider):
        if "Jev" in system:
            return '{"difficulty":"light","reason":"小活"}'
        if "审查员" in system:
            return "还是有问题\n⟦rework:architecture⟧"  # 永不满意
        if "系统架构师" in system:
            return "# 架构又一版"
        return "# 产物"

    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "mini", MINI_TPL)
    router = FakeRouter(script)
    runner = Runner(base, router, tdir)

    rid = runner.start("mini", "小工具")
    st = wait_done(base, rid)

    assert st["status"] == "completed"  # 预算耗尽后放行,不死循环
    evts = read_events(base, rid)
    reworks = [e for e in evts if e["type"] == "step.rework"]
    assert len(reworks) == 2  # max_rework=2,正好耗尽
    review_calls = [c for c in router.calls if "审查员" in c["system"]]
    assert len(review_calls) == 3  # 初审 + 两次复审


# ── 失败升级 ──────────────────────────────────────────────

def test_escalation_on_step_failure(tmp_path):
    tpl = dict(MINI_TPL, jev=False)  # 关研判 → 默认 mid
    tpl = {**tpl, "steps": [s for s in MINI_TPL["steps"] if s["id"] == "frontend"]}
    failed_once = []

    def script(system, user, provider):
        if not failed_once:
            failed_once.append(1)
            raise RuntimeError("产出为空")  # quality 类: 不同档重试,直接升档
        return "# 前端设计(升级后)"

    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "esc", tpl)
    router = FakeRouter(script)
    runner = Runner(base, router, tdir)

    rid = runner.start("esc", "做个页面")
    st = wait_done(base, rid)

    assert st["status"] == "completed"
    evts = read_events(base, rid)
    esc = [e for e in evts if e["type"] == "step.escalated"]
    assert len(esc) == 1
    assert esc[0]["from_tier"] == "mid" and esc[0]["to_tier"] == "heavy"
    # 第二次调用确实用了 heavy 档
    assert router.calls[1]["tier"] == "heavy"


def test_explicit_provider_no_escalation(tmp_path):
    tpl = {**MINI_TPL, "jev": False,
           "steps": [{"id": "x", "kind": "prompt", "role": "worker",
                      "provider": "pinned-x", "system": "干活"}]}

    def script(system, user, provider):
        raise RuntimeError("挂了")

    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "exp", tpl)
    router = FakeRouter(script)
    runner = Runner(base, router, tdir)

    rid = runner.start("exp", "需求")
    st = wait_done(base, rid)

    assert st["status"] == "failed"
    evts = read_events(base, rid)
    assert not [e for e in evts if e["type"] == "step.escalated"]
    assert len(router.calls) == 1  # 不重试


def test_cli_channel_no_retry(tmp_path):
    tpl = {**MINI_TPL, "jev": False,
           "steps": [{"id": "x", "kind": "prompt", "role": "worker",
                      "provider": "hermes-exec", "system": "干活"}]}

    def script(system, user, provider):
        raise RuntimeError("执行器超时")

    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "cli", tpl)
    router = FakeRouter(script, cli_roles=("hermes-exec",))
    runner = Runner(base, router, tdir)

    rid = runner.start("cli", "需求")
    st = wait_done(base, rid)

    assert st["status"] == "failed"
    assert len(router.calls) == 1  # CLI 设计上不重试
    evts = read_events(base, rid)
    assert not [e for e in evts if e["type"] == "step.escalated"]


# ── 幂等续跑: 档位沿用 + 已完成步骤全跳 ────────────────────

def test_resume_skips_done_and_reuses_tier(tmp_path):
    def script(system, user, provider):
        if "Jev" in system:
            return '{"difficulty":"heavy","reason":"难"}'
        return f"# {system[:6]}的产物"

    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "mini", MINI_TPL)
    router = FakeRouter(script)
    runner = Runner(base, router, tdir)

    rid = runner.start("mini", "需求")
    wait_done(base, rid)
    calls_after_first = len(router.calls)

    rid2 = runner.start("mini", "需求", resume_run_id=rid)
    assert rid2 == rid
    # state.json 的 completed 是上一轮的,必须等第二个收尾事件
    deadline = time.time() + 15
    while time.time() < deadline:
        if len([e for e in read_events(base, rid)
                if e["type"] in ("run.completed", "run.failed")]) >= 2:
            break
        time.sleep(0.05)
    st = wait_done(base, rid)

    assert st["status"] == "completed"
    evts = read_events(base, rid)
    second_run = [e for e in evts if e.get("type") == "run.started" and e.get("resume")]
    assert len(second_run) == 1
    jev_notes = [e for e in evts if e["type"] == "jev.note"]
    assert jev_notes[-1]["reason"] == "续跑沿用原判"
    # 第二次 run 零模型调用: 全部步骤 skipped
    assert len(router.calls) == calls_after_first
    skipped = [e for e in evts if e["type"] == "step.skipped"]
    assert len(skipped) >= len(MINI_TPL["steps"])


# ── 波次并行 ──────────────────────────────────────────────

def test_independent_steps_run_in_parallel(tmp_path):
    """波内真并发: 乙/丙互不依赖,屏障互等——串行执行必然超时 BrokenBarrier。"""
    barrier = threading.Barrier(2)
    tpl = {"name": "par", "title": "并行流", "jev": False, "steps": [
        {"id": "root", "kind": "prompt", "role": "worker", "system": "根"},
        {"id": "b", "kind": "prompt", "role": "worker", "needs": ["root"], "system": "乙"},
        {"id": "c", "kind": "prompt", "role": "worker", "needs": ["root"], "system": "丙"},
        {"id": "d", "kind": "prompt", "role": "worker", "needs": ["b", "c"], "system": "丁"},
    ]}

    def script(system, user, provider):
        if "乙" in system or "丙" in system:
            barrier.wait(timeout=10)  # 串行时第二个永远到不了 → 异常 → run failed
        return f"# {system}产物"

    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "par", tpl)
    router = FakeRouter(script)
    runner = Runner(base, router, tdir)
    rid = runner.start("par", "需求")
    st = wait_done(base, rid)

    assert st["status"] == "completed"
    # 下游 d 的上下文必须同时吃到 b/c 两个并行产物
    d_calls = [c for c in router.calls if "丁" in c["system"]]
    assert len(d_calls) == 1
    assert "乙产物" in d_calls[0]["user"] and "丙产物" in d_calls[0]["user"]


def test_needs_none_step_is_serial_barrier(tmp_path):
    """needs 缺省 = 依赖全部前置(屏障语义): 它必须与并行波错开。"""
    tpl = {"name": "bar", "title": "屏障流", "jev": False, "steps": [
        {"id": "a", "kind": "prompt", "role": "worker", "system": "甲"},
        {"id": "b", "kind": "prompt", "role": "worker", "needs": ["a"], "system": "乙"},
        {"id": "c", "kind": "prompt", "role": "worker", "needs": ["a"], "system": "丙"},
        {"id": "all", "kind": "prompt", "role": "worker", "system": "汇总"},  # needs 缺省
    ]}

    def script(system, user, provider):
        return f"# {system}产物"

    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "bar", tpl)
    router = FakeRouter(script)
    runner = Runner(base, router, tdir)
    rid = runner.start("bar", "需求")
    st = wait_done(base, rid)

    assert st["status"] == "completed"
    all_calls = [c for c in router.calls if "汇总" in c["system"]]
    assert len(all_calls) == 1
    # 缺省 needs 吃到全部前置产物
    for marker in ("甲产物", "乙产物", "丙产物"):
        assert marker in all_calls[0]["user"]


# ── 路由留痕传导 ──────────────────────────────────────────

def test_routing_record_rides_into_downstream_context(tmp_path):
    """下游步骤的上下文里必须带"这层是谁产出"的路由记录——不是黑盒。"""
    def script(system, user, provider):
        if "Jev" in system:
            return '{"difficulty":"heavy","reason":"难"}'
        if "审查员" in system:
            return "通过"
        return f"# {system[:6]}的产物"

    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "mini", MINI_TPL)
    router = FakeRouter(script)
    runner = Runner(base, router, tdir)
    rid = runner.start("mini", "需求")
    wait_done(base, rid)

    arch_calls = [c for c in router.calls if "架构师" in c["system"]]
    assert len(arch_calls) == 1
    # requirement 由 fake-planner-heavy·heavy 产出,架构师的上下文里看得见
    assert "路由: fake-planner-heavy·heavy" in arch_calls[0]["user"]


# ── agent 型步骤: 步内 loop 调遣小智能体 ───────────────────

AGENT_TPL = {"name": "agt", "title": "调遣流", "jev": False, "steps": [
    {"id": "boss", "kind": "agent", "role": "planner", "system": "你是总编",
     "skills": ["explorer"], "max_rounds": 3},
]}


def _agent_run(tmp_path, script):
    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "agt", AGENT_TPL)
    router = FakeRouter(script)
    runner = Runner(base, router, tdir)
    # 技能注册表: 先于 run 落盘(load_skills 会并入 SEED,不妨碍)
    import json as _json
    os.makedirs(base, exist_ok=True)
    with open(os.path.join(base, "skills.json"), "w", encoding="utf-8") as fh:
        _json.dump({"explorer": {"id": "explorer", "name": "探索员", "role": "worker",
                                 "system": "你是探索员,专管调研", "task": "调研并汇报"}},
                   fh, ensure_ascii=False)
    rid = runner.start("agt", "做个调研")
    st = wait_done(base, rid)
    return base, router, rid, st


def test_agent_step_dispatches_subagent(tmp_path):
    def script(system, user, provider):
        # 主模型的 system 里也有技能目录中的"探索员"字样,必须锚开头区分
        if system.startswith("你是探索员"):
            return "# 调研结果:三家竞品"
        if "交回的结果" in user:
            return "# 最终方案(吸收调研)"
        return "我先让探索员查一下\n⟦skill:explorer⟧ 需要竞品情报"

    base, router, rid, st = _agent_run(tmp_path, script)

    assert st["status"] == "completed"
    evts = read_events(base, rid)
    act = [e for e in evts if e["type"] == "skill.activated"]
    assert len(act) == 1 and act[0]["skill"] == "explorer"
    assert "竞品情报" in act[0]["reason"] and act[0]["step"] == "boss"
    # 终稿是吸收了小智能体结果的那版
    with open(os.path.join(base, "runs", rid, "boss.md"), encoding="utf-8") as fh:
        assert "最终方案" in fh.read()
    # 主模型两轮 + 小智能体一轮,路由全部留痕
    assert len([e for e in evts if e["type"] == "skill.result"]) == 1


def test_agent_loop_rounds_capped(tmp_path):
    def script(system, user, provider):
        if system.startswith("你是探索员"):
            return "# 结果"
        return "继续查\n⟦skill:explorer⟧ 还不够"  # 主模型永远想遣人

    base, router, rid, st = _agent_run(tmp_path, script)

    assert st["status"] == "failed"  # 调度标记不是交付物，预算耗尽不假报成功
    assert 'boss' not in st['outputs']
    evts = read_events(base, rid)
    assert len([e for e in evts if e["type"] == "skill.activated"]) == 3  # max_rounds=3
    assert any(e['type'] == 'run.failed' and '轮次用尽' in e['error'] for e in evts)


def test_agent_unknown_skill_rejected(tmp_path):
    calls = []

    def script(system, user, provider):
        calls.append(user)
        if "不在你的调遣范围内" in user:
            return "# 自己干的终稿"
        return "遣人\n⟦skill:ghost⟧ 找个不存在的"

    base, router, rid, st = _agent_run(tmp_path, script)

    assert st["status"] == "completed"
    evts = read_events(base, rid)
    unknown = [e for e in evts if e["type"] == "skill.activated" and e.get("error") == "unknown"]
    assert len(unknown) == 1
    with open(os.path.join(base, "runs", rid, "boss.md"), encoding="utf-8") as fh:
        assert "终稿" in fh.read()


# ── fork 决策路由: 置信度重判 / 错误分类 ───────────────────

def test_gate_low_confidence_rejudges_at_heavy(tmp_path):
    """split → Opus: 轻档研判置信 0.4,判断本身升档重判,采信重档结果。"""
    judge_tiers = []

    def script(system, user, provider):
        if "Jev" in system:
            judge_tiers.append(provider.tier)
            if provider.tier == "light":
                return '{"difficulty":"light","confidence":0.4,"reason":"拿不准"}'
            return '{"difficulty":"heavy","confidence":0.95,"reason":"其实是难的"}'
        if "审查员" in system:
            return "通过"
        return "# 产物"

    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "mini", MINI_TPL)
    router = FakeRouter(script)
    runner = Runner(base, router, tdir)
    rid = runner.start("mini", "一个说不上难不难的问题")
    st = wait_done(base, rid)

    assert st["status"] == "completed"
    assert judge_tiers == ["light", "heavy"]  # 研判被升档重判了一次
    assert st["tier"] == "heavy"  # 采信重档判断
    jev = [e for e in read_events(base, rid) if e["type"] == "jev.note"][-1]
    assert "低置信" in jev["reason"] and jev["confidence"] == 0.95


def test_transient_error_retries_same_tier_before_escalating(tmp_path):
    """retry: 瞬时故障同档白嫖一次,不升档。"""
    tpl = {**MINI_TPL, "jev": False,
           "steps": [s for s in MINI_TPL["steps"] if s["id"] == "frontend"]}
    call_tiers = []

    def script(system, user, provider):
        call_tiers.append(provider.tier)
        if len(call_tiers) == 1:
            raise RuntimeError("504 gateway timeout")
        return "# 第二次成了"

    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "t", tpl)
    router = FakeRouter(script)
    runner = Runner(base, router, tdir)
    rid = runner.start("t", "需求")
    st = wait_done(base, rid)

    assert st["status"] == "completed"
    assert call_tiers == ["mid", "mid"]  # 同档重试,没升档
    evts = read_events(base, rid)
    assert len([e for e in evts if e["type"] == "step.retry"]) == 1
    assert not [e for e in evts if e["type"] == "step.escalated"]


def test_transient_twice_then_escalates(tmp_path):
    """transient 二连挂 → split 升档。"""
    tpl = {**MINI_TPL, "jev": False,
           "steps": [s for s in MINI_TPL["steps"] if s["id"] == "frontend"]}
    call_tiers = []

    def script(system, user, provider):
        call_tiers.append(provider.tier)
        if provider.tier == "mid":
            raise RuntimeError("连接超时")
        return "# heavy 档成了"

    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "t", tpl)
    router = FakeRouter(script)
    runner = Runner(base, router, tdir)
    rid = runner.start("t", "需求")
    st = wait_done(base, rid)

    assert st["status"] == "completed"
    assert call_tiers == ["mid", "mid", "heavy"]  # 同档一次,再挂升档
    evts = read_events(base, rid)
    esc = [e for e in evts if e["type"] == "step.escalated"]
    assert len(esc) == 1 and esc[0]["error_class"] == "transient"


def test_fatal_error_stops_without_retry_or_escalation(tmp_path):
    """stop: 鉴权错误立即停,重试和升档都没意义。"""
    tpl = {**MINI_TPL, "jev": False,
           "steps": [s for s in MINI_TPL["steps"] if s["id"] == "frontend"]}

    def script(system, user, provider):
        raise RuntimeError("401 unauthorized: invalid api key")

    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "t", tpl)
    router = FakeRouter(script)
    runner = Runner(base, router, tdir)
    rid = runner.start("t", "需求")
    st = wait_done(base, rid)

    assert st["status"] == "failed"
    assert len(router.calls) == 1  # 一次就停
    evts = read_events(base, rid)
    assert not [e for e in evts if e["type"] in ("step.retry", "step.escalated")]


# ── 执行器风险闸 + 真·Jev 决策模型 ─────────────────────────

def _cli_tpl():
    return {"name": "cli", "title": "t", "jev": False, "steps": [
        {"id": "x", "kind": "prompt", "role": "worker",
         "provider": "hermes-exec", "system": "干活"}]}


def test_risk_gate_blocks_hard_marks(tmp_path):
    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "cli", _cli_tpl())
    router = FakeRouter(lambda s, u, p: "done", cli_roles=("hermes-exec",))
    runner = Runner(base, router, tdir)
    rid = runner.start("cli", "帮我 rm -rf /tmp/build 清理构建目录")
    st = wait_done(base, rid)

    assert st["status"] == "failed"
    assert len(router.calls) == 0  # 拦截在调用发生之前
    gate = [e for e in read_events(base, rid) if e["type"] == "step.risk_gate"]
    assert len(gate) == 1 and gate[0]["verdict"] == "blocked"
    assert not gate[0]["allowed"]


def test_risk_gate_allow_risky_passes(tmp_path):
    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "cli", _cli_tpl())
    router = FakeRouter(lambda s, u, p: "done", cli_roles=("hermes-exec",),
                        cli_allow_risky=True)
    runner = Runner(base, router, tdir)
    rid = runner.start("cli", "git push --force 到主干(确认过)")
    st = wait_done(base, rid)

    assert st["status"] == "completed"  # 显式放行
    gate = [e for e in read_events(base, rid) if e["type"] == "step.risk_gate"]
    assert len(gate) == 1 and gate[0]["allowed"]


def test_risk_gate_soft_marks_warn_only(tmp_path):
    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "cli", _cli_tpl())
    router = FakeRouter(lambda s, u, p: "done", cli_roles=("hermes-exec",))
    runner = Runner(base, router, tdir)
    rid = runner.start("cli", "清理一下过期的日志文件")
    st = wait_done(base, rid)

    assert st["status"] == "completed"  # 软命中只留痕不拦
    gate = [e for e in read_events(base, rid) if e["type"] == "step.risk_gate"]
    assert len(gate) == 1 and gate[0]["verdict"] == "warn"


class _FakeJev:
    def __init__(self, choice, p):
        self.choice, self.p = choice, p

    def choose(self, state, instructions, criteria):
        return self.choice, self.p

    def choose_full(self, state, instructions, criteria):
        # 编排器已按 A 侧契约改问 choose_full: 假对象给等价形状
        # (单候选概率表, margin 给满=压倒性胜出, 不触发险胜警报)
        from types import SimpleNamespace
        return SimpleNamespace(choice=self.choice, confidence=self.p,
                               probabilities={self.choice: self.p}, margin=1.0)


def test_gate_real_jev_sharp_direct(tmp_path):
    """真·Jev sharp: 直判定档,LLM 研判零调用。"""

    def script(system, user, provider):
        if "审查员" in system:
            return "通过"
        return "# 产物"

    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "mini", MINI_TPL)
    router = FakeRouter(script)
    runner = Runner(base, router, tdir)
    runner._jev_client = _FakeJev("heavy", 0.91)
    rid = runner.start("mini", "需求")
    st = wait_done(base, rid)

    assert st["status"] == "completed" and st["tier"] == "heavy"
    assert not [c for c in router.calls if "Jev" in c["system"]]  # LLM 研判没上班
    jev = [e for e in read_events(base, rid) if e["type"] == "jev.note"][-1]
    assert jev["provider"] == "jev:systemone" and jev["confidence"] == 0.91


def test_gate_real_jev_split_falls_to_heavy_llm(tmp_path):
    """真·Jev split(低置信): 转重档 LLM 重判并采信。"""

    def script(system, user, provider):
        if "Jev" in system:
            return '{"difficulty":"light","confidence":0.9,"reason":"其实简单"}'
        if "审查员" in system:
            return "通过"
        return "# 产物"

    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "mini", MINI_TPL)
    router = FakeRouter(script)
    runner = Runner(base, router, tdir)
    runner._jev_client = _FakeJev("mid", 0.4)
    rid = runner.start("mini", "需求")
    st = wait_done(base, rid)

    assert st["status"] == "completed" and st["tier"] == "light"
    llm_judges = [c for c in router.calls if "Jev" in c["system"]]
    assert len(llm_judges) == 1 and llm_judges[0]["tier"] == "heavy"
    jev = [e for e in read_events(base, rid) if e["type"] == "jev.note"][-1]
    assert "转重档重判" in jev["reason"]


# ── 双系统技能路由: Jev sharp 直派 / split 走主模型 ────────

class _RouteJev:
    """可编程的假 Jev: pick_skill 按脚本返回,pick 阈值内 sharp。"""
    def __init__(self, choices):
        self.choices = list(choices)  # 每次 pick_skill 弹一个 (skill_id, p)

    def choose(self, state, instructions, criteria):
        raise AssertionError("pick_skill 应走 choose 的封装路径")

    def pick_skill(self, context, catalog):
        if not self.choices:
            return "", 0.0
        return self.choices.pop(0)


def _agent_run_jev(tmp_path, script, jev):
    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "agt", AGENT_TPL)
    router = FakeRouter(script)
    runner = Runner(base, router, tdir)
    import json as _json
    os.makedirs(base, exist_ok=True)
    with open(os.path.join(base, "skills.json"), "w", encoding="utf-8") as fh:
        _json.dump({"explorer": {"id": "explorer", "name": "探索员", "role": "worker",
                                 "system": "你是探索员", "task": "调研并汇报"}},
                   fh, ensure_ascii=False)
    runner._jev_client = jev
    rid = runner.start("agt", "做个调研")
    return base, router, rid, wait_done(base, rid)


def test_jev_sharp_dispatches_without_asking_main(tmp_path):
    """sharp: Jev 直派,主模型一次调用都没花在选择上,直接消化结果出终稿。"""

    def script(system, user, provider):
        if system.startswith("你是探索员"):
            return "# 调研结果"
        if "Jev 替你派遣了" in user:
            return "# 终稿(消化了 Jev 的调研)"
        raise AssertionError("主模型不该在 split 前被咨询选择")

    base, router, rid, st = _agent_run_jev(tmp_path, script, _RouteJev([("explorer", 0.9)]))

    assert st["status"] == "completed"
    evts = read_events(base, rid)
    act = [e for e in evts if e["type"] == "skill.activated"]
    assert len(act) == 1 and act[0]["routed_by"] == "jev"
    assert "p=0.90" in act[0]["reason"]
    # 主模型只被调用一次(消化结果),选技能零调用
    main_calls = [c for c in router.calls if c["system"].startswith("你是总编")]
    assert len(main_calls) == 1
    with open(os.path.join(base, "runs", rid, "boss.md"), encoding="utf-8") as fh:
        assert "终稿" in fh.read()


def test_jev_split_defers_to_main_model(tmp_path):
    """split: Jev 拿不准,主模型自选——原路径完整保留。"""

    def script(system, user, provider):
        if system.startswith("你是探索员"):
            return "# 调研结果"
        if "交回的结果" in user:
            return "# 终稿"
        return "我来选\n⟦skill:explorer⟧ 主模型决定遣探索员"

    base, router, rid, st = _agent_run_jev(tmp_path, script, _RouteJev([("explorer", 0.4)]))

    assert st["status"] == "completed"
    act = [e for e in read_events(base, rid) if e["type"] == "skill.activated"]
    assert len(act) == 1 and act[0]["routed_by"] == "main"


def test_jev_unavailable_falls_back_to_main(tmp_path):
    """Jev 不可用 → 全部走主模型,fail-open 不挡编排。"""

    def script(system, user, provider):
        if system.startswith("你是探索员"):
            return "# 调研结果"
        if "交回的结果" in user:
            return "# 终稿"
        return "遣人\n⟦skill:explorer⟧ 没有决策模型,我自己选"

    base, router, rid, st = _agent_run_jev(tmp_path, script, _RouteJev([]))

    assert st["status"] == "completed"
    act = [e for e in read_events(base, rid) if e["type"] == "skill.activated"]
    assert len(act) == 1 and act[0]["routed_by"] == "main"


def test_jev_pick_skill_catalog_mapping():
    """pick_skill 把目录转成 Choice criteria,返回 (id, p)。"""
    from app.jev import JevClient
    calls = []

    class _C(JevClient):
        def available(self):
            return True

        def choose(self, state, instructions, criteria):
            calls.append((state, instructions, criteria))
            return "visual-gen", 0.87

    c = _C()
    sid, p = c.pick_skill("画一张封面", {"visual-gen": {"task": "出图"}, "review-arch": {"task": "审查"}})
    assert (sid, p) == ("visual-gen", 0.87)
    assert set(calls[0][2]) == {"visual-gen", "review-arch"}
    assert calls[0][2]["visual-gen"] == "出图"


# ── 装备包注入(mode: pack) ────────────────────────────────

def test_pack_injection_by_code_trigger(tmp_path):
    """触发词命中唯一包 → code 路由直接注入,上下文带装备。"""
    def script(system, user, provider):
        if "Jev" in system:
            return '{"difficulty":"light","confidence":0.9,"reason":"小"}'
        if "审查员" in system:
            return "通过"
        return "# 产物"

    base = str(tmp_path / "data")
    write_skills(base, [FE_PACK])
    tdir = write_tpl(tmp_path, "mini", MINI_TPL)
    router = FakeRouter(script)
    runner = Runner(base, router, tdir)
    rid = runner.start("mini", "需求")
    wait_done(base, rid)

    fe_calls = [c for c in router.calls if "前端设计师" in c["system"]]
    assert len(fe_calls) == 1
    assert "【装备·前端视觉规范包】(路由: code·p=1.00)" in fe_calls[0]["user"]
    inj = [e for e in read_events(base, rid) if e["type"] == "skill.injected"]
    assert len(inj) == 1 and inj[0]["routed_by"] == "code" and inj[0]["p"] == 1.0


def test_pack_injection_jev_when_multiple_candidates(tmp_path):
    """多候选 → Jev Choice 挑一个(留痕 routed_by=jev)。"""
    import json as _json

    def script(system, user, provider):
        if "Jev" in system:
            return '{"difficulty":"light","confidence":0.9,"reason":"小"}'
        if "审查员" in system:
            return "通过"
        return "# 产物"

    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "mini", MINI_TPL)
    os.makedirs(base, exist_ok=True)
    with open(os.path.join(base, "skills.json"), "w", encoding="utf-8") as fh:
        _json.dump({
            "pack-a": {"id": "pack-a", "name": "A包", "mode": "pack",
                       "triggers": ["frontend"], "task": "", "system": "AAAA 规范"},
            "pack-b": {"id": "pack-b", "name": "B包", "mode": "pack",
                       "triggers": ["frontend"], "task": "", "system": "BBBB 规范"},
        }, fh, ensure_ascii=False)
    router = FakeRouter(script)
    runner = Runner(base, router, tdir)
    runner._jev_client = _RouteJev([("pack-b", 0.9)])
    rid = runner.start("mini", "需求")
    wait_done(base, rid)

    fe_calls = [c for c in router.calls if "前端设计师" in c["system"]]
    assert "BBBB 规范" in fe_calls[0]["user"] and "AAAA 规范" not in fe_calls[0]["user"]
    inj = [e for e in read_events(base, rid) if e["type"] == "skill.injected"]
    assert len(inj) == 1 and inj[0]["routed_by"] == "jev" and inj[0]["skill"] == "pack-b"


def test_no_pack_when_no_trigger(tmp_path):
    """无触发命中 → 不装备,静默放行。"""
    tpl = {"name": "t", "title": "t", "jev": False, "steps": [
        {"id": "zzz", "kind": "prompt", "role": "worker", "system": "算账"}]}

    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "t", tpl)
    router = FakeRouter(lambda s, u, p: "# 结果")
    runner = Runner(base, router, tdir)
    rid = runner.start("t", "需求")
    wait_done(base, rid)

    assert not [e for e in read_events(base, rid) if e["type"] == "skill.injected"]


# ── PRD 路径衍生(kind: derive) ────────────────────────────

DERIVE_TPL = {"name": "derive-t", "title": "衍生流", "jev": False, "steps": [
    {"id": "prd", "kind": "prompt", "role": "planner", "system": "你是产品负责人"},
    {"id": "derive", "kind": "derive", "role": "planner", "needs": ["prd"]},
]}


def test_prd_derive_flow(tmp_path):
    def script(system, user, provider):
        if "产品负责人" in system:
            return "# PRD: 图书馆知识库"
        if "编排设计师" in system:
            return ('[{"skill":"frontend","needs":["prd"]},'
                    '{"skill":"review-arch","needs":["frontend"]},'
                    '{"skill":"ghost","needs":[]}]')  # ghost 应被丢弃
        if "前端设计师" in system:
            return "# 前端产物(衍生)"
        if "审查员" in system:
            return "通过"
        raise AssertionError(f"意外调用: {system[:20]}")

    base = str(tmp_path / "data")
    write_skills(base, [
        {"id": "frontend", "name": "前端设计", "cat": "前端", "system": "你是前端设计师"},
        {"id": "review-arch", "name": "架构审查", "cat": "审计", "system": "你是审查员"}])
    tdir = write_tpl(tmp_path, "derive-t", DERIVE_TPL)
    router = FakeRouter(script)
    runner = Runner(base, router, tdir)
    rid = runner.start("derive-t", "给图书馆做知识库")
    st = wait_done(base, rid)

    assert st["status"] == "completed"
    evts = read_events(base, rid)
    derived = [e for e in evts if e["type"] == "flow.derived"]
    assert len(derived) == 1 and derived[0]["count"] == 2
    assert "ghost" in derived[0]["dropped"]
    with open(os.path.join(base, "runs", rid, "result.md"), encoding="utf-8") as fh:
        result = fh.read()
    assert "前端产物(衍生)" in result and "通过" in result
    calls_before = len(router.calls)

    # 续跑: 衍生步骤已在 state 里,全部跳过,不重新衍生
    runner.start("derive-t", "给图书馆做知识库", resume_run_id=rid)
    deadline = time.time() + 15
    while time.time() < deadline:
        if len([e for e in read_events(base, rid)
                if e["type"] in ("run.completed", "run.failed")]) >= 2:
            break
        time.sleep(0.05)
    assert len(router.calls) == calls_before


# ── start_auto: Jev 挑工作流 ──────────────────────────────

class _PickJev:
    def __init__(self, choice, p):
        self.choice, self.p = choice, p

    def choose(self, state, instructions, criteria):
        return self.choice, self.p


def _plan_router(script_plan, script_steps):
    def script(system, user, provider):
        if "编排设计师" in system:
            return script_plan
        return script_steps(system, user, provider)
    return script


def test_start_auto_main_brain_plans_and_adopts_preference(tmp_path):
    """主脑首步编排: 方案里的步骤被执行; 偏好技能被采纳。"""
    plan = ('{"steps":[{"skill":"frontend","needs":["req"]},'
            '{"skill":"pack-x","needs":[]}],"skipped":[]}')
    def steps(system, user, provider):
        if "前端设计师" in system:
            return "# 前端(主脑编排的)"
        return "# 产物"
    base = str(tmp_path / "data")
    write_skills(base, [{"id": "frontend", "name": "前端设计", "cat": "前端",
                         "system": "你是前端设计师"}])
    tdir = write_tpl(tmp_path, "x", {"name": "x", "title": "x", "steps": []})
    router = FakeRouter(_plan_router(plan, steps))
    runner = Runner(base, router, tdir)
    rid = runner.start_auto("做个页面", preferences=["frontend", "pack-x"])
    st = wait_done(base, rid)

    assert st["status"] == "completed"
    planned = [e for e in read_events(base, rid) if e["type"] == "flow.planned"]
    assert len(planned) == 1
    assert "d-frontend" in planned[0]["steps"]
    assert "pack-x" in [x["skill"] for x in planned[0]["skipped"]]  # 装备包不可编排,弃用留痕
    with open(os.path.join(base, "runs", rid, "result.md"), encoding="utf-8") as fh:
        assert "主脑编排的" in fh.read()


def test_start_auto_unadopted_preference_gets_reason(tmp_path):
    """偏好未被采纳: 主脑给了理由 → 留痕; 没给理由 → 补默认理由。"""
    plan = ('{"steps":[{"skill":"delivery","needs":["req"]}],'
            '"skipped":[{"skill":"frontend","why":"纯交付无需前端"}]}')
    def steps(system, user, provider):
        return "# 交付计划"
    base = str(tmp_path / "data")
    write_skills(base, [{"id": "frontend", "name": "前端设计", "cat": "前端", "system": "x"},
                        {"id": "delivery", "name": "交付计划", "cat": "交付", "system": "x"}])
    tdir = write_tpl(tmp_path, "x", {"name": "x", "title": "x", "steps": []})
    router = FakeRouter(_plan_router(plan, steps))
    runner = Runner(base, router, tdir)
    rid = runner.start_auto("写个交付计划", preferences=["frontend", "delivery"])
    st = wait_done(base, rid)

    assert st["status"] == "completed"
    planned = [e for e in read_events(base, rid) if e["type"] == "flow.planned"][-1]
    skipped = {x["skill"]: x["why"] for x in planned["skipped"]}
    assert skipped["frontend"] == "纯交付无需前端"  # 主脑的理由原样留痕
    assert "delivery" not in skipped  # 被采纳的不算弃用


def test_start_auto_garbage_plan_still_completes(tmp_path):
    """主脑方案输出垃圾 → 空方案,run 正常完成(不炸)。"""
    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "x", {"name": "x", "title": "x", "steps": []})
    router = FakeRouter(_plan_router("我觉得不需要步骤", lambda s, u, p: "# x"))
    runner = Runner(base, router, tdir)
    rid = runner.start_auto("需求")
    st = wait_done(base, rid)

    assert st["status"] == "completed"
    planned = [e for e in read_events(base, rid) if e["type"] == "flow.planned"][-1]
    assert planned["count"] == 0


# ── 监测聚合(build_monitor) ───────────────────────────────

def test_build_monitor_aggregates_forks(tmp_path):
    from app.server import build_monitor

    def script(system, user, provider):
        if "Jev" in system:
            return '{"difficulty":"heavy","confidence":0.9,"reason":"难"}'
        if "审查员" in system:
            return "通过"
        return "# 产物"

    base = str(tmp_path / "data")
    write_skills(base, [FE_PACK])
    tdir = write_tpl(tmp_path, "mini", MINI_TPL)
    runner = Runner(base, FakeRouter(script), tdir)
    rid = runner.start("mini", "需求")
    wait_done(base, rid)

    mon = build_monitor(base)
    assert any(r["run_id"] == rid and r["status"] == "completed" for r in mon["runs"])
    assert mon["forks"]["total"] >= 2  # jev.note + skill.injected
    assert "jev.note" in mon["forks"]["by_type"]
    assert any(e["type"] == "jev.note" for e in mon["forks"]["recent"])
    assert mon["skills"]["packs"] >= 1  # 测试自建的装备包
    assert mon["current"] is None  # 没有 running 的 run


# ── 钉选装备包(白盒调用:人) + SKILL.md 导入 ───────────────

def test_pinned_pack_injected_as_human(tmp_path):
    """人钉选的包永远注入,路由留痕 routed_by=human。"""
    def script(system, user, provider):
        if "Jev" in system:
            return '{"difficulty":"light","confidence":0.9,"reason":"小"}'
        if "审查员" in system:
            return "通过"
        return "# 产物"

    base = str(tmp_path / "data")
    write_skills(base, [GW_PACK, FE_PACK])
    tdir = write_tpl(tmp_path, "mini", MINI_TPL)
    router = FakeRouter(script)
    runner = Runner(base, router, tdir)
    rid = runner.start("mini", "需求", pinned_packs=["pack-gongwen-format"])
    st = wait_done(base, rid)

    assert st["status"] == "completed"
    inj = [e for e in read_events(base, rid)
           if e["type"] == "skill.injected" and e["routed_by"] == "human"]
    assert inj and all(e["skill"] == "pack-gongwen-format" for e in inj)
    fe = [c for c in router.calls if "前端设计师" in c["system"]][0]
    assert "路由: human·钉选" in fe["user"]
    # 同一步里 code 触发的前端包也在,两者不打架
    assert "【装备·前端视觉规范包】" in fe["user"]


def test_parse_skill_md_frontmatter():
    from app.skills import parse_skill_md
    sk = parse_skill_md("""---
name: UI Pro Max
description: 企业级 UI 设计规范,含配色与排版
---
# UI Pro Max
正文:设计时遵守……
""")
    assert sk["mode"] == "pack" and sk["cat"] == "导入"
    assert "ui" in sk["triggers"] and "pro" in sk["triggers"]
    assert "正文" in sk["system"]


def test_parse_skill_md_no_frontmatter():
    from app.skills import parse_skill_md
    sk = parse_skill_md("# Taste Skill\n直接的正文内容……")
    assert sk["id"].startswith("imp-") and sk["mode"] == "pack"
    import pytest as _pt
    with _pt.raises(ValueError):
        parse_skill_md("---\nname: x\n---\n")


def test_import_endpoint_registers_pack(tmp_path):
    from app import skills as skills_mod
    base = str(tmp_path / "data")
    entry = skills_mod.parse_skill_md("---\nname: Demo Pack\ndescription: 测试包\n---\n内容")
    reg = skills_mod.load_skills(base)
    reg[entry["id"]] = entry
    skills_mod.save_skills(base, reg)
    reg2 = skills_mod.load_skills(base)
    assert entry["id"] in reg2 and reg2[entry["id"]]["mode"] == "pack"


# ── Jev 步骤级派活(主脑规划之后, 按任务性质选模型) ──────────

class _RouteChoice:
    """可编程 Jev: choose 返回预设 (choice, p); batch 按契约拆题应答。"""
    def __init__(self, choice, p, noul=0.0):
        self.choice, self.p, self.noul = choice, p, noul
    def choose(self, state, instructions, criteria):
        return self.choice, self.p
    def pick_skill(self, context, catalog):
        return "", 0.0
    def batch(self, state, questions):
        # 编排器派发时批量问询(route=choice + needs_review=noul), 假对象同形应答
        self.last_questions = dict(questions)
        out = {}
        if "route" in questions:
            out["route"] = {"choice": self.choice, "confidence": self.p,
                            "probabilities": {self.choice: self.p}, "margin": 1.0}
        if "needs_review" in questions:
            out["needs_review"] = {"noul": self.noul}
        return out


TWO_POOL_TPL = {"name": "disp", "title": "派活流", "jev": False, "steps": [
    {"id": "do", "kind": "prompt", "role": "worker", "system": "干活的",
     "task": "写一段前端页面文案"}]}


def _disp_run(tmp_path, jev, skills=None):
    base = str(tmp_path / "data")
    if skills:
        import json as _json
        os.makedirs(base, exist_ok=True)
        with open(os.path.join(base, "skills.json"), "w", encoding="utf-8") as fh:
            _json.dump({s["id"]: s for s in skills}, fh, ensure_ascii=False)
    tdir = write_tpl(tmp_path, "disp", TWO_POOL_TPL)
    router = FakeRouter(lambda s, u, p: "# 产物")
    runner = Runner(base, router, tdir)
    runner._jev_client = jev
    rid = runner.start("disp", "需求")
    st = wait_done(base, rid)
    return base, router, rid, st


def test_step_dispatch_jev_sharp_switches_provider(tmp_path):
    """Jev sharp: 按任务性质把步骤改派给更合适的池内模型。"""
    base, router, rid, st = _disp_run(
        tmp_path, _RouteChoice("fake-worker-heavy", 0.9),
        skills=[{"id": "do", "name": "干活", "cat": "前端", "role": "worker",
                 "system": "干活的", "task": "写文案"}])
    assert st["status"] == "completed"
    routed = [e for e in read_events(base, rid) if e["type"] == "step.routed"]
    assert len(routed) == 1 and routed[0]["by"] == "jev" and routed[0]["p"] == 0.9
    assert routed[0]["provider"] == "fake-worker-heavy"
    assert routed[0]["margin"] == 1.0  # 险胜证据随事件留痕


def test_step_dispatch_split_keeps_price_pick(tmp_path):
    """split(Jev 低置信): 按价格竞, 不切换。"""
    base, router, rid, st = _disp_run(
        tmp_path, _RouteChoice("fake-worker-heavy", 0.4),
        skills=[{"id": "do", "name": "干活", "cat": "前端", "role": "worker",
                 "system": "干活的", "task": "写文案"}])
    assert st["status"] == "completed"
    assert not [e for e in read_events(base, rid) if e["type"] == "step.routed"]


def test_step_dispatch_jev_down_falls_back(tmp_path):
    """Jev 挂了 → fail-open 按价格竞, 不挡编排。"""
    class _Dead:
        def choose(self, *a):
            raise RuntimeError("down")
    base, router, rid, st = _disp_run(tmp_path, _Dead())
    assert st["status"] == "completed"
    assert not [e for e in read_events(base, rid) if e["type"] == "step.routed"]


# ── 升级: margin 险胜闸 / 批量问询 / blast radius / 错误重复 / 成本账本 ──

class _MarginJev:
    """choose_full 给定 p+margin 的假 Jev(验险胜闸), 其余问题一律空应答。"""
    def __init__(self, choice, p, margin):
        self.choice, self.p, self.margin = choice, p, margin
    def choose_full(self, state, instructions, criteria):
        from types import SimpleNamespace
        return SimpleNamespace(choice=self.choice, confidence=self.p,
                               probabilities={self.choice: self.p}, margin=self.margin)
    def batch(self, state, questions):
        return {}


def test_jev_margin_below_floor_not_sharp(tmp_path):
    """p 够高但 margin 险胜 → 不直判, 转重档 LLM 重判, 留痕带险胜+margin。"""
    def script(system, user, provider):
        if "Jev" in system:
            return '{"difficulty":"heavy","confidence":0.95,"reason":"重判说了算"}'
        if "审查员" in system:
            return "通过"
        return "# 产物"

    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "mini", MINI_TPL)
    router = FakeRouter(script)
    runner = Runner(base, router, tdir)
    runner._jev_client = _MarginJev("light", 0.9, 0.05)
    rid = runner.start("mini", "需求")
    st = wait_done(base, rid)

    assert st["status"] == "completed" and st["tier"] == "heavy"  # 采信重档重判
    llm_judges = [c for c in router.calls if "Jev" in c["system"]]
    assert len(llm_judges) == 1  # 险胜不放行, 判断本身送去重判
    jev = [e for e in read_events(base, rid) if e["type"] == "jev.note"][-1]
    assert "险胜" in jev["reason"] and jev["margin"] == 0.05


def test_jev_margin_ok_is_sharp(tmp_path):
    """p 与 margin 双达标 → Jev 直判零 LLM 研判, jev.note 带 margin。"""
    def script(system, user, provider):
        if "审查员" in system:
            return "通过"
        return "# 产物"

    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "mini", MINI_TPL)
    router = FakeRouter(script)
    runner = Runner(base, router, tdir)
    runner._jev_client = _MarginJev("heavy", 0.9, 0.5)
    rid = runner.start("mini", "需求")
    st = wait_done(base, rid)

    assert st["status"] == "completed" and st["tier"] == "heavy"
    assert not [c for c in router.calls if "Jev" in c["system"]]  # LLM 研判没上班
    jev = [e for e in read_events(base, rid) if e["type"] == "jev.note"][-1]
    assert jev["provider"] == "jev:systemone" and jev["margin"] == 0.5


def test_step_dispatch_batch_shape_and_needs_review(tmp_path):
    """批量问询: 一次请求带 route(choice)+needs_review(noul) 两题;
    needs_review p≥0.6 → 只发留痕事件不插步骤, 编排权仍在主脑。"""
    jev = _RouteChoice("fake-worker-heavy", 0.4, noul=0.8)  # route 不 sharp, 只验审查题
    base, router, rid, st = _disp_run(
        tmp_path, jev,
        skills=[{"id": "do", "name": "干活", "cat": "前端", "role": "worker",
                 "system": "干活的", "task": "写文案"}])
    assert st["status"] == "completed"
    evts = read_events(base, rid)
    assert set(jev.last_questions) == {"route", "needs_review"}
    assert jev.last_questions["needs_review"]["type"] == "noul"
    nr = [e for e in evts if e["type"] == "step.needs_review"]
    assert len(nr) == 1 and nr[0]["step"] == "do" and nr[0]["p"] == 0.8
    assert not [e for e in evts if e["type"] == "step.routed"]  # p=0.4 不切换


def test_step_dispatch_batch_malformed_answers_fail_open(tmp_path):
    """batch 应答缺 key/形状垃圾 → 该题按没问处理, 编排照常(fail-open)。"""
    class _Garbage:
        def batch(self, state, questions):
            return {"route": {"choice": 123},       # 不在池内
                    "needs_review": {"noul": "不是数字"},  # 解析失败
                    "ghost": {}}                    # 多余的题无人认领
    base, router, rid, st = _disp_run(tmp_path, _Garbage())
    assert st["status"] == "completed"
    assert not [e for e in read_events(base, rid)
                if e["type"] in ("step.routed", "step.needs_review")]


class _BlastJev:
    """score/noul 可编程(验模型侧 blast radius); score=None 模拟模型挂。"""
    def __init__(self, blast=None, nh=None):
        self.blast, self.nh = blast, nh
    def score(self, state, instructions, legend):
        if self.blast is None:
            raise RuntimeError("down")
        return self.blast
    def noul(self, state, instructions):
        return -1.0 if self.nh is None else self.nh  # -1=不可用(jev 契约)


def test_risk_gate_model_upgrades_warn_to_blocked(tmp_path):
    """soft 命中(warn)+模型研判可撤销度 1.8/需人审 0.9 → 升级 blocked, blocked_by=model。"""
    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "cli", _cli_tpl())
    router = FakeRouter(lambda s, u, p: "done", cli_roles=("hermes-exec",))
    runner = Runner(base, router, tdir)
    runner._jev_client = _BlastJev(blast=1.8, nh=0.9)
    rid = runner.start("cli", "清理一下过期的日志文件")  # 确定性闸只 warn
    st = wait_done(base, rid)

    assert st["status"] == "failed"
    assert len(router.calls) == 0  # 拦截在调用发生之前
    gate = [e for e in read_events(base, rid) if e["type"] == "step.risk_gate"]
    assert len(gate) == 1 and gate[0]["verdict"] == "blocked"
    assert gate[0]["blocked_by"] == "model"
    assert gate[0]["blast"] == 1.8 and gate[0]["needs_human"] == 0.9


def test_risk_gate_model_mild_verdict_stays_warn(tmp_path):
    """模型侧分数温和 → warn 保持放行, blast/needs_human 照样留痕。"""
    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "cli", _cli_tpl())
    router = FakeRouter(lambda s, u, p: "done", cli_roles=("hermes-exec",))
    runner = Runner(base, router, tdir)
    runner._jev_client = _BlastJev(blast=0.2, nh=0.1)
    rid = runner.start("cli", "清理一下过期的日志文件")
    st = wait_done(base, rid)

    assert st["status"] == "completed"
    gate = [e for e in read_events(base, rid) if e["type"] == "step.risk_gate"]
    assert len(gate) == 1 and gate[0]["verdict"] == "warn"
    assert gate[0]["blast"] == 0.2 and gate[0]["needs_human"] == 0.1


def test_risk_gate_model_down_stays_warn(tmp_path):
    """Jev 挂/不可用 → 一切照旧: warn 只留痕不拦, 事件不带模型侧字段。"""
    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "cli", _cli_tpl())
    router = FakeRouter(lambda s, u, p: "done", cli_roles=("hermes-exec",))
    runner = Runner(base, router, tdir)
    runner._jev_client = _BlastJev(blast=None, nh=None)
    rid = runner.start("cli", "清理一下过期的日志文件")
    st = wait_done(base, rid)

    assert st["status"] == "completed"
    gate = [e for e in read_events(base, rid) if e["type"] == "step.risk_gate"][0]
    assert gate["verdict"] == "warn"
    assert "blast" not in gate and "needs_human" not in gate and "blocked_by" not in gate


def test_risk_model_sees_current_task_after_long_historical_context(tmp_path):
    """A past-tense delete report must not hide the current, harmless action."""
    class ContextJev(_BlastJev):
        def __init__(self):
            super().__init__(blast=0.2, nh=0.1)
            self.states = []
        def score(self, state, instructions, legend):
            self.states.append(state)
            return super().score(state, instructions, legend)
        def noul(self, state, instructions):
            self.states.append(state)
            return super().noul(state, instructions)

    base = str(tmp_path / 'data')
    tpl = _cli_tpl()
    tpl['steps'][0]['task'] = 'Only revise docs/project-lifecycle.md and validate its JSON.'
    tdir = write_tpl(tmp_path, 'cli', tpl)
    router = FakeRouter(lambda s, u, p: 'done', cli_roles=('hermes-exec',))
    runner = Runner(base, router, tdir)
    jev = ContextJev()
    runner._jev_client = jev
    rid = runner.start('cli', 'Prior report: temporary validator self-deleted. ' + 'history ' * 600)
    assert wait_done(base, rid)['status'] == 'completed'
    assert len(jev.states) == 2
    assert all(state.get('task') == tpl['steps'][0]['task'] for state in jev.states)
    assert all('self-deleted' in state.get('context', '') for state in jev.states)


def test_transient_repeat_skips_same_tier_retry(tmp_path):
    """同款 transient 计到 2 → error_repeat 留痕并视同 quality 升档, 不再同档白嫖。"""
    tpl = {**MINI_TPL, "jev": False,
           "steps": [s for s in MINI_TPL["steps"] if s["id"] == "frontend"]}

    def script(system, user, provider):
        raise RuntimeError("连接超时")  # 同款 transient, 永远复现

    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "t", tpl)
    router = FakeRouter(script)
    runner = Runner(base, router, tdir)
    rid = runner.start("t", "需求")
    st = wait_done(base, rid)

    assert st["status"] == "failed"
    evts = read_events(base, rid)
    rep = [e for e in evts if e["type"] == "step.error_repeat"]
    assert len(rep) == 1 and rep[0]["count"] == 2
    assert rep[0]["step"] == "frontend" and rep[0]["signature"].startswith("transient:")
    # 老逻辑: mid 白嫖一次 + heavy 白嫖一次 = 4 调用; 同款错误不再白嫖 →
    # 四档梯子(light→mid→heavy→ultra)下 light 直升 quality 后连升三档 = 4 调用
    assert len(router.calls) == 4
    assert len([e for e in evts if e["type"] == "step.retry"]) == 1
    esc = [e for e in evts if e["type"] == "step.escalated"]
    # 四档梯子: quality 升档 mid→heavy→ultra 各记一次
    assert len(esc) == 2 and all(e["error_class"] == "transient" for e in esc)


class _PricedProv:
    def __init__(self):
        self.name, self.kind, self.model = "priced", "api", "m"
        self.price_in, self.price_out, self.price_cache = 2.0, 10.0, 1.0


class _CostRouter:
    """pick/call 协议 + providers 价目表; call 经 on_event 上报真实 usage。
    pick 返回独立实例——providers 只是价目表, 供编排器查钱用。"""
    def __init__(self):
        self.providers = {"priced": _PricedProv()}

    def pick(self, requested=None, role="worker", tier=None):
        return _PricedProv()

    def call(self, provider, system, user, on_event=None):
        if on_event:
            on_event({"type": "model.call", "provider": "priced", "model": "m",
                      "usage": {"prompt_tokens": 1000000, "completion_tokens": 500000,
                                "reasoning_tokens": 200000, "cache_read_tokens": 100000}})
        return "# 产物"


def test_run_ledger_usage_and_cost(tmp_path):
    """model.call 按价目折算美元: run.completed 与 state.json 双留痕(加键不改旧键)。"""
    tpl = {"name": "cost", "title": "t", "jev": False, "steps": [
        {"id": "x", "kind": "prompt", "role": "worker", "system": "干活"}]}
    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "cost", tpl)
    runner = Runner(base, _CostRouter(), tdir)
    rid = runner.start("cost", "需求")
    st = wait_done(base, rid)

    assert st["status"] == "completed"
    usage = {"prompt": 1000000, "completion": 500000, "reasoning": 200000}
    # 1M×$2 + 0.5M×$10 + 0.1M×$1 = $7.10
    assert st["usage"] == usage and st["cost_usd"] == 7.1
    done = [e for e in read_events(base, rid) if e["type"] == "run.completed"][-1]
    assert done["usage"] == usage and done["cost_usd"] == 7.1


def test_run_ledger_no_price_no_cost_key(tmp_path):
    """价目查不到(无 providers 表)→ token 照记, 钱不算, 事件不带 cost_usd。"""
    tpl = {"name": "nc", "title": "t", "jev": False, "steps": [
        {"id": "x", "kind": "prompt", "role": "worker", "system": "干活"}]}
    base = str(tmp_path / "data")
    tdir = write_tpl(tmp_path, "nc", tpl)
    router = _CostRouter()
    router.providers = {}  # 价目表空: 该条跳过不计
    runner = Runner(base, router, tdir)
    rid = runner.start("nc", "需求")
    st = wait_done(base, rid)

    assert st["status"] == "completed"
    assert st["usage"]["prompt"] == 1000000
    assert "cost_usd" not in st
    done = [e for e in read_events(base, rid) if e["type"] == "run.completed"][-1]
    assert done["usage"]["prompt"] == 1000000 and "cost_usd" not in done
