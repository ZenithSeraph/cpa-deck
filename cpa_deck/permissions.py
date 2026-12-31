"""Pool-specific operation grants. Membership and site switches are separate gates."""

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
# Keep former bundles readable for the first-upgrade preview.
LEGACY_DAILY = tuple(key for key in DELEGATED if key not in {"deleteAccounts", "guard"})

# These three actions follow a valid assignment in every profile.
_PROFILE_BASIC = ("models", "test", "testSaved", "members")
POOL_DEFAULTS = ("providerAdd", "oauth", "refresh")
BASIC = (*_PROFILE_BASIC, *POOL_DEFAULTS)
# A cached preset must never grant an action that wasn't on the reviewed form.
POLICY_REVISION = "deck-policy-v6-per-pool"
PROVIDER = ("providerAdd", "providerReplace", "providerReveal", "providerDelete", "providerModels")
ACCOUNT = ("accountEdit", "accountStatus", "accountEnable")
ROUTING = ("routeView", "routeMode", "routePriority", "routeWeight", "routeAffinity")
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
    "concurrency",
    "batchLimits",
    "budgetCycle",
    "unlimitedBudget",
    "unlimitedConcurrency",
    "linkMember",
    "publicPage",
    "guardDisable",
    "resumePaused",
    "resetCheck",
    "diagnostics",
    "diagnosticRun",
    "poolEdit",
    *ROUTING,
    "routeExclude",
    "lastUpstream",
)
DAILY = ("issue", "resetCheck")
PRESETS = {
    "daily": DAILY,
    "advanced": (
        *DAILY,
        "providerReplace",
        "accountEdit",
        "accountStatus",
        "reset",
        "guard",
        "revoke",
        "deleteMember",
        "limits",
        "concurrency",
        "batchLimits",
        "template",
        "diagnostics",
        *ROUTING,
    ),
    "lead": ACTIONS,
}
ALL = (*ACTIONS, *BASIC)
LEAD_ONLY = ("resumePaused",)
NO_DAILY = (*ROUTING, "routeExclude", "lastUpstream", *LEAD_ONLY)
OLD_ACTIONS = tuple(k for k in ACTIONS[: ACTIONS.index("concurrency")] if k != "accountEnable")
LEGACY_FIELDS = ("poolPermissions", "poolActions", "deckActions", "deckPools")


def expand(previous):
    """Split formerly bundled operations without granting unrelated capabilities."""
    selected = set(previous)
    if "providers" in selected:
        selected.update(PROVIDER)
    if "accounts" in selected:
        selected.update(("accountEdit", "accountStatus"))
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
        "scopedPermissions": True,
        "excludedDailyPermissions": NO_DAILY,
        "leadOnlyPermissions": LEAD_ONLY,
    }


def common(by_pool):
    """A pool-less reader may use only rights present in every visible pool."""
    rows = list(by_pool.values())
    if not rows:
        return []
    return [key for key in rows[0] if all(key in row for row in rows[1:])]


class PoolRights(list):
    """View of one pool, bound to the complete active authorization snapshot."""

    def __init__(self, by_pool, slug=None):
        super().__init__(common(by_pool) if slug is None else by_pool[slug])
        self.by_pool = by_pool

    def __eq__(self, other):
        if not isinstance(other, list):
            return NotImplemented
        return super().__eq__(other) and (
            not isinstance(other, PoolRights) or self.by_pool == other.by_pool
        )

    def __ne__(self, other):
        return not self == other


def scoped(peer, slug):
    if not peer or peer.get("globalAdmin") or "poolPermissions" not in peer:
        return peer
    by_pool = peer["poolPermissions"]
    return {**peer, "permissions": by_pool.get(slug, [])}


def profile_of(account):
    names = {p["profile"] for p in pool_policies(account).values()}
    return names.pop() if len(names) == 1 else "mixed" if names else "legacy"


def policy(profile, selection, previous=None, *, legacy=False):
    """The profile is a label. Persist the exact selection, including any exceptions."""
    if not isinstance(profile, str) or not (profile in PRESETS or legacy and profile == "legacy"):
        raise ValueError("请重新选择管理员等级。")
    selected = normalize(selection, ACTIONS)
    if not profile_allows(profile, selected):
        raise ValueError("请核对此等级可用的操作权限。")
    base = [
        key
        for key in BASIC
        if previous is None or key in previous or (profile != "legacy" and key in _PROFILE_BASIC)
    ]
    return {"profile": profile, "actions": [*selected, *base]}


def profile_allows(profile, selected):
    blocked = NO_DAILY if profile in ("daily", "legacy") else LEAD_ONLY
    return profile == "lead" or not set(selected).intersection(blocked)


def valid_policy(value, *, historical=False):
    if not isinstance(value, dict) or set(value) != {"profile", "actions"}:
        return False
    try:
        options = (*OLD_ACTIONS, *BASIC) if historical else ALL
        grants = normalize(value["actions"], options)
    except ValueError:
        return False
    name = value["profile"]
    if name == "legacy":
        return not set(grants).intersection(NO_DAILY)
    if not isinstance(name, str) or name not in PRESETS:
        return False
    required = _PROFILE_BASIC if historical else BASIC
    return set(required) <= set(grants) and profile_allows(name, grants)


def valid_assignments(pools, assignments):
    return (
        type(assignments) is dict
        and bool(pools)
        and set(pools) == set(assignments)
        and all(valid_policy(value) for value in assignments.values())
    )


