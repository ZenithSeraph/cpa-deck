"""Independent native Billing reference task. No component upgrade or service restart."""

from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import signal
import sqlite3
import sys
import time

from .. import schedules, maintenance_window as window
from . import daily, maintenance as m
from .maintenance import Rejected, encode, ensure, trusted, unique

REPORT = "daily-native-billing-reference-prices"
STALE = 27 * 3600


def configured(cfg):
    return bool(
        getattr(cfg.features, "prices", False)
        and cfg.features.maintenance
        and getattr(cfg.features, "scheduled_updates", False)
        and getattr(cfg.site, "price_time", "")
    )


def verify_service(cfg):
    """Fail closed on a legacy ExecStart, a second trigger or an unbound service."""
    ensure(configured(cfg), "unavailable")
    unit = cfg.site.price_unit + ".service"
    props = schedules.run(
        "systemctl",
        "show",
        "--no-pager",
        "--property=Id,LoadState,Type,TriggeredBy,ExecStartPre,ExecStartPost",
        unit,
    )
    check = dict(line.split("=", 1) for line in props.splitlines() if "=" in line)
    ensure(
        check.get("Id") == unit
        and check.get("Type") == "oneshot"
        and check.get("LoadState") == "loaded"
        and check.get("TriggeredBy", "").split() == [cfg.site.price_unit + ".timer"]
        and not check.get("ExecStartPre")
        and not check.get("ExecStartPost"),
        "protected",
    )
    label = "".join(
        c if c.isalnum() and (i or c.isalpha()) else f"_{ord(c):02x}" for i, c in enumerate(unit)
    )
    raw = schedules.run(
        "busctl",
        "--system",
        "--json=short",
        "get-property",
        "org.freedesktop.systemd1",
        "/org/freedesktop/systemd1/unit/" + label,
        "org.freedesktop.systemd1.Service",
        "ExecStart",
    )
    parsed = json.loads(raw, object_pairs_hook=unique)
    ensure(parsed.get("type") == "a(sasbttttuii)" and len(parsed["data"]) == 1, "protected")
    binary, argv, ignore = parsed["data"][0][:3]
    ensure(
        ignore is False
        and Path(binary).is_absolute()
        and Path(binary).parent.resolve(strict=True)
        == Path(sys.executable).parent.resolve(strict=True)
        and os.path.samefile(binary, sys.executable)
        and argv
        == [binary, "-I", "-B", "-m", "cpa_deck.managed", "--config", cfg.source, "price-daily"],
        "protected",
    )


def state_file(cfg, name="prices.json"):
    return Path(cfg.paths.jobs) / name


def read(path):
    if not os.path.lexists(path):
        return {}
    trusted(path, private=True)
    value = json.loads(path.read_bytes(), object_pairs_hook=unique)
    ensure(isinstance(value, dict), "review")
    return value


def persist(cfg, state):
    path = state_file(cfg)
    trusted(path.parent, directory=True)
    schedules.atomic(path, encode(state))


def enabled(cfg):
    return configured(cfg) and bool(read(state_file(cfg)).get("grant"))


def targets():
    from . import pool_registry

    return [(row["slug"], row["port"]) for row in pool_registry.active_pools()]


def binding(cfg, rows):
    return sha256(encode([cfg.site.price_unit, cfg.site.price_source, rows])).hexdigest()


def verify_grant(cfg, rows, grant, actor):
    ensure(
        grant.get("actor") == actor and grant.get("mapping") == binding(cfg, rows),
        "changed",
    )
    if grant.get("source") == "local-root":
        from .owner_policy import verify_owner

        verify_owner(cfg, actor)
    else:
        ensure(set(grant) == {"actor", "mapping"} and m.allowed(actor), "forbidden")


def stamp(value):
    try:
        t = int(datetime.fromisoformat(value).timestamp())
        return t if 0 < t <= time.time() + 300 else None
    except (ValueError, TypeError, OSError, OverflowError):
        return None


