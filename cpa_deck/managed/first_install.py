"""Linux installer for new Deck hosts. Only the short-lived guide imports these operations."""

from dataclasses import dataclass, field, replace
from getpass import getpass
import http.client
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time

from .. import __version__
from ..config import keeper_base, port
from ..cpa_api import KEYS, PLUGINS, active_billing
from ..native import exchange
from . import preflight, seed, settings, storage
from .settings import require, trusted
from .recovery import digest

ROOT = Path("/opt/cpa-deck")
CONF = Path("/etc/cpa-deck")
SYSTEM = Path("/etc/systemd/system")
MANAGED = ROOT / "managed-releases" / __version__
UNIT = "cpa-deck-managed.service"
PROXY = "cpa-deck-portal.service"
DAILY = "cpa-deck-daily.timer"
PRICE_TIMER = "cpa-deck-prices.timer"
PRICE_SOURCE = "https://models.dev/catalog.json"
OPTIONS = frozenset(
    (
        "administrators",
        "native_write",
        "quota_refresh",
        "quota_guard",
        "banked_reset",
        "maintenance",
        "host",
    )
)
SPLIT_TIMERS = tuple(f"cpa-deck-daily-{key}.timer" for key in settings.DEFAULT_MAINTENANCE_TIMES)
ENV = dict(
    PATH="/usr/sbin:/usr/bin:/sbin:/bin",
    LANG="C.UTF-8",
    HOME="/root",
    DOCKER_HOST="unix:///var/run/docker.sock",
    CPA_DECK_GUIDED="1",
)


def command(*args, data=None, timeout=180, codes=(0,)):
    proc = subprocess.run(args, input=data, capture_output=True, timeout=timeout, cwd="/", env=ENV)
    if proc.returncode not in codes:
        storage.command_failure(proc.stderr)
    require(proc.returncode in codes, "local command failed")
    return proc.stdout.strip().decode("utf8")


def put(path, content, gid=None, mode=0o600):
    trusted(path.parent, directory=True)
    with path.open("xb") as output:
        output.write(content if isinstance(content, bytes) else content.encode("utf8"))
        output.flush()
        if gid is not None:
            os.fchown(output.fileno(), 0, gid)
        os.fchmod(output.fileno(), mode)
        os.fsync(output.fileno())


def unused(path):
    require(not os.path.lexists(path), "existing installation")
    while not os.path.lexists(path.parent):
        path = path.parent
    trusted(path.parent, directory=True)


class PortUnavailable(RuntimeError):
    """A required listener could not be bound before installation."""


def free(port_number, host="127.0.0.1"):
    try:
        with socket.socket() as sock:
            sock.bind((host, port_number))
    except OSError:
        raise PortUnavailable from None


def stage_needs(bundle, cfg):
    """Read only the central directories of the trusted offline wheels."""
    from zipfile import ZipFile

    src, wheel, house = bundle
    pins = (src / "requirements-linux.txt").read_text("utf-8")
    if cfg:
        pins += "\n" + (src / "requirements-managed.txt").read_text("utf-8")
    packages = {
        (name.lower().replace("-", "_"), version)
        for name, version in re.findall(r"(?m)^([\w-]+)(?:\[[\w,.-]+\])?==([^\s\\]+)", pins)
    }
    archives = [p for p in house.glob("*.whl") if tuple(p.stem.lower().split("-")[:2]) in packages]
    size = entries = web = 0
    for path in (wheel, *archives):
        trusted(path)
        with ZipFile(path) as archive:
            for item in archive.infolist():
                size += item.file_size
                entries += 1
                if path == wheel and item.filename.startswith(
                    ("cpa_deck/web/", "cpa_deck/locales/")
                ):
                    web += item.file_size
    return [
        ("deck", ROOT, size, entries),
        ("deck", CONF, 1, 2),
        ("deck", SYSTEM, 1, 1),
        ("deck", "/var/lib", 1, 2),
        ("temp", "/tmp", 1, 1),
        *([("web", "/var/www", web, 1)] if cfg else []),
    ]


