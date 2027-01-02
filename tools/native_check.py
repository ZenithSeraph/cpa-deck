"""Verify the installed wheel against pinned CPA and Billing on isolated Linux loopback."""

from contextlib import ExitStack, contextmanager
from datetime import datetime
from decimal import Decimal
from functools import partial
import hashlib
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from typing import NamedTuple
import unittest
from unittest.mock import patch

import bcrypt
import yaml

from cpa_deck import cpa_api
from cpa_deck.billing_compat import BillingAPI
from cpa_deck.config import Config, Pool
from cpa_deck.managed.seed import BILLING, CPA, download
from cpa_deck.native import Native, budget, key_id, scope

HOST = "127.0.0.1"
MODEL = "deck-test-model"
MEMBERS = {
    CPA: "d7eca54b2efe5ffef8af5c76f6d6fe972ea0f0989153fa99de2b8c51baff0d40",
    BILLING: "94ce229beeacd3e10ef9706d7fd913a785df4fba0efb5d50efcea6ae93b7c240",
}


class Endpoint(NamedTuple):
    port: int
    secret: str
    root: Path
    keys: tuple[str, str]


def verified(folder, asset):
    member = folder / asset.member
    assert member.is_file() and not member.is_symlink()
    assert member.stat().st_size == asset.unpacked
    with member.open("rb") as src:
        assert hashlib.file_digest(src, "sha256").hexdigest() == MEMBERS[asset]
    return member


