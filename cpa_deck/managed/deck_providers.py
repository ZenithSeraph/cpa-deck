"""Pinned provider forms and checks for Deck, independent of the vendor console."""

from collections import Counter
import copy
import json
import re

from .. import permissions
from ..cpa_api import response_etag
from . import native_management as native, provider_checks as probes
from .deck_upstream import Refused, check, model_id, text

CONFIG = "/v8/management/config"
_GROUP = "openai-compatibility"
# The client selects an identifier, never a destination, header or request body.
TYPES = {
    "deepseek": (_GROUP, "https://api.deepseek.com/v1", "DeepSeek"),
    "openai": (_GROUP, "https://api.openai.com/v1", "OpenAI"),
    "moonshot": (_GROUP, "https://api.moonshot.ai/v1", "Moonshot"),
    "moonshotCN": (_GROUP, "https://api.moonshot.cn/v1", "Moonshot CN"),
    "kimi": (_GROUP, "https://api.kimi.com/v1", "Kimi"),
    "xai": ("xai", "https://api.x.ai/v1", "xAI"),
    "codex": ("codex", "https://api.openai.com/v1", "Codex"),
    "claude": ("claude", "https://api.anthropic.com/v1", "Claude"),
    "gemini": ("gemini", "https://generativelanguage.googleapis.com/v1beta", "Gemini"),
}


def catalogue():
    return [
        {"id": code, "name": name, "base": base, "group": family == _GROUP}
        for code, (family, base, name) in TYPES.items()
    ]


def _snapshot(access):
    doc, headers = access.local(CONFIG)
    tag = response_etag(headers)
    check(
        isinstance(doc.get("api-keys", {}), dict)
        and isinstance(tag, str)
        and re.fullmatch(r'"[0-9a-f]{64}"', tag),
        502,
        "unavailable",
    )
    return doc, tag


def _target(family, group):
    base = group.get("base-url") or group.get("base_url") or ""
    if not isinstance(base, str) or "base-url" in group and "base_url" in group:
        return None
    base = base.rstrip("/")
    for code, (key, address, _) in TYPES.items():
        if key != family:
            continue
        if base in (address, address.rsplit("/", 1)[0]) or not base and family != _GROUP:
            return code
    return None


def _model_list(group):
    models = group.get("models")
    if models is None:
        return []
    if not isinstance(models, list) or len(models) > 4096:
        return None
    result = []
    for item in models:
        name = item.get("name") if isinstance(item, dict) else item
        if not model_id(name):
            return None
        result.append(name)
    return result


def _overrides(family, item):
    # An explicit [] overrides the group, whereas null inherits it.
    return family != _GROUP and item.get("models") is not None


def _locked_models(family, group, item):
    return (
        len(group["keys"]) != 1
        or _overrides(family, item)
        or any(not isinstance(model, dict) for model in group.get("models") or [])
    )


def _group_problem(family, group, kind):
    if not kind:
        return "target"
    if any(group.get(k) for k in ("headers", "proxy-url", "proxy_url")):
        return "transport"
    if group.get("api-key-entries") or group.get("api_key"):
        return "format"
    entries = group.get("keys")
    if not isinstance(entries, list) or not entries or len(entries) > 4096:
        return "entries"
    if _model_list(group) is None or not text(group.get("name", ""), 100):
        return "format"
    try:
        native._check_provider_list(family, [], [group])
    except native.NativeError:
        return "advanced"
    # Never display a label containing an existing credential.
    if group.get("name") and any(
        isinstance(entry, dict)
        and isinstance(entry.get("api-key"), str)
        and entry["api-key"]
        and not _separate_label(entry["api-key"], group["name"])
        for entry in entries
    ):
        return "format"
    return None