def report(row, when, previous=None, *, managed=True):
    """A directory count is not the number of reference rates in the plugin."""
    sync = row.get("priceSync") or {}
    models = sync.get("advertisedModels")
    pending = sync.get("unpricedModels")
    valid = isinstance(pending, list) and all(
        isinstance(s, str) and 0 < len(s) <= 512 for s in pending
    )
    pending = pending if valid else []
    known = (
        type(models) is int
        and 0 <= models <= 512
        and valid
        and len(set(pending)) == len(pending) <= models
    )
    currency = bool(sync.get("nonUsdModels")) or "currency" in str(sync.get("reason", ""))
    protected = sync.get("unpricedProtected") is True
    guard_failed = bool(pending and not protected) or any(
        "unpriced_" in str(v) for v in (sync.get("reason"), row.get("reason"))
    )
    approved = (sync.get("status") == "passed" and not pending) or (
        sync.get("status") == "protected_pending" and pending and protected
    )
    fetched = stamp((row.get("after") or {}).get("fetched_at"))
    catalog = bool(row.get("refreshStatus", row.get("status")) == "passed" and fetched)
    # Legacy agents may attest the refresh without a coverage denominator.
    # A missing count never licenses an estimate or relaxes native verification.
    coverage_unknown = (
        not managed and models is None and valid and len(set(pending)) == len(pending)
    )
    verified = bool(
        catalog
        and (known or coverage_unknown)
        and approved
        and not currency
        and not guard_failed
        and row.get("status") == "passed"
        and (
            not managed
            or sync.get("usdOverridesUpdated") == 0
            and type(sync.get("usdOverridesUpdated")) is int
        )
    )
    reason = (
        ""
        if verified
        else "currency"
        if currency
        else "protection"
        if guard_failed
        else "price_failed"
    )
    return dict(
        ok=verified,
        catalogOk=catalog,
        checkedAt=int(when),
        protected=protected,
        pending=pending[:512],
        currencyError=currency,
        reason=reason,
        advertised=models if known else None,
        refreshedAt=fetched if verified else (previous or {}).get("refreshedAt"),
    )


def public_pool(slug, row, *, since=None, latest=None):
    """One freshness decision for both admin views. A skip never renews a catalog."""
    valid = row.get("ok") is True
    total = row.get("advertised")
    pending = len(row.get("pending") or [])
    stamp = row.get("refreshedAt")
    start = stamp or since
    stale = bool(start and time.time() - start > STALE)
    latest = latest or {}
    status = latest.get("status")
    # Older records have only a batch timestamp. Do not infer which pools a
    # partial run reached from their timestamps or the current registry order.
    matched = bool(row.get("run") and row["run"] == latest.get("id"))
    if matched:
        attempt = "passed" if valid else "failed"
    elif status in ("skipped", "running", "interrupted", "failed"):
        attempt = "unchecked" if status == "failed" else status
    elif row.get("checkedAt"):
        attempt = "passed" if valid else "failed"
    else:
        attempt = "waiting" if since else "unknown"
    origin = latest.get("scheduled")
    return dict(
        scope=slug,
        ok=valid,
        checkedAt=row.get("checkedAt"),
        refreshedAt=stamp,
        stale=stale,
        attempt=attempt,
        attemptAt=latest.get("updated"),
        source="scheduled" if origin is True else "manual" if origin is False else "unknown",
        sampledAt=row.get("sampledAt"),
        covered=total - pending if valid and type(total) is int and 0 <= pending <= total else None,
        available=total if type(total) is int and 0 <= total <= 512 else None,
        pending=pending if valid else None,
        reason=row.get("reason", "") if row.get("reason") in m.REASONS else "",
    )


def health(row, summary):
    """Only the selected pool's evidence, never a job, grant or sibling result."""
    return {
        **{k: v for k, v in summary.items() if k not in ("scope", "pending")},
        **{k: row.get(k) for k in ("catalogOk", "protected", "currencyError")},
        "pending": row.get("pending", []),
    }


def current_receipt(row, introduced):
    """Ignore a previous incarnation of the same slug, including inherited dates."""
    if introduced is None or not row:
        return row
    checked = row.get("checkedAt")
    refreshed = row.get("refreshedAt")
    if not introduced or type(checked) is not int or not introduced <= checked <= time.time() + 300:
        return {}
    if refreshed is not None and not (
        type(refreshed) is int and introduced <= refreshed <= checked + 1
    ):
        return {} if row.get("ok") else dict(row, refreshedAt=None)
    return row


