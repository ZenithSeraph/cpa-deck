"""Read a single root-controlled configuration before loading the managed services."""

from __future__ import annotations

import os
import re
import stat
import sys
import tomllib
from dataclasses import dataclass, field, fields
from ipaddress import IPv4Address
from pathlib import Path, PurePosixPath
from zoneinfo import ZoneInfo

from cpa_deck import __version__


DEFAULT_MAINTENANCE_TIMES = {"cpa": "03:30:00", "keeper": "04:00:00", "billing": "04:30:00"}

RESERVED_SLUGS = frozenset(
    """
    api ops opsapi portal public admin admins administrator assets static status health
    auth oauth login logout access account keeper usage management billing pool pools
    home root localhost nginx apache apache2 docker containerd systemd ssh sshd cron
    dbus mysql redis postgresql cliproxy cpa proxy default all www v1 v2 v3
""".split()
)


@dataclass(frozen=True)
class Site:
    portal_host: str
    api_host: str
    issuer: str
    audience: str
    public_host: str = ""
    port: int = 18741
    portal_port: int = 18742
    timezone: str = "Etc/UTC"
    interface: str = ""
    bridge: str = ""
    diagnostic_model: str = ""
    unit: str = "cpa-deck-managed"
    tunnel_unit: str = ""
    maintenance_host: str = ""
    price_unit: str = "cpa-billing-price-refresh"
    refresh_interval: int = 900
    stale_after: int = 1800
    poll_interval: int = 5
    refresh_timeout: int = 600
    new_port_first: int = 8400
    new_port_last: int = 8499
    existing_ports: dict[str, int] = field(default_factory=dict)
    maintenance_times: dict[str, str] = field(default_factory=dict)
    price_source: str = ""
    price_time: str = ""
    maintenance_window: str = ""
    maintenance_minutes: dict[str, int] = field(default_factory=dict)
    tibosay: bool = False


@dataclass(frozen=True)
class Features:
    members: bool = False
    administrators: bool = False
    keys: bool = False
    billing: bool = False
    billing_sync: bool = False
    native: bool = False
    native_write: bool = False
    maintenance_checks: bool = False
    maintenance: bool = False
    scheduled_updates: bool = False
    host: bool = False
    actions: bool = False
    diagnostics: bool = False
    monitor: bool = False
    quota_refresh: bool = False
    quota_guard: bool = False
    banked_reset: bool = False
    lifecycle: bool = False
    prices: bool = False


@dataclass(frozen=True)
class Public:
    all_pools: bool = False
    pools: list[str] = field(default_factory=list)
    models: bool = False
    weekly: bool = False
    ranking: bool = False
    aliases: bool = False
    minimum: int = 1

    def includes(self, slug):
        return self.all_pools or slug in self.pools


@dataclass(frozen=True)
class Paths:
    registry: str = "/etc/cpa-deck/pools.json"
    roster: str = "/etc/cpa-deck/administrators.json"
    ops_proof: str = "/etc/cpa-deck/proxy.key"
    portal_proof: str = "/etc/cpa-deck/portal.key"
    database: str = "/var/lib/cpa-deck-managed/operations.db"
    key_meta: str = "/var/lib/cpa-deck-managed/members.json"
    backups: str = "/var/backups/cpa-deck-managed"
    jobs: str = "/var/lib/cpa-deck-managed/jobs"
    credentials: str = "/var/lib/cpa-deck-managed/credentials"
    config_root: str = "/etc/cliproxy"
    data_root: str = "/var/lib/cliproxy"
    keeper_root: str = "/opt"
    cpa_binary: str = "/usr/local/bin/cliproxy-current"
    api_log: str = "/var/log/nginx/cpa-api-access.log"
    maintenance_alerts: str = ""
    maintenance_adapter: str = ""
    maintenance_lock: str = "/run/cpa-deck-maintenance/job.lock"
    price_lock: str = "/run/cpa-billing-price-refresh/job.lock"
    internal_root: str = "/var/www/cpa-deck/internal"
    public_root: str = "/var/www/cpa-deck/public"
    native_root: str = "/var/www/cpa-management"
    gateway_api: str = "/etc/nginx/conf.d/cpa-api-public.conf"
    gateway_portal: str = "/etc/nginx/conf.d/cpa-portal-local.conf"
    gateway_public: str = "/etc/nginx/conf.d/cpa-usage.conf"
    acme_root: str = "/var/www/acme-challenge"
    cert_root: str = "/etc/letsencrypt/live"
    origin_policy: str = ""
    gzip_config: str = "/etc/nginx/snippets/ops-ui-gzip.conf"
    proxy_include: str = "/etc/nginx/private/ops-proxy-proof.conf"
    portal_include: str = "/etc/nginx/private/cpa-portal-proxy-proof.conf"
    proof_map: str = "/etc/nginx/private/ops-proxy-proof-map.conf"


