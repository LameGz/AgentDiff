"""能力适配策略回归(2026-10-24 T8: direct/split 比较, 先纯函数后接线)。

设计§7 锁定的契约:
- 资格、费用、Jev 建议分字段(D3): Jev 高分不能凭空变成实测资格;
  质量记录不足不能变成 empirical_eligible;
- 选 direct 还是 split(§7.3): 两方案先过有效性; split 自动入选须
  split上界 <= direct下界 - max(direct下界×15%, 最小节省金额);
  区间重叠或关键成本 unknown → cost_uncertain, 默认 direct,
  保守 fallback 不伪装成经过校准的选择;
- choose_channel(§7.1 路由顺序): 角色/可用性/窗口/预算硬过滤 →
  empirical_eligible 内比费用 → Jev 只作建议字段; 每个排除有明确
  reason, 不能只存最终名字和一个置信度;
- 无合法策略明确失败(strategy_id=None), 不静默挑一个;
- normalize_policy: 未知 mode/负数/NaN/越界概率拒绝; 缺省回 legacy。

零网络纯函数。
"""
from __future__ import annotations

import pytest

from app import project_strategy as ps


# ── choose_strategy: direct/split 比较(计划书示例优先) ──────────────


def test_overlapping_cost_ranges_keep_direct():
    result = ps.choose_strategy(
        [{"id": "direct", "valid": True}, {"id": "split", "valid": True}],
        {"direct": {"low": "1.00", "high": "1.30", "currency": "CNY"},
         "split": {"low": "0.90", "high": "1.40", "currency": "CNY"}},
        {"min_savings_ratio": "0.15", "min_savings_amount": "0",
         "budget_currency": "CNY"})
    assert result["strategy_id"] == "direct"
    assert result["reason"] == "cost_uncertain"


def test_clear_split_savings_selected_with_threshold():
    policy = {"min_savings_ratio": "0.15", "min_savings_amount": "0",
              "budget_currency": "CNY"}
    # direct 下界 1.00 → 门槛 0.85; split 上界 0.80 <= 0.85 且区间不重叠
    result = ps.choose_strategy(
        [{"id": "direct", "valid": True}, {"id": "split", "valid": True}],
        {"direct": {"low": "1.00", "high": "1.30", "currency": "CNY"},
         "split": {"low": "0.60", "high": "0.80", "currency": "CNY"}},
        policy)
    assert result["strategy_id"] == "split"
    assert result["reason"] == "meets_savings"


def test_small_gap_not_provable_keeps_direct():
    policy = {"min_savings_ratio": "0.15", "min_savings_amount": "0",
              "budget_currency": "CNY"}
    # 区间不重叠但节省不足 15%: split 上界 0.95 > 门槛 0.85
    result = ps.choose_strategy(
        [{"id": "direct", "valid": True}, {"id": "split", "valid": True}],
        {"direct": {"low": "1.00", "high": "1.05", "currency": "CNY"},
         "split": {"low": "0.90", "high": "0.95", "currency": "CNY"}},
        policy)
    assert result["strategy_id"] == "direct"
    assert result["reason"] == "savings_below_threshold"


def test_min_savings_amount_floor_applies():
    policy = {"min_savings_ratio": "0.0001", "min_savings_amount": "0.5",
              "budget_currency": "CNY"}
    # direct 下界 1.00×0.0001≈0 → 取最小节省金额 0.5 → 门槛 0.5;
    # split 上界 0.45 <= 0.50 → 过门槛选 split
    result = ps.choose_strategy(
        [{"id": "direct", "valid": True}, {"id": "split", "valid": True}],
        {"direct": {"low": "1.00", "high": "1.10", "currency": "CNY"},
         "split": {"low": "0.40", "high": "0.45", "currency": "CNY"}},
        policy)
    assert result["strategy_id"] == "split"
    # split 上界 0.60 > 0.50 → 节省不足, 保 direct
    result = ps.choose_strategy(
        [{"id": "direct", "valid": True}, {"id": "split", "valid": True}],
        {"direct": {"low": "1.00", "high": "1.10", "currency": "CNY"},
         "split": {"low": "0.50", "high": "0.60", "currency": "CNY"}},
        policy)
    assert result["strategy_id"] == "direct"
    assert result["reason"] == "savings_below_threshold"


