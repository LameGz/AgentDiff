"""完整费用口径回归(2026-10-20 T3: 可重放调用、费用与预算)。

先导实验确认的计量缺口 → 本文件锁定的契约:
- 计价: 缓存/推理是否含在输入/输出由费率显式声明; 免费必须有来源;
  零价无来源=unknown; 缺汇率时 budget 未知, 不用固定除数冒充;
- 重放: call_id 去重(重复上报只记一次), 旧无 ID 事件按身份重放一次并标
  legacy_estimate; 金额缺失计入 unknown_calls, 绝不补零进总额;
- 预算: 结算替换预留而非相加; 重复结算只记一次; 未知结算不释放;
  未结算预留(崩溃后响应未知)持续占用; 超支阻断下一次; 币种不一致拒绝。
全部纯函数离线验证, 零网络。
"""
from __future__ import annotations

import pytest

from app.project_costs import budget_decision, price_call, project_cost_summary

TARIFF_CNY = {"currency": "CNY", "input_per_mtok": "2", "output_per_mtok": "8",
              "cached_input_per_mtok": "0.4", "source": "docs/prices.md"}


# ── price_call: 计价表驱动 ──────────────────────────────────────────


def _call(**over):
    base = {"usage": {"prompt_tokens": 1_000_000, "completion_tokens": 500_000,
                      "cache_read_tokens": 0, "reasoning_tokens": 0}}
    base.update(over)
    return base


def test_price_call_basic_tariff_pricing():
    r = price_call(_call(), TARIFF_CNY, None)
    assert r["original_amount"] == "6"  # 1M*2 + 0.5M*8 = 6 CNY
    assert r["currency"] == "CNY" and r["source"] == "tariff"
    assert r["unknown_components"] == []


def test_price_call_cache_variants():
    # 缓存不含输入: 输入按全价 + 缓存读按缓存价单列
    r = price_call(_call(usage={"prompt_tokens": 1_000_000, "completion_tokens": 0,
                                "cache_read_tokens": 500_000}),
                   TARIFF_CNY, None)
    assert r["original_amount"] == "2.2"  # 1M*2 + 0.5M*0.4
    # 缓存已含输入(PR-B 复核修正语义): cached 是 input 子集 —
    # 新输入 (1M-0.5M) 按全价 + 缓存读 0.5M 按缓存价, 不是全价计 1M
    r = price_call(_call(usage={"prompt_tokens": 1_000_000, "completion_tokens": 0,
                                "cache_read_tokens": 500_000}),
                   {**TARIFF_CNY, "cache_included_in_input": True}, None)
    assert r["original_amount"] == "1.2"  # 0.5M*2 + 0.5M*0.4
    # 缓存超过 inclusive input → 数据不自洽, unknown
    r = price_call(_call(usage={"prompt_tokens": 100, "completion_tokens": 0,
                                "cache_read_tokens": 200}),
                   {**TARIFF_CNY, "cache_included_in_input": True}, None)
    assert r["original_amount"] is None
    assert "cache_exceeds_input" in r["unknown_components"]
    # 要单列缓存价但费率没给 → unknown, 不猜
    r = price_call(_call(usage={"prompt_tokens": 10, "completion_tokens": 0,
                                "cache_read_tokens": 5}),
                   {k: v for k, v in TARIFF_CNY.items()
                    if k != "cached_input_per_mtok"}, None)
    assert r["original_amount"] is None and "cached_price_missing" in r["unknown_components"]


def test_price_call_reasoning_variants():
    usage = {"prompt_tokens": 0, "completion_tokens": 500_000,
             "reasoning_tokens": 300_000}
    # 推理已含输出: 只按输出计一次
    r = price_call(_call(usage=usage),
                   {**TARIFF_CNY, "reasoning_included_in_output": True}, None)
    assert r["original_amount"] == "4"
    # 推理不含输出: 输出+推理都按输出价
    r = price_call(_call(usage=usage), TARIFF_CNY, None)
    assert r["original_amount"] == "6.4"  # (0.5M + 0.3M) * 8