def check_empty(fresh, prices=False, *, bundle=None, cfg=None):
    import pwd

    for path in (
        ROOT,
        CONF,
        Path("/var/lib/cpa-deck"),
        Path("/var/lib/cpa-deck-managed"),
        Path("/var/backups/cpa-deck"),
        Path("/var/backups/cpa-deck-managed"),
    ):
        unused(path)
    daily_units = [
        t.removesuffix(".timer") + ext
        for t in (DAILY, *SPLIT_TIMERS, *([PRICE_TIMER] if prices else []))
        for ext in (".timer", ".service")
    ]
    for name in (UNIT, PROXY, "cpa-deck.service", *daily_units):
        unused(SYSTEM / name)
        unused(SYSTEM / (name + ".d"))
        require(
            command("systemctl", "show", "-p", "LoadState", "--value", name, codes=(0, 4))
            == "not-found",
            "existing unit",
        )
    try:
        pwd.getpwnam("cpa-deck")
    except KeyError:
        pass
    else:
        raise ValueError("existing service user")
    if fresh:
        pwd.getpwnam("www-data")
        trusted("/usr/sbin/nginx")
        for path in (
            "/var/www/cpa-deck",
            "/usr/local/bin/cliproxy-current",
            "/etc/cliproxy",
            "/var/lib/cliproxy",
            "/var/www/cpa-management",
            "/run/cpa-deck-portal.pid",
        ):
            unused(Path(path))
        for number in (18741, 18743, 8400, 8410, 8870):
            free(number)
    else:
        free(8740)
    if bundle:
        pending = stage_needs(bundle, cfg)
        if fresh:
            seed.check_storage(cfg, pending=pending)
        else:
            storage.check(pending)


def terminal_account():
    require(sys.stdin.isatty(), "interactive terminal required")
    number = port(int(input("Existing local CPA port / 现有 CPA 本机端口: ")))
    require(number not in (8740, 18742), "occupied port")
    key = getpass("Existing CPA management key / 已核实的 CPA 管理密钥: ")
    require(
        key.strip()
        and re.fullmatch("[ -~]{1,4096}", key)
        and getpass("Confirm key / 再次输入: ") == key,
        "credential mismatch",
    )
    return number, key


def verify_existing(number, key):
    # One fixed read-only local request. No hostname, path or credentials from the UI.
    result, _ = exchange(number, KEYS, {"Authorization": "Bearer " + key})
    require(
        type(result) is list
        and all(type(s) is str and s.strip() for s in result)
        and len(set(result)) == len(result),
        "expected CPA v8",
    )


@dataclass(frozen=True)
class Connections:
    billing: bool = False
    ledger: str = ""
    keeper_db: str = ""
    keeper_port: int | None = None
    keeper_password: str = field(default="", repr=False)
    codex_login: bool = False
    keeper_base_path: str = ""


def check_database(kind, name):
    """Run under the service account. Never read database records as root."""
    from contextlib import closing
    import sqlite3

    from ..ledger import REQUIRED_COLUMNS

    path = Path(name)
    require(path.is_absolute() and path.resolve(strict=True) == path and path.is_file(), "path")
    tables = {
        "ledger": ("request_events", REQUIRED_COLUMNS),
        "keeper": (
            "usage_identities",
            {"identity", "type", "auth_type_name", "disabled", "is_deleted"},
        ),
    }
    table, required = tables[kind]
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        require(
            db.execute("SELECT type FROM sqlite_schema WHERE name=?", (table,)).fetchone()
            == ("table",)
            and required <= {row[1] for row in db.execute(f"PRAGMA table_info({table})")},
            "incompatible database",
        )


