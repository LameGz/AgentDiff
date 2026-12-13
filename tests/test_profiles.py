"""模型家族档案层单测: family_for 匹配 / thinking_kwargs 各策略产出 / clamp_effort 钳制 /
router 三处接入点的档案分派。零网络(urlopen 一律 monkeypatch)。"""
import json

import pytest

from app.profiles import (
    DEFAULT_FAMILY,
    FAMILIES,
    FamilyProfile,
    clamp_effort,
    family_for,
    thinking_kwargs,
)
from app.router import Provider, Router


# ── family_for: 每条家族一例(小写 substring, 顺序即优先级) ──

def test_family_zhipu_glm():
    fam = family_for("glm-5.3-flash")
    assert fam.name == "zhipu-glm" and fam.thinking == "passthrough" and not fam.extra_body


def test_family_deepseek_v4():
    fam = family_for("deepseek-v4-pro")
    assert fam.name == "deepseek-v4-pro" and fam.thinking == "disabled"


def test_family_anthropic_opus():
    fam = family_for("claude-opus-4-5")
    assert fam.name == "anthropic-opus" and fam.thinking == "omit"


def test_family_anthropic_sonnet_5_5():
    # 验收样例: claude-sonnet-5-5 → between_tools
    fam = family_for("claude-sonnet-5-5")
    assert fam.name == "anthropic-sonnet-5-5" and fam.thinking == "between_tools"


def test_family_anthropic_adaptive():
    # 4.6 代自适应思考; 且不被排在前面的 opus/sonnet-5 误截
    assert family_for("claude-4-6").thinking == "adaptive"
    assert family_for("claude-4.6-mini").thinking == "adaptive"


def test_family_anthropic_legacy():
    # claude- 大前缀兜 4.6 之前的老命名(sonnet-4-5/haiku-4-5...), 旧式 budget_tokens
    for mid in ("claude-sonnet-4-5", "claude-haiku-4-5"):
        fam = family_for(mid)
        assert fam.name == "anthropic-legacy" and fam.thinking == "enabled_budget"


def test_family_kimi_coding():
    fam = family_for("kimi-for-coding")
    assert fam.name == "kimi-coding" and fam.thinking == "passthrough" and not fam.extra_body


def test_family_openrouter_declared_but_never_auto_matched():
    # openrouter 是中转站: 同一模型名背后上游任意, 按名认不出 → 留档但不参与自动匹配
    fam = next(f for f in FAMILIES if f.name == "openrouter")
    assert fam.match == () and fam.extra_body and fam.thinking == "passthrough"
    assert all(f.name != "openrouter" for f in
               [family_for("stealth/space-bunny-alpha"), family_for("openai/gpt-6-luna")])


def test_family_priority_specific_beats_prefix():
    # "claude-opus-4-6" 同时命中 opus/adaptive/legacy 三条 → 取排最前的 opus
    assert family_for("claude-opus-4-6").name == "anthropic-opus"


# ── 未知模型落 DEFAULT ────────────────────────────────────────

def test_unknown_model_falls_to_default():
    assert family_for("gpt-5.6-terra") is DEFAULT_FAMILY
    assert family_for("mystery-model-9000") is DEFAULT_FAMILY
    assert family_for("") is DEFAULT_FAMILY
    assert DEFAULT_FAMILY.thinking == "passthrough" and not DEFAULT_FAMILY.extra_body


def test_family_match_is_case_insensitive():
    # config 里手滑写大写也能匹配(加载层已 lower, 这里兜双保险)
    assert family_for("GLM-5.3").name == "zhipu-glm"


# ── thinking_kwargs: 各策略产出 ──────────────────────────────

def _prov(extra=None):
    return Provider(name="p", base_url="http://x", api_key="k", model="m", extra=extra or {})


def test_thinking_kwargs_passthrough_returns_provider_extra():
    p = _prov({"thinking": {"type": "disabled"}, "top_k": 3})
    assert thinking_kwargs(family_for("glm-5.3"), p, None) == \
        {"thinking": {"type": "disabled"}, "top_k": 3}


def test_thinking_kwargs_passthrough_returns_copy():
    # 返回的是拷贝: 调用方 update 进 payload 后再改, 不得改坏 Provider 原数据
    p = _prov({"thinking": {"type": "disabled"}})
    out = thinking_kwargs(family_for("glm-5.3"), p, None)
    out["thinking"]["type"] = "enabled"
    assert p.extra["thinking"]["type"] == "disabled"