def test_price_call_free_with_source_vs_unsourced_zero():
    free = {**TARIFF_CNY, "free": True}
    r = price_call(_call(), free, {"budget_currency": "USD", "rates": {}})
    assert r["source"] == "free_declared" and r["original_amount"] == "0"
    assert r["budget_amount"] == "0"  # 免费在任何预算币种下都是 0
    # 价全 0 而无来源 → 价格未标, 不是免费
    r = price_call(_call(), {"currency": "CNY", "input_per_mtok": "0",
                             "output_per_mtok": "0", "free": True}, None)
    assert r["original_amount"] is None
    assert "price_unsourced" in r["unknown_components"]


def test_price_call_currencies_and_missing_fx():
    fx = {"budget_currency": "CNY", "rates": {"USD->CNY": "7"}}
    r = price_call(_call(usage={"prompt_tokens": 0, "completion_tokens": 0}),
                   {"currency": "USD", "input_per_mtok": "1",
                    "output_per_mtok": "1", "source": "x"}, fx)
    assert r["original_amount"] == "0" and r["budget_amount"] == "0"
    # 需要换算而汇率缺失 → budget 未知, 绝不用固定除数
    r = price_call(_call(), TARIFF_CNY, {"budget_currency": "USD", "rates": {}})
    assert r["budget_amount"] is None and r["unknown_components"] == ["fx"]
    # 汇率反向也可用
    r = price_call(_call(usage={"prompt_tokens": 0, "completion_tokens": 0}),
                   {"currency": "USD", "input_per_mtok": "3",
                    "output_per_mtok": "3", "source": "x"},
                   {"budget_currency": "CNY", "rates": {"CNY->USD": "0.14"}})
    assert r["original_amount"] == "0" and r["budget_amount"] == "0"


def test_price_call_failed_call_without_usage_is_unknown():
    r = price_call({"usage_missing": True, "usage": {}}, TARIFF_CNY, None)
    assert r["original_amount"] is None and r["source"] == "unknown"
    assert "usage" in r["unknown_components"], "失败调用缺 usage 不得按 0 token 计价"


def test_price_call_provider_reported_cost_wins():
    r = price_call({"usage": {"prompt_tokens": 10}, "reported_cost":
                    {"amount": "0.01", "currency": "USD"}},
                   TARIFF_CNY, None)
    assert r["source"] == "provider_reported"
    assert r["original_amount"] == "0.01" and r["currency"] == "USD"
    # 实报金额缺币种 → 不完整, 不采信也不猜
    r = price_call({"usage": {}, "reported_cost": {"amount": "0.01"}},
                   TARIFF_CNY, None)
    assert "reported_cost_incomplete" in r["unknown_components"]


# ── project_cost_summary: 重放去重与缺失可见 ───────────────────────


def _mc(call_id, cost_usd=None, run="r", seq=0, **over):
    event = {"type": "model.call", "run": run, "seq": seq,
             "provider": "p", "model": "m"}
    if call_id is not None:
        event["call_id"] = call_id
    if cost_usd is not None:
        event["cost_usd"] = cost_usd
    event.update(over)
    return event


def test_summary_dedupes_by_call_id():
    events = [_mc("c1", cost_usd=0.10), _mc("c1", cost_usd=0.10),  # 重复上报
              _mc("c2", cost_usd=0.20)]
    s = project_cost_summary(events, "USD")
    assert s["calls"] == 2 and s["known_calls"] == 2
    assert s["total_amount"] == "0.3" and s["cost_usd"] == "0.3"


def test_summary_legacy_events_once_and_flagged():
    events = [_mc(None, cost_usd=0.1, seq=1), _mc(None, cost_usd=0.1, seq=1),
              _mc(None, cost_usd=0.2, seq=2)]
    s = project_cost_summary(events, "USD")
    assert s["calls"] == 2 and s["legacy_estimate_calls"] == 2
    assert s["total_amount"] == "0.3"


