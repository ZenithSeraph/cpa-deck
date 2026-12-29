"""Change only CPA's all-model service_tier filter. Billing is informational."""

import json

from ..cpa_api import response_etag
from . import native_management as native
from .deck_upstream import CONFIG, check, config_snapshot, wire_body

_TIER = "service_tier"
_FILTER = CONFIG + "/requests/payload/filter"
_MAPPINGS = ("default", "default-raw", "override", "override-raw")
_LIMIT = 4096
_BLOCK = {"models": [{"name": "*"}], "params": [_TIER]}
_BLOCK_SIZE = len(json.dumps(_BLOCK, separators=(",", ":")))


def _unrelated(path):
    if not isinstance(path, str) or not path.strip():
        return False
    # Do not reinterpret an escaped, nested or patterned tier selector.
    path = path.strip().casefold()
    return (
        _TIER not in path
        and path not in ("request", "interaction")
        and not any(x in path for x in ("*", "?", "\\"))
    )


def _growth(doc, allowed, count):
    """Extra bytes in CPA's compact config when the tier rule stands alone."""
    if "requests" not in doc:
        return _BLOCK_SIZE + len(',"requests":{"payload":{"filter":[]}}')
    requests = doc["requests"]
    if "payload" not in requests:
        return _BLOCK_SIZE + len('"payload":{"filter":[]}') + bool(requests)
    payload = requests["payload"]
    if "filter" not in payload:
        return _BLOCK_SIZE + len('"filter":[]') + bool(payload)
    original = len(payload["filter"])
    if allowed:
        return _BLOCK_SIZE + bool(original)
    # An existing dedicated rule already fits. Splitting a mixed rule adds
    # a comma and a rule, but removes a comma and the quoted tier name.
    return 0 if count == original else _BLOCK_SIZE - len(json.dumps(_TIER))


def _fits_reply(doc, encoded, received, growth, limit):
    # Never replace the actual GET byte count with the size of parsed values.
    # In particular, 0.000001 can shrink to 1e-06 when re-encoded in Python.
    if type(received) is not int or received <= 0 or received + growth > limit:
        return False
    # Small replies have room even with six-byte escapes and missing parents.
    # Avoid serializing the rest of an ordinary config just to count it.
    if received * 6 + 256 <= limit:
        return True
    # Near the limit also budget for ASCII and HTML escaping. Reuse the
    # encoded filters and count the empty list in the projection only once.
    rest = json.dumps({**doc, "requests": _request_settings(doc, [])}, allow_nan=False)
    size = len(rest) - 2 + len(encoded)
    if size > limit:
        return False
    escaped = sum(rest.count(c) + encoded.count(c.encode()) for c in "<>&")
    return size + 5 * escaped <= limit


def _policy(doc, limit, received):
    """Return state and inverse, (state, None) for capacity, or None for custom rules."""
    if "payload" in doc:
        return None
    requests = doc.get("requests", {})
    payload = requests.get("payload", {}) if isinstance(requests, dict) else None
    if not isinstance(payload, dict) or payload.keys() - {*_MAPPINGS, "replace", "filter"}:
        return None
    for kind, rules in payload.items():
        if not isinstance(rules, list) or len(rules) > _LIMIT:
            return None
        if kind == "filter":
            continue
        for rule in rules:
            if not isinstance(rule, dict):
                return None
            if kind == "replace":
                target = rule.get("target")
                paths = target.get("paths") if isinstance(target, dict) else None
                if not isinstance(paths, list) or not paths:
                    return None
            else:
                paths = rule.get("params")
                if not isinstance(paths, dict):
                    return None
            if not all(_unrelated(path) for path in paths):
                return None

    updated = []
    allowed = True
    for rule in payload.get("filter", []):
        if not isinstance(rule, dict) or rule.keys() != {"models", "params"}:
            return None
        models, paths = rule["models"], rule["params"]
        if (
            not isinstance(models, list)
            or not models
            or not isinstance(paths, list)
            or not paths
            or not all(
                isinstance(m, dict) and isinstance(m.get("name"), str) and m["name"].strip()
                for m in models
            )
        ):
            return None
        if not all(path == _TIER or _unrelated(path) for path in paths):
            return None
        if _TIER not in paths:
            updated.append(rule)
            continue
        if (
            not allowed
            or paths.count(_TIER) != 1
            or models not in ([{"name": "*"}], [{"name": "*", "protocol": ""}])
        ):
            return None
        allowed = False
        if len(paths) > 1:
            updated.append({**rule, "params": [path for path in paths if path != _TIER]})
    # The blocked form is the longer direction, including after splitting a
    # mixed rule. Check both the count and the actual encoded write limit.
    if len(updated) >= _LIMIT:
        return allowed, None
    updated.append(_BLOCK)
    encoded = wire_body(updated)
    if len(encoded) > native.MAX_BODY or not _fits_reply(
        doc, encoded, received, _growth(doc, allowed, len(updated)), limit
    ):
        return allowed, None
    if not allowed:
        updated.pop()
    return allowed, updated


def _request_settings(doc, filters=None):
    # _policy already rejected null and malformed paths. A missing list is
    # equivalent to an empty list, including when deleting the last rule.
    requests = doc.get("requests", {})
    payload = requests.get("payload", {})
    if filters is None:
        filters = payload.get("filter", [])
    return {**requests, "payload": {**payload, "filter": filters}}


def _billing(doc):
    plugins = doc.get("plugins")
    if not isinstance(plugins, dict) or plugins.get("enabled") is not True:
        return None
    configs = plugins.get("configs")
    plugin = configs.get("cpa-key-billing") if isinstance(configs, dict) else None
    if not isinstance(plugin, dict) or plugin.get("enabled") is not True:
        return None
    value = plugin.get("codex_fast_mode_billing", False)
    return value if type(value) is bool else None


def perform(access, data):
    doc, tag = config_snapshot(access, short=True)
    check(type(doc.get("config-version")) is int and doc["config-version"] == 8, 502, "unavailable")
    if access.client is None:
        limit = native.MAX_RESPONSE
    else:
        from ..native import MAX_RESPONSE

        limit = MAX_RESPONSE
    policy = _policy(doc, limit, access.config_size)
    if policy is None or policy[1] is None:
        check(data["action"] == "fast", 409, "changed")
        return {"custom": True} if policy is None else {"capacity": True}
    enabled, filters = policy
    billing = _billing(doc) if access.billing else None
    version = access.ref("fast", access.cfg["port"], tag, enabled, billing)
    if data["action"] == "fast":
        return {"enabled": enabled, "billing": billing, "version": version}

    check(data["version"] == version and data["enabled"] is not enabled, 409, "changed")
    reply, fields = access.local(_FILTER, "PUT", filters, {"If-Match": tag}, short=True)
    new_tag = response_etag(fields)
    check(
        reply.get("status") == "ok"
        and type(reply.get("config-version")) is int
        and reply.get("config-version") == 8
        and new_tag
        and new_tag != tag,
        502,
        "unconfirmed",
    )
    current, observed = config_snapshot(access, short=True)
    state = _policy(current, limit, access.config_size)
    check(
        observed == new_tag
        and type(current.get("config-version")) is int
        and current["config-version"] == 8
        and state is not None
        and state[1] is not None
        and state[0] is data["enabled"]
        and native._same_setting(_request_settings(current), _request_settings(doc, filters))
        and native._same_setting(current.get("plugins"), doc.get("plugins")),
        502,
        "unconfirmed",
    )
    return {"changed": True, "enabled": state[0]}
