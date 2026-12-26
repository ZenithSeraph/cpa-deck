"""Codex sign-in for one authorized pool. CPA owns the OAuth exchange and storage."""

from dataclasses import dataclass
import re
import secrets
import time
from urllib.parse import parse_qsl, urlencode

CALLBACK_ISSUES = ("destination", "incomplete", "mismatch", "denied", "duplicate")


class Refused(Exception):
    def __init__(self, reason, issue=None):
        super().__init__(reason)
        self.issue = issue

    def response(self):
        # Keep the existing loginStatus for older dashboards. Only fixed labels
        # may leave the parser, never a query value or a provider error.
        reason = str(self)
        body = dict(ok=False, loginStatus=reason)
        if reason == "invalid" and self.issue in CALLBACK_ISSUES:
            body["callbackIssue"] = self.issue
        return body, {"forbidden": 403, "invalid": 400, "unavailable": 503}.get(reason, 409)


def require(ok, reason="invalid", *, issue=None):
    if not ok:
        raise Refused(reason, issue)


def params(url, *, pasted=False):
    require(type(url) is str and 0 < len(url) <= 8192)
    if pasted:
        url = url.strip(" \t\r\n").removesuffix("#")
    require(re.fullmatch(r"[ -~]+" if pasted else r"[!-~]+", url))
    require("#" not in url and "\\" not in url)
    # Both endpoints are compared with fixed addresses below. Avoid passing a
    # one-time code to urlsplit, which caches its input in the process.
    base, _, query = url.partition("?")
    if pasted:
        query = query.replace("&amp;", "&").removesuffix("&")
        # An address bar can display the scope list with literal spaces.
        for field in query.split("&", 32):
            require(" " not in field or field.startswith(("scope=", "error_description=")))
    require(not re.search(r"%(?![a-fA-F0-9]{2})", query))
    try:
        pairs = parse_qsl(
            query, keep_blank_values=True, strict_parsing=True, max_num_fields=32, errors="strict"
        )
    except ValueError:
        raise Refused("invalid") from None
    values = dict(pairs)
    require(len(values) == len(pairs), issue="duplicate" if pasted else None)
    return base, values


def callback_code(url, session):
    base, values = params(url, pasted=True)
    # Only the browser's display of the issued HTTP loopback may omit the
    # scheme. Never infer the state, switch hosts or follow a pasted URL.
    host = session.redirect.split("/")[2]
    require(
        re.fullmatch(r"(?i:(?:http://)?" + re.escape(host) + r")/auth/callback", base),
        issue="destination",
    )
    require(values.get("state"), issue="incomplete")
    require(values["state"] == session.state, issue="mismatch")
    require(not {"error", "error_description", "error_uri"} & values.keys(), issue="denied")
    require(values.get("code"), issue="incomplete")
    require(re.fullmatch(r"[!-~]{1,4096}", values["code"]))
    return values["code"]


def authorization(reply):
    state = reply.get("state")
    require(
        reply.get("status", "ok") == "ok"
        and type(state) is str
        and re.fullmatch(r"[A-Za-z0-9._~-]{8,256}", state),
        "unavailable",
    )
    base, query = params(reply.get("url"))
    redirect = query.get("redirect_uri")
    require(
        base == "https://auth.openai.com/oauth/authorize"
        and query.get("state") == state
        and query.get("response_type") == "code"
        and redirect
        in ("http://localhost:1455/auth/callback", "http://127.0.0.1:1455/auth/callback"),
        "unavailable",
    )
    return state, redirect


@dataclass(repr=False)
class Session:
    actor: str
    handle: str
    state: str
    redirect: str
    expires: float
    submitted: bool = False


class Logins:
    """All calls run under the same mutation lock as native management writes."""

    def __init__(self):
        self.sessions = {}

    def perform(self, cfg, actor, data, authorize, call):
        require(actor and authorize(), "forbidden")
        require(isinstance(data, dict) and data.get("pool") == cfg["id"])
        action = data.get("phase")
        keys = {"phase", "pool"}
        if action != "start":
            keys.add("session")
        if action == "callback":
            keys.add("redirect")
        require(action in ("start", "callback", "status", "cancel") and keys == data.keys())
        now = time.monotonic()
        self.sessions = {k: s for k, s in self.sessions.items() if s.expires > now}
        pool = (cfg["slug"], cfg["id"])
        session = self.sessions.get(pool)
        prefix = "/v8/management/oauth/"

        def request(path, method="GET", body=None):
            require(authorize(), "forbidden")
            if path == "callback":
                # A refusal before dispatch leaves the original session intact.
                # Once the call starts, even a lost reply must prevent replay.
                sending = time.monotonic()
                require(sending < session.expires, "expired")
                session.submitted = True
                session.expires = sending + 120
            result = call(prefix + path, method, body)
            require(authorize(), "forbidden")
            require(type(result) is dict, "unavailable")
            return result

        if action == "start":
            require(not session and len(self.sessions) < 32, "busy")
            reply = request("auth-url?provider=codex&is_webui=false")
            state, redirect = authorization(reply)
            handle = secrets.token_hex(16)
            self.sessions[pool] = Session(actor, handle, state, redirect, now + 300)
            return dict(loginStatus="ready", loginSession=handle, loginUrl=reply["url"])
        require(session and session.actor == actor and data["session"] == session.handle, "expired")
        query = "?" + urlencode({"state": session.state})
        if action == "cancel":
            require(not session.submitted, "pending")
            reply = request("session" + query, "DELETE")
            require(reply.get("status") == "ok" and reply.get("cancelled") is True, "unknown")
            del self.sessions[pool]
            return dict(loginStatus="cancelled")
        if action == "callback":
            require(not session.submitted, "pending")
            code = callback_code(data["redirect"], session)
            # Do not forward the pasted URL or any optional fields.
            reply = request(
                "callback", "POST", dict(provider="codex", state=session.state, code=code)
            )
            require(reply.get("status") == "ok", "unknown")
            return dict(loginStatus="pending")
        if not session.submitted:
            # A browser can lose its request before it reaches Deck. The
            # session stays open. Cancel still checks submitted under the lock.
            return dict(loginStatus="awaiting_callback")
        result = request("status" + query)
        status = result.get("status")
        if status == "wait":
            return dict(loginStatus="pending")
        require(status in ("ok", "error"), "unknown")
        del self.sessions[pool]
        if status == "error":
            return dict(loginStatus="failed")
        if (
            result.get("saved") is not True
            or result.get("adopted") is not True
            or result.get("requires_sign_in") is True
        ):
            return dict(loginStatus="review")
        return dict(loginStatus="connected")
