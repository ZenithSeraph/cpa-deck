"""Only generated tokens, synthetic archives, loopback HTTP and simulated host resources."""

from dataclasses import replace
import errno
from hashlib import sha256
import http.client
import io
import json
import os
from pathlib import Path
import re
import tarfile
from tempfile import TemporaryDirectory
from threading import Thread
import time
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

from cpa_deck import managed, update_setup
from cpa_deck.managed import seed, settings, setup, first_install, guide, storage
from tests.managed_support import config_text, registry_row
from tests.support import Issuer, MEMBER, OWNER


def config(root):
    cfg = settings.parse(config_text().encode(), "/etc/cpa-deck/managed.toml")
    return replace(
        cfg,
        site=replace(cfg.site, existing_ports={}, bridge="192.0.2.1"),
        paths=replace(
            cfg.paths,
            **{
                key: str(root / key)
                for key in (
                    "registry",
                    "database",
                    "key_meta",
                    "jobs",
                    "cpa_binary",
                    "roster",
                    "native_root",
                    "config_root",
                    "data_root",
                    "backups",
                    "keeper_root",
                )
            },
        ),
    )


class PortalTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cfg = config(Path(temp.name))
        self.registry = dict(version=1, pools=[registry_row("spruce", 8400)])
        self.app = setup.Setup(self.cfg, self.registry)
        self.issuer = Issuer(self.cfg.site)
        self.roster = {
            addr: dict(
                globalAdmin=owner,
                memberId="member-" + key * 32,
                identity="example",
                poolRoles={"spruce": "admin"},
            )
            for addr, owner, key in [(OWNER, True, "a"), (MEMBER, False, "b")]
        }
        self.app.auth._roster_bytes = lambda: json.dumps(
            {
                "ownerMemberId": "member-" + "a" * 32,
                "accounts": self.roster,
            }
        ).encode()
        self.app.auth._key_for = lambda kid: self.issuer.key.public_key()
        self.server = setup.LocalServer(("127.0.0.1", 0), setup.Handler)
        self.server.app = self.app
        loop = Thread(target=self.server.serve_forever, args=(0.02,), daemon=True)
        loop.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.install = Mock()
        mocker = patch.object(seed, "install", self.install)
        mocker.start()
        self.addCleanup(mocker.stop)

    def http(self, route=setup.ROUTE, who=OWNER, *, body=None, headers=None):
        h = {
            "Host": self.cfg.site.portal_host,
            "X-Forwarded-Proto": "https",
            "Origin": "https://" + self.cfg.site.portal_host,
            "Content-Type": "application/x-www-form-urlencoded",
        }
        if who:
            h["Cf-Access-Jwt-Assertion"] = self.issuer.assertion(who)
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=4)
        try:
            conn.request(
                "POST" if body is not None else "GET", route, body, {**h, **(headers or {})}
            )
            res = conn.getresponse()
            raw = res.read()
            self.assertIn("no-store", res.headers["Cache-Control"])
            return res.status, raw.decode()
        finally:
            conn.close()

    def use_guide(self):
        app = guide.Guide(self.cfg, OWNER, ())
        app.auth = self.app.auth
        self.server.app = app
        self.app = app

    def step(self, payload, expected=303):
        code, page = self.http(setup.ROUTE + "?lang=en")
        self.assertEqual(code, 200)
        self.assertNotIn(OWNER, page)
        self.assertNotRegex(page.replace("中文", ""), r"[\u3400-\u9fff]")
        ticket = re.search('name="ticket" value="([^"]+)"', page)[1]
        body = f"ticket={ticket}&{payload}"
        self.assertEqual(self.http(body=body)[0], expected)
        if expected == 303:
            self.assertEqual(self.http(body=body)[0], 409)
        return page

    def test_guide_new_stack_and_immutable_confirmation(self):
        self.use_guide()
        self.assertEqual(self.http(who=MEMBER)[0], 403)
        self.assertIn("已有 CPA", self.http()[1])
        self.assertIn("Connect an existing CPA", self.step("go=new"))
        self.step("go=review&slug=root&api=api.example.com")
        self.assertTrue(self.app.invalid)
        self.step("go=review&slug=spruce&api=deck.example.com")
        self.assertTrue(self.app.invalid)
        self.step("go=review&slug=spruce&api=api.example.com&writes=yes")
        self.assertEqual(self.app.plan, ("new", "spruce", "api.example.com", True))
        self.step("go=install&confirm=yes&cmd=upgrade", 409)
        with patch.object(first_install, "install") as install:
            page = self.step("go=install&confirm=yes")
            self.app.worker.join(2)
            install.assert_called_once()
        self.assertIn("Management writes", page)
        self.assertIn("CPAMC", page)
        self.assertIn("127.0.0.1:18743", self.http()[1])

    def test_zone_is_always_chosen_even_without_updates(self):
        for branch in ("existing", "new"):
            with self.subTest(branch=branch):
                self.use_guide()
                self.step("go=" + branch)
                page = self.http()[1]
                self.assertEqual(page.count('name="timezone"'), 1)
                self.assertLess(page.index('name="timezone"'), page.index('class="optional-clock"'))
                review = "go=review&slug=spruce&deck_mode=off&timezone=Europe%2FParis"
                if branch == "new":
                    review += "&api=api.example.com"
                self.step(review)
                self.assertEqual(self.app.timezone, "Europe/Paris")
                self.assertEqual(self.app.deck_mode, "off")
                summary = self.http(setup.ROUTE + "?lang=en")[1]
                self.assertIn("Deck time zone<span>Europe/Paris</span>", summary)
                self.assertIn("Deck 时区", self.http()[1])
                zone = replace(self.app.cfg.site, timezone=self.app.timezone)
                text = first_install.standalone(zone, "spruce", 8317)
                self.assertIn('timezone = "Europe/Paris"', text)

    def test_notice_consent_is_optional_and_separate_from_cpa_access(self):
        checked = 'name="tibosay" value="yes" checked'
        for branch in ("existing", "new"):
            with self.subTest(branch=branch):
                self.use_guide()
                self.step("go=" + branch)
                review = "go=review&slug=spruce"
                if branch == "new":
                    review += "&api=api.example.com"
                page = self.http()[1]
                self.assertIn("允许查询 TiboSay", page)
                self.assertNotIn(checked, page)
                self.step(review + "&tibosay=true", 409)
                self.step(review + "&tibosay=yes&tibosay=yes", 409)
                self.assertFalse(self.app.tibosay)
                page = self.step(review.replace("spruce", "root") + "&tibosay=yes")
                self.assertIn("Allow TiboSay lookups", page)
                self.assertIn(checked, self.step(review + "&tibosay=yes"))
                self.assertTrue(self.app.tibosay)
                self.assertFalse(self.app.connections or self.app.options or self.app.schedule)
                self.assertFalse(self.app.codex_login or self.app.plan[-1])
                self.step("go=install&confirm=yes&tibosay=yes", 409)
                self.assertIn("shown by default per pool", self.step("go=back"))
                self.assertIn(checked, self.step(review))
                self.assertFalse(self.app.tibosay)
                self.assertIn("TiboSay<span>Off</span>", self.step("go=back"))
                self.assertNotIn(checked, self.step("go=back"))

    def test_relay_conflict_stops_before_staging_or_owner_creation(self):
        self.use_guide()
        self.app.bundle = (Path("demo"), Path("deck.whl"), Path("wheels"))
        self.step("go=new")
        form = self.step("go=review&slug=spruce&api=api.example.com")
        self.assertIn("incident summaries", form)
        with (
            patch.object(settings, "_active", None),
            patch.object(first_install, "check_empty"),
            patch.object(first_install, "command", return_value="192.0.2.1") as command,
            patch.object(first_install, "socket") as network,
            patch.object(first_install, "put") as write,
            patch.object(first_install.preflight, "initialize") as initialize,
            patch.object(managed, "pool_service", create=True),
            patch.object(seed, "requirements"),
            patch.object(seed, "first_registry", return_value=self.registry),
        ):
            bind = network.socket.return_value.__enter__.return_value.bind
            bind.side_effect = OSError(errno.EADDRINUSE, "private listener")
            self.step("go=install&confirm=yes")
            self.app.worker.join(5)
            self.assertEqual(self.app.state, "failed")
            bind.assert_called_once_with(("192.0.2.1", 18400))
            self.assertEqual(command.call_count, 1)
            self.assertEqual(command.call_args.args[0], "docker")
            write.assert_not_called()
            initialize.assert_not_called()
            self.install.assert_not_called()
        for lang, expected in (("en", "No installation files"), ("zh", "尚未写入安装文件")):
            page = self.http(setup.ROUTE + "?lang=" + lang)[1]
            self.assertIn(expected, page)
            self.assertNotRegex(page, "192[.]0[.]2[.]1|18400|private listener")

    def test_deck_updates_remain_visible_after_both_read_only_installations(self):
        for mode, args in (("new", "&api=api.example.com"), ("existing", "")):
            for notify in (False, True):
                with self.subTest(mode=mode, tibosay=notify):
                    self.use_guide()
                    self.step("go=" + mode)
                    self.step(
                        "go=review&slug=spruce&deck_mode=upgrade&deck_time=04:25"
                        "&timezone=Europe%2FParis" + args + ("&tibosay=yes" if notify else "")
                    )
                    with patch.object(first_install, "install") as install:
                        review = self.step("go=install&confirm=yes")
                        self.app.worker.join(2)
                    self.assertEqual(self.app.state, "done")
                    install.assert_called_once()
                    self.assertIn("CPA and plugin access<span>Read only</span>", review)
                    self.assertIs(self.app.tibosay, notify)
                    en = self.http(setup.ROUTE + "?lang=en")[1]
                    zh = self.http()[1]
                    for source in (review, en):
                        self.assertIn("Daily auto-update · 04:25 Europe/Paris", source)
                    self.assertIn("每天检查并安装 · 04:25 Europe/Paris", zh)
                    if mode == "new":
                        self.assertIn("CPA and plugins are read-only", en)
                        self.assertIn("CPA 与插件为只读", zh)
                    else:
                        self.assertIn("Clients keep their existing URL", en)
                        self.assertIn("发放 Key 需另开写入权限", zh)
                    self.assertEqual("toggle TiboSay notices" in en, notify)
                    self.assertEqual("开关本池的 TiboSay 预告" in zh, notify)

    def test_new_host_confirmed_plan_reaches_the_installer_and_first_owner(self):
        self.use_guide()
        root = Path(self.cfg.paths.registry).parent
        self.app.bundle = (root, root / "deck.whl", root / "wheels")
        self.step("go=new")
        self.step(
            "go=review&slug=spruce&api=api.example.com&timezone=Europe%2FParis"
            "&writes=yes&native_write=yes&quota_refresh=yes&quota_guard=yes"
            "&maintenance=yes&keeper_backups=yes&prices=yes&price_time=02:35&deck_mode=manual"
            "&tibosay=yes"
        )
        self.assertFalse(self.app.invalid)
        conf = root / "config"
        template = first_install.managed

        def local(cfg):
            return replace(
                cfg,
                paths=replace(
                    self.cfg.paths,
                    database=str(root / "state" / "ops.db"),
                    ops_proof=str(conf / "ops"),
                    portal_proof=str(conf / "portal"),
                ),
            )

        def render(*args, **kwargs):
            text, cfg = template(*args, **kwargs)
            return text, local(cfg)

        def readback(path):
            self.assertEqual(Path(path), conf / "managed.toml")
            return local(settings.parse(Path(path).read_bytes(), path))

        with (
            patch.object(settings, "_active", None),
            patch.object(first_install, "CONF", conf),
            patch.object(first_install, "check_empty"),
            patch.object(first_install, "free") as relay,
            patch.object(first_install, "command", return_value="192.0.2.1") as command,
            patch.object(first_install, "managed", side_effect=render),
            patch.object(
                first_install, "put", side_effect=lambda path, text: path.write_text(text)
            ),
            patch.object(first_install.preflight, "trusted"),
            patch.object(managed, "pool_service", create=True),
            patch.object(seed, "requirements"),
            patch.object(seed, "first_registry", return_value=self.registry),
            patch.object(settings, "load", side_effect=readback),
            patch.object(first_install, "activate_portal") as portal,
            patch.object(update_setup, "preflight"),
            patch.object(update_setup, "provision") as updater,
        ):
            self.step("go=install&confirm=yes")
            self.app.worker.join(5)
            self.assertEqual(self.app.state, "done", self.app.failed_at)
            self.assertEqual(command.call_count, 2)
            relay.assert_called_once_with(self.registry["pools"][0]["relayPort"], "192.0.2.1")
            self.assertIn("--managed", command.call_args.args)
            cfg = settings.current()
            self.assertEqual(cfg, readback(cfg.source))
            self.assertTrue(cfg.features.keys and cfg.features.native_write)
            self.assertTrue(cfg.features.quota_guard and cfg.features.quota_refresh)
            self.assertTrue(cfg.features.prices)
            self.assertTrue(cfg.site.tibosay)
            self.assertEqual(cfg.site.price_time, "02:35:00")
            self.assertEqual(len(first_install.timer_names(cfg)), 4)
            self.install.assert_called_once()
            self.assertTrue(self.install.call_args.args[2]())
            self.assertEqual(
                portal.call_args.args[4:], (OWNER, {"keeper": {"backups": True, "updates": False}})
            )
            self.assertEqual(updater.call_args.args[2], "Europe/Paris")
            self.assertEqual(updater.call_args.kwargs["mode"], "manual")
            self.roster.clear()
            self.assertFalse(updater.call_args.kwargs["approve"]())
        roster = json.loads(Path(self.cfg.paths.roster).read_bytes())
        self.assertEqual(list(roster["accounts"]), [OWNER])
        self.assertEqual(roster["ownerMemberId"], roster["accounts"][OWNER]["memberId"])
        self.assertNotEqual((conf / "ops").read_bytes(), (conf / "portal").read_bytes())

    def test_distinct_setup_and_guide_post_limits(self):
        for limit in (256, 1536):
            self.assertEqual(self.app.max_body, limit)
            self.assertEqual(self.http(body="x" * limit)[0], 409)
            self.assertEqual(self.http(body="x" * (limit + 1))[0], 403)
            self.assertEqual(self.http(body="x" * limit, who=None)[0], 403)
            self.use_guide()
        self.install.assert_not_called()

    def test_new_defaults_and_invalid_schedule(self):
        self.use_guide()
        self.step("go=new")
        self.assertNotIn('value="yes" checked', self.http()[1])
        review = "go=review&slug=spruce&api=api.example.com"
        self.step(review + "&timezone=Bad%2FZone")
        self.assertEqual(self.app.invalid, "zone")
        self.step(review + "&native_write=yes")
        self.assertEqual(self.app.invalid, "requires")
        self.step(review + "&quota_guard=yes")
        self.assertEqual(self.app.invalid, "requires")
        self.step(review + "&maintenance=yes&billing_updates=no", 409)
        self.step(review + "&maintenance=yes&cpa=03:10", 409)
        self.step(review + "&maintenance=yes&cpa=03:10&keeper=03:10:00&billing=04:00")
        self.assertEqual(self.app.invalid, "times")
        self.assertIn("不同的有效时间", self.http()[1])
        self.step(review)
        self.assertFalse(self.app.options or self.app.schedule)
        self.assertFalse(self.app.plan[3])

    def test_deck_updates_have_independent_consent_and_five_minute_steps(self):
        self.use_guide()
        self.step("go=new")
        review = "go=review&slug=spruce&api=api.example.com&maintenance=yes"
        for changes in (
            "&deck_mode=check&deck_time=03:02",
            "&cpa=02:00&keeper=03:01:00&billing=04:00",
            "&cpa=02:00:24&keeper=03:10&billing=04:00",
            "&deck_mode=upgrade&deck_time=03:10&cpa=02:00&keeper=03:10&billing=04:00",
        ):
            self.step(review + changes)
            self.assertEqual(self.app.invalid, "times")
        self.step(review + "&deck_mode=unchecked", 409)
        self.step(review + "&deck_mode=check&deck_time=06:35&timezone=Europe%2FParis")
        self.assertEqual(self.app.deck_mode, "check")
        self.assertIn("06:35 Europe/Paris", self.http()[1])
        self.assertFalse(self.app.schedule)
        self.step("go=back")
        self.step(review)
        self.assertEqual(self.app.deck_mode, "off")
        self.assertFalse(self.app.schedule)

    def test_review_retains_off_grid_or_blank_times_until_explicitly_corrected(self):
        self.use_guide()
        for mode in ("existing", "new"):
            self.step("go=" + mode)
            review = "go=review&slug=spruce&deck_mode=upgrade"
            if mode == "new":
                review += "&api=api.example.com&maintenance=yes"
            for value in ("04:01", "", "04:01"):
                self.step(review + "&deck_time=" + value)
                self.assertEqual((self.app.state, self.app.plan), (mode, None))
                for lang in ("zh", "en"):
                    page = self.http(setup.ROUTE + "?lang=" + lang)[1]
                    self.assertIn(f'name="deck_time" value="{value}"', page)
                    self.assertEqual(page.count('aria-invalid="true"'), 1)
                    self.assertIn('aria-describedby="deck_time-error"', page)
            if mode == "new":
                slots = review + "&deck_time=05:10&prices=yes&price_time=03:50"
                self.step(slots + "&cpa=03:11&keeper=03:50:00&billing=")
                page = self.http()[1]
                for name, value in (
                    ("cpa", "03:11"),
                    ("keeper", "03:50"),
                    ("billing", ""),
                    ("price_time", "03:50"),
                ):
                    self.assertIn(f'name="{name}" value="{value}"', page)
                    self.assertIn(f'aria-describedby="{name}-error"', page)
                self.assertEqual(page.count('aria-invalid="true"'), 4)
                self.step(slots + "&cpa=03:10&keeper=03:20&billing=%22onfocus%3Dfoo")
                self.assertNotIn("onfocus", self.http()[1])
                self.assertIsNone(self.app.plan)
            self.step(review + "&deck_time=05:15")
            self.assertEqual(self.app.state, "confirm")
            self.step("go=back")
            self.assertNotIn('aria-invalid="true"', self.http()[1])
            self.step("go=back")
            self.assertIsNone(self.app.worker)

    def test_optional_prices_do_not_enable_other_policies(self):
        self.use_guide()
        self.step("go=new")
        post = "go=review&slug=spruce&api=api.example.com&maintenance=yes&prices=yes&price_time="
        for bad in ("02:37", "03:30", "05:00&deck_mode=check&deck_time=05:00"):
            self.step(post + bad)
            self.assertEqual(self.app.invalid, "times")
        self.step(post + "02:35")
        self.assertEqual(self.app.price_time, "02:35:00")
        self.assertFalse(self.app.schedule)
        self.assertEqual(self.app.deck_mode, "off")
        self.assertIn("每日刷新 Billing 参考价", self.http()[1])
        self.step("go=back")
        self.step("go=review&slug=spruce&api=api.example.com&maintenance=yes&price_time=02:35")
        self.assertFalse(self.app.price_time)

    def test_confirm_time_zone_and_explicit_daily_tasks(self):
        self.use_guide()
        self.step("go=new")
        self.step(
            "go=review&slug=spruce&api=api.example.com&timezone=Europe%2FParis"
            "&maintenance=yes&cpa=02:20:00&keeper=03:10&billing=04:00"
            "&cpa_backups=yes&keeper_updates=yes&billing_backups=yes&billing_updates=yes"
        )
        self.assertEqual(self.app.timezone, "Europe/Paris")
        self.assertEqual(self.app.options, {"maintenance"})
        self.assertEqual(
            self.app.times, dict(cpa="02:20:00", keeper="03:10:00", billing="04:00:00")
        )
        self.assertEqual(
            self.app.schedule,
            dict(
                cpa=dict(backups=True, updates=False),
                keeper=dict(backups=False, updates=True),
                billing=dict(backups=True, updates=True),
            ),
        )
        self.assertIn("04:00 · 每日备份 · 自动升级", self.http()[1])
        self.assertIn('<h1 role="status">核对后安装</h1>', self.http()[1])
        self.assertIn("Europe/Paris", self.http()[1])
        self.step("go=install&confirm=yes&cpa_updates=yes", 409)
        self.step("go=back")
        self.assertFalse(self.app.options or self.app.schedule)
        self.assertIsNone(self.app.plan)
        self.assertEqual(self.app.state, "new")
        self.assertIn('value="api.example.com"', self.http()[1])
        self.assertIn('name="keeper_updates" value="yes" checked', self.http()[1])
        self.step("go=install&confirm=yes", 409)
        self.step("go=review&slug=spruce&api=api.example.com")
        self.assertFalse(self.app.options or self.app.schedule)
        self.assertNotIn("02:20:00", self.http()[1])

    def test_utc_appears_once_and_accepts_both_spellings(self):
        self.use_guide()
        self.step("go=new")
        for zone in ("UTC", "Etc%2FUTC"):
            page = self.step("go=review&slug=spruce&api=api.example.com&timezone=" + zone)
            self.assertEqual(page.count(">UTC</option>"), 1)
            self.assertNotIn(">Etc/UTC</option>", page)
            self.assertEqual(self.app.timezone, "Etc/UTC")
            self.assertFalse(self.app.schedule)
            self.step("go=back")

    def test_guide_existing_rejects_port_secret_and_switch(self):
        self.use_guide()
        self.step("go=new")
        self.step("go=back")
        self.step("go=existing")
        zh = self.http()[1]
        en = self.http(setup.ROUTE + "?lang=en")[1]
        for page, hint in (
            (zh, "接入已有插件（可选）"),
            (en, "Connect existing add-ons (optional)"),
        ):
            self.assertIn(hint, page)
            self.assertIn("24/72", page)
            self.assertIn("必需" if page == zh else "Required", page)
            self.assertIn("Key Billing", page)
            self.assertIn("Usage Keeper", page)
            self.assertCountEqual(
                re.findall('type="checkbox" name="([^"]+)"', page),
                ["billing", "keeper", "codex_login", "tibosay"],
            )
            for option in ("codex_login", "tibosay"):
                self.assertNotIn(f'name="{option}" value="yes" checked', page)
            for addon in ("billing", "keeper"):
                self.assertIn(f'name="{addon}" value="yes" checked', page)
            for name in ("CLIProxyAPI", "Key Billing", "Usage Keeper"):
                self.assertIn("https://github.com/" + guide.UPSTREAM[name], page)
            self.assertNotIn('type="password"', page)
        self.step("go=review&slug=spruce&port=8443", 409)
        self.step("go=review&slug=spruce&writes=yes", 409)
        self.step("go=review&slug=spruce&key=example", 409)
        self.step("go=review&slug=spruce&maintenance=yes&cpa_updates=yes", 409)
        self.step("go=review&slug=spruce")
        self.assertEqual(self.app.plan, ("existing", "spruce", "", False))
        self.step("go=new", 409)
        with patch.object(first_install, "install") as install:
            page = self.step("go=install&confirm=yes")
            self.app.worker.join(2)
            install.assert_called_once()
        self.assertIn("Read only", page)
        self.assertNotIn("CPAMC", page)
        self.assertIn("127.0.0.1:8740", self.http()[1])
        self.assertIn("账本", self.http()[1])
        self.assertIn("ledger", self.http(setup.ROUTE + "?lang=en")[1])
        self.install.assert_not_called()

    def test_connecting_one_codex_account_is_separate_from_adding_plugins(self):
        self.use_guide()
        self.step("go=existing")
        self.step("go=review&slug=spruce&codex_login=admin", 409)
        self.step("go=review&slug=spruce&codex_login=yes")
        self.assertTrue(self.app.codex_login)
        self.assertFalse(self.app.connections or self.app.plan[3] or self.app.options)
        self.assertIn("仅添加 Codex 账号", self.http()[1])
        self.step("go=back")
        self.assertIn('name="codex_login" value="yes" checked', self.http()[1])
        self.step("go=review&slug=spruce")
        self.assertFalse(self.app.codex_login)

    def test_existing_addons_are_per_project_remembered_and_never_enable_writes(self):
        self.use_guide()
        self.step("go=existing")
        for wrong in ("keeper=no", "billing=yes&billing=yes", "billing_mode=both", "ledger=yes"):
            self.step("go=review&slug=spruce&" + wrong, 409)
        for options in ({"billing", "keeper"}, {"billing"}, {"keeper"}, set()):
            self.step("go=review&slug=spruce" + "".join("&" + k + "=yes" for k in options))
            self.assertEqual(self.app.connections, options)
            self.assertEqual(self.app.deck_mode, "off")
            self.assertFalse(self.app.options or self.app.schedule or self.app.plan[3])
            review = self.step("go=back")
            self.assertEqual("Key Billing" in review, "billing" in options)
            self.assertEqual("Usage Keeper" in review, "keeper" in options)
            current = self.http()[1]
            for k in ("billing", "keeper"):
                self.assertEqual(f'name="{k}" value="yes" checked' in current, k in options)
        self.step("go=back")
        self.step("go=new")
        self.step("go=review&slug=spruce&api=api.example.com&keeper=yes", 409)
        self.assertFalse(self.app.connections)

    def test_expired_manual_setup_is_readable_and_cannot_enable_notices(self):
        actor = self.roster[OWNER]["memberId"]
        stale = self.app.ticket(actor, int(time.time()) - 125)
        fresh = self.app.ticket(actor, int(time.time()))
        for lang, title, link in (
            ("zh", "此表单已失效", setup.ROUTE),
            ("en", "This form is out of date", setup.ROUTE + "?lang=en"),
        ):
            route = setup.ROUTE + "?lang=" + lang
            self.assertNotIn("tibosay", self.http(route)[1])
            for body in (
                f"ticket={stale}&confirm=yes",
                f"ticket={fresh}&confirm=yes&tibosay=yes",
            ):
                code, page = self.http(route, body=body)
                self.assertEqual(code, 409)
                self.assertIn(title, page)
                self.assertIn(f'href="{link}"', page)
                for marker in (stale, fresh, "<form", "tibosay", OWNER):
                    self.assertNotIn(marker, page)
        self.assertEqual(self.app.state, "ready")
        self.assertFalse(self.cfg.site.tibosay)
        self.install.assert_not_called()

    def test_expired_guide_ticket_offers_safe_get_without_echo_or_replay(self):
        self.use_guide()
        self.step("go=existing")
        actor = self.roster[OWNER]["memberId"]
        stale = self.app.ticket(actor, int(time.time()) - 125)
        body = f"ticket={stale}&go=review&slug=spruce&keeper=yes"
        for lang in ("zh", "en"):
            code, page = self.http(setup.ROUTE + "?lang=" + lang, body=body)
            self.assertEqual(code, 409)
            self.assertIn('href="/ops/setup/', page)
            for marker in (stale, "spruce", "<form", OWNER):
                self.assertNotIn(marker, page)
        self.assertEqual(self.app.state, "existing")
        self.assertFalse(self.app.worker)
        self.step("go=review&slug=spruce")
        self.assertFalse(self.app.connections)

    def test_first_owner_domain_checklist_and_distinct_portals(self):
        for mode, port in (("new", "18743"), ("existing", "8740")):
            self.use_guide()
            for lang, owner, page in (
                ("zh", "唯一总管理员", "ACCESS.md"),
                ("en", "only global admin", "ACCESS_EN.md"),
            ):
                start = self.http(setup.ROUTE + "?lang=" + lang)[1]
                for text in (owner, "Cloudflare Access", page, "18742", "AUD"):
                    self.assertIn(text, start)
                self.assertNotIn(OWNER, start)
            self.step("go=" + mode)
            self.step("go=review&slug=spruce" + ("&api=api.example.com" if mode == "new" else ""))
            with patch.object(first_install, "install"):
                self.step("go=install&confirm=yes")
                self.app.worker.join(2)
            for lang in ("zh", "en"):
                done = self.http(setup.ROUTE + "?lang=" + lang)[1]
                self.assertIn('href="/?lang=' + lang + '#guide"', done)
                self.assertIn("http://127.0.0.1:" + port, done)
                self.assertNotRegex(done, "18741|18742|name=.ticket")
                self.assertNotIn(OWNER, done)

    def test_expired_selections_require_fresh_review_and_separate_confirmation(self):
        self.use_guide()
        self.step("go=new")
        actor = self.roster[OWNER]["memberId"]
        deadline = self.app.deadline
        stale = self.app.ticket(actor, int(time.time()) - 121)
        body = (
            f"ticket={stale}&go=review&slug=spruce&api=api.example.com&timezone=Europe%2FParis"
            "&writes=yes&native_write=yes&administrators=yes&quota_refresh=yes&quota_guard=yes"
            "&banked_reset=yes&host=yes&maintenance=yes&cpa_backups=yes&cpa_updates=yes"
            "&keeper_backups=yes&keeper_updates=yes&billing_backups=yes&billing_updates=yes"
            "&cpa=02:25&keeper=02:55&billing=03:25&prices=yes&price_time=03:55"
            "&deck_mode=upgrade&deck_time=04:25&tibosay=yes"
        )
        self.assertEqual(len(body.split("&")), 27)
        code, conflict = self.http(body=body)
        self.assertEqual(code, 409)
        self.assertNotIn("spruce", conflict)
        self.assertNotIn("api.example.com", conflict)
        self.assertEqual(self.app.state, "new")
        self.assertEqual(self.app.deadline, deadline)
        self.assertIsNone(self.app.plan)
        self.assertFalse(self.app.options or self.app.schedule or self.app.worker)
        self.assertEqual(self.app.deck_mode, "off")
        self.assertEqual(self.http(body=body.replace("spruce", "other"))[0], 409)
        for lang in ("en", "zh"):
            page = self.http(setup.ROUTE + "?lang=" + lang)[1]
            self.assertIn('value="spruce"', page)
            self.assertIn('value="api.example.com"', page)
            self.assertEqual(page.count('value="yes" checked'), 16)
            self.assertIn('name="tibosay" value="yes" checked', page)
            self.assertFalse(self.app.tibosay)
            self.assertIn("selected>Europe/Paris", page)
            for v in ("02:25", "02:55", "03:25", "03:55", "04:25"):
                self.assertIn(f'value="{v}"', page)
            self.assertNotIn(stale, page)
        self.step("go=install&confirm=yes", 409)
        self.step("go=review&slug=brook&api=api.example.com")
        self.assertEqual(self.app.plan, ("new", "brook", "api.example.com", False))
        self.assertFalse(
            self.app.draft or self.app.options or self.app.schedule or self.app.price_time
        )
        old = self.app.ticket(actor, int(time.time()) - 121)
        self.assertEqual(self.http(body=f"ticket={old}&go=install&confirm=yes")[0], 409)
        self.assertIsNone(self.app.worker)
        self.assertNotIn('name="confirm" value="yes" checked', self.http()[1])

    def test_expired_forms_do_not_restore_other_actors_routes_or_unknown_inputs(self):
        self.use_guide()
        self.step("go=existing")
        actor = self.roster[OWNER]["memberId"]
        stamp = int(time.time()) - 130
        stale = self.app.ticket(actor, stamp)
        body = f"ticket={stale}&go=review&slug=spruce&codex_login=yes&keeper=yes&tibosay=yes"
        for bad in (
            body.replace(stale, self.app.ticket("other", stamp)),
            body.replace(stale, self.app.ticket(actor, stamp - 1000)),
            body + "&confirm=yes",
            body + "&api=api.example.com",
            body + "&extra=ignored",
            body + "&slug=spruce",
            body.replace("keeper=yes", "keeper=no"),
            body.replace("tibosay=yes", "tibosay=1"),
        ):
            self.assertEqual(self.http(body=bad)[0], 409)
            self.assertIsNone(self.app.draft)
        self.assertEqual(self.http(who=MEMBER, body=body)[0], 403)
        self.assertIsNone(self.app.draft)
        self.assertEqual(self.http(body=body)[0], 409)
        restored = self.step("go=back")
        self.assertIn('name="codex_login" value="yes" checked', restored)
        self.assertIn('name="tibosay" value="yes" checked', restored)
        self.assertNotIn('name="billing" value="yes" checked', restored)
        self.assertNotIn("ticket=", restored)
        self.assertIsNone(self.app.draft)
        self.step("go=new")
        self.assertEqual(self.http(body=body)[0], 409)
        self.assertNotIn('value="spruce"', self.http()[1])

    def test_guide_all_progress_and_failure_messages(self):
        self.use_guide()
        self.app.plan = ("new", "spruce", "api.example.com", False)
        for step in guide.STATES:
            self.app.state = step
            self.app.failed_at = "deck"
            page = self.http(setup.ROUTE + "?lang=en")[1]
            self.assertNotRegex(page.replace("中文", ""), r"[\u3400-\u9fff]")
            self.assertNotIn(OWNER, page)

    def test_all_stages_localized(self):
        for stage in setup.COPY:
            for en in (True, False):
                html = setup.page(en, self.registry["pools"][0], stage, failed_at="check").decode()
                if en:
                    self.assertNotRegex(html.replace("中文", ""), r"[\u3400-\u9fff]")
                else:
                    self.assertIn(setup.COPY[stage], html)
                self.assertEqual('name="ticket"' in html, stage == "ready")

    def test_owner_only_bilingual_ephemeral_and_single_submission(self):
        self.assertEqual(self.http(who=None)[0], 403)
        self.assertEqual(self.http(who=MEMBER)[0], 403)
        self.assertEqual(self.http("/ops-api/maintenance")[0], 404)
        self.assertEqual(self.http(setup.ROUTE + "?pool=other")[0], 404)
        for change in (dict(exp=1), dict(iss="https://other.example.com"), dict(aud=["other"])):
            self.assertEqual(
                self.http(headers={"Cf-Access-Jwt-Assertion": self.issuer.assertion(**change)})[0],
                403,
            )
        self.assertEqual(self.http(headers={"X-Forwarded-Proto": "http"})[0], 403)
        self.assertIn("下载并安装", self.http()[1])
        code, page = self.http(setup.ROUTE + "?lang=en")
        self.assertEqual(code, 200)
        self.assertIn("Download and install", page)
        self.assertNotIn(OWNER, page)
        self.assertNotIn(self.cfg.paths.registry, page)
        ticket = re.search('name="ticket" value="([^"]+)"', page)[1]
        body = f"ticket={ticket}&confirm=yes"
        for extra in (
            {"Origin": "https://other.example.com"},
            {"Host": "example.com"},
            {"Sec-Fetch-Site": "cross-site"},
            {"Content-Type": "text/plain"},
        ):
            self.assertEqual(self.http(body=body, headers=extra)[0], 403)
        for other in (
            body + "&command=other",
            body[:-1],
            "ticket=" + ticket,
            "ticket="
            + self.app.ticket("member-" + "a" * 32, int(time.time()) - 200)
            + "&confirm=yes",
        ):
            self.assertEqual(self.http(body=other)[0], 409)
        self.assertEqual(self.http(who=MEMBER, body=body)[0], 403)
        self.roster[OWNER]["globalAdmin"] = False
        self.assertEqual(self.http(body=body)[0], 403)
        self.roster[OWNER]["globalAdmin"] = True
        self.install.assert_not_called()
        self.assertEqual(self.http(body=body)[0], 303)
        self.app.worker.join(2)
        self.assertIn("First pool ready", self.http(setup.ROUTE + "?lang=en")[1])
        self.assertEqual(self.http(body=body)[0], 409)
        self.install.assert_called_once()

    def test_grant_rechecked_before_install_and_no_worker_output_in_page(self):
        def reject(cfg, registry, approve, progress):
            self.roster[OWNER]["enabled"] = False
            self.assertFalse(approve())
            progress("download")
            raise RuntimeError("private detail")

        self.install.side_effect = reject
        self.app.run("member-" + "a" * 32, self.issuer.assertion())
        self.roster[OWNER]["enabled"] = True
        _, page = self.http()
        self.assertIn("安装未完成", page)
        self.assertNotIn("private detail", page)
        self.assertNotIn('name="ticket"', page)

    def test_space_lost_during_staging_does_not_attach_or_replay(self):
        self.use_guide()
        root = Path(self.cfg.paths.registry).parent
        self.app.bundle = (root, root / "deck.whl", root / "wheels")
        self.step("go=existing")
        self.step("go=review&slug=spruce")
        with (
            patch.object(first_install, "terminal_account", return_value=(8317, "example")),
            patch.object(first_install, "verify_existing"),
            patch.object(first_install, "terminal_addons"),
            patch.object(first_install, "check_empty") as check,
            patch.object(
                first_install, "command", side_effect=OSError(errno.ENOSPC, "private detail")
            ) as stage,
            patch.object(first_install, "attach") as attach,
            patch.object(first_install, "updater") as updater,
        ):
            self.step("go=install&confirm=yes")
            self.app.worker.join(3)
            self.assertEqual((self.app.state, self.app.failed_at), ("failed", "deck"))
            for _ in range(2):
                page = self.http(setup.ROUTE + "?lang=en")[1]
                self.assertIn("free disk space", page)
                self.assertIn("Preserve existing files", page)
                self.assertNotIn("No installation files", page)
                self.assertNotIn("private detail", page)
                self.assertNotIn('name="ticket"', page)
            self.assertEqual(check.call_args.kwargs["bundle"], self.app.bundle)
            stage.assert_called_once()
            attach.assert_not_called()
            updater.assert_not_called()

    def test_storage_stops_are_localized_and_never_echo_command_errors(self):
        for exc, zh, en in [
            (OSError(errno.ENOSPC, "private detail"), "空间不足", "free disk space"),
            (storage.StorageError("files", "data"), "inode", "free inodes"),
            (storage.StorageError("access", "temp"), "只读", "read-only"),
            (storage.StorageError("unknown", "stage"), "无法确认", "Could not verify"),
            (storage.StorageError("quota"), "配额", "quota"),
        ]:
            with self.subTest(kind=zh):
                self.install.side_effect = exc
                self.app.state = "check"
                self.app.run("member-" + "a" * 32, self.issuer.assertion())
                for english, expected in [(True, en), (False, zh)]:
                    html = self.app.render(english, "example").decode()
                    self.assertIn(expected, html)
                    self.assertNotIn("private detail", html)
                    self.assertNotIn('name="ticket"', html)
        self.use_guide()
        self.app.plan = ("new", "spruce", "api.example.com", False)
        with patch.object(
            first_install, "install", side_effect=storage.StorageError("files", "stage")
        ) as install:
            self.app.state = "check"
            self.app.run("member-" + "a" * 32, self.issuer.assertion())
            self.assertIn("free inodes", self.app.render(True, "example").decode())
            self.assertIn("No installation files", self.app.render(True, "example").decode())
            self.assertIn("下载与解包", self.app.render(False, "example").decode())
            install.assert_called_once()


