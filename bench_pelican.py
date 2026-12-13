# -*- coding: utf-8 -*-
"""判决实验 v3: 鹈鹕骑自行车 —— A(glm-5.3 一把梭) vs B(agentdiff 编排) vs C(glm-5.3-flash 一把梭)。

同一道题: "创建一个 HTML, 内容是 SVG 绘制一个鹈鹕骑自行车的 2D 动画"。
采集: 耗时 / tokens / 美元成本 / 机器评分(结构完整+动画机制) / 产物 HTML。
视觉判决(鹈鹕像不像/自行车对不对/动画动不动)由截图后人工/评审完成, 不在本脚本。
"""
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, ".")
from app import events, skills  # noqa: E402
from app.router import Router, load_providers  # noqa: E402

DATA = os.path.abspath("./data/bench-pelican-" + time.strftime("%Y%m%dT%H%M%S"))
os.makedirs(DATA, exist_ok=True)

# 判决实验 v2 的教训: 台架技能库为空时主脑无东西可派(planned 只有 plan 步)。
# 给编排组一个真实场景的技能库: 干活的 worker + 审计的 reviewer。
SKILLS_FOR_BENCH = [
    {"id": "svg-anim", "name": "SVG 动画工程师", "cat": "前端", "role": "worker", "mode": "call",
     "task": "手写自包含 HTML: 用纯 SVG 矢量画角色与道具, SMIL/CSS 做真实动画。",
     "system": "你是资深 SVG 动画工程师。只用代码画: 角色用 path/ellipse 组合出可辨识的形体, "
               "动画用 <animateTransform>/<animate> 或 CSS @keyframes 让轮子转、腿踩、整体前进。"
               "直接输出完整 HTML, 不要解释。"},
    {"id": "html-audit", "name": "HTML 审计员", "cat": "审计", "role": "reviewer", "mode": "call",
     "task": "只读审查 HTML 产物: 结构完整/动画真实/形体可辨识, 输出问题清单。",
     "system": "你是只读审计员。审查给定 HTML: DOCTYPE/svg/动画标签是否齐, "
               "动画是否真的会动(有 duration/repeat), 形体是否可辨识。输出最多5条问题与修改建议, 不重写。"},
]

REQUIREMENT = ("创建一个 HTML 文件，内容是用 SVG 绘制的鹈鹕骑自行车的 2D 动画。"
               "要求：单个自包含 HTML；鹈鹕和自行车都用 SVG 矢量画出（不是照片不是 emoji）；"
               "有真实的骑行动画（车轮转动、鹈鹕踩踏/车身前进等，用 SMIL 或 CSS 动画）；2D 风格。")

# 机器评分项(视觉项另行判决)
RUBRIC = {
    "html完整": ["<!DOCTYPE", "<html"],
    "svg矢量": ["<svg"],
    "动画机制": ["<animate", "animateTransform", "@keyframes", "animation:"],
    "轮子圆": ["<circle", "<ellipse"],
    "自包含": ["</html>"],
}
PRICES = {"glm-deep": (0.6, 2.2, 0.0), "glm-flash": (0.06, 0.22, 0.0)}


def grade(text: str) -> dict:
    low = text.lower()
    hits = {k: any(m.lower() in low for m in marks) for k, marks in RUBRIC.items()}
    return {"hits": sum(1 for v in hits.values() if v), "total": len(RUBRIC), "detail": hits}


def extract_html(text: str) -> str:
    """剥掉 markdown 围栏取完整 HTML; 取不到就原样返回。"""
    m = re.search(r"```(?:html)?\s*(<!DOCTYPE.*)```", text, re.S | re.I)
    if m:
        return m.group(1).strip()
    m = re.search(r"(<!DOCTYPE.*)", text, re.S | re.I)
    return m.group(1).strip() if m else text.strip()


def collect(on_event):
    """闭包采集 usage。"""
    bag = {"prompt_tokens": 0, "completion_tokens": 0, "reasoning_tokens": 0}

    def handler(e: dict):
        if e.get("type") == "model.call":
            u = e.get("usage") or {}
            bag["prompt_tokens"] += int(u.get("prompt_tokens") or 0)
            bag["completion_tokens"] += int(u.get("completion_tokens") or 0)
            bag["reasoning_tokens"] += int(u.get("reasoning_tokens") or 0)
        on_event(e)
    return bag, handler


