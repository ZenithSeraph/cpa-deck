"""Read-only compatibility checks. Never fetch a token, probe an upstream or create state here."""

import hashlib
import json
import os
import re
import secrets
import sqlite3
from contextlib import closing
from pathlib import Path

from .settings import ValidationError, current, require, trusted


def validate_gateway(data, target=None, only=None):
    """Verify active bytes, render a fresh install, or preview one verified migration."""
    from .gateway import P, files, installed_layout, private_portal

    private = only == "private"
    rendered = {Path(P.gateway_portal): private_portal(data)} if private else files(data)
    if target is None or only is not None:
        for name, content in rendered.items():
            trusted(name)
            existing = name.read_bytes()
            expected = installed_layout(name, content, existing, data, private=private)
            require(existing == expected, "gateway mismatch")
            if target is None:
                rendered[name] = existing
    if only is not None and not private:
        require(target is not None and only in ("portal", "public"), "select portal or public")
        selected = Path(P.gateway_portal if only == "portal" else P.gateway_public)
        require(selected in rendered, "gateway is not configured")
        rendered = {selected: rendered[selected]}
    if target is not None:
        target = Path(target)
        require(not target.exists(), "select a new output directory")
        target.mkdir(mode=0o700)
    for name, content in rendered.items():
        if target is not None:
            with (target / name.name).open("xb") as handle:
                handle.write(content)
        print("Gateway", name.name, hashlib.sha256(content).hexdigest())


