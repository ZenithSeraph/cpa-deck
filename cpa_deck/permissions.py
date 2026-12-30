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
# Keep former bundles readable. Only POOL_DEFAULTS are derived from today's
# assignment. Other historical exceptions still apply.
LEGACY_DAILY = tuple(key for key in DELEGATED if key not in {"deleteAccounts", "guard"})

# Existing records keep their original grants so an older reader can still
# enforce them. These three actions follow a valid assignment in this version.
_PROFILE_BASIC = ("models", "test", "testSaved", "members")
POOL_DEFAULTS = ("providerAdd", "oauth", "refresh")
BASIC = (*_PROFILE_BASIC, *POOL_DEFAULTS)
# A cached preset must never grant an action that wasn't on the reviewed form.
POLICY_REVISION = "deck-policy-v5"
PROVIDER = ("providerAdd", "providerReplace", "providerReveal", "providerDelete", "providerModels")
ACCOUNT = ("accountEdit", "accountStatus")
ACTIONS = (
    *(key for key in PROVIDER if key != "providerAdd"),
    *ACCOUNT,
    "deleteAccounts",
    "fast",
    "reset",
    "guard",
    "issue",
    "revoke",
    "keyView",
    "deleteMember",
    "limits",
    "template",
)
DAILY = ("issue",)
PRESETS = {
    "daily": DAILY,
    "advanced": (
        *DAILY,
        "providerReplace",
        "accountEdit",
        "reset",
        "guard",
        "revoke",
        "deleteMember",
        "limits",
        "template",
    ),
    "lead": ACTIONS,
}
ALL = (*ACTIONS, *BASIC)
LEGACY_FIELDS = ("poolPermissions", "poolActions", "deckActions", "deckPools")


def expand(previous):
    """Split formerly bundled operations without granting unrelated capabilities."""
    selected = set(previous)
    if "providers" in selected:
        selected.update(PROVIDER)
    if "accounts" in selected:
        selected.update(ACCOUNT)
    return [key for key in ALL if key in selected]


def for_pool_admin(grants):
    """Apply only after checking the current assignment, never to an ordinary user."""
    return [key for key in grants if key not in POOL_DEFAULTS] + list(POOL_DEFAULTS)


def catalogue():
    return {
        "permissionOptions": ACTIONS,
        "dailyPermissions": DAILY,
        "profiles": PRESETS,
        "basicPermissions": BASIC,
        "batchPermissions": True,
    }


def profile_of(account):
    policy = account.get("poolPolicy")
    return policy["profile"] if isinstance(policy, dict) and not needs_review(account) else "legacy"


def policy(profile, selection, previous=None, *, legacy=False):
    """The profile is a label. Persist the exact selection, including any exceptions."""
    if not isinstance(profile, str) or not (profile in PRESETS or legacy and profile == "legacy"):
        raise ValueError("请重新选择管理员等级。")
    selected = normalize(selection, ACTIONS)
    # Preserve the old three switches on disk, even when editing unrelated rights.
    base = [
        key
        for key in BASIC
        if previous is None or key in previous or (profile != "legacy" and key in _PROFILE_BASIC)
    ]
    return {"profile": profile, "actions": [*selected, *base]}


def valid_policy(value):
    if not isinstance(value, dict) or set(value) != {"profile", "actions"}:
        return False
    try:
        grants = normalize(value["actions"], ALL)
    except ValueError:
        return False
    name = value["profile"]
    return name == "legacy" or (
        isinstance(name, str) and name in PRESETS and set(_PROFILE_BASIC) <= set(grants)
    )


def current_policy(account):
    return {"profile": profile_of(account), "actions": expand(pool_grants(account))}


def actions_of(row):
    return [key for key in ACTIONS if key in row["actions"]]


def edit_policy(command, previous=None):
    profile = command.get("profile", "daily")
    defaults = PRESETS.get(profile) if isinstance(profile, str) else None
    return policy(
        profile,
        command.get("permissions", list(defaults) if defaults else None),
        previous["actions"] if previous else None,
        legacy=bool(previous and previous["profile"] == "legacy"),
    )


def batch_policies(command, current):
    """Change only the chosen switches, or explicitly replace each entire profile."""
    emails = targets(command, current)
    selection = command.get("profile")
    if selection != "adjust":
        if command.get("add") != [] or command.get("remove") != []:
            raise ValueError("请单独选择等级或调整权限。")
        updated = {e: edit_policy({"profile": selection}, current[e]) for e in emails}
        return {e: plan for e, plan in updated.items() if plan != current[e]}
    adjustments = batch_changes(command, {e: actions_of(current[e]) for e in emails}, ACTIONS)
    return {
        e: policy(current[e]["profile"], keys, current[e]["actions"], legacy=True)
        for e, keys in adjustments.items()
    }


ROUTES = {
    "keys/create": "issue",
    "keys/delete": "revoke",
    "keys/rotate": "issue",
    "keys/template": "template",
    "members/delete": "deleteMember",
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


def legacy_selection(values, options, previous):
    """Old Set requests cannot alter historical switches hidden in this editor."""
    selected = normalize(values, options)
    if previous is None:
        return selected
    return [key for key in options if key in (previous if key in POOL_DEFAULTS else selected)]


BATCH_FIELDS = {"emails", "add", "remove"}


def targets(command, current):
    emails = command.get("emails")
    if (
        type(emails) is not list
        or not emails
        or any(type(address) is not str or address not in current for address in emails)
        or len(set(emails)) != len(emails)
    ):
        raise ValueError("请重新选择有效的池管理员。")
    return emails


def batch_changes(command, current, options):
    """Validate all targets before applying set differences to individual grants."""
    emails = targets(command, current)
    add = set(normalize(command.get("add"), options))
    remove = set(normalize(command.get("remove"), options))
    if not (add or remove) or add & remove or (add | remove).intersection(POOL_DEFAULTS):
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
    if "poolPolicy" in account:
        settings = account["poolPolicy"]
        if (
            any(key in account for key in LEGACY_FIELDS)
            or "admin" in roles.values()
            or not isinstance(settings, dict)
            or set(settings) != {"pools", "profile", "actions"}
            or not valid_policy({k: settings[k] for k in ("profile", "actions")})
        ):
            return True
        scopes = settings["pools"]
        return (
            not isinstance(scopes, list)
            or not scopes
            or any(type(slug) is not str or roles.get(slug) != "user" for slug in scopes)
            or len(set(scopes)) != len(scopes)
        )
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
    if "poolPolicy" in account:
        return normalize(account["poolPolicy"]["actions"], ALL)
    return present[0] if present else list(MANAGED)


def managed_access(account):
    """Resolve the roles and their usable Deck actions from one validated row."""
    roles = account.get("poolRoles", {})
    if not isinstance(roles, dict) or any(v not in ("user", "admin") for v in roles.values()):
        raise ValueError("Invalid pool roles")
    if "poolPolicy" in account or any(key in account for key in LEGACY_FIELDS):
        stored = managed_grants(account)
        if account.get("globalAdmin"):
            raise ValueError("Review the restricted administrator assignment")
        if needs_review(account):
            return dict.fromkeys(roles, "user"), []
        if "poolPolicy" in account:
            roles = {**roles, **dict.fromkeys(account["poolPolicy"]["pools"], "admin")}
        elif "deckPools" in account:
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
    if "poolPolicy" in account:
        return roles, stored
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
    return all(
        key in granted
        and (key in DELEGATED or key in ALL)
        or key in PROVIDER
        and "providers" in granted
        or key in ACCOUNT
        and "accounts" in granted
        for key in required
    )
