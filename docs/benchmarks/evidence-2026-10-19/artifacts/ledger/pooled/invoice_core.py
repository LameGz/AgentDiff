"""Ledger reconciliation over an event list.

Public API:
    reconcile_events(events) -> {"balances": {...}, "applied": int, "duplicates": int}
"""

import re
from decimal import Decimal, localcontext

_AMOUNT_RE = re.compile(r"[+-]?[0-9]+(?:\.[0-9]{1,2})?", re.ASCII)
_REQUIRED_FIELDS = ("id", "account", "amount")
# Ample precision so 80-digit integer amounts (and sums of many of them)
# accumulate exactly; default precision of 28 would round and corrupt results.
_PRECISION = 1000


def reconcile_events(events):
    if not isinstance(events, list):
        raise TypeError("events must be a list")

    totals = {}
    seen = {}
    applied = 0
    duplicates = 0

    with localcontext() as ctx:
        ctx.prec = _PRECISION
        for event in events:
            _validate_event(event)

            event_id = event["id"]
            account = event["account"]
            amount = event["amount"]

            value = Decimal(amount)

            previous = seen.get(event_id)
            if previous is not None:
                previous_account, previous_value = previous
                if previous_account != account or previous_value != value:
                    raise ValueError(
                        "event id %r appears with conflicting content" % (event_id,)
                    )
                duplicates += 1
                continue

            seen[event_id] = (account, value)
            applied += 1
            totals[account] = totals.get(account, Decimal(0)) + value

        balances = {}
        for account in sorted(totals):
            total = totals[account]
            if total == 0:
                balances[account] = "0.00"
            else:
                balances[account] = format(total, ".2f")

    return {"balances": balances, "applied": applied, "duplicates": duplicates}


def _validate_event(event):
    if not isinstance(event, dict):
        raise TypeError("each event must be a dict")

    for field in _REQUIRED_FIELDS:
        if field not in event:
            raise ValueError("event is missing required field %r" % (field,))

    event_id = event["id"]
    account = event["account"]
    amount = event["amount"]

    if not isinstance(event_id, str):
        raise TypeError("event field 'id' must be a str")
    if not isinstance(account, str):
        raise TypeError("event field 'account' must be a str")
    if not isinstance(amount, str):
        raise TypeError("event field 'amount' must be a str")

    if event_id == "":
        raise ValueError("event field 'id' must be a non-empty str")
    if account == "":
        raise ValueError("event field 'account' must be a non-empty str")

    if _AMOUNT_RE.fullmatch(amount) is None:
        raise ValueError("event field 'amount' is not a valid decimal: %r" % (amount,))
