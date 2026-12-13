"""Invoice reconciliation core. Python 3.12 standard library only."""

import re
from decimal import Decimal, localcontext

_AMOUNT_RE = re.compile(r"[+-]?[0-9]+(?:\.[0-9]{1,2})?")
_CENT = Decimal("0.01")
_MIN_PREC = 50
_FIELDS = ("id", "account", "amount")


def _validate_text(value, field):
    if not isinstance(value, str):
        raise TypeError(
            "field %r must be str, got %s" % (field, type(value).__name__)
        )
    if value == "":
        raise ValueError("field %r must be a non-empty str" % field)
    return value


def _validate_amount(value):
    if not isinstance(value, str):
        raise TypeError(
            "field 'amount' must be str, got %s" % type(value).__name__
        )
    if _AMOUNT_RE.fullmatch(value) is None:
        raise ValueError("field 'amount' is not a valid amount: %r" % value)
    return Decimal(value)


def reconcile_events(events):
    if not isinstance(events, list):
        raise TypeError("events must be list, got %s" % type(events).__name__)

    parsed = []
    for index, event in enumerate(events):
        if not isinstance(event, dict):
            raise TypeError(
                "event at index %d must be dict, got %s"
                % (index, type(event).__name__)
            )
        missing = [f for f in _FIELDS if f not in event]
        if missing:
            raise ValueError(
                "event at index %d missing field(s): %s"
                % (index, ", ".join(missing))
            )
        eid = _validate_text(event["id"], "id")
        account = _validate_text(event["account"], "account")
        amount_text = event["amount"]
        amount = _validate_amount(amount_text)
        parsed.append((eid, account, amount, len(amount_text)))

    prec = max(_MIN_PREC, sum(length for _, _, _, length in parsed) + 10)

    seen = {}
    totals = {}
    applied = 0
    duplicates = 0
    balances = {}
    with localcontext() as ctx:
        ctx.prec = prec
        for eid, account, amount, _ in parsed:
            first = seen.get(eid)
            if first is None:
                seen[eid] = (account, amount)
                totals[account] = totals.get(account, Decimal(0)) + amount
                applied += 1
            else:
                prev_account, prev_amount = first
                if prev_account != account or prev_amount != amount:
                    raise ValueError("conflicting content for id %r" % eid)
                duplicates += 1

        for account in sorted(totals):
            total = totals[account].quantize(_CENT)
            if total == 0:
                total = total.copy_abs()
            balances[account] = str(total)

    return {
        "balances": balances,
        "applied": applied,
        "duplicates": duplicates,
    }