class StorageTests(unittest.TestCase):
    def test_checks_capacity_per_device_and_rechecks_current_values(self):
        writes = [("stage", "/program", 70, 3), ("data", "/pool", 40, 2)]
        for volumes, error in [
            ([(1, 100, 20), (2, 50, 2)], None),
            ([(1, 100, None), (1, 100, None)], "space"),
            ([(1, 110, 5), (1, 110, 5)], None),
            ([(1, 110, 5), (1, 110, 4)], "files"),
            ([(1, 110, 5), (2, 39, 4)], "space"),
            ([(1, 110, 5), PermissionError("private detail")], "access"),
            ([(1, 110, 5), OSError("private detail")], "unknown"),
        ]:
            with (
                self.subTest(expected=error),
                patch.object(storage, "_measure", side_effect=volumes),
            ):
                if not error:
                    storage.check(writes)
                else:
                    with self.assertRaises(storage.StorageError) as caught:
                        storage.check(writes)
                    self.assertEqual(caught.exception.reason, error)
                    self.assertNotIn("private detail", str(caught.exception))

    def test_first_run_uses_unpacked_deck_and_component_sizes_without_writing(self):
        with TemporaryDirectory() as name:
            base = Path(name)
            house = base / "wheels"
            house.mkdir()
            (base / "requirements-linux.txt").write_text(
                "one==1\nPyJWT[crypto]==2.15.1 \\\n    --hash=sha256:test\n", encoding="utf-8"
            )
            (base / "requirements-managed.txt").write_text("two==1\n", encoding="utf-8")
            wheel = base / "deck.whl"
            for path, size in (
                (wheel, 10),
                (house / "one-1.whl", 20),
                (house / "two-1.whl", 40),
                (house / "pyjwt-2.15.1-py3-none-any.whl", 8),
                (house / "pyjwt-2.12.1-py3-none-any.whl", 10),
                (house / "other-1.whl", 50),
            ):
                with ZipFile(path, "w") as z:
                    z.writestr("cpa_deck/web/file", b"a" * size)
            with patch.object(first_install, "trusted"):
                bundle = base, wheel, house
                existing = first_install.stage_needs(bundle, None)
                fresh = first_install.stage_needs(bundle, config(base))
            self.assertEqual(existing[0][2:4], (38, 3))
            self.assertEqual(fresh[0][2:4], (78, 4))
            self.assertIn(
                seed.BILLING.unpacked, [row[2] for row in seed.storage_needs(config(base))]
            )
            self.assertFalse((base / "data_root").exists())

    def test_cpa_space_floor_must_still_fit_after_staging_deck(self):
        with TemporaryDirectory() as name:
            cfg = config(Path(name))
            pending = [("deck", "/deck", 30 << 20, 500)]
            for shared, free, allowed in (
                (True, 257 << 20, False),
                (True, 286 << 20, False),
                (True, (286 << 20) + 1, True),
                (False, 257 << 20, True),
            ):

                def measure(path):
                    return (1 if shared or path != "/deck" else 2, free, 1000)

                with (
                    self.subTest(shared=shared, free=free),
                    patch.object(storage, "_measure", measure),
                ):
                    if allowed:
                        seed.check_storage(cfg, pending=pending)
                    else:
                        with self.assertRaisesRegex(storage.StorageError, "space"):
                            seed.check_storage(cfg, pending=pending)

    def test_local_errors_are_classified_without_disclosing_paths(self):
        for detail, code in [
            (b"No space left on device", "space"),
            (b"Disk quota exceeded", "quota"),
            (b"Read-only file system", "access"),
        ]:
            failed = Mock(returncode=1, stderr=b"unpublished " + detail)
            with patch.object(first_install.subprocess, "run", return_value=failed):
                with self.assertRaises(storage.StorageError) as caught:
                    first_install.command("bash", "stage.sh")
            self.assertEqual(caught.exception.reason, code)
            self.assertNotIn("unpublished", str(caught.exception))
        storage.command_failure(b"another failure")
        self.assertEqual(storage.reason(OSError(errno.EIO, "read failed")), "")
        self.assertEqual(storage.reason(PermissionError(errno.EACCES, "login denied")), "")
        for code in (errno.EACCES, errno.EPERM, errno.EROFS):
            self.assertEqual(storage.reason(OSError(code, "write failed", "file")), "access")
        if hasattr(errno, "EDQUOT"):
            self.assertEqual(storage.reason(OSError(errno.EDQUOT, "detail")), "quota")

    @unittest.skipUnless(hasattr(os, "statvfs"), "Linux filesystems")
    def test_missing_subdirectory_uses_its_real_mount_without_creating_it(self):
        with TemporaryDirectory() as name:
            target = Path(name, "not-yet", "installed")
            dev, size, _ = storage._measure(target)
            self.assertEqual(dev, Path(name).stat().st_dev)
            self.assertGreater(size, 0)
            self.assertFalse(target.exists())


