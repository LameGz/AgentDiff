# -*- coding: utf-8 -*-
"""判决实验·难任务: 单 Agent 一把梭 vs agentdiff 编排(含审查打回)。

任务(难): 校园二手书交易平台系统方案——秒杀场景约束互相打架。
  开学季 5000 学生同时抢 500 本教材; 库存不超卖 + 支付幂等 + 限流降级 +
  分库分表 + 缓存策略 + 灰度发布 + 订单状态机 + 前后端口径一致。

量化:
  ① token 花费/耗时(事件流实测)
  ② 锚点正确率(10 项设计决策是否给出)
  ③ 偷懒率(产物里 TODO/待定/略 的密度——难任务一把梭的高发症)
"""
import json
import os
import sys
import time

sys.path.insert(0, ".")
from app import events  # noqa: E402
from app.orchestrator import Runner  # noqa: E402
from app.router import Provider, Router, load_providers  # noqa: E402

DATA = os.path.abspath("./data/benchhard-" + time.strftime("%Y%m%dT%H%M%S"))
os.makedirs(DATA, exist_ok=True)

REQUIREMENT = ("设计校园二手书交易平台的系统方案: 开学季 5000 学生同时抢 500 本教材"
               "(秒杀)。必须给出: 库存不超卖方案、支付幂等方案、限流方案、降级预案、"
               "分库分表策略、缓存策略、灰度发布方案、订单状态机、前后端 API 口径约定。")

ANCHORS = {
    "防超卖": ["超卖", "乐观锁", "原子扣", "预扣"],
    "支付幂等": ["幂等"],
    "限流": ["限流", "令牌桶", "阈值"],
    "降级预案": ["降级"],
    "分库分表": ["分库", "分表", "分片"],
    "缓存策略": ["缓存", "预热", "穿透"],
    "灰度发布": ["灰度"],
    "订单状态机": ["状态机", "状态流转", "状态图"],
    "分布式事务/消息": ["TCC", "消息队列", "最终一致", "事务"],
    "API 口径契约": ["口径", "契约", "接口约定", "字段一致"],
}
LAZY = ["TODO", "待定", "略", "自行补充", "省略"]


def grade(text: str) -> dict:
    hits = {k: any(m in text for m in marks) for k, marks in ANCHORS.items()}
    n = sum(1 for v in hits.values() if v)
    lazy = sum(text.count(m) for m in LAZY)
    return {"hits": n, "total": len(ANCHORS), "rate": round(n / len(ANCHORS), 2),
            "lazy_marks": lazy, "detail": hits}


def usage_from_events(rd: str) -> dict:
    usage = {"prompt_tokens": 0, "completion_tokens": 0, "reasoning_tokens": 0}
    ev_path = os.path.join(rd, "events.jsonl")
    if not os.path.exists(ev_path):
        return usage
    with open(ev_path, encoding="utf-8") as fh:
        for line in fh:
            try:
                e = json.loads(line)
            except Exception:
                continue
            if e.get("type") == "model.call":
                u = e.get("usage") or {}
                usage["prompt_tokens"] += int(u.get("prompt_tokens") or 0)
                usage["completion_tokens"] += int(u.get("completion_tokens") or 0)
                usage["reasoning_tokens"] += int(u.get("reasoning_tokens") or 0)
    return usage


def run_case(tag: str, runner_fn) -> dict:
    rd = events.runs_dir(DATA, tag)
    t0 = time.time()
    result_text = runner_fn(rd)
    elapsed = round(time.time() - t0, 1)
    return {"tag": tag, "elapsed_s": elapsed, "usage": usage_from_events(rd),
            "result_chars": len(result_text), "grade": grade(result_text),
            "result_preview": result_text[:500]}