def test_summary_missing_amounts_not_zeroed():
    events = [_mc("c1", cost_usd=0.1), _mc("c2"), _mc("c3")]
    s = project_cost_summary(events, "USD")
    assert s["unknown_calls"] == 2 and s["has_unknown"] is True
    assert s["total_amount"] == "0.1", "总额只含已知, 未知不得充零"
    # 无任何已知金额 → 总额 None, 不给 0
    s = project_cost_summary([_mc("c1"), _mc("c2")], "USD")
    assert s["total_amount"] is None and s["cost_usd"] is None
    assert project_cost_summary([], "USD")["total_amount"] == "0"


def test_summary_settled_amount_replaces_call_pricing():
    events = [
        _mc("c1", cost_usd=0.5),
        {"type": "project.cost.settled", "reservation_id": "r1",
         "call_id": "c1", "amount": "0.30", "currency": "CNY"},
    ]
    s = project_cost_summary(events, "CNY")
    assert s["settled_calls"] == 1
    assert s["total_amount"] == "0.3", "结算金额权威, 替换调用侧计价"


def test_summary_native_subcalls_counted_not_duplicated():
    native = [{"call_id": "n1", "usage_source": "cli_native",
               "input_tokens": 5, "output_tokens": 2}]
    events = [
        _mc("outer", usage={"kind": "cli_native", "native": native}),
        _mc("n1"),  # 同一子调用又单独落了事实 → 去重
    ]
    s = project_cost_summary(events, "USD")
    assert s["native_subcalls"] == 1
    assert s["calls"] == 1, "占位与重复子调用事实不重复计数"
    assert s["unknown_calls"] == 1, "子调用无金额时可见为 unknown"


# ── budget_decision: 预算重放 ──────────────────────────────────────


def test_settlement_replaces_reservation():
    events = [
        {"type": "project.cost.reserved", "reservation_id": "r1",
         "amount": "0.10", "currency": "CNY"},
        {"type": "project.cost.settled", "reservation_id": "r1",
         "call_id": "c1", "amount": "0.08", "currency": "CNY"},
    ]
    result = budget_decision(
        events, {"amount": "0.05", "currency": "CNY"},
        {"amount": "0.15", "currency": "CNY"})
    assert result["allow"] is True
    assert result["projected_amount"] == "0.13"


def test_duplicate_settled_counted_once():
    events = [
        {"type": "project.cost.reserved", "reservation_id": "r1",
         "amount": "0.10", "currency": "CNY"},
        {"type": "project.cost.settled", "reservation_id": "r1",
         "call_id": "c1", "amount": "0.08", "currency": "CNY"},
        {"type": "project.cost.settled", "reservation_id": "r1",
         "call_id": "c1", "amount": "0.08", "currency": "CNY"},  # 重复结算
    ]
    result = budget_decision(
        events, {"amount": "0.07", "currency": "CNY"},
        {"amount": "0.15", "currency": "CNY"})
    assert result["allow"] is True and result["projected_amount"] == "0.15"


def test_unknown_settlement_does_not_release_reservation():
    events = [
        {"type": "project.cost.reserved", "reservation_id": "r1",
         "amount": "0.10", "currency": "CNY"},
        {"type": "project.cost.settled", "reservation_id": "r1",
         "call_id": "c1", "amount": None, "currency": "CNY"},  # 金额未知
    ]
    result = budget_decision(
        events, {"amount": "0.01", "currency": "CNY"},
        {"amount": "0.15", "currency": "CNY"})
    assert result["allow"] is False and result["reason"] == "unknown_outstanding"


