"""Optional local-time limits on starting scheduled work. Never interrupt a switch."""

from datetime import datetime, time as clock, timedelta
import re
import time
from zoneinfo import ZoneInfo

# Single waves for shared components. Per-pool switches reserve time sequentially.
DEFAULT_MINUTES = dict(cpa=15, keeper=10, billing=10, prices=5, deck=15)
SUCCESS = frozenset(("updated", "unchanged", "backed_up", "succeeded", "available"))
CLOCK = r"(?:[01][0-9]|2[0-3]):[0-5][05]"


def valid(value):
    return type(value) is str and (
        value == ""
        or (re.fullmatch(CLOCK + "-" + CLOCK, value) is not None and value[:5] != value[6:])
    )


def seconds(value):
    parts = [int(item) for item in value.split(":")]
    return sum(n * scale for n, scale in zip(parts, (3600, 60, 1)))


def fits(value, stamp, minutes):
    if not value:
        return True
    opening, closing = map(seconds, value.split("-"))
    return (seconds(stamp) - opening) % 86400 + 60 * minutes < (closing - opening) % 86400


def reserve(cfg, component, count=1):
    site = getattr(cfg, "site", None)
    base = getattr(site, "maintenance_minutes", {}).get(component, DEFAULT_MINUTES[component])
    return base * (max(1, count) if component in ("billing", "keeper") else 1)


def local_instants(wall, zone):
    """A local clock reading may correspond to zero, one or two instants."""
    for fold in (0, 1):
        stamp = wall.replace(tzinfo=zone, fold=fold).timestamp()
        if datetime.fromtimestamp(stamp, zone).replace(tzinfo=None) == wall:
            yield int(stamp)


def latest(zone, value, minutes, now):
    """Last safe start in this window. Fail closed for a nonexistent local end."""
    from .managed.maintenance import ensure

    if not value:
        return None
    ensure(valid(value), "invalid")
    local = datetime.fromtimestamp(now, ZoneInfo(zone))
    stamp = local.strftime("%H:%M:%S")
    ensure(fits(value, stamp, minutes), "window")
    end = clock.fromisoformat(value[6:])
    date = local.date() + timedelta(days=int(end <= local.time()))
    wall = datetime.combine(date, end)
    # On a repeated hour choose the earlier end. Never reopen the same window.
    finish = min(local_instants(wall, local.tzinfo), default=None)
    ensure(finish is not None, "window")
    limit = finish - minutes * 60
    ensure(now < limit, "window")
    return limit


def enabled_after_slot(record, schedule, kind, start, end, zone):
    """Did this grant miss the current window's planned tick by starting later?"""
    since = record.get("enabledAt")
    if type(since) is not int or since <= start:
        return False
    if since >= end:
        return True
    at = (schedule.get("times") or {}).get(kind) or record.get("at")
    try:
        slot = clock.fromisoformat(at)
    except (ValueError, TypeError):
        return False
    if slot.tzinfo:
        return False
    opening = datetime.fromtimestamp(start, zone)
    day = opening.date() + timedelta(days=int(slot < opening.time()))
    tick = min(local_instants(datetime.combine(day, slot), zone), default=None)
    return tick is not None and start <= tick < end and since > tick


def current_status(record, start, now):
    began, finished = record.get("startedAt", 0), record.get("updated", 0)
    if (
        type(began) is int
        and type(finished) is int
        and start <= (began or finished) <= finished <= now
    ):
        return record.get("status", "")
    return ""


def window_receipt(rows, start, now):
    """A component may finish in several dispatches with different claim times."""
    states = [(row, current_status(row, start, now)) for row in rows]
    for group in (("failed", "interrupted"), ("skipped",), ("running",)):
        matches = [row for row, status in states if status in group]
        if matches:
            return max(matches, key=lambda r: r["updated"]).copy()
    if all(row.get("startedAt") and status in SUCCESS for row, status in states):
        return dict(
            status="succeeded",
            startedAt=min(row["startedAt"] for row in rows),
            updated=max(row["updated"] for row in rows),
        )
    return {}