def daily_assignments(pools):
    return {slug: edit_policy({"profile": "daily"}) for slug in pools}


def actions_of(row):
    return [key for key in ACTIONS if key in row["actions"]]


def edit_policy(command, previous=None):
    profile = command.get("profile", "daily")
    defaults = PRESETS.get(profile) if isinstance(profile, str) else None
    return policy(
        profile,
        command.get("permissions", list(defaults) if defaults else None),
        previous["actions"] if previous and profile == "legacy" else None,
        legacy=bool(previous and previous["profile"] == "legacy"),
    )


def edit_assignments(command, selected, previous, options):
    """Never copy one pool's rights into another on assignment or regrant."""
    if "poolPolicies" in command:
        rows = command["poolPolicies"]
        if (
            {"permissions", "profile"} & command.keys()
            or type(rows) is not dict
            or set(rows) != set(selected)
            or any(
                type(item) is not dict or set(item) != {"profile", "permissions"}
                for item in rows.values()
            )
        ):
            raise ValueError("请逐池确认授权。")
        return {slug: edit_policy(rows[slug], previous.get(slug)) for slug in selected}
    if "profile" in command:
        if len(selected) != 1:
            raise ValueError("请逐池确认授权。")
        return {slug: edit_policy(command, previous.get(slug)) for slug in selected}
    if "permissions" in command:
        # Legacy single-pool clients have a smaller vocabulary. Do not turn
        # missing switches in that vocabulary into a new profile or extra rights.
        if len(selected) != 1 or any(p["profile"] != "legacy" for p in previous.values()):
            raise ValueError("请逐池确认授权。")
        slug = selected[0]
        prior = previous.get(slug)
        keys = legacy_selection(command["permissions"], options, prior and prior["actions"])
        return {slug: {"profile": "legacy", "actions": expand(keys)}}
    return {slug: previous.get(slug) or edit_policy({}) for slug in selected}


def projected(assignments):
    return {
        slug: {"profile": row["profile"], "permissions": for_pool_admin(row["actions"])}
        for slug, row in assignments.items()
    }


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


def batch_assignments(command, current, active):
    """Only update explicitly selected active (person, pool) pairs in one transaction."""
    addresses = targets(command, current)
    choices = command.get("poolTargets")
    if type(choices) is not dict or set(choices) != set(addresses):
        raise ValueError("请逐池确认授权。")
    result = {}
    for address in addresses:
        ids = choices[address]
        existing = current[address]
        if (
            type(ids) is not list
            or not ids
            or any(
                type(slug) is not str or slug not in existing or slug not in active for slug in ids
            )
            or len(set(ids)) != len(ids)
        ):
            raise ValueError("请逐池确认授权。")
        changes = batch_policies({**command, "emails": ids}, existing)
        if changes:
            result[address] = {**existing, **changes}
    return result


ROUTES = {
    "keys/create": "issue",
    "keys/delete": "revoke",
    "keys/rotate": "issue",
    "keys/template": "template",
    "members/delete": "deleteMember",
    "members/link": "linkMember",
    "members/update": "members",
    "codex/connect": "oauth",
    "quota/refresh": "refresh",
    "diagnostics": "diagnosticRun",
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


BATCH_FIELDS = {"emails", "add", "remove", "poolTargets"}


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
            or "pools" not in settings
        ):
            return True
        scopes = settings["pools"]
        if (
            not isinstance(scopes, list)
            or not scopes
            or any(type(slug) is not str or roles.get(slug) != "user" for slug in scopes)
            or len(set(scopes)) != len(scopes)
        ):
            return True
        if "assignments" in settings:
            return set(settings) != {"pools", "assignments"} or not valid_assignments(
                scopes, settings["assignments"]
            )
        return set(settings) != {"pools", "profile", "actions"} or not valid_policy(
            {k: settings[k] for k in ("profile", "actions")}, historical=True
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
        if "assignments" in account["poolPolicy"]:
            return common(
                {k: v["actions"] for k, v in account["poolPolicy"]["assignments"].items()}
            )
        return normalize(account["poolPolicy"]["actions"], ALL)
    return present[0] if present else list(MANAGED)


def _stored_access(account):
    """Decode the stored roles and pre-migration grants for an owner preview."""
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


def migrated(account):
    return isinstance(account.get("poolPolicy"), dict) and "assignments" in account["poolPolicy"]


def pool_policies(account):
    roles, _ = _stored_access(account)
    if not account.get("enabled", True) or "admin" not in roles.values():
        return {}
    if migrated(account):
        return account["poolPolicy"]["assignments"]
    # Read-only fallback until owner migration. Never use historical exceptions
    # in the new interface, even while the managed roster remains untouched.
    return daily_assignments(slug for slug, role in roles.items() if role == "admin")


def current_policy(account, slug=None):
    rows = pool_policies(account)
    if slug is not None:
        return rows[slug]
    if not rows or any(p != next(iter(rows.values())) for p in rows.values()):
        raise ValueError("请逐池确认授权。")
    return next(iter(rows.values()))


def managed_access(account):
    roles, _ = _stored_access(account)
    rows = pool_policies(account)
    return roles, common({slug: p["actions"] for slug, p in rows.items()})


def pool_grants(account):
    return managed_access(account)[1]


def managed_roles(account):
    return _stored_access(account)[0]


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
        or key in ("accountEdit", "accountStatus")
        and "accounts" in granted
        for key in required
    )
