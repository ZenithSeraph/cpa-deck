"""Shared subscription identities and primary quota window rules."""

from datetime import datetime
from decimal import Decimal
import json
import re

PLANS = {
    "free": "Free",
    "go": "Go",
    "plus": "Plus",
    "pro": "Pro（档位未提供）",
    "pro-100": "Pro 100",
    "pro-200": "Pro 200",
    "pro-500": "Pro 500",
    "business": "Business",
    "business-standard": "Business Standard",
    "business-premium": "Business Premium",
    "team": "Business（原 Team）",
    "enterprise": "Enterprise",
    "edu": "Edu",
    "unknown": "类型未知",
}

_ALIASES = {
    "pro-5x": "pro-100",
    "pro-10x": "pro-100",
    "pro-20x": "pro-200",
    "pro-50x": "pro-500",
}


def plan_code(raw):
    if not isinstance(raw, str):
        return "unknown"
    code = re.sub(r"[\s_-]+", "-", raw.strip().lower())
    if code in _ALIASES:
        return _ALIASES[code]
    if code in PLANS:
        return code
    return "pro" if code.startswith("pro-") else "unknown"


def subscription(quota, rows):
    # Never infer a subscription from a feature-specific limit or an account label.
    sub = quota.get("subscription") if isinstance(quota, dict) else None
    plan = sub.get("plan") if isinstance(sub, dict) else None
    if plan:
        return plan_code(plan)
    hints = {
        plan_code(r.get("planType"))
        for r in rows
        if isinstance(r, dict)
        and r.get("planType")
        and r.get("key")
        in (None, "", "rate_limit.primary_window", "rate_limit.secondary_window", "weekly", "5h")
    }
    return hints.pop() if len(hints) == 1 else "unknown"


def weekly_only(plan):
    code = plan_code(plan)
    return code in ("pro", "business-premium") or code.startswith("pro-")


def _cache_time(raw):
    """Preserve Keeper's subsecond ordering, including RFC 3339 nanoseconds."""
    if type(raw) in (int, float) and 0 <= raw <= 253402300799:
        return Decimal(str(raw))
    if isinstance(raw, str):
        try:
            dt = datetime.fromisoformat(raw)
            if dt.tzinfo:
                epoch = int(dt.replace(microsecond=0).timestamp())
                fraction = re.search(r"[Tt ]\d{2}:\d{2}:\d{2}[.,](\d{1,9})", raw)
                return epoch + (
                    Decimal("0." + fraction[1]) if fraction else Decimal(dt.microsecond).scaleb(-6)
                )
        except (OSError, OverflowError, ValueError):
            pass
    return None


def latest_samples(items, identities, now, *, legacy_time=None):
    """Return one unambiguous observation per identity, with epoch seconds for display."""
    latest = {}
    cutoff = Decimal(str(now))
    for item in items or ():
        if not isinstance(item, dict):
            continue
        index = item.get("auth_index") or item.get("authIndex")
        if not isinstance(index, str) or index not in identities:
            continue
        raw = item.get("refreshed_at") or item.get("refreshedAt")
        stamp = _cache_time(raw)
        if stamp is None and legacy_time:
            stamp = legacy_time(raw) or 0
        if stamp is None or stamp > cutoff:
            continue
        previous = latest.get(index)
        if previous is None or stamp > previous[0]:
            latest[index] = (stamp, item)
        elif stamp == previous[0] and previous[1] is not None:
            # Distinguish booleans from numbers. Ignore envelope metadata
            # but never fall back to an older observation after a conflict.
            def payload(row):
                return json.dumps((row.get("status"), row.get("quota")), sort_keys=True)

            if payload(item) != payload(previous[1]):
                latest[index] = (stamp, None)
    return {k: (int(stamp), row) for k, (stamp, row) in latest.items() if row is not None}


def shared_windows(rows, plan):
    """Collapse duplicate account limits, keep feature caps separate, flag disagreements."""
    by_duration, conflicts, extra = {}, set(), []
    weekly = weekly_only(plan)
    for row in rows:
        if not isinstance(row, dict):
            continue
        key = row.get("key")
        if key not in (
            None,
            "",
            "rate_limit.primary_window",
            "rate_limit.secondary_window",
            "weekly",
            "5h",
        ):
            extra.append(row)
            continue
        window = row.get("window")
        duration = window.get("seconds") if isinstance(window, dict) else None
        if duration is None:
            duration = row.get("windowSeconds")
        if (
            type(duration) not in (int, float)
            or not 0 < duration <= 31536000
            or duration != int(duration)
        ):
            continue
        if weekly and duration == 18000:
            continue
        previous = by_duration.setdefault(duration, row)
        # A contradictory mirror is not proof of either recovery or exhaustion.
        for field in ("usedPercent", "limitReached", "allowed", "resetAt"):
            a, b = previous.get(field), row.get(field)
            if a != b or isinstance(a, bool) != isinstance(b, bool):
                conflicts.add(duration)
                break
    return [row for seconds, row in by_duration.items() if seconds not in conflicts] + extra, bool(
        conflicts
    )