class LocalModel(BaseHTTPRequestHandler):
    calls = 0

    def log_message(self, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        if self.path != "/v1/chat/completions" or not 0 < length <= 65536:
            return self.send_error(400)
        if json.loads(self.rfile.read(length)).get("model") != MODEL:
            return self.send_error(400)
        type(self).calls += 1
        message = dict(role="assistant", content="sample")
        data = json.dumps(
            dict(
                id="chatcmpl-" + secrets.token_hex(8),
                model=MODEL,
                created=int(time.time()),
                object="chat.completion",
                choices=[dict(index=0, finish_reason="stop", message=message)],
                usage=dict(prompt_tokens=1000, completion_tokens=500, total_tokens=1500),
            )
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def request(port, token, method, path, data=None, headers=None, expected=200):
    conn = HTTPConnection(HOST, port, timeout=10)
    fields = {"Authorization": "Bearer " + token, **(headers or {})}
    body = None
    if data is not None:
        fields["Content-Type"] = "application/json"
        body = json.dumps(data).encode()
    try:
        conn.request(method, path, body=body, headers=fields)
        reply = conn.getresponse()
        assert reply.status == expected, f"unexpected HTTP status {reply.status} on {method} {path}"
        return json.loads(cpa_api.read_reply(reply, 1024 * 1024))
    finally:
        conn.close()


def consume(endpoint, key):
    count = LocalModel.calls
    data = dict(model=MODEL, messages=[dict(role="user", content="sample")], stream=False)
    reply = request(endpoint.port, key, "POST", "/v1/chat/completions", data)
    assert reply["usage"]["total_tokens"] == 1500 and LocalModel.calls == count + 1


def configuration(ep, upstream):
    provider = {
        "name": "deck-loopback",
        "priority": 3,
        "base-url": f"http://{HOST}:{upstream}/v1",
        "keys": [{"api-key": secrets.token_hex(24)}],
        "models": [{"name": MODEL, "alias": MODEL}],
    }
    return {
        "config-version": 8,
        "server": {"host": HOST, "port": ep.port},
        "management": {
            "allow-remote": False,
            "secret-key": bcrypt.hashpw(ep.secret.encode(), bcrypt.gensalt()).decode(),
            "disable-control-panel": True,
            "disable-auto-update-panel": True,
        },
        "access": {"api-keys": list(ep.keys)},
        "oauth": {"auth-dir": str(ep.root / "auth")},
        "routing": {"retry": {"request-retry": 0}},
        "api-keys": {"openai-compatibility": [provider]},
        "observability": {
            "usage": {"usage-statistics-enabled": True},
            "logs": {"request-log": False, "logging-to-file": False},
        },
        "plugins": {
            "enabled": True,
            "dir": str(ep.root / "plugins"),
            "configs": {
                "cpa-key-billing": {
                    "enabled": True,
                    "priority": 100,
                    "state_file": str(ep.root / "billing" / "state.db"),
                    "allow_unpriced_models": False,
                    "codex_fast_mode_billing": False,
                }
            },
        },
    }


def initialise(ep, process):
    deadline = time.monotonic() + 30
    while True:
        assert process.poll() is None, "CPA exited before readiness"
        try:
            request(ep.port, ep.secret, "GET", cpa_api.KEYS)
            break
        except ConnectionRefusedError:
            if time.monotonic() >= deadline:
                raise TimeoutError("CPA readiness timed out") from None
            time.sleep(0.1)
    status = request(ep.port, ep.secret, "GET", cpa_api.PLUGINS)
    plugin = cpa_api.active_billing(status)
    api = BillingAPI().observe(plugin)
    version, generation, digest = api.identity
    assert version == tuple(map(int, BILLING.version.split(".")))
    assert digest == MEMBERS[BILLING]
    api.issuance({"amount": 12, "concurrency": 3})
    path, headers = api.request("GET", "/keys")
    request(ep.port, ep.secret, "GET", path, headers=headers)
    for field, value in (
        ("X-CPA-Plugin-Generation", str(generation + 1)),
        ("X-CPA-Plugin-SHA256", "0" * 64),
    ):
        stale = {**headers, field: value}
        request(ep.port, ep.secret, "GET", path, headers=stale, expected=409)
    path, headers = api.request("POST", "/keys/sync")
    sync = {"keys": list(ep.keys), "allow_empty": False}
    cpa_api.billing_reply(request(ep.port, ep.secret, "POST", path, sync, headers))
    path, headers = api.request("PUT", "/prices")
    price = dict(model_id=MODEL, currency="USD", input_per_1m=10, output_per_1m=20)
    stored = request(ep.port, ep.secret, "PUT", path, price, headers)["price"]
    assert all(stored[k] == v for k, v in price.items())


@contextmanager
def server(folder, root, upstream):
    for name in ("auth", "plugins", "billing"):
        (root / name).mkdir(parents=True)
    shutil.copyfile(verified(folder, BILLING), root / "plugins" / BILLING.member)
    verified(root / "plugins", BILLING)
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        keys = ("sk-test-" + secrets.token_hex(24), "sk-test-" + secrets.token_hex(24))
        ep = Endpoint(sock.getsockname()[1], secrets.token_hex(24), root, keys)
        config = root / "config.yaml"
        config.write_text(yaml.safe_dump(configuration(ep, upstream)), encoding="utf-8")
    with subprocess.Popen(
        [str(verified(folder, CPA)), "-config", str(config)],
        cwd=root,
        env={"HOME": str(root), "PATH": "/usr/bin:/bin", "GOMAXPROCS": "2"},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    ) as process:
        try:
            initialise(ep, process)
            yield ep
            assert process.poll() is None
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


def _test_pool(endpoint, slug="spruce"):
    return Pool(
        slug,
        slug.title(),
        endpoint.port,
        endpoint.secret,
        keys_write=True,
        upstream=True,
        billing=True,
        billing_write=True,
        billing_namespace="8317" if slug == "spruce" else "8402",
    )


def _balances(endpoint):
    # Both deployments write as spruce on separate instances. The second run
    # must leave the first instance's existing plan and consumption intact.
    pool = _test_pool(endpoint)
    records, plans = Native(pool).policies(require_budget=True)
    assert set(records) == {scope(k) for k in endpoint.keys}
    result = []
    for key in endpoint.keys:
        row = records[scope(key)]
        assert row["in_config"] is True
        value = budget(pool, key, records, plans)
        assert value and value["managed"]
        if value["amount"] is not None:
            assert row["plan_id"] == "ops-key-8317-" + scope(key)
            window = plans[row["plan_id"]]["windows"][0]
            assert row["windows"][0]["id"] == window["id"]
            value["windowId"] = window["id"]
        result.append(value)
    return result, set(plans)


def _exercise_budget(endpoint, other, pool, peer, call, profile):
    from tests import support

    path = "/ops-pool-api/spruce/keys/limits"
    query = path + "?pool=" + pool
    key, sibling = endpoint.keys
    kid = key_id(key)
    (initial, untouched), initial_plans = _balances(endpoint)
    assert not initial_plans and initial["amount"] is None and untouched["amount"] is None
    assert initial["concurrency"] == untouched["concurrency"] == 0
    peer_before = _balances(other)

    def read():
        status, data = call(query)
        assert status == 200 and data["pool"] == pool and not data["writePending"]
        assert data["pluginHealth"]["usdBudgets"]
        rows = {row["keyId"]: row for row in data["keys"]}
        assert set(rows) == {kid, key_id(sibling)}
        assert rows[key_id(sibling)]["state"] == "unlimited"
        return rows[kid]

    def save(row, policy, expected=200):
        body = dict(
            pool=pool,
            requestId=support.rid(),
            keyId=kid,
            expectedVersion=row["version"],
            policy=policy,
        )
        status, reply = call(path, body)
        assert status == expected, f"limit write expected {expected}, got {status}"
        if expected == 200:
            assert reply["pool"] == pool and reply["keyId"] == kid
            assert reply["operationStatus"] == "succeeded"

    def verify(policy, used):
        (current, second), plans = _balances(endpoint)
        assert plans == {"ops-key-8317-" + scope(key)} and second == untouched
        assert current["period"] == 86400
        assert current.get("cycleAnchor") == policy.get("cycleAnchor")
        assert current["amount"] == Decimal(policy["amount"]) and current["used"] == used
        assert current["remaining"] == current["amount"] - used
        if "cycleAnchor" in policy or used:
            start = datetime.fromisoformat(current["start"]).timestamp()
            end = datetime.fromisoformat(current["end"]).timestamp()
            assert start <= time.time() < end and abs(end - start - 86400) < 0.001
            if "cycleAnchor" in policy:
                assert end == policy["cycleAnchor"]
        else:
            assert not current["start"] and not current["end"]
        row = read()
        assert row["state"] == "active" and row["policy"] == policy
        assert row["concurrencyLimit"] == current["concurrency"] == 3
        assert Decimal(row["usage"]["used"]) == used
        assert Decimal(row["usage"]["remaining"]) == current["remaining"]
        assert row["usage"]["periodStart"] == current["start"]
        assert row["usage"]["periodEnd"] == current["end"]
        return row, current

    def charge_once(policy):
        consume(endpoint, key)
        charge = Decimal("0.02")
        deadline = time.monotonic() + 10
        while True:
            (charged, _), _ = _balances(endpoint)
            if charged["used"] == charge:
                return verify(policy, charge)
            if time.monotonic() >= deadline:
                raise TimeoutError("loopback charge not posted")
            time.sleep(0.2)

    anchor = int(time.time()) + 1800
    policy = dict(enabled=True, amount="12.00", period="daily", cycleAnchor=anchor)
    profile("daily")
    assert call(query)[0] == 403
    profile("advanced")
    first = read()
    save(first, policy, 403)
    save(first, dict(concurrency=0), 403)
    assert _balances(endpoint) == ([initial, untouched], initial_plans)
    save(first, dict(concurrency=3))
    profile("lead")
    assert call("/ops-pool-api/ocean/keys/limits?pool=" + peer)[0] == 403
    save(first, policy, 409)
    save(read(), policy)
    verify(policy, Decimal(0))

    row, before = charge_once(policy)
    charge = before["used"]
    raised = dict(policy, amount="15.00")
    save(row, dict(raised, cycleAnchor=anchor - 86400))
    row, after = verify(raised, charge)
    assert before["windowId"] == after["windowId"] and before["start"] == after["start"]
    shifted = dict(raised, cycleAnchor=anchor + 600)
    profile("advanced")
    save(row, shifted, 403)
    save(row, dict(enabled=False, amount=None, period=None), 403)
    assert verify(raised, charge)[1] == after
    profile("lead")
    save(row, shifted)
    verify(shifted, Decimal(0))
    row, _ = charge_once(shifted)
    independent = dict(enabled=True, amount="15.00", period="daily")
    save(row, dict(independent, cycleAnchor=None))
    verify(independent, Decimal(0))
    row, _ = charge_once(independent)
    save(row, dict(enabled=False, amount=None, period=None))
    row = read()
    assert row["state"] == "unlimited" and row["concurrencyLimit"] == 3
    (unbound, second), _ = _balances(endpoint)
    assert unbound["amount"] is None and unbound["concurrency"] == 3 and second == untouched
    save(row, shifted)
    verify(shifted, Decimal(0))
    assert _balances(other) == peer_before


def _exercise_routing(call, pool):
    path = "/ops-pool-api/spruce/upstream"

    def submit(action, **options):
        status, reply = call(path, dict(pool=pool, action=action, **options))
        assert status == 200 and reply["ok"], f"unexpected response to {action}: {status}"
        return reply["result"]

    original = submit("routeView")
    assert original["writable"] and original["affinity"]["enabled"] is False
    assert original["mode"] == "round-robin"
    (upstream,) = original["routes"]
    assert upstream["priority"] == 3 and upstream["weight"] == 1
    mode = "weighted-round-robin"
    prepared = submit("routePrepare", version=original["version"], weights=[4])
    leveled = submit("routeLevel", version=prepared["version"], mode=mode, index=0)
    checked = submit("routeView")
    assert leveled["version"] == checked["version"] and checked["mode"] == "round-robin"
    (updated,) = checked["routes"]
    assert updated["priority"] == 0 and updated["weight"] == 4
    assert submit("routeMode", version=leveled["version"], mode=mode, weights=[4])["changed"]
    weighted = submit("routeView")
    assert weighted["mode"] == mode
    assert submit("routeMode", version=weighted["version"], mode="round-robin")["changed"]
    original = submit("routeView")
    assert original["mode"] == "round-robin" and original["routes"][0]["weight"] == 4
    draft = dict(enabled=True, ttl="30m", subagents=False, rebind="quota")
    assert submit("routeAffinity", version=original["version"], changes=draft)["changed"]
    after = submit("routeView")
    assert after["affinity"] == draft and after["mode"] == original["mode"]
    assert submit("routeAffinity", version=after["version"], changes={"enabled": False})["changed"]
    assert submit("routeView")["affinity"] == draft | {"enabled": False}


def exercise_standalone(endpoint, other):
    from tests import support
    from tests.test_issuance import edit

    site = support.Site()
    site.a = _test_pool(endpoint)
    site.b = _test_pool(other, "ocean")
    site.cfg = Config(
        support.HOST,
        support.PUBLIC,
        "https://example.cloudflareaccess.com",
        secrets.token_hex(32),
        endpoint.root / "deck-state",
        8740,
        {"spruce": site.a, "ocean": site.b},
    )

    def call(path, body=None):
        response = site.request(path, support.MEMBER, body)
        return response.status_code, response.json()

    def profile(name):
        edit(site, name, "Add" if name == "daily" else "Set")

    with support.running(site):
        _exercise_budget(endpoint, other, site.a.number, site.b.number, call, profile)
        _exercise_routing(call, site.a.number)
        print("Verified session affinity and options in one conditional CPA update", flush=True)


def exercise_managed(endpoint, other):
    from tests import test_managed

    with ExitStack() as stack:
        stack.callback(unittest.doModuleCleanups)
        temporary = partial(tempfile.TemporaryDirectory, dir=endpoint.root)
        with patch.object(test_managed, "TemporaryDirectory", temporary):
            test_managed.setUpModule()
        app = test_managed.server
        credentials = {}
        for slug, instance in (("spruce", endpoint), ("ocean", other)):
            cfg = app.stack_by_id(slug)
            credentials[Path(cfg["keeperDataDir"]).parent / ".env"] = instance.secret
            target = dict(
                port=instance.port,
                apiBase=f"http://127.0.0.1:{instance.port}",
                configPath=str(instance.root / "config.yaml"),
            )
            stack.enter_context(patch.dict(cfg, target))

        def secret(path, field):
            assert field == "CPA_MANAGEMENT_KEY"
            return credentials[Path(path)]

        stack.enter_context(patch.object(app, "read_env_value", secret))
        access = test_managed.AccessTests()
        access.setUpClass()
        stack.callback(access.tearDownClass)
        stack.callback(access.doCleanups)
        access.setUp()

        def call(path, body=None):
            return access.request(path, access.headers(), "GET" if body is None else "POST", body)

        _exercise_budget(endpoint, other, "8317", "8402", call, access._profile)


def run(folder):
    assert {name for _, name in socket.if_nameindex()} == {"lo"}
    assert os.geteuid() != 0 and not os.getgroups()
    # Use the installed wheel. Only the synthetic fixtures come from the checkout.
    checkout = Path(__file__).resolve().parents[1]
    assert Path(cpa_api.__file__).resolve().is_relative_to(Path(sys.prefix))
    sys.path.append(str(checkout))
    from tests import support

    assert Path(support.__file__).resolve() == checkout / "tests" / "support.py"
    with ExitStack() as stack:
        temp = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=folder)))
        stub = stack.enter_context(ThreadingHTTPServer((HOST, 0), LocalModel))
        threading.Thread(target=stub.serve_forever, daemon=True).start()
        stack.callback(stub.shutdown)
        a = stack.enter_context(server(folder, temp / "one", stub.server_port))
        b = stack.enter_context(server(folder, temp / "two", stub.server_port))
        print("Verified two pinned Billing plugins and CPA route preconditions", flush=True)
        # Only this isolated test process recognizes our local model as a
        # supported provider. The actual CPA config and writes stay on loopback.
        from cpa_deck.managed import deck_providers

        local = ("openai-compatibility", f"http://{HOST}:{stub.server_port}/v1", "Loopback")
        with patch.dict(deck_providers._ROUTES, loopback=local):
            exercise_standalone(a, b)
        print("Verified equal tiers and weighted routing with the loopback provider", flush=True)
        exercise_managed(b, a)
        print("Verified standalone and managed budgets against loopback CPA", flush=True)


def main():
    if not __debug__ or len(sys.argv) != 3 or sys.argv[1] not in {"download", "run"}:
        raise SystemExit("Usage: native_check.py (download|run) PRIVATE_TEMP_DIR")
    os.umask(0o077)
    folder = Path(sys.argv[2]).resolve(strict=True)
    assert folder.stat().st_uid == os.geteuid() and folder.stat().st_mode & 0o077 == 0
    if sys.argv[1] == "download":
        for asset in MEMBERS:
            download(asset, folder)
            verified(folder, asset).chmod(0o500)
    else:
        run(folder)


if __name__ == "__main__":
    main()
