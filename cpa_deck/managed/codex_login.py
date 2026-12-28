"""Scoped OAuth sign-in for one authorized pool. CPA owns the OAuth exchange and storage."""

from dataclasses import dataclass
import re
import secrets
import threading
import time
from urllib.parse import parse_qsl, urlencode

CALLBACK_ISSUES = ("destination", "incomplete", "mismatch", "denied", "duplicate")


# Only use the built-in v8 flows. No client-selected redirect, proxy, plugin,
# replacement account, device endpoint or inference verification.
_BROWSER = {
    "codex": ("https://auth.openai.com/oauth/authorize", "http://localhost:1455/auth/callback"),
    "claude": ("https://claude.ai/oauth/authorize", "http://localhost:54545/callback"),
    "antigravity": (
        "https://accounts.google.com/o/oauth2/v2/auth",
        "http://localhost:51121/oauth-callback",
    ),
    "google-ultra": (
        "https://accounts.google.com/o/oauth2/v2/auth",
        "http://127.0.0.1:8787/oauth2callback",
    ),
    "devin": ("https://app.devin.ai/auth/cli/continue", "http://127.0.0.1:{port}/callback"),
}

# The verification page can be on a different host from the token issuer.
_DEVICE = {
    "kimi": (
        900,
        (
            "auth.kimi.com/verify",
            "www.kimi.com/code/authorize_device",
            "kimi.com/code/authorize_device",
        ),
    ),
    "kimi-ai": (
        900,
        (
            "auth.kimi.ai/verify",
            "www.kimi.ai/code/authorize_device",
            "kimi.ai/code/authorize_device",
        ),
    ),
    "xai": (
        1800,
        (
            "auth.x.ai/device",
            "accounts.x.ai/oauth2/device",
            "accounts.x.ai/device",
            "auth.x.ai/oauth2/device",
        ),
    ),
    "copilot": (1800, ("github.com/login/device",)),
    "meta": (900, ("auth.meta.com/device", "auth.meta.com/oauth/device/")),
}
PROVIDERS = (*_BROWSER, *_DEVICE)
_OAUTH = "/v8/management/oauth/"
DEVICE_STARTS = frozenset(_OAUTH + "auth-url?provider=" + p + "&is_webui=false" for p in _DEVICE)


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
    if session.provider == "claude" and isinstance(url, str) and "#" in url:
        url, _, fragment = url.strip(" \t\r\n").partition("#")
        require(fragment in ("", session.state), issue="mismatch")
    base, values = params(url, pasted=True)
    # Only the browser's display of the issued HTTP loopback may omit the
    # scheme. Never infer the state, switch hosts or follow a pasted URL.
    host, path = session.redirect.removeprefix("http://").split("/", 1)
    require(
        re.fullmatch(r"(?i:(?:http://)?" + re.escape(host) + r")/" + re.escape(path), base),
        issue="destination",
    )
    require(values.get("state"), issue="incomplete")
    require(values["state"] == session.state, issue="mismatch")
    require(not {"error", "error_description", "error_uri"} & values.keys(), issue="denied")
    if session.provider == "claude" and "#" in values.get("code", ""):
        values["code"], _, suffix = values["code"].partition("#")
        require(suffix == session.state, issue="mismatch")
    require(values.get("code"), issue="incomplete")
    require(re.fullmatch(r"[!-~]{1,4096}", values["code"]))
    return values["code"]


def _consistent(reply, provider):
    reported = reply.get("provider", provider)
    return (
        (reported == provider or (provider == "claude" and reported == "anthropic"))
        and not reply.get("error")
        and not reply.get("error_description")
        and reply.get("ok", True) is True
        and reply.get("success", True) is True
    )


