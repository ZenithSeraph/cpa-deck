"""Edit only the selected native v8 routing field, never forward a client patch."""

from contextlib import nullcontext
from copy import deepcopy
import re

from .. import cpa_api, permissions
from . import deck_providers as providers, deck_upstream as api, native_management as native
from .deck_upstream import check

WEIGHTED = "weighted-round-robin"
MODES = ("round-robin", WEIGHTED, "fill-first")
OPTIONS = {
    "enabled": "session-affinity",
    "ttl": "session-affinity-ttl",
    "subagents": "session-affinity-subagents",
    "rebind": "session-affinity-rebind-on",
}
# GET /config preserves omissions. These defaults are defined by the checked
# native releases. Never add defaults to the actual PATCH or readback document.
DEFAULTS = {
    "strategy": "round-robin",
    "session-affinity": False,
    "session-affinity-ttl": "1h",
    "session-affinity-subagents": True,
    "session-affinity-rebind-on": "any",
}


def _mode(settings):
    value = settings.get("strategy")
    if value == "wrr":
        return WEIGHTED
    return value if value in MODES else None


def _duration(value):
    # Preserve custom Go durations on read. Only submit simple, positive edits.
    return api.text(value, 48) and re.fullmatch(
        r"(?:[0-9]+(?:\.[0-9]+)?(?:ns|us|µs|ms|s|m|h))+", value
    )


def _affinity(settings):
    fields = {}
    for key, field in OPTIONS.items():
        value = settings.get(field)
        if key in ("enabled", "subagents") and type(value) is bool:
            fields[key] = value
        if key == "ttl" and _duration(value):
            fields[key] = value
        if key == "rebind" and value in ("any", "quota"):
            fields[key] = value
    return fields


def _strict(settings):
    models = settings.get("session-affinity-rebind-on-models")
    return settings.get("session-affinity-rebind-on") not in ("any", "quota") or models not in (
        None,
        [],
    )


def _affinity_patch(settings, edits):
    check(type(edits) is dict and edits and edits.keys() <= OPTIONS.keys())
    current = _affinity(settings)
    check("enabled" in current and edits.keys() <= current.keys(), 409, "unsupported")
    check(not _strict(settings), 409, "strict")
    if "enabled" in edits:
        check(len(edits) == 1)
    else:
        check(current["enabled"], 409, "changed")
    for key, value in edits.items():
        check(type(value) is type(current[key]) and value != current[key])
        if key == "rebind":
            check(value in ("any", "quota"))
        if key == "ttl":
            check(re.fullmatch("[1-9][0-9]{0,5}[smh]", value))
    return {OPTIONS[k]: v for k, v in edits.items()}


def _value(row, name, default):
    value = row.get(name)
    if value is None:
        return default
    check(type(value) is int and abs(value) <= 2**53 - 1, 502, "unsupported")
    return value


def _active(row):
    return (
        row.get("disabled") is False
        and row.get("status", "active") in ("active", "ok")
        and all(
            row.get(k, False) is False for k in ("unavailable", "quota_blocked", "requires_sign_in")
        )
    )


def _provider_values(group, item, compatible):
    priority = _value(group, "priority", 0)
    weight = _value(item, "weight", _value(group, "weight", 1))
    return (priority if compatible else _value(item, "priority", priority)), weight


def _supported(release):
    # The checked v8 routing and credential PATCH contract starts at this floor.
    match = re.fullmatch(r"v?8\.(\d{1,5})\.(\d{1,5})(?:\+[a-zA-Z0-9.-]+)?", release or "")
    return bool(match and tuple(map(int, match.groups())) >= (1, 31))


