"""Personal operation grants. Pool membership and site switches are separate gates."""

STANDALONE = ("oauth", "reset", "issue", "revoke", "limits", "members")
_ORIGINAL = (
    "providers",
    "models",
    "test",
    "oauth",
    "accounts",
    "guard",
    "reset",
    "refresh",
    "issue",
    "revoke",
    "keyView",
    "limits",
    "members",
    "billing",
    "diagnostics",
    "settings",
)
MANAGED = _ORIGINAL + (
    "importAccounts",
    "exportAccounts",
    "deleteAccounts",
    "testSaved",
    "clearCooldown",
    "autoRefresh",
    "sessions",
    "ranking",
    "subscriptions",
    "resetLimits",
    "resetStats",
    "deleteQuotaHistory",
    "recalculate",
    "deleteEvents",
    "viewLogs",
    "deleteLogs",
)

ROUTES = {
    "keys/create": "issue",
    "keys/delete": "revoke",
    "keys/limits": "limits",
    "members/update": "members",
    "codex/connect": "oauth",
    "quota/guard": "guard",
    "quota/reset": "reset",
    "quota/refresh": "refresh",
    "diagnostics": "diagnostics",
}


def normalize(values, options=MANAGED):
    if (
        type(values) is not list
        or len(values) > len(options)
        or any(type(item) is not str or item not in options for item in values)
        or len(set(values)) != len(values)
    ):
        raise ValueError("Invalid administrator permissions")
    return [item for item in options if item in values]


def needs_review(account):
    return "poolActions" in account and "poolPermissions" in account


def managed_grants(account):
    """Old explicit selections never imply the newly separated operations."""
    if needs_review(account):
        # A 0.7.0 edit after rolling back can leave both fields. Keep the
        # owner able to repair that one assignment, without combining lists.
        normalize(account["poolPermissions"], _ORIGINAL)
        normalize(account["poolActions"])
        return []
    if "poolActions" in account:
        return normalize(account["poolActions"])
    if "poolPermissions" in account:
        return normalize(account["poolPermissions"], _ORIGINAL)
    return list(MANAGED)


def managed_roles(account):
    """Restricted assignments are inert 'user' entries to older Deck versions."""
    roles = account.get("poolRoles", {})
    if not isinstance(roles, dict) or any(v not in ("user", "admin") for v in roles.values()):
        raise ValueError("Invalid pool roles")
    if "poolPermissions" not in account and "poolActions" not in account:
        return roles
    managed_grants(account)
    if account.get("globalAdmin") or not roles or len(set(roles.values())) != 1:
        raise ValueError("Review the restricted administrator assignment")
    if needs_review(account):
        return dict.fromkeys(roles, "user")
    # An explicit reassignment on an older version rewrites the pool set
    # to admin. Honor only those current assignments, still under the cap.
    return dict.fromkeys(roles, "admin")


def permits(peer, *required):
    if not peer:
        return False
    if peer.get("globalAdmin"):
        return True
    granted = peer.get("permissions", MANAGED)
    return all(key in MANAGED and key in granted for key in required)
