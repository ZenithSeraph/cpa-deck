"""Local resources for one registry transaction. Only the root pool worker calls this."""

import hashlib
import http.client
import json
import os
import re
import secrets
import socket
import stat
import subprocess
import time
from pathlib import Path

import bcrypt
import yaml

from ..billing_compat import BillingAPI
from ..cpa_api import KEYS, PLUGINS, active_billing, billing_key_active
from . import provider_checks, storage
from .pool_registry import active_pools, validate_registry
from .settings import current

CONFIG = current()
S, P = CONFIG.site, CONFIG.paths

ROOT = Path("/")
PLUGIN = "cpa-key-billing"
BRIDGE = S.bridge
_pending = {}


def _require(condition, message):
    if not condition:
        raise RuntimeError(message)


def _run(command, *args):
    # Never include child output in job records. The arguments never contain secrets.
    try:
        result = subprocess.run(["/usr/bin/" + command, *args], capture_output=True, timeout=130)
    except OSError as exc:
        if storage.reason(exc):
            raise storage.StorageError(storage.reason(exc)) from None
        raise RuntimeError(f"{command} {args[0]} 执行失败或超时") from None
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{command} {args[0]} 执行失败或超时") from None
    if command == "systemctl" and args[0] == "show" and result.stdout.strip() == b"not-found":
        return "not-found"
    if result.returncode:
        storage.command_failure(result.stderr)
    _require(result.returncode == 0, f"{command} {args[0]} 执行失败")
    return result.stdout.decode().strip()


class _Pool:
    def __init__(self, pool):
        validate_registry({"version": 1, "pools": [dict(pool, enabled=True)]})
        self.slug, self.port = pool["slug"], pool["port"]
        self.keeper_port, self.relay = pool["containerPort"], pool["relayPort"]
        self.external = pool["externalPort"]
        self.config = ROOT / P.config_root.lstrip("/") / self.slug
        self.data = ROOT / P.data_root.lstrip("/") / self.slug
        self.static = ROOT / P.native_root.lstrip("/") / self.slug
        self.keeper = ROOT / P.keeper_root.lstrip("/") / f"cpa-usage-keeper-{self.port}"
        self.dirs = (self.config, self.data, self.static, self.keeper)
        self.units = tuple(
            ROOT / "etc/systemd/system" / (self.slug + suffix)
            for suffix in (".service", "-relay.service")
        )
        self.names = [unit.name for unit in self.units]
        self.binary = self.data / "plugins" / (PLUGIN + ".so")
        self.ledger = self.data / "billing/key-billing-v1.db"
        self.page = self.static / "management.html"
        self.compose = self.keeper / "compose.yaml"
        self.cpa_cmd = f"{P.cpa_binary} -config {self.config}/config.yaml"
        self.relay_cmd = (
            f"/usr/bin/socat TCP-LISTEN:{self.relay},bind={BRIDGE},reuseaddr,fork "
            f"TCP:127.0.0.1:{self.port}"
        )


def _trusted(path, directory=False):
    info = path.lstat()
    _require(
        path.resolve() == path
        and info.st_uid == 0
        and not info.st_mode & 0o022
        and (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)),
        "号池文件归属或权限异常",
    )


def _artifacts(target):
    # Only the installed release files and an immutable image reference are shared.
    for item in active_pools():
        if item["slug"] == target.slug:
            continue
        source = _Pool(item)
        try:
            for path in (source.binary, source.page, source.compose):
                _trusted(path)
            image = json.loads(source.compose.read_bytes())["services"]["keeper"]["image"]
            if not re.fullmatch(r"sha256:[a-f0-9]{64}", image):
                continue
            _run("docker", "image", "inspect", "--format", "{{.Id}}", image)
            # The image may drop privileges after its entrypoint. Match only its bind-mount UID/GID.
            mount = (source.keeper / "data").lstat()
            if not stat.S_ISDIR(mount.st_mode):
                continue
            with source.binary.open("rb") as stream:
                if stream.read(6) == b"\x7fELF\x02\x01" and source.page.stat().st_size:
                    return source.binary, source.page, image, mount.st_uid, mount.st_gid
        except (OSError, RuntimeError, ValueError, KeyError, TypeError):
            continue
    raise RuntimeError("未找到完整可信的 Billing、管理页及 Keeper 本地镜像")