def authorization(reply, provider="codex", port=None):
    """Validate the complete offer before returning any browser-visible fields."""
    state = reply.get("state")
    require(
        reply.get("status", "ok") == "ok"
        and _consistent(reply, provider)
        and "target_auth_id" not in reply
        and type(state) is str
        and re.fullmatch(r"[A-Za-z0-9._-]{8,128}", state)
        and ".." not in state,
        "unavailable",
    )
    try:
        base, query = params(reply.get("url"))
    except Refused:
        raise Refused("unavailable") from None
    if provider in _DEVICE:
        maximum, pages = _DEVICE[provider]
        code = reply.get("user_code", query.get("user_code"))
        require(
            reply.get("flow") == "device"
            and type(code) is str
            and re.fullmatch(r"[a-zA-Z0-9_-]{3,64}", code)
            and any(base == "https://" + page for page in pages)
            and query in ({}, {"user_code": code}, {"code": code})
            and (provider != "copilot" or not query),
            "unavailable",
        )
        redirect = ""
    else:
        require(provider in _BROWSER and not reply.get("flow"), "unavailable")
        endpoint, target = _BROWSER[provider]
        if provider == "devin":
            require(type(port) is int and 1 <= port <= 65535, "unavailable")
            target = target.format(port=port)
        redirect = query.get("redirect_uri")
        require(
            base == endpoint
            and query.get("state") == state
            and (
                redirect == target
                or (provider == "codex" and redirect == target.replace("localhost", "127.0.0.1"))
            )
            and (
                query.get("response_type") == "code"
                if provider != "devin"
                else "response_type" not in query
                and query.get("code_challenge")
                and query.get("code_challenge_method") == "S256"
            ),
            "unavailable",
        )
        maximum = 600 if provider == "google-ultra" else 300
        code = None
    ttl = reply.get("expires_in", maximum)
    require(type(ttl) is int and ttl > 0, "unavailable")
    return state, redirect, code, min(ttl, maximum)


@dataclass(repr=False)
class Session:
    actor: str
    handle: str
    provider: str
    expires: float
    state: str = ""
    redirect: str = ""
    submitted: bool = False
    cancelling: bool = False

    def path(self, action):
        return _OAUTH + action + "?" + urlencode({"state": self.state})


def cancel_native(call, path):
    """Best-effort cleanup for a withdrawn grant. Never retry or assume cancellation."""
    try:
        call(path, "DELETE", None)
    except Exception:
        pass


