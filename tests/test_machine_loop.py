# -*- coding: utf-8 -*-
"""自动测试闭环(test_cmd 机器裁判): 失败→带真实输出自动重修→预算耗尽即 failed。

独立文件: 自含 mini FakeRouter(带 candidates 协议), 不依赖 test_pipeline_fake。
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app.orchestrator import Runner  # noqa: E402


class FakeProvider:
    def __init__(self, name, tier="mid", kind="api"):
        self.name, self.tier, self.kind = name, tier, kind
        self.usable = True
        self.model = name
        self.price_in = {"light": 0.3, "mid": 0.5, "heavy": 1.3}.get(tier, 0.5)
        self.price_out = {"light": 1.2, "mid": 1.5, "heavy": 4.0}.get(tier, 1.5)
        self.allow_risky = False


class MiniRouter:
    """协议最小实现: pick/candidates/call。"""

    TIER_ORDER = {"light": 0, "mid": 1, "heavy": 2}

    def __init__(self, script):
        self.script = script
        self.calls = []

    def candidates(self, role="worker", tier=None):
        main = FakeProvider(f"fake-{role}-{tier or 'mid'}", tier or "mid")
        out = [main]
        if tier != "heavy":
            out.append(FakeProvider("fake-worker-heavy", "heavy"))
        return out

    def pick(self, requested=None, role="worker", tier=None):
        if requested:
            return FakeProvider(requested, tier or "mid")
        cands = self.candidates(role, tier)
        return cands[0]

    def call(self, provider, system, user, on_event=None):
        self.calls.append({"provider": provider.name, "user": user})
        return self.script(system, user, provider)


def wait_done(base, run_id, timeout=30):
    path = os.path.join(base, "runs", run_id, "state.json")
    for _ in range(timeout * 20):
        try:
            with open(path, encoding="utf-8") as fh:
                st = json.load(fh)
            if st.get("status") in ("completed", "failed"):
                return st
        except Exception:
            pass
        time.sleep(0.05)
    raise AssertionError("run 未在超时内结束")


def read_events(base, run_id):
    p = os.path.join(base, "runs", run_id, "events.jsonl")
    with open(p, encoding="utf-8") as fh:
        return [json.loads(l) for l in fh if l.strip()]


def gate_cmd(gate_path):
    """首跑 exit 1(失败), 之后 exit 0(通过)。路径用正斜杠避开 cmd 转义。"""
    q = chr(39)
    gate_path = gate_path.replace(chr(92), "/")
    return (sys.executable + ' -c "import sys,os;p=' + q + gate_path + q + ';'
            'n=int(open(p).read()) if os.path.exists(p) else 0;'
            'open(p,' + q + 'w' + q + ').write(' + q + '1' + q + ');'
            'sys.exit(0 if n else 1)"')


TPL = {"name": "tcmd", "title": "t", "jev": False, "steps": [
    {"id": "build", "kind": "prompt", "role": "worker",
     "system": "你是执行工程师", "task": "写工具",
     "test_cmd": None, "test_retries": 2}]}


def run_case(tmp_path, test_cmd):
    base = str(tmp_path / "data")
    tdir = str(tmp_path / "templates")
    os.makedirs(tdir, exist_ok=True)
    import yaml
    with open(os.path.join(tdir, "tcmd.yaml"), "w", encoding="utf-8") as fh:
        yaml.dump(TPL | {"steps": [dict(TPL["steps"][0], test_cmd=test_cmd)]},
                  fh, allow_unicode=True)
    router = MiniRouter(lambda s, u, p: "# 执行报告")
    runner = Runner(base, router, tdir)
    rid = runner.start("tcmd", "写工具")
    st = wait_done(base, rid)
    return base, router, rid, st


def test_machine_loop_repairs_until_pass(tmp_path):
    gate = str(tmp_path / "gate.txt")
    base, router, rid, st = run_case(tmp_path, gate_cmd(gate))

    assert st["status"] == "completed"
    for e in read_events(base, rid):
        if e["type"] in ("step.tests", "run.failed", "step.rework"):
            print("DBG", e["type"], "| ok=", e.get("ok"),
                  "| out:", repr(str(e.get("output") or e.get("error") or "")[:160]))
    evts = read_events(base, rid)
    tests = [e for e in evts if e["type"] == "step.tests"]
    assert len(tests) == 2 and tests[0]["ok"] is False and tests[1]["ok"] is True
    reworks = [e for e in evts if e["type"] == "step.rework"]
    assert len(reworks) == 1 and reworks[0]["by"] == "machine"
    # 重修调用带上了失败反馈标题(真实失败输出可能为空, 标题必在)
    assert "上一次自测失败输出·必须修复" in router.calls[1]["user"]


def test_machine_loop_budget_exhausted(tmp_path):
    always_fail = sys.executable + ' -c "import sys;sys.exit(1)"'
    base, router, rid, st = run_case(tmp_path, always_fail)

    assert st["status"] == "failed"
    evts = read_events(base, rid)
    tests = [e for e in evts if e["type"] == "step.tests"]
    assert len(tests) == 3  # 首跑 + 2 次重修, 全失败
    failed = [e for e in evts if e["type"] == "run.failed"][0]
    assert "自测未通过" in failed["error"]