class ArtifactTests(unittest.TestCase):
    def test_only_fixed_https_github_redirects(self):
        follow = seed.ReleaseRedirect()
        for addr in [
            "https://github.com.example.com/download",
            "http://github.com/setup",
            "https://@github.com/",
            "https://127.0.0.1/",
            "file:///etc/",
        ]:
            with self.assertRaises(ValueError):
                follow.redirect_request(None, None, 302, "", {}, addr)

    def test_asset_digest_size_single_regular_member_and_platform(self):
        fake = b"\x7fELF\x02\x01" + bytes(12) + b"\x3e\x00"

        def fetch(*, names=("artifact",), size=0, alter=False, symlink=False, data=fake):
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w:gz") as tar:
                for name in names:
                    member = tarfile.TarInfo(name)
                    if symlink:
                        member.type = tarfile.SYMTYPE
                        member.linkname = "other"
                    else:
                        member.size = len(data)
                    tar.addfile(member, io.BytesIO(data))
            raw = buf.getvalue()
            a = replace(
                seed.CPA,
                size=len(raw) + size,
                member="artifact",
                unpacked=len(data),
                digest="a" * 64 if alter else sha256(raw).hexdigest(),
            )
            source = io.BytesIO(raw)
            source.status = 200
            with (
                TemporaryDirectory() as tmp,
                patch.object(seed.urllib.request, "build_opener") as opener,
            ):
                opener.return_value.open.return_value = source
                return seed.download(a, Path(tmp)).read_bytes()

        self.assertEqual(fetch(), fake)
        for invalid in (
            dict(names=("../artifact",)),
            dict(names=("artifact", "artifact")),
            dict(size=-1),
            dict(size=1),
            dict(alter=True),
            dict(symlink=True),
            dict(data=bytes(20)),
        ):
            with self.assertRaises(ValueError):
                fetch(**invalid)

    def test_keeper_manifest_and_local_image_are_independently_pinned(self):
        service = Mock()
        service._run.side_effect = ["", "other"]
        with self.assertRaises(ValueError):
            seed.keeper(service)
        self.assertIn("@sha256:", service._run.call_args_list[0].args[-1])
        service._run.side_effect = ["", seed.IMAGE]
        self.assertEqual(seed.keeper(service), seed.IMAGE)
        manifest = seed.KEEPER.split("@")[1]
        service._run.side_effect = ["", manifest]
        self.assertEqual(seed.keeper(service), manifest)
        self.assertEqual(seed.keeper_version(manifest)["image_config"], seed.IMAGE[7:])
        with self.assertRaises(ValueError):
            seed.keeper_version("sha256:" + "0" * 64)

    def test_empty_host_gate(self):
        with TemporaryDirectory() as tmp, patch.object(seed, "trusted"):
            root = Path(tmp)
            cfg = config(root)
            seed.check_empty(cfg)
            for field in ("registry", "database", "key_meta", "jobs", "cpa_binary"):
                path = root / field
                path.write_bytes(b"existing")
                with self.assertRaises(ValueError):
                    seed.check_empty(cfg)
                self.assertEqual(path.read_bytes(), b"existing")
                path.unlink()


