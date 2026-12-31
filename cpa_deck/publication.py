"""Per-pool publication inside the operator's public configuration.

Only the service process writes these choices. They never change pool availability,
the source snapshot, or an actual budget. The page and sensitive fields share one
revision so an old tab cannot silently re-enable member details after a closure.
"""

import hashlib
import json
import re
import secrets
import sqlite3
import threading
from typing import NamedTuple

FIELDS = (
    "page",
    "status",
    "counts",
    "plans",
    "summary",
    "models",
    "ranking",
    "money",
    "aliases",
    "amount",
    "remaining",
    "concurrency",
)
REQUIRED = {
    "page": "publicPage",
    "aliases": "publicPage",
    "amount": "limits",
    "remaining": "limits",
    "concurrency": "concurrency",
}
LIMITS = frozenset(("amount", "remaining", "concurrency"))
INITIAL = frozenset(("status", "summary", "ranking", "models", "money"))
LEGACY = INITIAL | {"page", "aliases"}
SCHEMA = """CREATE TABLE IF NOT EXISTS pool_publication (
    scope TEXT PRIMARY KEY, fields TEXT NOT NULL, revision TEXT NOT NULL, legacy INTEGER NOT NULL
)"""


def options(*, statistics, models, ranking, aliases, weekly, limits):
    offered = {"page", "status"}
    if weekly:
        offered.update(("counts", "plans"))
    if statistics:
        offered.update(("summary", "money"))
        if models:
            offered.add("models")
        if ranking:
            offered.add("ranking")
            if aliases:
                offered.add("aliases")
            if limits:
                offered.update(LIMITS)
    return frozenset(offered)


class Page(NamedTuple):
    fields: frozenset
    revision: str
    legacy: bool

    @property
    def enabled(self):
        return "page" in self.fields

    @property
    def limits(self):
        return self.fields & LIMITS if self.enabled and "ranking" in self.fields else frozenset()


NEW = Page(INITIAL, "", False)
EXISTING = Page(LEGACY, "", True)


def _read(row):
    scope, raw, revision, legacy = row
    fields = json.loads(raw)
    if (
        type(fields) is not list
        or any(field not in FIELDS for field in fields)
        or fields != sorted(set(fields))
        or type(revision) is not str
        or not re.fullmatch("[a-f0-9]{32}", revision)
        or type(legacy) is not int
        or legacy not in (0, 1)
        or (set(fields) & LIMITS and not {"page", "ranking"} <= set(fields))
    ):
        raise ValueError("invalid public preferences")
    return scope, Page(frozenset(fields), revision, bool(legacy))


def _write(db, scope, page):
    db.execute(
        "INSERT OR REPLACE INTO pool_publication VALUES(?,?,?,?)",
        (scope, json.dumps(sorted(page.fields)), page.revision, int(page.legacy)),
    )


class Publications:
    def __init__(self, database):
        self.database = database
        self.lock = threading.RLock()
        self.pages = {}
        self.salt = secrets.token_hex(16)
        # Offline readers of a pre-upgrade snapshot never create or edit tables.
        self.default = EXISTING

    def initialize(self, existing):
        """Seed only pools already published by the old installation, once."""
        with self.database() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='pool_publication'"
            ).fetchone():
                db.execute(SCHEMA)
                for scope, offered in existing:
                    _write(db, scope, Page(LEGACY & offered, secrets.token_hex(16), True))
            pages = dict(_read(row) for row in db.execute("SELECT * FROM pool_publication"))
        with self.lock:
            self.default = NEW
            self.pages = pages

    def get(self, scope):
        with self.lock:
            return self.pages.get(scope, self.default)

    def precision_changed(self, db, scope):
        """Retire the old default floor in the same transaction as a weekly choice."""
        current = self.get(scope)
        if not current.legacy or not current.revision:
            return None
        updated = current._replace(legacy=False, revision=secrets.token_hex(16))
        cursor = db.execute(
            "UPDATE pool_publication SET legacy=0, revision=? WHERE scope=? AND revision=?",
            (updated.revision, scope, current.revision),
        )
        if cursor.rowcount != 1:
            raise ValueError("public settings changed")
        return updated

    def _version(self, scope, page, pool, binding, offered):
        raw = json.dumps(
            [self.salt, scope, page.revision, pool, binding, sorted(offered)],
            separators=(",", ":"),
        )
        return hashlib.sha256(raw.encode()).hexdigest()[:32]

    def control(self, scope, pool, binding, offered, grants):
        page = self.get(scope)
        return {
            "pool": pool,
            "published": page.enabled,
            "version": self._version(scope, page, pool, binding, offered),
            "options": {
                k: k in page.fields
                for k in FIELDS
                if k in offered and (k not in REQUIRED or REQUIRED[k] in grants)
            },
        }

    def save(self, scope, pool, body, binding, authorize, offered, grants):
        if (
            type(body) is not dict
            or body.keys() != {"pool", "version", "changes"}
            or not isinstance(body["version"], str)
            or not re.fullmatch("[0-9a-f]{32}", body["version"])
            or type(body["changes"]) is not dict
            or not body["changes"]
            or any(type(v) is not bool for v in body["changes"].values())
        ):
            return 400
        changes = body["changes"]
        if (
            body["pool"] != pool
            or any(
                k not in offered or (k in REQUIRED and REQUIRED[k] not in grants) for k in changes
            )
            or not authorize()
        ):
            return 403
        try:
            with self.database() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute(
                    "SELECT * FROM pool_publication WHERE scope=?", (scope,)
                ).fetchone()
                page = _read(row)[1] if row else self.default
                if self.get(scope) != page or body["version"] != self._version(
                    scope, page, pool, binding, offered
                ):
                    return 409
                selected = set(page.fields)
                for field, value in changes.items():
                    (selected.add if value else selected.discard)(field)
                if any(changes.get(k) for k in LIMITS) and not (
                    page.enabled and "ranking" in page.fields and {"page", "ranking"} <= selected
                ):
                    return 409
                if not {"page", "ranking"} <= selected:
                    selected -= LIMITS
                if not authorize():
                    return 403
                if selected == page.fields:
                    return 200
                updated = Page(frozenset(selected), secrets.token_hex(16), page.legacy)
                _write(db, scope, updated)
                if not authorize():
                    db.rollback()
                    return 403
                with self.lock:
                    db.commit()
                    self.pages[scope] = updated
        except (sqlite3.Error, OSError, ValueError):
            return 503
        return 200


