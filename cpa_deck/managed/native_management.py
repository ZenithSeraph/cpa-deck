"""Restricted pool-scoped native management bridge.

The trusted loopback Ops handler supplies the authorized pool and its existing
management secret. This module never accepts a browser-selected target, follows
redirects, honors environment proxies, or accepts a local login password.
"""

import base64
from collections import defaultdict, deque
import contextlib
import http.client
import json
import re
from email.parser import BytesParser
from email.policy import default as email_policy
from functools import partial
from urllib.parse import parse_qsl, urlencode, urlsplit

from ..cpa_api import API_CALL, BILLING, BILLING_CONFIG, PLUGINS, read_reply, response_etag
from ..billing_compat import SCOPED_BILLING
from .. import permissions
from . import provider_checks
from . import native_panel_config as panel_config

UPSTREAM_HOST = "127.0.0.1"
MAX_BODY = 8 * 1024 * 1024
MAX_RESPONSE = 16 * 1024 * 1024
# Exact audited provider hosts; extending this list is a full-admin source change.
# A delegated administrator cannot add hosts through config, headers or uploads.
PROVIDER_HOSTS = frozenset(
    (
        "api.openai.com",
        "chatgpt.com",
        "auth.openai.com",
        "api.deepseek.com",
        "api.moonshot.cn",
        "api.moonshot.ai",
        "api.kimi.com",
        "api.anthropic.com",
        "api.x.ai",
        "generativelanguage.googleapis.com",
        "oauth2.googleapis.com",
        "accounts.google.com",
        "aiplatform.googleapis.com",
    )
)
_FAMILIES = frozenset(
    ("gemini", "interactions", "vertex", "codex", "claude", "xai", "meta", "openai-compatibility")
)
_LEGACY_FAMILIES = {
    family + "-api-key" for family in _FAMILIES if family != "openai-compatibility"
} | {"openai-compatibility"}
_OAUTH_PROVIDERS = frozenset(
    ("codex", "claude", "anthropic", "kimi", "kimi-ai", "xai", "antigravity")
)
_SAFE_HEADERS = frozenset(
    (
        "user-agent",
        "anthropic-version",
        "anthropic-beta",
        "openai-beta",
        "x-api-key",
        "authorization",
    )
)
_FORBIDDEN_KEYS = frozenset(
    (
        "path",
        "file",
        "filename",
        "auth-dir",
        "auth_dir",
        "storage",
        "storage-path",
        "storage_path",
        "source-path",
        "source_path",
        "virtual_source",
        "virtual-source",
        "plugins",
        "plugin",
        "management",
        "remote-management",
        "server",
        "home",
        "redis",
        "auth-revision",
        "github-token",
        "github_token",
        "credential-file",
        "credential_file",
        "client-secret-file",
        "client_secret_file",
        "private-key-file",
        "private_key_file",
    )
)
_HIDDEN_RESPONSE_KEYS = _FORBIDDEN_KEYS | frozenset(
    (
        "proxy-url",
        "proxy_url",
        "config-path",
        "config_file",
        "source_file",
        "source-file",
        "file-path",
        "file_path",
        "auth_path",
    )
)
_PROVIDER_FIELDS = frozenset(
    (
        "name",
        "api-key",
        "api_key",
        "api-key-entries",
        "keys",
        "auth_index",
        "auth-index",
        "priority",
        "weight",
        "prefix",
        "base-url",
        "base_url",
        "proxy-url",
        "proxy_url",
        "models",
        "excluded-models",
        "excluded_models",
        "headers",
        "disable-cooling",
        "request-retry",
        "request-scoped-errors",
        "cloak",
        "websockets",
        "disabled",
        "value",
        "index",
        "old",
        "new",
        "name-to",
        "thinking",
        "supported-levels",
        "min",
        "max",
        "zero-allowed",
        "dynamic-allowed",
        "alias",
        "fork",
        "id",
        "display-name",
        "max-context-length",
    )
)
_AUTH_FIELDS = frozenset(
    (
        "type",
        "provider",
        "email",
        "access_token",
        "refresh_token",
        "id_token",
        "token",
        "tokens",
        "api_key",
        "api-key",
        "account_id",
        "accountId",
        "expired",
        "expires_at",
        "expires_in",
        "expiry",
        "expires",
        "last_refresh",
        "last_refresh_at",
        "token_type",
        "scope",
        "scopes",
        "client_id",
        "subscription_type",
        "plan_type",
        "disabled",
        "priority",
        "weight",
        "prefix",
        "note",
        "websockets",
        "request_retry",
        "request-retry",
        "base_url",
        "base-url",
        "proxy_url",
        "proxy-url",
        "headers",
        "project_id",
        "project",
        "region",
        "name",
        "organization_id",
        "user_id",
        "created_at",
        "updated_at",
        "session_token",
        "cookie",
        "cookies",
        "is_free_tier",
        "tier",
        "quota",
    )
)
BILLING_BASE = "/plugins/cpa-key-billing"
# These exact method/path pairs use the same CPA handlers and payloads.
# Do not rewrite other legacy requests or any plugin-defined business paths.
_V8_TARGETS = {
    ("GET", "/v0/management/plugins"): PLUGINS,
    ("GET", BILLING + "/config"): BILLING_CONFIG,
    ("POST", "/v0/management/api-call"): API_CALL,
    ("PATCH", "/v0/management/auth-files/status"): "/v8/management/credentials/status",
}
BILLING_UI_PATH = "/v0/resource/plugins/cpa-key-billing/ui"
_BILLING_READS = frozenset(
    (
        "/keys",
        "/plans",
        "/routes",
        "/credentials",
        "/currency",
        "/prices",
        "/prices/reference",
        "/prices/reference/status",
        "/events",
        "/events/keys",
        "/errors",
        "/analysis",
        "/analysis/speed",
        "/plugin-logs",
        "/auth-files",
        "/auth-files/quota",
        "/auth-files/history",
        "/usage/models",
        "/ai-providers",
    )
)
_BILLING_WRITES = {
    "/plans": {"POST", "PATCH", "DELETE"},
    "/routes": {"POST", "PATCH", "DELETE"},
    "/prices": {"PUT", "DELETE"},
    "/prices/reference/refresh": {"POST"},
    "/events": {"DELETE"},
    "/plugin-logs": {"DELETE"},
    "/keys/routes": {"PUT"},
    "/keys/bind": {"POST"},
    "/keys/unbind": {"POST"},
    "/keys/reset": {"POST"},
    "/keys/label": {"POST"},
    "/keys/concurrency": {"POST"},
    "/keys/sync": {"POST"},
    "/credentials/sync": {"POST"},
    "/ai-providers/note": {"POST"},
    "/ai-providers/balance": {"POST"},
}
_BILLING_QUERY = frozenset(
    (
        "view",
        "id",
        "model",
        "model_id",
        "include_custom",
        "q",
        "limit",
        "offset",
        "snapshot_id",
        "from",
        "to",
        "key_scope",
        "key_scope_empty",
        "auth_index",
        "credential_ref",
        "provider",
        "source",
        "executor",
        "failed",
        "status_code",
        "error_type",
        "error_type_empty",
        "level",
        "before_id",
        "since",
        "dimension",
        "value",
        "bucket",
        "include",
        "exclude",
        "window_id",
        "period_start",
        "period_end",
        "timezone",
    )
)
_BALANCE_PATHS = {
    "api.deepseek.com": {"/user/balance"},
    "openrouter.ai": {"/api/v1/credits", "/api/v1/key"},
    "api.moonshot.cn": {"/v1/users/me/balance"},
    "api.moonshot.ai": {"/v1/users/me/balance"},
    "api.siliconflow.cn": {"/v1/user/info"},
    "api.siliconflow.com": {"/v1/user/info"},
    "api.stepfun.com": {"/v1/accounts"},
    "api.stepfun.ai": {"/v1/accounts"},
}


class NativeError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


def _deny(message="This operation requires the full server administrator"):
    raise NativeError(403, message)


def _grant(handler, *required):
    context = handler._native_context()
    if not context:
        _deny("Pool access changed")
    if not permissions.permits(context, *required):
        permission = {
            ("providers",): "Manage provider keys",
            ("models",): "Fetch model list",
            ("test",): "Test an entered key",
            ("oauth",): "Add OAuth accounts",
        }.get(required)
        if permission:
            _deny(f'Ask the owner to enable "{permission}" for this administrator')
        _deny("This operation is not enabled for this administrator")
    return context.get("permissions", permissions.MANAGED)