def results(cfg, pools=(), *, starts=None):
    state = read(state_file(cfg))
    rows = state.get("pools", {})
    since = state.get("enabledAt") if state.get("grant") else None
    zone, _ = schedules.managed_clock(cfg)
    latest = last_receipt(cfg, state, zone)
    output = {}
    for slug in pools or rows:
        row = current_receipt(rows.get(slug, {}), (starts or {}).get(slug))
        output[slug] = health(row, public_pool(slug, row, since=since, latest=latest))
    return output


def legacy_scheduled(cfg, receipt):
    """Pre-source receipts need proof from the exact same local job, never a time guess."""
    uid = receipt.get("id")
    start, end = receipt.get("startedAt"), receipt.get("updated")
    if not (
        isinstance(uid, str)
        and re.fullmatch(r"[a-f0-9]{32}", uid)
        and receipt.get("status") in ("succeeded", "failed", "skipped")
        and type(start) is int
        and type(end) is int
        and 0 < start <= end
    ):
        return False
    try:
        job = m.journal_entry(cfg, uid)
    except (OSError, ValueError, TypeError, sqlite3.Error, Rejected):
        return False
    return (
        isinstance(job, dict)
        and job.get("scheduled") is True
        and job.get("component") == "prices"
        and job.get("scope") == "all"
        and job.get("action") == "refresh"
        and all(job.get(k) == receipt.get(k) for k in ("id", "status", "reason"))
        and type(job.get("created")) is int
        and type(job.get("updated")) is int
        and 0 < job["created"] <= start <= end <= job["updated"]
    )


def last_receipt(cfg, state, zone):
    latest = state.get("last", {})
    if latest and state.get("claimedAt"):
        latest = dict(latest, startedAt=state["claimedAt"])
        if "scheduled" not in latest and legacy_scheduled(cfg, latest):
            latest["scheduled"] = True
    if latest.get("status") == "running" and time.time() - latest["updated"] > 270:
        latest = dict(latest, status="interrupted", reason="review")
    missed = read(state_file(cfg, "prices-skip.json"))
    if missed.get("updated", 0) > latest.get("updated", 0) and not (
        missed.get("reason") == "busy"
        and schedules.claimed_today(state, daily.site_day(missed["updated"], zone), zone)
    ):
        return missed
    return latest


def scheduled_timing(receipt):
    """Retain one timer outcome across manual refreshes, without copying job or pool data."""
    if not isinstance(receipt, dict) or receipt.get("scheduled") is not True:
        return None
    start, end = receipt.get("startedAt", 0), receipt.get("updated")
    if type(start) is not int or type(end) is not int or not 0 <= start <= end:
        return None
    if receipt.get("status") not in ("succeeded", "failed", "interrupted", "skipped"):
        return None
    timing = dict(scheduled=True, startedAt=start, updated=end, status=receipt["status"])
    if receipt.get("reason") in ("manual", "day_changed"):
        timing["reason"] = receipt["reason"]
    return timing


def note_manual_claim(cfg, state, day, zone):
    """Only a real timer entering the lock can confirm a same-day manual skip."""
    last = state.get("last", {})
    if last.get("scheduled") is not False or daily.site_day(state.get("claimedAt", 0), zone) != day:
        return
    previous = scheduled_timing(state.get("lastScheduled"))
    if previous and daily.site_day(previous["startedAt"] or previous["updated"], zone) >= day:
        return
    now = int(time.time())
    if daily.site_day(now, zone) == day:
        state["lastScheduled"] = dict(
            scheduled=True, startedAt=0, updated=now, status="skipped", reason="manual"
        )
        persist(cfg, state)


