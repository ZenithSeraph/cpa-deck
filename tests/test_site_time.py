"""Site display time follows a verified schedule. No clocks or services are started."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from cpa_deck import site_time


class DisplayZoneTests(unittest.TestCase):
    def test_unbound_default_needs_no_updater_or_zone_database(self):
        clock = site_time.DisplayZone()
        config = SimpleNamespace(timezone="UTC")
        with patch.object(site_time, "_initial_timer") as read:
            self.assertEqual(clock.current(config, lambda: None), "Etc/UTC")
            read.assert_not_called()

    def test_no_unchecked_zone_or_private_files(self):
        clock = site_time.DisplayZone()
        site = SimpleNamespace(timezone="Etc/UTC")
        with patch.object(site_time, "_initial_timer", side_effect=ValueError) as read:
            self.assertEqual(clock.current(site, lambda: (1, 2, 3)), "Etc/UTC")
            clock.observe((1, 2, 3), "../invalid", None)
            self.assertIsNone(clock.zone)
            read.assert_called_once_with()

    @unittest.skipUnless(os.name == "posix", "systemd and zoneinfo")
    def test_standalone_strict_zone_and_downgrade_default(self):
        from cpa_deck import config
        from cpa_deck.managed import first_install

        site = SimpleNamespace(
            issuer="https://team.example.org",
            portal_host="deck.example.org",
            audience="0123456789abcdef" * 4,
            timezone="Asia/Kathmandu",
            tibosay=False,
        )
        text = first_install.standalone(site, "spruce", 8317)
        with TemporaryDirectory() as root, patch.object(config, "credential", return_value="key"):
            path = Path(root) / "fixture.toml"
            path.write_text(text, encoding="utf-8")
            self.assertEqual(config.load(path).timezone, site.timezone)
            line = 'timezone = "Asia/Kathmandu"'
            for bad in ('"../bad"', "true", '""', '"Bad/Zone"'):
                path.write_text(text.replace(line, "timezone = " + bad), encoding="utf-8")
                with self.assertRaises(config.ConfigError):
                    config.load(path)
            path.write_text(text.replace(line, ""), encoding="utf-8")
            self.assertEqual(config.load(path).timezone, "Etc/UTC")

    @unittest.skipUnless(os.name == "posix", "systemd and zoneinfo")
    def test_single_timer_boot_confirmed_zone_newer_than_dashboard_and_unbind(self):
        from cpa_deck import schedules, update_setup

        with (
            TemporaryDirectory() as root,
            patch.object(schedules, "SYSTEM", Path(root)),
            patch.object(site_time, "trusted"),
        ):
            name = schedules.DECK_TIMER
            content = update_setup.units("/bin/python", "/etc/site", False, "03:30", "Etc/UTC")
            path = Path(root) / name
            path.write_text(content[name], encoding="utf-8")
            self.assertEqual(site_time._initial_timer(), "Etc/UTC")
            folder = Path(root) / (name + ".d")
            folder.mkdir()
            child = folder / schedules.SUFFIX
            child.write_bytes(schedules.dropin("02:05:00", "Europe/Paris"))
            clock = site_time.DisplayZone()
            config = SimpleNamespace(timezone="Asia/Taipei")
            binding = (1, 2, 3)
            self.assertEqual(clock.current(config, lambda: binding), "Europe/Paris")
            revision = clock.revision
            child.write_bytes(schedules.dropin("02:05:00", "America/New_York"))
            clock.next_read = 0
            self.assertEqual(clock.current(config, lambda: binding), "Europe/Paris")
            clock.observe(binding, "America/New_York", None)
            clock.observe(binding, "Asia/Seoul", revision)
            self.assertEqual(clock.current(config, lambda: binding), "America/New_York")
            child.write_bytes(child.read_bytes() + b"# unrelated edit\n")
            with self.assertRaises(ValueError):
                site_time._initial_timer()
            (folder / "extra.conf").touch()
            with self.assertRaises(ValueError):
                site_time._initial_timer()
            clock.next_read = 0
            self.assertEqual(clock.current(config, lambda: None), config.timezone)

    @unittest.skipUnless(os.name == "posix", "systemd and zoneinfo")
    def test_shared_clocks_keep_last_good_display_during_an_edit(self):
        from cpa_deck import schedules

        clock = site_time.DisplayZone()
        jobs = Path(self.enterContext(TemporaryDirectory()))
        cfg = SimpleNamespace(
            site=SimpleNamespace(timezone="UTC", maintenance_times={"cpa": "03:40:00"}),
            paths=SimpleNamespace(jobs=jobs),
            features=SimpleNamespace(scheduled_updates=True),
        )
        with patch.object(schedules, "managed_clock") as read:
            self.assertEqual(clock.current(cfg, self.fail), "Etc/UTC")
            read.assert_not_called()
        (jobs / "clocks.json").write_text("{}", encoding="utf-8")
        readings = [("Europe/Paris", {}), ValueError(), ("Asia/Singapore", {})]
        with patch.object(schedules, "managed_clock", side_effect=readings) as read:
            for expected in ("Europe/Paris", "Europe/Paris", "Asia/Singapore"):
                clock.next_read = 0
                for _ in range(4):
                    self.assertEqual(clock.current(cfg, self.fail), expected)
            self.assertEqual(read.call_count, 3)

        for name in ("clocks.pending", "clocks.json"):
            with self.subTest(change=name):
                path = jobs / name

                def replace_during_read(_):
                    path.write_text('{"changed":true}', encoding="utf-8")
                    return "Asia/Tokyo", {}

                with patch.object(schedules, "managed_clock", side_effect=replace_during_read):
                    clock.next_read = 0
                    self.assertEqual(clock.current(cfg, self.fail), "Asia/Singapore")
                path.unlink()
