"""One opt-in run per target and site day. Timers can select only a component."""

from contextlib import ExitStack, closing, contextmanager
from datetime import date, datetime
from hashlib import sha256
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
from zoneinfo import ZoneInfo

from .. import schedules, maintenance_window as window
from . import maintenance as m
from .maintenance import Rejected, encode, ensure, trusted

COMPONENTS = ("cpa", "keeper", "billing")
CONTROLS = ("enable_daily", "disable_daily", "enable_backup", "disable_backup")


def units(python, config, *, times=None, timezone="Etc/UTC", price_time="", price_unit=""):
    """Without explicit times preserve the existing single UTC timer."""
    from .settings import validate_times

    times = {} if times is None else times
    validate_times(times)
    ensure(re.fullmatch(r"[A-Za-z0-9_+./-]{1,64}", timezone), "invalid")
    ZoneInfo(timezone)
    zone = "UTC" if timezone == "Etc/UTC" else timezone
    for value in (python, config):
        ensure(
            re.fullmatch(r"/[A-Za-z0-9_+./-]+", value) and ".." not in value.split("/"), "invalid"
        )
    rendered = {}
    if price_time:
        ensure(
            times
            and re.fullmatch(schedules.STAMP, price_time, re.ASCII)
            and price_time not in times.values()
            and re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9_.-]{0,100}", price_unit)
            and price_unit not in {"cpa-deck-update", *("cpa-deck-daily-" + key for key in times)},
            "invalid",
        )
        times = dict(times, prices=price_time)
    order = sorted(times, key=times.get) if times else [""]
    after = ["network-online.target"]
    for component in order:
        name = "cpa-deck-daily" + ("-" + component if component else "")
        command = "maintenance-daily" + (" " + component if component else "")
        if component == "prices":
            name, command = price_unit, "price-daily"
        clock = f"{times[component]} {zone}" if component else "03:30:00 UTC"
        jitter = "AccuracySec=1s\nRandomizedDelaySec=0" if component else "RandomizedDelaySec=300"
        rendered[name + ".service"] = f"""[Unit]
Description=CPA Deck daily maintenance
Wants=network-online.target
After={" ".join(after)}

[Service]
Type=oneshot
UMask=0077
WorkingDirectory=/
LimitCORE=0
TimeoutStartSec={"300" if component == "prices" else "infinity"}
KillMode=control-group
ExecStart={python} -I -B -m cpa_deck.managed --config {config} {command}
"""
        after.append(name + ".service")
        rendered[name + ".timer"] = f"""[Unit]
Description=Check opted-in CPA Deck components daily

[Timer]
OnCalendar=*-*-* {clock}
Persistent={"false" if component else "true"}
{jitter}
Unit={name}.service

[Install]
WantedBy=timers.target
"""
    return rendered


def active(rule):
    return bool(rule.get("updates") or rule.get("backups"))


def pause_updates(rule, reason):
    """Keep the reason for a protective stop independent of the latest backup."""
    if rule.get("updates"):
        rule["updatePause"] = dict(reason=reason, at=int(time.time()), nonce=rule.get("nonce"))
        rule["updates"] = None


def current_pause(rule):
    pause = rule.get("updatePause")
    nonce = rule.get("nonce")
    if (
        not rule.get("updates")
        and type(pause) is dict
        and isinstance(nonce, str)
        and re.fullmatch(r"[0-9a-f]{32}", nonce)
        and pause.get("nonce") == nonce
        and pause.get("reason") in ("switch", "interrupted", "rollback", "grant")
        and type(pause.get("at")) is int
        and 0 < pause["at"] <= 253402300799
    ):
        return dict(reason=pause["reason"], at=pause["at"])


def resolve_orphaned_claim(rule):
    # Revocation and dispatch share the same lock. Once both grants are gone,
    # no worker can finish this old claim. Retain the date to prevent replay.
    if rule.get("status") == "running" and not active(rule):
        rule.update(status="interrupted", reason="review", backupSucceeded=False)