def view(cfg, pools, legacy=None, *, starts=None):
    result = dict(
        component="prices", scope="all", actions=[], automatic=False, reason="", bound=False
    )
    if not configured(cfg):
        result["external"] = True
        result["pools"] = [public_pool(k, (legacy or {}).get(k, {})) for k in pools]
        return result
    state = read(state_file(cfg))
    rows = targets()
    ensure([k for k, _ in rows] == pools, "changed")
    grant = state.get("grant") or {}
    active = bool(grant)
    problem = ""
    zone, times = schedules.managed_clock(cfg)
    timer = cfg.site.price_unit + ".timer"
    clock = times.get("prices")
    identity = binding(cfg, rows)
    actions = ["disable_prices"] if grant else []
    try:
        verify_service(cfg)
        stamp, tz, nxt, running = schedules.calendars([timer])[timer]
        ensure(running and stamp == clock and tz == schedules.canonical_zone(zone), "changed")
        result.update(bound=True, at=clock, timezone=zone, nextAt=nxt)
        if grant:
            try:
                verify_grant(cfg, rows, grant, grant["actor"])
            except Exception:
                problem = "changed"
                active = False
        if pools:
            actions.append("refresh")
            if not grant:
                actions.append("enable_prices")
    except Exception:
        problem = "unavailable"
        active = False
    latest = last_receipt(cfg, state, zone)
    result.update(
        automatic=active,
        enabledAt=state.get("enabledAt") or 0,
        reason=problem,
        actions=actions,
        last=latest,
        pools=[
            public_pool(
                k,
                current_receipt(state.get("pools", {}).get(k, {}), (starts or {}).get(k)),
                since=state.get("enabledAt") if grant else None,
                latest=latest,
            )
            for k in pools
        ],
        expected=sha256(
            encode([identity, state, clock, zone, window.policy(cfg), actions])
        ).hexdigest(),
    )
    previous = scheduled_timing(state.get("lastScheduled"))
    if latest.get("scheduled") is False and previous:
        result["lastScheduled"] = previous
    return result


def plan(cfg, pools, request):
    ensure(configured(cfg) and request["scope"] == "all", "unavailable")
    item = view(cfg, pools)
    ensure(
        request["expected"] == item["expected"] and request["action"] in item["actions"], "changed"
    )
    if request["action"] == "enable_prices":
        window.allow(cfg, "prices")
    return item


def execute(cfg, job):
    ensure(m.allowed(job["actor"]), "forbidden")
    rows = targets()
    plan(cfg, [k for k, _ in rows], job)
    state = read(state_file(cfg))
    ensure(m.allowed(job["actor"]) and rows == targets(), "changed")
    action = job["action"]
    if action == "refresh":
        refresh(cfg, state, rows, job)
        return
    set_policy(cfg, state, rows, job)


def set_policy(cfg, state, rows, job):
    """The caller has confirmed the scope and holds the maintenance locks."""
    ensure(job["action"] in ("disable_prices", "enable_prices"), "invalid")
    grant = None
    if job["action"] == "enable_prices":
        grant = dict(actor=job["actor"], mapping=binding(cfg, rows))
        if job.get("source") == "local-root":
            grant["source"] = "local-root"
        verify_grant(cfg, rows, grant, job["actor"])
    persist(
        cfg,
        dict(state, grant=grant, change=job["id"], enabledAt=int(time.time()) if grant else None),
    )


def receipt(job, status, reason=""):
    return dict(
        id=job["id"],
        updated=int(time.time()),
        status=status,
        reason=reason,
        scheduled=job.get("scheduled") is True,
    )


class Expired(BaseException):
    """Do not catch a hard deadline as a retryable HTTP error."""


def native(rows, authorize, on_row):
    # Imported only by the short-lived worker, after taking both locks.
    from . import prices

    ensure(list(prices.POOLS) == rows, "changed")

    def stop(*args):
        raise Expired()

    original = signal.signal(signal.SIGALRM, stop)
    signal.alarm(prices.TOTAL_SECONDS)
    try:
        return prices.reference_only(authorize, on_row)
    except Expired:
        raise Rejected("timeout") from None
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, original)


