"""Read-only checks for the local management interfaces after a successful cutover."""

import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

from ..cpa_api import BILLING
from . import server


def native_get(cfg, target, *, billing=None):
    api = server.native_management
    version, path, query = api._parse_target(target)
    kind, allowed = api._route(version, path, "GET")
    api._query_guard(query, allowed, kind)
    headers = {}
    if kind == "billing":
        if billing is None or path != api.BILLING_BASE + "/events":
            raise ValueError("unverified billing probe")
        path, headers = billing.request("GET", "/events")
        target = path + "?" + target.partition("?")[2]
    secret = server.read_env_value(
        str(Path(cfg["keeperDataDir"]).parent / ".env"), "CPA_MANAGEMENT_KEY"
    )
    if not secret:
        raise RuntimeError("missing management credential")
    status, _, raw = api._forward(
        "GET", target, b"", "application/json", secret, headers, upstream_port=cfg["port"]
    )
    if status != 200:
        raise RuntimeError("management GET failed")
    return json.loads(raw)


def verify(cfg, component):
    """Yield the current stage before each check so logs never need upstream text."""
    if component == "keeper":
        api = server.keeper_native
        prefix = f"/ops-pool-api/{cfg['slug']}/keeper-native"
        yield "keeper-page"
        _, page = api.fetch(cfg, prefix, "", "", server.usage_keeper_session)
        if prefix.encode() not in page:
            raise ValueError
        with server.usage_keeper_session(cfg) as (opener, base):
            for route, field, expected in (
                ("usage/analysis/subscription-quotas", "items", list),
                ("pricing/recalculations/options", "timezone", str),
            ):
                yield route
                target = api.keeper_scope.target("GET", route, "", api._REPORTS)
                result = api.keeper_scope.call(opener, base + "/" + target)
                if not isinstance(result.get(field), expected):
                    raise ValueError
        return

    if component == "cpa":
        yield "configuration"
        if not isinstance(native_get(cfg, "/v8/management/config").get("server"), dict):
            raise ValueError
        yield "credentials"
        if not isinstance(native_get(cfg, "/v8/management/credentials").get("files"), list):
            raise ValueError

    # CPA also hosts the Billing API. A working model endpoint cannot validate this mount.
    yield "billing-keys-plans"
    billing = server.billing_snapshot(cfg)["_api"]
    yield "billing-events"
    now = datetime.now(timezone.utc).replace(microsecond=0)
    params = urlencode(
        {
            "from": (now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "to": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "limit": 1,
        }
    )
    result = native_get(cfg, BILLING + "/events?" + params, billing=billing)
    if not isinstance(result.get("entries"), list):
        raise ValueError


def main(args):
    if len(args) not in (1, 2) or args[0] not in ("cpa", "billing", "keeper"):
        return 2
    pools = [p for p in server.CLIPROXY_STACKS if len(args) == 1 or p["slug"] == args[1]]
    if not pools:
        print("management check failed: inactive pool")
        return 1
    failed = False
    for cfg in pools:
        stage = "startup"
        try:
            for stage in verify(cfg, args[0]):
                pass
        except Exception as exc:
            print(
                "management check failed",
                args[0],
                cfg["slug"],
                stage,
                type(exc).__name__,
                flush=True,
            )
            failed = True
    return int(failed)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
