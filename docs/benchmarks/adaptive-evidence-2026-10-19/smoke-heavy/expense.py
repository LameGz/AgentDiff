from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


def _to_cents(amount):
    if isinstance(amount, bool):
        raise ValueError(f"invalid amount: {amount!r}")
    try:
        value = amount if isinstance(amount, Decimal) else Decimal(str(amount))
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"invalid amount: {amount!r}") from None
    if not value.is_finite():
        raise ValueError(f"invalid amount: {amount!r}")
    if value < 0:
        raise ValueError(f"negative amount: {amount!r}")
    cents = (value * 100).to_integral_value(rounding=ROUND_HALF_UP)
    return int(cents)


def normalize(rows):
    normalized = []
    seen = set()
    for index, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError(f"row {index} is not a dict")
        if "id" not in row:
            raise ValueError(f"row {index} is missing id")
        row_id = row["id"]
        try:
            duplicate = row_id in seen
        except TypeError:
            raise ValueError(f"row {index} has unhashable id: {row_id!r}") from None
        if duplicate:
            raise ValueError(f"duplicate id: {row_id!r}")
        seen.add(row_id)
        if "category" not in row:
            raise ValueError(f"row {index} is missing category")
        category = row["category"]
        if not isinstance(category, str):
            raise ValueError(f"row {index} has non-string category: {category!r}")
        if "amount" not in row:
            raise ValueError(f"row {index} is missing amount")
        normalized.append(
            {
                "id": row_id,
                "category": category,
                "amount_cents": _to_cents(row["amount"]),
            }
        )
    return normalized


def totals(rows, exclude_categories=()):
    result = {}
    for row in normalize(rows):
        if row["category"] in exclude_categories:
            continue
        result[row["category"]] = result.get(row["category"], 0) + row["amount_cents"]
    return result
