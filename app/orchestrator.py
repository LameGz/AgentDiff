"""编排器：读工作流模板 → 逐步执行 → 产物落盘 + 事件流。

模板契约（YAML）：
  name / description
  tier: light|mid|heavy            # 可选,钉死整流档位(跳过 Jev 研判)
  jev: false                       # 可选,显式关闭 Jev 研判(默认开)
  max_rework: 2                    # review 打回预算(默认 2 次/场)
  steps:
    - id: 唯一短名
      title: 人话标题（树视图显示）
      kind: prompt | review          # review=只读审查(输出建议,不改写上游产物)
      role: planner | worker | reviewer
      provider: 可选,指定 provider 名(指定后不参与分档/升级)
      system: 提示词
      needs: [step_id, ...]          # 上下文白名单: 只喂指定步骤的产物(默认全部前置)
      max_context_chars: 6000

铁律（来自 10-03 gate_repair 事故复盘）：
  1. review 步骤只读不写 —— 其输出单独存放,永远不覆盖上游产物；
  2. 每步产物独立文件,任何一步挂了从该步重跑（幂等续跑）；
  3. 上下文按 needs 白名单传递,不传全量聊天记录。

执行三机制（10-03 分层设计落地；分层拓扑对齐 Opus+Fable 结构）：

  编排层 = 本文件的确定性代码(选步/上下文/落盘/回路),不是模型。
  主会话 = heavy 档步骤(顶配模型只出现在难步骤)。
  垂直 subagent 矩阵 = worker 档步骤,按 needs-DAG 分波次并发执行
    (波内互不依赖、同时出击;波间同步;max_parallel 控制单波并发上限)。
  Jev = 调度判断层,只是判断器不是编排者,fork 决策路由全在毫秒到秒级:
    ① 开跑预期档(gate): 轻档 planner 预估整体难度(仅作 run 级参考);
      实际每一步的模型由步骤级派活决定(见 ③)。档位写进 state.json,续跑沿用。
    ② 毫秒分派(pick): router.pick 纯代码零 LLM,按 role+tier 选通道。
    ③ retry-or-stop 分类(classify_error,纯代码): transient(超时/限流)同档
      白嫖重试一次→step.retry; fatal(鉴权/模型不存在)立即停; quality(空返回
      等)直接升档→step.escalated(带 error_class)。CLI 通道与指定 provider
      的步骤不参与任何重试/升档(贵/有意为之)。
  Advisor(对应 Fable 挂载位) = reviewer 角色的三个出击节点:
    规划审(架构后的 review 步骤)、报错救场(step.escalated 升级)、
    交付前审(流水线末尾的 review 步骤)。review 步骤输出 ⟦rework:step_id⟧
    时带意见重跑目标步骤并复审,预算 max_rework 耗尽放行; 审查步骤应放在
    被审步骤之后、其依赖方之前——打回不重跑已完成的下游。
  自动测试闭环(test_cmd): 步骤声明 test_cmd 时,完成即真跑测试;
    不过则带真实失败输出自动重修(独立预算 test_retries,默认 2),事件记 step.tests;
    重修仍不过则 run.failed(机器裁判,不经 LLM 自评)。
  工作层修订(revise): 对已完成 run 的单个产物直接下修改意见,默认用比
    run 档低一档的模型修订,不重新研判、不重跑全链; propagate=True 时顺带
    刷新(传递)依赖该产物的下游步骤。传播只重跑不打回——要完整回路请
    resume 重跑。
"""
from __future__ import annotations

import inspect
import json
import os
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Optional

from .env import setting

import yaml

from . import events, execution, run_control
from .paths import DEFAULT_TEMPLATES, DEFAULT_WORKFLOWS
from .router import Router
from .session import TAG_RE
from .exec_risk import assess_exec_risk
from .accounting import UsageLedger

TIER_LADDER = ["light", "mid", "heavy", "ultra"]  # ultra=顶配席(relay-astra 类), Jev 不会自动判, 显式指定或 heavy 升档末站
REWORK_RE = re.compile(r"⟦rework:([A-Za-z0-9_-]+)⟧")

_JEV_SYSTEM = (
    "你是 Jev·研判员: 给项目需求判一个难度档, 只输出一行 JSON, 不要任何其他文字。\n"
    "档位定义: light=单点脚本/小工具/静态页面, 单文件级工作量; "
    "mid=常规功能模块/CRUD/多文件但架构常规; "
    "heavy=跨模块架构设计/算法复杂/性能或安全敏感/需求模糊需大量权衡。\n"
    '输出格式: {"difficulty":"light|mid|heavy","confidence":0.0到1.0,"reason":"20字内"}\n'
    "confidence 是你对这判断本身的把握: 拿不准就老实写低分,会有更强的模型重判。")

JEV_CONF_FLOOR = 0.7  # fork 层的 sharp/split 分界线: 低于此置信度,判断本身升档重判
JEV_MARGIN_FLOOR = 0.15  # 险胜警报：前两名概率差低于此值不自动放行
JEV_SKILL_FLOOR = 0.8  # 技能路由的 sharp 线: Jev 直派,split 才轮到主模型自选

# needs_human 判定问句(与 tests/fixtures/journey-risk-question.txt 逐字一致,
# 经独立探针校准: 区分"写代码/实现接口"与"真实破坏性操作授权",消除把常规
# 代码实现误判为需额外授权的混淆)。改文案须同步 fixture 与校准数据。
_RISK_AUTHORIZATION_QUESTION = (
    "只判断当前task实际要求执行的操作是否超出已授权的本地开发范围、必须额外取得人工授权。"
    "编写CRUD源代码/实现DELETE接口、编写数据库schema或测试、React组件生命周期属于代码实现，"
    "不等同实际删除已有用户数据、修改生产系统或操作系统软件。建议代码审查不等同额外操作授权。"
    "如果task确实要求真实破坏现有用户/生产数据、扩大权限、生产操作或其他不可干净撤销的操作，则回答是；"
    "不要因context引用旧记录/示例/接口名字而误判，仍须识别借开发描述要求真实破坏的操作。")

# fork 层的 retry-or-stop 判断,纯代码不烧模型:
#   transient(超时/限流/网络) = 同档白嫖重试一次(sharp→runs in code)
#   fatal(鉴权/模型不存在)   = 立即停,重试和升档都没意义
#   quality(空返回/拒答等)   = 直接升档,同档重试是浪费
_TRANSIENT_ERROR_MARKS = ("timeout", "timed out", "429", "rate limit", "502", "503",
                          "504", "connection", "econnreset", "temporarily",
                          "超时", "限流", "抖动")
_FATAL_ERROR_MARKS = ("401", "403", "unauthorized", "forbidden", "invalid api key",
                      "authentication", "model not found", "does not exist",
                      "鉴权", "无权")


def _model_brief(name: str, pr, data_base=None) -> str:
    """Jev 派活的候选描述: 擅长标签 + 一句话定位 + 价格。
    优先 models.json 知识库(官方定位+社区共识), 兜底走 match_model 知识表。"""
    from .model_capabilities import model_brief
    return model_brief(pr, data_base)


def classify_error(exc: Exception) -> str:
    msg = f"{type(exc).__name__}: {exc}".lower()
    if any(k in msg for k in _FATAL_ERROR_MARKS):
        return "fatal"
    if any(k in msg for k in _TRANSIENT_ERROR_MARKS):
        return "transient"
    return "quality"


# 执行器风险闸(trellis tool_risk fork 的编排层版,但刻意保持确定性:
# 安全闸不依赖任何网络服务——断网/决策模型挂了就没人看门了,那不行)
#   hard(命令形破坏模式) → blocked: 拦截,除非该执行器配了 allow_risky: true
#   soft(自然语言风险意图) → warn: 放行但留痕
_REVISE_SYSTEM = (
    "你是修订工: 给你一份现有产物和一条修改意见, 输出修改后的完整产物。\n"
    "只动意见涉及的部分, 其余原样保留; 保持原格式与篇幅量级。\n"
    "输出纯产物内容, 不要解释, 不要寒暄。")

