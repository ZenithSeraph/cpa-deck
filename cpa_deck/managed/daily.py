"""One opt-in run per target and site day. Timers can select only a component."""

from contextlib import ExitStack, closing, contextmanager
from datetime import date, datetime
from hashlib import sha256
import hmac
import json
import re
import secrets
import sqlite3
import time
from zoneinfo import ZoneInfo

from . import maintenance as m
from .maintenance import Rejected, encode, ensure, trusted

COMPONENTS = ("cpa", "keeper", "billing")
CONTROLS = ("enable_daily", "disable_daily", "enable_backup", "disable_backup")


def units(python, config, *, times=None, timezone="Etc/UTC"):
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
    order = sorted(times, key=times.get) if times else [""]
    after = ["network-online.target"]
    for component in order:
        name = "cpa-deck-daily" + ("-" + component if component else "")
        command = "maintenance-daily" + (" " + component if component else "")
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
TimeoutStartSec=infinity
KillMode=control-group
ExecStart={python} -I -B -m cpa_deck.managed --config {config} {command}
"""
        after.append(name + ".service")
        rendered[name + ".timer"] = f"""[Unit]
Description=Check opted-in CPA Deck components daily

[Timer]
OnCalendar=*-*-* {clock}
Persistent=true
{jitter}
Unit={name}.service