def _window(value, money):
    if money:
        return value
    return {k: v for k, v in value.items() if k != "money"}


def _rows(rows, field, fields):
    money = "money" in fields
    use_alias = "aliases" in fields
    result = []
    for row in rows:
        if field not in row:
            continue
        item = {field: _window(row[field], money)}
        if use_alias and not row["label"].startswith("#"):
            item["label"] = row["label"]
        if "history" in row:
            item["history"] = row["history"]
        if row.get("limits") and not row.get("history"):
            allowed = fields & LIMITS
            values = {
                k: v
                for k, v in row["limits"].items()
                if k in allowed or (k == "period" and "amount" in allowed)
            }
            if values:
                item["limits"] = values
        result.append(item)
    if not money:
        # Never break ties or assign anonymous numbers using a hidden cost.
        result.sort(
            key=lambda r: (
                -r[field]["requests"],
                -r[field]["totalTokens"],
                r.get("label", ""),
                r.get("history", ""),
                json.dumps(r.get("limits", {}), sort_keys=True),
            )
        )
    pad = 2 if any(r.get("label") == "#01" for r in rows) else 1
    for n, row in enumerate(result, 1):
        row.setdefault("label", f"#{n:0{pad}d}")
    return result


def _usage(source, fields, *, model=False):
    result = {}
    summary = source if model else source.get("usageSummary", {})
    totals = model or "summary" in fields
    money = "money" in fields
    if totals:
        target = result if model else result.setdefault("usageSummary", {})
        target["available"] = summary.get("available") is True
        if money and "billingCoverage" in source:
            result["billingCoverage"] = source["billingCoverage"]
    for h in (24, 72):
        field = f"usage{h}h"
        if totals and field in summary:
            target[field] = _window(summary[field], money)
        if "ranking" in fields:
            rows = source.get(f"keyUsage{h}h", source.get("keyUsage", []))
            result[f"keyUsage{h}h"] = _rows(rows, field, fields)
    if "keyUsage" in source and "ranking" in fields:
        result["keyUsage"] = result["keyUsage24h"]
    return result


def project_stack(stack, fields, weekly, minimum):
    """Allowlist each public section independently, including nested model rows."""
    result = {k: stack[k] for k in ("id", "name", "publicSlug", "publicPath") if k in stack}
    if "status" in fields and "poolStatus" in stack:
        result["poolStatus"] = stack["poolStatus"]
    report = stack.get("weeklyQuota") or {}
    if weekly:
        if (report.get("sampleCount") or 0) >= minimum and report.get("available") is True:
            result["weeklyQuota"] = {
                "available": True,
                "remainingPct": report["remainingPct"],
                "partial": report["partial"],
            }
        else:
            result["weeklyQuota"] = {"available": False}
    if (report.get("accountCount") or 0) >= minimum:
        if "counts" in fields:
            result["accountCount"] = report["accountCount"]
            if result.get("weeklyQuota", {}).get("available"):
                result["weeklyQuota"].update(
                    accountCount=report["accountCount"], sampleCount=report["sampleCount"]
                )
        if "plans" in fields:
            result["plans"] = [
                {
                    k: v
                    for k, v in plan.items()
                    if k == "plan" or (k == "count" and "counts" in fields)
                }
                for plan in report.get("plans", ())
                if plan["count"] >= minimum
            ]
    result.update(_usage(stack, fields))
    if "models" in fields:
        result["modelUsage"] = [
            {
                "model": model["model"],
                "label": model["label"],
                **_usage(model, fields, model=True),
            }
            for model in stack.get("modelUsage", ())
        ]
        if "usageSummary" in result:
            result["usageSummary"]["modelsAvailable"] = stack.get("usageSummary", {}).get(
                "modelsAvailable", True
            )
    return result