def terminal_database(kind):
    python = ROOT / "releases" / __version__ / "bin/python"
    label = "Billing" if kind == "ledger" else "Keeper"
    print(
        f"{label}: grant cpa-deck read-only access to the database and its WAL files. "
        "请先给 cpa-deck 用户所需的数据库只读权限，含 WAL 相关文件。",
        flush=True,
    )
    while True:
        name = input(f"{label} SQLite absolute path / 数据库绝对路径 (SKIP 跳过): ").strip()
        if name == "SKIP":
            return ""
        if (
            name.isprintable()
            and 1 < len(name) <= 4096
            and Path(name).is_absolute()
            and not name.startswith(
                ("/home/", "/root/", "/tmp/", "/var/tmp/", "/run/user/", "/dev/")
            )
        ):
            try:
                command(
                    "runuser",
                    "-u",
                    "cpa-deck",
                    "--",
                    python,
                    "-I",
                    "-B",
                    "-c",
                    "import sys;from cpa_deck.managed.first_install import check_database;"
                    "check_database(sys.argv[1],sys.stdin.buffer.read().decode('utf-8'))",
                    kind,
                    data=name.encode(),
                    timeout=8,
                )
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
            else:
                return name
        print("Check path, read access and schema. 请核对路径、只读权限和表结构。", flush=True)


def terminal_addons(selected, number, key):
    """Confirm add-ons before staging. No retry loop for network credentials."""
    billing = "billing" in selected
    if billing:
        plugins, _ = exchange(number, PLUGINS, {"Authorization": "Bearer " + key})
        if active_billing(plugins) is None:
            require(
                input("Billing is not active / Billing 未启用。SKIP 跳过，其他输入停止: ").strip()
                == "SKIP",
                "Billing unavailable",
            )
            billing = False
    result = Connections(billing=billing)
    if "keeper" not in selected:
        return result
    text = input(
        "Keeper local port + optional APP_BASE_PATH / Keeper 本机端口及可选路径 "
        "(8080, 8080/usage, SKIP 跳过): "
    ).strip()
    if text == "SKIP":
        return result
    number_text, sep, prefix = text.partition("/")
    require(re.fullmatch("[0-9]{1,5}", number_text), "invalid Keeper port")
    keeper_port = port(int(number_text))
    base = keeper_base(sep + prefix)
    require(keeper_port not in (number, 8740, 18742), "occupied port")
    secret = getpass("Existing Keeper password / 已核实的 Keeper 登录密码: ")
    require(
        secret.strip()
        and re.fullmatch("[ -~]{1,4096}", secret)
        and getpass("Confirm Keeper password / 再次输入密码: ") == secret,
        "credential mismatch",
    )
    return replace(result, keeper_port=keeper_port, keeper_password=secret, keeper_base_path=base)


def terminal_connections(links):
    ledger = terminal_database("ledger") if links.billing else ""
    database = terminal_database("keeper") if links.keeper_port is not None else ""
    if not database:
        return Connections(billing=links.billing, ledger=ledger)
    require(ledger != database, "separate databases required")
    return replace(links, ledger=ledger, keeper_db=database)


def standalone(site, slug, number, legacy=False, links=Connections()):
    settings.validate_timezone(site.timezone)
    team = site.issuer.removeprefix("https://").split(".")[0]
    notice = "tibosay = true\n" if site.tibosay else ""
    body = f"""[site]
admin_host = "{site.portal_host}"
team = "{team}"
audience = "{site.audience}"
state = "/var/lib/cpa-deck"
port = 8740
timezone = "{site.timezone}"
{notice}
[[pools]]
id = "{slug}"
name = "{slug.upper()}"
port = {number}
management_file = "/etc/cpa-deck/{slug}.management"
legacy_credentials = {str(legacy).lower()}
keys_write = false
codex_login = {str(links.codex_login).lower()}
billing = {str(links.billing).lower()}
billing_write = false
"""
    if links.ledger:
        body += f"ledger = {json.dumps(links.ledger, ensure_ascii=False)}\n"
    if links.keeper_db:
        body += (
            f"keeper_db = {json.dumps(links.keeper_db, ensure_ascii=False)}\n"
            f'keeper_file = "/etc/cpa-deck/{slug}.keeper"\n'
            f"keeper_port = {port(links.keeper_port)}\n"
        )
        if links.keeper_base_path:
            body += f"keeper_base_path = {json.dumps(keeper_base(links.keeper_base_path))}\n"
    return body


