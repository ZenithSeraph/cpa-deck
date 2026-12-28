"""Shared CPA routes. The server owns plugin discovery and configuration.

The installed Billing plugin owns its business routes, even on CPA v8.
"""

from datetime import datetime
import re

KEYS = "/v8/management/config/access/api-keys"
CREDENTIALS = "/v8/management/credentials"
API_CALL = "/v8/management/requests/api-call"
COOLDOWN_RESET = "/v8/management/routing/cooldown/reset"
PLUGINS = "/v8/management/plugins"
BILLING_CONFIG = "/v8/management/config/plugins/configs/cpa-key-billing"
BILLING = "/v0/management/plugins/cpa-key-billing"


_FAILURES = frozenset(
    "failed failure error cancelled canceled incomplete aborted rejected denied blocked timeout".split()
)


def reports_failure(payload):
    """Check the envelope itself, never status fields inside individual records."""
    if payload.get("ok", True) is not True or payload.get("success", True) is not True:
        return True
    status = payload.get("status")
    if type(status) in (int, float):
        return 400 <= status < 600
    if not isinstance(status, str):
        return status is False
    status = status.strip().lower()
    return status in _FAILURES or re.fullmatch(r"[45][0-9]{2}", status) is not None


def credential_files(payload, limit):
    """Return the complete native list or None. A partial list cannot prove identity or removal."""
    if not isinstance(payload, dict):
        return None
    files = payload.get("files")
    if (
        not isinstance(files, list)
        or len(files) > limit
        or payload.get("error")
        or reports_failure(payload)
        or payload.get("status", "ok") != "ok"
        or payload.get("has_more")
        or type(payload.get("total", len(files))) is not int
        or payload.get("total", len(files)) != len(files)
        or not all(isinstance(row, dict) for row in files)
    ):
        return None
    return files


def credential_revision(value):
    """CPA file revisions are opaque. Never normalize a damaged value into a match."""
    return isinstance(value, str) and bool(value) and value.isprintable() and value == value.strip()


def billing_reply(data):
    """Reject a contradictory success or snapshot before advancing a key change."""
    if not isinstance(data, dict) or data.get("error") or reports_failure(data):
        raise ValueError("invalid billing response")
    return data


def billing_key_active(row):
    """Billing can keep a historical scope with in_config=false and no deletion time."""
    present = row.get("in_config", True)
    if type(present) is not bool:
        raise ValueError("invalid billing membership")
    removed = row.get("deleted_at")
    if removed is None or removed == "":
        return present
    if isinstance(removed, str):
        datetime.fromisoformat(removed)
    elif type(removed) is not int or removed <= 0:
        raise ValueError("invalid billing deletion time")
    return False


def billing_scopes(records):
    return {sid for sid, row in records.items() if billing_key_active(row)}


def read_reply(response, limit):
    """Read through EOF or one byte past the caller's limit, never accept a partial reply."""
    # HTTPResponse.read(n) can silently return a short, still parseable JSON document
    # if the peer closes before Content-Length. These requests never ask for ranges.
    data = response.read(limit + 1)
    remaining = getattr(response, "length", None)
    if getattr(response, "status", None) == 206 or (
        len(data) <= limit and isinstance(remaining, int) and remaining > 0
    ):
        raise OSError("Incomplete HTTP response")
    return data


def response_etag(headers):
    """An ambiguous revision cannot be used as the precondition for a write."""
    tags = [value for name, value in headers.items() if name.lower() == "etag"]
    return tags[0] if len(tags) == 1 and isinstance(tags[0], str) else ""


def plan_members(records):
    """Index a single Billing snapshot, including inactive bindings for safety."""
    by_plan = {}
    for scope, record in records.items():
        plan = record.get("plan_id")
        if isinstance(plan, str) and plan:
            by_plan.setdefault(plan, []).append(scope)
    for scopes in by_plan.values():
        scopes.sort()
    return by_plan


def active_billing(status):
    """Find one running Billing instance without trusting other plugin metadata."""
    if (
        not isinstance(status, dict)
        or status.get("plugins_enabled") is not True
        or reports_failure(status)
        or status.get("error")
    ):
        return None
    rows = status.get("plugins")
    if not isinstance(rows, list):
        return None
    seen = set()
    plugin = None
    for row in rows:
        name = row.get("id") if isinstance(row, dict) else None
        if not isinstance(name, str) or not name or name in seen:
            return None
        seen.add(name)
        if name == "cpa-key-billing":
            plugin = row
    if plugin is None:
        return None
    if plugin.get("fused", False) is not False:
        return None
    if not all(plugin.get(k) is True for k in ("registered", "enabled", "effective_enabled")):
        return None
    return plugin