def _entries(access, doc, tag):
    records = {}
    omitted = Counter()
    for family, groups in doc.get("api-keys", {}).items():
        if not groups:
            continue
        check(isinstance(groups, list) and len(groups) <= 4096, 502, "unavailable")
        for i, row in enumerate(groups):
            check(isinstance(row, dict), 502, "unavailable")
            kind = _target(family, row)
            reason = _group_problem(family, row, kind)
            if reason:
                omitted["groups"] += 1
                omitted[reason] += 1
                if isinstance(row.get("keys"), list):
                    omitted["groupKeys"] += len(row["keys"])
                else:
                    omitted["unknown"] += 1
                continue
            for j, item in enumerate(row["keys"]):
                if (
                    not isinstance(item, dict)
                    or not isinstance(item.get("api-key"), str)
                    or not probes._TOKEN.fullmatch(item["api-key"])
                    or item.get("api_key")
                    or (_overrides(family, item) and _model_list(item) is None)
                    or any(
                        item.get(k)
                        for k in ("proxy-url", "proxy_url", "base-url", "base_url", "headers")
                    )
                ):
                    omitted["individual"] += 1
                    continue
                ref = access.ref("provider", tag, family, i, j)
                records[ref] = kind, i, j, row, item
                check(len(records) <= 4096, 502, "unavailable")
    return records, omitted


def _inventory(access, records, omitted, tag):
    rows = []
    model_groups = []
    positions = {}
    named_groups = {}
    for ref, (kind, i, j, group, entry) in records.items():
        family, _, label = TYPES[kind]
        count = len(group["keys"])
        row = {
            "ref": ref,
            "type": kind,
            "name": group.get("name") or label,
            "disabled": bool(group.get("disabled") or entry.get("disabled")),
            "position": j + 1,
            "count": count,
        }
        if not access.allowed.isdisjoint(permissions.PROVIDER):
            key = entry["api-key"]
            row["suffix"] = key[-4:] if len(key) > 8 else ""
            if _locked_models(family, group, entry):
                row["modelsLocked"] = True
            if _overrides(family, entry):
                row["models"] = _model_list(entry)
                row["ownModels"] = True
            if count == 1:
                if "models" not in row:
                    row["models"] = _model_list(group)
            else:
                # A large group can have hundreds of keys pointing at the same
                # catalog. This response-local index is never a write target.
                if (family, i) not in positions:
                    positions[family, i] = len(model_groups)
                    model_groups.append(_model_list(group))
                row["modelGroup"] = positions[family, i]
        rows.append(row)
        siblings = named_groups.setdefault(row["name"].casefold(), {})
        siblings.setdefault((family, i), []).append(row)
    # Selection and confirmation both use ref. The ordinal only disambiguates
    # similar labels, including when the viewer cannot see a key suffix.
    for siblings in named_groups.values():
        if len(siblings) > 1:
            for number, group_rows in enumerate(siblings.values(), 1):
                for row in group_rows:
                    row["groupNumber"] = number
    skipped = omitted["groups"] + omitted["individual"]
    result = {"providers": rows, "skipped": skipped, "version": access.ref("config", tag)}
    if access.owner and skipped:
        # Only static categories and counts. Keep custom URLs, labels, headers
        # and all unsupported credential data inside the native console.
        result["nativeOnly"] = dict(omitted)
    if model_groups:
        result["modelGroups"] = model_groups
    return result


def _check_key(access, key, doc):
    check(
        isinstance(key, str)
        and probes._TOKEN.fullmatch(key)
        and key not in (access.secret, "ops-portal-session")
    )
    clients = (doc.get("access") or {}).get("api-keys") or []
    check(
        isinstance(clients, list) and all(isinstance(s, str) and key != s.strip() for s in clients),
        403,
        "denied",
    )


def _separate_label(key, label):
    # Catch a key pasted into a field that will be displayed in clear text.
    return label != key and (len(key) < 8 or key not in label)


def _models(values, key, required=False):
    check(
        isinstance(values, list)
        and len(values) <= 256
        and all(map(model_id, values))
        and len(set(values)) == len(values)
        and (values or not required)
        and all(_separate_label(key, value) for value in values)
    )
    return [{"name": name} for name in values]