def _required(kind, suffix, method):
    if suffix in ("/api-key-usage", "/api-key-aliases", "/observability/usage/api-keys"):
        return ("keyView",)
    if kind == "panel-view":
        return ("settings", "providers", "keyView")
    if kind in ("oauth", "callback") or suffix in (
        "/oauth/status",
        "/oauth/session",
        "/get-auth-status",
        "/oauth-session",
    ):
        return ("oauth",)
    if kind == "download":
        return ("exportAccounts",)
    if kind == "upload":
        # A file import can replace a current account, even without an OAuth flow.
        return ("importAccounts", "accounts")
    if suffix in ("/routing/cooldown/reset", "/reset-quota"):
        return ("clearCooldown",)
    if kind == "delete":
        return ("deleteAccounts",)
    if kind in ("status", "fields", "refresh"):
        return ("accounts",)
    if kind == "billing":
        path = suffix[len(BILLING_BASE) :]
        if path in ("/credentials/test", "/credentials/test-model") and method != "GET":
            return ("testSaved",)
        if path == "/auth-files/quota/reset":
            return ("reset",)
        if path == "/plugin-logs":
            return ("viewLogs",) if method == "GET" else ("deleteLogs",)
        if method == "GET":
            return ()
        if path == "/events":
            return ("deleteEvents",)
        if path == "/keys/sync":
            return ("issue", "revoke", "keyView")
        if path == "/keys/label":
            return ("members",)
        if path in ("/plans/reset", "/keys/reset"):
            return ("resetLimits",)
        if path in (
            "/plans",
            "/keys/bind",
            "/keys/unbind",
            "/keys/concurrency",
        ):
            return ("limits",)
        if path in ("/credentials/sync", "/ai-providers/note"):
            return ("providers",)
        if path == "/ai-providers/balance":
            return ("refresh",)
        return ("billing",)
    if kind in ("codex-quota", "billing-balance"):
        return ("refresh",)
    if kind == "provider":
        if method != "GET":
            # Complete v8 group writes run through portal_request. Index-only
            # legacy edits cannot prove which prior credential is being replaced.
            _deny("Reload the current provider list to edit this pool")
        return ("providers",)
    if kind == "keys":
        return ("keyView",) if method == "GET" else ("keyView", "issue", "revoke")
    if method != "GET":
        return ("settings",)
    return ()


def _section_rights(section):
    if section == "api-keys":
        return ("providers",)
    if section == "access":
        # CPA replaces all client keys in one operation. Deck can delegate
        # individual issuance/revocation without granting a bulk replacement.
        return ("issue", "revoke", "keyView")
    return ("settings",)


def _config_for_grant(document, version, granted):
    if not isinstance(document, dict):
        raise NativeError(502, "Invalid pool configuration response")
    if "providers" not in granted:
        if version == "v8":
            document.pop("api-keys", None)
        else:
            for family in _LEGACY_FAMILIES:
                document.pop(family, None)
    if "keyView" not in granted:
        if version != "v8":
            document.pop("api-keys", None)
        document.pop("access", None)
    return document


def _require_role(handler):
    if handler.client_address[0] not in ("127.0.0.1", "::1"):
        _deny("Trusted loopback proxy required")
    real = handler.headers.get_all("X-Real-IP", [])
    if len(real) != 1:
        _deny("Verified portal administrator access required")
    context = handler._native_context()
    if not context or not handler._can_admin_pool(context["slug"]):
        _deny("Pool administrator access required")
    return context["peerId"] + ":" + context["slug"]


def _same_origin(handler):
    if handler.headers.get("Sec-Fetch-Site", "").lower() in ("cross-site", "same-site"):
        _deny("Same-origin management request required")
    host_values = handler.headers.get_all("X-Forwarded-Host", []) or handler.headers.get_all(
        "Host", []
    )
    if len(host_values) != 1:
        _deny("One management host required")
    scheme = handler.headers.get("X-Forwarded-Proto", "http")
    try:
        target = urlsplit(scheme + "://" + host_values[0])
        context = handler._native_context()
        if not context:
            _deny("Pool context required")
        expected = urlsplit(context["managementUrl"])
        if (
            expected.scheme != "https"
            or not expected.hostname
            or expected.username
            or expected.password
            or expected.query
            or expected.fragment
        ):
            _deny("Trusted HTTPS management origin required")
        if target.scheme != "https" or target.hostname != expected.hostname:
            _deny("Untrusted management host")
        if target.username or target.password or target.path or target.query or target.fragment:
            _deny("Untrusted management host")
        port = target.port or (443 if target.scheme == "https" else 80)
        if port != (expected.port or 443):
            _deny("Untrusted management port")
        origins = handler.headers.get_all("Origin", [])
        if len(origins) > 1:
            _deny("One Origin required")
        if origins:
            origin = urlsplit(origins[0])
            origin_port = origin.port or (443 if origin.scheme == "https" else 80)
            if (origin.scheme, origin.hostname, origin_port) != (
                target.scheme,
                target.hostname,
                port,
            ):
                _deny("Same-origin management request required")
            if origin.username or origin.password or origin.path or origin.query or origin.fragment:
                _deny("Invalid Origin")
    except ValueError:
        _deny("Invalid management origin")


def _authenticate(handler):
    _require_role(handler)
    _same_origin(handler)
    if not getattr(handler, "_native_portal", False):
        _deny("Verified portal scope required")


def _filename(value):
    if not isinstance(value, str) or not value or len(value) > 255 or value.strip() != value:
        _deny("Invalid credential file name")
    if any(ch in value for ch in ("/", "\\", "%", ":", "\x00")) or any(
        ord(ch) < 32 for ch in value
    ):
        _deny("Credential paths are not permitted")
    if value in (".", "..") or not value.lower().endswith(".json"):
        _deny("A credential JSON file name is required")
    return value


def _provider_url(value):
    if value in ("", None):
        return
    if not isinstance(value, str) or len(value) > 2048 or any(ord(c) < 33 for c in value):
        _deny("Invalid provider endpoint")
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme != "https"
            or parsed.hostname not in PROVIDER_HOSTS
            or parsed.port not in (None, 443)
        ):
            _deny("Provider host requires a full administrator review")
        if (
            parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
            or "\\" in value
            or "%" in parsed.netloc
        ):
            _deny("Unsafe provider endpoint")
    except ValueError:
        _deny("Invalid provider endpoint")


def _guard_values(value, *, depth=0, auth=False, provider=False):
    if depth > 24:
        raise NativeError(400, "Management document is too deeply nested")
    if isinstance(value, dict):
        for key, child in value.items():
            if not isinstance(key, str):
                raise NativeError(400, "Invalid management field")
            normalized = key.lower().replace("_", "-")
            if key.lower() in _FORBIDDEN_KEYS or normalized in _FORBIDDEN_KEYS:
                _deny("Server, plugin and filesystem fields are not delegated")
            if normalized in ("proxy-url", "proxy", "proxyurl"):
                if child not in ("", None):
                    _deny("Per-account and provider proxy changes are not delegated")
            elif normalized in (
                "base-url",
                "baseurl",
                "token-uri",
                "token-url",
                "endpoint",
                "url",
                "host",
                "domain",
            ):
                _provider_url(child)
            elif normalized == "headers":
                if not isinstance(child, dict) or any(
                    name.lower() not in _SAFE_HEADERS for name in child
                ):
                    _deny("Only audited provider headers are delegated")
                if any(
                    not isinstance(v, str) or any(c in v for c in "\r\n\x00")
                    for v in child.values()
                ):
                    _deny("Unsafe provider header")
            elif normalized.startswith(("header:", "header-")):
                _deny("Arbitrary credential headers are not delegated")
            if depth == 0 and auth and key not in _AUTH_FIELDS:
                _deny("Unreviewed credential metadata is not delegated")
            if provider and key not in _PROVIDER_FIELDS:
                _deny("Unreviewed provider configuration field is not delegated")
            _guard_values(child, depth=depth + 1, auth=False, provider=False)
    elif isinstance(value, list):
        if len(value) > 4096:
            raise NativeError(400, "Management collection is too large")
        for child in value:
            _guard_values(child, depth=depth + 1, auth=auth, provider=provider)
    elif isinstance(value, str) and ("\x00" in value or len(value) > MAX_BODY):
        raise NativeError(400, "Invalid management value")


def _parse_json(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate JSON field")
            result[key] = value
        return result

    try:
        return json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=unique,
            parse_constant=lambda _: (_ for _ in ()).throw(ValueError("nonfinite")),
        )
    except (ValueError, UnicodeError, RecursionError):
        raise NativeError(400, "Valid JSON without duplicate fields required") from None


def _parse_target(raw_path):
    if len(raw_path) > 16384 or "\\" in raw_path or any(ord(c) < 32 for c in raw_path):
        _deny("Invalid management target")
    parsed = urlsplit(raw_path)
    if (
        parsed.scheme
        or parsed.netloc
        or parsed.fragment
        or "%" in parsed.path
        or "//" in parsed.path
        or ".." in parsed.path.split("/")
    ):
        _deny("Encoded, absolute and traversing management paths are not delegated")
    if parsed.path.startswith("/v0/management/"):
        version, suffix = "v0", parsed.path[len("/v0/management") :]
    elif parsed.path.startswith("/v8/management/"):
        version, suffix = "v8", parsed.path[len("/v8/management") :]
    else:
        _deny("Pool management path required")
    try:
        # CPython 3.10 strict parsing rejects "" as an empty query field.
        # An absent query has no fields; nonempty queries keep every strict guard.
        pairs = (
            parse_qsl(
                parsed.query,
                keep_blank_values=True,
                strict_parsing=True,
                max_num_fields=64,
                errors="strict",
            )
            if parsed.query
            else []
        )
    except (ValueError, UnicodeError):
        raise NativeError(400, "Invalid management query") from None
    query = {}
    for key, value in pairs:
        if "%" in key or "%" in value or any(ord(c) < 32 for c in key + value):
            _deny("Invalid management query encoding")
        billing = parsed.path.startswith(
            ("/v0/management" + BILLING_BASE + "/", "/v8/management" + BILLING_BASE + "/")
        )
        if (
            key in query
            and key != "name"
            and not (billing and key in ("model", "include", "exclude"))
        ):
            raise NativeError(400, "Duplicate management query parameter")
        query.setdefault(key, []).append(value)
    return version, suffix, query


