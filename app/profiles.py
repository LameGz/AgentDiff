"""模型家族档案层: 每个模型家族一份声明式档案, 集中管理"这家怎么发 thinking /
reasoning_effort 钳不钳 / 私有参数放哪"。

为什么要有这层(hermes-agent 同款解法): thinking/私有参数的处理原先散落在
router.py 三处——anthropic 两条调用路径各一份 budget 硬编码(chat() 与
_call_anthropic()), openai 兼容路径裸透传 provider.extra——每接一家新模型都得
去 router 里再打一个 if 补丁。档案化之后, 接新家族 = 往 FAMILIES 加一条声明,
router 代码一行不动。

匹配规则: family_for(模型名) 按小写 substring 扫 FAMILIES(顺序即优先级, 首个
命中生效); 空元组 match 不参与匹配(按模型名认不出中转站/未知家族), 统一落
DEFAULT_FAMILY——兜底档案什么都不注入, 与档案层上线前的历史行为完全一致。

各家族的 notes 是现网实测烧过 token / 吃过 400 换来的踩坑记录, 别删。
"""
from __future__ import annotations

import copy
from dataclasses import dataclass

# thinking 字段的六种策略(档案只声明"怎么做", 不写"怎么做"的代码):
#   disabled       发 {"thinking": {"type": "disabled"}} —— 明确关思考
#   omit           整个键不发 —— 强制思考模型发 disabled 会 400, 省略好过死
#   enabled_budget 发 {"thinking": {"type": "enabled", "budget_tokens": N}} —— 旧式预算制
#   between_tools  发 {"thinking": {"type": "between_tools"}} —— 工具间隙思考
#   adaptive       发 {"thinking": {"type": "adaptive"}} —— 服务端自适应思考
#   passthrough    档案不掺和 —— 交给 provider.extra 透传(config 给什么发什么)


@dataclass(frozen=True)
class FamilyProfile:
    name: str                      # 家族名(如 zhipu-glm / anthropic / deepseek / kimi-coding / openrouter)
    match: tuple[str, ...]         # 模型名 substring 匹配(小写); 空元组=默认兜底档案(不参与自动匹配)
    thinking: str = "passthrough"  # disabled | omit | enabled_budget | between_tools | adaptive | passthrough
    extra_body: bool = False       # True=thinking/推理配置进 extra_body(OpenRouter式); False=顶层 kwargs(Kimi/智谱式)
    effort_clamp: tuple = ()       # 允许的 reasoning_effort 档位; 空=不钳制
    notes: str = ""