@dataclass(frozen=True)
class Gateway:
    wildcard: bool = False
    extra_api_routes: list[str] = field(default_factory=list)
    public_cache: str = "cpa_usage_ssl"
    disable_fast: bool = True
    filter_image_tools: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Config:
    site: Site
    paths: Paths
    features: Features
    public: Public
    gateway: Gateway
    source: str
    public_minimum_explicit: bool = False

    def command(self, action, *args):
        return [
            sys.executable,
            "-I",
            "-B",
            "-m",
            "cpa_deck.managed",
            "--config",
            self.source,
            "--release",
            __version__,
            action,
            *args,
        ]


class ValidationError(ValueError):
    """Only operator-facing checks with constant messages and field names."""


def require(condition, reason):
    if not condition:
        raise ValidationError(reason)


def trusted(path, *, private=False, directory=False):
    """Disallow symlinks, mutable parents and hard-linked files."""
    path = Path(path)
    require(path.is_absolute() and ".." not in path.parts, "expected absolute path")
    for parent in path.parents:
        info = parent.lstat()
        require(
            stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022,
            "unsafe parent directory",
        )
    info = path.lstat()
    kind = (
        stat.S_ISDIR(info.st_mode)
        if directory
        else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    )
    require(
        kind and info.st_uid == 0 and not info.st_mode & (0o077 if private else 0o022),
        "unsafe file or directory",
    )
    return info


def validate_timezone(name):
    require(type(name) is str and re.fullmatch(r"[A-Za-z0-9_+./-]{1,64}", name), "invalid timezone")
    try:
        ZoneInfo(name)
    except (ValueError, LookupError):
        raise ValidationError("invalid timezone") from None


def validate_times(times):
    require(
        type(times) is dict
        and (
            not times
            or (
                times.keys() == DEFAULT_MAINTENANCE_TIMES.keys()
                and all(
                    type(value) is str
                    and re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]", value)
                    for value in times.values()
                )
                and len(set(times.values())) == len(times)
            )
        ),
        "expected distinct cpa, keeper and billing maintenance times (HH:MM:SS)",
    )


