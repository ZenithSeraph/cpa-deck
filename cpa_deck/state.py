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
    return version([pool, tag, directory])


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
        # Old installations have no extra table. No migration on startup or read.
        if not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='delegations'"
        ).fetchone():
            return
        query = "SELECT email,pools,permissions, EXISTS(SELECT 1 FROM admin_names n WHERE n.email=d.email) FROM delegations d"
        rows = (
            db.execute(query) if actor is None else db.execute(query + " WHERE email=?", (actor,))
        )
        for address, ids, raw, has_name in rows:
            check(has_name, "orphaned administrator permissions")
            pools = json.loads(ids)
            check(type(pools) is list and pools and all(type(p) is str for p in pools))
            check(len(set(pools)) == len(pools))
            yield address, pools, permissions.normalize(json.loads(raw), permissions.STANDALONE)

    def access(self, actor):
        """Read the role, operation grants and enabled pools in one short snapshot."""
        with self.db() as db:
            db.execute("BEGIN")
            active = {pid for pid, enabled in self._pool_states(db).items() if enabled}
            if self._owner(db) == actor:
                return True, active, list(permissions.STANDALONE)
            allowed = {
                row[0] for row in db.execute("SELECT pool FROM grants WHERE email=?", (actor,))
            }
            rights = list(permissions.STANDALONE)
            for _, ids, rights in self._restricted(db, actor):
                if allowed:
                    raise Problem("forbidden", 403)
                allowed = set(ids)
            allowed &= active
            if not allowed:
                raise Problem("unassigned", 403)
            return False, allowed, rights

    def role(self, actor, permission=None):
        owner, allowed, rights = self.access(actor)
        if permission and permission not in rights:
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
        restricted = {}
        for addr, pools, rights in self._restricted(db):
            check(addr != owner and addr not in admins, "conflicting administrator grants")
            admins[addr] = pools
            restricted[addr] = rights
        return {
            "owner": owner,
            "admins": admins,
            "permissions": restricted,
            "names": {row[0]: [row[1], row[2]] for row in db.execute("SELECT * FROM admin_names")},
            "enabled": self._pool_states(db),
        }

    @staticmethod
    def _store_grant(db, address, pools, rights, profile):
        db.execute("DELETE FROM grants WHERE email=?", (address,))
        db.execute("DELETE FROM admin_names WHERE email=?", (address,))
        if pools:
            db.execute(
                "INSERT INTO admin_names VALUES(?,?,?)",
                (address, *profile),
            )
        if pools and rights != list(permissions.STANDALONE):
            # On rollback old Deck sees no grant. Its existing grant/revoke
            # path always deletes the name first, retiring this assignment
            # too, so it cannot reappear after a second upgrade.
            db.execute(
                "CREATE TABLE IF NOT EXISTS delegations("
                "email TEXT PRIMARY KEY, pools TEXT NOT NULL, permissions TEXT NOT NULL)"
            )
            db.execute(
                "CREATE TRIGGER IF NOT EXISTS retire_delegation "
                "AFTER DELETE ON admin_names BEGIN "
                "DELETE FROM delegations WHERE email=OLD.email; END"
            )
            db.execute(
                "INSERT INTO delegations VALUES(?,?,?)",
                (address, json.dumps(sorted(pools)), json.dumps(rights)),
            )
        else:
            db.executemany("INSERT INTO grants VALUES(?,?)", [(address, p) for p in pools])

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
                strict(command, common | {"email", "pools", "alias", "fullname", "permissions"})
                address = email(command["email"])
                check(address != actor)
                pools = command["pools"]
                check(
                    type(pools) is list
                    and len(pools) == len(set(pools))
                    and set(pools) <= self.cfg.pools.keys()
                )
                prior = roster["permissions"].get(address, list(permissions.STANDALONE))
                rights = permissions.normalize(
                    command.get("permissions", prior), permissions.STANDALONE
                )
                self._store_grant(
                    db, address, pools, rights, (command.get("alias"), command.get("fullname"))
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
                strict(command, common | permissions.BATCH_FIELDS)
                current = {
                    addr: roster["permissions"].get(addr, permissions.STANDALONE)
                    for addr, ids in roster["admins"].items()
                    if addr != actor and ids and set(ids) <= self.cfg.pools.keys()
                }
                changes = permissions.batch_changes(command, current, permissions.STANDALONE)
                for address, rights in changes.items():
                    pools = roster["admins"][address]
                    profile = roster["names"].get(address, ["", "池管理员"])
                    self._store_grant(db, address, pools, rights, profile)
                if changes:
                    self.event(db, command["request"], actor, "", action, ",".join(changes), "ok")
            elif action == "enable":
                strict(command, common | {"pool", "enabled"})
                pid, value = command["pool"], command["enabled"]
                check(pid in self.cfg.pools and type(value) is bool)
                db.execute("INSERT OR REPLACE INTO pools VALUES(?,?)", (pid, int(value)))
                self.event(db, command["request"], actor, "", action, pid + " " + str(value), "ok")
            else:
                raise Problem("invalid", 400)

    def directory(self, pool, keys):
        return self.directory_snapshot(pool, keys, check_pending=False)[0]

    def directory_snapshot(self, pool, keys, *, check_pending=True):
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
                    canEditMember=True,
                )
                for r in db.execute("SELECT * FROM profiles WHERE pool=?", (pool,))
            }
            pending = check_pending and self._pending(db, pool) is not None
        # An imported key has a deterministic member ID. An extra key or
        # alias edit can materialize its profile without assigning a real name.
        # A user-created member with the same literal text keeps that text.
        for kid, mid in links.items():
            profile = profiles.get(mid)
            if profile and profile["fullname"] == "未命名" and mid == imported_member_id(pool, kid):
                profile["generatedName"] = True
        members = {}
        for key in keys:
            kid = key_id(key)
            mid = links.get(kid) or imported_member_id(pool, kid)
            if kid not in links and mid in profiles and profiles[mid]["fullname"] == "未命名":
                profiles[mid]["generatedName"] = True
            members[kid] = profiles.get(
                mid,
                dict(
                    memberId=mid,
                    alias="key-" + kid[:6],
                    fullname="未命名",
                    generatedName=True,
                    version=1,
                    canEditMember=True,
                ),
            )
        return members, pending

    @staticmethod
    def directory_version(pool, tag, directory):
        if not tag:
            return None
        # A rename leaves both the CPA ETag and the member link unchanged.
        # Bind the action to the same active profiles the operator saw.
        return member_revision(pool, tag, directory)

    @staticmethod
    def proposal(choices, cmd):
        alias, fullname = label(cmd["alias"]), label(cmd["fullname"])
        mid = cmd["member"]
        original = None
        if mid is not None:
            if not any(
                m["memberId"] == mid
                and m["alias"].casefold() == alias.casefold()
                and m["fullname"] == fullname
                for m in choices.values()
            ):
                raise Problem("changed")
            if fullname == "未命名":
                original = next(
                    (
                        kid
                        for kid, member in choices.items()
                        if member["memberId"] == mid
                        and member.get("generatedName")
                        and imported_member_id(cmd["pool"], kid) == mid
                    ),
                    None,
                )
        else:
            if any(m["alias"].casefold() == alias.casefold() for m in choices.values()):
                raise Problem("alias-in-use")
            mid = "member-" + secrets.token_hex(16)
        return mid, alias, fullname, original

    def update_member(self, actor, pool, keys, cmd):
        digest = version([actor, pool, cmd])
        with self.db() as db:
            prior = db.execute(
                "SELECT digest FROM confirmations WHERE request=?", (cmd["request"],)
            ).fetchone()
            if prior:
                expect(prior[0], digest)
                return False
        mid = cmd["memberId"]
        choices = self.directory(pool, keys)
        alias, fullname = label(cmd["alias"]), label(cmd["fullname"])
        if any(
            row["memberId"] != mid and row["alias"].casefold() == alias.casefold()
            for row in choices.values()
        ):
            raise Problem("alias-in-use")
        if not any(
            m["memberId"] == mid and m["version"] == cmd["expectedVersion"]
            for m in choices.values()
        ):
            raise Problem("changed")
        with self.db() as db:
            db.execute(
                "INSERT OR REPLACE INTO profiles VALUES(?,?,?,?,?)",
                (pool, mid, alias, fullname, cmd["expectedVersion"] + 1),
            )
            self.event(db, cmd["request"], actor, pool, "rename", mid, "ok")
            db.execute("INSERT INTO confirmations VALUES(?,?)", (cmd["request"], digest))
        return True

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

    def key_receipt(self, actor, pool, action, request):
        """Look up a single native mutation without replaying it or returning a secret."""
        check(action in ("create", "revoke", "budget", "concurrency"))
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
            self.event(db, command["request"], actor, pool, command["action"], kid, "pending")

    def finish(self, request, pool, kid, name=None, status="ok"):
        with self.db() as db:
            if name is not None:
                mid, alias, fullname, original = name
                db.execute(
                    "INSERT OR IGNORE INTO profiles VALUES(?,?,?,?,1)", (pool, mid, alias, fullname)
                )
                if original:
                    # Preserve the origin even if the first key is later revoked.
                    db.execute("INSERT OR IGNORE INTO members VALUES(?,?,?)", (pool, original, mid))
                db.execute("INSERT OR REPLACE INTO members VALUES(?,?,?)", (pool, kid, mid))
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
