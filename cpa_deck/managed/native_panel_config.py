"""Configuration fields exposed by the pool portal's native visual editor."""

import ipaddress
import json


# Native field ID, YAML path, visual tabs, minimum read and write role.
# No credentials, provider maps, paths or user-supplied header names are projected.
FIELDS = (
    ("routingStrategy", "routing.strategy", "network", "pool", "pool", str),
    ("forceModelPrefix", "routing.force-model-prefix", "network", "pool", "pool", bool),
    ("host", "server.host", "common connectivity", "global", None, str),
    ("port", "server.port", "common connectivity", "global", None, int),
    ("discoveryEnabled", "server.discovery.enabled", "connectivity", "global", None, bool),
    ("debug", "observability.logs.debug", "common logging", "global", None, bool),
    ("loggingToFile", "observability.logs.logging-to-file", "common logging", "global", None, bool),
    (
        "logsMaxTotalSizeMb",
        "observability.logs.logs-max-total-size-mb",
        "logging",
        "global",
        None,
        int,
    ),
    (
        "errorLogsMaxFiles",
        "observability.logs.error-logs-max-files",
        "logging",
        "global",
        None,
        int,
    ),
    (
        "usageStatisticsEnabled",
        "observability.usage.usage-statistics-enabled",
        "logging",
        "global",
        None,
        bool,
    ),
    ("disableCooling", "routing.cooldown.disable-cooling", "network", "global", None, bool),
    ("requestRetry", "routing.retry.request-retry", "network", "global", "global", int),
    (
        "maxRetryCredentials",
        "routing.retry.max-retry-credentials",
        "network",
        "global",
        "global",
        int,
    ),
    ("maxRetryInterval", "routing.retry.max-retry-interval", "network", "global", "global", int),
    (
        "streamingKeepaliveSeconds",
        "requests.streaming.keepalive-seconds",
        "streaming",
        "global",
        "global",
        int,
    ),
    (
        "streamingBootstrapRetries",
        "requests.streaming.bootstrap-retries",
        "streaming",
        "global",
        "global",
        int,
    ),
    (
        "streamingNonstreamKeepalive",
        "requests.nonstream-keepalive-interval",
        "streaming",
        "global",
        "global",
        int,
    ),
)
BY_PATH = {path: (write, kind) for _, path, _, _, write, kind in FIELDS}
STRATEGIES = {"round-robin", "weighted-round-robin", "fill-first", "wrr"}


def permitted(level, full):
    return level == "pool" or (level == "global" and full)


def _leaf(document, parts):
    for key in parts:
        if not isinstance(document, dict):
            return None
        document = document.get(key)
    return document


def render(document, full):
    if not isinstance(document, dict) or document.get("config-version") != 8:
        raise ValueError("Expected a v8 configuration")
    projected = {"config-version": 8}
    fields, editable = {}, []
    for field, path, tabs, read, write, kind in FIELDS:
        if not permitted(read, full):
            continue
        fields[field] = tabs.split()
        if permitted(write, full):
            editable.append(field)
        parts = path.split(".")
        value = _leaf(document, parts)
        if type(value) is not kind:
            continue
        if field == "routingStrategy" and value not in STRATEGIES:
            continue
        if field == "host" and value not in ("", "localhost"):
            try:
                ipaddress.ip_address(value)
            except ValueError:
                continue
        dest = projected
        for key in parts[:-1]:
            dest = dest.setdefault(key, {})
        dest[parts[-1]] = value
    keys = _leaf(document, ("access", "api-keys"))
    policy = {"fields": fields, "editable": editable}
    if isinstance(keys, list):
        policy["keyCount"] = len(keys)
    if full:
        # These operational flags are useful in the read-only YAML, even when the
        # released visual editor has no matching control. Opaque sections stay private.
        for path in (
            "requests.streaming.send-keepalive-before-ft",
            "management.allow-remote",
            "management.disable-control-panel",
            "plugins.enabled",
            "observability.logs.request-log",
        ):
            parts = path.split(".")
            value = _leaf(document, parts)
            if type(value) is bool:
                dest = projected
                for key in parts[:-1]:
                    dest = dest.setdefault(key, {})
                dest[parts[-1]] = value
    note = "# 已隐藏客户密钥、上游凭据、代理地址和插件私有参数。\n"
    import yaml

    display = note + yaml.safe_dump(projected, allow_unicode=True, sort_keys=False)
    return display.encode("utf-8"), json.dumps(policy, separators=(",", ":"))


def check_patch(payload, full, prefix=()):
    if not isinstance(payload, dict) or not payload or len(prefix) > 3:
        raise ValueError("请选择要修改的配置项")
    for key, value in payload.items():
        # Nested mappings address individual settings. Dotted and slashed keys are invalid.
        if not isinstance(key, str) or "." in key or "/" in key:
            raise PermissionError("此字段不在当前管理员的编辑范围内")
        parts = (*prefix, key)
        path = ".".join(parts)
        if path not in BY_PATH:
            if not any(name.startswith(path + ".") for name in BY_PATH):
                raise PermissionError("此字段不在当前管理员的编辑范围内")
            check_patch(value, full, parts)
            continue
        level, kind = BY_PATH[path]
        if not permitted(level, full):
            raise PermissionError("此字段不在当前管理员的编辑范围内")
        if (
            type(value) is not kind
            or (kind is int and not -(2**63) <= value < 2**63)
            or (kind is str and value not in STRATEGIES)
        ):
            raise ValueError("配置值的类型或取值不正确")
