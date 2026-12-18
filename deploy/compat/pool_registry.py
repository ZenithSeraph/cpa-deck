"""Compatibility entry for Linux maintenance clients. Contains no registry rules."""

import json
import os
import stat
import sys
from pathlib import Path


def _trusted(path, *, directory=False):
    p = Path(path)
    if not p.is_absolute() or os.geteuid() != 0 or ".." in p.parts:
        raise RuntimeError("Untrusted runtime")
    for d in p.parents:
        info = d.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise RuntimeError("Unsafe runtime directory")
    info = p.lstat()
    if (
        not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))
        or info.st_uid != 0
        or info.st_mode & 0o022
    ):
        raise RuntimeError("Unsafe runtime path")
    return p


def _bootstrap():
    pointer = _trusted(Path(__file__).absolute().with_name("deck-runtime.json"))
    if pointer.stat().st_mode & 0o077 or pointer.stat().st_size > 4096:
        raise RuntimeError("Invalid private runtime reference")
    doc = json.loads(pointer.read_bytes())
    if set(doc) != {"config", "venv"}:
        raise RuntimeError("Expected config and venv")
    venv = _trusted(doc["venv"], directory=True)
    (site,) = venv.glob("lib/python3.*/site-packages")
    site = _trusted(site, directory=True)
    _trusted(site / "cpa_deck" / "__init__.py")
    # Use only the pure Python registry and configuration modules, even with a different
    # system interpreter. Native extensions are used in a separate venv process.
    sys.path.insert(0, str(site))
    try:
        from cpa_deck.managed import settings

        if not Path(settings.__file__).resolve().is_relative_to(site):
            raise RuntimeError("Mixed Deck installations")
        if settings._active is None:
            settings.activate(settings.load(doc["config"]))
        if settings.current().source != doc["config"]:
            raise RuntimeError("Mixed Deck configurations")
        from cpa_deck.managed import pool_registry
    finally:
        sys.path.pop(0)
    return pool_registry, venv, doc["config"]


_registry, VENV, CONFIG = _bootstrap()
REGISTRY_PATH = _registry.REGISTRY_PATH
load_registry = _registry.load_registry
validate_registry = _registry.validate_registry
runtime_registry = _registry.runtime_registry
active_pools = _registry.active_pools
plan_change = _registry.plan_change
registry_version = _registry.registry_version


if __name__ == "__main__":
    if len(sys.argv) > 2:
        sys.exit("usage: pool_registry.py [path]")
    for row in active_pools(*sys.argv[1:]):
        print(row["slug"], row["port"])