def _has_keeper(p):
    return p.keeper.name in _run("docker", "ps", "-a", "--format", "{{.Names}}").splitlines()


def _keeper_state(p):
    fmt = "{{json .Mounts}}\n{{json .HostConfig.PortBindings}}\n{{.State.Running}} {{.HostConfig.RestartPolicy.Name}}"
    mounts, ports, state = _run(
        "docker", "container", "inspect", "--format", fmt, p.keeper.name
    ).splitlines()
    _require(
        any(
            m.get("Type") == "bind"
            and m["Destination"] == "/data"
            and m["Source"] == str(p.keeper / "data")
            for m in json.loads(mounts)
        )
        and json.loads(ports).get("8080/tcp")
        == [{"HostIp": "127.0.0.1", "HostPort": str(p.keeper_port)}],
        "同名容器不属于该号池",
    )
    return state


def _check_free(p):
    for host, port in [
        ("127.0.0.1", p.port),
        ("127.0.0.1", p.keeper_port),
        ("127.0.0.1", p.external),
        (BRIDGE, p.relay),
    ]:
        try:
            with socket.socket() as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind((host, port))
        except OSError:
            raise RuntimeError(f"本地端口 {port} 已占用或不可绑定") from None


def _capacity(p, plugin, page):
    storage.check(
        storage.pool_needs(
            p.data,
            p.static,
            p.keeper,
            p.config,
            p.units[0].parent,
            plugin.stat().st_size,
            page.stat().st_size,
            ROOT / "tmp",
        )
    )


def preflight(pool, action, *, first_install=False):
    p = _Pool(pool)
    _require(action in ("create", "enable", "disable"), "号池操作无效")
    if action == "create":
        _require(S.new_port_first <= p.port <= S.new_port_last, "新建号池端口不在分配范围")
        for path in (*p.dirs, *p.units):
            _trusted(path.parent, directory=True)
            _require(not os.path.lexists(path), "号池目录或服务已存在")
        for unit in p.units:
            _require(
                not os.path.lexists(str(unit) + ".d")
                and _run("systemctl", "show", "-p", "LoadState", "--value", unit.name)
                == "not-found",
                "同名系统服务已存在",
            )
        _require(not _has_keeper(p), "同名 Keeper 已存在")
        _check_free(p)
        if not first_install:
            plugin, page, *_ = _artifacts(p)
            _capacity(p, plugin, page)
    else:
        for directory in p.dirs:
            _trusted(directory, directory=True)
        for path, command in zip(p.units, (p.cpa_cmd, p.relay_cmd)):
            _trusted(path)
            _require(
                "ExecStart=" + command in path.read_text().splitlines()
                and _run("systemctl", "show", "-p", "FragmentPath", "--value", path.name)
                == str(path),
                "服务不属于该号池",
            )
        state = _keeper_state(p)
        if action == "enable":
            _require(state.startswith("false "), "Keeper 已在运行")
            _check_free(p)


def _configuration(p, management):
    return {
        "config-version": 8,
        "server": {"host": "127.0.0.1", "port": p.port},
        "management": {
            "allow-remote": True,
            "disable-auto-update-panel": True,
            "secret-key": bcrypt.hashpw(management.encode(), bcrypt.gensalt()).decode(),
        },
        "access": {"api-keys": [f"sk-{p.slug.upper()}-bootstrap-{secrets.token_hex(24)}"]},
        "oauth": {"auth-dir": str(p.data / "auths")},
        "routing": {
            "strategy": "round-robin",
            "cooldown": {"disable-cooling": False},
            "retry": {"request-retry": 5, "max-retry-interval": 30},
        },
        "requests": {
            "streaming": {
                "send-keepalive-before-ft": True,
                "keepalive-seconds": 15,
                "bootstrap-retries": 1,
            },
            "nonstream-keepalive-interval": 10,
            "payload": {
                "filter": [
                    *(
                        {
                            "models": [{"name": pattern, "protocol": "codex"}],
                            "params": ['tools.#(type=="image_generation")#'],
                        }
                        for pattern in CONFIG.gateway.filter_image_tools
                    ),
                    *(
                        [{"models": [{"name": "*"}], "params": ["service_tier"]}]
                        if CONFIG.gateway.disable_fast
                        else []
                    ),
                ]
            },
        },
        "observability": {
            "logs": {
                "request-log": False,
                "debug": False,
                "error-logs-max-files": 10,
                "logging-to-file": False,
                "logs-max-total-size-mb": 200,
            },
            "usage": {"usage-statistics-enabled": True, "redis-usage-queue-retention-seconds": 60},
        },
        "plugins": {
            "enabled": True,
            "dir": str(p.data / "plugins"),
            "configs": {
                PLUGIN: {
                    "enabled": True,
                    "priority": 100,
                    "debug": False,
                    "state_file": str(p.ledger),
                    "allow_unpriced_models": False,
                    "allow_api_key_quota_reset": False,
                    "codex_fast_mode_billing": False,
                    "request_event_retention_days": 30,
                }
            },
        },
    }