# 顺序即优先级, 首个 match 命中生效——具体的在前, 收尾的 "claude-" 大前缀在后,
# 否则 legacy 会把 opus/sonnet-5/adaptive 全截走。
FAMILIES: tuple[FamilyProfile, ...] = (
    FamilyProfile(
        name="zhipu-glm",
        match=("glm",),
        thinking="passthrough",
        extra_body=False,
        notes="智谱混合推理走 provider.extra 的 thinking.type 开关, 现网 config.yaml 已显式兜 "
              "{type:disabled}(第五场实测: 混合推理把 max_tokens 全烧在思考上=正文空返回)。"
              "passthrough=config 给什么发什么, 档案层不二次注入, 现网行为零变化。",
    ),
    FamilyProfile(
        name="deepseek-v4-pro",
        match=("deepseek-v4",),
        thinking="disabled",
        extra_body=False,
        notes="实测 v4-pro 推理器会把 max_tokens 全烧在思考上(8192 思考 0 正文, config.yaml "
              "同款踩坑记录)。档案声明 disabled: config 没显式给 extra 的新通道也自动兜上, "
              "不再要求每条 provider 手抄一遍 extra:{thinking:{type:disabled}}。",
    ),
    FamilyProfile(
        name="anthropic-opus",
        match=("claude-opus",),
        thinking="omit",
        extra_body=False,
        notes="opus 是强制思考模型: 发 {type:disabled} 直接 400, 整个 thinking 键不发、让服务端"
              "按自家默认思考——省略好过死。",
    ),
    FamilyProfile(
        name="anthropic-sonnet-5-5",
        match=("claude-sonnet-5",),
        thinking="between_tools",
        extra_body=False,
        notes="sonnet 5.5 起 thinking.type 换 between_tools 语义(工具间隙思考), 旧式 "
              "enabled+budget_tokens 不再是这代的正确开法。",
    ),
    FamilyProfile(
        name="anthropic-adaptive",
        match=("claude-4-6", "claude-4.6"),
        thinking="adaptive",
        extra_body=False,
        notes="4.6 代起服务端自适应思考, 只声明 type=adaptive, 预算交给服务端定; "
              "排在这代具体名后面、claude- 大前缀前面, 否则被 legacy 截走。",
    ),
    FamilyProfile(
        name="anthropic-legacy",
        match=("claude-",),
        thinking="enabled_budget",
        extra_body=False,
        notes="旧式预算制: effort(high/medium/low)→budget_tokens(8k/4k/1k), 即 router 原有 "
              "ANTHROPIC_THINKING_BUDGET 映射; thinking 开启时与 temperature 互斥。",
    ),
    FamilyProfile(
        name="kimi-coding",
        match=("kimi",),
        thinking="passthrough",
        extra_body=False,
        notes="kimi coding 端点的 thinking 与 reasoning_effort 互斥, 二选一——档案层两个都不主动发, "
              "要开思考在 provider.extra 里自己给, 避免两个都下发互相顶掉。",
    ),
    FamilyProfile(
        name="openrouter",
        match=(),          # 中转站按模型名认不出(同一模型名背后上游任意), 不参与自动匹配
        thinking="passthrough",
        extra_body=True,
        notes="OpenRouter 式档案留档供显式引用: thinking/推理配置包进 extra_body 下发。"
              "因为按模型名无法判定一单走没走中转站, 未知模型统一落 DEFAULT(顶层透传)。",
    ),
)

DEFAULT_FAMILY = FamilyProfile(
    name="default",
    match=(),                      # 空元组=不参与 substring 匹配, 只作 family_for 的最终兜底
    thinking="passthrough",
    extra_body=False,
    notes="未知家族: 什么都不注入, provider.extra 原样顶层透传——与档案层上线前的历史行为一致。",
)


def family_for(model: str) -> FamilyProfile:
    """按模型名(小写 substring)选家族档案; 全不命中落 DEFAULT_FAMILY。

    空元组 match 的档案(openrouter)不参与匹配: 它们是"认不出就别瞎认"的留档,
    兜底职责统一由 DEFAULT_FAMILY 承担, 避免注册表顺序决定未知模型命运。
    """
    mid = (model or "").lower()
    for fam in FAMILIES:
        if fam.match and any(m in mid for m in fam.match):
            return fam
    return DEFAULT_FAMILY


def thinking_kwargs(profile: FamilyProfile, provider, budget=None) -> dict:
    """按档案产出 thinking 参数(调用方直接 update 进 payload), 产不出=空 dict。

    provider 只在 passthrough 时用到(取 .extra 原样透传), 不 import Router 避免
    循环依赖。budget 是 anthropic 旧式的 effort→budget_tokens 映射结果:
    enabled_budget 档案没拿到 budget(没配 effort)就退化为不产键, 与历史行为一致。
    """
    if profile.thinking == "passthrough":
        # 深拷贝: update 进 payload 后调用方再改嵌套值(如 thinking.type)不得改坏 Provider 原数据
        return copy.deepcopy(provider.extra)
    inner: dict = {}
    if profile.thinking == "disabled":
        inner = {"thinking": {"type": "disabled"}}
    elif profile.thinking == "enabled_budget":
        if budget:  # 没配 effort=没预算 → 不发 thinking 键(历史行为: 温度照发)
            inner = {"thinking": {"type": "enabled", "budget_tokens": int(budget)}}
    elif profile.thinking == "between_tools":
        inner = {"thinking": {"type": "between_tools"}}
    elif profile.thinking == "adaptive":
        inner = {"thinking": {"type": "adaptive"}}
    # omit → inner 保持空: 整个键不发(强制思考模型发 disabled 会 400)
    if not inner:
        return {}
    return {"extra_body": inner} if profile.extra_body else inner


