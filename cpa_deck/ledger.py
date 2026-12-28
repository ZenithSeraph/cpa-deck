"""Read recorded Key Billing amounts without repricing or Keeper fallbacks."""

from contextlib import closing
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import time
from types import SimpleNamespace

BASIS = "billing-recorded-cost"
QUERY_BUDGET_SECONDS = 2
MAX_GROUPS = 50000
# Native caller scopes are ASCII hashes. Require a visible ASCII character before
# grouping or sampling, including for legacy identifiers. Internal calls can have
# no client scope, even when Billing has recorded tokens or a cost.
CLIENT_SCOPE_SQL = "scope GLOB '*[!-~]*'"
MAX_AMOUNT = Decimal("1e30")
_MAX_USD = float(MAX_AMOUNT)
# Share the fixed column names across all key/model groups in both windows.
_WINDOWS = tuple(
    SimpleNamespace(
        **{
            field: f"{field}_{hours}h"
            for field in (
                "requests",
                "failures",
                "successes",
                "total_tokens",
                "amount",
                "money",
                "invalid",
                "issues",
            )
        }
    )
    for hours in (24, 72)
)
TOKEN_FIELDS = (
    "uncached_input_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "billed_output_tokens",
)
# Billing persists Fast-mode costs in total_cost and marks the source. Do
# not apply the multiplier again or certify unknown suffixes as complete.
PRICE_SOURCES = ("custom", "builtin", "reference", "custom:x2.5", "builtin:x2.5", "reference:x2.5")
REQUIRED_COLUMNS = frozenset(
    (
        "at",
        "scope",
        "billing_model",
        "upstream_model",
        "failed",
        "total_cost",
        "currency",
        "accounting_quality",
        "price_source",
        *TOKEN_FIELDS,
    )
)


def _amount(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, str, Decimal)):
        raise ValueError("invalid amount")
    try:
        result = value if type(value) is Decimal else Decimal(str(value))
    except InvalidOperation as error:
        raise ValueError("invalid amount") from error
    if not result.is_finite() or not 0 <= result <= MAX_AMOUNT:
        raise ValueError("invalid amount")
    return result


def known(amount=0, unpriced=0, complete=True, excluded=0):
    if unpriced is not None and (type(unpriced) is not int or unpriced < 0):
        raise ValueError("invalid request count")
    if type(excluded) is not int or excluded < 0:
        raise ValueError("invalid excluded count")
    # The wire format is a float. Avoid converting already bounded JSON
    # numbers to text and back. Sums still use the exact decimal path above.
    if type(amount) is not float or not 0 <= amount <= _MAX_USD:
        amount = float(_amount(amount))
    return {
        "available": True,
        "amountUsd": amount,
        "complete": bool(complete and unpriced == 0 and excluded == 0),
        "currency": "USD",
        "basis": BASIS,
        "unpricedRequests": unpriced,
        "excludedRequests": excluded,
    }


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


def _epoch_ns(value):
    if isinstance(value, datetime):
        if value.tzinfo is None:
            raise ValueError("timezone required")
        instant = value.astimezone(timezone.utc)
        epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
        delta = instant - epoch
        return (delta.days * 86400 + delta.seconds) * 1_000_000_000 + delta.microseconds * 1000
    if not isinstance(value, str):
        raise ValueError("invalid timestamp")
    match = re.fullmatch(
        r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{1,9}))?(Z|[+-]\d{2}:\d{2})", value
    )
    if not match:
        raise ValueError("invalid timestamp")
    base, fraction, offset = match.groups()
    base_ns = _epoch_ns(datetime.fromisoformat(base + ("+00:00" if offset == "Z" else offset)))
    result = base_ns + int((fraction or "").ljust(9, "0"))
    if not 0 <= result <= 2**63 - 1:
        raise ValueError("timestamp out of range")
    return result


def _iso(value):
    seconds, nanoseconds = divmod(value, 1_000_000_000)
    instant = datetime.fromtimestamp(seconds, timezone.utc) + timedelta(
        microseconds=nanoseconds // 1000
    )
    return instant.isoformat(timespec="microseconds").replace("+00:00", "Z")


def history_coverage(cutoffs, now, introduced_at=None, retention_days=None):
    started = None
    try:
        if introduced_at is not None:
            started = _epoch_ns(introduced_at)
    except (ValueError, OverflowError, TypeError):
        pass
    retention_known = type(retention_days) is int and 1 <= retention_days <= 3650
    now_ns = _epoch_ns(now)
    lower = (
        max(started, now_ns - retention_days * 86400 * 1_000_000_000)
        if started is not None and retention_known
        else None
    )
    return {
        "startedAt": _iso(started) if started is not None else None,
        "fullWindow24h": lower is not None and lower <= _epoch_ns(cutoffs[24]),
        "fullWindow72h": lower is not None and lower <= _epoch_ns(cutoffs[72]),
    }