def _new(kind, data, rows):
    family, base, _ = TYPES[kind]
    key = data["key"]
    models = _models(data["models"], key, family == _GROUP)
    if family == _GROUP:
        name = data["name"]
        check(
            text(name, 80)
            and name.strip() == name
            and name
            and not any(c in name for c in "/\\?#@%")
            and _separate_label(key, name)
        )
        check(
            all(str(g.get("name") or "").casefold() != name.casefold() for g in rows), 409, "name"
        )
        return {"name": name, "base-url": base, "keys": [{"api-key": key}], "models": models}
    check(data["name"] == "")
    return {"keys": [{"api-key": key}], **({"models": models} if models else {})}


def _comparable(rows):
    # CPA fills the computed credential index after adding or rotating a key.
    # Do not ignore any user-set field, including sibling order and key material.
    result = copy.deepcopy(rows)
    for row in result:
        for item in [row, *(row.get("keys") or [])]:
            index = item.get("auth_index")
            if isinstance(index, str) and re.fullmatch(r"[0-9a-f]{16}", index):
                del item["auth_index"]
    return result


def _change(access, data, doc, tag, current):
    action = data["action"]
    addition = action == "providerAdd"
    if addition:
        check(data["version"] == access.ref("config", tag), 409, "changed")
        kind = data["type"]
    else:
        kind, i, j, old, entry = current
    check(isinstance(kind, str) and kind in TYPES)
    family = TYPES[kind][0]
    rows = copy.deepcopy(doc.get("api-keys", {}).get(family) or [])
    if addition or action == "providerAppend" or data.get("key") != "" and action == "providerEdit":
        token = data["key"]
        _check_key(access, token, doc)
        if not addition:
            check(_separate_label(token, old.get("name") or ""))
            if action == "providerAppend":
                check(all(_separate_label(token, name) for name in _model_list(old)))
        existing = probes.bindings(doc.get("api-keys", {}))
        check(
            token not in existing or action == "providerEdit" and token == entry["api-key"],
            409,
            "key",
        )
    if addition:
        rows.append(_new(kind, data, rows))
    elif action == "providerAppend":
        rows[i]["keys"].append({"api-key": data["key"]})
    elif action == "providerDelete":
        if len(rows[i]["keys"]) > 1:
            del rows[i]["keys"][j]
        else:
            del rows[i]
    else:
        group = rows[i]
        if data["models"] is None:
            # A credential-only rotation preserves the entire original catalog,
            # even when it exceeds the limit for an interactive model edit.
            check(
                data["key"]
                and all(_separate_label(data["key"], name) for name in _model_list(group))
                and (
                    not _overrides(family, entry)
                    or all(_separate_label(data["key"], name) for name in _model_list(entry))
                )
            )
        else:
            check(not _locked_models(family, group, entry), 403, "shared")
            model_values = _models(
                data["models"], data["key"] or entry["api-key"], family == _GROUP
            )
            if data["key"]:
                check(all(_separate_label(entry["api-key"], name) for name in data["models"]))
        if data["models"] is not None and data["models"] != _model_list(group):
            check(len(group["keys"]) == 1, 403, "shared")
            # Preserve model aliases and custom metadata. Removing a customized
            # mapping is an owner edit, not an incidental consequence of typing.
            previous = {m["name"]: m for m in group.get("models") or []}
            check(
                len(previous) == len(group.get("models") or [])
                and all(
                    k in data["models"] or not (set(v) - {"name"}) for k, v in previous.items()
                ),
                403,
                "shared",
            )
            group["models"] = [previous.get(m["name"], m) for m in model_values]
        target = group["keys"][j]
        if data["key"] and data["key"] != target["api-key"]:
            target.pop("auth_index", None)
            target["api-key"] = data["key"]
        check(not native._same_setting(group, old))
    try:
        # The typed action and every changed field were authorized separately.
        # Only the reconstructed provider section enters the native safety check.
        native._check_pool_changes({"api-keys": {family: rows}}, doc, granted=("providers",))
    except native.NativeError:
        raise Refused(403, "shared") from None
    access.local(CONFIG + "/api-keys/" + family, "PUT", rows, {"If-Match": tag})
    latest, _ = _snapshot(access)
    saved = latest.get("api-keys", {}).get(family) or []
    check(native._same_setting(_comparable(rows), _comparable(saved)), 502, "unconfirmed")
    return {"changed": True}


