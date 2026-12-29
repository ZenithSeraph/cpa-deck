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
        self.send(row, action)
        return self.target()

    def send(self, row, action):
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

    def github_channel(self):
        self.catalog["cpa"]["channel"] = "github"
        self.enterContext(patch.object(a, "CATALOG_DIR", self.root))
        (self.root / "releases.json").write_bytes(a.encode(self.catalog))
        return self.enterContext(
            patch.object(
                a.component_feed.feed,
                "latest",
                return_value=dict(component="cpa", version="1.2.0", id=1, files={}),
            )
        )

    def test_online_check_explicit_only_then_pin_stage_switch_and_rollback(self):
        query = self.github_channel()
        self.assertNotIn("upgrade", self.target()["actions"])
        query.assert_not_called()
        row = self.act("check")
        self.assertIn("upgrade", row["actions"])
        self.assertEqual(
            row["candidateDigest"], a.component_feed.feed.fingerprint(query.return_value)
        )
        query.assert_called_once_with("cpa")
        path = self.root / ("program-1.2.0" + (".exe" if os.name == "nt" else ""))
        path.write_bytes(b"new")
        path.chmod(0o700)
        with patch.object(
            a.component_feed,
            "stage_binary",
            return_value=dict(file=str(path), sha256=r.digest(path)),
        ) as stage:
            live = self.act("upgrade")
            stage.assert_called_once()
        self.assertEqual(live["current"], "1.2.0")
        self.assertEqual(live["candidate"], "")
        self.assertEqual(self.act("rollback")["current"], "1.0")
        self.assertEqual(query.call_count, 2)

    def test_failed_refresh_removes_previous_offer_and_keeps_backup(self):
        query = self.github_channel()
        self.assertIn("upgrade", self.act("check")["actions"])
        query.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.act("check")
        self.assertNotIn("upgrade", self.target()["actions"])
        self.assertEqual(self.target()["candidate"], "")
        self.assertEqual(json.loads((self.root / "releases.json").read_bytes()), self.catalog)
        self.assertTrue(self.act("backup")["point"])
        self.assertEqual(query.call_count, 2)

    def test_online_republish_without_version_change_never_stages(self):
        query = self.github_channel()
        self.act("check")
        query.return_value = dict(query.return_value, id=2)
        with patch.object(a.component_feed, "stage_binary") as stage, self.assertRaises(Rejected):
            self.act("upgrade")
        stage.assert_not_called()
        self.assertEqual(self.target()["current"], "1.0")
        self.assertFalse(self.target()["point"])

    def test_keeper_platform_manifest_config_and_layer_must_match(self):
        path = self.root / "keeper.tar"

        def digest(data):
            return a.sha256(data).hexdigest()

        def write(parts):
            with tarfile.open(path, "w") as archive:
                for name, data in parts.items():
                    entry = tarfile.TarInfo(name)
                    entry.size = len(data)
                    archive.addfile(entry, io.BytesIO(data))

        layer = b"synthetic layer"
        config = a.encode(dict(os="linux", architecture="amd64"))
        manifest = a.encode(
            dict(
                schemaVersion=2,
                config=dict(digest="sha256:" + digest(config)),
                layers=[dict(digest="sha256:" + digest(layer))],
            )
        )
        record = dict(sha256=digest(manifest), image_config=digest(config))
        name = "blobs/sha256/"
        parts = {name + digest(blob): blob for blob in (manifest, config, layer)}
        parts["manifest.json"] = a.encode(
            [dict(Config=name + digest(config), Layers=[name + digest(layer)])]
        )
        write(parts)
        a.verify_keeper(path, record)
        with self.assertRaisesRegex(Rejected, "^no_backup$"):
            a.verify_keeper(path, dict(record, sha256="f" * 64))
        for blob in (manifest, config, layer):
            with self.subTest(blob=digest(blob)):
                write({**parts, name + digest(blob): b"changed"})
                with self.assertRaisesRegex(Rejected, "no_backup"):
                    a.verify_keeper(path, record)
        path.write_bytes(b"incomplete")
        with self.assertRaisesRegex(Rejected, "^no_backup$"):
            a.verify_keeper(path, record)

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

    def test_switch_window_is_checked_after_preparing_recovery(self):
        self.catalog["cpa"]["candidate"] = "1.1"
        row = self.target()
        self.assertIs(row["timeGuard"], True)
        limit = int(a.time.time()) + 100
        req = dict(
            self.payload,
            op="run",
            component="cpa",
            scope="all",
            action="upgrade",
            expected=row["revision"],
            point="",
            id="d" * 32,
            switchBy=limit,
        )
        original = a.check_time
        seen = []

        def check(request):
            seen.append(request)
            with patch.object(a.time, "time", return_value=limit if len(seen) >= 3 else limit - 1):
                original(request)

        with (
            patch.object(a, "check_time", side_effect=check),
            patch.object(a.Store, "begin") as begin,
        ):
            with self.assertRaisesRegex(Rejected, "window"):
                self.request(req)
            begin.assert_not_called()
        self.assertEqual(len(seen), 3)
        self.assertEqual(self.target()["current"], "1.0")
        for bad in (dict(switchBy=True), dict(action="backup"), dict(extra=True)):
            with self.assertRaises(Rejected):
                self.request({**req, **bad})

    def test_cpa_activation_fails_then_recovers_without_database_restore(self):
        self.catalog["cpa"]["candidate"] = "1.1"
        self.service.verify_pool.side_effect = [None, RuntimeError("simulation"), None]
        with self.assertRaises(RuntimeError):
            self.act("upgrade")
        self.assertEqual(self.target()["current"], "1.0")
        self.assertEqual(self.service.verify_pool.call_count, 3)

    def assert_incompatible(self):
        row = self.target()
        self.assertTrue(row["healthy"])
        self.assertEqual(row["reason"], "incompatible")
        self.assertNotIn("rollback", row["actions"])
        self.assertTrue({"check", "backup"}.issubset(row["actions"]))
        with self.assertRaisesRegex(Rejected, "incompatible"):
            self.send(row, "rollback")

    def test_keeper_schema_change_forbids_rollback(self):
        self.key = ("keeper", "spruce")
        self.catalog["keeper"]["candidate"] = "1.1"
        self.act("upgrade")
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("CREATE TABLE changed (x INTEGER)")
        self.assert_incompatible()
        self.assertEqual(self.target()["rollbackReason"], "schema")
        self.act("check")
        self.act("backup")
        self.assertEqual(self.target()["current"], "1.1")

    def test_two_upgrades_pin_the_immediate_predecessor_not_the_latest_backup(self):
        catalog = self.catalog["cpa"]
        self.assertEqual(self.target()["rollbackReason"], "no_target")
        catalog["candidate"] = "1.1"
        first = self.act("upgrade")
        self.assertEqual(first["pointVersion"], "1.0")
        program = self.root / "program-1.2"
        program.write_bytes(b"1.2")
        program.chmod(0o700)
        catalog["versions"]["1.2"] = dict(file=str(program), sha256=r.digest(program))
        catalog["candidate"] = "1.2"
        second = self.act("upgrade")
        self.assertEqual(second["pointVersion"], "1.1")
        self.assertNotEqual(second["point"], first["point"])
        self.assertNotIn("rollbackReason", second)
        with self.assertRaisesRegex(Rejected, "changed"):
            self.send(first, "rollback")
        with closing(sqlite3.connect(self.p.ledger)) as db, db:
            db.execute("INSERT INTO usage VALUES(42)")
        backup = self.act("backup")
        self.assertEqual(backup["latest"]["version"], "1.2")
        self.assertEqual(backup["point"], second["point"])
        reverted = self.act("rollback")
        self.assertEqual(reverted["current"], "1.1")
        self.assertEqual(reverted["rollbackReason"], "no_target")
        self.assertNotIn("rollback", reverted["actions"])
        with closing(sqlite3.connect(self.p.ledger)) as db:
            self.assertEqual(db.execute("SELECT sum(amount) FROM usage").fetchone(), (43,))

    def test_rollback_issue_does_not_conflate_target_and_data(self):
        catalog = self.catalog["cpa"]
        catalog["candidate"] = "1.1"
        self.act("upgrade")
        store = r.Store(self.backups, keep=2, free_bytes=0)
        target = a.Target("cpa", [self.p], catalog, store, self.service)
        for change, code in (
            (dict(meta={}), "identity"),
            (dict(mapping={}), "scope"),
            (dict(ids={}), "materials"),
            (dict(version="v1.0.0"), "version"),
            (dict(version="0.9"), "version"),
            (dict(component="keeper", ids={"1.0": "0" * 64}), "image"),
            (dict(switchable=False), "unverified"),
        ):
            with self.subTest(code=code), patch.multiple(target, **change):
                self.assertEqual(target.rollback_issue(), code)
        self.assertEqual(target.rollback_issue(), "")

    def test_cpa_rechecks_the_original_after_configuration_changes_before_capture(self):
        self.catalog["cpa"]["candidate"] = "1.1"
        first = self.act("upgrade")
        capture = r.Store.capture
        config = self.p.config / "config.yaml"

        def changed(store, *args, **kwargs):
            config.write_bytes(b"new settings")
            return capture(store, *args, **kwargs)

        with patch.object(r.Store, "capture", changed), self.assertRaisesRegex(Rejected, "changed"):
            self.send(first, "rollback")
        self.assertEqual(config.read_bytes(), b"new settings")
        self.assertEqual(self.target()["current"], "1.1")
        self.assertEqual(self.target()["point"], first["point"])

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

    def enable_plugin(self):
        self.key = ("billing", "spruce")
        folder = self.p.binary.parent
        self.enterContext(patch.object(a, "CATALOG_DIR", folder))
        self.probe = self.enterContext(patch.object(a, "probe_plugin"))
        candidate = folder / "billing-1.1.0.so"
        candidate.write_bytes(b"approved")
        self.catalog["billing"] = dict(
            verified_switch=True,
            candidate="1.1.0",
            versions={
                "1.0.0": dict(sha256=r.digest(self.p.binary)),
                "1.1.0": dict(file=str(candidate), sha256=r.digest(candidate)),
            },
        )
        return candidate

    def test_billing_upgrade_and_verified_rollback_keep_live_events(self):
        file = self.enable_plugin()
        self.assertTrue(self.target()["automatic"])
        self.act("check")
        self.probe.assert_not_called()
        offer = self.act("upgrade")
        self.probe.assert_called_once_with(self.p, file, "1.1.0")
        self.assertEqual(self.p.binary.read_bytes(), b"approved")
        self.service.verify_pool.assert_called_with(
            self.p, expected_billing=("1.1.0", r.digest(file))
        )
        self.assertIn("rollback", offer["actions"])
        with closing(sqlite3.connect(self.p.ledger)) as db, db:
            db.execute("INSERT INTO usage VALUES (3)")
        self.act("backup")
        self.assertEqual(self.act("rollback")["current"], "1.0.0")
        self.assertEqual(self.p.binary.read_bytes(), b"fixture")
        with closing(sqlite3.connect(self.p.ledger)) as db:
            self.assertEqual(db.execute("SELECT sum(amount) FROM usage").fetchone(), (4,))
        self.assertEqual(self.probe.call_args.args[2], "1.0.0")

    def test_write_after_plugin_probe_requires_fresh_preflight(self):
        self.enable_plugin()
        current = self.act("upgrade")
        capture = r.Store.capture

        def changed(store, *args, **kwargs):
            with closing(sqlite3.connect(self.p.ledger)) as db, db:
                db.execute("INSERT INTO usage VALUES(7)")
            return capture(store, *args, **kwargs)

        with patch.object(r.Store, "capture", changed), self.assertRaisesRegex(Rejected, "changed"):
            self.send(current, "rollback")
        self.assertEqual(self.p.binary.read_bytes(), b"approved")
        self.assertEqual(self.act("rollback")["current"], "1.0.0")
        with closing(sqlite3.connect(self.p.ledger)) as db:
            self.assertEqual(db.execute("SELECT sum(amount) FROM usage").fetchone(), (8,))

    def test_billing_artifact_and_probe_fail_closed(self):
        path = self.enable_plugin()
        old = path.read_bytes()
        path.write_bytes(b"unexpected")
        with self.assertRaises(Rejected):
            self.act("upgrade")
        path.write_bytes(old)
        self.probe.side_effect = Rejected("incompatible")
        with self.assertRaises(Rejected):
            self.act("upgrade")
        self.assertEqual(self.p.binary.read_bytes(), b"fixture")
        self.assertFalse(self.target()["point"])

    def test_billing_reverts_failed_activation_after_readback(self):
        self.enable_plugin()
        self.service.verify_pool.side_effect = [None, RuntimeError("activation"), None]
        with self.assertRaises(RuntimeError):
            self.act("upgrade")
        self.assertEqual(self.probe.call_count, 2)
        self.assertEqual(self.p.binary.read_bytes(), b"fixture")
        self.assertEqual(self.target()["current"], "1.0.0")
        self.assertEqual(self.target()["reason"], "")

    def test_billing_recovery_probe_rechecks_live_settings_before_reversal(self):
        self.enable_plugin()
        config = self.p.config / "config.yaml"
        self.service.verify_pool.side_effect = [None, RuntimeError("activation")]

        def change_during_recovery(pool, file, version):
            if version == "1.0.0":
                config.write_bytes(b"new live settings")

        self.probe.side_effect = change_during_recovery
        with self.assertRaisesRegex(Rejected, "changed"):
            self.act("upgrade")
        self.assertEqual(self.probe.call_count, 2)
        self.assertEqual(self.p.binary.read_bytes(), b"approved")
        self.assertEqual(config.read_bytes(), b"new live settings")
        row = self.target()
        self.assertEqual(row["reason"], "review")
        self.assertFalse(row["actions"])
        self.assertNotIn("rollbackReason", row)

    def test_billing_schema_or_config_drift_blocks_rollback(self):
        self.enable_plugin()
        self.act("upgrade")
        config = self.p.config / "config.yaml"
        old = config.read_bytes()
        config.write_bytes(b"changed")
        with self.assertRaises(Rejected):
            self.act("rollback")
        config.write_bytes(old)
        with closing(sqlite3.connect(self.p.ledger)) as db, db:
            db.execute("ALTER TABLE usage ADD next INTEGER")
        self.assert_incompatible()
        self.assertEqual(self.p.binary.read_bytes(), b"approved")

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
            self.assertEqual(result.features.keys, writes)
            self.assertFalse(result.features.scheduled_updates)
            self.assertFalse(result.features.native_write)
            self.assertFalse(result.features.banked_reset)
            self.assertNotIn("management_key", body)
        units = daily.units("/opt/example/bin/python", "/etc/example/managed.toml")
        self.assertIn("maintenance-daily", units[first.DAILY.replace(".timer", ".service")])
        self.assertIn("Persistent=true", units[first.DAILY])
        with self.assertRaises(Rejected):
            daily.units("/bin/python", "/etc/example/file\nExecStart=example")

    def test_guided_selections_are_independent(self):
        cfg = settings.parse(config_text().encode(), "example")
        args = cfg.site, "api.example.com", "192.0.2.1"
        for option in ("host", "maintenance", "administrators", "banked_reset", "quota_refresh"):
            _, installed = first.managed(*args, False, options={option})
            self.assertTrue(getattr(installed.features, option))
            self.assertEqual(installed.features.scheduled_updates, option == "maintenance")
            self.assertFalse(installed.features.native_write or installed.features.billing_sync)
        for invalid in ({"native_write"}, {"quota_guard"}, {"lifecycle"}):
            with self.assertRaises(settings.ValidationError):
                first.managed(*args, False, options=invalid)
        _, installed = first.managed(*args, True, options=first.OPTIONS)
        self.assertTrue(all(getattr(installed.features, f) for f in first.OPTIONS))
        self.assertFalse(
            installed.features.actions
            or installed.features.prices
            or installed.features.diagnostics
        )
        self.assertEqual(installed.site.maintenance_times, settings.DEFAULT_MAINTENANCE_TIMES)
        self.assertEqual(len(first.timer_names(installed)), 3)

    def test_split_timer_generation_and_validation(self):
        paths = ("/opt/example/bin/python", "/etc/example/managed.toml")
        times = dict(settings.DEFAULT_MAINTENANCE_TIMES, keeper="04:02:05")
        units = daily.units(*paths, times=times, timezone="Europe/Paris")
        self.assertEqual(len(units), 6)
        for key, clock in times.items():
            stem = "cpa-deck-daily-" + key
            self.assertIn("OnCalendar=*-*-* " + clock + " Europe/Paris\n", units[stem + ".timer"])
            self.assertIn("RandomizedDelaySec=0", units[stem + ".timer"])
            self.assertIn("maintenance-daily " + key + "\n", units[stem + ".service"])
        for wrong in (
            {"keeper": "03:00:00"},
            dict(times, billing=times["cpa"]),
            dict(times, cpa=1),
            dict(times, keeper="24:01:00"),
            dict(times, billing="02:20:00\nExtra=1"),
        ):
            with self.assertRaises(settings.ValidationError):
                daily.units(*paths, times=wrong)
        with self.assertRaises(Rejected):
            daily.units(*paths, times=times, timezone="UTC\nUnit=example")

    def test_failed_first_start_disables_only_new_deck_units(self):
        cfg = settings.parse(config_text().encode(), "example")
        for enabled in (True, False):
            _, new = first.managed(
                cfg.site,
                "api.example.com",
                "192.0.2.1",
                enabled,
                options={"maintenance"} if enabled else set(),
            )
            with (
                patch.object(first, "command") as command,
                patch.object(first, "check_portal") as probe,
            ):
                probe.side_effect = RuntimeError("simulated")
                with self.assertRaises(RuntimeError):
                    first.start_portal(new, lambda: True)
                args = list(reversed(first.timer_names(new))) + [first.PROXY, first.UNIT]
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

    def test_existing_connection_choices_generate_only_the_selected_readers(self):
        import tomllib

        cfg = settings.parse(config_text().encode(), "example")
        active = {
            "plugins_enabled": True,
            "plugins": [
                dict(id="cpa-key-billing", registered=True, enabled=True, effective_enabled=True)
            ],
        }
        for options in (set(), {"billing"}, {"keeper"}, {"billing", "keeper"}):
            app = NS(
                plan=("existing", "spruce", "", False),
                deck_mode="off",
                options=set(),
                owner="owner@example.com",
                cfg=cfg,
                connections=frozenset(options),
                tibosay=not options,
                bundle=(Path("example"), Path("wheel"), Path("house")),
            )
            with (
                self.subTest(options=options),
                patch.object(first, "check_empty"),
                patch.object(first, "terminal_account", return_value=(8317, "synthetic")),
                patch.object(first, "exchange", side_effect=[([], {}), (active, {})]) as request,
                patch.object(
                    first, "terminal_database", side_effect=lambda k: "/srv/data/" + k + ".db"
                ) as db,
                patch("builtins.input", return_value="8318"),
                patch.object(first, "getpass", return_value="example password") as secret,
                patch.object(first, "command") as command,
                patch.object(first, "attach") as attach,
                patch.object(first.seed, "install") as install,
            ):
                first.install(app, lambda: True, Mock())
                install.assert_not_called()
                command.assert_called_once()
                calls = [req.args[1] for req in request.call_args_list]
                self.assertEqual(
                    calls, [first.KEYS] + ([first.PLUGINS] if "billing" in options else [])
                )
                attach.assert_called_once()
                links = attach.call_args.args[-1]
                site = attach.call_args.args[2]
                text = first.standalone(site, "spruce", 8317, True, links)
                parsed = tomllib.loads(text)
                self.assertIs(parsed["site"].get("tibosay"), None if options else True)
                self.assertNotIn("tibosay", parsed["pools"][0])
                self.assertNotIn("example password", text + repr(links))
                row = parsed["pools"][0]
                self.assertEqual(row["billing"], "billing" in options)
                self.assertEqual("ledger" in row, "billing" in options)
                self.assertEqual("keeper_db" in row, "keeper" in options)
                self.assertEqual("keeper_port" in row, "keeper" in options)
                self.assertEqual("keeper_file" in row, "keeper" in options)
                self.assertFalse(row["billing_write"] or row["keys_write"])
                self.assertEqual(secret.call_count, 2 if "keeper" in options else 0)
                self.assertEqual(db.call_count, len(options))

    def test_skips_do_not_enable_missing_sources_or_store_credentials(self):
        with (
            patch.object(first, "exchange", return_value=({"plugins_enabled": False}, {})),
            patch("builtins.input", return_value="SKIP"),
        ):
            self.assertEqual(
                first.terminal_addons({"billing", "keeper"}, 8317, "synthetic"), first.Connections()
            )
        with (
            patch.object(first, "exchange", return_value=({}, {})),
            patch("builtins.input", return_value=""),
            self.assertRaises(ValueError),
        ):
            first.terminal_addons({"billing"}, 8317, "synthetic")
        with (
            patch("builtins.input", return_value="8318"),
            patch.object(first, "getpass", side_effect=["one", "two"]),
            self.assertRaises(ValueError),
        ):
            first.terminal_addons({"keeper"}, 8317, "synthetic")
        with patch("builtins.input", return_value="8317"), self.assertRaises(ValueError):
            first.terminal_addons({"keeper"}, 8317, "synthetic")
        with patch.object(first, "terminal_database", return_value=""):
            links = first.terminal_connections(
                first.Connections(True, keeper_port=8318, keeper_password="x")
            )
            self.assertEqual(links, first.Connections(billing=True))
        with (
            patch.object(first, "terminal_database", return_value="/srv/data/both"),
            self.assertRaises(ValueError),
        ):
            first.terminal_connections(
                first.Connections(True, keeper_port=8318, keeper_password="x")
            )

    def test_schema_checks_only_open_existing_tables_read_only(self):
        from cpa_deck.ledger import REQUIRED_COLUMNS

        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        db = root / "ledger #1.db"
        with self.assertRaises((OSError, ValueError)):
            first.check_database("ledger", str(db))
        self.assertFalse(db.exists())
        with closing(sqlite3.connect(db)) as con:
            con.execute("CREATE TABLE request_events (" + ",".join(sorted(REQUIRED_COLUMNS)) + ")")
            con.execute("CREATE VIEW usage_identities AS SELECT 1 AS identity")
            con.commit()
        before = db.read_bytes()
        first.check_database("ledger", str(db))
        with self.assertRaises(ValueError):
            first.check_database("keeper", str(db))
        self.assertEqual(before, db.read_bytes())
        with closing(sqlite3.connect(db)) as con:
            con.execute("DROP VIEW usage_identities")
            con.execute(
                "CREATE TABLE usage_identities(identity, type, auth_type_name, disabled, is_deleted)"
            )
            con.execute("DROP TABLE request_events")
            con.execute("CREATE TABLE request_events(at)")
            con.commit()
        first.check_database("keeper", str(db))
        with self.assertRaises(ValueError):
            first.check_database("ledger", str(db))

    def test_unreadable_database_can_be_skipped_without_privilege_fallback(self):
        db = str(Path.cwd() / "test-only.db")
        with (
            patch.object(first, "command", side_effect=ValueError) as command,
            patch("builtins.input", side_effect=["relative", db, "SKIP"]),
            patch("builtins.print"),
        ):
            self.assertEqual(first.terminal_database("keeper"), "")
        if db.startswith(("/home/", "/root/", "/tmp/", "/var/tmp/", "/run/user/", "/dev/")):
            command.assert_not_called()
        else:
            command.assert_called_once()
            self.assertEqual(command.call_args.args[:4], ("runuser", "-u", "cpa-deck", "--"))
            self.assertNotIn(db, command.call_args.args)
            self.assertEqual(command.call_args.kwargs["data"], db.encode())

    def test_existing_reuses_one_port_only(self):
        cfg = settings.parse(config_text().encode(), "example")
        app = NS(
            plan=("existing", "spruce", "", False),
            deck_mode="off",
            options=set(),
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
