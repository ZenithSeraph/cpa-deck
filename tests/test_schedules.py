"""Calendar changes on synthetic service-manager output. No system units are touched."""

from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from cpa_deck import schedules as s, update_setup as setup, update_agent
from cpa_deck.managed.maintenance import Rejected


class CalendarTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.units = self.root / "units"
        self.units.mkdir()
        self.jobs = self.root / "tasks"
        self.jobs.mkdir()
        self.timers = {k: "demo-" + k + ".timer" for k in s.COMPONENTS}
        self.deck_active = True
        self.clocks = dict(cpa="02:00:35", keeper="02:30:00", billing="03:00:00", deck="03:30:00")
        self.effective = dict(timezone="Europe/Paris", times=dict(self.clocks))
        self.calls = []
        self.fail = False
        self.enterContext(patch.object(s, "SYSTEM", self.units))
        self.enterContext(patch.object(s, "trusted", side_effect=lambda p, **_: Path(p).stat()))
        self.enterContext(patch.object(s, "run", side_effect=self.service))

    def service(self, *args):
        self.calls.append(args)
        if args[:2] == ("systemctl", "show"):

            def info(name):
                key = next(k for k, v in self.timers.items() if name == v)
                slot = self.effective["times"][key] + " " + self.effective["timezone"]
                status = (
                    "active\nUnitFileState=enabled"
                    if self.deck_active or key != "deck"
                    else "inactive\nUnitFileState=disabled"
                )
                return (
                    "Id="
                    + name
                    + "\nLoadState=loaded\nActiveState="
                    + status
                    + "\nUnit="
                    + name.replace(".timer", ".service")
                    + "\nTimersCalendar={ OnCalendar=*-*-* "
                    + slot
                    + " ; next_elapse=n/a }\nTimersMonotonic="
                    + "\nNextElapseUSecRealtime=Fri 2028-03-31 02:00:35 UTC"
                )

            return "\n\n".join(info(name) for name in reversed(args) if name.endswith(".timer"))
        if args[1] in ("enable", "disable"):
            self.assertEqual(args[2:], ("--now", s.DECK_TIMER))
            self.deck_active = args[1] == "enable"
            return ""
        if args == ("systemctl", "daemon-reload"):
            names = [] if self.deck_active else [s.DECK_TIMER]
        else:
            self.assertEqual(args[:2], ("systemctl", "restart"))
            self.assertLessEqual(set(args[2:]), set(self.timers.values()))
            if self.fail:
                self.fail = False
                raise RuntimeError("restart failed")
            names = args[2:]
        for name in names:
            key = next(k for k, v in self.timers.items() if name == v)
            drop = self.units / (name + ".d") / s.SUFFIX
            if not drop.exists():
                self.effective["times"][key] = self.clocks[key]
                self.effective["timezone"] = "Europe/Paris"
                continue
            clock, zone = drop.read_text().split("OnCalendar=*-*-* ", 1)[1].splitlines()[0].split()
            self.effective["times"][key] = clock
            self.effective["timezone"] = zone
        return ""

    def change(self, zone="Europe/Paris", **times):
        initial = s.actual(self.timers)
        edit = s.validate(dict(timezone=zone, times={**self.clocks, **times}), initial)
        return s.apply(self.timers, self.jobs, initial, edit)

    def test_edit_keeps_untouched_legacy_second_and_service(self):
        view = s.actual(self.timers)
        self.assertEqual(view["times"], self.clocks)
        self.assertTrue(view["nextAt"]["keeper"] > 0)
        self.assertEqual(view["suggested"]["cpa"], "02:00")
        result = self.change(keeper="02:40")
        self.assertEqual(result["times"], {**self.clocks, "keeper": "02:40:00"})
        self.assertFalse((self.units / "demo-cpa.timer.d").exists())
        self.assertEqual(s.saved(self.jobs)["times"], result["times"])
        self.assertFalse((self.jobs / "clocks.pending").exists())
        self.assertEqual([a[2:] for a in self.calls if a[1] == "restart"], [("demo-keeper.timer",)])

    def test_rejects_stray_minutes_seconds_duplicate_missing_zone_or_unknown_action(self):
        view = s.actual(self.timers)
        for time in (
            "03:11",
            "01:59",
            "02:05:00",
            "02:05:10",
            "25:00",
            "03:00",
            "",
            "０２:05",
            123,
            True,
        ):
            with self.subTest(time=time), self.assertRaises(Rejected):
                s.validate(
                    dict(timezone="Europe/Paris", times=dict(self.clocks, keeper=time)), view
                )
        for data in (
            dict(times=self.clocks, timezone="../x"),
            dict(times={"cpa": "02:00"}, timezone="Europe/Paris"),
            dict(times=self.clocks, timezone="Europe/Paris", path="untrusted"),
            dict(times=self.clocks, timezone="Europe/Paris"),
        ):
            with self.assertRaises(Rejected):
                s.validate(data, view)
        self.assertFalse(list(self.units.iterdir()))

    def test_zone_change_reloads_each_bound_timer_once(self):
        self.assertEqual(self.change("America/Vancouver")["timezone"], "America/Vancouver")
        self.assertEqual(self.effective["times"], self.clocks)
        self.assertEqual(
            [set(a[2:]) for a in self.calls if a[1] == "restart"], [set(self.timers.values())]
        )
        for path in self.units.glob("*/*.conf"):
            self.assertNotIn("ExecStart", path.read_text())
            self.assertNotIn("Persistent", path.read_text())

    def test_restart_failure_reverts_and_does_not_replace_existing_override(self):
        self.change(keeper="02:40")
        prior = s.saved(self.jobs)
        before = s.actual(self.timers)
        self.fail = True
        with self.assertRaises(RuntimeError):
            self.change(keeper="02:50", billing="03:05")
        self.assertEqual(s.saved(self.jobs), prior)
        self.assertEqual(s.actual(self.timers), before)
        self.assertFalse((self.jobs / "clocks.pending").exists())
        self.assertFalse((self.units / "demo-billing.timer.d" / s.SUFFIX).exists())

    def test_foreign_unit_or_changed_effective_calendar_stops_edit(self):
        before = s.actual(self.timers)
        after = s.validate(
            dict(timezone="Europe/Paris", times=dict(self.clocks, deck="04:00")), before
        )
        self.effective["times"]["deck"] = "14:00:00"
        with self.assertRaisesRegex(Rejected, "changed"):
            s.apply(self.timers, self.jobs, before, after)
        self.effective["times"]["deck"] = self.clocks["deck"]
        marker = self.units / "demo-deck.timer.d" / s.SUFFIX
        marker.parent.mkdir()
        marker.write_bytes(b"manually managed")
        with self.assertRaisesRegex(Rejected, "changed"):
            s.apply(self.timers, self.jobs, before, after)
        self.assertEqual(marker.read_bytes(), b"manually managed")
        with self.assertRaises(Rejected):
            s.calendars(["other.timer\nUnit=demo.service"])
        with (
            patch.object(
                s,
                "run",
                return_value=self.service("systemctl", "show", "demo-deck.timer").replace(
                    "demo-deck.service", "different.service"
                ),
            ),
            self.assertRaises(Rejected),
        ):
            s.calendars(["demo-deck.timer"])

    def test_all_timers_share_one_read_missing_or_repeated_rows_fail_closed(self):
        self.assertEqual(s.actual(self.timers)["times"], self.clocks)
        self.assertEqual(len(self.calls), 1)
        sample = self.service("systemctl", "show", "demo-deck.timer")
        for invalid in (sample, sample + "\n\n" + sample, sample.replace("Id=demo", "Id=other")):
            with (
                self.subTest(sample=invalid),
                patch.object(s, "run", return_value=invalid),
                self.assertRaises(Rejected),
            ):
                s.actual(self.timers)

    def test_unclear_rollback_leaves_marker_and_blocks_schedule(self):
        cmd = self.service

        def service(*args):
            if args[1] == "restart":
                raise RuntimeError("manager unavailable")
            return cmd(*args)

        with patch.object(s, "run", side_effect=service), self.assertRaises(RuntimeError):
            self.change(billing="03:10")
        self.assertTrue((self.jobs / "clocks.pending").exists())
        with self.assertRaisesRegex(Rejected, "review"):
            self.change(billing="03:15")

    def test_no_repeat_after_zone_change_or_dst_fold(self):
        zone = "America/New_York"
        utc = int(datetime(2027, 11, 7, 5, 30, tzinfo=timezone.utc).timestamp())
        day = update_agent.day_number(utc, zone)
        self.assertEqual(update_agent.day_number(utc + 3600, zone), day)
        self.assertTrue(s.claimed_today(dict(day=day), day, zone))
        self.assertTrue(s.claimed_today(dict(day=day - 1, claimedAt=utc), day, zone))
        self.assertFalse(s.claimed_today(dict(day=day - 1, claimedAt=utc - 86400), day, zone))

    def test_inactive_deck_calendar_is_editable_without_starting_any_timer(self):
        self.timers["deck"] = s.DECK_TIMER
        self.deck_active = False
        view = s.actual(self.timers)
        self.assertEqual(view["nextAt"]["deck"], 0)
        self.assertFalse(view["deckActive"])
        revised = self.change(deck="04:00")
        self.assertFalse(self.deck_active)
        self.assertFalse(any(c[1] in ("enable", "restart") for c in self.calls))
        with self.assertRaisesRegex(Rejected, "changed"):
            s.set_deck_timer(self.timers, view, True)
        s.set_deck_timer(self.timers, revised, True)
        self.assertTrue(self.deck_active)
        s.set_deck_timer(self.timers, s.actual(self.timers), True)
        self.assertEqual(len([c for c in self.calls if c[1] == "enable"]), 1)
        s.set_deck_timer(self.timers, None, False)
        self.assertFalse(self.deck_active)

    def test_offline_component_timer_and_other_service_cannot_be_enabled(self):
        self.deck_active = False
        with self.assertRaisesRegex(Rejected, "unavailable"):
            s.actual(self.timers)
        with self.assertRaisesRegex(Rejected, "protected"):
            s.set_deck_timer(self.timers, None, False)
        self.assertFalse(any(c[1] == "disable" for c in self.calls))

    def test_new_times_and_bound_units(self):
        for profile in (True, False):
            rendered = setup.units(
                "/opt/deck/bin/python", "/etc/example.json", profile, "05:30", "Europe/Paris"
            )
            self.assertEqual(set(rendered), set(setup.NAMES))
            self.assertIn("OnCalendar=*-*-* 05:30:00 Europe/Paris", rendered[setup.TIMER])
            self.assertIn("Persistent=false", rendered[setup.TIMER])
            self.assertIn("Accept=yes", rendered[setup.SOCKET])
            self.assertIn(
                "SocketMode=0600" if profile else "SocketMode=0660", rendered[setup.SOCKET]
            )
            self.assertIn("StandardInput=socket", rendered[setup.BASE + "@.service"])
            self.assertNotIn("Restart=", rendered[setup.BASE + "@.service"])
        for clock in ("05:01", "05:08", "07:20:10", "7:30"):
            with self.assertRaises(Rejected):
                setup.validate_time(clock)
        with self.assertRaises(Rejected):
            setup.units("python; false", "/etc/example.json", True, "06:25", "Etc/UTC")