def parse(raw: bytes, source: str) -> Config:
    body = tomllib.loads(raw.decode())
    require(
        set(body) <= {"site", "paths", "features", "public", "gateway"} and "site" in body,
        "invalid managed configuration sections",
    )

    def section(name, cls):
        obj = body.get(name, {})
        require(isinstance(obj, dict), "invalid " + name)
        try:
            result = cls(**obj)
        except TypeError:
            raise ValidationError("unknown or missing field in " + name) from None
        for item in fields(cls):
            value = getattr(result, item.name)
            required = {
                "bool": bool,
                "str": str,
                "int": int,
                "list[str]": list,
                "dict[str, int]": dict,
                "dict[str, str]": dict,
            }[item.type]
            require(type(value) is required, "invalid " + name + "." + item.name)
        return result

    site, paths = section("site", Site), section("paths", Paths)
    ft, public, gateway = (
        section("features", Features),
        section("public", Public),
        section("gateway", Gateway),
    )
    hosts = [site.portal_host, site.api_host] + ([site.public_host] if site.public_host else [])
    require(
        len(hosts) == len(set(hosts))
        and all(
            3 <= len(x) <= 253
            and "." in x
            and not re.fullmatch(r"[0-9.]+", x)
            and all(
                re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                for label in x.split(".")
            )
            for x in hosts
        ),
        "use distinct DNS names",
    )
    require(
        re.fullmatch(
            r"https://[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.cloudflareaccess\.com", site.issuer
        )
        and re.fullmatch("[a-f0-9]{64}", site.audience)
        and len(set(site.audience)) > 1,
        "invalid Access application",
    )
    require(
        1024 <= site.port <= 65535
        and 1024 <= site.portal_port <= 65535
        and site.port != site.portal_port,
        "invalid local ports",
    )
    require(
        1024 <= site.new_port_first <= site.new_port_last <= 55535
        and site.new_port_last - site.new_port_first < 1000,
        "invalid allocation range",
    )
    require(
        all(
            re.fullmatch("[a-z][a-z0-9]{1,19}", slug)
            and type(port) is int
            and 1024 <= port <= 55535
            for slug, port in site.existing_ports.items()
        ),
        "invalid existing port binding",
    )
    require(
        60 <= site.refresh_interval <= 86400
        and 60 <= site.stale_after <= 604800
        and 1 <= site.poll_interval <= 60
        and site.poll_interval <= site.refresh_timeout <= 3600,
        "invalid refresh schedule",
    )
    validate_timezone(site.timezone)
    validate_times(site.maintenance_times)
    from .. import maintenance_window as window

    require(
        window.valid(site.maintenance_window)
        and not set(site.maintenance_minutes).difference(window.DEFAULT_MINUTES)
        and all(type(v) is int and 1 <= v <= 180 for v in site.maintenance_minutes.values()),
        "invalid maintenance window or reserve",
    )
    require(
        not (site.maintenance_window or site.price_time)
        or (ft.scheduled_updates and site.maintenance_times),
        "bind split maintenance timers first",
    )
    require(
        not site.price_time
        or (
            ft.prices
            and re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]", site.price_time)
            and site.price_time not in site.maintenance_times.values()
            and site.price_unit
            not in {
                site.unit,
                site.tunnel_unit,
                "cpa-deck-update",
                *("cpa-deck-daily-" + name for name in site.maintenance_times),
            }
        ),
        "invalid independent price timer",
    )
    if site.maintenance_host:
        require(
            re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,252}", site.maintenance_host),
            "invalid maintenance host",
        )
    for unit in (site.unit, site.price_unit, *([site.tunnel_unit] if site.tunnel_unit else [])):
        require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,100}", unit), "invalid service unit")
    require(re.fullmatch(r"[a-zA-Z0-9_.-]{0,15}", site.interface), "invalid interface")
    if site.bridge:
        ip = IPv4Address(site.bridge)
        require(
            ip.is_private
            and not (
                ip.is_loopback
                or ip.is_unspecified
                or ip.is_link_local
                or ip.is_reserved
                or ip.is_multicast
            ),
            "expected private IPv4 bridge",
        )
    if site.price_source:
        require(
            re.fullmatch(r"https://[a-z0-9.-]+/[a-zA-Z0-9._/-]+", site.price_source),
            "invalid catalog source",
        )
    if site.diagnostic_model:
        require(
            re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_./-]{0,127}", site.diagnostic_model)
            and not site.diagnostic_model.lower().startswith("sk-"),
            "invalid diagnostic model",
        )
    require(
        not ft.diagnostics or site.diagnostic_model, "set diagnostic_model to opt into generation"
    )
    require(
        not ft.native_write or (ft.native and ft.keys and ft.billing),
        "native writes require native, keys and billing",
    )
    require(not ft.actions or ft.host, "actions require host")
    require(not ft.quota_guard or ft.quota_refresh, "guard requires quota refresh")
    require(not ft.billing_sync or ft.monitor, "billing sync requires the monitor")
    require(not ft.keys or ft.billing_sync, "key changes require billing sync")
    require(
        not ft.lifecycle or (ft.host and site.bridge and ft.prices),
        "lifecycle requires host, bridge and prices",
    )
    require(not ft.prices or site.price_source, "prices require catalog source")
    require(
        not (public.all_pools and public.pools)
        and all(type(s) is str and re.fullmatch("[a-z][a-z0-9]{1,19}", s) for s in public.pools)
        and len(public.pools) == len(set(public.pools)),
        "invalid public pool selection",
    )
    require(not (public.all_pools or public.pools) or site.public_host, "missing public host")
    require(
        1 <= public.minimum <= 10000 and (not public.aliases or public.ranking),
        "invalid public settings",
    )
    require(
        all(
            type(route) is str
            and route
            in {"alpha/search", "images/generations", "images/edits", "audio/speech", "tts"}
            for route in gateway.extra_api_routes
        ),
        "unsupported API routes",
    )
    require(
        re.fullmatch("[a-zA-Z][a-zA-Z0-9_]{0,62}", gateway.public_cache)
        and all(
            type(v) is str and re.fullmatch(r"[A-Za-z0-9_./*-]{1,96}", v)
            for v in gateway.filter_image_tools
        ),
        "invalid gateway settings",
    )
    require(not ft.scheduled_updates or ft.maintenance, "scheduled updates require maintenance")
    require(not ft.maintenance or paths.maintenance_adapter, "maintenance adapter is required")
    for name, value in vars(paths).items():
        if name in {"maintenance_alerts", "origin_policy", "maintenance_adapter"} and not value:
            continue
        require(
            re.fullmatch(r"/[A-Za-z0-9_+./-]+", value)
            and not value.startswith("//")
            and str(PurePosixPath(value)) == value
            and ".." not in PurePosixPath(value).parts,
            "invalid managed path " + name,
        )
    unique = [value for value in vars(paths).values() if value]
    require(len(set(unique)) == len(unique), "managed paths must be distinct")
    return Config(site, paths, ft, public, gateway, source, "minimum" in body.get("public", {}))


def load(path: str) -> Config:
    require(
        os.name == "posix" and os.geteuid() == 0,
        "managed mode needs an explicitly privileged Linux service",
    )
    info = trusted(path, private=True)
    require(info.st_size <= 65536, "configuration too large")
    return parse(Path(path).read_bytes(), path)


_active: Config | None = None


def activate(settings: Config):
    global _active
    require(_active is None, "restart to change managed configuration")
    _active = settings


def current() -> Config:
    if _active is None:
        raise RuntimeError("load a managed configuration first")
    return _active