def _route(version, suffix, method):
    """Return (body kind, allowed query keys), with no prefix-based writes."""
    if suffix == "/plugins" and method == "GET":
        return "billing-list", set()
    if suffix.startswith(BILLING_BASE + "/"):
        business_path = suffix[len(BILLING_BASE) :]
        if method == "GET" and business_path == "/auth-files":
            return "billing", _BILLING_QUERY | {"include_weight"}
        if method == "GET" and business_path in ("/events", "/errors"):
            return "billing", _BILLING_QUERY | {"credential"}
        if method == "GET" and business_path == "/credentials/test-model":
            return "billing", {"auth_index", "view"}
        if method == "POST" and business_path in (
            "/plans/reset",
            "/credentials/test-model",
            "/credentials/test",
        ):
            # Native tests resolve a credential and model inside the selected CPA instance.
            return "billing", {"view"}
        if method == "POST" and business_path == "/auth-files/quota/reset":
            return "billing", {"auth_index", "auth_name", "auth_revision", "view"}
        if (method == "GET" and business_path in _BILLING_READS) or method in _BILLING_WRITES.get(
            business_path, set()
        ):
            return "billing", _BILLING_QUERY
        _deny("This Billing operation is not delegated")
    if suffix == "/api-call" and method == "POST":
        return "billing-balance", set()
    if version == "v8":
        if suffix == "/requests/api-call" and method == "POST":
            return "codex-quota", set()
        if suffix == "/config.yaml" and method == "GET":
            return "panel-view", set()
        if suffix == "/config" and method == "PATCH":
            return "panel-patch", set()
        if (
            method == "DELETE"
            and suffix.startswith("/config/")
            and "." not in suffix
            and suffix[8:].replace("/", ".") in panel_config.BY_PATH
            and suffix not in ("/config/routing/strategy", "/config/routing/force-model-prefix")
        ):
            return "panel-delete", set()
    if suffix == "/config" and method == "GET":
        return "config", set()
    if suffix == "/config.yaml" or suffix.startswith(
        ("/plugins", "/plugin-store", "/requests", "/observability/logs")
    ):
        _deny()
    if version == "v8":
        if suffix == "/config/api-keys" and method == "GET":
            return "provider", set()
        safe_config = {
            "/config/access/api-keys": "keys",
            **{"/config/api-keys/" + family: "provider" for family in _FAMILIES},
            "/config/oauth/model-alias": "models",
            "/config/oauth/excluded-models": "models",
            "/config/routing/strategy": "business",
            "/config/routing/force-model-prefix": "business",
        }
        if suffix in safe_config and method in ("GET", "PUT", "PATCH", "DELETE"):
            return safe_config[suffix], set()
        suffix = {
            "/credentials": "/auth-files",
            "/credentials/models": "/auth-files/models",
            "/credentials/download": "/auth-files/download",
            "/credentials/status": "/auth-files/status",
            "/credentials/fields": "/auth-files/fields",
            "/credentials/refresh": "/auth-files/refresh",
            "/oauth/auth-url": "/oauth/auth-url",
            "/oauth/callback": "/oauth-callback",
            "/oauth/status": "/get-auth-status",
            "/oauth/session": "/oauth-session",
            "/observability/usage/api-keys": "/api-key-usage",
            "/routing/cooldown/reset": "/reset-quota",
        }.get(suffix, suffix)
    elif suffix.lstrip("/") in _LEGACY_FAMILIES and method in ("GET", "PUT", "PATCH", "DELETE"):
        return "provider", {"index", "api-key", "name", "prefix"}
    if suffix == "/api-keys" and method in ("GET", "PUT", "PATCH", "DELETE"):
        return "keys", {"index", "value"}
    if suffix == "/api-key-aliases" and method == "GET":
        return "business", set()
    if suffix in ("/oauth-model-alias", "/oauth-excluded-models") and method in (
        "GET",
        "PUT",
        "PATCH",
        "DELETE",
    ):
        return "models", {"provider", "channel", "name"}
    if suffix in ("/routing/strategy", "/force-model-prefix") and method in ("GET", "PUT", "PATCH"):
        return "business", set()
    if suffix in ("/latest-version", "/server/latest-version") and method == "GET":
        return "business", set()
    if suffix == "/auth-files":
        if method == "GET":
            return "business", {
                "page",
                "page_size",
                "limit",
                "offset",
                "provider",
                "type",
                "status",
                "search",
                "q",
                "sort",
                "order",
                "name",
                "auth_index",
            }
        if method == "POST":
            return "upload", {"name"}
        if method == "DELETE":
            return "delete", {"name", "all"}
    if suffix == "/auth-files/models" and method == "GET":
        return "business", {"name", "auth_index"}
    if suffix == "/auth-files/download" and method == "GET":
        return "download", {"name"}
    if suffix == "/auth-files/status" and method == "PATCH":
        return "status", set()
    if suffix == "/auth-files/fields" and method == "PATCH":
        return "fields", set()
    if suffix == "/auth-files/refresh" and method == "POST":
        return "refresh", set()
    if suffix == "/oauth/auth-url" and method in ("GET", "POST"):
        return "oauth", {"provider", "name", "auth_id", "target_auth_id", "auth_index", "is_webui"}
    if (
        re.fullmatch(r"/(anthropic|codex|antigravity|kimi|kimi-ai|xai)-auth-url", suffix)
        and method == "GET"
    ):
        return "oauth", {"is_webui", "name", "auth_index"}
    if suffix == "/oauth-callback" and method in ("GET", "POST"):
        return "callback", {"provider", "code", "state", "error", "error_description"}
    if suffix in ("/get-auth-status", "/oauth-session") and method in ("GET", "DELETE"):
        return "business", {"state"}
    if suffix == "/api-key-usage" and method == "GET":
        return "business", {"api_key", "key", "from", "to", "limit"}
    if suffix == "/reset-quota" and method == "POST":
        return "refresh", set()
    if (
        re.fullmatch(r"/(?:routing/)?model-definitions/[A-Za-z0-9_-]{1,48}", suffix)
        and method == "GET"
    ):
        return "business", set()
    _deny()


def _query_guard(query, allowed, kind):
    if set(query) - allowed:
        _deny("Unreviewed query fields are not delegated")
    if kind == "billing" and query.get("view", ["1"]) != ["1"]:
        _deny("Unsupported Billing response view")
    for key in ("name", "auth_name"):
        for name in query.get(key, []):
            if kind in ("upload", "delete", "download") or name.lower().endswith(".json"):
                _filename(name)
            elif any(c in name for c in ("/", "\\", ":", "%", "\x00")):
                _deny("Credential paths are not delegated")
    if kind == "oauth":
        provider = (query.get("provider") or ["codex"])[0]
        if provider not in _OAUTH_PROVIDERS:
            _deny("OAuth provider requires a full administrator review")
        query["is_webui"] = ["false"]
    return query


def _read_body(handler):
    lengths = handler.headers.get_all("Content-Length", [])
    if handler.headers.get("Transfer-Encoding") or len(lengths) > 1:
        raise NativeError(400, "One fixed Content-Length required")
    if not lengths:
        return b""
    if not re.fullmatch(r"[0-9]{1,8}", lengths[0]):
        raise NativeError(400, "Invalid Content-Length")
    length = int(lengths[0])
    if length > MAX_BODY:
        raise NativeError(413, "Management upload exceeds 8 MiB")
    raw = handler.rfile.read(length)
    if len(raw) != length:
        raise NativeError(400, "Incomplete management body")
    return raw


def _multipart(raw, content_type, uploads=None):
    if (
        not content_type.isascii()
        or any(c in content_type for c in "\r\n")
        or len(content_type) > 256
    ):
        raise NativeError(400, "Invalid multipart Content-Type")
    message = BytesParser(policy=email_policy).parsebytes(
        b"Content-Type: " + content_type.encode("ascii") + b"\r\nMIME-Version: 1.0\r\n\r\n" + raw
    )
    if not message.is_multipart() or message.defects:
        raise NativeError(400, "Valid multipart upload required")
    names = []
    for part in message.iter_parts():
        filename = part.get_filename()
        if not filename or part.is_multipart():
            raise NativeError(400, "Only credential JSON file parts are permitted")
        _filename(filename)
        if filename in names or len(names) >= 100:
            raise NativeError(400, "Upload up to 100 distinct credential files")
        content = part.get_payload(decode=True)
        if content is None:
            raise NativeError(400, "Invalid credential file")
        document = _parse_json(content)
        if not isinstance(document, dict):
            raise NativeError(400, "Credential JSON object required")
        _guard_values(document, auth=True)
        names.append(filename)
    if not names:
        raise NativeError(400, "Upload one to 100 credential files")
    if uploads is not None:
        uploads.extend(names)
    return raw


