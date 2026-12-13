"""可重放调用费用与预算账本(纯函数, Decimal 计价, 缺失不归零)。

先导实验(2026-10-19)确认的计量缺口: 默认估算按固定 8000/2000 token、
免费通道失败调用没有 usage 也不进事件、Jev 额外 q 请求未计入、CLI 占位
与原生调用可能双计、缺汇率时固定除数 7 冒充市场汇率。

本模块只做三件事, 全部可离线表驱动验证:

- price_call: 一次调用 × 费率快照 → 金额。缓存/推理是否已含在输入/输出
  由费率显式声明; 免费必须有来源; 零价无来源 = unknown, 不是免费。
- project_cost_summary: 事件流重放 → 汇总。call_id 去重(重复上报保留
  原 ID 只记一次), 旧无 ID 事件按 (run, seq) 身份重放一次并标
  legacy_estimate; 金额缺失计入 unknown_calls, 绝不当零。
- budget_decision: 已结算 + 未结清预留 + 新预留 vs 限额。结算替换预留
  而非相加; 未知结算不释放; 币种不一致/输入非法保守拒绝。

金额一律 Decimal, JSON 序列化为字符串。旧 cost_usd 只是兼容投影:
没有可确认美元值时不填伪造金额。执行接线(预留/结算事件的真实发射)在
后续任务统一落地; 本模块先提供可审计的纯口径。
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Optional

_MILLION = Decimal(1_000_000)


def _dec(value) -> Optional[Decimal]:
    """宽松数值 → Decimal; None/NaN/负数/非法格式返回 None(不猜)。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return None
    if not d.is_finite() or d < 0:
        return None
    return d


def _fmt(amount: Optional[Decimal]) -> Optional[str]:
    """Decimal → JSON 字符串; 零统一为 "0", 其余去尾零。"""
    if amount is None:
        return None
    if amount == 0:
        return "0"
    return str(amount.normalize())


def _tokens(usage: dict, keys: tuple[str, ...]) -> Optional[int]:
    for key in keys:
        value = usage.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, int) and value >= 0:
            return value
    return None


def _has_billable_counts(usage: dict) -> bool:
    """Input and output must both be measured; a total cannot price either."""
    return all(_tokens(usage, keys) is not None for keys in (
        ("prompt_tokens", "input_tokens"),
        ("completion_tokens", "output_tokens")))


def _optional_tokens(usage: dict, keys: tuple[str, ...], unknown: list[str]) -> int:
    """Absent optional components use legacy zero; invalid reported ones do not."""
    if not any(key in usage for key in keys):
        return 0
    value = _tokens(usage, keys)
    if value is None:
        unknown.append(keys[0] + "_incomplete")
        return 0
    return value


# ── 单次调用计价 ───────────────────────────────────────────────────