def summary(items, schedule, now):
    """Summarize this local window using receipts alone, never timer activations."""
    period = schedule.get("window")
    if not period or not valid(period):
        return None
    try:
        zone = ZoneInfo(schedule["timezone"])
    except (KeyError, ValueError, TypeError):
        return None
    opening, closing = map(clock.fromisoformat, period.split("-"))
    local = datetime.fromtimestamp(now, zone)
    day = local.date() - timedelta(days=int(local.time() < opening))
    start = min(local_instants(datetime.combine(day, opening), zone), default=None)
    end_day = day + timedelta(days=int(closing < opening))
    end = min(local_instants(datetime.combine(end_day, closing), zone), default=None)
    if start is None or end is None:
        return None
    successes = []
    ended = []
    checks = {}
    deck_result = ""
    missing = []
    total = skipped = failures = 0
    for item in items:
        kind = item["component"]
        members = item.get("members")
        if kind == "prices":
            if item.get("external"):
                continue
            active = item.get("automatic")
            grant = item
            record = item.get("last", {})
            if record.get("scheduled") is not True:
                record = item.get("lastScheduled", {})
            if record.get("scheduled") is not True:
                record = {}
            if not active and item.get("reason") and not record:
                return None  # An unreadable binding is not a confirmed opt-out.
        else:
            record = item.get("daily", {})
            grant = record
            active = record.get("updates") or record.get("backups") or record.get("checkOnly")
            if kind == "deck" and item.get("reason") in ("timer_mismatch", "review"):
                # A missing trigger or a pending review is not a manual opt-out.
                active = True
            if record.get("windowRecords"):
                # Only the window view filters late grants. Keep the next run,
                # revocation scope and actual failures/skips intact.
                members = [
                    r
                    for r in record["windowRecords"]
                    if current_status(r, start, now)
                    or (
                        (r.get("updates") or r.get("backups"))
                        and not enabled_after_slot(
                            dict(r, at=grant.get("at")), schedule, kind, start, end, zone
                        )
                    )
                ]
                if not members:
                    continue
                record = window_receipt(members, start, now)
                record["updates"] = any(r.get("updates") for r in members)
        began, finished = record.get("startedAt", 0), record.get("updated", 0)
        status = current_status(record, start, now)
        if not status and enabled_after_slot(grant, schedule, kind, start, end, zone):
            continue
        failed = status in ("failed", "interrupted")
        # A mid-wave failure can itself have revoked the remaining grants.
        if not active and not failed and status != "skipped":
            continue
        total += 1
        failures += int(failed)
        skipped += int(status == "skipped")
        if began and status in SUCCESS:
            successes.append(finished)
            ended.append(finished)
            if kind == "deck":
                deck_result = status
        elif failed:
            if began and status == "failed":
                ended.append(finished)
        elif status not in ("running", "skipped"):
            missing.append(kind)
        if kind in ("cpa", "keeper", "billing") and record.get("updates"):
            checks[kind] = all(
                row.get("outcome", {}).get("upgrade") == "unchanged" for row in members or [record]
            )
    if not total:
        return None
    result = dict(
        date=day.isoformat(),
        total=total,
        completed=len(successes),
        failed=failures,
        skipped=skipped,
    )
    if len(successes) == total:
        last = max(successes)
        result.update(
            finishedAt=last, remaining=end - last, unchanged=bool(checks) and all(checks.values())
        )
        if result["unchanged"]:
            result["unchangedComponents"] = list(checks)
        if deck_result:
            result["deckResult"] = deck_result
    else:
        if ended:
            result["lastFinishedAt"] = max(ended)
        if now >= end:
            result["unconfirmed"] = len(missing)
            if missing:
                result["missing"] = missing
    return result


def policy(cfg):
    from . import schedules
    from pathlib import Path

    if not hasattr(getattr(cfg, "site", None), "maintenance_window"):
        return ""
    return schedules.saved(Path(cfg.paths.jobs)).get("window", cfg.site.maintenance_window)


def verify_change(cfg, current, desired):
    if not desired.get("window") or current.get("window") == desired["window"]:
        return
    from .managed import daily, maintenance as m

    enabled = {key for key, rule in daily.rules(cfg).items() if rule.get("updates")}
    if not enabled:
        return
    from .managed import pool_registry

    names = [p["slug"] for p in pool_registry.active_pools()]
    rows = m.targets(cfg, names)
    m.ensure(all(rows.get(key, ({},))[0].get("timeGuard") for key in enabled), "window_unsupported")


def guard(cfg, component, count=1):
    from . import schedules

    value = policy(cfg)
    if not value:
        return None
    zone, _ = schedules.managed_clock(cfg)
    return latest(zone, value, reserve(cfg, component, count), time.time())


def allow(cfg, component, count=1):
    """Validate a new grant. Revoking an existing grant must always remain possible."""
    from . import schedules
    from .managed.maintenance import ensure

    value = policy(cfg)
    if value:
        _, times = schedules.managed_clock(cfg)
        ensure(
            component in times and fits(value, times[component], reserve(cfg, component, count)),
            "window",
        )