@contextmanager
def database(cfg, *, write=False):
    path = m.journal(cfg)
    if write:
        path.parent.mkdir(mode=0o700, exist_ok=True)
    trusted(path.parent, directory=True)
    if path.exists():
        trusted(path, private=True)
    with (
        closing(
            sqlite3.connect(
                path.as_uri() + ("?mode=rwc" if write else "?mode=ro"), uri=True, timeout=2
            )
        ) as db,
        db,
    ):
        if write:
            db.execute(
                "CREATE TABLE IF NOT EXISTS maintenance (id TEXT PRIMARY KEY, body BLOB NOT NULL)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS daily (target TEXT PRIMARY KEY, body BLOB NOT NULL)"
            )
        yield db


def rules(cfg):
    if not m.journal(cfg).exists():
        return {}
    with database(cfg) as db:
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='daily'"
        ).fetchone():
            return {}
        result = {}
        for target, body in db.execute("SELECT target, body FROM daily"):
            component, scope = target.split("/")
            ensure(
                (component == "cpa" and scope == "all")
                or (
                    component in ("keeper", "billing")
                    and re.fullmatch("[a-z][a-z0-9]{1,19}", scope)
                )
            )
            rule = json.loads(body, object_pairs_hook=m.unique)
            resolve_orphaned_claim(rule)
            result[component, scope] = rule
        return result


def write_rule(db, key, rule, *, source=None):
    target = "/".join(key)
    resolve_orphaned_claim(rule)
    if source:
        prior = db.execute("SELECT body FROM daily WHERE target=?", (target,)).fetchone()
        before = json.loads(prior[0], object_pairs_hook=m.unique) if prior else {}
        if source in ("access", "local-root"):
            # A backup-only edit keeps a known pause. A new update grant clears
            # it. Older writers change the nonce without carrying the evidence.
            rule.pop("updatePause", None)
            if not rule.get("updates") and (pause := current_pause(before)):
                rule["updatePause"] = dict(pause, nonce=rule.get("nonce"))
    if source and active(rule):
        # Changing another option must not restart an existing grant's clock.
        rule["enabledAt"] = before.get("enabledAt", 0) if active(before) else rule["changed"]
        if rule.get("backups"):
            rule["backupsSince"] = (
                before.get("backupsSince") or before.get("changed", rule["changed"])
                if before.get("backups")
                else rule["changed"]
            )
    if not active(rule):
        rule.pop("enabledAt", None)
    if not rule.get("backups"):
        rule.pop("backupsSince", None)
    db.execute("INSERT OR REPLACE INTO daily VALUES (?,?)", (target, encode(rule)))
    if source:
        db.execute("CREATE TABLE IF NOT EXISTS daily_audit (target TEXT, body BLOB NOT NULL)")
        event = dict(
            source=source,
            updated=rule["changed"],
            actor=rule["changedBy"],
            backups=bool(rule.get("backups")),
            updates=bool(rule.get("updates")),
        )
        db.execute("INSERT INTO daily_audit VALUES (?,?)", (target, encode(event)))


def save(cfg, key, rule, *, source=None):
    with database(cfg, write=True) as db:
        write_rule(db, key, rule, source=source)


def check_capability(target, field):
    capability, action = ("automatic", "check") if field == "updates" else ("snapshots", "backup")
    ensure(
        target.get(capability) and target["healthy"] and action in target["actions"], "unavailable"
    )


def suspend(cfg, job, *, source="rollback"):
    # Rollback and interrupted switches require review across the affected component.
    selected = [
        (key, rule)
        for key, rule in rules(cfg).items()
        if key[0] == job["component"]
        and (job["scope"] == "all" or key[1] == job["scope"])
        and rule.get("updates")
    ]
    if not selected:
        return False
    cause = {"rollback": "rollback", "batch_interrupted": "interrupted", "batch_failed": "switch"}
    with database(cfg, write=True) as db:
        for key, rule in selected:
            rule.update(
                nonce=secrets.token_hex(16),
                changed=int(time.time()),
                changedBy=job.get("actor", "system"),
            )
            pause_updates(rule, cause[source])
            write_rule(db, key, rule, source=source)
    return True