def test_overspend_blocks_next_dispatch():
    events = [
        {"type": "project.cost.settled", "call_id": "c0",
         "amount": "0.14", "currency": "CNY"},
    ]
    result = budget_decision(
        events, {"amount": "0.05", "currency": "CNY"},
        {"amount": "0.15", "currency": "CNY"})
    assert result["allow"] is False and result["reason"] == "over_budget"
    assert result["projected_amount"] == "0.19"


def test_unsettled_reservation_after_crash_stays_projected():
    """预留后崩溃/响应未知: 预留持续占用, 不能靠新派发把投影压回去。"""
    events = [
        {"type": "project.cost.reserved", "reservation_id": "r1",
         "amount": "0.10", "currency": "CNY"},  # 崩溃, 无结算
    ]
    result = budget_decision(
        events, {"amount": "0.05", "currency": "CNY"},
        {"amount": "0.15", "currency": "CNY"})
    assert result["allow"] is True and result["projected_amount"] == "0.15"
    result = budget_decision(
        events, {"amount": "0.06", "currency": "CNY"},
        {"amount": "0.15", "currency": "CNY"})
    assert result["allow"] is False and result["reason"] == "over_budget"


def test_currency_mismatch_and_invalid_inputs_denied():
    events = [
        {"type": "project.cost.reserved", "reservation_id": "r1",
         "amount": "0.10", "currency": "USD"},  # 与限额币种不一致
    ]
    result = budget_decision(
        events, {"amount": "0.01", "currency": "CNY"},
        {"amount": "0.15", "currency": "CNY"})
    assert result["allow"] is False and result["reason"] == "currency_mismatch"
    # proposed 币种不一致
    result = budget_decision(
        [], {"amount": "0.01", "currency": "USD"}, {"amount": "0.15", "currency": "CNY"})
    assert result["allow"] is False and result["reason"] == "currency_mismatch"
    # 非法输入: 负数/NaN/缺失
    for proposed in ({"amount": "-1", "currency": "CNY"},
                     {"amount": "nan", "currency": "CNY"},
                     {"currency": "CNY"}):
        result = budget_decision([], proposed, {"amount": "0.15", "currency": "CNY"})
        assert result["allow"] is False and result["reason"] == "invalid_proposed"
    result = budget_decision([], {"amount": "0.01", "currency": "CNY"}, {"amount": "x"})
    assert result["allow"] is False and result["reason"] == "invalid_limit"


def test_reservation_amount_unknown_is_conservative():
    events = [
        {"type": "project.cost.reserved", "reservation_id": "r1",
         "amount": None, "currency": "CNY"},
    ]
    result = budget_decision(
        events, {"amount": "0.01", "currency": "CNY"},
        {"amount": "0.15", "currency": "CNY"})
    assert result["allow"] is False and result["reason"] == "unknown_outstanding"


# ── PR-B 复核回归(2026-10-20): 计价/汇总/预算口径修正 ───────────────


def test_nonempty_usage_without_token_counts_is_unknown():
    """B4: usage 非空但没有任何 token 计数(CLI 占位/嵌套 native)→
    计量缺失是 unknown, 不是 0 token 的已知零费用。"""
    result = price_call({"usage": {"kind": "cli_native",
                                   "native": [{"input_tokens": 5}]}},
                        TARIFF_CNY, None)
    assert result["original_amount"] is None and result["unknown_components"]


def test_zero_prices_without_source_are_not_verified_free():
    """B4: 价全 0 且无来源 → 价格未标, 不等于"已验证免费"。"""
    result = price_call({"usage": {"prompt_tokens": 100, "completion_tokens": 50}},
                        {"currency": "USD", "input_per_mtok": 0,
                         "output_per_mtok": 0}, None)
    assert result["original_amount"] is None and result["unknown_components"]


