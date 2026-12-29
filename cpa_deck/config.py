"""Fail closed on unsupported options. No credentials in TOML or environment variables."""

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
import os
import re
import stat
import tomllib

from .managed.settings import ValidationError, validate_timezone

SLUG = re.compile(r"[a-z][a-z0-9-]{0,35}")
LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
HOST = rf"(?:{LABEL}\.)+[a-z]{{2,63}}"


class ConfigError(ValueError):
    """A fixed, non-secret diagnostic safe to display in the CLI."""


def check(condition, reason="invalid configuration"):
    if not condition:
        raise ConfigError(reason)


def email(text):
    check(isinstance(text, str) and len(text) <= 254, "invalid email")
    text = text.strip().lower()
    check(re.fullmatch(rf"[a-z0-9_+%.-]{{1,64}}@{HOST}", text), "invalid email")
    return text


def label(value):
    check(
        isinstance(value, str) and 1 <= len(value.strip()) <= 48 and value.isprintable(),
        "invalid label",
    )
    return value.strip()


def strict(entry, allowed, required=()):
    check(
        type(entry) is dict and set(required) <= entry.keys() <= set(allowed),
        "unknown or missing field",
    )


def absolute(value):
    check(type(value) is str and Path(value).is_absolute(), "expected absolute path")
    return Path(value)


def credential(path, legacy=False):
    path = absolute(path)
    mode = path.stat().st_mode
    check(
        not path.is_symlink() and stat.S_ISREG(mode) and path.stat().st_size <= 4096,
        "invalid credential file",
    )
    if os.name == "posix":
        check(not mode & 0o037, "credential permissions must be 0600 or 0640")
    secret = path.read_text(encoding="utf-8").rstrip("\r\n")
    check(
        (legacy and re.fullmatch(r"[ -~]{1,4096}", secret) and secret.strip())
        or (re.fullmatch(r"[!-~]{16,4096}", secret) and len(set(secret)) >= 8),
        "use a strong, single-line credential",
    )
    return secret


def port(value):
    check(type(value) is int and 1024 <= value <= 65535, "invalid port")
    return value


def keeper_base(value):
    """Normalize APP_BASE_PATH once. A host, query or alternate login URL is never accepted."""
    check(
        type(value) is str
        and len(value) <= 256
        and not value.rstrip("/").lower().endswith("/api/v1")
        and (
            value in ("", "/")
            or re.fullmatch(r"(?:/[A-Za-z0-9_~-]+(?:\.[A-Za-z0-9_~-]+)*)+/?", value)
        ),
        "invalid Keeper base path",
    )
    return value.rstrip("/")


@dataclass(frozen=True)
class Pool:
    id: str
    name: str
    port: int
    secret: str = field(repr=False)
    keys_write: bool = False
    billing: bool = False
    billing_write: bool = False
    ledger: Path | None = None
    history_start: str | None = None
    retention_days: int | None = None
    keeper_port: int | None = None
    keeper_secret: str | None = field(default=None, repr=False)
    keeper_db: Path | None = None
    links: dict = field(default_factory=dict)
    public_slug: str | None = None
    public_name: str | None = None
    public_models: tuple = ()
    public_quota: bool = False
    public_ranking: bool = False
    public_aliases: bool = False
    enabled: bool = True
    billing_namespace: str = ""
    api_url: str = ""
    banked_reset: bool = False
    codex_login: bool = False
    keeper_base_path: str = ""
    upstream: bool = False
    keeper_refresh: bool = False
    quota_guard: bool = False

    @property
    def number(self):
        return str(self.port)


@dataclass(frozen=True)
class Config:
    admin_host: str
    public_host: str | None
    issuer: str
    audience: str
    state: Path
    port: int
    pools: dict
    tibosay: bool = False
    timezone: str = "Etc/UTC"