def _aggregate_money(values):
    # Keep an empty window distinct from a window with only unknown prices.
    total = Decimal(0)
    missing = 0
    complete = True
    seen = usable = False
    for row in values:
        seen = True
        missing += row["unpricedRequests"]
        complete = complete and row["complete"]
        if row["available"]:
            usable = True
            total += _amount(row["amountUsd"])
    if seen and not usable:
        return unknown(missing)
    return known(total, missing, complete)


def _read_query(cutoff24):
    token_sum = " + ".join("r." + name for name in TOKEN_FIELDS)
    token_valid = " AND ".join(
        f"typeof(r.{name})='integer' AND r.{name}>=0" for name in TOKEN_FIELDS
    )
    amount_valid = (
        "coalesce(("
        "typeof(r.total_cost) IN ('integer','real') "
        "AND r.total_cost>=0 AND r.total_cost<=1e30 "
        "AND r.currency='USD'),0)"
    )
    sources = ",".join("'" + value + "'" for value in PRICE_SOURCES)
    # A known-price zero is an exact ledger amount, not proof of token detail.
    recorded_zero = (
        "(" + token_sum + ")=0 AND r.total_cost=0 AND "
        "((r.accounting_quality IS '' AND coalesce(r.price_source,'') IN (" + sources + ")) "
        "OR (r.failed!=0 AND coalesce(r.accounting_quality,'') IN ('','complete')))"
    )
    quality_issue = (
        "(coalesce(r.accounting_quality,'')!='complete' OR coalesce(r.price_source,'') NOT IN ("
        + sources
        + ")) "
        "AND NOT (" + recorded_zero + ")"
    )
    fields = [
        "r.scope",
        "coalesce(NULLIF(r.billing_model,''),r.upstream_model) AS model",
        "max(r.at) AS last_seen",
        "sum(CASE WHEN NOT (" + token_valid + ") THEN 1 ELSE 0 END) AS invalid_tokens",
        "sum(CASE WHEN typeof(r.failed)!='integer' OR r.failed NOT IN (0,1) THEN 1 ELSE 0 END) AS invalid_failed",
    ]
    for hours, condition in ((24, f"r.at>={cutoff24}"), (72, "1")):
        fields.extend(
            (
                f"sum(CASE WHEN {condition} THEN 1 ELSE 0 END) AS requests_{hours}h",
                f"sum(CASE WHEN {condition} AND r.failed!=0 THEN 1 ELSE 0 END) AS failures_{hours}h",
                f"sum(CASE WHEN {condition} THEN ({token_sum}) ELSE 0 END) AS total_tokens_{hours}h",
                f"sum(CASE WHEN {condition} AND ({amount_valid}) THEN "
                f"r.total_cost ELSE 0 END) AS amount_{hours}h",
                f"sum(CASE WHEN {condition} AND NOT ({amount_valid}) THEN 1 ELSE 0 END) AS invalid_{hours}h",
                f"sum(CASE WHEN {condition} AND (({quality_issue}) OR NOT ({amount_valid})) "
                f"THEN 1 ELSE 0 END) AS issues_{hours}h",
            )
        )
    return (
        "SELECT " + ",".join(fields) + " FROM request_events r"
        # A source column named model takes precedence over our expression's alias in GROUP BY.
        f" WHERE r.at>=? AND r.at<? AND {CLIENT_SCOPE_SQL} GROUP BY 1,2 ORDER BY 1,2 LIMIT ?"
    )


def _model_stat(row):
    model = row["model"]
    if not isinstance(model, str):
        raise ValueError("invalid ledger model")
    if row["invalid_tokens"] or row["invalid_failed"]:
        raise ValueError("invalid ledger tokens")
    stat = {"last_seen": _iso(row["last_seen"])}
    for window in _WINDOWS:
        count = row[window.requests]
        failed = row[window.failures]
        tokens = row[window.total_tokens]
        if any(type(value) is not int or value < 0 for value in (count, failed, tokens)):
            raise ValueError("invalid ledger counters")
        if failed > count:
            raise ValueError("invalid failed count")
        stat[window.requests] = count
        stat[window.successes] = count - failed
        stat[window.failures] = failed
        stat[window.total_tokens] = tokens
        invalid, issues = row[window.invalid], row[window.issues]
        stat[window.money] = (
            unknown(issues)
            if count and invalid == count
            else known(row[window.amount], issues, issues == 0)
        )
    return stat


