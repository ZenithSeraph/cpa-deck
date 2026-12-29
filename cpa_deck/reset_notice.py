"""Optional, display-only Codex reset notices. Never used by quota decisions."""

from __future__ import annotations

from datetime import datetime
import gzip
import hashlib
from http.client import HTTPSConnection
from io import BytesIO
import json
import re
import secrets
import socket
import sqlite3
import threading
import time
from typing import NamedTuple


HOST = "tibosay.com"
PATH = "/api/codex/v1/status"
LIMIT = 256 * 1024
INTERVAL = 600
GRACE = 60
READ_BUDGET = 8


def _utc(value):
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?Z", value
    ):
        raise ValueError("expected UTC timestamp")
    return int(datetime.fromisoformat(value).timestamp())


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("ambiguous status")
    return result


def announced_by(raw: bytes, now: int) -> int | None:
    """Return a deadline, never an expected execution time or an account reset."""
    try:
        if len(raw) > LIMIT:
            return None
        report = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
        meta, data = report["meta"], report["data"]
        issued = _utc(meta["generated_at"])
        if meta["api_version"] != "v1" or abs(issued - now) > 120:
            return None
        event = data["scheduled_reset"]
        if not event or event["status"] != "scheduled" or event["reset_type"] != "regular":
            return None
        source = event["source"]
        if source["type"] != "x_post" or source["author"] != "thsottiaux":
            return None
        announced = _utc(event["announced_at"])
        by = _utc(event["scheduled_for"])
        if not announced <= issued < by or by <= now:
            return None
        # Predictions and watch scores never create a notice. An overdue or
        # contradictory schedule must not be shown as a future deadline.
        oracle = data.get("oracle", {})
        if oracle.get("scheduledOverdue", False) is not False:
            return None
        if oracle.get("scheduledForUtc") is not None and _utc(oracle["scheduledForUtc"]) != by:
            return None
        latest = data.get("latest_reset")
        if latest is not None and (
            latest["status"] != "executed"
            or _utc(latest["announced_at"]) >= announced
            or (event.get("cycle_id") and latest.get("cycle_id") == event["cycle_id"])
        ):
            return None
        return by
    except (AttributeError, KeyError, TypeError, ValueError, OverflowError, RecursionError):
        return None


def _stop_read(sock):
    # A peer can keep a socket timeout alive with tiny pieces of headers or body.
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def _read():
    # Fixed HTTPS destination. No proxy, cookies, redirects or per-site inputs.
    deadline = time.monotonic() + READ_BUDGET
    conn = HTTPSConnection(HOST, timeout=4)
    timer = response = None
    try:
        conn.request("GET", PATH, headers={"Accept": "application/json", "Accept-Encoding": "gzip"})
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        # Capture the connected socket before getresponse can detach it.
        timer = threading.Timer(remaining, _stop_read, args=(conn.sock,))
        timer.daemon = True
        timer.start()
        response = conn.getresponse()
        if response.status != 200 or response.headers.get_content_type() != "application/json":
            return None
        encoding = response.getheader("Content-Encoding", "identity").lower()
        if encoding not in ("identity", "gzip") or time.monotonic() >= deadline:
            return None
        expected = response.length
        if expected is not None and not 0 <= expected <= LIMIT:
            return None
        raw = response.read(LIMIT + 1)
        if len(raw) > LIMIT or (expected is not None and len(raw) != expected):
            return None
    finally:
        if timer is not None:
            timer.cancel()
        if response is not None:
            response.close()
        conn.close()
    if time.monotonic() >= deadline:
        return None
    if encoding == "gzip":
        with gzip.GzipFile(fileobj=BytesIO(raw)) as stream:
            raw = stream.read(LIMIT + 1)
    return announced_by(raw, int(time.time()))


class Choice(NamedTuple):
    enabled: bool
    revision: str


def _choice(db, scope):
    if db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='reset_notice_settings'"
    ).fetchone():
        row = db.execute(
            "SELECT enabled,revision FROM reset_notice_settings WHERE scope=?", (scope,)
        ).fetchone()
        if row is not None:
            if (
                type(row[0]) is not int
                or row[0] not in (0, 1)
                or not isinstance(row[1], str)
                or not re.fullmatch("[0-9a-f]{32}", row[1])
            ):
                raise ValueError("invalid notice setting")
            return Choice(bool(row[0]), row[1])
    # Only a site whose operator explicitly opted in creates this service.
    return Choice(True, "")


