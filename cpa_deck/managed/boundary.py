"""Separate anonymous, maintenance and Access requests before dispatching routes."""

import re
from contextvars import ContextVar
from urllib.parse import urlsplit

from . import workspace
from .settings import current

request_actor = ContextVar("deck_actor", default=None)
PORTAL_ENTRY = "/portal-home"
PORTAL_NAVIGATION = (PORTAL_ENTRY, "/portal-entry", "/portal-authorize")


def landing_page(path, query, owner, slugs):
    """The installed gateway selects the root handler. A bookmark never selects a pool."""
    if not slugs:
        return None
    suffix = "?" + query if query in ("lang=en", "lang=zh") else ""
    if path == "/portal-entry":
        # A gateway installed before the pages migration has no new routes.
        if owner:
            return "/ops/" + suffix
        return "/ops/pools/" + suffix + ("#enter" if len(slugs) == 1 else "")
    if path == PORTAL_ENTRY:
        if owner:
            return "/admin/" + suffix
        if len(slugs) == 1:
            return f"/pools/{slugs[0]}/" + suffix
        return "/pools/" + suffix
    return None


# A write must be explicitly named here and enabled in the operator's configuration.
WRITES = {
    "members/update": "members",
    "members/delete": "members",
    "members/link": "members",
    "keys/rotate": "keys",
    "keys/template": "billing",
    "admins": "administrators",
    "keys/create": "keys",
    "keys/reveal": "keys",
    "upstream": "native_write",
    "keys/delete": "keys",
    "keys/limits": "billing",
    "quota/refresh": "quota_refresh",
    "quota/guard": "quota_guard",
    "quota/reset": "banked_reset",
    "codex/connect": "native_write",
    "maintenance": "maintenance",
    "diagnostics": "diagnostics",
    "pools": "lifecycle",
    "profile": "lifecycle",
    "action": "actions",
}


def maintenance_status(status):
    """Do not return configuration, member data, addresses, events or upstream responses."""

    def row(item):
        return {
            "id": str(item["id"]),
            "ok": item.get("ok") is True,
            "configCounts": {"ok": (item.get("configCounts") or {}).get("ok") is True},
            "quotaSummary": {
                "sourceAvailable": (item.get("quotaSummary") or {}).get("sourceAvailable") is True
            },
            "keyUsage": {"available": (item.get("keyUsage") or {}).get("available") is True},
            "checks": [
                {
                    "key": str(check["key"]),
                    "required": check.get("required", True) is True,
                    "ok": check.get("ok") is True,
                }
                for check in item.get("checks") or ()
                if isinstance(check, dict)
                and re.fullmatch("[a-zA-Z0-9_-]{1,48}", str(check.get("key", "")))
            ],
        }

    return {
        "ok": status.get("ok") is True,
        "cliproxyStacks": [row(s) for s in status["cliproxyStacks"]],
    }