def cost_of(name: str, usage: dict) -> float:
    pin, pout, pcache = PRICES.get(name, (0, 0, 0))
    return round((usage["prompt_tokens"] * pin + usage["completion_tokens"] * pout
                  + usage["reasoning_tokens"] * 0) / 1e6, 4)


def one_shot(router, prov_name: str, rd: str) -> tuple[str, dict]:
    prov = router.providers[prov_name]
    bag, handler = collect(lambda e: events.emit(DATA, rd, e.pop("type"), **e))
    t0 = time.time()
    text = router.call(
        prov,
        system="你是资深前端工程师, 擅长手写 SVG 矢量动画。直接输出完整 HTML, 不要解释。",
        user=f"[需求]\n{REQUIREMENT}\n\n直接输出完整 HTML 代码。",
        on_event=handler)
    elapsed = round(time.time() - t0, 1)
    return text, {"elapsed_s": elapsed, "usage": bag, "cost_usd": cost_of(prov_name, bag)}


def usage_from_events(rd: str) -> dict:
    usage = {"prompt_tokens": 0, "completion_tokens": 0, "reasoning_tokens": 0}
    with open(os.path.join(rd, "events.jsonl"), encoding="utf-8") as fh:
        for line in fh:
            try:
                e = json.loads(line)
            except Exception:
                continue
            if e.get("type") == "model.call":
                u = e.get("usage") or {}
                for k in usage:
                    usage[k] += int(u.get(k) or 0)
    return usage


