"""From an existing CPA through the setup guide to a running, authenticated Deck."""

from contextlib import closing, contextmanager, redirect_stdout
from dataclasses import replace
from datetime import datetime, timezone
from io import StringIO
import json
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory
import time
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import urlencode

from cpa_deck.config import load
from cpa_deck.managed import first_install as install, guide
from cpa_deck.native import scope
from tests.support import HOST, MEMBER, OWNER, Issuer, MockCPA, Site, running
from tests.test_codex_login import STATE, offer
from tests.test_metrics import item
from tests.test_setup import config


def authorize_account(method, path, body):
    """Synthetic OAuth peer. It never contacts an identity provider."""
    if (method, path) == ("GET", "auth-url?provider=codex&is_webui=false"):
        return 200, offer()
    if (method, path) == ("DELETE", "session?state=" + STATE):
        return 200, dict(status="ok", cancelled=True)
    if (method, path) == ("POST", "callback") and body == dict(
        state=STATE, code="example", provider="codex"
    ):
        return 200, dict(status="ok")
    if (method, path) == ("GET", "status?state=" + STATE):
        return 200, dict(status="ok", saved=True, adopted=True)
    return 400, {}


class CachedQuota(MockCPA):
    base = ""
    cache_stamp = staticmethod(lambda: int(time.time()))

    def answer(self, req):
        path = req.path.removeprefix(self.base + "/api/v1/")
        self.trace.append(path)
        body = json.loads(req.rfile.read(int(req.headers["Content-Length"])))
        if req.command != "POST" or req.headers.get("X-CPA-Usage-Keeper-Request") != "fetch":
            return 400, {}
        if self.fail:
            return self.fail, {}
        if path == "auth/login" and body == {"password": self.secret}:
            return 200, {}, ("Set-Cookie", "session=fixture; HttpOnly; Path=/")
        if req.headers.get("Cookie") != "session=fixture":
            return 401, {}
        if path == "quota/cache" and body == {"auth_indexes": ["sample"]}:
            return 200, dict(items=[item("sample", stamp=self.cache_stamp())])
        if path == "auth/logout":
            return 200, {}
        return 404, {}


def databases(root, key):
    with closing(sqlite3.connect(root / "ledger.db")) as db:
        db.execute("""CREATE TABLE request_events(
            at INTEGER, scope TEXT, billing_model TEXT, upstream_model TEXT, failed INTEGER,
            total_cost REAL, currency TEXT, accounting_quality TEXT, price_source TEXT,
            uncached_input_tokens INTEGER, cache_read_tokens INTEGER, cache_write_tokens INTEGER,
            billed_output_tokens INTEGER)""")
        for hours in (1, 36, 80):
            db.execute(
                """INSERT INTO request_events VALUES
                   (?,?,'example-lite','example-lite',0,1.25,'USD','complete','reference',8,0,0,2)""",
                (time.time_ns() - hours * 3600 * 10**9, scope(key)),
            )
        db.commit()
    with closing(sqlite3.connect(root / "keeper.db")) as db:
        db.execute(
            "CREATE TABLE usage_identities(identity,type,auth_type_name,disabled,is_deleted)"
        )
        db.execute("INSERT INTO usage_identities VALUES ('sample','codex','oauth',0,0)")
        db.commit()


@contextmanager
def connected(*addons, skip=(), codex=False, empty=False, prefix=""):
    """Only substitute terminal input, host provisioning and the identity provider."""
    s = Site()
    s.cpa = MockCPA()
    s.cpa.oauth = authorize_account
    s.keeper = CachedQuota()
    s.keeper.base = prefix.rstrip("/")
    s.cpa.billing_available = "billing" in addons and "billing" not in skip
    with TemporaryDirectory() as tmp, s.cpa.server() as port, s.keeper.server() as keeper_port:
        root = Path(tmp).resolve()
        databases(root, s.cpa.keys[0])
        if empty:
            s.cpa.keys.clear()
            s.cpa.sync([])
        cfg = config(root)
        cfg = replace(cfg, site=replace(cfg.site, portal_host=HOST))
        issuer = Issuer(cfg.site)
        token = issuer.assertion(OWNER)
        app = guide.Guide(cfg, OWNER, (root, root / "deck.whl", root / "wheels"))
        app.auth._key_for = lambda kid: issuer.key.public_key()
        owner_id = "member-" + "a" * 32
        app.auth._roster_bytes = lambda: json.dumps(
            {
                "ownerMemberId": owner_id,
                "accounts": {OWNER: dict(globalAdmin=True, memberId=owner_id, identity="sample")},
            }
        ).encode()
        actor = app.actor(token)
        assert actor

        def submit(**fields):
            page = app.render(True, actor).decode()
            ticket = re.search('name="ticket" value="([^"]+)"', page)[1]
            assert app.start(actor, token, urlencode(dict(fields, ticket=ticket)).encode())

        def database(kind):
            if kind in skip:
                return ""
            path = root / (kind + ".db")
            install.check_database(kind, path)
            return str(path)

        def stage(src, owner, site, slug, number, key, links):
            assert owner == OWNER and number == port and key == s.cpa.secret
            for extension, secret in (("management", key), ("keeper", links.keeper_password)):
                if secret:
                    path = root / f"{slug}.{extension}"
                    path.write_text(secret)
                    path.chmod(0o600)
            text = install.standalone(site, slug, number, links=links)
            path = root / "deck.toml"
            path.write_text(
                text.replace("/etc/cpa-deck", root.as_posix()).replace(
                    "/var/lib/cpa-deck", (root / "state").as_posix()
                ),
                encoding="utf-8",
            )
            s.cfg = load(path)
            s.a = s.cfg.pools[slug]

        submit(go="existing")
        options = {k: "yes" for k in addons}
        if codex:
            options["codex_login"] = "yes"
        submit(go="review", slug="spruce", **options)
        answers = ["SKIP"] if "billing" in skip else []
        if "keeper" in addons:
            answers.append("SKIP" if "keeper" in skip else str(keeper_port) + prefix)
        with (
            patch.object(install, "check_empty"),
            patch.object(install, "terminal_account", return_value=(port, s.cpa.secret)),
            patch("builtins.input", side_effect=answers),
            patch.object(install, "getpass", return_value=s.keeper.secret),
            patch.object(install, "terminal_database", side_effect=database),
            patch.object(install, "command") as commands,
            patch.object(install, "attach", side_effect=stage),
        ):
            submit(go="install", confirm="yes")
            app.worker.join(10)
            assert not app.worker.is_alive() and app.state == "done", app.failed_at
            commands.assert_called_once()
        s.connected = app.connections
        s.finish = app.render(True, actor).decode()
        with running(s):
            yield s