def _validated_body(raw, kind, content_type, uploads=None):
    if not raw or (kind == "billing" and raw == b"null"):
        return raw
    media_type = content_type.split(";", 1)[0].strip().lower()
    if kind == "upload" and media_type == "multipart/form-data":
        return _multipart(raw, content_type, uploads)
    if media_type != "application/json":
        raise NativeError(415, "Management writes require JSON or credential multipart")
    data = _parse_json(raw)
    if kind in ("billing", "billing-balance"):

        def no_pool_fields(value):
            if isinstance(value, dict):
                if any(
                    key.lower().replace("-", "_")
                    in ("pool", "pool_id", "poolid", "pool_slug", "poolslug")
                    for key in value
                ):
                    _deny("The Billing pool is selected by the server")
                for child in value.values():
                    no_pool_fields(child)
            elif isinstance(value, list):
                for child in value:
                    no_pool_fields(child)

        no_pool_fields(data)
        return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode(
            "utf-8"
        )
    if kind == "upload":
        if not isinstance(data, dict):
            raise NativeError(400, "Credential JSON object required")
        _guard_values(data, auth=True)
    elif kind == "provider":
        _guard_values(data, provider=True)
    elif kind in ("status", "fields", "refresh", "delete", "oauth", "callback"):
        allowed = {
            "status": {"name", "auth_index", "disabled"},
            "fields": {
                "name",
                "prefix",
                "priority",
                "weight",
                "note",
                "websockets",
                "request_retry",
                "headers",
            },
            "refresh": {"name", "names", "auth_index", "auth_indexes", "all", "provider"},
            "delete": {"name", "names"},
            "oauth": {"provider", "name", "auth_id", "target_auth_id", "auth_index", "is_webui"},
            "callback": {"provider", "code", "state", "error", "redirect_url"},
        }[kind]
        if not isinstance(data, dict) or set(data) - allowed:
            _deny("Unreviewed operation fields are not delegated")
        for key in ("name", "names"):
            if key in data:
                for name in data[key] if isinstance(data[key], list) else [data[key]]:
                    _filename(name)
        if kind == "oauth":
            if data.get("provider", "codex") not in _OAUTH_PROVIDERS:
                _deny("Unreviewed OAuth provider")
            data["is_webui"] = False
        if kind != "callback":
            _guard_values(data)
    else:
        _guard_values(data)
    return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def _sanitize(value):
    if isinstance(value, dict):
        return {
            key: _sanitize(child)
            for key, child in value.items()
            if key.lower() not in _HIDDEN_RESPONSE_KEYS
            and not key.lower().endswith(("-path", "_path"))
        }
    if isinstance(value, list):
        return [_sanitize(child) for child in value]
    if isinstance(value, str) and re.search(
        r"(?:^|[\s\"'])/(?:etc|opt|root|var|home|usr|proc|sys)/", value
    ):
        return "[server detail omitted]"
    return value


def billing_plugin_list(value):
    """Only the Billing business menu is visible, without host/plugin configuration."""
    selected = []
    for item in value.get("plugins", []) if isinstance(value, dict) else []:
        if not isinstance(item, dict) or item.get("id") != "cpa-key-billing":
            continue
        row = {"id": "cpa-key-billing", "config_fields": []}
        for name in ("configured", "registered", "enabled", "effective_enabled"):
            row[name] = item.get(name) is True
        metadata = item.get("metadata") or {}
        row["metadata"] = {
            name: metadata[name]
            for name in ("name", "version")
            if isinstance(metadata.get(name), str)
        }
        row["menus"] = [
            {name: menu.get(name, "") for name in ("path", "menu", "description")}
            for menu in item.get("menus", [])
            if isinstance(menu, dict) and menu.get("path") == BILLING_UI_PATH
        ]
        selected.append(row)
    return {
        "plugins_enabled": any(item["effective_enabled"] for item in selected),
        "plugins": selected,
    }


def _billing_provider_sources(groups):
    if not isinstance(groups, dict) or (groups and _FAMILIES.isdisjoint(groups)):
        raise NativeError(503, "Current pool provider metadata is unavailable")
    result = []
    for kind, providers in groups.items():
        if kind not in _FAMILIES or providers is None:
            continue
        if not isinstance(providers, list):
            raise NativeError(503, "Current pool provider metadata is unavailable")
        for group in providers:
            if not isinstance(group, dict):
                raise NativeError(503, "Current pool provider metadata is unavailable")
            compatible = kind == "openai-compatibility"
            entries = group.get("keys")
            if compatible and (entries is None or entries == []):
                # Keyless compatible providers are credentials in their own right.
                entries = [group]
            if not isinstance(entries, list):
                raise NativeError(503, "Current pool provider metadata is unavailable")
            for entry in entries:
                if not isinstance(entry, dict):
                    raise NativeError(503, "Current pool provider metadata is unavailable")
                # A key may explicitly clear a group default. Only null inherits it.
                fields = {**group, **{k: v for k, v in entry.items() if v is not None}}
                key = str(fields.get("api-key") or "").strip()
                base = str(fields.get("base-url", fields.get("base_url")) or "").strip()
                if not compatible and not key and not base:
                    continue
                name = str(group.get("name") or "").strip()
                provider = "gemini-interactions" if kind == "interactions" else kind
                if compatible:
                    provider = name.lower() or kind
                    if provider != kind and not provider.startswith("openai-compatible-"):
                        provider = "openai-compatible-" + provider
                preview = "*" * len(key) if len(key) <= 12 else key[:6] + "\u2026" + key[-4:]
                excluded = fields.get("excluded-models") or []
                weight = fields.get("weight")
                result.append(
                    {
                        "type": kind,
                        "provider": provider,
                        "name": name,
                        "base_url": base,
                        "auth_index": str(entry.get("auth_index") or entry.get("auth-index") or ""),
                        "key_preview": preview,
                        "disabled": group.get("disabled") is True
                        or entry.get("disabled") is True
                        or any(
                            isinstance(model, str) and model.strip() == "*" for model in excluded
                        ),
                        "priority": (group if compatible else fields).get("priority") or 0,
                        "weight": max(0, weight) if type(weight) is int else 1,
                    }
                )
    return result


def guarded_billing_body(method, target, raw, *, key_source, provider_source):
    """Bind automatic metadata sync and manual balance calls to this pool's sources."""
    path = urlsplit(target).path
    if method == "GET":
        return raw
    if path.endswith(BILLING_BASE + "/auth-files/quota/reset") and raw in (b"", b"null", b"{}"):
        return raw
    data = _parse_json(raw) if raw else {}
    if not isinstance(data, dict):
        _deny("Billing JSON object required")
    if path.endswith(BILLING_BASE + "/keys/sync"):
        if set(data) - {"keys", "allow_empty"} or not isinstance(data.get("keys"), list):
            _deny("Invalid Billing key synchronization")
        persisted, native = key_source()
        if (
            not persisted
            or set(persisted) != set(native)
            or any(not isinstance(key, str) for key in data["keys"])
            or len(data["keys"]) != len(set(data["keys"]))
            or set(data["keys"]) != set(native)
        ):
            _deny("Billing synchronization requires the current pool's complete key set")
        data = {"keys": list(native), "allow_empty": False}
    elif path.endswith(BILLING_BASE + "/credentials/sync"):
        if set(data) != {"credentials"} or not isinstance(data["credentials"], list):
            _deny("Invalid Billing credential synchronization")
        sources = _billing_provider_sources(provider_source())
        if len(data["credentials"]) != len(sources) or len(sources) > 4096:
            _deny("Billing credentials differ from the current pool")
        expected_fields = {
            "ref",
            "config_ref",
            "provider",
            "key_preview",
            "disabled",
            "auth_index",
            "type",
            "name",
            "base_url",
            "priority",
            "weight",
        }
        selectors = ("auth_index", "type", "base_url", "key_preview")
        available = defaultdict(deque)
        for source in sources:
            available[tuple(source[k] for k in selectors)].append(source)
        seen = {"ref": set(), "config_ref": set()}
        rows = []
        for item in data["credentials"]:
            if not isinstance(item, dict) or set(item) - expected_fields:
                _deny("Unreviewed Billing credential metadata")
            # New Billing clients send only config_ref. Runtime refs belong to the
            # plugin. Preserve the wire format of older clients without inventing one.
            references = {k: item[k] for k in seen if k in item}
            if not references:
                _deny("Invalid Billing credential reference")
            for field, ref in references.items():
                if (
                    not isinstance(ref, str)
                    or not re.fullmatch(r"sha256:[0-9a-f]{64}", ref)
                    or ref in seen[field]
                ):
                    _deny("Invalid Billing credential reference")
                seen[field].add(ref)
            identity = tuple(item.get(k, "") for k in selectors)
            if not all(isinstance(v, str) for v in identity) or not available.get(identity):
                _deny("A Billing credential is not from the current pool")
            rows.append({**available[identity].popleft(), **references})
        data = {"credentials": rows}
    elif path.endswith("/api-call"):
        if (
            set(data) != {"auth_index", "method", "url", "header"}
            or data.get("method") != "GET"
            or data.get("header")
            != {"Authorization": "Bearer $TOKEN$", "Accept": "application/json"}
        ):
            _deny("Only the fixed provider balance read is delegated")
        if not isinstance(data["auth_index"], str) or not data["auth_index"].strip():
            _deny("Missing balance credential")
        destinations = {
            "https://" + host + port + route: host
            for host, routes in _BALANCE_PATHS.items()
            for route in routes
            for port in ("", ":443")
        }
        url = data["url"]
        if not isinstance(url, str) or url not in destinations:
            _deny("Unreviewed provider balance endpoint")
        matches = [
            source
            for source in _billing_provider_sources(provider_source())
            if source["auth_index"] == data["auth_index"]
        ]
        try:
            host = urlsplit(matches[0]["base_url"]).hostname if len(matches) == 1 else None
        except ValueError:
            host = None
        if host != destinations[url] or matches[0]["disabled"]:
            _deny("The balance credential is not from the current pool provider")
    elif path.endswith(BILLING_BASE + "/ai-providers/balance"):
        if set(data) != {"auth_index", "balance"} or not any(
            source["auth_index"] == data["auth_index"] and source["auth_index"]
            for source in _billing_provider_sources(provider_source())
        ):
            _deny("The balance snapshot is not for the current pool provider")
    else:
        _guard_values(data)
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode(
        "utf-8"
    )