def refresh(cfg, state, rows, job):
    scheduled = job.get("scheduled")

    def authorize():
        ensure(rows and rows == targets(), "changed")
        if scheduled:
            verify_grant(cfg, rows, state["grant"], job["actor"])
            window.guard(cfg, "prices")
        else:
            ensure(m.allowed(job["actor"]), "forbidden")

    completed = []

    def save_row(item):
        slug = item["pool"]
        ensure(slug == rows[len(completed)][0], "changed")
        completed.append(slug)
        results = state.setdefault("pools", {})
        sampled = int(time.time())
        results[slug] = dict(
            report(item, sampled, results.get(slug)), sampledAt=sampled, run=job["id"]
        )
        state["last"]["completed"] = len(completed)
        persist(cfg, state)

    zone, _ = schedules.managed_clock(cfg)
    now = int(time.time())
    day = daily.site_day(now, zone)
    if scheduled:
        if day != daily.site_day(job["created"], zone):
            # Service verification and journal I/O can straddle midnight.
            # Neither the next day's claim nor the last good catalog is ours.
            raise daily.DayChanged("changed")
        state.pop("lastScheduled", None)
    elif previous := scheduled_timing(last_receipt(cfg, state, zone)):
        state["lastScheduled"] = previous
    state.update(day=day, claimedAt=now, last=receipt(job, "running"))
    persist(cfg, state)
    try:
        authorize()
        record = native(rows, authorize, save_row)
        ensure(
            record.get("scope") == REPORT
            and [r["pool"] for r in record["pools"]] == [k for k, _ in rows],
            "price_failed",
        )
        ensure(completed == [k for k, _ in rows], "price_failed")
        # Each callback ran after that pool's readback. Keep its actual time.
        state["pools"] = {slug: state["pools"][slug] for slug in completed}
        ensure(
            record.get("status") == "passed" and all(row["ok"] for row in state["pools"].values()),
            "price_failed",
        )
    except Exception as exc:
        issue = daily.failure(exc)
        if issue in ("forbidden", "changed") and scheduled:
            state["grant"] = None
        state["last"] = dict(
            receipt(job, "skipped" if issue == "window" else "failed", issue),
            completed=len(completed),
        )
        persist(cfg, state)
        raise
    state["last"] = receipt(job, "succeeded")
    persist(cfg, state)


def scheduled(cfg):
    """A single existing timer dispatches this entry. Never reenter a locking script."""
    from . import lifecycle as life

    started = int(time.time())
    ensure(configured(cfg), "unavailable")
    if not enabled(cfg):
        return 0
    job = dict(
        component="prices",
        scope="all",
        scheduled=True,
        action="refresh",
        id=secrets.token_hex(16),
        created=started,
        proof="",
    )
    try:
        with daily.dispatch(cfg, "prices") as today:
            state = read(state_file(cfg))
            grant = state.get("grant")
            if not grant:
                return 0
            zone, times = schedules.managed_clock(cfg)
            if daily.site_day(started, zone) != today:
                raise daily.DayChanged("changed")
            if schedules.claimed_today(state, today, zone):
                note_manual_claim(cfg, state, today, zone)
                return 0
            life.idle()
            verify_service(cfg)
            key = cfg.site.price_unit + ".timer"
            stamp, tz, _, running = schedules.calendars([key])[key]
            ensure(
                stamp == times["prices"] and tz == schedules.canonical_zone(zone) and running,
                "changed",
            )
            job["actor"] = grant["actor"]
            job["source"] = grant.get("source", "access")
            m.record(cfg, job, "running")
            try:
                refresh(cfg, state, targets(), job)
            except daily.DayChanged:
                m.record(cfg, job, "skipped", "day_changed")
                raise
            except Exception as exc:
                issue = daily.failure(exc)
                m.record(cfg, job, "skipped" if issue == "window" else "failed", issue)
                return 0 if issue == "window" else 1
            m.record(cfg, job, "succeeded")
            return 0
    except daily.DayChanged:
        schedules.atomic(
            state_file(cfg, "prices-skip.json"), encode(receipt(job, "skipped", "day_changed"))
        )
        return 0
    except Exception as exc:
        issue = daily.failure(exc)
        # This receipt is separate. A busy dispatch must never rewrite the active worker.
        schedules.atomic(
            state_file(cfg, "prices-skip.json"),
            encode(receipt(job, "skipped" if issue == "busy" else "failed", issue)),
        )
        return 75 if issue == "busy" else 1
