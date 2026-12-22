"""Isolated price maintenance. No production service, account or price request."""

from contextlib import nullcontext
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from cpa_deck import maintenance_window, managed, schedules
from cpa_deck.managed import (
    daily,
    maintenance as m,
    price_jobs as jobs,
    first_install as first,
    settings,
)
from tests.managed_support import config_text


class PriceJobs(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cfg = NS(
            site=NS(
                timezone="Etc/UTC",
                maintenance_window="",
                maintenance_times={},
                price_time="02:35:00",
                price_unit="example-prices",
                price_source="https://example.com/rates",
            ),
            paths=NS(jobs=str(self.root)),
            source="/etc/example/managed.toml",
            features=NS(prices=True, maintenance=True, scheduled_updates=True),
        )
        self.rows = [("spruce", 8301), ("ocean", 8302)]
        self.pools = [r[0] for r in self.rows]
        self.timer = self.cfg.site.price_unit + ".timer"
        self.now = self.enterContext(patch.object(jobs.time, "time", return_value=1800000000))
        self.enterContext(patch.object(jobs, "targets", side_effect=lambda: list(self.rows)))
        self.enterContext(
            patch.object(
                managed, "lifecycle", NS(idle=Mock(), Conflict=BlockingIOError), create=True
            )
        )
        self.actor = self.enterContext(
            patch.object(m, "allowed", side_effect=lambda actor: actor == "owner")
        )
        self.idle = self.enterContext(patch.object(daily, "exclusive", return_value=nullcontext()))
        self.clock = self.enterContext(
            patch.object(
                schedules,
                "calendars",
                return_value={self.timer: ("02:35:00", "Etc/UTC", 1800000300, True)},
            )
        )
        self.commands = self.enterContext(patch.object(schedules, "run", side_effect=self.system))
        self.last = None
        self.write_journal = m.record
        self.enterContext(patch.object(m, "record", side_effect=self.record))
        self.enterContext(patch.object(m, "last", side_effect=lambda _: self.last))
        self.enterContext(patch.object(jobs, "trusted"))
        self.enterContext(patch.object(schedules, "trusted"))
        self.worker = self.enterContext(patch.object(jobs, "native", side_effect=self.refresh))
        self.state = jobs.state_file(self.cfg)
        self.edits = {}
        self.fail = False

    def record(self, cfg, job, status, reason=""):
        self.last = dict(job, status=status, reason=reason)

    def system(self, tool, *args):
        if tool == "systemctl":
            return "Id=example-prices.service\nLoadState=loaded\nType=oneshot\nTriggeredBy=example-prices.timer\n"
        self.assertEqual(tool, "busctl")
        command = [
            sys.executable,
            "-I",
            "-B",
            "-m",
            "cpa_deck.managed",
            "--config",
            self.cfg.source,
            "price-daily",
        ]
        return json.dumps(
            dict(
                type="a(sasbttttuii)", data=[[sys.executable, command, False, 0, 0, 0, 0, 0, 0, 0]]
            )
        )

    def refresh(self, rows, authorize, on_row):
        pools = []
        for slug, _ in rows:
            authorize()
            stamp = datetime.fromtimestamp(self.now.return_value, timezone.utc).isoformat()
            sync = dict(
                advertisedModels=2,
                usdOverridesUpdated=0,
                unpricedModels=[],
                nonUsdModels=[],
                status="passed",
            )
            row = dict(
                pool=slug,
                after={"model_count": 900, "fetched_at": stamp},
                status="passed",
                refreshStatus="passed",
                priceSync=sync,
            )
            self.edits.get(slug, lambda row: None)(row)
            on_row(row)
            pools.append(row)
        return dict(scope=jobs.REPORT, pools=pools, status="incomplete" if self.fail else "passed")

    def view(self):
        return jobs.view(self.cfg, self.pools)

    def act(self, action, **kw):
        row = self.view()
        job = dict(
            actor="owner",
            id="a" * 32,
            component="prices",
            scope="all",
            action=action,
            expected=row.get("expected", ""),
        )
        jobs.execute(self.cfg, {**job, **kw})

    def test_unbound_status_only_and_no_duplicate_service(self):
        self.cfg.site.price_time = ""
        self.assertFalse(jobs.enabled(self.cfg))
        self.assertFalse(self.view()["actions"])
        with self.assertRaises(m.Rejected):
            self.act("enable_prices", expected="")
        self.commands.assert_not_called()
        self.worker.assert_not_called()

    def test_no_upgrade_needed_and_once_per_day(self):
        self.assertEqual(jobs.scheduled(self.cfg), 0)
        self.worker.assert_not_called()
        self.act("enable_prices")
        self.assertEqual(self.view()["nextAt"], 1800000300)
        self.assertEqual(self.view()["enabledAt"], self.now.return_value)
        self.assertEqual(jobs.scheduled(self.cfg), 0)
        self.assertEqual(jobs.scheduled(self.cfg), 0)
        self.worker.assert_called_once()
        self.assertTrue(self.view()["automatic"])
        self.assertEqual(self.last["status"], "succeeded")
        self.assertTrue(self.view()["last"]["scheduled"])
        self.assertEqual(self.view()["last"]["startedAt"], self.now.return_value)
        self.assertEqual([p["covered"] for p in self.view()["pools"]], [2, 2])
        self.now.return_value += 86400
        self.assertEqual(jobs.scheduled(self.cfg), 0)
        self.assertEqual(self.worker.call_count, 2)
        self.act("disable_prices")
        self.assertFalse(self.view()["automatic"])

    def test_manual_confirm_scope_role_and_late_recheck(self):
        body = dict(
            action="refresh",
            scope="all",
            component="prices",
            phase="preview",
            expected=self.view()["expected"],
        )

        def submit(payload, allowed=True):
            return m.api(self.cfg, self.pools, "owner", payload, lambda: allowed)

        with self.assertRaisesRegex(m.Rejected, "forbidden"):
            submit(body, False)
        for extra in (
            dict(scope="ocean"),
            dict(port=8302),
            dict(action="upgrade"),
            dict(url="example"),
        ):
            with self.assertRaisesRegex(m.Rejected, "invalid"):
                submit({**body, **extra})
        draft = submit(body)[1]
        self.worker.assert_not_called()
        apply = dict(body, phase="apply", ticket=draft["ticket"])
        with patch.object(m, "submit") as queue:
            self.assertEqual(submit(apply)[0], 202)
            job = queue.call_args.args[1]
            self.actor.side_effect = None
            self.actor.return_value = False
            with self.assertRaisesRegex(m.Rejected, "forbidden"):
                m.execute(self.cfg, job)
            self.actor.return_value = True
            self.rows[0] = ("spruce", 8601)
            with self.assertRaisesRegex(m.Rejected, "changed"):
                m.execute(self.cfg, job)
            self.rows[0] = ("spruce", 8301)
            m.execute(self.cfg, job)
            self.record(self.cfg, job, "succeeded")
            self.assertEqual(submit(apply)[0], 200)
            queue.assert_called_once()
            self.worker.assert_called_once()

    def test_legacy_price_receipt_uses_only_the_matching_timer_job(self):
        self.now.return_value = int(datetime(2026, 1, 3, 2, 35, tzinfo=timezone.utc).timestamp())
        self.act("enable_prices")
        self.assertEqual(jobs.scheduled(self.cfg), 0)
        schedule = dict(window="02:00-04:00", timezone="Etc/UTC")
        job = self.last
        stored = jobs.read(self.state)
        del stored["last"]["scheduled"]
        jobs.persist(self.cfg, stored)
        baseline = self.state.read_bytes()

        def report():
            return maintenance_window.summary([self.view()], schedule, self.now.return_value + 5400)

        self.assertEqual(report()["unconfirmed"], 1)
        self.assertEqual(report()["missing"], ["prices"])
        with patch.object(m, "trusted"):
            self.write_journal(self.cfg, job, "succeeded")
            self.write_journal(self.cfg, dict(job, id="b" * 32, scheduled=False), "succeeded")
            self.assertEqual(report()["completed"], 1)
            self.assertTrue(self.view()["last"]["scheduled"])
            self.assertNotIn("actor", self.view()["last"])
            for changes in (
                dict(scheduled=False),
                dict(scheduled=1),
                dict(component="keeper"),
                dict(action="check"),
                dict(scope="spruce"),
                dict(created=self.now.return_value + 1),
                dict(status="failed"),
                dict(reason="window"),
                dict(id="c" * 32),
            ):
                with (
                    self.subTest(changes),
                    patch.object(m, "journal_entry", return_value={**job, **changes}),
                ):
                    self.assertEqual(report()["unconfirmed"], 1)
            with patch.object(
                m, "journal_entry", side_effect=jobs.sqlite3.OperationalError("busy")
            ):
                self.assertEqual(report()["unconfirmed"], 1)
            self.assertEqual(self.state.read_bytes(), baseline)
            self.now.return_value += 60
            self.act("refresh")
            with patch.object(m, "journal_entry", side_effect=AssertionError):
                self.assertFalse(self.view()["last"]["scheduled"])
                self.assertEqual(report()["completed"], 1)
        self.assertEqual(self.worker.call_count, 2)

    def test_manual_refresh_keeps_only_previous_automatic_timing_and_outcome(self):
        self.act("enable_prices")
        self.assertEqual(jobs.scheduled(self.cfg), 0)
        prior = self.view()["last"]
        timing = {key: prior[key] for key in ("scheduled", "startedAt", "updated", "status")}
        for _ in range(2):
            self.now.return_value += 30
            self.act("refresh")
            view = self.view()
            self.assertFalse(view["last"]["scheduled"])
            self.assertEqual(view["lastScheduled"], timing)
            self.assertEqual(jobs.scheduled(self.cfg), 0)
            self.assertEqual(self.view()["lastScheduled"], timing)
        self.now.return_value += 86400
        self.assertEqual(jobs.scheduled(self.cfg), 0)
        self.assertNotIn("lastScheduled", self.view())

    def test_successful_manual_refresh_does_not_turn_a_busy_timer_into_success(self):
        self.act("enable_prices")
        with patch.object(jobs.daily, "dispatch", side_effect=m.Rejected("busy")):
            self.assertEqual(jobs.scheduled(self.cfg), 75)
        missed = self.view()["last"]
        self.now.return_value += 60
        self.act("refresh")
        view = self.view()
        self.assertEqual(view["last"]["status"], "succeeded")
        self.assertEqual(
            view["lastScheduled"],
            dict(scheduled=True, startedAt=0, updated=missed["updated"], status="skipped"),
        )
        self.worker.assert_called_once()

    def test_manual_success_suppresses_same_day_timer_and_stale_token(self):
        self.act("enable_prices")
        old = self.view()["expected"]
        self.act("refresh")
        self.assertFalse(self.view()["last"]["scheduled"])
        with self.assertRaisesRegex(m.Rejected, "changed"):
            self.act("refresh", expected=old)
        self.assertEqual(jobs.scheduled(self.cfg), 0)
        self.worker.assert_called_once()

    def test_timer_reports_manual_dedup_without_replacing_its_receipt(self):
        midnight = 21000 * 86400
        self.now.return_value = midnight + 3600
        self.cfg.site.maintenance_window = "02:00-04:00"
        self.act("enable_prices")
        self.now.return_value = midnight + 7800
        self.act("refresh")
        original = self.view()["last"]
        schedule = dict(window=self.cfg.site.maintenance_window, timezone="Etc/UTC")

        def report():
            return maintenance_window.summary([self.view()], schedule, midnight + 14401)

        self.assertEqual(report()["unconfirmed"], 1)
        self.now.return_value = midnight + 9300
        self.assertEqual(jobs.scheduled(self.cfg), 0)
        self.assertEqual(self.view()["last"], original)
        self.assertEqual(self.view()["lastScheduled"]["reason"], "manual")
        summary = report()
        self.assertEqual(
            (summary["completed"], summary["skipped"], summary["unconfirmed"]), (0, 1, 0)
        )
        saved = self.state.read_bytes()
        self.now.return_value += 1
        self.assertEqual(jobs.scheduled(self.cfg), 0)
        self.assertEqual(self.state.read_bytes(), saved)
        self.worker.assert_called_once()

    def test_midnight_during_timer_preflight_cannot_claim_tomorrow(self):
        self.cfg.site.maintenance_window = "23:00-01:00"
        self.cfg.site.price_time = "23:59:59"
        midnight = 21000 * 86400
        self.now.return_value = midnight - 3600
        self.clock.return_value = {self.timer: ("23:59:59", "Etc/UTC", midnight + 86399, True)}
        self.act("enable_prices")
        self.now.return_value = midnight - 1

        def slow_read(*args):
            self.now.return_value += 2
            return self.clock.return_value

        self.clock.side_effect = slow_read
        self.assertEqual(jobs.scheduled(self.cfg), 0)
        self.clock.side_effect = None
        self.worker.assert_not_called()
        self.assertNotIn("claimedAt", jobs.read(self.state))
        self.assertTrue(self.view()["automatic"])
        self.assertEqual(self.view()["last"]["reason"], "day_changed")
        self.assertEqual(self.view()["last"]["status"], "skipped")
        self.now.return_value = midnight + 86399
        self.assertEqual(jobs.scheduled(self.cfg), 0)
        self.assertEqual(jobs.scheduled(self.cfg), 0)
        self.worker.assert_called_once()
        self.assertEqual(self.view()["last"]["status"], "succeeded")

    def test_midnight_during_lock_wait_is_a_skip_not_a_failed_refresh(self):
        self.act("enable_prices")
        self.now.return_value = 21000 * 86400 - 1
        self.idle.side_effect = [m.Rejected("busy"), nullcontext()]
        with patch.object(
            jobs.time,
            "sleep",
            side_effect=lambda seconds: setattr(
                self.now, "return_value", self.now.return_value + seconds
            ),
        ):
            self.assertEqual(jobs.scheduled(self.cfg), 0)
        latest = self.view()["last"]
        self.assertEqual((latest["status"], latest["reason"]), ("skipped", "day_changed"))
        self.assertNotIn("claimedAt", jobs.read(self.state))
        self.worker.assert_not_called()

    def test_wait_checks_new_clock_and_revocation_before_refresh(self):
        self.act("enable_prices")
        for event in ("edit", "revoke"):
            self.idle.side_effect = [m.Rejected("busy"), nullcontext()]

            def change(_):
                if event == "edit":
                    self.cfg.site.price_time = "03:05:00"
                else:
                    jobs.persist(self.cfg, dict(jobs.read(self.state), grant=None))

            with patch.object(jobs.time, "sleep", side_effect=change):
                self.assertEqual(jobs.scheduled(self.cfg), 1 if event == "edit" else 0)
            self.cfg.site.price_time = "02:35:00"
            self.worker.assert_not_called()
            self.assertNotIn("claimedAt", jobs.read(self.state))

    def test_price_wait_finds_existing_claim_and_never_retries_remote_call(self):
        self.act("enable_prices")
        self.worker.side_effect = m.Rejected("busy")
        self.idle.side_effect = [m.Rejected("busy"), nullcontext(), nullcontext()]
        with patch.object(jobs.time, "sleep") as pause:
            self.assertEqual(jobs.scheduled(self.cfg), 1)
            self.assertEqual(jobs.scheduled(self.cfg), 0)
            pause.assert_called_once_with(5)
        self.worker.assert_called_once()
        self.assertEqual(self.view()["last"]["status"], "failed")

    def test_busy_keeps_previous_catalog_and_shows_the_missed_run_until_success(self):
        self.act("enable_prices")
        self.assertEqual(jobs.scheduled(self.cfg), 0)
        last = self.view()["pools"][0]["refreshedAt"]
        state = self.state.read_bytes()
        self.idle.side_effect = m.Rejected("busy")
        self.now.return_value += 86400
        self.enterContext(
            patch.object(jobs.time, "monotonic", side_effect=lambda: self.now.return_value)
        )

        def delay(dt):
            self.now.return_value += dt

        with patch.object(jobs.time, "sleep", side_effect=delay):
            self.assertEqual(jobs.scheduled(self.cfg), 75)
            self.assertEqual(self.now.return_value - last, 86450)
            self.assertEqual(self.state.read_bytes(), state)
            item = self.view()
            self.assertEqual(item["last"]["status"], "skipped")
            self.assertEqual(item["pools"][0]["refreshedAt"], last)
            self.assertFalse(item["pools"][0]["stale"])
            self.now.return_value += 86400
            self.assertEqual(jobs.scheduled(self.cfg), 75)
            self.assertTrue(self.view()["pools"][0]["stale"])
            self.worker.assert_called_once()
        self.idle.side_effect = None
        self.now.return_value += 60
        self.assertEqual(jobs.scheduled(self.cfg), 0)
        self.assertEqual(self.view()["last"]["status"], "succeeded")
        self.assertFalse(self.view()["pools"][0]["stale"])

    def test_missed_first_catalog_does_not_remain_fresh_forever(self):
        self.act("enable_prices")
        self.assertFalse(self.view()["pools"][0]["stale"])
        self.now.return_value += jobs.STALE + 1
        item = self.view()
        self.assertTrue(item["pools"][0]["stale"])
        self.assertIsNone(item["pools"][0]["refreshedAt"])
        self.assertEqual(jobs.scheduled(self.cfg), 0)
        self.now.return_value += 60
        self.idle.side_effect = m.Rejected("busy")
        with patch.object(jobs.time, "sleep"):
            self.assertEqual(jobs.scheduled(self.cfg), 75)
        self.assertEqual(self.view()["last"]["status"], "succeeded")

    def test_no_active_price_lock_reentry_when_busy(self):
        self.act("enable_prices")
        original = self.state.read_bytes()
        self.idle.side_effect = m.Rejected("busy")
        with patch.object(jobs.time, "sleep") as sleep:
            self.assertEqual(jobs.scheduled(self.cfg), 75)
        self.assertEqual(sleep.call_count, 3)
        self.assertAlmostEqual(sum(c.args[0] for c in sleep.call_args_list), 50, places=1)
        self.assertEqual(self.state.read_bytes(), original)
        self.worker.assert_not_called()
        self.assertEqual(self.view()["last"]["reason"], "busy")

    def test_external_schedule_never_invents_a_coverage_denominator(self):
        row = dict(
            status="passed",
            after={"fetched_at": "2027-01-15T08:00:00Z", "model_count": 300},
            priceSync=dict(status="passed", unpricedModels=[], usdOverridesUpdated=0),
        )
        now = self.now.return_value
        self.assertFalse(jobs.report(row, now)["ok"])
        self.cfg.site.price_time = ""
        data = jobs.view(self.cfg, self.pools, {"spruce": jobs.report(row, now, managed=False)})
        self.assertTrue(data["external"])
        self.assertFalse(data["actions"])
        pool = data["pools"][0]
        self.assertTrue(pool["ok"])
        self.assertIsNone(pool["covered"])
        self.assertIsNone(pool["available"])
        row["priceSync"].update(unpricedModels=["new"])
        self.assertFalse(jobs.report(row, now, managed=False)["ok"])

    def test_protected_pending_is_informational_without_model_names_or_fake_counts(self):
        self.edits["spruce"] = lambda row: row["priceSync"].update(
            status="protected_pending", unpricedProtected=True, unpricedModels=["test-model"]
        )
        self.act("enable_prices")
        self.assertEqual(jobs.scheduled(self.cfg), 0)
        data = self.view()
        self.assertNotIn("test-model", json.dumps(data))
        self.assertNotIn("owner", json.dumps(data))
        row = data["pools"][0]
        self.assertEqual((row["covered"], row["available"], row["pending"]), (1, 2, 1))
        self.assertTrue(row["ok"])
        self.assertFalse(row["reason"])
        self.now.return_value += 28 * 3600
        self.assertTrue(self.view()["pools"][0]["stale"])

    def test_same_age_and_real_per_pool_sample_in_both_admin_views(self):
        self.act("enable_prices")
        self.assertEqual(jobs.results(self.cfg, self.pools)["spruce"]["attempt"], "waiting")
        first = self.now.return_value
        self.edits["ocean"] = lambda _: setattr(self.now, "return_value", first + 15)
        self.assertEqual(jobs.scheduled(self.cfg), 0)
        for age, expired in [(7200, False), (jobs.STALE, False), (jobs.STALE + 1, True)]:
            self.now.return_value = first + age
            results = jobs.results(self.cfg)
            for pool in self.view()["pools"]:
                row = results[pool["scope"]]
                self.assertEqual(row["stale"], pool["stale"])
                self.assertEqual(row["source"], "scheduled")
                self.assertEqual(row["attempt"], "passed")
                self.assertEqual(row["checkedAt"], row["sampledAt"])
                self.assertNotIn("run", row)
            self.assertEqual(results["spruce"]["stale"], expired)
            self.assertEqual(results["spruce"]["sampledAt"], first)
            self.assertEqual(results["ocean"]["sampledAt"], first + 15)
        self.worker.assert_called_once()

    def test_both_views_ignore_a_previous_pool_with_the_same_slug(self):
        self.act("enable_prices")
        self.assertEqual(jobs.scheduled(self.cfg), 0)
        first = self.now.return_value
        self.now.return_value += 30
        starts = {"spruce": first + 1, "ocean": first - 1}
        health = jobs.results(self.cfg, self.pools, starts=starts)
        summary = {p["scope"]: p for p in jobs.view(self.cfg, self.pools, starts=starts)["pools"]}
        for rows in (health, summary):
            self.assertFalse(rows["spruce"]["ok"])
            self.assertIsNone(rows["spruce"]["refreshedAt"])
            self.assertIsNone(rows["spruce"]["covered"])
            self.assertTrue(rows["ocean"]["ok"])
        prior = dict(ok=False, checkedAt=first + 10, refreshedAt=first)
        failed = jobs.current_receipt(prior, first + 1)
        self.assertIsNone(failed["refreshedAt"])
        self.assertEqual(failed["checkedAt"], first + 10)
        self.assertEqual(prior["refreshedAt"], first)

    def test_skip_or_interruption_cannot_renew_or_impersonate_pool_readback(self):
        self.act("enable_prices")
        self.assertEqual(jobs.scheduled(self.cfg), 0)
        first = self.now.return_value
        self.now.return_value += 29 * 3600
        with patch.object(daily, "dispatch", side_effect=m.Rejected("busy")):
            self.assertEqual(jobs.scheduled(self.cfg), 75)
        previous = jobs.results(self.cfg)["spruce"]
        self.assertTrue(previous["stale"])
        self.assertEqual((previous["attempt"], previous["sampledAt"]), ("skipped", first))
        self.now.return_value += 10

        def stop(rows, authorize, on_row):
            self.refresh(rows[:1], authorize, on_row)
            raise m.Rejected("changed")

        self.worker.side_effect = stop
        self.assertEqual(jobs.scheduled(self.cfg), 1)
        rows = jobs.results(self.cfg)
        self.assertEqual(rows["spruce"]["attempt"], "passed")
        self.assertFalse(rows["spruce"]["stale"])
        self.assertEqual(rows["ocean"]["attempt"], "unchecked")
        self.assertTrue(rows["ocean"]["stale"])

    def test_partial_failure_previous_stamp_guard_currency_then_recovery(self):
        self.act("enable_prices")
        self.assertEqual(jobs.scheduled(self.cfg), 0)
        last = self.now.return_value
        for overrides, reason in [
            (
                {
                    "status": "protected_pending",
                    "unpricedModels": ["pending"],
                    "unpricedProtected": False,
                },
                "protection",
            ),
            ({"nonUsdModels": ["sample"]}, "currency"),
            ({"advertisedModels": None}, "price_failed"),
            ({"usdOverridesUpdated": None}, "price_failed"),
        ]:
            self.edits["spruce"] = lambda row: row["priceSync"].update(overrides)
            self.now.return_value += 86400
            self.assertEqual(jobs.scheduled(self.cfg), 1)
            a, b = self.view()["pools"]
            self.assertEqual(
                (a["ok"], a["reason"], a["refreshedAt"], a["covered"]), (False, reason, last, None)
            )
            self.assertTrue(b["ok"])
            self.assertEqual(b["refreshedAt"], self.now.return_value)
        self.edits.clear()
        self.now.return_value += 86400
        self.assertEqual(jobs.scheduled(self.cfg), 0)
        self.assertTrue(self.view()["pools"][0]["ok"])

    def test_existing_timer_must_really_run_the_fixed_command(self):
        self.act("enable_prices")
        for before, after in [
            ("price-daily", "prices"),
            ("example-prices.timer", "old.timer example-prices.timer"),
            ("oneshot", "simple"),
            ("price-daily", "maintenance-daily"),
        ]:
            self.commands.side_effect = lambda *a: self.system(*a).replace(before, after)
            item = self.view()
            self.assertEqual(item["actions"], ["disable_prices"])
            self.assertFalse(item["bound"])
            self.assertEqual(jobs.scheduled(self.cfg), 1)
        self.act("disable_prices")
        self.worker.assert_not_called()

    def test_interrupted_second_pool_preserves_first_and_revokes_changed_grant(self):
        self.act("enable_prices")

        def stop(rows, authorize, on_row):
            self.refresh(rows[:1], authorize, on_row)
            raise m.Rejected("forbidden")

        self.worker.side_effect = stop
        self.assertEqual(jobs.scheduled(self.cfg), 1)
        item = self.view()
        self.assertTrue(item["pools"][0]["ok"])
        self.assertFalse(item["pools"][1]["checkedAt"])
        self.assertEqual(item["last"]["completed"], 1)
        self.assertEqual(item["last"]["reason"], "forbidden")
        self.assertFalse(item["automatic"])

    def test_grant_does_not_cover_new_targets(self):
        self.act("enable_prices")
        self.rows.append(("ash", 8303))
        self.assertEqual(jobs.scheduled(self.cfg), 1)
        self.assertFalse(jobs.enabled(self.cfg))
        self.worker.assert_not_called()

    def test_old_grant_window_and_timeout_never_retry_today(self):
        self.act("enable_prices")
        self.cfg.site.maintenance_window = "01:00-03:00"
        self.assertEqual(jobs.scheduled(self.cfg), 0)
        self.assertEqual(self.last["reason"], "window")
        self.worker.assert_not_called()
        self.now.return_value += 86400
        self.cfg.site.maintenance_window = ""
        self.worker.side_effect = m.Rejected("timeout")
        self.assertEqual(jobs.scheduled(self.cfg), 1)
        self.assertEqual(self.last["reason"], "timeout")
        self.assertEqual(jobs.scheduled(self.cfg), 0)
        self.worker.assert_called_once()

    def test_units_generated_only_when_selected(self):
        cfg = settings.parse(config_text().encode(), "example")
        args = cfg.site, "api.example.com", "192.0.2.1", True
        body, selected = first.managed(*args, options={"maintenance"}, price_time="02:55:00")
        self.assertTrue(selected.features.prices)
        self.assertIn(first.PRICE_TIMER, first.timer_names(selected))
        site = selected.site
        units = daily.units(
            "/bin/python",
            "/etc/example/managed.toml",
            times=site.maintenance_times,
            price_time=site.price_time,
            price_unit=site.price_unit,
        )
        self.assertEqual(len(units), 8)
        self.assertIn(" price-daily", units["cpa-deck-prices.service"])
        self.assertIn("Persistent=false", units[first.PRICE_TIMER])
        self.assertIn('price_source = "https://models.dev/catalog.json"', body)
        for invalid in ("00:54:00", "03:30:00", "02:55:30", ""):
            if not invalid:
                _, before = first.managed(*args, options={"maintenance"})
                self.assertNotIn(first.PRICE_TIMER, first.timer_names(before))
                continue
            with self.assertRaises(ValueError):
                first.managed(*args, options={"maintenance"}, price_time=invalid)