def test_thinking_kwargs_disabled():
    assert thinking_kwargs(family_for("deepseek-v4-pro"), _prov(), None) == \
        {"thinking": {"type": "disabled"}}


def test_thinking_kwargs_omit_is_empty():
    # omit=整个键不发(强制思考模型发 disabled 会 400) → 空 dict, 调用方无键可 update
    assert thinking_kwargs(family_for("claude-opus-4-5"), _prov(), 8000) == {}


def test_thinking_kwargs_enabled_budget():
    fam = family_for("claude-sonnet-4-5")
    assert thinking_kwargs(fam, _prov(), 4000) == \
        {"thinking": {"type": "enabled", "budget_tokens": 4000}}
    # 没配 effort=没预算 → 不发 thinking 键(历史行为: 温度照发)
    assert thinking_kwargs(fam, _prov(), None) == {}


def test_thinking_kwargs_between_tools_and_adaptive():
    assert thinking_kwargs(family_for("claude-sonnet-5-5"), _prov(), None) == \
        {"thinking": {"type": "between_tools"}}
    assert thinking_kwargs(family_for("claude-4-6"), _prov(), None) == \
        {"thinking": {"type": "adaptive"}}


def test_thinking_kwargs_extra_body_nesting():
    # OpenRouter 式: thinking 配置包进 extra_body 下发
    fam = FamilyProfile(name="t", match=(), thinking="disabled", extra_body=True)
    assert thinking_kwargs(fam, _prov(), None) == \
        {"extra_body": {"thinking": {"type": "disabled"}}}


# ── clamp_effort: 钳到档案允许档位 ───────────────────────────

def _clamped(*tiers):
    return FamilyProfile(name="t", match=(), effort_clamp=tiers)


def test_clamp_no_declaration_passes_through():
    # 档案没声明 effort_clamp(空元组)=不钳制——现网所有家族默认如此, 行为零变化
    assert clamp_effort(family_for("glm-5.3"), "high") == "high"
    assert clamp_effort(DEFAULT_FAMILY, "turbo") == "turbo"


def test_clamp_keeps_allowed_tier():
    assert clamp_effort(_clamped("low", "medium", "high"), "medium") == "medium"


def test_clamps_above_top_to_top():
    assert clamp_effort(_clamped("low", "medium", "high"), "xhigh") == "high"
    assert clamp_effort(_clamped("low", "medium", "high"), "max") == "high"


def test_clamps_below_bottom_to_bottom():
    assert clamp_effort(_clamped("low", "medium", "high"), "minimal") == "low"


def test_clamps_unknown_word_to_lowest():
    # 档位词打错/不认识 → 最低允许档(宁浅勿深, 少烧好过 400)
    assert clamp_effort(_clamped("low", "medium", "high"), "turbo") == "low"


def test_clamp_normalizes_case_and_spaces():
    assert clamp_effort(_clamped("low", "medium", "high"), " HIGH ") == "high"


def test_clamp_skips_when_allowed_tiers_unrankable():
    # 允许清单里混了标尺外的自定义档(没法比强弱) → 放弃钳制原样放行
    assert clamp_effort(_clamped("low", "balanced"), "xhigh") == "xhigh"
    assert clamp_effort(_clamped("low", "balanced"), "") == ""


# ── router 接入点 1/2: anthropic 两条调用路径经档案分派 ──────

def _anth_thinking(model, effort="", max_tokens=2048, preset_temp=True):
    """直接驱动 Router._anthropic_thinking(chat() 与 _call_anthropic() 的共用体)。"""
    p = Provider(name="c", base_url="http://x", api_key="k", model=model, api="anthropic",
                 max_tokens=max_tokens, temperature=0.4, effort=effort)
    payload = {"model": model, "max_tokens": max_tokens}
    if preset_temp:
        payload["temperature"] = 0.4
    Router({"c": p})._anthropic_thinking(payload, p)
    return payload, p


def test_router_anthropic_between_tools_drops_temperature():
    payload, _ = _anth_thinking("claude-sonnet-5-5")
    assert payload["thinking"] == {"type": "between_tools"}
    assert "temperature" not in payload      # thinking 激活 ↔ temperature 互斥
    assert payload["max_tokens"] == 2048     # 无预算可抬, max_tokens 不动


