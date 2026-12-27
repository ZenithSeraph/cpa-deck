"""Pool-local Keeper API. The selected stack determines the origin and session."""

import json
import re
import urllib.error
import urllib.request
from urllib.parse import parse_qsl, urlencode

from ..cpa_api import read_reply

MAX_RESPONSE = 8 * 1024 * 1024
HEADERS = {"X-CPA-Usage-Keeper-Request": "fetch", "User-Agent": "CPA-Ops-Keeper/2.0"}
# Keeper validates business fields. Login and upstream selection stay server-side.
_ID = r"[A-Za-z0-9_@.+-]{1,200}"
_SUBSCRIPTION = r"usage/identities/[1-9][0-9]*/subscription-billing"
_WRITES = {
    "POST": (
        rf"pricing/(?:sync/apply|recalculations)|quota/(?:cache|refresh|inspection|reset)|usage/identities/{_ID}/stats/reset"
        rf"|{_SUBSCRIPTION}/(?:renew|undo)"
        r"|ranking/(?:register/(?:start|complete|cancel)|sync|withdraw)"
    ),
    "PUT": rf"pricing/models|quota/auto-refresh/settings|{_SUBSCRIPTION}",
    "PATCH": (
        rf"credentials/status|usage/(?:identities|api-keys)/{_ID}|auth/sessions/[a-f0-9]{{64}}"
        rf"|(?:credentials|ai-providers)/{_ID}/(?:priority|status)"
    ),
    "DELETE": rf"{_SUBSCRIPTION}|pricing/models|credentials|quota/history/{_ID}/cycles/[0-9]+|auth/sessions/[a-f0-9]{{64}}",
}
_READS = re.compile(
    rf"usage/identities/{_ID}(?:/models|/errors)?|quota/(?:history|reset-credits|claude-reset-grants|refresh)/{_ID}"
    r"|ranking/leaderboards/(?:usage|cost|cache|success|ttft)/(?:today|yesterday|week|month)"
)
RANKING_AVATAR = re.compile(r"ranking/avatars/[A-Za-z0-9_-][A-Za-z0-9_.-]{0,199}")


def required(method, route):
    """Classify the already allowlisted Keeper operations by their effect."""
    if route == "usage/api-keys/settings":
        return ("keyView",)
    if route == "pricing/sync/fetch":
        return ("billing",)
    if route == "auth/sessions" or route.startswith("auth/sessions/"):
        return ("sessions",)
    if method == "GET" or route == "quota/cache":
        return ()
    if route == "quota/reset":
        return ("reset",)
    if route in ("quota/refresh", "quota/inspection"):
        return ("refresh",)
    if route == "quota/auto-refresh/settings":
        return ("autoRefresh",)
    if route.startswith("quota/history/"):
        return ("deleteQuotaHistory",)
    if route == "credentials" and method == "DELETE":
        return ("deleteAccounts",)
    if route.startswith("credentials/"):
        return ("accounts",)
    if route.startswith("ai-providers/"):
        return ("providers",)
    if route == "pricing/recalculations":
        return ("recalculate",)
    if route.startswith("pricing/"):
        return ("billing",)
    if "/subscription-billing" in route:
        return ("subscriptions",)
    if route.endswith("/stats/reset"):
        return ("resetStats",)
    if route.startswith("usage/"):
        return ("members",)
    if route.startswith("ranking/"):
        return ("ranking",)
    # A new Keeper write must be classified before delegation.
    return None


def empty_body(method, route):
    if method == "DELETE":
        return (
            route == "pricing/models"
            or route.startswith(("quota/history/", "auth/sessions/"))
            or route.endswith("/subscription-billing")
        )
    return method == "POST" and (
        route
        in (
            "quota/inspection",
            "ranking/sync",
            "ranking/register/complete",
            "ranking/register/cancel",
        )
        or route.endswith("/stats/reset")
    )


class KeeperViewError(ValueError):
    def __init__(self, status, message, code=None):
        super().__init__(message)
        self.status, self.message, self.code = status, message, code


class SessionExpired(KeeperViewError):
    """Keeper rejected an existing service session, not the portal login."""