def mapping(key):
    from . import pool_registry

    rows = {
        p["slug"]: p["port"]
        for p in pool_registry.active_pools()
        if key[0] == "cpa" or p["slug"] == key[1]
    }
    ensure(rows, "changed")
    return sha256(encode(rows)).hexdigest()


def outcomes(rule):
    # Receipts are local. Only expose the finite set of results the UI understands.
    return {
        key: value
        for key, value in rule.get("outcome", {}).items()
        if key in {"check", "upgrade", "backup"}
        and value in {"succeeded", "unchanged", "skipped", "failed", "protected", "review"}
    }


def backup_overdue(rule, row):
    if not rule.get("backups"):
        return False
    verified = row.get("latest", {}).get("verifiedAt") or row.get("backupAt") or 0
    # New grants have one full daily cycle plus headroom for an offset change.
    since = verified or rule.get("backupsSince") or rule.get("changed", 0)
    return bool(since and time.time() - since > 27 * 3600)


def last_skip(cfg, component):
    path = m.journal(cfg).parent / f"{component}-skip.json"
    if not os.path.lexists(path):
        return {}
    trusted(path, private=True)
    record = json.loads(path.read_bytes(), object_pairs_hook=m.unique)
    ensure(
        type(record) is dict
        and type(record.get("updated")) is int
        and record.get("reason") in ("busy", "changed"),
        "review",
    )
    # Keep the on-disk reason readable by older releases.
    reason = "day_changed" if record.get("crossedDay") is True else record["reason"]
    return dict(updated=record["updated"], reason=reason)


def missed(cfg, component, reason, stamp, *, crossed_day=False):
    record = dict(reason=reason, updated=stamp)
    if crossed_day:
        record["crossedDay"] = True
    schedules.atomic(m.journal(cfg).parent / f"{component}-skip.json", encode(record))


def view(cfg, pools):
    policies = rules(cfg)
    zone, times = schedules.managed_clock(cfg)
    period = window.policy(cfg)
    skips = {name: last_skip(cfg, name) for name in COMPONENTS}
    try:
        rows = {key: item[0] for key, item in m.targets(cfg, pools).items()}
    except Exception:
        if not any(active(rule) for rule in policies.values()):
            raise
        rows = {}
    for key, rule in policies.items():
        if key[0] != "cpa" and key[1] not in pools and not active(rule):
            # Retain history in the journal, not in the active pools' result.
            continue
        if (active(rule) or rule.get("reason")) and key not in rows:
            # Revocation remains possible after a target disappears or an adapter outage.
            rows[key] = dict(
                component=key[0],
                scope=key[1],
                actions=[],
                current="",
                healthy=False,
                reason="unavailable",
            )
    for key, row in rows.items():
        rule = policies.get(key, {})
        if not (row.get("automatic") or row.get("snapshots") or active(rule) or rule.get("reason")):
            continue
        at = times.get(key[0], "")
        timezone = zone
        token = sha256(encode([key, rule, at, timezone, period])).hexdigest()
        context = (
            sha256(encode([token, row["expected"], mapping(key)])).hexdigest()
            if "expected" in row
            else ""
        )
        row["daily"] = dict(
            at=at,
            timezone=timezone,
            updates=bool(rule.get("updates")),
            backups=bool(rule.get("backups")),
            enabledAt=rule.get("enabledAt", 0),
            expected=context,
            revoke=token,
            startedAt=rule.get("claimedAt", 0),
            updated=rule.get("updated", 0),
            status=rule.get("status", ""),
            backupSucceeded=rule.get("backupSucceeded") is True,
            backupStale=backup_overdue(rule, row),
            outcome=outcomes(rule),
            reason=rule.get("reason", ""),
        )
        if pause := current_pause(rule):
            row["daily"]["updatePause"] = pause
        # A missed timer never owns the daily claim. Do not hide a real result
        # if a duplicate dispatch found the lock held later the same day.
        skip = skips[key[0]]
        if (
            active(rule)
            and skip
            and rule.get("status") != "running"
            and skip["updated"] > max(rule.get("changed", 0), rule.get("updated", 0))
            and not schedules.claimed_today(rule, site_day(skip["updated"], zone), zone)
        ):
            row["daily"].update(
                skip, status="skipped", startedAt=0, backupSucceeded=False, outcome={}
            )
    return list(rows.values())


