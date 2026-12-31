"""Shared subscription identities and primary quota window rules."""

from datetime import datetime
from decimal import Decimal
import json
import re

from .cpa_api import reports_failure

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

# Relative capacity estimates. No nominal token or dollar quota is inferred.
WEEKLY_WEIGHTS = {"plus": 1, "pro-100": 10, "pro-200": 20, "pro-500": 50}


def weekly_estimate(quota, minimum=1):
    """Combine already validated, de-duplicated primary account windows only."""
    if not isinstance(quota, dict) or quota.get("sourceAvailable") is not True:
        return {"available": False}
    counts = {}
    for row in quota.get("plans") or ():
        if not isinstance(row, dict):
            continue
        code, count = plan_code(row.get("plan")), row.get("count")
        if type(count) is int and count > 0:
            counts[code] = counts.get(code, 0) + count
    groups = {}
    for row in quota.get("windows") or ():
        if (
            not isinstance(row, dict)
            or row.get("windowSeconds") != 604800
            or row.get("key") not in SHARED_KEYS
        ):
            continue
        code = plan_code(row.get("plan"))
        n, pct = row.get("sampleCount"), row.get("remainingPct")
        if code in groups:
            groups[code] = None
        elif (
            code in WEEKLY_WEIGHTS
            and type(n) is int
            and minimum <= n <= counts.get(code, n)
            and type(pct) in (int, float)
            and 0 <= pct <= 100
        ):
            groups[code] = (n, pct)
    weight = samples = 0
    numerator = 0.0
    for code, pair in groups.items():
        if pair is not None:
            n, pct = pair
            samples += n
            weight += n * WEEKLY_WEIGHTS[code]
            numerator += n * WEEKLY_WEIGHTS[code] * pct
    total = quota.get("codexAccounts")
    if type(total) is not int or total < 0:
        total = sum(counts.values()) or samples
    valid = 0 < samples <= total
    return {
        "available": valid,
        "remainingPct": round(numerator / weight, 1) if valid else None,
        "partial": samples != total,
        "sampleCount": samples,
        "accountCount": total,
        "plans": [{"plan": code, "count": n} for code, n in sorted(counts.items())],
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
    if not isinstance(reply, dict) or reply.get("error") or reports_failure(reply):
        return False
    for name in ("http_status_code", "httpStatusCode"):
        code = reply.get(name)
        if code and (type(code) is not int or not 200 <= code < 300):
            return False
    return True


def quota_task_auth_index(item, expected=None):
    """A poll URL identifies the task only when the reply does not contradict it."""
    if not isinstance(item, dict):
        return None
    for part in (item, item.get("task")):
        if not isinstance(part, dict):
            continue
        for key in ("authIndex", "auth_index", "authindex"):
            if key in part:
                value = part[key]
                if not isinstance(value, str) or not value or (expected and value != expected):
                    return None
                expected = value
    return expected


def quota_poll_targets(reply, indexes, counts):
    """Only poll requested accounts that Keeper queued or already has in flight."""
    accepted, duplicate, denied = set(), set(), set()
    if quota_reply_ok(reply):
        tasks, rejected = reply.get("tasks"), reply.get("rejected")
        if (
            tasks is None
            and rejected is None
            and not reply.get("skipped")
            and type(reply.get("accepted", 0)) is int
            and reply.get("accepted", len(indexes)) == len(indexes)
        ):
            # Legacy responses have no per-account list. A task and fresh cache
            # must still be confirmed independently for each requested account.
            counts.update(accepted=0, duplicate=0)
            return list(indexes)
        if all(items is None or isinstance(items, list) for items in (tasks, rejected)):
            for task in tasks or ():
                if index := quota_task_auth_index(task):
                    target = denied if quota_task_status(task, index) == "failed" else accepted
                    target.add(index)
            for item in rejected or ():
                if index := quota_task_auth_index(item):
                    # Existing work can be polled only if the duplicate marker
                    # is the sole error for this identity.
                    if str(item.get("error")).lower() == "duplicate" and quota_reply_ok(
                        dict(item, error=None)
                    ):
                        duplicate.add(index)
                    else:
                        denied.add(index)
    denied.intersection_update(indexes)
    if denied:
        counts["rejectedAuthIndexes"] = sorted(denied)[:8]
    accepted.intersection_update(indexes)
    accepted.difference_update(denied)
    duplicate.intersection_update(indexes)
    duplicate.difference_update(denied, accepted)
    counts.update(accepted=len(accepted), duplicate=len(duplicate))
    counts["rejected"] += len(indexes) - len(accepted) - len(duplicate)
    return sorted(accepted | duplicate)


def quota_task_status(payload, expected):
    if not quota_reply_ok(payload) or quota_task_auth_index(payload, expected) != expected:
        return "failed"
    status = str(payload.get("status") or "").lower()
    task = payload.get("task")
    if "task" in payload:
        if not quota_reply_ok(task):
            return "failed"
        inner = str(task.get("status") or "").lower()
        if status not in ("", "ok", "success", inner):
            return "failed"
        return inner
    return status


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


def window_usage(row, *, local=False):
    """Use identical reset and consumption checks for both quota guards."""
    key = str(row.get("key") or "quota")
    seconds = quota_window_seconds(row)
    used = row.get("usedPercent")
    used_pct = float(used) if type(used) in (int, float) and 0 <= used <= 1e12 else None
    remaining_pct = max(0, min(100, 100 - used_pct)) if used_pct is not None else None
    reset_text = row.get("resetAt", "")
    reset_at = quota_timestamp(reset_text, local=local)
    detail = {
        "key": key,
        "plan": row.get("planType") or "",
        "windowSeconds": seconds,
        "usedPct": used_pct,
        "remainingPct": remaining_pct,
        "resetAt": reset_at,
        "resetAtText": reset_text if reset_at is not None else "",
        "resetAfterSeconds": row.get("resetAfterSeconds"),
        "limitReached": row.get("limitReached") is True,
        "allowed": row.get("allowed") if type(row.get("allowed")) is bool else None,
    }
    if reset_at is None and reset_text not in (None, ""):
        detail["invalidReset"] = True
    return detail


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
