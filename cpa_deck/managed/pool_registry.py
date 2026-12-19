"""Single validated pool directory shared by Ops, lifecycle tasks and maintenance scripts."""

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from .settings import RESERVED_SLUGS, current
from .projection import publishable_label

REGISTRY_PATH = Path(current().paths.registry)
_RESERVED = RESERVED_SLUGS
_PORTS = range(current().site.new_port_first, current().site.new_port_last + 1)
_SLUG = re.compile(r"[a-z][a-z0-9]{1,19}")


def _ports(port):
    return {
        "port": port,
        "externalPort": port + 470,
        "containerPort": port + 10,
        "relayPort": port + 10000,
    }


def _slug(value):
    if not isinstance(value, str) or not _SLUG.fullmatch(value) or value in _RESERVED:
        raise ValueError("号池标识须为 2–20 位小写字母和数字，以字母开头且不能使用保留名称")
    return value


def _summary(value):
    if not isinstance(value, str) or len(value) > 100 or (value and not value.isprintable()):
        raise ValueError("号池说明限 100 个可显示字符")
    return value.strip()


def display_name(pool):
    return pool.get("displayName", pool.get("code", pool["slug"]).upper())


def _display(value):
    if (
        not publishable_label(value, 40)
        or value.strip() != value
        or value.isdecimal()
        or any(c in value for c in "<>\"'/\\")
    ):
        raise ValueError("显示名称限 1–40 个可显示字符，请勿使用敏感信息或纯数字")
    return value


def _addresses(entry, slug):
    code = _slug(entry.get("code", slug))
    retired = entry.get("retiredCodes", [])
    if (
        not isinstance(retired, list)
        or len(retired) > 256
        or any(_slug(key) != key for key in retired)
        or len(set(retired)) != len(retired)
        or code in retired
        or (code != slug and slug not in retired)
    ):
        raise ValueError("号池历史代号无效")
    return {code, *retired}


def validate_registry(data):
    if (
        not isinstance(data, dict)
        or set(data) != {"version", "pools"}
        or type(data["version"]) is not int
        or data["version"] != 1
        or not isinstance(data["pools"], list)
    ):
        raise ValueError("号池目录格式或版本无效")
    slugs, ports, pools = set(), {current().site.portal_port, current().site.port}, []
    names = {}
    for entry in data["pools"]:
        if not isinstance(entry, dict):
            raise ValueError("号池记录无效")
        slug = _slug(entry.get("slug"))
        port = entry.get("port")
        if (
            slug in slugs
            or entry.get("name") != slug.upper()
            or type(entry.get("enabled")) is not bool
        ):
            raise ValueError("号池标识重复、名称或启用状态无效")
        pinned = current().site.existing_ports
        if (
            type(port) is not int
            or (slug in pinned and pinned[slug] != port)
            or (port not in _PORTS and pinned.get(slug) != port)
        ):
            raise ValueError("号池端口不在分配范围")
        expected = _ports(port)
        if any(
            type(entry.get(key)) is not int or entry[key] != val or val in ports
            for key, val in expected.items()
        ):
            raise ValueError("号池端口冲突或映射无效")
        stamp = entry.get("billingIntroducedAt")
        try:
            if not isinstance(stamp, str) or not stamp.endswith("Z"):
                raise ValueError
            datetime.fromisoformat(stamp[:-1] + "+00:00")
        except ValueError:
            raise ValueError("号池计费启用时间无效") from None
        addresses = _addresses(entry, slug)
        title = _display(display_name(entry)) if "displayName" in entry else display_name(entry)
        for key in addresses | {title.casefold()}:
            if names.setdefault(key, slug) != slug or (key in pinned and key != slug):
                raise ValueError("代号或显示名称已被其他号池使用或保留")
        if set(entry) - {
            "slug",
            "name",
            "enabled",
            "billingIntroducedAt",
            "summary",
            *expected,
            "code",
            "displayName",
            "retiredCodes",
        }:
            raise ValueError("号池目录包含未知字段")
        pools.append({**entry, "summary": _summary(entry.get("summary", ""))})
        slugs.add(slug)
        ports.update(expected.values())
    if not any(row["enabled"] for row in pools):
        raise ValueError("至少保留一个启用中的号池")
    return {"version": 1, "pools": pools}


def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("号池目录包含重复字段")
    return obj


def load_registry(path=REGISTRY_PATH):
    return validate_registry(
        json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=_unique)
    )


def runtime_registry(path=None):
    return load_registry(REGISTRY_PATH if path is None else path)


def active_pools(path=None):
    return [pool for pool in runtime_registry(path)["pools"] if pool["enabled"]]


def registry_version(data):
    raw = json.dumps(
        validate_registry(data), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(raw.encode()).hexdigest()


def plan_request(data, request):
    if request.get("action") == "edit":
        if not {"summary", "displayName", "code"} <= request.keys():
            raise ValueError("请填写显示名称和号池代号")
        return plan_change(
            data,
            "edit",
            request.get("slug"),
            request["summary"],
            code=request["code"],
            display=request["displayName"],
        )
    if "displayName" in request or "code" in request:
        raise ValueError("号池操作无效")
    return plan_change(data, request.get("action"), request.get("slug"), request.get("summary", ""))


def plan_change(data, action, slug, summary="", *, code=None, display=None):
    result = validate_registry(data)
    slug, summary = _slug(slug), _summary(summary)
    rows = result["pools"]
    pool = next((row for row in rows if row["slug"] == slug), None)
    if action == "create":
        if pool:
            raise ValueError("该号池标识已保留或已存在，停用的号池可直接恢复")
        used = {row[key] for row in rows for key in _ports(0)}
        used.update({current().site.port, current().site.portal_port})
        for pinned in current().site.existing_ports.values():
            used.update(_ports(pinned).values())
        port = next((p for p in _PORTS if used.isdisjoint(_ports(p).values())), None)
        if port is None:
            raise ValueError("没有可分配的号池端口")
        pool = {
            "slug": slug,
            "name": slug.upper(),
            **_ports(port),
            "enabled": True,
            "summary": summary or f"{slug.upper()} 号池",
            "billingIntroducedAt": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        }
        rows.append(pool)
    elif action == "edit":
        if pool is None:
            raise ValueError("未找到该号池")
        code, display = _slug(code), _display(display)
        previous = pool.get("code", slug)
        if previous == code and display == display_name(pool) and pool["summary"] == summary:
            raise ValueError("号池信息没有变化")
        # Service identities, grants and data stay tied to the original slug.
        # A retired address can only return to its original pool.
        if previous != code:
            retired = [x for x in pool.get("retiredCodes", []) if x != code]
            pool["retiredCodes"] = [*retired, previous]
            if code != slug:
                pool["code"] = code
            else:
                pool.pop("code", None)
        if display == code.upper():
            pool.pop("displayName", None)
        else:
            pool["displayName"] = display
        pool["summary"] = summary
    elif action in ("enable", "disable") and not summary:
        if pool is None:
            raise ValueError("未找到该号池")
        if pool["enabled"] == (action == "enable"):
            raise ValueError("号池状态已变更，请刷新后重试")
        pool["enabled"] = action == "enable"
    else:
        raise ValueError("号池操作无效")
    return validate_registry(result), pool
