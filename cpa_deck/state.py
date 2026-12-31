"""Local intent journal. Never persist a CPA key, upstream body or bearer token."""

from contextlib import contextmanager
import hashlib
import json
import os
import re
import secrets
import sqlite3
import time

from .config import ConfigError, check, email, label, strict
from . import permissions
from .managed.member_identity import RETENTION, normalized


class Problem(Exception):
    def __init__(self, code, status=409):
        self.code, self.status = code, status
        super().__init__(code)


def owner_address(db):
    """Use the same ownership check at startup, on requests and for the updater."""
    rows = db.execute("SELECT email FROM owner LIMIT 2").fetchall()
    check(len(rows) == 1, "expected exactly one owner in the state database")
    address = rows[0][0]
    check(email(address) == address, "invalid owner address in the state database")
    return address


def version(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def member_revision(pool, tag, directory):
    # Read-only views still need to notice a lost or recovered strong ETag.
    # Only a revision backed by a strong tag may act as a write precondition.
    return version(
        [
            pool,
            tag,
            {
                kid: {k: v for k, v in row.items() if k not in ("canEditMember", "linkRequired")}
                for kid, row in directory.items()
            },
        ]
    )


def imported_member_id(pool, kid):
    return "member-" + version([pool, kid])[:32]


def expect(left, right):
    if left != right:
        raise Problem("changed")


KEY_RESULTS = {
    "ok": "succeeded",
    "pending": "reconcile_required",
    "reviewed": "reviewed",
    "conflict": "conflict",
}


SCHEMA = """
CREATE TABLE IF NOT EXISTS owner(email TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS admin_names(email TEXT PRIMARY KEY, alias TEXT, fullname TEXT);
CREATE TABLE IF NOT EXISTS grants(email TEXT, pool TEXT, PRIMARY KEY(email,pool));
CREATE TABLE IF NOT EXISTS pools(id TEXT PRIMARY KEY, enabled INTEGER);
CREATE TABLE IF NOT EXISTS members(pool TEXT, kid TEXT, label TEXT, PRIMARY KEY(pool,kid));
CREATE TABLE IF NOT EXISTS confirmations(request TEXT PRIMARY KEY, digest TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS profiles(
 pool TEXT, mid TEXT, alias TEXT, fullname TEXT, revision INTEGER, PRIMARY KEY(pool,mid)
);
CREATE TABLE IF NOT EXISTS journal(
    request TEXT PRIMARY KEY, at INTEGER, actor TEXT, pool TEXT, action TEXT, target TEXT, status TEXT
);
CREATE INDEX IF NOT EXISTS recent ON journal(pool,at);
CREATE INDEX IF NOT EXISTS pending_by_pool ON journal(pool) WHERE status='pending';
PRAGMA user_version=1;
"""


class State:
    def __init__(self, config):
        self.cfg = config
        self.path = config.state / "deck.sqlite3"

    @contextmanager
    def db(self, create=False):
        uri = self.path.as_uri() + ("?mode=rwc" if create else "?mode=rw")
        db = sqlite3.connect(uri, uri=True, timeout=3)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA trusted_schema=OFF")
            with db:
                yield db
        finally:
            db.close()

    def initialize(self, address):
        owner = email(address)
        self.cfg.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.validate_dir()
        with self.db(True) as db:
            check(
                db.execute("PRAGMA user_version").fetchone()[0] == 0
                and not db.execute("SELECT 1 FROM sqlite_master").fetchone(),
                "state already exists",
            )
            db.executescript(SCHEMA)
            db.execute("BEGIN IMMEDIATE")
            from .publication import SCHEMA as public_schema

            db.execute(public_schema)
            if db.execute("SELECT 1 FROM owner").fetchone():
                raise Problem("already-initialized")
            db.execute("INSERT INTO owner VALUES(?)", (owner,))
            self.event(db, "bootstrap", "local", "", "init", owner, "ok")

    def validate_dir(self):
        path = self.cfg.state
        check(not path.is_symlink() and path.is_dir(), "invalid state directory")
        if os.name == "posix":
            check(
                path.stat().st_uid == os.geteuid() and not path.stat().st_mode & 0o077,
                "state directory must be owned by the service user with mode 0700",
            )

    def validate(self):
        self.validate_dir()
        with self.db() as db:
            check(
                db.execute("PRAGMA user_version").fetchone()[0] == 1,
                "state needs migration or a newer release",
            )
            check(db.execute("PRAGMA quick_check").fetchone()[0] == "ok", "state integrity error")
            owner_address(db)
            existing = {p for pools in self._roster(db)["admins"].values() for p in pools}
            check(any(self._pool_states(db).values()), "all pools disabled")
            check(existing <= self.cfg.pools.keys(), "revoke pool grants before removing a pool")

    def event(self, db, request, actor, pool, action, target, status):
        try:
            db.execute(
                "INSERT INTO journal VALUES(?,?,?,?,?,?,?)",
                (request, int(time.time()), actor, pool, action, target, status),
            )
        except sqlite3.IntegrityError:
            raise Problem("duplicate") from None

    def resolve(self, request):
        with self.db() as db:
            updated = db.execute(
                "UPDATE journal SET status='reviewed' WHERE request=? AND status='pending'",
                (request_id(request),),
            )
            check(updated.rowcount == 1, "no pending operation")

    def enabled(self, pool):
        with self.db() as db:
            row = db.execute("SELECT enabled FROM pools WHERE id=?", (pool.id,)).fetchone()
            return bool(row[0]) if row else pool.enabled

    def _pool_states(self, db):
        overrides = dict(db.execute("SELECT id,enabled FROM pools"))
        return {p.id: bool(overrides.get(p.id, p.enabled)) for p in self.cfg.pools.values()}

    @staticmethod
    def _owner(db):
        try:
            return owner_address(db)
        except ConfigError:
            raise Problem("forbidden", 403) from None

    @staticmethod
    def _restricted(db, actor=None):
        from .auth import unique

        tables = ("delegations", "pool_policies", "pool_policies_v2", "pool_policies_v3")
        present = {
            row[0]
            for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name IN (?,?,?,?)", tables
            )
        }
        for table in tables:
            if table not in present:
                continue
            query = (
                "SELECT email,pools,permissions, "
                "EXISTS(SELECT 1 FROM admin_names n WHERE n.email=d.email) "
                f"FROM {table} d"
            )
            rows = (
                db.execute(query)
                if actor is None
                else db.execute(query + " WHERE email=?", (actor,))
            )
            for address, ids, raw, has_name in rows:
                check(has_name, "orphaned administrator permissions")
                pools = json.loads(ids)
                check(type(pools) is list and pools and all(type(p) is str for p in pools))
                check(len(set(pools)) == len(pools))
                value = json.loads(raw, object_pairs_hook=unique)
                if table == "pool_policies_v3":
                    check(permissions.valid_assignments(pools, value), "invalid pool assignments")
                    yield address, pools, value, None
                elif table != "delegations":
                    check(
                        permissions.valid_policy(value, historical=True)
                        and ("fast" in value["actions"]) == (table == "pool_policies_v2"),
                        "invalid administrator policy",
                    )
                    yield address, pools, None, version(value)
                else:
                    permissions.normalize(value, permissions.STANDALONE)
                    yield address, pools, None, version(value)

    def access(self, actor, slug=None):
        """Read the role, operation grants and enabled pools in one short snapshot."""
        with self.db() as db:
            db.execute("BEGIN")
            active = {pid for pid, enabled in self._pool_states(db).items() if enabled}
            if self._owner(db) == actor:
                return True, active, list(permissions.ALL)
            allowed = {
                row[0] for row in db.execute("SELECT pool FROM grants WHERE email=?", (actor,))
            }
            policies = None
            for _, ids, policies, _ in self._restricted(db, actor):
                if allowed:
                    raise Problem("forbidden", 403)
                allowed = set(ids)
            allowed &= active
            if not allowed:
                raise Problem("unassigned", 403)
            if slug is not None and slug not in allowed:
                raise Problem("forbidden", 403)
            policies = policies or permissions.daily_assignments(allowed)
            rights = {
                pid: permissions.for_pool_admin(policies[pid]["actions"]) for pid in sorted(allowed)
            }
            return False, allowed, permissions.PoolRights(rights, slug)

    def role(self, actor, permission=None, slug=None):
        owner, allowed, rights = self.access(actor, slug)
        if permission and not owner:
            allowed = {pid for pid in allowed if permission in rights.by_pool[pid]}
            if not allowed or slug is not None and slug not in allowed:
                raise Problem("forbidden", 403)
        return owner, allowed

    def roster(self):
        with self.db() as db:
            db.execute("BEGIN")
            return self._roster(db)

    def _roster(self, db):
        owner = self._owner(db)
        admins = {}
        for row in db.execute("SELECT * FROM grants ORDER BY email,pool"):
            admins.setdefault(row["email"], []).append(row["pool"])
        check(owner not in admins, "conflicting administrator grants")
        legacy = dict.fromkeys(admins, "grants")
        policies = {address: permissions.daily_assignments(ids) for address, ids in admins.items()}
        for addr, pools, rows, old in self._restricted(db):
            check(addr != owner and addr not in admins, "conflicting administrator grants")
            admins[addr] = pools
            policies[addr] = rows or permissions.daily_assignments(pools)
            if old:
                legacy[addr] = old
        return {
            "owner": owner,
            "admins": admins,
            "poolPolicies": policies,
            "legacy": legacy,
            "names": {row[0]: [row[1], row[2]] for row in db.execute("SELECT * FROM admin_names")},
            "enabled": self._pool_states(db),
        }

    @staticmethod
    def _store_grant(db, address, assignments, profile):
        db.execute("DELETE FROM grants WHERE email=?", (address,))
        db.execute("DELETE FROM admin_names WHERE email=?", (address,))
        if not assignments:
            return
        check(permissions.valid_assignments(assignments, assignments))
        db.execute("INSERT INTO admin_names VALUES(?,?,?)", (address, *profile))
        # Older readers cannot turn scoped permissions into broader access.
        # Their revoke/regrant path also removes our row before reusing the name.
        db.execute(
            "CREATE TABLE IF NOT EXISTS pool_policies_v3("
            "email TEXT PRIMARY KEY, pools TEXT NOT NULL, permissions TEXT NOT NULL)"
        )
        db.execute(
            "CREATE TRIGGER IF NOT EXISTS retire_pool_policy_v3 "
            "AFTER DELETE ON admin_names BEGIN "
            "DELETE FROM pool_policies_v3 WHERE email=OLD.email; END"
        )
        db.execute(
            "INSERT INTO pool_policies_v3 VALUES(?,?,?)",
            (address, json.dumps(sorted(assignments)), json.dumps(assignments)),
        )

    def _migrate_grants(self, db):
        roster = self._roster(db)
        changed = 0
        for address in roster["legacy"]:
            assignments = roster["poolPolicies"][address]
            if any(roster["enabled"].get(pid) for pid in assignments):
                name = roster["names"].get(address, ["", "池管理员"])
                self._store_grant(db, address, assignments, name)
                changed += 1
        if changed:
            # Confirm the old grant/retirement triggers worked before commit.
            check(self._roster(db)["poolPolicies"] == roster["poolPolicies"])
        return changed

    def migrate_grants(self):
        """Only at service startup. A check or read never rewrites the database."""
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            return self._migrate_grants(db)

    def change(self, actor, command):
        # Caller holds the process-wide mutation lock. Recheck role under the write transaction.
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            roster = self._roster(db)
            if actor != roster["owner"]:
                raise Problem("forbidden", 403)
            expect(command["version"], version(roster))
            common = {"action", "request", "version"}
            action = command["action"]

            if action == "grant":
                strict(
                    command,
                    common
                    | {
                        "email",
                        "pools",
                        "alias",
                        "fullname",
                        "permissions",
                        "profile",
                        "poolPolicies",
                    },
                )
                address = email(command["email"])
                check(address != actor)
                pools = command["pools"]
                check(
                    type(pools) is list
                    and len(pools) == len(set(pools))
                    and set(pools) <= self.cfg.pools.keys()
                )
                previous = roster["poolPolicies"].get(address, {})
                selected = [pid for pid in pools if roster["enabled"][pid]]
                if (
                    "permissions" in command
                    and "profile" not in command
                    and any(p["profile"] != "legacy" for p in previous.values())
                ):
                    raise Problem("changed")
                assignments = permissions.edit_assignments(
                    command, selected, previous, permissions.STANDALONE
                )
                if pools:
                    check(all(roster["enabled"][pid] or pid in previous for pid in pools))
                    assignments.update(
                        {pid: p for pid, p in previous.items() if not roster["enabled"][pid]}
                    )
                self._store_grant(
                    db,
                    address,
                    assignments,
                    (command.get("alias"), command.get("fullname")),
                )
                self.event(
                    db,
                    command["request"],
                    actor,
                    "",
                    action,
                    address + " " + ",".join(sorted(pools)),
                    "ok",
                )
            elif action == "batch":
                strict(command, common | permissions.BATCH_FIELDS | {"profile"})
                active = {pid for pid, enabled in roster["enabled"].items() if enabled}
                changes = permissions.batch_assignments(command, roster["poolPolicies"], active)
                for address, assignments in changes.items():
                    profile = roster["names"].get(address, ["", "池管理员"])
                    self._store_grant(db, address, assignments, profile)
                if changes:
                    self.event(db, command["request"], actor, "", action, ",".join(changes), "ok")
            elif action == "enable":
                strict(command, common | {"pool", "enabled"})
                pid, value = command["pool"], command["enabled"]
                check(pid in self.cfg.pools and type(value) is bool)
                db.execute("INSERT OR REPLACE INTO pools VALUES(?,?)", (pid, int(value)))
                if value:
                    self._migrate_grants(db)
                self.event(db, command["request"], actor, "", action, pid + " " + str(value), "ok")
            else:
                raise Problem("invalid", 400)

    def directory(self, pool, keys):
        # Native key operations bind identities and versions, never edit grants.
        return self.directory_snapshot(pool, keys, check_pending=False, include_edits=False)[0]

    @staticmethod
    def _member_tables(db):
        # Additive tables leave v1 backups and rollback readers usable.
        db.execute(
            "CREATE TABLE IF NOT EXISTS member_idle("
            "pool TEXT,mid TEXT,since INTEGER NOT NULL,PRIMARY KEY(pool,mid))"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS former_keys("
            "pool TEXT,hid TEXT,kid TEXT,mid TEXT,alias TEXT,at INTEGER,PRIMARY KEY(pool,hid))"
        )

    @staticmethod
    def _detach(db, pool, links, mids):
        # A deletion by label would rescan the entire pool for each member.
        # Both callers have already read these links in this transaction.
        db.executemany(
            "DELETE FROM members WHERE pool=? AND kid=?",
            ((pool, kid) for kid, mid in links.items() if mid in mids),
        )
        db.executemany("DELETE FROM profiles WHERE pool=? AND mid=?", ((pool, mid) for mid in mids))
        db.executemany(
            "DELETE FROM member_idle WHERE pool=? AND mid=?", ((pool, mid) for mid in mids)
        )

    def directory_snapshot(
        self,
        pool,
        keys,
        *,
        check_pending=True,
        retained=None,
        history=None,
        linkable=None,
        observe=False,
        owner=False,
        include_edits=True,
    ):
        from .native import key_id

        with self.db() as db:
            # Report membership, names and the pool's hold from one snapshot.
            db.execute("BEGIN")
            links = dict(db.execute("SELECT kid,label FROM members WHERE pool=?", (pool,)))
            profiles = {
                r["mid"]: dict(
                    memberId=r["mid"],
                    alias=r["alias"],
                    fullname=r["fullname"],
                    version=r["revision"],
                    canEditMember=include_edits,
                )
                for r in db.execute("SELECT * FROM profiles WHERE pool=?", (pool,))
            }
            pending = (check_pending or observe) and self._pending(db, pool) is not None
            extras = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='member_idle'"
            ).fetchone()
            idle = (
                dict(db.execute("SELECT mid,since FROM member_idle WHERE pool=?", (pool,)))
                if extras
                else {}
            )
            # Keep the native order. Resolve each key and imported identity once.
            # A native key may return after its pool membership expired. Its
            # deterministic ID can still be in use elsewhere. Do not import
            # any other pool's names into this view.
            live, unlinked = {}, set()
            for kid in map(key_id, keys):
                mid = links.get(kid)
                if not mid:
                    mid = imported_member_id(pool, kid)
                    profile = profiles.get(mid)
                    if profile and profile["fullname"] == "未命名":
                        profile["generatedName"] = True
                        unlinked.add(mid)
                if include_edits and mid not in profiles:
                    unlinked.add(mid)
                live[kid] = mid
            active = set(live.values())
            # Older releases could materialize a placeholder on alias edit
            # or issue. Only the import's own key proves its origin.
            for kid, mid in links.items():
                profile = profiles.get(mid)
                if (
                    profile
                    and profile["fullname"] == "未命名"
                    and mid == imported_member_id(pool, kid)
                ):
                    profile["generatedName"] = True
                    unlinked.add(mid)
            returning = set()
            if include_edits and (unlinked or profiles):
                for (mid,) in db.execute("SELECT mid FROM profiles WHERE pool<>?", (pool,)):
                    if mid in unlinked:
                        returning.add(mid)
                    elif mid in profiles:
                        profiles[mid]["canEditMember"] = False
            now = int(time.time())
            if history is not None and extras:
                # Removed links supply only historical public labels. No
                # plaintext or binding to a newly imported key is recovered.
                for r in db.execute(
                    "SELECT * FROM former_keys WHERE pool=? AND at>=?", (pool, now - 3 * 86400)
                ):
                    if r["kid"] not in live:
                        history[r["hid"]] = dict(
                            memberId=r["mid"],
                            alias=r["alias"],
                            historical=True,
                            maskedKey="•••• " + r["kid"][:6],
                        )
            if observe and not pending and (profiles or idle or extras):
                for mid in active.intersection(idle):
                    db.execute("DELETE FROM member_idle WHERE pool=? AND mid=?", (pool, mid))
                    idle.pop(mid)
                expired = set()
                for mid in profiles.keys() - active:
                    since = idle.get(mid)
                    if type(since) is not int or not 0 < since <= now:
                        if not extras:
                            self._member_tables(db)
                            extras = True
                        db.execute(
                            "INSERT OR REPLACE INTO member_idle VALUES(?,?,?)", (pool, mid, now)
                        )
                        idle[mid] = now
                    elif now - since >= RETENTION:
                        expired.add(mid)
                if expired:
                    self._detach(db, pool, links, expired)
                    for mid in expired:
                        profiles.pop(mid)
                        idle.pop(mid)
                if (
                    extras
                    and db.execute(
                        "SELECT 1 FROM former_keys WHERE pool=? AND at<? LIMIT 1",
                        (pool, now - RETENTION),
                    ).fetchone()
                ):
                    db.execute(
                        "DELETE FROM former_keys WHERE pool=? AND at<?", (pool, now - RETENTION)
                    )
            if linkable is not None and not pending:
                # A matching import ID in another pool never owns this key.
                # Only this pool's saved or retired bindings can block a new link.
                linkable.update(live.keys() - links.keys())
                if linkable and extras:
                    linkable.difference_update(
                        kid
                        for (kid,) in db.execute(
                            "SELECT kid FROM former_keys WHERE pool=?", (pool,)
                        )
                    )
        for mid in returning.intersection(profiles):
            profiles[mid].update(linkRequired=True, canEditMember=False)
        if retained is not None:
            # Copy after recognizing placeholders, including revoked imports.
            for mid, stamp in idle.items():
                if mid in profiles and mid not in active:
                    retained[mid] = dict(profiles[mid], inactiveSince=stamp)
        members = {}
        for kid, mid in live.items():
            profile = profiles.get(mid)
            if profile is None:
                profile = dict(
                    memberId=mid,
                    alias="key-" + kid[:6],
                    fullname="未命名",
                    generatedName=True,
                    version=1,
                    canEditMember=include_edits,
                )
                if mid in returning:
                    profile.update(linkRequired=True, canEditMember=False)
            if profile.get("generatedName"):
                profile.update(unlinked=True, canEditMember=False)
            members[kid] = profile
        return members, pending

    @staticmethod
    def directory_version(pool, tag, directory):
        if not tag:
            return None
        # A rename leaves both the CPA ETag and the member link unchanged.
        # Bind the action to the same active profiles the operator saw.
        return member_revision(pool, tag, directory)

    @staticmethod
    def _placeholders(db):
        # The original imported link survives additional keys and revocation.
        # A user is free to choose the same text as a real, unique display name.
        return {
            (pool, mid)
            for pool, mid, kid in db.execute(
                "SELECT p.pool,p.mid,m.kid FROM profiles p JOIN members m "
                "ON p.pool=m.pool AND p.mid=m.label WHERE p.fullname=?",
                ("未命名",),
            )
            if imported_member_id(pool, kid) == mid
        }

    @classmethod
    def _unique(cls, db, pid, mid, alias, fullname, *, placeholder=False):
        a, f = normalized(alias), normalized(fullname)
        generated = cls._placeholders(db) if f == "未命名" and not placeholder else set()
        for pool, other, short, full in db.execute(
            "SELECT pool,mid,alias,fullname FROM profiles WHERE pool=?", (pid,)
        ):
            if other != mid and (
                normalized(short) == a
                or (not placeholder and (pool, other) not in generated and normalized(full) == f)
            ):
                raise Problem("alias-in-use")

        if db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='reserved_names'"
        ).fetchone():
            for kind, name in (("alias", a), ("fullname", f)):
                if db.execute(
                    "SELECT 1 FROM reserved_names WHERE pool=? AND digest=? AND expires>?",
                    (pid, version([pid, kind, name]), int(time.time())),
                ).fetchone():
                    raise Problem("alias-in-use")

    def proposal(self, choices, cmd):
        alias, fullname = label(cmd["alias"]), label(cmd["fullname"])
        mid = cmd["member"]
        pool = cmd["pool"]
        with self.db() as db:
            db.execute("BEGIN")
            if mid is not None:
                if any(m["memberId"] == mid for m in choices.values()):
                    raise Problem("member-key")
                current = db.execute(
                    "SELECT alias,fullname FROM profiles WHERE pool=? AND mid=?", (pool, mid)
                ).fetchone()
                if not current or tuple(current) != (alias, fullname):
                    raise Problem("changed")
            self._unique(db, pool, mid, alias, fullname)
        if mid is None:
            desired = normalized(alias)
            if any(normalized(m["alias"]) == desired for m in choices.values()):
                raise Problem("alias-in-use")
            mid = "member-" + secrets.token_hex(16)
        return mid, alias, fullname, None

    def previous_scopes(self, pool, mid):
        """A known Deck revocation must match this exact period of inactivity."""
        with self.db() as db:
            db.execute("BEGIN")
            if (
                db.execute("SELECT 1 FROM members WHERE pool=? AND label=?", (pool, mid)).fetchone()
                or not db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='member_idle'"
                ).fetchone()
            ):
                raise Problem("continuity")
            rows = db.execute(
                "SELECT hid,at,since FROM former_keys JOIN member_idle USING(pool,mid) "
                "WHERE pool=? AND mid=? AND at>=?",
                (pool, mid, int(time.time()) - RETENTION),
            ).fetchall()
            if not rows or not any(r["at"] == r["since"] for r in rows):
                raise Problem("continuity")
            return {r["hid"] for r in rows}

    def link_member(self, actor, pool, cmd, profile):
        """Only metadata changes. Never attach an already owned or reintroduced key."""
        mid, alias, fullname, _ = profile
        kid = cmd["keyId"]
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if self._pending(db, pool):
                raise Problem("pool-held")
            self._member_tables(db)
            if db.execute(
                "SELECT 1 FROM members WHERE pool=? AND kid=? "
                "UNION ALL SELECT 1 FROM former_keys WHERE pool=? AND kid=?",
                (pool, kid, pool, kid),
            ).fetchone():
                raise Problem("changed")
            self._unique(db, pool, mid, alias, fullname)
            if cmd.get("memberId"):
                row = db.execute(
                    "SELECT alias,fullname FROM profiles JOIN member_idle USING(pool,mid) "
                    "WHERE pool=? AND mid=?",
                    (pool, mid),
                ).fetchone()
                if not row or tuple(row) != (alias, fullname):
                    raise Problem("changed")
                db.execute("DELETE FROM member_idle WHERE pool=? AND mid=?", (pool, mid))
            else:
                db.execute("INSERT INTO profiles VALUES(?,?,?,?,1)", (pool, mid, alias, fullname))
            db.execute("INSERT INTO members VALUES(?,?,?)", (pool, kid, mid))
            self.event(db, cmd["request"], actor, pool, "link", kid, "ok")

    def update_member(self, actor, pool, read_keys, cmd):
        """Return only the pools whose displayed profile may have changed."""
        digest = version([actor, pool, cmd])
        with self.db() as db:
            prior = db.execute(
                "SELECT digest FROM confirmations WHERE request=?", (cmd["request"],)
            ).fetchone()
            if prior:
                expect(prior[0], digest)
                return ()
        if "expectedProfile" not in cmd:
            raise Problem("changed")
        # A confirmed request can be recovered without a live CPA connection.
        keys = read_keys()
        mid = cmd["memberId"]
        retained = {}
        live, _ = self.directory_snapshot(pool, keys, retained=retained, include_edits=False)
        choices = (*live.values(), *retained.values())
        alias, fullname = label(cmd["alias"]), label(cmd["fullname"])
        desired = normalized(alias)
        if any(m["memberId"] != mid and normalized(m["alias"]) == desired for m in choices):
            raise Problem("alias-in-use")
        current = next((m for m in choices if m["memberId"] == mid), None)
        if not current or current["version"] != cmd["expectedVersion"]:
            raise Problem("changed")
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            # Recheck after acquiring the lock. A deleted and later recreated
            # link can have revision 1 again, even with a different name.
            profile = (current["version"], current["alias"], current["fullname"])
            if mid in retained:
                saved = db.execute(
                    "SELECT revision,alias,fullname,since FROM profiles "
                    "JOIN member_idle USING(pool,mid) WHERE pool=? AND mid=?",
                    (pool, mid),
                ).fetchone()
                if not saved or tuple(saved) != (*profile, current["inactiveSince"]):
                    raise Problem("changed")
            else:
                saved = db.execute(
                    "SELECT revision,alias,fullname FROM profiles WHERE pool=? AND mid=?",
                    (pool, mid),
                ).fetchone()
                if saved:
                    expect(tuple(saved), profile)
                elif not current.get("generatedName") or not any(
                    who["memberId"] == mid and imported_member_id(pool, kid) == mid
                    for kid, who in live.items()
                ):
                    raise Problem("changed")
            related = db.execute(
                "SELECT pool,alias,fullname FROM profiles WHERE mid=? AND pool<>?", (mid, pool)
            ).fetchall()
            if related or current.get("generatedName"):
                raise Problem("forbidden", 403)
            expect(
                cmd.get("expectedProfile"),
                dict(
                    alias=current["alias"],
                    fullname=current["fullname"],
                    inactiveSince=current.get("inactiveSince"),
                    generatedName=False,
                    linkRequired=False,
                ),
            )
            if fullname == "未命名" and current["fullname"] != fullname:
                # The original link may be gone after rotation. Do not infer
                # provenance from a short-lived history of retired keys.
                raise Problem("placeholder-name", 400)
            self._unique(db, pool, mid, alias, fullname)
            db.execute(
                "INSERT OR REPLACE INTO profiles VALUES(?,?,?,?,?)",
                (pool, mid, alias, fullname, cmd["expectedVersion"] + 1),
            )
            self.event(db, cmd["request"], actor, pool, "rename", mid, "ok")
            db.execute("INSERT INTO confirmations VALUES(?,?)", (cmd["request"], digest))
        return (pool,)

    def remove_member(self, actor, pool, keys, cmd):
        from .native import key_id

        mid = cmd["memberId"]
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if self._pending(db, pool):
                raise Problem("pool-held")
            self._member_tables(db)
            links = dict(db.execute("SELECT kid,label FROM members WHERE pool=?", (pool,)))
            for key in keys:
                kid = key_id(key)
                if (links.get(kid) or imported_member_id(pool, kid)) == mid:
                    raise Problem("changed")
            row = db.execute(
                "SELECT revision,since,alias,fullname FROM profiles "
                "JOIN member_idle USING(pool,mid) WHERE pool=? AND mid=?",
                (pool, mid),
            ).fetchone()
            if not row or tuple(row)[:2] != (cmd["expectedVersion"], cmd["inactiveSince"]):
                raise Problem("changed")
            now = int(time.time())
            db.execute(
                "CREATE TABLE IF NOT EXISTS reserved_names("
                "pool TEXT,digest TEXT,expires INTEGER NOT NULL,PRIMARY KEY(pool,digest))"
            )
            db.execute("DELETE FROM reserved_names WHERE pool=? AND expires<=?", (pool, now))
            for field in ("alias", "fullname"):
                db.execute(
                    "INSERT OR REPLACE INTO reserved_names VALUES(?,?,?)",
                    (pool, version([pool, field, normalized(row[field])]), now + RETENTION),
                )
            self._detach(db, pool, links, {mid})
            self.event(db, cmd["request"], actor, pool, "remove-member", mid, "ok")

    def backup(self, target):
        check(not target.exists(), "backup already exists")
        with self.db() as db:
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(fd)
            backup = sqlite3.connect(target)
            try:
                db.backup(backup)
                check(
                    backup.execute("PRAGMA integrity_check").fetchone()[0] == "ok", "backup failed"
                )
            finally:
                backup.close()

    def recent(self, pool, owner, actor=None):
        return self.recent_by_pool([pool], owner, actor)[pool]

    def recent_by_pool(self, pools, owner, actor):
        """Last 30 insertions per requested pool in one short read transaction."""
        fields = "request,at,action,target,status"
        if owner:
            fields += ",actor"
        if actor is not None:
            fields += ",actor=? AS own"
        select = "SELECT " + fields + " FROM journal "
        result = {}
        with self.db() as db:
            db.execute("BEGIN")
            # The pool/time index does not order insertions after a clock change.
            # Seek through a bounded tail first, without sorting a busy pool's
            # entire history. Use the pool index for older rows of quiet pools.
            cutoff = (db.execute("SELECT max(rowid) FROM journal").fetchone()[0] or 0) - 1024
            for pool in pools:
                args = (actor, pool, cutoff) if actor is not None else (pool, cutoff)
                rows = db.execute(
                    select + "NOT INDEXED WHERE pool=? AND rowid>? ORDER BY rowid DESC LIMIT 30",
                    args,
                ).fetchall()
                if len(rows) < 30 and cutoff > 0:
                    rows.extend(
                        db.execute(
                            select + "WHERE rowid IN (SELECT rowid FROM journal WHERE pool=? "
                            "AND rowid<=? ORDER BY rowid DESC LIMIT ?) ORDER BY rowid DESC",
                            (*args, 30 - len(rows)),
                        )
                    )
                result[pool] = [dict(row) for row in rows]
        return result

    @staticmethod
    def _pending(db, pool):
        return db.execute(
            "SELECT request,actor,action FROM journal WHERE pool=? AND status='pending' LIMIT 1",
            (pool,),
        ).fetchone()

    def pending(self, pool):
        with self.db() as db:
            row = self._pending(db, pool)
            return row["request"] if row else None

    @staticmethod
    def _check_hold(row, actor, command):
        if not row:
            return
        if (row["actor"], row["request"], row["action"]) == (
            actor,
            command["request"],
            command["action"],
        ):
            raise Problem("pending")
        # No command was registered for this caller. Do not return another
        # operator's request ID or suggest that this new request was sent.
        raise Problem("pool-held")

    def check_hold(self, actor, pool, command):
        with self.db() as db:
            self._check_hold(self._pending(db, pool), actor, command)

    @staticmethod
    def _templates(db, pool):
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='issue_templates'"
        ).fetchone():
            return {}
        row = db.execute("SELECT policy FROM issue_templates WHERE pool=?", (pool,)).fetchone()
        return {pool: json.loads(row[0])} if row else {}

    def templates(self, pool):
        with self.db() as db:
            return self._templates(db, pool)

    def set_template(self, actor, pool, command):
        from . import issuance

        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._check_hold(self._pending(db, pool), actor, command)
            rows = self._templates(db, pool)
            update = issuance.revised(pool, rows, command["templateVersion"], command["template"])
            if update:
                self.event(db, command["request"], actor, pool, "template", "", "ok")
                db.execute(
                    "CREATE TABLE IF NOT EXISTS issue_templates(pool TEXT PRIMARY KEY, policy TEXT NOT NULL)"
                )
                db.execute(
                    "INSERT OR REPLACE INTO issue_templates VALUES(?,?)", (pool, json.dumps(update))
                )
                rows[pool] = update
            return issuance.template(pool, rows)

    def key_receipt(self, actor, pool, action, request):
        """Look up a single native mutation without replaying it or returning a secret."""
        check(action in ("create", "rotate", "revoke", "budget", "concurrency"))
        with self.db() as db:
            row = db.execute(
                "SELECT status, target FROM journal "
                "WHERE request=? AND actor=? AND pool=? AND action=?",
                (request, actor, pool, action),
            ).fetchone()
        if row is None:
            return dict(operationStatus="unknown")
        check(row["status"] in KEY_RESULTS and re.fullmatch(r"[a-f0-9]{18}", row["target"]))
        return dict(operationStatus=KEY_RESULTS[row["status"]], keyId=row["target"])

    def prepare(self, actor, pool, command, kid):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            self._check_hold(self._pending(db, pool), actor, command)
            if command["action"] in ("create", "rotate"):
                from . import issuance

                rows = self._templates(db, pool)
                if rows or "templateVersion" in command:
                    expect(
                        command.get("templateVersion"),
                        issuance.template(pool, rows)["templateVersion"],
                    )
            self.event(db, command["request"], actor, pool, command["action"], kid, "pending")

    def finish(self, request, pool, kid, name=None, status="ok", *, retire=None):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if name is not None:
                mid, alias, fullname, original = name
                db.execute(
                    "INSERT OR IGNORE INTO profiles VALUES(?,?,?,?,1)", (pool, mid, alias, fullname)
                )
                if original:
                    # Preserve the origin even if the first key is later revoked.
                    db.execute("INSERT OR IGNORE INTO members VALUES(?,?,?)", (pool, original, mid))
                db.execute("INSERT OR REPLACE INTO members VALUES(?,?,?)", (pool, kid, mid))
                self._member_tables(db)
                db.execute("DELETE FROM member_idle WHERE pool=? AND mid=?", (pool, mid))
            if retire is not None:
                old, hid, who, last = retire
                if not who.get("generatedName"):
                    db.execute("DELETE FROM members WHERE pool=? AND kid=?", (pool, old))
                    self._member_tables(db)
                    now = int(time.time())
                    db.execute(
                        "INSERT OR REPLACE INTO former_keys VALUES(?,?,?,?,?,?)",
                        (pool, hid, old, who["memberId"], who["alias"], now),
                    )
                    if last:
                        db.execute(
                            "INSERT OR REPLACE INTO member_idle VALUES(?,?,?)",
                            (pool, who["memberId"], now),
                        )
            updated = db.execute(
                "UPDATE journal SET status=? WHERE request=? AND status='pending'",
                (status, request),
            )
            check(updated.rowcount == 1)


def request_id(value):
    check(
        isinstance(value, str)
        and re.fullmatch(r"[a-f0-9]{32}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", value),
        "invalid request ID",
    )
    return value.replace("-", "")