def test_router_anthropic_opus_omits_thinking_key():
    # opus 强制思考: 发 disabled 会 400 → 整个键不发; 没思考键=普通调用, 温度照发
    payload, p = _anth_thinking("claude-opus-4-5", effort="high")
    assert "thinking" not in payload         # effort=high 在旧代码会发 enabled+8000, 现按档案省略
    assert payload["temperature"] == p.temperature
    assert payload["max_tokens"] == 2048


def test_router_anthropic_adaptive_type():
    payload, _ = _anth_thinking("claude-4-6", effort="high")
    assert payload["thinking"] == {"type": "adaptive"}
    assert "temperature" not in payload


def test_router_anthropic_legacy_budget_and_bump():
    payload, _ = _anth_thinking("claude-sonnet-4-5", effort="medium", max_tokens=2048)
    assert payload["thinking"] == {"type": "enabled", "budget_tokens": 4000}
    assert payload["max_tokens"] == 5000     # 旧式映射: 抬到 budget+1000
    assert "temperature" not in payload


def test_router_anthropic_legacy_without_effort_keeps_temperature():
    payload, p = _anth_thinking("claude-haiku-4-5")
    assert "thinking" not in payload and payload["temperature"] == p.temperature


def test_router_anthropic_disabled_keeps_temperature():
    # 非claude 名字走 anthropic 方言(中转站怪姿势): 档案 disabled → 发 disabled,
    # 但没思考就谈不上互斥, 温度照发
    payload, p = _anth_thinking("deepseek-v4-pro")
    assert payload["thinking"] == {"type": "disabled"}
    assert payload["temperature"] == p.temperature


# ── router 接入点 3: openai 路径 extra 透传 + disabled 兜底注入 ──

def _capture_call(monkeypatch, provider):
    captured = {}

    class R:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self):
            return json.dumps({"choices": [{"message": {"content": "ok"}}]}).encode()

    def fake_urlopen(req, timeout):
        captured["body"] = json.loads(req.data.decode())
        return R()

    from app import router as rmod
    monkeypatch.setattr(rmod.urllib.request, "urlopen", fake_urlopen)
    assert Router({"p": provider}).call(provider, "s", "u") == "ok"
    return captured["body"]


def test_call_api_injects_disabled_when_config_forgets_extra(monkeypatch):
    # deepseek-v4-pro 没配 extra → 档案兜底注入 disabled, 新通道不再踩
    # "推理器烧光 max_tokens=空返回"的坑
    p = Provider(name="ds", base_url="http://x/v1", api_key="k", model="deepseek-v4-pro")
    body = _capture_call(monkeypatch, p)
    assert body["thinking"] == {"type": "disabled"}


def test_call_api_config_extra_wins_over_family_injection(monkeypatch):
    # config 显式给的优先: 档案说 disabled 但 extra 带了 thinking → 不动它
    p = Provider(name="ds", base_url="http://x/v1", api_key="k", model="deepseek-v4-pro",
                 extra={"thinking": {"type": "enabled"}})
    body = _capture_call(monkeypatch, p)
    assert body["thinking"] == {"type": "enabled"}


def test_call_api_glm_passthrough_stays_clean(monkeypatch):
    # zhipu-glm=passthrough: config 没给 extra 就不发 thinking 键(档案不越权)
    p = Provider(name="glm", base_url="http://x/v1", api_key="k", model="glm-5.3")
    body = _capture_call(monkeypatch, p)
    assert "thinking" not in body


def test_call_api_effort_unclamped_passes_through(monkeypatch):
    # 默认家族不钳制 effort: 现网配什么发什么(行为与档案层上线前一致)
    p = Provider(name="g", base_url="http://x/v1", api_key="k", model="gpt-5.6-terra",
                 effort="high")
    body = _capture_call(monkeypatch, p)
    assert body["reasoning_effort"] == "high"
    assert "thinking" not in body


def test_call_api_default_family_extra_still_top_level(monkeypatch):
    # 未知家族的 extra 仍顶层透传(历史行为), 不进 extra_body
    p = Provider(name="x", base_url="http://x/v1", api_key="k", model="some-unknown-model",
                 extra={"top_k": 5})
    body = _capture_call(monkeypatch, p)
    assert body["top_k"] == 5 and "extra_body" not in body