def _compose(p, image):
    return {
        "services": {
            "keeper": {
                "container_name": p.keeper.name,
                "image": image,
                "pull_policy": "never",
                "restart": "unless-stopped",
                "network_mode": "bridge",
                "mem_limit": 805306368,
                "cpus": 1.0,
                "extra_hosts": ["host.docker.internal:host-gateway"],
                "env_file": [{"path": str(p.keeper / ".env"), "format": "raw"}],
                "ports": [f"127.0.0.1:{p.keeper_port}:8080"],
                "volumes": [f"{p.keeper}/data:/data"],
                "logging": {"driver": "json-file", "options": {"max-file": "3", "max-size": "50m"}},
            }
        }
    }


def _unit(p, relay):
    if relay:
        dependencies = (
            f"After=network-online.target {p.slug}.service docker.service\n"
            "Wants=network-online.target\nRequires=docker.service"
        )
        service = f"ExecStart={p.relay_cmd}\nSuccessExitStatus=143\nRestart=always\nRestartSec=2s"
    else:
        dependencies = (
            f"After=network.target\nBefore=cliproxy-snapshot.service {S.price_unit}.service"
        )
        service = (
            f"ExecStart={p.cpa_cmd}\nWorkingDirectory={p.data}\nEnvironment=MANAGEMENT_STATIC_PATH={p.static}\n"
            "MemoryHigh=896M\nMemoryMax=1G\nRestart=on-failure\nRestartSec=5"
        )
    name = p.slug + ("-relay" if relay else "")
    return (
        f"[Unit]\nDescription=CLIProxyAPI {name}\n{dependencies}\n\n[Service]\nType=simple\n"
        f"{service}\nStandardOutput=journal\nStandardError=journal\nSyslogIdentifier={name}\n\n"
        "[Install]\nWantedBy=multi-user.target\n"
    )


def _write(path, data, owned=None):
    fd = os.open(
        path,
        os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0),
        0o644 if owned is not None else 0o600,
    )
    with os.fdopen(fd, "wb") as stream:
        if owned is not None:
            owned.append(path)
        stream.write(data if isinstance(data, bytes) else data.encode())


def provision(pool, *, seed=None):
    p = _Pool(pool)
    _require(
        S.new_port_first <= p.port <= S.new_port_last and p.slug not in _pending, "号池创建事务无效"
    )
    plugin, page, image, uid, gid = _artifacts(p) if seed is None else seed
    _capacity(p, plugin, page)
    owned = []
    _pending[p.slug] = {"port": p.port, "paths": owned, "started": False}
    for path in p.dirs:
        path.mkdir(mode=0o700)
        owned.append(path)
    for path in (p.data / "plugins", p.data / "auths", p.data / "billing", p.keeper / "data"):
        path.mkdir(mode=0o700)
    os.chown(p.keeper / "data", uid, gid, follow_symlinks=False)
    management = secrets.token_urlsafe(32)
    config = _configuration(p, management)
    _pending[p.slug]["scope"] = _scope(config["access"]["api-keys"][0])
    _write(p.config / "config.yaml", yaml.safe_dump(config, sort_keys=False))
    _write(p.binary, plugin.read_bytes())
    _write(p.page, page.read_bytes())
    # Nginx aliases this static page. It does not need access to any private directory.
    p.static.chmod(0o755)
    p.page.chmod(0o644)
    _write(p.compose, json.dumps(_compose(p, image), indent=2) + "\n")
    _write(
        p.keeper / ".env",
        f"TZ={S.timezone}\nCPA_BASE_URL=http://host.docker.internal:{p.relay}\n"
        f"REDIS_QUEUE_ADDR=host.docker.internal:{p.relay}\nCPA_MANAGEMENT_KEY={management}\n"
        f"AUTH_ENABLED=true\nLOGIN_PASSWORD={secrets.token_urlsafe(32)}\nAPP_PORT=8080\n"
        "WORK_DIR=/data\nLOG_LEVEL=info\nLOG_FILE_ENABLED=true\nBACKUP_ENABLED=false\n"
        f"BACKUP_INTERVAL=24h\nBACKUP_RETENTION_DAYS=7\nGIN_MODE=release\nAPP_BASE_PATH=/cpa-usage-{p.port}\n",
    )
    for i, unit in enumerate(p.units):
        _write(unit, _unit(p, bool(i)), owned)
        unit.chmod(0o644)
    _run("docker", "compose", "-f", str(p.compose), "config", "--quiet")


