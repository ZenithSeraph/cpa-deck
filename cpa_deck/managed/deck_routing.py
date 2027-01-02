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
        # The enable draft and its options share one conditional native PATCH.
        # Turning affinity off must leave the saved options untouched.
        check(len(edits) == 1 or edits["enabled"] is True)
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
        # A compact edit vector is positional. Bind the displayed order and
        # pause state as well as the config tag, credentials, actor and pool.
        self.release = access.config_release
        self.version = access.ref(
            "routing",
            self.tag,
            self.release,
            [(ref, row["blocked"], row.get("protected")) for ref, row in self.rows.items()],
            sorted(self.live),
            self.exclusions,
            self.skipped,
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
    return current, tag


def _orderable(row):
    return not (row["disabled"] or row.get("protected") or row.get("groupPriority"))


def _levels(state):
    """Reset only the rows that may independently participate in ordering."""
    return [
        (ref, "priority", 0)
        for ref, row in state.rows.items()
        if row["priority"] and _orderable(row)
    ]


def _save_policy(access, state, data):
    if data["action"] == "routeAffinity":
        changes = _affinity_patch(state.settings, data["changes"])
    else:
        mode = data["mode"]
        check(mode in MODES and mode != state.mode)
        if mode == WEIGHTED:
            # No activation under stale or partially prepared native weights.
            check(not _plan(access, state, data), 409, "changed")
        if mode != "fill-first":
            check(not _levels(state), 409, "changed")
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
    current, tag = _save(access, state, api.CONFIG, "PATCH", {"routing": changes})
    expected = {**state.persisted, **changes}
    check(native._same_setting(expected, current.get("routing")), 502, "unconfirmed")
    # Check the effective tier on both distribution modes. A fill-first
    # draft also needs a fresh revision for its separate ordering step.
    ordering = changes.get("strategy") == "fill-first" and "routePriority" in access.allowed
    if changes.get("strategy") in ("round-robin", WEIGHTED) or ordering:
        # A config ETag cannot attest to credentials stored outside of config.
        # Reuse the read-back config and check the actual list once more.
        try:
            after = Snapshot(access, (current, tag))
            check(after.mode == changes["strategy"] and after.version != state.version)
            check(after.exclusions == state.exclusions)
            check(native._same_setting(current.get("api-keys"), state.doc.get("api-keys")))
            _verify_rows(state, after)
        except Exception:
            raise api.Refused(502, "unconfirmed") from None
        if ordering:
            return {"changed": True, "version": after.version}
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
    current, tag = _save(access, state, api.CONFIG + "/api-keys/" + family, "PUT", rows)
    saved = current.get("api-keys", {}).get(family) or []
    # CPA may omit a zero on serialization. Only the targeted field can
    # disappear, and only when that still resolves to zero (no inheritance).
    if field == "priority" and value == 0 and len(saved) == len(rows):
        target = group if family == providers._GROUP else group["keys"][j]
        actual = saved[i] if family == providers._GROUP else saved[i]["keys"][j]
        if field not in actual and (family == providers._GROUP or not group.get(field)):
            target.pop(field)
    check(
        native._same_setting(providers._comparable(rows), providers._comparable(saved))
        and native._same_setting(current.get("routing", {}), state.persisted),
        502,
        "unconfirmed",
    )
    return tag


def _save_value(access, state, data):
    ref = data["ref"]
    row = state.rows.get(ref)
    check(row, 409, "changed")
    value = data["weight"]
    check(type(value) is int and value != row["weight"])
    check(not row.get("protected"), 403, "protected")
    check(state.mode == WEIGHTED and 0 <= value <= 1_000_000)
    if value == 0 or row["weight"] <= 0:
        check("routeExclude" in access.allowed, 403, "exclusion")
    if value == 0:
        preview = state.confirm(access, data, ref)
        if preview:
            return preview
    else:
        check("ticket" not in data)
    if ref in state.accounts:
        return api._change_account(access, state.accounts[ref], data)
    _save_provider(access, state, ref, "weight", value)
    return {"changed": True}


def _plan(access, state, data):
    """Validate the whole proposal before dispatching even the first change."""
    if data["action"] == "routeLevel":
        mode = data["mode"]
        check(mode in ("round-robin", WEIGHTED))
        if (mode == WEIGHTED) != (state.mode == WEIGHTED) and state.exclusions:
            check("routeExclude" in access.allowed, 403, "exclusion")
        return _levels(state)
    order = data["action"] == "routeOrder"
    field = "priority" if order else "weight"
    values = data["priorities" if order else "weights"]
    check(type(values) is list and len(values) == len(state.rows))
    check(state.mode == "fill-first" if order else state.mode != WEIGHTED, 409, "changed")
    if not order and state.exclusions:
        check("routeExclude" in access.allowed, 403, "exclusion")
    if data["action"] == "routePrepare" and _levels(state):
        check("routePriority" in access.allowed, 403, "denied")
    changes = []
    for row, value in zip(state.rows.values(), values):
        check(type(value) is int)
        if row.get("protected") or (order and not _orderable(row)):
            check(row[field] == value, 403, "protected" if row.get("protected") else "shared")
            continue
        if order:
            if value != row[field]:
                check(-9999 <= value <= 9999)
        else:
            check(0 <= value <= 1_000_000)
            if value == 0 or row[field] <= 0:
                check("routeExclude" in access.allowed, 403, "exclusion")
        if row[field] != value:
            changes.append((row["ref"], field, value))
    return changes


def _verify_rows(state, after, ref=None, field=None, value=None):
    # A config write changes every provider ref. Compare actual account
    # identities even when the actor sees only anonymous display labels.
    check(after.release == state.release and after.skipped == state.skipped)
    check(len(after.rows) == len(state.rows))
    for before, saved in zip(state.rows.values(), after.rows.values()):
        key, new_key = before["ref"], saved["ref"]
        expected = {**before, "ref": new_key}
        if key == ref:
            expected[field] = value
        check(expected == saved and (key in state.live) == (new_key in after.live))
        if key in state.accounts:
            if key != ref:
                check(key == new_key)
            else:
                old, new = state.accounts[key], after.accounts[new_key]
                check(all(old.get(k) == new.get(k) for k in ("name", "auth_index", "id")))
        else:
            check(state.providers[key][:3] == after.providers[new_key][:3])


def _step(access, state, data):
    # Native credentials and the routing config have separate write contracts.
    # One explicit confirmation writes one row. Never loop or retry a write.
    changes = _plan(access, state, data)
    check(changes)
    ref, field, value = changes[0]
    if data["action"] == "routeLevel":
        index = data["index"]
        check(type(index) is int and 0 <= index < len(state.rows))
        check(list(state.rows)[index] == ref, 409, "changed")
    tag = state.tag
    if ref in state.accounts:
        action = "routePriority" if field == "priority" else "routeWeight"
        api._change_account(access, state.accounts[ref], {"action": action, field: value})
    else:
        tag = _save_provider(access, state, ref, field, value)
    try:
        after = Snapshot(access)
        check(
            after.tag == tag
            and after.version != state.version
            and native._same_setting(after.persisted, state.persisted)
        )
        _verify_rows(state, after, ref, field, value)
        check(len(_plan(access, after, data)) == len(changes) - 1)
    except Exception:
        # The native write may have been committed. Do not offer another step.
        raise api.Refused(502, "unconfirmed") from None
    return {"changed": True, "version": after.version}


def perform(access, data):
    write = data["action"] != "routeView"
    lock = access.guard.pool_lock(access.cfg["id"]) if write and access.guard else nullcontext()
    with lock:
        state = Snapshot(access)
        if not write:
            return state.project()
        check(state.version == data["version"], 409, "changed")
        check(state.writable, 409, "unsupported")
        if data["action"] in ("routePrepare", "routeOrder", "routeLevel"):
            return _step(access, state, data)
        if data["action"] in ("routeMode", "routeAffinity"):
            return _save_policy(access, state, data)
        return _save_value(access, state, data)
