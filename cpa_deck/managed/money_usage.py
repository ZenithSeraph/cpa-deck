"""Project USD amounts without mixing estimates and recorded costs."""

from decimal import Decimal

from .. import ledger

BASIS = "current-reference-estimate"
RECORDED_BASIS = ledger.BASIS


def unknown(requests=None, excluded=0):
    item = ledger.unknown(requests, excluded)
    item["basis"] = BASIS
    return item


def known(amount=0, unpriced=0, complete=True, excluded=0):
    item = ledger.known(amount, unpriced, complete, excluded)
    item["basis"] = BASIS
    return item


def project(value):
    """One deep whitelist for public and delegated responses."""
    if not isinstance(value, dict):
        return unknown()
    basis = value.get("basis")
    recorded = basis == RECORDED_BASIS
    count = value.get("unpricedRequests")
    count = count if type(count) is int and count >= 0 else None
    excluded = value.get("excludedRequests", 0)
    missing = ledger.unknown if recorded else unknown
    if type(excluded) is not int or excluded < 0:
        return missing(count)
    if (
        value.get("available") is not True
        or value.get("currency") != "USD"
        or basis not in (BASIS, RECORDED_BASIS)
    ):
        return missing(count, excluded)
    priced = ledger.known if recorded else known
    try:
        return priced(value.get("amountUsd"), count, value.get("complete") is True, excluded)
    except ValueError:
        return missing(count, excluded)


def aggregate(values):
    """A recorded zero is evidence even when the other rows have no price."""
    basis = None
    amount = Decimal(0)
    count = excluded = 0
    usable = False
    complete = True
    for value in values:
        row = project(value)
        if basis is not None and row["basis"] != basis:
            return unknown()
        basis = row["basis"]
        count = (
            None
            if count is None or row["unpricedRequests"] is None
            else count + row["unpricedRequests"]
        )
        excluded += row["excludedRequests"]
        complete = complete and row["complete"]
        if row["available"]:
            usable = True
            amount += ledger._amount(row["amountUsd"])
    if basis is None:
        return known()
    if basis == RECORDED_BASIS:
        if not usable:
            return ledger.unknown(count, excluded)
        try:
            return ledger.known(amount, count, complete, excluded)
        except ValueError:
            return ledger.unknown(count, excluded)
    if not usable or (not complete and not amount):
        return unknown(count, excluded)
    try:
        return known(amount, count, complete, excluded)
    except ValueError:
        return unknown(None, excluded)
