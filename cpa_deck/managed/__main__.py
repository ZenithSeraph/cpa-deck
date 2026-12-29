"""Opt-in Linux deployment using the same distribution as the unprivileged console."""

import argparse
import os
import sys

from .. import __version__
from .settings import ValidationError, activate, load, require


def run(args=None):
    parser = argparse.ArgumentParser(prog="python -m cpa_deck.managed")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--release", default=__version__)
    parser.add_argument(
        "action",
        choices=[
            "serve",
            "check",
            "verify-gateway",
            "render-gateway",
            "render-includes",
            "init",
            "setup",
            "pools",
            "probe",
            "prices",
            "price-daily",
            "pool-worker",
            "pool-admin-daily",
            "maintenance-worker",
            "maintenance-daily",
            "maintenance-policy",
            "maintenance-schedule",
            "maintenance-units",
        ],
    )
    parser.add_argument("args", nargs="*")
    ns = parser.parse_args(args)
    os.umask(0o077)
    os.environ["PATH"] = "/usr/sbin:/usr/bin:/sbin:/bin"
    require(sys.platform == "linux" and ns.release == __version__, "version or platform mismatch")
    cfg = load(ns.config)
    activate(cfg)
    from . import preflight

    if ns.action == "init":
        require(len(ns.args) == 1, "provide the Access owner email")
        return preflight.initialize(ns.args[0])
    if ns.action == "setup":
        require(len(ns.args) == 1, "provide a first pool slug")
        from .setup import serve

        return serve(cfg, ns.args[0])
    if ns.action == "render-includes":
        require(len(ns.args) == 1, "provide a new private output directory")
        return preflight.render_includes(ns.args[0])
    if ns.action == "maintenance-units":
        from pathlib import Path
        from .daily import units

        require(
            cfg.features.scheduled_updates and len(ns.args) == 1, "supply a new output directory"
        )
        target = Path(ns.args[0])
        rendered = units(
            sys.executable,
            cfg.source,
            times=cfg.site.maintenance_times,
            timezone=cfg.site.timezone,
            price_time=cfg.site.price_time,
            price_unit=cfg.site.price_unit,
        )
        target.mkdir(mode=0o700)
        for name, text in rendered.items():
            with (target / name).open("x", encoding="utf8") as handle:
                handle.write(text)
        return 0
    if ns.action == "pool-admin-daily":
        from .owner_grants import command

        require(
            len(ns.args) == 1 and sys.flags.isolated, "use isolated Python and preview or apply"
        )
        return command(cfg, *ns.args)
    if ns.action in ("maintenance-policy", "maintenance-schedule"):
        from .owner_policy import command

        clocks = ns.action == "maintenance-schedule"
        require(
            len(ns.args) == (2 if clocks else 1) and sys.flags.isolated,
            "use isolated Python, preview or apply, and a binding path for schedules",
        )
        return command(cfg, *ns.args)
    if ns.action == "maintenance-daily":
        from .daily import COMPONENTS, DayChanged, run as daily_run

        require(
            cfg.features.scheduled_updates
            and (not ns.args or (len(ns.args) == 1 and ns.args[0] in COMPONENTS)),
            "daily maintenance unavailable",
        )
        try:
            return daily_run(cfg, *ns.args)
        except DayChanged:
            return 0  # recorded skip, without claiming the new local day
    if ns.action == "maintenance-worker":
        require(cfg.features.maintenance and len(ns.args) == 1, "maintenance is unavailable")
        from .maintenance import worker

        return worker(cfg, ns.args[0])
    if ns.action == "pool-worker":
        require(cfg.features.lifecycle, "lifecycle is disabled")
        from .lifecycle import main

        return main(ns.args)
    if ns.action == "probe":
        from .management_check import main

        return main(ns.args)
    from . import pool_registry

    if ns.action == "pools":
        require(len(ns.args) <= 1, "expected at most one path")
        for pool in pool_registry.active_pools(*ns.args):
            print(pool["slug"], pool["port"])
        return 0
    if ns.action == "render-gateway":
        require(
            len(ns.args) in (1, 2),
            "provide a new directory and optionally portal, public or private",
        )
        return preflight.validate_gateway(pool_registry.load_registry(), *ns.args)
    if ns.action == "verify-gateway":
        require(not ns.args or ns.args == ["private"], "expected no arguments or private")
        return preflight.validate_gateway(
            pool_registry.load_registry(), only="private" if ns.args else None
        )
    require(not ns.args, "unexpected arguments")
    if ns.action == "price-daily":
        from .price_jobs import scheduled

        require(
            cfg.site.price_time and sys.flags.isolated and os.geteuid() == 0,
            "price timer not bound",
        )
        return scheduled(cfg)
    if ns.action == "prices":
        require(cfg.features.prices and not cfg.site.price_time, "legacy price entry is disabled")
        from .prices import main

        return main()
    preflight.check(startup=ns.action == "serve")
    if ns.action == "serve":
        from .server import serve

        return serve()
    print("Managed checks passed", __version__)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(run())
    except ValidationError as error:
        print("Managed check failed", error, file=sys.stderr)
        sys.exit(1)
    except Exception as error:
        # Do not echo parser input, filenames, command output or credentials in journal logs.
        print("Managed command failed", type(error).__name__, file=sys.stderr)
        sys.exit(1)
