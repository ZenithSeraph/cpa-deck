"""The host-owner CLI exercises the real schedule transaction against fake systemd."""

from contextlib import nullcontext
from copy import deepcopy
from dataclasses import replace
import io
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

from cpa_deck import schedules, update_agent
from cpa_deck.managed import daily, maintenance as m, owner_policy, owner_schedule, price_jobs
from tests import test_daily, test_schedules


class OwnerScheduleTests(unittest.TestCase):
    def setUp(self):
        self.daily = d = test_daily.DailyTests()
        self.addCleanup(d.doCleanups)
        d.setUp()
        d.owner_request(two=True)
        self.clock = c = test_schedules.CalendarTests()
        self.addCleanup(c.doCleanups)
        c.setUp()
        c.timers.update(deck=schedules.DECK_TIMER, prices="demo-prices.timer")
        c.deck_active = False
        c.clocks.update(prices="06:17:23")
        c.effective["times"] = dict(c.clocks)
        c.missed = True
        self.owner = d.admin
        self.config = c.root / "private.toml"
        self.config.write_text("local-config", encoding="utf8")
        self.agent_dir = c.root / "updater"
        self.agent_dir.mkdir()
        self.link = c.root / "binding.json"
        self.binding = dict(
            key="a" * 64,
            profile="managed",
            config=str(self.config),
            state=str(self.agent_dir),
            timers={k: c.timers[k] for k in schedules.COMPONENTS},
        )
        self.link.write_bytes(m.encode(self.binding))
        self.cfg = d.reload.return_value = replace(
            d.cfg,
            source=str(self.config),
            features=replace(d.cfg.features, prices=True),
            site=replace(
                d.cfg.site,
                timezone="Europe/Paris",
                price_unit="demo-prices",
                price_time=c.clocks["prices"],
                price_source="https://example.com/prices",
                maintenance_times={k: c.clocks[k] for k in daily.COMPONENTS},
                maintenance_minutes={"prices": 10},
            ),
        )
        self.tasks = Path(self.cfg.paths.jobs)
        self.settings = self.tasks / "clocks.json"
        self.price = price_jobs.state_file(self.cfg)
        self.verified = self.enterContext(patch.object(price_jobs, "verify_service"))
        self.enterContext(patch.object(price_jobs, "trusted"))
        self.enterContext(
            patch.object(update_agent, "trusted", side_effect=lambda p, **_: Path(p).stat())
        )
        self.native = self.enterContext(patch.object(price_jobs, "native"))
        if os.name != "posix":
            self.enterContext(
                patch.object(update_agent, "exclusive", side_effect=lambda _: nullcontext())
            )
        for key in d.rows:
            d.rows[key]["timeGuard"] = True
            grant = dict(actor=self.owner, mapping=daily.mapping(key))
            daily.save(
                self.cfg,
                key,
                dict(updates=grant, backups=grant, day=4, claimedAt=400000, status="unchanged"),
            )
        self.rules = daily.rules(self.cfg)
        self.data = dict(
            schema=1,
            ownerMemberId=self.owner,
            prices=True,
            timing=dict(
                timezone="Europe/Paris",
                window="01:00-03:30",
                times=dict(cpa="01:10", keeper="01:40", billing="02:10", prices="02:50"),
            ),
        )

    def manage(self, payload, phase="preview"):
        return owner_schedule.manage(self.cfg, phase, payload, str(self.link))

    def confirm(self, data=None):
        body = data or self.data
        return dict(body, ticket=self.manage(body)["ticket"])

    def apply(self, data=None):
        return self.manage(self.confirm(data), "apply")

    def assert_untouched(self):
        self.native.assert_not_called()
        self.assertEqual(self.clock.executed, [])
        self.assertFalse(self.clock.deck_active)
        self.assertEqual(self.clock.clocks["deck"], self.clock.effective["times"]["deck"])
        self.assertFalse((self.agent_dir / "state.json").exists())
        self.assertEqual(daily.rules(self.cfg), self.rules)
        self.assertFalse(self.daily.locks)

    def test_combined_change_preserves_existing_claims_and_disarmed_deck(self):
        before = dict(day=8, claimedAt=888000, last=dict(status="succeeded", updated=888000))
        self.price.write_bytes(m.encode(before))
        body = self.confirm()
        self.assertFalse(self.settings.exists())
        self.assertEqual(price_jobs.read(self.price), before)
        self.assertIsNone(m.last(self.cfg))
        result = self.manage(body, "apply")
        self.assertTrue(result["changed"])
        self.assertEqual(result["pools"], 2)
        self.assertEqual(result["previous"]["times"]["prices"], "06:17:23")
        self.assertEqual(result["proposed"]["times"]["prices"], "02:50:00")
        self.assertTrue(result["proposed"]["prices"])
        self.assertEqual(schedules.saved(self.tasks)["window"], "01:00-03:30")
        self.assertEqual(self.clock.effective["times"], result["proposed"]["times"])
        self.assertEqual(len(self.clock.dispatches), 4)
        self.assertFalse(self.clock.guard_loaded)
        self.assertFalse((self.tasks / "clocks.pending").exists())
        saved = price_jobs.read(self.price)
        self.assertEqual({k: saved[k] for k in before}, before)
        self.assertEqual(saved["grant"]["source"], "local-root")
        self.assertEqual(saved["grant"]["actor"], self.owner)
        self.assertTrue(price_jobs.view(self.cfg, self.daily.pools)["automatic"])
        self.assertEqual(m.last(self.cfg)["source"], "local-root")
        self.assertNotIn(body["ticket"], json.dumps(m.last(self.cfg)))
        with self.assertRaisesRegex(m.Rejected, "changed"):
            self.manage(body, "apply")
        self.assertFalse(self.apply()["changed"])
        self.assertEqual(len(self.clock.dispatches), 4)
        self.assert_untouched()

    def test_partial_edit_keeps_old_seconds_and_no_unsolicited_grant(self):
        data = deepcopy(self.data)
        del data["prices"]
        data["timing"] = dict(timezone="Europe/Paris", times={"billing": "04:20"})
        self.apply(data)
        self.assertFalse(self.price.exists())
        self.assertEqual(self.clock.effective["times"], dict(self.clock.clocks, billing="04:20:00"))
        self.assertEqual(self.clock.dispatches, ["demo-billing.service"])
        self.assert_untouched()

    def test_price_only_and_withdraw_when_timer_unavailable(self):
        enable = dict(schema=1, ownerMemberId=self.owner, prices=True)
        self.apply(enable)
        self.assertTrue(price_jobs.enabled(self.cfg))
        self.verified.side_effect = m.Rejected("protected")
        self.apply(dict(enable, prices=False))
        self.assertFalse(price_jobs.enabled(self.cfg))
        self.assertFalse(self.settings.exists())
        self.assertFalse(self.clock.dispatches)
        self.assert_untouched()

    def test_late_failure_restores_all_calendars_and_grant(self):
        original = b'{"day":20,"claimedAt":10000}'
        self.price.write_bytes(original)
        store = price_jobs.persist

        def interrupted(cfg, value):
            store(cfg, value)
            raise OSError("sync failed")

        with (
            patch.object(price_jobs, "persist", side_effect=interrupted),
            self.assertRaises(OSError),
        ):
            self.apply()
        self.assertEqual(self.price.read_bytes(), original)
        self.assertEqual(self.clock.effective["times"], self.clock.clocks)
        self.assertFalse(self.settings.exists())
        self.assertFalse((self.tasks / "clocks.pending").exists())
        self.assertFalse(self.clock.guard_loaded)
        self.assertEqual(m.last(self.cfg)["status"], "failed")
        self.assert_untouched()

    def test_service_changed_during_retime_and_no_binding_overwrite(self):
        body = self.confirm()
        self.verified.side_effect = [None, m.Rejected("protected")]
        with self.assertRaisesRegex(m.Rejected, "protected"):
            self.manage(body, "apply")
        self.assertFalse(self.price.exists())
        self.assertFalse(self.settings.exists())
        self.assertEqual(self.clock.effective["times"], self.clock.clocks)
        self.assertEqual(self.link.read_bytes(), m.encode(self.binding))
        self.assert_untouched()

    def test_reject_calendar_input_outside_owner_remit_or_budget(self):
        for timing in (
            {"times": {"deck": "01:05"}},
            {"timezone": "Etc/UTC"},
            {"times": {"other": "01:40"}},
            {"times": {"cpa": "02:03"}},
            {"times": {"cpa": "02:30"}},
            {"times": {"prices": "03:20"}},
            {"window": "01:00-02:30"},
            {"unit": "extra.timer"},
        ):
            with self.subTest(timing=timing), self.assertRaises(m.Rejected):
                self.manage(dict(self.data, timing={**self.data["timing"], **timing}))
        for extra in (
            {"schema": True},
            {"prices": 1},
            {"ownerMemberId": "someone"},
            {"mode": "upgrade"},
            {"deck": {"at": "02:30"}},
            {"deck": {"mode": "upgrade"}},
            {"action": "refresh"},
            {"ticket": "unrequested"},
        ):
            with self.subTest(extra=extra), self.assertRaises(m.Rejected):
                self.manage({**self.data, **extra})
        self.assert_untouched()

    def deck_request(self, **fields):
        return dict(schema=1, ownerMemberId=self.owner, deck=fields)

    def test_deck_retime_and_authorization_each_require_their_own_ticket(self):
        self.apply()
        before = dict(self.clock.effective["times"])
        price = self.price.read_bytes()
        file = self.agent_dir / "state.json"
        file.write_bytes(m.encode(dict(day=123, claimedAt=456)))
        with self.assertRaisesRegex(m.Rejected, "clock_window"):
            self.manage(self.deck_request(mode="upgrade"))
        at = self.confirm(self.deck_request(at="01:20"))
        self.assertEqual(self.clock.effective["times"], before)
        with self.assertRaises(m.Rejected):
            self.manage(dict(at, deck=dict(mode="upgrade")), "apply")
        result = self.manage(at, "apply")
        self.assertFalse(result["deckActive"])
        self.assertFalse(self.clock.deck_active)
        self.assertEqual(self.clock.effective["times"], dict(before, deck="01:20:00"))
        request = self.confirm(self.deck_request(mode="upgrade"))
        with self.assertRaisesRegex(m.Rejected, "changed"):
            self.manage(dict(request, deck=dict(mode="check")), "apply")
        self.assertFalse(self.clock.deck_active)
        result = self.manage(request, "apply")
        self.assertTrue(result["deckActive"])
        self.assertTrue(self.clock.deck_active)
        state = update_agent.read(file)
        self.assertEqual(
            (state["mode"], state["grant"], state["grantSource"]),
            ("upgrade", self.owner, "local-root"),
        )
        self.assertEqual(state["job"]["source"], "local-root")
        self.assertEqual(state["job"]["status"], "succeeded")
        with self.assertRaisesRegex(m.Rejected, "changed"):
            self.manage(request, "apply")
        self.assertFalse(self.manage(self.deck_request(mode="upgrade"))["changed"])
        self.assertTrue(self.apply(self.deck_request(mode="check"))["deckActive"])
        self.assertEqual(update_agent.read(file)["mode"], "check")
        self.assertFalse(self.apply(self.deck_request(mode="manual"))["deckActive"])
        state = update_agent.read(file)
        self.assertFalse(state["grant"])
        self.assertEqual((state["day"], state["claimedAt"]), (123, 456))
        self.assertEqual(self.price.read_bytes(), price)
        self.assertEqual(self.clock.effective["times"], dict(before, deck="01:20:00"))
        self.assertEqual(self.clock.executed, [])
        self.assertEqual(daily.rules(self.cfg), self.rules)
        self.native.assert_not_called()

    def test_deck_invalid_options_dont_dispatch_or_modify_anything(self):
        for change in (
            {},
            dict(at="02:04"),
            dict(at="03:20:00"),
            dict(mode="auto"),
            dict(mode=True),
            dict(mode="upgrade", at="01:15"),
            dict(at="01:10", url="ignored"),
        ):
            with self.subTest(change=change), self.assertRaises(m.Rejected):
                self.manage(self.deck_request(**change))
        self.assert_untouched()

    def test_custom_deck_updater_requires_a_bound_guard_and_verifies_it_at_apply(self):
        self.apply()
        self.apply(self.deck_request(at="01:20"))
        hook = self.clock.root / "hook"
        hook.write_bytes(b"fixture")
        module = update_agent.install
        self.enterContext(patch.object(module, "trusted", return_value=NS(st_mode=0o700)))
        self.binding.update(hook=str(hook))
        self.link.write_bytes(m.encode(self.binding))
        with self.assertRaisesRegex(m.Rejected, "window_unsupported"):
            self.manage(self.deck_request(mode="upgrade"))
        self.assertTrue(self.manage(self.deck_request(mode="check"))["changed"])
        self.binding["hookWindow"] = dict(schema=2, sha256=module.digest(hook))
        self.link.write_bytes(m.encode(self.binding))
        confirm = self.confirm(self.deck_request(mode="upgrade"))
        hook.write_bytes(b"replacement")
        with self.assertRaisesRegex(m.Rejected, "window_unsupported"):
            self.manage(confirm, "apply")
        self.assertFalse(self.clock.deck_active)
        hook.write_bytes(b"fixture")
        self.apply(self.deck_request(mode="upgrade"))
        with self.assertRaisesRegex(m.Rejected, "window_unsupported"):
            self.manage(dict(self.data, timing=dict(self.data["timing"], window="")))
        hook.write_bytes(b"changed")
        self.apply(self.deck_request(mode="manual"))
        self.assertFalse(self.clock.deck_active)
        self.assertEqual(self.clock.executed, [])

    def test_ticket_bound_to_role_pools_calendar_and_config(self):
        body = self.confirm()
        with (
            patch.object(owner_policy.os, "getuid", return_value=500),
            self.assertRaisesRegex(m.Rejected, "forbidden"),
        ):
            self.manage(body, "apply")
        with self.assertRaisesRegex(m.Rejected, "changed"):
            self.manage(dict(body, prices=False), "apply")
        with (
            patch.object(owner_policy.time, "time", return_value=self.clock.now.timestamp() + 121),
            self.assertRaisesRegex(m.Rejected, "changed"),
        ):
            self.manage(body, "apply")
        self.daily.rows[self.daily.bill]["timeGuard"] = False
        with self.assertRaisesRegex(m.Rejected, "window_unsupported"):
            self.manage(body, "apply")
        self.daily.rows[self.daily.bill]["timeGuard"] = True
        self.daily.registry[0]["port"] += 1
        with self.assertRaisesRegex(m.Rejected, "changed"):
            self.manage(body, "apply")
        self.daily.registry[0]["port"] -= 1
        self.config.write_text("different", encoding="utf8")
        with self.assertRaisesRegex(m.Rejected, "changed"):
            self.manage(body, "apply")
        self.daily.roster["ownerMemberId"] = "member-" + "c" * 32
        with self.assertRaisesRegex(m.Rejected, "forbidden"):
            self.manage(body, "apply")
        self.assertFalse(self.clock.dispatches)
        self.assert_untouched()

    def test_owner_removed_after_enrollment_cannot_refresh(self):
        self.apply(dict(schema=1, ownerMemberId=self.owner, prices=True))
        self.daily.roster["ownerMemberId"] = "member-" + "b" * 32
        self.assertFalse(price_jobs.view(self.cfg, self.daily.pools)["automatic"])
        self.assertEqual(price_jobs.scheduled(self.cfg), 1)
        self.assertFalse(price_jobs.enabled(self.cfg))
        self.assertEqual(m.last(self.cfg)["reason"], "forbidden")
        self.assert_untouched()

    def test_cli_never_echoes_binding_or_private_input(self):
        for value, ok in [
            (m.encode(self.data), True),
            (b'{"schema":1,"schema":1}', False),
            (b"x" * 65537, False),
        ]:
            out = io.StringIO()
            with (
                patch.object(sys, "stdin", NS(buffer=io.BytesIO(value))),
                patch.object(sys, "stdout", out),
            ):
                rc = owner_policy.command(self.cfg, "preview", str(self.link))
            self.assertEqual(rc, int(not ok))
            self.assertIs(json.loads(out.getvalue())["ok"], ok)
            for private in (self.owner, str(self.link), self.binding["key"]):
                self.assertNotIn(private, out.getvalue())
        self.assert_untouched()
