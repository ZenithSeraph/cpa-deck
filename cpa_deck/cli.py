"""Explicitly separate the production service from the synthetic demonstration."""

import argparse
from pathlib import Path
from http.client import HTTPConnection, HTTPException
import os
import sqlite3
import sys
import uvicorn
from .cpa_api import read_reply
from . import __version__
from .config import ConfigError, load, port
from .state import State, Problem


def serve(app, number):
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=number,
        proxy_headers=False,
        access_log=False,
        ws="none",
        server_header=False,
        timeout_keep_alive=5,
        limit_concurrency=96,
    )


def main():
    if os.name == "posix":
        os.umask(0o077)
    parser = argparse.ArgumentParser(prog="cpa-deck")
    parser.add_argument("--version", action="version", version=__version__)
    actions = parser.add_subparsers(dest="command", required=True)
    actions.add_parser("demo").add_argument("--port", type=int, default=8741)
    for name in ("init", "check", "serve", "backup", "resolve", "probe", "verify"):
        sub = actions.add_parser(name)
        sub.add_argument("--config", default="/etc/cpa-deck/deck.toml")
        if name == "init":
            sub.add_argument("--owner", required=True)
        if name == "backup":
            sub.add_argument("--output", required=True, type=Path)
        if name == "resolve":
            sub.add_argument("--reviewed", required=True)
    args = parser.parse_args()
    try:
        if args.command == "demo":
            from .demo import demo

            number = port(args.port)
            print(
                f"Offline demo: http://127.0.0.1:{number}/ops/  http://127.0.0.1:{number}/demo/",
                flush=True,
            )
            serve(demo(number), number)
            return
        config = load(args.config)
        state = State(config)
        if args.command == "init":
            state.initialize(args.owner)
        state.validate()
        if args.command == "serve":
            from .http import application

            serve(application(config), config.port)
            return
        if args.command == "verify":
            from .auth import parse

            conn = HTTPConnection("127.0.0.1", config.port, timeout=4)
            try:
                conn.request("GET", "/ops-access", headers={"Host": config.admin_host})
                resp = conn.getresponse()
                raw = read_reply(resp, 4096)
                data = parse(raw) if len(raw) <= 4096 else {}
                if (
                    resp.status != 401
                    or data.get("code") != "access"
                    or data.get("version") != __version__
                ):
                    sys.exit("Unexpected unauthenticated response")
            finally:
                conn.close()
        if args.command == "probe":
            from .service import Service

            svc = Service(config)
            ready = True
            try:
                for p in config.pools.values():
                    if not state.enabled(p):
                        continue
                    stack = svc.snapshot(p)
                    checks = list(stack.get("checks", []))
                    if p.billing and stack["ok"]:
                        try:
                            svc.native[p.id].policies()
                            ok = True
                        except Exception:
                            ok = False
                        checks.append(dict(label="Billing API", ok=ok))
                    results = [c["label"] + "=" + str(c["ok"]) for c in checks]
                    if stack.get("quotaSummary", {}).get("cacheChecked") is False:
                        results.append("Keeper cache login not tested (no eligible accounts)")
                    print(p.id, ", ".join(results))
                    ready &= bool(checks) and all(c["ok"] is not False for c in checks)
            finally:
                svc.shutdown()
            if not ready:
                sys.exit(1)
        if args.command == "backup":
            state.backup(args.output)
        if args.command == "resolve":
            state.resolve(args.reviewed)
        print("OK", args.command, __version__)
    except (OSError, HTTPException, ValueError, TypeError, KeyError, sqlite3.Error, Problem) as exc:
        # Never echo parser input or exception bodies containing configuration values.
        detail = str(exc) if type(exc) in (Problem, ConfigError) else type(exc).__name__
        sys.exit("Deck check failed: " + detail)
