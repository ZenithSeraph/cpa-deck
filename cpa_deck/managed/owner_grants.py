"""Apply the Deck daily preset to currently active pool administrators only.

A separate local owner operation. Never invoked by startup, updates or timers.
Only the caller supplies the existing owner id. The preview contains no identities.
"""

from contextlib import ExitStack
from dataclasses import asdict
from hashlib import sha256
import json
import os
import sys
import time

from .. import __version__, permissions
from . import daily, maintenance, owner_policy, settings
from .maintenance import encode, ensure, Rejected


def plan(accounts, owner, registry):
    from .portal_admin_roster import with_policy

    active = {p["slug"] for p in registry["pools"] if p["enabled"]}
    assigned = {p["slug"] for p in registry["pools"]}
    skipped = dict(owner=0, revoked=0, inactive=0, review=0, unassigned=0, unchanged=0)
    preview = []
    rollback = dict(converted=0, legacy=0, suspendedConverted=0, suspendedLegacy=0)
    updated = {}
    for position, (address, row) in enumerate(accounts.items(), 1):
        if row["memberId"] == owner:
            skipped["owner"] += 1
            continue
        if not row.get("enabled", True):
            skipped["revoked"] += 1
            continue
        if permissions.needs_review(row):
            skipped["review"] += 1
            continue
        roles, _ = permissions.managed_access(row)
        pools = {slug for slug, role in roles.items() if role == "admin"}
        if not pools:
            skipped["unassigned"] += 1
            continue
        if not roles.keys() <= assigned:
            skipped["review"] += 1
            continue
        # v0.10 understands deckActions, but cannot use poolPolicy.
        converted = "poolPolicy" in row
        if not active & pools:
            rollback["suspendedConverted" if converted else "suspendedLegacy"] += 1
            skipped["inactive"] += 1
            continue
        rollback["converted" if converted else "legacy"] += 1
        current = permissions.current_policy(row)
        daily = permissions.edit_policy({"profile": "daily"}, current)
        if converted and current == daily:
            skipped["unchanged"] += 1
            continue
        before = permissions.for_pool_admin(current["actions"])
        after = permissions.for_pool_admin(daily["actions"])
        updated[address] = with_policy(row, pools, daily)
        preview.append(
            {
                "position": position,
                "before": len(before),
                "readOnly": not before,
                "active": len(pools & active),
                "retained": len(pools - active),
                "add": [k for k in after if k not in before],
                "remove": [k for k in before if k not in after],
                "convert": not converted,
            }
        )
    return updated, {
        "changes": preview,
        "skipped": skipped,
        "daily": list(permissions.DAILY),
        "basic": list(permissions.BASIC),
        # A legacy reader may act on fields ignored by this release. In particular,
        # zero classified legacy assignments cannot clear an unresolved roster.
        "beforeRollback": {
            **rollback,
            "unresolved": skipped["review"],
            "coverage": "incomplete" if skipped["review"] else "classified",
        },
    }


def run(cfg, phase, payload):
    from . import lifecycle, peer_policy, portal_admin_roster as roster, preflight

    ensure(os.name == "posix" and os.geteuid() == 0 and os.getuid() == 0, "forbidden")
    ensure(cfg.features.administrators, "unavailable")
    ensure(phase in ("preview", "apply"), "invalid")
    applying = phase == "apply"
    fields = {"schema", "ownerMemberId"} | ({"issuedAt", "digest"} if applying else set())
    ensure(
        type(payload) is dict
        and set(payload) == fields
        and type(payload["schema"]) is int
        and payload["schema"] == 1,
        "invalid",
    )
    actor = payload["ownerMemberId"]
    ensure(type(actor) is str, "invalid")
    with daily.exclusive(cfg, reconcile=False), ExitStack() as stack:
        settings.trusted(roster.ROSTER.parent, directory=True)
        lifecycle.lock(stack, roster.ROSTER.parent / ".portal-admin.lock")
        registry = peer_policy.REGISTRY
        ensure(preflight.validate_roster(registry) == actor, "forbidden")
        original = owner_policy.verify_owner(cfg, actor)
        data, accounts, version = roster.read_versioned(registry)
        ensure(sha256(data).hexdigest() == original, "changed")
        changes, review = plan(accounts, actor, registry)
        wanted = {**accounts, **changes}
        if changes:
            try:
                roster.roster_bytes(data, wanted)
            except ValueError:
                raise Rejected("invalid") from None
        now = int(time.time())
        issued = payload.get("issuedAt", now)
        ensure(type(issued) is int and 0 <= now - issued <= 300, "changed")
        # A content fingerprint for a root-only compare-and-swap, never a login token.
        digest = sha256(
            encode(["pool-admin-daily", __version__, actor, asdict(cfg), version, review, issued])
        ).hexdigest()
        result = dict(ok=True, schema=1, phase=phase, issuedAt=issued, digest=digest, **review)
        if applying:
            ensure(payload["digest"] == digest, "changed")
            ensure(
                owner_policy.verify_owner(cfg, actor) == original
                and roster.roster_version(data, registry) == version,
                "changed",
            )
            if changes:
                try:
                    roster.write_roster(data, wanted)
                    ensure(
                        roster.read_roster()[1] == wanted
                        and preflight.validate_roster(registry) == actor,
                        "review",
                    )
                except Exception:
                    # The replacement may have completed. Require a new read, not a retry.
                    raise Rejected("review") from None
            result["written"] = len(changes)
        return result


def command(cfg, phase):
    try:
        raw = sys.stdin.buffer.read(4097)
        ensure(0 < len(raw) <= 4096, "invalid")
        result = run(cfg, phase, json.loads(raw, object_pairs_hook=maintenance.unique))
    except Exception as exc:
        reason = str(exc) if isinstance(exc, Rejected) else "failed"
        if reason not in {"changed", "review", "busy", "invalid", "unavailable", "forbidden"}:
            reason = "failed"
        result = dict(ok=False, schema=1, reason=reason)
    print(json.dumps(result))
    return 0 if result["ok"] else 1