def _key_total(members):
    # A single model already has exact totals for both periods. Keep the
    # mutable money fields independent of the per-model view.
    if len(members) == 1:
        total = members[0].copy()
        for window in _WINDOWS:
            total[window.money] = total[window.money].copy()
        return total
    total = {"last_seen": max(row["last_seen"] for row in members)}
    for window in _WINDOWS:
        for name in (
            window.requests,
            window.successes,
            window.failures,
            window.total_tokens,
        ):
            total[name] = sum(row[name] for row in members)
        # An empty window is not a priced zero for another model's requests.
        total[window.money] = _aggregate_money(
            row[window.money] for row in members if row[window.requests]
        )
    return total


def history_id(scope):
    """Opaque join key for already revoked scopes, without storing a credential."""
    return "billing-history:" + hashlib.sha256(scope.encode("utf-8")).hexdigest()


def _project_usage(rows, scope_map, include_models, deadline):
    # Keep the same validated key/model groups in both views. Finish one
    # key at a time so totals-only reads can release its model rows immediately.
    groups, historical = {}, {}
    for index, row in enumerate(rows):
        rows[index] = None
        if index % 128 == 0 and time.monotonic() >= deadline:
            raise TimeoutError()
        scope = row["scope"]
        if not isinstance(scope, str) or len(scope) > 512:
            raise ValueError("invalid ledger scope")
        key = scope_map.get(scope)
        if not isinstance(key, str) or not key:
            key = history_id(scope)
            historical[key] = {"display_key": "Historical Key", "key_alias": "Historical Key"}
        groups.setdefault(key, []).append(row)
    model_stats, totals = {}, {}
    processed = 0
    for key, members in groups.items():
        for index, row in enumerate(members):
            if processed % 128 == 0 and time.monotonic() >= deadline:
                raise TimeoutError()
            processed += 1
            stat = _model_stat(row)
            members[index] = stat
            if include_models:
                model_stats.setdefault(row["model"], {})[key] = stat
        totals[key] = _key_total(members)
        members.clear()
    return totals, model_stats, historical


def read_usage(
    path, scope_map, cutoffs, *, now, introduced_at=None, retention_days=None, include_models=True
):
    """Aggregate existing ledger values in fixed half-open 24/72-hour windows."""
    result = {
        "available": False,
        "modelStats": {},
        "stats": {},
        "historicalKeys": {},
        "coverage": {"startedAt": None, "fullWindow24h": False, "fullWindow72h": False},
        "diagnostics": {"available": False, "reason": "not-read", "groups": 0},
    }
    started = time.monotonic()
    deadline = started + QUERY_BUDGET_SECONDS
    try:
        cutoff24, cutoff72, upper = (_epoch_ns(cutoffs[24]), _epoch_ns(cutoffs[72]), _epoch_ns(now))
        if not cutoff72 < cutoff24 < upper or not isinstance(scope_map, dict):
            raise ValueError("invalid query bounds")
        result["coverage"] = history_coverage(cutoffs, now, introduced_at, retention_days)
        if not isinstance(path, (str, os.PathLike)) or not Path(path).is_absolute():
            raise ValueError("absolute ledger path required")
        with closing(
            sqlite3.connect(Path(path).as_uri() + "?mode=ro", uri=True, timeout=0.1)
        ) as con:
            con.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
            con.execute("PRAGMA query_only=ON")
            con.execute("PRAGMA temp_store=MEMORY")
            con.execute("PRAGMA trusted_schema=OFF")
            con.execute("BEGIN")
            columns = {row[1] for row in con.execute("PRAGMA table_info(request_events)")}
            if not REQUIRED_COLUMNS <= columns:
                result["diagnostics"]["reason"] = "schema-unavailable"
                return result
            con.row_factory = sqlite3.Row
            rows = con.execute(
                _read_query(cutoff24),
                (cutoff72, upper, MAX_GROUPS + 1),
            ).fetchall()
            if time.monotonic() >= deadline:
                raise TimeoutError()
        if len(rows) > MAX_GROUPS:
            result["diagnostics"]["reason"] = "group-limit"
            return result
        totals, model_stats, historical = _project_usage(rows, scope_map, include_models, deadline)
        if time.monotonic() >= deadline:
            raise TimeoutError()
        result.update(
            available=True, modelStats=model_stats, stats=totals, historicalKeys=historical
        )
        result["diagnostics"].update(available=True, reason="complete", groups=len(rows))
    except TimeoutError:
        result["diagnostics"]["reason"] = "query-timeout"
    except sqlite3.Error:
        result["diagnostics"]["reason"] = (
            "query-timeout" if time.monotonic() >= deadline else "ledger-unavailable"
        )
    except (ValueError, TypeError, KeyError, OverflowError, OSError):
        result["diagnostics"]["reason"] = "invalid-ledger"
    finally:
        result["diagnostics"]["elapsedMs"] = round((time.monotonic() - started) * 1000, 3)
    return result