def test_unknown_costs_keep_direct():
    policy = {"min_savings_ratio": "0.15", "min_savings_amount": "0",
              "budget_currency": "CNY"}
    for estimates in ({"direct": None, "split": {"low": "0.6", "high": "0.8",
                                                 "currency": "CNY"}},
                      {"direct": {"low": "1.0", "high": "1.2", "currency": "CNY"},
                       "split": None},
                      {}):
        result = ps.choose_strategy(
            [{"id": "direct", "valid": True}, {"id": "split", "valid": True}],
            estimates, policy)
        assert result["strategy_id"] == "direct", estimates
        assert result["reason"] == "cost_uncertain", estimates


def test_currency_mismatch_is_cost_uncertain():
    policy = {"min_savings_ratio": "0.15", "min_savings_amount": "0",
              "budget_currency": "CNY"}
    result = ps.choose_strategy(
        [{"id": "direct", "valid": True}, {"id": "split", "valid": True}],
        {"direct": {"low": "1.00", "high": "1.30", "currency": "CNY"},
         "split": {"low": "0.10", "high": "0.20", "currency": "USD"}},
        policy)
    assert result["strategy_id"] == "direct"
    assert result["reason"] == "cost_uncertain"


def test_invalid_strategies_cannot_win_by_being_cheap():
    policy = {"min_savings_ratio": "0.15", "min_savings_amount": "0",
              "budget_currency": "CNY"}
    estimates = {"direct": {"low": "1.00", "high": "1.30", "currency": "CNY"},
                 "split": {"low": "0.10", "high": "0.20", "currency": "CNY"}}
    # split 无效(比如缺集成检查): 再便宜也不许赢
    result = ps.choose_strategy(
        [{"id": "direct", "valid": True},
         {"id": "split", "valid": False, "invalid_reason": "missing integration checks"}],
        estimates, policy)
    assert result["strategy_id"] == "direct"
    assert result["reason"] == "only_valid_strategy"
    # 都无效 → 明确失败, 不静默挑一个
    result = ps.choose_strategy(
        [{"id": "direct", "valid": False, "invalid_reason": "x"},
         {"id": "split", "valid": False, "invalid_reason": "y"}],
        estimates, policy)
    assert result["strategy_id"] is None
    assert result["reason"] == "no_valid_strategy"


def test_experimental_split_is_flagged():
    policy = {"min_savings_ratio": "0.15", "min_savings_amount": "0",
              "budget_currency": "CNY"}
    result = ps.choose_strategy(
        [{"id": "direct", "valid": True},
         {"id": "split", "valid": True, "experimental": True}],
        {"direct": {"low": "1.00", "high": "1.30", "currency": "CNY"},
         "split": {"low": "0.60", "high": "0.80", "currency": "CNY"}},
        policy)
    assert result["strategy_id"] == "split"
    assert result["experimental"] is True


# ── choose_channel: 资格/费用/Jev 分字段 ───────────────────────────


def _candidate(name, *, kind="cli", window=32000, cost="0.10", usable=True,
               role_ok=True, tier="mid"):
    return {"provider": name, "model": f"m-{name}", "kind": kind,
            "context_window": window, "estimated_cost": cost,
            "usable": usable, "role_ok": role_ok, "tier": tier}


def _evidence(name, *, status="measured", eligible=True, cases=25,
              lower=0.9, rate=0.95):
    return {"status": status, "empirical_eligible": eligible,
            "distinct_cases": cases, "wilson_lower_bound": lower,
            "first_pass_rate": rate,
            "evidence_ids": [f"{name}:case-{i}" for i in range(3)]}


CONTRACT = {"task_family": "bounded_edit", "risk": "normal", "coupling": "low",
            "max_input_tokens": 8000}