@contextmanager
def exclusive(cfg, *, reconcile=True):
    from . import lifecycle as life

    try:
        with ExitStack() as stack:
            life.lock(stack, m.journal(cfg).parent / "submit.lock")
            previous = m.last(cfg)
            ensure(not m.busy(previous), "busy")
            for path in life.LOCKS:
                life.lock(stack, path)
            if life.JOB.exists():
                other = json.loads(life.JOB.read_bytes())
                ensure(not m.busy(other) or time.time() - life.JOB.stat().st_mtime > 900, "busy")
            if reconcile:
                m.review_interruption(cfg, previous)
            else:
                ensure(not m.needs_review(previous), "review")
            yield
    except life.Conflict:
        raise Rejected("busy") from None


def control(cfg, pools, actor, data, authorize):
    from . import batches

    phase = data.get("phase")
    fields = {"component", "scope", "expected", "action"}
    ensure(
        phase in ("preview", "apply")
        and set(data) == fields | {"phase"} | ({"ticket"} if phase == "apply" else set())
        and all(type(v) is str for v in data.values())
        and data["component"] in COMPONENTS
        and data["scope"] == "all"
        and data["action"] in CONTROLS
        and re.fullmatch("[0-9a-f]{64}", data["expected"]),
        "invalid",
    )
    component = data["component"]
    enable = data["action"].startswith("enable_")
    field = "updates" if data["action"].endswith("_daily") else "backups"
    request = {k: data[k] for k in fields}
    now = int(time.time())
    with exclusive(cfg):
        ensure(authorize() and m.allowed(actor), "forbidden")
        target = batches.component(component, view(cfg, pools), pools) or {}
        daily = target.get("daily")
        ensure(
            daily
            and daily["expected" if enable else "revoke"] == data["expected"]
            and (daily[field] != enable or (enable and daily.get(field + "Mixed"))),
            "changed",
        )
        if enable:
            check_capability(target, field)
            window.allow(cfg, component, len(pools))
            if field == "updates" and window.policy(cfg):
                ensure(target.get("timeGuard"), "window_unsupported")
        if phase == "preview":
            prefix = str(now) + "." + secrets.token_hex(16)
            return 200, dict(
                ok=True,
                item=target,
                pools=pools,
                ticket=prefix + "." + m.signature(prefix, actor, request, "daily"),
            )
        ticket = data["ticket"]
        ensure(re.fullmatch(r"[0-9]{10}\.[0-9a-f]{32}\.[0-9a-f]{64}", ticket), "invalid")
        prefix, mac = ticket.rsplit(".", 1)
        ensure(
            0 <= now - int(prefix[:10]) <= 120
            and hmac.compare_digest(mac, m.signature(prefix, actor, request, "daily")),
            "changed",
        )
        policies = rules(cfg)
        keys = [(component, "all")] if component == "cpa" else [(component, s) for s in pools]
        if not enable:
            keys = [k for k, r in policies.items() if k[0] == component and r.get(field)]
        ensure(keys, "changed")
        ensure(authorize() and m.allowed(actor), "forbidden")
        with database(cfg, write=True) as db:
            for key in keys:
                rule = policies.get(key, {})
                ensure(not enable or rule.get("status") != "running", "review")
                rule[field] = dict(actor=actor, mapping=mapping(key)) if enable else None
                rule.update(
                    changedBy=actor, nonce=prefix[11:], changed=now, day=rule.get("day", -1)
                )
                write_rule(db, key, rule, source="access")
    return 200, dict(ok=True, changed=True)


