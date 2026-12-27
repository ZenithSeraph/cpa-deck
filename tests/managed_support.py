"""Only synthetic data. Each managed fixture gets its own temporary site."""

from dataclasses import replace
from pathlib import Path
import importlib
import json
import secrets
import sys

from cpa_deck.managed import settings


def registry_row(slug, port):
    return dict(
        slug=slug,
        name=slug.upper(),
        port=port,
        externalPort=port + 470,
        containerPort=port + 10,
        relayPort=port + 10000,
        summary=slug,
        enabled=True,
        billingIntroducedAt="2024-01-01T00:00:00Z",
    )


def config_text():
    return f"""[site]
portal_host="deck.example.com"
public_host="usage.example.com"
api_host="api.example.com"
issuer="https://example.cloudflareaccess.com"
audience="{secrets.token_hex(32)}"
existing_ports={{spruce=8317}}
"""


def configure(folder):
    cfg = settings.parse(
        (
            config_text()
            + """[features]
monitor=true
billing_sync=true
members=true
keys=true
billing=true
administrators=true
native=true
native_write=true
maintenance_checks=true
quota_refresh=true
quota_guard=true
[public]
pools=["spruce"]
weekly=true
models=true
ranking=true
"""
        ).encode(),
        "/etc/cpa-deck/managed.toml",
    )
    root = Path(folder)
    paths = replace(
        cfg.paths,
        registry=str(root / "pools.json"),
        roster=str(root / "admins.json"),
        key_meta=str(root / "metadata.json"),
        database=str(root / "jobs.db"),
        config_root=str(root / "configs"),
        keeper_root=str(root / "keeper"),
        data_root=str(root / "data"),
        ops_proof=str(root / "ops.key"),
        portal_proof=str(root / "portal.key"),
    )
    data = {"version": 1, "pools": [registry_row("spruce", 8317), registry_row("ocean", 8402)]}
    Path(paths.registry).write_text(json.dumps(data), encoding="utf-8")
    cfg = replace(cfg, paths=paths)
    settings.activate(cfg)
    # The real application starts once per interpreter. Test modules may instead
    # run in either order, with a new audience and new paths for every fixture.
    # Rebind import-time settings before starting the next HTTP handler.
    for name in (
        "pool_registry",
        "portal_admin_roster",
        "ops_runtime",
        "gateway",
        "pool_service",
        "prices",
        "server",
    ):
        module = sys.modules.get(f"cpa_deck.managed.{name}")
        if module is not None:
            importlib.reload(module)
    return cfg