def check_database(path, *, startup=False):
    trusted(path, private=True)
    with closing(sqlite3.connect(Path(path).as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        tables = {
            "jobs": "id request_id pool status created updated payload",
            "events": "id created payload",
            "alerts": "id payload",
            "codex_quota_policy": "pool slug enabled revision",
            "codex_quota_pauses": "pool auth_index binding name_hash paused_at windows version renew_tried",
        }
        for name, cols in tables.items():
            columns = {x[1] for x in db.execute(f"PRAGMA table_info({name})")}
            require(set(cols.split()) <= columns, "unexpected operations schema")
        require(
            startup
            or not db.execute(
                "SELECT 1 FROM jobs WHERE status IN ('queued','pending','running') LIMIT 1"
            ).fetchone(),
            "outstanding diagnostics",
        )
        if not current().features.quota_guard:
            require(
                not db.execute("SELECT 1 FROM codex_quota_pauses LIMIT 1").fetchone(),
                "review protected pauses before disabling guard",
            )


def validate_roster(registry):
    from .. import permissions
    from . import portal_admin_roster as roster
    from . import portal_auth

    trusted(roster.ROSTER, private=True)
    data, accounts = roster.read_roster()
    try:
        owner = roster.owner_member_id(json.loads(data))
    except portal_auth.RosterError as exc:
        raise ValidationError(str(exc)) from exc
    known = {p["slug"] for p in registry["pools"]}
    for row in accounts.values():
        if "sub" in row:
            portal_auth._subject(row["sub"])
        try:
            roles = permissions.managed_roles(row)
        except ValueError as exc:
            raise ValidationError("invalid pool role or permissions") from exc
        if row.get("enabled", True):
            require(not (set(roles) - known), "orphaned active assignment")
            for key in ("identity", "alias", "fullname"):
                portal_auth._display_name(row.get(key, row.get("identity")))
    return owner


def validate_task_owners(config, owner):
    """Never transfer another admin's scheduled work to the owner on upgrade."""

    def check(grant):
        if grant is not None:
            require(
                isinstance(grant, dict) and grant.get("actor") == owner,
                "Reauthorize scheduled tasks as the sole owner before upgrading",
            )

    if config.features.scheduled_updates:
        from . import daily

        for rule in daily.rules(config).values():
            check(rule.get("backups"))
            check(rule.get("updates"))
    if config.site.price_time:
        from . import price_jobs

        check(price_jobs.read(price_jobs.state_file(config)).get("grant"))


def proxy_tokens(p):
    tokens = {}
    for path, header in (
        (p.ops_proof, "X-Ops-Proxy-Proof"),
        (p.portal_proof, "X-Ops-Portal-Proof"),
    ):
        info = trusted(path, private=True)
        require(info.st_mode & 0o777 == 0o600 and info.st_size <= 258, "invalid proxy proof")
        raw = Path(path).read_bytes().strip()
        require(re.fullmatch(rb"[A-Za-z0-9_-]{32,256}", raw), "invalid proxy proof")
        tokens[header] = raw.decode("ascii")
    require(len(set(tokens.values())) == 2, "proofs must be independent")
    return tokens


def render_includes(directory):
    """Write only into a new private directory. Never print proofs or their digests."""
    p = current().paths
    tokens = proxy_tokens(p)
    paths = (Path(p.proxy_include).name, Path(p.portal_include).name)
    require(paths[0] != paths[1], "choose distinct include filenames")
    target = Path(directory)
    trusted(target.parent, directory=True)
    target.mkdir(mode=0o700)
    for name, (header, value) in zip(paths, tokens.items(), strict=True):
        with open(target / name, "x", encoding="ascii", opener=_private_file) as handle:
            handle.write(f'proxy_set_header {header} "{value}";\n')
    print("Created two private Nginx includes. Keep them out of logs and public directories.")


def _private_file(path, flags):
    return os.open(path, flags, 0o600)


def check(*, startup=False):
    """Deployment refuses outstanding changes. Crash recovery never replays mutations."""
    from . import peer_policy, pool_registry

    config = current()
    p = config.paths
    if config.features.maintenance:
        from .maintenance import preflight

        preflight(config, startup)
    trusted(p.registry)
    registry = pool_registry.load_registry()
    require(registry == peer_policy.REGISTRY, "registry changed during check")
    require(
        not (set(config.public.pools) - {item["slug"] for item in registry["pools"]}),
        "unknown public pool",
    )
    print("Registry OK")
    owner = validate_roster(registry)
    if not startup:
        validate_task_owners(config, owner)
    print("Administrators OK")
    proxy_tokens(p)
    print("Proxy proofs OK")
    for name in (p.key_meta, p.database):
        trusted(Path(name).parent, directory=True)
    if Path(p.database).exists():
        check_database(p.database, startup=startup)
    elif Path(p.key_meta).exists():
        raise ValueError("missing operations database")
    if Path(p.key_meta).exists():
        trusted(p.key_meta, private=True)
        meta = json.loads(
            Path(p.key_meta).read_bytes(), object_pairs_hook=peer_policy.unique_object
        )
        require(
            isinstance(meta, dict)
            and all(
                isinstance(meta.get(k, {}), dict)
                for k in (
                    "_members",
                    "_idleMembers",
                    "_operations",
                    "_limitOperations",
                    "_issueTemplates",
                )
            ),
            "invalid member metadata",
        )
        for k in ("_operations", "_limitOperations"):
            for op in meta.get(k, {}).values():
                require(isinstance(op, dict), "invalid key journal")
                if op.get("status") not in ("running", "reconcile_required"):
                    continue
                require(
                    str(op.get("pool")) in {str(item["port"]) for item in registry["pools"]},
                    "unresolved journal scope",
                )
                require(startup, "outstanding key writes")
    job = Path(p.jobs) / "job.json"
    if job.exists():
        trusted(job, private=True)
        state = json.loads(job.read_bytes()).get("status")
        require(
            startup or state not in {"queued", "running"},
            "unfinished pool task",
        )
    print("Existing state OK")
    from . import server

    for cfg in server.CLIPROXY_STACKS:
        path = Path(cfg["configPath"])
        trusted(path, private=True)
        document = server.read_config_document(path)
        require(document.get("config-version") == 8, "expected CPA v8")
        require(server.api_keys_from_document(document), "missing native keys")
        require((document.get("server") or {}).get("port") == cfg["port"], "CPA port mismatch")
        require(
            (document.get("server") or {}).get("host") == "127.0.0.1", "CPA must use IPv4 loopback"
        )
        env = Path(cfg["keeperDataDir"]).parent / ".env"
        trusted(env, private=True)
        for field in ("CPA_MANAGEMENT_KEY", "LOGIN_PASSWORD"):
            require(server.read_env_value(env, field), "missing service credential")
    print("Active pools OK", len(server.CLIPROXY_STACKS))
    if config.features.lifecycle:
        validate_gateway(registry)
        if not startup:
            from .ledger_probe import check_interpreter

            check_interpreter()


def initialize(address):
    """Create missing administrator and proxy material exclusively, never replace any file."""
    from .portal_auth import canonical_email

    cfg = current()
    address = canonical_email(address)
    require(re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", address), "invalid owner")
    p = cfg.paths
    for name in (p.roster, p.ops_proof, p.portal_proof, p.key_meta, p.database):
        require(not os.path.lexists(name), "initialization target exists")
        trusted(Path(name).parent, directory=True)
    identifier = "member-" + secrets.token_hex(16)
    roster = {
        "ownerMemberId": identifier,
        "accounts": {
            address: {
                "identity": "owner",
                "alias": "owner",
                "fullname": "Owner",
                "memberId": identifier,
                "globalAdmin": True,
                "enabled": True,
                "poolRoles": {},
            }
        },
    }
    for path, value in [
        (p.roster, json.dumps(roster)),
        (p.ops_proof, secrets.token_urlsafe(48)),
        (p.portal_proof, secrets.token_urlsafe(48)),
    ]:
        with open(path, "x", encoding="utf-8") as file:
            file.write(value + "\n")
            file.flush()
            os.fsync(file.fileno())
    print(
        "Created administrator and two independent proof files. Configure the reverse proxy before starting."
    )