def test_foreign_currency_without_conversion_is_not_zero_complete_total():
    """B5: 目标 CNY 而调用只有已知 USD → 不得报 total='0' 装完整;
    总额 None、按原币分列、has_unknown=True。"""
    summary = project_cost_summary(
        [{"type": "model.call", "call_id": "u1", "cost_usd": 1}], "CNY")
    assert summary["has_unknown"] is True
    assert summary["total_amount"] is None
    assert summary["unconverted_calls"] == 1
    assert summary["by_currency"].get("USD") == "1"


def test_unknown_standalone_settlement_blocks_new_paid_dispatch():
    """B6: 无预留的未知结算 = 未解决负债 → 保守阻断新的付费派发。"""
    result = budget_decision(
        [{"type": "project.cost.settled", "call_id": "c1", "amount": None,
          "currency": "CNY"}],
        {"amount": "0.01", "currency": "CNY"}, {"amount": "0.15", "currency": "CNY"})
    assert result["allow"] is False


def test_known_standalone_settlements_dedupe_by_call_id():
    events = [
        {"type": "project.cost.settled", "call_id": "c1",
         "amount": "0.05", "currency": "CNY"},
        {"type": "project.cost.settled", "call_id": "c1",
         "amount": "0.05", "currency": "CNY"},  # 重复结算同一调用
    ]
    result = budget_decision(
        events, {"amount": "0.09", "currency": "CNY"},
        {"amount": "0.15", "currency": "CNY"})
    assert result["allow"] is True and result["projected_amount"] == "0.14"


def test_native_calls_without_settlement_remain_unknown():
    """B2: 无结算金额的原生子调用必须可见为 unknown, 不得静默消失。"""
    native = [{"call_id": "p1-n1", "parent_call_id": "p1",
               "input_tokens": 5, "output_tokens": 2},
              {"call_id": "p1-n2", "parent_call_id": "p1",
               "input_tokens": 7, "output_tokens": 4}]
    fact = {"type": "model.call", "call_id": "p1", "provider": "w", "model": "m",
            "usage": {"kind": "cli_native", "native": native}}
    summary = project_cost_summary([fact], "USD")
    assert summary["native_subcalls"] == 2
    assert summary["unknown_calls"] == 2 and summary["has_unknown"] is True


# ── 调用归属: router 重试新 ID、失败有事实 ─────────────────────────


def test_router_api_retries_get_fresh_call_ids_and_failure_facts(monkeypatch):
    """3 次重试 = 3 次真实请求 = 3 条独立 call_id 的事实; 全失败也不缺账。"""
    import sys
    sys.path.insert(0, ".")
    from app.router import Provider, Router
    attempts = []

    def boom(req, timeout=None):
        attempts.append(1)
        raise OSError("connection reset")

    monkeypatch.setattr("urllib.request.urlopen", boom)
    monkeypatch.setattr("time.sleep", lambda s: None)
    emitted = []
    provider = Provider(name="api", base_url="http://x", api_key="k",
                        model="m", kind="api")
    with pytest.raises(RuntimeError):
        Router({}).call(provider, "s", "u", on_event=emitted.append)
    assert len(attempts) == 3
    facts = [e for e in emitted if e["type"] == "model.call"]
    assert len(facts) == 3
    assert len({f["call_id"] for f in facts}) == 3, "重试必须产生新 ID"
    assert all(f["outcome"] == "error" and f["usage_missing"] for f in facts)


def test_router_api_success_fact_carries_call_id(monkeypatch):
    import json as _json
    import sys
    sys.path.insert(0, ".")
    from app.router import Provider, Router

    class Response:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            pass
        def read(self):
            return _json.dumps({
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 2}}).encode()

    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: Response())
    emitted = []
    provider = Provider(name="api", base_url="http://x", api_key="k",
                        model="m", kind="api")
    out = Router({}).call(provider, "s", "u", on_event=emitted.append)
    assert out == "ok"
    fact = emitted[0]
    assert fact["type"] == "model.call" and fact["call_id"]
    assert fact["outcome"] == "ok"
    assert fact["usage"]["prompt_tokens"] == 5