def run_b(router: Router) -> dict:
    """B 组: 走服务 API(第五场复盘要求——测试必须过真实产品路径, 不许进程内抄近道)。

    流程: 健康检查(挂了就自起 run.py) → 唤醒 web 页面 → POST /api/run →
    轮询事件流到收口 → 取 result。成本直接吃 v1.3 契约的 run.completed.cost_usd。
    """
    import urllib.request
    import webbrowser
    base = "http://127.0.0.1:18096"

    def _get(path: str):
        with urllib.request.urlopen(base + path, timeout=10) as r:
            return json.loads(r.read().decode())

    # 1) 服务不在就自起(加载 secrets.env 的 key)
    try:
        _get("/api/health")
    except Exception:
        subprocess.Popen([sys.executable, "run.py", "--no-browser"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(60):
            try:
                _get("/api/health")
                break
            except Exception:
                time.sleep(0.5)
    # 2) 唤醒 web 页面(客户端形式: 让人能在 LIVE PANEL 上看直播)
    try:
        webbrowser.open(base + "/")
    except Exception:
        pass
    # 3) 发起编排(主脑自动编排, 服务端技能库=真实库)
    req = urllib.request.Request(
        base + "/api/run",
        data=json.dumps({"requirement": REQUIREMENT, "packs": []}).encode(),
        headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        rid = json.loads(r.read().decode())["run_id"]
    t0 = time.time()
    # 4) 轮询事件流到收口
    evts: list = []
    for _ in range(1200):
        evts = _get(f"/api/events/{rid}/all").get("events", [])
        if any(e.get("type") in ("run.completed", "run.failed") for e in evts):
            break
        time.sleep(1)
    elapsed = round(time.time() - t0, 1)
    # 5) 取结果
    try:
        with urllib.request.urlopen(f"{base}/api/runs/{rid}/result", timeout=10) as r:
            result_b = r.read().decode()
    except Exception:
        result_b = ""
    html_b = extract_html(result_b)
    outp = os.path.join(".", "data", "runs", rid, "output.html")
    open(outp, "w", encoding="utf-8", newline="\n").write(html_b)
    usage = usage_from_events(os.path.join(".", "data", "runs", rid))
    done = [e for e in evts if e.get("type") == "run.completed"]
    cost = done[0].get("cost_usd") if done and done[0].get("cost_usd") else \
        round(cost_of("glm-deep", usage) + cost_of("glm-flash", usage), 4)
    status = "completed" if done else "failed"
    return {"tag": "B·agentdiff编排(走服务)", "run_id": rid, "elapsed_s": elapsed,
            "usage": usage, "cost_usd": cost,
            "chars": len(html_b), "grade": grade(html_b), "status": status,
            "dir": os.path.join(".", "data", "runs", rid)}


def run_a2(router: Router, rd: str, expert: str) -> tuple[str, dict]:
    """A' 组: glm-5.3 一把梭 + 同款专家提示(隔离"提示"变量的贡献)。"""
    prov = router.providers["glm-deep"]
    bag, handler = collect(lambda e: events.emit(DATA, rd, e.pop("type"), **e))
    t0 = time.time()
    text = router.call(prov, system=expert + "\n\n直接输出完整 HTML, 不要解释。",
                       user=f"[需求]\n{REQUIREMENT}", on_event=handler)
    return text, {"elapsed_s": round(time.time() - t0, 1), "usage": bag,
                  "cost_usd": cost_of("glm-deep", bag)}


def run_b_heavy(router: Router) -> dict:
    """B1.5: glm-5.3(heavy) + 编排 + 专家注入——真正的"同模型单干 vs 编排"公平局。

    与 B1 同流程同技能库, 唯一变量: worker/审计锁定 heavy 档(强档 5.3 而非 flash)。
    对应 A'(5.3 裸奔+同款提示): 两边模型与提示完全一致, 只差"有没有编排骨架与审计回路"。
    """
    data2 = os.path.join(DATA, "bheavy")
    os.makedirs(data2, exist_ok=True)
    # 把服务库那张活的专家卡原样种进台架库(同一张 4000 字 Awwwards 卡)
    expert = open(os.path.join("docs", "bench", "pelican", "expert-prompt.md"),
                  encoding="utf-8").read().split("\n\n", 1)[1]
    skills.save_skills(data2, {"svg-anim": {
        "id": "svg-anim", "name": "UI/UX 首席设计(Awwwards)", "cat": "前端",
        "role": "worker", "mode": "call", "provider": None,
        "task": "按需求设计并写出顶级前端作品(构图/动效/排版/微交互), 直接产出完整 HTML。",
        "system": expert}})
    from app.orchestrator import Runner
    # heavy 公平局(台架侧合法改动): light 池换上 glm-deep——
    # 编排照常走 start_auto(Jev 判 light 照样留痕), 但 worker/审计落到 5.3,
    # 与 A'(5.3 裸奔+同款提示)形成同模型对照。
    router.providers["glm-flash"].model = "glm-5.3"
    router.providers["glm-flash"].price_in = 0.6
    router.providers["glm-flash"].price_out = 2.2
    runner = Runner(data2, router, "./templates")
    t0 = time.time()
    rid = runner.start_auto(REQUIREMENT)
    state_path = os.path.join(data2, "runs", rid, "state.json")
    for _ in range(1800):  # 强档慢, 至多 15 分钟
        try:
            st = json.load(open(state_path, encoding="utf-8"))
            if st.get("status") in ("completed", "failed"):
                break
        except Exception:
            pass
        time.sleep(1)
    elapsed = round(time.time() - t0, 1)
    rd = os.path.join(data2, "runs", rid)
    result = ""
    p = os.path.join(rd, "result.md")
    if os.path.exists(p):
        result = open(p, encoding="utf-8").read()
    html = extract_html(result)
    open(os.path.join(rd, "output.html"), "w", encoding="utf-8", newline="\n").write(html)
    usage = usage_from_events(rd)
    st = json.load(open(state_path, encoding="utf-8"))
    return {"tag": "B1.5·glm-5.3编排+专家注入", "run_id": rid, "elapsed_s": elapsed,
            "usage": usage, "cost_usd": round(cost_of("glm-deep", usage), 4),
            "chars": len(html), "grade": grade(html), "status": st.get("status"),
            "tier": st.get("tier"), "dir": rd}


def run_b2(router: Router) -> dict:
    from app.orchestrator import Runner
    """B2 组: 同样编排(派活/依赖/审计), 但技能是通用无专家版——隔离"编排骨架"的贡献。"""
    data2 = os.path.join(DATA, "b2lib")
    os.makedirs(data2, exist_ok=True)
    skills.save_skills(data2, {s["id"]: s for s in SKILLS_GENERIC})
    runner = Runner(data2, router, "./templates")
    t0 = time.time()
    rid = runner.start_auto(REQUIREMENT)
    state_path = os.path.join(data2, "runs", rid, "state.json")
    for _ in range(1200):
        try:
            st = json.load(open(state_path, encoding="utf-8"))
            if st.get("status") in ("completed", "failed"):
                break
        except Exception:
            pass
        time.sleep(0.5)
    elapsed = round(time.time() - t0, 1)
    rd = os.path.join(data2, "runs", rid)
    result = ""
    p = os.path.join(rd, "result.md")
    if os.path.exists(p):
        result = open(p, encoding="utf-8").read()
    html = extract_html(result)
    open(os.path.join(rd, "output.html"), "w", encoding="utf-8", newline="\n").write(html)
    usage = usage_from_events(rd)
    st = json.load(open(state_path, encoding="utf-8"))
    return {"tag": "B2·编排无专家技能", "run_id": rid, "elapsed_s": elapsed,
            "usage": usage, "cost_usd": round(cost_of("glm-deep", usage)
                                              + cost_of("glm-flash", usage), 4),
            "chars": len(html), "grade": grade(html), "status": st.get("status"),
            "dir": rd}


# B2 的通用技能: 刻意无任何 SVG/动画/设计专家知识——只有"写代码"和"检查"
SKILLS_GENERIC = [
    {"id": "coder", "name": "编码工人", "cat": "自定义", "role": "worker", "mode": "call",
     "task": "按需求写出要求的代码文件, 直接输出完整内容。",
     "system": "你是程序员。按需求写代码, 直接输出完整文件内容, 不要解释。"},
    {"id": "checker", "name": "通用检查员", "cat": "审计", "role": "reviewer", "mode": "call",
     "task": "检查产物的完整性与需求符合度, 输出问题清单。",
     "system": "你是只读检查员。核对产物是否满足需求原文的每一条, 输出最多5条问题, 不重写。"},
]


def main():
    global DATA
    router = Router(load_providers())
    # b-only 模式: 只重跑 B 组(复用最近一场台架目录的 A/C 结果)
    if len(sys.argv) > 1 and sys.argv[1] == "b":
        import glob
        # 只认带 verdict.json 的目录(import 时常量初始化会 mkdir 一个新的空目录)
        cand = [d for d in sorted(glob.glob(os.path.abspath("./data/bench-pelican-*")))
                if os.path.exists(os.path.join(d, "verdict.json"))]
        DATA = cand[-1]
    # 已知坑(判决实验实测): glm-5.3 系混合推理会把 max_tokens 全烧在思考上(空返回)
    # → 产出类任务关思考; flash 档 max_tokens 4096 写不完一个 SVG 页, 提到与 A 同预算 8192。
    # 只动台架副本, 不改仓库 config。
    router.providers["glm-deep"].extra = {"thinking": {"type": "disabled"}}
    router.providers["glm-flash"].extra = {"thinking": {"type": "disabled"}}
    router.providers["glm-flash"].max_tokens = 8192
    # 本机 opencode 对 deepseek-v4-flash 未认证(rc=1 空返回)——环境问题非架构问题,
    # 台架禁用 CLI 执行器(usable 是只读属性, 直接清 cmd), 让 light 池回落 glm-flash。
    for _p in router.providers.values():
        if _p.kind == "cli":
            _p.cmd = ""
    results = {}
    arm = sys.argv[1] if len(sys.argv) > 1 else ""
    b_only = arm == "b"
    if arm in ("a2", "b2", "pel"):
        import glob
        # 对照臂落回最近一场带 verdict.json 的台架目录, 保证五臂同册
        cand = [d for d in sorted(glob.glob(os.path.abspath("./data/bench-pelican-*")))
                if os.path.exists(os.path.join(d, "verdict.json"))]
        DATA = cand[-1]
    if arm == "pel":
        # 通用对照臂: python bench_pelican.py pel <名字> <system提示> <模型名>
        # 后续所有新测试统一落在这场台架目录(按需求方指定)
        import glob
        cand = [d for d in sorted(glob.glob(os.path.abspath("./data/bench-pelican-*")))
                if os.path.exists(os.path.join(d, "verdict.json"))]
        DATA = cand[-1]
        vpath = os.path.join(DATA, "verdict.json")
        results = json.load(open(vpath, encoding="utf-8")) if os.path.exists(vpath) else {}
        name, sysprompt, model = sys.argv[2], sys.argv[3], sys.argv[4]
        prov = router.providers[model]
        bag, handler = collect(lambda e: events.emit(DATA, f"pel-{name}", e.pop("type"), **e))
        t0 = time.time()
        text = router.call(prov, system=sysprompt,
                           user=f"[需求]\n{REQUIREMENT}\n\n直接输出完整 HTML 代码。", on_event=handler)
        html = extract_html(text)
        rd = os.path.join(DATA, "runs", f"pel-{name}")
        open(os.path.join(rd, "output.html"), "w", encoding="utf-8", newline="\n").write(html)
        results[name] = {"tag": name, "model": model, "elapsed_s": round(time.time() - t0, 1),
                         "usage": bag, "cost_usd": cost_of(model, bag), "chars": len(html),
                         "grade": grade(html), "dir": rd}
        json.dump(results, open(vpath, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        print(json.dumps(results[name], ensure_ascii=False, indent=2))
        print("DATA:", DATA)
        return
    if arm == "a2":
        vpath = os.path.join(DATA, "verdict.json")
        if os.path.exists(vpath):
            results = json.load(open(vpath, encoding="utf-8"))
        expert = open(os.path.join("docs", "bench", "pelican", "expert-prompt.md"),
                      encoding="utf-8").read().split("\n\n", 1)[1]  # 去掉资产行
        rd = events.runs_dir(DATA, "a2-glm53-expert")
        text, meta = run_a2(router, rd, expert)
        html = extract_html(text)
        open(os.path.join(rd, "output.html"), "w", encoding="utf-8", newline="\n").write(html)
        results["A2"] = {"tag": "A'·5.3一把梭+专家提示", **meta, "chars": len(html),
                         "grade": grade(html), "dir": rd}
        json.dump(results, open(os.path.join(DATA, "verdict.json"), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=2)
        print(json.dumps(results["A2"], ensure_ascii=False, indent=2))
        print("DATA:", DATA)
        return
    if arm == "bheavy":
        import glob
        cand = [d for d in sorted(glob.glob(os.path.abspath("./data/bench-pelican-*")))
                if os.path.exists(os.path.join(d, "verdict.json"))]
        DATA = cand[-1]
        vpath = os.path.join(DATA, "verdict.json")
        if os.path.exists(vpath):
            results = json.load(open(vpath, encoding="utf-8"))
        results["B1.5"] = run_b_heavy(router)
        json.dump(results, open(vpath, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        print(json.dumps(results["B1.5"], ensure_ascii=False, indent=2, default=str))
        print("DATA:", DATA)
        return
    if arm == "b2":
        vpath = os.path.join(DATA, "verdict.json")
        if os.path.exists(vpath):
            results = json.load(open(vpath, encoding="utf-8"))
        results["B2"] = run_b2(router)
        json.dump(results, open(os.path.join(DATA, "verdict.json"), "w", encoding="utf-8"),
                  ensure_ascii=False, indent=2)
        print(json.dumps(results["B2"], ensure_ascii=False, indent=2))
        print("DATA:", DATA)
        return
    if b_only:
        vpath = os.path.join(DATA, "verdict.json")
        results = json.load(open(vpath, encoding="utf-8"))
        results["B"] = run_b(router)  # 走服务, 用服务端真实技能库
        json.dump(results, open(vpath, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        print(json.dumps(results["B"], ensure_ascii=False, indent=2, default=str))
        print("DATA:", DATA)
        return

    # ── A: glm-5.3 一把梭 ──
    rd = events.runs_dir(DATA, "a-glm53-oneshot")
    text, meta = one_shot(router, "glm-deep", rd)
    html = extract_html(text)
    open(os.path.join(rd, "output.html"), "w", encoding="utf-8", newline="\n").write(html)
    results["A"] = {"tag": "A·glm-5.3一把梭", **meta, "chars": len(html),
                    "grade": grade(html), "dir": rd}

    # ── C: glm-5.3-flash 一把梭 ──
    rd = events.runs_dir(DATA, "c-flash-oneshot")
    text, meta = one_shot(router, "glm-flash", rd)
    html = extract_html(text)
    open(os.path.join(rd, "output.html"), "w", encoding="utf-8", newline="\n").write(html)
    results["C"] = {"tag": "C·flash一把梭", **meta, "chars": len(html),
                    "grade": grade(html), "dir": rd}

    # ── B: agentdiff 编排(主脑自动编排, 种子技能库) ──
    skills.save_skills(DATA, {s["id"]: s for s in SKILLS_FOR_BENCH})
    results["B"] = run_b(router)

    out = os.path.join(DATA, "verdict.json")
    json.dump(results, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(json.dumps({k: {kk: vv for kk, vv in v.items() if kk != "dir"} for k, v in results.items()},
                     ensure_ascii=False, indent=2))
    print("DATA:", DATA)


if __name__ == "__main__":
    main()
