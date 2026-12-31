from contextlib import redirect_stdout
from dataclasses import asdict
from io import StringIO
import json
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfoNotFoundError

from cpa_deck.config import load, credential, pool_config
from cpa_deck import metrics
from cpa_deck.state import State
from tools.export_ui import export, INTERNAL, PUBLIC
from tests.support import BILLING_LINK

ROOT = Path(__file__).resolve().parents[1]


class ConfigTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.secret = self.root / "management"
        self.secret.write_text(secrets.token_urlsafe(32) + "\n")
        self.secret.chmod(0o600)
        self.cfg = self.root / "deck.toml"
        self.base = (ROOT / "examples/deck.toml").read_text(encoding="utf8")
        self.base = self.base.replace('"/var/lib/cpa-deck"', json.dumps(str(self.root / "state")))
        self.base = self.base.replace(
            '"/etc/cpa-deck/spruce.management"', json.dumps(str(self.secret))
        )
        self.valid = self.base.replace(
            "REPLACE_WITH_YOUR_64_HEX_APPLICATION_AUD", secrets.token_hex(32)
        )

    def parse(self, text):
        self.cfg.write_text(text, encoding="utf8")
        return load(self.cfg)

    def test_minimal_disabled_defaults_and_bad_audience(self):
        with self.assertRaises(ValueError):
            self.parse(self.base)
        cfg = self.parse(self.valid)
        self.assertIsNone(cfg.public_host)
        pool = cfg.pools["spruce"]
        self.assertNotIn(self.secret.read_text().strip(), repr(pool))
        for key in [
            "keys_write",
            "billing",
            "billing_write",
            "links",
            "public_slug",
            "public_ranking",
            "public_quota",
        ]:
            self.assertFalse(asdict(pool)[key])

    def test_keeper_base_requires_complete_local_configuration(self):
        with self.assertRaises(ValueError):
            self.parse(self.valid + '\nkeeper_base_path = "/cache"\n')
        ready = (
            self.valid
            + f"""
keeper_port = 8350
keeper_db = {json.dumps(str(self.root / "cache.db"))}
keeper_file = {json.dumps(str(self.secret))}
"""
        )
        self.assertFalse(self.parse(ready).pools["spruce"].quota_guard)
        upstream = ready.replace("upstream = false", "upstream = true")
        for options in (ready, upstream, ready + "keeper_refresh=true\n"):
            with self.assertRaises(ValueError):
                self.parse(options + "quota_guard=true\n")
        guarded = self.parse(upstream + "quota_guard=true\nkeeper_refresh=true")
        self.assertTrue(guarded.pools["spruce"].quota_guard)
        for path in ("", "/", "/cache", "/team/A-b_1/", "/cache.v1"):
            row = self.parse(ready + "keeper_base_path = " + json.dumps(path))
            self.assertEqual(row.pools["spruce"].keeper_base_path, path.rstrip("/"))
        for path in (
            False,
            "http://example.com",
            "usage",
            "//example.com",
            "/a//b",
            "/a/../b",
            "/api/v1",
            "/usage/API/v1/",
            "/.",
            "/%2e",
            "/a?b",
            "/a#b",
            "/a@b",
            "/a:80",
            "/a\\b",
            "/a\nb",
            "/" + "z" * 256,
        ):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.parse(ready + "keeper_base_path = " + json.dumps(path))

    def test_existing_cpa_without_addons_never_probes_them(self):
        cfg = self.parse(self.valid)
        state = State(cfg)
        state.initialize("owner@example.com")
        pool = cfg.pools["spruce"]
        native = Mock(pool=pool)
        native.keys.return_value = (["example"], '"1"')
        with (
            patch.object(metrics, "exchange") as remote,
            patch.object(metrics, "read_usage") as usage,
        ):
            stack, public = metrics.collect(state, native, metrics.Keeper(pool))
        native.keys.assert_called_once()
        self.assertTrue(stack["ok"])
        self.assertTrue(stack["keyUsage"]["keysAvailable"])
        self.assertEqual(
            stack["memberRevision"],
            state.directory_version(pool.id, '"1"', state.directory(pool.id, ["example"])),
        )
        self.assertFalse(stack["writePending"])
        self.assertEqual(stack["apiKeyCount"], 1)
        self.assertFalse(stack["keyUsage"]["available"])
        self.assertFalse(stack["quotaSummary"]["sourceAvailable"])
        self.assertIsNone(public)
        remote.assert_not_called()
        usage.assert_not_called()

    def test_conflicts_and_partial_configuration(self):
        for bad in [
            self.valid.replace("# public_host", "public_host").replace(
                "usage.example.com", "deck.example.com"
            ),
            self.valid.replace("your-team", "team/path"),
            self.valid.replace("8317", "8740"),
            self.valid.replace("billing_write = false", "billing_write = true"),
            self.valid.replace("keys_write = false", 'keys_write = "false"'),
            self.valid.replace("# keeper_db", "keeper_db"),
            self.valid.replace("# public_slug", "public_slug"),
            self.valid + '\nmanagement_password = "example"',
            self.valid + "\nlegacy_credentials = 1",
            self.valid + "\nretention_days = 3",
            self.valid + "\npublic_quota = true",
            self.valid.replace('id = "spruce"', 'id = "../bad"'),
            self.valid
            + '\n[[pools]]\nid="ocean"\nname="Ocean"\nport=8318\nmanagement_file='
            + json.dumps(str(self.secret)),
        ]:
            with self.assertRaises(ValueError):
                self.parse(bad)

    def test_old_credential_is_explicit(self):
        self.secret.write_text("short\n")
        with self.assertRaises(ValueError):
            credential(str(self.secret))
        self.assertEqual(
            self.parse(self.valid + "\nlegacy_credentials = true").pools["spruce"].secret, "short"
        )
        for invalid in ["", "\n", "x\ny", "x" * 4097]:
            self.secret.write_text(invalid)
            with self.assertRaises(ValueError):
                credential(str(self.secret), True)
        if os.name == "posix":
            self.secret.write_text(secrets.token_hex(32))
            self.secret.chmod(0o644)
            with self.assertRaises(ValueError):
                credential(str(self.secret))
            self.secret.chmod(0o640)
            credential(str(self.secret))
            link = self.secret.with_name("link")
            link.symlink_to(self.secret)
            with self.assertRaises(ValueError):
                credential(str(link))

    def test_billing_fragment_is_exact_and_panel_targets_are_https(self):
        def panel(url, kind="Billing"):
            return pool_config(
                dict(
                    id="spruce",
                    name="Spruce",
                    port=8317,
                    management_file=str(self.secret),
                    links={kind: url},
                )
            )

        self.assertEqual(panel(BILLING_LINK).links["Billing"], BILLING_LINK)
        for bad in [
            BILLING_LINK + "?",
            BILLING_LINK + "#extra",
            BILLING_LINK + "0",
            "https://panel.example.com/#track" + BILLING_LINK[BILLING_LINK.index("/management") :],
            "http://panel.example.com/",
            "https://user@panel.example.com/",
            "https://panel.example.com/?value=example",
            "https://panel.example.com/../",
            "https://panel.example.com:65536/",
            "https://panel.example.com/%23",
            "https://panel.example.com/#extra",
            "https://127.0.0.1/",
            "//panel.example.com/",
            5,
        ]:
            with self.assertRaises(ValueError):
                panel(bad)
        with self.assertRaises(ValueError):
            panel(BILLING_LINK, "Keeper")