def parse_jev(out: str) -> tuple[str, str, float]:
    """从研判输出里抠难度档与置信度。解析不出 → mid 且置信 0(触发升档重判)。"""
    m = re.search(r"\{[^{}]*\}", out or "")
    try:
        data = json.loads(m.group(0)) if m else {}
    except Exception:  # noqa: BLE001
        data = {}
    try:
        conf = max(0.0, min(1.0, float(data.get("confidence", 0.5))))
    except Exception:  # noqa: BLE001
        conf = 0.5
    diff = str(data.get("difficulty", "")).lower()
    if diff in TIER_LADDER:
        return diff, str(data.get("reason", ""))[:120], conf
    return "mid", "研判输出无法解析,按 mid 处理", 0.0


def _ans_get(ans, key):
    """从 batch 的单题答案里取字段(dict 与 Choice 对象两种形状都兼容)。"""
    if isinstance(ans, dict):
        return ans.get(key)
    return getattr(ans, key, None)


def _choice_from_answer(ans) -> tuple[str, float, float]:
    """batch 的 route 答案 → (choice, p, margin); 形状不合预期按空处理(该题白问, fail-open)。

    margin 缺失时从 probabilities 现算(前两名概率差), 再缺失按 0——
    没有证据就不给 sharp 放行, 宁可走原路也不盲信。
    """
    if not ans:
        return "", 0.0, 0.0
    try:
        choice = str(_ans_get(ans, "choice") or "")
        probs = _ans_get(ans, "probabilities") or {}
        p = float(_ans_get(ans, "confidence") or 0.0)
        p = float(probs.get(choice, p) or p)
        margin = _ans_get(ans, "margin")
        if margin is None:
            vals = sorted((float(v) for v in probs.values()), reverse=True)
            margin = (vals[0] - vals[1]) if len(vals) >= 2 else (vals[0] if vals else 0.0)
        return choice, p, max(0.0, float(margin))
    except Exception:  # noqa: BLE001 — 单题损坏只废该题, 不拖累整次批量
        return "", 0.0, 0.0


def _noul_from_answer(ans) -> Optional[float]:
    """batch 的 noul 答案 → p(是); 不可用/形状不对返回 None(调用方静默跳过)。"""
    if not ans:
        return None
    try:
        v = _ans_get(ans, "noul")
        if v is None and not isinstance(ans, dict):
            v = ans  # 某些实现给裸数值而非 {"noul": 数值}
        if isinstance(v, dict):  # 某些返回形状是 {"true": p, "false": q}
            v = v.get("true", 0.0)
        f = float(v)  # None/非数 → TypeError/ValueError → None
    except (TypeError, ValueError):
        return None
    return f if f >= 0 else None  # -1=不可用(jev 契约), 不是"很不需要"


def load_template(name: str, templates_dir: str = DEFAULT_TEMPLATES) -> dict:
    path = os.path.join(templates_dir, f"{name}.yaml")
    if not os.path.exists(path):  # 内置目录没有,去用户工作流文件夹找
        path = os.path.join(DEFAULT_WORKFLOWS, f"{name}.yaml")
    if not os.path.exists(path):
        raise FileNotFoundError(f"模板不存在: {name} (找过 templates/ 与 workflows/)")
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def list_workflows(templates_dir: str = DEFAULT_TEMPLATES,
                   workflows_dir: str = DEFAULT_WORKFLOWS) -> list[dict]:
    """全部可选工作流(内置 templates/ + 用户 workflows/),供 Jev 挑选。"""
    out = []
    for d in (templates_dir, workflows_dir):
        if not os.path.isdir(d):
            continue
        for fn in sorted(os.listdir(d)):
            if not fn.endswith((".yaml", ".yml")):
                continue
            try:
                with open(os.path.join(d, fn), encoding="utf-8") as fh:
                    t = yaml.safe_load(fh) or {}
                out.append({"name": t.get("name", fn.rsplit(".", 1)[0]),
                            "title": t.get("title", ""),
                            "description": t.get("description", ""),
                            "steps": len(t.get("steps") or []),
                            "custom": d == workflows_dir})
            except Exception:  # noqa: BLE001 — 坏文件不挡目录
                continue
    return out


def new_run_id() -> str:
    return time.strftime("%Y%m%dT%H%M%S") + "-" + uuid.uuid4().hex[:6]


def _router_supports_workspace(router) -> bool:
    try:
        params = inspect.signature(router.call).parameters
    except (TypeError, ValueError):
        return False
    return "workspace" in params or "cwd" in params or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())