_CODEX_USAGE = "https://chatgpt.com/backend-api/wham/usage"
_CODEX_SUBSCRIPTION = "https://chatgpt.com/backend-api/subscriptions?account_id="
_CODEX_RESETS = "https://chatgpt.com/backend-api/wham/rate-limit-reset-credits"
_QUOTA_WINDOW = dict.fromkeys(
    ("used_percent", "limit_window_seconds", "reset_after_seconds", "reset_at")
)
_QUOTA_RATE = {
    "allowed": None,
    "limit_reached": None,
    "primary_window": _QUOTA_WINDOW,
    "secondary_window": _QUOTA_WINDOW,
}
_QUOTA_RESETS = {
    "available_count": None,
    "applicable_available_count": None,
    "credits": [dict.fromkeys(("id", "status", "reset_type", "expires_at", "granted_at"))],
}
_QUOTA_FIELDS = {
    "usage": {
        "plan_type": None,
        "rate_limit": _QUOTA_RATE,
        "code_review_rate_limit": _QUOTA_RATE,
        "additional_rate_limits": [
            {"limit_name": None, "metered_feature": None, "rate_limit": _QUOTA_RATE}
        ],
        "credits": dict.fromkeys(("balance", "unlimited", "has_credits")),
        "rate_limit_reset_credits": _QUOTA_RESETS,
    },
    "subscription": {"active_until": None},
    "resets": _QUOTA_RESETS,
}


def _quota_account_id(credential):
    sources = [
        item
        for item in (credential, credential.get("metadata"), credential.get("attributes"))
        if isinstance(item, dict)
    ]
    claims = []
    for source in sources:
        token = source.get("id_token")
        if isinstance(token, str) and len(token) <= 32768 and token.count(".") == 2:
            part = token.split(".")[1]
            try:
                token = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
            except (ValueError, UnicodeError, RecursionError):
                token = None
        if isinstance(token, dict):
            claims.append(token)
    for item in sources + claims:
        value = item.get("chatgpt_account_id") or item.get("chatgptAccountId")
        if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value):
            return value
    return None


def _codex_quota_body(raw, content_type, pool_credentials):
    if content_type.split(";", 1)[0].strip().lower() != "application/json":
        raise NativeError(415, "Quota queries require JSON")
    if len(raw) > 4096:
        raise NativeError(413, "Quota query too large")
    data = _parse_json(raw)
    if (
        not isinstance(data, dict)
        or set(data) != {"authIndex", "method", "url", "header"}
        or data["method"] != "GET"
        or not isinstance(data["url"], str)
    ):
        _deny("Only read-only Codex quota queries are available here")
    index, url = data["authIndex"], data["url"]
    if not isinstance(index, str) or not re.fullmatch(r"[a-f0-9]{16}", index):
        _deny("Select a Codex credential from the current pool")
    requested_account = None
    if url == _CODEX_USAGE:
        query = "usage"
    elif url == _CODEX_RESETS:
        query = "resets"
    elif url.startswith(_CODEX_SUBSCRIPTION) and re.fullmatch(
        r"[A-Za-z0-9_-]{1,128}", url[len(_CODEX_SUBSCRIPTION) :]
    ):
        query, requested_account = "subscription", url[len(_CODEX_SUBSCRIPTION) :]
    else:
        _deny("Only read-only Codex quota queries are available here")
    fixed = {"Authorization": "Bearer $TOKEN$", "Content-Type": "application/json"}
    if query == "resets":
        fixed.update(
            {"Accept": "application/json", "OpenAI-Beta": "codex-1", "Originator": "Codex Desktop"}
        )
    headers = data["header"]
    if (
        not isinstance(headers, dict)
        or set(headers) - fixed.keys() - {"User-Agent", "Chatgpt-Account-Id"}
        or any(headers.get(key) != value for key, value in fixed.items())
    ):
        _deny("Invalid Codex quota headers")
    agent = headers.get("User-Agent")
    if not isinstance(agent, str) or not re.fullmatch(
        r"codex-tui/[0-9A-Za-z.+-]{1,32}(?: [A-Za-z0-9 ()./;_+-]{1,180})?", agent
    ):
        _deny("Invalid Codex quota client")
    credentials = pool_credentials(index)
    matches = [
        row for row in credentials if isinstance(row, dict) and row.get("auth_index") == index
    ]
    if len(matches) != 1:
        _deny("Select a Codex credential from the current pool")
    row = matches[0]
    if (
        (row.get("provider") or row.get("type")) != "codex"
        or row.get("type", "codex") != "codex"
        or row.get("account_type") != "oauth"
        or row.get("disabled")
        or row.get("runtime_only")
    ):
        _deny("Select an active Codex OAuth credential from the current pool")
    account = _quota_account_id(row)
    if (
        requested_account is not None
        and requested_account != account
        or "Chatgpt-Account-Id" in headers
        and headers["Chatgpt-Account-Id"] != account
    ):
        _deny("The quota account does not match the selected credential")
    fixed["User-Agent"] = agent
    if account:
        fixed["Chatgpt-Account-Id"] = account
    target = _CODEX_SUBSCRIPTION + account if query == "subscription" else url
    body = {"authIndex": index, "method": "GET", "url": target, "header": fixed}
    return query, json.dumps(body, separators=(",", ":")).encode()


def _quota_fields(value, fields):
    if isinstance(fields, list):
        return (
            [_quota_fields(item, fields[0]) for item in value if isinstance(item, dict)]
            if isinstance(value, list)
            else []
        )
    if fields is None:
        return value if isinstance(value, (bool, int, float, str)) else None
    if not isinstance(value, dict):
        return None
    result = {}
    for key, child in fields.items():
        parts = key.split("_")
        camel = parts[0] + "".join(word.capitalize() for word in parts[1:])
        if key in value or camel in value:
            result[key] = _quota_fields(value.get(key, value.get(camel)), child)
    return result


# Billing expects a JSON *string* in body. Do not relay third-party headers,
# identity fields or raw error pages to a delegated administrator.
_BALANCE_FIELDS = {
    "balance": None,
    "type": None,
    "is_available": None,
    "balance_infos": [
        dict.fromkeys(("currency", "total_balance", "granted_balance", "topped_up_balance"))
    ],
    "data": dict.fromkeys(
        (
            "total_credits",
            "total_usage",
            "limit",
            "limit_remaining",
            "available_balance",
            "cash_balance",
            "voucher_balance",
            "balance",
            "totalBalance",
            "chargeBalance",
        )
    ),
}


def _balance_result(raw):
    try:
        envelope = _parse_json(raw)
        status = envelope["status_code"]
        if type(status) is not int or not 200 <= status < 600:
            raise ValueError
        fields = {}
        if status < 300:
            payload = envelope["body"]
            if isinstance(payload, str):
                payload = _parse_json(payload.encode())
            if not isinstance(payload, dict):
                raise ValueError
            fields = _quota_fields(payload, _BALANCE_FIELDS)
        return {"status_code": status, "header": {}, "body": json.dumps(fields, allow_nan=False)}
    except (NativeError, TypeError, KeyError, ValueError):
        raise NativeError(502, "Invalid provider balance response") from None


def _codex_quota_result(raw, kind):
    try:
        envelope = _parse_json(raw)
        status = envelope["status_code"]
        if type(status) is not int or not 200 <= status < 600:
            raise ValueError
        if 200 <= status < 300:
            payload = envelope["body"]
            if isinstance(payload, str):
                payload = _parse_json(payload.encode())
            if not isinstance(payload, dict):
                raise ValueError
            body = _quota_fields(payload, _QUOTA_FIELDS[kind])
            if not body and kind != "subscription":
                raise ValueError
        else:
            body = {"error": "Codex quota service returned HTTP " + str(status)}
        return {"status_code": status, "header": {}, "body": body}
    except (NativeError, TypeError, KeyError, ValueError):
        raise NativeError(502, "Invalid Codex quota response") from None


def _config_view(document, version):
    if not isinstance(document, dict):
        raise NativeError(502, "Invalid pool configuration response")
    if version == "v8":
        result = {key: document[key] for key in ("config-version", "api-keys") if key in document}
        for root, fields in (
            ("access", ("api-keys",)),
            ("routing", ("strategy", "force-model-prefix")),
            ("oauth", ("model-alias", "excluded-models")),
        ):
            if isinstance(document.get(root), dict):
                result[root] = {key: document[root][key] for key in fields if key in document[root]}
        return _sanitize(result)
    allowed = _LEGACY_FAMILIES | {
        "api-keys",
        "oauth-model-alias",
        "oauth-excluded-models",
        "routing",
        "force-model-prefix",
    }
    return _sanitize({key: document[key] for key in allowed if key in document})


def _v8_target(method, target):
    path, delimiter, query = target.partition("?")
    return _V8_TARGETS.get((method, path), path) + delimiter + query


