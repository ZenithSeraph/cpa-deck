"""Codex sign-in for one authorized pool. CPA owns the OAuth exchange and storage."""

from dataclasses import dataclass
import re
import secrets
import time
from urllib.parse import parse_qsl, urlencode, urlsplit


class Refused(Exception):
    pass


def require(ok, reason="invalid"):
    if not ok:
        raise Refused(reason)


def params(url):
    require(type(url) is str and 0 < len(url) <= 8192 and re.fullmatch(r"[!-~]+", url))
    require("#" not in url and "\\" not in url)
    try:
        parts = urlsplit(url)
        pairs = parse_qsl(
            parts.query, keep_blank_values=True, strict_parsing=True, max_num_fields=32
        )
    except ValueError:
        raise Refused("invalid") from None
    values = dict(pairs)
    require(len(values) == len(pairs))
    return url.partition("?")[0], values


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
            destination, values = params(data["redirect"])
            require(
                destination == session.redirect
                and values.get("state") == session.state
                and "error" not in values
                and re.fullmatch(r"[!-~]{1,4096}", values.get("code", ""))
            )
            # Do not forward the pasted URL or any optional fields. On uncertain
            # delivery, only the status read is safe to repeat.
            session.submitted = True
            session.expires = now + 120
            reply = request(
                "callback", "POST", dict(provider="codex", state=session.state, code=values["code"])
            )
            require(reply.get("status") == "ok", "unknown")
            return dict(loginStatus="pending")
        require(session.submitted)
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
