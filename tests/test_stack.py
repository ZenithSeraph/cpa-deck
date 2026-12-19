"""Exercise the adapter on local fixtures, without Docker, Nginx or a running CPA."""

from contextlib import closing, nullcontext
import io
import json
import os
from pathlib import Path
import sqlite3
import tarfile
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from cpa_deck.managed import stack_adapter as a, recovery as r, first_install as first
from cpa_deck.managed import daily, settings, maintenance
from cpa_deck.managed.maintenance import Rejected
from tests.managed_support import config_text


class SyntheticStack(unittest.TestCase):
    def setUp(self):
        root = self.root = Path(self.enterContext(TemporaryDirectory()))
        self.backups = root / "points"
        self.backups.mkdir()
        self.p = NS(
            port=8400,
            slug="spruce",
            data=root / "data",
            config=root / "config",
            keeper=root / "keeper",
            ledger=root / "ledger.db",
            binary=root / "billing",
            compose=root / "keeper" / "compose.yaml",
            page=root / "management.html",
            units=[root / "spruce.service"],
            names=["spruce.service"],
        )
        p = self.p
        for path in (p.data / "auths", p.config, p.keeper / "data"):
            path.mkdir(parents=True)
        for path in (
            p.config / "config.yaml",
            p.page,
            p.units[0],
            p.binary,
            p.keeper / ".env",
            p.data / "auths/fixture",
        ):
            path.write_bytes(b"fixture")
        self.db = p.keeper / "data/app.db"
        for path in (self.db, p.ledger):
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("CREATE TABLE usage (amount INTEGER)")
                db.execute("INSERT INTO usage VALUES (1)")
        self.catalog = {k: dict(versions={}) for k in ("cpa", "keeper", "billing")}
        self.catalog["billing"]["versions"]["1.0"] = dict(sha256=r.digest(p.binary))
        self.images = {}
        self.link = root / "program"
        for version in ("1.0", "1.1"):
            program = root / ("program-" + version + (".exe" if os.name == "nt" else ""))
            program.write_bytes(version.encode())
            program.chmod(0o700)
            self.catalog["cpa"]["versions"][version] = dict(
                file=str(program), sha256=r.digest(program)
            )
            blob = json.dumps(dict(version=version)).encode()
            signature = a.sha256(blob).hexdigest()
            self.images["sha256:" + signature] = blob
            self.catalog["keeper"]["versions"][version] = dict(sha256=signature)
        self.current = Path(self.catalog["cpa"]["versions"]["1.0"]["file"])
        self.image = next(iter(self.images))
        self.service = NS(
            P=NS(cpa_binary=str(self.link)),
            _run=self.run_service,
            verify_pool=Mock(),
            _compose=lambda pool, v: dict(services=dict(keeper=dict(image=v))),
        )
        p.compose.write_bytes(a.encode(self.service._compose(p, self.image)))
        self.health = self.enterContext(patch.object(a.Target, "healthy", return_value=True))
        for module in (r, a):
            self.enterContext(
                patch.object(module, "trusted", side_effect=lambda path, **_: Path(path).stat())
            )
        self.enterContext(patch.object(Path, "readlink", side_effect=lambda: self.current))
        self.enterContext(patch.object(a, "switch", side_effect=self.switch))
        if os.name != "posix":
            self.enterContext(patch.object(r, "locked", return_value=nullcontext()))
        self.key = ("cpa", "all")
        self.payload = dict(op="status", schema=1, pools=["spruce"])

    def switch(self, link, previous, target):
        self.assertEqual(self.current, previous)
        self.current = target

    def run_service(self, *args):
        if args[:3] == ("docker", "image", "inspect"):
            return "10240" if args[-2] == "{{.Size}}" else args[-1]
        if args[:3] == ("docker", "image", "save"):
            with tarfile.open(args[4], "w") as tar:
                manifest = json.dumps([dict(Config="config", Layers=["layer"])]).encode()
                for name, raw in (
                    ("config", self.images[args[-1]]),
                    ("manifest.json", manifest),
                    ("layer", b"fixture"),
                ):
                    info = tarfile.TarInfo(name)
                    info.size = len(raw)
                    tar.addfile(info, io.BytesIO(raw))
        elif args[:2] == ("docker", "compose"):
            self.image = json.loads(self.p.compose.read_bytes())["services"]["keeper"]["image"]
        else:
            self.assertEqual(args[:2], ("systemctl", "restart"))
        return ""

    def request(self, payload):
        return a.dispatch(
            None,
            payload,
            self.catalog,
            r.Store(self.backups, keep=2, free_bytes=0),
            self.service,
            [self.p],
        )

    def target(self):
        return next(
            row
            for row in self.request(self.payload)["items"]
            if (row["component"], row["scope"]) == self.key
        )

    def act(self, action):
        row = self.target()
        self.assertIn(action, row["actions"])
        self.request(
            dict(
                self.payload,
                op="run",
                component=self.key[0],
                scope=self.key[1],
                action=action,
                expected=row["revision"],
                point=row["point"] if action == "rollback" else "",
                id="c" * 32,
            )
        )
        return self.target()

    def test_keeper_image_backup_reuse_and_live_writes(self):
        self.key = ("keeper", "spruce")
        self.catalog["keeper"]["candidate"] = "1.1"
        first_point = self.act("backup")["point"]
        self.assertTrue(self.act("backup")["latest"]["reused"])
        update = self.act("upgrade")
        self.assertEqual(update["current"], "1.1")
        self.assertEqual(update["point"], first_point)
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("INSERT INTO usage VALUES(7)")
        latest = self.act("backup")
        self.assertFalse(latest["latest"]["reused"])
        self.assertEqual(latest["point"], first_point)
        self.assertEqual(self.act("rollback")["current"], "1.0")
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT sum(amount) FROM usage").fetchone(), (8,))

    def test_cpa_activation_fails_then_recovers_without_database_restore(self):
        self.catalog["cpa"]["candidate"] = "1.1"
        self.service.verify_pool.side_effect = [None, RuntimeError("simulation"), None]
        with self.assertRaises(RuntimeError):
            self.act("upgrade")
        self.assertEqual(self.target()["current"], "1.0")
        self.assertEqual(self.service.verify_pool.call_count, 3)

    def test_keeper_schema_change_forbids_rollback(self):
        self.key = ("keeper", "spruce")
        self.catalog["keeper"]["candidate"] = "1.1"
        self.act("upgrade")
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("CREATE TABLE changed (x INTEGER)")
        with self.assertRaisesRegex(Rejected, "incompatible"):
            self.act("rollback")
        self.assertEqual(self.target()["current"], "1.1")

    def test_cpa_checked_backup_reuse_and_identity_drift(self):
        self.catalog["cpa"]["candidate"] = "1.1"
        point = self.act("backup")["point"]
        self.assertEqual(self.act("upgrade")["point"], point)
        (self.p.data / "auths/fixture").write_bytes(b"edited")
        with self.assertRaisesRegex(Rejected, "changed"):
            self.act("rollback")
        self.assertEqual(self.target()["current"], "1.1")

    def test_unavailable_candidate_does_not_prevent_data_backup(self):
        self.catalog["cpa"].update(candidate="1.1")
        self.catalog["cpa"]["versions"]["1.1"]["file"] = str(self.root / "program-missing")
        with self.assertRaises(OSError):
            self.act("check")
        self.assertEqual(self.act("backup")["latest"]["version"], "1.0")

    def test_failed_precheck_does_not_switch_or_create_point(self):
        self.catalog["cpa"]["candidate"] = "1.1"
        self.service.verify_pool.side_effect = RuntimeError("simulation")
        with self.assertRaises(RuntimeError):
            self.act("upgrade")
        self.assertEqual(self.target()["current"], "1.0")
        self.assertFalse(list(self.backups.iterdir()))

    def test_incompatible_candidate_keeps_verified_rollback_available(self):
        self.catalog["cpa"]["candidate"] = "1.1"
        self.act("upgrade")
        path = self.root / ("program-2.0" + (".exe" if os.name == "nt" else ""))
        path.write_bytes(b"2.0")
        path.chmod(0o700)
        self.catalog["cpa"]["versions"]["2.0"] = dict(file=str(path), sha256=r.digest(path))
        self.catalog["cpa"]["candidate"] = "2.0"
        cfg = NS(features=NS(scheduled_updates=True))
        with patch.object(
            maintenance, "exchange", side_effect=lambda _, payload: self.request(payload)
        ):
            public = maintenance.targets(cfg, ["spruce"])[self.key][0]
        self.assertEqual(public["reason"], "candidate_incompatible")
        self.assertNotIn("upgrade", public["actions"])
        self.assertIn("rollback", public["actions"])
        self.assertEqual(self.act("rollback")["current"], "1.0")

    def test_wrong_target_and_stale_request(self):
        for payload in (
            dict(self.payload, pools=["ocean"]),
            dict(self.payload, force=True),
            dict(
                self.payload,
                op="run",
                id="c" * 32,
                component="cpa",
                action="backup",
                scope="all",
                point="",
                expected="b" * 64,
            ),
        ):
            with self.assertRaises(Rejected):
                self.request(payload)
        self.assertFalse(any(self.backups.iterdir()))

    def test_ledger_only_snapshot_includes_wal_and_preserves_new_rows(self):
        self.key = ("billing", "spruce")
        with closing(sqlite3.connect(self.p.ledger)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("INSERT INTO usage VALUES(2)")
            db.commit()
            row = self.act("backup")
            self.assertEqual(row["actions"], ["check", "backup"])
            with closing(sqlite3.connect(self.backups / row["point"] / "data.db")) as copy:
                self.assertEqual(copy.execute("SELECT sum(amount) FROM usage").fetchone(), (3,))
            db.execute("INSERT INTO usage VALUES(3)")
            db.commit()
            self.assertNotEqual(self.act("backup")["point"], row["point"])


class FirstInstall(unittest.TestCase):
    def test_managed_template_and_timer(self):
        cfg = settings.parse(config_text().encode(), "example")
        for writes in (False, True):
            body, result = first.managed(cfg.site, "api.example.com", "192.0.2.1", writes)
            self.assertEqual(result.site.portal_port, 18743)
            self.assertEqual(result.features.scheduled_updates, writes)
            self.assertEqual(result.features.native_write, writes)
            self.assertFalse(result.features.banked_reset)
            self.assertNotIn("management_key", body)
        units = daily.units("/opt/example/bin/python", "/etc/example/managed.toml")
        self.assertIn("maintenance-daily", units[first.DAILY.replace(".timer", ".service")])
        self.assertIn("Persistent=true", units[first.DAILY])
        with self.assertRaises(Rejected):
            daily.units("/bin/python", "/etc/example/file\nExecStart=example")

    def test_failed_first_start_disables_only_new_deck_units(self):
        cfg = settings.parse(config_text().encode(), "example")
        for enabled in (True, False):
            _, new = first.managed(cfg.site, "api.example.com", "192.0.2.1", enabled)
            with (
                patch.object(first, "command") as command,
                patch.object(first, "check_portal") as probe,
            ):
                probe.side_effect = RuntimeError("simulated")
                with self.assertRaises(RuntimeError):
                    first.start_portal(new, lambda: True)
                args = ([first.DAILY] if enabled else []) + [first.PROXY, first.UNIT]
                command.assert_called_with("systemctl", "disable", "--now", *args)
                self.assertFalse(any("enable" in c.args for c in command.call_args_list))

    def test_portal_does_not_accept_anonymous_success(self):
        cfg = settings.parse(config_text().encode(), "example")
        with patch.object(first.http.client, "HTTPConnection") as client:
            client.return_value.getresponse.return_value.status = 200
            with self.assertRaises(settings.ValidationError):
                first.check_portal(cfg.site)
            client.return_value.getresponse.return_value.status = 403
            first.check_portal(cfg.site)
            self.assertEqual(
                client.return_value.request.call_args.kwargs["headers"],
                {"Host": cfg.site.portal_host},
            )

    def test_existing_authorization_failure_is_not_retried(self):
        with (
            patch.object(first, "exchange", side_effect=RuntimeError) as exchange,
            self.assertRaises(RuntimeError),
        ):
            first.verify_existing(8317, "synthetic")
        exchange.assert_called_once()
        self.assertEqual(exchange.call_args.args[:2], (8317, first.KEYS))

    def test_existing_reuses_one_port_only(self):
        cfg = settings.parse(config_text().encode(), "example")
        app = NS(
            plan=("existing", "spruce", "", False),
            owner="owner@example.com",
            cfg=cfg,
            bundle=(Path("example"), Path("wheel"), Path("house")),
        )
        with (
            patch.object(first, "check_empty"),
            patch.object(first, "terminal_account", return_value=(8317, "synthetic")),
            patch.object(first, "exchange", return_value=([], {})) as request,
            patch.object(first, "command") as command,
            patch.object(first, "attach") as attach,
            patch.object(first.seed, "install") as install,
        ):
            first.install(app, lambda: True, Mock())
            install.assert_not_called()
            attach.assert_called_once()
            request.assert_called_once()
            command.assert_called_once()
            self.assertNotIn("--managed", command.call_args.args)
            self.assertNotIn("synthetic", str(command.call_args))
