"""Shared subscription identities and primary quota window rules."""

from datetime import datetime
from decimal import Decimal
import json
import re

WINDOW_KEYS = ("rate_limit.primary_window", "rate_limit.secondary_window")
SHARED_KEYS = (*WINDOW_KEYS, None, "", "weekly", "5h")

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
        if isinstance(r, dict) and r.get("planType") and r.get("key") in SHARED_KEYS
    }
    return hints.pop() if len(hints) == 1 else "unknown"


def weekly_only(plan):
    code = plan_code(plan)
    return code in ("pro", "business-premium") or code.startswith("pro-")


_STAMP = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}[Tt ][0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:[.,]([0-9]{1,9}))?(Z|[+-](?:[01][0-9]|2[0-3]):?[0-5][0-9])?"
)


def _cache_time(raw, *, local):
    """Keep Keeper's subsecond ordering without accepting a truncated timestamp."""
    if type(raw) in (int, float) and 0 <= raw <= 253402300799:
        return Decimal(str(raw))
    if not isinstance(raw, str) or not (match := _STAMP.fullmatch(raw)):
        return None
    if not local and not match[2]:
        return None
    try:
        dt = datetime.fromisoformat(raw)
        epoch = int(dt.replace(microsecond=0).timestamp())
        if 0 <= epoch <= 253402300799:
            return epoch + Decimal("0." + match[1]) if match[1] else Decimal(epoch)
    except (OSError, OverflowError, ValueError):
        pass
    return None


def quota_timestamp(raw, *, local=False):
    value = _cache_time(raw, local=local)
    return int(value) if value is not None else None


def sampled_since(account, started):
    """Only a sample from this refresh may drive a credential transition."""
    stamp = account.get("refreshedAt")
    if not stamp:
        return False
    if stamp >= started:
        return True
    if stamp != int(started):
        return False
    # A display timestamp is rounded down. At the boundary use the original
    # observation, never round the start of a refresh back to the prior sample.
    precise = _cache_time(account.get("refreshedAtText"), local=True)
    return precise is not None and precise >= Decimal(str(started))


def quota_reply_ok(reply):
    """Reject explicit failures on this reply, never on its upstream history."""
    if not isinstance(reply, dict) or reply.get("error") or reply.get("ok", True) is not True:
        return False
    if str(reply.get("status") or "").lower() in (
        "error",
        "failed",
        "rejected",
        "cancelled",
        "canceled",
    ):
        return False
    for name in ("http_status_code", "httpStatusCode"):
        code = reply.get(name)
        if code and (type(code) is not int or not 200 <= code < 300):
            return False
    return True


def latest_samples(items, identities, now, *, local=False):
    """Return one unambiguous observation per identity, with epoch seconds for display."""
    latest, uncertain = {}, set()
    cutoff = Decimal(str(now))
    for item in items or ():
        if not isinstance(item, dict):
            continue
        if "auth_index" in item and "authIndex" in item and item["auth_index"] != item["authIndex"]:
            for key in (item["auth_index"], item["authIndex"]):
                if isinstance(key, str) and key in identities:
                    uncertain.add(key)
            continue
        index = item.get("auth_index") or item.get("authIndex")
        if not isinstance(index, str) or index not in identities or index in uncertain:
            continue
        raw = item.get("refreshed_at", item.get("refreshedAt"))
        stamp = _cache_time(raw, local=local)
        if (
            "refreshed_at" in item
            and "refreshedAt" in item
            and _cache_time(item["refreshedAt"], local=local) != stamp
        ):
            uncertain.add(index)
            continue
        if stamp is None and local:
            # The managed account view can show an undated observation as unknown.
            stamp = 0
        previous = latest.get(index)
        if stamp is None or stamp > cutoff or (previous and (not stamp or not previous[0])):
            # The records cannot be ordered. An apparently good earlier value
            # must not supersede an undated or future observation.
            uncertain.add(index)
            continue
        # A failed newer observation supersedes an older success. A valid
        # observation later still can replace the failure.
        if previous is None or stamp > previous[0]:
            latest[index] = (stamp, item if quota_reply_ok(item) else None)
        elif stamp == previous[0] and previous[1] is not None:
            # Distinguish booleans from numbers. Ignore envelope metadata
            # but never fall back to an older observation after a conflict.
            def payload(row):
                return json.dumps((row.get("status"), row.get("quota")), sort_keys=True)

            if not quota_reply_ok(item) or payload(item) != payload(previous[1]):
                latest[index] = (stamp, None)
    return {
        k: (int(stamp), row)
        for k, (stamp, row) in latest.items()
        if row is not None and k not in uncertain
    }


def quota_window_seconds(row):
    """Accept either Keeper layout, without guessing between contradictory periods."""
    window = row.get("window")
    nested = window.get("seconds") if isinstance(window, dict) else None
    flat = row.get("windowSeconds")
    if (
        nested is not None
        and flat is not None
        and (type(flat) not in (int, float) or nested != flat)
    ):
        return None
    value = nested if nested is not None else flat
    return (
        int(value)
        if type(value) in (int, float) and 0 < value <= 31536000 and value == int(value)
        else None
    )


def shared_windows(rows, plan):
    """Collapse duplicate account limits, keep feature caps separate, flag disagreements."""
    by_duration, conflicts, extra = {}, set(), []
    weekly = weekly_only(plan)
    for row in rows:
        if not isinstance(row, dict):
            continue
        key = row.get("key")
        if key not in SHARED_KEYS:
            extra.append(row)
            continue
        duration = quota_window_seconds(row)
        if duration is None:
            # An unreadable primary/secondary limit could contradict any of
            # the others. Do not treat the remaining window as permission to resume.
            if key in WINDOW_KEYS:
                return [], True
            continue
        if weekly and duration == 18000:
            continue
        if any(
            field in row and type(row[field]) is not bool for field in ("limitReached", "allowed")
        ):
            conflicts.add(duration)
            continue
        previous = by_duration.setdefault(duration, row)
        if key in WINDOW_KEYS and previous.get("key") not in WINDOW_KEYS:
            # Prefer a real account window over an identical shorthand mirror.
            # A shorthand on its own never authorizes a managed transition.
            by_duration[duration] = row
        # A contradictory mirror is not proof of either recovery or exhaustion.
        for field in ("usedPercent", "limitReached", "allowed", "resetAt"):
            a, b = previous.get(field), row.get(field)
            if a != b or isinstance(a, bool) != isinstance(b, bool):
                conflicts.add(duration)
                break
    return [row for seconds, row in by_duration.items() if seconds not in conflicts] + extra, bool(
        conflicts
    )