class Snapshot:
    """One bounded config and one credential read. Never request per-row data."""

    def __init__(self, access, snapshot=None):
        self.doc, self.tag = snapshot or providers._snapshot(access)
        check(native._same_setting(self.doc.get("config-version"), 8), 502, "unsupported")
        self.persisted = self.doc.get("routing", {})
        check(type(self.persisted) is dict, 502, "unsupported")
        supported = _supported(access.config_release)
        self.settings = {**DEFAULTS, **self.persisted} if supported else self.persisted
        self.mode = _mode(self.settings)
        self.writable = bool(self.mode and not access.shared and supported)
        files = cpa_api.credential_files(access.read(cpa_api.CREDENTIALS), 4096)
        check(files is not None, 502, "unavailable")
        self.accounts, skipped = api._accounts(access, files)
        self.providers, omitted = providers._entries(access, self.doc, self.tag)
        self.skipped = skipped + omitted["groups"] + omitted["individual"]
        self.rows = {}
        self.catalogs = []
        self.live = set()
        self.exclusions = any(_value(item, "weight", 1) <= 0 for item in files)
        self.exclusions |= self._native_exclusions()
        self._accounts(access)
        self._providers(access, files)
        self.version = access.ref(
            "routing", self.tag, access.config_release, sorted(self.rows), sorted(self.live)
        )

    def _native_exclusions(self):
        # Count even hidden/custom groups for policy checks. No private values
        # from them enter the response. Null per-key settings inherit the group.
        for family, groups in self.doc.get("api-keys", {}).items():
            for group in groups or ():
                entries = group.get("keys")
                if family not in native._FAMILIES or not isinstance(entries, (list, type(None))):
                    return True
                default = _value(group, "weight", 1)
                for item in entries or [{}]:
                    if not isinstance(item, dict) or _value(item, "weight", default) <= 0:
                        return True
        return False

    def _accounts(self, access):
        visible = not access.allowed.isdisjoint(
            (*permissions.ACCOUNT, "deleteAccounts", "models", "testSaved")
        )
        pauses = access.guard.pauses(access.cfg) if access.guard else {}
        hashes = {p["name_hash"] for p in pauses.values()}
        for number, (ref, item) in enumerate(self.accounts.items(), 1):
            paused = item["auth_index"] in pauses or (
                access.guard and access.guard._digest(item["name"]) in hashes
            )
            if _active(item) and not paused:
                self.live.add(ref)
            self.rows[ref] = dict(
                ref=ref,
                kind="account",
                name=item["name"] if visible else f"{item['provider']} · {number}",
                provider=item["provider"],
                disabled=item["disabled"],
                blocked=bool(paused or not _active(item)),
                protected=bool(paused),
                priority=_value(item, "priority", 0),
                weight=_value(item, "weight", 1),
            )

    def _providers(self, access, files):
        # Native API keys may also appear in the runtime list. Never count a
        # duplicate or an unverified binding as a second available upstream.
        by_index = {}
        for item in files:
            current = item.get("auth_index")
            if current and item.get("account_type") == "api_key":
                by_index[current] = None if current in by_index else item
        visible = not access.allowed.isdisjoint((*permissions.PROVIDER, "models", "testSaved"))
        catalogs = {}
        for ref, (kind, i, j, group, key) in self.providers.items():
            family, _, label = providers._ROUTES[kind]
            compatible = family == providers._GROUP
            priority, weight = _provider_values(group, key, compatible)
            source = key if key.get("excluded-models") is not None else group
            disabled = bool(
                group.get("disabled")
                or key.get("disabled")
                or "*" in (source.get("excluded-models") or ())
            )
            runtime = by_index.get(key.get("auth_index"))
            blocked = bool(runtime and not _active(runtime))
            if runtime and not disabled and not blocked:
                self.live.add(ref)
            name = (group.get("name") or label) if visible else label
            self.rows[ref] = dict(
                ref=ref,
                kind="provider",
                name=f"{name} · {i + 1}.{j + 1}",
                provider=label,
                disabled=disabled,
                blocked=blocked,
                priority=priority,
                weight=weight,
                groupPriority=compatible and len(group["keys"]) > 1,
            )
            if "models" in access.allowed:
                source = key if providers._overrides(family, key) else group
                if source.get("models"):
                    token = id(source)
                    if token not in catalogs:
                        catalogs[token] = len(self.catalogs)
                        self.catalogs.append(providers._model_list(source))
                    self.rows[ref]["catalog"] = catalogs[token]

    def project(self):
        return dict(
            version=self.version,
            mode=self.mode,
            writable=self.writable,
            exclusions=self.exclusions,
            affinity=_affinity(self.settings),
            strict=_strict(self.settings),
            routes=list(self.rows.values()),
            catalogs=self.catalogs,
            skipped=self.skipped,
        )

    def confirm(self, access, data, target=None, *, mode=False):
        """A last-route permit is bound to the actor, pool, action and snapshot."""
        weighted = self.mode == WEIGHTED
        eligible = {
            ref for ref in self.live if (self.mode and not weighted) or self.rows[ref]["weight"] > 0
        }
        if mode:
            last = self.exclusions and not any(self.rows[ref]["weight"] > 0 for ref in eligible)
        else:
            row = self.rows.get(target)
            check(row is not None, 409, "changed")
            last = (
                not row["disabled"]
                and (not weighted or row["weight"] > 0)
                and not eligible.difference((target,))
            )
        if not last:
            check("ticket" not in data, 409, "changed")
            return None
        check("lastUpstream" in access.allowed, 403, "last")
        ticket = api._confirm(data, "last", (access.scope, self.version))
        if ticket:
            return {"lastTicket": ticket["ticket"]}
        return None