class ExportTests(TestCase):
    def test_shared_ui_and_cache_revision(self):
        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()) as output:
            folder = Path(tmp)
            export(folder, "https://usage.example.com", access_group="Example")
            self.assertEqual(len(output.getvalue().splitlines()), 17)
            for area, expected in [("internal", INTERNAL), ("public", PUBLIC)]:
                self.assertEqual({p.name for p in (folder / area).iterdir()}, set(expected))
            page = (folder / "internal/index.html").read_text(encoding="utf8")
            self.assertIn('name="deck-public" content="https://usage.example.com"', page)
            self.assertNotIn("?v=0.3.0", page)
            self.assertIn("3.0.0-portal", (folder / "internal/app.js").read_text(encoding="utf8"))
            self.assertIn("3.0.0-portal", (folder / "public/app.js").read_text(encoding="utf8"))
            with self.assertRaises(ValueError):
                export(folder)
            export(folder / "other")
            self.assertNotEqual(
                page.split("?v=")[1][:16],
                (folder / "other/internal/index.html")
                .read_text(encoding="utf8")
                .split("?v=")[1][:16],
            )

    def test_reject_unsafe_template_input(self):
        with TemporaryDirectory() as tmp:
            for kw in (
                dict(timezone="../"),
                dict(timezone_label="local"),
                dict(access_group="<b>"),
                dict(public_origin='https://usage.example.com/"'),
                dict(public_origin="http://usage.example.com"),
                dict(public_origin="//example.com"),
            ):
                with self.assertRaises((ValueError, ZoneInfoNotFoundError)):
                    export(tmp, **kw)
                self.assertFalse(list(Path(tmp).iterdir()))
