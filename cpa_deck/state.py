"""Local intent journal. Never persist a CPA key, upstream body or bearer token."""

from contextlib import contextmanager
import hashlib
import json
import os
import re
import secrets
import sqlite3
import time

from .config import check, email, label, strict


class Problem(Exception):
    def __init__(self, code, status=409):
        self.code, self.status = code, status
        super().__init__(code)


def version(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def expect(left, right):
    if left != right:
        raise Problem("changed")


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
            check(db.execute("SELECT count(*) FROM owner").fetchone()[0] == 1, "run init first")
            existing = {r[0] for r in db.execute("SELECT DISTINCT pool FROM grants")}
            check(any(self.enabled(p) for p in self.cfg.pools.values()), "all pools disabled")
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
                (request,),
            )
            check(updated.rowcount == 1, "no pending operation")

    def enabled(self, pool):
        with self.db() as db:
            row = db.execute("SELECT enabled FROM pools WHERE id=?", (pool.id,)).fetchone()
            return bool(row[0]) if row else pool.enabled

    def role(self, actor):
        with self.db() as db:
            if db.execute("SELECT 1 FROM owner WHERE email=?", (actor,)).fetchone():
                return True, set(self.cfg.pools)
            allowed = {
                row[0] for row in db.execute("SELECT pool FROM grants WHERE email=?", (actor,))
            }
            allowed &= {p.id for p in self.cfg.pools.values() if self.enabled(p)}
            if not allowed:
                raise Problem("unassigned", 403)
            return False, allowed

    def roster(self):
        with self.db() as db:
            owner = db.execute("SELECT email FROM owner").fetchone()[0]
            admins = {}
            for row in db.execute("SELECT * FROM grants ORDER BY email,pool"):
                admins.setdefault(row["email"], []).append(row["pool"])
            return {
                "owner": owner,
                "admins": admins,
                "names": {
                    row[0]: [row[1], row[2]] for row in db.execute("SELECT * FROM admin_names")
                },
                "enabled": {p.id: self.enabled(p) for p in self.cfg.pools.values()},
            }

    def change(self, actor, command):
        # Caller holds the process-wide mutation lock. Recheck role under the write transaction.
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            roster = self.roster()
            if actor != roster["owner"]:
                raise Problem("forbidden", 403)
            expect(command["version"], version(roster))
            common = {"action", "request", "version"}
            action = command["action"]
            if action == "grant":
                strict(command, common | {"email", "pools", "alias", "fullname"})
                address = email(command["email"])
                check(address != actor)
                pools = command["pools"]
                check(
                    type(pools) is list
                    and len(pools) == len(set(pools))
                    and set(pools) <= self.cfg.pools.keys()
                )
                db.execute("DELETE FROM grants WHERE email=?", (address,))
                db.execute("DELETE FROM admin_names WHERE email=?", (address,))
                if pools:
                    db.execute(
                        "INSERT INTO admin_names VALUES(?,?,?)",
                        (address, command["alias"], command["fullname"]),
                    )
                db.executemany("INSERT INTO grants VALUES(?,?)", [(address, p) for p in pools])
                self.event(
                    db,
                    command["request"],
                    actor,
                    "",
                    action,
                    address + " " + ",".join(sorted(pools)),
                    "ok",
                )
            elif action == "enable":
                strict(command, common | {"pool", "enabled"})
                pid, value = command["pool"], command["enabled"]
                check(pid in self.cfg.pools and type(value) is bool)
                db.execute("INSERT OR REPLACE INTO pools VALUES(?,?)", (pid, int(value)))
                self.event(db, command["request"], actor, "", action, pid + " " + str(value), "ok")
            else:
                raise Problem("invalid", 400)

    def labels(self, pool):
        with self.db() as db:
            return dict(db.execute("SELECT kid,label FROM members WHERE pool=?", (pool,)))

    def directory(self, pool, keys):
        from .native import key_id

        links = self.labels(pool)
        with self.db() as db:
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
        members = {}
        for key in keys:
            kid = key_id(key)
            mid = links.get(kid, "member-" + version([pool, kid])[:32])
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
        return members

    def proposal(self, pool, keys, cmd):
        alias, fullname = label(cmd["alias"]), label(cmd["fullname"])
        choices = self.directory(pool, keys)
        mid = cmd["member"]
        if mid is not None:
            if not any(
                m["memberId"] == mid
                and m["alias"].casefold() == alias.casefold()
                and m["fullname"] == fullname
                for m in choices.values()
            ):
                raise Problem("changed")
        else:
            if any(m["alias"].casefold() == alias.casefold() for m in choices.values()):
                raise Problem("alias-in-use")
            mid = "member-" + secrets.token_hex(16)
        return mid, alias, fullname

    def update_member(self, actor, pool, keys, cmd):
        digest = version([actor, pool, cmd])
        with self.db() as db:
            prior = db.execute(
                "SELECT digest FROM confirmations WHERE request=?", (cmd["request"],)
            ).fetchone()
            if prior:
                expect(prior[0], digest)
                return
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

    def recent(self, pool, owner):
        with self.db() as db:
            fields = "request,at,action,target,status"
            if owner:
                fields += ",actor"
            return [
                dict(r)
                for r in db.execute(
                    "SELECT " + fields + " FROM journal WHERE pool=? ORDER BY rowid DESC LIMIT 30",
                    (pool,),
                )
            ]

    def pending(self, pool):
        with self.db() as db:
            row = db.execute(
                "SELECT request FROM journal WHERE pool=? AND status='pending'", (pool,)
            ).fetchone()
            return row[0] if row else None

    def prepare(self, actor, pool, command, kid):
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            if self.pending(pool):
                raise Problem("pending")
            self.event(db, command["request"], actor, pool, command["action"], kid, "pending")

    def finish(self, request, pool, kid, name=None, status="ok"):
        with self.db() as db:
            if name is not None:
                mid, alias, fullname = name
                db.execute(
                    "INSERT OR IGNORE INTO profiles VALUES(?,?,?,?,1)", (pool, mid, alias, fullname)
                )
                db.execute("INSERT OR REPLACE INTO members VALUES(?,?,?)", (pool, kid, mid))
            updated = db.execute(
                "UPDATE journal SET status=? WHERE request=? AND status='pending'",
                (status, request),
            )
            check(updated.rowcount == 1)


def request_id(command):
    check(re.fullmatch("[a-f0-9]{32}", command["request"]), "invalid request ID")