def price_call(call: dict, tariff: dict, fx: dict | None) -> dict:
    """一次模型调用 × 费率快照 → 计价结果(纯函数, 不触碰网络/磁盘)。

    call: model.call 事件形状; usage 支持 OpenAI/Anthropic 字段名;
        provider 实报费用走 call["reported_cost"]={"amount","currency"}。
    tariff: {"currency","input_per_mtok","output_per_mtok",
        "cached_input_per_mtok","cache_included_in_input",
        "cache_write_per_mtok","cache_write_included_in_input",
        "reasoning_included_in_output","free","source"}。free=true 且有
        source 才是"有来源的免费"; 价全 0 而无来源 = 价格未标。
        Cache writes require an explicit inclusion boolean and a sourced rate.
        Raw Anthropic input excludes cache read/creation; normalized inclusive
        totals must explicitly set the inclusion flags. No provider is inferred.
    fx: None 或 {"budget_currency": "CNY", "rates": {"USD->CNY": "7.1"}}。

    返回 {original_amount, currency, budget_amount, budget_currency,
          unknown_components, source}; 未知项进 unknown_components,
    金额 None, 绝不补零。
    """
    unknown: list[str] = []
    budget_currency = str((fx or {}).get("budget_currency") or "") or None
    original: Optional[Decimal] = None
    currency: Optional[str] = None
    source = "unknown"

    reported = call.get("reported_cost") if isinstance(call, dict) else None
    if isinstance(reported, dict):
        amount = _dec(reported.get("amount"))
        rcurrency = str(reported.get("currency") or "").upper() or None
        if amount is not None and rcurrency:
            original, currency, source = amount, rcurrency, "provider_reported"
        else:
            unknown.append("reported_cost_incomplete")

    tariff = tariff or {}
    if original is None:
        free = tariff.get("free") is True
        tsource = str(tariff.get("source") or "").strip()
        if free and tsource:
            original, currency, source = Decimal(0), None, "free_declared"
        else:
            usage = call.get("usage") if isinstance(call.get("usage"), dict) else {}
            if call.get("usage_missing") is True or not usage:
                unknown.append("usage")
            elif not _has_billable_counts(usage):
                # Missing input/output is unknown, even when total is reported.
                unknown.append("usage_incomplete")
            pin = _dec(tariff.get("input_per_mtok"))
            pout = _dec(tariff.get("output_per_mtok"))
            tcurrency = str(tariff.get("currency") or "").upper() or None
            # B4: 价目必须有来源 — 无来源的价(哪怕全 0)不能当"已验证免费"
            if (free and not tsource) or pin is None or pout is None \
                    or not tcurrency or not tsource:
                if "usage" not in unknown and "usage_incomplete" not in unknown:
                    unknown.append("price_unsourced")
            if not unknown:
                input_t = _tokens(usage, ("prompt_tokens", "input_tokens"))
                output_t = _tokens(usage, ("completion_tokens", "output_tokens"))
                cached_t = _optional_tokens(
                    usage, ("cache_read_tokens", "cached_input_tokens",
                            "cache_read_input_tokens", "prompt_tokens_cached"), unknown)
                written_t = _optional_tokens(
                    usage, ("cache_write_tokens", "cache_creation_input_tokens"), unknown)
                reasoning_t = _optional_tokens(usage, ("reasoning_tokens",), unknown)
                pcache = _dec(tariff.get("cached_input_per_mtok"))
                pwrite = _dec(tariff.get("cache_write_per_mtok"))
                write_included = tariff.get("cache_write_included_in_input")
                if cached_t and pcache is None:
                    unknown.append("cached_price_missing")
                if written_t:
                    if pwrite is None:
                        unknown.append("cache_write_price_missing")
                    if not isinstance(write_included, bool):
                        unknown.append("cache_write_semantics_missing")
                # Subtract included components once, then bill read/create at
                # their own prices. Exclusive raw counts are simply added.
                fresh_t = input_t
                if tariff.get("cache_included_in_input"):
                    fresh_t -= cached_t
                if write_included is True:
                    fresh_t -= written_t
                if fresh_t < 0:
                    unknown.append("cache_exceeds_input")
                if not unknown:
                    amount = (Decimal(fresh_t) * pin + Decimal(output_t) * pout
                              + Decimal(cached_t) * (pcache or 0)
                              + Decimal(written_t) * (pwrite or 0)) / _MILLION
                    if not tariff.get("reasoning_included_in_output"):
                        if reasoning_t:
                            amount += Decimal(reasoning_t) * pout / _MILLION
                    original, currency, source = amount, tcurrency, "tariff"

    budget: Optional[Decimal] = None
    if original is not None and budget_currency:
        if currency is None:  # free_declared: 任何预算币种下都是 0
            budget = Decimal(0)
        elif currency == budget_currency:
            budget = original
        else:
            rate = _fx_rate(fx or {}, currency, budget_currency)
            if rate is None:
                unknown.append("fx")
            else:
                budget = original * rate
    return {"original_amount": _fmt(original), "currency": currency,
            "budget_amount": _fmt(budget), "budget_currency": budget_currency,
            "unknown_components": unknown, "source": source}


def _fx_rate(fx: dict, src: str, dst: str) -> Optional[Decimal]:
    rates = fx.get("rates") if isinstance(fx.get("rates"), dict) else {}
    for key, value in rates.items():
        parts = str(key).split("->")
        if len(parts) != 2:
            continue
        a, b = parts[0].strip().upper(), parts[1].strip().upper()
        rate = _dec(value)
        if rate is None or rate == 0:
            continue
        if (a, b) == (src, dst):
            return rate
        if (a, b) == (dst, src):
            return Decimal(1) / rate
    return None


# ── 事件重放汇总 ───────────────────────────────────────────────────