def _form(kind, key, model):
    family, base, _ = TYPES[kind]
    headers = {"Authorization": "Bearer " + key}
    if family == "claude":
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
    if family == "gemini":
        headers = {"x-goog-api-key": key}
    if model is None:
        return {"method": "GET", "url": base + "/models", "header": headers}
    check(model_id(model))
    if family == "gemini":
        model = model.removeprefix("models/")
        url = base + "/models/" + model + ":generateContent"
        body = {
            "contents": [{"parts": [{"text": "Hi"}]}],
            "generationConfig": {"maxOutputTokens": 8},
        }
    elif family == "claude":
        url = base + "/messages"
        body = {"model": model, "max_tokens": 8, "messages": probes._HI}
    elif family == "codex":
        url = base + "/responses"
        body = {"model": model, "input": "Hi", "stream": False}
    else:
        url = base + "/chat/completions"
        body = {"model": model, "messages": probes._HI, "stream": False, "max_tokens": 5}
    headers["Content-Type"] = "application/json"
    return {"method": "POST", "url": url, "header": headers, "data": json.dumps(body)}


def _probe(access, doc, tag, data, current):
    if current:
        kind, _, _, row, item = current
        check(not (row.get("disabled") or item.get("disabled")), 403, "denied")
        key = item["api-key"]
    else:
        kind, key = data["type"], data["key"]
        check(isinstance(kind, str) and kind in TYPES)
    _check_key(access, key, doc)
    testing = data["action"] in ("test", "savedTest")
    model = data.get("model")
    check(not testing or (model_id(model) and _separate_label(key, model)))
    try:
        request = _form(kind, key, model)
        probe, _, body = probes.prepare(request, access.secret, native._parse_json)
        probes.check_origin(doc, body["url"], key)
    except ValueError:
        raise Refused(403, "denied") from None

    def before_send():
        # The credential may have been rotated while connecting. Revalidate
        # the original config and actor, without holding a lock across TLS.
        check(_snapshot(access)[1] == tag, 409, "changed")
        access.verify()

    def send():
        result = probes.result(
            probe,
            probes.exchange(body, access.verify, before_send=before_send),
            (key, access.secret),
            native._parse_json,
        )
        status = result["status_code"]
        # A provider timeout or server error does not establish that a
        # billable request was refused. Never offer an automatic replay.
        if status >= 500 or status == 408:
            raise Refused(502, "unconfirmed" if testing else "unavailable")
        check(status != 429, 502, "throttled")
        check(status < 300, 502, "refused")
        return result["body"]

    if testing:
        return access.test(data, model, send)
    payload = send()
    field, identifier = ("models", "name") if probe == "gemini-models" else ("data", "id")
    return {"models": list(dict.fromkeys(row[identifier] for row in payload[field]))}


def perform(access, data):
    action = data["action"]
    doc, tag = _snapshot(access)
    current = None
    if action == "providers" or "ref" in data:
        records, omitted = _entries(access, doc, tag)
        if action == "providers":
            return _inventory(access, records, omitted, tag)
        current = records.get(data["ref"])
        check(current, 409, "changed")
    if action == "providerReveal":
        key = current[-1]["api-key"]
        _check_key(access, key, doc)
        return {"secret": key}
    if action in ("providerAdd", "providerAppend", "providerDelete", "providerEdit"):
        return _change(access, data, doc, tag, current)
    return _probe(access, doc, tag, data, current)
