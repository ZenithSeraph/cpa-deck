"""Daily actions use a synthetic adapter and never start services."""

from dataclasses import replace
from pathlib import Path
import json
import tempfile
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from cpa_deck import managed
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

    def test_staggered_dispatch_and_verified_billing_upgrades(self):
        self.cfg.site = NS(timezone="Etc/UTC", maintenance_times=settings.DEFAULT_MAINTENANCE_TIMES)
        self.rows[self.bill].update(automatic=True, snapshots=False)
        self.assertFalse(
            any(
                row.get("automatic") for row in self.api()["items"] if row["component"] == "billing"
            )
        )
        self.rows[self.bill]["snapshots"] = True
        for key in (self.cpa, self.keeper, self.bill):
            self.enable(key)
        self.enable(self.bill, "enable_backup")
        self.assertEqual(self.api()["items"][0]["daily"]["at"], "03:30:00")
        self.assertEqual(d.run(self.cfg, "keeper"), 0)
        self.assertEqual(self.actions, [(*self.keeper, "check")])
        self.offer = "1.2"
        self.assertEqual(d.run(self.cfg, "billing"), 0)
        self.assertEqual(d.run(self.cfg, "billing"), 0)
        self.assertEqual(self.actions[1:], [(*self.bill, "check"), (*self.bill, "upgrade")])
        self.assertEqual(d.run(self.cfg), 0)
        self.assertEqual(len(self.actions), 5)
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

    def test_explicit_schedule_invalidates_stale_confirmation(self):
        self.cfg.site = NS(
            timezone="Etc/UTC", maintenance_times=dict(settings.DEFAULT_MAINTENANCE_TIMES)
        )
        plan = self.draft(self.cpa)
        self.cfg.site.maintenance_times["cpa"] = "03:35:00"
        with self.assertRaises(m.Rejected):
            self.api(plan)
        self.assertFalse(d.rules(self.cfg))

    def owner_request(self):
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