class RequestBoundary:
    def _same_site(self):
        site = current().site
        origins = self.headers.get_all("Origin", [])
        return (
            self.headers.get_all("Host", []) == [site.portal_host]
            and self.headers.get_all("X-Forwarded-Host", []) == [site.portal_host]
            and self.headers.get_all("X-Forwarded-Proto", []) == ["https"]
            and (
                origins == ["https://" + site.portal_host]
                or (not origins and self.command == "GET")
            )
            and self.headers.get_all("Sec-Fetch-Site", []) in ([], ["same-origin"], ["none"])
        )

    def _maintenance(self):
        from .server import trusted_ops_proxy

        return not any(
            key in self.headers
            for key in (
                "Origin",
                "Cookie",
                "Authorization",
                "X-Real-IP",
                "X-Forwarded-For",
                "X-Forwarded-Host",
                "X-Forwarded-Proto",
                "X-Ops-Portal-Proof",
                "X-Ops-Access-Mode",
                "Cf-Access-Jwt-Assertion",
                "Sec-Fetch-Site",
                "X-Ops-Pool",
                "Referer",
            )
        ) and trusted_ops_proxy(self.client_address[0], self.headers)

    def _deny_request(self, status=403):
        self._send(status, {"ok": False, "error": "request not permitted"})
        return False

    def _local_check(self, target):
        from . import server

        # This proof never authenticates an administrator. These fixed checks have no write API.
        try:
            if target == "/ops-api/status?refresh=1":
                body = maintenance_status(server.build_status_payload(force=True))
            elif target == "/ops-public-api/pools":
                body = {
                    "ok": True,
                    "pools": [{"publicSlug": cfg["slug"]} for cfg in server.CLIPROXY_STACKS],
                }
            else:
                m = re.fullmatch(r"/ops-api/keys/limits\?pool=([1-9][0-9]{3,4})", target)
                if not m or not server.stack_by_id(m[1]):
                    return self._deny_request()
                limits = server.get_key_limits(m[1])
                body = {
                    "ok": limits.get("ok") is True,
                    "pool": m[1],
                    "available": limits.get("available") is True,
                    "currency": "USD" if limits.get("currency") == "USD" else None,
                }
        except Exception:
            return self._deny_request(503)
        self._send(200, body)
        return False

    def _admit(self):
        from . import server

        cfg = current()
        features = cfg.features
        if (
            not self.path.startswith("/")
            or self.path.startswith("//")
            or "#" in self.path
            or "Transfer-Encoding" in self.headers
            or len(self.headers.get_all("Content-Length", [])) > 1
            or len(self.headers.get_all("Content-Type", [])) > 1
            or len(self.headers.get_all("Host", [])) != 1
        ):
            return self._deny_request(400)
        if self.command == "GET" and self.headers.get_all("Content-Length", []) not in ([], ["0"]):
            return self._deny_request(400)
        path = urlsplit(self.path).path
        if ";" in path or "\\" in path or "//" in path or set(path.split("/")) & {".", ".."}:
            return self._deny_request(400)
        if self.command == "GET" and path == "/healthz":
            return True
        host = self.headers["Host"]
        if self.command == "POST" and self.path == "/_ops/reload-pools":
            return True if features.lifecycle and self._maintenance() else self._deny_request()
        if (
            self.command == "GET"
            and host
            in {
                cfg.site.maintenance_host or cfg.site.public_host or cfg.site.api_host,
                cfg.site.public_host,
            }
            and host
            and (
                features.maintenance_checks
                or (features.lifecycle and self.path == "/ops-public-api/pools")
            )
            and self._maintenance()
        ):
            return self._local_check(self.path)
        if path.startswith("/ops-public-api/"):
            if (
                not cfg.site.public_host
                or not (cfg.public.all_pools or cfg.public.pools)
                or self.command != "GET"
                or host != cfg.site.public_host
                or self.headers.get_all("X-Forwarded-Host", []) != [host]
                or self.headers.get_all("X-Forwarded-Proto", []) != ["https"]
                or self._is_portal_request()
                or not server.trusted_ops_proxy(self.client_address[0], self.headers)
            ):
                return self._deny_request(404)
            return True
        if path in PORTAL_NAVIGATION:
            # These endpoints authenticate the internal Nginx subrequest, including the initial
            # cross-site navigation from Access. They cannot dispatch application operations.
            return True if self.command == "GET" else self._deny_request()
        if not self._same_site() or not self._principal():
            return self._deny_request()
        if self.command == "GET" and workspace.route(path):
            return True
        if path.startswith("/pool-native/") or re.fullmatch(
            r"/ops-pool-api/[^/]+/keeper-native/.*", path
        ):
            # OAuth start and callback GETs can create a credential even without a POST.
            login = path.endswith(
                ("/oauth/auth-url", "-auth-url", "/oauth/callback", "/oauth-callback")
            )
            if (
                self._access_role() != "full-admin"
                or not features.native
                or ((self.command != "GET" or login) and not features.native_write)
            ):
                return self._deny_request()
            return True
        match = re.fullmatch(r"/(?:ops-api|ops-pool-api/[a-z][a-z0-9]{1,19})/([a-z/-]+)", path)
        if not match and path != "/ops-access":
            return self._deny_request(404)
        suffix = match[1] if match else ""
        if suffix == "pools" and not features.lifecycle:
            return self._deny_request(404)
        if self.command != "GET":
            # The independently bound Deck updater can be enabled without host maintenance.
            # Its exact route still checks Origin, global role and the signed update request.
            if self.command == "POST" and self.path == "/ops-api/maintenance":
                from .. import updates

                if updates.bound():
                    return True
            if self.command == "POST" and suffix == "operations":
                # Exact receipt read without exposing an identifier in URLs.
                return True
            if self.command == "POST" and re.fullmatch(
                r"/ops-pool-api/[a-z][a-z0-9]{1,19}/quota/(?:notice|weekly|display)", self.path
            ):
                # Every administrator of this pool can set its display preference.
                return True
            attr = WRITES.get(suffix)
            if self.command != "POST" or not attr or not getattr(features, attr):
                return self._deny_request()
        return True