def newer(current, candidate):
    def numbers(version):
        ensure(re.fullmatch(r"v?[0-9]+(?:\.[0-9]+){1,3}", version), "incompatible")
        return tuple(map(int, version.lstrip("v").split(".")))

    old, new = numbers(current), numbers(candidate)
    ensure(old[0] == new[0], "incompatible")
    return new + (0,) * (4 - len(new)) > old + (0,) * (4 - len(old))


def failure(exc):
    from . import lifecycle as life

    if isinstance(exc, life.Conflict):
        return "busy"
    if isinstance(exc, Rejected) and str(exc) in m.REASONS:
        return str(exc)
    return "failed"


def authorized(cfg, key, grant):
    ensure(m.allowed(grant["actor"]), "forbidden")
    if grant.get("source") == "local-root":
        from .owner_policy import verify_owner

        verify_owner(cfg, grant["actor"])
    ensure(mapping(key) == grant["mapping"], "changed")
    ensure(cfg.features.scheduled_updates and cfg.features.maintenance, "unavailable")


def perform(
    cfg, key, action, grant, checked=None, revalidate=None, *, switch_by=None, on_dispatch=None
):
    from . import lifecycle as life, pool_registry

    def confirm():
        authorized(cfg, key, grant)
        if revalidate:
            revalidate()
        # Repeat immediately before dispatch, after any slow status/role read.
        window.guard(cfg, key[0])

    confirm()
    life.idle()
    pools = [p["slug"] for p in pool_registry.active_pools()]
    rows = m.targets(cfg, pools)
    row = checked or rows.get(key, (None,))[0]
    ensure(row and action in row["actions"], (row and row["reason"]) or "unavailable")
    job = dict(
        actor=grant["actor"],
        component=key[0],
        scope=key[1],
        action=action,
        created=int(time.time()),
        id=secrets.token_hex(16),
        expected=row["expected"],
        proof="",
        scheduled=True,
        source=grant.get("source", "access"),
    )
    if switch_by is not None:
        job["switchBy"] = switch_by

    def before_dispatch():
        ensure([p["slug"] for p in pool_registry.active_pools()] == pools, "changed")
        confirm()

    m.record(cfg, job, "running")
    try:
        result, _ = m.execute_one(cfg, job, pools, rows, before_dispatch, on_dispatch=on_dispatch)
    except Exception as exc:
        m.record(cfg, job, "skipped" if failure(exc) == "window" else "failed", failure(exc))
        raise
    m.record(cfg, job, "succeeded")
    return result


