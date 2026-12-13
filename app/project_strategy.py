"""能力适配策略: direct/split 比较与确定性选人(纯函数, 零模型调用)。

设计§7 的三条铁律:
- 资格、费用、Jev 建议分字段(D3): Jev 分数不能凭空变成实测资格,
  样本不足不能变成 empirical_eligible; 无资格时的保守选择明确标
  fallback_conservative/calibrated=False, 不伪装成经过校准。
- 自动选 split(§7.3) 须 split费用上界 <= direct费用下界 -
  max(direct下界×min_savings_ratio, 最小节省金额), 且区间不重叠;
  重叠或关键成本 unknown → cost_uncertain 默认 direct。
- 无合法策略明确失败(strategy_id=None), 无候选明确失败
  (selected=None), 不静默挑一个。

估算区间只是决策输入, 不是账单上限; 逐节点成功率不在这里相乘。
接线(shadow/active)由调用方按 policy.mode 决定; 本模块不发起任何
HTTP 请求, shadow 复用同一输入重算即零额外调用。
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Optional

DEFAULTS = {"mode": "legacy", "min_savings_ratio": "0.15",
            "min_savings_amount": "0", "min_distinct_cases": 20,
            "min_project_families": 3, "first_pass_lower_bound": "0.8",
            "evidence_max_age_days": 30, "max_plan_repairs": 1,
            "max_context_supplements": 1, "max_elapsed_seconds": None,
            "soft_worker_limit": 8, "soft_depth_limit": 3,
            "baseline_provider": None}
_MODES = ("legacy", "shadow", "active")


def _dec(value) -> Optional[Decimal]:
    if value is None or isinstance(value, bool):
        return None
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return d if d.is_finite() else None


def _positive_int(value, field, allow_none=False):
    if value is None and allow_none:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        if allow_none and isinstance(value, int) and not isinstance(value, bool) \
                and value > 0:
            return value
        raise ValueError(f"delivery.{field}: expected positive integer"
                         + (" or null" if allow_none else ""))
    return value


def normalize_policy(raw: dict | None, legacy_budget_usd=None) -> dict:
    """routing.json policy.delivery 原始配置 → 纯函数 policy。

    非法值(未知 mode/负数/NaN/越界概率/非法 provider)一律 ValueError —
    配置错误必须显式修, 不能静默回落。缺省字段才回默认; 与旧 budget_usd
    冲突(都设置且不同币种或不同额)拒绝, 不挑宽松值。
    """
    raw = raw or {}
    if not isinstance(raw, dict):
        raise ValueError("delivery policy: expected object")
    out = dict(DEFAULTS)
    mode = raw.get("mode", "legacy")
    if mode not in _MODES:
        raise ValueError(f"delivery.mode: expected one of {_MODES}, got {mode!r}")
    out["mode"] = mode

    ratio = _dec(raw.get("min_savings_ratio", DEFAULTS["min_savings_ratio"]))
    if ratio is None or not Decimal(0) < ratio <= Decimal(1):
        raise ValueError("delivery.min_savings_ratio: expected 0 < value <= 1")
    amount = _dec(raw.get("min_savings_amount", DEFAULTS["min_savings_amount"]))
    if amount is None or amount < 0:
        raise ValueError("delivery.min_savings_amount: expected >= 0")
    bound = _dec(raw.get("first_pass_lower_bound", DEFAULTS["first_pass_lower_bound"]))
    if bound is None or not Decimal(0) < bound <= Decimal(1):
        raise ValueError("delivery.first_pass_lower_bound: expected 0 < value <= 1")
    out.update(min_savings_ratio=str(ratio), min_savings_amount=str(amount),
               first_pass_lower_bound=str(bound))

    budget = raw.get("budget")
    if budget is not None:
        if not isinstance(budget, dict):
            raise ValueError("delivery.budget: expected object with currency+limit")
        limit = _dec(budget.get("limit"))
        currency = str(budget.get("currency") or "").upper()
        if limit is None or not currency or limit < 0:
            raise ValueError("delivery.budget: invalid limit/currency")
        if legacy_budget_usd is not None:
            legacy = _dec(legacy_budget_usd)
            if currency != "USD" or legacy is None or legacy != limit:
                raise ValueError(
                    "delivery.budget conflicts with legacy budget_usd; both set "
                    "must be same currency and amount")
        out["budget"] = {"currency": currency, "limit": str(limit)}
    elif legacy_budget_usd is not None:
        legacy = _dec(legacy_budget_usd)
        if legacy is None or legacy < 0:
            raise ValueError("legacy budget_usd: invalid")
        out["budget"] = {"currency": "USD", "limit": str(legacy)}
    else:
        out["budget"] = None

    out["max_plan_repairs"] = _bounded_int(
        raw.get("max_plan_repairs", 1), 0, 10, "max_plan_repairs")
    out["max_context_supplements"] = _bounded_int(
        raw.get("max_context_supplements", 1), 0, 10, "max_context_supplements")
    out["evidence_max_age_days"] = _positive_int(
        raw.get("evidence_max_age_days", 30), "evidence_max_age_days")
    out["min_distinct_cases"] = _positive_int(
        raw.get("min_distinct_cases", 20), "min_distinct_cases")
    out["min_project_families"] = _positive_int(
        raw.get("min_project_families", 3), "min_project_families")
    out["soft_worker_limit"] = _positive_int(
        raw.get("soft_worker_limit", 8), "soft_worker_limit")
    out["soft_depth_limit"] = _positive_int(
        raw.get("soft_depth_limit", 3), "soft_depth_limit")
    elapsed = raw.get("max_elapsed_seconds")
    if elapsed is not None and (isinstance(elapsed, bool) or not isinstance(elapsed, int)
                                or elapsed < 1):
        raise ValueError("delivery.max_elapsed_seconds: positive integer or null")
    out["max_elapsed_seconds"] = elapsed
    baseline = raw.get("baseline_provider")
    if baseline is not None and not isinstance(baseline, str):
        raise ValueError("delivery.baseline_provider: string provider name or null")
    out["baseline_provider"] = baseline
    out["budget_currency"] = out["budget"]["currency"] if out["budget"] else None
    return out


def _bounded_int(value, low, high, field):
    if isinstance(value, bool) or not isinstance(value, int) \
            or not low <= value <= high:
        raise ValueError(f"delivery.{field}: expected integer {low}..{high}")
    return value


# ── direct vs split ────────────────────────────────────────────────


def choose_strategy(strategies: list[dict], estimates: dict, policy: dict) -> dict:
    """两方案费用区间比较 → {strategy_id, reason, experimental?}。

    - 无效方案不能因便宜入选; 都无效明确失败;
    - split 自动入选须区间不重叠且满足保守节省门槛;
    - 关键成本 unknown / 币种不一致 → cost_uncertain, 默认 direct。
    """
    valid = {s["id"]: s for s in strategies
             if isinstance(s, dict) and s.get("id") in ("direct", "split")
             and s.get("valid") is True}
    if not valid:
        return {"strategy_id": None, "reason": "no_valid_strategy",
                "experimental": False}
    if "direct" not in valid:
        return {"strategy_id": None, "reason": "no_valid_strategy",
                "experimental": False}
    if "split" not in valid:
        return {"strategy_id": "direct", "reason": "only_valid_strategy",
                "experimental": False}
    direct = estimates.get("direct") if isinstance(estimates, dict) else None
    split = estimates.get("split") if isinstance(estimates, dict) else None
    currency = (policy or {}).get("budget_currency")
    for est in (direct, split):
        if not isinstance(est, dict):
            return {"strategy_id": "direct", "reason": "cost_uncertain",
                    "experimental": False}
        low, high = _dec(est.get("low")), _dec(est.get("high"))
        if low is None or high is None or low > high \
                or str(est.get("currency") or "").upper() != currency:
            return {"strategy_id": "direct", "reason": "cost_uncertain",
                    "experimental": False}
    d_low, d_high = _dec(direct["low"]), _dec(direct["high"])
    s_low, s_high = _dec(split["low"]), _dec(split["high"])
    overlap = s_low <= d_high and d_low <= s_high
    if overlap:
        return {"strategy_id": "direct", "reason": "cost_uncertain",
                "experimental": False}
    ratio = _dec((policy or {}).get("min_savings_ratio") or "0.15")
    floor = _dec((policy or {}).get("min_savings_amount") or "0")
    threshold = d_low * ratio
    if threshold < floor:
        threshold = floor
    if s_high <= d_low - threshold:
        return {"strategy_id": "split", "reason": "meets_savings",
                "experimental": bool(valid["split"].get("experimental"))}
    return {"strategy_id": "direct", "reason": "savings_below_threshold",
            "experimental": False}


# ── 确定性选人 ─────────────────────────────────────────────────────


def _fmt(amount: Optional[Decimal]) -> Optional[str]:
    if amount is None:
        return None
    return str(amount.normalize()) if amount != 0 else "0"


def choose_channel(contract: dict, candidates: list[dict], evidence: dict,
                   jev_suggestion: dict | None, policy: dict) -> dict:
    """硬过滤 → 实测资格 → 费用比较 → {selected, by, rejected, ...}。

    硬过滤(§7.1 顺序): 可用性/角色边界/窗口(契约按 max_input_tokens,
    窗口未知也算不过)/预算。资格只认 evidence 里的 empirical_eligible;
    Jev 建议原样保留在 jev_suggestion 字段, 不参与资格判定。
    高风险契约不自动降档(high_risk_conservative)。无资格候选时保守选
    最强通道并标 calibrated=False — 不伪装成校准选择。
    """
    result = {"selected": None, "by": None, "reason": None,
              "rejected": [], "evidence_ids": [], "estimated_cost": None,
              "jev_suggestion": jev_suggestion, "calibrated": None}
    if not candidates:
        result["reason"] = "no_candidates"
        return result
    need = int((contract or {}).get("max_input_tokens") or 0)
    max_cost = _dec((policy or {}).get("max_task_cost"))
    evidence = evidence or {}
    pool: list[dict] = []
    for cand in candidates:
        name = str(cand.get("provider") or "")
        if not name:
            result["rejected"].append({"provider": "", "reason": "unnamed"})
            continue
        reason = None
        if cand.get("usable") is False:
            reason = "unavailable"
        elif cand.get("role_ok") is False:
            reason = "role_boundary"
        elif need > 0 and cand.get("context_window") is None:
            reason = "context_window_unknown"
        elif need > 0 and isinstance(cand.get("context_window"), int) \
                and cand["context_window"] < need:
            reason = "context_window"
        elif max_cost is not None and _dec(cand.get("estimated_cost")) is not None \
                and _dec(cand["estimated_cost"]) > max_cost:
            reason = "budget"
        elif _dec(cand.get("estimated_cost")) is None:
            # 新选择器是经济性比较: 费用未知无法参与(免费必须是有来源的 0)
            reason = "unknown_cost"
        if reason:
            result["rejected"].append({"provider": name, "reason": reason})
            continue
        pool.append(cand)
    if not pool:
        result["reason"] = "no_candidates"
        return result
    for cand in pool:
        ev = evidence.get(cand["provider"]) or {}
        ids = ev.get("evidence_ids") or []
        result["evidence_ids"].extend(ids[:5])

    def tier_rank(cand):
        return {"light": 0, "mid": 1, "heavy": 2, "ultra": 3}.get(
            str(cand.get("tier") or "mid"), 1)

    def strongest(pool_list):
        return sorted(pool_list, key=lambda c: (-tier_rank(c), str(c["provider"])))[0]

    if (contract or {}).get("risk") == "high":
        best = strongest(pool)
        result.update(selected=best["provider"], by="high_risk_conservative",
                      estimated_cost=_fmt(_dec(best.get("estimated_cost"))),
                      calibrated=False)
        return result
    eligible = [c for c in pool
                if (evidence.get(c["provider"]) or {}).get("empirical_eligible")]
    if not eligible:
        best = strongest(pool)
        result.update(selected=best["provider"], by="fallback_conservative",
                      estimated_cost=_fmt(_dec(best.get("estimated_cost"))),
                      calibrated=False)
        return result
    best = sorted(eligible, key=lambda c: (_dec(c.get("estimated_cost"))
                                           if _dec(c.get("estimated_cost")) is not None
                                           else Decimal(10) ** 12,
                                           str(c["provider"])))[0]
    result.update(selected=best["provider"], by="eligible_cheapest",
                  estimated_cost=_fmt(_dec(best.get("estimated_cost"))),
                  calibrated=True)
    for cand in pool:
        if cand is best or cand in eligible:
            continue
        result["rejected"].append(
            {"provider": cand["provider"], "reason": "insufficient_evidence"})
    return result
