"""Personal operation grants. Pool membership and site switches are separate gates."""

STANDALONE = ("oauth", "reset", "issue", "revoke", "limits", "members")
MANAGED = (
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


def managed_roles(account):
    """Restricted assignments are inert 'user' entries to older Deck versions."""
    roles = account.get("poolRoles", {})
    if not isinstance(roles, dict) or any(v not in ("user", "admin") for v in roles.values()):
        raise ValueError("Invalid pool roles")
    if "poolPermissions" not in account:
        return roles
    normalize(account["poolPermissions"])
    if account.get("globalAdmin") or not roles or len(set(roles.values())) != 1:
        raise ValueError("Review the restricted administrator assignment")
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