[Install]
WantedBy=timers.target
"""
    return rendered


def active(rule):
    return bool(rule.get("updates") or rule.get("backups"))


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
            result[component, scope] = json.loads(body, object_pairs_hook=m.unique)
        return result


def write_rule(db, key, rule, *, source=None):
    target = "/".join(key)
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


def suspend(cfg, job):
    # A deliberate rollback must not be undone by tomorrow's check.
    key = job["component"], job["scope"]
    rule = rules(cfg).get(key)
    if rule and rule.get("updates"):
        save(
            cfg,
            key,
            dict(
                rule,
                updates=None,
                nonce=secrets.token_hex(16),
                changed=int(time.time()),
                changedBy=job.get("actor", "system"),
            ),
            source="rollback",
        )


def mapping(key):
    from . import pool_registry

    rows = {
        p["slug"]: p["port"]
        for p in pool_registry.active_pools()
        if key[0] == "cpa" or p["slug"] == key[1]
    }
    ensure(rows, "changed")
    return sha256(encode(rows)).hexdigest()


def view(cfg, pools):
    policies = rules(cfg)
    try:
        rows = {key: item[0] for key, item in m.targets(cfg, pools).items()}
    except Exception:
        if not any(active(rule) for rule in policies.values()):
            raise
        rows = {}
    for key, rule in policies.items():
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
        site = getattr(cfg, "site", None)
        at = getattr(site, "maintenance_times", {}).get(key[0], "")
        timezone = getattr(site, "timezone", "Etc/UTC")
        token = sha256(encode([key, rule, at, timezone])).hexdigest()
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
            expected=context,
            revoke=token,
            updated=rule.get("updated", 0),
            status=rule.get("status", ""),
            backupSucceeded=rule.get("backupSucceeded") is True,
            reason=rule.get("reason", ""),
        )
    return list(rows.values())


@contextmanager
def exclusive(cfg):
    from . import lifecycle as life

    try:
        with ExitStack() as stack:
            life.lock(stack, m.journal(cfg).parent / "submit.lock")
            ensure(not m.busy(m.last(cfg)), "busy")
            for path in life.LOCKS:
                life.lock(stack, path)
            if life.JOB.exists():
                other = json.loads(life.JOB.read_bytes())
                ensure(not m.busy(other) or time.time() - life.JOB.stat().st_mtime > 900, "busy")
            yield
    except life.Conflict:
        raise Rejected("busy") from None


def control(cfg, pools, actor, data, authorize):
    phase = data.get("phase")
    fields = {"component", "scope", "expected", "action"}
    ensure(
        phase in ("preview", "apply")
        and set(data) == fields | {"phase"} | ({"ticket"} if phase == "apply" else set())
        and all(type(v) is str for v in data.values())
        and data["component"] in COMPONENTS
        and data["action"] in CONTROLS
        and re.fullmatch("[0-9a-f]{64}", data["expected"]),
        "invalid",
    )
    key = data["component"], data["scope"]
    enable = data["action"].startswith("enable_")
    field = "updates" if data["action"].endswith("_daily") else "backups"
    request = {k: data[k] for k in fields}
    now = int(time.time())
    with exclusive(cfg):
        ensure(authorize() and m.allowed(actor), "forbidden")
        target = next((r for r in view(cfg, pools) if (r["component"], r["scope"]) == key), {})
        daily = target.get("daily")
        ensure(
            daily
            and daily["expected" if enable else "revoke"] == data["expected"]
            and daily[field] != enable,
            "changed",
        )
        if enable:
            check_capability(target, field)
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
        rule = rules(cfg).get(key, {})
        ensure(authorize() and m.allowed(actor), "forbidden")
        rule[field] = dict(actor=actor, mapping=mapping(key)) if enable else None
        rule.update(changedBy=actor, nonce=prefix[11:], changed=now, day=rule.get("day", -1))
        save(cfg, key, rule, source="access")
    return 200, dict(ok=True, changed=True)


def newer(current, candidate):
    def numbers(version):
        ensure(re.fullmatch(r"v?[0-9]+(?:\.[0-9]+){1,3}", version), "incompatible")
        return tuple(map(int, version.lstrip("v").split(".")))

    old, new = numbers(current), numbers(candidate)
    ensure(old[0] == new[0], "incompatible")
    return new + (0,) * (4 - len(new)) > old + (0,) * (4 - len(old))


def process(cfg, key, rule, day):
    from . import lifecycle as life
    from . import pool_registry

    def perform(action, grant, checked=None):
        def confirm():
            ensure(m.allowed(grant["actor"]), "forbidden")
            if grant.get("source") == "local-root":
                from .owner_policy import verify_owner

                verify_owner(cfg, grant["actor"])
            ensure(mapping(key) == grant["mapping"], "changed")
            ensure(cfg.features.scheduled_updates and cfg.features.maintenance, "unavailable")

        confirm()
        life.idle()
        pools = [p["slug"] for p in pool_registry.active_pools()]
        row = checked or m.targets(cfg, pools).get(key, (None,))[0]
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
        m.record(cfg, job, "running")
        try:
            result = m.execute(cfg, job, confirm)
        except Exception as exc:
            m.record(cfg, job, "failed", failure(exc))
            raise
        m.record(cfg, job, "succeeded")
        return result

    def failure(exc):
        if isinstance(exc, life.Conflict):
            return "busy"
        if isinstance(exc, Rejected) and str(exc) in m.REASONS:
            return str(exc)
        return "failed"

    result, reason, switching = "unchanged", "", False
    # Persist the claim BEFORE the first call. A crash is never an invitation to retry.
    rule.update(
        day=day, status="running", backupSucceeded=False, updated=int(time.time()), reason=""
    )
    save(cfg, key, rule)
    if rule.get("updates"):
        try:
            ensure(key[0] in COMPONENTS, "forbidden")
            row = perform("check", rule["updates"])
            if row["candidate"] and row["candidate"] != row["current"]:
                ensure(newer(row["current"], row["candidate"]), "incompatible")
                ensure("upgrade" in row["actions"], row["reason"] or "unavailable")
                switching = True
                perform("upgrade", rule["updates"], row)
                result = "updated"
        except Exception as exc:
            reason = failure(exc)
            if switching or reason in ("forbidden", "changed"):
                rule["updates"] = None
    # upgrade MUST already have verified its own point. A failed switch needs review.
    if rule.get("backups") and not switching:
        try:
            perform("backup", rule["backups"])
            result = "backed_up"
        except Exception as exc:
            issue = failure(exc)
            if issue in ("forbidden", "changed"):
                rule["backups"] = None
            reason = reason or issue
    rule.update(
        status="failed" if reason else result,
        backupSucceeded=result == "backed_up",
        reason=reason,
        updated=int(time.time()),
    )
    save(cfg, key, rule)
    return not reason


def run(cfg, component=None):
    """Synchronous oneshot. Only retry an unclaimed lock, never an adapter action."""
    ensure(cfg.features.maintenance and cfg.features.scheduled_updates)
    ensure(component is None or component in COMPONENTS, "invalid")
    zone = ZoneInfo(getattr(getattr(cfg, "site", None), "timezone", "Etc/UTC"))
    for delay in (0, 5, 15, 30):
        if delay:
            time.sleep(delay)
        try:
            with exclusive(cfg):
                day = (datetime.fromtimestamp(time.time(), zone).date() - date(1970, 1, 1)).days
                outcomes = []
                for key, rule in sorted(rules(cfg).items()):
                    if (component and key[0] != component) or not active(rule):
                        continue
                    if rule.get("status") == "running":
                        rule.update(
                            status="interrupted", reason="review", updates=None, backups=None
                        )
                        save(cfg, key, rule)
                        outcomes.append(False)
                    elif rule["day"] >= day:
                        outcomes.append(rule.get("status") not in ("failed", "interrupted"))
                    else:
                        outcomes.append(process(cfg, key, rule, day))
                return 0 if all(outcomes) else 1
        except Rejected as exc:
            if str(exc) != "busy":
                raise
    raise Rejected("busy")