def managed(site, api, bridge, writes, times=None, options=frozenset(), *, price_time=""):
    require(options <= OPTIONS and type(writes) is bool, "invalid feature selection")
    require(
        "native_write" not in options or writes, "native writes require key and budget management"
    )
    require(
        "quota_guard" not in options or "quota_refresh" in options, "guard requires quota refresh"
    )
    settings.validate_timezone(site.timezone)
    require(
        re.fullmatch(r"[a-z0-9.-]{3,253}", api) and re.fullmatch(r"[0-9.]{7,15}", bridge),
        "invalid host",
    )
    enabled = "true" if writes else "false"
    times = (
        (settings.DEFAULT_MAINTENANCE_TIMES if times is None else times)
        if "maintenance" in options
        else {}
    )

    def selected(name):
        return "true" if name in options else "false"

    settings.validate_times(times)
    require(
        not price_time
        or (
            "maintenance" in options
            and re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][05]:00", price_time)
            and price_time not in times.values()
        ),
        "invalid price time",
    )
    pricing = (
        f'price_time = "{price_time}"\nprice_unit = "{PRICE_TIMER[:-6]}"\nprice_source = "{PRICE_SOURCE}"\n'
        if price_time
        else ""
    )
    schedule = ", ".join(
        f'{key} = "{times[key]}"' for key in settings.DEFAULT_MAINTENANCE_TIMES if key in times
    )
    notice = "tibosay = true\n" if site.tibosay else ""
    body = f"""[site]
portal_host = "{site.portal_host}"
api_host = "{api}"
issuer = "{site.issuer}"
audience = "{site.audience}"
portal_port = 18743
bridge = "{bridge}"
timezone = "{site.timezone}"
{notice}maintenance_times = {{ {schedule} }}
{pricing}
[paths]
maintenance_adapter = "/etc/cpa-deck/adapter"
gateway_portal = "/etc/cpa-deck/portal.conf"
proxy_include = "/etc/cpa-deck/includes/backend.conf"
portal_include = "/etc/cpa-deck/includes/portal.conf"
gzip_config = "/etc/cpa-deck/includes/compress.conf"

[features]
native = true
quota_refresh = {selected("quota_refresh")}
quota_guard = {selected("quota_guard")}
banked_reset = {selected("banked_reset")}
host = {selected("host")}
monitor = true
administrators = {selected("administrators")}
members = {enabled}
billing_sync = {enabled}
keys = {enabled}
billing = {enabled}
native_write = {selected("native_write")}
maintenance = {selected("maintenance")}
scheduled_updates = {selected("maintenance")}
prices = {"true" if price_time else "false"}
"""
    return body, settings.parse(body.encode(), str(CONF / "managed.toml"))


def attach(src, owner, site, slug, number, key, links=Connections()):
    import grp

    gid = grp.getgrnam("cpa-deck").gr_gid
    put(CONF / (slug + ".management"), key, gid, 0o640)
    if links.keeper_db:
        put(CONF / (slug + ".keeper"), links.keeper_password, gid, 0o640)
    legacy = any(
        not (re.fullmatch(r"[!-~]{16,4096}", value) and len(set(value)) >= 8)
        for value in (key, links.keeper_password)
        if value
    )
    put(CONF / "deck.toml", standalone(site, slug, number, legacy, links), gid, 0o640)
    python = ROOT / "releases" / __version__ / "bin/python"
    command(
        "runuser",
        "-u",
        "cpa-deck",
        "--",
        python,
        "-I",
        "-B",
        "-c",
        "import sys;from cpa_deck.state import State;from cpa_deck.config import load;"
        "State(load('/etc/cpa-deck/deck.toml')).initialize(sys.stdin.read())",
        data=owner.encode(),
    )
    command("bash", src / "deploy/activate.sh", __version__)
    command("systemctl", "enable", "cpa-deck.service")