def pool_config(row):
    required = {"id", "name", "port", "management_file"}
    bools = {
        "keys_write",
        "banked_reset",
        "codex_login",
        "upstream",
        "keeper_refresh",
        "quota_guard",
        "billing",
        "billing_write",
        "public_quota",
        "public_ranking",
        "public_aliases",
        "enabled",
    }
    optional = {
        "legacy_credentials",
        "keeper_base_path",
        "billing_namespace",
        "api_url",
        "ledger",
        "history_start",
        "retention_days",
        "links",
        "public_slug",
        "public_name",
        "public_models",
    }
    keeper = {"keeper_port", "keeper_file", "keeper_db"}
    strict(row, required | bools | optional | keeper, required)
    check(all(type(row[k]) is bool for k in bools & row.keys()))
    check(SLUG.fullmatch(row["id"]), "invalid pool ID")
    row["name"] = label(row["name"])
    port(row["port"])
    legacy = row.pop("legacy_credentials", False)
    check(type(legacy) is bool)
    if "billing_namespace" in row:
        check(re.fullmatch(r"[a-z0-9-]{1,36}", row["billing_namespace"]))
    if "api_url" in row:
        check(re.fullmatch(rf"https://{HOST}(?:/[a-zA-Z0-9_~-]+)*/v1", row["api_url"]))
    row["secret"] = credential(row.pop("management_file"), legacy)
    check(not row.get("billing_write") or row.get("billing"), "billing is disabled")
    if row.get("quota_guard"):
        check(
            row.get("keeper_refresh") and row.get("upstream"),
            "quota_guard requires keeper_refresh and upstream",
        )
    if keeper & row.keys() or "keeper_base_path" in row or row.get("keeper_refresh"):
        check(keeper <= row.keys(), "incomplete Keeper settings")
        row["keeper_base_path"] = keeper_base(row.get("keeper_base_path", ""))
        port(row["keeper_port"])
        row["keeper_secret"] = credential(row.pop("keeper_file"), legacy)
        row["keeper_db"] = absolute(row["keeper_db"])
    if "ledger" in row:
        row["ledger"] = absolute(row["ledger"])
    if "history_start" in row or "retention_days" in row:
        check(
            "ledger" in row
            and type(row.get("retention_days")) is int
            and 1 <= row["retention_days"] <= 3650
            and datetime.fromisoformat(row.get("history_start", "")).tzinfo is not None,
            "invalid history coverage",
        )
    if any(k.startswith("public_") for k in row):
        check(
            SLUG.fullmatch(row.get("public_slug", "")) and "public_name" in row,
            "explicit public slug and name required",
        )
        check(not row.get("public_aliases") or row.get("public_ranking"), "aliases require ranking")
        row["public_name"] = label(row["public_name"])
        models = row.get("public_models", [])
        check(
            type(models) is list
            and len(models) <= 64
            and all(re.fullmatch(r"[A-Za-z0-9._/-]{1,80}", m) for m in models)
        )
        row["public_models"] = tuple(models)
        check("ledger" in row or (row.get("public_quota") and "keeper_db" in row))
    links = row.get("links", {})
    strict(links, {"CPAMC", "Keeper", "Billing"})
    for kind, url in links.items():
        check(isinstance(url, str) and len(url) <= 512, "invalid panel URL")
        if kind == "Billing" and url.endswith("/management.html#/plugin-pages/cpa-key-billing/0"):
            url = url.removesuffix("#/plugin-pages/cpa-key-billing/0")
        check(
            re.fullmatch(rf"https://{HOST}(?::[0-9]{{2,5}})?(?:/[a-zA-Z0-9._~-]*)*", url)
            and ".." not in url,
            "expected HTTPS panel URL without credentials or custom parameters",
        )
        authority = url.removeprefix("https://").split("/", 1)[0]
        if ":" in authority:
            check(1 <= int(authority.split(":", 1)[1]) <= 65535, "invalid panel port")
    return Pool(**row)


def load(path):
    with Path(path).open("rb") as src:
        data = tomllib.load(src)
    strict(data, {"site", "pools"}, {"site", "pools"})
    site = data["site"]
    required = {"admin_host", "team", "audience", "state"}
    strict(site, required | {"port", "public_host", "tibosay", "timezone"}, required)
    check(type(site.get("tibosay", False)) is bool, "expected boolean site.tibosay")
    zone = site.get("timezone", "Etc/UTC")
    if zone == "UTC":
        zone = "Etc/UTC"
    if zone != "Etc/UTC":
        try:
            validate_timezone(zone)
        except ValidationError:
            raise ConfigError("invalid site.timezone") from None
    admin, public = site["admin_host"], site.get("public_host")
    check(
        re.fullmatch(HOST, admin)
        and (public is None or (admin != public and re.fullmatch(HOST, public))),
        "use distinct DNS names",
    )
    check(re.fullmatch(LABEL, site["team"]), "expected Access team slug")
    aud = site["audience"]
    check(re.fullmatch("[0-9a-f]{64}", aud) and len(set(aud)) >= 8, "invalid Access audience")
    listen = port(site.get("port", 8740))
    check(type(data["pools"]) is list and 1 <= len(data["pools"]) <= 32)
    pools = [pool_config(row) for row in data["pools"]]
    check(any(p.enabled for p in pools), "at least one pool must be enabled")
    for key in ("id", "port", "secret", "public_slug", "ledger", "keeper_port", "keeper_db"):
        values = [getattr(p, key) for p in pools if getattr(p, key) is not None]
        check(len(values) == len(set(values)), "duplicate pool setting: " + key)
    ports = [listen, *(p.port for p in pools), *(p.keeper_port for p in pools if p.keeper_port)]
    check(len(ports) == len(set(ports)), "overlapping endpoints")
    check(public or all(not p.public_slug for p in pools), "missing public_host")
    return Config(
        admin,
        public,
        "https://" + site["team"] + ".cloudflareaccess.com",
        aud,
        absolute(site["state"]),
        listen,
        {p.id: p for p in pools},
        tibosay=site.get("tibosay", False),
        timezone=zone,
    )
