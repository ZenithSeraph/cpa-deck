"""Daily actions use a synthetic adapter and never start services."""

from dataclasses import replace
from pathlib import Path
import json
import tempfile
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from cpa_deck import maintenance_window, managed
from cpa_deck.managed import batches
from cpa_deck.managed import daily as d, maintenance as m, settings, owner_policy as policy
from tests.managed_support import config_text, registry_row


class Busy(Exception):
    pass


class DailyTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cfg = NS(
            paths=NS(jobs=str(root)), features=NS(maintenance=True, scheduled_updates=True)
        )
        self.registry = [registry_row("spruce", 8317), registry_row("ocean", 8318)]
        self.pools = ["spruce", "ocean"]
        self.locks = []
        self.events = []
        self.rows = {}
        self.cpa = ("cpa", "all")
        self.keeper = ("keeper", "spruce")
        self.bill = ("billing", "spruce")
        self.second = ("keeper", "ocean")
        self.second_bill = ("billing", "ocean")
        self.failures = set()
        self.offer = ""
        self.offers = {}
        self.after_action = lambda *args: None
        self.actions = []
        for cmp, slug in (self.cpa, self.keeper, self.bill, self.second, self.second_bill):
            self.rows[cmp, slug] = dict(
                component=cmp,
                scope=slug,
                actions=["check", "backup"],
                current="1.0",
                candidate="",
                point="",
                backupAt=0,
                healthy=True,
                pointVersion="",
                revision="a" * 64,
                reason="",
                automatic=cmp != "billing",
                snapshots=True,
            )

        def lock(stack, path):
            self.assertNotIn(path, self.locks)
            self.locks.append(path)
            stack.callback(self.locks.remove, path)

        self.life = NS(
            Conflict=Busy,
            idle=Mock(),
            JOB=root / "job.json",
            LOCKS=("component", "prices"),
            lock=Mock(side_effect=lock),
        )
        self.enterContext(patch.object(managed, "lifecycle", self.life, create=True))
        self.enterContext(
            patch.object(
                managed, "pool_registry", NS(active_pools=lambda: self.registry), create=True
            )
        )
        for module in (m, d):
            self.enterContext(patch.object(module, "trusted"))
        self.enterContext(patch.object(d.schedules, "trusted"))
        self.enterContext(patch.object(m, "exchange", side_effect=self.exchange))
        self.roles = self.enterContext(patch.object(m, "allowed", return_value=True))
        self.sleep = self.enterContext(patch.object(d.time, "sleep"))
        self.t = self.enterContext(patch.object(d.time, "time", return_value=1800001000))

    def exchange(self, cfg, request):
        if request["op"] == "status":
            return dict(items=list(self.rows.values()))
        self.assertIn(
            self.locks,
            [list(self.life.LOCKS), [m.journal(self.cfg).parent / "submit.lock", *self.life.LOCKS]],
        )
        self.assertEqual(request["pools"], self.pools)
        self.assertEqual(
            set(request), set("schema op pools component scope action expected point id".split())
        )
        key = request["component"], request["scope"]
        item = self.rows[key]
        self.assertEqual(request["expected"], item["revision"])
        action = request["action"]
        self.assertNotIn(request["id"], self.events)
        self.events.append(request["id"])
        self.actions.append((*key, action))
        if (*key, action) in self.failures:
            return dict(ok=False, reason="capacity")
        if action == "check":
            offer = self.offers.get(key, self.offer)
            item.update(revision="b" * 64, candidate=offer)
            if offer and offer != item["current"]:
                item["actions"] = ["check", "backup", "upgrade"]
        else:
            item.update(point="d" * 32, pointVersion=item["current"], backupAt=int(time.time()))
            if action == "upgrade":
                item.update(
                    current=item["candidate"], candidate="", actions=["check", "backup", "rollback"]
                )
        self.after_action(key, action)
        return dict(ok=True, reason="")

    def api(self, payload=None, actor="owner", auth=True):
        return m.api(self.cfg, self.pools, actor, payload, lambda: auth)[1]

    def draft(self, target, action="enable_daily"):
        row = next(
            item
            for item in self.api()["items"]
            if (item["component"], item["scope"]) == (target[0], "all")
        )
        stamp = "revoke" if action.startswith("disable") else "expected"
        body = dict(
            component=target[0],
            scope="all",
            action=action,
            phase="preview",
            expected=row["daily"][stamp],
        )
        return dict(body, phase="apply", ticket=self.api(body)["ticket"])

    def enable(self, target, action="enable_daily"):
        self.assertTrue(self.api(self.draft(target, action))["changed"])

    def with_window(self):
        self.cfg.site = NS(
            timezone="Etc/UTC",
            maintenance_window="02:00-04:00",
            maintenance_times={"keeper": "02:30:00"},
        )
        self.t.return_value = 21000 * 86400 + 9000
        self.offer = "1.1"
        for row in self.rows.values():
            row["timeGuard"] = True

    def test_expired_window_never_tries_a_switch_or_reclaims_that_day(self):
        self.with_window()
        self.enable(self.keeper)
        self.enable(self.keeper, "enable_backup")
        self.t.return_value = 21000 * 86400 + 4 * 3600
        self.assertEqual(d.run(self.cfg), 0)
        self.assertFalse(self.actions)
        row = d.rules(self.cfg)[self.keeper]
        self.assertEqual((row["status"], row["reason"]), ("skipped", "window"))
        self.assertTrue(row["updates"] and row["backups"])
        self.assertNotIn("updatePause", row)
        self.t.return_value -= 3600
        self.assertEqual(d.run(self.cfg), 0)
        self.assertFalse(self.actions)

    def test_window_includes_remaining_pools_and_pauses_partial_wave(self):
        self.with_window()
        self.enable(self.keeper)
        observed = []

        def bound(cfg, request):
            if request.get("action") == "upgrade":
                observed.append(request.pop("switchBy"))
            return self.exchange(cfg, request)

        m.exchange.side_effect = bound

        def slow(key, action):
            if action == "upgrade":
                self.t.return_value = 21000 * 86400 + 3 * 3600 + 55 * 60

        self.after_action = slow
        self.assertEqual(d.run(self.cfg), 0)
        self.assertEqual(observed, [21000 * 86400 + 4 * 3600 - 1200])
        self.assertEqual(self.rows[self.keeper]["current"], "1.1")
        self.assertEqual(self.rows[self.second]["current"], "1.0")
        rules = d.rules(self.cfg)
        self.assertFalse(rules[self.keeper]["updates"])
        self.assertEqual(rules[self.keeper]["status"], "updated")
        self.assertEqual(rules[self.second]["reason"], "window")
        group = next(r for r in self.api()["items"] if r["component"] == "keeper")
        self.assertEqual(group["daily"]["status"], "skipped")
        for member in group["members"]:
            self.assertEqual(member["updatePause"]["reason"], "switch")
        self.assertEqual(
            group["members"][0]["outcome"],
            dict(check="succeeded", upgrade="succeeded", backup="protected"),
        )
        self.assertEqual(group["members"][1]["outcome"], dict(check="succeeded", upgrade="skipped"))

    def test_adapter_timeout_refusal_is_pre_switch(self):
        self.with_window()
        self.enable(self.keeper)

        def late(cfg, request):
            if request.get("action") == "upgrade":
                self.assertIn("switchBy", request)
                return {"ok": False, "reason": "window"}
            return self.exchange(cfg, request)

        m.exchange.side_effect = late
        self.assertEqual(d.run(self.cfg), 0)
        self.assertTrue(d.rules(self.cfg)[self.keeper]["updates"])
        self.assertEqual(m.last(self.cfg)["status"], "skipped")

    def test_legacy_adapter_may_still_backup_but_cannot_switch_in_a_window(self):
        self.with_window()
        self.enable(self.keeper)
        self.rows[self.keeper].pop("timeGuard")
        self.enable(self.keeper, "enable_backup")
        self.assertEqual(d.run(self.cfg), 1)
        self.assertNotIn((*self.keeper, "upgrade"), self.actions)
        self.assertIn((*self.second, "backup"), self.actions)
        self.assertEqual(d.rules(self.cfg)[self.second]["reason"], "window_unsupported")
        self.enable(self.keeper, "disable_daily")
        with self.assertRaisesRegex(m.Rejected, "window_unsupported"):
            self.draft(self.keeper)

    def test_clock_change_checks_every_update_grant_even_before_a_candidate_exists(self):
        self.enable(self.keeper)
        desired = {"window": "02:00-04:00"}
        for supported in ((), (self.keeper,)):
            for key in supported:
                self.rows[key]["timeGuard"] = True
            with self.assertRaisesRegex(m.Rejected, "window_unsupported"):
                d.window.verify_change(self.cfg, {}, desired)
        self.rows[self.second]["timeGuard"] = True
        d.window.verify_change(self.cfg, {}, desired)
        self.rows[self.second].pop("timeGuard")
        d.window.verify_change(self.cfg, desired, desired)
        d.window.verify_change(self.cfg, desired, {"window": ""})
        self.enable(self.keeper, "disable_daily")
        self.enable(self.keeper, "enable_backup")
        d.window.verify_change(self.cfg, {}, desired)
        self.assertFalse(self.actions)

    def test_global_only_replay_and_expiry(self):
        plan = self.draft(self.cpa)
        for trial, actor, ok in (
            (plan, "owner", False),
            (plan, "second", True),
            (dict(plan, scope="ocean"), "owner", True),
            (dict(plan, cmd="bad"), "owner", True),
        ):
            with self.assertRaises(m.Rejected):
                self.api(trial, actor, ok)
        self.api(plan)
        with self.assertRaises(m.Rejected):
            self.api(plan)
        disable = self.draft(self.cpa, "disable_daily")
        self.t.return_value += 125
        with self.assertRaises(m.Rejected):
            self.api(disable)
        self.assertEqual(self.actions, [])

    def test_no_update_no_backup_and_one_run_a_day(self):
        self.enable(self.cpa)
        self.assertEqual(d.run(self.cfg), 0)
        self.assertEqual(d.run(self.cfg), 0)
        self.assertEqual(self.actions, [(*self.cpa, "check")])
        self.t.return_value += 86400
        self.assertEqual(d.run(self.cfg), 0)
        self.assertEqual(len(self.actions), 2)

    def test_summary_includes_both_pool_receipts_and_no_replay(self):
        self.with_window()
        self.offer = ""
        self.enable(self.keeper)
        self.enable(self.keeper, "enable_backup")
        self.assertEqual(d.run(self.cfg, "keeper"), 0)
        now = self.t.return_value
        self.t.return_value += 200
        self.assertEqual(d.run(self.cfg, "keeper"), 0)
        rows = self.api()["items"]
        schedule = dict(window=self.cfg.site.maintenance_window, timezone=self.cfg.site.timezone)
        summary = maintenance_window.summary(rows, schedule, self.t.return_value)
        self.assertEqual((summary["total"], summary["completed"]), (1, 1))
        self.assertEqual(summary["finishedAt"], now)
        self.assertEqual(summary["remaining"], 5400)
        self.assertTrue(summary["unchanged"])
        self.assertEqual(len(self.actions), 4)

    def test_window_keeps_the_completed_batch_when_another_pool_is_granted_later(self):
        self.with_window()
        self.offer = ""
        tick = self.t.return_value
        clock = dict(window="02:00-04:00", timezone="Etc/UTC", times={"keeper": "02:30:00"})

        def report():
            return maintenance_window.summary(self.api()["items"], clock, self.t.return_value)

        self.enable(self.keeper, "enable_backup")
        other = d.rules(self.cfg)[self.second]
        d.save(self.cfg, self.second, {})
        self.assertEqual(d.run(self.cfg, "keeper"), 0)
        self.t.return_value += 8 * 3600
        before = report()
        self.assertEqual((before["completed"], before["total"]), (1, 1))
        self.assertFalse(before["unchanged"])
        for granted in (self.t.return_value, tick + 1):
            d.save(self.cfg, self.second, dict(other, enabledAt=granted))
            self.assertEqual(report(), before)
        for granted in (tick, tick - 1, 0):
            d.save(self.cfg, self.second, dict(other, enabledAt=granted))
            self.assertEqual(report()["missing"], ["keeper"])
        for status, field in (("skipped", "skipped"), ("failed", "failed")):
            d.save(
                self.cfg,
                self.second,
                dict(other, enabledAt=tick + 1, claimedAt=tick, updated=tick + 2, status=status),
            )
            self.assertEqual(report()[field], 1)
            self.assertNotIn("finishedAt", report())
        self.assertEqual(len(self.actions), 1)

    def test_window_counts_two_successful_dispatches_of_the_same_component_once(self):
        self.with_window()
        self.offer = ""
        tick = self.t.return_value
        clock = dict(window="02:00-04:00", timezone="Etc/UTC", times={"keeper": "02:30:00"})
        pool = self.pools.pop()
        entry = self.registry.pop()
        rows = {key: self.rows.pop(key) for key in (self.second, self.second_bill)}
        self.t.return_value = tick - 60
        self.enable(self.keeper, "enable_backup")
        self.t.return_value = tick
        self.assertEqual(d.run(self.cfg, "keeper"), 0)
        self.pools.append(pool)
        self.registry.append(entry)
        self.rows.update(rows)
        self.t.return_value = tick + 600
        self.enable(self.keeper, "enable_backup")
        self.t.return_value = tick + 900
        self.assertEqual(d.run(self.cfg, "keeper"), 0)
        self.assertEqual(d.run(self.cfg, "keeper"), 0)
        self.assertEqual(self.actions, [(*self.keeper, "backup"), (*self.second, "backup")])
        self.t.return_value += 8 * 3600
        summary = maintenance_window.summary(self.api()["items"], clock, self.t.return_value)
        self.assertEqual((summary["completed"], summary["total"]), (1, 1))
        self.assertEqual(summary["finishedAt"], tick + 900)
        self.assertEqual(summary["remaining"], 4500)

    def test_later_dispatch_does_not_hide_a_failure_that_withdrew_its_grant(self):
        self.with_window()
        tick = self.t.return_value
        clock = dict(window="02:00-04:00", timezone="Etc/UTC", times={"keeper": "02:30:00"})
        self.enable(self.keeper, "enable_backup")
        d.save(self.cfg, self.keeper, {})
        self.t.return_value += 90
        self.assertEqual(d.run(self.cfg, "keeper"), 0)
        self.t.return_value += 7200
        for state, offset, counts in (
            ("failed", 0, (0, 1, 0)),
            ("interrupted", 0, (0, 1, 0)),
            ("skipped", 0, (0, 0, 1)),
            ("failed", -86400, (1, 0, 0)),
            ("backed_up", 0, (1, 0, 0)),
        ):
            with self.subTest(state=state, offset=offset):
                began = tick + offset
                d.save(
                    self.cfg, self.keeper, dict(status=state, claimedAt=began, updated=began + 10)
                )
                items = self.api()["items"]
                latest = next(r for r in items if r["component"] == "keeper")["daily"]
                self.assertEqual(latest["status"], "backed_up")
                summary = maintenance_window.summary(items, clock, self.t.return_value)
                self.assertEqual(
                    tuple(summary[k] for k in ("completed", "failed", "skipped")), counts
                )
                self.assertEqual("finishedAt" in summary, bool(counts[0]))
        self.assertEqual(self.actions, [(*self.second, "backup")])

    def test_only_the_current_wave_can_report_a_revoked_failure(self):
        info = dict(at="01:00:00", timezone="Etc/UTC")
        first = dict(
            scope="first",
            daily=dict(
                info,
                startedAt=110,
                updated=113,
                backups=True,
                backupSucceeded=True,
                status="backed_up",
            ),
        )
        other = dict(scope="second", daily=dict(info, startedAt=10, updated=16, status="failed"))
        status = batches.policy([first, other], [], ["first", "second"])
        self.assertTrue(status["backupSucceeded"])
        self.assertEqual((status["status"], status["startedAt"]), ("backed_up", 110))
        self.assertTrue(status["backupsMixed"])
        other["daily"].update(startedAt=110, updated=117)
        status = batches.policy([first, other], [], ["first", "second"])
        self.assertFalse(status["backupSucceeded"])
        self.assertEqual((status["status"], status["updated"]), ("failed", 117))

    def test_upgrade_and_backup_use_one_verified_point(self):
        self.offer = "1.2"
        self.enable(self.keeper)
        self.enable(self.keeper, "enable_backup")
        self.assertEqual(d.run(self.cfg), 0)
        self.assertEqual(
            self.actions,
            [
                (*self.keeper, "check"),
                (*self.second, "check"),
                (*self.keeper, "upgrade"),
                (*self.second, "upgrade"),
            ],
        )
        self.assertEqual(d.rules(self.cfg)[self.keeper]["status"], "updated")
        self.assertEqual(self.locks, [])

    def test_failed_check_never_uses_stale_offer_and_other_pool_still_runs(self):
        self.rows[self.cpa].update(candidate="1.9", actions=["check", "upgrade"])
        self.enable(self.cpa)
        self.enable(self.keeper)
        self.failures.add((*self.cpa, "check"))
        self.assertEqual(d.run(self.cfg), 1)
        self.assertEqual(
            self.actions, [(*self.cpa, "check"), (*self.keeper, "check"), (*self.second, "check")]
        )
        self.assertEqual(self.api()["items"][0]["daily"]["reason"], "capacity")

    def test_failed_check_does_not_cancel_independent_backup(self):
        self.enable(self.cpa)
        self.enable(self.cpa, "enable_backup")
        self.failures.add((*self.cpa, "check"))
        self.assertEqual(d.run(self.cfg), 1)
        self.assertEqual(self.actions, [(*self.cpa, "check"), (*self.cpa, "backup")])
        daily = self.api()["items"][0]["daily"]
        self.assertTrue(daily["backupSucceeded"])
        self.assertEqual(
            daily["outcome"], dict(check="failed", upgrade="skipped", backup="succeeded")
        )
        self.assertEqual(daily["status"], "failed")

    def test_daily_backup_gap_and_recovery_have_distinct_receipts(self):
        self.with_window()
        self.cfg.site.maintenance_times["cpa"] = "02:00:00"
        self.enable(self.cpa, "enable_backup")
        self.assertEqual(d.run(self.cfg), 0)
        self.assertFalse(self.api()["items"][0]["daily"]["backupStale"])
        self.t.return_value += 28 * 3600
        self.assertEqual(d.run(self.cfg), 0)
        gap = self.api()["items"][0]["daily"]
        self.assertTrue(gap["backupStale"])
        self.assertEqual(gap["outcome"], {"backup": "skipped"})
        self.t.return_value += 20 * 3600
        self.assertEqual(d.run(self.cfg), 0)
        restored = self.api()["items"][0]["daily"]
        self.assertFalse(restored["backupStale"])
        self.assertEqual(restored["outcome"], {"backup": "succeeded"})

    def test_backup_gap_survives_access_policy_changes_and_legacy_rules(self):
        self.enable(self.cpa, "enable_backup")
        old = d.rules(self.cfg)[self.cpa]
        start = old.pop("backupsSince")
        d.save(self.cfg, self.cpa, old)
        self.t.return_value += 28 * 3600
        self.enable(self.cpa)
        self.enable(self.cpa, "disable_daily")
        self.assertEqual(d.rules(self.cfg)[self.cpa]["backupsSince"], start)
        self.assertEqual(self.api()["items"][0]["daily"]["enabledAt"], start)
        self.assertTrue(self.api()["items"][0]["daily"]["backupStale"])
        self.enable(self.cpa, "disable_backup")
        self.enable(self.cpa, "enable_backup")
        self.assertFalse(self.api()["items"][0]["daily"]["backupStale"])
        self.assertEqual(self.api()["items"][0]["daily"]["enabledAt"], self.t.return_value)

    def test_billing_is_backup_only(self):
        with self.assertRaises(m.Rejected):
            self.draft(self.bill)
        self.enable(self.bill, "enable_backup")
        self.assertEqual(d.run(self.cfg), 0)
        self.assertEqual(self.actions, [(*self.bill, "backup"), (*self.second_bill, "backup")])

    def test_staggered_dispatch_and_verified_billing_upgrades(self):
        self.cfg.site = NS(timezone="Etc/UTC", maintenance_times=settings.DEFAULT_MAINTENANCE_TIMES)
        self.rows[self.bill].update(automatic=True, snapshots=False)
        self.assertFalse(
            any(
                row.get("automatic") for row in self.api()["items"] if row["component"] == "billing"
            )
        )
        self.rows[self.bill]["snapshots"] = True
        self.rows[self.second_bill]["automatic"] = True
        for key in (self.cpa, self.keeper, self.bill):
            self.enable(key)
        self.enable(self.bill, "enable_backup")
        self.assertEqual(self.api()["items"][0]["daily"]["at"], "03:30:00")
        self.assertEqual(d.run(self.cfg, "keeper"), 0)
        self.assertEqual(self.actions, [(*self.keeper, "check"), (*self.second, "check")])
        self.offer = "1.2"
        self.assertEqual(d.run(self.cfg, "billing"), 0)
        self.assertEqual(d.run(self.cfg, "billing"), 0)
        self.assertEqual(
            self.actions[2:],
            [
                (*self.bill, "check"),
                (*self.second_bill, "check"),
                (*self.bill, "upgrade"),
                (*self.second_bill, "upgrade"),
            ],
        )
        self.assertEqual(d.run(self.cfg), 0)
        self.assertEqual(len(self.actions), 8)
        self.assertEqual(self.actions[-1], (*self.cpa, "upgrade"))
        with self.assertRaises(m.Rejected):
            d.run(self.cfg, "all")

    def test_site_midnight_and_repeated_hour(self):
        self.cfg.site = NS(timezone="Asia/Tokyo")
        self.enable(self.cpa)
        # Cross Tokyo midnight, then UTC midnight on the same site date.
        self.t.return_value = 1735743599
        self.assertEqual(d.run(self.cfg, "cpa"), 0)
        self.t.return_value += 2
        self.assertEqual(d.run(self.cfg, "cpa"), 0)
        self.t.return_value += 10 * 3600
        self.assertEqual(d.run(self.cfg, "cpa"), 0)
        self.assertEqual(len(self.actions), 2)
        self.cfg.site.timezone = "America/New_York"
        self.t.return_value = 1762061400
        self.assertEqual(d.run(self.cfg, "cpa"), 0)
        self.t.return_value += 3600
        self.assertEqual(d.run(self.cfg, "cpa"), 0)
        self.assertEqual(len(self.actions), 3)

    def test_midnight_between_components_preserves_the_next_days_claim(self):
        self.cfg.site = NS(timezone="Asia/Tokyo")
        self.t.return_value = 1735743599  # 23:59:59 at the site
        self.enable(self.cpa, "enable_backup")
        self.enable(self.keeper, "enable_backup")

        def advance(key, action):
            if key == self.cpa:
                self.t.return_value += 2

        self.after_action = advance
        self.assertEqual(d.run(self.cfg), 0)
        self.assertEqual(self.actions, [(*self.cpa, "backup")])
        rules = d.rules(self.cfg)
        self.assertEqual(rules[self.cpa]["status"], "backed_up")
        for key in (self.keeper, self.second):
            self.assertNotIn("claimedAt", rules[key])
        self.assertEqual(d.last_skip(self.cfg, "keeper")["reason"], "day_changed")
        self.assertFalse(d.last_skip(self.cfg, "cpa"))
        self.after_action = lambda *args: None
        self.t.return_value += 86400 - 2
        self.assertEqual(d.run(self.cfg), 0)
        self.assertEqual(d.run(self.cfg), 0)
        self.assertEqual(len(self.actions), 4)
        self.assertTrue(all(r["status"] == "backed_up" for r in d.rules(self.cfg).values()))

    def test_explicit_schedule_invalidates_stale_confirmation(self):
        self.cfg.site = NS(
            timezone="Etc/UTC", maintenance_times=dict(settings.DEFAULT_MAINTENANCE_TIMES)
        )
        plan = self.draft(self.cpa)
        self.cfg.site.maintenance_times["cpa"] = "03:35:00"
        with self.assertRaises(m.Rejected):
            self.api(plan)
        self.assertFalse(d.rules(self.cfg))

    def owner_request(self, *, two=False):
        if not two:
            self.pools.pop()
            self.registry.pop()
            del self.rows[self.second], self.rows[self.second_bill]
        original = settings.parse(config_text().encode(), "example")
        self.cfg = replace(
            original,
            paths=replace(original.paths, jobs=self.cfg.paths.jobs),
            features=replace(original.features, maintenance=True, scheduled_updates=True),
        )
        self.admin = "member-" + "a" * 32
        self.roster = dict(
            ownerMemberId=self.admin,
            accounts={
                "admin@example.com": dict(memberId=self.admin, enabled=True, globalAdmin=True)
            },
        )
        self.enterContext(
            patch.object(
                managed,
                "portal_admin_roster",
                NS(
                    ROSTER=Path(self.cfg.paths.jobs) / "admins.json",
                    read_roster=lambda: (json.dumps(self.roster).encode(), self.roster["accounts"]),
                    owner_member_id=lambda data: data["ownerMemberId"],
                ),
                create=True,
            )
        )
        self.enterContext(patch.object(settings, "trusted"))
        self.reload = self.enterContext(patch.object(settings, "load", return_value=self.cfg))
        self.enterContext(
            patch.object(policy, "os", NS(name="posix", geteuid=lambda: 0, getuid=lambda: 0))
        )
        return dict(
            schema=1,
            ownerMemberId=self.admin,
            targets=[
                dict(component=c, scope=s, updates=False, backups=True)
                for c, s in (self.cpa, self.keeper, self.bill)
            ],
        )

    def test_backup_gap_survives_owner_policy_changes(self):
        request = self.owner_request()
        start = self.t.return_value
        for updates in (False, True, False):
            request["targets"][0]["updates"] = updates
            preview = policy.manage(self.cfg, "preview", request)
            policy.manage(self.cfg, "apply", dict(request, ticket=preview["ticket"]))
            self.t.return_value += 28 * 3600 if self.t.return_value == start else 1
            self.assertEqual(d.rules(self.cfg)[self.cpa]["backupsSince"], start)
            self.assertTrue(self.api()["items"][0]["daily"]["backupStale"])

    def test_local_preview_apply_atomic_and_once(self):
        request = self.owner_request()
        preview = policy.manage(self.cfg, "preview", request)
        self.assertEqual(preview["changed"], 3)
        self.assertEqual(preview["expires"], int(time.time()) + 120)
        self.assertNotIn(self.admin, json.dumps(preview))
        self.assertEqual(d.rules(self.cfg), {})
        self.assertEqual(self.actions, [])
        confirm = dict(request, ticket=preview["ticket"])
        self.assertEqual(policy.manage(self.cfg, "apply", confirm)["changed"], 3)
        with self.assertRaises(m.Rejected):
            policy.manage(self.cfg, "apply", confirm)
        with d.database(self.cfg) as db:
            audit = [json.loads(row[0]) for row in db.execute("SELECT body FROM daily_audit")]
        self.assertEqual(len(audit), 3)
        self.assertTrue(all(a["source"] == a["actor"] == "local-root" for a in audit))
        self.assertEqual(self.actions, [])
        self.assertEqual(d.run(self.cfg, "keeper"), 0)
        self.assertEqual(self.actions, [(*self.keeper, "backup")])
        request["targets"][1]["updates"] = True
        p = policy.manage(self.cfg, "preview", request)
        self.assertEqual(
            policy.manage(self.cfg, "apply", dict(request, ticket=p["ticket"]))["changed"], 1
        )
        self.assertEqual(d.run(self.cfg, "keeper"), 0)
        self.assertEqual(len(self.actions), 1)
        self.roster["ownerMemberId"] = "member-" + "b" * 32
        self.t.return_value += 86400
        self.assertEqual(d.run(self.cfg, "keeper"), 1)
        self.assertEqual(len(self.actions), 1)
        self.assertFalse(d.active(d.rules(self.cfg)[self.keeper]))

    def test_local_policy_rejects_replay_drift_and_forgeries(self):
        request = self.owner_request()
        target = request["targets"][0]
        for invalid in (
            dict(request, schema=True),
            dict(request, ownerMemberId="member-" + "b" * 32),
            dict(request, targets=[target, target]),
            dict(request, targets=[dict(target, backups=1)]),
            dict(request, targets=[dict(target, component="keeper", scope="ridge")]),
            dict(request, targets=[dict(target, scope="spruce")]),
            dict(request, targets=[dict(target, command="check")]),
            dict(request, targets=[dict(request["targets"][2], updates=True)]),
        ):
            with self.assertRaises(m.Rejected):
                policy.manage(self.cfg, "preview", invalid)
        with patch.object(policy.os, "getuid", return_value=500), self.assertRaises(m.Rejected):
            policy.manage(self.cfg, "preview", request)

        def fresh():
            return dict(request, ticket=policy.manage(self.cfg, "preview", request)["ticket"])

        confirm = fresh()
        with self.assertRaises(m.Rejected):
            policy.manage(self.cfg, "apply", dict(confirm, targets=[target]))
        self.t.return_value += 121
        with self.assertRaises(m.Rejected):
            policy.manage(self.cfg, "apply", confirm)
        for change in (
            lambda: self.rows[self.cpa].update(revision="e" * 64),
            lambda: self.registry[0].update(port=8401),
            lambda: self.roster.update(revision=2),
            lambda: setattr(self.reload, "return_value", None),
        ):
            confirm = fresh()
            change()
            with self.assertRaises(m.Rejected):
                policy.manage(self.cfg, "apply", confirm)
        self.assertEqual(d.rules(self.cfg), {})
        self.assertEqual(self.actions, [])

    def test_first_install_only_enrolls_explicit_choices_after_final_approval(self):
        from cpa_deck.managed import first_install

        self.owner_request()
        schedule = {
            "keeper": dict(updates=True, backups=False),
            "billing": dict(updates=False, backups=True),
        }
        args = self.cfg, "spruce", "admin@example.com", schedule
        with self.assertRaises(settings.ValidationError):
            first_install.enroll(*args, Mock(side_effect=[True, False]))
        self.assertEqual(d.rules(self.cfg), {})
        first_install.enroll(*args, lambda: True)
        self.assertEqual(self.actions, [])
        self.assertEqual(set(d.rules(self.cfg)), {self.keeper, self.bill})
        with self.assertRaises(settings.ValidationError):
            first_install.enroll(*args, lambda: True)
        self.assertEqual(d.run(self.cfg), 0)
        self.assertCountEqual(self.actions, [(*self.keeper, "check"), (*self.bill, "backup")])

    def test_local_policy_rolls_back_partial_writes(self):
        request = self.owner_request()
        confirm = dict(request, ticket=policy.manage(self.cfg, "preview", request)["ticket"])
        save = d.write_rule

        def fail(db, key, rule, **kwargs):
            save(db, key, rule, **kwargs)
            if key == self.keeper:
                raise OSError("simulated")

        with patch.object(d, "write_rule", side_effect=fail), self.assertRaises(OSError):
            policy.manage(self.cfg, "apply", confirm)
        self.assertEqual(d.rules(self.cfg), {})
        self.assertEqual(policy.manage(self.cfg, "apply", confirm)["changed"], 3)
        self.assertEqual(policy.manage(self.cfg, "preview", request)["changed"], 0)

    def test_rollback_suspends_only_updates(self):
        self.enable(self.cpa)
        self.enable(self.cpa, "enable_backup")
        stamp = self.t.return_value
        d.suspend(self.cfg, dict(component="cpa", scope="all"))
        self.t.return_value += 120
        self.assertEqual(d.run(self.cfg), 0)
        self.assertEqual(self.actions, [(*self.cpa, "backup")])
        row = self.api()["items"][0]["daily"]
        self.assertEqual(row["updatePause"], {"reason": "rollback", "at": stamp})
        self.assertTrue(row["backupSucceeded"])
        self.assertFalse(row["updates"])
        self.enable(self.cpa)
        self.enable(self.cpa, "disable_daily")
        self.assertNotIn("updatePause", self.api()["items"][0]["daily"])

    def test_pause_survives_backup_until_owner_reenables_updates(self):
        self.enable(self.keeper)
        self.enable(self.keeper, "enable_backup")
        self.offer = "1.2"
        self.failures.add((*self.second, "upgrade"))
        stamp = self.t.return_value
        self.assertEqual(d.run(self.cfg, "keeper"), 1)
        # The fixture keeps a single point. A new same-version backup replaces it.
        self.assertEqual(self.rows[self.keeper]["current"], "1.2")
        self.rows[self.keeper]["actions"] = ["check", "backup"]
        self.enable(self.keeper, "disable_backup")
        self.enable(self.keeper, "enable_backup")
        self.t.return_value += 86400
        self.assertEqual(d.run(self.cfg, "keeper"), 0)
        group = self.api()["items"][1]
        self.assertTrue(group["daily"]["backupSucceeded"])
        self.assertFalse(group["daily"]["updates"])
        for member in group["members"]:
            self.assertEqual(member["dailyStatus"], "backed_up")
            self.assertEqual(member["updatePause"], {"reason": "switch", "at": stamp})
        self.enable(self.keeper)
        for member in self.api()["items"][1]["members"]:
            self.assertFalse(member.get("updatePause"))
        self.assertEqual(sum(a[-1] == "upgrade" for a in self.actions), 2)

    def test_pause_is_local_to_one_target_and_one_policy_revision(self):
        self.enable(self.keeper)
        d.suspend(self.cfg, dict(component="keeper", scope="ocean"), source="batch_interrupted")
        first, second = self.api()["items"][1]["members"]
        self.assertFalse(first.get("updatePause"))
        self.assertEqual(second["updatePause"]["reason"], "interrupted")
        rule = d.rules(self.cfg)[self.second]
        for broken in (dict(nonce="new"), dict(updatePause="invalid")):
            d.save(self.cfg, self.second, dict(rule, **broken))
            self.assertFalse(self.api()["items"][1]["members"][1].get("updatePause"))

    def test_pause_needs_a_valid_policy_revision_even_when_both_values_match(self):
        pause = dict(reason="interrupted", at=1700000000)
        self.assertIsNone(d.current_pause(dict(updatePause=pause)))
        for nonce in (None, "", "invalid", "0" * 31, "z" * 32, 123, False, [], {}):
            with self.subTest(nonce=nonce):
                rule = dict(nonce=nonce, updatePause=dict(pause, nonce=nonce))
                self.assertIsNone(d.current_pause(rule))
        nonce = "a1" * 16
        rule = dict(nonce=nonce, updatePause=dict(pause, nonce=nonce))
        self.assertEqual(d.current_pause(rule), pause)
        self.assertIsNone(d.current_pause(dict(rule, updates={"actor": "owner"})))

    def test_downgrades_and_changed_major_rejected(self):
        for version in ("0.9", "2.0", "1.0-beta", "1.1-dev"):
            with self.assertRaises(m.Rejected):
                d.newer("1.0", version)
        self.assertFalse(d.newer("1.2", "1.1"))
        self.assertTrue(d.newer("1.2", "v1.10"))

    def test_revoke_and_changes_of_pool_membership(self):
        self.enable(self.cpa)
        self.enable(self.keeper)
        self.registry[1]["port"] += 1
        self.roles.side_effect = lambda _: False
        self.assertEqual(d.run(self.cfg), 1)
        self.assertEqual(self.actions, [])
        self.assertEqual(d.rules(self.cfg)[self.cpa]["updatePause"]["reason"], "grant")
        self.roles.side_effect = None
        self.enable(self.cpa)
        self.registry[0]["port"] += 1
        self.t.return_value += 86400
        self.assertEqual(d.run(self.cfg), 1)
        self.assertEqual(self.actions, [])

    def test_partial_locks_return_before_wait_and_share_one_budget(self):
        self.with_window()
        self.enable(self.keeper, "enable_backup")
        self.t.return_value += 10
        original = self.life.lock.side_effect
        start = self.t.return_value
        attempts = []
        self.enterContext(
            patch.object(d.time, "monotonic", side_effect=lambda: self.t.return_value)
        )

        def busy(stack, path):
            if path in self.life.LOCKS:
                if len(attempts) % 2 == 0 or path == "prices":
                    attempts.append(path)
                    self.t.return_value += 1
                    raise Busy
            original(stack, path)

        def wait(delay):
            self.assertEqual(self.locks, [])
            self.t.return_value += delay

        self.life.lock.side_effect = busy
        self.sleep.side_effect = wait
        with self.assertRaisesRegex(m.Rejected, "busy"):
            d.run(self.cfg, "keeper")
        # One last non-blocking attempt may finish at the boundary.
        self.assertLessEqual(self.t.return_value - start, 301)
        self.assertEqual(set(attempts), set(self.life.LOCKS))
        self.assertFalse(self.locks)
        self.assertFalse(self.actions)
        self.assertNotIn("claimedAt", d.rules(self.cfg)[self.keeper])

    def test_wait_deducts_budget_before_first_check(self):
        self.with_window()
        self.enable(self.keeper)
        self.t.return_value = 21000 * 86400 + 3 * 3600 + 39 * 60
        original = self.life.lock.side_effect

        def lock(stack, path):
            if self.t.return_value % 3600 < 40 * 60:
                raise Busy
            original(stack, path)

        self.life.lock.side_effect = lock
        self.sleep.side_effect = lambda dt: setattr(
            self.t, "return_value", self.t.return_value + dt
        )
        self.assertEqual(d.run(self.cfg, "keeper"), 0)
        self.assertEqual(self.actions, [])
        self.assertEqual(d.rules(self.cfg)[self.keeper]["reason"], "window")

    def test_window_waits_for_lock_before_claim_then_only_runs_once(self):
        self.with_window()
        self.enable(self.keeper, "enable_backup")
        start = self.t.return_value
        original = self.life.lock.side_effect

        def delayed(stack, path):
            if self.t.return_value < start + 300:
                raise Busy
            return original(stack, path)

        def tick(delay):
            self.assertFalse(self.locks)
            self.assertNotIn("claimedAt", d.rules(self.cfg)[self.keeper])
            self.t.return_value += delay

        self.life.lock.side_effect = delayed
        self.sleep.side_effect = tick
        self.assertEqual(d.run(self.cfg, "keeper"), 0)
        self.assertAlmostEqual(self.t.return_value, start + 300, places=1)
        self.assertEqual(d.run(self.cfg, "keeper"), 0)
        self.assertEqual(self.actions, [(*self.keeper, "backup"), (*self.second, "backup")])

    def test_missed_component_has_no_claim_and_does_not_mask_success(self):
        self.with_window()
        self.enable(self.keeper, "enable_backup")
        original = self.life.lock.side_effect
        self.life.lock.side_effect = Busy
        self.t.return_value += 30
        with self.assertRaisesRegex(m.Rejected, "busy"):
            d.run(self.cfg, "keeper")
        self.assertAlmostEqual(sum(c.args[0] for c in self.sleep.call_args_list), 300, places=1)
        self.assertNotIn("claimedAt", d.rules(self.cfg)[self.keeper])
        self.life.lock.side_effect = original

        def state():
            return next(
                r["daily"] for r in d.view(self.cfg, self.pools) if r["component"] == "keeper"
            )

        self.assertEqual(state()["reason"], "busy")
        self.t.return_value += 60
        self.assertEqual(d.run(self.cfg, "keeper"), 0)
        self.life.lock.side_effect = Busy
        self.t.return_value += 60
        with self.assertRaisesRegex(m.Rejected, "busy"):
            d.run(self.cfg, "keeper")
        self.assertEqual(state()["status"], "backed_up")
        self.assertTrue(state()["backupSucceeded"])

    def test_reject_wait_across_midnight_and_never_replay_business_busy(self):
        self.enable(self.cpa)
        self.t.return_value = 21000 * 86400 - 2
        self.life.lock.side_effect = [Busy, None, None, None]
        self.sleep.side_effect = lambda dt: setattr(
            self.t, "return_value", self.t.return_value + dt
        )
        with self.assertRaisesRegex(m.Rejected, "changed"):
            d.run(self.cfg, "cpa")
        self.assertEqual(d.last_skip(self.cfg, "cpa")["reason"], "day_changed")
        self.assertNotIn("claimedAt", d.rules(self.cfg)[self.cpa])
        self.life.lock.side_effect = None
        self.sleep.reset_mock()
        with patch.object(d, "process_component", side_effect=m.Rejected("busy")) as call:
            with self.assertRaisesRegex(m.Rejected, "busy"):
                d.run(self.cfg, "cpa")
            call.assert_called_once()
            self.sleep.assert_not_called()
        self.assertEqual(self.actions, [])

    def test_old_queued_job_and_lock_conflict(self):
        self.enable(self.cpa)
        self.life.lock.side_effect = Busy
        with self.assertRaisesRegex(m.Rejected, "busy"):
            d.run(self.cfg)
        self.assertEqual(self.sleep.call_count, 3)
        self.assertEqual(self.actions, [])

    def test_interruption_and_failed_upgrade_not_retried(self):
        self.offer = "1.2"
        self.enable(self.keeper)
        self.enable(self.cpa)
        d.save(self.cfg, self.cpa, dict(d.rules(self.cfg)[self.cpa], status="running"))
        self.failures.add((*self.keeper, "upgrade"))
        self.assertEqual(d.run(self.cfg), 1)
        self.t.return_value += 86400
        self.assertEqual(d.run(self.cfg), 0)
        self.assertEqual(
            self.actions,
            [(*self.keeper, "check"), (*self.second, "check"), (*self.keeper, "upgrade")],
        )
        self.assertEqual(d.rules(self.cfg)[self.cpa]["reason"], "review")

    def test_retired_pool_history_does_not_mask_current_backups(self):
        self.enable(self.keeper)
        self.enable(self.keeper, "enable_backup")
        retired = ("keeper", "retired")
        history = dict(updates=None, backups=None, reason="changed", updated=1, status="failed")
        d.save(self.cfg, retired, history)
        self.assertEqual(d.run(self.cfg, "keeper"), 0)
        daily = self.api()["items"][1]["daily"]
        self.assertEqual(daily["status"], "backed_up")
        self.assertTrue(daily["backupSucceeded"])
        self.assertEqual(d.rules(self.cfg)[retired], history)
        # An orphaned permission must still be visible and revocable.
        d.save(self.cfg, retired, dict(history, backups=dict(actor="owner")))
        self.assertTrue(self.api()["items"][1]["daily"]["backups"])
        self.enable(self.keeper, "disable_backup")
        self.assertFalse(d.active(d.rules(self.cfg)[retired]))

    def test_abandoned_claim_can_be_revoked_without_replaying_an_action(self):
        self.enable(self.cpa)
        self.enable(self.cpa, "enable_backup")
        self.assertEqual(d.run(self.cfg, "cpa"), 0)
        rule = d.rules(self.cfg)[self.cpa]
        d.save(self.cfg, self.cpa, dict(rule, status="running", backupSucceeded=False))
        self.enable(self.cpa, "disable_daily")
        self.enable(self.cpa, "disable_backup")
        paused = d.rules(self.cfg)[self.cpa]
        self.assertEqual((paused["status"], paused["reason"]), ("interrupted", "review"))
        self.assertEqual(paused["claimedAt"], rule["claimedAt"])
        # Also accept old journals that predate interruption handling on opt-out.
        with d.database(self.cfg, write=True) as db:
            db.execute(
                "UPDATE daily SET body=? WHERE target='cpa/all'",
                (m.encode(dict(paused, status="running", reason="")),),
            )
        self.enable(self.cpa, "enable_backup")
        self.assertEqual(d.run(self.cfg, "cpa"), 1)
        self.assertEqual(len(self.actions), 2)
        self.t.return_value += 86400
        self.assertEqual(d.run(self.cfg, "cpa"), 0)
        self.assertEqual(self.actions[2:], [(*self.cpa, "backup")])

    def test_owner_can_revoke_an_interrupted_grant_but_not_expand_it(self):
        request = self.owner_request()
        request["targets"] = request["targets"][:1]
        ticket = policy.manage(self.cfg, "preview", request)["ticket"]
        policy.manage(self.cfg, "apply", dict(request, ticket=ticket))
        d.save(self.cfg, self.cpa, dict(d.rules(self.cfg)[self.cpa], status="running"))
        request["targets"][0]["updates"] = True
        with self.assertRaises(m.Rejected):
            policy.manage(self.cfg, "preview", request)
        request["targets"][0].update(updates=False, backups=False)
        ticket = policy.manage(self.cfg, "preview", request)["ticket"]
        policy.manage(self.cfg, "apply", dict(request, ticket=ticket))
        self.assertEqual(d.rules(self.cfg)[self.cpa]["status"], "interrupted")
        self.assertEqual(self.actions, [])

    def test_daily_reads_one_fresh_plan_and_one_receipt_per_action(self):
        self.enable(self.keeper)
        self.enable(self.keeper, "enable_backup")
        m.exchange.reset_mock()
        self.assertEqual(d.run(self.cfg, "keeper"), 0)
        calls = [c.args[1]["op"] for c in m.exchange.call_args_list]
        self.assertEqual(calls, ["status", "run", "status"] * 4)

    def test_pool_order_change_during_status_read_blocks_dispatch(self):
        self.enable(self.cpa)

        def drift(cfg, request):
            result = self.exchange(cfg, request)
            if request["op"] == "status":
                self.registry.reverse()
            return result

        m.exchange.side_effect = drift
        self.assertEqual(d.run(self.cfg, "cpa"), 1)
        self.assertEqual(self.actions, [])

    def test_drift_before_dispatch_does_not_consume_independent_backups(self):
        self.offer = "1.1"
        self.enable(self.keeper)
        self.enable(self.keeper, "enable_backup")
        reads = 0

        def drift(cfg, request):
            nonlocal reads
            if len(self.actions) == 2 and request["op"] == "status":
                reads += 1
                # Second check receipt, wave preflight, then the first individual plan.
                if reads == 3:
                    self.rows[self.keeper]["revision"] = "e" * 64
            return self.exchange(cfg, request)

        m.exchange.side_effect = drift
        self.assertEqual(d.run(self.cfg, "keeper"), 1)
        self.assertEqual([a for _, _, a in self.actions], ["check", "check", "backup", "backup"])
        for rule in d.rules(self.cfg).values():
            self.assertIsNone(rule["updates"])
            self.assertEqual(rule["reason"], "changed")
            self.assertEqual(
                rule["outcome"], dict(check="succeeded", upgrade="skipped", backup="succeeded")
            )

    def test_lost_upgrade_reply_never_creates_a_second_backup_for_that_pool(self):
        self.offer = "1.1"
        self.enable(self.keeper)
        self.enable(self.keeper, "enable_backup")

        def lost(cfg, request):
            result = self.exchange(cfg, request)
            if request.get("action") == "upgrade":
                raise TimeoutError
            return result

        m.exchange.side_effect = lost
        self.assertEqual(d.run(self.cfg, "keeper"), 1)
        self.assertEqual(self.actions[2:], [(*self.keeper, "upgrade"), (*self.second, "backup")])
        rules = d.rules(self.cfg)
        self.assertEqual(rules[self.keeper]["outcome"]["backup"], "review")
        self.assertEqual(rules[self.second]["outcome"]["backup"], "succeeded")

    def test_components_present_one_decision_and_reject_pool_selection(self):
        items = self.api()["items"]
        self.assertEqual(
            [(v["component"], v["scope"]) for v in items],
            [("cpa", "all"), ("keeper", "all"), ("billing", "all")],
        )
        self.assertEqual(len(items[1]["members"]), 2)
        self.assertNotIn("revision", json.dumps(items))
        plan = self.draft(self.keeper)
        for action in ("enable_daily", "backup", "check"):
            with self.assertRaisesRegex(m.Rejected, "invalid"):
                self.api(dict(plan, scope="spruce", action=action))
        self.rows[self.second]["revision"] = "e" * 64
        with self.assertRaisesRegex(m.Rejected, "changed"):
            self.api(plan)
        self.assertFalse(d.rules(self.cfg))

    def test_incomplete_target_never_implies_full_coverage(self):
        del self.rows[self.second]
        row = self.api()["items"][1]
        self.assertEqual(row["actions"], [])
        self.assertEqual(row["reason"], "incomplete")
        with self.assertRaises(m.Rejected):
            self.draft(self.keeper)

    def test_latest_backup_is_not_a_common_rollback_destination(self):
        for target, version in ((self.keeper, "0.9"), (self.second, "0.8")):
            self.rows[target].update(
                point="a" * 32,
                pointVersion=version,
                backupAt=42,
                actions=["check", "backup", "rollback"],
                latest=dict(version="1.0", created=75, verifiedAt=90, bytes=42, reused=True),
            )
        row = self.api()["items"][1]
        self.assertEqual(row["backupAt"], 75)
        self.assertNotIn("rollback", row["actions"])
        self.assertEqual([p["rollbackVersion"] for p in row["members"]], ["0.9", "0.8"])
        for pool in row["members"]:
            self.assertEqual((pool["backupVersion"], pool["verifiedAt"]), ("1.0", 90))
            self.assertNotIn("point", pool)
        self.rows[self.second].update(current="0.9", actions=["check", "backup"])
        row = self.api()["items"][1]
        self.assertIn("rollback", row["actions"])
        self.assertEqual(row["pointVersion"], "0.9")
        self.assertEqual(row["members"][1]["rollbackVersion"], "")

    def test_rollback_cannot_skip_an_unhealthy_pool_in_either_order(self):
        change, same = self.rows[self.keeper], self.rows[self.second]
        change.update(
            point="a" * 32,
            pointVersion="0.9",
            backupAt=42,
            actions=["check", "backup", "rollback"],
        )
        same.update(current="0.9", actions=[], healthy=False, reason="unhealthy")

        def preview(item):
            return self.api(
                dict(
                    component="keeper",
                    scope="all",
                    action="rollback",
                    phase="preview",
                    expected=item["expected"],
                )
            )

        with patch.object(d, "suspend") as suspend:
            for _ in range(2):
                summary = self.api()["items"][1]
                self.assertNotIn("rollback", summary["actions"])
                self.assertEqual(summary["pointVersion"], "")
                with self.assertRaises(m.Rejected):
                    preview(summary)
                self.pools.reverse()
            suspend.assert_not_called()
        self.assertFalse(self.actions)
        same.update(healthy=True, reason="")
        change.update(healthy=False, reason="unhealthy", actions=["rollback"])
        rescue = self.api()["items"][1]
        self.assertEqual(preview(rescue)["item"]["pointVersion"], "0.9")
        self.assertFalse(self.actions)

    def test_rollback_evidence_stays_per_pool_and_cannot_create_a_common_target(self):
        self.rows[self.keeper].update(
            reason="incompatible", rollbackReason="configuration", rollbackCheckedAt=80
        )
        self.rows[self.second].update(rollbackReason="no_target")
        row = self.api()["items"][1]
        first, second = row["members"]
        self.assertEqual(
            (first["rollbackDetail"], first["rollbackCheckedAt"]), ("configuration", 80)
        )
        self.assertEqual(second["rollbackDetail"], "no_target")
        self.assertEqual(first["rollbackReason"], "")
        self.assertEqual(second["rollbackReason"], "")
        self.assertFalse(second.get("rollbackCheckedAt"))
        self.assertEqual(row["reason"], "")
        self.assertEqual(row["actions"], ["check", "backup"])
        self.assertEqual(self.actions, [])
        self.rows[self.keeper].pop("rollbackReason")
        self.rows[self.keeper].update(
            reason="",
            point="a" * 32,
            pointVersion="0.9",
            backupAt=42,
            actions=["check", "backup", "rollback"],
        )
        self.assertNotIn("rollback", self.api()["items"][1]["actions"])
        # The second pool already runs the target. It needs no rollback permission.
        self.rows[self.second].update(current="0.9")
        ready = self.api()["items"][1]
        self.assertEqual(ready["pointVersion"], "0.9")
        self.assertIn("rollback", ready["actions"])
        self.assertEqual(self.actions, [])

    def test_old_point_schema_only_blocks_rollback_on_a_healthy_pool(self):
        self.rows[self.keeper].update(
            reason="incompatible", point="a" * 32, pointVersion="0.9", backupAt=42
        )
        row = self.api()["items"][1]
        self.assertTrue(row["healthy"])
        self.assertEqual(row["reason"], "")
        self.assertEqual(set(row["actions"]), {"check", "backup"})
        self.assertEqual(row["members"][0]["rollbackReason"], "incompatible")
        self.rows[self.second].update(healthy=False, actions=[], reason="unhealthy")
        self.assertEqual(self.api()["items"][1]["reason"], "unhealthy")
        self.rows[self.second].update(healthy=True, actions=["check", "backup"], reason="")

        # A new schema can also prevent the newly captured point being used
        # for a live downgrade. The adapter never advertises both states.
        def after_change(key, action):
            if key == self.keeper and action == "upgrade":
                self.rows[key]["actions"].remove("rollback")

        self.after_action = after_change
        self.enable(self.keeper)
        self.offer = "1.2"
        self.assertEqual(d.run(self.cfg, "keeper"), 0)
        self.assertEqual([a[-1] for a in self.actions], ["check", "check", "upgrade", "upgrade"])
        self.assertEqual(self.api()["items"][1]["members"][0]["rollbackReason"], "incompatible")

    def test_split_offer_and_failed_check_preserve_backups(self):
        self.enable(self.keeper)
        self.enable(self.keeper, "enable_backup")
        self.offers = {self.keeper: "1.2", self.second: "1.3"}
        for failure in (False, True):
            if failure:
                self.failures.add((*self.second, "check"))
            self.actions.clear()
            self.assertEqual(d.run(self.cfg, "keeper"), 1)
            self.assertEqual([r[-1] for r in self.actions], ["check", "check", "backup", "backup"])
            self.assertTrue(all(r["backupSucceeded"] for r in d.rules(self.cfg).values()))
            self.assertNotIn("upgrade", self.api()["items"][1]["actions"])
            self.t.return_value += 86400

    def test_mixed_installed_versions_without_upgrade_do_not_look_current(self):
        self.enable(self.keeper)
        self.rows[self.second]["current"] = "1.2"
        self.assertEqual(d.run(self.cfg, "keeper"), 1)
        self.assertEqual([r[-1] for r in self.actions], ["check", "check"])
        self.assertTrue(all(r["reason"] == "versions" for r in d.rules(self.cfg).values()))

    def test_different_offers_cannot_treat_an_outdated_pool_as_the_goal(self):
        self.rows[self.keeper].update(current="1.0", candidate="1.1", actions=["check", "upgrade"])
        self.rows[self.second].update(current="1.1", candidate="1.2", actions=["check", "upgrade"])
        item = self.api()["items"][1]
        self.assertNotIn("upgrade", item["actions"])
        self.assertEqual(item["reason"], "versions")
        self.assertEqual(self.actions, [])

    def test_identical_version_with_conflicting_release_hashes_is_not_a_batch(self):
        self.enable(self.keeper)
        self.offer = "1.2"
        self.rows[self.keeper]["candidateDigest"] = "d" * 64
        self.rows[self.second]["candidateDigest"] = "f" * 64
        self.assertEqual(d.run(self.cfg, "keeper"), 1)
        self.assertEqual([r[-1] for r in self.actions], ["check", "check"])
        self.assertNotIn("upgrade", self.api()["items"][1]["actions"])

    def test_already_updated_pool_only_runs_its_independent_backup(self):
        self.enable(self.keeper)
        self.enable(self.keeper, "enable_backup")
        self.offers[self.keeper] = "1.2"
        self.rows[self.second]["current"] = "1.2"
        start = self.t.return_value
        self.after_action = lambda *_: setattr(self.t, "return_value", self.t.return_value + 2)
        self.assertEqual(d.run(self.cfg, "keeper"), 0)
        self.assertEqual(
            self.actions,
            [
                (*self.keeper, "check"),
                (*self.second, "check"),
                (*self.keeper, "upgrade"),
                (*self.second, "backup"),
            ],
        )
        self.assertEqual(self.api()["items"][1]["current"], "1.2")
        daily = self.api()["items"][1]["daily"]
        self.assertEqual(daily["status"], "updated")
        self.assertEqual((daily["startedAt"], daily["updated"]), (start, start + 8))

    def test_upgrade_failure_halts_rollout_and_backs_up_untouched_pool(self):
        self.enable(self.keeper)
        self.enable(self.keeper, "enable_backup")
        self.offer = "1.2"
        self.failures.add((*self.keeper, "upgrade"))
        self.assertEqual(d.run(self.cfg, "keeper"), 1)
        self.assertEqual(self.actions[-2:], [(*self.keeper, "upgrade"), (*self.second, "backup")])
        self.assertFalse(any(r.get("updates") for r in d.rules(self.cfg).values()))
        self.t.return_value += 86400
        self.assertEqual(d.run(self.cfg, "keeper"), 0)
        self.assertEqual(self.actions[-2:], [(*self.keeper, "backup"), (*self.second, "backup")])

    def test_daily_rechecks_grants_and_never_enrolls_a_new_pool(self):
        self.enable(self.keeper)
        self.offer = "1.2"
        self.after_action = (
            lambda key, action: setattr(self.roles, "return_value", False)
            if action == "upgrade"
            else None
        )
        self.assertEqual(d.run(self.cfg), 1)
        self.assertEqual(self.actions[-1], (*self.keeper, "upgrade"))
        self.assertFalse(any(r.get("updates") for r in d.rules(self.cfg).values()))
        self.roles.return_value = True
        self.enable(self.keeper)
        self.registry.append(registry_row("maple", 8319))
        self.t.return_value += 86400
        self.actions.clear()
        self.assertEqual(d.run(self.cfg), 1)
        self.assertEqual(self.actions, [])
        self.assertNotIn(("keeper", "maple"), d.rules(self.cfg))

    def test_interrupted_manual_upgrade_pauses_only_its_automatic_switches(self):
        self.enable(self.keeper)
        self.enable(self.keeper, "enable_backup")
        self.enable(self.bill, "enable_backup")
        now = int(self.t.return_value)
        job = dict(
            id="e" * 32,
            component="keeper",
            action="upgrade",
            scope="all",
            created=now,
            completed=[],
            switching=True,
            actor="owner",
        )
        m.record(self.cfg, job, "running")
        self.t.return_value += 1200
        self.assertEqual(m.last(self.cfg)["status"], "interrupted")
        self.assertEqual(d.run(self.cfg, "keeper"), 0)
        self.assertEqual(self.actions, [(*self.keeper, "backup"), (*self.second, "backup")])
        self.assertTrue(
            all(r["backups"] and not r.get("updates") for r in d.rules(self.cfg).values())
        )

    def test_groups_manual_worker_stops_on_changed_revision(self):
        self.enable(self.keeper)
        self.enable(self.keeper, "enable_backup")
        for key in (self.keeper, self.second):
            self.rows[key].update(candidate="1.2", actions=["check", "backup", "upgrade"])
        row = self.api()["items"][1]
        body = dict(
            phase="preview",
            component="keeper",
            scope="all",
            expected=row["expected"],
            action="upgrade",
        )
        preview = self.api(body)
        ticket = preview["ticket"]

        def queue(cfg, job, *args):
            m.record(cfg, job, "queued")

        with patch.object(m, "submit", side_effect=queue):
            job = self.api(dict(body, phase="apply", ticket=ticket))["job"]
        self.assertEqual(preview["jobId"], job["id"])
        self.assertNotIn("actor", job)
        self.after_action = lambda *args: self.rows[self.second].update(revision="c" * 64)
        self.assertEqual(m.worker(self.cfg, job["id"]), 1)
        self.assertEqual(self.actions, [(*self.keeper, "upgrade")])
        latest = self.api()["job"]
        self.assertEqual(latest["completed"], ["spruce"])
        self.assertTrue(latest["updatesPaused"])
        self.assertEqual((latest["reason"], latest["atPool"]), ("changed", "ocean"))
        with self.assertRaises(m.Rejected):
            m.worker(self.cfg, job["id"])
        self.assertTrue(self.api()["items"][1]["mixed"])
        self.assertTrue(all(r["backups"] and not r["updates"] for r in d.rules(self.cfg).values()))

    def test_group_policy_and_rollback_only_pause_this_component(self):
        request = self.owner_request(two=True)
        request["targets"] = [dict(component="keeper", scope="all", updates=True, backups=True)]
        verified = policy.manage(self.cfg, "preview", request)
        self.assertEqual(verified["changed"], 2)
        policy.manage(self.cfg, "apply", dict(request, ticket=verified["ticket"]))
        d.suspend(self.cfg, dict(component="keeper", scope="all"))
        rules = d.rules(self.cfg)
        self.assertTrue(all(not row["updates"] and row["backups"] for row in rules.values()))
        self.assertEqual(len(rules), 2)
        with self.assertRaisesRegex(m.Rejected, "incomplete"):
            policy.manage(
                self.cfg,
                "preview",
                dict(request, targets=[dict(request["targets"][0], scope="spruce")]),
            )

    def test_legacy_and_adapter_outage_allow_safe_opt_out(self):
        self.enable(self.keeper)
        with patch.object(m, "exchange", side_effect=RuntimeError):
            self.enable(self.keeper, "disable_daily")
        self.assertFalse(d.active(d.rules(self.cfg)[self.keeper]))
        for item in self.rows.values():
            item.pop("automatic")
            item.pop("snapshots")
        self.assertFalse(any("daily" in i for i in self.api()["items"]))
        self.assertFalse(
            settings.parse(config_text().encode(), "example").features.scheduled_updates
        )
        with self.assertRaises(settings.ValidationError):
            settings.parse(
                (config_text() + "[features]\nscheduled_updates=true\n").encode(), "example"
            )