def start(pool):
    p = _Pool(pool)
    pending = _pending.get(p.slug)
    if pending:
        _require(pending["port"] == p.port and not _has_keeper(p), "新池资源发生变化")
        pending["started"] = True
    else:
        _keeper_state(p)
    _run("systemctl", "daemon-reload")
    _run("systemctl", "enable", "--now", *p.names)
    if pending:
        _run(
            "docker",
            "compose",
            "-f",
            str(p.compose),
            "up",
            "-d",
            "--no-build",
            "--no-recreate",
            "--pull",
            "never",
            "keeper",
        )
    else:
        # A Keeper update may have replaced the original Compose container.
        _run("docker", "update", "--restart=unless-stopped", p.keeper.name)
        _run("docker", "start", p.keeper.name)


def _disable(p):
    _run("systemctl", "disable", "--now", *p.names)
    for unit in p.names:

        def state(field):
            return _run("systemctl", "show", "-p", field, "--value", unit)

        _require(state("UnitFileState") == "disabled", "号池服务尚未停用")
        active = state("ActiveState")
        # Legacy socat units report 143 for a deliberate SIGTERM.
        if (
            unit == p.names[1]
            and active == "failed"
            and state("ExecMainStatus") == "143"
            and state("MainPID") == "0"
        ):
            _run("systemctl", "reset-failed", unit)
            active = state("ActiveState")
        _require(active == "inactive", "号池服务未正常退出")


def _stop_keeper(p):
    _keeper_state(p)
    _run("docker", "update", "--restart=no", p.keeper.name)
    _run("docker", "stop", "--time", "45", p.keeper.name)
    _require(_keeper_state(p) == "false no", "Keeper 尚未停用")


def stop(pool):
    p = _Pool(pool)
    _stop_keeper(p)
    _disable(p)


def _request(port, path, *, key=None, read_json=False, payload=None, billing=None):
    method = "POST" if payload is not None else "GET"
    headers = {"Authorization": "Bearer " + key} if key else {}
    if billing is not None:
        path, extra = billing.request(method, path)
        headers.update(extra)
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        if payload is not None:
            headers["Content-Type"] = "application/json"
        conn.request(
            method,
            path,
            body=json.dumps(payload).encode() if payload is not None else None,
            headers=headers,
        )
        response = conn.getresponse()
        if response.status == 200 and read_json:
            return json.loads(response.read())
        return response.status
    finally:
        conn.close()


def _ready(p):
    path = f"/cpa-usage-{p.port}"
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            status = _request(p.keeper_port, path + "/api/v1/startup/status", read_json=True)
            phase = status.get("phase") if isinstance(status, dict) else None
            _require(phase != "failed", "Keeper 初始化失败")
            if phase is None:
                # Older Keeper releases advertise readiness using Docker health.
                ready = (
                    _run(
                        "docker",
                        "inspect",
                        "--format",
                        "{{if .State.Health}}{{.State.Health.Status}}{{end}}",
                        p.keeper.name,
                    )
                    == "healthy"
                )
            else:
                ready = phase == "ready" and _request(p.keeper_port, path + "/readyz") == 200
            if (
                ready
                and _request(p.keeper_port, path + "/") == 200
                and _request(p.port, "/management.html") == 200
            ):
                with socket.create_connection((BRIDGE, p.relay), timeout=2):
                    return
        except (OSError, http.client.HTTPException, ValueError):
            pass
        time.sleep(1)
    raise RuntimeError("CPA、Keeper 或中继启动检查超时")


def _scope(key):
    return hashlib.sha256(b"cli-proxy-api:caller-scope:v1\0" + key.encode()).hexdigest()