# 通用思考强度标尺(弱→强), clamp_effort 就近向下钳用
_EFFORT_SCALE = ("minimal", "low", "medium", "high", "xhigh", "max")


def clamp_effort(profile: FamilyProfile, effort: str) -> str:
    """reasoning_effort 钳到档案允许档位; 档案没声明 effort_clamp(空元组)原样返回。

    钳制规则: 配的档位在允许清单里→原样; 高过顶档→钳到顶档; 低过底档→抬到底档;
    档位词不认识(打错/新词)→钳到最低允许档(宁浅勿深, 少烧好过 400)。
    允许清单里混入标尺外的自定义档位词(没法比强弱)时放弃钳制原样放行,
    让端点自行裁决——瞎钳比不钳更容易打出端点没见过的值。
    """
    e = (effort or "").strip().lower()
    if not profile.effort_clamp or not e:
        return e
    allowed = tuple(a.strip().lower() for a in profile.effort_clamp)
    if e in allowed:
        return e

    def _rank(word: str):
        return _EFFORT_SCALE.index(word) if word in _EFFORT_SCALE else None

    ranks = [_rank(a) for a in allowed]
    if any(r is None for r in ranks):
        return e  # 允许档位没法全排强弱: 不钳
    er = _rank(e)
    if er is None:
        return allowed[ranks.index(min(ranks))]  # 不认识的档位词 → 最低档
    below = [r for r in ranks if r <= er]
    return allowed[ranks.index(max(below))] if below else allowed[ranks.index(min(ranks))]

def tier_for_model(model_id: str, family_hint: str = "") -> str:
    """建档分档启发式: 按模型名/家族粗定 light/mid/heavy。

    规则(保守): flash/mini/air/lite/turbo/nano/free/小参数 → light;
    pro/max/deep/ultra/大参数/推理器 → heavy; 其余 → mid。
    family_hint 是厂商给的定位词, 仅作参考。"""
    m = (model_id or "").lower()
    if any(k in m for k in ("flash", "mini", "air", "lite", "turbo", "nano", "free", "haiku",
                            "3b", "4b", "7b", "8b")):
        return "light"
    if any(k in m for k in ("pro", "max", "deep", "ultra", "opus", "reasoner", "-r1",
                            "70b", "72b", "405b", "astra")):
        return "heavy"
    # 智谱 4.6/4.7 是 heavy 档(非 flash/air 数字家族)
    if any(k in m for k in ("glm-4.6", "glm-4.7", "glm-5.", "kimi-k3", "kimi-k2.7")):
        return "heavy"
    return "mid"

def family_key(model_id: str) -> str:
    """模型家族识别: 同族一串版本号合并为一个 key。
    glm-4.5/4.6/4.7 → glm-4; glm-5/5.1/5.2/5.3 → glm-5; kimi-k2.7-code → kimi-k2 等。"""
    m = (model_id or "").lower()
    import re as _re
    mm = _re.match(r"([a-z]+)[-_.]?v?(\d+)", m)
    if mm:
        return f"{mm.group(1)}-{mm.group(2)}"
    return m.split("/")[-1].split("-")[0] or m


def dedupe_by_family(models: list[dict]) -> tuple[list[dict], list[str]]:
    """同家族只留版本号最高的当打模型; 其余标 skipped_family。
    版本提取: 名字里第一段数字串(4.5→4.5, 5.3→5.3, v4→4)。"""
    import re as _re
    def ver(mid: str) -> float:
        mm = _re.search(r"(\d+(?:\.\d+)?)", (mid or "").lower().split("/")[-1])
        return float(mm.group(1)) if mm else 0.0
    best: dict[str, dict] = {}
    skipped: list[str] = []
    for m in models:
        k = family_key(m["id"])
        if k not in best or ver(m["id"]) > ver(best[k]["id"]):
            if k in best:
                skipped.append(f'{best[k]["id"]}(被 {m["id"]} 取代)')
            best[k] = m
        else:
            skipped.append(f'{m["id"]}(被 {best[k]["id"]} 取代)')
    return list(best.values()), skipped