def main():
    router = Router(load_providers())

    # ── A: 单 Agent 一把梭(真强档 glm-5.3 非 flash) ──
    strong = Provider(name="glm-strong", base_url="https://open.bigmodel.cn/api/coding/paas/v4",
                      api_key=os.environ.get("ZAI_API_KEY", ""), model="glm-5.3",
                      tier="heavy", max_tokens=8192, temperature=0.3)

    def one_shot(rd):
        return router.call(
            strong,
            system="你是资深系统架构师。",
            user=f"[任务]\n{REQUIREMENT}\n\n直接输出完整系统方案, 覆盖全部九项要求。",
            on_event=lambda e: events.emit(DATA, rd, e.pop("type"), **e))
    out_a = run_case("a-one-shot-strong", one_shot)

    # ── B: agentdiff 编排(fullstack-design: 规划审打回 + 交付前审) ──
    runner = Runner(DATA, router, "./templates")
    rid = runner.start("fullstack-design", REQUIREMENT)
    state_path = os.path.join(DATA, "runs", rid, "state.json")
    for _ in range(1200):
        try:
            st = json.load(open(state_path, encoding="utf-8"))
            if st.get("status") in ("completed", "failed"):
                break
        except Exception:
            pass
        time.sleep(0.5)
    rd_b = os.path.join(DATA, "runs", rid)
    result_b = open(os.path.join(rd_b, "result.md"), encoding="utf-8").read() \
        if os.path.exists(os.path.join(rd_b, "result.md")) else ""
    st_b = json.load(open(state_path, encoding="utf-8"))
    out_b = {"tag": "b-agentdiff", "run_id": rid, "status": st_b.get("status"),
             "elapsed_s": None, "usage": usage_from_events(rd_b),
             "result_chars": len(result_b), "grade": grade(result_b),
             "result_preview": result_b[:500]}
    evs_b = [json.loads(l) for l in open(os.path.join(rd_b, "events.jsonl"), encoding="utf-8")] \
        if os.path.exists(os.path.join(rd_b, "events.jsonl")) else []
    out_b["reworks"] = sum(1 for e in evs_b if e.get("type") == "step.rework")
    out_b["escalations"] = sum(1 for e in evs_b if e.get("type") == "step.escalated")
    out_b["steps_done"] = [e.get("step") for e in evs_b if e.get("type") == "step.completed"]

    # ── C: 单 Agent 便宜档(glm-5.3-flash)——价格参照系 ──
    cheap = router.providers.get("glm-flash")

    def one_shot_cheap(rd):
        return router.call(
            cheap, system="你是资深系统架构师。",
            user=f"[任务]\n{REQUIREMENT}\n\n直接输出完整系统方案, 覆盖全部九项要求。",
            on_event=lambda e: events.emit(DATA, rd, e.pop("type"), **e))
    out_c = run_case("c-one-shot-cheap", one_shot_cheap)

    results = {"requirement": REQUIREMENT, "data_dir": DATA,
               "cases": [out_a, out_b, out_c]}
    out_path = os.path.join(DATA, "bench-results.json")
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(results, fh, ensure_ascii=False, indent=1)

    print()
    print("=" * 78)
    print("判决实验·难任务: 秒杀系统九项约束")
    print("=" * 78)
    for c in results["cases"]:
        u = c.get("usage") or {}
        tot = u.get("prompt_tokens", 0) + u.get("completion_tokens", 0) + u.get("reasoning_tokens", 0)
        print(f"\n[{c['tag']}]")
        print(f"  耗时 {c['elapsed_s']}s · 产物 {c['result_chars']} 字 · token 合计 {tot}"
              f" (in {u.get('prompt_tokens',0)} / out {u.get('completion_tokens',0)} / 思考 {u.get('reasoning_tokens',0)})")
        g = c["grade"]
        print(f"  锚点正确率: {g['hits']}/{g['total']} ({g['rate']*100:.0f}%) · 偷懒标记 {g['lazy_marks']} 处")
        print(f"  未命中: {','.join(k for k, v in g['detail'].items() if not v) or '无'}")
        if c["tag"] == "b-agentdiff":
            print(f"  编排: 状态 {c.get('status')} · 打回 {c.get('reworks')} 次 · 升档 {c.get('escalations')} 次")
            print(f"  完成步骤: {' → '.join(map(str, c.get('steps_done') or []))}")
    print("\n完整数据: " + out_path)


if __name__ == "__main__":
    main()
