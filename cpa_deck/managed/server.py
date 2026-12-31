import contextlib
import copy
import hashlib
import heapq
import hmac
import http.client
import http.cookiejar
import json
import math
import os
import re
import secrets
import select
import shutil
import socket
import sqlite3
import ssl
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from itertools import chain
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from .. import __version__, updates, timing, permissions, issuance, budget_cycle, publication
from ..billing_compat import BillingAPI, plan_settings
from ..state import Problem as PolicyConflict
from ..state import version as state_version
from ..cpa_api import (
    read_reply,
    response_etag,
    BILLING_CONFIG,
    KEYS,
    PLUGINS,
    active_billing,
    billing_key_active,
    billing_reply,
    billing_scopes,
    plan_members,
)
from ..assets import MANAGEMENT_UI as UI_REVISION
from ..assets import PUBLIC_UI
from ..pool_display import PoolDisplay, WeeklyVisibility, model_signal, pool_status
from ..reset_notice import ResetNotices
from ..plans import PLANS as QUOTA_PLAN_LABELS
from ..plans import (
    weekly_estimate,
    latest_samples,
    quota_poll_targets,
    quota_reply_ok,
    quota_task_auth_index as quota_task_auth_index,
    quota_task_status,
    quota_timestamp,
    sampled_since,
    window_usage,
    shared_windows,
    subscription,
)
from .upstream import gate
from . import (
    billing_usage,
    codex_login,
    incidents,
    key_issuance,
    keeper_native,
    keeper_scope,
    member_identity,
    money_usage,
    native_management,
    ops_runtime,
    peer_policy,
    pool_registry,
    portal_admin_roster,
    provider_checks,
    workspace,
)
from . import codex_quota_guard as quota_guard
from .boundary import PORTAL_NAVIGATION, RequestBoundary, landing_page, request_actor
from .portal_auth import PortalAuth, RequestRoster
from .. import banked
from .settings import current
from .rankings import (
    compact_status_rankings,
    display_label_for_key,
    empty_usage_window,
    expand_model_rows,
    key_id,
    mask_key,
    model_idle,
    recorded_ranking,
    sorted_usage_items_for_window,
    summarize_key_usage_stats,
    unknown_usage_window,
    usage_window_from_stat,
)

CONFIG = current()
S, P, F, PUBLIC = CONFIG.site, CONFIG.paths, CONFIG.features, CONFIG.public
RESET_NOTICES = ResetNotices(ops_runtime.db) if S.tibosay else None
PUBLICATIONS = publication.Publications(ops_runtime.db)
WEEKLY_VISIBILITY = WeeklyVisibility(
    ops_runtime.db,
    default=lambda scope: PUBLICATIONS.get(scope).legacy,
    publications=PUBLICATIONS,
)
USER_API_HOST = S.api_host
USER_API_ORIGIN = "https://" + USER_API_HOST
USER_API_PORT = 443
HOST = "127.0.0.1"
PORT = S.port
OPS_PROXY_PROOF_FILE = P.ops_proof
OPS_PORTAL_PROXY_PROOF_FILE = P.portal_proof
PORTAL_HOST = S.portal_host
PORTAL_ORIGIN_PORT = S.portal_port
PORTAL_AUTH = PortalAuth(S.issuer, S.audience, P.roster)
TIMEOUT = 3
ACTION_TIMEOUT = 180
STATUS_CACHE_TTL = 20
QUOTA_REFRESH_ENABLED = F.quota_refresh
QUOTA_REFRESH_INTERVAL_SEC = S.refresh_interval
QUOTA_REFRESH_STALE_AFTER_SEC = S.stale_after
QUOTA_REFRESH_POLL_SEC = S.poll_interval
QUOTA_REFRESH_TIMEOUT_SEC = S.refresh_timeout
QUOTA_RETRY_DELAYS_SEC = (15, 30, 60, 120, 300)
PUBLIC_HOST = S.public_host
PUBLIC_BASE = "https://" + PORTAL_HOST
MAX_POST_BYTES = 16 * 1024
CPU_SAMPLE = {"time": 0, "total": None, "idle": None, "usedPct": None}
IGNORED_FAILED_UNITS = {"fwupd-refresh.service"}


def stack_from_pool(pool):
    slug, port = pool["slug"], pool["port"]
    code = pool.get("code", slug)
    api = f"http://127.0.0.1:{port}"
    origin = f"https://{PORTAL_HOST}" if PORTAL_HOST else PUBLIC_BASE
    management = f"{origin}/pool-native/{slug}/management.html"
    keeper = f"cpa-usage-keeper-{port}"
    usage_path = f"/ops-pool-api/{slug}/keeper-native/"
    native_path = f"/cpa-usage-{port}/"
    pool = dict(pool)
    pool.pop("enabled", None)
    pool.pop("retiredCodes", None)
    return {
        **pool,
        "id": str(port),
        "publicSlug": slug,
        "publicPath": f"/{code}/",
        "userApiHost": USER_API_HOST,
        "userNetworkReady": True,
        "apiExternalUrl": f"{USER_API_ORIGIN}/api/{code}/v1",
        "role": f"{port} / {pool['summary'] or pool['name']}",
        "unit": slug,
        "apiBase": api,
        "managementUrl": management if F.native else "",
        "managementProbeUrl": f"{api}/management.html",
        "uiUrl": management if F.native else "",
        "usageUrl": origin + usage_path if F.native else "",
        "usagePath": usage_path if PORTAL_HOST else native_path,
        "usageProbeUrl": f"http://127.0.0.1:{pool['containerPort']}{native_path}",
        "configPath": f"{P.config_root}/{slug}/config.yaml",
        "authDir": f"{P.data_root}/{slug}/auths",
        "relayUnit": f"{slug}-relay",
        "relayBind": f"{S.bridge}:{pool['relayPort']}",
        "container": keeper,
        "keeperDataDir": f"{P.keeper_root}/{keeper}/data",
        "billingDataFile": f"{P.data_root}/{slug}/billing/key-billing-v1.db",
        "access": "使用本池 CPA Key 访问 HTTPS 模型 API；池管理员仅管理获准池业务。",
        "actions": [f"{kind}_{port}_restart" for kind in ("cliproxy", "usage", "relay")]
        if F.actions
        else [],
    }


def stack_actions(stack):
    name, port = stack["name"], stack["port"]
    for key, title, cmd, impact in (
        (
            "cliproxy",
            name,
            ["systemctl", "restart", stack["unit"]],
            f"{name} / {port} API 和 usage 同步",
        ),
        (
            "usage",
            f"Usage Keeper {name}",
            ["docker", "restart", stack["container"]],
            f"{name} 用量统计页面",
        ),
        (
            "relay",
            f"Relay {name}",
            ["systemctl", "restart", stack["relayUnit"]],
            f"{name} usage keeper 到 Cliproxy 的桥接",
        ),
    ):
        yield (
            f"{key}_{port}_restart",
            {
                "title": f"重启 {title}",
                "cmd": cmd,
                "scope": name,
                "kind": "restart",
                "confirm": f"会短暂影响 {impact}。",
            },
        )


def pool_routes(pools):
    stacks = [stack_from_pool(pool) for pool in pools.values()]
    actions = {
        **dict(action for stack in stacks for action in stack_actions(stack)),
        "nginx_reload": {
            "title": "测试并重载 Nginx",
            "cmd": ["/bin/sh", "-c", "nginx -t && systemctl reload nginx"],
            "scope": "platform",
            "kind": "reload",
            "confirm": "会先执行 nginx -t，通过后再 reload。",
        },
    }
    pattern = "(?:" + "|".join(re.escape(slug) for slug in pools) + ")"
    return stacks, actions if F.actions else {}, pattern


CLIPROXY_STACKS, ACTION_DEFS, POOL_PATH_PATTERN = pool_routes(peer_policy.POOLS)

ACTION_STATE = {
    "running": False,
    "name": None,
    "title": None,
    "startedAt": None,
    "finishedAt": None,
    "code": None,
    "ok": None,
    "log": "尚未执行动作。",
}
ACTION_HISTORY = []
ACTION_LOCK = threading.Lock()
STATUS_CACHE = {"generatedAt": 0, "builtAt": 0, "expiresAt": 0, "generation": 0, "payload": None}
STATUS_LOCK = threading.Lock()
STATUS_BUILD_LOCK = threading.Lock()
POOL_STATUS_CONTEXT = None
# The monitor runs about once a minute. Public polls must never start probes.
POOL_MODEL_SIGNALS = {}
PUBLIC_LIMITS = {}
POOL_BUILD_LOCKS = {}
POOL_USAGE_BUILD_LOCKS = {}
KEY_META_PATH = P.key_meta
MUTATION_LOCK = threading.RLock()
LIMIT_BATCH_SALT = secrets.token_hex(16)
KEY_LOCK = MUTATION_LOCK
QUOTA_REFRESH_LOCK = threading.Lock()
QUOTA_REFRESH_STATE = {}
QUOTA_SCHEDULER_STARTED = False


def invalidate_status_cache():
    global POOL_STATUS_CONTEXT
    with STATUS_LOCK:
        STATUS_CACHE["generatedAt"] = 0
        STATUS_CACHE["builtAt"] = 0
        STATUS_CACHE["expiresAt"] = 0
        STATUS_CACHE["generation"] += 1
        STATUS_CACHE["payload"] = None
        POOL_STATUS_CONTEXT = None
        POOL_MODEL_SIGNALS.clear()
        PUBLIC_LIMITS.clear()


def run_cmd(cmd, timeout=TIMEOUT, env=None):
    try:
        merged_env = os.environ.copy()
        if env:
            merged_env.update(env)
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=merged_env)
        return (
            proc.returncode == 0,
            (proc.stdout or "").strip(),
            (proc.stderr or "").strip(),
            proc.returncode,
        )
    except Exception as e:
        return False, "", f"ERROR: {e}", 1


def systemctl_snapshot(services):
    services = tuple(dict.fromkeys(services))
    unknown = {"active": "unknown", "enabled": "unknown", "ok": False}
    result = {service: dict(unknown) for service in services}
    if not services:
        return result
    units = {
        service: service if service.endswith(".service") else service + ".service"
        for service in services
    }
    _, out, _, _ = run_cmd(
        [
            "systemctl",
            "show",
            "--no-pager",
            "--property=Id,Names,LoadState,ActiveState,UnitFileState",
            "--",
            *units.values(),
        ]
    )
    matches = {service: [] for service in services}
    for block in re.split(r"\n\s*\n", out.strip()):
        fields = {}
        valid = True
        for line in block.splitlines():
            name, separator, value = line.partition("=")
            if not separator or name in fields:
                valid = False
                break
            fields[name] = value.strip()
        if not valid or not fields.get("Id"):
            continue
        aliases = set(fields.get("Names", "").split()) | {fields["Id"]}
        active = fields.get("ActiveState") or "unknown"
        enabled = fields.get("UnitFileState") or "unknown"
        state = {"active": active, "enabled": enabled, "ok": active == "active"}
        for service, unit in units.items():
            if unit in aliases:
                matches[service].append((state, fields["Id"]))
    for service, values in matches.items():
        if values and all(value == values[0] for value in values):
            state, canonical = values[0]
            result[service] = dict(state)
            if canonical != units[service]:
                _, enabled, _, _ = run_cmd(["systemctl", "is-enabled", service])
                result[service]["enabled"] = enabled.strip() if enabled else "unknown"
    return result


def systemctl_state(service, snapshot=None):
    if snapshot is not None:
        return dict(
            snapshot.get(service) or {"active": "unknown", "enabled": "unknown", "ok": False}
        )
    ok, out, err, _ = run_cmd(["systemctl", "is-active", service])
    active = out.strip() if out else ("unknown" if err else "unknown")
    ok2, out2, err2, _ = run_cmd(["systemctl", "is-enabled", service])
    enabled = out2.strip() if out2 else ("unknown" if err2 else "unknown")
    return {
        "active": active,
        "enabled": enabled,
        "ok": active == "active",
    }


def nginx_config_test():
    ok, out, err, _ = run_cmd(["nginx", "-t"], timeout=5)
    text = "\n".join([s for s in [out, err] if s])
    return {"ok": ok, "output": text or "--"}


def http_probe(url, ok_codes=None, ok_min=200, ok_max=399):
    ok, out, err, _ = run_cmd(
        [
            "curl",
            "-k",
            "-sS",
            "-o",
            "/dev/null",
            "-w",
            "%{http_code}",
            "--max-time",
            str(TIMEOUT),
            url,
        ]
    )
    code = out.strip() if out else None
    try:
        code_num = int(code)
    except Exception:
        code_num = None
    if ok_codes is not None:
        good = code_num in set(ok_codes)
    else:
        good = code_num is not None and ok_min <= code_num <= ok_max
    if not ok and code_num is None:
        return {"ok": False, "code": None, "error": err or "curl failed"}
    return {"ok": bool(good), "code": code_num}


def nginx_ops_probe():
    arguments = [
        "curl",
        "--noproxy",
        "*",
        "-sS",
        "-o",
        "/dev/null",
        "-w",
        "%{http_code}",
        "--connect-timeout",
        str(TIMEOUT),
        "--max-time",
        str(TIMEOUT),
    ]
    # Both gateway generations authenticate the root. Retired HTML returns 404.
    path = "/" if PORTAL_HOST else "/ops/"
    arguments += ["-H", f"Host: {PORTAL_HOST}", f"http://127.0.0.1:{PORTAL_ORIGIN_PORT}{path}"]
    ok, out, _, _ = run_cmd(arguments, timeout=TIMEOUT + 2)
    try:
        code = int(out.strip())
    except (TypeError, ValueError):
        code = None
    return {"ok": bool(ok and code == (401 if PORTAL_HOST else 200)), "code": code}


def port_listening(port, snapshot=None):
    ok, out, err, _ = snapshot if snapshot is not None else run_cmd(["ss", "-ltn"])
    if not ok:
        return {"ok": False, "error": err or "ss failed"}
    needle = f":{port} "
    return {"ok": needle in out}


def docker_state(name, snapshot=None):
    if snapshot is None:
        fmt = "{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}|{{.State.StartedAt}}"
        ok, out, err, _ = run_cmd(["docker", "inspect", "--format", fmt, name], timeout=5)
    else:
        ok, out, err, _ = snapshot
        if ok and out:
            try:
                data = json.loads(out)
                state = data[0]["State"]
                health = state.get("Health")
                out = "|".join(
                    (state["Status"], health["Status"] if health else "none", state["StartedAt"])
                )
            except Exception as exc:
                ok, err = False, str(exc)
    if not ok or not out:
        return {
            "ok": False,
            "running": False,
            "status": "missing",
            "health": "unknown",
            "error": err,
        }
    parts = out.split("|")
    status = parts[0] if len(parts) > 0 else "unknown"
    health = parts[1] if len(parts) > 1 else "unknown"
    started = parts[2] if len(parts) > 2 else ""
    healthy = health in ("healthy", "none")
    return {
        "ok": status == "running" and healthy,
        "running": status == "running",
        "status": status,
        "health": health,
        "startedAt": started,
    }


def docker_info_ok():
    ok, _, err, _ = run_cmd(["docker", "info", "--format", "{{.ServerVersion}}"], timeout=5)
    return {"ok": ok, "error": err if not ok else ""}


def format_bytes(n):
    units = ["B", "KB", "MB", "GB", "TB"]
    i = 0
    n = float(n)
    while n >= 1024 and i < len(units) - 1:
        n /= 1024
        i += 1
    return f"{n:.1f} {units[i]}"


def read_text(path, limit=1024 * 1024):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read(limit)
    except Exception:
        return ""


def strip_yaml_scalar(value):
    value = value.strip()
    if "#" in value:
        value = value.split("#", 1)[0].strip()
    if value.endswith(","):
        value = value[:-1].strip()
    return value.strip("\"'")


def read_config_document(config_path):
    import yaml

    with open(config_path, encoding="utf-8") as handle:
        text = handle.read(10 * 1024 * 1024 + 1)
    if not text.strip() or len(text) > 10 * 1024 * 1024:
        raise ValueError("empty or oversized configuration")
    document = yaml.load(text, Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
    if not isinstance(document, dict):
        raise ValueError("configuration must be a mapping")
    return document


def read_config_snapshot(config_path):
    try:
        return read_config_document(config_path), None
    except Exception as exc:
        return None, exc


def api_keys_from_document(document):
    # v8 separates caller credentials from upstream provider credentials.
    # An explicit empty v8 list must never fall back to legacy/upstream keys.
    if (
        document.get("config-version") == 8
        or "access" in document
        or isinstance(document.get("api-keys"), dict)
    ):
        access = document.get("access", {})
        if not isinstance(access, dict):
            raise ValueError("access must be a mapping")
        keys = access.get("api-keys", [])
    else:
        keys = document.get("api-keys", [])
    if not isinstance(keys, list) or any(
        not isinstance(key, str) or not key.strip() for key in keys
    ):
        raise ValueError("api-keys must be a list of nonempty strings")
    return list(dict.fromkeys(keys))


def read_api_keys(config_path):
    return api_keys_from_document(read_config_document(config_path))


def read_api_key_state(config_path, snapshot=None):
    try:
        if snapshot is None:
            items = read_api_keys(config_path)
        else:
            document, error = snapshot
            if error is not None:
                raise error
            items = api_keys_from_document(document)
        return {"ok": True, "items": items, "errorClass": None}
    except Exception as exc:
        return {"ok": False, "items": None, "errorClass": type(exc).__name__}


def stack_by_id(pool_id):
    pool_id = str(pool_id or "").strip()
    for cfg in CLIPROXY_STACKS:
        if pool_id.casefold() in (
            cfg["id"],
            cfg["unit"],
            cfg.get("publicSlug", ""),
        ):
            return cfg
    return None


def slugify(value, fallback="user"):
    value = (value or "").strip().lower()
    value = re.sub(r"[^a-z0-9]+", "-", value).strip("-")
    return (value or fallback)[:32]


def load_key_meta(strict=False):
    try:
        with open(KEY_META_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("key metadata must be a mapping")
        return data
    except FileNotFoundError:
        return {}
    except Exception:
        if strict:
            raise
        return {}


def save_key_meta(data):
    import tempfile

    fd, tmp = tempfile.mkstemp(dir=Path(KEY_META_PATH).parent, prefix=".members-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, KEY_META_PATH)
    finally:
        Path(tmp).unlink(missing_ok=True)


def key_note(meta, pool_id, kid):
    pool_meta = meta.get(str(pool_id), {}) if isinstance(meta, dict) else {}
    note = pool_meta.get(kid) if isinstance(pool_meta, dict) else None
    return member_identity.current_note(meta, note)


def key_meta_for(pool_id, api_key, meta=None):
    return key_note(load_key_meta() if meta is None else meta, pool_id, key_id(api_key))


def directory_usage(cfg, keys, usage):
    """Reuse the status snapshot, or read key totals without rebuilding rankings."""
    if usage is not None:
        return usage.get("ok"), {item.get("keyId"): item for item in usage.get("items", [])}
    cutoffs = usage_window_cutoffs()
    scopes = {billing_scope(key): kid for kid, key in keys}
    ledger = billing_usage.read_usage(
        cfg.get("billingDataFile"),
        scopes,
        cutoffs,
        now=datetime.fromisoformat(cutoffs[24]) + timedelta(hours=24),
        include_models=False,
    )
    if ledger.get("available") is not True:
        return False, {}
    stats = ledger["stats"]
    return True, {
        kid: {
            "usage24h": usage_window_from_stat(stats[kid], 24),
            "usage72h": usage_window_from_stat(stats[kid], 72),
        }
        for kid in scopes.values()
        if kid in stats
    }


def key_directory_for_stack(cfg, api_keys=None, usage=None, meta=None):
    if api_keys is None:
        api_keys = read_api_keys(cfg["configPath"])
    keys = [(key_id(key), key) for key in api_keys]
    if not keys:
        return []
    meta = meta if meta is not None else load_key_meta()
    available, usage_by_id = directory_usage(cfg, keys, usage)
    missing = empty_usage_window if available else unknown_usage_window
    items = []
    for kid, api_key in keys:
        note = key_note(meta, cfg["id"], kid)
        stat = usage_by_id.get(kid, {})
        items.append(
            {
                "id": kid,
                "label": display_label_for_key(api_key, note),
                "note": note.get("note") or "",
                "memberId": note.get("memberId"),
                **({"unlinked": True} if not note.get("memberId") else {}),
                "alias": note.get("alias"),
                "fullname": note.get("fullname"),
                "memberVersion": note.get("memberVersion"),
                "createdAt": note.get("createdAt"),
                "maskedKey": mask_key(api_key),
                "usage24h": stat.get("usage24h") or missing(24),
                "usage72h": stat.get("usage72h") or missing(72),
            }
        )
    return sorted_usage_items_for_window(items, "usage24h")


def codex_base_url_for_stack(cfg):
    return cfg["apiExternalUrl"]


POOL_HELD = "本池有其他变更待核实。本次未执行，请联系总管理员。"
MEMBER_ERRORS = {
    "member-key": "该成员在本池已有 Key，请先核对现有分配。",
    "continuity": "无法确认换发后保留已用额度及并发限制，本次未写入。需要停用时可单独撤销。",
    "template-required": "请先由有权管理员保存同时限制预算和并发的发放模板。",
}


class KeyOperationError(RuntimeError):
    def __init__(
        self, message, request_id, status="reconcile_required", http_status=409, *, code=None
    ):
        super().__init__(message)
        self.request_id, self.status, self.http_status = request_id, status, http_status
        self.code = code
        self.target = None

    def payload(self):
        data = dict(
            ok=False, error=str(self), requestId=self.request_id, operationStatus=self.status
        )
        if self.target:
            data.update(self.target)
        if self.code:
            data["code"] = self.code
        return data


def _key_journal(meta):
    keys = meta.get("_operations", {})
    limits = meta.get("_limitOperations", {})
    if not isinstance(keys, dict) or not isinstance(limits, dict):
        raise ValueError("Invalid operation history")
    # Never obscure an unfinished write if two legacy entries share an ID.
    return chain(keys.values(), limits.values())


def _journal_pool_id(value):
    # The registry accepts only unique letter-led slugs and numeric IDs.
    # Never match a display name or treat an unknown slug as a different pool.
    token = str(value or "").strip().casefold()
    cfg = peer_policy.POOLS.get(token)
    return cfg["id"] if cfg else token


def _pending_key_pools(meta):
    for op in _key_journal(meta):
        if isinstance(op, dict) and op.get("status") in ("running", "reconcile_required"):
            # A changed pool generation cannot release an outstanding write.
            yield _journal_pool_id(op.get("pool"))


def pending_key_write(meta, pool):
    """An interrupted Key or limit mutation freezes both write paths in its pool."""
    try:
        return _journal_pool_id(pool) in _pending_key_pools(meta)
    except ValueError:
        return True


def _read_key_status():
    """Share one strict read. A missing first-use file is a valid empty journal."""
    meta = {}
    try:
        meta = load_key_meta(strict=True)
        held = set(_pending_key_pools(meta))
        idle = meta.get("_idleMembers", {})
        if not isinstance(idle, dict):
            raise ValueError("Invalid idle member directory")
        held.update(pid for pid, rows in idle.items() if not isinstance(rows, dict))
        return meta, held, None
    except Exception as exc:
        return meta, {cfg["id"] for cfg in CLIPROXY_STACKS}, exc


def directory_status(meta, pool, pending=None):
    """Signal pool-local holds and idle roster changes without exposing profiles."""
    flags = {"writePending": pending_key_write(meta, pool) if pending is None else pending}
    registry = meta.get("_idleMembers", {})
    idle = registry.get(str(pool), {}) if isinstance(registry, dict) else None
    if not isinstance(idle, dict):
        return {"writePending": True}
    if idle:
        retained = {
            mid: [stamp, member["version"]]
            for mid, stamp in idle.items()
            if (member := member_identity.active_member(meta, mid))
        }
        if retained:
            flags["retainedRevision"] = state_version([pool, retained])
    return flags


def normalize_request_id(value):
    value = value or uuid.uuid4().hex
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,100}", value):
        raise ValueError("requestId must contain 8-100 letters, digits, hyphens or underscores")
    return value


def _key_timeline(meta, cfg):
    """Return all holds and at most twenty other receipts for this view."""
    unresolved = []

    def finished():
        # Pool aliases can change between requests. Resolve each spelling
        # once in this snapshot, including across the two journals.
        in_scope = {}
        reference = key_issuance.reference(cfg) if cfg else None
        for op in _key_journal(meta):
            if not isinstance(op, dict):
                continue
            if cfg:
                raw = str(op.get("pool") or "")
                if raw not in in_scope:
                    in_scope[raw] = peer_policy.canonical_pool(raw) == cfg["slug"]
                # Only the owner can review records from an older incarnation
                # of the pool. Never give their details to a new delegate.
                if not in_scope[raw] or op.get("poolRef", reference) != reference:
                    continue
            if op.get("status") in ("running", "reconcile_required"):
                unresolved.append(op)
            else:
                yield op

    def started(op):
        return op.get("startedAt") or 0

    # Exhaust the journal before sorting holds, without copying all receipts.
    recent = heapq.nlargest(20, finished(), key=started)
    unresolved.sort(key=started, reverse=True)
    return unresolved, recent


def operations_snapshot(meta=None, meta_error=None, pool=None):
    cfg = stack_by_id(pool) if pool is not None else None
    if pool is not None and not cfg:
        raise ValueError("unknown operations pool")
    snapshot = (
        ops_runtime.snapshot(cfg["id"], (cfg["slug"], cfg["name"]))
        if cfg
        else ops_runtime.snapshot()
    )
    # Check the private registry generation before projecting history. Neither
    # the site nor pool dashboards need this storage key.
    safe_events = []
    for event in snapshot.get("events", []):
        reference = event.pop("poolRef", None)
        if reference:
            current = stack_by_id(event.get("pool"))
            if not current or reference != ops_runtime.pool_ref(current):
                continue
        safe_events.append(event)
    snapshot["events"] = safe_events
    try:
        if meta_error is not None:
            raise meta_error
        meta = meta if meta is not None else load_key_meta(strict=True)
        unresolved, recent = _key_timeline(meta, cfg)
        actor = request_actor.get()
        snapshot["keyOperations"] = [
            {
                key: op.get(key)
                for key in (
                    "requestId",
                    "pool",
                    "kind",
                    "status",
                    "phase",
                    "startedAt",
                    "finishedAt",
                    "errorClass",
                )
                if key != "requestId" or not cfg or (actor and op.get("actor") == actor)
            }
            for op in chain(unresolved, recent)
        ]
        snapshot["keyOperationsAvailable"] = True
        snapshot["keyOperationsUnresolved"] = len(unresolved)
    except Exception:
        snapshot.update(
            keyOperations=[], keyOperationsAvailable=False, keyOperationsUnresolved=None
        )
    snapshot["keyOperationsHelp"] = (
        "待核对时不要删除或修改原操作编号。管理员先对照原生 API key 列表、config.yaml 与 key-meta.json 中的 keyId，"
        "确认目标 Key 的新请求授权状态；保留现场后记录核对结果并将该操作标记为 succeeded 或 failed，"
        "再继续该池 Key 操作。已有 WebSocket 连接不保证终止。"
    )
    return snapshot


def emit_event(kind, pool, status, detail, operation_id=None):
    # The transaction journal remains authoritative if event storage is unavailable.
    try:
        ops_runtime.emit_event(kind, pool, status, detail, operation_id=operation_id)
    except Exception:
        pass


def cpa_management_request(cfg, method="GET", keys=None, *, etag=None):
    if method not in ("GET", "PUT"):
        raise ValueError("unsupported native key management method")
    if method == "PUT" and (not isinstance(etag, str) or not re.fullmatch(r'"[0-9a-f]{64}"', etag)):
        raise ValueError("native key update requires a strong configuration version")
    secret = read_env_value(
        os.path.join(os.path.dirname(cfg["keeperDataDir"]), ".env"), "CPA_MANAGEMENT_KEY"
    )
    if not secret:
        raise RuntimeError("CPA management credential is unavailable")
    payload = json.dumps(keys).encode("utf-8") if keys is not None else None
    headers = {"Authorization": "Bearer " + secret, "Content-Type": "application/json"}
    if method == "PUT":
        headers["If-Match"] = etag
    request = urllib.request.Request(
        cfg["apiBase"] + KEYS,
        data=payload,
        headers=headers,
        method=method,
    )
    # A local management secret must never be forwarded through a proxy.
    opener = ops_runtime.loopback_opener()
    try:
        with gate.attempt("cpa", cfg["port"]), opener.open(request, timeout=8) as response:
            raw = read_reply(response, 2 * 1024 * 1024)
            version = response_etag(response.headers)
    except urllib.error.HTTPError as exc:
        exc.close()
        raise
    if len(raw) > 2 * 1024 * 1024:
        raise RuntimeError("CPA management response is oversized")
    result = json.loads(raw.decode("utf-8")) if raw else {}
    return {"api-keys": result, "_configEtag": version} if method == "GET" else result


def cpa_api_keys(cfg):
    response = cpa_management_request(cfg)
    keys = response.get("api-keys") if isinstance(response, dict) else None
    if not isinstance(keys, list) or any(not isinstance(key, str) or not key for key in keys):
        raise RuntimeError("CPA returned an invalid API key list")
    if len(set(keys)) != len(keys):
        raise RuntimeError("CPA API key list contains duplicates")
    return keys


def cpa_api_key_snapshot(cfg):
    response = cpa_management_request(cfg)
    keys = response.get("api-keys") if isinstance(response, dict) else None
    version = response.get("_configEtag") if isinstance(response, dict) else None
    if (
        not isinstance(keys, list)
        or any(not isinstance(key, str) or not key for key in keys)
        or len(set(keys)) != len(keys)
    ):
        raise RuntimeError("CPA returned an invalid API key list")
    if not isinstance(version, str) or not re.fullmatch(r'"[0-9a-f]{64}"', version):
        raise RuntimeError("CPA returned no strong configuration version")
    return keys, version


def key_authorization_status(cfg, api_key):
    request = urllib.request.Request(
        cfg["apiBase"] + "/v1/models", headers={"Authorization": "Bearer " + api_key}
    )
    opener = ops_runtime.loopback_opener()
    try:
        with opener.open(request, timeout=5) as response:
            response.read(1024)
            return response.status
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.code


def verify_key_state(cfg, expected, target, present):
    # Watcher propagation is asynchronous; both persisted config and new-request
    # authorization must agree before an operation is reported successful.
    deadline = time.monotonic() + 12
    while True:
        actual = cpa_api_keys(cfg)
        if actual != expected:
            raise RuntimeError("CPA API key list changed concurrently")
        if read_api_keys(cfg["configPath"]) == expected:
            code = key_authorization_status(cfg, target)
            if code == (200 if present else 401):
                return
        if time.monotonic() >= deadline:
            raise TimeoutError("CPA key change did not pass read-back verification")
        time.sleep(0.25)


def key_operation_response(cfg, operation, keys, replayed):
    target = next((key for key in keys if key_id(key) == operation["keyId"]), None)
    kind = operation["kind"]
    if kind in ("create", "rotate") and target is None:
        raise KeyOperationError(
            "该操作创建的 Key 已被撤销；不会重新生成。", operation["requestId"], "conflict", 410
        )
    if kind == "delete" and target is not None:
        raise KeyOperationError(
            "该 Key 后来被恢复；请使用新的操作编号。", operation["requestId"], "conflict"
        )
    result = {
        "ok": True,
        "pool": cfg["id"],
        "poolName": cfg["name"],
        "requestId": operation["requestId"],
        "operationStatus": "succeeded",
        "replayed": replayed,
        "keyId": operation["keyId"],
        "restartRequired": False,
    }
    if replayed:
        # A lost response can confirm the receipt. Existing plaintext always
        # requires a separate, current reveal grant.
        return result
    meta = load_key_meta()
    if kind in ("create", "rotate"):
        current_meta = key_meta_for(cfg["id"], target, meta)
        result.update(
            {
                "identity": operation["identity"],
                "note": operation["note"],
                "apiKey": target,
                "maskedKey": mask_key(target),
                "baseUrl": codex_base_url_for_stack(cfg),
            }
        )
        if member_identity.valid_id(current_meta.get("memberId")):
            result.update(
                {field: current_meta[field] for field in ("memberId", "alias", "fullname", "note")}
            )
    else:
        result.update(
            {
                "deleted": operation.get("maskedKey"),
                "newRequestsRejected": True,
                "existingConnections": "not-terminated",
            }
        )
    # Status enrichment failure must never turn a committed operation into a retry.
    try:
        result["keys"] = key_directory_for_stack(cfg, api_keys=keys, meta=meta)
    except Exception:
        result["keys"] = []
    return result


def prepare_member_identity(payload, pool_id, scope=None, proposed=None, *, meta=None):
    cfg = stack_by_id(pool_id)
    if not cfg or not isinstance(payload, dict) or (scope and stack_by_id(scope) != cfg):
        raise ValueError("Explicit member selection is required")
    with MUTATION_LOCK:
        if meta is None:
            meta = load_key_meta(strict=True)
        return member_identity.selection(
            meta,
            mode=payload.get("memberMode"),
            member_id=payload.get("memberId"),
            alias_value=payload.get("alias"),
            fullname_value=payload.get("fullname"),
            visible_ids=member_identity.linked_ids(meta, cfg["id"]),
            pool_id=cfg["id"],
            proposed=proposed,
        )


def member_key_matches(pool_id, kid, member_id, *, meta=None):
    cfg = stack_by_id(pool_id)
    if not cfg or not member_identity.valid_id(member_id):
        return False
    if meta is None:
        meta = load_key_meta(strict=True)
    note = meta.get(cfg["id"], {}).get(kid)
    return (
        member_identity.link_id(note) == member_id
        and member_identity.active_member(meta, member_id) is not None
    )


def member_key_ids(pool_id, member_id):
    cfg = stack_by_id(pool_id)
    if not cfg or not member_identity.valid_id(member_id):
        return set()
    meta = load_key_meta(strict=True)
    if member_identity.active_member(meta, member_id) is None:
        return set()
    notes = meta.get(cfg["id"], {})
    return {
        kid
        for kid in map(key_id, cpa_api_keys(cfg))
        if member_identity.link_id(notes.get(kid)) == member_id
    }


def registered_pool_ids():
    # A paused pool cannot be accessed, but it still owns its member links.
    return (str(pool["port"]) for pool in peer_policy.REGISTRY["pools"])


def reconcile_members():
    """Use the existing monitor. Only contact CPA if a link could change."""
    failed = False
    for cfg in CLIPROXY_STACKS:
        pid = cfg["id"]
        try:
            meta = load_key_meta(strict=True)
            if pending_key_write(meta, pid) or not meta.get(pid):
                continue
            keys = read_api_keys(cfg["configPath"])
            now = int(time.time())
            if not member_identity.reconcile(meta, pid, set(map(key_id, keys)), now):
                continue
            native, _ = cpa_api_key_snapshot(cfg)
            with MUTATION_LOCK:
                if (
                    stack_by_id(pid) != cfg
                    or native != keys
                    or read_api_keys(cfg["configPath"]) != keys
                ):
                    continue
                current = load_key_meta(strict=True)
                if not pending_key_write(current, pid) and member_identity.reconcile(
                    current, pid, set(map(key_id, keys)), now
                ):
                    save_key_meta(current)
                    invalidate_status_cache()
        except Exception:
            failed = True
    if failed:
        raise RuntimeError("Member retention check incomplete")


def remove_pool_member(cfg, data, authorize):
    if set(data) != {"pool", "requestId", "memberId", "expectedVersion", "inactiveSince"}:
        raise ValueError("Unexpected member fields")
    mid = data["memberId"]
    if (
        not member_identity.valid_id(mid)
        or data["pool"] != cfg["id"]
        or type(data["inactiveSince"]) is not int
        or type(data["expectedVersion"]) is not int
        or not data["requestId"]
    ):
        raise ValueError("Invalid member")
    request_id = normalize_request_id(data["requestId"])
    with MUTATION_LOCK:
        if stack_by_id(cfg["id"]) != cfg or not authorize():
            raise PermissionError
        meta = load_key_meta(strict=True)
        member = member_identity.active_member(meta, mid)
        idle = member_identity.idle_ids(meta, cfg["id"])
        if (
            pending_key_write(meta, cfg["id"])
            or not member
            or member["version"] != data["expectedVersion"]
            or idle.get(mid) != data["inactiveSince"]
        ):
            return 409, {"ok": False, "error": "member changed"}
        keys, _ = cpa_api_key_snapshot(cfg)
        notes = meta.get(cfg["id"], {})
        if read_api_keys(cfg["configPath"]) != keys or any(
            notes.get(key_id(key), {}).get("memberId") == mid for key in keys
        ):
            return 409, {"ok": False, "error": "member changed"}
        member_identity.disconnect(meta, cfg["id"], mid, int(time.time()))
        if not authorize():
            raise PermissionError
        save_key_meta(meta)
        invalidate_status_cache()
    return 200, {"ok": True, "memberId": mid, "requestId": request_id}


def member_directory(pool_id=None, *, meta=None):
    meta = meta if meta is not None else load_key_meta(strict=True)
    active = {cfg["id"] for cfg in CLIPROXY_STACKS}
    shared = set()
    if pool_id is None:
        allowed = set().union(*(member_identity.linked_ids(meta, pid) for pid in active))
    else:
        pool_id = str(pool_id)
        if pool_id not in active:
            return []
        allowed = set(member_identity.linked_ids(meta, pool_id))
        for pid in registered_pool_ids():
            if pid != pool_id:
                shared.update(allowed.intersection(member_identity.linked_ids(meta, pid)))
    return [
        {
            **member_identity.public_member(member),
            "canEditMember": identifier not in shared,
            **(
                {"inactiveSince": member_identity.idle_ids(meta, pool_id)[identifier]}
                if pool_id is not None and identifier in member_identity.idle_ids(meta, pool_id)
                else {}
            ),
        }
        for identifier in meta.get("_members", {})
        if identifier in allowed and (member := member_identity.active_member(meta, identifier))
    ]


def prepare_member_edit(member_id, alias, fullname, scope=None):
    with MUTATION_LOCK:
        meta = load_key_meta(strict=True)
        current = member_identity.active_member(meta, member_id)
        if not current:
            raise ValueError("The authorized member does not exist")
        owners = {
            pid
            for pid in registered_pool_ids()
            if member_id in member_identity.linked_ids(meta, pid)
        }
        if len(owners) != 1 or (scope and scope not in owners):
            raise ValueError("Pool-local membership is required")
        pid = next(iter(owners))
        after = {
            **current,
            "alias": member_identity.alias(alias),
            "fullname": member_identity.fullname(fullname),
            "version": current["version"] + 1,
        }
        member_identity.check_names(
            meta, after["alias"], after["fullname"], pool_id=pid, except_id=member_id
        )
        return {"before": current, "after": after, "pool": pid}


def commit_member_edit(edit):
    with MUTATION_LOCK:
        meta = load_key_meta(strict=True)
        old, new = edit["before"], edit["after"]
        current = meta.get("_members", {}).get(old["memberId"])
        if current == new:
            return
        if current != old:
            raise ValueError("Member metadata changed concurrently")
        pid = edit["pool"]
        if {
            other
            for other in registered_pool_ids()
            if old["memberId"] in member_identity.linked_ids(meta, other)
        } != {pid}:
            raise ValueError("Member scope changed concurrently")
        member_identity.check_names(
            meta, new["alias"], new["fullname"], pool_id=pid, except_id=old["memberId"]
        )
        meta["_members"][old["memberId"]] = new
        for item in meta.get(pid, {}).values():
            if member_identity.link_id(item) == old["memberId"]:
                item.update(member_identity.key_fields(new))
        save_key_meta(meta)
        invalidate_status_cache()


def mark_linkable_keys(result, meta):
    if not F.members or result.get("writePending") or not result.get("configVersion"):
        return
    notes = meta.get(str(result["pool"]), {})
    for row in result.get("keys", ()):
        if row.get("unlinked") and member_identity.can_link(notes.get(row["id"], {})):
            row["canLinkMember"] = True


def link_member(cfg, data, authorize, rights):
    fields = {"pool", "requestId", "keyId", "memberMode", "alias", "fullname", "configVersion"}
    if (
        not fields <= data.keys() <= fields | {"memberId"}
        or data["memberMode"] not in ("new", "existing")
        or (data["memberMode"] == "existing") != ("memberId" in data)
        or type(data["keyId"]) is not str
    ):
        raise ValueError("Invalid member link")
    request = normalize_request_id(data["requestId"])
    pid, kid = cfg["id"], data["keyId"]
    issuance.require(rights, "linkMember")
    if data["memberMode"] == "existing":
        issuance.require(rights, "issue", "revoke")
        if not F.keys:
            raise PolicyConflict("forbidden", 403)
        if not F.billing:
            raise PolicyConflict("continuity")
    with MUTATION_LOCK:
        meta = load_key_meta(strict=True)
        if pending_key_write(meta, pid):
            raise KeyOperationError(POOL_HELD, request, "failed", code="pool-held")
        if any(request in meta.get(k, {}) for k in ("_operations", "_limitOperations")):
            raise PolicyConflict("changed")
        keys, tag = cpa_api_key_snapshot(cfg)
        notes = meta.setdefault(pid, {})
        note = notes.get(kid, {})
        if (
            not tag
            or kid not in map(key_id, keys)
            or read_api_keys(cfg["configPath"]) != keys
            or not member_identity.can_link(note)
            or data["configVersion"] != key_issuance.versions(cfg, meta, keys)["configVersion"]
        ):
            raise PolicyConflict("changed")
        member = prepare_member_identity(data, pid, pid, meta=meta)
        mid = member["memberId"]
        if data["memberMode"] == "existing":
            if any(member_identity.link_id(row) == mid for row in notes.values()):
                raise PolicyConflict("member-key")
            prior = member_identity.prior_scopes(meta, pid, mid)
            if not prior:
                raise PolicyConflict("continuity")
            target = next(key for key in keys if key_id(key) == kid)
            saved = billing_snapshot(cfg)
            issuance.continuity(
                pid, prior, target, saved["records"], saved["plans"], active_keys=keys
            )
        if (
            cpa_api_key_snapshot(cfg) != (keys, tag)
            or read_api_keys(cfg["configPath"]) != keys
            or not authorize()
        ):
            raise PolicyConflict("changed")
        member_identity.install(meta, member, pool_id=pid)
        member_identity.seen(meta, pid, mid)
        notes[kid] = dict(note, **member_identity.key_fields(member))
        now = int(time.time())
        meta.setdefault("_operations", {})[request] = dict(
            requestId=request,
            pool=pid,
            poolRef=key_issuance.reference(cfg),
            keyId=kid,
            actor=request_actor.get(),
            kind="link",
            startedAt=now,
            finishedAt=now,
            status="succeeded",
        )
        save_key_meta(meta)
        invalidate_status_cache()
        return dict(ok=True, pool=pid, memberId=mid, requestId=request)


def create_member_api_key(pool_id, data, scope=None, *, authorize=None, rights=permissions.ALL):
    fields = ("memberMode", "memberId", "alias", "fullname")
    if not any(field in data for field in fields):
        previous = load_key_meta(strict=True).get("_operations", {}).get(data.get("requestId"), {})
        if previous.get("kind") != "create" or previous.get("pool") != stack_by_id(pool_id)["id"]:
            raise ValueError("Explicit member selection, alias and fullname are required")
        return create_api_key(
            pool_id, data.get("identity"), data.get("note"), data.get("requestId")
        )
    return create_api_key(
        pool_id,
        data.get("alias"),
        data.get("fullname"),
        data.get("requestId"),
        member_payload={field: data.get(field) for field in fields},
        member_scope=scope,
        issue={k: data[k] for k in ("configVersion", "templateVersion", "override") if k in data},
        authorize=authorize,
        rights=rights,
    )


def mutate_api_key(
    kind,
    pool_id,
    identity="",
    note="",
    kid="",
    request_id=None,
    member_payload=None,
    member_scope=None,
    member_proposal=None,
    issue=None,
    authorize=None,
    rights=permissions.ALL,
):
    cfg = stack_by_id(pool_id)
    issuing = kind in ("create", "rotate")
    issue = issue or {}
    if kind not in ("create", "rotate", "delete"):
        raise ValueError("unknown key operation")
    if not cfg:
        raise ValueError("unknown or archived pool")
    request_id = normalize_request_id(request_id)
    identity, note, kid = (identity or "").strip(), (note or "").strip()[:240], (kid or "").strip()
    if kind == "create" and (not identity or len(identity) > 48):
        raise ValueError("identity must be 1-48 chars")
    if kind in ("delete", "rotate") and not kid:
        raise ValueError("missing key id")
    fingerprint = hashlib.sha256(
        json.dumps(
            [kind, cfg["id"], identity, note, kid, member_payload]
            if member_payload is not None
            else [kind, cfg["id"], identity, note, kid],
            ensure_ascii=False,
            sort_keys=member_payload is not None,
        ).encode("utf-8")
    ).hexdigest()
    if issue:
        fingerprint = hashlib.sha256(
            json.dumps([fingerprint, issue], sort_keys=True).encode()
        ).hexdigest()
    with MUTATION_LOCK:
        meta = load_key_meta(strict=True)
        if request_id in meta.get("_limitOperations", {}):
            raise KeyOperationError("操作编号已使用。", request_id, "conflict")
        operations = meta.setdefault("_operations", {})
        previous = operations.get(request_id)
        if previous:
            if (
                previous.get("actor") != request_actor.get()
                or previous.get("poolRef", key_issuance.reference(cfg))
                != key_issuance.reference(cfg)
                or previous.get("fingerprint") != fingerprint
            ):
                raise KeyOperationError("requestId 已用于不同操作。", request_id, "conflict")
            if previous.get("status") == "succeeded":
                return key_operation_response(cfg, previous, cpa_api_keys(cfg), True)
            raise KeyOperationError(
                "原操作尚未确认；请检查操作记录，不会重复生成或撤销。",
                request_id,
                previous.get("status") or "reconcile_required",
                409,
            )
        if kind == "create" and member_payload is not None and "configVersion" not in issue:
            # Older clients may still retrieve a confirmed receipt above.
            raise ValueError("Missing member directory revision")
        # Do not begin another mutation while a crash or rollback failure is unresolved.
        if pending_key_write(meta, cfg["id"]):
            raise KeyOperationError(POOL_HELD, request_id, "failed", code="pool-held")
        member = old_key = provision = None
        if kind == "rotate":
            member = key_issuance.rotate_member(cfg, meta, kid)
        elif kind == "create" and member_payload is not None:
            member = prepare_member_identity(
                member_payload, cfg["id"], member_scope, member_proposal, meta=meta
            )
        if member:
            identity = member_identity.label(member.get("canonicalIdentity"), "identity", 48)
            note = member["fullname"]
        before, original_tag = cpa_api_key_snapshot(cfg)
        # The first configured key is used by diagnostics. A reorder is an
        # edit too, including when deciding whether rollback is still safe.
        if before != read_api_keys(cfg["configPath"]):
            raise KeyOperationError(
                "CPA 当前列表与持久配置不一致，请稍后重试。", request_id, "conflict"
            )
        if issuing:
            if (
                "configVersion" in issue
                and issue["configVersion"]
                != key_issuance.versions(cfg, meta, before)["configVersion"]
            ):
                raise KeyOperationError("成员信息有变化，请重新读取。", request_id, "conflict")
            prior = ()
            if member:
                mid = member["memberId"]
                notes = meta.get(cfg["id"], {})
                if any(
                    member_identity.link_id(row) == mid and (kind != "rotate" or other != kid)
                    for other, row in notes.items()
                ):
                    raise PolicyConflict("member-key")
                if kind == "create" and member_payload["memberMode"] == "existing":
                    issuance.require(rights, "issue", "revoke")
                    prior = member_identity.prior_scopes(meta, cfg["id"], mid)
                    if not prior:
                        raise PolicyConflict("continuity")
            if kind == "rotate":
                old_key = next((key for key in before if key_id(key) == kid), None)
                if not old_key or "templateVersion" not in issue:
                    raise KeyOperationError("请重新读取要轮换的 Key。", request_id, "conflict")
            target = "sk-" + secrets.token_hex(32)
            if key_id(target) in set(map(key_id, before)) or key_id(target) in meta.get(
                cfg["id"], {}
            ):
                raise RuntimeError("failed to generate unique key")
            if (old_key or prior) and (
                (F.billing and not F.billing_sync) or "templateVersion" not in issue
            ):
                raise PolicyConflict("continuity")
            expected = (
                [target if key == old_key else key for key in before]
                if old_key
                else before + [target]
            )
            try:
                provision = key_issuance.provision(
                    cfg,
                    meta,
                    issue,
                    before,
                    target,
                    F.billing and F.billing_sync,
                    billing_snapshot,
                    billing_request,
                    rights=rights,
                    replace=old_key,
                    prior=prior,
                )
            except PolicyConflict as exc:
                if exc.code != "changed":
                    raise
                raise KeyOperationError(
                    "发放模板已更改或不可用，请重新核对。", request_id, "conflict"
                ) from None
            except Exception:
                raise KeyOperationError(
                    "无法核对发放限制，本次未写入。", request_id, "failed", 503
                ) from None
        else:
            target = next((key for key in before if key_id(key) == kid), None)
            if target is None:
                raise ValueError("key not found")
            if len(before) <= 1:
                raise ValueError("不能删除该池最后一个 API key；请先创建替代 Key。")
            expected = [key for key in before if key != target]
        operation = {
            "requestId": request_id,
            "pool": cfg["id"],
            "kind": kind,
            "poolRef": key_issuance.reference(cfg),
            "fingerprint": fingerprint,
            "actor": request_actor.get(),
            "status": "running",
            "phase": "prepared",
            "startedAt": int(time.time()),
            "keyId": key_id(target),
            "maskedKey": mask_key(target),
            "identity": identity,
            "note": note,
        }
        if old_key:
            operation["replaces"] = kid
        if member:
            operation["member"] = member
            member_identity.install(meta, member, pool_id=cfg["id"])
        if provision:
            provision.before_replace()
        if authorize and not authorize():
            raise KeyOperationError("授权已变化。", request_id, "failed", 403)
        operations[request_id] = operation
        save_key_meta(meta)
        emit_event(
            "key_" + kind,
            cfg["id"],
            "running",
            {
                "title": {"create": "创建 Key", "rotate": "轮换 Key", "delete": "撤销 Key"}[kind],
                "detail": "prepared：已保存操作编号，等待 CPA 热更新与读回确认。",
            },
            request_id,
        )
        attempted = False
        verified = False
        try:
            current, version = cpa_api_key_snapshot(cfg)
            if (
                current != before
                or (issue and original_tag != version)
                or (authorize and not authorize())
            ):
                raise RuntimeError("CPA list or permissions changed")
            attempted = True
            cpa_management_request(cfg, "PUT", expected, etag=version)
            verify_key_state(cfg, expected, target, issuing)
            verified = True
            pool_meta = meta.setdefault(cfg["id"], {})
            if issuing:
                pool_meta[key_id(target)] = {
                    "identity": identity,
                    "note": note,
                    "createdAt": int(time.time()),
                    "pool": cfg["name"],
                }
                if member:
                    pool_meta[key_id(target)].update(member_identity.key_fields(member))
                    pool_meta[key_id(target)]["historyId"] = billing_usage.history_id(
                        billing_scope(target)
                    )
                    member_identity.seen(meta, cfg["id"], member["memberId"])
                if old_key or provision:

                    def confirm(etag=None):
                        active, current_etag = cpa_api_key_snapshot(cfg)
                        if (
                            active != expected
                            or read_api_keys(cfg["configPath"]) != expected
                            or (etag and current_etag != etag)
                            or (authorize and not authorize())
                        ):
                            raise RuntimeError("Key list or permission changed")
                        return current_etag

                    operation["phase"] = "issued"
                    save_key_meta(meta)
                    bound = confirm()
                    if bound == version:
                        raise RuntimeError("Unchanged CPA revision")
                    if provision:
                        provision.apply(expected, lambda: confirm(bound))
                    if old_key:
                        verify_key_state(cfg, expected, old_key, False)
                        confirm(bound)
                        member_identity.retired(
                            meta,
                            cfg["id"],
                            kid,
                            billing_usage.history_id(billing_scope(old_key)),
                            int(time.time()),
                        )
            else:
                # Keep labels attached to historical usage after revocation.
                member_identity.retired(
                    meta,
                    cfg["id"],
                    key_id(target),
                    billing_usage.history_id(billing_scope(target)),
                    int(time.time()),
                )
            operation.update(
                {"status": "succeeded", "phase": "verified", "finishedAt": int(time.time())}
            )
            save_key_meta(meta)
        except Exception as exc:
            precondition_failed = (
                not verified and isinstance(exc, urllib.error.HTTPError) and exc.code == 412
            )
            rolled_back = not attempted or precondition_failed
            if (
                attempted
                and not precondition_failed
                and not verified
                and not (issuing and (issue or old_key))
            ):
                try:
                    current, version = cpa_api_key_snapshot(cfg)
                    if current == expected:
                        cpa_management_request(cfg, "PUT", before, etag=version)
                        verify_key_state(cfg, before, target, kind != "create")
                        rolled_back = True
                    elif current == before:
                        verify_key_state(cfg, before, target, kind != "create")
                        rolled_back = True
                except Exception:
                    rolled_back = False
            # Restore metadata from disk, not a potentially modified in-memory object.
            try:
                original = load_key_meta(strict=True)
                operation.update(
                    {
                        "status": "failed" if rolled_back else "reconcile_required",
                        "phase": (
                            "precondition-failed"
                            if precondition_failed
                            else "rolled-back"
                            if rolled_back
                            else operation["phase"]
                            if operation["phase"] in ("issued", "retiring")
                            else "verification-required"
                        ),
                        "errorClass": type(exc).__name__,
                        "finishedAt": int(time.time()),
                    }
                )
                original.setdefault("_operations", {})[request_id] = operation
                if (
                    rolled_back
                    and member
                    and member_payload
                    and member_payload.get("memberMode") == "new"
                ):
                    bound = any(
                        member["memberId"] in member_identity.linked_ids(original, pid)
                        for pid in registered_pool_ids()
                    )
                    if not bound and original.get("_members", {}).get(member["memberId"]) == member:
                        original["_members"].pop(member["memberId"], None)
                save_key_meta(original)
            except Exception:
                operation["status"] = "reconcile_required"
            invalidate_status_cache()
            emit_event(
                "key_" + kind,
                cfg["id"],
                operation["status"],
                {
                    "title": (
                        "Key 操作并发冲突"
                        if precondition_failed
                        else "Key 操作已回滚"
                        if rolled_back
                        else "Key 操作待核对"
                    ),
                    "detail": operation["phase"] + "；错误类型：" + type(exc).__name__,
                },
                request_id,
            )
            message = (
                "Key 列表已被其他管理员修改；本次未写入，请重新读取后使用新的操作编号。"
                if precondition_failed
                else "Key 操作失败并已回滚。"
                if rolled_back
                else "Key 操作结果待核对；请保留操作编号。"
            )
            raise KeyOperationError(
                message,
                request_id,
                operation["status"],
                409 if operation["status"] == "failed" else 500,
            ) from exc
        invalidate_status_cache()
        emit_event(
            "key_" + kind,
            cfg["id"],
            "succeeded",
            {
                "title": {
                    "create": "Key 创建完成",
                    "rotate": "Key 轮换完成",
                    "delete": "Key 撤销完成",
                }[kind],
                "detail": "verified：已读回持久配置，新请求授权验证通过；未重启 CPA。",
            },
            request_id,
        )
        # The monitor also reconciles legacy operations and out-of-band changes.
        BILLING_MEMBERSHIP_STATE.pop(cfg["id"], None)
        ops_runtime.KEYS_CHANGED.set()
        return key_operation_response(cfg, operation, expected, False)


def create_api_key(
    pool_id,
    identity,
    note,
    request_id=None,
    *,
    member_payload=None,
    member_scope=None,
    member_proposal=None,
    issue=None,
    authorize=None,
    rights=permissions.ALL,
):
    return mutate_api_key(
        "create",
        pool_id,
        identity=identity,
        note=note,
        request_id=request_id,
        member_payload=member_payload,
        member_scope=member_scope,
        member_proposal=member_proposal,
        issue=issue,
        authorize=authorize,
        rights=rights,
    )


def delete_api_key(pool_id, kid, request_id=None, *, authorize=None):
    return mutate_api_key("delete", pool_id, kid=kid, request_id=request_id, authorize=authorize)


KEY_LIMIT_PERIODS = issuance.PERIODS


def billing_scope(api_key):
    return hashlib.sha256(b"cli-proxy-api:caller-scope:v1\0" + api_key.encode("utf-8")).hexdigest()


def billing_plan_id(cfg, scope):
    return "ops-key-" + cfg["id"] + "-" + scope


def billing_request(cfg, method, path, body=None, *, api=None):
    """Only server-selected, pool-local billing operations are reachable."""
    allowed = {
        ("GET", PLUGINS),
        ("GET", "/keys"),
        ("GET", "/plans"),
        ("GET", "/config"),
        ("POST", "/plans"),
        ("PATCH", "/plans"),
        ("POST", "/keys/sync"),
        ("POST", "/keys/unbind"),
        ("POST", "/keys/concurrency"),
    }
    if (method, path) not in allowed or cfg.get("apiBase") != f"http://127.0.0.1:{cfg['port']}":
        raise ValueError("unsupported billing operation")
    secret = read_env_value(
        os.path.join(os.path.dirname(cfg["keeperDataDir"]), ".env"), "CPA_MANAGEMENT_KEY"
    )
    if not secret:
        raise RuntimeError("billing management unavailable")
    headers = {"Authorization": "Bearer " + secret, "Content-Type": "application/json"}
    endpoint = {PLUGINS: PLUGINS, "/config": BILLING_CONFIG}.get(path)
    if endpoint is None:
        if api is None:
            raise ValueError("billing route not verified")
        endpoint, extra = api.request(method, path)
        headers.update(extra)
    request = urllib.request.Request(
        cfg["apiBase"] + endpoint,
        method=method,
        data=json.dumps(body, allow_nan=False).encode("utf-8") if body is not None else None,
        headers=headers,
    )
    opener = ops_runtime.loopback_opener()
    with gate.attempt("cpa", cfg["port"]), opener.open(request, timeout=8) as response:
        raw = read_reply(response, 2 * 1024 * 1024)
    if len(raw) > 2 * 1024 * 1024:
        raise RuntimeError("billing response too large")
    return billing_reply(json.loads(raw, object_pairs_hook=peer_policy.unique_object))


def limit_amount(value, input_value=False):
    if isinstance(value, bool) or value is None:
        raise ValueError("invalid amount")
    if input_value and (
        not isinstance(value, str)
        or not re.fullmatch(r"(?:0|[1-9][0-9]{0,6})(?:\.[0-9]{1,2})?", value)
    ):
        raise ValueError("amount must be a decimal string with at most two decimal places")
    try:
        amount = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("invalid amount") from exc
    if (
        not amount.is_finite()
        or amount < 0
        or amount > Decimal("1e30")
        or amount.as_tuple().exponent < -324
    ):
        raise ValueError("invalid amount")
    if input_value:
        if amount <= 0 or amount > 1000000:
            raise ValueError("amount must be greater than zero and at most 1000000 USD")
        return format(amount.quantize(Decimal("0.01")), "f")
    return format(amount.copy_abs(), "f")


def valid_concurrency(value):
    return type(value) is int and 0 <= value <= 10000


def normalize_limit_policy(value):
    if isinstance(value, dict) and set(value) == {"concurrency"}:
        if not valid_concurrency(value["concurrency"]):
            raise ValueError("invalid concurrency limit")
        return {"concurrency": value["concurrency"]}
    if (
        not isinstance(value, dict)
        or set(value) - {"cycleAnchor"} != {"enabled", "amount", "period"}
        or type(value["enabled"]) is not bool
    ):
        raise ValueError("policy requires enabled, amount and period")
    if "cycleAnchor" in value:
        anchor = value["cycleAnchor"]
        if not value["enabled"] or (anchor is not None and not budget_cycle.valid(anchor)):
            raise ValueError("invalid cycle anchor")
    if not value["enabled"]:
        if value["amount"] is not None or value["period"] is not None:
            raise ValueError("disabled policy requires null amount and period")
        return {"enabled": False, "amount": None, "period": None}
    if not isinstance(value["period"], str) or value["period"] not in KEY_LIMIT_PERIODS:
        raise ValueError("unknown quota period")
    return {
        "enabled": True,
        "amount": limit_amount(value["amount"], True),
        "period": value["period"],
        **({"cycleAnchor": value["cycleAnchor"]} if "cycleAnchor" in value else {}),
    }


def limit_cfg(pool_id):
    for cfg in CLIPROXY_STACKS:
        if cfg["id"] == pool_id:
            return cfg
    raise ValueError("unknown pool")


def billing_key_records(cfg, **options):
    rows = billing_request(cfg, "GET", "/keys", **options).get("keys")
    if not isinstance(rows, list):
        raise RuntimeError("invalid billing data")
    records = {}
    for row in rows:
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("scope"), str)
            or not re.fullmatch("[0-9a-f]{64}", row["scope"])
            or row["scope"] in records
        ):
            raise RuntimeError("invalid billing keys")
        records[row["scope"]] = row
    return records


def billing_snapshot(cfg):
    status = billing_request(cfg, "GET", PLUGINS)
    plugin = active_billing(status)
    if plugin is None:
        raise RuntimeError("billing plugin unavailable")
    api = BillingAPI().observe(plugin)
    options = {"api": api}
    records = billing_key_records(cfg, **options)
    plans = billing_request(cfg, "GET", "/plans", **options).get("plans")
    if not isinstance(plans, list):
        raise RuntimeError("invalid billing plans")
    catalog = {}
    for plan in plans:
        if (
            not isinstance(plan, dict)
            or not isinstance(plan.get("id"), str)
            or plan["id"] in catalog
        ):
            raise RuntimeError("invalid billing plans")
        catalog[plan["id"]] = plan
    return {"records": records, "plans": catalog, "usdBudgets": api.budgets, "_api": api}


def limit_bindings(snapshot, plan_id):
    # Reuse a single reverse index for a list response. Never share it across
    # snapshots or use an earlier read to authorize a write.
    bindings = snapshot.get("_bindings")
    if bindings is None:
        bindings = plan_members(snapshot["records"])
    return bindings.get(plan_id, [])


def limit_version(cfg, api_key, snapshot, note=None, *, concurrency=None):
    if note is None:
        note = key_meta_for(cfg["id"], api_key)
    scope = billing_scope(api_key)
    row = snapshot["records"].get(scope, {})
    plan_id = billing_plan_id(cfg, scope)
    # Traffic counters are excluded so ordinary usage does not invalidate edits.
    value = {
        "pool": cfg["id"],
        "keyId": key_id(api_key),
        "target": [
            note.get(field)
            for field in ("memberId", "memberVersion", "createdAt", "alias", "identity")
        ],
        "boundPlan": row.get("plan_id") or "",
        "plan": plan_settings(snapshot["plans"].get(row.get("plan_id") or plan_id)),
        "bindings": limit_bindings(snapshot, plan_id),
    }
    if snapshot.get("_api"):
        value["plugin"] = snapshot["_api"].identity
    if concurrency is None:
        concurrency = row.get("concurrency_limit")
    if concurrency:
        value["concurrency"] = concurrency
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, allow_nan=False).encode("utf-8")
    ).hexdigest()


def owned_limit_plan(cfg, api_key, snapshot):
    scope = billing_scope(api_key)
    row = snapshot["records"].get(scope, {})
    own_id = billing_plan_id(cfg, scope)
    if row.get("plan_id") and row["plan_id"] != own_id:
        raise ValueError("policy is managed outside Ops")
    if any(other != scope for other in limit_bindings(snapshot, own_id)):
        raise ValueError("policy is shared outside Ops")
    plan = snapshot["plans"].get(own_id)
    if plan is not None:
        windows = plan.get("windows")
        if (
            plan.get("shared_quota", False) is not False
            or plan.get("currency") != "USD"
            or plan.get("scopes") not in (None, [], [scope])
            or not isinstance(windows, list)
            or len(windows) != 1
            or not isinstance(windows[0], dict)
            or not windows[0].get("id")
            or windows[0].get("period_seconds") not in KEY_LIMIT_PERIODS.values()
            or windows[0].get("token_limit", 0) != 0
            or windows[0].get("request_limit", 0) != 0
        ):
            raise ValueError("policy is managed outside Ops")
        limit_amount(str(windows[0].get("amount")), True)
        budget_cycle.native(windows[0])
    return plan


def limit_timestamp(value):
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError("invalid quota timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("invalid quota timestamp") from exc
    if parsed.tzinfo is None or parsed.year < 1970:
        raise ValueError("invalid quota timestamp")
    return value


def key_limit_row(cfg, api_key, meta, snapshot=None):
    note = key_meta_for(cfg["id"], api_key, meta)
    result = {
        "keyId": key_id(api_key),
        "label": display_label_for_key(api_key, note),
        "maskedKey": mask_key(api_key),
        "policy": {"enabled": None, "amount": None, "period": None},
        "usage": {"used": None, "remaining": None, "periodStart": None, "periodEnd": None},
        "state": "unavailable",
        "version": None,
        "concurrencyLimit": None,
    }
    if snapshot is None:
        return result
    scope = billing_scope(api_key)
    native_row = snapshot["records"].get(scope, {})
    result["version"] = limit_version(cfg, api_key, snapshot, note)
    limit = native_row.get("concurrency_limit")
    try:
        active = billing_key_active(native_row)
    except ValueError:
        result["version"] = None
        return result
    if valid_concurrency(limit) and active:
        result["concurrencyLimit"] = limit
    try:
        plan = owned_limit_plan(cfg, api_key, snapshot)
    except ValueError:
        result["state"] = "unmanaged"
        return result
    if native_row.get("deleted_at"):
        return result
    if scope not in snapshot["records"] or native_row.get("in_config") is False:
        # A brand new key can be synchronized during its first budget save.
        # Explicitly inactive entries must first return to the live roster.
        if not native_row.get("plan_id"):
            result["state"] = "syncing"
        if native_row.get("in_config") is False:
            result["version"] = None
        return result
    if not native_row.get("plan_id"):
        result.update(policy={"enabled": False, "amount": None, "period": None}, state="unlimited")
        return result
    if plan is None:
        return result
    window = plan["windows"][0]
    period = next(
        name for name, seconds in KEY_LIMIT_PERIODS.items() if seconds == window["period_seconds"]
    )
    amount = limit_amount(str(window["amount"]), True)
    views = native_row.get("windows")
    if (
        not isinstance(views, list)
        or len(views) != 1
        or not isinstance(views[0], dict)
        or views[0].get("id") != window["id"]
        or not budget_cycle.consistent(views[0], window)
    ):
        return result
    dimensions = views[0].get("dimensions")
    if not isinstance(dimensions, list):
        return result
    balances = [
        item
        for item in dimensions
        if isinstance(item, dict)
        and item.get("metric") == "amount"
        and item.get("currency") == "USD"
    ]
    if len(balances) != 1:
        return result
    try:
        used, remaining = (limit_amount(balances[0].get(name)) for name in ("used", "remaining"))
        if Decimal(limit_amount(balances[0].get("limit"))) != Decimal(amount):
            return result
        started, ended = (limit_timestamp(views[0].get(name)) for name in ("start_at", "end_at"))
    except ValueError:
        return result
    result.update(
        policy={"enabled": True, "amount": amount, "period": period},
        usage={"used": used, "remaining": remaining, "periodStart": started, "periodEnd": ended},
        state="exhausted" if Decimal(used) >= Decimal(amount) else "active",
    )
    if (anchor := budget_cycle.native(window)) is not None:
        result["policy"]["cycleAnchor"] = anchor
    return result


def key_limits_payload(cfg, native_keys, snapshot=None):
    meta, held, error = _read_key_status()
    if snapshot is not None:
        snapshot = dict(snapshot, _bindings=plan_members(snapshot["records"]))
    rows = [key_limit_row(cfg, api_key, meta, snapshot) for api_key in native_keys]
    available = snapshot is not None and all(row["state"] != "unavailable" for row in rows)
    result = {
        "ok": available,
        "pool": cfg["id"],
        "poolName": cfg["name"],
        "available": available,
        "currency": "USD",
        "pluginHealth": {
            "available": snapshot is not None,
            "usdBudgets": snapshot is not None and snapshot.get("usdBudgets") is True,
        },
        "writePending": error is not None or cfg["id"] in held,
        "keys": rows,
    }
    if snapshot is not None and not result["writePending"]:
        result["configVersion"] = key_issuance.versions(cfg, meta, native_keys)["configVersion"]
    if not available:
        result["error"] = "金额限额暂不可读取；不会将未知用量当作零或不限额。"
    return result


def get_key_limits(pool_id):
    cfg = limit_cfg(pool_id)
    try:
        keys = read_api_keys(cfg["configPath"])
    except Exception:
        return key_limits_payload(cfg, [], None)
    try:
        snapshot = billing_snapshot(cfg)
        return key_limits_payload(cfg, keys, snapshot)
    except Exception:
        return key_limits_payload(cfg, keys, None)


def same_limit_policy(policy, anchor, row):
    if row["state"] in ("unavailable", "unmanaged", "syncing"):
        return False
    saved = dict(row["policy"])
    actual = saved.pop("cycleAnchor", None)
    return saved == policy and budget_cycle.equivalent(
        actual, anchor, KEY_LIMIT_PERIODS.get(policy["period"])
    )


def mutate_key_limit(
    pool_id,
    kid,
    policy,
    expected_version,
    request_id,
    *,
    batch_guard=None,
    authorize=None,
    rights=permissions.ALL,
):
    cfg = limit_cfg(pool_id)
    policy = normalize_limit_policy(policy)
    concurrent = "concurrency" in policy
    label = "并发限制" if concurrent else "美元预算"
    if not isinstance(request_id, str) or (batch_guard and not request_id):
        raise ValueError("requestId required")
    request_id = normalize_request_id(request_id)
    try:
        issuance.edit_rights(policy, rights, batch=batch_guard is not None)
    except PolicyConflict:
        raise KeyOperationError("授权已变化。", request_id, "failed", 403) from None
    if not isinstance(kid, str) or not re.fullmatch("[0-9a-f]{18}", kid):
        raise ValueError("invalid key id")
    if not isinstance(expected_version, str) or not re.fullmatch("[0-9a-f]{64}", expected_version):
        raise ValueError("refresh quota policy before editing")
    fingerprint = hashlib.sha256(
        json.dumps([cfg["id"], kid, policy, expected_version], sort_keys=True).encode("utf-8")
    ).hexdigest()
    with MUTATION_LOCK:
        meta = load_key_meta(strict=True)
        if authorize and not authorize():
            raise KeyOperationError("授权已变化。", request_id, "failed", 403)
        if batch_guard and not batch_guard(cfg, meta):
            raise KeyOperationError("权限或成员已变化，请重新核对。", request_id, "conflict")
        if request_id in meta.get("_operations", {}):
            raise KeyOperationError("操作编号已使用。", request_id, "conflict")
        journal = meta.setdefault("_limitOperations", {})
        previous = journal.get(request_id)
        if previous:
            if (
                previous.get("actor") != request_actor.get()
                or previous.get("fingerprint") != fingerprint
            ):
                raise KeyOperationError("操作编号已用于其它限额修改。", request_id, "conflict")
            if previous.get("status") != "succeeded":
                raise KeyOperationError(
                    "原限额修改待核对，不会重复执行。",
                    request_id,
                    previous.get("status") or "reconcile_required",
                )
            result = {"pool": cfg["id"]} if batch_guard else get_key_limits(cfg["id"])
            result.update(
                ok=True, requestId=request_id, operationStatus="succeeded", replayed=True, keyId=kid
            )
            return result
        if pending_key_write(meta, cfg["id"]):
            raise KeyOperationError(POOL_HELD, request_id, "failed", code="pool-held")
        keys = cpa_api_keys(cfg)
        if set(keys) != set(read_api_keys(cfg["configPath"])):
            raise KeyOperationError("原生 Key 列表待核对。", request_id, "conflict")
        api_key = next((key for key in keys if key_id(key) == kid), None)
        if api_key is None:
            raise ValueError("key not found in this pool")
        snapshot = billing_snapshot(cfg)
        before_row = key_limit_row(cfg, api_key, meta, snapshot)
        if before_row["version"] != expected_version:
            raise KeyOperationError("成员或限额已改变，请刷新后重试。", request_id, "conflict")
        scope = billing_scope(api_key)
        if batch_guard and before_row["concurrencyLimit"] is None:
            raise KeyOperationError("请等待 Billing 同步后重试。", request_id, "conflict")
        plan = anchor = None
        same_cycle = False
        if concurrent:
            # A native per-Key limit is independent of any plan, including shared plans.
            if before_row["concurrencyLimit"] is None:
                raise KeyOperationError("并发限制尚未同步，请刷新后重试。", request_id, "conflict")
        else:
            try:
                plan = owned_limit_plan(cfg, api_key, snapshot)
            except ValueError as exc:
                raise KeyOperationError(
                    "该预算由其他方式维护，请在 Billing 核对。", request_id, "conflict"
                ) from exc
            own_id = billing_plan_id(cfg, scope)
            if before_row["state"] == "syncing" and (
                batch_guard or not before_row["version"] or not policy["enabled"]
            ):
                raise KeyOperationError("请等待 Billing 同步后重试。", request_id, "conflict")
            if before_row["state"] == "unavailable":
                raise RuntimeError("billing usage unavailable")
            previous = before_row["policy"]
            try:
                anchor, same_cycle = budget_cycle.resolve(
                    policy,
                    KEY_LIMIT_PERIODS.get(policy["period"]),
                    previous.get("cycleAnchor"),
                    KEY_LIMIT_PERIODS.get(previous.get("period")),
                )
            except ValueError as exc:
                raise KeyOperationError(
                    "重置时间已失效，请重新选择。", request_id, "conflict"
                ) from exc
            if policy["enabled"]:
                try:
                    issuance.cycle_rights(
                        rights, same=same_cycle, previous=plan is not None, anchor=anchor
                    )
                except PolicyConflict:
                    raise KeyOperationError("授权已变化。", request_id, "failed", 403) from None
            if policy["enabled"] and snapshot.get("usdBudgets") is False:
                raise KeyOperationError(
                    "美元预算需要 Billing 1.4.13 或更高版本。", request_id, "conflict"
                )
            policy.pop("cycleAnchor", None)
        api = snapshot.get("_api")
        options = {"api": api} if api else {}
        if api:
            try:
                if concurrent:
                    api.require("POST", "/keys/concurrency")
                elif policy["enabled"]:
                    api.require("PATCH" if plan else "POST", "/plans")
                else:
                    api.require("POST", "/keys/unbind")
                if before_row["state"] == "syncing":
                    api.require("POST", "/keys/sync")
            except ValueError as exc:
                raise KeyOperationError(
                    "当前 Billing 不支持此操作。", request_id, "conflict"
                ) from exc
        if authorize and not authorize():
            raise KeyOperationError("授权已变化。", request_id, "failed", 403)
        operation = {
            "requestId": request_id,
            "pool": cfg["id"],
            "keyId": kid,
            "kind": "limits",
            "poolRef": key_issuance.reference(cfg),
            "action": "concurrency" if concurrent else "budget",
            "fingerprint": fingerprint,
            "actor": request_actor.get(),
            "status": "running",
            "phase": "prepared",
            "startedAt": int(time.time()),
        }
        journal[request_id] = operation
        save_key_meta(meta)
        attempted = False
        try:
            if scope not in snapshot["records"] or snapshot["records"][scope].get("deleted_at"):
                if batch_guard:
                    raise RuntimeError("batch cannot synchronize keys")
                # A budget may be edited before background reconciliation finishes.
                if (
                    set(cpa_api_keys(cfg)) != set(keys)
                    or set(read_api_keys(cfg["configPath"])) != set(keys)
                    or (authorize and not authorize())
                ):
                    raise RuntimeError("native key list changed")
                billing_request(
                    cfg, "POST", "/keys/sync", {"keys": keys, "allow_empty": False}, **options
                )
            current = billing_snapshot(cfg)
            if (
                scope not in current["records"]
                or not billing_key_active(current["records"][scope])
                or set(cpa_api_keys(cfg)) != set(keys)
                or set(read_api_keys(cfg["configPath"])) != set(keys)
                or limit_version(cfg, api_key, current, key_meta_for(cfg["id"], api_key, meta))
                != expected_version
                or (not concurrent and policy["enabled"] and current.get("usdBudgets") is False)
                or (batch_guard and not batch_guard(cfg, meta))
                or (authorize and not authorize())
            ):
                raise RuntimeError("policy changed before write")
            attempted = not concurrent or policy["concurrency"] != before_row["concurrencyLimit"]
            if concurrent:
                if attempted:
                    billing_request(
                        cfg,
                        "POST",
                        "/keys/concurrency",
                        {"scope": scope, "concurrency_limit": policy["concurrency"]},
                        **options,
                    )
            elif policy["enabled"]:
                window = {
                    "name": "金额额度",
                    "period_seconds": KEY_LIMIT_PERIODS[policy["period"]],
                    "amount": float(Decimal(policy["amount"])),
                }
                budget_cycle.set_window(window, anchor)
                if plan is not None:
                    old = plan["windows"][0]
                    window["id"] = old["id"]
                    if same_cycle and anchor is not None:
                        window["cycle_anchor_at"] = old["cycle_anchor_at"]
                body = {"id": own_id, "currency": "USD", "windows": [window], "scopes": [scope]}
                if plan is None:
                    body["name"] = "Ops Key " + kid
                method = "POST" if plan is None else "PATCH"
                billing_request(cfg, method, "/plans", body, **options)
            elif current["records"].get(scope, {}).get("plan_id"):
                billing_request(cfg, "POST", "/keys/unbind", {"scope": scope}, **options)
            after = billing_snapshot(cfg)
            if getattr(after.get("_api"), "identity", None) != getattr(api, "identity", None):
                raise RuntimeError("billing plugin changed during write")
            after_row = key_limit_row(cfg, api_key, meta, after)
            if concurrent:
                if after_row["concurrencyLimit"] != policy["concurrency"]:
                    raise RuntimeError("concurrency read-back failed")
            elif not same_limit_policy(policy, anchor, after_row):
                raise RuntimeError("quota policy read-back failed")
            elif after_row["concurrencyLimit"] != before_row["concurrencyLimit"]:
                raise RuntimeError("concurrency changed during a budget update")
            if policy.get("enabled") and plan is not None:
                after_window = after["plans"][own_id]["windows"][0]
                if after_window["id"] != plan["windows"][0]["id"]:
                    raise RuntimeError("quota window identity changed")
                if same_cycle and (
                    after_window.get("cycle_anchor_at") != plan["windows"][0].get("cycle_anchor_at")
                ):
                    raise RuntimeError("quota cycle anchor changed")
            if set(cpa_api_keys(cfg)) != set(keys) or set(read_api_keys(cfg["configPath"])) != set(
                keys
            ):
                raise RuntimeError("native key list changed during quota update")
            if same_cycle:
                old, new = before_row["usage"], after_row["usage"]
                if (
                    old["periodStart"]
                    and old["periodEnd"]
                    and datetime.fromisoformat(old["periodEnd"].replace("Z", "+00:00")).timestamp()
                    > time.time()
                    and (
                        new["periodStart"] != old["periodStart"]
                        or new["periodEnd"] != old["periodEnd"]
                        or Decimal(new["used"]) < Decimal(old["used"])
                    )
                ):
                    raise RuntimeError("quota cycle changed unexpectedly")
            operation.update(status="succeeded", phase="verified", finishedAt=int(time.time()))
            save_key_meta(meta)
        except Exception as exc:
            # Rebinding or restoring a prior window can erase legitimate traffic.
            # Preserve uncertain plugin writes for review instead of "rolling back"
            # usage or overwriting a concurrent native-administrator change.
            operation.update(
                status="reconcile_required" if attempted else "failed",
                phase="verification-required" if attempted else "not-applied",
                finishedAt=int(time.time()),
                errorClass=type(exc).__name__,
            )
            try:
                save_key_meta(meta)
            except Exception:
                pass
            emit_event(
                "key_limits",
                cfg["id"],
                operation["status"],
                {"title": f"Key {label}待核对", "detail": "请保留操作编号，由总管理员核对。"},
                request_id,
            )
            raise KeyOperationError(
                f"{label}修改结果待核对。" if attempted else f"{label}未修改，请刷新后重试。",
                request_id,
                operation["status"],
                409 if attempted else 503,
            ) from exc
        if concurrent:
            limit = policy["concurrency"]
            detail = (
                f"该 Key 最多同时处理 {limit} 个请求。" if limit else "已取消该 Key 的并发限制。"
            )
        else:
            detail = (
                "仅更新该 Key 的金额额度。改变周期会开启新周期。"
                if policy["enabled"]
                else "已取消预算。历史消费记录保留，重新启用将从新额度周期开始。"
            )
            invalidate_status_cache()
        emit_event(
            "key_limits",
            cfg["id"],
            "succeeded",
            {"title": f"Key {label}已更新", "detail": detail},
            request_id,
        )
        result = {"pool": cfg["id"]} if batch_guard else key_limits_payload(cfg, keys, after)
        if batch_guard and concurrent:
            # Continue only if concurrency was the sole configuration change.
            projected = limit_version(
                cfg,
                api_key,
                snapshot,
                key_meta_for(cfg["id"], api_key, meta),
                concurrency=policy["concurrency"],
            )
            if after_row["version"] == projected:
                result["nextVersion"] = projected
        result.update(
            ok=True, requestId=request_id, operationStatus="succeeded", replayed=False, keyId=kid
        )
        return result


def count_files(path):
    try:
        if not os.path.isdir(path):
            return 0
        total = 0
        for _, _, files in os.walk(path):
            total += len(files)
        return total
    except Exception:
        return 0


@contextmanager
def sqlite_connect_ro(db_path):
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2)
    try:
        yield con
    finally:
        # sqlite3.Connection.__exit__ commits/rolls back, but does not close the
        # connection. Explicit closure avoids accumulating live SQLite handles.
        con.close()


def codex_oauth_predicate(prefix=""):
    return (
        f"lower(coalesce({prefix}type,''))='codex' "
        f"and lower(coalesce({prefix}auth_type_name,''))='oauth'"
    )


def usage_identity_summary(data_dir):
    db_path = os.path.join(data_dir, "app.db")
    default = {
        "enabled": 0,
        "usedEnabled": 0,
        "notDeleted": 0,
        "codexEnabled": 0,
        "openaiCompatEnabled": 0,
        "oauthEnabled": 0,
        "ok": False,
    }
    try:
        with sqlite_connect_ro(db_path) as con:
            cur = con.cursor()
            enabled_predicate = "coalesce(disabled,0)=0"
            (
                not_deleted,
                enabled,
                used_enabled,
                codex_enabled,
                openai_compat_enabled,
                oauth_enabled,
            ) = cur.execute(
                "select count(*), "
                f"count(case when {enabled_predicate} then 1 end), "
                f"count(case when {enabled_predicate} and coalesce(total_requests,0)>0 then 1 end), "
                f"count(case when {enabled_predicate} and {codex_oauth_predicate()} then 1 end), "
                f"count(case when {enabled_predicate} and type='openai' then 1 end), "
                f"count(case when {enabled_predicate} and auth_type_name='oauth' then 1 end) "
                "from usage_identities where coalesce(is_deleted,0)=0"
            ).fetchone()
        return {
            "enabled": enabled,
            "usedEnabled": used_enabled,
            "notDeleted": not_deleted,
            "codexEnabled": codex_enabled,
            "openaiCompatEnabled": openai_compat_enabled,
            "oauthEnabled": oauth_enabled,
            "ok": True,
        }
    except Exception as e:
        default["error"] = str(e)
        return default


def read_env_value(env_path, key):
    try:
        with open(env_path, encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                name, value = line.split("=", 1)
                if name.strip() != key:
                    continue
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in ('"', "'"):
                    value = value[1:-1]
                return value
    except Exception:
        return ""
    return ""


def codex_credential_request(cfg, action, target):
    method, path = {
        "list": ("GET", "?auth_index=" + quote(target["auth_index"], safe="")),
        "status": ("PATCH", "/status"),
        "refresh": ("POST", "/refresh"),
    }[action]
    key = read_env_value(
        os.path.join(os.path.dirname(cfg["keeperDataDir"]), ".env"), "CPA_MANAGEMENT_KEY"
    )
    if not key:
        raise RuntimeError("CPA management credential unavailable")
    status, _, raw = native_management._exchange(
        method,
        "/v8/management/credentials" + path,
        b"" if method == "GET" else json.dumps(target).encode(),
        "application/json",
        key,
        {},
        upstream_port=cfg["port"],
    )
    if status != 200:
        raise RuntimeError("Codex credential operation failed")
    return json.loads(raw) if method in ("GET", "PATCH") else None


def quota_codex_accounts(cfg):
    db_path = os.path.join(cfg["keeperDataDir"], "app.db")
    try:
        with sqlite_connect_ro(db_path) as con:
            con.row_factory = sqlite3.Row
            rows = con.execute(
                "select identity, name, file_name, account_id, disabled from usage_identities "
                "where coalesce(is_deleted,0)=0 and " + codex_oauth_predicate() + " "
                "and coalesce(identity,'')<>'' order by id"
            ).fetchall()
        return quota_guard.tracked(cfg, [dict(row) for row in rows])
    except Exception as exc:
        raise RuntimeError("Codex account metadata is unavailable") from exc


def auth_row_label(row):
    if not isinstance(row, dict):
        return "Codex account"
    for key in ("name", "file_name", "identity"):
        value = str(row.get(key) or "").strip()
        if value:
            return value
    return "Codex account"


def post_json_with_cookies(opener, url, payload=None, timeout=8, method="POST"):
    body = None
    headers = {"X-CPA-Usage-Keeper-Request": "fetch", "User-Agent": "CPA-Ops-Keeper/1.0"}
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    with opener.open(req, timeout=timeout) as resp:
        limit = 8 * 1024 * 1024
        raw = read_reply(resp, limit)
        if len(raw) > limit:
            raise RuntimeError("Keeper response too large")
        if not raw:
            return {}
        return json.loads(raw.decode("utf-8"))


@contextmanager
def usage_keeper_session(cfg, login_timeout=5):
    api_base = (cfg.get("usageProbeUrl") or "").rstrip("/") + "/api/v1"
    parsed = urlparse(api_base)
    if (
        parsed.scheme != "http"
        or parsed.hostname not in ("127.0.0.1", "::1")
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise RuntimeError("usage keeper session requires a loopback HTTP URL")
    password = read_env_value(
        os.path.join(os.path.dirname(cfg["keeperDataDir"]), ".env"), "LOGIN_PASSWORD"
    )
    if not password:
        raise RuntimeError("missing usage keeper LOGIN_PASSWORD")
    jar = http.cookiejar.CookieJar()
    opener = ops_runtime.loopback_opener(jar)
    try:
        try:
            with gate.attempt("keeper", cfg["port"]):
                post_json_with_cookies(
                    opener, api_base + "/auth/login", {"password": password}, timeout=login_timeout
                )
        finally:
            del password
        yield opener, api_base
    finally:
        # Login may have issued a cookie before a read/parse error. Always try to
        # revoke it, including refresh errors and deadlines, without hiding the
        # original result. Each caller owns its own jar; no shared-session races.
        try:
            if len(jar):
                post_json_with_cookies(opener, api_base + "/auth/logout", {}, timeout=5)
        except Exception as exc:
            # After Keeper invalidates a session there is nothing left to revoke.
            if not isinstance(exc, urllib.error.HTTPError) or exc.code != 401:
                emit_event(
                    "keeper_session_logout",
                    cfg["id"],
                    "failed",
                    {"title": "Keeper 临时会话退出失败", "detail": type(exc).__name__},
                )
        finally:
            jar.clear()


def quota_state_for(pool_id):
    cfg = stack_by_id(pool_id)
    pool = cfg["id"] if cfg else str(pool_id or "")
    state = QUOTA_REFRESH_STATE.get(pool)
    if state is None:
        state = {
            "pool": pool,
            "poolName": cfg["name"] if cfg else pool,
            "enabled": QUOTA_REFRESH_ENABLED,
            "refreshing": False,
            "startedAt": None,
            "lastAttemptAt": None,
            "lastSuccessAt": None,
            "lastFinishedAt": None,
            "lastDurationSec": None,
            "lastTrigger": None,
            "lastError": None,
            "failureCount": 0,
            "retryMode": "normal",
            "lastFullRefreshAt": None,
            "lastResult": None,
            "nextRefreshAt": None,
            "intervalSec": QUOTA_REFRESH_INTERVAL_SEC,
            "staleAfterSec": QUOTA_REFRESH_STALE_AFTER_SEC,
        }
        QUOTA_REFRESH_STATE[pool] = state
    return state


def snapshot_quota_refresh_state(pool_id, public=False):
    with QUOTA_REFRESH_LOCK:
        state = dict(quota_state_for(pool_id))
    state["enabled"] = QUOTA_REFRESH_ENABLED
    state["intervalSec"] = QUOTA_REFRESH_INTERVAL_SEC
    state["staleAfterSec"] = QUOTA_REFRESH_STALE_AFTER_SEC
    if public:
        state.pop("lastError", None)
        state.pop("lastResult", None)
        state.pop("lastTrigger", None)
    return state


def parse_time_to_epoch(value):
    if type(value) in (int, float):
        return int(value) if 0 <= value <= 253402300799 else None
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc)
        return int(dt.timestamp())
    except Exception:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return int(datetime.strptime(text[:19], fmt).timestamp())
        except Exception:
            continue
    return None


def quota_freshness(summary, refresh_state):
    now = int(time.time())
    codex_accounts = int(summary.get("codexAccounts") or 0)
    cached_accounts = int(summary.get("cachedAccounts") or 0)
    available = bool(summary.get("available"))
    updated_at = quota_timestamp(summary.get("oldestRefresh"), local=True)
    age_sec = max(0, now - updated_at) if updated_at else None
    stale_after = int(refresh_state.get("staleAfterSec") or QUOTA_REFRESH_STALE_AFTER_SEC)
    stale = bool((summary.get("capacity") or {}).get("staleAccounts"))
    complete = (
        available
        and cached_accounts == codex_accounts
        and not stale
        and age_sec is not None
        and age_sec <= stale_after
    )

    if summary.get("sourceAvailable") is False:
        status, label, ok = "unknown", "额度来源暂不可读取", False
    elif not QUOTA_REFRESH_ENABLED:
        status, label, ok = "disabled", "自动刷新已关闭", complete
    elif refresh_state.get("refreshing"):
        status, label, ok = "refreshing", "刷新中", complete
    elif codex_accounts <= 0:
        status, label, ok = "no-auths", "无启用 Codex 账号", True
    elif not available and stale:
        status, label, ok = "stale", "数据偏旧", False
    elif not available:
        status, label, ok = "missing", "暂无有效额度缓存", False
    elif cached_accounts < codex_accounts:
        status, label, ok = "partial", "缓存未覆盖全部账号", False
    elif age_sec is None:
        status, label, ok = "unknown", "缓存时间未知", False
    elif age_sec > stale_after or stale:
        status, label, ok = "stale", "数据偏旧", False
    else:
        status, label, ok = "fresh", "数据新鲜", True

    return {
        "status": status,
        "label": label,
        "ok": ok,
        "updatedAt": updated_at,
        "ageSec": age_sec,
        "staleAfterSec": stale_after,
    }


def attach_quota_refresh_status(summary, cfg):
    refresh = snapshot_quota_refresh_state(cfg["id"])
    summary["refresh"] = refresh
    summary["freshness"] = quota_freshness(summary, refresh)
    return summary


def quota_indexes(auth_rows):
    return [r["identity"] for r in auth_rows if r.get("identity") and not r.get("ambiguous")]


def read_quota_cache_items(auth_rows, opener, api_base, timeout=8):
    auth_indexes = quota_indexes(auth_rows)
    if not auth_indexes:
        return []
    data = post_json_with_cookies(
        opener, api_base + "/quota/cache", {"auth_indexes": auth_indexes}, timeout=timeout
    )
    if not quota_reply_ok(data):
        raise ValueError("Keeper quota cache unavailable")
    return data.get("items") or []


def read_quota_cache_summary(cfg, auth_rows, opener, api_base, timeout=8):
    return summarize_quota_cache(
        auth_rows, read_quota_cache_items(auth_rows, opener, api_base, timeout=timeout), cfg=cfg
    )


def poll_quota_refresh_tasks(opener, api_base, auth_indexes, deadline, *, check_pool=None):
    pending = set(auth_indexes)
    completed = set()
    failed = set()
    while pending and time.time() < deadline:
        for auth_index in list(pending):
            if check_pool:
                check_pool()
            remaining = deadline - time.time()
            if remaining <= 0:
                break
            try:
                payload = post_json_with_cookies(
                    opener,
                    f"{api_base}/quota/refresh/{quote(str(auth_index), safe='')}",
                    None,
                    timeout=min(8, max(0.1, remaining)),
                    method="GET",
                )
                status = quota_task_status(payload, auth_index)
                if status in ("completed", "failed"):
                    (completed if status == "completed" else failed).add(auth_index)
                    pending.discard(auth_index)
            except urllib.error.HTTPError as exc:
                with exc:
                    if exc.code != 404:
                        failed.add(auth_index)
                        pending.discard(auth_index)
            except Exception:
                # A transient read error leaves this account pending until the deadline.
                continue
        if pending:
            remaining = deadline - time.time()
            if remaining > 0:
                time.sleep(min(QUOTA_REFRESH_POLL_SEC, remaining))
    return {
        "completed": len(completed),
        "completedIndexes": completed,
        "failed": len(failed),
        "pending": len(pending),
        "failedAuthIndexes": sorted(failed)[:8],
    }


def update_quota_guard(data, authorize=None):
    if (
        set(data) != {"pool", "action", "expectedVersion"}
        or data.get("action") not in ("enable", "disable-wait", "disable-resume")
        or not isinstance(data.get("expectedVersion"), str)
    ):
        return 400, {"ok": False, "error": "请确认号池和自动启停设置。"}
    with MUTATION_LOCK:
        cfg = stack_by_id(data["pool"])
        if not cfg or cfg["id"] != data["pool"]:
            return 404, {"ok": False, "error": "号池已变更，请刷新。"}
        if not QUOTA_REFRESH_ENABLED:
            return 409, {"ok": False, "error": "自动刷新额度已关闭，无法更改自动启停设置。"}
        try:
            change = quota_guard.configure(
                cfg,
                data["action"],
                data["expectedVersion"],
                lambda current: list(reset_client(current).rows().values()),
                lambda action, target: codex_credential_request(cfg, action, target),
                authorize=authorize,
            )
        except PermissionError:
            return 403, {"ok": False}
        except Exception:
            invalidate_status_cache()
            return 503, {"ok": False, "error": "未确认自动启停设置，请刷新后核对。"}
        if change is None:
            return 409, {"ok": False, "error": "设置或暂停名单已更新，请重新确认。"}
        with QUOTA_REFRESH_LOCK:
            state = quota_state_for(cfg["id"])
            if state["refreshing"]:
                state["recheckGuard"] = change["guard"]["enabled"]
            elif change["guard"]["enabled"]:
                state["nextRefreshAt"] = int(time.time())
        invalidate_status_cache()
    enabled = change["guard"]["enabled"]
    detail = (
        "下轮检查按最新额度执行。"
        if enabled
        else "已停止新增自动暂停。"
        + (
            f"已立即恢复 {change['resumed']} 个，未确认 {change['unconfirmed']} 个。"
            if data["action"] == "disable-resume"
            else "现有暂停等待额度恢复。"
        )
    )
    emit_event(
        "quota_guard",
        cfg["id"],
        "warning" if change["unconfirmed"] else "succeeded",
        {"title": "账号自动启停已开启" if enabled else "账号自动启停已关闭", "detail": detail},
    )
    return 200, {"ok": True, "pool": cfg["id"], **change}


def perform_quota_refresh(cfg, *, expected_state=None):
    def check_pool():
        # Disabling a pool drops this state. A later re-enable on the same port
        # must not let an earlier task continue issuing requests for the new run.
        if expected_state is not None:
            with QUOTA_REFRESH_LOCK:
                if QUOTA_REFRESH_STATE.get(cfg["id"]) is not expected_state:
                    raise quota_guard.NotDispatched("quota refresh superseded")

    check_pool()
    started_at = time.time()
    deadline = started_at + QUOTA_REFRESH_TIMEOUT_SEC
    auth_rows = quota_codex_accounts(cfg)
    auth_indexes = quota_indexes(auth_rows)
    result = {
        "pool": cfg["id"],
        "poolName": cfg["name"],
        "accountCount": len(auth_rows),
        "accepted": 0,
        "duplicate": 0,
        "rejected": len(auth_rows) - len(auth_indexes),
        "completed": 0,
        "failed": 0,
        "pending": 0,
        "cachedAccounts": 0,
        "available": False,
    }
    if not auth_indexes:
        result.update(ok=not auth_rows, status="partial" if auth_rows else "no-auths")
        return result

    def request(action, target):
        check_pool()
        return codex_credential_request(cfg, action, target)

    check_pool()
    quota_guard.prepare(cfg, auth_rows, request, parse_time_to_epoch)
    check_pool()
    remaining = deadline - time.time()
    if remaining <= 0:
        raise TimeoutError("quota refresh deadline exceeded before login")
    with usage_keeper_session(cfg, login_timeout=min(5, remaining)) as (opener, api_base):
        remaining = deadline - time.time()
        if remaining <= 0:
            raise TimeoutError("quota refresh deadline exceeded before enqueue")
        check_pool()
        refresh_resp = post_json_with_cookies(
            opener,
            api_base + "/quota/refresh",
            {"auth_indexes": auth_indexes},
            timeout=min(30, remaining),
        )
        poll_targets = quota_poll_targets(refresh_resp, auth_indexes, result)
        completed = set()
        if poll_targets:
            poll_result = poll_quota_refresh_tasks(
                opener,
                api_base,
                poll_targets,
                deadline,
                check_pool=check_pool,
            )
            completed = poll_result["completedIndexes"]
            result.update(
                {
                    "completed": poll_result["completed"],
                    "failed": poll_result["failed"],
                    "pending": poll_result["pending"],
                }
            )
            if poll_result.get("failedAuthIndexes"):
                result["failedAuthIndexes"] = poll_result["failedAuthIndexes"]

        remaining = deadline - time.time()
        if remaining <= 0:
            result.update({"ok": False, "status": "timeout"})
            return result
        check_pool()
        summary = read_quota_cache_summary(
            cfg, auth_rows, opener, api_base, timeout=min(12, remaining)
        )
        result["cachedAccounts"] = summary.get("cachedAccounts") or 0
        result["available"] = bool(summary.get("available"))
        result["oldestRefresh"] = summary.get("oldestRefresh")
        cache_complete = (
            result["accountCount"] == 0 or result["cachedAccounts"] >= result["accountCount"]
        )
        fresh_accounts = sum(
            1
            for account in summary.get("accounts", [])
            if account.get("cached") and sampled_since(account, started_at)
        )
        result["refreshedAccounts"] = fresh_accounts
        result["ok"] = (
            bool(summary.get("available"))
            and cache_complete
            and result["pending"] == 0
            and result["completed"] >= result["accountCount"]
            and result["failed"] == 0
            and result["rejected"] == 0
            and fresh_accounts >= result["accountCount"]
        )
        result["status"] = "ok" if result["ok"] else ("pending" if result["pending"] else "partial")
    check_pool()
    errors, reset = quota_guard.reconcile(
        cfg, auth_rows, summary["accounts"], completed, started_at, request
    )
    if errors:
        result.update(ok=False, status="quota-guard-failed")
    if reset:
        result["checkAfterReset"] = reset
    return result


def quota_retry_delay(failures, auth_error=False):
    if auth_error:
        return QUOTA_REFRESH_INTERVAL_SEC, "authentication"
    if failures <= len(QUOTA_RETRY_DELAYS_SEC):
        return QUOTA_RETRY_DELAYS_SEC[max(0, failures - 1)], "backoff"
    return QUOTA_REFRESH_INTERVAL_SEC, "normal"


def finish_quota_refresh(
    pool_id, started_at, trigger, result=None, error=None, *, expected_state=None
):
    finished = int(time.time())
    with QUOTA_REFRESH_LOCK:
        if not stack_by_id(pool_id) or (
            expected_state is not None and QUOTA_REFRESH_STATE.get(pool_id) is not expected_state
        ):
            return
        state = quota_state_for(pool_id)
        if trigger == "scheduler" and (
            state["refreshing"] or (state["lastAttemptAt"] or 0) >= started_at
        ):
            return  # A manual refresh took over during the header scan.
        previous_failures = state.get("failureCount", 0)
        state.update(
            {
                "refreshing": False,
                "lastFinishedAt": finished,
                "lastDurationSec": max(0, finished - int(started_at or finished)),
                "lastTrigger": trigger,
            }
        )
        full_success = error is None and bool(result and result.get("ok"))
        state["failureCount"] = 0 if full_success else state.get("failureCount", 0) + 1
        auth_error = isinstance(error, urllib.error.HTTPError) and error.code in (401, 403)
        delay, retry_mode = (
            (QUOTA_REFRESH_INTERVAL_SEC, "normal")
            if full_success
            else quota_retry_delay(state["failureCount"], auth_error)
        )
        state["retryMode"] = retry_mode
        reset = (result or {}).get("checkAfterReset")
        if reset and full_success:
            delay = min(delay, max(10, reset + 3 - finished))
        # A refresh already in flight could have evaluated the previous policy.
        if state.pop("recheckGuard", False) and full_success:
            delay = 0
        state["nextRefreshAt"] = finished + delay if QUOTA_REFRESH_ENABLED else None
        state["lastResult"] = result
        # Transport errors can contain request addresses and upstream response text.
        reason = type(error).__name__ if error else (result or {}).get("status")
        state["lastError"] = None if full_success else reason or "refresh failed"
        if full_success:
            state["lastSuccessAt"] = finished
            state["lastFullRefreshAt"] = finished
    invalidate_status_cache()
    if trigger == "manual" or not full_success or previous_failures:
        emit_event(
            "quota_refresh",
            str(pool_id),
            "succeeded" if full_success else "failed",
            {
                "title": ("额度刷新已恢复" if previous_failures else "额度刷新完成")
                if full_success
                else "额度刷新未完成",
                "detail": "{}；完成 {}，等待 {}，失败 {}；错误类型 {}".format(
                    trigger,
                    (result or {}).get("completed", 0),
                    (result or {}).get("pending", 0),
                    (result or {}).get("failed", 0),
                    reason or "--",
                ),
            },
        )


def start_quota_refresh(cfg, trigger="manual", *, expected_state=None):
    if not QUOTA_REFRESH_ENABLED:
        return False, snapshot_quota_refresh_state(cfg["id"])
    now = int(time.time())
    with QUOTA_REFRESH_LOCK:
        if stack_by_id(cfg["id"]) is not cfg or (
            expected_state is not None and QUOTA_REFRESH_STATE.get(cfg["id"]) is not expected_state
        ):
            return False, {}
        state = quota_state_for(cfg["id"])
        if state.get("refreshing"):
            return False, dict(state)
        state.update(
            {
                "enabled": QUOTA_REFRESH_ENABLED,
                "refreshing": True,
                "startedAt": now,
                "lastAttemptAt": now,
                "lastTrigger": trigger,
                "lastError": None,
                "lastResult": None,
                "intervalSec": QUOTA_REFRESH_INTERVAL_SEC,
                "staleAfterSec": QUOTA_REFRESH_STALE_AFTER_SEC,
            }
        )

    def worker():
        result = error = None
        try:
            result = perform_quota_refresh(cfg, expected_state=state)
        except Exception as exc:
            error = exc
        finish_quota_refresh(cfg["id"], now, trigger, result, error, expected_state=state)

    try:
        invalidate_status_cache()
        if trigger == "manual":
            emit_event(
                "quota_refresh",
                cfg["id"],
                "running",
                {
                    "title": "手动刷新额度",
                    "detail": "已提交后台刷新，等待各账号任务完成与新缓存确认。",
                },
            )
        threading.Thread(target=worker, daemon=True).start()
    except Exception:
        finish_quota_refresh(
            cfg["id"],
            now,
            trigger,
            error=RuntimeError("quota worker unavailable"),
            expected_state=state,
        )
        return False, snapshot_quota_refresh_state(cfg["id"])
    return True, snapshot_quota_refresh_state(cfg["id"])


def quota_scheduler_loop():
    next_scan = 0
    while True:
        if not QUOTA_REFRESH_ENABLED:
            time.sleep(30)
            continue
        now = int(time.time())
        scan = now >= next_scan
        if scan:
            next_scan = now + 15
        for index, cfg in enumerate(CLIPROXY_STACKS):
            state = None
            try:
                with QUOTA_REFRESH_LOCK:
                    if stack_by_id(cfg["id"]) is not cfg:
                        continue
                    state = quota_state_for(cfg["id"])
                    if state["refreshing"]:
                        continue
                    if state["nextRefreshAt"] is None:
                        state["nextRefreshAt"] = now + index * 30
                    due = now >= state["nextRefreshAt"]
                    last = state["lastAttemptAt"]
                    check = scan and not state["failureCount"] and last and now - last >= 15
                if due:
                    start_quota_refresh(cfg, "auto", expected_state=state)
                elif (
                    check
                    and F.quota_guard
                    and quota_guard.header_hit(cfg, max(last, now - 120), sqlite_connect_ro)
                    and quota_guard.policy(cfg)["enabled"]
                ):
                    start_quota_refresh(cfg, "quota-header", expected_state=state)
            except Exception as exc:
                # A failed scan must never stop dispatch for the other pools.
                if state is not None:
                    finish_quota_refresh(
                        cfg["id"],
                        now,
                        "scheduler",
                        expected_state=state,
                        error=RuntimeError("quota scheduler: " + type(exc).__name__),
                    )
                else:
                    emit_event(
                        "quota_refresh",
                        cfg["id"],
                        "failed",
                        {"title": "额度调度异常", "detail": type(exc).__name__},
                    )
        time.sleep(5)


def start_quota_scheduler():
    global QUOTA_SCHEDULER_STARTED
    with QUOTA_REFRESH_LOCK:
        if QUOTA_SCHEDULER_STARTED:
            return
        threading.Thread(target=quota_scheduler_loop, daemon=True).start()
        QUOTA_SCHEDULER_STARTED = True


def quota_reset_credit_count(quota):
    if not isinstance(quota, dict):
        return None
    value = quota.get("rateLimitResetCreditsAvailableCount")
    # Accept older numeric encodings, but keep the same range as banked.choices().
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,4}", value.strip()):
        value = int(value)
    if type(value) is float and value.is_integer() and 0 <= value <= 1000:
        value = int(value)
    return value if type(value) is int and 0 <= value <= 1000 else None


def quota_plan(quota, rows):
    return subscription(quota, rows)


def quota_plan_label(plan):
    return QUOTA_PLAN_LABELS.get(plan, QUOTA_PLAN_LABELS["unknown"])


def quota_window_label(row, seconds):
    label = str(row.get("label") or "")
    if seconds == 18000:
        return "5小时"
    if seconds == 604800:
        return "周额度"
    if label.lower() in ("monthly", "month"):
        return "月额度"
    if seconds:
        return f"{seconds / 3600:g}小时"
    return {"5h": "5小时", "weekly": "周额度"}.get(label.lower(), label or "窗口未标明")


def quota_window_detail(row):
    if not isinstance(row, dict):
        return None
    item = window_usage(row, local=True)
    item["label"] = quota_window_label(row, item["windowSeconds"])
    return item


def pick_quota_window(windows, primary):
    key = "rate_limit.primary_window" if primary else "rate_limit.secondary_window"
    return next((item for item in windows if item.get("key") == key), None)


def quota_account_detail(auth_row, stamp, cache_item):
    label = auth_row_label(auth_row)
    quota = cache_item.get("quota") if isinstance(cache_item, dict) else None
    rows = quota.get("quota") if isinstance(quota, dict) else []
    rows = rows if isinstance(rows, list) else []
    plan = quota_plan(quota, rows)
    rows, conflict = shared_windows(rows, plan)
    windows = [
        item
        for item in (quota_window_detail(row) for row in rows)
        if item and not quota_guard.obsolete_window(plan, item["key"], item["windowSeconds"])
    ]
    refreshed = None
    status = ""
    if isinstance(cache_item, dict):
        refreshed = cache_item.get("refreshed_at") or cache_item.get("refreshedAt")
        status = str(cache_item.get("status") or "")
    return {
        "label": label,
        "autoPaused": bool(auth_row.get("autoPaused")),
        "plan": plan,
        "planLabel": quota_plan_label(plan),
        "cached": bool(cache_item and windows),
        "windowConflict": conflict,
        "status": status,
        "refreshedAt": stamp or None,
        "refreshedAtText": refreshed if stamp else "",
        **({"resetCredits": quota_reset_credit_count(quota)} if F.banked_reset else {}),
        "primary": pick_quota_window(windows, True),
        "secondary": pick_quota_window(windows, False),
        "windows": windows,
    }


def quota_capacity_summary(accounts, source_available=True, now=None):
    now = time.time() if now is None else now
    counts = {"readyAccounts": 0, "limitedAccounts": 0, "staleAccounts": 0, "unknownAccounts": 0}
    resets = []
    for account in accounts:
        windows = [
            window for window in account.get("windows", []) if is_quota_summary_window(window)
        ]
        refreshed = account.get("refreshedAt")
        if account.get("autoPaused"):
            state = "limited"
        elif (
            not source_available
            or not account.get("cached")
            or account.get("windowConflict")
            or not windows
            or not refreshed
            or account.get("status") != "completed"
            or any(quota_guard.invalid_reset(window) for window in windows)
        ):
            state = "unknown"
        elif now - refreshed > QUOTA_REFRESH_STALE_AFTER_SEC or refreshed > now + 5:
            state = "stale"
        elif any(
            window.get("allowed") is False
            or window.get("limitReached") is True
            or (window.get("remainingPct") is not None and window["remainingPct"] <= 0)
            for window in windows
            if window.get("resetAt") is None or window["resetAt"] > now
        ):
            state = "limited"
        elif any(w.get("resetAt") is not None and w["resetAt"] <= now for w in windows):
            state = "stale"
        elif all(
            window.get("allowed") is True
            and window.get("remainingPct") is not None
            and window["remainingPct"] > 0
            for window in windows
        ):
            state = "ready"
        else:
            state = "unknown"
        account["capacityStatus"] = state
        counts[state + "Accounts"] += 1
        if state == "limited":
            resets.extend(
                window["resetAt"]
                for window in windows
                if not window.get("cachedOnly")
                and window.get("resetAt") is not None
                and window["resetAt"] > now
                and (
                    window.get("allowed") is False
                    or window.get("limitReached") is True
                    or window.get("remainingPct") == 0
                )
            )
    return {
        "available": source_available,
        "estimated": True,
        "totalAccounts": len(accounts) if source_available else None,
        **counts,
        "nextResetAt": min(resets) if resets else None,
        "basis": "fresh-keeper-quota-allowed",
        "status": (
            "unknown"
            if not source_available
            else "empty"
            if not accounts
            else "ready"
            if counts["readyAccounts"]
            else "limited"
            if counts["limitedAccounts"]
            else "unknown"
        ),
        "note": "根据最近额度缓存及账号限制估计，实际请求仍受上游状态影响。",
    }


def is_quota_summary_window(row):
    return row.get("key") in quota_guard.WINDOW_KEYS


def summarize_quota_cache(auth_rows, cache_items, *, cfg=None):
    # Match exactly one cache entry to each enabled or automatically paused identity.
    auth_rows = list({r["identity"]: r for r in auth_rows if r.get("identity")}.values())
    auth_count = len(auth_rows)
    by_window = {}
    now = time.time()
    samples = latest_samples(
        cache_items,
        set(quota_indexes(auth_rows)),
        now + 5,
        local=True,
    )
    accounts = [
        quota_account_detail(row, *samples.get(row["identity"], (None, None))) for row in auth_rows
    ]
    if cfg and F.banked_reset:
        for row, account in zip(auth_rows, accounts):
            if ref := banked.reference(cfg, row):
                account["resetRef"] = ref
    # The account view already selected the latest observation and de-duplicated
    # mirrored windows. Reuse it for the totals so a failed observation cannot
    # inherit a timestamp from another account. Keep older details for inspection.
    plans = {}
    cached = 0
    oldest_refresh = oldest_stamp = None
    for account in accounts:
        plan = account["plan"]
        plans[plan] = plans.get(plan, 0) + 1
        stamp = account["refreshedAt"]
        current = (
            stamp
            and now - QUOTA_REFRESH_STALE_AFTER_SEC <= stamp <= now + 5
            and account["status"] == "completed"
        )
        complete = not account["windowConflict"]
        measured = False
        for row in account["windows"]:
            if not is_quota_summary_window(row):
                continue
            seconds, used, reset = row["windowSeconds"], row["usedPct"], row["resetAt"]
            if (
                not current
                or account["windowConflict"]
                or not seconds
                or used is None
                or quota_guard.invalid_reset(row)
                or (reset is not None and reset <= now)
            ):
                row["cachedOnly"] = True
                complete = False
                continue
            measured = True
            group = plan, seconds
            if group not in by_window:
                by_window[group] = dict(
                    key=row["key"],
                    label=row["label"],
                    plan=plan,
                    planLabel=account["planLabel"],
                    windowSeconds=seconds,
                    remainingPct=0.0,
                    reportedRemainingPct=0.0,
                    usedPct=0.0,
                    sampleCount=0,
                    resetAt="",
                    earliest=None,
                )
            bucket = by_window[group]
            bucket["sampleCount"] += 1
            bucket["usedPct"] += used
            bucket["reportedRemainingPct"] += row["remainingPct"]
            if row["allowed"] is not False and not row["limitReached"]:
                bucket["remainingPct"] += row["remainingPct"]
            if reset is not None and (bucket["earliest"] is None or reset < bucket["earliest"]):
                bucket.update(earliest=reset, resetAt=row["resetAtText"])
        if measured and complete:
            cached += 1
            if oldest_stamp is None or stamp < oldest_stamp:
                oldest_stamp, oldest_refresh = stamp, account["refreshedAtText"]

    windows = []
    for group in sorted(by_window):
        bucket = by_window[group]
        del bucket["earliest"]
        bucket["accountCount"] = plans[bucket["plan"]]
        for field in ("remainingPct", "reportedRemainingPct", "usedPct"):
            bucket[field] = round(bucket[field] / bucket["sampleCount"], 1)
        windows.append(bucket)

    result = {
        "ok": bool(windows) or auth_count == 0,
        "sourceAvailable": True,
        "available": bool(windows),
        "source": "usage-keeper-cache",
        "codexAccounts": auth_count,
        "pausedAccounts": sum(1 for a in accounts if a["autoPaused"]),
        "cachedAccounts": cached,
        "missingAccounts": auth_count - cached,
        "windows": windows,
        "plans": [
            {"plan": plan, "label": quota_plan_label(plan), "count": count}
            for plan, count in sorted(plans.items())
        ],
        "accounts": accounts,
        "capacity": quota_capacity_summary(accounts, now=now),
        "oldestRefresh": oldest_refresh,
    }
    result["weeklyEstimate"] = weekly_estimate(result)
    return result


CODEX_LOGINS = codex_login.Logins()


def login_near_maintenance(cfg, lifetime):
    """A local scheduling hint only. Do not start jobs or query the timer service."""
    from zoneinfo import ZoneInfo
    from .. import maintenance_window, schedules
    from .maintenance import Rejected

    if not cfg.features.scheduled_updates and not updates.bound():
        return False
    try:
        zone, times = schedules.managed_clock(cfg)
        window = maintenance_window.policy(cfg)
        local = ZoneInfo(zone)
        now = int(time.time())
        if window and maintenance_window.fits(
            window, datetime.fromtimestamp(now, local).strftime("%H:%M:%S"), 0
        ):
            return True
        slots = [value for key, value in times.items() if key in schedules.COMPONENTS]
        if window:
            slots.append(window[:5] + ":00")
        return any(
            (schedules.next_daily(local, slot, now - 1) or float("inf")) <= now + lifetime
            for slot in slots
        )
    except (OSError, ValueError, KeyError, TypeError, Rejected):
        # An unavailable schedule is never proof of a clear window.
        return True


def revoked_logins(change, batch):
    """Invalidate in-flight offers before a removed grant can be re-added."""
    if not isinstance(change, dict) or not change.get("after"):
        return []
    after = change["after"]
    rows = after.values() if batch else (after,)
    grants = {}
    for row in rows:
        if row.get("globalAdmin") or not row.get("memberId"):
            continue
        try:
            roles = permissions.managed_roles(row) if row.get("enabled", True) else {}
        except ValueError:
            roles = {}
        grants[row["memberId"]] = roles
    return CODEX_LOGINS.revoke(
        lambda slug, actor: actor not in grants or grants[actor].get(slug) == "admin"
    )


def pool_cpa_call(cfg):
    def call(path, method, data):
        key = read_env_value(
            os.path.join(os.path.dirname(cfg["keeperDataDir"]), ".env"), "CPA_MANAGEMENT_KEY"
        )
        if not key:
            raise RuntimeError("CPA management credential unavailable")
        status, _, raw = native_management._exchange(
            method,
            path,
            b"" if data is None else json.dumps(data).encode(),
            "application/json",
            key,
            {},
            upstream_port=cfg["port"],
        )
        if status != 200:
            raise RuntimeError("CPA management request failed")
        return json.loads(raw, object_pairs_hook=peer_policy.unique_object)

    return call


def reset_client(cfg):
    return banked.Resets(
        cfg,
        pool_cpa_call(cfg),
        ops_runtime.db,
        MUTATION_LOCK,
        quota_guard.verified_pauses,
        lambda: quota_guard.pool_lock(cfg["id"]),
    )


def usage_quota_summary(cfg):
    try:
        auth_rows = quota_codex_accounts(cfg)
    except Exception as exc:
        return attach_quota_refresh_status(
            {
                "ok": False,
                "available": False,
                "sourceAvailable": False,
                "codexAccounts": None,
                "cachedAccounts": None,
                "missingAccounts": None,
                "accounts": [],
                "windows": [],
                "capacity": quota_capacity_summary([], False),
                "errorClass": type(exc).__name__,
                "error": "账号元数据暂不可读取",
            },
            cfg,
        )
    if not any(not row.get("ambiguous") for row in auth_rows):
        return attach_quota_refresh_status(summarize_quota_cache(auth_rows, [], cfg=cfg), cfg)
    try:
        with usage_keeper_session(cfg) as (opener, api_base):
            return attach_quota_refresh_status(
                read_quota_cache_summary(cfg, auth_rows, opener, api_base), cfg
            )
    except Exception as exc:
        default = summarize_quota_cache(auth_rows, [], cfg=cfg)
        default.update(
            {
                "ok": False,
                "sourceAvailable": False,
                "errorClass": type(exc).__name__,
                "error": "额度缓存暂不可读取",
                "capacity": quota_capacity_summary(default["accounts"], False),
            }
        )
        return attach_quota_refresh_status(default, cfg)


def read_config_counts(config_path, snapshot=None):
    counts = {
        "providers": None,
        "upstreamEntries": None,
        "configuredModels": None,
        "items": [],
        "ok": False,
    }
    try:
        data, error = (
            snapshot if snapshot is not None else (read_config_document(config_path), None)
        )
        if error is not None:
            raise error
        v8 = (
            data.get("config-version") == 8
            or "access" in data
            or isinstance(data.get("api-keys"), dict)
        )
        groups = (
            data.get("api-keys", {})
            if v8
            else {"openai-compatibility": data.get("openai-compatibility") or []}
        )
        if groups is None:
            groups = {}
        if not isinstance(groups, dict):
            raise ValueError("upstream providers must be a mapping")
        if not v8:
            for kind in ("codex", "gemini", "claude", "vertex", "xai"):
                legacy = data.get(kind + "-api-key") or []
                if not isinstance(legacy, list) or any(
                    not isinstance(entry, dict) for entry in legacy
                ):
                    raise ValueError("legacy provider entries must be a list")
                groups[kind] = [{**entry, "api-key-entries": [entry]} for entry in legacy]
        items = []
        for kind, providers in groups.items():
            if not isinstance(providers, list):
                raise ValueError("provider group must be a list")
            for provider in providers:
                if not isinstance(provider, dict):
                    raise ValueError("provider must be a mapping")
                if provider.get("disabled"):
                    continue
                entries = provider.get("keys" if v8 else "api-key-entries", [])
                if entries is None:
                    entries = []
                if not isinstance(entries, list) or any(
                    not isinstance(entry, dict) for entry in entries
                ):
                    raise ValueError("provider keys must be a list of mappings")
                entries = [
                    entry for entry in entries if not entry.get("disabled") and entry.get("api-key")
                ]
                model_names = set()
                for owner in [provider, *entries]:
                    models = owner.get("models", [])
                    if models is None:
                        models = []
                    if not isinstance(models, list):
                        raise ValueError("provider models must be a list")
                    for model in models:
                        if isinstance(model, dict) and (model.get("alias") or model.get("name")):
                            model_names.add(str(model.get("alias") or model.get("name")))
                items.append(
                    {
                        "name": str(provider.get("name") or kind),
                        "type": str(kind),
                        "entries": len(entries),
                        "models": sorted(model_names),
                    }
                )
        counts.update(
            {
                "providers": len(items),
                "upstreamEntries": sum(item["entries"] for item in items),
                "configuredModels": sum(len(item["models"]) for item in items),
                "items": items,
                "ok": True,
            }
        )
    except Exception as exc:
        counts["errorClass"] = type(exc).__name__
        counts["error"] = "配置暂不可读取"
    return counts


def usage_window_cutoffs():
    now = datetime.now(timezone.utc)
    return {
        24: (now - timedelta(hours=24)).isoformat(timespec="seconds"),
        72: (now - timedelta(hours=72)).isoformat(timespec="seconds"),
    }


def usage_key_summary(
    data_dir,
    active_api_keys,
    pool_id=None,
    limit=None,
    meta=None,
    cutoffs=None,
    *,
    include_models=True,
    sparse_models=False,
):
    """Read recorded Billing amounts and counters without repricing history."""
    cutoffs = usage_window_cutoffs() if cutoffs is None else cutoffs
    now = datetime.fromisoformat(cutoffs[24]) + timedelta(hours=24)
    key_rows = {}
    meta = meta if meta is not None else load_key_meta()
    cfg = stack_by_id(pool_id) if pool_id is not None else None
    try:
        with sqlite_connect_ro(os.path.join(data_dir, "app.db")) as con:
            con.execute("pragma query_only=on")
            con.row_factory = sqlite3.Row
            for row in con.execute(
                "select api_key, display_key, key_alias, coalesce(is_deleted,0) as is_deleted from cpa_api_keys"
            ):
                key_rows[row["api_key"]] = dict(row)
    except Exception:
        # Labels are optional; a Keeper outage must not erase the Billing ledger.
        pass
    scope_map = {
        billing_scope(key): key
        for key in set(key_rows) | set(active_api_keys or [])
        if isinstance(key, str) and key
    }
    retention = None
    if cfg:
        try:
            retention = billing_request(cfg, "GET", "/config").get("request_event_retention_days")
        except Exception:
            pass
    ledger = billing_usage.read_usage(
        cfg.get("billingDataFile") if cfg else None,
        scope_map,
        cutoffs,
        now=now,
        introduced_at=cfg.get("billingIntroducedAt") if cfg else None,
        retention_days=retention,
        include_models=include_models,
    )
    coverage = public_billing_coverage(ledger.get("coverage"))
    if ledger.get("available") is not True:
        return {
            "ok": False,
            "available": False,
            "error": "Billing 记账数据暂不可读取",
            "items": [],
            "items24h": [],
            "items72h": [],
            "usage24h": unknown_usage_window(24),
            "usage72h": unknown_usage_window(72),
            "windowHours": [24, 72],
            "windowCutoffs": {"24h": cutoffs[24], "72h": cutoffs[72]},
            "usageScope": "all-upstreams-all-models",
            "modelsAvailable": False,
            "modelUsage": [],
            "billingCoverage": coverage,
            "moneySource": "billing-recorded-cost",
            "moneySourceLabel": "Billing 已记账金额",
            "moneyDiagnostics": ledger.get("diagnostics", {}),
        }
    stats, model_stats = ledger["stats"], ledger["modelStats"]
    historical = ledger.get("historicalKeys", {})
    key_rows.update(historical)
    # Keeper may no longer have the Key. Resolve only a unique, previously
    # recorded digest. Never match history by name or masked text.
    if historical and pool_id and isinstance(meta.get(str(pool_id)), dict):
        found = {}
        for kid, note in meta[str(pool_id)].items():
            if not isinstance(note, dict) or not re.fullmatch("[0-9a-f]{18}", kid):
                continue
            ref = note.get("historyId")
            if isinstance(ref, str) and ref in historical:
                found[ref] = kid if ref not in found else None
        for ref, kid in found.items():
            if kid:
                key_rows[ref] = {"archivedKeyId": kid}
    result = summarize_key_usage_stats(
        key_rows, stats, active_api_keys, pool_id, meta, cutoffs, limit
    )
    result.update(
        moneySource="billing-recorded-cost",
        moneySourceLabel="Billing 已记账金额",
        billingCoverage=coverage,
        moneyDiagnostics=ledger.get("diagnostics", {}),
    )
    if not include_models:
        return result
    # Keep a full directory once. Never infer absence from a partial ranking,
    # unavailable inventory, or ambiguous identifiers.
    sparse = (
        sparse_models
        and limit is None
        and bool(active_api_keys)
        and len({row["keyId"] for row in result["items"]}) == result["totalItems"]
    )
    active = set(active_api_keys) if sparse else active_api_keys
    models = []
    for model, grouped in model_stats.items():
        summary = summarize_key_usage_stats(
            key_rows, grouped, active, pool_id, meta, cutoffs, limit, sparse=sparse
        )
        summary.update(
            model=model,
            label=model if model is not None else "未记录模型",
            usageScope="all-upstreams-single-model",
            billingCoverage=coverage,
        )
        models.append(summary)
    if sparse and any(len(group["items"]) < group["totalItems"] for group in models):
        result["modelIdle"] = model_idle()
    models.sort(
        key=lambda item: (
            -item["usage72h"]["totalTokens"],
            -item["usage72h"]["requests"],
            item["label"],
        )
    )
    result.update(
        modelsAvailable=True,
        modelUsage=models,
        aggregationNote="请求、Token 与金额均来自 Billing 同一时间窗口；金额按账本记录汇总，不重新定价。",
    )
    return result


def keeper_db_size(data_dir):
    total = 0
    found = 0
    try:
        for name in os.listdir(data_dir):
            if not name.startswith("app.db"):
                continue
            full = os.path.join(data_dir, name)
            if os.path.isfile(full):
                total += os.path.getsize(full)
                found += 1
    except Exception:
        pass
    return {"bytes": total, "text": format_bytes(total) if found else "--", "files": found}


def classify_upstream_error(status_code, code, body):
    try:
        status_code = int(status_code)
    except (TypeError, ValueError):
        status_code = None
    text = f"{code or ''} {body or ''}".lower()
    if ("reasoning" in text or ("level " in text and "valid levels:" in text)) and any(
        word in text for word in ("unsupported", "invalid", "not supported")
    ):
        return "reasoning", "推理档位不兼容"
    if any(
        word in text for word in ("usage_limit_reached", "insufficient_quota", "quota_exceeded")
    ):
        return "quota", "上游额度限制"
    if status_code == 429:
        return "rate_limit", "上游频率或额度限制"
    if status_code in (401, 403):
        return "auth", "上游授权错误"
    if status_code is not None and status_code >= 500:
        return "upstream", "上游服务错误"
    if status_code == 408 or any(
        word in text for word in ("timeout", "timed out", "connection reset", "connection refused")
    ):
        return "network", "上游连接或超时"
    if status_code in (400, 404, 422):
        return "request", "请求参数或模型错误"
    return "other", "其他上游错误"


def recent_http_health(slug, path=P.api_log):
    """Sample completed gateway requests, independently of upstream retries and Billing."""
    try:
        flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(path, flags)
        with os.fdopen(fd, "rb") as log:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                return {"available": False}
            start = max(0, info.st_size - 131072)
            log.seek(start)
            data = log.read(info.st_size - start)
    except OSError:
        return {"available": False}

    # Log rotation and concurrent appends may leave partial lines at either end.
    target = b" POST /api/" + slug.encode("ascii") + b"/v1/"
    sample = client = server = cancelled = 0
    for line in reversed(data.split(b"\n")[int(start > 0) : -1]):
        if target not in line:
            continue
        match = re.fullmatch(
            rb"\S+ POST /api/[a-z0-9-]+/v1/[\w/-]+ ([2-5]\d\d) \d+(?:\.\d+)?", line
        )
        if not match:
            continue
        code = int(match[1])
        sample += 1
        client += 400 <= code < 500
        cancelled += code == 499
        server += code >= 500
        if sample == 100:
            break
    return {
        "available": True,
        "sampleSize": sample,
        "clientErrors": client,
        "serverErrors": server,
        "cancelled": cancelled,
    }


def recent_upstream_health(data_dir, now=None, limit=300):
    now = time.time() if now is None else now
    cutoff = now - 15 * 60
    result = {
        "available": False,
        "windowMinutes": 15,
        "sampleLimit": limit,
        "sampledLines": 0,
        "sampleSize": 0,
        "truncated": False,
        "errorEvents": 0,
        "categories": [],
        "lastError": None,
        "scope": "upstream-diagnostic-events",
        "status": "unknown",
        "note": "上游错误事件，可能包含重试；不代表最终用户请求失败率。",
    }
    try:
        with sqlite_connect_ro(os.path.join(data_dir, "app.db")) as con:
            # A primary-key tail scan stays bounded even as Keeper history grows.
            # Do not expose error bodies, auth indexes, account names or keys.
            rows = con.execute(
                "select timestamp, status_code, code, substr(body, 1, 4096) "
                "from error_events order by id desc limit ?",
                (limit + 1,),
            ).fetchall()
    except (sqlite3.Error, OSError):
        result["note"] = "近期事件暂不可读取；上游状态未知。"
        return result
    sampled = rows[:limit]
    result["sampledLines"] = result["sampleSize"] = len(sampled)
    # Keeper timestamps use the same formats as quota receipts. Never discard
    # an invalid suffix or treat an implausible future event as a clean window.
    times = []
    for row in rows:
        raw = row[0]
        at = quota_timestamp(raw.strip() if isinstance(raw, str) else raw, local=True)
        times.append(at if at is not None and at <= now + 60 else None)
    # Arrival order can differ from event time. Inspect the extra row already
    # read at the boundary without including it in the count or latest event.
    result["truncated"] = len(rows) > limit and any(at is None or at >= cutoff for at in times[-2:])
    categories = {}
    for row, at in zip(sampled, times):
        if at is None or at < cutoff:
            continue
        key, label = classify_upstream_error(row[1], row[2], row[3])
        item = categories.setdefault(key, {"key": key, "label": label, "count": 0})
        item["count"] += 1
        result["errorEvents"] += 1
        if result["lastError"] is None or at > result["lastError"]["at"]:
            result["lastError"] = {"category": key, "label": label, "at": at}
    result["categories"] = sorted(
        categories.values(), key=lambda item: (-item["count"], item["key"])
    )
    # A bad timestamp cannot erase another row's confirmed failure. Incomplete
    # evidence supports a lower bound, never an all-clear.
    incomplete = any(at is None for at in times)
    result["available"] = bool(result["errorEvents"]) or not (incomplete or result["truncated"])
    result["status"] = "unknown"
    if result["available"]:
        result["status"] = "warn" if result["errorEvents"] else "ok"
    if incomplete:
        result["timeUnverified"] = True
        result["note"] = (
            "仅统计时间已核实的事件，数量为下限，可能含重试。"
            if result["errorEvents"]
            else "部分错误记录时间无法核实，近期事件状态未知。"
        )
    elif result["truncated"]:
        result["note"] = (
            f"仅统计最近 {limit} 条错误记录，窗口计数为下限；含上游重试，不代表最终用户失败率。"
        )
    return result


def docker_image_tag(image):
    ref = str(image or "").split("@", 1)[0]
    tail = ref.rsplit("/", 1)[-1]
    if ":" not in tail:
        return ""
    return ref.rsplit(":", 1)[1]


def docker_image_info(name, snapshot=None):
    ok, out, err, _ = (
        snapshot if snapshot is not None else run_cmd(["docker", "inspect", name], timeout=5)
    )
    image = ""
    image_id = ""
    labels = {}
    if ok and out:
        try:
            data = json.loads(out)
            item = data[0] if isinstance(data, list) and data else {}
            config = item.get("Config") or {}
            image = config.get("Image") or ""
            image_id = item.get("Image") or ""
            labels = config.get("Labels") or {}
        except Exception as e:
            err = str(e)
    tag = docker_image_tag(image)
    app_version = labels.get("org.opencontainers.image.version") or ""
    revision = labels.get("org.opencontainers.image.revision") or ""
    created = labels.get("org.opencontainers.image.created") or ""
    version = app_version or tag or (image or "--")
    return {
        "ok": bool(image),
        "image": image,
        "imageId": image_id,
        "tag": tag,
        "version": version,
        "appVersion": app_version,
        "revision": revision,
        "created": created,
        "error": err if not ok else "",
    }


class LoopbackHTTPSConnection(http.client.HTTPSConnection):
    def connect(self):
        raw = socket.create_connection(("127.0.0.1", self.port), timeout=self.timeout)
        try:
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except BaseException:
            raw.close()
            raise


def curl_json_probe(url, api_key=None, *, full_catalog=False):
    """Read fixed local model metadata without putting credentials in argv."""
    connection = None
    try:
        target = urlparse(url)
        origin = urlparse(USER_API_ORIGIN)
        model_paths = {urlparse(cfg["apiExternalUrl"]).path + "/models" for cfg in CLIPROXY_STACKS}
        if (
            target.scheme != "https"
            or target.netloc != origin.netloc
            or target.path not in model_paths
            or target.username
            or target.password
            or target.params
            or target.query
            or target.fragment
        ):
            return {
                "ok": False,
                "code": None,
                "json": None,
                "error": "model metadata target is not allowed",
            }
        headers = {"Accept": "application/json"}
        if full_catalog:
            headers["X-CPA-Key-Billing-Models"] = "all"
        if api_key:
            headers["Authorization"] = "Bearer " + api_key
        connection = LoopbackHTTPSConnection(
            target.hostname,
            target.port or 443,
            timeout=TIMEOUT,
            context=ssl.create_default_context(),
        )
        connection.request("GET", target.path, headers=headers)
        response = connection.getresponse()
        code = response.status
        if not 200 <= code <= 299:
            return {
                "ok": False,
                "code": code,
                "json": None,
                "error": "model metadata HTTP " + str(code),
            }
        body = read_reply(response, 1024 * 1024)
        if len(body) > 1024 * 1024:
            return {
                "ok": False,
                "code": code,
                "json": None,
                "error": "model metadata response is too large",
            }
        try:
            parsed = json.loads(body) if body else None
        except (ValueError, UnicodeError):
            parsed = None
        return {"ok": True, "code": code, "json": parsed, "error": ""}
    except (TimeoutError, socket.timeout):
        return {
            "ok": False,
            "code": None,
            "json": None,
            "error": "model metadata request timed out",
        }
    except (OSError, ValueError, UnicodeError, http.client.HTTPException):
        return {"ok": False, "code": None, "json": None, "error": "model metadata request failed"}
    finally:
        if connection is not None:
            connection.close()


def model_count_probe(url, api_key, *, full_catalog=False):
    if not api_key:
        return {"ok": False, "code": None, "count": 0, "error": "no api key"}
    probe = curl_json_probe(url, api_key, full_catalog=full_catalog)
    ids = provider_checks.catalog_ids(probe.get("json")) if probe.get("ok") else None
    return {
        "ok": bool(ids),
        "code": probe.get("code"),
        "count": len(ids) if ids else 0,
        "validList": ids is not None,
        "ids": sorted(set(ids or [])),
        "error": probe.get("error", ""),
    }


def websocket_probe(*, tcp, has_key):
    # A raw WebSocket handshake followed by socket close is logged by CPA as an
    # abnormal provider disconnect. Treat API port + key presence as the passive
    # readiness signal and leave active WS testing to manual diagnostics.
    return {
        "ok": bool(has_key and tcp.get("ok")),
        "code": None,
        "skipped": True,
        "detail": "passive check",
    }


def parse_meminfo():
    vals = {}
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":", 1)
                vals[k.strip()] = int(v.strip().split()[0])
    except Exception:
        return None
    total = vals.get("MemTotal", 0) * 1024
    avail = vals.get("MemAvailable", 0) * 1024
    used = max(total - avail, 0)
    return {
        "total": total,
        "used": used,
        "usedPct": round((used / total * 100), 1) if total else 0,
        "totalText": format_bytes(total),
        "usedText": format_bytes(used),
    }


def get_swap_info():
    try:
        total = 0
        used = 0
        with open("/proc/swaps") as f:
            next(f)
            for line in f:
                parts = line.split()
                if len(parts) >= 5:
                    total += int(parts[2]) * 1024
                    used += int(parts[3]) * 1024
        pct = round((used / total * 100), 1) if total else 0
        return {
            "total": total,
            "used": used,
            "usedPct": pct,
            "totalText": format_bytes(total),
            "usedText": format_bytes(used),
        }
    except Exception:
        return None


def get_uptime_seconds():
    try:
        with open("/proc/uptime") as f:
            return int(float(f.read().split()[0]))
    except Exception:
        return 0


def read_cpu_times():
    try:
        with open("/proc/stat") as f:
            parts = f.readline().split()[1:]
        nums = [int(x) for x in parts]
        idle = nums[3] + (nums[4] if len(nums) > 4 else 0)
        return sum(nums), idle
    except Exception:
        return None


def get_cpu_info(loadavg):
    global CPU_SAMPLE
    cores = os.cpu_count() or 1
    now = time.time()
    current = read_cpu_times()
    used_pct = CPU_SAMPLE.get("usedPct")
    if current:
        prev_total = CPU_SAMPLE.get("total")
        prev_idle = CPU_SAMPLE.get("idle")
        prev_time = CPU_SAMPLE.get("time") or 0
        if prev_total is not None and prev_idle is not None and now - prev_time >= 1:
            total_delta = current[0] - prev_total
            idle_delta = current[1] - prev_idle
            if total_delta > 0:
                used_pct = round(max(0, min(100, (1 - idle_delta / total_delta) * 100)), 1)
        CPU_SAMPLE = {
            "time": now,
            "total": current[0],
            "idle": current[1],
            "usedPct": used_pct,
        }
    load1 = float(loadavg[0] if loadavg else 0)
    return {
        "cores": cores,
        "usedPct": used_pct,
        "load1Pct": round(min(999, load1 / cores * 100), 1) if cores else 0,
        "loadPerCore": round(load1 / cores, 2) if cores else 0,
    }


def get_inode_info(path="/"):
    try:
        st = os.statvfs(path)
        total = int(st.f_files or 0)
        free = int(st.f_ffree or 0)
        used = max(total - free, 0)
        return {
            "total": total,
            "used": used,
            "free": free,
            "usedPct": round((used / total * 100), 1) if total else 0,
        }
    except Exception:
        return None


def get_network_summary():
    interfaces = []
    ok, out, _, _ = run_cmd(["ip", "-br", "addr"], timeout=2)
    if ok:
        for line in out.splitlines():
            parts = line.split()
            if len(parts) < 2:
                continue
            name = parts[0].split("@", 1)[0]
            if (
                name != (S.interface or "eth0")
                and not name.startswith("zt")
                and name != "wg0"
                and not name.startswith("wg-")
            ):
                continue
            addresses = [item.split("/", 1)[0] for item in parts[2:] if "/" in item]
            address = addresses[0] if addresses else ""
            interfaces.append(
                {
                    "name": name,
                    "label": "公网出口"
                    if name == (S.interface or "eth0")
                    else ("WireGuard" if name == "wg0" or name.startswith("wg-") else "ZeroTier"),
                    "state": parts[1],
                    "address": address,
                    "ok": parts[1] in ("UP", "UNKNOWN") and bool(address),
                }
            )

    route_ok, route_out, _, _ = run_cmd(["ip", "route", "get", "192.0.2.1"], timeout=2)
    route_line = route_out.splitlines()[0] if route_out else ""
    dev = ""
    src = ""
    if route_line:
        bits = route_line.split()
        if "dev" in bits:
            dev = bits[bits.index("dev") + 1]
        if "src" in bits:
            src = bits[bits.index("src") + 1]
    eth_ok = any(item["name"] == (S.interface or "eth0") and item["ok"] for item in interfaces)
    zt_total = sum(1 for item in interfaces if item["name"].startswith("zt"))
    zt_ok = sum(1 for item in interfaces if item["name"].startswith("zt") and item["ok"])
    return {
        "ok": bool(route_ok and eth_ok),
        "egressInterface": dev,
        "egressSource": src,
        "defaultRoute": route_line,
        "zeroTierOk": zt_ok,
        "zeroTierTotal": zt_total,
        "wireGuardTotal": 0,
        "wireGuardOk": 0,
        "wireGuardChecks": [],
        "retiredWireGuardPresent": any(
            item["name"] in ("wg-mgmt", "wg-users") for item in interfaces
        ),
        "interfaces": interfaces,
    }


def get_tcp_connection_summary():
    states = {
        "01": "established",
        "02": "synSent",
        "03": "synRecv",
        "04": "finWait1",
        "05": "finWait2",
        "06": "timeWait",
        "07": "close",
        "08": "closeWait",
        "09": "lastAck",
        "0A": "listen",
        "0B": "closing",
    }
    counts = {name: 0 for name in states.values()}
    total = 0
    for path in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(path) as f:
                next(f, None)
                for line in f:
                    parts = line.split()
                    if len(parts) < 4:
                        continue
                    total += 1
                    key = states.get(parts[3].upper(), "other")
                    counts[key] = counts.get(key, 0) + 1
        except Exception:
            continue
    pressure_pct = min(100, round(total / 5000 * 100, 1))
    return {
        "total": total,
        "established": counts.get("established", 0),
        "listen": counts.get("listen", 0),
        "timeWait": counts.get("timeWait", 0),
        "closeWait": counts.get("closeWait", 0),
        "pressurePct": pressure_pct,
    }


def get_failed_units():
    ok, out, _, _ = run_cmd(["systemctl", "--failed", "--no-legend", "--plain"], timeout=3)
    if not ok and not out:
        return []
    units = []
    for line in out.splitlines():
        parts = line.split()
        if parts and parts[0] not in IGNORED_FAILED_UNITS:
            units.append(parts[0])
    return units


def get_recent_risk_summary(failed_units=None):
    ok, out, _, _ = run_cmd(
        ["journalctl", "-p", "warning", "--since", "15 minutes ago", "-n", "300", "--no-pager"],
        timeout=4,
    )
    lines = [line for line in out.splitlines() if line.strip()] if ok or out else []
    failed_units = get_failed_units() if failed_units is None else failed_units
    return {
        "windowMinutes": 15,
        "warningCount": len(lines),
        "ufwBlocked": sum(1 for line in lines if "[UFW BLOCK]" in line),
        "sshWarnings": sum(1 for line in lines if "sshd[" in line or "kex_exchange" in line),
        "failedUnits": len(failed_units),
    }


def get_maintenance_status():
    pressure = {"available": False, "avg10": None, "avg60": None, "avg300": None}
    for line in read_text("/proc/pressure/memory", limit=2048).splitlines():
        if not line.startswith("some "):
            continue
        try:
            values = dict(field.split("=", 1) for field in line.split()[1:])
            pressure.update({key: float(values[key]) for key in ("avg10", "avg60", "avg300")})
            pressure["available"] = True
        except (ValueError, KeyError):
            pass
    reboot_required = os.path.exists("/run/reboot-required")
    packages = [
        line.strip()
        for line in read_text("/run/reboot-required.pkgs", limit=4096).splitlines()
        if re.fullmatch(r"[A-Za-z0-9.+:_-]+", line.strip())
    ]
    return {
        "rebootRequired": reboot_required,
        "kernel": read_text("/proc/sys/kernel/osrelease", limit=256).strip(),
        "rebootPackages": list(dict.fromkeys(packages))[:12],
        "memoryPressure": pressure,
        # PSI is a recent stall percentage. Cumulative memory.events counters
        # cannot tell us whether the service is under pressure now.
        "status": "warn" if reboot_required or (pressure.get("avg60") or 0) >= 5 else "ok",
    }


def build_service_summary(stacks, infrastructure, failed_units=None):
    total = len(stacks) + len(infrastructure)
    ok_count = sum(1 for s in stacks if s.get("ok")) + sum(1 for i in infrastructure if i.get("ok"))
    failed_units = get_failed_units() if failed_units is None else failed_units
    return {
        "okCount": ok_count,
        "total": total,
        "badCount": total - ok_count,
        "failedUnits": len(failed_units),
    }


def build_system_alerts(system):
    alerts = []

    def add_if(threshold, value, title, detail, severity="warn"):
        if value is not None and value >= threshold:
            alerts.append(
                {
                    "severity": severity,
                    "scope": "system",
                    "title": title,
                    "detail": detail,
                    "target": "host-health",
                }
            )

    mem = system.get("memory") or {}
    disk = system.get("disk") or {}
    inodes = system.get("inodes") or {}
    cpu = system.get("cpu") or {}
    swap = system.get("swap") or {}
    network = system.get("network") or {}
    services = system.get("services") or {}
    risks = system.get("risks") or {}
    tcp = system.get("tcp") or {}
    maintenance = system.get("maintenance") or {}

    add_if(
        90,
        cpu.get("usedPct"),
        "CPU 占用偏高",
        f"{cpu.get('usedPct', '--')}%",
        "bad" if (cpu.get("usedPct") or 0) >= 95 else "warn",
    )
    add_if(
        90,
        mem.get("usedPct"),
        "内存使用率偏高",
        f"{mem.get('usedText', '--')} / {mem.get('totalText', '--')}",
        "bad" if (mem.get("usedPct") or 0) >= 95 else "warn",
    )
    add_if(
        85,
        disk.get("usedPct"),
        "磁盘使用率偏高",
        f"{disk.get('usedText', '--')} / {disk.get('totalText', '--')}",
        "bad" if (disk.get("usedPct") or 0) >= 92 else "warn",
    )
    add_if(
        85,
        inodes.get("usedPct"),
        "inode 使用率偏高",
        f"{inodes.get('usedPct', '--')}% used",
        "bad" if (inodes.get("usedPct") or 0) >= 92 else "warn",
    )
    add_if(
        50,
        swap.get("usedPct"),
        "Swap 使用率偏高",
        f"{swap.get('usedText', '--')} / {swap.get('totalText', '--')}",
        "bad" if (swap.get("usedPct") or 0) >= 80 else "warn",
    )
    add_if(
        120,
        cpu.get("load1Pct"),
        "单核负载偏高",
        f"1m load ÷ core {cpu.get('loadPerCore', '--')}",
        "bad" if (cpu.get("load1Pct") or 0) >= 180 else "warn",
    )
    if (tcp.get("total") or 0) >= 5000:
        alerts.append(
            {
                "severity": "warn",
                "scope": "system",
                "title": "TCP 连接数偏高",
                "detail": f"total {tcp.get('total')} / established {tcp.get('established')}",
                "target": "host-health",
            }
        )
    if not network.get("ok"):
        alerts.append(
            {
                "severity": "bad",
                "scope": "system",
                "title": "公网出口异常",
                "detail": network.get("defaultRoute") or "default route unavailable",
                "target": "host-health",
            }
        )
    if network.get("retiredWireGuardPresent"):
        alerts.append(
            {
                "severity": "bad",
                "scope": "system",
                "title": "旧 CPA WireGuard 接口仍在线",
                "detail": "发现已退役的 CPA 接入接口",
                "target": "host-health",
            }
        )
    if services.get("failedUnits"):
        alerts.append(
            {
                "severity": "warn",
                "scope": "system",
                "kind": "host-note",
                "title": "主机有服务未正常运行",
                "detail": "请在主机上核对失败单元，可能包含其他服务。",
                "target": "host-health",
            }
        )
    if risks.get("warningCount", 0) >= 120:
        alerts.append(
            {
                "severity": "warn",
                "scope": "system",
                "title": "近期 warning 日志偏多",
                "detail": f"{risks.get('windowMinutes', 15)} 分钟内 {risks.get('warningCount')} 条",
                "target": "host-health",
            }
        )
    if maintenance.get("rebootRequired"):
        alerts.append(
            {
                "severity": "warn",
                "scope": "system",
                "kind": "host-note",
                "title": "系统更新等待维护重启",
                "detail": "安排维护窗口使已安装的更新生效；服务当前可继续运行。",
                "target": "host-health",
            }
        )
    pressure = maintenance.get("memoryPressure") or {}
    add_if(
        5,
        pressure.get("avg60"),
        "近期内存等待偏高",
        f"过去 60 秒 PSI some {pressure.get('avg60')}%",
    )
    # The timer publishes only the small operator-facing projection.
    try:
        rows = (
            json.loads(read_text(P.maintenance_alerts, limit=8192) or "[]")
            if P.maintenance_alerts
            else []
        )
    except (ValueError, OSError):
        rows = []
    if isinstance(rows, list):
        for row in rows:
            if (
                isinstance(row, dict)
                and isinstance(row.get("title"), str)
                and isinstance(row.get("detail"), str)
            ):
                alerts.append(
                    {
                        "severity": "bad",
                        "scope": "system",
                        "kind": "maintenance",
                        "title": row["title"],
                        "detail": row["detail"],
                        "target": "host-health",
                    }
                )
    # A projection may report the same incident more than once. Never send
    # unrelated host unit names or infer a failed CPA component from host counts.
    return list({(a["severity"], a["title"], a["detail"]): a for a in alerts}.values())


def snapshot_action_state():
    with ACTION_LOCK:
        state = dict(ACTION_STATE)
        state["history"] = list(ACTION_HISTORY[-8:])
        return state


def make_check(key, label, ok, detail="", required=True, code=None):
    return {
        "key": key,
        "label": label,
        "ok": bool(ok),
        "detail": detail,
        "required": bool(required),
        "code": code,
    }


def read_pool_usage(cfg, api_keys, key_meta, cutoffs):
    return {
        "keyUsage": usage_key_summary(
            cfg["keeperDataDir"],
            api_keys,
            cfg["id"],
            meta=key_meta,
            cutoffs=cutoffs,
            sparse_models=True,
        ),
        "quotaSummary": usage_quota_summary(cfg),
    }


def collect_published_limits(cfg, context, key_state, meta, pending):
    """Join optional member figures on a normal monitor read, never a public poll."""
    if context is None or not F.billing or not PUBLIC.ranking or not PUBLIC.includes(cfg["slug"]):
        return
    scope = ops_runtime.pool_ref(cfg)
    page = PUBLICATIONS.get(scope)
    if not page.limits:
        return
    keys = key_state.get("items") or []
    values = {}
    if not pending and key_state.get("ok") and keys:
        try:
            snapshot = billing_snapshot(cfg)
            directory = {kid: key_note(meta, cfg["id"], kid) for kid in map(key_id, keys)}
            if (
                read_api_key_state(cfg["configPath"]) == key_state
                and load_key_meta(strict=True) == meta
            ):
                values = issuance.public_limits(
                    cfg, keys, directory, snapshot["records"], snapshot["plans"], page.limits
                )
        except Exception:
            # Failure to verify one of the inputs hides optional details only.
            pass
    with STATUS_LOCK:
        if context["generation"] == STATUS_CACHE["generation"] and PUBLICATIONS.get(scope) == page:
            PUBLIC_LIMITS[cfg["id"]] = (scope, page.revision, context["createdAt"], values)


def build_cliproxy_stack(
    cfg,
    listener_snapshot=None,
    key_meta=None,
    unit_snapshot=None,
    cutoffs=None,
    context=None,
    *,
    key_pending=None,
):
    if key_meta is None:
        key_meta, held, error = _read_key_status()
        key_pending = error is not None or cfg["id"] in held
    if not F.host:
        snapshot = read_config_snapshot(cfg["configPath"])
        keys = read_api_key_state(cfg["configPath"], snapshot=snapshot)
        items = keys.get("items") or []
        collect_published_limits(cfg, context, keys, key_meta, key_pending)
        usage = get_pool_usage(
            cfg, context or get_status_collection(pool=cfg["id"]), key_state=keys, key_meta=key_meta
        )
        return {
            **pool_fields(
                cfg,
                (
                    "id",
                    "name",
                    "role",
                    "summary",
                    "apiExternalUrl",
                    "publicSlug",
                    "publicPath",
                    "userNetworkReady",
                    "managementUrl",
                    "uiUrl",
                    "usageUrl",
                    "usagePath",
                ),
            ),
            **usage,
            "quotaGuard": quota_guard.policy(cfg) if F.quota_guard else None,
            "ok": keys["ok"],
            "statusText": "配置已读取" if keys["ok"] else "配置不可用",
            "apiKeyCount": len(items),
            "apiKeysAvailable": keys["ok"],
            **directory_status(key_meta, cfg["id"], key_pending),
            "keyDirectory": key_directory_for_stack(
                cfg, api_keys=items, usage=usage["keyUsage"], meta=key_meta
            ),
            "identitySummary": usage_identity_summary(cfg["keeperDataDir"]),
            "configCounts": read_config_counts(cfg["configPath"], snapshot=snapshot),
            "actions": [],
            "checks": [],
        }
    if unit_snapshot is None:
        unit_snapshot = systemctl_snapshot((cfg["unit"], cfg["relayUnit"]))
    if listener_snapshot is None:
        listener_snapshot = run_cmd(["ss", "-ltn"])
    unit = systemctl_state(cfg["unit"], snapshot=unit_snapshot)
    tcp = port_listening(cfg["port"], snapshot=listener_snapshot)
    config_snapshot = read_config_snapshot(cfg["configPath"])
    key_state = read_api_key_state(cfg["configPath"], snapshot=config_snapshot)
    api_keys = key_state["items"] or []
    probe_key = api_keys[0] if api_keys else None
    # Avoid unauthenticated active probes here. CPA logs those expected 401s as
    # warnings, which makes the ops panel report noise generated by itself.
    api_guard = {"ok": bool(api_keys), "code": None, "skipped": True}
    models = model_count_probe(cfg["apiExternalUrl"] + "/models", probe_key)
    ws = websocket_probe(tcp=tcp, has_key=bool(probe_key))
    # Do not probe management endpoints without a key. CPA counts those probes as
    # failed management auth attempts and can temporarily ban localhost/relay,
    # which then breaks Usage Keeper metadata and quota refresh.
    mgmt_guard = {"ok": True, "code": None, "skipped": True, "verified": False}
    management_page = http_probe(cfg["managementProbeUrl"])
    relay_unit = systemctl_state(cfg["relayUnit"], snapshot=unit_snapshot)
    relay_tcp = port_listening(cfg["relayPort"], snapshot=listener_snapshot)
    container_snapshot = run_cmd(["docker", "inspect", cfg["container"]], timeout=5)
    container = docker_state(cfg["container"], snapshot=container_snapshot)
    image = docker_image_info(cfg["container"], snapshot=container_snapshot)
    config_counts = read_config_counts(cfg["configPath"], snapshot=config_snapshot)
    identities = usage_identity_summary(cfg["keeperDataDir"])
    if context is None:
        usage_data = read_pool_usage(cfg, key_state["items"], key_meta, cutoffs)
    else:
        usage_data = get_pool_usage(cfg, context, key_state=key_state, key_meta=key_meta)
    key_usage = usage_data["keyUsage"]
    quota_summary = usage_data["quotaSummary"]
    collect_published_limits(cfg, context, key_state, key_meta, key_pending)
    try:
        guard = quota_guard.policy(cfg) if F.quota_guard else None
    except (OSError, sqlite3.Error):
        guard = None
    # Keeper can report enabled credentials briefly after CPA has paused them.
    paused = quota_summary.get("pausedAccounts") or 0
    waiting = (
        paused > 0
        and paused == quota_summary.get("codexAccounts")
        and identities.get("enabled") == identities.get("codexEnabled")
        and (identities.get("enabled") or 0) <= paused
    )
    expected_empty = (
        models.get("code") == 200
        and models.get("validList") is True
        and models.get("count", 0) == 0
        and config_counts.get("ok") is True
        and config_counts.get("providers", 0) == 0
        and config_counts.get("upstreamEntries", 0) == 0
        and identities.get("ok") is True
        and (identities.get("enabled", 0) == 0 or waiting)
    )
    models = dict(models)
    models["expectedEmpty"] = expected_empty
    if expected_empty:
        models["ok"] = True
    model_check_detail = f"HTTP {models.get('code') or '--'} / {models.get('count', 0)} models"
    if expected_empty:
        model_check_detail += " / 额度耗尽，等待恢复" if waiting else " / 空池（无启用上游）"
    db_size = keeper_db_size(cfg["keeperDataDir"])
    usage_probe_url = cfg.get("usageProbeUrl") or f"https://127.0.0.1{cfg['usagePath']}"
    usage = http_probe(usage_probe_url)

    checks = [
        make_check("unit", "systemd", unit["ok"], f"{cfg['unit']} {unit['active']}"),
        make_check("tcp", "API 端口", tcp.get("ok"), f"127.0.0.1:{cfg['port']}"),
        make_check(
            "api", "API 模型目录", models.get("ok"), model_check_detail, code=models.get("code")
        ),
        make_check(
            "api-guard",
            "未带 key 拦截",
            api_guard.get("ok"),
            "配置保护" if api_guard.get("ok") else "未配置 key",
            required=False,
            code=api_guard.get("code"),
        ),
        make_check(
            "websocket",
            "WebSocket 就绪条件",
            ws.get("ok"),
            ("端口与 key 已就绪；未发起握手" if ws.get("ok") else "端口或 key 未就绪；未发起握手")
            if ws.get("detail") == "passive check"
            else (ws.get("detail") or f"HTTP {ws.get('code') or '--'}"),
            code=ws.get("code"),
        ),
        make_check(
            "management-page",
            "官方管理页",
            management_page.get("ok"),
            f"HTTP {management_page.get('code') or '--'}",
            code=management_page.get("code"),
        ),
        make_check(
            "management-guard",
            "管理访问策略",
            mgmt_guard.get("ok"),
            "由 Nginx 策略控制；未主动验证",
            required=False,
            code=mgmt_guard.get("code"),
        ),
        make_check(
            "relay-unit",
            "relay 服务",
            relay_unit["ok"],
            f"{cfg['relayUnit']} {relay_unit['active']}",
        ),
        make_check("relay-port", "relay 端口", relay_tcp.get("ok"), cfg["relayBind"]),
        make_check(
            "keeper",
            "Usage Keeper 容器",
            container.get("ok"),
            f"{container.get('status')} / {container.get('health')}",
        ),
        make_check(
            "usage-page",
            "Usage 统计页",
            usage.get("ok"),
            f"HTTP {usage.get('code') or '--'}",
            code=usage.get("code"),
        ),
    ]

    required_ok = all(c["ok"] for c in checks if c["required"])
    return {
        "id": cfg["id"],
        "name": cfg["name"],
        "publicSlug": cfg["publicSlug"],
        "publicPath": cfg["publicPath"],
        "userNetworkReady": cfg.get("userNetworkReady", False),
        "role": cfg["role"],
        "unit": cfg["unit"],
        "port": cfg["port"],
        "externalPort": cfg["externalPort"],
        "apiBase": cfg["apiBase"],
        "apiExternalUrl": cfg["apiExternalUrl"],
        "managementUrl": cfg["managementUrl"],
        "uiUrl": cfg.get("uiUrl") or cfg["managementUrl"],
        "usageUrl": cfg["usageUrl"],
        "usagePath": cfg["usagePath"],
        "relayUnit": cfg["relayUnit"],
        "relayBind": cfg["relayBind"],
        "relayPort": cfg["relayPort"],
        "container": cfg["container"],
        "containerPort": cfg["containerPort"],
        "summary": cfg["summary"],
        "access": cfg["access"],
        "flow": [
            f"nginx:{USER_API_PORT}",
            f"cliproxy:{cfg['port']}",
            f"relay:{cfg['relayPort']}",
            f"keeper:{cfg['containerPort']}",
            cfg["usagePath"],
        ],
        "systemd": unit,
        "tcp": tcp,
        "api": {"ok": models.get("ok"), "code": models.get("code"), "count": models.get("count")},
        "apiGuard": api_guard,
        "models": models,
        "modelCompatibility": ops_runtime.compatibility(cfg["id"], models),
        "emptyPool": expected_empty and not waiting,
        "quotaWaiting": expected_empty and waiting,
        "quotaGuard": guard,
        "websocket": ws,
        "management": mgmt_guard,
        "managementPage": management_page,
        "relay": {"systemd": relay_unit, "tcp": relay_tcp},
        "containerState": container,
        "keeperImage": image,
        "keeperVersion": image.get("version") or "--",
        "keeperDbSize": db_size,
        "usage": usage,
        "apiKeyCount": len(api_keys) if key_state["ok"] else None,
        "apiKeysAvailable": key_state["ok"],
        **directory_status(key_meta, cfg["id"], key_pending),
        "keyDirectory": key_directory_for_stack(
            cfg, api_keys=api_keys, usage=key_usage, meta=key_meta
        ),
        "configCounts": config_counts,
        "identitySummary": identities,
        "keyUsage": key_usage,
        "httpHealth": recent_http_health(cfg.get("code", cfg["publicSlug"])),
        "recentHealth": recent_upstream_health(cfg["keeperDataDir"]),
        "quotaSummary": quota_summary,
        "ui": management_page,
        "checks": checks,
        "actions": cfg["actions"],
        "ok": required_ok,
        "statusText": (
            "额度耗尽，等待恢复"
            if expected_empty and waiting
            else "正常（空池）"
            if expected_empty
            else "正常"
        )
        if required_ok
        else "异常",
    }


def build_infrastructure(listener_snapshot=None, unit_snapshot=None):
    nginx_state = systemctl_state("nginx", snapshot=unit_snapshot)
    nginx_conf = nginx_config_test()
    nginx_ops = nginx_ops_probe()
    docker_unit = systemctl_state("docker", snapshot=unit_snapshot)
    docker_info = docker_info_ok()
    ops_state = systemctl_state(S.unit, snapshot=unit_snapshot)
    ops_port = port_listening(PORT, snapshot=listener_snapshot)
    ops_http = http_probe(f"http://127.0.0.1:{PORT}/healthz")

    items = [
        {
            "key": "nginx",
            "name": "Nginx HTTPS 网关",
            "summary": "模型 API、公开页和管理门户的路由。",
            "url": f"https://{PORTAL_HOST}/",
            "actions": ["nginx_reload"],
            "checks": [
                make_check("unit", "systemd", nginx_state["ok"], nginx_state["active"]),
                make_check("config", "配置测试", nginx_conf["ok"], "nginx -t"),
                make_check(
                    "ops-route",
                    "管理入口鉴权" if PORTAL_HOST else "/ops/ 路由",
                    nginx_ops["ok"],
                    f"HTTP {nginx_ops.get('code') or '--'}",
                    code=nginx_ops.get("code"),
                ),
            ],
        },
        {
            "key": "docker",
            "name": "Docker Engine",
            "summary": "承载各启用号池的 Usage Keeper 容器。",
            "url": None,
            "actions": [],
            "checks": [
                make_check("unit", "systemd", docker_unit["ok"], docker_unit["active"]),
                make_check("info", "Docker API", docker_info["ok"], "docker info"),
            ],
        },
        {
            "key": "ops-api",
            "name": "Ops API",
            "summary": f"当前管理服务，监听 {HOST}:{PORT}。",
            "url": None,
            "actions": [],
            "checks": [
                make_check("unit", "systemd", ops_state["ok"], ops_state["active"]),
                make_check("port", "端口", ops_port.get("ok"), f"127.0.0.1:{PORT}"),
                make_check(
                    "healthz",
                    "健康接口",
                    ops_http["ok"],
                    f"HTTP {ops_http.get('code') or '--'}",
                    code=ops_http.get("code"),
                ),
            ],
        },
    ]
    if S.tunnel_unit:
        connector = systemctl_state(S.tunnel_unit, snapshot=unit_snapshot)
        items[0]["checks"].append(
            make_check("portal-tunnel", "管理连接器", connector["ok"], connector["active"])
        )

    for item in items:
        item["ok"] = all(c["ok"] for c in item["checks"] if c["required"])
        item["statusText"] = "正常" if item["ok"] else "异常"
    return items


def build_alerts(stacks, infrastructure):
    alerts = []
    for stack in stacks:
        cfg = stack_by_id(stack["id"])
        common = dict(
            target=stack["id"],
            scope=stack["name"],
            poolRef=ops_runtime.pool_ref(cfg) if cfg else None,
        )
        evidence = stack.get("serviceHistory") or {}
        cases = evidence.get("cases") or []
        if evidence.get("available") and cases and cases[0].get("status") == "active":
            sparse = cases[0].get("failures", 0) * 10 < cases[0].get("requests", 0)
            alerts.append(
                dict(
                    **common,
                    category="service",
                    severity="warn" if sparse else "bad",
                    title="CPA 请求异常",
                    detail="本池短时间内出现多次 5xx，请查看运行明细。",
                )
            )
        for check in stack["checks"]:
            if check["ok"]:
                continue
            alerts.append(
                {
                    "severity": "bad" if check["required"] else "warn",
                    **common,
                    "category": "checks",
                    "check": check.get("key"),
                    "title": f"{stack['name']}：{check['label']}异常",
                    "detail": check["detail"],
                }
            )
        quota = stack.get("quotaSummary") or {}
        recent = stack.get("recentHealth") or {}
        if recent.get("available") and recent.get("errorEvents"):
            alerts.append(
                {
                    "severity": "warn",
                    **common,
                    "category": "upstream",
                    "observedAt": (recent.get("lastError") or {}).get("at"),
                    "title": f"{stack['name']}：近期上游错误事件",
                    "detail": (
                        f"{recent.get('windowMinutes', 15)} 分钟内至少记录 {recent['errorEvents']} 条（含重试，非最终用户失败数）。"
                        if recent.get("truncated") or recent.get("timeUnverified")
                        else f"{recent.get('windowMinutes', 15)} 分钟内记录 {recent['errorEvents']} 条（含重试，非最终用户失败数）。"
                    ),
                }
            )
        freshness = quota.get("freshness") or {}
        if (quota.get("refresh") or {}).get("lastError") == "quota-guard-failed":
            alerts.append(
                {
                    "severity": "warn",
                    **common,
                    "category": "guard",
                    "title": f"{stack['name']}：自动暂停或恢复未完成",
                    "detail": "请核对 Codex 账号状态，系统将在下次刷新时复查。",
                }
            )
        if freshness.get("status") in ("missing", "partial", "stale", "unknown"):
            alerts.append(
                {
                    "severity": "warn",
                    **common,
                    "category": "quota",
                    "title": f"{stack['name']}：额度数据需关注",
                    "detail": freshness.get("label") or "额度缓存状态未知",
                }
            )
    for item in infrastructure:
        for check in item["checks"]:
            if check["ok"]:
                continue
            alerts.append(
                {
                    "severity": "bad" if check["required"] else "warn",
                    "scope": item["name"],
                    "title": f"{item['name']}：{check['label']}异常",
                    "detail": check["detail"],
                    "target": item["key"],
                }
            )
    return alerts


def alert_sources(stacks):
    """Only positive observations close prior alerts. Missing data cannot."""
    sources = {}
    for stack in stacks:
        cfg = stack_by_id(stack["id"])
        if not cfg:
            continue
        recent = stack.get("recentHealth") or {}
        history = stack.get("serviceHistory") or {}
        quota = stack.get("quotaSummary") or {}
        refresh = quota.get("refresh") or {}
        checks = {r["key"] for r in stack["checks"] if r.get("ok")}
        if not stack.get("unavailable"):
            checks.add("collection")
        sources[stack["id"]] = dict(
            poolRef=ops_runtime.pool_ref(cfg),
            checks=checks,
            quota=(quota.get("freshness") or {}).get("status") == "fresh",
            guard=bool(
                refresh.get("lastFullRefreshAt")
                and not refresh.get("lastError")
                and not refresh.get("refreshing")
            ),
            upstream=history.get("confirmedAt")
            if recent.get("available")
            and not recent.get("errorEvents")
            and not recent.get("truncated")
            and not recent.get("timeUnverified")
            else None,
        )
    return sources


def new_status_collection():
    # The caller holds STATUS_LOCK.
    cutoffs = usage_window_cutoffs()
    captured = datetime.fromisoformat(cutoffs[24]) + timedelta(hours=24)
    return {
        "generation": STATUS_CACHE["generation"],
        "createdAt": time.monotonic(),
        "builtAt": 0,
        "snapshotId": secrets.token_hex(12),
        "generatedAt": int(captured.timestamp()),
        "cutoffs": cutoffs,
        "stacks": {},
        "usage": {},
        "building": 0,
        "billingLock": threading.Lock(),
        "scoped": {},
    }


def get_status_collection(force=False, *, pool=None):
    """Full status uses one window. A manual single-pool read expires with that window."""
    global POOL_STATUS_CONTEXT
    with STATUS_LOCK:
        context = POOL_STATUS_CONTEXT
        if (
            force
            or context is None
            or context["generation"] != STATUS_CACHE["generation"]
            or (context["builtAt"] and time.monotonic() - context["builtAt"] >= STATUS_CACHE_TTL)
        ):
            POOL_STATUS_CONTEXT = context = new_status_collection()
        return context["scoped"].get(pool, context)


def get_pool_usage(cfg, context, *, key_state=None, key_meta=None):
    """Share usage reads with the Ops monitor without running pool health probes."""
    pool = cfg["id"]
    with STATUS_LOCK:
        cached = context["usage"].get(pool)
        if cached is not None:
            return cached
        lock = POOL_USAGE_BUILD_LOCKS.setdefault(pool, threading.Lock())
    with lock:
        with STATUS_LOCK:
            cached = context["usage"].get(pool)
            if cached is not None:
                return cached
        if key_state is None:
            key_state = read_api_key_state(cfg["configPath"])
        usage = read_pool_usage(cfg, key_state["items"], key_meta, context["cutoffs"])
        with STATUS_LOCK:
            context["usage"][pool] = usage
            if not context["builtAt"]:
                context["builtAt"] = time.monotonic()
        return usage


def _price_starts():
    return {
        cfg["slug"]: parse_time_to_epoch(cfg.get("billingIntroducedAt")) or 0
        for cfg in CLIPROXY_STACKS
    }


def read_billing_refresh():
    """Read the latest completed worker or systemd failure without starting a refresh."""
    from . import price_jobs

    scopes = [cfg["slug"] for cfg in CLIPROXY_STACKS]
    if price_jobs.configured(CONFIG):
        try:
            return price_jobs.results(CONFIG, scopes, starts=_price_starts())
        except Exception:
            return {slug: {"attempt": "unknown", "source": "unknown"} for slug in scopes}
    unit_failed = "d9b373ed55a64feb8242e02dbe79a49c"
    ok, raw, _, _ = run_cmd(
        [
            "journalctl",
            "-u",
            S.price_unit + ".service",
            "--no-pager",
            "-o",
            "json",
            "--output-fields=MESSAGE,MESSAGE_ID,INVOCATION_ID,_SYSTEMD_INVOCATION_ID",
            "-g",
            r"^\{|^" + re.escape(S.price_unit) + r"\.service: Failed with result ",
            "-n",
            "8",
        ],
        timeout=2,
    )
    if not ok or not raw:
        return {}
    reports = []
    for line in raw.splitlines():
        try:
            item = json.loads(line)
            at = int(item["__REALTIME_TIMESTAMP"]) / 1_000_000
            systemd_failed = item.get("MESSAGE_ID") == unit_failed
            job = {} if systemd_failed else json.loads(item["MESSAGE"])
            if systemd_failed or job.get("status") in ("passed", "incomplete"):
                reports.append(
                    (
                        at,
                        item.get("INVOCATION_ID") or item.get("_SYSTEMD_INVOCATION_ID"),
                        systemd_failed,
                        job,
                    )
                )
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
            continue
    if not reports:
        return {}
    reports.sort(key=lambda report: report[0], reverse=True)
    at, invocation, systemd_failed, job = reports[0]
    if systemd_failed and invocation:
        # The service exit normally follows a worker report. Use that report
        # only when it belongs to the same failed invocation.
        at, job = next(
            (
                (stamp, report)
                for stamp, run, failed, report in reports[1:]
                if run == invocation and not failed and report.get("status") == "incomplete"
            ),
            (at, {}),
        )

    def receipt(slug, introduced, stamp, report):
        if report.get("scope") != price_jobs.REPORT or stamp < introduced:
            return None
        try:
            (entry,) = [row for row in report["pools"] if row["pool"] == slug]
            finished = parse_time_to_epoch(report.get("finishedAt")) or stamp
            if not introduced <= finished <= stamp + 1:
                return None
            detail = price_jobs.report(entry, finished, managed=False)
            return price_jobs.current_receipt(detail, introduced) or None
        except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
            return None

    result = {}
    for cfg in CLIPROXY_STACKS:
        slug = cfg["slug"]
        introduced = parse_time_to_epoch(cfg.get("billingIntroducedAt"))
        if not introduced or not introduced <= at <= time.time() + 300:
            continue
        latest = receipt(slug, introduced, at, job)
        if not latest:
            if not systemd_failed and job.get("status") != "incomplete":
                continue
            latest = dict(
                ok=False,
                refreshedAt=None,
                checkedAt=at,
                protected=False,
                pending=[],
                catalogOk=False,
                currencyError=False,
            )
        # A previous invocation can document freshness, never the status,
        # coverage or success of the latest attempt.
        if not latest.get("refreshedAt"):
            for stamp, run, failed, old in reports[1:]:
                if failed or stamp >= at or (invocation and invocation == run):
                    continue
                previous = receipt(slug, introduced, stamp, old)
                if previous and previous["ok"]:
                    latest["refreshedAt"] = previous["refreshedAt"]
                    break
        result[slug] = latest
    # The legacy worker records batch completion only. Do not present it as
    # the time a particular pool was sampled or assume timer ownership.
    for slug, row in result.items():
        summary = price_jobs.public_pool(slug, row)
        result[slug] = {**row, **price_jobs.health(row, summary), "source": "external"}
    return result


def _pool_status_id(context, cfg, pending):
    return context["snapshotId"] + "-" + cfg["slug"] + ("-held" if pending else "")


def _require_key_generation(expected, current):
    if expected is not None and expected != current:
        raise RuntimeError("Key directory changed during status collection")


def get_pool_status(
    cfg,
    context=None,
    listener_snapshot=None,
    key_meta=None,
    unit_snapshot=None,
    *,
    key_pending=None,
    key_generation=None,
    force=False,
    since=None,
    _for_cache=False,
):
    """Collect at most one pool; never acquire the full-status build lock here."""
    global POOL_STATUS_CONTEXT
    pool = cfg["id"]

    def cached(stack, selected):
        # A matching poll only needs the header and a fresh operations timeline.
        if not force and since and since == _pool_status_id(selected, cfg, key_pending):
            return None, selected, True
        # History is read more often than service probes. Overlay a changed
        # hold only on this response, never on the cached stack itself.
        if key_pending is not None and stack.get("writePending", False) != key_pending:
            stack = dict(stack, writePending=key_pending)
        return (stack if _for_cache else copy.deepcopy(stack)), selected, True

    initial = context if context is not None else get_status_collection(pool=pool)
    with STATUS_LOCK:
        _require_key_generation(key_generation, initial["generation"])
        stored = initial["stacks"].get(pool)
        lock = POOL_BUILD_LOCKS.setdefault(pool, threading.Lock())
    if not force and stored is not None:
        return cached(stored, initial)
    with lock:
        selected = context if context is not None else get_status_collection(pool=pool)
        with STATUS_LOCK:
            parent = POOL_STATUS_CONTEXT
            # Coalesce overlapping clicks. Publish only after success, leaving
            # the shared cross-pool cutoffs and the last good result intact.
            if force and (selected is initial or pool not in selected["stacks"]):
                selected = new_status_collection()
            _require_key_generation(key_generation, selected["generation"])
            stored = selected["stacks"].get(pool)
            if stored is None:
                selected["building"] += 1
        if stored is not None:
            return cached(stored, selected)
        try:
            stack = build_cliproxy_stack(
                cfg,
                listener_snapshot=listener_snapshot,
                key_meta=key_meta,
                key_pending=key_pending,
                unit_snapshot=unit_snapshot,
                context=selected,
            )
            if not isinstance(stack, dict) or stack.get("id") != cfg["id"]:
                raise RuntimeError("pool status unavailable")
            # Attach display fields to this snapshot without copying shared ranking rows.
            stack = dict(stack)
            # Keep ok/checks intact for maintenance and upgrade safeguards.
            signal = model_signal(stack)
            stack["poolStatus"] = pool_status(signal, stack.get("quotaSummary") or {})
            if F.monitor and F.host:
                stack["serviceHistory"] = incidents.snapshot(cfg)
            with selected["billingLock"]:
                if "billingRefresh" not in selected:
                    from . import price_jobs

                    # Native receipts live in Deck. Only the external source
                    # needs permission to read the host journal.
                    selected["billingRefresh"] = (
                        read_billing_refresh()
                        if F.prices and (F.host or price_jobs.configured(CONFIG))
                        else {}
                    )
            refresh = selected["billingRefresh"].get(cfg["slug"])
            if refresh:
                stack["billingRefresh"] = refresh
        except Exception:
            with STATUS_LOCK:
                # A failed pool must not discard another pool's in-flight snapshot.
                selected["building"] -= 1
                if selected["generation"] == STATUS_CACHE["generation"]:
                    POOL_MODEL_SIGNALS.pop(pool, None)
                    PUBLIC_LIMITS.pop(pool, None)
                if (
                    selected is POOL_STATUS_CONTEXT
                    and not selected["building"]
                    and not selected["stacks"]
                ):
                    POOL_STATUS_CONTEXT = None
            raise
        with STATUS_LOCK:
            selected["building"] -= 1
            if not selected["builtAt"]:
                selected["builtAt"] = time.monotonic()
            if (
                parent is not None
                and parent is POOL_STATUS_CONTEXT
                and selected["generation"] == STATUS_CACHE["generation"]
            ):
                if force:
                    parent["builtAt"] = parent["builtAt"] or selected["builtAt"]
                    parent["scoped"][pool] = selected
                POOL_MODEL_SIGNALS[pool] = (
                    ops_runtime.pool_ref(cfg),
                    selected["createdAt"],
                    signal,
                )
                if force or selected is parent:
                    selected["stacks"][pool] = stack
    return (stack if _for_cache else copy.deepcopy(stack)), selected, False


def _http_stack(stack):
    """Detach response metadata. Ranking rows stay read-only through projection and encoding."""
    other = dict(stack)
    usage = other.pop("keyUsage", None)
    result = copy.deepcopy(other)
    if usage is not None:
        # Compact output drops redundant lists from groups, never editing the rows.
        result["keyUsage"] = dict(usage)
        if "modelIdle" in usage:
            result["keyUsage"]["modelIdle"] = copy.deepcopy(usage["modelIdle"])
        if "modelUsage" in usage:
            result["keyUsage"]["modelUsage"] = [dict(group) for group in usage["modelUsage"]]
    return result


def build_status_payload(force=False, *, since=None, _for_http=False):
    # Identity works even when back-to-back reads share one clock tick.
    with STATUS_LOCK:
        previous = STATUS_CACHE["payload"] if force else None

    def response(source):
        if not _for_http:
            return copy.deepcopy(source)
        base = dict(source)
        stacks = base.pop("cliproxyStacks")
        return dict(copy.deepcopy(base), cliproxyStacks=[_http_stack(s) for s in stacks])

    def cached_payload():
        with STATUS_LOCK:
            cached = STATUS_CACHE["payload"]
            built_at = STATUS_CACHE["builtAt"]
            expires_at = STATUS_CACHE["expiresAt"] or (built_at + STATUS_CACHE_TTL)
            fresh = time.monotonic() < expires_at
            # Concurrent forced refreshes can share a build that completed after
            # they arrived, instead of each launching all host/API probes.
            if cached is None or not fresh or cached is previous:
                return None
            if not force and since and since == cached.get("snapshotId"):
                return dict(
                    pool_fields(cached, ("ok", "uiRevision", "snapshotId", "generatedAt")),
                    cached=True,
                )
        payload = response(cached)
        payload["cached"] = True
        payload["system"]["repair"] = snapshot_action_state()
        return payload

    payload = cached_payload()
    if payload is not None:
        return payload
    with STATUS_BUILD_LOCK:
        payload = cached_payload()
        if payload is not None:
            return payload
        context = get_status_collection(force=force)
        generation = context["generation"]
        # The global cache and its constituent pool snapshots are read-only.
        # Only the response needs its own independently mutable copy.
        published = collect_status_payload(context=context, _for_cache=True)
        payload = response(published)
        with STATUS_LOCK:
            # A key/action/quota mutation during collection must not be hidden
            # by publishing the snapshot collected before it completed.
            completed_at = time.monotonic()
            expires_at = (context["builtAt"] or completed_at) + STATUS_CACHE_TTL
            if (
                generation == STATUS_CACHE["generation"]
                and context is POOL_STATUS_CONTEXT
                and completed_at < expires_at
            ):
                STATUS_CACHE["generatedAt"] = payload["generatedAt"]
                STATUS_CACHE["payload"] = published
                STATUS_CACHE["builtAt"] = completed_at
                STATUS_CACHE["expiresAt"] = expires_at
        return payload


def collect_status_payload(context=None, *, _for_cache=False):
    context = get_status_collection() if context is None else context
    now = context["generatedAt"]
    # All pools and the timeline share a single read. No journal or profile
    # data is retained in the status context or shared with a later write.
    key_meta, held, meta_error = _read_key_status()
    if not F.host:
        # Without host access do not run infrastructure, service or network probes.
        stacks = [
            get_pool_status(
                cfg,
                context=context,
                key_meta=key_meta,
                key_pending=cfg["id"] in held,
                _for_cache=_for_cache,
            )[0]
            for cfg in CLIPROXY_STACKS
        ]
        return dict(
            ok=True,
            uiRevision=UI_REVISION,
            generatedAt=now,
            snapshotId=context["snapshotId"],
            cached=False,
            system={},
            host={},
            actions=[],
            alerts=build_alerts(stacks, []),
            cliproxyStacks=stacks,
            archivedStacks=[],
            operations=operations_snapshot(meta=key_meta, meta_error=meta_error),
            summary={
                "stackCount": len(stacks),
                "serviceCount": len(stacks),
                "okCount": sum(bool(s.get("ok")) for s in stacks),
            },
        )
    loadavg = os.getloadavg()
    disk = shutil.disk_usage("/")
    disk_info = {
        "total": disk.total,
        "used": disk.used,
        "free": disk.free,
        "usedPct": round(disk.used / disk.total * 100),
        "totalText": format_bytes(disk.total),
        "usedText": format_bytes(disk.used),
    }
    mem = parse_meminfo()
    swap = get_swap_info()
    cpu = get_cpu_info(loadavg)
    inodes = get_inode_info("/")
    unit_snapshot = systemctl_snapshot(
        [name for cfg in CLIPROXY_STACKS for name in (cfg["unit"], cfg["relayUnit"])]
        + ["nginx", "docker", S.unit]
        + ([S.tunnel_unit] if S.tunnel_unit else [])
    )
    listener_snapshot = run_cmd(["ss", "-ltn"])
    # Share host snapshots, then collect independent pools alongside the remaining host probes.
    with ThreadPoolExecutor(max_workers=3) as workers:
        pools = [
            (
                cfg,
                workers.submit(
                    get_pool_status,
                    cfg,
                    context=context,
                    _for_cache=_for_cache,
                    listener_snapshot=listener_snapshot,
                    key_meta=key_meta,
                    key_pending=cfg["id"] in held,
                    unit_snapshot=unit_snapshot,
                ),
            )
            for cfg in CLIPROXY_STACKS
        ]
        network = get_network_summary()
        tcp = get_tcp_connection_summary()
        failed_units = get_failed_units()
        risks = get_recent_risk_summary(failed_units=failed_units)
        infrastructure = build_infrastructure(
            listener_snapshot=listener_snapshot, unit_snapshot=unit_snapshot
        )
        stacks = []
        for cfg, task in pools:
            try:
                stacks.append(task.result()[0])
            except Exception as exc:
                # Keep directory order and never publish a placeholder as a valid pool snapshot.
                stacks.append(
                    {
                        "id": cfg["id"],
                        "name": cfg["name"],
                        "publicSlug": cfg["publicSlug"],
                        "ok": False,
                        "unavailable": True,
                        "poolStatus": "unknown",
                        "statusText": "状态暂不可用",
                        "checks": [
                            make_check(
                                "collection",
                                "状态采集",
                                False,
                                f"未能读取本池状态（{type(exc).__name__}），下次同步时重试。",
                            )
                        ],
                    }
                )
    services = build_service_summary(stacks, infrastructure, failed_units=failed_units)
    alerts = build_alerts(stacks, infrastructure)
    system_payload = {
        "memory": mem,
        "disk": disk_info,
        "inodes": inodes,
        "swap": swap,
        "cpu": cpu,
        "network": network,
        "tcp": tcp,
        "services": services,
        "risks": risks,
        "maintenance": get_maintenance_status(),
        "repair": snapshot_action_state(),
    }
    alerts.extend(build_system_alerts(system_payload))
    bad_count = sum(1 for a in alerts if a["severity"] == "bad")
    warn_count = sum(1 for a in alerts if a["severity"] == "warn")
    entity_count = len(stacks) + len(infrastructure)
    ok_count = sum(1 for s in stacks if s["ok"]) + sum(1 for i in infrastructure if i["ok"])

    payload = {
        "ok": True,
        "uiRevision": UI_REVISION,
        "generatedAt": now,
        "snapshotId": secrets.token_hex(12),
        "cached": False,
        "host": {
            "ip": (system_payload.get("network") or {}).get("egressSource") or "",
            "hostname": socket.gethostname(),
            "uptimeSeconds": get_uptime_seconds(),
            "loadavg": [round(x, 2) for x in loadavg],
        },
        "system": system_payload,
        "summary": {
            "entityCount": entity_count,
            "serviceCount": entity_count,
            "okCount": ok_count,
            "badCount": bad_count,
            "warnCount": warn_count,
            "stackCount": len(stacks),
        },
        "cliproxyStacks": stacks,
        "archivedStacks": [],
        "alerts": alerts,
        "actions": [
            {
                "key": key,
                "title": spec["title"],
                "scope": spec.get("scope"),
                "kind": spec.get("kind"),
                "confirm": spec.get("confirm", ""),
            }
            for key, spec in ACTION_DEFS.items()
        ],
    }

    ops_runtime.observe_alerts(alerts, sources=alert_sources(stacks))
    for alert in alerts:
        alert.pop("poolRef", None)
    payload["operations"] = operations_snapshot(meta=key_meta, meta_error=meta_error)
    return payload


def public_usage_window(value, hours, available=True):
    """Expose only counters needed by public usage; unreadable is never zero."""
    unknown = {
        "hours": hours,
        "available": False,
        "requests": None,
        "totalTokens": None,
        "money": billing_usage.unknown(),
    }
    if not available or not isinstance(value, dict) or value.get("available") is False:
        return unknown
    counters = {}
    for key in ("requests", "totalTokens"):
        counter = value.get(key)
        if type(counter) is int and counter >= 0:
            counters[key] = counter
        elif (
            type(counter) is float
            and math.isfinite(counter)
            and counter >= 0
            and counter.is_integer()
        ):
            counters[key] = int(counter)
        else:
            return unknown
    return {
        "hours": hours,
        "available": True,
        **counters,
        "money": money_usage.project(value.get("money")),
    }


def public_billing_coverage(value):
    """Only a normalized start time and window flags may leave the ledger reader."""
    value = value if isinstance(value, dict) else {}
    started = value.get("startedAt")
    try:
        if not isinstance(started, str) or len(started) > 64:
            raise ValueError("invalid start time")
        stamp = datetime.fromisoformat(started.replace("Z", "+00:00"))
        if stamp.tzinfo is None:
            raise ValueError("start time requires timezone")
        started = stamp.isoformat()
    except (ValueError, TypeError):
        started = None
    return {
        "startedAt": started,
        "fullWindow24h": started is not None and value.get("fullWindow24h") is True,
        "fullWindow72h": started is not None and value.get("fullWindow72h") is True,
    }


def public_usage_rankings(value, public_slug, available, *, limits=None):
    from .projection import rankings

    return rankings(value, available, PUBLIC, public_usage_window, limits=limits)


def published_quota(quota, minimum=None):
    if not PUBLIC.weekly:
        return {"available": False}
    return weekly_estimate(quota, PUBLIC.minimum if minimum is None else minimum)


def publication_options():
    return publication.options(
        statistics=True,
        models=PUBLIC.models,
        ranking=PUBLIC.ranking,
        aliases=PUBLIC.aliases,
        weekly=PUBLIC.weekly,
        limits=F.billing,
    )


def published_pool(cfg):
    return PUBLIC.includes(cfg["slug"]) and PUBLICATIONS.get(ops_runtime.pool_ref(cfg)).enabled


def public_pool_status(cfg, quota):
    with STATUS_LOCK:
        saved = POOL_MODEL_SIGNALS.get(cfg["id"])
    signal = "unknown"
    if saved is not None:
        reference, stamp, previous = saved
        if reference == ops_runtime.pool_ref(cfg) and 0 <= time.monotonic() - stamp <= 120:
            signal = previous
    return pool_status(signal, quota or {})


def public_stack_status(stack, *, limits=None, minimum=None):
    from .projection import publishable_label

    cfg = stack_by_id(stack.get("id"))
    if cfg is None:
        raise ValueError("unknown public pool")
    public_slug = cfg.get("code", cfg["slug"])
    key_usage = stack.get("keyUsage")
    key_usage = key_usage if isinstance(key_usage, dict) else {}
    available = key_usage.get("available") is True
    models_available = PUBLIC.models and available and key_usage.get("modelsAvailable") is True
    models = []
    if models_available and isinstance(key_usage.get("modelUsage"), list):
        for model in key_usage["modelUsage"]:
            if not isinstance(model, dict) or not (
                model.get("model") is None or publishable_label(model.get("model"), 128)
            ):
                continue
            model_available = model.get("available") is True
            models.append(
                {
                    "model": model.get("model"),
                    "label": model.get("model") or "未记录模型",
                    "available": model_available,
                    "usage24h": public_usage_window(model.get("usage24h"), 24, model_available),
                    "usage72h": public_usage_window(model.get("usage72h"), 72, model_available),
                    **public_usage_rankings(model, cfg["slug"], model_available, limits=limits),
                    "billingCoverage": public_billing_coverage(model.get("billingCoverage")),
                }
            )
    return {
        "id": public_slug,
        "name": cfg["name"],
        "publicSlug": public_slug,
        "publicPath": cfg["publicPath"],
        "usageSummary": {
            "available": available,
            "modelsAvailable": models_available,
            "usage24h": public_usage_window(key_usage.get("usage24h"), 24, available),
            "usage72h": public_usage_window(key_usage.get("usage72h"), 72, available),
        },
        **public_usage_rankings(key_usage, cfg["slug"], available, limits=limits),
        "modelUsage": models,
        "billingCoverage": public_billing_coverage(key_usage.get("billingCoverage")),
        "poolStatus": public_pool_status(cfg, stack.get("quotaSummary")),
        "weeklyQuota": published_quota(stack.get("quotaSummary"), minimum),
    }


def public_pool_directory():
    return {
        "ok": True,
        "public": True,
        "uiRevision": PUBLIC_UI,
        "generatedAt": int(time.time()),
        "pools": [
            dict(
                id=cfg.get("code", cfg["slug"]),
                name=cfg["name"],
                publicSlug=cfg.get("code", cfg["slug"]),
                publicPath=cfg["publicPath"],
            )
            for cfg in CLIPROXY_STACKS
            if published_pool(cfg)
        ],
    }


def _public_pool(pool_slug, directory=None):
    if directory is None:
        directory = CLIPROXY_STACKS
    pool = next((item for item in directory if item.get("code", item["slug"]) == pool_slug), None)
    if pool is None or not published_pool(pool):
        raise ValueError("unknown public pool")
    return pool


def build_public_status_payload(pool_slug=None):
    if pool_slug is None:
        return public_pool_directory()
    cfg = _public_pool(pool_slug)
    scope = ops_runtime.pool_ref(cfg)
    page = PUBLICATIONS.get(scope)
    context = get_status_collection(pool=cfg["id"])
    usage = get_pool_usage(cfg, context)
    limits = None
    if page.limits and F.billing and PUBLIC.ranking:
        with STATUS_LOCK:
            cached = PUBLIC_LIMITS.get(cfg["id"])
        if (
            cached
            and cached[:2] == (scope, page.revision)
            and 0 <= time.monotonic() - cached[2] <= 120
        ):
            limits = cached[3]
    minimum = PUBLIC.minimum
    if page.legacy and not CONFIG.public_minimum_explicit:
        minimum = max(3, minimum)
    stack = public_stack_status({"id": cfg["id"], **usage}, limits=limits, minimum=minimum)
    stack = publication.project_stack(
        stack, page.fields & publication_options(), PUBLIC.weekly, minimum
    )
    # A slow ledger read can overlap a rename, retirement or suspension.
    # Never redirect the previous public code to a new listing.
    if (
        stack["publicSlug"] != pool_slug
        or _public_pool(pool_slug) != cfg
        or page != PUBLICATIONS.get(scope)
    ):
        raise ValueError("unknown public pool")
    return {
        "ok": True,
        "public": True,
        "uiRevision": PUBLIC_UI,
        "generatedAt": context["generatedAt"],
        "stacks": [stack],
    }


def pool_fields(value, names):
    """Copy declared business scalars only; nested objects need their own schema."""
    if not isinstance(value, dict):
        return {}
    return {
        key: value[key]
        for key in names
        if key in value and (value[key] is None or isinstance(value[key], (str, int, float, bool)))
    }


def pool_rows(value):
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def pool_strings(value):
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def pool_operation_status(value):
    return (
        value
        if value
        in (
            "queued",
            "running",
            "succeeded",
            "failed",
            "interrupted",
            "reconcile_required",
            "conflict",
        )
        else "unknown"
    )


def pool_diagnostic_metadata(value, cfg):
    if not isinstance(value, dict) or not cfg:
        return {}
    if (
        str(value.get("pool")) != str(cfg["id"])
        or value.get("version", value.get("contractVersion")) != 1
        or value.get("scope") != "server-pool-loopback"
        or value.get("clientEndToEnd", value.get("userWgEndToEnd")) is not False
    ):
        return {}
    model = value.get("model")
    if (
        not isinstance(model, str)
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}", model)
        or model.casefold().startswith("sk-")
    ):
        return {}
    key_id = value.get("keyId")
    if key_id is not None and (
        not isinstance(key_id, str) or not re.fullmatch(r"[0-9a-f]{18}", key_id)
    ):
        return {}
    result = {
        "contractVersion": 1,
        "pool": cfg["id"],
        "model": model,
        "keyId": key_id,
        "scope": "server-pool-loopback",
        "clientEndToEnd": False,
    }
    if value.get("keySelection") == "first-configured-pool-key":
        result["keySelection"] = "first-configured-pool-key"
    for field, allowed in (
        ("protocol", ("models", "responses")),
        ("transport", ("json", "sse")),
        ("reasoningEffort", ("low",)),
    ):
        if value.get(field) in allowed:
            result[field] = value[field]
    for field in ("catalogModelPresent", "generationAttempted", "validateOutputs"):
        if type(value.get(field)) is bool:
            result[field] = value[field]
    for field in ("plannedGenerationChecks", "generationChecksAttempted"):
        if type(value.get(field)) is int and 0 <= value[field] <= 3:
            result[field] = value[field]
    return result


def pool_diagnostic_steps(steps, cfg=None):
    labels = {"模型目录", "Responses · low", "流式 Responses · low", "工具调用 · low"}
    reasons = {
        "model_not_advertised": "本次目录未收录目标模型，生成项目未实测",
        "catalog_request_failed": "模型目录检查未通过，生成项目未实测",
        "no_api_key": "没有本池可用 Key，未实测",
        "deadline_exhausted": "本次检查时间预算已用尽，未实测",
        "model_advertised": "目录已收录目标模型；不代表生成成功",
        "completed": "本次本池服务器请求通过",
        "unexpected_response": "返回内容未满足本项检查条件",
        "request_error": "本项服务器请求未通过",
    }
    result = []
    for item in pool_rows(steps):
        status = (
            "skipped"
            if item.get("status") == "skipped"
            else pool_operation_status(item.get("status"))
        )
        reason = item.get("reason")
        detail = reasons.get(reason)
        if reason == "http_error":
            match = re.fullmatch(r"HTTP ([1-5][0-9]{2})", str(item.get("detail") or ""))
            detail = "HTTP " + match[1] if match else "本项服务器请求未通过"
        if detail is None:
            detail = {
                "succeeded": "通过",
                "running": "检查中",
                "queued": "等待检查",
                "failed": "本项检查未通过",
                "interrupted": "检查已中断",
                "skipped": "未实测",
            }.get(status, "等待结果")
        projected = {
            "label": item.get("label") if item.get("label") in labels else "接口检查",
            "status": status,
            "detail": detail,
        }
        projected.update(pool_diagnostic_metadata(item, cfg))
        if reason in reasons or reason == "http_error":
            projected["reason"] = reason
        result.append(projected)
    return result


def pool_usage_window(value):
    result = pool_fields(
        value,
        (
            "hours",
            "available",
            "requests",
            "successes",
            "failures",
            "totalTokens",
            "totalTokensText",
            "successRate",
        ),
    )
    result["money"] = (
        money_usage.project(value.get("money"))
        if isinstance(value, dict) and value.get("available") is not False
        else billing_usage.unknown()
    )
    return result


def can_issue_from_template(cfg, meta):
    return bool(
        F.keys
        and F.billing
        and F.billing_sync
        and not pending_key_write(meta, cfg["id"])
        and issuance.bounded(key_issuance.template(cfg, meta)["template"])
    )


def pool_key_row(value, *, summary=False):
    result = pool_fields(
        value,
        ("keyId", "label", "displayKey", "active", "deleted")
        if summary
        else (
            "id",
            "keyId",
            "label",
            "note",
            "createdAt",
            "displayKey",
            "memberId",
            "alias",
            "fullname",
            "memberVersion",
            "unlinked",
            "maskedKey",
            "active",
            "deleted",
            "lastSeen",
            "sharePct24h",
            "sharePct72h",
        ),
    )
    for key in ("usage24h", "usage72h"):
        if key in value:
            # The short form has its own scalar allowlist. Never fall back to
            # the unprojected row if a price is partial or cannot be verified.
            ranking = recorded_ranking(value[key]) if summary else None
            result[key] = ranking or pool_usage_window(value[key])
    return result


def pool_key_usage(value, include_models=True, *, summary=False):
    value = value if isinstance(value, dict) else {}
    result = pool_fields(
        value,
        (
            "ok",
            "available",
            "keysAvailable",
            "byMember",
            "hiddenHistoryCount",
            "totalItems",
            "activeItems",
            "historyItems",
            "hasMore",
            "usageScope",
            "maxTokens24h",
            "maxTokens72h",
            "modelsAvailable",
            "model",
            "label",
            "moneySource",
            "moneySourceLabel",
        ),
    )
    result["windowHours"] = [24, 72]
    result["billingCoverage"] = public_billing_coverage(value.get("billingCoverage"))
    result["windowCutoffs"] = pool_fields(value.get("windowCutoffs"), ("24h", "72h"))
    for key in ("usage24h", "usage72h", "activeUsage24h", "activeUsage72h"):
        if key in value:
            result[key] = pool_usage_window(value[key])
    # Period orderings reference the same rows. Share only within this group
    # and this response, after applying the pool field allowlist.
    projected = {}
    for key in ("items", "items24h", "items72h"):
        if key != "items" and value.get(key) is value.get("items"):
            result[key] = result["items"]
            continue
        rows = []
        for item in pool_rows(value.get(key)):
            token = id(item)
            if token not in projected:
                projected[token] = pool_key_row(item, summary=summary and not include_models)
            rows.append(projected[token])
        result[key] = rows
    if include_models:
        if "modelIdle" in value:
            result["modelIdle"] = model_idle()
        result["modelUsage"] = [
            pool_key_usage(item, False, summary=summary)
            for item in pool_rows(value.get("modelUsage"))
        ]
    result["aggregationNote"] = "请求、Token 与金额均来自 Billing 同一时间窗口；不重新定价。"
    return result


def pool_quota_window(value):
    if not isinstance(value, dict):
        return None
    return pool_fields(
        value,
        (
            "key",
            "label",
            "plan",
            "planLabel",
            "windowSeconds",
            "resetAt",
            "resetAtText",
            "cachedOnly",
            "resetAfterSeconds",
            "sampleCount",
            "accountCount",
            "remainingPct",
            "reportedRemainingPct",
            "usedPct",
            "limitReached",
            "allowed",
        ),
    )


def pool_quota_refresh(value, cfg):
    value = value if isinstance(value, dict) else {}
    result = {
        **pool_fields(
            value,
            (
                "enabled",
                "refreshing",
                "startedAt",
                "lastAttemptAt",
                "lastSuccessAt",
                "lastFinishedAt",
                "lastDurationSec",
                "failureCount",
                "lastFullRefreshAt",
                "nextRefreshAt",
                "intervalSec",
                "staleAfterSec",
            ),
        ),
        "pool": cfg["id"],
        "poolName": cfg["name"],
        "lastError": "额度刷新未完成，请稍后重试。" if value.get("lastError") else None,
    }
    if value.get("lastTrigger") in ("auto", "quota-header", "manual", "scheduler"):
        result["lastTrigger"] = value["lastTrigger"]
    if isinstance(value.get("lastResult"), dict):
        result["lastResult"] = pool_fields(
            value["lastResult"],
            (
                "accountCount",
                "accepted",
                "duplicate",
                "rejected",
                "completed",
                "failed",
                "pending",
                "cachedAccounts",
                "available",
                "ok",
                "oldestRefresh",
                "refreshedAccounts",
            ),
        )
    return result


def pool_quota_summary(value, cfg):
    value = value if isinstance(value, dict) else {}
    result = pool_fields(
        value,
        (
            "ok",
            "sourceAvailable",
            "available",
            "codexAccounts",
            "cachedAccounts",
            "missingAccounts",
            "pausedAccounts",
            "resetUnavailable",
            "oldestRefresh",
        ),
    )
    result["windows"] = [pool_quota_window(item) for item in pool_rows(value.get("windows"))]
    result["plans"] = [
        pool_fields(item, ("plan", "label", "count")) for item in pool_rows(value.get("plans"))
    ]
    accounts = []
    for item in pool_rows(value.get("accounts")):
        account = pool_fields(
            item,
            (
                "label",
                "plan",
                "planLabel",
                "cached",
                "status",
                "refreshedAt",
                "refreshedAtText",
                "resetCredits",
                "resetRef",
                "nativeOnly",
                "capacityStatus",
                "autoPaused",
            ),
        )
        account["windows"] = [pool_quota_window(row) for row in pool_rows(item.get("windows"))]
        account.update(
            primary=pool_quota_window(item.get("primary")),
            secondary=pool_quota_window(item.get("secondary")),
        )
        accounts.append(account)
    result["accounts"] = accounts
    result["capacity"] = pool_fields(
        value.get("capacity"),
        (
            "available",
            "estimated",
            "totalAccounts",
            "readyAccounts",
            "limitedAccounts",
            "staleAccounts",
            "unknownAccounts",
            "nextResetAt",
            "status",
        ),
    )
    result["capacity"]["note"] = "根据最近额度与账号限制估计，实际请求仍受上游状态影响。"
    result["freshness"] = pool_fields(
        value.get("freshness"), ("status", "label", "ok", "updatedAt", "ageSec", "staleAfterSec")
    )
    result["refresh"] = pool_quota_refresh(value.get("refresh"), cfg)
    result["weeklyEstimate"] = weekly_estimate(result)
    return result


def pool_business_stack(value, cfg, *, summary=False):
    status = value.get("poolStatus")
    if status not in ("online", "abnormal", "empty", "limited", "estimated"):
        status = "unknown"
    result = {
        **pool_fields(
            value, ("userNetworkReady", "apiKeyCount", "apiKeysAvailable", "emptyPool", "ok")
        ),
        "id": cfg["id"],
        "name": cfg["name"],
        "publicSlug": cfg["slug"],
        "apiExternalUrl": cfg["apiExternalUrl"],
        "publicPath": cfg["publicPath"],
        "role": cfg["name"] + " 号池",
        "summary": "模型接口、账号额度与使用量",
        "poolStatus": status,
        "statusText": (
            "额度耗尽，等待恢复"
            if value.get("quotaWaiting")
            else "正常（空池）"
            if value.get("emptyPool")
            else "正常"
        )
        if value.get("ok")
        else "异常",
        "actions": [],
    }
    models = value.get("models") or {}
    result["models"] = {
        **pool_fields(models, ("ok", "code", "count", "validList", "expectedEmpty")),
        "ids": pool_strings(models.get("ids")),
    }
    result["api"] = pool_fields(value.get("api"), ("ok", "code", "count"))
    counts = value.get("configCounts") or {}
    result["configCounts"] = {
        **pool_fields(counts, ("ok", "providers", "upstreamEntries", "configuredModels")),
        "items": [
            {
                **pool_fields(item, ("name", "type", "entries")),
                "models": pool_strings(item.get("models")),
            }
            for item in pool_rows(counts.get("items"))
        ],
    }
    result["identitySummary"] = pool_fields(
        value.get("identitySummary"),
        (
            "ok",
            "enabled",
            "usedEnabled",
            "notDeleted",
            "codexEnabled",
            "openaiCompatEnabled",
            "oauthEnabled",
        ),
    )
    if type(value.get("writePending")) is bool:
        result["writePending"] = value["writePending"]
    revision = value.get("retainedRevision")
    if isinstance(revision, str) and re.fullmatch("[0-9a-f]{64}", revision):
        result["retainedRevision"] = revision
    result["keyDirectory"] = [pool_key_row(item) for item in pool_rows(value.get("keyDirectory"))]
    result["keyUsage"] = pool_key_usage(value.get("keyUsage"), summary=summary)
    result["quotaSummary"] = pool_quota_summary(value.get("quotaSummary"), cfg)
    result["quotaGuard"] = pool_fields(value.get("quotaGuard"), ("enabled", "paused", "version"))
    result["httpHealth"] = pool_fields(
        value.get("httpHealth"),
        ("available", "sampleSize", "clientErrors", "serverErrors", "cancelled"),
    )
    recent = value.get("recentHealth") or {}
    result["recentHealth"] = {
        **pool_fields(
            recent,
            (
                "available",
                "windowMinutes",
                "sampleLimit",
                "sampleSize",
                "truncated",
                "timeUnverified",
                "errorEvents",
                "status",
            ),
        ),
        "categories": [
            pool_fields(item, ("key", "label", "count"))
            for item in pool_rows(recent.get("categories"))
        ],
        "lastError": pool_fields(recent.get("lastError"), ("category", "label", "at")),
        "note": "上游错误事件可能包含重试，不等同于最终用户请求失败率。",
    }
    compatibility = value.get("modelCompatibility") or {}
    result["modelCompatibility"] = {
        **pool_fields(
            compatibility, ("model", "advertised", "historyAvailable", "lastCheckedAt", "jobId")
        ),
        "reasoningLevels": [],
        "reasoningSource": "检查范围为服务器本池接口；用户 HTTPS 端到端访问需单独验证。目录确认模型收录，人工生成仅实测 low。",
        "scope": "server-pool-loopback",
        "clientEndToEnd": False,
        "historyScopeVerified": compatibility.get("historyScopeVerified") is True,
        "legacyHistoryAvailable": compatibility.get("legacyHistoryAvailable") is True,
        "diagnosticContract": pool_diagnostic_metadata(
            compatibility.get("diagnosticContract"), cfg
        ),
        "checks": pool_diagnostic_steps(compatibility.get("checks"), cfg),
    }
    return result


def pool_limit_row(value):
    result = {
        field: value.get(field) if isinstance(value.get(field), str) else None
        for field in ("keyId", "label", "maskedKey", "version")
    }
    limit = value.get("concurrencyLimit")
    result["concurrencyLimit"] = limit if valid_concurrency(limit) else None
    result["state"] = (
        value.get("state")
        if value.get("state")
        in ("unlimited", "active", "exhausted", "unavailable", "unmanaged", "syncing")
        else "unavailable"
    )
    policy = value.get("policy") if isinstance(value.get("policy"), dict) else {}
    period = policy.get("period")
    result["policy"] = {
        "enabled": policy.get("enabled") if type(policy.get("enabled")) is bool else None,
        "amount": None,
        "period": period if isinstance(period, str) and period in KEY_LIMIT_PERIODS else None,
    }
    if result["policy"]["enabled"] and budget_cycle.valid(policy.get("cycleAnchor")):
        result["policy"]["cycleAnchor"] = policy["cycleAnchor"]
    try:
        if policy.get("amount") is not None:
            result["policy"]["amount"] = limit_amount(policy["amount"], True)
    except ValueError:
        pass
    usage = value.get("usage") if isinstance(value.get("usage"), dict) else {}
    result["usage"] = {"used": None, "remaining": None, "periodStart": None, "periodEnd": None}
    for field in ("used", "remaining"):
        try:
            if usage.get(field) is not None:
                result["usage"][field] = limit_amount(usage[field])
        except ValueError:
            pass
    for field in ("periodStart", "periodEnd"):
        try:
            result["usage"][field] = limit_timestamp(usage.get(field))
        except ValueError:
            pass
    return result


def _action_time():
    from zoneinfo import ZoneInfo

    zone = updates.display_zone(CONFIG)
    return datetime.now(ZoneInfo(zone)).strftime("%Y-%m-%d %H:%M:%S %z")


def run_action(action_key):
    from .maintenance import allowed

    with ACTION_LOCK:
        spec = ACTION_DEFS.get(action_key)
        if not spec or ACTION_STATE["running"]:
            return False
        ACTION_STATE.update(
            {
                "running": True,
                "name": action_key,
                "title": spec["title"],
                "startedAt": int(time.time()),
                "finishedAt": None,
                "code": None,
                "ok": None,
                "log": f"[{_action_time()}] 开始执行：{spec['title']}\n$ {' '.join(spec['cmd'])}\n",
            }
        )
    emit_event(
        "service_action",
        spec.get("scope"),
        "running",
        {"title": spec["title"], "detail": "已接受动作，等待维护锁并执行：" + action_key},
    )

    actor = request_actor.get()

    def finish(ok, code, output):
        finished = int(time.time())
        with ACTION_LOCK:
            ACTION_STATE["running"] = False
            ACTION_STATE["finishedAt"] = finished
            ACTION_STATE["code"] = code
            ACTION_STATE["ok"] = ok
            ACTION_STATE["log"] += output.strip() or "(无输出)"
            ACTION_STATE["log"] += f"\n\n[{_action_time()}] 执行结束。"
            ACTION_HISTORY.append(
                {
                    "name": action_key,
                    "title": spec["title"],
                    "startedAt": ACTION_STATE["startedAt"],
                    "finishedAt": finished,
                    "ok": ok,
                    "code": code,
                }
            )
            del ACTION_HISTORY[:-8]
        invalidate_status_cache()
        emit_event(
            "service_action",
            spec.get("scope"),
            "succeeded" if ok else "failed",
            {"title": spec["title"], "detail": "{}；退出码 {}".format(action_key, code)},
        )

    def worker():
        ok = False
        code = None
        output = ""
        try:
            with MUTATION_LOCK:
                if not actor or not allowed(actor):
                    output = "Action no longer authorized"
                    return
                proc = subprocess.run(
                    spec["cmd"], capture_output=True, text=True, timeout=ACTION_TIMEOUT
                )
            code = proc.returncode
            output = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
            ok = proc.returncode == 0
        except Exception as e:
            output = f"ERROR: {type(e).__name__}\n"
        finally:
            finish(ok, code, output)

    try:
        threading.Thread(target=worker, daemon=True).start()
    except (RuntimeError, OSError) as exc:
        finish(False, None, "Action worker unavailable")
        raise RuntimeError("action worker unavailable") from exc
    return True


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def _require_management_origin(self):
        if self._same_site():
            return True
        self._send(403, {"ok": False, "error": "verified HTTPS origin required"})
        return False

    def _read_json_body(self, *, max_bytes=MAX_POST_BYTES):
        # The proxy proof and verified Access identity are checked before dispatch.
        # Reject ambiguous framing before decoding a bounded body.
        if not self._require_management_origin():
            return None
        if self.headers.get_content_type() != "application/json":
            self._send(415, {"ok": False, "error": "application/json required"})
            return None
        lengths = self.headers.get_all("Content-Length", [])
        if (
            self.headers.get("Transfer-Encoding")
            or len(lengths) != 1
            or not re.fullmatch(r"[0-9]+", lengths[0])
        ):
            self._send(400, {"ok": False, "error": "one valid Content-Length required"})
            return None
        if len(lengths[0]) > 8:
            self._send(413, {"ok": False, "error": "request body too large"})
            return None
        length = int(lengths[0])
        if length > max_bytes:
            self._send(413, {"ok": False, "error": "request body too large"})
            return None
        try:
            self._body_started = True
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise ValueError("incomplete request body")
            data = json.loads(raw.decode("utf-8"), object_pairs_hook=peer_policy.unique_object)
            if not isinstance(data, dict):
                raise ValueError("JSON object required")
            for key in (
                "pool",
                "identity",
                "note",
                "keyId",
                "action",
                "requestId",
                "memberMode",
                "memberId",
                "alias",
                "fullname",
            ):
                if data.get(key) is not None and not isinstance(data[key], str):
                    raise ValueError(f"{key} must be a string")
        except (ValueError, UnicodeError, RecursionError, TimeoutError):
            self._send(400, {"ok": False, "error": "invalid JSON request"})
            return None
        # Access can expire or be revoked while a client is sending its request.
        if (
            getattr(self, "_response_scope", None) == "global"
            and self._access_role() != "full-admin"
        ):
            self._send(403, {"ok": False, "error": "global administrator required"})
            return None
        return data

    def do_GET(self):
        parsed = urlparse(self.path)
        if (
            parsed.path.startswith("/ops-api/") or parsed.path in ("/status", "/keys")
        ) and self._access_role() != "full-admin":
            self._send(403, {"ok": False, "error": "full administrator access required"})
            return
        if (
            parsed.path.startswith("/ops-api/") or parsed.path in ("/status", "/keys")
        ) and not self._require_management_origin():
            return
        clean_path = parsed.path.rstrip("/")
        if clean_path == "" or parsed.path == "/healthz":
            payload = {"ok": True, "service": "cpa-deck-managed"}
            if self.path == "/healthz" and self.headers.get_all("Host", []) == [
                f"127.0.0.1:{PORT}"
            ]:
                payload["version"] = __version__
            self._send(200, payload)
            return
        if parsed.path in ("/status", "/ops-api/status"):
            self._send_status(parsed, build_status_payload)
            return
        if parsed.path == "/ops-api/latency":
            self._send_latency(parsed)
            return
        if parsed.path == "/ops-api/keys/limits":
            values = parse_qs(parsed.query or "", keep_blank_values=True).get("pool", [])
            try:
                limits = self._review_limits(values[0] if len(values) == 1 else None)
            except ValueError:
                self._send(400, {"ok": False, "error": "one current pool required"})
                return
            self._send(200, limits)
            return
        if parsed.path in ("/ops-public-api/status", "/ops-public-api/pools"):
            directory = CLIPROXY_STACKS
            self._send(200, public_pool_directory(), public_directory=directory)
            return
        public_match = re.fullmatch(r"/ops-public-api/([a-z][a-z0-9]{1,19})/status", parsed.path)
        if public_match:
            directory = CLIPROXY_STACKS
            try:
                notice_pool = _public_pool(public_match.group(1), directory)
                self._published_page = PUBLICATIONS.get(ops_runtime.pool_ref(notice_pool))
                payload = build_public_status_payload(public_match.group(1))
            except ValueError:
                self._send(404, {"ok": False, "error": "unknown public pool"})
            except RuntimeError:
                self._send(503, {"ok": False, "error": "pool status unavailable"})
            else:
                self._send(
                    200,
                    payload,
                    compact=parse_qs(parsed.query).get("compact") == ["1"],
                    public_directory=directory,
                    notice_pool=notice_pool,
                    is_status=True,
                )
            return
        if parsed.path in ("/keys", "/ops-api/keys"):
            qs = parse_qs(parsed.query or "")
            pool = (qs.get("pool") or [""])[0]
            cfg = stack_by_id(pool)
            if not cfg:
                self._send(404, {"ok": False, "error": "unknown pool"})
                return
            try:
                meta = load_key_meta(strict=True)
                view = qs.get("view")
                native = read_api_keys(cfg["configPath"])
                directory = view == ["directory"]
                result = {
                    "ok": True,
                    "pool": cfg["id"],
                    "poolName": cfg["name"],
                    "writePending": pending_key_write(meta, cfg["id"]),
                    **key_issuance.versions(cfg, meta, native),
                    "members": member_directory(cfg["id"], meta=meta),
                    "canIssueFromTemplate": can_issue_from_template(cfg, meta),
                }
                if directory:
                    result["view"] = "directory"
                if view != ["members"]:
                    result["keys"] = key_directory_for_stack(cfg, api_keys=native, meta=meta)
                    mark_linkable_keys(result, meta)
            except Exception as exc:
                self._send(
                    503,
                    {"ok": False, "error": "Key 数据暂不可读取", "errorClass": type(exc).__name__},
                )
                return
            self._send(200, result)
            return
        if parsed.path == "/ops-api/operations":
            self._send(200, {"ok": True, **operations_snapshot()})
            return
        self._send(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        parsed = urlparse(self.path)
        role = self._access_role()
        if role != "full-admin":
            self._send(403, {"ok": False, "error": "administrator access required"})
            return
        data = self._read_json_body()
        if data is None:
            return
        if parsed.path == "/ops-api/keys/limits":
            if not self._limit_fields(data):
                self._send(
                    400,
                    {"ok": False, "error": "unexpected quota fields", "operationStatus": "failed"},
                )
                return
            try:
                result = self._apply_limit(data, data["pool"])
            except KeyOperationError as exc:
                self._send(exc.http_status, exc.payload())
            except ValueError:
                self._send(
                    400,
                    {
                        "ok": False,
                        "error": "金额、周期、并发数或 Key 标识不正确。",
                        "operationStatus": "failed",
                    },
                )
            except Exception:
                self._send(
                    503,
                    {
                        "ok": False,
                        "error": "使用限制暂不可用，请刷新后核对。",
                        "operationStatus": "failed",
                    },
                )
            else:
                self._send(200, result)
            return
        if parsed.path == "/ops-api/diagnostics":
            cfg = stack_by_id(data.get("pool"))
            if not cfg:
                self._send(400, {"ok": False, "error": "unknown or archived pool"})
                return
            try:
                request_id = normalize_request_id(data.get("requestId"))
                job = ops_runtime.submit_diagnostic(cfg, request_id, read_api_keys)
            except ValueError as exc:
                self._send(400, {"ok": False, "error": str(exc)})
                return
            self._send(200 if job.get("startFailed") else 202, {"ok": True, "job": job})
            return
        if parsed.path in ("/quota/refresh", "/ops-api/quota/refresh"):
            cfg = stack_by_id(data.get("pool"))
            if not cfg:
                self._send(400, {"ok": False, "error": "unknown pool"})
                return
            if not QUOTA_REFRESH_ENABLED:
                self._send(
                    503,
                    {
                        "ok": False,
                        "error": "quota refresh disabled",
                        "refresh": snapshot_quota_refresh_state(cfg["id"]),
                    },
                )
                return
            started, state = start_quota_refresh(cfg, trigger="manual")
            if not started:
                busy = state.get("refreshing")
                self._send(
                    409 if busy else 503,
                    {
                        "ok": False,
                        "refresh": state,
                        "error": "quota refresh already running"
                        if busy
                        else "额度刷新启动失败，将自动重试",
                    },
                )
                return
            self._send(
                200,
                {
                    "ok": True,
                    "started": True,
                    "pool": cfg["id"],
                    "poolName": cfg["name"],
                    "refresh": state,
                },
            )
            return
        if parsed.path in ("/action", "/ops-api/action"):
            action = data.get("action")
            if not isinstance(action, str) or action not in ACTION_DEFS:
                self._send(400, {"ok": False, "error": "unknown action"})
                return
            try:
                started = run_action(action)
            except RuntimeError:
                self._send(
                    503,
                    {
                        "ok": False,
                        "error": "action worker unavailable",
                        "repair": snapshot_action_state(),
                    },
                )
                return
            if not started:
                self._send(
                    409,
                    {
                        "ok": False,
                        "error": "action already running",
                        "repair": snapshot_action_state(),
                    },
                )
                return
            self._send(200, {"ok": True, "started": True, "repair": snapshot_action_state()})
            return
        if parsed.path in ("/keys/create", "/ops-api/keys/create"):
            try:
                result = create_member_api_key(data.get("pool"), data)
            except member_identity.NameConflict as e:
                self._send(
                    409,
                    dict(e.payload(), requestId=data.get("requestId"), operationStatus="failed"),
                )
                return
            except KeyOperationError as e:
                self._send(e.http_status, e.payload())
                return
            except ValueError as e:
                self._send(
                    400,
                    {
                        "ok": False,
                        "error": str(e),
                        "operationStatus": "failed",
                        "requestId": data.get("requestId"),
                    },
                )
                return
            except Exception as e:
                self._send(500, {"ok": False, "error": str(e)})
                return
            self._send(200, result)
            return
        if parsed.path in ("/keys/delete", "/ops-api/keys/delete"):
            try:
                result = delete_api_key(data.get("pool"), data.get("keyId"), data.get("requestId"))
            except KeyOperationError as e:
                self._send(e.http_status, e.payload())
                return
            except ValueError as e:
                self._send(
                    400,
                    {
                        "ok": False,
                        "error": str(e),
                        "operationStatus": "failed",
                        "requestId": data.get("requestId"),
                    },
                )
                return
            except Exception as e:
                self._send(500, {"ok": False, "error": str(e)})
                return
            self._send(200, result)
            return
        self._send(404, {"ok": False, "error": "not found"})

    def log_message(self, fmt, *args):
        return


def pool_operations_snapshot(cfg, snapshot=None, *, diagnostics=True):
    snapshot = operations_snapshot(pool=cfg["id"]) if snapshot is None else snapshot

    def belongs(row):
        if not isinstance(row, dict) or peer_policy.canonical_pool(row.get("pool")) != cfg["slug"]:
            return False
        return diagnostics or row.get("kind") not in ("diagnostic", "diagnostics")

    operations = [row for row in pool_rows(snapshot.get("keyOperations")) if belongs(row)]
    titles = {
        "key_create": "创建 Key",
        "key_rotate": "轮换 Key",
        "key_delete": "撤销 Key",
        "key_limits": "修改 Key 使用限制",
        "diagnostic": "本池接口检查",
        "quota_refresh": "本池额度刷新",
        "quota_guard": "本池账号自动启停",
    }
    events = []
    for row in pool_rows(snapshot.get("events")):
        if belongs(row):
            membership = row.get("kind") == "billing_membership" and row.get("status") in (
                "failed",
                "resolved",
            )
            if membership or (
                row.get("kind") == "alert" and row.get("status") in ("active", "resolved")
            ):
                if row.get("poolRef") and row["poolRef"] != ops_runtime.pool_ref(cfg):
                    continue
                category = "membership" if membership else row.get("category")
                if not isinstance(category, str) or category not in ops_runtime.ALERT_TITLES:
                    category = "other"
                events.append(
                    dict(
                        **pool_fields(row, ("id", "createdAt")),
                        pool=cfg["id"],
                        kind="alert",
                        status="active" if row["status"] == "failed" else row["status"],
                        category=category,
                        title=ops_runtime.ALERT_TITLES.get(category, "本池状态提醒"),
                        detail="",
                    )
                )
                continue
            events.append(
                {
                    **pool_fields(row, ("id", "createdAt")),
                    # A Key event stores the originating request ID but has no actor.
                    # Its owner gets that ID from keyOperations above.
                    **(
                        pool_fields(row, ("operationId",))
                        if row.get("kind") == "diagnostic"
                        else {}
                    ),
                    "kind": row.get("kind") if row.get("kind") in titles else "operation",
                    "pool": cfg["id"],
                    "status": pool_operation_status(row.get("status")),
                    "title": titles.get(row.get("kind"), "本池操作"),
                    "detail": (
                        "本池接口检查记录"
                        if row.get("kind") == "diagnostic"
                        else "本池 Key 操作记录"
                        if row.get("kind")
                        in ("key_create", "key_rotate", "key_delete", "key_limits")
                        else "本池操作记录"
                    ),
                }
            )
    jobs = []
    for row in pool_rows(snapshot.get("jobs")):
        if not belongs(row):
            continue
        job = pool_fields(
            row, ("id", "requestId", "createdAt", "updatedAt", "startedAt", "finishedAt")
        )
        job.update(
            pool=cfg["id"],
            kind="diagnostic" if row.get("kind") == "diagnostic" else "operation",
            status=pool_operation_status(row.get("status")),
            title=titles.get(row.get("kind"), "本池操作"),
            summary="",
        )
        if row.get("kind") == "diagnostic":
            if row.get("startFailed"):
                job["summary"] = "检查未启动，未发起模型请求，可立即重试。"
            job["steps"] = pool_diagnostic_steps(row.get("steps"), cfg)
            job["diagnosticContract"] = pool_diagnostic_metadata(row.get("diagnosticContract"), cfg)
            job["legacyDiagnosticMetadata"] = not bool(job["diagnosticContract"])
        else:
            job["steps"] = []
        jobs.append(job)
    return {
        "ok": bool(snapshot.get("ok")),
        **pool_fields(snapshot, ("updatedAt",)),
        "jobs": jobs,
        "events": events,
        "keyOperations": [
            {
                **pool_fields(row, ("requestId", "startedAt", "finishedAt")),
                "pool": cfg["id"],
                "kind": row.get("kind")
                if row.get("kind") in ("create", "delete", "limits")
                else "operation",
                "status": pool_operation_status(row.get("status")),
            }
            for row in operations
        ],
        "keyOperationsAvailable": bool(snapshot.get("keyOperationsAvailable")),
        "keyOperationsUnresolved": (
            sum(row.get("status") in ("running", "reconcile_required") for row in operations)
            if snapshot.get("keyOperationsAvailable")
            else None
        ),
        "keyOperationsHelp": "仅显示本池操作；待核对记录请联系总管理员。",
    }


def _hide_limit_history(snapshot):
    """Hide completed limit changes while keeping pending writes reconcilable."""
    for field, kind in (("events", "key_limits"), ("keyOperations", "limits")):
        if field not in snapshot:
            continue
        retained = []
        for row in snapshot[field]:
            if row.get("kind") == kind:
                if row.get("status") in ("succeeded", "failed", "conflict"):
                    continue
                # The scoped projection has already removed other actors' IDs.
                row = dict(row, kind="operation")
                if field == "events":
                    row.update(title="本池操作", detail="本池操作记录")
            retained.append(row)
        snapshot[field] = retained


def pool_stack(value, cfg, *, summary=False):
    result = pool_business_stack(value, cfg, summary=summary)
    if isinstance(value.get("serviceHistory"), dict):
        result["serviceHistory"] = incidents.for_pool(value["serviceHistory"])
    refresh = value.get("billingRefresh")
    if isinstance(refresh, dict):
        result["billingRefresh"] = {
            **pool_fields(
                refresh,
                (
                    "ok",
                    "refreshedAt",
                    "checkedAt",
                    "protected",
                    "catalogOk",
                    "currencyError",
                    "stale",
                    "sampledAt",
                    "attempt",
                    "attemptAt",
                    "source",
                    "covered",
                    "available",
                ),
            ),
            "pending": pool_strings(refresh.get("pending")),
        }
    result["managementUrl"] = cfg["managementUrl"]
    result["usagePath"] = f"/ops-pool-api/{cfg['slug']}/keeper-native/"
    result["usageUrl"] = f"https://{PORTAL_HOST}{result['usagePath']}"
    return result


def pool_response_payload(payload, code, cfg, *, member_meta=None, summary=False, diagnostics=True):
    if "pool" in payload and "requestId" in payload and "keyId" in payload:
        # Never turn a mismatch into a confirmation by rewriting the pool or
        # removing contradictory fields from the scoped reply.
        status = payload.get("operationStatus")
        rejected = status == "conflict" and any(
            key in payload for key in ("code", "replayed", "nextVersion")
        )
        invalid = status == "succeeded" and ("code" in payload or "error" in payload)
        if payload["pool"] != cfg["id"] or rejected or invalid:
            return {"ok": False, "unconfirmed": True}
    result = pool_fields(
        payload,
        (
            "ok",
            "started",
            "requestId",
            "operationStatus",
            "templateVersion",
            "configVersion",
            "replayed",
            "resetStatus",
            "loginStatus",
            "loginSession",
            "loginUrl",
            "loginUserCode",
            "loginProvider",
            "loginExpiresIn",
            "loginMaintenance",
            "resetAvailable",
            "resumed",
            "unconfirmed",
            "resetExpires",
            "resetTicket",
            "resetChoices",
            "replayed",
            "keyId",
            "identity",
            "note",
            "apiKey",
            "maskedKey",
            "deleted",
            "newRequestsRejected",
            "memberId",
            "alias",
            "fullname",
            "existingConnections",
            "generatedAt",
            "cached",
            "uiRevision",
            "baseUrl",
            "snapshotId",
            "unchanged",
        ),
    )
    result.update(
        role="pool-admin", scope={"pool": cfg["id"], "slug": cfg["slug"], "name": cfg["name"]}
    )
    if (
        code == 400
        and result.get("loginStatus") == "invalid"
        and payload.get("callbackIssue") in codex_login.CALLBACK_ISSUES
    ):
        result["callbackIssue"] = payload["callbackIssue"]
    for field in ("enabled", "passwordSet"):
        if field in payload:
            result[field] = payload[field] is True
    if payload.get("object") == "list" and isinstance(payload.get("data"), list):
        result["object"] = "list"
        result["data"] = [
            {"id": row["id"], "object": "model"}
            for row in pool_rows(payload["data"])
            if isinstance(row.get("id"), str)
        ]
    if "managementUrl" in payload:
        result["managementUrl"] = cfg["managementUrl"]
    if "pool" in payload:
        result.update(pool=cfg["id"], poolName=cfg["name"])
    if code == 200 and payload.get("pool") == cfg["id"]:
        for field in ("batchVersion", "nextVersion"):
            value = payload.get(field)
            if isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value):
                result[field] = value
    if payload.get("pool") == cfg["id"] and type(payload.get("writePending")) is bool:
        result["writePending"] = payload["writePending"]
        if type(payload.get("canIssueFromTemplate")) is bool:
            result["canIssueFromTemplate"] = payload["canIssueFromTemplate"]
    if code == 200 and payload.get("pool") == cfg["id"] and "latency" in payload:
        result["latency"] = timing.project(payload["latency"])
    if "cliproxyStacks" in payload:
        result["cliproxyStacks"] = [
            pool_stack(row, cfg, summary=summary)
            for row in pool_rows(payload["cliproxyStacks"])
            if row.get("id") == cfg["id"]
        ]
        result["summary"] = pool_fields(
            payload.get("summary"),
            ("entityCount", "serviceCount", "stackCount", "okCount", "badCount", "warnCount"),
        )
    if "alerts" in payload:
        result["alerts"] = [
            {
                "severity": row.get("severity")
                if row.get("severity") in ("bad", "warn", "ok")
                else "warn",
                "scope": cfg["name"],
                "target": cfg["id"],
                "title": ops_runtime.ALERT_TITLES.get(row.get("category"), "本池状态提醒"),
                "detail": "部分本池功能暂不可用，请联系管理员核对。",
            }
            for row in pool_rows(payload["alerts"])
            if str(row.get("target")) == cfg["id"]
        ]
    if "operations" in payload:
        result["operations"] = pool_operations_snapshot(
            cfg, payload["operations"], diagnostics=diagnostics
        )
    if any(field in payload for field in ("jobs", "events", "keyOperations")):
        result.update(pool_operations_snapshot(cfg, payload, diagnostics=diagnostics))
    if "keys" in payload:
        if payload.get("currency") == "USD" and "pluginHealth" in payload:
            health = payload.get("pluginHealth") or {}
            result.update(
                available=payload.get("available") is True,
                currency="USD",
                pluginHealth={
                    "available": health.get("available") is True,
                    "usdBudgets": health.get("usdBudgets") is True,
                },
            )
            result["keys"] = [pool_limit_row(row) for row in pool_rows(payload["keys"])]
        else:
            result["keys"] = [pool_key_row(row) for row in pool_rows(payload["keys"])]
    include_members = payload.get("_includeMembers") is True or isinstance(
        payload.get("members"), list
    )
    member = payload.get("member")
    if include_members or isinstance(member, dict):
        directory = member_directory(cfg["id"], meta=member_meta)
        if include_members:
            result["members"] = directory
        if isinstance(member, dict):
            result["member"] = next(
                (item for item in directory if item["memberId"] == member.get("memberId")), None
            )
    if isinstance(payload.get("refresh"), dict):
        result["refresh"] = pool_quota_refresh(payload["refresh"], cfg)
    if isinstance(payload.get("job"), dict):
        jobs = pool_operations_snapshot(
            cfg,
            {"ok": True, "jobs": [payload["job"]], "events": [], "keyOperations": []},
            diagnostics=diagnostics,
        )["jobs"]
        if jobs:
            result["job"] = jobs[0]
    if code == 200 and "templateVersion" in result and "template" in payload:
        result["template"] = issuance.normalize(payload["template"])
    if "operationStatus" in result and payload.get("action") in (
        "create",
        "revoke",
        "rotate",
        "budget",
        "concurrency",
    ):
        result["action"] = payload["action"]
    if code == 409 and payload.get("code") == "alias-in-use":
        result.update(member_identity.NameConflict().payload())
    elif code in (403, 409) and payload.get("code") in MEMBER_ERRORS:
        result.update(code=payload["code"], error=MEMBER_ERRORS[payload["code"]])
    elif payload.get("error"):
        result["error"] = {
            400: "输入或池范围不正确。",
            403: "仅可管理获准的本池资源。",
            404: "找不到本池功能。",
            409: "操作需要核对，请保留操作编号。",
            410: "操作对应的 Key 已失效。",
            413: "请求内容过大。",
            415: "请使用 JSON 请求。",
        }.get(code, "本池服务暂不可用，请联系总管理员核对。")
        if code == 409 and payload.get("operationStatus") == "conflict":
            if payload.get("code") == "billing-cycle" and "keyId" not in payload:
                result.update(
                    code="billing-cycle", error="美元预算需要 Billing 1.4.13 或更高版本。"
                )
            else:
                result["error"] = "内容已变化，请刷新后再操作。"
        elif code == 409 and payload.get("code") == "pool-held":
            result.update(code="pool-held", error=POOL_HELD)
    return result


def build_pool_status_payload(cfg, *, force=False, since=None, _for_http=False):
    # Do not cache a pre-write journal in a generation created while reading it.
    with STATUS_LOCK:
        generation = STATUS_CACHE["generation"]
    meta, held, error = _read_key_status()
    pending = error is not None or cfg["id"] in held
    selected, context, cached = get_pool_status(
        cfg,
        key_meta=meta,
        key_pending=pending,
        key_generation=generation,
        force=force,
        since=since,
        _for_cache=_for_http,
    )
    result = {
        "ok": True,
        "uiRevision": UI_REVISION,
        "generatedAt": context["generatedAt"],
        "cached": cached,
        "snapshotId": _pool_status_id(context, cfg, pending),
        "operations": operations_snapshot(meta=meta, meta_error=error, pool=cfg["id"]),
    }
    if selected is not None:
        if _for_http:
            selected = _http_stack(selected)
        alerts = build_alerts([selected], [])
        result.update(
            cliproxyStacks=[selected],
            alerts=alerts,
            summary={
                "entityCount": 1,
                "serviceCount": 1,
                "stackCount": 1,
                "okCount": int(bool(selected.get("ok"))),
                "badCount": sum(row.get("severity") == "bad" for row in alerts),
                "warnCount": sum(row.get("severity") == "warn" for row in alerts),
            },
        )
    # A slow probe or even a compact timeline can overlap a write. Only
    # re-read on invalidation: unrelated quota refreshes also move this counter.
    with STATUS_LOCK:
        current = STATUS_CACHE["generation"]
    if current != generation:
        if error is None and stack_by_id(cfg["id"]) == cfg and load_key_meta(strict=True) == meta:
            generation = current
        with STATUS_LOCK:
            _require_key_generation(generation, STATUS_CACHE["generation"])
    return result


BILLING_MEMBERSHIP_STATE = {}
BILLING_RECHECK_SECONDS = 600


def sync_pool_billing_membership(cfg):
    """Compare live scopes, preserving historical rows and all budget bindings."""

    api = BillingAPI().observe(active_billing(billing_request(cfg, "GET", PLUGINS)))

    def active_scopes():
        return billing_scopes(billing_key_records(cfg, api=api))

    keys = read_api_keys(cfg["configPath"])
    if not keys:
        raise RuntimeError("empty native key set requires review")
    wanted = {billing_scope(key) for key in keys}
    if active_scopes() == wanted:
        return False
    with MUTATION_LOCK:
        if stack_by_id(cfg["id"]) != cfg:
            return False

        if pending_key_write(load_key_meta(strict=True), cfg["id"]):
            raise RuntimeError("unresolved pool write")

        def verify_native():
            if set(cpa_api_keys(cfg)) != set(keys) or set(read_api_keys(cfg["configPath"])) != set(
                keys
            ):
                raise RuntimeError("native key set changed during membership sync")

        verify_native()
        billing_request(cfg, "POST", "/keys/sync", {"keys": keys, "allow_empty": False}, api=api)
        if active_scopes() != wanted:
            raise RuntimeError("billing membership read-back failed")
        verify_native()
        return True


def reconcile_billing_membership():
    if not F.billing_sync:
        return
    for cfg in CLIPROXY_STACKS:
        pool = cfg["id"]
        last = BILLING_MEMBERSHIP_STATE.get(pool)
        try:
            # Detect edits made outside Ops at the existing monitor cadence.
            info = os.stat(cfg["configPath"])
            stamp = (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
            if last and last[0] == stamp and time.monotonic() < last[1]:
                continue
            sync_pool_billing_membership(cfg)
            BILLING_MEMBERSHIP_STATE[pool] = (stamp, time.monotonic() + BILLING_RECHECK_SECONDS)
        except Exception as exc:
            BILLING_MEMBERSHIP_STATE[pool] = ()
            if last != ():
                emit_event(
                    "billing_membership",
                    pool,
                    "failed",
                    {
                        "title": "Billing 名单待同步",
                        "poolRef": ops_runtime.pool_ref(cfg),
                        "detail": "下轮自动重试，错误类型 " + type(exc).__name__,
                    },
                )
        else:
            if last == ():
                emit_event(
                    "billing_membership",
                    pool,
                    "resolved",
                    {"title": "Billing 名单已恢复同步", "poolRef": ops_runtime.pool_ref(cfg)},
                )


LegacyHandler = Handler


def trusted_ops_proxy(client_address, headers, *, header_name="X-Ops-Proxy-Proof", proof_file=None):
    """Require proof from the dedicated loopback proxy."""
    if client_address not in ("127.0.0.1", "::1"):
        return False
    values = headers.get_all(header_name, [])
    if len(values) != 1 or not re.fullmatch(r"[A-Za-z0-9_-]{32,256}", values[0]):
        return False
    try:
        path = Path(proof_file if proof_file is not None else OPS_PROXY_PROOF_FILE)
        if not path.is_absolute():
            return False
        for parent in path.parents:
            info = parent.lstat()
            if stat.S_ISLNK(info.st_mode) or (
                os.name == "posix" and (info.st_uid != 0 or stat.S_IMODE(info.st_mode) & 0o022)
            ):
                return False
        info = path.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_size > 258
            or (os.name == "posix" and (info.st_uid != 0 or stat.S_IMODE(info.st_mode) != 0o600))
        ):
            return False
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(descriptor, "rb") as stream:
            opened = os.fstat(stream.fileno())
            if (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino):
                return False
            proof = stream.read(259).strip()
        if not re.fullmatch(rb"[A-Za-z0-9_-]{32,256}", proof):
            return False
        return hmac.compare_digest(values[0].encode("ascii"), proof)
    except (OSError, ValueError, UnicodeError):
        return False


POOL_JOB = Path(P.jobs) / "job.json"


def pool_job_view(job):
    if (
        not isinstance(job, dict)
        or job.get("status") not in ("queued", "running", "succeeded", "failed")
        or job.get("action") not in ("create", "disable", "enable", "edit")
    ):
        raise ValueError("invalid job")
    fields = ("id", "action", "slug", "status", "message")
    if any(not isinstance(job.get(key), str) for key in fields):
        raise ValueError("invalid job details")
    return {key: job[key] for key in fields}


def reload_pool_directory(expected_version):
    """Load only the validated local file prepared by the lifecycle worker."""
    global CLIPROXY_STACKS, ACTION_DEFS, POOL_PATH_PATTERN
    with MUTATION_LOCK:
        data = pool_registry.load_registry()
        if pool_registry.registry_version(data) != expected_version:
            raise ValueError("registry changed")
        if data == peer_policy.REGISTRY:
            return
        pools = peer_policy.active_directory(data)
        stacks, actions, pattern = pool_routes(pools)
        # In-flight requests must never follow a changed binding to a different pool.
        previous = {row["slug"]: row["port"] for row in peer_policy.REGISTRY["pools"]}
        if any(
            (row["slug"] in previous or row["port"] in previous.values())
            and previous.get(row["slug"]) != row["port"]
            for row in data["pools"]
        ):
            raise ValueError("pool port reassignment requires maintenance")
        with ACTION_LOCK, QUOTA_REFRESH_LOCK:
            if ACTION_STATE["running"]:
                raise ValueError("service action in progress")
            changed = set(peer_policy.POOLS) ^ set(pools)
            # Once a pool leaves the active directory no request may be sent to
            # its old port. Discard its handles even if the pool is re-enabled.
            CODEX_LOGINS.revoke(lambda slug, actor: slug not in changed)
            for slug in changed:
                pool_id = (pools.get(slug) or peer_policy.POOLS[slug])["id"]
                keeper_native.forget_pool(slug)
                QUOTA_REFRESH_STATE.pop(pool_id, None)
                BILLING_MEMBERSHIP_STATE.pop(pool_id, None)
            peer_policy.REGISTRY, peer_policy.POOLS = data, pools
            CLIPROXY_STACKS, ACTION_DEFS, POOL_PATH_PATTERN = stacks, actions, pattern
            invalidate_status_cache()


def pool_card(pool):
    code = pool.get("code", pool["slug"])
    return {
        **{key: value for key, value in pool.items() if key != "retiredCodes"},
        "name": pool_registry.display_name(pool),
        "code": code,
        "baseUrl": f"{USER_API_ORIGIN}/api/{code}/v1",
        "publicUrl": f"https://{CONFIG.site.public_host}/{code}/"
        if CONFIG.site.public_host and PUBLIC.includes(pool["slug"])
        else "",
    }


def pool_management_state():
    try:
        with POOL_JOB.open("rb") as stream:
            job = pool_job_view(json.load(stream))
            # Same lease as cpa-pool-manager.submit and systemd RuntimeMaxSec.
            # Display a timed-out worker without altering its durable record.
            if (
                job["status"] in ("queued", "running")
                and time.time() - os.fstat(stream.fileno()).st_mtime > 900
            ):
                job.update(status="failed", message="任务已超时，请核对服务状态后重试")
    except FileNotFoundError:
        job = None
    registry = peer_policy.REGISTRY
    return {
        "ok": True,
        "version": pool_registry.registry_version(registry),
        "pools": [pool_card(p) for p in registry["pools"]],
        "editable": True,
        "job": job,
    }


def pool_management_change(data, actor="", *, pool_grant=None):
    from .maintenance import signature

    editing = isinstance(data, dict) and data.get("action") == "edit"
    allowed = {"phase", "action", "slug", "summary", "version"}
    if editing:
        allowed.update(("displayName", "code"))
        if data.get("phase") == "apply":
            allowed.update(("expires", "ticket", "retire"))
    if (
        not isinstance(data, dict)
        or set(data) - allowed
        or data.get("phase") not in ("preview", "apply")
        or not isinstance(data.get("version"), str)
        or not re.fullmatch(r"[0-9a-f]{64}", data["version"])
    ):
        return 400, {"ok": False, "error": "请核对号池操作和目录版本"}
    registry = peer_policy.REGISTRY
    if data["version"] != pool_registry.registry_version(registry):
        return 409, {"ok": False, "error": "号池目录已有更新，请刷新后重试"}
    try:
        _, pool = pool_registry.plan_request(registry, data)
    except ValueError as error:
        return 400, {"ok": False, "error": str(error)}
    preview = data["phase"] == "preview"
    confirmation = {}
    if not actor:
        return 403, {"ok": False, "error": "需要全局管理员权限"}
    if editing:
        previous = next(p for p in registry["pools"] if p["slug"] == pool["slug"])
        old_code = previous.get("code", previous["slug"])
        retire = old_code if old_code != data["code"] else ""
        expires = int(time.time()) + 300 if preview else data.get("expires")
        payload = {
            key: data[key]
            for key in ("action", "slug", "summary", "version", "displayName", "code")
        }
        if type(expires) is not int or not time.time() < expires <= time.time() + 300:
            return 409, {"ok": False, "error": "请重新预览号池变更"}
        scope = [expires, retire]
        if pool_grant is not None:
            if not pool_grant or retire or not previous["enabled"]:
                return 403, {"ok": False}
            scope.append(pool_grant)
        ticket = signature("pool-edit", actor, payload, scope)
        if not preview and (
            data.get("retire") != retire
            or not isinstance(data.get("ticket"), str)
            or not re.fullmatch("[0-9a-f]{64}", data["ticket"])
            or not hmac.compare_digest(ticket, data["ticket"])
        ):
            return 409, {"ok": False, "error": "请重新预览号池变更"}
        data = {**payload, "phase": data["phase"]}
        if pool_grant is not None:
            data["poolGrant"] = pool_grant
        confirmation = dict(ticket=ticket, expires=expires, retire=retire)
    result = subprocess.run(
        CONFIG.command("pool-worker", "preview" if preview else "submit"),
        input=json.dumps({**data, "actor": actor}),
        text=True,
        encoding="utf-8",
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=15,
        check=False,
    )
    output = json.loads(result.stdout)
    if not isinstance(output, dict):
        raise ValueError("invalid helper output")
    if result.returncode or output.get("ok") is not True:
        message = output.get("error")
        if not isinstance(message, str) or not message:
            raise ValueError("missing helper error")
        return 409, {"ok": False, "error": message}
    if preview:
        return 200, {
            "ok": True,
            "version": data["version"],
            "pool": pool_card(pool),
            "message": output["message"],
            **confirmation,
        }
    return 202, {"ok": True, "job": pool_job_view(output["job"])}


def pool_profile(cfg, actor, data):
    """Project a single profile. The directory, gateway and other jobs stay private."""
    phase = data.get("phase")
    fields = {"phase", "pool"}
    if phase not in ("read", "preview", "apply") or data.get("pool") != cfg["id"]:
        return 400, {}
    slug = cfg["slug"]
    registry = peer_policy.REGISTRY
    row = next((p for p in registry["pools"] if p["slug"] == slug and p["enabled"]), None)
    if not row or stack_by_id(cfg["id"]) != cfg:
        return 409, {}
    if phase == "read":
        result = dict(
            pool=cfg["id"],
            version=pool_registry.registry_version(registry),
            displayName=pool_registry.display_name(row),
            summary=row.get("summary", ""),
        )
        if "jobId" in data:
            fields.add("jobId")
            if not isinstance(data["jobId"], str) or not re.fullmatch(
                "[a-f0-9]{24}", data["jobId"]
            ):
                return 400, {}
            job = json.loads(POOL_JOB.read_bytes())
            if (
                job["id"] != data["jobId"]
                or job["slug"] != slug
                or job["action"] != "edit"
                or job["request"]["actor"] != actor
                or "poolGrant" not in job["request"]
            ):
                return 409, {}
            result.update(jobId=job["id"], status=pool_job_view(job)["status"])
        return (200, result) if set(data) == fields else (400, {})
    fields.update(("displayName", "summary", "version"))
    if phase == "apply":
        fields.update(("ticket", "expires"))
    if set(data) != fields:
        return 400, {}
    grant = portal_admin_roster.edit_grant(actor, slug)
    if not grant:
        return 403, {}
    command = {k: v for k, v in data.items() if k != "pool"}
    command.update(action="edit", slug=slug, code=row.get("code", slug))
    if phase == "apply":
        command["retire"] = ""
    code, output = pool_management_change(command, actor, pool_grant=grant)
    if code == 200 and phase == "preview":
        return 200, dict(
            pool=cfg["id"],
            displayName=output["pool"]["name"],
            summary=output["pool"]["summary"],
            version=output["version"],
            ticket=output["ticket"],
            expires=output["expires"],
        )
    if code == 202 and phase == "apply":
        job = output["job"]
        if job["action"] == "edit" and job["slug"] == slug:
            return 202, dict(pool=cfg["id"], jobId=job["id"])
    return (code, {}) if code >= 400 else (503, {})


class Handler(RequestBoundary, LegacyHandler):
    """Authorize portal administrators and authenticated local maintenance."""

    def _is_portal_request(self):
        if self.headers.get_all("X-Ops-Access-Mode", []) or self.headers.get_all(
            "X-Ops-Portal-Proof", []
        ):
            return True
        return bool(
            PORTAL_HOST
            and any(
                host.lower().rstrip(".") in (PORTAL_HOST, PORTAL_HOST + ":443")
                for header in ("Host", "X-Forwarded-Host")
                for host in self.headers.get_all(header, [])
            )
        )

    def _portal_principal(self):
        if PORTAL_AUTH is None or not PORTAL_HOST:
            return None
        if (
            self.headers.get_all("X-Ops-Access-Mode", []) != ["https"]
            or self.headers.get_all("Host", []) != [PORTAL_HOST]
            or self.headers.get_all("X-Forwarded-Host", []) != [PORTAL_HOST]
            or self.headers.get_all("X-Forwarded-Proto", []) != ["https"]
        ):
            return None
        if getattr(self, "_portal_proof_verified", None) is None:
            self._portal_proof_verified = trusted_ops_proxy(
                self.client_address[0],
                self.headers,
                header_name="X-Ops-Portal-Proof",
                proof_file=OPS_PORTAL_PROXY_PROOF_FILE,
            )
        tokens = self.headers.get_all("Cf-Access-Jwt-Assertion", [])
        if not self._portal_proof_verified or len(tokens) != 1:
            return None
        return PORTAL_AUTH.principal(tokens[0], roster=getattr(self, "_roster_check", None))

    def _principal(self):
        if getattr(self, "_proxy_proof_verified", None) is None:
            self._proxy_proof_verified = trusted_ops_proxy(self.client_address[0], self.headers)
        if not self._proxy_proof_verified:
            return None
        principal = self._portal_principal() if self._is_portal_request() else None
        if principal:
            actor = principal["memberId"]
            if request_actor.get() not in (None, actor):
                return None
            # A slow read, pending write or callback may outlive a rights change
            # without the email, member id or assigned pools changing.
            grant = (
                principal["globalAdmin"],
                tuple(sorted(principal["poolRoles"].items())),
                tuple(principal.get("permissions", permissions.MANAGED)),
                tuple(
                    (slug, tuple(actions))
                    for slug, actions in sorted(principal.get("poolPermissions", {}).items())
                ),
            )
            if getattr(self, "_request_grant", None) not in (None, grant):
                return None
            self._request_grant = grant
            request_actor.set(actor)
            cfg = getattr(self, "_pool_scope", None) or getattr(self, "_native_cfg", None)
            if cfg:
                return permissions.scoped(principal, cfg["slug"])
        return principal

    def _grant_rights(self):
        if self._request_grant[0]:
            return permissions.ALL
        cfg = getattr(self, "_pool_scope", None)
        if cfg and self._request_grant[3]:
            return dict(self._request_grant[3]).get(cfg["slug"], ())
        return self._request_grant[2]

    def _access_role(self):
        peer = self._principal()
        if not peer:
            return None
        if peer["globalAdmin"]:
            return "full-admin"
        return "pool-admin" if peer_policy.admin_slugs(peer) else "user"

    def _can_admin_pool(self, pool):
        return peer_policy.can_admin(self._principal(), pool)

    def _native_context(self):
        cfg = getattr(self, "_native_cfg", None) or getattr(self, "_pool_scope", None)
        peer = self._principal()
        if not cfg or not peer or not peer_policy.can_admin(peer, cfg["slug"]):
            return None
        principal_id = peer["memberId"] if peer.get("accessMode") == "https" else peer["peerId"]
        return {
            "peerId": principal_id,
            "globalAdmin": peer["globalAdmin"],
            "permissions": peer.get("permissions", permissions.MANAGED),
            "slug": cfg["slug"],
            "name": cfg["name"],
            "port": cfg["port"],
            "externalPort": cfg["externalPort"],
            "managementUrl": cfg["managementUrl"],
        }

    def _send_latency(self, parsed, scoped=None):
        try:
            query = parse_qs(
                parsed.query, keep_blank_values=True, strict_parsing=True, max_num_fields=2
            )
        except ValueError:
            query = {}
        if (
            set(query) != {"pool", "hours"}
            or query["hours"] not in (["24"], ["72"])
            or len(query["pool"]) != 1
        ):
            self._send(400, dict(ok=False))
            return
        number = query["pool"][0]
        cfg = stack_by_id(number)
        if (
            not cfg
            or cfg["id"] != number
            or (scoped and scoped != cfg)
            or not self._can_admin_pool(cfg["slug"])
        ):
            self._send(403, dict(ok=False))
            return
        # Reuse the existing statistics permission. No Billing management call.
        value = timing.read(
            cfg.get("billingDataFile"), int(query["hours"][0]), ops_runtime.pool_ref(cfg)
        )
        if cfg != stack_by_id(number) or not self._can_admin_pool(cfg["slug"]):
            self._send(403, dict(ok=False))
            return
        self._send(200, dict(ok=True, pool=number, latency=value))

    def _grant_revision(self):
        owner, roles, rights, by_pool = self._request_grant
        assigned = dict(roles)
        visible = [
            (slug, p["id"], p["name"], p.get("code"))
            for slug, p in peer_policy.POOLS.items()
            if owner or assigned.get(slug) == "admin"
        ]
        grant = json.dumps([request_actor.get(), owner, visible, rights, by_pool])
        return hashlib.sha256(grant.encode()).hexdigest()[:24]

    def _send_status(self, parsed, build, *args):
        qs = parse_qs(parsed.query, keep_blank_values=True)
        notice_pool = None
        if "noticePool" in qs:
            values = qs["noticePool"]
            notice_pool = args[0] if args else stack_by_id(values[0])
            if not notice_pool or values != [notice_pool["id"]]:
                self._send(403, {"ok": False})
                return
        force = qs.get("refresh", ["0"])[0] in ("1", "true", "yes")
        mode = qs.get("compact")
        compact = 2 if mode == ["2"] else 1 if mode == ["1"] else 0
        supplied = qs.get("since", [])
        since = supplied[0] if compact and not force and len(supplied) == 1 else None
        # Only reset-enabled sites have an extra, personal credential directory.
        # A cached reply from before a grant change cannot stand in for this one.
        prefix = self._grant_revision() + "." if F.banked_reset else ""
        summary = compact == 2 and qs.get("modelRows") == ["summary"]
        if summary:
            prefix = "m." + prefix
        if since and prefix:
            since = since[len(prefix) :] if since.startswith(prefix) else None
        try:
            options = dict(since=since) if since else dict(force=force)
            if compact == 2:
                options["_for_http"] = True
            data = build(*args, **options)
        except Exception:
            self._send(503, {"ok": False, "error": "status temporarily unavailable"})
            return
        # Reuse only an exact, in-scope snapshot. _send still rechecks the live grant.
        if since and data.get("cached") and since == data.get("snapshotId"):
            brief = pool_fields(data, ("ok", "uiRevision", "snapshotId", "cached", "generatedAt"))
            if args:
                # The per-pool operations timeline is read fresh even on cache hits.
                brief["operations"] = data["operations"]
            data = dict(brief, unchanged=True)
        elif data.get("cliproxyStacks"):
            # Cached Keeper data can predate both site and personal restrictions.
            allow = F.banked_reset and {"reset", "resetCheck"}.intersection(self._grant_rights())
            stacks = []
            for stack in data["cliproxyStacks"]:
                if not allow:
                    stacks.append(banked.without_resets(stack))
                    continue
                cfg = stack_by_id(stack["id"])
                if not cfg or (args and cfg != args[0]) or not self._can_admin_pool(cfg["slug"]):
                    self._send(403, {"ok": False})
                    return
                stacks.append(banked.for_admin(stack, reset_client(cfg)))
            data = dict(data, cliproxyStacks=stacks)
        if prefix and data.get("snapshotId"):
            data = dict(data, snapshotId=prefix + data["snapshotId"])
        self._send(
            200, data, compact=compact, summary=summary, notice_pool=notice_pool, is_status=True
        )

    def _send(
        self,
        code,
        payload,
        *,
        compact=False,
        member_meta=None,
        summary=False,
        deck_result=None,
        public_directory=None,
        notice_pool=None,
        is_status=False,
    ):
        cfg = getattr(self, "_pool_scope", None)
        response_scope = getattr(self, "_response_scope", None)
        if response_scope == "global":
            role = self._access_role()
            if role != "full-admin":
                code, payload = 403, {"ok": False, "error": "global administrator required"}
            elif code < 400:
                payload = {**payload, "role": role}
        if response_scope == "access" and code < 400:
            peer = self._principal()
            pools = peer_policy.access_pools(peer)
            if not peer or not pools:
                code, payload = 403, {"ok": False, "error": "administrator access required"}
            else:
                by_pool = {
                    pool["slug"]: permissions.scoped(peer, pool["slug"])["permissions"]
                    for pool in pools
                    if not peer["globalAdmin"] and "poolPermissions" in peer
                }
                payload = {
                    "ok": True,
                    "displayTimeZone": updates.display_zone(CONFIG),
                    "role": "full-admin" if peer["globalAdmin"] else "pool-admin",
                    "permissions": permissions.common(by_pool)
                    if by_pool
                    else peer.get("permissions", permissions.MANAGED),
                    **({"poolPermissions": by_pool} if by_pool else {}),
                    "pools": pools,
                }
                if peer.get("accessMode") == "https":
                    visible_rights = list(by_pool.values()) or [
                        permissions.ALL if peer["globalAdmin"] else peer.get("permissions", ())
                    ]
                    payload["accessMode"] = "https"
                    payload["capabilities"] = {
                        "managed": True,
                        "deckWorkspace": True,
                        "accountSecurity": True,
                        "version": __version__,
                        "deckUpdates": bool(peer["globalAdmin"] and updates.bound()),
                        "features": {
                            **vars(F),
                            **{
                                key: bool(peer["globalAdmin"] and getattr(F, key))
                                for key in (
                                    "maintenance",
                                    "scheduled_updates",
                                    "administrators",
                                    "lifecycle",
                                    "actions",
                                )
                            },
                            "diagnostics": F.diagnostics
                            and any("diagnostics" in row for row in visible_rights),
                        },
                        "publicAliases": PUBLIC.aliases,
                        "publicPools": [x["slug"] for x in pools if PUBLIC.includes(x["slug"])],
                    }
                    if F.native and F.native_write and permissions.permits(peer, "oauth"):
                        payload["capabilities"]["loginProviders"] = codex_login.PROVIDERS
                    if F.native and F.native_write and any("fast" in row for row in visible_rights):
                        payload["capabilities"]["fastControl"] = True
                    if F.lifecycle and any("poolEdit" in row for row in visible_rights):
                        payload["capabilities"]["poolEdit"] = True
                    if F.billing and any(
                        "batchLimits" in row and {"limits", "concurrency"}.intersection(row)
                        for row in visible_rights
                    ):
                        payload["capabilities"]["batchLimits"] = True
                    if RESET_NOTICES:
                        payload["capabilities"]["tibosay"] = True
                    public = payload["capabilities"]["publicPools"]
                    if PUBLIC.weekly and public:
                        payload["capabilities"]["weeklyPools"] = public
                    if (
                        F.native
                        and F.native_write
                        and any(
                            permissions.permits(peer, key)
                            for key in (*permissions.PROVIDER, "models", "test", "testSaved")
                        )
                    ):
                        from . import deck_providers

                        payload["capabilities"]["providerForms"] = deck_providers.catalogue()
                    payload["sessionActor"] = peer["memberId"]
                    if peer["globalAdmin"] and self._is_portal_request():
                        payload["canManagePools"] = F.lifecycle
                    expiry = peer.get("accessExpiresAt")
                    duration = peer.get("accessDurationSeconds")
                    if type(expiry) is int and type(duration) is int:
                        payload.update(sessionExpiresAt=expiry, sessionDurationSeconds=duration)
        if cfg and not self._can_admin_pool(cfg["slug"]):
            code, payload = 403, {"ok": False, "error": "pool administrator access required"}
            cfg = None
        if cfg:
            payload = pool_response_payload(
                payload,
                code,
                cfg,
                member_meta=member_meta,
                summary=summary,
                diagnostics=bool(
                    self._request_grant and F.diagnostics and "diagnostics" in self._grant_rights()
                ),
            )
            if code == 200 and member_meta is not None and "linkMember" in self._grant_rights():
                mark_linkable_keys(payload, member_meta)
        if cfg and deck_result is not None:
            # Only business operations construct this projection. Never pass through a raw reply.
            payload["result"] = deck_result
        revision_hint = (
            compact == 2
            or deck_result is not None
            or response_scope == "access"
            or (
                isinstance(payload, dict)
                and "pool" in payload
                and ("keys" in payload or "templateVersion" in payload)
            )
        )
        if code == 200 and revision_hint and self._request_grant:
            # Bind the hint to this caller only, after the final live permission
            # check. A shared status snapshot must never memorize a user's grant.
            payload = dict(payload, accessRevision=self._grant_revision())
        if code == 200 and compact != 2 and isinstance(payload, dict):
            for stack in payload.get("cliproxyStacks", []):
                expand_model_rows(stack.get("keyUsage") or {})
        if compact and code == 200:
            compact_status_rankings(payload, summary=summary)
        if cfg and self._request_grant and not self._request_grant[0]:
            # pool_response_payload projected these into fresh dictionaries.
            rights = self._grant_rights()
            if not issuance.LIMIT_RIGHTS.intersection(rights):
                _hide_limit_history(payload.get("operations", payload))
            if payload.get("currency") == "USD" and "keys" in payload:
                if not issuance.LIMIT_RIGHTS.intersection(rights):
                    return self._send(403, {"ok": False})
                payload = issuance.limits_view(payload, rights)
            if "template" in payload:
                payload = issuance.template_view(payload, rights)
            if "issue" not in rights:
                payload.pop("canIssueFromTemplate", None)
            payload.pop("managementUrl", None)
            for stack in payload.get("cliproxyStacks", ()):
                for field in ("managementUrl", "usagePath", "usageUrl"):
                    stack.pop(field, None)
                if not {"guard", "guardDisable"}.intersection(self._grant_rights()):
                    stack.pop("quotaGuard", None)
                if not F.diagnostics or "diagnostics" not in self._grant_rights():
                    stack.pop("modelCompatibility", None)
        if code == 200 and is_status:
            payload = dict(payload, displayTimeZone=updates.display_zone(CONFIG))

        def encode_status(value):
            return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

        display = None
        if notice_pool and code == 200:
            admin = None
            if public_directory is None:
                if cfg != notice_pool and response_scope != "global":
                    return self._send(403, {"ok": False})
                try:
                    binding = (self._grant_revision(), portal_admin_roster.access_stamp())
                except OSError:
                    binding = None
                admin = (notice_pool["id"], binding)
                if binding and PUBLIC.includes(notice_pool["slug"]):
                    payload = dict(
                        payload,
                        publicSettings=PUBLICATIONS.control(
                            ops_runtime.pool_ref(notice_pool),
                            notice_pool["id"],
                            binding,
                            publication_options(),
                            self._grant_rights(),
                        ),
                    )
            weekly = PUBLIC.weekly and PUBLIC.includes(notice_pool["slug"])
            display = PoolDisplay(
                ops_runtime.pool_ref(notice_pool),
                RESET_NOTICES,
                WEEKLY_VISIBILITY if weekly else None,
            )
            raw = display.project(payload, encode_status, admin=admin)
        else:
            raw = encode_status(payload)
        if public_directory is not None:
            if "pools" in payload and public_pool_directory()["pools"] != payload["pools"]:
                return self._send(503, {"ok": False, "error": "pool directory changed"})
            if notice_pool and (
                getattr(self, "_published_page", None)
                != PUBLICATIONS.get(ops_runtime.pool_ref(notice_pool))
            ):
                return self._send(404, {"ok": False, "error": "unknown public pool"})
        # Directory reloads replace the list. Recheck just the requested pool
        # after encoding, without holding a write lock during a public read.
        if public_directory is not None and public_directory is not CLIPROXY_STACKS:
            if "pools" in payload:
                return self._send(503, {"ok": False, "error": "pool directory changed"})
            slug = payload["stacks"][0]["publicSlug"]
            try:
                unchanged = _public_pool(slug, public_directory) == _public_pool(slug)
            except ValueError:
                unchanged = False
            if not unchanged:
                return self._send(404, {"ok": False, "error": "unknown public pool"})
        if (
            display
            and public_directory is None
            and (
                stack_by_id(notice_pool["id"]) != notice_pool
                or not self._can_admin_pool(notice_pool["slug"])
            )
        ):
            return self._send(403, {"ok": False})
        if display:
            display.refresh()
        self.send_response(code)
        for name, value in (
            ("Content-Type", "application/json; charset=utf-8"),
            ("Cache-Control", "no-store"),
            ("X-Content-Type-Options", "nosniff"),
            ("Content-Length", str(len(raw))),
        ):
            self.send_header(name, value)
        self.end_headers()
        try:
            self.wfile.write(raw)
            if code >= 400 and self.command in ("POST", "PATCH", "PUT", "DELETE"):
                self._finish_rejection()
        except (ConnectionError, TimeoutError):
            pass

    def _finish_rejection(self):
        # A proxy can send the body in a later packet. Closing with unread
        # bytes can replace the error response with a TCP reset. Send the
        # rejection first and discard only a bounded, unambiguous remainder.
        self.close_connection = True
        if getattr(self, "_body_started", False) or "Transfer-Encoding" in self.headers:
            return
        lengths = self.headers.get_all("Content-Length", [])
        if len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,5}", lengths[0]):
            return
        left = int(lengths[0])
        if not 0 < left <= MAX_POST_BYTES:
            return
        try:
            self.wfile.flush()
            self.connection.shutdown(socket.SHUT_WR)
            deadline = time.monotonic() + 0.05
            while left and (budget := deadline - time.monotonic()) > 0:
                self.connection.settimeout(budget)
                consumed = len(self.rfile.read1(left))
                if not consumed:
                    break
                left -= consumed
        except OSError:
            pass

    def _reset_scope(self):
        request_actor.set(None)
        self._request_grant = None
        self._roster_check = RequestRoster()
        self._body_started = False
        self._proxy_proof_verified = None
        self._portal_proof_verified = None
        self._pool_scope = None
        self._native_cfg = None
        self._native_portal = False
        self._response_scope = None

    def _portal_dispatch(self, path, query=""):
        if path not in PORTAL_NAVIGATION:
            return False
        peer = self._principal()
        if not peer or peer.get("accessMode") != "https":
            self._send(401, {"ok": False, "error": "verified portal login required"})
            return True
        if path == "/portal-authorize":
            scopes = self.headers.get_all("X-Ops-Portal-Scope", [])
            scope = scopes[0] if len(scopes) == 1 else ""
            kind, _, slug = scope.partition(":")
            # The pool: scope also protects the upstream consoles. Only the
            # packaged Deck page and its fixed assets use workspace:.
            allowed = (
                (scope == "any" and bool(peer_policy.admin_slugs(peer)))
                or (scope == "global" and peer["globalAdmin"])
                or (
                    (kind == "workspace" or (kind == "pool" and peer["globalAdmin"]))
                    and slug in peer_policy.POOLS
                    and peer_policy.can_admin(peer, slug)
                )
            )
            self.send_response(204 if allowed else 403)
            if allowed and kind in ("workspace", "global", "any"):
                self.send_header("X-Deck-Page-Policy", workspace.document_policy())
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", "0")
            self.end_headers()
        else:
            location = landing_page(path, query, peer["globalAdmin"], peer_policy.admin_slugs(peer))
            if not location:
                self._deny_request()
                return True
            self.send_response(302)
            self.send_header("Location", location)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", "0")
            self.end_headers()
        return True

    def _portal_account_security(self):
        if not self._is_portal_request() or self.path != "/ops-api/account-security":
            self._send(404, {"ok": False, "error": "not found"})
            return
        peer = self._principal()
        if not peer or not peer_policy.admin_slugs(peer):
            self._send(403, {"ok": False, "error": "需要已登录的管理员身份"})
            return
        location = PORTAL_AUTH.account_portal_url()
        if not peer_policy.admin_slugs(self._principal()):
            return self._deny_request()
        self.send_response(302)
        self.send_header("Location", location)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _remove_portal_member(self, cfg=None):
        if not self._is_portal_request() or not self._require_management_origin():
            return

        def allowed():
            if cfg is None:
                return self._access_role() == "full-admin"
            return self._can_admin_pool(cfg["slug"]) and permissions.permits(
                permissions.scoped(self._principal(), cfg["slug"]), "deleteMember"
            )

        if not allowed():
            self._send(403, {"ok": False})
            return
        data = self._read_json_body(max_bytes=1024)
        if data is None:
            return
        try:
            target = cfg or stack_by_id(data.get("pool"))
            if not target:
                raise ValueError
            status, result = remove_pool_member(target, data, allowed)
        except PermissionError:
            status, result = 403, {"ok": False}
        except (ValueError, KeyError, TypeError):
            status, result = 400, {"ok": False, "error": "invalid member"}
        except Exception:
            status, result = 503, {"ok": False, "error": "member removal unconfirmed"}
        self._send(status, result)

    def _update_portal_member(self, data, cfg=None):
        if not self._is_portal_request():
            self._send(404, {"ok": False, "error": "not found"})
            return
        try:
            if set(data) != {
                "pool",
                "memberId",
                "alias",
                "fullname",
                "expectedVersion",
                "requestId",
            }:
                raise ValueError("unexpected member fields")
            request_id = normalize_request_id(data["requestId"])
            expected = data["expectedVersion"]
            if type(expected) is not int or expected < 1 or not stack_by_id(data["pool"]):
                raise ValueError("invalid member version or pool")
            with MUTATION_LOCK:
                # Grants may have changed while this edit was queued.
                if cfg:
                    if not self._authorize_pool(cfg, body=data):
                        return
                elif self._access_role() != "full-admin":
                    self._send(403, {"ok": False, "error": "global administrator required"})
                    return
                edit = prepare_member_edit(
                    data["memberId"],
                    data["alias"],
                    data["fullname"],
                    scope=cfg["id"] if cfg else data["pool"],
                )
                before, after = edit["before"], edit["after"]
                identical = all(before[field] == after[field] for field in ("alias", "fullname"))
                if before["version"] != expected and not (
                    identical and before["version"] == expected + 1
                ):
                    self._send(409, {"ok": False, "error": "member changed; reload member details"})
                    return
                if not identical:
                    commit_member_edit(edit)
            self._send(200, {"ok": True, "memberId": before["memberId"], "requestId": request_id})
        except member_identity.NameConflict as error:
            self._send(409, error.payload())
        except (ValueError, KeyError, TypeError):
            self._send(400, {"ok": False, "error": "invalid or unauthorized member details"})
        except Exception:
            self._send(503, {"ok": False, "error": "member update unconfirmed"})

    def _reload_pools(self):
        # No gateway location. The local worker can request a version, never supply a directory.
        if (
            self.headers.get_all("Host", []) != [f"{HOST}:{PORT}"]
            or self._is_portal_request()
            or "Origin" in self.headers
            or "X-Forwarded-Host" in self.headers
            or not F.lifecycle
            or not self._maintenance()
        ):
            self._send(403, {"ok": False})
            return
        versions = self.headers.get_all("X-Ops-Registry-Version", [])
        if (
            len(versions) != 1
            or "Transfer-Encoding" in self.headers
            or self.headers.get_all("Content-Length", []) != ["0"]
        ):
            self._send(400, {"ok": False})
            return
        try:
            reload_pool_directory(versions[0])
        except (ValueError, OSError):
            self._send(409, {"ok": False})
            return
        self._send(200, {"ok": True})

    def _portal_maintenance(self):
        from . import maintenance

        if (
            not (F.maintenance or updates.bound())
            or not self._is_portal_request()
            or self.path != "/ops-api/maintenance"
        ):
            self._send(404, {"ok": False, "error": "unavailable"})
            return
        self._response_scope = "global"
        principal = self._principal()
        actor = principal and principal.get("memberId")

        def authorized():
            peer = self._principal()
            return bool(
                actor
                and peer
                and peer.get("accessMode") == "https"
                and peer.get("enabled") is True
                and peer.get("memberId") == actor
                and peer.get("globalAdmin") is True
            )

        if not authorized() or (
            self.command == "POST"
            and self.headers.get_all("Origin", []) != ["https://" + PORTAL_HOST]
        ):
            self._send(403, {"ok": False, "error": "forbidden"})
            return
        if not self._require_management_origin():
            return
        data = None
        if self.command == "POST":
            data = self._read_json_body(max_bytes=2048)
            if data is None:
                return
        try:
            if data is not None and data.get("component") == "deck":
                tokens = self.headers.get_all("Cf-Access-Jwt-Assertion", [])
                maintenance.ensure(len(tokens) == 1 and authorized(), "forbidden")
                result = updates.command("managed", actor, data, tokens[0])
            else:
                pools = list(peer_policy.POOLS)
                if F.maintenance:
                    try:
                        result = maintenance.api(CONFIG, pools, actor, data, authorized)
                    except Exception:
                        if data is not None or not updates.bound() or not authorized():
                            raise
                        # A broken component adapter should not hide the separate Deck receipt.
                        result = (
                            200,
                            dict(ok=True, items=[], pools=pools, job=None, componentError=True),
                        )
                else:
                    maintenance.ensure(data is None)
                    result = 200, dict(ok=True, items=[], pools=pools, job=None)
                if data is None:
                    if F.maintenance and F.prices and not maintenance.busy(result[1].get("job")):
                        from . import price_jobs

                        try:
                            legacy = (
                                None if price_jobs.configured(CONFIG) else read_billing_refresh()
                            )
                            prices = price_jobs.view(CONFIG, pools, legacy, starts=_price_starts())
                        except Exception:
                            prices = dict(
                                component="prices",
                                scope="all",
                                pools=[],
                                actions=[],
                                reason="unavailable",
                                bound=False,
                            )
                        result[1]["items"].append(prices)
                    result = 200, updates.dashboard("managed", actor, result[1])
                maintenance.ensure(authorized(), "forbidden")
        except maintenance.Rejected as exc:
            reason = str(exc)
            code = {"forbidden": 403, "invalid": 400, "unavailable": 503}.get(reason, 409)
            result = code, {"ok": False, "error": reason}
        except Exception:
            result = 503, {"ok": False, "error": "unavailable"}
        self._send(*result)

    def _portal_pools(self):
        if not self._is_portal_request():
            self._send(404, {"ok": False, "error": "not found"})
            return
        actor = self._principal()
        if (
            not actor
            or actor.get("accessMode") != "https"
            or actor.get("enabled") is not True
            or actor.get("globalAdmin") is not True
        ):
            self._send(403, {"ok": False, "error": "需要全局管理员权限"})
            return
        self._response_scope = "global"
        try:
            if self.command == "GET":
                if self._require_management_origin():
                    self._send(200, pool_management_state())
                return
            if self.headers.get_all("Origin", []) != ["https://" + PORTAL_HOST]:
                self._send(403, {"ok": False, "error": "请从当前管理门户提交"})
                return
            data = self._read_json_body(max_bytes=4096)
            if data is not None:
                current = self._principal()
                if (
                    not current
                    or not current.get("globalAdmin")
                    or not current.get("enabled")
                    or current.get("accessMode") != "https"
                    or current.get("memberId") != actor.get("memberId")
                ):
                    self._send(403, {"ok": False, "error": "需要全局管理员权限"})
                    return
                code, payload = pool_management_change(data, actor["memberId"])
                if code == 202:
                    job = payload["job"]
                    emit_event(
                        "pool_" + job["action"],
                        "platform",
                        "accepted",
                        {
                            "title": "号池变更已受理",
                            "detail": f"{actor['memberId']} · {job['action']} · {job['slug']}",
                        },
                        job["id"],
                    )
                self._send(code, payload)
        except (KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError):
            self._send(503, {"ok": False, "error": "无法确认号池任务状态，请刷新查看进度"})

    def _portal_administrators(self):
        if not self._is_portal_request():
            self._send(404, {"ok": False, "error": "not found"})
            return
        actor = self._principal()
        if not actor or not actor["globalAdmin"]:
            self._send(403, {"ok": False, "error": "需要全局管理员权限"})
            return
        if not self._require_management_origin():
            return
        actor_id = actor["memberId"]
        try:
            if self.command == "GET":
                self._response_scope = "global"
                state = portal_admin_roster.execute({"phase": "Read"}, actor_id)
                directory = peer_policy.active_directory(state["registry"])
                owner_id = state["ownerMemberId"]
                accounts = []
                for email, account in sorted(state["accounts"].items()):
                    roles = permissions.managed_roles(account)
                    by_pool = permissions.projected(permissions.pool_policies(account))
                    review = account.get("enabled", True) and permissions.needs_review(account)
                    names = {row["profile"] for row in by_pool.values()}
                    accounts.append(
                        {
                            "email": email,
                            "alias": account.get("alias", account["identity"]),
                            "fullname": account.get("fullname", account["identity"]),
                            "memberId": account["memberId"],
                            "enabled": account.get("enabled", True) and not review,
                            "needsReview": review,
                            "owner": account["memberId"] == owner_id,
                            "global": account["memberId"] == owner_id,
                            "permissions": permissions.common(
                                {slug: row["permissions"] for slug, row in by_pool.items()}
                            ),
                            "poolPolicies": by_pool,
                            "profile": names.pop() if len(names) == 1 else "mixed",
                            "suspendedPools": portal_admin_roster.suspended_pools(
                                account, state["registry"]
                            ),
                            "pools": sorted(
                                slug
                                for slug, role in roles.items()
                                if role == "admin" and slug in directory and slug in by_pool
                            ),
                        }
                    )
                self._send(
                    200,
                    {
                        "ok": True,
                        "version": state["digest"],
                        "accounts": accounts,
                        **permissions.catalogue(),
                        "canEditOwner": actor_id == owner_id,
                        "canDeleteRevoked": F.administrators and actor_id == owner_id,
                        "pools": [
                            {"id": slug, "name": directory[slug]["name"]} for slug in state["pools"]
                        ],
                    },
                )
                return
            if self.headers.get_all("Origin", []) != ["https://" + PORTAL_HOST]:
                self._send(403, {"ok": False, "error": "请从当前管理门户提交"})
                return
            data = self._read_json_body()
            if data is None:
                return
            if not isinstance(data, dict):
                raise ValueError("请核对邮箱和操作内容")
            if "memberId" in data:
                raise ValueError(portal_admin_roster.MEMBER_BINDING_ERROR)
            if not isinstance(data.get("version"), str) or not re.fullmatch(
                r"[a-f0-9]{64}", data["version"]
            ):
                raise ValueError("请核对邮箱和操作内容")
            if data.get("action") == "Batch":
                if set(data) - {"profile"} != {"action", "version"} | permissions.BATCH_FIELDS:
                    raise ValueError("请核对邮箱和操作内容")
            elif (
                set(data)
                - {
                    "action",
                    "email",
                    "pools",
                    "global",
                    "alias",
                    "fullname",
                    "version",
                    "permissions",
                    "profile",
                    "poolPolicies",
                }
                or data.get("action") not in ("Add", "Set", "Remove", "Delete")
                or (data.get("action") == "Delete" and set(data) != {"action", "email", "version"})
                or not isinstance(data.get("email"), str)
                or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", data["email"])
            ):
                raise ValueError("请核对邮箱和操作内容")
            if data["action"] in ("Add", "Set") and (
                type(data.get("global")) is not bool
                or not isinstance(data.get("pools"), list)
                or any(not isinstance(pool, str) for pool in data["pools"])
                or any(not isinstance(data.get(key, ""), str) for key in ("alias", "fullname"))
            ):
                raise ValueError("请核对管理员身份和池权限")
            with MUTATION_LOCK:
                if self._access_role() != "full-admin":
                    raise PermissionError()
                change = portal_admin_roster.apply_change(
                    {
                        **data,
                        "phase": "Apply",
                        "digest": data["version"],
                    },
                    actor_id,
                )
                cancellations = revoked_logins(change, data.get("action") == "Batch")
            # The roster has committed. Cancellation is best effort, never a
            # reason to roll back a revocation or retry the administrator edit.
            self._send(200, {"ok": True, **({"signInReview": True} if cancellations else {})})
            # Only this request worker performs cleanup, after the response
            # has been sent. No new thread, no shared write lock and no retry.
            for pool, path in cancellations:
                target = stack_by_id(pool[1])
                if target and CODEX_LOGINS.scope(target) == pool:
                    codex_login.cancel_native(pool_cpa_call(target), path)
        except portal_admin_roster.RosterConflict as error:
            self._send(409, {"ok": False, "error": str(error)})
        except PermissionError:
            self._send(403, {"ok": False, "error": "需要有效的全局管理员权限"})
        except ValueError as error:
            self._send(400, {"ok": False, "error": str(error)})
        except (KeyError, OSError, TypeError):
            self._send(503, {"ok": False, "error": "管理员名单暂不可用"})

    def _pool_route(self, path):
        match = re.fullmatch(rf"/ops-pool-api/({POOL_PATH_PATTERN})/([a-z/]+)", path)
        if match:
            return stack_by_id(match[1]), match[2]
        return None, None

    def _retired_pool_route(self):
        path = urlparse(self.path).path
        if (
            path == "/ops-api/peers"
            or path.startswith("/ops-api/wg/")
            or re.fullmatch(rf"/ops-pool-api/({POOL_PATH_PATTERN})/(?:peers|wg/.*)", path)
        ):
            self._send(404, {"ok": False, "error": "not found"})
            return True
        return False

    def _authorize_pool(self, cfg, query="", body=None):
        if not self._can_admin_pool(cfg["slug"]):
            self._send(403, {"ok": False, "error": "pool administrator access required"})
            return False
        if not self._require_management_origin():
            return False
        values = parse_qs(query, keep_blank_values=True).get("pool")
        if values is not None and (
            len(values) != 1 or peer_policy.canonical_pool(values[0]) != cfg["slug"]
        ):
            self._send(403, {"ok": False, "error": "cross-pool scope denied"})
            return False
        if (
            body is not None
            and body.get("pool") is not None
            and peer_policy.canonical_pool(body["pool"]) != cfg["slug"]
        ):
            self._send(403, {"ok": False, "error": "cross-pool scope denied"})
            return False
        self._pool_scope = cfg
        return True

    def _pool_profile(self, cfg):
        if (
            not F.lifecycle
            or self.path != f"/ops-pool-api/{cfg['slug']}/profile"
            or self.headers.get_all("Origin", []) != ["https://" + PORTAL_HOST]
            or not permissions.permits(self._principal(), "poolEdit")
        ):
            self._send(403, {"ok": False})
            return
        data = self._read_json_body(max_bytes=4096)
        if data is None or not self._authorize_pool(cfg, body=data):
            return
        peer = self._principal()
        if not permissions.permits(peer, "poolEdit") or peer["accessMode"] != "https":
            self._send(403, {"ok": False})
            return
        try:
            code, result = pool_profile(cfg, peer["memberId"], data)
        except (KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError):
            code, result = 503, {}
        self._send(code, {"ok": code in (200, 202)}, deck_result=result)

    def _configure_display(self, cfg, suffix):
        setting = RESET_NOTICES
        if suffix == "quota/weekly":
            setting = WEEKLY_VISIBILITY if PUBLIC.weekly and PUBLIC.includes(cfg["slug"]) else None
        elif suffix == "quota/display":
            setting = PUBLICATIONS if PUBLIC.includes(cfg["slug"]) else None
        if (
            not setting
            or self.path != f"/ops-pool-api/{cfg['slug']}/{suffix}"
            or self.headers.get_all("Origin", []) != ["https://" + PORTAL_HOST]
        ):
            self._send(403, {"ok": False})
            return
        data = self._read_json_body(max_bytes=1024)
        if data is None:
            return
        try:
            with MUTATION_LOCK:
                stamp = portal_admin_roster.access_stamp()
                binding = (self._grant_revision(), stamp)

                def authorized():
                    peer = self._principal()
                    return (
                        peer is not None
                        and peer.get("accessMode") == "https"
                        and peer_policy.can_admin(peer, cfg["slug"])
                        and stack_by_id(cfg["id"]) == cfg
                        and portal_admin_roster.access_stamp() == stamp
                    )

                extra = ()
                if setting is PUBLICATIONS:
                    extra = (publication_options(), self._grant_rights())
                code = setting.save(
                    ops_runtime.pool_ref(cfg), cfg["id"], data, binding, authorized, *extra
                )
        except OSError:
            code = 503
        self._send(code, {"ok": code == 200})

    @staticmethod
    def _limit_fields(data):
        fields = {"pool", "keyId", "policy", "expectedVersion", "requestId"}
        return set(data) in (fields, fields | {"batchVersion"})

    def _limit_grant(self, cfg):
        peer = self._principal()
        if not (
            F.billing
            and peer
            and peer.get("accessMode") == "https"
            and peer_policy.can_admin(peer, cfg["slug"])
            and permissions.permits(peer, "batchLimits")
            and any(permissions.permits(peer, field) for field in issuance.LIMIT_RIGHTS)
            and stack_by_id(cfg["id"]) == cfg
        ):
            return None
        try:
            stamp = portal_admin_roster.access_stamp()
        except OSError:
            return None
        return state_version(
            [LIMIT_BATCH_SALT, ops_runtime.pool_ref(cfg), self._grant_revision(), stamp]
        )

    def _review_limits(self, pool_id):
        cfg = limit_cfg(pool_id)
        grant = self._limit_grant(cfg)
        result = get_key_limits(pool_id)
        if grant and result.get("configVersion") and self._limit_grant(cfg) == grant:
            result["batchVersion"] = state_version([grant, result["configVersion"]])
        return result

    def _apply_limit(self, data, pool_id):
        args = (pool_id, data["keyId"], data["policy"], data["expectedVersion"], data["requestId"])
        target = limit_cfg(pool_id)

        def authorize():
            return (
                F.billing
                and stack_by_id(pool_id) == target
                and self._can_admin_pool(target["slug"])
            )

        if not authorize():
            raise KeyOperationError("授权已变化。", data["requestId"], "failed", 403)
        rights = self._grant_rights()
        if "batchVersion" not in data:
            return mutate_key_limit(*args, authorize=authorize, rights=rights)
        if pool_id != data["pool"] or not isinstance(data["batchVersion"], str):
            raise ValueError("invalid batch")

        def current(cfg, meta):
            grant = self._limit_grant(cfg)
            if not grant:
                return False
            native = read_api_keys(cfg["configPath"])
            notes = meta.get(str(cfg["id"]), {})
            mid = member_identity.link_id(notes.get(data["keyId"]))
            if (
                not member_identity.active_member(meta, mid)
                or sum(member_identity.link_id(notes.get(key_id(k))) == mid for k in native) != 1
            ):
                return False
            directory = key_issuance.versions(cfg, meta, native)["configVersion"]
            return data["batchVersion"] == state_version([grant, directory])

        try:
            return mutate_key_limit(*args, batch_guard=current, authorize=authorize, rights=rights)
        except KeyOperationError as exc:
            exc.target = dict(pool=pool_id, keyId=data["keyId"])
            raise

    def _read_template(self, cfg):
        peer = self._principal()
        if not (
            cfg
            and F.keys
            and F.billing
            and F.billing_sync
            and any(permissions.permits(peer, field) for field in issuance.LIMIT_RIGHTS)
            and (permissions.permits(peer, "template") or permissions.permits(peer, "issue"))
        ):
            self._send(403, {"ok": False})
            return
        try:
            data = key_issuance.template(cfg, load_key_meta(strict=True))
        except Exception:
            self._send(503, {"ok": False, "error": "template unavailable"})
            return
        self._send(200, dict(ok=True, pool=cfg["id"], **data))

    def _issue_command(self, suffix, cfg=None):
        owner_path = cfg is None
        if owner_path:
            self._response_scope = "global"
            if self._access_role() != "full-admin":
                self._send(403, {"ok": False})
                return
        data = self._read_json_body()
        if data is None:
            return
        if owner_path:
            cfg = stack_by_id(data.get("pool"))
        if not cfg or data.get("pool") != cfg["id"]:
            self._send(403, {"ok": False})
            return
        required = {
            "keys/create": ("issue",),
            "keys/rotate": ("issue", "revoke"),
            "keys/template": ("template",),
            "members/link": ("linkMember",),
            "operations": (),
        }[suffix]

        def authorize():
            return bool(
                stack_by_id(cfg["id"]) == cfg
                and self._can_admin_pool(cfg["slug"])
                and permissions.permits(self._principal(), *required)
            )

        try:
            if not data.get("requestId"):
                raise ValueError("missing request ID")
            request = normalize_request_id(data["requestId"])
            base = {"pool", "requestId"}
            with MUTATION_LOCK:
                if not authorize() or (suffix not in ("operations", "members/link") and not F.keys):
                    self._send(403, {"ok": False})
                    return
                rights = self._grant_rights()
                if suffix == "members/link":
                    if not F.members:
                        self._send(403, {"ok": False})
                        return
                    result = link_member(cfg, data, authorize, rights)
                elif suffix == "operations":
                    if set(data) != base | {"action"}:
                        raise ValueError("unexpected receipt fields")
                    if data["action"] in ("budget", "concurrency"):
                        issuance.require(
                            rights, "limits" if data["action"] == "budget" else "concurrency"
                        )
                    result = key_issuance.receipt(
                        cfg,
                        load_key_meta(strict=True),
                        request_actor.get(),
                        data["action"],
                        request,
                    )
                elif suffix == "keys/template":
                    if not (
                        F.billing and F.billing_sync and issuance.LIMIT_RIGHTS.intersection(rights)
                    ):
                        self._send(403, {"ok": False})
                        return
                    if set(data) != base | {"templateVersion", "template"}:
                        raise ValueError("unexpected template fields")
                    meta = load_key_meta(strict=True)
                    if pending_key_write(meta, cfg["id"]):
                        raise KeyOperationError(POOL_HELD, request, "failed", code="pool-held")
                    current = key_issuance.template(cfg, meta)
                    if current["templateVersion"] != data["templateVersion"]:
                        raise PolicyConflict("changed")
                    data["template"] = issuance.merge_policy(
                        current["template"], data["template"], rights
                    )
                    if key_issuance.update_template(cfg, meta, data):
                        if data["template"].get("amount") is not None:
                            plugin = active_billing(billing_request(cfg, "GET", PLUGINS))
                            api = BillingAPI().observe(plugin)
                            if not api.budgets:
                                raise KeyOperationError(
                                    "美元预算需要 Billing 1.4.13 或更高版本。",
                                    request,
                                    "conflict",
                                    code="billing-cycle",
                                )
                            api.issuance(data["template"])
                        if not authorize():
                            self._send(403, {"ok": False})
                            return
                        save_key_meta(meta)
                        meta = load_key_meta(strict=True)
                        if key_issuance.template(cfg, meta)["template"] != issuance.normalize(
                            data["template"]
                        ):
                            raise RuntimeError("template not confirmed")
                    result = dict(ok=True, pool=cfg["id"], **key_issuance.template(cfg, meta))
                elif suffix == "keys/rotate":
                    fields = base | {"keyId", "configVersion", "templateVersion"}
                    if not fields <= data.keys() <= fields | {"override"}:
                        raise ValueError("unexpected rotation fields")
                    result = mutate_api_key(
                        "rotate",
                        cfg["id"],
                        kid=data["keyId"],
                        request_id=request,
                        issue={
                            k: data[k]
                            for k in ("configVersion", "templateVersion", "override")
                            if k in data
                        },
                        authorize=authorize,
                        rights=rights,
                    )
                else:
                    if (
                        data.keys()
                        - base
                        - {
                            "identity",
                            "note",
                            "memberMode",
                            "memberId",
                            "alias",
                            "fullname",
                            "configVersion",
                            "templateVersion",
                            "override",
                        }
                    ):
                        raise ValueError("unexpected key fields")
                    result = create_member_api_key(
                        cfg["id"], data, cfg["id"], authorize=authorize, rights=rights
                    )
        except member_identity.NameConflict as exc:
            self._send(
                409, dict(exc.payload(), requestId=data.get("requestId"), operationStatus="failed")
            )
        except KeyOperationError as exc:
            self._send(exc.http_status, exc.payload())
        except PolicyConflict as exc:
            if exc.code in MEMBER_ERRORS or exc.status == 403:
                self._send(
                    exc.status,
                    dict(
                        ok=False,
                        code=exc.code,
                        error=MEMBER_ERRORS.get(exc.code, "授权已变化。"),
                        requestId=data.get("requestId"),
                        operationStatus="failed",
                    ),
                )
                return
            self._send(
                409,
                dict(
                    ok=False,
                    code="changed",
                    requestId=data.get("requestId"),
                    operationStatus="conflict",
                ),
            )
        except (ValueError, KeyError):
            self._send(
                400,
                dict(
                    ok=False,
                    error="invalid business fields",
                    requestId=data.get("requestId"),
                    operationStatus="failed",
                ),
            )
        except Exception:
            self._send(503, {"ok": False, "error": "operation unconfirmed"})
        else:
            self._send(200, result)

    def _deck_action(self, cfg, suffix):
        """Only the selected Deck form may call a typed business action."""
        from . import deck_upstream as actions

        if (
            self.path != f"/ops-pool-api/{cfg['slug']}/{suffix}"
            or self.headers.get_all("X-Ops-Pool", []) != [cfg["slug"]]
            or self.headers.get_all("Origin", []) != ["https://" + PORTAL_HOST]
            or not self._is_portal_request()
        ):
            self._send(403, {"ok": False})
            return
        data = self._read_json_body(max_bytes=65536 if suffix == "upstream" else 2048)
        if data is None:
            return
        peer = self._principal()
        stamp = None

        def authorize():
            current_peer = self._principal()
            return bool(
                current_peer
                and current_peer.get("accessMode") == "https"
                and peer_policy.can_admin(current_peer, cfg["slug"])
                and stack_by_id(cfg["id"]) == cfg
                and (stamp is None or stamp == portal_admin_roster.access_stamp())
            )

        if not peer or not authorize() or data.get("pool") != cfg["id"]:
            self._send(403, {"ok": False})
            return
        access = None
        try:
            if suffix == "keys/reveal":
                actions.check(F.keys and permissions.permits(peer, "keyView"), 403, "denied")
                actions.check(data.keys() == {"pool", "keyId", "memberId", "memberVersion"})
                with MUTATION_LOCK:
                    actions.check(authorize(), 403, "denied")
                    meta = load_key_meta(strict=True)
                    actions.check(not pending_key_write(meta, cfg["id"]), 409, "pending")
                    matches = [
                        key
                        for key in read_api_keys(cfg["configPath"])
                        if key_id(key) == data["keyId"]
                    ]
                    actions.check(len(matches) == 1, 409, "changed")
                    note = key_meta_for(cfg["id"], matches[0], meta)
                    for field in ("memberId", "memberVersion"):
                        actions.check(
                            type(note.get(field)) is type(data[field])
                            and note.get(field) == data[field],
                            409,
                            "changed",
                        )
                    result = {"secret": matches[0]}
            else:
                actions.check(F.native and F.native_write, 403, "denied")
                grants = set(
                    permissions.ALL if peer["globalAdmin"] else peer.get("permissions", ())
                )
                if not F.quota_guard:
                    grants.discard("guard")
                    grants.discard("guardDisable")
                action = actions.validate(data, cfg, grants)
                with actions.command_lock(action, MUTATION_LOCK):
                    actor = peer["memberId"]
                    # An identical grant reissued later is a new approval.
                    stamp = portal_admin_roster.access_stamp()
                    actor = (actor, stamp)
                    actions.check(authorize(), 403, "denied")
                    actions.check(
                        not pending_key_write(load_key_meta(strict=True), cfg["id"]), 409, "pending"
                    )
                    secret = read_env_value(
                        os.path.join(os.path.dirname(cfg["keeperDataDir"]), ".env"),
                        "CPA_MANAGEMENT_KEY",
                    )
                    actions.check(secret, 503, "unavailable")
                    access = actions.Access(
                        cfg,
                        actor,
                        grants,
                        secret,
                        authorize,
                        F.billing,
                        owner=peer["globalAdmin"],
                        shared=sum(p["port"] == cfg["port"] for p in CLIPROXY_STACKS) != 1,
                    )
                    result = actions.perform(access, data)
            actions.check(authorize(), 403, "denied")
        except actions.Refused as exc:
            self._send(exc.code, {"ok": False}, deck_result={"reason": exc.reason})
            return
        except Exception:
            reason = "unconfirmed" if access and access.dispatched else "unavailable"
            self._send(502, {"ok": False}, deck_result={"reason": reason})
            return
        finally:
            if access and access.dispatched and action in actions.WRITES:
                invalidate_status_cache()
        self._send(200, {"ok": True}, deck_result=result)

    def _connect_codex(self, cfg):
        if (
            not F.native
            or not F.native_write
            or self.path != f"/ops-pool-api/{cfg['slug']}/codex/connect"
            or self.headers.get_all("Origin", []) != ["https://" + PORTAL_HOST]
        ):
            self._send(403, {"ok": False})
            return
        actor = (self._principal() or {}).get("memberId")
        data = self._read_json_body(max_bytes=10240)
        if data is None:
            return

        def authorize():
            peer = self._principal()
            return bool(
                peer
                and peer.get("accessMode") == "https"
                and peer.get("memberId") == actor
                and peer_policy.can_admin(peer, cfg["slug"])
                and permissions.permits(peer, "oauth")
                and stack_by_id(cfg["id"]) == cfg
            )

        try:
            # Device authorization can wait for the upstream. Only dispatching
            # a pasted code needs to serialize with administrator edits.
            call = pool_cpa_call(cfg)

            def send(path, method, body):
                if stack_by_id(cfg["id"]) != cfg:
                    raise codex_login.Refused("expired")
                return call(path, method, body)

            with MUTATION_LOCK if data.get("phase") == "callback" else contextlib.nullcontext():
                reply = CODEX_LOGINS.perform(cfg, actor, data, authorize, send, managed=True)
            if reply["loginStatus"] == "ready" and login_near_maintenance(
                CONFIG, reply["loginExpiresIn"]
            ):
                reply["loginMaintenance"] = True
            if reply["loginStatus"] in ("connected", "complete", "review"):
                invalidate_status_cache()
        except codex_login.Refused as exc:
            body, status = exc.response()
            self._send(status, body)
        except Exception:
            reason = "unavailable" if data.get("phase") == "start" else "unknown"
            self._send(503, {"ok": False, "loginStatus": reason})
        else:
            self._send(200, {"ok": True, **reply})

    def _native_management(self):
        parsed = urlparse(self.path)
        scoped = re.fullmatch(
            rf"/pool-native/({POOL_PATH_PATTERN})(/v[08]/management/.*)", parsed.path
        )
        if not scoped:
            return False
        self._pool_scope = None
        cfg = stack_by_id(scoped[1])
        native_path = scoped[2]
        if not cfg or self._access_role() != "full-admin" or not self._can_admin_pool(cfg["slug"]):
            self._send(403, {"ok": False, "error": "owner access required"})
            return True
        if self._is_portal_request() and not self._require_management_origin():
            return True
        self._native_cfg = cfg
        self._native_portal = bool(
            scoped
            and self._is_portal_request()
            and self.headers.get_all("X-Ops-Pool", []) == [cfg["slug"]]
            and (self._principal() or {}).get("accessMode") == "https"
        )
        if parsed.params or not self._native_portal:
            self._send(403, {"ok": False, "error": "pool mismatch"})
            return True
        original = self.path
        self.path = native_path + ("?" + parsed.query if parsed.query else "")
        try:
            secret = read_env_value(
                os.path.join(os.path.dirname(cfg["keeperDataDir"]), ".env"), "CPA_MANAGEMENT_KEY"
            )
            if self._native_portal:
                with MUTATION_LOCK if self.command != "GET" else contextlib.nullcontext():
                    if self.command != "GET" and pending_key_write(
                        load_key_meta(strict=True), cfg["id"]
                    ):
                        raise native_management.NativeError(
                            409, "本池有待核对的写入，请先检查操作记录"
                        )
                    if native_management.portal_request(self, secret, cfg):
                        return True
            if self.command.upper() != "GET":
                version, suffix, _ = native_management._parse_target(native_path)
                kind, _ = native_management._route(version, suffix, self.command.upper())
                if kind == "keys":
                    raise native_management.NativeError(403, "use the pool Ops Key transaction")

            def transport(method, target, body, content_type, upstream_secret, headers):
                def send():
                    if not self._can_admin_pool(cfg["slug"]):
                        raise native_management.NativeError(
                            403, "pool administrator access revoked"
                        )
                    checked_body = body
                    target_path = urlparse(target).path
                    if method != "GET" and "/management/plugins/cpa-key-billing/" in target_path:

                        def provider_source():
                            status, _, raw = native_management._forward(
                                "GET",
                                "/v8/management/config/api-keys",
                                b"",
                                "application/json",
                                upstream_secret,
                                headers,
                                upstream_port=cfg["port"],
                            )
                            if status != 200:
                                raise native_management.NativeError(
                                    503, "current pool provider metadata unavailable"
                                )
                            return native_management._parse_json(raw)

                        checked_body = native_management.guarded_billing_body(
                            method,
                            target,
                            body,
                            key_source=lambda: (
                                read_api_keys(cfg["configPath"]),
                                cpa_api_keys(cfg),
                            ),
                            provider_source=provider_source,
                        )
                        # Source reads can outlive the grant that authorized the request.
                        if not self._can_admin_pool(cfg["slug"]):
                            raise native_management.NativeError(
                                403, "pool administrator access revoked"
                            )
                    return native_management._forward(
                        method,
                        target,
                        checked_body,
                        content_type,
                        upstream_secret,
                        headers,
                        upstream_port=cfg["port"],
                    )

                # Native Billing and Ops share the existing mutation boundary.
                # A fixed-provider balance HTTP read holds no ledger/config lock.
                if (
                    method != "GET"
                    and "/management/plugins/cpa-key-billing/" in urlparse(target).path
                ):
                    with MUTATION_LOCK:
                        response = send()
                else:
                    response = send()
                if not self._can_admin_pool(cfg["slug"]):
                    raise native_management.NativeError(403, "pool administrator access revoked")
                return response

            def check_pending():
                if stack_by_id(cfg["id"]) != cfg or not self._can_admin_pool(cfg["slug"]):
                    raise native_management.NativeError(403, "Pool access changed")
                if pending_key_write(load_key_meta(strict=True), cfg["id"]):
                    raise native_management.NativeError(409, "本池有待核对的写入，请先检查操作记录")

            native_management.proxy_request(
                self, secret, transport=transport, preflight=check_pending
            )
        except native_management.NativeError as error:
            self._send(error.status, {"ok": False, "error": error.message})
        except Exception:
            self._send(503, {"ok": False, "error": "pool management unavailable"})
        finally:
            self.path = original
            if self.command == "PATCH" and native_path.endswith(
                ("/credentials/status", "/auth-files/status")
            ):
                invalidate_status_cache()
        return True

    def _keeper_page(self, parsed):
        match = re.fullmatch(
            rf"/ops-pool-api/({POOL_PATH_PATTERN})/keeper-native/(.*)", parsed.path
        )
        if not match:
            return False
        cfg = stack_by_id(match[1])
        if (
            not cfg
            or self._access_role() != "full-admin"
            or parsed.params
            or not self._is_portal_request()
            or self.headers.get_all("X-Ops-Pool", []) != [cfg["slug"]]
            or (self._principal() or {}).get("accessMode") != "https"
        ):
            self._send(403, {"ok": False, "error": "portal access required"})
            return True
        if not self._authorize_pool(cfg, parsed.query):
            return True
        path = match[2]
        method = self.command
        # Keeper encodes email filenames with encodeURIComponent. Normalize only
        # the two safe escaped ID characters, before both the lock and the proxy.
        if method == "PATCH" and path.startswith(("api/v1/credentials/", "api/v1/ai-providers/")):
            path = path.replace("%40", "@").replace("%2B", "+").replace("%2b", "+")
        route = path.removeprefix("api/v1/")
        peer = self._principal()
        required = keeper_scope.required(method, route)
        if required is None or not permissions.permits(peer, *required):
            self._send(403, {"ok": False, "error": "Keeper operation denied"})
            return True
        body = None
        if method != "GET":
            if (
                not path.startswith("api/v1/")
                or not self.headers.get("Origin")
                or not keeper_scope.target(method, route, parsed.query, keeper_native._REPORTS)
            ):
                self._send(403, {"ok": False, "error": "Keeper operation denied"})
                return True
            if keeper_scope.empty_body(method, route):
                if self.headers.get("Transfer-Encoding") or self.headers.get_all(
                    "Content-Length", []
                ) not in ([], ["0"]):
                    self._send(400, {"ok": False, "error": "Unexpected body"})
                    return True
            else:
                body = self._read_json_body(max_bytes=1024 * 1024)
                if body is None:
                    return True
        try:
            if method == "GET" and path in (
                "api/v1/usage/events/export",
                "api/v1/usage/events/live",
            ):
                keeper_native.stream(self, cfg, route, parsed.query, usage_keeper_session)
                return True
            edit = contextlib.nullcontext()
            targets = None
            if method in ("PATCH", "DELETE") and route.startswith("credentials"):
                parts = route.split("/")
                targets = [parts[1]] if len(parts) == 3 else (body or {}).get("names")
                if not isinstance(targets, list) or not targets:
                    raise keeper_scope.KeeperViewError(400, "请先选择账号。")
                edit = (
                    quota_guard.pool_lock(cfg["id"])
                    if self._access_role() == "full-admin"
                    or (
                        method == "PATCH"
                        and route.endswith("/status")
                        and permissions.permits(
                            peer, "guardDisable", "accountEnable", "resumePaused"
                        )
                    )
                    else quota_guard.delegated_edit(cfg, targets)
                )
            try:
                with edit:
                    result = keeper_native.fetch(
                        cfg,
                        f"/ops-pool-api/{cfg['slug']}/keeper-native",
                        path,
                        parsed.query,
                        usage_keeper_session,
                        body,
                        method=method,
                        authorized=lambda: self._can_admin_pool(cfg["slug"]),
                    )
                    if targets and result and (method == "DELETE" or route.endswith("/status")):
                        invalidate_status_cache()
                        names, index = keeper_scope.confirmed_credentials(
                            route, body, targets, result[1]
                        )
                        quota_guard.operator_changed(cfg["id"], names, index)
            except quota_guard.ProtectedAccount as exc:
                raise keeper_scope.KeeperViewError(403, str(exc)) from exc
            if result and method != "GET" and route.startswith("pricing/"):
                emit_event(
                    "keeper_pricing",
                    cfg["id"],
                    "accepted",
                    {"title": "Keeper 价格操作已受理", "detail": method + " " + route},
                )
        except keeper_scope.KeeperViewError as exc:
            if self._can_admin_pool(cfg["slug"]):
                # Only local text and a bounded Keeper error code, never its raw response.
                self._pool_scope = None
                self._send(
                    exc.status,
                    {"ok": False, "error": exc.message, "message": exc.message, "code": exc.code},
                )
            else:
                self._send(403, {"ok": False, "error": "access revoked"})
            return True
        except Exception:
            self._send(503, {"ok": False, "error": "Keeper operation unavailable"})
            return True
        if not result:
            self._send(403, {"ok": False, "error": "Keeper operation denied"})
            return True
        if not self._can_admin_pool(cfg["slug"]):
            self._send(403, {"ok": False, "error": "access revoked"})
            return True
        mime, raw = result
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "private, no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
        )
        self.end_headers()
        self.wfile.write(raw)
        return True

    def do_GET(self):
        self._reset_scope()
        if not self._admit():
            return
        if self._retired_pool_route():
            return
        if self._native_management():
            return
        parsed = urlparse(self.path)
        asset = workspace.route(parsed.path)
        if asset:
            workspace.serve(self, *asset, parsed.query)
            return
        if self._keeper_page(parsed) or self._portal_dispatch(parsed.path, parsed.query):
            return
        if parsed.path == "/ops-api/maintenance":
            self._portal_maintenance()
            return
        if parsed.path == "/ops-api/pools":
            self._portal_pools()
            return
        if parsed.path == "/ops-api/admins":
            self._portal_administrators()
            return
        if parsed.path == "/ops-api/account-security":
            self._portal_account_security()
            return
        if parsed.path == "/ops-access":
            self._response_scope = "access"
            if not peer_policy.admin_slugs(self._principal()):
                self._send(403, {"ok": False, "error": "administrator access required"})
            elif self._require_management_origin():
                # _send rechecks the current grant and builds the response once.
                self._send(200, {})
            return
        if parsed.path == "/ops-api/keys/template":
            self._response_scope = "global"
            if self._access_role() != "full-admin":
                self._send(403, {"ok": False})
            elif self._require_management_origin():
                values = parse_qs(parsed.query, keep_blank_values=True).get("pool", [])
                self._read_template(stack_by_id(values[0]) if len(values) == 1 else None)
            return
        cfg, suffix = self._pool_route(parsed.path)
        if cfg:
            if not self._authorize_pool(cfg, parsed.query):
                return
            try:
                if suffix == "status":
                    self._send_status(parsed, build_pool_status_payload, cfg)
                elif suffix == "latency":
                    self._send_latency(parsed, cfg)
                elif suffix == "operations":
                    self._send(200, pool_operations_snapshot(cfg))
                elif suffix == "keys":
                    # Keep private metadata separate from the response. Project
                    # keys and people from one snapshot, even during a slow read.
                    meta = load_key_meta(strict=True)
                    native = read_api_keys(cfg["configPath"])
                    result = {
                        "ok": True,
                        "pool": cfg["id"],
                        "_includeMembers": True,
                        "writePending": pending_key_write(meta, cfg["id"]),
                        **key_issuance.versions(cfg, meta, native),
                        "canIssueFromTemplate": can_issue_from_template(cfg, meta),
                    }
                    if parse_qs(parsed.query).get("view") != ["members"]:
                        result["keys"] = key_directory_for_stack(cfg, api_keys=native, meta=meta)
                    self._send(200, result, member_meta=meta)
                elif suffix == "keys/template":
                    self._read_template(cfg)
                elif suffix == "keys/limits":
                    if not issuance.LIMIT_RIGHTS.intersection(self._grant_rights()):
                        self._send(403, {"ok": False})
                        return
                    self._send(200, self._review_limits(cfg["id"]))
                elif suffix == "models" and self._access_role() == "full-admin" and F.native:
                    # The native UI asks its root origin for /v1/models. Never trust a
                    # browser-supplied key or base URL when selecting this pool.
                    keys = read_api_keys(cfg["configPath"])
                    # Match the native admin catalog even if the first key has routing restrictions.
                    probe = (
                        model_count_probe(
                            cfg["apiExternalUrl"] + "/models", keys[0], full_catalog=True
                        )
                        if keys
                        else None
                    )
                    if probe is not None and not probe.get("validList"):
                        self._send(503, {"ok": False, "error": "model list unavailable"})
                    else:
                        ids = (probe or {}).get("ids", [])
                        self._send(
                            200,
                            {"ok": True, "object": "list", "data": [{"id": name} for name in ids]},
                        )
                else:
                    self._send(404, {"ok": False, "error": "not found"})
            except native_management.NativeError as error:
                self._send(error.status, {"ok": False, "error": error.message})
            except Exception:
                self._send(503, {"ok": False, "error": "pool data unavailable"})
            return
        if parsed.path.startswith("/ops-api/") or parsed.path in ("/status", "/keys"):
            self._response_scope = "global"
        super().do_GET()

    def do_POST(self):
        self._reset_scope()
        if not self._admit():
            return
        if self.path == "/_ops/reload-pools":
            self._reload_pools()
            return
        if self._retired_pool_route():
            return
        if self._native_management():
            return
        parsed = urlparse(self.path)
        if self._keeper_page(parsed):
            return
        if parsed.path == "/ops-api/maintenance":
            self._portal_maintenance()
            return
        if parsed.path == "/ops-api/pools":
            self._portal_pools()
            return
        if parsed.path == "/ops-api/admins":
            self._portal_administrators()
            return
        if parsed.path == "/ops-api/quota/guard":
            self._response_scope = "global"
            if (
                not self._is_portal_request()
                or self._access_role() != "full-admin"
                or self.headers.get_all("Origin", []) != ["https://" + PORTAL_HOST]
            ):
                self._send(403, {"ok": False, "error": "请在有管理权限的号池内设置账号自动启停。"})
                return
            if parsed.query or parsed.params:
                self._send(400, {"ok": False, "error": "请在当前号池内操作。"})
                return
            data = self._read_json_body(max_bytes=1024)
            if data is not None:
                with MUTATION_LOCK:
                    if self._access_role() != "full-admin":
                        self._send(403, {"ok": False})
                        return
                    status, result = update_quota_guard(
                        data, lambda: self._access_role() == "full-admin"
                    )
                self._send(status, result)
            return
        if parsed.path == "/ops-api/members/delete":
            self._response_scope = "global"
            self._remove_portal_member()
            return
        if parsed.path == "/ops-api/members/update":
            self._response_scope = "global"
            if self._access_role() != "full-admin":
                self._send(403, {"ok": False, "error": "global administrator required"})
                return
            data = self._read_json_body()
            if data is not None:
                self._update_portal_member(data)
            return
        commands = ("operations", "keys/rotate", "keys/create", "keys/template", "members/link")
        if parsed.path.startswith("/ops-api/") and parsed.path[9:] in commands:
            self._issue_command(parsed.path[9:])
            return
        cfg, suffix = self._pool_route(parsed.path)
        if not cfg:
            self._response_scope = "global"
            super().do_POST()
            return
        if not self._authorize_pool(cfg, parsed.query):
            return
        if suffix in commands:
            self._issue_command(suffix, cfg)
            return
        if suffix in ("upstream", "keys/reveal"):
            self._deck_action(cfg, suffix)
            return
        if suffix in ("quota/notice", "quota/weekly", "quota/display"):
            self._configure_display(cfg, suffix)
            return
        if suffix == "profile":
            self._pool_profile(cfg)
            return
        required = permissions.ROUTES.get(suffix)
        if suffix == "keys/limits":
            if not issuance.LIMIT_RIGHTS.intersection(self._grant_rights()):
                self._send(403, {"ok": False, "error": "pool operation denied"})
                return
        elif suffix not in ("quota/guard", "quota/reset") and (
            not required or not permissions.permits(self._principal(), required)
        ):
            self._send(403, {"ok": False, "error": "pool operation denied"})
            return
        if suffix == "members/delete":
            self._remove_portal_member(cfg)
            return
        if suffix == "members/update":
            data = self._read_json_body()
            if data is not None:
                self._update_portal_member(data, cfg)
            return
        if suffix == "quota/guard":
            if (
                not F.quota_guard
                or self.path != f"/ops-pool-api/{cfg['slug']}/quota/guard"
                or self.headers.get_all("Origin", []) != ["https://" + PORTAL_HOST]
            ):
                self._send(403, {"ok": False})
                return
            actor = (self._principal() or {}).get("memberId")
            data = self._read_json_body(max_bytes=1024)
            if data is None:
                return

            def authorize_guard():
                peer = self._principal() or {}
                return (
                    actor
                    and peer.get("memberId") == actor
                    and peer.get("accessMode") == "https"
                    and peer_policy.can_admin(peer, cfg["slug"])
                    and permissions.permits(
                        peer, "guard" if data.get("action") == "enable" else "guardDisable"
                    )
                    and (
                        data.get("action") != "disable-resume"
                        or permissions.permits(peer, "accountEnable", "resumePaused")
                    )
                    and stack_by_id(cfg["id"]) == cfg
                )

            if not authorize_guard() or data.get("pool") != cfg["id"]:
                self._send(403, {"ok": False})
                return
            status, result = update_quota_guard(data, authorize_guard)
            self._send(status, result)
            return
        if suffix == "codex/connect":
            self._connect_codex(cfg)
            return
        if suffix == "quota/reset":
            if not F.banked_reset or self.path != "/ops-pool-api/" + cfg["slug"] + "/quota/reset":
                self._send(404, {"ok": False})
                return
            if self.headers.get_all("Origin", []) != ["https://" + PORTAL_HOST]:
                self._send(403, {"ok": False})
                return
            actor = (self._principal() or {}).get("memberId")
            data = self._read_json_body(max_bytes=1024)
            if data is None:
                return

            def authorize_reset():
                peer = self._principal()
                return bool(
                    peer
                    and peer.get("accessMode") == "https"
                    and peer.get("memberId") == actor
                    and peer_policy.can_admin(peer, cfg["slug"])
                    and (
                        permissions.permits(peer, "reset")
                        or data.get("phase") == "check"
                        and permissions.permits(peer, "resetCheck")
                    )
                    and stack_by_id(cfg["id"]) == cfg
                )

            if not authorize_reset():
                self._send(403, {"ok": False})
                return
            try:
                reply = reset_client(cfg).redeem(data, actor, authorize_reset)
            except banked.Refused as exc:
                reason = str(exc)
                code = {"forbidden": 403, "invalid": 400}.get(reason, 409)
                self._send(code, {"ok": False, "resetStatus": reason})
            except Exception:
                self._send(
                    503,
                    {
                        "ok": False,
                        "resetStatus": "unknown" if data.get("phase") == "apply" else "unavailable",
                    },
                )
            else:
                if reply["resetStatus"] in ("reset", "recovery") and QUOTA_REFRESH_ENABLED:
                    # Only the existing bulk cache and guard can resume an automatic pause.
                    try:
                        start_quota_refresh(cfg, trigger="manual")
                    except Exception:
                        pass
                self._send(200, {"ok": True, **reply})
            return
        if suffix in ("quota/refresh", "diagnostics"):
            if suffix == "diagnostics" and not permissions.permits(
                self._principal(), "diagnostics"
            ):
                self._send(403, {"ok": False})
                return
            data = self._read_json_body()
            if data is None or not self._authorize_pool(cfg, parsed.query, data):
                return
            if set(data) - {"pool", "requestId"}:
                self._send(400, {"ok": False, "error": "invalid pool operation fields"})
                return
            if suffix == "quota/refresh":
                if not QUOTA_REFRESH_ENABLED:
                    self._send(
                        503,
                        {
                            "ok": False,
                            "error": "quota refresh disabled",
                            "refresh": snapshot_quota_refresh_state(cfg["id"]),
                        },
                    )
                    return
                started, state = start_quota_refresh(cfg, trigger="manual")
                self._send(
                    200 if started else (409 if state.get("refreshing") else 503),
                    {"ok": started, "started": started, "pool": cfg["id"], "refresh": state},
                )
            else:
                try:
                    request_id = normalize_request_id(data.get("requestId"))
                    job = ops_runtime.submit_diagnostic(cfg, request_id, read_api_keys)
                except ValueError:
                    self._send(400, {"ok": False, "error": "invalid diagnostic operation"})
                    return
                self._send(
                    200 if job.get("startFailed") else 202,
                    {"ok": True, "pool": cfg["id"], "job": job},
                )
            return
        if suffix not in ("keys/delete", "keys/limits"):
            self._send(403, {"ok": False, "error": "pool business operation required"})
            return
        data = self._read_json_body()
        if data is None or not self._authorize_pool(cfg, parsed.query, data):
            return
        try:
            with MUTATION_LOCK:
                if not self._authorize_pool(cfg, parsed.query, data):
                    return
                if suffix == "keys/delete":
                    if set(data) - {"pool", "keyId", "requestId"}:
                        raise ValueError("unexpected key fields")
                    result = delete_api_key(
                        cfg["id"],
                        data.get("keyId"),
                        data.get("requestId"),
                        authorize=lambda: (
                            stack_by_id(cfg["id"]) == cfg
                            and self._can_admin_pool(cfg["slug"])
                            and permissions.permits(self._principal(), "revoke")
                        ),
                    )
                else:
                    if not self._limit_fields(data):
                        raise ValueError("unexpected quota fields")
                    result = self._apply_limit(data, cfg["id"])
        except KeyOperationError as error:
            self._send(error.http_status, error.payload())
        except native_management.NativeError as error:
            self._send(error.status, {"ok": False, "error": error.message})
        except member_identity.NameConflict as error:
            self._send(
                409,
                dict(error.payload(), requestId=data.get("requestId"), operationStatus="failed"),
            )
        except (ValueError, KeyError) as error:
            failure = {"ok": False, "error": "invalid business fields"}
            if suffix in ("keys/create", "keys/delete") and isinstance(error, ValueError):
                failure.update(requestId=data.get("requestId"), operationStatus="failed")
            self._send(400, failure)
        except Exception:
            self._send(503, {"ok": False, "error": "operation unconfirmed"})
        else:
            self._send(200, result)

    def do_PUT(self):
        self._reset_scope()
        if not self._admit():
            return
        if self._retired_pool_route():
            return
        if not self._keeper_page(urlparse(self.path)) and not self._native_management():
            self._send(405, {"ok": False, "error": "method not allowed"})

    def do_PATCH(self):
        self.do_PUT()

    def do_DELETE(self):
        self.do_PUT()

    def do_OPTIONS(self):
        self._reset_scope()
        if not self._admit():
            return
        self._send(405, {"ok": False, "error": "method not allowed"})


class ManagedServer(ThreadingHTTPServer):
    """Cap workers even when a slow native request overlaps a monitoring refresh."""

    request_queue_size = 64

    def __init__(self, *args, max_workers=48, **kwargs):
        self._capacity = threading.BoundedSemaphore(max_workers)
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):
        if not self._capacity.acquire(blocking=False):
            try:
                # Closing before the first request bytes arrive can turn the
                # 503 into a TCP reset. Wait for a single chunk or the next
                # connection, whichever comes first. Never tie up a worker.
                ready, _, _ = select.select([request, self.socket], [], [], 0.075)
                request.setblocking(False)
                if request in ready:
                    request.recv(16384)
                request.sendall(
                    b"HTTP/1.1 503 Service Unavailable\r\nConnection: close\r\nRetry-After: 2\r\nContent-Length: 0\r\n\r\n"
                )
            except OSError:
                pass
            finally:
                self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self._capacity.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._capacity.release()

    def handle_error(self, request, client_address):
        # Tracebacks can include upstream response bodies and request URLs.
        print("Managed HTTP request interrupted", file=sys.stderr)


def serve():
    with ManagedServer((HOST, PORT), Handler) as httpd:
        # Only after owning the listener can this process recover interrupted diagnostics.
        existing = Path(ops_runtime.DB_PATH).is_file()
        PUBLICATIONS.initialize(
            (ops_runtime.pool_ref(cfg), publication_options())
            for cfg in CLIPROXY_STACKS
            if existing and PUBLIC.includes(cfg["slug"])
        )
        if F.quota_refresh:
            start_quota_scheduler()
        if F.monitor:
            ops_runtime.start_monitor(
                build_status_payload,
                reconcile_billing_membership,
                (lambda: incidents.poll(CLIPROXY_STACKS)) if F.host else None,
                check_members=reconcile_members,
            )
        httpd.serve_forever()