NGINX = """user www-data;
worker_processes 1;
daemon off;
pid /run/cpa-deck-portal.pid;
error_log stderr error;
events { worker_connections 512; }
http {
    access_log off;
    server_tokens off;
    client_body_temp_path /run/cpa-deck-portal/body;
    proxy_temp_path /run/cpa-deck-portal/proxy;
    fastcgi_temp_path /run/cpa-deck-portal/fastcgi;
    uwsgi_temp_path /run/cpa-deck-portal/uwsgi;
    scgi_temp_path /run/cpa-deck-portal/scgi;
    include /etc/cpa-deck/portal.conf;
}
"""
NGINX_UNIT = """[Unit]
Description=CPA Deck private portal
After=cpa-deck-managed.service
Wants=cpa-deck-managed.service

[Service]
Type=simple
RuntimeDirectory=cpa-deck-portal
ExecStartPre=/usr/sbin/nginx -t -e stderr -c /etc/cpa-deck/nginx.conf
ExecStart=/usr/sbin/nginx -e stderr -c /etc/cpa-deck/nginx.conf
Restart=on-failure
RestartSec=10
PrivateTmp=true
ProtectHome=true
NoNewPrivileges=true
LimitCORE=0

[Install]
WantedBy=multi-user.target
"""


def check_portal(site):
    # Never forward a real JWT through the new portal for a smoke test.
    for _ in range(20):
        conn = http.client.HTTPConnection("127.0.0.1", site.portal_port, timeout=2)
        try:
            conn.request("GET", "/ops-access", headers={"Host": site.portal_host})
            status = conn.getresponse().status
            if status in (401, 403):
                return
            require(status in (502, 503), "unexpected portal status")
        except OSError:
            pass
        finally:
            conn.close()
        time.sleep(0.5)
    raise RuntimeError("portal unavailable")


def install_maintenance(cfg, registry):
    from .pool_service import _Pool
    from .daily import units

    pool = _Pool(registry["pools"][0])
    program = Path(cfg.paths.cpa_binary).readlink()
    image = json.loads(pool.compose.read_bytes())["services"]["keeper"]["image"]
    require(program == seed.binary_paths(cfg)[1], "unexpected first pool")
    catalog = dict(
        cpa=dict(versions={seed.CPA.version: dict(file=str(program), sha256=digest(program))}),
        keeper=dict(versions={seed.KEEPER_VERSION: seed.keeper_version(image)}),
        billing=dict(
            verified_switch=True, versions={seed.BILLING.version: dict(sha256=digest(pool.binary))}
        ),
        retention=dict(keep=3, limit_bytes=5 << 30, free_bytes=1 << 30, reuse_seconds=21600),
    )
    if cfg.features.maintenance:
        for component in ("cpa", "keeper", "billing"):
            catalog[component]["channel"] = "github"
    (Path(cfg.paths.backups) / "components").mkdir(mode=0o700)
    put(CONF / "releases.json", json.dumps(catalog, indent=2) + "\n")
    put(
        Path(cfg.paths.maintenance_adapter),
        "#!/bin/sh\nexec /opt/cpa-deck/managed-current/bin/python -I -B -m cpa_deck.managed.stack_adapter\n",
        mode=0o700,
    )
    if cfg.features.scheduled_updates:
        for name, content in units(
            "/opt/cpa-deck/managed-current/bin/python",
            cfg.source,
            times=cfg.site.maintenance_times,
            timezone=cfg.site.timezone,
            price_time=cfg.site.price_time,
            price_unit=cfg.site.price_unit,
        ).items():
            put(SYSTEM / name, content, mode=0o644)


