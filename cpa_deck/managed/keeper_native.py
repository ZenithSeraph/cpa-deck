"""Serve the original Keeper UI and route pool operations through server-owned sessions."""

import http.client
import json
import re
import threading
import urllib.request
from urllib.parse import urlsplit

from . import keeper_scope, ops_runtime

JSON = "application/json; charset=utf-8"
_PRICE_PREVIEW = "pricing/sync/fetch"
_REPORTS = frozenset(
    (
        "usage/overview",
        "usage/overview/comparisons",
        "usage/overview/realtime",
        "usage/analysis",
        "usage/analysis/latency",
        "usage/analysis/subscription-quotas",
        "usage/activity",
        "usage/events",
        "usage/events/filters/models",
        "usage/events/filters/sources",
        "usage/api-keys/options",
        "usage/identities/page",
        "models",
        "pricing/models",
        "version",
        "status",
        "startup/status",
        "auth/session",
        "auth/sessions",
        "quota/inspection",
        "pricing/model-options",
        "pricing/recalculations/current",
        "pricing/recalculations/options",
        "quota/auto-refresh/settings",
        "usage/api-keys/settings",
        "usage/events/export",
        "usage/events/live",
        "update/check",
        "ranking/status",
        "ranking/avatars/catalog",
    )
)
_MIME = {
    "js": "application/javascript",
    "css": "text/css",
    "woff2": "font/woff2",
    "svg": "image/svg+xml",
    "png": "image/png",
    "ico": "image/x-icon",
}
# Keeper's server-side session only carries the pool's read-only report requests.
# Close it after a short fixed lease, including when a tab disappears.
_lock = threading.Lock()
_leases = {}


def forget_pool(slug):
    # In-flight reads finish on their own lease. Its existing timer logs out.
    with _lock:
        for key in list(_leases):
            if key[0] == slug:
                del _leases[key]


class _Lease:
    def __init__(self):
        self.lock = threading.Lock()
        self.session = None

    def _release(self):
        self.timer.cancel()
        session, self.session, self.connection = self.session, None, None
        session.__exit__(None, None, None)

    def close(self, expected=None):
        with self.lock:
            # A cancelled timer may already be waiting behind a renewed read.
            if self.session is not None and (expected is None or self.session is expected):
                self._release()

    def read(self, cfg, factory, target, payload):
        with self.lock:
            # Only retry a GET using a previously established session. Never
            # retry login, a fresh rejection, a mutation or a network error.
            renew = self.session is not None and payload is None
            while True:
                if self.session is None:
                    session = factory(cfg)
                    self.connection = session.__enter__()
                    self.session = session
                    self.timer = threading.Timer(90, self.close, args=(session,))
                    self.timer.daemon = True
                    self.timer.start()
                opener, base = self.connection
                try:
                    return keeper_scope.call(
                        opener,
                        base + "/" + target,
                        "POST" if payload is not None else "GET",
                        payload,
                        timeout=25 if target.startswith(_PRICE_PREVIEW + "?") else 10,
                    )
                except keeper_scope.SessionExpired:
                    self._release()
                    if not renew:
                        raise
                    renew = False


def _asset(cfg, path, prefix):
    base = cfg["usageProbeUrl"].rstrip("/")
    parsed = urlsplit(base)
    if (
        parsed.scheme != "http"
        or parsed.hostname not in ("127.0.0.1", "::1")
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or not re.fullmatch(r"/[a-zA-Z0-9_-]+", parsed.path)
    ):
        raise ValueError("Keeper origin unavailable")
    mime = "text/html; charset=utf-8"
    if path:
        match = re.fullmatch(r"(?:assets/)?[a-zA-Z0-9_-]{1,160}\.([a-z0-9]+)", path)
        if not match or match[1] not in _MIME:
            return None
        mime = _MIME[match[1]]
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), ops_runtime.NoRedirect())
    with opener.open(base + "/" + path, timeout=5) as response:
        raw = response.read(8 * 1024 * 1024 + 1)
    if len(raw) > 8 * 1024 * 1024:
        raise ValueError("Keeper asset too large")
    if not path:
        old = ("window.__APP_BASE_PATH__ = " + json.dumps(parsed.path)).encode()
        if raw.count(old) != 1:
            raise ValueError("Unknown Keeper page layout")
        raw = raw.replace(old, ("window.__APP_BASE_PATH__ = " + json.dumps(prefix)).encode())
        # Keep Keeper's built-in back link scoped, including after SPA navigation.
        target = json.dumps("/pool-native/" + cfg["slug"] + "/management.html")
        bridge = (
            """<script>
          const fixLinks = () => {
            const back = document.querySelector('a[href$="/management.html"]');
            if (back && back.pathname === '/management.html') back.href = %s;
          };
          new MutationObserver(fixLinks).observe(document.documentElement,{childList:true,subtree:true});
        </script>"""
            % target
        )
        raw = raw.replace(b"</head>", bridge.encode() + b"</head>")
    return mime, raw


def _clean(value):
    if isinstance(value, list):
        return [_clean(v) for v in value]
    if isinstance(value, dict):
        return {
            k: _clean(v)
            for k, v in value.items()
            if not re.search(
                r"(?:password|secret|access_token|refresh_token|file_path|client_ip|apiKey$|cookie|authorization|user_agent|forwarded_for|base_url|raw_request|raw_response)",
                k,
                re.I,
            )
        }
    if isinstance(value, str) and re.search(
        r"(?:\bsk-[\w-]{12,}|^/(?:etc|root|opt|var)/|https?://(?:localhost|127\.0\.0\.1))", value
    ):
        return "***"
    return value


