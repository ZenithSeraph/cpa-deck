"""Daily actions use a synthetic adapter and never start services."""

from pathlib import Path
import tempfile
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from cpa_deck import managed
from cpa_deck.managed import daily as d, maintenance as m, settings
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
        self.fail = set()
        self.offer = ""
        self.actions = []
        for cmp, slug in (self.cpa, self.keeper, self.bill, ("keeper", "ocean")):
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
                automatic=True,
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
        self.enterContext(patch.object(m, "exchange", side_effect=self.exchange))
        self.roles = self.enterContext(patch.object(m, "allowed", return_value=True))
        self.sleep = self.enterContext(patch.object(d.time, "sleep"))
        self.t = self.enterContext(patch.object(d.time, "time", return_value=1800001000))

    def exchange(self, cfg, request):
        if request["op"] == "status":
            return dict(items=list(self.rows.values()))
        self.assertEqual(self.locks[1:], list(self.life.LOCKS))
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
        if (*key, action) in self.fail:
            return dict(ok=False, reason="capacity")
        if action == "check":
            item.update(revision="b" * 64, candidate=self.offer)
            if self.offer and self.offer != item["current"]:
                item["actions"] = ["check", "backup", "upgrade"]
        else:
            item.update(point="d" * 32, pointVersion=item["current"], backupAt=int(time.time()))
            if action == "upgrade":
                item.update(
                    current=item["candidate"], candidate="", actions=["check", "backup", "rollback"]
                )
        return dict(ok=True, reason="")

    def api(self, payload=None, actor="owner", auth=True):
        return m.api(self.cfg, self.pools, actor, payload, lambda: auth)[1]

    def draft(self, target, action="enable_daily"):
        row = next(
            item for item in self.api()["items"] if (item["component"], item["scope"]) == target
        )
        stamp = "revoke" if action.startswith("disable") else "expected"
        body = dict(
            component=target[0],
            scope=target[1],
            action=action,
            phase="preview",
            expected=row["daily"][stamp],
        )
        return dict(body, phase="apply", ticket=self.api(body)["ticket"])

    def enable(self, target, action="enable_daily"):
        self.assertTrue(self.api(self.draft(target, action))["changed"])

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

    def test_upgrade_and_backup_use_one_verified_point(self):
        self.offer = "1.2"
        self.enable(self.keeper)
        self.enable(self.keeper, "enable_backup")
        self.assertEqual(d.run(self.cfg), 0)
        self.assertEqual(self.actions, [(*self.keeper, "check"), (*self.keeper, "upgrade")])
        self.assertEqual(d.rules(self.cfg)[self.keeper]["status"], "updated")
        self.assertEqual(self.locks, [])

    def test_failed_check_never_uses_stale_offer_and_other_pool_still_runs(self):
        self.rows[self.cpa].update(candidate="1.9", actions=["check", "upgrade"])
        self.enable(self.cpa)
        self.enable(self.keeper)
        self.fail.add((*self.cpa, "check"))
        self.assertEqual(d.run(self.cfg), 1)
        self.assertEqual(self.actions, [(*self.cpa, "check"), (*self.keeper, "check")])
        self.assertEqual(self.api()["items"][0]["daily"]["reason"], "capacity")

    def test_failed_check_does_not_cancel_independent_backup(self):
        self.enable(self.cpa)
        self.enable(self.cpa, "enable_backup")
        self.fail.add((*self.cpa, "check"))
        self.assertEqual(d.run(self.cfg), 1)
        self.assertEqual(self.actions, [(*self.cpa, "check"), (*self.cpa, "backup")])
        daily = self.api()["items"][0]["daily"]
        self.assertTrue(daily["backupSucceeded"])
        self.assertEqual(daily["status"], "failed")

    def test_billing_is_backup_only(self):
        with self.assertRaises(m.Rejected):
            self.draft(self.bill)
        self.enable(self.bill, "enable_backup")
        self.assertEqual(d.run(self.cfg), 0)
        self.assertEqual(self.actions, [(*self.bill, "backup")])

    def test_rollback_suspends_only_updates(self):
        self.enable(self.cpa)
        self.enable(self.cpa, "enable_backup")
        d.suspend(self.cfg, dict(component="cpa", scope="all"))
        self.assertEqual(d.run(self.cfg), 0)
        self.assertEqual(self.actions, [(*self.cpa, "backup")])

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
        self.roles.side_effect = None
        self.enable(self.cpa)
        self.registry[0]["port"] += 1
        self.t.return_value += 86400
        self.assertEqual(d.run(self.cfg), 1)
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
        self.fail.add((*self.keeper, "upgrade"))
        self.assertEqual(d.run(self.cfg), 1)
        self.t.return_value += 86400
        self.assertEqual(d.run(self.cfg), 0)
        self.assertEqual(len(self.actions), 2)
        self.assertEqual(d.rules(self.cfg)[self.cpa]["reason"], "review")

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
