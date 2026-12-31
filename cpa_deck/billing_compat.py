"""Bind budget calls to the routes and runtime announced by this CPA process."""

import re

from .config import check
from .cpa_api import BILLING

SCOPED_BILLING = "/v8/management/plugin-routes/cpa-key-billing" + BILLING.removeprefix(
    "/v0/management"
)


def plan_settings(plan):
    """Keep all settings, excluding only live usage in a shared plan's QuotaView."""
    if plan and plan.get("shared_quota") is True and "quota" in plan:
        return {name: value for name, value in plan.items() if name != "quota"}
    return plan


def plugin_version(plugin):
    metadata = plugin.get("metadata")
    value = metadata.get("version") if isinstance(metadata, dict) else None
    if not isinstance(value, str) or len(value) > 80:
        return None
    parsed = re.fullmatch(r"v?([0-9]{1,6})\.([0-9]{1,6})\.([0-9]{1,6})(?:\+[\w.-]+)?", value)
    return tuple(map(int, parsed.groups())) if parsed else None


class BillingAPI:
    """One operation in one pool. Never replay an unsuccessful request via another path."""

    identity = None
    routes = None

    def observe(self, plugin):
        check(plugin and plugin.get("id") == "cpa-key-billing")
        generation = plugin.get("runtime_generation")
        digest = plugin.get("artifact_sha256", "")
        check(type(generation) is int and 0 < generation < 2**64)
        check(isinstance(digest, str))
        check(not digest or re.fullmatch("[a-fA-F0-9]{64}", digest))
        declared = plugin.get("management_routes")
        check(isinstance(declared, list))
        routes = set()
        for row in declared:
            check(isinstance(row, dict))
            method, path = row.get("method"), row.get("path")
            check(isinstance(method, str) and isinstance(path, str))
            if path.startswith(BILLING + "/"):
                check((method, path) not in routes)
                routes.add((method, path))
        identity = (plugin_version(plugin), generation, digest)
        if self.identity is not None:
            check(identity == self.identity and routes == self.routes)
        self.identity, self.routes = identity, routes
        return self

    @property
    def budgets(self):
        # Earlier anchors used a different USD-only amount and balance schema.
        version = self.identity[0]
        return version is not None and version >= (1, 4, 13)

    def require(self, method, path):
        check(self.routes is not None and (method, BILLING + path) in self.routes)
        if path == "/plans" and method != "GET":
            check(self.budgets)

    def issuance(self, policy):
        self.require("GET", "/keys")
        self.require("GET", "/plans")
        self.require("POST", "/keys/sync")
        if policy.get("amount") is not None:
            self.require("POST", "/plans")
        if policy.get("concurrency"):
            self.require("POST", "/keys/concurrency")

    def request(self, method, path):
        self.require(method, path)
        _, generation, digest = self.identity
        headers = {"X-CPA-Plugin-Generation": str(generation)}
        if digest:
            headers["X-CPA-Plugin-SHA256"] = digest
        return SCOPED_BILLING + path, headers
