"""Billing's optional per-window UTC anchor. A common clock never shares a balance."""

from datetime import UTC, datetime
import re
import time

from .config import check

PERIODS = {"daily": 86400, "weekly": 604800, "monthly": 2592000}


def valid(value):
    return type(value) is int and 0 < value < 253402300800


def native(window):
    """Never silently round an external anchor or replace it with an independent cycle."""
    if "cycle_anchor_at" not in window:
        return None
    raw = window["cycle_anchor_at"]
    check(
        type(raw) is str
        and re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.0{1,9})?(?:Z|\+00:00)", raw)
    )
    stamp = int(datetime.fromisoformat(raw).timestamp())
    check(valid(stamp))
    return stamp


def consistent(view, window):
    # /keys and /plans are distinct reads. Don't combine the previous window's
    # spending with a new schedule just because its ID and amount are unchanged.
    if view.get("period_seconds", window["period_seconds"]) != window["period_seconds"]:
        return False
    if "cycle_anchor_at" in view or "period_seconds" in view:
        try:
            return native(view) == native(window)
        except ValueError:
            return False
    return True


def set_window(window, anchor):
    if anchor is not None:
        check(valid(anchor))
        window["cycle_anchor_at"] = (
            datetime.fromtimestamp(anchor, UTC).isoformat().replace("+00:00", "Z")
        )


def equivalent(left, right, seconds):
    if left is None or right is None:
        return left is right
    return (left - right) % seconds == 0


def upcoming(anchor, seconds):
    """A template is a recurring schedule. It can have been saved many periods ago."""
    now = int(time.time())
    return anchor + ((now - anchor) // seconds + 1) * seconds


def require_next(anchor, seconds):
    now = int(time.time())
    check(valid(anchor) and now < anchor <= now + seconds)


def resolve(policy, seconds, previous, previous_seconds):
    """An omitted field from an older client preserves an active, same-length cycle."""
    if seconds is None:
        check("cycleAnchor" not in policy)
        return None, False
    check(type(seconds) is int and seconds in PERIODS.values())
    same_length = seconds == previous_seconds
    anchor = policy.get("cycleAnchor", previous if same_length else None)
    check(anchor is None or valid(anchor))
    if same_length and equivalent(anchor, previous, seconds):
        return previous, True
    if anchor is not None:
        require_next(anchor, seconds)
    return anchor, False