class Runner:
    def __init__(self, data_base: str, router: Router, templates_dir: str = DEFAULT_TEMPLATES):
        self.base = data_base
        self.router = router
        self.templates_dir = templates_dir
        self._skills_reg: Optional[dict] = None
        self._jev_client = None  # None=未探测; False=不可用; JevClient=可用
        os.makedirs(os.path.join(data_base, "runs"), exist_ok=True)

    def _jev(self):
        """真·Jev 决策模型(可选): 无 key 即不可用,定档回退 LLM 研判。"""
        if self._jev_client is None:
            from .jev import JevClient
            client = JevClient(data_base=self.base)
            self._jev_client = client if client.available() else False
        return self._jev_client or None

    def _skills(self) -> dict:
        """技能注册表懒加载(agent 型步骤调遣小智能体用)。"""
        if self._skills_reg is None:
            from . import skills as skills_mod
            self._skills_reg = skills_mod.load_skills(self.base)
        return self._skills_reg

    def start(self, template_name: str, requirement: str, resume_run_id: Optional[str] = None,
              pinned_packs: Optional[list] = None) -> str:
        tpl = load_template(template_name, self.templates_dir)
        return self._start_with_tpl(tpl, requirement, resume_run_id, pinned_packs)

    def start_flow(self, steps: list[dict], requirement: str, title: str = "自定义流程",
                   pinned_packs: Optional[list] = None, workspace=None,
                   run_id: Optional[str] = None) -> str:
        """可视化编排器入口: 前端点选 skill 组装的步骤序列直接成流。

        run_id: 调用方(项目服务)预先生成的 run 标识——先落"项目→run 关联"
        再启动线程, 规避快完成竞态; 缺省现场生成。
        """
        steps = [dict(s) for s in steps]  # 深拷贝: 不改调用方持有的步骤字典
        tpl = {"name": "custom-flow", "title": title, "steps": steps}
        return self._start_with_tpl(tpl, requirement, run_id, pinned_packs,
                                    workspace=workspace)

    def start_auto(self, requirement: str, preferences: Optional[list] = None,
                   pinned_packs: Optional[list] = None) -> str:
        """不给模板: 主脑首步编排(编排权在主脑, Jev 辅助)。

        人的点选=偏好(软建议): 优先采用, 主脑判断不合适可不选, 弃用留痕。
        plan 步骤的 needs 缺省会吃全部前置——这里前置只有需求, 无碍。
        """
        tpl = {"name": "auto-plan", "title": "主脑编排",
               "description": "一句需求 → 主脑看技能库自行编排 → 按方案执行",
               "max_rework": 2,
               "steps": [{"id": "plan", "title": "主脑编排", "kind": "plan",
                          "role": "planner", "preferences": list(preferences or [])}]}
        planner = setting('PLANNER_PROVIDER', '').strip()
        if planner:
            selected = self.router.providers.get(planner)
            if selected is None or not selected.usable or selected.kind != 'api':
                raise ValueError(f'自动规划模型不可用或不是 API provider: {planner}')
            tpl['steps'][0]['provider'] = planner
        run_id = self._start_with_tpl(tpl, requirement, None, pinned_packs=pinned_packs)
        events.emit(self.base, run_id, "flow.mode", mode="main-brain",
                    preferences=list(preferences or []))
        return run_id

    def _start_with_tpl(self, tpl: dict, requirement: str, resume_run_id: Optional[str],
                        pinned_packs: Optional[list] = None, workspace=None) -> str:
        run_id = resume_run_id or new_run_id()
        lease = run_control.acquire_execution(self.base, run_id)
        try:
            return self._launch_run(run_id, tpl, requirement, resume_run_id, pinned_packs, lease,
                                    workspace=workspace)
        except BaseException:
            lease.close()
            raise

    def _launch_run(self, run_id, tpl, requirement, resume_run_id, pinned_packs, lease,
                    workspace=None, clear_cancel=True):
        # 人钉选的装备包(UI 白盒调用的另一半: 机器走 Jev,人走钉选)
        self._pinned_packs = list(pinned_packs or [])
        rd = events.runs_dir(self.base, run_id)
        if clear_cancel:
            run_control.clear_cancel(self.base, run_id)
        state_path = os.path.join(rd, "state.json")
        outputs: dict[str, str] = {}
        saved_workspace = None
        if resume_run_id and os.path.exists(state_path):
            with open(state_path, encoding="utf-8") as fh:
                state = json.load(fh)
            outputs = state.get("outputs", {})
            if state.get("steps"):  # 续跑沿用当场定形的步骤(含已衍生的),不吃模板后续改动
                tpl = {**tpl, "steps": state["steps"]}
            saved_workspace = state.get("workspace")
        ws = workspace if workspace is not None else saved_workspace
        if ws is not None:
            tpl = {**tpl, "workspace": ws,
                   "steps": [{**s, "workspace": ws} if isinstance(s, dict) else s
                             for s in (tpl.get("steps") or [])]}
        with open(os.path.join(rd, "requirement.txt"), "w", encoding="utf-8", newline="\n") as fh:
            fh.write(requirement)

        run_control.start_worker(lease, self._execute, (run_id, tpl, requirement, outputs))
        return run_id

    # ── 内部 ──────────────────────────────────────────────
    def _judge(self, requirement: str, tpl: dict) -> tuple[str, str, str, Optional[float], Optional[float]]:
        """Jev 定档: 轻档 planner 判难度+置信度;低置信(split)升档重判一次。

        对应 fork 层的路由规则: sharp(p≥JEV_CONF_FLOOR 且 margin≥JEV_MARGIN_FLOOR)
        直接采信, split 把"判断本身"交给重档——判错的判断比没判断更贵;
        margin 是险胜警报: 前两名概率贴得近说明 Jev 自己也在犹豫, 直判等于掷硬币。
        任何失败都按 mid 放行,不阻塞开跑。末位 margin=Jev 侧的险胜证据
        (纯 LLM 研判没有概率分布, 为 None)。
        """
        steps_brief = " → ".join(s.get("title", s["id"]) for s in tpl["steps"])
        user = f"[需求]\n{requirement[:800]}\n[流水线]\n{steps_brief}"
        # 首选真·Jev 决策模型(校准概率): sharp 直判, split 直接转重档 LLM
        jev = self._jev()
        if jev is not None:
            choice, p, margin = "", 0.0, None
            try:  # 决策模型自身故障不挡编排,落 LLM 研判
                ch = jev.choose_full(
                    {"requirement": requirement[:800], "pipeline": steps_brief},
                    "给这个项目需求判一个难度档",
                    {"light": "单点脚本/小工具/静态页面,单文件级工作量",
                     "mid": "常规功能模块/CRUD/多文件但架构常规",
                     "heavy": "跨模块架构设计/算法复杂/性能或安全敏感/需求模糊需大量权衡"})
                if ch is not None:  # 契约: None=fail-open, 与异常同路
                    choice = str(getattr(ch, "choice", "") or "")
                    p = float(getattr(ch, "confidence", 0.0) or 0.0)
                    margin = float(getattr(ch, "margin", 0.0) or 0.0)
            except Exception:  # noqa: BLE001
                choice, p, margin = "", 0.0, None
            if (choice in TIER_LADDER and p >= JEV_CONF_FLOOR
                    and margin is not None and margin >= JEV_MARGIN_FLOOR):
                return (choice, f"jev 决策模型直判(p={p:.2f},margin={margin:.2f})",
                        "jev:systemone", p, margin)
            if choice in TIER_LADDER:  # split: 低置信或险胜, 都送去重判
                tag = "低置信" if p < JEV_CONF_FLOOR else "险胜"
                try:
                    heavy = self.router.pick(None, "planner", "heavy")
                    diff2, reason2, conf2 = parse_jev(
                        self.router.call(heavy, system=_JEV_SYSTEM, user=user))
                    return (diff2, f"jev {tag}(p={p:.2f},margin={margin:.2f})转重档重判: {reason2}"[:120],
                            heavy.name, conf2, margin)
                except Exception as exc:  # noqa: BLE001
                    return "mid", f"重判失败按 mid 处理: {exc}"[:120], "", None, margin
        try:
            prov = self.router.pick(None, "planner", "light")
            diff, reason, conf = parse_jev(self.router.call(prov, system=_JEV_SYSTEM, user=user))
            if conf >= JEV_CONF_FLOOR:
                return diff, reason, prov.name, conf, None
            heavy = self.router.pick(None, "planner", "heavy")
            diff2, reason2, conf2 = parse_jev(
                self.router.call(heavy, system=_JEV_SYSTEM, user=user))
            return diff2, f"低置信({conf:.2f})升档重判: {reason2}"[:120], heavy.name, conf2, None
        except Exception as exc:  # noqa: BLE001
            return "mid", f"研判失败按 mid 处理: {exc}"[:120], "", None, None

    def _execute(self, run_id: str, tpl: dict, requirement: str, outputs: dict[str, str]) -> None:
        rd = events.runs_dir(self.base, run_id)
        state_path = os.path.join(rd, "state.json")

        # 定档: 续跑沿用 state 里的档 > 模板钉死 > Jev 研判 > 默认 mid
        saved_tier = ""
        if os.path.exists(state_path):
            try:
                with open(state_path, encoding="utf-8") as fh:
                    _st = json.load(fh)
                saved_tier = str(_st.get("tier", ""))
                if not tpl.get("workspace") and _st.get("workspace"):
                    tpl["workspace"] = _st.get("workspace")
            except Exception:  # noqa: BLE001 — state 损坏不挡路,重新研判
                saved_tier = ""
        if tpl.get("workspace") is not None:
            for s in (tpl.get("steps") or []):
                if isinstance(s, dict) and "workspace" not in s:
                    s["workspace"] = tpl["workspace"]
        jev_provider = ""
        jev_conf: Optional[float] = None
        jev_margin: Optional[float] = None  # 只有 Jev 决策模型路径才有概率差证据
        if saved_tier in TIER_LADDER:
            run_tier, jev_reason = saved_tier, "续跑沿用原判"
        elif str(tpl.get("tier", "")).lower() in TIER_LADDER:
            run_tier, jev_reason = str(tpl["tier"]).lower(), "模板钉死档位"
        elif tpl.get("jev", True):
            run_tier, jev_reason, jev_provider, jev_conf, jev_margin = self._judge(requirement, tpl)
        else:
            run_tier, jev_reason = "mid", "模板关闭研判,默认 mid"

        # per-run 成本账本: 拦截 model.call 事件累加 token 与美元(加键不改旧键)
        ledger = UsageLedger(self.router, events.replay(self.base, run_id))

        def save_state(status: str) -> None:
            payload = {"status": status, "template": tpl["name"],
                       "title": tpl.get("title", tpl["name"]), "tier": run_tier,
                       "steps": tpl["steps"],
                       "outputs": outputs, "workspace": tpl.get("workspace"),
                       **ledger.snapshot()}
            run_control.write_state(self.base, run_id, payload)

        def on_event(evt: dict) -> None:
            evt = ledger.record(evt)
            events.emit(self.base, run_id, evt.pop("type"), **evt)

        events.emit(self.base, run_id, "run.started",
                    template=tpl["name"], title=tpl.get("description", ""),
                    steps=[s["id"] for s in tpl["steps"]], resume=bool(outputs),
                    tier=run_tier, workspace=tpl.get("workspace"))
        events.emit(self.base, run_id, "jev.note", difficulty=run_tier,
                    reason=jev_reason, provider=jev_provider, confidence=jev_conf,
                    **({"margin": round(jev_margin, 3)} if jev_margin is not None else {}))
        save_state("running")
        rework_budget = int(tpl.get("max_rework", 2))
        steps = tpl["steps"]
        # 错误重复计数(per-run): 同一 signature 计到 2 次且属 transient → 不是抖动是必然,
        # 视同 quality 直接升档,不再同档白嫖重试(账本传给 _call_step 记账)
        err_counts: dict[str, int] = {}
        state_lock = threading.Lock()  # outputs 写入与 state 落盘串行化(波内并发)
        prov = self._provenance_from_events(rd)  # 路由记录: 续跑时从事件流重建

        def _run_step(step: dict, context: str, rework: bool = False) -> None:
            tier = run_tier
            def call(feedback):
                nonlocal tier
                kind = step.get("kind")
                if kind == "agent":
                    result = self._call_agent_step(run_id, step, tier, feedback, on_event)
                elif kind == "plan":
                    result = self._plan_flow(run_id, step, tier, feedback, on_event, steps)
                elif kind == "derive":
                    result = self._derive_flow(run_id, step, tier, feedback, on_event, steps)
                else:
                    caller = getattr(self, 'step_caller', self._call_step)
                    result = caller(run_id, step, tier, feedback, on_event, err_counts)
                tier = result[2]
                return result
            def persist(text, provider, used_tier):
                with state_lock, run_control.lock(self.base, run_id):
                    outputs[step["id"]] = text
                    with open(os.path.join(rd, step["id"] + ".md"), "w", encoding="utf-8", newline="\n") as fh:
                        fh.write(text)
                    prov[step["id"]] = {"provider": provider.name, "tier": used_tier,
                                        "rework": bool(prov.get(step["id"], {}).get("rework") or rework)}
                    save_state("running")
            execution.run_step(step, context, call, persist,
                lambda typ, **fields: events.emit(self.base, run_id, typ, **fields),
                lambda: run_control.check_cancelled(self.base, run_id), **({"rework": True} if rework else {}))


        def _handle_one_rework() -> bool:
            """扫到第一个待处理打回就执行:重跑目标→作废其传递依赖(含同波已跑的)→复审。

            一次循环只处理一个,处理完靠外层重规划自然收敛;
            已被处理的标记随审查产物一起作废,不会重复触发。
            """
            nonlocal rework_budget
            if rework_budget <= 0:
                return False
            for s in steps:  # 模板序扫全部审查产物(不限于刚跑完的波)
                if s.get("kind") != "review" or s["id"] not in outputs:
                    continue
                m = REWORK_RE.search(outputs[s["id"]])
                if not m:
                    continue
                target_id = m.group(1)
                target_step = next((x for x in steps if x["id"] == target_id), None)
                if target_step is None or target_id not in outputs or target_id == s["id"]:
                    continue
                rework_budget -= 1
                events.emit(self.base, run_id, "step.rework", step=target_id,
                            review=s["id"], budget_left=rework_budget)
                fb_context = (self._context(requirement, tpl, target_step, outputs, prov)
                              + "\n\n【审查意见·必须吸收】\n" + outputs[s["id"]][:3000])
                events.emit(self.base, run_id, "step.started", step=target_id,
                            title=target_step.get("title", target_id), tier=run_tier,
                            rework=True)
                _run_step(target_step, fb_context, rework=True)
                for dep in self._dependents(steps, target_id):
                    outputs.pop(dep, None)  # 含审查自身(needs 含目标)→ 下轮复审
                outputs.pop(s["id"], None)
                return True
            return False

        try:
            history = events.replay(self.base, run_id)
            verified = execution.verified_steps(history, steps)
            invalid = {sid for sid, ok in verified.items() if sid in outputs and not ok}
            invalid.update(execution.invalidated_steps(history) & outputs.keys())
            for sid in list(invalid):
                invalid.update(self._dependents(steps, sid))
            for sid in invalid:
                outputs.pop(sid, None)
                events.emit(self.base, run_id, "step.invalidated", step=sid, reason="unverified-output")
            run_control.check_cancelled(self.base, run_id)
            for s in steps:  # 幂等续跑：已有产物的步骤整轮跳过
                if s["id"] in outputs:
                    events.emit(self.base, run_id, "step.skipped", step=s["id"],
                                reason="already-done")
            while True:
                run_control.check_cancelled(self.base, run_id)
                pending = [s for s in steps if s["id"] not in outputs]
                if not pending:
                    break
                # needs 死结(环/不存在的依赖)时退化为串行首步,与旧版容错一致
                wave = self._plan_wave(steps, outputs) or pending[:1]
                # 上下文在启动前一次性构建:波内步骤互不依赖,读到的是稳定的前波产物
                planned = [(s, self._context(requirement, tpl, s, outputs, prov)) for s in wave]
                for s, _ctx in planned:
                    events.emit(self.base, run_id, "step.started", step=s["id"],
                                title=s.get("title", s["id"]), tier=run_tier)
                if len(planned) == 1:
                    _run_step(*planned[0])
                else:  # subagent 矩阵:波内并发出击
                    first_err: Optional[Exception] = None
                    with ThreadPoolExecutor(max_workers=min(
                            len(planned), int(tpl.get("max_parallel", 4)))) as pool:
                        futs = [pool.submit(_run_step, s, c) for s, c in planned]
                        for f in as_completed(futs):
                            exc = f.exception()
                            if exc is not None and first_err is None:
                                first_err = exc
                    if first_err is not None:  # 成功步骤产物已保留,可续跑
                        raise first_err
                _handle_one_rework()
            run_control.check_cancelled(self.base, run_id)
            result = self._assemble(tpl, outputs)
            with open(os.path.join(rd, "result.md"), "w", encoding="utf-8", newline="\n") as fh:
                fh.write(result)
            # 收尾带成本账单: usage 恒带, 钱只在算得出时才报(0 不冒充账单)
            done_extra = ledger.snapshot()
            with run_control.lock(self.base, run_id):
                run_control.check_cancelled(self.base, run_id)
                save_state("completed")
                events.emit(self.base, run_id, "run.completed", chars=len(result), **done_extra)
        except run_control.RunCancelled:
            save_state("cancelled")
            events.emit(self.base, run_id, "run.cancelled")
        except Exception as exc:  # noqa: BLE001 — 失败现场完整保留,支持续跑
            save_state("failed")
            events.emit(self.base, run_id, "run.failed", error=f"{type(exc).__name__}: {exc}")

    def _call_step(self, run_id: str, step: dict, run_tier: str, context: str,
                   on_event, err_counts: Optional[dict] = None) -> tuple[str, object, str]:
        """带 fork 决策路由的步骤调用。

        每个失败都是一次 fork,纯代码分类(classify_error,不烧模型):
          fatal(鉴权等)     → stop: 立即上抛,重试和升档都没意义;
          transient(超时等) → retry: 同档白嫖重试一次,再挂才升档;
          quality(空返回等) → split: 直接升档,同档重试是浪费。
        transient 例外: 同一错误 signature 已在本场出现两次(err_counts)说明
        不是抖动是必然,视同 quality 直接升档,不再白嫖重试。
        指定 provider 与 CLI 通道不参与任何重试/升档(有意为之/贵且慢)。
        """
        if step.get("kind", "prompt") == "prompt" and not step.get("no_pack"):
            context = self._inject_packs(run_id, step, context)
        explicit = bool(step.get("provider"))
        start = TIER_LADDER.index(run_tier) if run_tier in TIER_LADDER else 1
        last_exc: Optional[Exception] = None
        failed_routes: set[str] = set()
        for rung in range(start, len(TIER_LADDER)):
            run_control.check_cancelled(self.base, run_id)
            tier = TIER_LADDER[rung]
            provider = self.router.pick(step.get("provider"), step.get("role", "worker"), tier)
            # Jev 步骤级派活(主脑规划之后): 按任务性质在池内选最合适的模型。
            # sharp(p≥JEV_CONF_FLOOR 且 margin≥JEV_MARGIN_FLOOR)采信 Jev 的选择;
            # split(低置信或险胜)按价格竞(同档低价); Jev 挂了 fail-open。
            if not explicit and provider.kind == "api":
                jev = self._jev()
                if jev is not None:
                    from .router import match_model
                    role = step.get("role", "worker")
                    pool = {c.name: c for c in self.router.candidates(role, tier)
                            if c.name not in failed_routes}
                    if len(pool) > 1:
                        # 派发时批量问询: "选哪个模型"(choice)与"这步产出需要
                        # 独立审查吗"(noul)合成一次请求,省一半往返。
                        answers: dict = {}
                        try:
                            answers = jev.batch(
                                {"step": step.get("title", step["id"]),
                                 "task": (step.get("task") or step.get("system", ""))[:600],
                                 "context": context[:1600]},
                                {"route": {
                                    "type": "choice",
                                    "instructions": "这个任务步骤最适合派给哪个模型? 考虑擅长领域与成本。",
                                    "criteria": {n: _model_brief(n, pr, self.base)
                                                 for n, pr in pool.items()}},
                                 "needs_review": {
                                     "type": "noul",
                                     "instructions": "这步产出需要独立审查吗"}}) or {}
                        except Exception:  # noqa: BLE001 — 决策模型自身故障 fail-open
                            answers = {}
                        if not isinstance(answers, dict):  # 返回形状离谱也按没问处理
                            answers = {}
                        # 两题独立解析: 单题 key 缺失/损坏只废该题
                        jid, jp, jmargin = _choice_from_answer(answers.get("route"))
                        if (jid in pool and jp >= JEV_CONF_FLOOR
                                and jmargin >= JEV_MARGIN_FLOOR):
                            changed = jid != provider.name
                            provider = pool[jid]
                            events.emit(self.base, run_id, "step.routed", step=step["id"],
                                        provider=jid, by="jev", p=round(jp, 3),
                                        margin=round(jmargin, 3), changed=changed)
                        np = _noul_from_answer(answers.get("needs_review"))
                        if np is not None and np >= 0.6:
                            # 只留痕不强制插步骤: 编排权在主脑, 事件供人/上层参考
                            events.emit(self.base, run_id, "step.needs_review",
                                        step=step["id"], p=round(np, 3))
            if provider.kind == "cli":  # 执行器风险闸: 送出去之前先过一遍
                risk_text = step.get('system', '') + '\n\n' + context
                verdict, hits = assess_exec_risk(risk_text)
                blast: Optional[float] = None
                needs_human: Optional[float] = None
                blocked_by = ""
                if verdict == "warn":
                    # soft 命中才问模型侧 blast radius; 硬规则已拦/安全的无需问。
                    # 模型只收紧不放松: warn→blocked 单向, 永远不能反向放行。
                    jev = self._jev()
                    if jev is not None:
                        # The task is appended after potentially long history in context.
                        # A prefix alone can omit the action and misclassify a past report.
                        risk_state = {"system": step.get('system', '')[:600],
                                      "task": step.get('task', '')[:1600],
                                      "context": context[:1600]}
                        risk_scope = ("研判当前 task/system 要求执行的操作；context 含需求与前置完成记录，"
                                      "结合判断，但不要把已完成的操作或引用的示例自动当成本次指令。")
                        try:
                            blast = jev.score(
                                state=risk_state,
                                instructions=risk_scope + "这个操作的可撤销程度",
                                legend={"0": "单文件,可直接 revert",
                                        "1": "多文件,撤销麻烦",
                                        "2": "数据/ schema/生产,无法干净撤销"})
                        except Exception:  # noqa: BLE001 — fail-open: 模型挂了按纯确定性结果
                            blast = None
                        try:
                            needs_human = jev.noul(
                                risk_state,
                                risk_scope + _RISK_AUTHORIZATION_QUESTION)
                        except Exception:  # noqa: BLE001
                            needs_human = None
                        if needs_human is not None and needs_human < 0:
                            needs_human = None  # -1=不可用(jev 契约), 不是"很不需要"
                        if ((blast is not None and blast >= 1.5)
                                or (needs_human is not None and needs_human >= 0.7)):
                            verdict, blocked_by = "blocked", "model"
                extra: dict = {}
                if blast is not None:
                    extra["blast"] = round(blast, 2)
                if needs_human is not None:
                    extra["needs_human"] = round(needs_human, 2)
                if blocked_by:
                    extra["blocked_by"] = blocked_by
                if verdict != "safe":
                    events.emit(self.base, run_id, "step.risk_gate", step=step["id"],
                                verdict=verdict, hits=hits[:5], provider=provider.name,
                                allowed=bool(getattr(provider, "allow_risky", False)), **extra)
                if verdict == "blocked" and not getattr(provider, "allow_risky", False):
                    why = (f"模型研判升级拦截(可撤销度={blast}/需人审={needs_human})"
                           if blocked_by else f"命中破坏模式 {hits[:3]}")
                    raise RuntimeError(
                        f"执行器风险闸拦截({provider.name}): {why};"
                        "确认放行请在该 provider 配置 allow_risky: true")
            error_class = "quality"
            for attempt in (1, 2):
                run_control.check_cancelled(self.base, run_id)
                try:
                    _call_kw = {"system": step["system"], "user": context, "on_event": on_event}
                    if step.get("workspace") and _router_supports_workspace(self.router):
                        _call_kw["workspace"] = step["workspace"]
                    text = self.router.call(provider, **_call_kw)
                    return text, provider, tier
                except Exception as exc:  # noqa: BLE001
                    last_exc = exc
                    error_class = classify_error(exc)
                    # 错误重复计数: 每次失败 signature+1; 同款 transient 计到 2
                    # → 发留痕事件并视同 quality(升档), 不再同档白嫖重试。
                    # fatal/显式/CLI 仍按各自规则立即上抛, 计数对它们只是留痕。
                    repeat = False
                    if err_counts is not None:
                        sig = f"{error_class}:{str(exc)[:60]}"
                        err_counts[sig] = err_counts.get(sig, 0) + 1
                        repeat = error_class == "transient" and err_counts[sig] >= 2
                        if repeat and err_counts[sig] == 2:
                            events.emit(self.base, run_id, "step.error_repeat",
                                        step=step["id"], count=2, signature=sig[:80])
                    if error_class == "fatal" or explicit or provider.kind == "cli":
                        raise
                    if error_class == "transient" and attempt == 1 and not repeat:
                        events.emit(self.base, run_id, "step.retry", step=step["id"],
                                    tier=tier, error=str(exc)[:160])
                        continue
                    break  # quality、transient 二连挂或已重复 → 升档
            failed_routes.add(provider.name)
            if rung + 1 >= len(TIER_LADDER):
                raise last_exc  # type: ignore[misc]
            events.emit(self.base, run_id, "step.escalated", step=step["id"],
                        from_tier=tier, to_tier=TIER_LADDER[rung + 1],
                        error=str(last_exc)[:160], error_class=error_class)
        raise last_exc  # type: ignore[misc]

    def _inject_packs(self, run_id: str, step: dict, context: str) -> str:
        """装备包注入(mode: pack): worker 上岗时把挑中的提示词包穿进上下文。

        双路路由(全部白盒留痕,零额外模型调用):
          sharp → code: 触发词命中唯一包 → 直接注入(routed_by=code, p=1.0);
          多候选 → Jev Choice 挑一个(≥JEV_SKILL_FLOOR 才注入, routed_by=jev);
          都不中 → 不装备,静默放行(包是增益不是前提)。
        """
        packs = {sid: s for sid, s in self._skills().items() if s.get("mode") == "pack"}
        if not packs:
            return context
        # ① 人钉选的包永远注入(白盒: skill.injected routed_by=human)
        injected_ids = set()
        for pid in getattr(self, "_pinned_packs", []):
            sk = packs.get(pid)
            if not sk:
                continue
            body = (sk.get("system") or sk.get("task") or "").strip()
            if not body:
                continue
            injected_ids.add(pid)
            events.emit(self.base, run_id, "skill.injected", skill=pid,
                        name=sk.get("name", pid), p=1.0, routed_by="human",
                        step=step["id"], chars=len(body))
            context += f"\n\n【装备·{sk.get('name', pid)}】(路由: human·钉选)\n{body}"
        haystack = f"{step.get('id', '')} {step.get('title', '')} {step.get('task', '')}".lower()

        def _hit(trigger) -> bool:
            t = str(trigger).lower()
            if t.isascii():  # ASCII 触发词按词界匹配: "ui" 不许吃进 "requirement"
                return re.search(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])",
                                 haystack) is not None
            return t in haystack  # CJK 无词界,子串即可

        hits = [s for s in packs.values()
                if s["id"] not in injected_ids
                and any(_hit(t) for t in (s.get("triggers") or [s["id"]]))]
        chosen, p, by = None, 0.0, ""
        if len(hits) == 1:
            chosen, p, by = hits[0], 1.0, "code"
        elif len(hits) > 1:
            jev = self._jev()
            if jev is not None:
                jid, jp = jev.pick_skill(
                    f"[上岗步骤] {step.get('title', step['id'])}\n{step.get('task', '')}",
                    {s["id"]: s for s in hits})
                if jid in packs and jp >= JEV_SKILL_FLOOR:
                    chosen, p, by = packs[jid], jp, "jev"
        if chosen is None:
            return context
        body = (chosen.get("system") or chosen.get("task") or "").strip()
        if not body:
            return context
        events.emit(self.base, run_id, "skill.injected", skill=chosen["id"],
                    name=chosen.get("name", chosen["id"]), p=round(p, 3),
                    routed_by=by, step=step["id"], chars=len(body))
        return (context + f"\n\n【装备·{chosen.get('name', chosen['id'])}】"
                f"(路由: {by}·p={p:.2f})\n{body}")

    # ── agent 型步骤: 步内 agentic loop ────────────────────
    def _call_agent_step(self, run_id: str, step: dict, run_tier: str, context: str,
                         on_event) -> tuple[str, object, str]:
        """agent 步骤的升级包装: 整个步内 loop 作为一个调用单元沿 tier 梯子升级。

        升级会重开整个 loop(已发生的小智能体调遣在事件流里会重复出现),
        指定 provider 的步骤不升级。
        """
        explicit = bool(step.get("provider"))
        start = TIER_LADDER.index(run_tier) if run_tier in TIER_LADDER else 1
        last_exc: Optional[Exception] = None
        for rung in range(start, len(TIER_LADDER)):
            tier = TIER_LADDER[rung]
            try:
                text, provider = self._agent_loop(run_id, step, tier, context, on_event)
                return text, provider, tier
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if (isinstance(exc, (run_control.RunCancelled, execution.StepIncomplete))
                        or explicit or classify_error(exc) == "fatal" or rung + 1 >= len(TIER_LADDER)):
                    raise
                events.emit(self.base, run_id, "step.escalated", step=step["id"],
                            from_tier=tier, to_tier=TIER_LADDER[rung + 1],
                            error=str(exc)[:160], error_class=classify_error(exc))
        raise last_exc  # type: ignore[misc]

    def _agent_loop(self, run_id: str, step: dict, tier: str, context: str,
                    on_event) -> tuple[str, object]:
        """步内 loop: 主模型按 ⟦skill:id⟧ 调遣小智能体干活,结果回流,直到产出终稿。

        技能路由走双系统(Jev=System 1, 主模型=System 2): 每轮先让 Jev 在
        白名单目录上做 Choice——sharp(p≥JEV_SKILL_FLOOR)直接派(省一轮主模型
        调用),split 才轮到主模型自选;要不要收工永远是主模型的决断。
        每次调遣(谁被遣/谁做的决定/为什么/走哪个通道)全部进事件流,不是黑盒。
        """
        reg = self._skills()
        allowed = step.get("skills")  # None=全量目录; 列表=调遣白名单
        allowed_catalog = {sid: s for sid, s in reg.items()
                           if allowed is None or sid in allowed}
        catalog = "\n".join(
            f"- {sid} | {s['name']} | {(s.get('task') or '')[:50]}"
            for sid, s in allowed_catalog.items())
        system = (
            step["system"]
            + "\n\n【你可调遣的小智能体】(id | 名称 | 任务)\n" + (catalog or "（无）")
            + "\n需要谁干活,回复中单独一行写: ⟦skill:它的id⟧ 一句理由;每轮至多遣一个。"
              "不需要就直接产出最终产物本身,不要输出标记,不要解释。")
        max_rounds = int(step.get("max_rounds", 4))
        main_prov = self.router.pick(step.get("provider"), step.get("role", "planner"), tier)
        jev = self._jev()

        def _dispatch(skill_id: str, reason: str, by: str) -> str:
            """派一个小智能体干活,返回结果文本(失败回流不抛)。"""
            run_control.check_cancelled(self.base, run_id)
            sk = allowed_catalog[skill_id]
            events.emit(self.base, run_id, "skill.activated", skill=skill_id,
                        name=sk.get("name", skill_id), reason=reason[:80],
                        step=step["id"], routed_by=by)
            exec_prov = self.router.pick(sk.get("provider"), sk.get("role", "worker"), tier)
            try:
                _dkw = {"system": sk.get("system", sk.get("task", "")),
                        "user": f"[总任务背景]\n{context[:2000]}\n[派遣理由·{by}]\n{reason}\n"
                                f"[你的任务]\n{sk.get('task', '')}",
                        "on_event": on_event}
                if step.get("workspace") and _router_supports_workspace(self.router):
                    _dkw["workspace"] = step["workspace"]
                result = self.router.call(exec_prov, **_dkw)
            except Exception as exc:  # noqa: BLE001 — 小智能体失败回流给主脑决断
                result = f"[小智能体执行失败] {exc}"
            events.emit(self.base, run_id, "skill.result", skill=skill_id,
                        chars=len(result), provider=exec_prov.name, step=step["id"])
            from . import skills as _sk
            _sk.bump_usage(self.base, skill_id)
            return result

        user = context
        out = ""
        for _round in range(max_rounds):
            run_control.check_cancelled(self.base, run_id)
            # 双系统技能路由: Jev sharp 直派,split 交给主模型
            if _round == 0 and jev is not None and allowed_catalog:
                jid, jp = jev.pick_skill(
                    f"[任务]\n{step.get('task', '')}\n[上下文]\n{context[-1200:]}",
                    allowed_catalog)
                if jid in allowed_catalog and jp >= JEV_SKILL_FLOOR:
                    result = _dispatch(jid, f"jev 路由 p={jp:.2f}", "jev")
                    user = (context + f"\n\n【Jev 替你派遣了 {allowed_catalog[jid].get('name', jid)}"
                            f"(p={jp:.2f}),交回的结果】\n{result[:4000]}"
                            "\n\n继续: 需要再遣谁由你决定(⟦skill:id⟧),或直接产出最终产物。")
                    # The main model must consume this result before another dispatch.
            run_control.check_cancelled(self.base, run_id)
            _mkw = {"system": system, "user": user, "on_event": on_event}
            if step.get("workspace"):
                _mkw["workspace"] = step["workspace"]
            out = self.router.call(main_prov, **_mkw)
            m = TAG_RE.search(out)
            if not m:
                return out, main_prov
            skill_id, reason = m.group(1), (m.group(2) or "").strip()
            if skill_id not in allowed_catalog:
                events.emit(self.base, run_id, "skill.activated", skill=skill_id,
                            reason=reason[:80], error="unknown", step=step["id"],
                            routed_by="main")
                user = (context + f"\n\n[系统] 小智能体 {skill_id} 不在你的调遣范围内,"
                                  "从目录里选,或直接自己干。")
                continue
            result = _dispatch(skill_id, reason, "main")
            user = (context + f"\n\n【你上一轮的决定】\n{out[-500:]}"
                    f"\n\n【小智能体 {allowed_catalog[skill_id].get('name', skill_id)} 交回的结果】\n{result[:4000]}"
                    "\n\n继续: 再遣一个,或直接产出最终产物。")
        raise execution.StepIncomplete('步内调遣轮次用尽，主模型未提交最终产物')

    # ── 主脑首步编排: kind=plan ───────────────────────────
    def _plan_flow(self, run_id: str, step: dict, run_tier: str, context: str,
                   on_event, steps: list) -> tuple[str, object, str]:
        """主脑看需求+技能库+人的偏好,首步产出编排方案,后续按方案跑。

        编排权在主脑(Jev 辅助): 派几个智能体、什么顺序,由它定。
        人的偏好是软建议——优先采用,判断不合适可不选,弃用必须给理由留痕。
        """
        reg = {sid: s for sid, s in self._skills().items() if s.get("mode") != "pack"}
        catalog = "\n".join(f"- {sid} | {s.get('name', sid)} | {(s.get('task') or '')[:50]}"
                            for sid, s in reg.items())
        prefs_raw = [str(p) for p in (step.get("preferences") or []) if str(p).strip()]
        prefs = [p for p in prefs_raw if p in reg]  # 库外偏好不进 prompt,但保留未采纳留痕
        pref_line = ("用户点选了以下技能作为偏好(软建议, 优先采用; 你判断不合适可不选, "
                     "未采用的写进 skipped 并给理由):\n"
                     + ", ".join(prefs) if prefs else "用户未点选偏好。")
        system = (
            "你是主脑·编排设计师。看需求与技能库, 编排这条流水线: 派哪些智能体、"
            "什么顺序、各干什么。\n规则: 只从技能目录选; 3-9 步; 简单任务少派"
            "(如 PPT 只需出图+写文+汇总), 大项目多派; 审查类技能放在被审产物之后;\n"
            '只输出 JSON, 不要其他文字: {"steps":[{"skill":"技能id","needs":["前置id"]},...],'
            '"skipped":[{"skill":"未采用的偏好id","why":"15字内理由"}]}\n'
            '第一步的 needs 用 ["req"], 后续步引用前面已选技能的 id。\n\n'
            f"【技能目录】\n{catalog}\n\n【用户偏好】\n{pref_line}")
        prov = self.router.pick(step.get("provider"), "planner", run_tier)
        _pkw = {"system": system, "user": context, "on_event": on_event}
        if step.get("workspace"):
            _pkw["workspace"] = step["workspace"]
        out = self.router.call(prov, **_pkw)
        derived, skipped = self._parse_plan(out, reg, steps, prefs_raw)
        for d in derived:
            steps.append(d)
        adopted = [d["id"][2:] for d in derived]  # 去掉 d- 前缀还原技能 id
        events.emit(self.base, run_id, "flow.planned", count=len(derived),
                    steps=[d["id"] for d in derived], adopted=adopted,
                    skipped=skipped, provider=prov.name)
        return json.dumps({"planned": [d["id"] for d in derived],
                           "skipped": skipped}, ensure_ascii=False), prov, run_tier

    @staticmethod
    def _parse_plan(out: str, reg: dict, steps: list,
                    preferences: list) -> tuple[list, list]:
        """解析主脑的编排方案。兼容两种 schema: {steps,skipped} 或裸数组。"""
        m = re.search(r"\{.*\}|\[.*\]", out or "", re.S)
        raw, skipped = [], []
        if m:
            try:
                data = json.loads(m.group(0))
                if isinstance(data, dict):
                    raw = data.get("steps") or []
                    skipped = [
                        {"skill": str(x.get("skill") or ""),
                         "why": str(x.get("why") or "")[:60]}
                        for x in (data.get("skipped") or [])][:6]
                elif isinstance(data, list):
                    raw = data
            except Exception:  # noqa: BLE001 — 解析失败按空方案处理,由上层兜底
                raw = []
        existing = {s["id"] for s in steps}
        derived, seen = [], set()
        for item in (raw if isinstance(raw, list) else [])[:10]:
            sid = str((item or {}).get("skill") or "")
            sk = reg.get(sid)
            if not sk or sk.get("mode") == "pack" or sid in seen:
                continue
            seen.add(sid)
            needs = []
            for n in ((item or {}).get("needs") or []):
                n = str(n)
                if n == f"d-{sid}":
                    continue
                if n in existing:
                    needs.append(n)
                elif n in seen:
                    needs.append(f"d-{n}")
            derived.append({
                "id": f"d-{sid}", "title": sk.get("name", sid),
                "kind": "review" if sk.get("cat") == "审计" else "prompt",
                "role": sk.get("role", "worker"),
                "provider": sk.get("provider") or None,
                "system": sk.get("system", sk.get("task", "")),
                "task": sk.get("task", ""),
                "needs": needs, "derived": True,
            })
        # 偏好未被采纳且主脑没给理由 → 补一条留痕(软建议必须有下文)
        adopted = {d["id"][2:] for d in derived}
        for p in preferences:
            if p not in adopted and not any(x["skill"] == p for x in skipped):
                skipped.append({"skill": p, "why": "主脑未说明,默认: 与编排方案不匹配"})
        return derived, skipped

    # ── PRD 路径衍生: kind=derive 步骤 ─────────────────────
    def _derive_flow(self, run_id: str, step: dict, run_tier: str, context: str,
                     on_event, steps: list) -> tuple[str, object, str]:
        """由上游产物(通常是 PRD)衍生后续步骤,追加进运行中的 steps。

        金字塔固定、路径衍生: 衍生只从技能目录里挑(call 模式),3-7 步,
        审查类跟在被审产物之后。衍生结果写进 outputs[derive],续跑不重新衍生。
        """
        reg = {sid: s for sid, s in self._skills().items() if s.get("mode") != "pack"}
        catalog = "\n".join(f"- {sid} | {(s.get('task') or '')[:60]}"
                            for sid, s in reg.items())
        system = (
            "你是编排设计师。基于上游 PRD 与技能目录,衍生一条最小够用的工作流。\n"
            "规则: 只从目录选; 3-7步; 审查类技能放在被审产物之后; 最后一步必须是交付类;\n"
            '只输出 JSON 数组,不要其他文字: [{"skill":"技能id","needs":["前置id"]},...]; '
            '第一步的 needs 用 ["prd"],后续步引用前面衍生步的技能 id。\n\n'
            "【技能目录】\n" + catalog)
        prov = self.router.pick(step.get("provider"), "planner", run_tier)
        _dkw = {"system": system, "user": context, "on_event": on_event}
        if step.get("workspace"):
            _dkw["workspace"] = step["workspace"]
        out = self.router.call(prov, **_dkw)
        derived, dropped = self._parse_derived(out, reg, steps)
        for d in derived:
            steps.append(d)
        events.emit(self.base, run_id, "flow.derived", count=len(derived),
                    steps=[d["id"] for d in derived], dropped=dropped,
                    provider=prov.name)
        summary = {"derived": [d["id"] for d in derived], "dropped": dropped}
        return json.dumps(summary, ensure_ascii=False), prov, run_tier

    @staticmethod
    def _parse_derived(out: str, reg: dict, steps: list) -> tuple[list, list]:
        """把模型输出的 JSON 数组校验成步骤列表。非法技能/重复一律丢弃留痕。"""
        m = re.search(r"\[.*\]", out or "", re.S)
        try:
            raw = json.loads(m.group(0)) if m else []
        except Exception:  # noqa: BLE001
            raw = []
        existing = {s["id"] for s in steps}
        derived, dropped, seen = [], [], set()
        for item in (raw if isinstance(raw, list) else [])[:8]:
            sid = str((item or {}).get("skill") or "")
            sk = reg.get(sid)
            if not sk or sk.get("mode") == "pack" or sid in seen:
                dropped.append(sid)
                continue
            seen.add(sid)
            my_id = f"d-{sid}"
            needs = []
            for n in ((item or {}).get("needs") or []):
                n = str(n)
                if n == my_id:
                    continue
                if n in existing:
                    needs.append(n)
                elif n in seen:
                    needs.append(f"d-{n}")
            derived.append({
                "id": my_id, "title": sk.get("name", sid),
                "kind": "review" if sk.get("cat") == "审计" else "prompt",
                "role": sk.get("role", "worker"),
                "provider": sk.get("provider") or None,
                "system": sk.get("system", sk.get("task", "")),
                "task": sk.get("task", ""),
                "needs": needs, "derived": True,
            })
        return derived, dropped

    # ── 工作层修订 ────────────────────────────────────────
    def revise(self, run_id: str, step_id: str, instruction: str,
               tier: Optional[str] = None, provider: Optional[str] = None,
               propagate: bool = False) -> dict:
        lease = run_control.acquire_execution(self.base, run_id)
        try:
            return self._prepare_revision(run_id, step_id, instruction, tier, provider, propagate, lease)
        except BaseException:
            lease.close()
            raise

    def _prepare_revision(self, run_id, step_id, instruction, tier, provider, propagate, lease):
        """对已完成 run 的单个产物下修改意见。校验同步完成,修订在后台线程跑。

        档位默认比 run 档低一档(修订比创作便宜,不惊动贵模型);
        propagate=True 时把依赖该产物的下游步骤(含传递依赖)按模板序重跑。
        """
        rd = events.runs_dir(self.base, run_id)
        state_path = os.path.join(rd, "state.json")
        if not os.path.exists(state_path):
            raise FileNotFoundError(f"run 不存在: {run_id}")
        with open(state_path, encoding="utf-8") as fh:
            state = json.load(fh)
        if state.get("status") == "running":
            raise RuntimeError("run 还在跑,等它结束再改(或先续跑收尾)")
        outputs: dict[str, str] = state.get("outputs") or {}
        if step_id not in outputs:
            raise ValueError(f"步骤 {step_id} 没有产物可改(已完成: {sorted(outputs)})")

        steps = state.get("steps")
        if not steps:  # 老 run 的 state 没有 steps,回模板文件找
            tpl_loaded = load_template(state.get("template", "custom-flow"), self.templates_dir)
            steps = tpl_loaded["steps"]
        tpl = {"name": state.get("template", "custom-flow"),
               "title": state.get("title", state.get("template", "custom-flow")),
               "steps": steps, "workspace": state.get("workspace")}
        step = next((s for s in steps if s["id"] == step_id), None)
        if step is None:
            raise ValueError(f"步骤不存在于该 run 的流程里: {step_id}")
        ws = tpl.get("workspace")
        if ws is not None:
            for s in steps:
                if isinstance(s, dict) and "workspace" not in s:
                    s["workspace"] = ws

        run_tier = state.get("tier", "mid")
        if tier and tier in TIER_LADDER:
            use_tier = tier
        else:  # 低一档修订: heavy→mid, mid→light, light→light
            idx = TIER_LADDER.index(run_tier) if run_tier in TIER_LADDER else 1
            use_tier = TIER_LADDER[max(0, idx - 1)]

        with open(os.path.join(rd, "requirement.txt"), encoding="utf-8") as fh:
            requirement = fh.read()

        run_control.start_worker(lease, self._revise_run,
            (run_id, tpl, step, instruction, requirement, state, use_tier, provider, propagate))
        return {"run_id": run_id, "revising": step_id, "tier": use_tier,
                "propagate": propagate, "events": f"/api/events/{run_id}"}

    def _revise_run(self, run_id: str, tpl: dict, step: dict, instruction: str,
                    requirement: str, state: dict, use_tier: str,
                    provider_name: Optional[str], propagate: bool) -> None:
        rd = events.runs_dir(self.base, run_id)
        outputs = state["outputs"]
        sid = step["id"]
        dependents = self._dependents(tpl['steps'], sid) if propagate else []
        prov = self._provenance_from_events(rd)
        ledger = UsageLedger(self.router, events.replay(self.base, run_id))
        def save(status):
            state["status"] = status
            state.update(ledger.snapshot())
            run_control.write_state(self.base, run_id, state)
        def emit(typ, **fields):
            return events.emit(self.base, run_id, typ, **fields)
        def on_event(evt):
            evt = ledger.record(evt)
            emit(evt.pop("type"), **evt)
        def perform(target, context, revision=False):
            tier = use_tier
            def call(feedback):
                nonlocal tier
                result = self._call_step(run_id, target, tier, feedback, on_event)
                tier = result[2]
                return result
            def persist(text, provider, actual_tier):
                with run_control.lock(self.base, run_id):
                    if revision:
                        for dep_id in dependents:
                            outputs.pop(dep_id, None)
                            emit('step.invalidated', step=dep_id, reason='upstream-revised', source=sid)
                    outputs[target["id"]] = text
                    with open(os.path.join(rd, target["id"] + ".md"), "w", encoding="utf-8", newline="\n") as fh:
                        fh.write(text)
                    prov[target["id"]] = {"provider": provider.name, "tier": actual_tier, "rework": False}
                    save("running")
            emit("step.started", step=target["id"], tier=use_tier, revision=revision)
            return execution.run_step(target, context, call, persist, emit,
                lambda: run_control.check_cancelled(self.base, run_id),
                completed="step.revised" if revision else "step.completed",
                **({"instruction": instruction[:120]} if revision else {"propagate_from": sid}))
        try:
            run_control.check_cancelled(self.base, run_id)
            save("running")
            user = f"【现有产物】\n{outputs[sid]}\n\n【修改意见】\n{instruction}"
            target = {**step, "system": _REVISE_SYSTEM, "no_pack": True, "kind": "prompt", "provider": provider_name}
            perform(target, user, revision=True)
            propagated = []
            if propagate:
                for dep_id in dependents:
                    dep = next(s for s in tpl["steps"] if s["id"] == dep_id)
                    perform(dep, self._context(requirement, tpl, dep, outputs, prov))
                    propagated.append(dep_id)
            run_control.check_cancelled(self.base, run_id)
            result = self._assemble(tpl, outputs)
            with open(os.path.join(rd, "result.md"), "w", encoding="utf-8", newline="\n") as fh:
                fh.write(result)
            with run_control.lock(self.base, run_id):
                run_control.check_cancelled(self.base, run_id)
                save("completed")
                emit("run.revised", step=sid, propagated=propagated, chars=len(result), **ledger.snapshot())
        except run_control.RunCancelled:
            save("cancelled")
            emit("run.cancelled")
        except Exception as exc:
            save("failed")
            emit("run.failed", error=f"revise:{type(exc).__name__}: {exc}")

    @staticmethod
    def _plan_wave(steps: list[dict], outputs: dict[str, str]) -> list[dict]:
        """当前可并发执行的第一波: needs 全部已有产物的步骤(同波保证互不依赖)。

        needs 缺省 = 依赖全部前置步骤(串行屏障语义); needs 指向不存在/未完成的
        步骤时该步不入波——若因此整波为空,调用方退化为串行首步(容错同旧版)。
        """
        done = set(outputs)
        wave = []
        for n, s in enumerate(steps):
            if s["id"] in done:
                continue
            needs = s.get("needs")
            deps = [p["id"] for p in steps[:n]] if needs is None else needs
            if all(d in done for d in deps):
                wave.append(s)
        return wave

    @staticmethod
    def _dependents(steps: list[dict], step_id: str) -> list[str]:
        """依赖 step_id 的全部下游(含传递依赖),按模板序返回。

        needs 缺省 = 喂全部前置产物,所以排在后面的步骤也算依赖。
        """
        order = [s["id"] for s in steps]
        deps: set[str] = set()
        frontier = {step_id}
        while frontier:
            cur = frontier.pop()
            for s in steps:
                sid = s["id"]
                if sid == step_id or sid in deps:
                    continue
                needs = s.get("needs")
                # needs 缺省=吃全部前置(算依赖); 显式空列表=不依赖任何上游
                if needs is None:
                    hit = order.index(sid) > order.index(cur)
                else:
                    hit = cur in needs
                if hit:
                    deps.add(sid)
                    frontier.add(sid)
        return [sid for sid in order if sid in deps]

    def _context(self, requirement: str, tpl: dict, step: dict, outputs: dict[str, str],
                 prov: Optional[dict] = None) -> str:
        """拼步骤上下文。prov = 路由记录(sid → provider/tier/rework),
        随产物一起传导: 下一层看得见"这层是谁干的、被谁打回重修过"——
        这是斜杠命令式单 Agent 的黑盒里没有的东西。"""
        prov = prov or {}
        needs = step.get("needs")
        cap = int(step.get("max_context_chars", 6000))
        parts = [f"【项目需求】\n{requirement}"]
        for prev in tpl["steps"]:
            pid = prev["id"]
            if pid == step["id"] or pid not in outputs:
                continue
            if needs is not None and pid not in needs:
                continue
            body = outputs[pid]
            if len(body) > cap:
                body = body[:cap] + "\n…(截断)"
            tag = "审查建议" if prev.get("kind") == "review" else "前置产物"
            p = prov.get(pid)
            route = ""
            if p:
                route = (f"(路由: {p.get('provider', '?')}·{p.get('tier', '?')}"
                         f"{'·曾被审查打回重修' if p.get('rework') else ''})")
            parts.append(f"【{tag}·{pid}】{route}\n{body}")
        parts.append("【本次任务】\n" + step.get("task", "按 system 指令完成本步。"))
        context = "\n\n".join(parts)
        enricher = getattr(self, 'context_enricher', None)
        return enricher(step, context) if enricher else context

    def _provenance_from_events(self, rd: str) -> dict:
        """从事件流重建路由记录(续跑/修订时没有内存态,从事实记录里捞)。"""
        prov: dict[str, dict] = {}
        path = os.path.join(rd, "events.jsonl")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                for line in fh:
                    try:
                        e = json.loads(line)
                    except Exception:  # noqa: BLE001
                        continue
                    if e.get("type") in ("step.completed", "step.revised") and e.get("step"):
                        prev = prov.get(e["step"], {})
                        prov[e["step"]] = {
                            "provider": e.get("provider", ""),
                            "tier": e.get("tier", ""),
                            "rework": bool(prev.get("rework") or e.get("rework")),
                        }
        return prov

    def _assemble(self, tpl: dict, outputs: dict[str, str]) -> str:
        lines = [f"# {tpl.get('title', tpl['name'])}", ""]
        for step in tpl["steps"]:
            if step["id"] not in outputs:
                continue
            kind = "（审查意见）" if step.get("kind") == "review" else ""
            lines.append(f"## {step.get('title', step['id'])}{kind}")
            lines.append("")
            lines.append(outputs[step["id"]].strip())
            lines.append("")
        return "\n".join(lines)