def _event_amount(event: dict) -> tuple[Optional[Decimal], Optional[str], str]:
    """单条调用事实 → (金额, 币种, 来源); 金额未知金额为 None。"""
    priced = event.get("priced")
    if isinstance(priced, dict):
        return _dec(priced.get("amount")), \
            str(priced.get("currency") or "").upper() or None, \
            str(priced.get("source") or "priced")
    cost_usd = _dec(event.get("cost_usd"))
    if cost_usd is not None and str(event.get("cost_source") or "") != "none":
        return cost_usd, "USD", str(event.get("cost_source") or "legacy_estimate")
    return None, None, "unknown"


def project_cost_summary(events: list[dict], currency: str) -> dict:
    """重放事件流 → 费用汇总(去重, 缺失可见, 缺值不归零)。

    - 有 call_id 的事件按 call_id 去重(重复上报只记一次); 旧无 ID 事件
      按 (run, seq) 身份各重放一次, 计入 legacy_estimate_calls;
    - usage 携带 native 子调用(cli_native)时按子调用 call_id 展开计价,
      外层占位不单独计价, 也不与子调用双计;
    - total_amount 只汇总目标币种下已知金额; 存在未知金额调用时
      has_unknown=True; cost_usd 兼容投影: 无可确认美元值时为 None。
    """
    currency = str(currency or "").upper()
    seen_calls: set[str] = set()
    seen_legacy: set[tuple] = set()
    settled_by_call: dict[str, tuple[Decimal, str]] = {}
    for event in events:
        if event.get("type") == "project.cost.settled":
            cid = event.get("call_id")
            amount = _dec(event.get("amount"))
            scurrency = str(event.get("currency") or "").upper()
            if cid and amount is not None and cid not in settled_by_call:
                settled_by_call[str(cid)] = (amount, scurrency)

    calls = known = unknown = legacy = unconverted = 0
    total = Decimal(0)
    usd_total = Decimal(0)
    usd_known = False
    native_calls = 0
    by_currency: dict[str, Decimal] = {}

    def account(amount: Decimal, ccy: Optional[str]) -> None:
        """已知金额入账: 目标币种进 total, 外币单列并计为未换算。"""
        nonlocal known, unconverted, total, usd_total, usd_known
        known += 1
        if ccy == currency:
            total += amount
        else:
            unconverted += 1
            key = ccy or "unknown"
            by_currency[key] = by_currency.get(key, Decimal(0)) + amount
        if ccy == "USD":
            usd_total += amount
            usd_known = True

    for event in events:
        if event.get("type") != "model.call":
            continue
        call_id = event.get("call_id")
        if call_id is not None:
            if str(call_id) in seen_calls:
                continue
            seen_calls.add(str(call_id))
        else:
            identity = (event.get("run"), event.get("seq"))
            if identity in seen_legacy:
                continue
            seen_legacy.add(identity)
            legacy += 1
        calls += 1
        usage = event.get("usage") if isinstance(event.get("usage"), dict) else {}
        native = usage.get("native") if isinstance(usage.get("native"), list) else None
        if native:
            native_ids = [str(entry.get("call_id")) for entry in native
                          if isinstance(entry, dict) and entry.get("call_id")]
            if native_ids and all(nid in seen_calls for nid in native_ids):
                continue  # 子调用已单独落过事实, 该占位是重复上报
            for nid in native_ids:
                if nid not in seen_calls:
                    if nid in settled_by_call:  # 结算金额权威
                        amount, ccy = settled_by_call[nid]
                        account(amount, ccy)
                    else:
                        unknown += 1
                seen_calls.add(nid)
            native_calls += len(native_ids)
            continue  # 子调用单独展开; 外层占位不计价不双计
        amount, ccy, source = _event_amount(event)
        if call_id is not None and str(call_id) in settled_by_call:
            amount, ccy = settled_by_call[str(call_id)]
            source = "settled"
        if amount is None:
            unknown += 1
            continue
        account(amount, ccy)

    payload = {
        "currency": currency,
        "calls": calls,
        "known_calls": known,
        "unknown_calls": unknown,
        "unconverted_calls": unconverted,
        "legacy_estimate_calls": legacy,
        "native_subcalls": native_calls,
        # B5: 存在未换算外币时目标币种总额不可结算 → None, 按原币分列;
        # 不能拿"原币已知"冒充"目标币种完整总额", 也不用 0 充数
        "total_amount": (None if unconverted
                         else (_fmt(total) if (known or not calls) else None)),
        "by_currency": {k: _fmt(v) for k, v in by_currency.items()},
        "has_unknown": unknown > 0 or unconverted > 0,
        "cost_usd": _fmt(usd_total) if usd_known else None,
        "settled_calls": len(settled_by_call),
    }
    if not calls:
        payload["total_amount"] = "0"
    return payload