def process_component(cfg, component, due, day, zone):
    """Claim the whole wave, collect fresh offers, then change at most one pool at a time."""
    from . import batches, pool_registry

    pools = [p["slug"] for p in pool_registry.active_pools()]
    keys = [(component, "all")] if component == "cpa" else [(component, s) for s in pools]
    updating = {k: r["updates"] for k, r in due.items() if r.get("updates")}
    reasons = {}
    results = {}
    attempted = set()
    # Persist claims together. Never replay an interrupted change as if it had failed to start.
    with database(cfg, write=True) as db:
        claimed = int(time.time())
        # An earlier component in a combined run may have taken us past
        # midnight. It owns its claim, but this group must not take tomorrow's.
        if site_day(claimed, zone) != day:
            missed(cfg, component, "changed", claimed, crossed_day=True)
            return True
        for key, rule in due.items():
            rule.update(
                day=day,
                claimedAt=claimed,
                status="running",
                backupSucceeded=False,
                outcome={
                    action: "skipped"
                    for action, enabled in (
                        ("check", rule.get("updates")),
                        ("upgrade", rule.get("updates")),
                        ("backup", rule.get("backups")),
                    )
                    if enabled
                },
                updated=claimed,
                reason="",
            )
            write_rule(db, key, rule)

    def confirm_all():
        ensure(pools == [p["slug"] for p in pool_registry.active_pools()], "changed")
        ensure(keys and set(keys) == set(updating), "incomplete")
        for key in keys:
            authorized(cfg, key, updating[key])

    if updating:
        try:
            # Revalidate every individual grant before allowing a single version change.
            for key, grant in updating.items():
                authorized(cfg, key, grant)
            confirm_all()
            window.guard(cfg, component, len(keys))
            checked = {}
            for key in keys:
                try:
                    checked[key] = perform(cfg, key, "check", updating[key])
                    due[key]["outcome"]["check"] = "succeeded"
                except Exception as exc:
                    reasons[key] = failure(exc)
                    if reasons[key] != "window":
                        due[key]["outcome"]["check"] = "failed"
            ensure(not reasons, next(iter(reasons.values()), "failed"))
            offers = []
            for key in keys:
                row = checked[key]
                if row["candidate"] and row["candidate"] != row["current"]:
                    ensure(newer(row["current"], row["candidate"]), "incompatible")
                    ensure("upgrade" in row["actions"], row["reason"] or "unavailable")
                    offers.append(row["candidate"])
            goal = batches.common(offers)
            if not offers:
                ensure(len({r["current"] for r in checked.values()}) == 1, "versions")
                for key in checked:
                    due[key]["outcome"]["upgrade"] = "unchanged"
            else:
                ensure(batches.consistent(checked.values()), "versions")
                ensure(
                    goal
                    and all(
                        r["current"] == goal or r["candidate"] == goal for r in checked.values()
                    ),
                    "versions",
                )
                confirm_all()
                if window.policy(cfg):
                    ensure(
                        all(row.get("timeGuard") for row in checked.values()), "window_unsupported"
                    )
                live = m.targets(cfg, pools)
                for key in keys:
                    ensure(
                        live.get(key, ({},))[0].get("expected") == checked[key]["expected"],
                        "changed",
                    )
                pending = [k for k in keys if checked[k]["current"] != goal]
                for key in checked:
                    if key not in pending:
                        due[key]["outcome"]["upgrade"] = "unchanged"
                for index, key in enumerate(pending):
                    limit = window.guard(cfg, component, len(pending) - index)
                    bounds = {"switch_by": limit} if limit is not None else {}
                    try:
                        perform(
                            cfg,
                            key,
                            "upgrade",
                            updating[key],
                            checked[key],
                            confirm_all,
                            on_dispatch=attempted.add,
                            **bounds,
                        )
                    except Rejected as exc:
                        # A window refusal guarantees that the adapter did not switch.
                        if str(exc) in ("window", "window_unsupported"):
                            attempted.discard(key)
                        raise
                    results[key] = "updated"
                    due[key]["outcome"].update(upgrade="succeeded", backup="protected")
                live = m.targets(cfg, pools)
                ensure(
                    all(live[k][0]["current"] == goal and live[k][0]["healthy"] for k in keys),
                    "changed",
                )
        except Exception as exc:
            reason = failure(exc)
            for key in updating:
                if key not in results:
                    reasons.setdefault(key, reason)
                    if key in attempted:
                        # A missing post-switch receipt cannot prove a usable snapshot.
                        due[key]["outcome"].update(upgrade="review", backup="review")
                if attempted or reason in ("forbidden", "changed", "incomplete"):
                    pause_updates(due[key], "switch" if attempted else "grant")
            if attempted and len(results) == len(attempted) and reason != "window":
                for key in results:
                    reasons.setdefault(key, reason)
    # Missing, revoked or inconsistent update grants never cancel other authorized snapshots.
    for key in sorted(due, key=lambda k: keys.index(k) if k in keys else len(keys)):
        rule = due[key]
        if rule.get("backups") and key not in attempted:
            try:
                perform(cfg, key, "backup", rule["backups"])
                results[key] = "backed_up"
                rule["outcome"]["backup"] = "succeeded"
            except Exception as exc:
                issue = failure(exc)
                if issue != "window":
                    rule["outcome"]["backup"] = "failed"
                    if reasons.get(key) == "window":
                        reasons[key] = issue
                if issue in ("forbidden", "changed"):
                    rule["backups"] = None
                reasons.setdefault(key, issue)
        rule.update(
            status="skipped"
            if reasons.get(key) == "window"
            else "failed"
            if key in reasons
            else results.get(key, "unchanged"),
            backupSucceeded=results.get(key) == "backed_up",
            reason=reasons.get(key, ""),
            updated=int(time.time()),
        )
        save(cfg, key, rule)
    return not any(r != "window" for r in reasons.values())


