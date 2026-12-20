"""Out-of-band schedule enrollment for an explicitly authorized host owner.

No HTTP route, login session, component action or credential is created here.
The owner remains the revocable authority. Local operations are audited separately.
"""

from contextlib import ExitStack
from dataclasses import asdict
from hashlib import sha256
import hmac
import json
import os
import re
import secrets
import sys
import time

from . import daily, maintenance as m, settings
from .maintenance import encode, ensure, Rejected


def verify_owner(cfg, owner):
    from . import portal_admin_roster as roster

    settings.trusted(roster.ROSTER, private=True)
    try:
        data, accounts = roster.read_roster()
        actual = roster.owner_member_id(json.loads(data, object_pairs_hook=m.unique))
        ensure(
            actual == owner
            and m.allowed(owner)
            and sum(row.get("memberId") == owner for row in accounts.values()) == 1,
            "forbidden",
        )
    except (AttributeError, KeyError, TypeError, ValueError):
        raise Rejected("forbidden") from None
    ensure(settings.load(cfg.source) == cfg, "changed")
    return sha256(data).hexdigest()


def validate(phase, payload):
    ensure(phase in ("preview", "apply"), "invalid")
    required = {"schema", "ownerMemberId", "targets"}
    if phase == "apply":
        required.add("ticket")
    ensure(type(payload) is dict and set(payload) == required, "invalid")
    ensure(
        type(payload["schema"]) is int
        and payload["schema"] == 1
        and type(payload["ownerMemberId"]) is str
        and re.fullmatch(r"member-[a-f0-9]{32}", payload["ownerMemberId"])
        and type(payload["targets"]) is list
        and 1 <= len(payload["targets"]) <= 201,
        "invalid",
    )
    if phase == "apply":
        ensure(
            type(payload["ticket"]) is str and re.fullmatch("[0-9a-f]{64}", payload["ticket"]),
            "invalid",
        )
    seen = set()
    for row in payload["targets"]:
        ensure(
            type(row) is dict and set(row) == {"component", "scope", "updates", "backups"},
            "invalid",
        )
        component, scope = row["component"], row["scope"]
        ensure(
            component in daily.COMPONENTS
            and type(scope) is str
            and (
                scope == "all" if component == "cpa" else re.fullmatch("[a-z][a-z0-9]{1,19}", scope)
            )
            and type(row["updates"]) is bool
            and type(row["backups"]) is bool
            and (component, scope) not in seen,
            "invalid",
        )
        seen.add((component, scope))


def require_local(cfg):
    ensure(os.name == "posix" and os.geteuid() == 0 and os.getuid() == 0, "forbidden")
    ensure(cfg.features.maintenance and cfg.features.scheduled_updates, "unavailable")


def manage(cfg, phase, payload):
    require_local(cfg)
    validate(phase, payload)
    from . import lifecycle as life, portal_admin_roster as roster, pool_registry

    actor = payload["ownerMemberId"]
    with daily.exclusive(cfg), ExitStack() as stack:
        settings.trusted(roster.ROSTER.parent, directory=True)
        life.lock(stack, roster.ROSTER.parent / ".portal-admin.lock")
        roster_version = verify_owner(cfg, actor)
        pools = [p["slug"] for p in pool_registry.active_pools()]
        rows = {(row["component"], row["scope"]): row for row in daily.view(cfg, pools)}
        policies = daily.rules(cfg)
        pending = {}
        before = []
        # Match the exact target set, state, settings and prior grants on confirmation.
        binding = [
            actor,
            roster_version,
            sha256(encode(asdict(cfg))).hexdigest(),
            pools,
            payload["targets"],
        ]
        expanded = []
        for target in payload["targets"]:
            if target["component"] != "cpa" and target["scope"] == "all":
                ensure(pools, "unavailable")
                expanded.extend(dict(target, scope=slug) for slug in pools)
            else:
                expanded.append(target)
        ensure(len({(t["component"], t["scope"]) for t in expanded}) == len(expanded), "invalid")
        for component in ("keeper", "billing"):
            selected = {
                r["scope"] for r in expanded if r["component"] == component and r["updates"]
            }
            ensure(not selected or selected == set(pools), "incomplete")
        for target in expanded:
            key = target["component"], target["scope"]
            row = rows.get(key)
            ensure(row and "daily" in row and (key[0] == "cpa" or key[1] in pools), "unavailable")
            rule = dict(policies.get(key, {}))
            ensure(
                rule.get("status") != "running" or not (target["updates"] or target["backups"]),
                "review",
            )
            current = {k: bool(rule.get(k)) for k in ("updates", "backups")}
            before.append(dict(component=key[0], scope=key[1], **current))
            mapping = daily.mapping(key)
            binding.append([key, mapping, row["daily"]["expected"], row["daily"]["revoke"]])
            for field, enabled in current.items():
                if target[field]:
                    daily.check_capability(row, field)
                    if not enabled:
                        daily.window.allow(cfg, key[0], len(pools))
                        if field == "updates" and daily.window.policy(cfg):
                            ensure(row.get("timeGuard"), "window_unsupported")
                if enabled == target[field]:
                    if enabled:
                        ensure(
                            rule[field]["mapping"] == mapping and m.allowed(rule[field]["actor"]),
                            "changed",
                        )
                    continue
                rule[field] = (
                    dict(actor=actor, mapping=mapping, source="local-root")
                    if target[field]
                    else None
                )
                pending[key] = rule
        ensure(verify_owner(cfg, actor) == roster_version, "changed")
        now = int(time.time())
        with daily.database(cfg, write=True) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "CREATE TABLE IF NOT EXISTS daily_preview (slot INTEGER PRIMARY KEY, created INTEGER, proof TEXT)"
            )
            if phase == "preview":
                ticket = secrets.token_hex(32)
                proof = sha256(encode([ticket, binding])).hexdigest()
                db.execute("INSERT OR REPLACE INTO daily_preview VALUES(1,?,?)", (now, proof))
                return dict(
                    ok=True,
                    schema=1,
                    targets=payload["targets"],
                    previous=before,
                    changed=len(pending),
                    ticket=ticket,
                    expires=now + 120,
                )
            staged = db.execute("SELECT created,proof FROM daily_preview WHERE slot=1").fetchone()
            proof = sha256(encode([payload["ticket"], binding])).hexdigest()
            ensure(
                staged and 0 <= now - staged[0] <= 120 and hmac.compare_digest(staged[1], proof),
                "changed",
            )
            for key, rule in pending.items():
                rule.update(
                    changedBy="local-root",
                    changed=now,
                    nonce=secrets.token_hex(16),
                    day=rule.get("day", -1),
                )
                daily.write_rule(db, key, rule, source="local-root")
            db.execute("DELETE FROM daily_preview WHERE slot=1")
            return dict(ok=True, schema=1, changed=len(pending))


def command(cfg, phase, binding=None):
    try:
        raw = sys.stdin.buffer.read(65537)
        ensure(0 < len(raw) <= 65536, "invalid")
        payload = json.loads(raw, object_pairs_hook=m.unique)
        if binding is None:
            result = manage(cfg, phase, payload)
        else:
            from . import owner_schedule

            result = owner_schedule.manage(cfg, phase, payload, binding)
    except Exception as exc:
        reason = (
            str(exc)
            if isinstance(exc, Rejected)
            and str(exc) in (*m.REASONS, "invalid", "clock_conflict", "clock_window", "disabled")
            else "failed"
        )
        result = dict(ok=False, schema=1, reason=reason)
    print(json.dumps(result))
    return 0 if result["ok"] else 1