def fetch(cfg, prefix, path, query, factory, payload=None, *, method="GET", authorized=None):
    if not path.startswith("api/v1/"):
        if method != "GET":
            return None
        if path in (
            "overview",
            "realtime",
            "analysis",
            "request-events",
            "credentials",
            "ai-provider",
            "ai-providers",
            "models",
            "settings",
            "ranking",
        ):
            path = ""
        return _asset(cfg, path, prefix)
    route = path[len("api/v1/") :]
    target = keeper_scope.target(method, route, query, _REPORTS)
    if not target or route in ("usage/events/export", "usage/events/live"):
        return None
    if payload is not None and not keeper_scope.valid_body(route, payload):
        return None
    if (
        method == "GET"
        and route != "ranking/avatars/catalog"
        and keeper_scope.RANKING_AVATAR.fullmatch(route)
    ):
        with factory(cfg) as (opener, base):
            request = urllib.request.Request(base + "/" + target, headers=keeper_scope.HEADERS)
            try:
                with opener.open(request, timeout=10) as response:
                    mime = response.headers.get_content_type()
                    raw = response.read(keeper_scope.MAX_RESPONSE + 1)
            except (OSError, http.client.HTTPException) as exc:
                raise keeper_scope.KeeperViewError(404, "头像暂不可用") from exc
        if mime not in (
            "image/png",
            "image/jpeg",
            "image/webp",
            "image/gif",
            "image/avif",
            "image/svg+xml",
        ):
            raise keeper_scope.KeeperViewError(502, "Keeper 返回了无效头像格式")
        if len(raw) > keeper_scope.MAX_RESPONSE:
            raise keeper_scope.KeeperViewError(502, "Keeper 返回的头像过大")
        return mime, raw
    if method != "GET" and route != "quota/cache":
        # No retries on mutations. Recheck access after acquiring the service session.
        with factory(cfg) as (opener, base):
            if not authorized or not authorized():
                raise keeper_scope.KeeperViewError(403, "Pool access revoked")
            data = keeper_scope.call(opener, base + "/" + target, method, payload, timeout=30)
    else:
        # Slow external prices must not block live reports for this pool.
        with _lock:
            key = (cfg["slug"], cfg["usageProbeUrl"], route == _PRICE_PREVIEW)
            if key not in _leases:
                _leases[key] = _Lease()
            lease = _leases[key]
        data = lease.read(cfg, factory, target, payload)
    if route == "auth/session":
        data = {
            "authenticated": data.get("authenticated"),
            "role": data.get("role"),
            "ranking_enabled": data.get("ranking_enabled") is True,
            "oidc_login_enabled": False,
        }
    elif route == "status":
        data = {k: data.get(k) for k in ("running", "sync_running", "timezone", "ranking_enabled")}
        data["cpa_request_log_access_enabled"] = False
    elif route == "auth/sessions":
        # Keep temporary bridge logins out of the user's device list.
        data = {
            "items": [
                row
                for row in data.get("items", [])
                if not row.get("current")
                and not str(row.get("userAgent", "")).startswith(("Python-urllib/", "CPA-Ops-"))
            ]
        }
    cleaned = _clean(data)
    if route == "usage/api-keys/settings" and data.get("hideApiKeyPlaintext") is False:
        # Keeper exposes only its own pool's configured client keys here.
        for original, visible in zip(data.get("items", []), cleaned.get("items", [])):
            if isinstance(original, dict) and original.get("sourceType") == "native":
                key = original.get("apiKey")
                if isinstance(key, str) and key:
                    visible["apiKey"] = key
    return JSON, json.dumps(cleaned, allow_nan=False).encode()


def stream(handler, cfg, route, query, factory):
    """Forward only this pool's native event export or SSE. Never relay service cookies."""
    target = keeper_scope.target("GET", route, query, _REPORTS)
    if not target:
        raise keeper_scope.KeeperViewError(400, "Invalid event filter")
    live = route == "usage/events/live"
    headers = dict(keeper_scope.HEADERS)
    if live:
        headers["Accept"] = "text/event-stream"
    with factory(cfg) as (opener, base):
        req = urllib.request.Request(base + "/" + target, headers=headers)
        with opener.open(req, timeout=40) as response:
            mime = response.headers.get_content_type()
            if live and mime != "text/event-stream":
                raise keeper_scope.KeeperViewError(502, "Unexpected event stream")
            if not handler._can_admin_pool(cfg["slug"]):
                raise keeper_scope.KeeperViewError(403, "Access revoked")
            handler.send_response(200)
            handler.send_header(
                "Content-Type", "text/event-stream" if live else "application/octet-stream"
            )
            handler.send_header("Cache-Control", "private, no-store")
            handler.send_header("X-Content-Type-Options", "nosniff")
            handler.send_header("X-Accel-Buffering", "no")
            handler.send_header("Connection", "close")
            handler.close_connection = True
            handler.end_headers()
            try:
                while True:
                    chunk = response.readline(1024 * 1024) if live else response.read1(65536)
                    if not chunk or not handler._can_admin_pool(cfg["slug"]):
                        break
                    if live and chunk.startswith(b"data:"):
                        try:
                            record = _clean(json.loads(chunk[5:]))
                        except ValueError:
                            break
                        chunk = (
                            b"data: " + json.dumps(record, separators=(",", ":")).encode() + b"\n"
                        )
                    handler.wfile.write(chunk)
                    handler.wfile.flush()
            except (OSError, http.client.HTTPException):
                return