@unittest.skipUnless(os.name == "posix", "requires Linux filesystem semantics")
class InstallationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cfg = config(self.root)
        self.registry = dict(version=1, pools=[registry_row("spruce", 8400)])
        self.binary, self.version = seed.binary_paths(self.cfg)
        self.service = Mock()
        self.service._run.side_effect = ["", seed.IMAGE]
        self.service.health.side_effect = lambda _: self.assertEqual(
            self.binary.read_bytes(), b"cli-proxy-api"
        )

        def fake(asset, stage):
            p = stage / (asset.member or asset.filename)
            p.write_bytes(p.name.encode())
            return p

        for mocker in (
            patch.object(seed, "requirements"),
            patch.object(seed, "trusted"),
            patch.object(seed, "download", side_effect=fake),
        ):
            mocker.start()
            self.addCleanup(mocker.stop)

    def provision(self, approve=lambda: True):
        with TemporaryDirectory(dir=self.root) as tmp:
            seed.provision(
                self.cfg, self.registry, self.service, Path(tmp), approve, lambda _: None
            )

    def test_installs_one_verified_pool_once(self):
        self.provision()
        self.assertTrue(self.binary.is_symlink())
        self.assertEqual(json.loads(Path(self.cfg.paths.registry).read_bytes()), self.registry)
        self.assertEqual(self.service.provision.call_args.kwargs["seed"][2], seed.IMAGE)
        self.service.health.assert_called_once()
        self.service.commit_create.assert_called_once()
        with self.assertRaises(ValueError):
            self.provision()
        self.service.provision.assert_called_once()

    def test_failed_health_rolls_back_only_the_attempt(self):
        self.service.health.side_effect = RuntimeError("offline")
        with self.assertRaises(RuntimeError):
            self.provision()
        self.service.rollback_create.assert_called_once()
        self.assertFalse(self.binary.is_symlink() or self.version.exists())
        self.assertFalse(Path(self.cfg.paths.registry).exists())

    def test_no_space_publishing_registry_rolls_back_and_allows_explicit_retry(self):
        other = self.root / "unrelated"
        other.write_bytes(b"retained")
        with patch.object(seed.os, "fsync", side_effect=OSError(errno.ENOSPC, "full")):
            with self.assertRaises(OSError) as failure:
                self.provision()
        self.assertEqual(storage.reason(failure.exception), "space")
        self.service.health.assert_called_once()
        self.service.rollback_create.assert_called_once()
        self.service.commit_create.assert_not_called()
        self.assertFalse(self.binary.is_symlink() or self.version.exists())
        self.assertFalse(Path(self.cfg.paths.registry).exists())
        self.service._run.side_effect = ["", seed.IMAGE]
        self.provision()
        self.service.commit_create.assert_called_once()
        self.assertEqual(json.loads(Path(self.cfg.paths.registry).read_bytes()), self.registry)
        self.assertEqual(other.read_bytes(), b"retained")

    def test_concurrent_registration_is_not_overwritten(self):
        registry = Path(self.cfg.paths.registry)
        self.service.health.side_effect = lambda _: registry.write_bytes(b"existing")
        with self.assertRaises(FileExistsError):
            self.provision()
        self.assertEqual(registry.read_bytes(), b"existing")
        self.service.rollback_create.assert_called_once()

    def test_revocation_before_start_rolls_back(self):
        with self.assertRaises(ValueError):
            self.provision(Mock(side_effect=[True, True, True, False]))
        self.service.start.assert_not_called()
        self.service.rollback_create.assert_called_once()
        self.assertFalse(self.binary.is_symlink() or self.version.exists())