# ── 预算决策 ───────────────────────────────────────────────────────


def budget_decision(events: list[dict], proposed: dict, limit: dict) -> dict:
    """已结算 + 未结清预留 + 新预留 vs 限额 → allow/reason(纯重放)。

    - 结算(settled)替换对应预留(reserved)而非相加; 同一预留的重复结算
      只记第一次; 结算金额未知时预留保持未结清(不释放);
    - 预留未结算(如崩溃后响应未知)持续占用, 不能自动重发新的付费调用
      把投影压回去;
    - 组件币种必须与限额币种一致(换算是调用方职责, 这里不猜汇率);
      proposed/limit 非法(缺失/负/NaN)或金额未知 → 保守拒绝。
    """
    def fail(reason: str) -> dict:
        return {"allow": False, "reason": reason, "projected_amount": None,
                "settled_amount": None, "outstanding_amount": None}

    limit_amount = _dec((limit or {}).get("amount"))
    limit_currency = str((limit or {}).get("currency") or "").upper()
    proposed_amount = _dec((proposed or {}).get("amount"))
    proposed_currency = str((proposed or {}).get("currency") or "").upper()
    if limit_amount is None or not limit_currency:
        return fail("invalid_limit")
    if proposed_amount is None or not proposed_currency:
        return fail("invalid_proposed")

    reservations: dict[str, dict] = {}
    standalone_settled: list[tuple[Decimal, str]] = []
    standalone_unknown = False
    seen_standalone_calls: set[str] = set()
    for event in events:
        etype = event.get("type")
        if etype == "project.cost.reserved":
            rid = event.get("reservation_id")
            if rid and rid not in reservations:
                amount = _dec(event.get("amount"))
                reservations[str(rid)] = {
                    "amount": amount,
                    "currency": str(event.get("currency") or "").upper()}
        elif etype == "project.cost.settled":
            rid = event.get("reservation_id")
            amount = _dec(event.get("amount"))
            scurrency = str(event.get("currency") or "").upper()
            if rid and rid in reservations:
                slot = reservations[rid]
                if slot.get("settled") is None:
                    if amount is None:
                        slot["unknown_settled"] = True  # 未知结算不释放预留
                    else:
                        slot["settled"] = amount
                        slot["currency"] = scurrency or slot["currency"]
            elif amount is None:
                # B6: 无预留的未知结算 = 未解决负债, 保守阻断新付费派发
                standalone_unknown = True
            else:  # 无对应预留的独立结算照实累计, 按 call_id 去重
                cid = event.get("call_id")
                if cid:
                    if str(cid) in seen_standalone_calls:
                        continue
                    seen_standalone_calls.add(str(cid))
                standalone_settled.append((amount, scurrency))

    if standalone_unknown:
        return fail("unknown_outstanding")

    settled_total = Decimal(0)
    outstanding = Decimal(0)
    for slot in reservations.values():
        if slot.get("settled") is not None:
            settled_total += slot["settled"]
            if slot["currency"] != limit_currency:
                return fail("currency_mismatch")
        elif slot["amount"] is None or slot.get("unknown_settled"):
            return fail("unknown_outstanding")
        else:
            if slot["currency"] != limit_currency:
                return fail("currency_mismatch")
            outstanding += slot["amount"]
    for amount, scurrency in standalone_settled:
        if scurrency != limit_currency or not scurrency:
            return fail("currency_mismatch")
        settled_total += amount
    if proposed_currency != limit_currency:
        return fail("currency_mismatch")
    projected = settled_total + outstanding + proposed_amount
    return {"allow": projected <= limit_amount,
            "reason": "ok" if projected <= limit_amount else "over_budget",
            "projected_amount": _fmt(projected),
            "settled_amount": _fmt(settled_total),
            "outstanding_amount": _fmt(outstanding)}
