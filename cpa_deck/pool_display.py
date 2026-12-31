"""Per-pool display choices. Never change collection or the shared usage snapshot."""

import hashlib
import json
import re
import secrets
import sqlite3
import threading
from typing import NamedTuple


def model_signal(stack):
    """Use the existing model route evidence, never a management or reporting page."""
    if stack.get("unavailable"):
        return "unknown"
    models = stack.get("models") or {}
    count = models.get("count")
    if models.get("ok") is True and type(count) is int and count > 0:
        return "online"
    if stack.get("emptyPool") is True:
        return "empty"
    if stack.get("quotaWaiting") is True:
        return "waiting"
    code = models.get("code")
    tcp = stack.get("tcp") or {}
    inactive = (stack.get("systemd") or {}).get("active") in ("inactive", "failed")
    if (type(code) is int and 500 <= code < 600) or (
        inactive and tcp.get("ok") is False and not tcp.get("error")
    ):
        return "abnormal"
    # A single key can be denied independently of other keys. Likewise a
    # timeout, a missing monitor or a valid empty list alone cannot prove outage.
    return "unknown"


def pool_status(signal, quota):
    """One coarse status for both pages. Never expose counts or probe details."""
    if signal in ("abnormal", "empty"):
        return signal
    capacity = quota.get("capacity") or {}
    total = capacity.get("totalAccounts")
    ready = capacity.get("readyAccounts")
    limited = capacity.get("limitedAccounts")
    measured = (
        quota.get("sourceAvailable") is True
        and capacity.get("available") is True
        and type(total) is int
        and total > 0
        and type(ready) is int
        and type(limited) is int
        and 0 <= ready <= total
        and 0 <= limited <= total - ready
    )
    if measured and limited == total:
        return "limited"
    if signal == "waiting" and not (measured and ready):
        return "limited"
    if signal == "online":
        return "online"
    if measured and ready:
        return "estimated"
    return "unknown"


class Choice(NamedTuple):
    enabled: bool
    revision: str


def _choice(db, scope, default=True):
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
                raise ValueError("invalid display setting")
            return Choice(bool(row[0]), row[1])
    # Each option is available only within the site publication policy.
    return Choice(default, "")


class PoolSetting:
    """The unprefixed keys belong to reset notices in existing installations."""

    prefix = ""

    def __init__(self, database=None, *, default=None, publications=None):
        self.database = database
        self.default = default or (lambda scope: True)
        self.publications = publications
        self.choices = {}
        self.salt = secrets.token_hex(16)
        self.lock = threading.Lock()

    def choice(self, scope):
        """Deck's single service owns all changes. Never cache a failed read."""
        with self.lock:
            if scope in self.choices:
                return self.choices[scope]
        try:
            with self.database() as db:
                saved = _choice(db, self.prefix + scope, self.default(scope))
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
                old = _choice(db, self.prefix + scope, self.default(scope))
                if body["version"] != self.control(scope, old, pool, binding)["version"]:
                    with self.lock:
                        self.choices[scope] = old
                    return 409
                if not authorize():
                    return 403
                updated = None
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
                        (self.prefix + scope, int(saved.enabled), saved.revision),
                    )
                    if self.publications is not None:
                        updated = self.publications.precision_changed(db, scope)
                    if not authorize():
                        db.rollback()
                        return 403
                    # Retire this scope before committing. Other pools can use their
                    # cached settings without waiting for SQLite or a slow filesystem.
                    with self.lock:
                        self.choices[scope] = None
                if updated is not None:
                    with self.publications.lock:
                        db.commit()
                        self.publications.pages[scope] = updated
                else:
                    db.commit()
                with self.lock:
                    self.choices[scope] = saved
        except (sqlite3.Error, OSError, ValueError):
            with self.lock:
                self.choices.pop(scope, None)
            return 503
        return 200


class WeeklyVisibility(PoolSetting):
    # Pool references are hexadecimal. Reuse the existing storage without a migration.
    prefix = "weekly:"


def _without_weekly(payload):
    if not any("weeklyQuota" in stack for stack in payload.get("stacks", ())):
        return payload
    return dict(
        payload,
        stacks=[
            {key: value for key, value in stack.items() if key != "weeklyQuota"}
            for stack in payload["stacks"]
        ],
    )


class PoolDisplay:
    """Overlay choices on one response, including compact/unchanged status reads."""

    def __init__(self, scope, notices, weekly):
        self.scope = scope
        self.notices = notices
        self.weekly = weekly
        self.notice = notices.choice(scope) if notices else None
        self.visible = weekly.choice(scope) if weekly else None

    def project(self, payload, encode=None, *, admin=None):
        """Public responses have no controls. An unreadable preference hides its data."""
        if admin is None:
            if self.weekly and not (self.visible and self.visible.enabled):
                payload = _without_weekly(payload)
        else:
            pool, binding = admin
            if binding is None:
                self.notice = self.visible = None
            for field, setting, choice in (
                ("tibosay", self.notices, self.notice),
                ("weeklyVisibility", self.weekly, self.visible),
            ):
                if choice and setting.current(self.scope, choice):
                    row = setting.control(self.scope, choice, pool, binding)
                    payload = {**payload, field: row}
        if self.notice and self.notice.enabled:
            payload = self.notices.cached(payload)

        # A commit can overlap serialization. Drop only the affected part and encode
        # again. Each retry retires at least one choice, so there are at most two.
        while True:
            result = encode(payload) if encode else payload
            if self.notice and not self.notices.current(self.scope, self.notice):
                self.notice = None
                payload = dict(payload)
                payload.pop("tibosay", None)
                payload.pop("codexReset", None)
                continue
            if self.visible and not self.weekly.current(self.scope, self.visible):
                self.visible = None
                payload = _without_weekly(payload) if admin is None else dict(payload)
                payload.pop("weeklyVisibility", None)
                continue
            return result

    def refresh(self):
        if self.notice and self.notice.enabled:
            self.notices.refresh_if_due(self.scope, self.notice)

    def response(self, payload, encode=None, *, admin=None):
        """Standalone encoders recheck the directory. Plain service reads never fetch."""
        result = self.project(payload, encode, admin=admin)
        if encode:
            self.refresh()
        return result