def _forward(method, target, body, content_type, upstream_secret, headers, *, upstream_port):
    target = _v8_target(method, target)
    send = partial(
        _exchange,
        method,
        target,
        body,
        content_type,
        upstream_secret,
        headers,
        upstream_port=upstream_port,
    )
    if method == "PATCH" and urlsplit(target).path == "/v8/management/credentials/status":
        from . import codex_quota_guard

        return codex_quota_guard.manual_status(upstream_port, body, send)
    return send()


def _exchange(
    method,
    target,
    body,
    content_type,
    upstream_secret,
    headers,
    *,
    upstream_port,
    short=False,
    before_send=None,
):
    from .upstream import gate, PausedConnection

    try:
        with gate.attempt("cpa", upstream_port, timeout=1 if short else -1) as complete:
            if before_send is not None:
                before_send()
            return _send_local_request(
                method,
                target,
                body,
                content_type,
                upstream_secret,
                headers,
                upstream_port=upstream_port,
                report=complete,
                **({"timeout": 4} if short else {}),
            )
    except PausedConnection:
        raise NativeError(503, "请核对本池管理认证或等待限流解除") from None


def _send_local_request(
    method,
    target,
    body,
    content_type,
    upstream_secret,
    headers,
    *,
    upstream_port,
    report,
    timeout=45,
):
    # The network destination is constant; redirects and env HTTP proxies are
    # intentionally unsupported. The selected pool supplies the management secret.
    from . import peer_policy

    if not any(upstream_port == pool["port"] for pool in peer_policy.POOLS.values()):
        _deny("Invalid pool backend")
    connection = http.client.HTTPConnection("127.0.0.1", upstream_port, timeout=timeout)
    try:
        outgoing = {
            "Authorization": "Bearer " + upstream_secret,
            "Accept": "application/json",
            "Connection": "close",
            "Content-Type": content_type or "application/json",
        }
        if headers.get("If-Match"):
            outgoing["If-Match"] = headers["If-Match"]
        # Only internal Deck commands construct these scoped routes.
        # Native browser requests must never supply a generation or digest.
        if (method, urlsplit(target).path) in {
            ("GET", SCOPED_BILLING + "/credentials/test-model"),
            ("POST", SCOPED_BILLING + "/credentials/test"),
            ("GET", SCOPED_BILLING + "/events"),
        }:
            generation = headers.get("X-CPA-Plugin-Generation", "")
            digest = headers.get("X-CPA-Plugin-SHA256", "")
            if not re.fullmatch(r"[1-9][0-9]{0,19}", generation) or int(generation) >= 2**64:
                raise NativeError(409, "Missing plugin generation")
            outgoing["X-CPA-Plugin-Generation"] = generation
            if digest:
                if not re.fullmatch(r"[a-fA-F0-9]{64}", digest):
                    raise NativeError(409, "Invalid plugin digest")
                outgoing["X-CPA-Plugin-SHA256"] = digest
        if method == "POST" and urlsplit(target).path.endswith(
            BILLING_BASE + "/auth-files/quota/reset"
        ):
            reset_id = headers.get("X-Quota-Reset-ID", "")
            if not re.fullmatch(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", reset_id):
                raise NativeError(400, "Missing quota reset request ID")
            outgoing["X-Quota-Reset-ID"] = reset_id
        connection.request(method, target, body=body if body else None, headers=outgoing)
        response = connection.getresponse()
        # A refused credential or a throttle still counts if the body is truncated.
        # Keep case-insensitive HTTP header lookup for Retry-After.
        report(response.status, response.headers)
        raw = read_reply(response, MAX_RESPONSE)
        if len(raw) > MAX_RESPONSE:
            raise NativeError(502, "Pool management response is too large")
        if len(response.headers.get_all("ETag", [])) > 1:
            raise NativeError(502, "Ambiguous configuration version")
        return response.status, dict(response.getheaders()), raw
    except (OSError, http.client.HTTPException):
        raise NativeError(502, "Pool management is temporarily unavailable") from None
    finally:
        connection.close()


def _missing_config_field(raw):
    if len(raw) > 256:
        return False
    try:
        return _parse_json(raw) == {"error": "not_found"}
    except NativeError:
        return False


def _panel_write_body(handler, kind, suffix, raw, content_type):
    full = handler._access_role() == "full-admin"
    if kind == "panel-patch":
        if content_type.split(";", 1)[0].strip().lower() != "application/json":
            raise NativeError(415, "Configuration edits require JSON")
        try:
            patch = _parse_json(raw)
            panel_config.check_patch(patch, full)
        except PermissionError as error:
            _deny(str(error))
        except ValueError as error:
            raise NativeError(400, str(error)) from None
    elif not panel_config.permitted(panel_config.BY_PATH[suffix[8:].replace("/", ".")][0], full):
        _deny("此配置项仅支持查看或需要全局管理员")
    elif raw:
        raise NativeError(400, "DELETE configuration bodies are not permitted")
    tags = handler.headers.get_all("If-Match", [])
    if len(tags) != 1 or not re.fullmatch(r'"[a-f0-9]{64}"', tags[0]):
        raise NativeError(428, "请重新加载当前池的配置，再保存修改")
    return json.dumps(patch, allow_nan=False).encode("utf-8") if kind == "panel-patch" else b""


# The current portal uses the unmodified CPAMC interface. The older delegated
# guarded adapter below retains its original projection and validation.
_POOL_CONFIG = {
    "routing": None,
    "requests": {"streaming", "nonstream-keepalive-interval", "payload"},
    "access": {"api-keys"},
    "oauth": {"model-alias", "excluded-models"},
    "credentials": {"concurrency", "in-flight"},
    "api-keys": _FAMILIES,
    "observability": {"logs", "usage"},
}


def _same_setting(a, b):
    # Python equality alone equates False and 0, including inside a provider group.
    return json.dumps(a, sort_keys=True, allow_nan=False) == json.dumps(
        b, sort_keys=True, allow_nan=False
    )


def _check_provider_list(family, before, after):
    # CPAMC replaces the whole family, including owner-managed neighbors. An
    # exception for an unchanged row never grants permission to copy or move it.
    before = [] if before is None else before
    after = [] if after is None else after
    if not isinstance(before, list) or not isinstance(after, list) or len(after) > 4096:
        _deny("A provider family must be a list")
    for i in range(max(len(before), len(after))):
        old = before[i] if i < len(before) else None
        new = after[i] if i < len(after) else None
        if i < len(before) and i < len(after) and _same_setting(old, new):
            continue
        for row in before[i : i + 1] + after[i : i + 1]:
            if not isinstance(row, dict):
                _deny("Invalid provider group")
            if family == "openai-compatibility" and "support-prompt-cache-key" in row:
                if type(row["support-prompt-cache-key"]) is not bool:
                    _deny("The prompt cache key option must be boolean")
                row = row.copy()
                del row["support-prompt-cache-key"]
            _guard_values(row, provider=True)


def _provider_snapshot(handler, forward):
    status, headers, raw = forward("GET", "/v8/management/config", b"")
    if status != 200:
        raise NativeError(503, "Current pool configuration unavailable")
    tag = response_etag(headers)
    supplied = handler.headers.get_all("If-Match", [])
    if not re.fullmatch(r'"[0-9a-f]{64}"', tag or "") or supplied and supplied != [tag]:
        raise NativeError(412, "配置已更新，请重新加载后再保存")
    snapshot = _parse_json(raw)
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("api-keys", {}), dict):
        raise NativeError(503, "Invalid pool provider configuration")
    # Older panels omit If-Match. Bind the validated comparison to the same
    # snapshot even then, so CPA refuses a concurrent change before writing.
    return snapshot, {"If-Match": tag}


def _check_provider_bindings(previous, changes):
    try:
        existing = provider_checks.bindings(previous)
        for token, targets in provider_checks.bindings(changes).items():
            if token in existing and not targets <= existing[token]:
                _deny("Cannot move an existing credential to another destination")
    except (ValueError, TypeError):
        _deny("Invalid provider configuration")


def _check_pool_changes(
    patch, before=None, *, granted=permissions.MANAGED, replace_groups=False, append_only=False
):
    if not isinstance(patch, dict):
        _deny("本池配置必须按分组提交")
    for section, changes in patch.items():
        if not set(_section_rights(section)).issubset(granted):
            _deny("Configuration section not delegated")
        if section not in _POOL_CONFIG or not isinstance(changes, dict) or not changes:
            _deny("涉及主机文件、管理入口或插件的设置需要全局管理员")
        allowed = _POOL_CONFIG[section]
        if section == "api-keys" and before is not None:
            previous = before.get(section) or {}
            if not isinstance(previous, dict):
                _deny("Invalid provider configuration")
            if replace_groups:
                changes = {**dict.fromkeys(previous), **changes}
            _check_provider_bindings(previous, changes)
        for key, value in changes.items():
            if not re.fullmatch(r"[a-z][a-z0-9-]*", key) or (
                allowed is not None and key not in allowed
            ):
                _deny("此配置会影响服务器或其他号池，需要全局管理员")
            if section == "observability" and key == "logs":
                if not isinstance(value, dict) or set(value) - {
                    "debug",
                    "logging-to-file",
                    "logs-max-total-size-mb",
                    "error-logs-max-files",
                    "request-log",
                    "request-log-sample-rate",
                }:
                    _deny("日志路径仅限全局管理员")
            if section == "api-keys" and before is not None:
                _check_provider_list(key, previous.get(key), value)
                if append_only and previous.get(key):
                    old = previous[key]
                    if not isinstance(value, list) or not _same_setting(old, value[: len(old)]):
                        raise NativeError(412, "配置已更新，请重新加载后再保存")
            else:
                _guard_values(value, provider=section == "api-keys")