def enroll(cfg, slug, owner, schedule, approve):
    """Enroll only explicitly confirmed targets before the new timers are enabled."""
    if not schedule:
        return
    from . import owner_policy, portal_admin_roster as roster

    require(approve(), "grant changed")
    data, accounts = roster.read_roster()
    actor = roster.owner_member_id(json.loads(data))
    require(set(accounts) == {owner} and accounts[owner]["memberId"] == actor, "unexpected owner")
    targets = [
        dict(component=component, scope="all" if component == "cpa" else slug, **flags)
        for component, flags in schedule.items()
    ]
    request = dict(schema=1, ownerMemberId=actor, targets=targets)
    preview = owner_policy.manage(cfg, "preview", request)
    require(
        preview["changed"] == len(targets)
        and not any(row["updates"] or row["backups"] for row in preview["previous"])
        and approve(),
        "unexpected previous policy",
    )
    result = owner_policy.manage(cfg, "apply", dict(request, ticket=preview["ticket"]))
    require(result["changed"] == len(targets), "schedule unavailable")


def activate_portal(src, cfg, registry, approve, owner, schedule):
    from . import gateway

    require(approve(), "grant changed")
    preflight.render_includes(CONF / "includes")
    put(Path(cfg.paths.gzip_config), "gzip on;\n")
    put(Path(cfg.paths.gateway_portal), gateway.private_portal(registry))
    put(CONF / "nginx.conf", NGINX)
    command(
        MANAGED / "bin/python",
        "-I",
        "-B",
        src / "tools/export_ui.py",
        "--output",
        "/var/www/cpa-deck",
        "--timezone",
        cfg.site.timezone,
    )
    web = Path("/var/www/cpa-deck")
    for path in (web, *web.rglob("*")):
        require(not path.is_symlink(), "unexpected asset")
        path.chmod(0o755 if path.is_dir() else 0o644)
    install_maintenance(cfg, registry)
    command(
        MANAGED / "bin/python",
        "-I",
        "-B",
        "-m",
        "cpa_deck.managed",
        "--config",
        cfg.source,
        "check",
    )
    require(approve(), "grant changed")
    (ROOT / "managed-current").symlink_to(MANAGED)
    put(SYSTEM / UNIT, (MANAGED / UNIT).read_bytes(), mode=0o644)
    put(SYSTEM / PROXY, NGINX_UNIT, mode=0o644)
    enroll(cfg, registry["pools"][0]["slug"], owner, schedule, approve)
    if cfg.site.price_time:
        from . import price_jobs, portal_admin_roster as roster

        data, accounts = roster.read_roster()
        actor = roster.owner_member_id(json.loads(data))
        rows = price_jobs.targets()
        require(
            set(accounts) == {owner}
            and accounts[owner]["memberId"] == actor
            and approve()
            and len(rows) == 1
            and rows[0][0] == registry["pools"][0]["slug"]
            and not os.path.lexists(price_jobs.state_file(cfg)),
            "grant changed",
        )
        price_jobs.persist(
            cfg,
            dict(
                grant=dict(actor=actor, mapping=price_jobs.binding(cfg, rows)),
                enabledAt=int(time.time()),
            ),
        )
    start_portal(cfg, approve)


def timer_names(cfg):
    if not cfg.features.scheduled_updates:
        return ()
    if cfg.site.price_time:
        return (*SPLIT_TIMERS, cfg.site.price_unit + ".timer")
    return SPLIT_TIMERS if cfg.site.maintenance_times else (DAILY,)