def test_reliable_cheap_candidate_wins_among_eligible():
    candidates = [_candidate("cheap", cost="0.05"),
                  _candidate("mid", cost="0.20"),
                  _candidate("strong", cost="1.00", tier="heavy")]
    evidence = {"cheap": _evidence("cheap"), "mid": _evidence("mid"),
                "strong": _evidence("strong")}
    result = ps.choose_channel(CONTRACT, candidates, evidence, None, {})
    assert result["selected"] == "cheap"
    assert result["by"] == "eligible_cheapest"
    assert result["estimated_cost"] == "0.05"
    assert result["evidence_ids"], "候选证据可追溯"


def test_jev_high_score_cannot_create_eligibility():
    """Jev 高分但实测差: 建议保留为字段, 资格不受影响 — 不选它。"""
    candidates = [_candidate("jev_favored", cost="0.05"),
                  _candidate("measured", cost="0.20")]
    evidence = {"jev_favored": _evidence("jev_favored", status="insufficient",
                                         eligible=False, cases=2, lower=None),
                "measured": _evidence("measured")}
    jev = {"provider": "jev_favored", "fit": 0.95}
    result = ps.choose_channel(CONTRACT, candidates, evidence, jev, {})
    assert result["selected"] == "measured"
    assert result["jev_suggestion"] == jev
    rejected = {r["provider"]: r["reason"] for r in result["rejected"]}
    assert rejected["jev_favored"] == "insufficient_evidence"


def test_no_eligible_candidates_fall_back_conservatively_without_pretense():
    candidates = [_candidate("cheap", tier="light"),
                  _candidate("strong", tier="heavy")]
    evidence = {"cheap": _evidence("cheap", status="insufficient", eligible=False),
                "strong": _evidence("strong", status="insufficient", eligible=False)}
    result = ps.choose_channel(CONTRACT, candidates, evidence, None, {})
    assert result["selected"] == "strong", "保守策略: 无实测资格时用强模型"
    assert result["by"] == "fallback_conservative"
    assert result["calibrated"] is False, "不许伪装成经过校准的选择"


def test_hard_filters_reject_with_explicit_reasons():
    candidates = [
        _candidate("down", usable=False),
        _candidate("wrong_kind", kind="api", role_ok=False),
        _candidate("tiny_window", window=2000),
        _candidate("unknown_price", cost=None),
        _candidate("ok", cost="0.30"),
    ]
    evidence = {c["provider"]: _evidence(c["provider"]) for c in candidates}
    result = ps.choose_channel(CONTRACT, candidates, evidence, None, {})
    rejected = {r["provider"]: r["reason"] for r in result["rejected"]}
    assert rejected["down"] == "unavailable"
    assert rejected["wrong_kind"] == "role_boundary"
    assert rejected["tiny_window"] == "context_window"
    assert rejected["unknown_price"] == "unknown_cost"
    assert result["selected"] == "ok"


def test_unknown_window_rejected_for_contract_runs():
    candidates = [_candidate("unknown_window", window=None), _candidate("ok")]
    evidence = {c["provider"]: _evidence(c["provider"]) for c in candidates}
    result = ps.choose_channel(CONTRACT, candidates, evidence, None, {})
    rejected = {r["provider"]: r["reason"] for r in result["rejected"]}
    assert rejected["unknown_window"] == "context_window_unknown"


def test_high_risk_contract_prefers_strong_channel():
    """高风险不自动降档: cheap 即便 eligible 也不被自动选中。"""
    candidates = [_candidate("cheap", cost="0.05", tier="light"),
                  _candidate("strong", cost="1.0", tier="heavy")]
    evidence = {"cheap": _evidence("cheap"), "strong": _evidence("strong")}
    result = ps.choose_channel({**CONTRACT, "risk": "high"}, candidates,
                               evidence, None, {})
    assert result["selected"] == "strong"
    assert result["by"] == "high_risk_conservative"


def test_budget_overrun_rejects_candidate():
    candidates = [_candidate("pricey", cost="5.00"), _candidate("ok", cost="0.30")]
    evidence = {c["provider"]: _evidence(c["provider"]) for c in candidates}
    result = ps.choose_channel(CONTRACT, candidates, evidence, None,
                               {"max_task_cost": "1.00", "budget_currency": "CNY"})
    rejected = {r["provider"]: r["reason"] for r in result["rejected"]}
    assert rejected["pricey"] == "budget"
    assert result["selected"] == "ok"