def _pool_source(raw, current, granted=permissions.MANAGED):
    # Parse a single, unambiguous document. Re-encode validated values so the
    # Go loader never receives aliases, merge keys, tags or duplicate mappings.
    import yaml

    class Unique(yaml.SafeLoader):
        def compose_node(self, parent, index):
            if self.check_event(yaml.AliasEvent) or self.peek_event().tag:
                raise ValueError()
            return super().compose_node(parent, index)

        def construct_mapping(self, node, deep=False):
            obj = super().construct_mapping(node, deep=deep)
            if len(obj) != len(node.value) or not all(isinstance(k, str) for k in obj):
                raise ValueError()
            return obj

    try:
        before, after = (yaml.load(data, Loader=Unique) for data in (current, raw))
        if not isinstance(before, dict) or not isinstance(after, dict):
            raise ValueError()

        for group in before.keys() | after.keys():
            if group in before and group in after and _same_setting(before[group], after[group]):
                continue
            a, b = before.get(group, {}), after.get(group, {})
            if not isinstance(a, dict) or not isinstance(b, dict):
                _deny("服务与插件配置需要全局管理员")
            delta = {
                k: b.get(k)
                for k in a.keys() | b.keys()
                if k not in b or k not in a or not _same_setting(a[k], b[k])
            }
            _check_pool_changes({group: delta}, before, granted=granted)
        return yaml.safe_dump(after, sort_keys=False, allow_unicode=True).encode()
    except (ValueError, TypeError, RecursionError, yaml.YAMLError):
        raise NativeError(400, "请检查 YAML 格式，不能使用重复键、引用或自定义标签") from None


def portal_request(handler, secret, cfg):
    """Return False to use the guarded provider, OAuth, quota or Billing adapter."""
    _authenticate(handler)
    if not isinstance(secret, str) or not secret or any(ch in secret for ch in "\r\n\x00"):
        raise NativeError(503, "Pool management unavailable")
    version, suffix, query = _parse_target(handler.path)
    if not re.fullmatch(r"(?:/[a-zA-Z0-9_@.+-]+)+/?", suffix) or "." in suffix.split("/"):
        _deny("Invalid native API path")
    method = handler.command.upper()
    full = handler._access_role() == "full-admin"
    granted = _grant(handler)
    if not full:
        if version != "v8":
            return False
        if any(
            k.lower().replace("-", "_") in {"pool", "pool_id", "pool_slug", "poolid", "poolslug"}
            for k in query
        ):
            _deny("Only the authorized pool may be selected")
        read = method == "GET" and (
            suffix
            in (
                "/config",
                "/config.yaml",
                "/plugins",
                "/plugins/store",
                "/observability/logs",
                "/observability/logs/errors",
                "/observability/usage/api-keys",
                "/server/latest-version",
            )
            or suffix.startswith("/config/")
            or re.fullmatch(r"/observability/logs/(?:errors|requests)/[A-Za-z0-9_.-]+", suffix)
        )
        write = (
            method == "PATCH"
            and suffix == "/config"
            or method == "PUT"
            and suffix == "/config.yaml"
            or method in ("PUT", "DELETE")
            and suffix.startswith("/config/")
            or method == "POST"
            and suffix == "/models/refresh"
            or method == "DELETE"
            and suffix == "/observability/logs"
        )
        if method == "GET" and suffix in (
            "/credentials",
            "/credentials/download",
            "/credentials/models",
        ):
            kind, allowed = _route(version, suffix, method)
            _query_guard(query, allowed, kind)
            read = True
        if not (read or write):
            return False
        if suffix == "/config/":
            _deny("Use the canonical configuration path")
        if suffix == "/config.yaml":
            _grant(handler, "settings", "providers", "keyView")
        elif suffix.startswith("/observability/logs"):
            if method == "DELETE":
                _grant(handler, "deleteLogs")
            else:
                # CPA request logs can include both sets of unredacted keys.
                _grant(handler, "viewLogs", "providers", "keyView")
        elif method == "GET" and suffix.startswith("/config/"):
            section = suffix.split("/")[2]
            if section == "access":
                _grant(handler, "keyView")
            elif section == "api-keys":
                _grant(handler, "providers")
            elif section not in ("routing", "oauth", "requests", "credentials", "observability"):
                _grant(handler, "settings")
        elif suffix == "/credentials/download":
            _grant(handler, "exportAccounts")
        elif suffix == "/models/refresh":
            _grant(handler, "models")
        elif suffix == "/observability/usage/api-keys":
            _grant(handler, "keyView")
        if write and query:
            _deny("Configuration writes cannot override the target")
        for key in query:
            if key.casefold() in {"path", "file", "filename", "url", "dir", "directory"}:
                _deny("File and URL overrides are forbidden")
    body = _read_body(handler)
    if method == "GET" and body:
        raise NativeError(400, "Unexpected GET body")
    content_type = handler.headers.get("Content-Type", "application/json")
    if len(content_type) > 512 or any(c in content_type for c in "\r\n\x00"):
        _deny("Invalid media type")

    request_headers = handler.headers

    def forward(verb, target, data):
        if (
            not handler._can_admin_pool(cfg["slug"])
            or full
            and handler._access_role() != "full-admin"
        ):
            _deny("Access revoked")
        return _forward(
            verb, target, data, content_type, secret, request_headers, upstream_port=cfg["port"]
        )

    if not full and method != "GET":
        if suffix == "/config.yaml":
            status, headers, current = forward("GET", handler.path, b"")
            etag = response_etag(headers)
            if status != 200 or not etag or handler.headers.get_all("If-Match", []) != [etag]:
                raise NativeError(412, "配置已更新，请重新加载后再保存")
            body = _pool_source(body, current, granted)
            content_type = "application/yaml"
        elif suffix == "/config" or suffix.startswith("/config/"):
            parsed = patch = None if method == "DELETE" else _parse_json(body)
            for part in reversed(suffix.split("/")[2:]):
                if not re.fullmatch("[a-z][a-z0-9-]*", part):
                    _deny("Invalid configuration path")
                patch = {part: patch}
            before = None
            if isinstance(patch, dict) and "api-keys" in patch:
                _grant(handler, "providers")
                before, request_headers = _provider_snapshot(handler, forward)
            _check_pool_changes(
                patch,
                before,
                granted=granted,
                replace_groups=suffix == "/config/api-keys",
                append_only=not handler.headers.get_all("If-Match", []),
            )
            if method == "DELETE" and body:
                _deny("DELETE cannot carry a body")
            if method != "DELETE":
                body = json.dumps(parsed, allow_nan=False).encode()
                content_type = "application/json"
        elif body not in (b"", b"{}", b"null"):
            _deny("Unexpected request body")
    status, headers, raw = forward(method, handler.path, body)
    if not handler._can_admin_pool(cfg["slug"]) or full and handler._access_role() != "full-admin":
        _deny("Access revoked")
    if 300 <= status < 400:
        raise NativeError(502, "Management redirects are not permitted")
    if secret.encode() in raw:
        raise NativeError(502, "上游响应包含管理凭据，已拦截")
    if (
        not full
        and status == 200
        and suffix == "/config"
        and raw.strip()
        and ("providers" not in granted or "keyView" not in granted)
    ):
        # The panel starts by fetching the shared document, even for OAuth.
        raw = json.dumps(_config_for_grant(_parse_json(raw), version, granted)).encode()
    if method == "GET" and suffix == "/plugins" and status == 200:
        # CPAMC places the menu URL directly into an iframe, outside the fetch/XHR bridge.
        listing = _parse_json(raw)
        for plugin in listing.get("plugins", []):
            for menu in plugin.get("menus") or []:
                if plugin.get("id") == "cpa-key-billing" and menu.get("path") == BILLING_UI_PATH:
                    menu["path"] = "/pool-native/" + cfg["slug"] + BILLING_UI_PATH
        raw = json.dumps(listing, ensure_ascii=False, separators=(",", ":")).encode()
    fields = {k.lower(): v for k, v in headers.items()}
    media = fields.get("content-type", "application/json").split(";")[0].strip().lower()
    if media not in (
        "application/json",
        "text/plain",
        "application/yaml",
        "text/yaml",
        "application/octet-stream",
    ):
        media = "application/octet-stream"
    handler.send_response(status)
    handler.send_header("Content-Type", media)
    handler.send_header("Cache-Control", "private, no-store")
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("Content-Security-Policy", "default-src 'none'; sandbox")
    for name in (
        "ETag",
        "X-CPA-Version",
        "X-CPA-Build-Date",
        "X-CPA-Commit",
        "X-CPA-Server-Id",
        "X-CPA-Support-Plugin",
        "Content-Disposition",
    ):
        value = fields.get(name.lower())
        if value and re.fullmatch(r"[\x20-\x7e]{1,512}", value):
            handler.send_header(name, value)
    handler.send_header("Content-Length", str(len(raw)))
    handler.end_headers()
    handler.wfile.write(raw)
    return True


