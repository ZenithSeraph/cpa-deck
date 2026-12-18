"""USD amount projection and aggregation for Ops responses."""

from decimal import Decimal, InvalidOperation

BASIS = "current-reference-estimate"
RECORDED_BASIS = "billing-recorded-cost"


def decimal(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise ValueError("invalid numeric value")
    try:
        value = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("invalid numeric value") from exc
    if not value.is_finite() or value < 0 or value > Decimal("1e30"):
        raise ValueError("invalid numeric value")
    return value


def unknown(requests=None, excluded=0):
    return {
        "available": False,
        "amountUsd": None,
        "complete": False,
        "currency": "USD",
        "basis": BASIS,
        "unpricedRequests": requests,
        "excludedRequests": excluded,
    }


def known(amount=0, unpriced=0, complete=True, excluded=0):
    return {
        "available": True,
        "amountUsd": float(decimal(amount)),
        "complete": complete,
        "currency": "USD",
        "basis": BASIS,
        "unpricedRequests": unpriced,
        "excludedRequests": excluded,
    }


def project(value):
    """One deep whitelist for public and delegated responses."""
    if not isinstance(value, dict):
        return unknown()
    basis = value.get("basis")

    def result(value):
        if basis == RECORDED_BASIS:
            value["basis"] = basis
        return value

    count = value.get("unpricedRequests")
    count = count if type(count) is int and count >= 0 else None
    excluded = value.get("excludedRequests", 0)
    if type(excluded) is not int or excluded < 0:
        return result(unknown(count))
    if (
        value.get("available") is not True
        or value.get("currency") != "USD"
        or basis not in (BASIS, RECORDED_BASIS)
    ):
        return result(unknown(count, excluded))
    try:
        amount = decimal(value.get("amountUsd"))
    except ValueError:
        return result(unknown(count, excluded))
    complete = value.get("complete") is True and count == 0
    return result(known(amount, count, complete, excluded))


def aggregate(values):
    normalized = [project(value) for value in values]
    bases = {value["basis"] for value in normalized}
    if len(bases) > 1:
        return unknown()
    if bases != {RECORDED_BASIS}:
        return _aggregate_normalized(normalized)
    usable = [value for value in normalized if value["available"]]
    count = (
        sum(value["unpricedRequests"] for value in normalized)
        if all(value["unpricedRequests"] is not None for value in normalized)
        else None
    )
    excluded = sum(value["excludedRequests"] for value in normalized)
    try:
        value = (
            known(
                sum((decimal(item["amountUsd"]) for item in usable), Decimal(0)),
                count,
                all(item["complete"] for item in normalized),
                excluded,
            )
            if usable
            else unknown(count, excluded)
        )
    except ValueError:
        value = unknown(count, excluded)
    value["basis"] = RECORDED_BASIS
    return value


def _aggregate_normalized(values):
    """Private core for already-normalized amount results."""
    values = list(values)
    if not values:
        return known()
    usable = [value for value in values if value["available"]]
    count = (
        sum(value["unpricedRequests"] for value in values)
        if all(value["unpricedRequests"] is not None for value in values)
        else None
    )
    excluded = (
        sum(value["excludedRequests"] for value in values)
        if all(value["excludedRequests"] is not None for value in values)
        else None
    )
    if not usable or (
        any(not value["complete"] for value in values)
        and not any(decimal(value["amountUsd"]) > 0 for value in usable)
    ):
        return unknown(count, excluded or 0)
    amount = sum((decimal(value["amountUsd"]) for value in usable), Decimal(0))
    try:
        return known(amount, count, all(value["complete"] for value in values), excluded or 0)
    except ValueError:
        return unknown(None, excluded or 0)