def target(method, route, query, reports):
    if (
        len(query) > 8192
        or any(s in ("", ".", "..") for s in route.split("/"))
        or "\\" in route
        or "%" in route
    ):
        return None
    if method == "GET":
        if route == "pricing/sync/fetch":
            return route + "?" + query if query in ("source=models-dev", "source=litellm") else None
        if route != "ranking/avatars/catalog" and RANKING_AVATAR.fullmatch(route):
            return route if not query else None
        if route not in reports and not _READS.fullmatch(route):
            return None
        if query and route == "pricing/recalculations/options":
            return None
    elif method not in _WRITES or not re.fullmatch(_WRITES[method], route):
        return None
    try:
        params = parse_qsl(query, keep_blank_values=True, max_num_fields=80)
    except ValueError:
        return None
    if method == "DELETE" and route == "pricing/models":
        if len(params) != 1 or params[0][0] != "model" or not params[0][1].strip():
            return None
    elif method != "GET" and query:
        return None
    for name, value in params:
        if name.lower().replace("-", "_") in (
            "pool",
            "pool_id",
            "poolid",
            "pool_slug",
            "poolslug",
            "url",
            "host",
            "target",
            "path",
            "redirect",
            "token",
            "password",
        ):
            return None
        if name in ("limit", "page_size") and not (
            value.isdecimal() and len(value) <= 4 and 1 <= int(value) <= 1000
        ):
            return None
    return route + ("?" + urlencode(params) if params else "")


def valid_body(route, body):
    if not isinstance(body, dict) or any(
        k in body for k in ("pool", "pool_id", "pool_slug", "url", "host", "target", "path")
    ):
        return False
    if route in ("quota/cache", "quota/refresh"):
        ids = body.get("auth_indexes")
        return (
            set(body) == {"auth_indexes"}
            and isinstance(ids, list)
            and 1 <= len(ids) <= 100
            and all(isinstance(i, str) and re.fullmatch(_ID, i) for i in ids)
        )
    if route == "pricing/recalculations":
        return (
            set(body) == {"start_at", "config_revision"}
            and type(body["config_revision"]) is int
            and body["config_revision"] >= 0
            and isinstance(body["start_at"], str)
            and bool(
                re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:00(?:Z|[+-]\d\d:\d\d)", body["start_at"])
            )
        )
    if route == "pricing/sync/apply":
        return (
            set(body) == {"source", "items"}
            and body["source"] in ("models-dev", "litellm")
            and isinstance(body["items"], list)
            and bool(body["items"])
        )
    if route == "credentials/status" or (
        route.startswith("credentials/") and route.endswith("/status")
    ):
        expected = {"names", "disabled"} if route == "credentials/status" else {"disabled"}
        if set(body) != expected or type(body["disabled"]) is not bool:
            return False
    if route in ("credentials", "credentials/status"):
        names = body.get("names")
        return (
            isinstance(names, list)
            and bool(names)
            and all(
                isinstance(v, str) and v not in ("", ".", "..") and not re.search(r"[\\/\x00]", v)
                for v in names
            )
        )
    return True


def confirmed_credentials(route, body, targets, raw):
    """Keeper addresses a single status by index and a batch by credential filenames."""
    try:
        reply = json.loads(raw)
        if not isinstance(reply, dict):
            raise ValueError
        if route not in ("credentials", "credentials/status"):
            index = reply.get("auth_index")
            if (
                targets == [index]
                and isinstance(index, str)
                and index
                and type(body.get("disabled")) is bool
                and reply.get("disabled") is body["disabled"]
            ):
                return [], index
        else:
            names = reply.get("names")
            if (
                type(reply.get("affected")) is int
                and isinstance(names, list)
                and len(names) == len(set(names)) == len(targets) == reply["affected"]
                and set(names) == set(targets)
            ):
                return names, ""
    except (ValueError, TypeError, RecursionError):
        pass
    raise KeeperViewError(502, "Credential change was not confirmed")


def call(opener, url, method="GET", payload=None, *, timeout=10):
    headers = dict(HEADERS)
    body = None
    if payload is not None:
        body = json.dumps(payload, allow_nan=False).encode()
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = read_reply(response, MAX_RESPONSE)
        if len(raw) > MAX_RESPONSE:
            raise KeeperViewError(502, "Keeper response too large")
        return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        with exc:
            status = exc.code if exc.code in (400, 404, 409, 422, 429) else 503
            try:
                code = json.loads(exc.read(4096)).get("code")
            except (ValueError, AttributeError):
                code = None
        if not isinstance(code, str) or not re.fullmatch("[a-z0-9_]{1,64}", code):
            code = None
        error = SessionExpired if exc.code == 401 else KeeperViewError
        raise error(status, "Keeper 操作失败，请刷新当前池的状态后核对。", code) from exc