class Logins:
    """One active flow per pool. Never hold a shared lock while waiting for CPA."""

    def __init__(self):
        self.sessions = {}
        self._busy = set()
        self._lock = threading.Lock()

    def revoke(self, allowed):
        """Forget affected handles and return only cancellable, bound sessions."""
        pending = []
        with self._lock:
            now = time.monotonic()
            for pool, session in list(self.sessions.items()):
                if allowed(pool[0], session.actor):
                    continue
                del self.sessions[pool]
                if (
                    session.state
                    and not session.submitted
                    and not session.cancelling
                    and session.expires > now
                ):
                    session.cancelling = True
                    pending.append((pool, session.path("session")))
        return pending

    @staticmethod
    def scope(cfg):
        return (cfg["slug"], cfg["id"], cfg.get("billingIntroducedAt"))

    def perform(self, cfg, actor, data, authorize, call, *, managed=False):
        require(actor and authorize(), "forbidden")
        require(isinstance(data, dict) and data.get("pool") == cfg["id"])
        action = data.get("phase")
        keys = {"phase", "pool"}
        provider = "codex"
        if managed and action == "start" and "provider" in data:
            keys.add("provider")
            provider = data["provider"]
            require(type(provider) is str and provider in PROVIDERS)
        if action != "start":
            keys.add("session")
        if action == "callback":
            keys.add("redirect")
        require(action in ("start", "callback", "status", "cancel") and keys == data.keys())

        pool = self.scope(cfg)
        now = time.monotonic()
        with self._lock:
            self.sessions = {
                k: s for k, s in self.sessions.items() if s.expires > now or k in self._busy
            }
            require(pool not in self._busy, "busy")
            session = self.sessions.get(pool)
            if action == "start":
                if (
                    managed
                    and session
                    and session.actor == actor
                    and session.provider == provider
                    and "provider" in data
                ):
                    # Reopening the same flow after a lost response must not
                    # reissue the offer or reveal a link, state or device code.
                    return dict(
                        loginStatus="checking"
                        if session.submitted or session.cancelling
                        else "existing",
                        loginProvider=provider,
                        loginSession=session.handle,
                    )
                require(not session and len(self.sessions) < 32, "busy")
                session = Session(actor, secrets.token_hex(16), provider, now + 300)
                self.sessions[pool] = session
            else:
                require(
                    session and session.actor == actor and data["session"] == session.handle,
                    "expired",
                )
            self._busy.add(pool)

        try:
            if action == "start":
                return self._start(cfg, pool, session, authorize, call, now, managed)
            return self._continue(pool, session, data, authorize, call)
        finally:
            with self._lock:
                self._busy.remove(pool)
                if not session.state:
                    self.sessions.pop(pool, None)

    def _start(self, cfg, pool, session, authorize, call, now, managed):
        require(authorize(), "forbidden")
        reply = call(
            _OAUTH + "auth-url?provider=" + session.provider + "&is_webui=false", "GET", None
        )
        granted = authorize()
        try:
            require(type(reply) is dict, "unavailable")
            state, redirect, code, ttl = authorization(reply, session.provider, cfg.get("port"))
        except Refused:
            require(granted, "forbidden")
            raise
        expires = now + ttl
        elapsed = time.monotonic() - now if managed else 0
        # Leave headroom below the client and gateway timeouts. Never give
        # the browser an offer the server already considers undeliverable.
        delivery_limit = 40 if code else 8
        remaining = int(ttl - elapsed) if elapsed < delivery_limit else 0
        with self._lock:
            granted = granted and self.sessions.get(pool) is session
            if granted and remaining > 0:
                session.state, session.redirect, session.expires = state, redirect, expires
        if not granted or remaining <= 0:
            # No URL or user code was delivered. Cancel only this validated
            # native offer and only when the caller still addresses this pool.
            if managed:
                cancel_native(call, _OAUTH + "session?" + urlencode({"state": state}))
            raise Refused("expired" if granted else "forbidden")
        result = dict(loginStatus="ready", loginSession=session.handle, loginUrl=reply["url"])
        if managed:
            result.update(loginProvider=session.provider, loginExpiresIn=remaining)
        if code:
            result["loginUserCode"] = code
        return result

    def _continue(self, pool, session, data, authorize, call):
        action = data["phase"]
        device = session.provider in _DEVICE
        if action == "callback":
            require(not device)
            require(not session.submitted and not session.cancelling, "pending")
            code = callback_code(data["redirect"], session)
        if action == "status" and not device and not session.submitted and not session.cancelling:
            return dict(loginStatus="awaiting_callback")

        require(authorize(), "forbidden")
        with self._lock:
            require(self.sessions.get(pool) is session, "expired")
            if action == "callback":
                # A refusal before dispatch leaves the original session intact.
                # After dispatch even a lost reply must prevent replay.
                sending = time.monotonic()
                require(sending < session.expires, "expired")
                session.submitted = True
                session.expires = sending + 120
            elif action == "cancel":
                require(not session.submitted and not session.cancelling, "pending")
                session.cancelling = True

        if action == "callback":
            reply = call(
                _OAUTH + "callback",
                "POST",
                dict(provider=session.provider, state=session.state, code=code),
            )
        elif action == "cancel":
            reply = call(session.path("session"), "DELETE", None)
        else:
            reply = call(session.path("status"), "GET", None)
        require(authorize(), "forbidden")
        with self._lock:
            require(self.sessions.get(pool) is session, "expired")
            require(type(reply) is dict, "unknown")
            status = reply.get("status")
            require(reply.get("state", session.state) == session.state, "unknown")
            if action == "status" and status == "error":
                del self.sessions[pool]
                # CPA retains completed sessions for only one minute. An
                # expired record is no evidence that saving the account failed.
                lost = (
                    reply.get("error") == "unknown or expired state" or reply.get("saved") is True
                )
                return dict(loginStatus="review" if lost else "failed")
            require(_consistent(reply, session.provider), "unknown")
            if action != "cancel":
                require(reply.get("cancelled", False) is False, "unknown")
            if action == "cancel":
                require(status == "ok" and reply.get("cancelled") is True, "unknown")
                del self.sessions[pool]
                return dict(loginStatus="cancelled")
            if action == "callback":
                require(status == "ok", "unknown")
                return dict(loginStatus="pending")
            if status == "wait":
                return dict(loginStatus="pending")
            require(status == "ok", "unknown")
            del self.sessions[pool]
        if (
            reply.get("saved") is True
            and reply.get("adopted") is True
            and reply.get("requires_sign_in", False) is False
        ):
            return dict(loginStatus="connected")
        # Some native flows confirm completion without an adoption receipt.
        if (
            session.provider != "codex"
            and not {"saved", "adopted", "requires_sign_in"} & reply.keys()
        ):
            return dict(loginStatus="complete")
        return dict(loginStatus="review")
