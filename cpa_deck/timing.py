"""Read optional native Billing stream timings only on an administrator's request."""

from array import array
from contextlib import closing
from pathlib import Path
import sqlite3
import threading
import time

from .ledger import CLIENT_SCOPE_SQL

ROWS = 50_000
MODELS = 512
SECONDS = 1.5
_QUERY = f"""
    SELECT at, coalesce(nullif(billing_model,''),upstream_model),failed,stream,ttft_ms,latency_ms
    FROM request_events WHERE at >= ? AND at < ? AND {CLIENT_SCOPE_SQL}
    ORDER BY at DESC,id DESC LIMIT ?
"""
_lock = threading.Lock()
_active = set()
_cache = {}


class _Samples:
    __slots__ = ("count", "streams", "failed", "standard", "zero", "first", "duration")

    def __init__(self):
        self.count = self.streams = self.failed = self.standard = self.zero = 0
        self.first = array("q")
        self.duration = array("q")

    def add(self, failed, stream, first, duration):
        self.count += 1
        if type(failed) is not int or failed not in (0, 1):
            return
        if failed:
            self.failed += 1
        elif type(stream) is int and stream == 0:
            self.standard += 1
        elif type(stream) is int and stream == 1:
            self.streams += 1
            if type(first) is int:
                if first > 0:
                    self.first.append(first)
                elif first == 0:
                    self.zero += 1
            if type(duration) is int and duration > 0:
                self.duration.append(duration)

    def summary(self):
        def metric(series):
            n = len(series)
            if not n:
                return dict(n=0, p50=None, p95=None)
            values = sorted(series)
            return dict(n=n, p50=values[(n - 1) // 2], p95=values[(95 * n - 1) // 100])

        return dict(
            requests=self.count,
            streams=self.streams,
            failed=self.failed,
            nonStream=self.standard,
            unknown=self.count - self.streams - self.failed - self.standard,
            zero=self.zero,
            first=metric(self.first),
            duration=metric(self.duration),
        )


def _read(path, hours, now):
    lower = now - hours * 3600
    values = (lower * 10**9, now * 10**9, ROWS + 1)
    totals, models = _Samples(), {}
    deadline = time.monotonic() + SECONDS
    earliest, limited = None, False
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.1)) as db:
        db.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("BEGIN")
        # Decline unindexed or full-sort plans on older plugin databases.
        plan = list(db.execute("EXPLAIN QUERY PLAN " + _QUERY, values))
        if len(plan) != 1 or not plan[0][3].startswith("SEARCH request_events "):
            return dict(available=False, reason="schema")
        for at, model, failed, stream, first, duration in db.execute(_QUERY, values):
            if totals.count == ROWS:
                limited = True
                break
            if type(at) is not int or not isinstance(model, str) or len(model) > 512:
                raise ValueError
            if totals.count % 256 == 0 and time.monotonic() >= deadline:
                raise TimeoutError
            if model not in models:
                if len(models) >= MODELS:
                    raise ValueError
                models[model] = _Samples()
            earliest = at // 10**9
            totals.add(failed, stream, first, duration)
            models[model].add(failed, stream, first, duration)
    # Sort only valid integer samples, after closing the SQLite transaction.
    return dict(
        available=True,
        hours=hours,
        start=lower,
        end=now,
        limited=limited,
        earliest=earliest,
        total=totals.summary(),
        models=[dict(model=k, **v.summary()) for k, v in models.items()],
    )


def project(value):
    """Project just the numeric aggregates and the same model labels as usage."""

    def counts(row, names):
        return {k: row[k] for k in names if type(row.get(k)) is int and row[k] >= 0}

    def group(row):
        return dict(
            **counts(row, ("requests", "streams", "nonStream", "failed", "zero", "unknown")),
            **{field: counts(row[field], ("n", "p50", "p95")) for field in ("first", "duration")},
        )

    if value.get("available") is not True:
        reason = value.get("reason")
        return dict(
            available=False, reason=reason if reason in ("schema", "busy") else "unavailable"
        )
    return dict(
        available=True,
        limited=value.get("limited") is True,
        **counts(value, ("hours", "start", "end", "earliest")),
        total=group(value["total"]),
        models=[
            dict(model=row["model"], **group(row))
            for row in value["models"][:MODELS]
            if isinstance(row.get("model"), str) and len(row["model"]) <= 512
        ],
    )


def read(path, hours, scope):
    """Share only immutable aggregate values. Authorize before and after each call."""
    if not path or not Path(path).is_absolute() or hours not in (24, 72):
        return dict(available=False, reason="unavailable")
    path = Path(path)
    key = (scope, path, hours)
    with _lock:
        hit = _cache.get(key)
        if hit and 0 <= time.monotonic() - hit[0] < 20:
            return project(hit[1])
        if key in _active or len(_active) >= 2:
            return dict(available=False, reason="busy")
        _active.add(key)
    try:
        value = _read(path, hours, int(time.time()))
        if value["available"]:
            with _lock:
                _cache.pop(key, None)
                if len(_cache) >= 4:
                    del _cache[next(iter(_cache))]
                _cache[key] = (time.monotonic(), value)
        return project(value)
    except (ValueError, TypeError, sqlite3.Error, OSError):
        return dict(available=False, reason="unavailable")
    finally:
        with _lock:
            _active.discard(key)