def _check_keys(p, management, plugin=None):
    keys = _request(p.port, KEYS, key=management, read_json=True)
    _require(
        isinstance(keys, list) and keys and all(isinstance(k, str) and k for k in keys),
        "CPA 原生密钥不可用",
    )
    pending = _pending.get(p.slug)
    if pending:
        # Only seed this transaction's exact bootstrap key, never synchronize a pre-existing pool.
        _require(
            pending["port"] == p.port
            and pending["started"]
            and len(keys) == 1
            and _scope(keys[0]) == pending["scope"],
            "新池初始化密钥回读不一致",
        )
        billing = BillingAPI().observe(plugin)

        def read_keys():
            result = _request(p.port, "/keys", key=management, read_json=True, billing=billing)
            return result["keys"]

        rows = read_keys()
        if rows in ([], None):
            code = _request(
                p.port,
                "/keys/sync",
                key=management,
                payload={"keys": keys, "allow_empty": False},
                billing=billing,
            )
            _require(code in (200, 204), "Billing 初始化密钥同步失败")
            rows = read_keys()
        _require(
            isinstance(rows, list)
            and len(rows) == 1
            and rows[0].get("scope") == pending["scope"]
            and billing_key_active(rows[0]),
            "Billing 初始化密钥回读不一致",
        )
    models = _request(p.port, "/v1/models", key=keys[0], read_json=True)
    _require(provider_checks.catalog_ids(models) is not None, "CPA 模型目录读取失败")


def health(pool):
    verify_pool(_Pool(pool))


def verify_pool(p, *, expected_billing=None):
    _ready(p)
    for unit in p.names:
        _run("systemctl", "is-enabled", "--quiet", unit)
        _run("systemctl", "is-active", "--quiet", unit)
    _require(_keeper_state(p) == "true unless-stopped", "Keeper 运行或自启动状态异常")
    # No redirects, credentials in errors or retrying failed authentication.
    env = p.keeper / ".env"
    _trusted(env)
    keys = [
        line.partition("=")[2].strip().strip("'\"")
        for line in env.read_text().splitlines()
        if line.startswith("CPA_MANAGEMENT_KEY=")
    ]
    _require(len(keys) == 1 and keys[0], "管理密钥配置无效")
    try:
        listing = _request(p.port, PLUGINS, key=keys[0], read_json=True)
        plugin = active_billing(listing)
        ok = (
            plugin is not None
            and plugin.get("path") == str(p.binary)
            and plugin.get("configured") is True
        )
        if ok and expected_billing is not None:
            version, checksum = expected_billing
            ok = (
                plugin.get("registered") is True
                and plugin.get("fused") is False
                and plugin.get("artifact_sha256") == checksum
                and plugin.get("metadata", {}).get("version", "").removeprefix("v") == version
            )
        if ok:
            _check_keys(p, keys[0], plugin)
    except (OSError, http.client.HTTPException, ValueError, KeyError, AttributeError, TypeError):
        ok = False
    _require(ok, "CPA 管理接口或 Billing 插件检查失败")
    for db in (p.ledger, p.keeper / "data/app.db"):
        _require(db.is_file() and db.stat().st_size > 0, "Billing 或 Keeper 数据库未初始化")


def rollback_create(pool):
    """Undo only this process's failed create, preserving files for recovery."""
    p = _Pool(pool)
    tracked = _pending.get(p.slug)
    if not tracked:
        return
    _require(tracked["port"] == p.port, "回滚目标与本次创建不符")
    if tracked["started"]:
        if _has_keeper(p):
            _stop_keeper(p)
            _run("docker", "rm", p.keeper.name)
        _disable(p)
        tracked["started"] = False
    if tracked["paths"]:
        archive = ROOT / P.backups.lstrip("/") / "failed-pools"
        archive.mkdir(mode=0o700, exist_ok=True)
        _trusted(archive, directory=True)
        destination = archive / f"{p.slug}-{secrets.token_hex(12)}"
        destination.mkdir(mode=0o700)
        while tracked["paths"]:
            path = tracked["paths"][-1]
            target = destination / path.relative_to(ROOT)
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            path.rename(target)
            tracked["paths"].pop()
        _run("systemctl", "daemon-reload")
    del _pending[p.slug]


def commit_create(pool):
    """Release rollback ownership once the registry and gateway have committed."""
    p = _Pool(pool)
    _pending.pop(p.slug, None)