def start_portal(cfg, approve):
    # Only units newly created by this installer may be touched on failure.
    command("systemctl", "daemon-reload")
    timers = timer_names(cfg)
    units = [UNIT, PROXY, *timers]
    try:
        command("systemctl", "start", UNIT, PROXY)
        check_portal(cfg.site)
        require(approve(), "grant changed")
        command("systemctl", "enable", UNIT, PROXY)
        if timers:
            command("systemctl", "enable", "--now", *timers)
    except BaseException:
        command("systemctl", "disable", "--now", *reversed(units))
        raise


def updater(app, managed, approve):
    from .. import update_setup

    if app.deck_mode != "off" or "maintenance" in app.options:
        update_setup.provision(
            managed,
            app.deck_time,
            app.timezone,
            mode=app.deck_mode,
            approve=approve,
            owner=app.owner,
        )


def install(app, approve, progress):
    src, wheel, house = app.bundle
    mode, slug, api, writes = app.plan
    fresh = mode == "new"
    selected = getattr(app, "connections", frozenset())
    require(selected <= {"billing", "keeper"} and not (fresh and selected), "connections")
    if app.deck_mode != "off" or "maintenance" in app.options:
        from .. import update_setup, update_agent

        update_setup.preflight(Path(update_agent.DEFAULT), Path(update_agent.DEFAULT_STATE))
    require(
        mode in ("new", "existing") and re.fullmatch("[a-z][a-z0-9]{1,19}", slug), "invalid target"
    )
    price_time = getattr(app, "price_time", "") if fresh else ""
    site = replace(
        app.cfg.site,
        timezone=getattr(app, "timezone", app.cfg.site.timezone),
        tibosay=getattr(app, "tibosay", False) is True,
    )
    check_empty(fresh, True) if price_time else check_empty(fresh)
    require(approve(), "grant changed")
    if fresh:
        bridge = command(
            "docker",
            "network",
            "inspect",
            "--format",
            "{{(index .IPAM.Config 0).Gateway}}",
            "bridge",
        )
        body, cfg = managed(
            site, api, bridge, writes, app.times, app.options, price_time=price_time
        )
        settings.activate(cfg)
        from . import pool_service

        seed.requirements(cfg, pool_service)
        registry = seed.first_registry(cfg, slug)
    else:
        progress("terminal")
        number, key = terminal_account()
        require(approve(), "grant changed")
        verify_existing(number, key)
        if selected:
            progress("addons")
        require(approve(), "grant changed")
        links = terminal_addons(selected, number, key)
    require(approve(), "grant changed")
    progress("check")
    check_empty(fresh, bool(price_time), bundle=app.bundle, cfg=cfg if fresh else None)
    if fresh:
        # The relay listens on the Docker bridge, not on loopback. Check the
        # allocated port before staging and recheck in pool_service at creation.
        free(registry["pools"][0]["relayPort"], cfg.site.bridge)
    progress("deck")
    command(
        "bash",
        src / "deploy/stage.sh",
        wheel,
        house,
        *(["--managed"] if fresh else []),
        timeout=600,
    )
    require(approve(), "grant changed")
    if not fresh:
        if links.billing or links.keeper_port is not None:
            progress("connections")
        links = terminal_connections(links)
        require(approve(), "grant changed")
        app.connections = frozenset(
            name
            for name, value in (
                ("billing", links.billing),
                ("ledger", links.ledger),
                ("keeper", links.keeper_db),
            )
            if value
        )
        progress("deck")
        links = replace(links, codex_login=getattr(app, "codex_login", False))
        attach(src, app.owner, site, slug, number, key, links)
        updater(app, False, approve)
        return
    CONF.mkdir(mode=0o700)
    Path(cfg.paths.database).parent.mkdir(mode=0o700)
    put(Path(cfg.source), body)
    preflight.initialize(app.owner)

    def authorized():
        return approve() and settings.load(cfg.source) == cfg

    seed.install(cfg, registry, authorized, progress)
    progress("portal")
    activate_portal(src, cfg, registry, authorized, app.owner, app.schedule)
    updater(app, True, authorized)