class ResetNotices:
    """One on-demand refresh across all viewers, pools and both UIs per process."""

    def __init__(self, database=None):
        self.database = database
        self.choices = {}
        self.salt = secrets.token_hex(16)
        self.lock = threading.Lock()
        self.pending = False
        self.next_read = float("-inf")
        self.by = None

    def choice(self, scope):
        """Deck's single service owns all changes. Never cache a failed read."""
        with self.lock:
            if scope in self.choices:
                return self.choices[scope]
        try:
            with self.database() as db:
                saved = _choice(db, scope)
        except (sqlite3.Error, OSError, ValueError):
            return None
        with self.lock:
            return self.choices.setdefault(scope, saved)

    def current(self, scope, choice):
        with self.lock:
            return choice is not None and self.choices.get(scope) == choice

    def control(self, scope, choice, pool, binding):
        raw = json.dumps([self.salt, scope, choice, pool, binding], separators=(",", ":"))
        version = hashlib.sha256(raw.encode()).hexdigest()[:32]
        return dict(pool=pool, enabled=choice.enabled, version=version)

    def save(self, scope, pool, body, binding, authorize):
        """Compare the exact reviewed choice under the caller's mutation lock."""
        if (
            type(body) is not dict
            or body.keys() != {"pool", "enabled", "version"}
            or type(body["enabled"]) is not bool
            or not isinstance(body["version"], str)
            or not re.fullmatch("[0-9a-f]{32}", body["version"])
        ):
            return 400
        if body["pool"] != pool or not authorize():
            return 403
        try:
            with self.database() as db:
                db.execute("BEGIN IMMEDIATE")
                old = _choice(db, scope)
                if body["version"] != self.control(scope, old, pool, binding)["version"]:
                    with self.lock:
                        self.choices[scope] = old
                    return 409
                if not authorize():
                    return 403
                saved = old
                if old.enabled != body["enabled"]:
                    saved = Choice(body["enabled"], secrets.token_hex(16))
                    db.execute(
                        "CREATE TABLE IF NOT EXISTS reset_notice_settings ("
                        "scope TEXT PRIMARY KEY, enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),"
                        "revision TEXT NOT NULL)"
                    )
                    db.execute(
                        "INSERT OR REPLACE INTO reset_notice_settings VALUES(?,?,?)",
                        (scope, int(saved.enabled), saved.revision),
                    )
                    if not authorize():
                        db.rollback()
                        return 403
                    # Retire this scope before committing. Other pools can use their
                    # cached settings without waiting for SQLite or a slow filesystem.
                    with self.lock:
                        self.choices[scope] = None
                db.commit()
                with self.lock:
                    self.choices[scope] = saved
        except (sqlite3.Error, OSError, ValueError):
            with self.lock:
                self.choices.pop(scope, None)
            return 503
        return 200

    def _finish(self, by):
        with self.lock:
            self.by = by
            self.next_read = time.monotonic() + INTERVAL
            self.pending = False

    def _refresh(self):
        try:
            by = _read()
        except Exception:
            # Fail independently of Deck status. Do not retain or log the response.
            by = None
        self._finish(by)

    def cached(self, payload):
        """Project a valid notice without starting an outbound request."""
        started = time.monotonic()
        with self.lock:
            by, expiry = self.by, self.next_read + GRACE
        if by is not None:
            seconds = int(min(by - time.time(), expiry - started))
            if seconds > 0:
                return dict(payload, codexReset={"by": by, "validFor": seconds})
        return payload

    def refresh_if_due(self, scope, choice):
        with self.lock:
            if not choice or not choice.enabled or self.choices.get(scope) != choice:
                return
            if self.pending or time.monotonic() < self.next_read:
                return
            self.pending = True
        try:
            threading.Thread(target=self._refresh, name="reset-notice", daemon=True).start()
        except (RuntimeError, OSError):
            self._finish(None)

    def project(self, payload, scope, choice, encode):
        """A plain service read can use the cache. Only a completed HTTP projection can refresh."""
        data = self.cached(payload) if choice.enabled else payload
        result = encode(data) if encode else data
        if not self.current(scope, choice):
            clean = dict(payload)
            clean.pop("tibosay", None)
            return encode(clean) if encode else clean
        if encode and choice.enabled:
            self.refresh_if_due(scope, choice)
        return result
