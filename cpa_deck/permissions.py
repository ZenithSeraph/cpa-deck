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

# Keep the old identifiers for owner tools and for reading existing files.
# A delegated session can only use the operations implemented in Deck.
DELEGATED = (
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
    "deleteAccounts",
    "testSaved",
)
DAILY = tuple(key for key in DELEGATED if key not in {"deleteAccounts", "guard"})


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


BATCH_FIELDS = {"emails", "add", "remove"}


def batch_changes(command, current, options):
    """Validate all targets before applying set differences to individual grants."""
    emails = command.get("emails")
    if (
        type(emails) is not list
        or not emails
        or any(type(address) is not str or address not in current for address in emails)
        or len(set(emails)) != len(emails)
    ):
        raise ValueError("请重新选择有效的池管理员。")
    add = set(normalize(command.get("add"), options))
    remove = set(normalize(command.get("remove"), options))
    if not (add or remove) or add & remove:
        raise ValueError("请核对要授予或收回的操作。")
    changes = {}
    for address in emails:
        before = current[address]
        selected = (set(before) | add) - remove
        if selected != set(before):
            changes[address] = [key for key in options if key in selected]
    return changes


def needs_review(account):
    # Editing on an older Deck may leave a new field next to old permissions,
    # or replace an inert role with an unrestricted admin. Never combine them.
    if sum(k in account for k in ("poolPermissions", "poolActions", "deckActions")) > 1:
        return True
    roles = account.get("poolRoles", {})
    if not isinstance(roles, dict):
        raise ValueError("Invalid pool roles")
    if "deckActions" not in account and "deckPools" not in account:
        return False
    scopes = account.get("deckPools")
    return (
        "deckActions" not in account
        or "admin" in roles.values()
        or not isinstance(scopes, list)
        or not scopes
        or any(type(slug) is not str or roles.get(slug) != "user" for slug in scopes)
        or len(set(scopes)) != len(scopes)
    )


def managed_grants(account):
    """Read and validate every present generation before choosing one."""
    present = [
        normalize(account[key], options)
        for key, options in (
            ("poolPermissions", _ORIGINAL),
            ("poolActions", MANAGED),
            ("deckActions", DELEGATED),
        )
        if key in account
    ]
    if needs_review(account):
        return []
    return present[0] if present else list(MANAGED)


def managed_access(account):
    """Resolve the roles and their usable Deck actions from one validated row."""
    roles = account.get("poolRoles", {})
    if not isinstance(roles, dict) or any(v not in ("user", "admin") for v in roles.values()):
        raise ValueError("Invalid pool roles")
    if any(
        key in account for key in ("poolPermissions", "poolActions", "deckActions", "deckPools")
    ):
        stored = managed_grants(account)
        if account.get("globalAdmin"):
            raise ValueError("Review the restricted administrator assignment")
        if needs_review(account):
            return dict.fromkeys(roles, "user"), []
        if "deckPools" in account:
            roles = {**roles, **dict.fromkeys(account["deckPools"], "admin")}
        elif len(set(roles.values())) != 1:
            raise ValueError("Review the restricted administrator assignment")
        else:
            roles = dict.fromkeys(roles, "admin")
    else:
        stored = DELEGATED
    # Never suggest grants on a revoked assignment or an ordinary user row.
    if not account.get("enabled", True) or "admin" not in roles.values():
        return roles, []
    return roles, [key for key in DELEGATED if key in stored]


def pool_grants(account):
    return managed_access(account)[1]


def managed_roles(account):
    return managed_access(account)[0]


def permits(peer, *required):
    if not peer:
        return False
    if peer.get("globalAdmin"):
        return True
    granted = peer.get("permissions", ())
    return all(key in DELEGATED and key in granted for key in required)
