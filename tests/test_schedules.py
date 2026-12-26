"""Calendar changes on synthetic service-manager output. No system units are touched."""

from datetime import datetime, timezone, timedelta
import json
from zoneinfo import ZoneInfo
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from cpa_deck import (
    maintenance_window as window,
    schedules as s,
    update_setup as setup,
    update_agent,
    updates,
)
from cpa_deck.managed.maintenance import Rejected


class ScheduleSummaryTests(unittest.TestCase):
    def setUp(self):
        self.clock = dict(window="22:00-01:00", timezone="Asia/Kathmandu")
        self.end = int(datetime(2026, 1, 6, 1, tzinfo=ZoneInfo(self.clock["timezone"])).timestamp())
        self.start = self.end - 7200
        self.now = self.end + 300
        self.rows = [
            dict(
                component="cpa",
                daily=dict(
                    updates=True,
                    status="backed_up",
                    startedAt=self.start,
                    updated=self.start + 12,
                    outcome=dict(check="succeeded", upgrade="unchanged", backup="succeeded"),
                ),
            ),
            dict(
                component="prices",
                automatic=True,
                last=dict(
                    scheduled=True,
                    status="succeeded",
                    startedAt=self.end - 93,
                    updated=self.end - 90,
                ),
            ),
            dict(component="deck", daily=dict(updates=False, checkOnly=False)),
        ]

    def report(self):
        return window.summary(self.rows, self.clock, self.now)

    def test_overnight_window_finishes_with_actual_margin(self):
        result = self.report()
        self.assertEqual(result["date"], "2026-01-05")
        self.assertEqual((result["completed"], result["total"]), (2, 2))
        self.assertEqual(result["remaining"], 90)
        self.assertTrue(result["unchanged"])
        self.rows[1]["last"]["updated"] = self.end + 6
        self.assertEqual(self.report()["remaining"], -6)
        self.rows[0]["daily"]["outcome"]["upgrade"] = "succeeded"
        self.assertFalse(self.report()["unchanged"])

    def test_split_dispatch_needs_success_at_every_due_target_in_the_window(self):
        record = self.rows[0]["daily"]
        first = record.copy()
        second = dict(first, startedAt=self.start + 90, updated=self.start + 98)
        record.update(windowRecords=[first, second], startedAt=0)
        self.assertEqual(self.report()["completed"], 2)
        for changes in (
            dict(startedAt=0),
            dict(updated=self.now + 1),
            dict(status=""),
            dict(startedAt=self.start - 86400, updated=self.start - 86399, status="failed"),
        ):
            with self.subTest(changes=changes), patch.dict(first, changes):
                result = self.report()
                self.assertEqual(result["completed"], 1)
                self.assertEqual(result["missing"], ["cpa"])
                self.assertEqual(result["failed"], 0)
        for status in ("failed", "interrupted", "skipped", "running"):
            with self.subTest(status=status), patch.dict(first, status=status):
                result = self.report()
                self.assertEqual(result["completed"], 1)
                self.assertEqual(result["failed"], status in ("failed", "interrupted"))
                self.assertEqual(result["skipped"], status == "skipped")
                self.assertNotIn("missing", result)

    def test_does_not_assume_a_success_from_a_clock_or_manual_or_old_receipt(self):
        for changes in (
            {"scheduled": False},
            {"scheduled": None},
            {"status": "running"},
            {"startedAt": 0},
            {"updated": self.now + 1},
            {"startedAt": self.start - 86400, "updated": self.start - 86399},
        ):
            with self.subTest(changes=changes):
                with patch.dict(self.rows[1]["last"], changes):
                    result = self.report()
                    self.assertEqual(result["completed"], 1)
                    self.assertEqual(result["lastFinishedAt"], self.start + 12)
                    self.assertNotIn("remaining", result)
        self.rows[1]["external"] = True
        self.assertEqual(self.report()["total"], 1)
        self.clock["window"] = ""
        self.assertIsNone(self.report())

    def test_revoked_after_failure_and_skipped_before_claim(self):
        self.rows[0]["daily"].update(updates=False, status="failed")
        self.rows[1]["last"].update(status="skipped", startedAt=0)
        result = self.report()
        self.assertEqual((result["failed"], result["skipped"], result["total"]), (1, 1, 2))
        self.assertNotIn("finishedAt", result)

    def test_a_new_grant_is_not_retroactive_in_an_overnight_window(self):
        self.clock["times"] = {"deck": "00:50:00", "prices": "00:45:00", "cpa": "23:00:00"}
        deck = self.rows[2]["daily"]
        deck.update(checkOnly=True, enabledAt=self.end - 599)
        self.assertEqual(self.report()["total"], 2)
        deck["enabledAt"] -= 1
        pending = self.report()
        self.assertEqual((pending["total"], pending["unconfirmed"]), (3, 1))
        self.assertEqual(pending["missing"], ["deck"])
        self.assertEqual(pending["lastFinishedAt"], self.end - 90)
        self.assertNotIn("remaining", pending)
        deck["enabledAt"] = self.end + 1
        self.rows[1].update(last={}, enabledAt=self.end - 60)
        self.assertEqual(self.report()["total"], 1)
        self.rows[0]["daily"] = dict(backups=True, enabledAt=self.start + 1)
        self.assertIsNone(self.report())
        # A legacy grant has no known start. Never invent a successful receipt for it.
        del self.rows[0]["daily"]["enabledAt"]
        self.assertEqual(self.report()["unconfirmed"], 1)

    def test_component_checks_and_deck_results_are_independent(self):
        deck = self.rows[-1]["daily"]
        for status in ("available", "updated", "unchanged"):
            deck.update(checkOnly=True, status=status, startedAt=self.start, updated=self.start + 8)
            summary = self.report()
            self.assertEqual(summary["deckResult"], status)
            self.assertEqual(summary["unchangedComponents"], ["cpa"])
            self.assertTrue(summary["unchanged"])

    def test_inconsistent_or_unconfirmed_deck_policy_is_not_manual(self):
        deck = self.rows[-1]
        for problem in ("timer_mismatch", "review"):
            with self.subTest(problem=problem), patch.dict(deck, reason=problem):
                pending = self.report()
                self.assertEqual((pending["completed"], pending["total"]), (2, 3))
                self.assertEqual(pending["missing"], ["deck"])
                self.assertNotIn("remaining", pending)
                with patch.dict(
                    deck["daily"], status="failed", startedAt=self.start, updated=self.start + 10
                ):
                    self.assertEqual(self.report()["failed"], 1)
        self.assertEqual(self.report()["remaining"], 90)

    def test_only_scheduled_work_counts_and_missing_data_stays_unknown(self):
        price = self.rows[1]
        price["lastScheduled"] = price.pop("last")
        price["last"] = dict(
            scheduled=False, status="succeeded", startedAt=self.now - 3, updated=self.now
        )
        self.assertEqual(self.report()["remaining"], 90)
        price["lastScheduled"]["startedAt"] = None
        self.assertEqual(self.report()["unconfirmed"], 1)
        self.assertEqual(self.report()["missing"], ["prices"])
        price["lastScheduled"].update(startedAt=self.end - 45, updated=self.end, status="running")
        self.assertEqual(self.report()["unconfirmed"], 0)
        del price["lastScheduled"]
        price.update(automatic=False, reason="unavailable")
        self.assertIsNone(self.report())
        self.clock["timezone"] = "missing/zone"
        self.assertIsNone(self.report())

    def test_dashboard_needs_a_complete_managed_view(self):
        reply = dict(ok=True, item=self.rows[-1], schedule=self.clock)
        data = dict(items=self.rows[:2])
        with (
            patch.object(updates, "bound", return_value=True),
            patch.object(updates, "exchange", return_value=(200, reply)),
            patch("time.time", return_value=self.now),
        ):
            result = updates.dashboard("managed", "owner", data)
            self.assertEqual(result["dailySummary"], self.report())
            self.assertNotIn("dailySummary", updates.dashboard("standalone", "owner", data))
            for trouble in [dict(componentError=True), dict(job=dict(status="running"))]:
                response = updates.dashboard("managed", "owner", dict(data, **trouble))
                self.assertNotIn("dailySummary", response)

    def test_handles_missing_and_repeated_local_end_like_the_admission_check(self):
        self.clock.update(timezone="America/New_York", window="00:00-02:30")
        zone = ZoneInfo(self.clock["timezone"])
        self.now = int(datetime(2026, 3, 8, 5, tzinfo=zone).timestamp())
        self.assertIsNone(self.report())
        self.clock["window"] = "00:00-01:30"
        self.now = int(datetime(2026, 11, 1, 2, tzinfo=zone).timestamp())
        first_end = window.latest(zone.key, self.clock["window"], 0, self.now - 6500)
        for record in (self.rows[0]["daily"], self.rows[1]["last"]):
            record.update(startedAt=first_end - 10, updated=first_end - 3)
        self.assertEqual(self.report()["remaining"], 3)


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
        self.runtime = self.root / "run"
        self.runtime.mkdir()
        self.enterContext(patch.object(s.clock_guard, "RUNTIME", self.runtime))
        self.enterContext(
            patch.object(s.clock_guard, "trusted", side_effect=lambda p, **_: Path(p).stat())
        )
        self.now = datetime(2027, 2, 1, 17, 0, tzinfo=timezone.utc)
        self.enterContext(patch.object(s.time, "time", return_value=self.now.timestamp()))
        self.service_busy = False
        self.guard_loaded = {}
        self.missed = False
        self.executed = []
        self.dispatches = []
        self.start_stamp = "12345"
        self.invocation = "7" * 32
        self.ignore = False
        self.next_past = False
        self.enterContext(patch.object(s, "run", side_effect=self.service))

    def service_status(self, name):
        extra = self.guard_loaded.get(name, "")
        active = "activating" if self.service_busy else "inactive"
        return f"Id={name}\nLoadState=loaded\nActiveState={active}\nMainPID=0\nControlPID=0\nExecMainStartTimestampMonotonic={self.start_stamp}\nInvocationID={self.invocation}\nDropInPaths={extra}"

    def catchup(self, timer):
        if not self.missed:
            return
        service = timer.removesuffix(".timer") + ".service"
        self.dispatches.append(service)
        guard = self.guard_loaded.get(service)
        if not guard or not Path(guard).is_file():
            self.executed.append(service)
            self.start_stamp = "99999"

    def service(self, *args):
        self.calls.append(args)
        if args[0] == "busctl":
            service = next(
                name
                for name in self.guard_loaded
                if args[-3].endswith("/" + name.replace("-", "_2d").replace(".", "_2e"))
            )
            return json.dumps(
                dict(
                    type="a(sbbsi)",
                    data=[["ConditionPathExists", False, True, self.guard_loaded[service], 0]],
                )
            )
        if args[:2] == ("systemctl", "show"):
            if args[-1].endswith(".service"):
                return "\n\n".join(
                    self.service_status(name) for name in args if name.endswith(".service")
                )

            def info(name):
                key = next(k for k, v in self.timers.items() if name == v)
                slot = self.effective["times"][key] + " " + self.effective["timezone"]
                clock, zone = slot.split()
                h, m, second = map(int, clock.split(":"))
                dt = self.now.astimezone(ZoneInfo(zone)).replace(hour=h, minute=m, second=second)
                if dt <= self.now and not self.next_past:
                    dt += timedelta(days=1)
                stamp = dt.astimezone(timezone.utc).strftime("Mon %Y-%m-%d %H:%M:%S UTC")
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
                    + "\nNextElapseUSecRealtime="
                    + stamp
                )

            return "\n\n".join(info(name) for name in reversed(args) if name.endswith(".timer"))
        if args[1] in ("enable", "disable"):
            self.assertEqual(args[2:], ("--now", s.DECK_TIMER))
            self.deck_active = args[1] == "enable"
            if self.deck_active:
                self.catchup(s.DECK_TIMER)
            return ""
        if args == ("systemctl", "daemon-reload"):
            self.guard_loaded = (
                {}
                if self.ignore
                else {
                    path.parent.name.removesuffix(".d"): str(path)
                    for path in self.runtime.glob("*.service.d/" + s.clock_guard.NAME)
                }
            )
            names = [] if self.deck_active else [s.DECK_TIMER]
        else:
            self.assertEqual(args[:2], ("systemctl", "restart"))
            self.assertLessEqual(set(args[2:]), set(self.timers.values()))
            for name in args[2:]:
                self.catchup(name)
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

    def test_skipped_catchup_on_schedule_edit_and_rollback(self):
        self.missed = True
        self.change(keeper="02:50")
        self.change(keeper="02:20")
        self.fail = True
        with self.assertRaises(RuntimeError):
            self.change(billing="01:20", keeper="03:35")
        self.assertEqual(len(self.dispatches), 6)
        self.assertFalse(self.executed)
        self.assertFalse(self.guard_loaded)
        self.assertFalse(list(self.runtime.iterdir()))
        self.assertEqual(s.actual(self.timers)["times"], dict(self.clocks, keeper="02:20:00"))
        self.assertFalse((self.jobs / "clocks.pending").exists())

    def test_queued_timer_and_service_identity_changes_do_not_pass(self):
        original = self.service

        def queued(*args):
            return original(*args).replace("TimersCalendar=", "Job=712\nTimersCalendar=")

        with patch.object(s, "run", side_effect=queued), self.assertRaisesRegex(Rejected, "busy"):
            self.change(cpa="02:15")
        self.assertFalse(list(self.units.iterdir()))

        def changed(*args):
            if args[1] == "restart":
                self.invocation = "9" * 32
            return original(*args)

        with (
            patch.object(s, "run", side_effect=changed),
            self.assertRaisesRegex(Rejected, "review"),
        ):
            self.change(keeper="03:10")
        self.assertTrue((self.jobs / "clocks.pending").exists())
        self.assertTrue(self.guard_loaded)

    def test_cleanup_failure_never_reports_success_or_clears_pending(self):
        self.missed = True
        original = self.service

        def cleanup_fails(*args):
            if args[1] == "daemon-reload" and self.guard_loaded and not any(self.runtime.iterdir()):
                raise OSError("manager unavailable")
            return original(*args)

        with (
            patch.object(s, "run", side_effect=cleanup_fails),
            self.assertRaisesRegex(Rejected, "review"),
        ):
            self.change(billing="04:10")
        self.assertTrue((self.jobs / "clocks.pending").exists())
        self.assertFalse(self.executed)
        self.assertFalse(list(self.runtime.iterdir()))
        self.assertEqual(self.effective["times"]["billing"], "04:10:00")

    def test_disabled_deck_reservation_may_overlap_until_enabled(self):
        self.timers["deck"] = s.DECK_TIMER
        self.deck_active = False
        revised = self.change(billing="03:30")
        self.assertEqual(revised["times"]["deck"], revised["times"]["billing"])
        with self.assertRaisesRegex(Rejected, "invalid"):
            s.set_deck_timer(self.timers, revised, True)
        self.assertFalse(self.deck_active)
        changed = self.change(deck="04:40", billing="03:30")
        self.missed = True
        s.set_deck_timer(self.timers, changed, True)
        self.assertTrue(self.deck_active)
        self.assertFalse(self.executed)
        self.assertFalse(self.guard_loaded)

    def test_busy_or_ignored_guard_never_changes_units(self):
        self.service_busy = True
        with self.assertRaisesRegex(Rejected, "busy"):
            self.change(cpa="02:20")
        self.service_busy = False
        self.ignore = True
        with self.assertRaisesRegex(Rejected, "protected"):
            self.change(cpa="02:20")
        self.assertFalse(list(self.runtime.iterdir()))
        self.assertFalse(any(a[1] == "restart" for a in self.calls))
        self.assertFalse((self.jobs / "clocks.pending").exists())

    def test_never_replaces_foreign_runtime_condition_or_assumes_it_is_valid(self):
        path = self.runtime / "demo-keeper.service.d" / s.clock_guard.NAME
        path.parent.mkdir()
        path.write_bytes(b"keep")
        with self.assertRaises(Rejected):
            self.change(keeper="03:10")
        self.assertEqual(path.read_bytes(), b"keep")
        with (
            patch.object(
                s.clock_guard,
                "conditions",
                return_value=[["ConditionPathExists", True, False, "/elsewhere"]],
            ),
            self.assertRaisesRegex(Rejected, "protected"),
        ):
            self.change(cpa="03:10")
        self.assertFalse((self.jobs / "clocks.pending").exists())

    def test_first_real_slot_excludes_spurious_skips_and_daylight_saving_gaps(self):
        planned = s.actual(self.timers)
        self.assertTrue(s.verified_future(planned, self.clocks))
        planned["nextAt"]["keeper"] += 86400
        self.assertIsNone(s.verified_future(planned, self.clocks))
        zone = ZoneInfo("America/New_York")

        def utc(day, hour, minute=0):
            return datetime(
                2027, day // 100, day % 100, hour, minute, tzinfo=timezone.utc
            ).timestamp()

        self.assertEqual(s.next_daily(zone, "02:30:00", utc(314, 5)), utc(315, 6, 30))
        self.assertEqual(s.next_daily(zone, "01:30:00", utc(1107, 4)), utc(1107, 5, 30))
        self.assertEqual(s.next_daily(zone, "01:30:00", utc(1107, 5, 45)), utc(1107, 6, 30))
        self.assertEqual(s.next_daily(zone, "00:00:00", utc(101, 4, 59)), utc(101, 5))

    def test_unresolved_elapse_fails_closed_and_keeps_pending(self):
        self.next_past = True
        with self.assertRaisesRegex(Rejected, "busy"):
            self.change(cpa="02:15")
        self.next_past = False
        original = self.service

        def reset_clock(*args):
            if args[1] == "restart":
                self.next_past = True
            return original(*args)

        with (
            patch.object(s, "run", side_effect=reset_clock),
            patch.object(s.time, "monotonic", side_effect=[0, 7, 9, 16]),
            self.assertRaisesRegex(Rejected, "review"),
        ):
            self.change(cpa="02:15")
        self.assertTrue((self.jobs / "clocks.pending").exists())
        self.assertTrue(self.guard_loaded)
        self.assertFalse(self.executed)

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