def removal(access, data, snapshot=None):
    state = Snapshot(access, snapshot)
    return state.confirm(access, data, data["ref"])


def _save(access, state, path, method, body):
    result, headers = access.local(path, method, body, {"If-Match": state.tag})
    saved = cpa_api.response_etag(headers)
    check(
        result.get("status") == "ok"
        and result.get("config-version") == 8
        and saved
        and saved != state.tag,
        502,
        "unconfirmed",
    )
    current, tag = providers._snapshot(access)
    check(tag == saved and current.get("config-version") == 8, 502, "unconfirmed")
    return current


def _save_policy(access, state, data):
    if data["action"] == "routeAffinity":
        changes = _affinity_patch(state.settings, data["changes"])
    else:
        mode = data["mode"]
        check(mode in MODES and mode != state.mode)
        if (mode == WEIGHTED) != (state.mode == WEIGHTED) and state.exclusions:
            check("routeExclude" in access.allowed, 403, "exclusion")
            if mode == WEIGHTED:
                preview = state.confirm(access, data, mode=True)
                if preview:
                    return preview
            else:
                check("ticket" not in data)
        else:
            check("ticket" not in data)
        changes = {"strategy": mode}
    current = _save(access, state, api.CONFIG, "PATCH", {"routing": changes})
    expected = {**state.persisted, **changes}
    check(native._same_setting(expected, current.get("routing")), 502, "unconfirmed")
    return {"changed": True}


def _save_provider(access, state, ref, field, value):
    kind, i, j, _, _ = state.providers[ref]
    family = providers._ROUTES[kind][0]
    rows = deepcopy(state.doc["api-keys"][family])
    group = rows[i]
    if field == "priority" and family == providers._GROUP:
        # One group-wide priority would silently modify all sibling keys.
        check(len(group["keys"]) == 1, 403, "shared")
        group[field] = value
    else:
        group["keys"][j][field] = value
    check(not providers._group_problem(family, group, kind), 403, "shared")
    check(providers._direct_entry(family, group["keys"][j]), 403, "shared")
    native._check_provider_bindings(state.doc["api-keys"], {family: rows})
    current = _save(access, state, api.CONFIG + "/api-keys/" + family, "PUT", rows)
    saved = current.get("api-keys", {}).get(family) or []
    check(
        native._same_setting(providers._comparable(rows), providers._comparable(saved))
        and native._same_setting(current.get("routing", {}), state.persisted),
        502,
        "unconfirmed",
    )
    return {"changed": True}


def _save_value(access, state, data):
    ref = data["ref"]
    row = state.rows.get(ref)
    check(row, 409, "changed")
    field = "priority" if data["action"] == "routePriority" else "weight"
    value = data[field]
    check(type(value) is int and value != row[field])
    if field == "priority":
        check(-9999 <= value <= 9999)
    else:
        check(state.mode == WEIGHTED and 0 <= value <= 1_000_000)
        if value == 0 or row[field] <= 0:
            check("routeExclude" in access.allowed, 403, "exclusion")
        if value == 0:
            preview = state.confirm(access, data, ref)
            if preview:
                return preview
        else:
            check("ticket" not in data)
    if ref in state.accounts:
        return api._change_account(access, state.accounts[ref], data)
    return _save_provider(access, state, ref, field, value)


def perform(access, data):
    write = data["action"] != "routeView"
    lock = access.guard.pool_lock(access.cfg["id"]) if write and access.guard else nullcontext()
    with lock:
        state = Snapshot(access)
        if not write:
            return state.project()
        check(state.version == data["version"], 409, "changed")
        check(state.writable, 409, "unsupported")
        if data["action"] in ("routeMode", "routeAffinity"):
            return _save_policy(access, state, data)
        return _save_value(access, state, data)
