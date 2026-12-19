"""Optional local-time limits on starting scheduled work. Never interrupt a switch."""

from datetime import datetime, time as clock, timedelta
import re
import time
from zoneinfo import ZoneInfo

# Single waves for shared components. Per-pool switches reserve time sequentially.
DEFAULT_MINUTES = dict(cpa=15, keeper=10, billing=10, prices=5, deck=15)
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
    candidates = []
    for fold in (0, 1):
        finish = wall.replace(tzinfo=local.tzinfo, fold=fold).timestamp()
        if datetime.fromtimestamp(finish, local.tzinfo).replace(tzinfo=None) == wall:
            candidates.append(int(finish))
    # On a repeated hour choose the earlier end. Never reopen the same window.
    ensure(candidates, "window")
    limit = min(candidates) - minutes * 60
    ensure(now < limit, "window")
    return limit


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