def _provider_check(handler, secret, call, content_type, transport, preflight):
    if content_type.split(";", 1)[0].strip().lower() != "application/json":
        _deny("Provider checks require JSON")
    try:
        kind, key, request = provider_checks.prepare(call, secret, _parse_json)
    except provider_checks.UnsupportedEndpoint:
        _deny("Deck does not support this provider check endpoint. No request was sent.")
    except (ValueError, TypeError):
        _deny("Use an entered provider key and the panel's standard check. No request was sent.")
    required = "models" if kind.endswith("models") else "test"
    identity = _require_role(handler)

    def authorize():
        if identity != _require_role(handler):
            _deny("Pool access changed")
        _grant(handler, required)
        if preflight:
            preflight()

    authorize()
    _provider_url(request["url"])
    status, _, raw = transport(
        "GET", "/v8/management/config", b"", "application/json", secret, handler.headers
    )
    config = _parse_json(raw) if status == 200 else None
    if not isinstance(config, dict):
        raise NativeError(503, "Current pool configuration unavailable")
    try:
        provider_checks.check_origin(config, request["url"], key)
    except (ValueError, TypeError):
        _deny("Direct checks are unavailable for this credential, proxy or destination")
    try:
        envelope = provider_checks.exchange(request, authorize)
    except BlockingIOError:
        raise NativeError(429, "Provider checks busy") from None
    except (OSError, ValueError, http.client.HTTPException):
        raise NativeError(502, "Provider check unavailable") from None
    authorize()
    try:
        return provider_checks.result(kind, envelope, (key, secret), _parse_json)
    except (ValueError, TypeError, NativeError):
        message = (
            "Invalid provider model list"
            if kind.endswith("models")
            else "Provider reached, but the test did not confirm a reply. Usage may have been billed."
        )
        raise NativeError(502, message) from None


def proxy_request(handler, upstream_secret, *, transport=None, preflight=None):
    """Handle an exact native management prefix; raise NativeError on refusal.

    Root integration must route GET/POST/PUT/PATCH/DELETE through this function.
    Calls before reading the body establish both the network and pool roles.
    """
    from . import codex_quota_guard

    if not handler.path.startswith(("/v0/management/", "/v8/management/")):
        return False
    _require_role(handler)
    version, suffix, query = _parse_target(handler.path)
    method = handler.command.upper()
    kind, allowed = _route(version, suffix, method)
    _authenticate(handler)
    query = _query_guard(query, allowed, kind)
    raw = _read_body(handler)
    if method == "GET" and raw:
        raise NativeError(400, "GET management bodies are not permitted")
    content_type = handler.headers.get("Content-Type", "application/json")
    if (
        not isinstance(upstream_secret, str)
        or not upstream_secret
        or any(c in upstream_secret for c in "\r\n\x00")
    ):
        raise NativeError(503, "Pool management unavailable")
    if transport is None:
        transport = partial(_forward, upstream_port=handler._native_context()["port"])
    quota_kind = None
    uploads = []
    if kind == "codex-quota" and len(raw) <= 4096:
        # Billing and CPAMC share the v8 endpoint, with distinct credential fields.
        data = _parse_json(raw)
        if isinstance(data, dict) and "auth_index" in data:
            kind = "billing-balance"
        elif isinstance(data, dict) and "authIndex" not in data:
            result = _provider_check(
                handler, upstream_secret, data, content_type, transport, preflight
            )
            return _send_result(handler, 200, {}, json.dumps(result).encode())
    granted = _grant(handler, *_required(kind, suffix, method))
    if kind == "billing-balance":
        if len(raw) > 4096:
            raise NativeError(413, "Balance query too large")

        def providers():
            status, _, groups = transport(
                "GET",
                "/v8/management/config/api-keys",
                b"",
                "application/json",
                upstream_secret,
                handler.headers,
            )
            if status != 200:
                raise NativeError(503, "Current pool provider metadata unavailable")
            return _parse_json(groups)

        body = guarded_billing_body(
            method,
            API_CALL,
            _validated_body(raw, kind, content_type, uploads),
            key_source=None,
            provider_source=providers,
        )
    elif kind == "codex-quota":

        def pool_credentials(index):
            target = "/v8/management/credentials?" + urlencode({"auth_index": index})
            status, _, listing = transport(
                "GET", target, b"", "application/json", upstream_secret, handler.headers
            )
            if status != 200:
                raise NativeError(503, "Current pool credential list unavailable")
            try:
                rows = _parse_json(listing)["files"]
                if isinstance(rows, list):
                    return rows
            except (NativeError, KeyError, TypeError):
                pass
            raise NativeError(502, "Invalid pool credential list")

        quota_kind, body = _codex_quota_body(raw, content_type, pool_credentials)
    elif kind in ("panel-patch", "panel-delete"):
        body = _panel_write_body(handler, kind, suffix, raw, content_type)
    else:
        body = _validated_body(raw, kind, content_type, uploads)
    if kind == "upload" and content_type.split(";", 1)[0].lower() != "multipart/form-data":
        if not query.get("name"):
            raise NativeError(400, "Credential file name required")
    if kind == "billing":
        target_path = "/v0/management" + suffix
    elif kind == "billing-list":
        target_path = PLUGINS
    elif kind == "billing-balance":
        target_path = API_CALL
    else:
        upstream_suffix = "/config" if kind == "panel-view" else suffix
        target_path = _v8_target(method, "/" + version + "/management" + upstream_suffix)
    target = target_path + (
        "?" + urlencode([(k, v) for k, values in query.items() for v in values]) if query else ""
    )
    edit = contextlib.nullcontext()
    if (
        # Both administrator roles may change status. _forward serializes a manual
        # status write with the guard and releases only the acknowledged target.
        (
            kind in ("fields", "upload", "delete", "refresh", "oauth")
            or (kind == "status" and "guard" not in granted)
        )
        and suffix not in ("/routing/cooldown/reset", "/reset-quota")
        and handler._access_role() != "full-admin"
    ):
        context = handler._native_context()
        if not context:
            _deny("Pool administrator access required")
        fields = _parse_json(body) if body and not uploads else {}
        targets = list(uploads)
        for key in ("name", "names", "auth_index", "auth_indexes", "auth_id", "target_auth_id"):
            targets.extend(query.get(key, []))
            value = fields.get(key)
            if value:
                targets.extend(value if isinstance(value, list) else [value])
        if kind == "oauth" and targets:
            _grant(handler, "accounts")
        if kind != "oauth" or targets:
            edit = codex_quota_guard.delegated_edit(
                {"id": str(context["port"]), "slug": context["slug"]},
                targets,
                all_files=bool(fields.get("all"))
                or any(v.lower() in ("true", "1") for v in query.get("all", [])),
            )
    try:
        with edit:
            _grant(handler, *_required(kind, suffix, method))
            status, response_headers, response_body = transport(
                method, target, body, content_type, upstream_secret, handler.headers
            )
    except codex_quota_guard.ProtectedAccount as exc:
        _deny(str(exc))
    _grant(handler, *_required(kind, suffix, method))
    response_type = "application/json; charset=utf-8"
    panel_policy = None
    if not 200 <= status < 300:
        if status == 304:
            status = 502
        result = {"error": "Pool management operation failed", "upstreamStatus": status}
        if status == 412:
            result["error"] = "配置已更新，请重新加载后再保存"
        if (
            status == 404
            and method == "GET"
            and kind == "models"
            and version == "v8"
            and suffix in ("/config/oauth/excluded-models", "/config/oauth/model-alias")
            and _missing_config_field(response_body)
        ):
            result = {"error": "not_found"}
    elif kind == "billing-balance":
        result = _balance_result(response_body)
    elif kind == "codex-quota":
        result = _codex_quota_result(response_body, quota_kind)
    elif kind == "panel-view":
        try:
            encoded, panel_policy = panel_config.render(
                _parse_json(response_body), handler._access_role() == "full-admin"
            )
        except ValueError:
            raise NativeError(502, "Invalid pool configuration response") from None
        response_type = "application/yaml; charset=utf-8"
    else:
        result = _parse_json(response_body) if response_body.strip() else {}
        result = (
            billing_plugin_list(result)
            if kind == "billing-list"
            else _config_for_grant(_config_view(result, version), version, granted)
            if kind == "config"
            else _sanitize(result)
        )
    if panel_policy is None:
        encoded = json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return _send_result(handler, status, response_headers, encoded, response_type, panel_policy)


def _send_result(
    handler,
    status,
    response_headers,
    encoded,
    response_type="application/json; charset=utf-8",
    panel_policy=None,
):
    handler.send_response(status)
    handler.send_header("Content-Type", response_type)
    if panel_policy is not None:
        handler.send_header("X-Ops-Config-Policy", panel_policy)
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Content-Type-Options", "nosniff")
    source_headers = {k.lower(): v for k, v in response_headers.items()}
    for name, pattern in (
        ("ETag", r'"[A-Za-z0-9_-]{1,128}"'),
        ("X-CPA-Version", r"v?[0-9]+(?:\.[0-9]+){2}(?:[-+][0-9A-Za-z.+-]{1,60})?"),
        (
            "X-CPA-Build-Date",
            r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})",
        ),
    ):
        value = source_headers.get(name.lower())
        if isinstance(value, str) and len(value) <= 130 and re.fullmatch(pattern, value):
            handler.send_header(name, value)
    handler.send_header("Content-Length", str(len(encoded)))
    handler.end_headers()
    handler.wfile.write(encoded)
    return True