class ExistingUsers(TestCase):
    def test_directory_requires_current_roster_and_ledger_for_idle_keys(self):
        with connected("billing") as s, patch("cpa_deck.service.time", wraps=time) as clock:
            clock.monotonic.return_value = time.monotonic()

            def snapshot():
                clock.monotonic.return_value += 25
                return s.data("/ops-api/status")["cliproxyStacks"][0]

            def amounts():
                key = s.directory()["keys"][0]
                return [key[period].get("requests") for period in ("usage24h", "usage72h")]

            old = snapshot()
            self.assertEqual(amounts(), [1, 2])
            clock.monotonic.return_value += 121
            self.assertEqual(amounts(), [None, None])
            snapshot()
            s.cpa.keys[:] = ["new-example-key"]
            self.assertEqual(amounts(), [None, None])
            current = snapshot()
            self.assertNotEqual(current["memberRevision"], old["memberRevision"])
            self.assertEqual(current["apiKeyCount"], old["apiKeyCount"])
            self.assertEqual(amounts(), [0, 0])
            self.assertEqual(current["keyUsage"]["usage72h"]["requests"], 2)
            s.cpa.fail = 503
            failed = snapshot()
            self.assertFalse(failed["keyUsage"]["keysAvailable"])
            s.cpa.fail = 0
            self.assertEqual(amounts(), [None, None])
            snapshot()
            self.assertEqual(amounts(), [0, 0])
            s.a.ledger.rename(s.a.ledger.with_suffix(".held"))
            self.assertFalse(snapshot()["keyUsage"]["available"])
            self.assertEqual(amounts(), [None, None])

    def test_keeper_under_a_subpath_only_authenticates_at_the_configured_base(self):
        with connected("keeper", prefix="/group/usage-1/") as s:
            self.assertEqual(s.a.keeper_base_path, "/group/usage-1")
            row = s.data("/ops-api/status")["cliproxyStacks"][0]
            self.assertEqual(row["quotaSummary"]["cachedAccounts"], 1)
            self.assertEqual(s.keeper.trace, ["auth/login", "quota/cache", "auth/logout"])
            self.assertNotIn(s.keeper.base, json.dumps(row))

    def test_wrong_keeper_base_never_retries_at_root(self):
        with connected("keeper", prefix="/other") as s:
            s.keeper.base = ""
            row = s.data("/ops-api/status")["cliproxyStacks"][0]
            self.assertFalse(row["quotaSummary"]["sourceAvailable"])
            self.assertTrue(row["ok"])
            self.assertEqual(s.keeper.trace, ["/other/api/v1/auth/login"])

    def test_keeper_refreshed_during_collection_is_not_a_future_sample(self):
        with (
            connected("keeper") as s,
            patch("cpa_deck.metrics.datetime", wraps=datetime) as wall,
            patch("cpa_deck.metrics.time") as clock,
        ):
            start = int(time.time())
            wall.now.return_value = datetime.fromtimestamp(start, timezone.utc)
            clock.monotonic.side_effect = time.monotonic
            clock.time.return_value = start

            def refreshed_during_request():
                clock.time.return_value = start + 1
                return start + 1

            s.keeper.cache_stamp = refreshed_during_request
            stack = s.data("/ops-api/status")["cliproxyStacks"][0]
            self.assertEqual(stack["quotaSummary"]["cachedAccounts"], 1)
            self.assertEqual(s.keeper.trace, ["auth/login", "quota/cache", "auth/logout"])
            # A value still in the future when the HTTP response arrives is invalid.
            s.keeper.cache_stamp = lambda: start + 2
            with patch("cpa_deck.service.time") as service_clock:
                service_clock.monotonic.return_value = time.monotonic() + 90
                service_clock.time.return_value = start + 1
                stack = s.data("/ops-api/status?refresh=1")["cliproxyStacks"][0]
            self.assertEqual(stack["quotaSummary"]["cachedAccounts"], 0)
            self.assertEqual(s.keeper.trace, ["auth/login", "quota/cache", "auth/logout"] * 2)

    def test_late_keeper_start_recovers_without_replaying_rejected_credentials(self):
        for failure in (503, 401, 403):
            with (
                self.subTest(failure=failure),
                connected("billing", "keeper", prefix="/usage") as s,
                patch("cpa_deck.metrics.time") as clock,
                patch("cpa_deck.service.time", clock),
            ):
                clock.time.return_value = time.time()
                s.keeper.fail = failure
                for seconds in (0, 45, 90):
                    clock.monotonic.return_value = 1000 + seconds
                    row = s.data("/ops-api/status?refresh=1")["cliproxyStacks"][0]
                    self.assertTrue(row["ok"] and row["keyUsage"]["available"])
                    info = row["quotaSummary"]
                    ready = seconds == 90 and failure == 503
                    self.assertEqual(info["sourceAvailable"], ready)
                    self.assertEqual(bool(info.get("authBlocked")), failure != 503)
                    self.assertNotIn(s.keeper.secret, json.dumps(row))
                    self.assertEqual(
                        s.keeper.trace,
                        ["auth/login"]
                        + (["auth/login", "quota/cache", "auth/logout"] if ready else []),
                    )
                    s.keeper.fail = 0

    def test_no_eligible_identity_does_not_claim_to_have_checked_login(self):
        from cpa_deck import cli

        with connected("keeper", codex=True) as s:
            with closing(sqlite3.connect(s.a.keeper_db)) as db:
                db.execute("UPDATE usage_identities SET disabled=1")
                db.commit()
            row = s.data("/ops-api/status")["cliproxyStacks"][0]
            self.assertTrue(row["ok"])
            self.assertFalse(row["quotaSummary"]["cacheChecked"])
            self.assertEqual(row["quotaSummary"]["codexAccounts"], 0)
            with (
                patch("sys.argv", ["cpa-deck", "probe"]),
                patch.object(cli, "load", return_value=s.cfg),
                patch.object(cli.os, "umask"),
                redirect_stdout(StringIO()) as output,
            ):
                cli.main()
            self.assertIn("cache login not tested", output.getvalue())
            self.assertNotIn(s.keeper.secret, output.getvalue())
            self.assertEqual(s.keeper.trace, [])

    def test_guide_to_first_dashboard_and_scoped_member(self):
        both = ("billing", "keeper")
        for addons, skip in (
            ((), ()),
            (("billing",), ()),
            (("keeper",), ()),
            (both, ()),
            (both, ("billing", "keeper")),
            (both, ("ledger",)),
        ):
            with self.subTest(addons=addons, skip=skip), connected(*addons, skip=skip) as s:
                selected = set(addons) - set(skip)
                if "billing" in selected and "ledger" not in skip:
                    selected.add("ledger")
                self.assertEqual(s.connected, selected)
                pool = s.data("/ops-access")["pools"][0]
                self.assertEqual({k for k in ("ledger", "billing", "keeper") if pool[k]}, selected)
                self.assertFalse(pool["writable"] or pool["limits"] or pool["codexLogin"])
                s.grant()
                path = "/ops-pool-api/spruce/"
                self.assertEqual(s.request("/ops-api/status", MEMBER).status_code, 403)
                res = s.data(path + "status", MEMBER)
                row = res["cliproxyStacks"][0]
                self.assertTrue(all(c["ok"] for c in row["checks"]))
                self.assertEqual(row["apiKeyCount"], 1)
                self.assertEqual(row["quotaSummary"]["sourceAvailable"], "keeper" in selected)
                self.assertEqual(
                    s.keeper.trace,
                    ["auth/login", "quota/cache", "auth/logout"] if "keeper" in selected else [],
                )
                usage = row["keyUsage"]
                self.assertEqual(usage["available"], "ledger" in selected)
                if "ledger" in selected:
                    self.assertEqual(usage["usage24h"]["requests"], 1)
                    self.assertEqual(usage["usage72h"]["requests"], 2)
                limits = s.data(path + "keys/limits?pool=" + s.a.number, MEMBER)
                self.assertEqual(limits["pluginHealth"]["available"], "billing" in selected)
                denied = s.request(path + "keys/create", MEMBER, body=s.create())
                self.assertEqual(denied.status_code, 403)
                self.assertTrue(all(method == "GET" for method, _ in s.cpa.trace))
                for value in (s.cpa.secret, s.cpa.keys[0], s.keeper.secret):
                    self.assertNotIn(value, s.finish + json.dumps([res, limits, pool]))
