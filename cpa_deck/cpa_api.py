"""Shared CPA routes. The server owns plugin discovery and configuration.

The installed Billing plugin owns its business routes, even on CPA v8.
"""

KEYS = "/v8/management/config/access/api-keys"
CREDENTIALS = "/v8/management/credentials"
API_CALL = "/v8/management/requests/api-call"
COOLDOWN_RESET = "/v8/management/routing/cooldown/reset"
PLUGINS = "/v8/management/plugins"
BILLING_CONFIG = "/v8/management/config/plugins/configs/cpa-key-billing"
BILLING = "/v0/management/plugins/cpa-key-billing"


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
    if not isinstance(status, dict) or status.get("plugins_enabled") is not True:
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