def test_no_candidates_at_all_is_explicit_failure():
    result = ps.choose_channel(CONTRACT, [], {}, None, {})
    assert result["selected"] is None
    assert result["reason"] == "no_candidates"


def test_free_unavailable_excluded():
    """免费通道不可用时不冒充候选。"""
    candidates = [_candidate("free", usable=False, cost="0"),
                  _candidate("ok", cost="0.3")]
    evidence = {"free": _evidence("free"), "ok": _evidence("ok")}
    result = ps.choose_channel(CONTRACT, candidates, evidence, None, {})
    rejected = {r["provider"]: r["reason"] for r in result["rejected"]}
    assert rejected["free"] == "unavailable"
    assert result["selected"] == "ok"


# ── normalize_policy: 配置校验 ─────────────────────────────────────


def test_missing_delivery_policy_defaults_to_legacy():
    policy = ps.normalize_policy({})
    assert policy["mode"] == "legacy"
    assert policy["budget"] is None
    assert policy["min_savings_ratio"] == "0.15"
    assert policy["first_pass_lower_bound"] == "0.8"


def test_invalid_policy_shapes_rejected():
    for bad in (
        {"mode": "aggressive"},                       # 未知 mode
        {"mode": "active", "budget": {"limit": "-1", "currency": "CNY"}},
        {"mode": "active", "min_savings_ratio": "-0.2"},
        {"mode": "active", "first_pass_lower_bound": "1.5"},
        {"mode": "active", "budget": {"limit": "nan", "currency": "CNY"}},
        {"mode": "active", "max_plan_repairs": -1},
        {"mode": "active", "baseline_provider": 42},
    ):
        with pytest.raises(ValueError):
            ps.normalize_policy(bad)


def test_budget_conflict_with_legacy_usd_rejected():
    """delivery.budget 与旧 budget_usd 都设置时必须同币种同额, 否则拒绝。"""
    policy = ps.normalize_policy({"budget": {"currency": "CNY", "limit": "10"}})
    assert policy["budget"] == {"currency": "CNY", "limit": "10"}
    # 新预算缺省 → 继承旧 USD 预算
    policy = ps.normalize_policy({}, legacy_budget_usd=7)
    assert policy["budget"] == {"currency": "USD", "limit": "7"}
    # 冲突 → 拒绝, 不静默挑宽松值
    with pytest.raises(ValueError, match="budget"):
        ps.normalize_policy({"budget": {"currency": "CNY", "limit": "10"}},
                            legacy_budget_usd=7)
    # 同额同币种 → 接受
    policy = ps.normalize_policy({"budget": {"currency": "USD", "limit": "7"}},
                                 legacy_budget_usd=7)
    assert policy["budget"]["limit"] == "7"


def test_shadow_and_active_modes_normalize():
    for mode in ("shadow", "active"):
        policy = ps.normalize_policy({"mode": mode})
        assert policy["mode"] == mode
    # max_elapsed_seconds: null 或正整数
    assert ps.normalize_policy({"max_elapsed_seconds": None})["max_elapsed_seconds"] is None
    assert ps.normalize_policy({"max_elapsed_seconds": 600})["max_elapsed_seconds"] == 600
    with pytest.raises(ValueError):
        ps.normalize_policy({"max_elapsed_seconds": -5})


def test_unnamed_candidates_are_rejected_not_selected():
    """F3 自审: 空/缺 provider 名的候选不允许进入选择(也不许被选中)。"""
    candidates = [_candidate("ok", cost="0.30"), {"estimated_cost": "0.1"},
                  {**_candidate("ghost"), "provider": ""}]
    evidence = {"ok": _evidence("ok")}
    result = ps.choose_channel(CONTRACT, candidates, evidence, None, {})
    assert result["selected"] == "ok"
    rejected = {r["provider"]: r["reason"] for r in result["rejected"]}
    assert rejected.get("") == "unnamed"