@contextmanager
def acquire(lock, scheduled, *, extended=False):
    """Retry only entry into the lock. Never retry anything inside the lease."""
    delays = (0, 5, 15, 30) if scheduled else (0,)
    if scheduled and extended:
        delays += (50,) * 5
    deadline = time.monotonic() + sum(delays)
    with ExitStack() as stack:
        for index, delay in enumerate(delays):
            if delay:
                remaining = deadline - time.monotonic()
                ensure(remaining > 0, "busy")
                time.sleep(min(delay, remaining))
            try:
                stack.enter_context(lock())
                break
            except Rejected as exc:
                if str(exc) != "busy" or index == len(delays) - 1:
                    raise
        yield


def site_day(now, zone):
    return (datetime.fromtimestamp(now, ZoneInfo(zone)).date() - date(1970, 1, 1)).days


class DayChanged(Rejected):
    """The original unclaimed timer elapsed on an earlier local date."""


@contextmanager
def dispatch(cfg, component):
    """An old dispatch cannot cross local midnight or adopt a changed clock."""

    def plan(now):
        zone, clocks = schedules.managed_clock(cfg)
        return (site_day(now, zone), zone, clocks, window.policy(cfg))

    before = plan(time.time())
    extended = bool(before[-1]) and component != "prices"
    with ExitStack() as stack:
        try:
            stack.enter_context(acquire(lambda: exclusive(cfg), True, extended=extended))
            current = plan(time.time())
            ensure(current[1:] == before[1:], "changed")
            if current[0] != before[0]:
                raise DayChanged("changed")
        except Rejected as exc:
            if component != "prices" and str(exc) in ("busy", "changed"):
                # Separate from the ledger, which may still belong to another process.
                stamp = int(time.time())
                for name in COMPONENTS if component is None else [component]:
                    missed(cfg, name, str(exc), stamp, crossed_day=isinstance(exc, DayChanged))
            raise
        yield before[0]


def run(cfg, component=None):
    """Synchronous oneshot. Only retry an unclaimed lock, never an adapter action."""
    ensure(cfg.features.maintenance and cfg.features.scheduled_updates)
    ensure(component is None or component in COMPONENTS, "invalid")
    with dispatch(cfg, component) as day:
        timezone, _ = schedules.managed_clock(cfg)
        outcomes = []
        pending = {}
        for key, rule in sorted(rules(cfg).items()):
            if (component and key[0] != component) or not active(rule):
                continue
            if rule.get("status") == "running":
                pause_updates(rule, "interrupted")
                rule.update(status="interrupted", reason="review", backups=None)
                save(cfg, key, rule)
                outcomes.append(False)
            elif schedules.claimed_today(rule, day, timezone):
                outcomes.append(rule.get("status") not in ("failed", "interrupted"))
            else:
                pending.setdefault(key[0], {})[key] = rule
        for name, group in pending.items():
            outcomes.append(process_component(cfg, name, group, day, timezone))
        return 0 if all(outcomes) else 1
