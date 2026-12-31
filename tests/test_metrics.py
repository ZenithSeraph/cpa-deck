from contextlib import closing
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from email.message import Message
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from cpa_deck.config import Pool
from cpa_deck.ledger import _epoch_ns, read_usage
from cpa_deck.pool_display import pool_status
from cpa_deck.metrics import Keeper, ledger, management_usage, publication, quotas
from cpa_deck.native import scope, key_id
from cpa_deck.state import Problem


NOW = datetime(2026, 3, 1, 12, tzinfo=timezone.utc)
STAMP = int(NOW.timestamp())
HOUR = 3600 * 10**9


class LedgerTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "ledger.db"
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.db.execute("""CREATE TABLE request_events(
          at INTEGER, scope TEXT, billing_model TEXT, upstream_model TEXT, failed INTEGER,
          total_cost REAL, currency TEXT, accounting_quality TEXT, price_source TEXT,
          uncached_input_tokens INTEGER, cache_read_tokens INTEGER, cache_write_tokens INTEGER,
          billed_output_tokens INTEGER)""")
        self.pool = Pool(
            "spruce",
            "private-pool",
            8317,
            "",
            ledger=self.path,
            public_slug="demo",
            public_name="Demo",
            public_models=("example-lite",),
            public_ranking=True,
            history_start="2026-02-28T12:00:00Z",
            retention_days=7,
        )

    def add(
        self,
        key,
        ago,
        amount=1,
        model="example-lite",
        fail=0,
        tokens=10,
        quality="complete",
        currency="USD",
        price="custom",
    ):
        self.db.execute(
            "INSERT INTO request_events VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                _epoch_ns(NOW) - ago,
                scope(key),
                model,
                "private-fallback",
                fail,
                amount,
                currency,
                quality,
                price,
                tokens,
                0,
                0,
                0,
            ),
        )
        self.db.commit()

    def read(self, *keys):
        return ledger(self.pool, keys, NOW)

    def test_unscoped_activity_is_not_a_client_or_history_group(self):
        self.add("one", 1)
        self.add("revoked", 27 * HOUR)
        before = self.db.execute("SELECT count(*) FROM request_events").fetchone()[0]
        invalid = (None, "", " ", "\t\r\n", "\u00a0", "\u3000")
        for index, value in enumerate(invalid):
            self.add("unassigned", 2, model=f"unassigned-{index}", amount=99, tokens=100)
            self.db.execute(
                "UPDATE request_events SET scope=? WHERE scope=?", (value, scope("unassigned"))
            )
            self.db.commit()
        with patch("cpa_deck.ledger.MAX_GROUPS", 2):
            data = self.read("one")
        self.assertTrue(data["available"])
        self.assertEqual(data["diagnostics"]["groups"], 2)
        self.assertEqual(len(data["historicalKeys"]), 1)
        self.assertEqual(set(data["modelStats"]), {"example-lite"})
        for view in (
            management_usage(data, {}),
            publication(self.pool, data, {}, STAMP, {})["stacks"][0]["usageSummary"],
        ):
            for hours, n in ((24, 1), (72, 2)):
                usage = view[f"usage{hours}h"]
                self.assertEqual(usage["requests"], n)
                self.assertEqual(usage["totalTokens"], 10 * n)
                self.assertEqual(usage["money"]["amountUsd"], n)
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM request_events").fetchone()[0],
            before + len(invalid),
        )

    def test_totals_only_match_detailed_windows_and_validate_unmapped_rows(self):
        self.add("one", HOUR, amount=0)
        self.add("one", 24 * HOUR, model="other", amount=0.20001)
        self.add("one", 72 * HOUR, model="older", amount=None, fail=1)
        self.add("one", 72 * HOUR + 1, amount=100)
        self.add("two", 26 * HOUR, amount=None)
        self.add("retired", HOUR, amount=1)
        scopes = {scope(key): key_id(key) for key in ("one", "two", "idle")}
        cutoffs = {h: NOW - timedelta(hours=h) for h in (24, 72)}

        def totals():
            return read_usage(self.path, scopes, cutoffs, now=NOW, include_models=False)

        detailed = read_usage(self.path, scopes, cutoffs, now=NOW)
        reduced = totals()
        self.assertTrue(reduced["available"])
        self.assertEqual(len(detailed["modelStats"]), 3)
        self.assertEqual(reduced["modelStats"], {})
        for field in ("stats", "coverage", "historicalKeys"):
            self.assertEqual(detailed[field], reduced[field])
        self.assertEqual(reduced["diagnostics"]["groups"], 5)
        self.assertEqual(reduced["stats"][key_id("one")]["requests_24h"], 2)
        self.assertEqual(reduced["stats"][key_id("one")]["requests_72h"], 3)
        self.assertFalse(reduced["stats"][key_id("two")]["money_72h"]["available"])
        with patch("cpa_deck.ledger.MAX_GROUPS", 4):
            self.assertEqual(totals()["diagnostics"]["reason"], "group-limit")
        self.add("retired", HOUR, tokens=-1)
        bad = totals()
        self.assertFalse(bad["available"])
        self.assertEqual(bad["stats"], {})
        self.assertEqual(bad["diagnostics"]["reason"], "invalid-ledger")

    def test_one_model_totals_do_not_alias_the_model_or_its_money(self):
        self.add("one", 26 * HOUR, amount=None)
        response = self.read("one")
        per_model = response["modelStats"]["example-lite"][key_id("one")]
        total = response["stats"][key_id("one")]
        self.assertEqual(total, per_model)
        self.assertIsNot(total, per_model)
        for period in ("money_24h", "money_72h"):
            self.assertIsNot(total[period], per_model[period])
        self.assertEqual(total["money_24h"]["amountUsd"], 0)
        self.assertIsNone(total["money_72h"]["amountUsd"])

    def test_exact_windows_and_coverage(self):
        for ago in (0, 1, 24 * HOUR, 24 * HOUR + 1, 72 * HOUR, 72 * HOUR + 1, -1):
            self.add("key", ago, 0.1, fail=int(ago == 1))
        raw = self.path.read_bytes()
        stats = self.read("key")
        self.assertTrue(stats["available"])
        self.assertEqual(raw, self.path.read_bytes())
        result = management_usage(stats, {})
        self.assertTrue(result["billingCoverage"]["fullWindow24h"])
        self.assertFalse(result["billingCoverage"]["fullWindow72h"])
        for h, count in ((24, 2), (72, 4)):
            window = result[f"usage{h}h"]
            self.assertEqual(window["requests"], count)
            self.assertEqual(window["failures"], 1)
            self.assertEqual(window["totalTokens"], count * 10)
            self.assertEqual(window["money"]["amountUsd"], count * 0.1)
            self.assertTrue(window["money"]["complete"])

    def test_money_projection_preserves_precision_limits_and_private_fields(self):
        from decimal import Decimal
        from math import inf, nan, nextafter
        from cpa_deck import ledger as billing
        from cpa_deck.managed import money_usage as money

        template = billing.known()
        for amount in (
            0,
            0.1,
            -0.0,
            nextafter(1e30, 0),
            1e30,
            "1e30",
            Decimal("0.123456789123456789"),
        ):
            data = dict(template, amountUsd=amount, internal="private")
            self.assertEqual(money.project(data), dict(template, amountUsd=float(amount)))
            self.assertEqual(data["internal"], "private")
        for invalid in (
            None,
            False,
            True,
            -1,
            -0.1,
            nan,
            inf,
            nextafter(1e30, inf),
            10**30 + 1,
            "NaN",
            "?",
            {},
            [],
        ):
            self.assertEqual(money.project(dict(template, amountUsd=invalid)), billing.unknown(0))
        self.assertEqual(
            money.project(dict(template, excludedRequests=1)), billing.known(excluded=1)
        )
        self.assertEqual(
            money.project(dict(template, unpricedRequests=True)), billing.known(unpriced=None)
        )
        self.assertEqual(money.project(dict(template, currency="GBP")), billing.unknown(0))
        self.assertEqual(money.project(dict(template, basis="other")), money.unknown(0))

    def test_money_totals_keep_estimates_separate_and_do_not_round_each_addition(self):
        from cpa_deck import ledger as billing
        from cpa_deck.managed import money_usage as money

        self.assertEqual(
            money.aggregate([billing.known(0.1), billing.known(0.2)]), billing.known(0.3)
        )
        self.assertEqual(
            money.aggregate([billing.known(0), billing.unknown(2)]), billing.known(0, 2)
        )
        self.assertEqual(money.aggregate([money.known(0), money.unknown(2)]), money.unknown(2))
        self.assertEqual(money.aggregate([money.known(1), billing.known(1)]), money.unknown())
        self.assertEqual(money.aggregate([billing.known(1e30)] * 2), billing.unknown(0))
        self.assertEqual(
            money.aggregate([billing.known(2), billing.unknown()]), billing.known(2, None)
        )

    def test_partial_missing_and_zero_amounts(self):
        self.add("missing", 1, 5, currency="EUR")
        self.add("missing", 25 * HOUR, 2, model="private-model")
        self.add("zero", 2, 0, tokens=0, quality="")
        self.add("multiplier", 3, 4, price="builtin:x2.5")
        data = self.read("missing", "zero", "multiplier")
        sm = data["stats"][key_id("missing")]
        self.assertIsNone(sm["money_24h"]["amountUsd"])
        self.assertEqual(sm["money_72h"]["amountUsd"], 2)
        self.assertFalse(sm["money_72h"]["complete"])
        self.assertTrue(data["stats"][key_id("zero")]["money_24h"]["complete"])
        self.assertTrue(data["stats"][key_id("multiplier")]["money_24h"]["complete"])
        total = management_usage(data, {})["usage24h"]
        self.assertEqual(total["money"]["unpricedRequests"], 1)
        self.assertEqual(total["money"]["amountUsd"], 4)

    def test_model_rollup_ignores_unrelated_source_columns(self):
        self.add("key", 1, amount=5, model="one")
        self.add("key", 2, amount=7, model="one")
        self.add("key", 3, amount=11, model="two")
        self.db.execute("ALTER TABLE request_events ADD COLUMN model TEXT")
        self.db.execute(
            "UPDATE request_events SET model=CASE WHEN total_cost=5 THEN 'a' ELSE 'b' END"
        )
        self.db.commit()
        data = self.read("key")
        kid = key_id("key")
        self.assertEqual(data["stats"][kid]["requests_24h"], 3)
        self.assertEqual(set(data["modelStats"]), {"one", "two"})
        self.assertEqual(data["modelStats"]["one"][kid]["money_24h"]["amountUsd"], 12)
        self.assertEqual(data["modelStats"]["two"][kid]["money_24h"]["amountUsd"], 11)

    def test_recognized_price_sources_are_consistent_across_profiles(self):
        from cpa_deck.managed import billing_usage

        for source in ("reference", "builtin", "custom"):
            self.add("key", 1, price=source)
            self.add("key", 1, price=source + ":x2.5")
        for source in ("builtin:x7", "reference:x2.50", "other"):
            self.add("key", 1, price=source, amount=3)
        result = self.read("key")
        kid = key_id("key")
        money = result["stats"][kid]["money_24h"]
        self.assertFalse(money["complete"])
        self.assertEqual(money["unpricedRequests"], 3)
        self.assertEqual(money["amountUsd"], 15)
        with patch("cpa_deck.metrics.read_usage", billing_usage.read_usage):
            managed = self.read("key")
        for name in ("stats", "modelStats", "coverage", "historicalKeys"):
            self.assertEqual(result[name], managed[name])

    def test_invalid_schema_or_record_is_not_a_zero(self):
        self.add("key", 1, tokens=-2)
        self.assertFalse(self.read("key")["available"])
        self.db.execute("DROP TABLE request_events")
        self.assertEqual(self.read()["diagnostics"]["reason"], "schema-unavailable")
        missing = self.path.with_name("missing.db")
        self.assertFalse(ledger(replace(self.pool, ledger=missing), [], NOW)["available"])
        self.assertFalse(missing.exists())

    def test_public_consent_and_independent_samples(self):
        people = {}
        for key, person, hours in (
            ("one", "one", 1),
            ("copy", "one", 2),
            ("two", "two", 3),
            ("old", "three", 40),
        ):
            self.add(key, hours * HOUR)
            people[key_id(key)] = {
                "memberId": person,
                "alias": "private-alias",
                "fullname": "private-fullname",
            }
        self.add("deleted", 1, model="private-model")
        data = self.read("one", "copy", "two", "old")

        def publish(pool=self.pool):
            return publication(pool, data, {}, STAMP, people)["stacks"][0]

        stack = publish()
        self.assertEqual(stack["usageSummary"]["usage24h"]["requests"], 4)
        self.assertEqual(stack["usageSummary"]["usage72h"]["requests"], 5)
        self.assertEqual(len(stack["modelUsage"]), 1)
        for group in (stack, stack["modelUsage"][0]):
            self.assertEqual(len(group["keyUsage24h"]), 2)
            ranks = group["keyUsage72h"]
            self.assertEqual(len(ranks), 3)
            self.assertEqual(ranks[0]["usage72h"]["requests"], 2)
            self.assertEqual(ranks[0]["label"], "#01")
            self.assertTrue(all(set(row) == {"label", "usage72h"} for row in ranks))
        raw = json.dumps(stack)
        for token in ("private-", "8317", "memberId", "keyId", "scope", scope("deleted"), *people):
            self.assertNotIn(token, raw)
        for changes in ({"memberId": ""}, {"memberId": None}, {"generatedName": True}):
            with patch.dict(people[key_id("old")], changes):
                self.assertEqual(len(publish()["keyUsage72h"]), 2)
                self.assertEqual(len(publish()["modelUsage"][0]["keyUsage72h"]), 2)
        disabled = publish(replace(self.pool, public_ranking=False, public_models=()))
        self.assertFalse(disabled["keyUsage72h"])
        self.assertFalse(disabled["modelUsage"])
        self.assertEqual(
            publication(self.pool, data, {}, STAMP, {})["stacks"][0]["keyUsage72h"], []
        )

    def test_a_single_member_with_mixed_history_is_ranked_by_period_and_model(self):
        from cpa_deck.ledger import history_id

        self.add("active", HOUR, amount=0.0005)
        self.add("old", 30 * HOUR, amount=0.0007)
        self.add("unmatched", HOUR, amount=0.0003)
        data = self.read("active")
        member = dict(memberId="first", alias="oak")
        directory = {
            key_id("active"): member,
            history_id(scope("old")): dict(member, historical=True),
        }
        result = publication(replace(self.pool, public_aliases=True), data, {}, STAMP, directory)[
            "stacks"
        ][0]
        for group in (result, result["modelUsage"][0]):
            self.assertEqual(len(group["keyUsage72h"]), 1)
            week = group["keyUsage72h"][0]
            self.assertEqual((week["label"], week["history"]), ("OAK", "some"))
            self.assertAlmostEqual(week["usage72h"]["money"]["amountUsd"], 0.0012)
            self.assertNotIn("history", group["keyUsage24h"][0])
        self.assertEqual(result["usageSummary"]["usage72h"]["requests"], 3)
        anonymous = publication(self.pool, data, {}, STAMP, directory)
        self.assertNotIn("OAK", str(anonymous))

    def test_public_labels_drop_sensitive_examples_without_losing_totals(self):
        model = "sk-example"
        self.add("sample", HOUR, model=model)
        data = self.read("sample")
        public = replace(
            self.pool, public_name="member@example.com", public_models=(model,), public_aliases=True
        )
        for alias in ("alias＠example.com", "Bearer example", "token=example", "cf" + "ut_example"):
            directory = {key_id("sample"): dict(memberId="demo", alias=alias)}
            stack = publication(public, data, {}, STAMP, directory)["stacks"][0]
            self.assertEqual(stack["name"], public.public_slug)
            self.assertEqual(stack["modelUsage"], [])
            self.assertEqual(stack["keyUsage24h"][0]["label"], "#01")
            self.assertEqual(stack["usageSummary"]["usage24h"]["requests"], 1)

    def test_identical_events_survive_grouping_and_a_late_error_publishes_no_partial_total(self):
        for key in ("one", "two"):
            for model in ("red", "blue"):
                for _ in range(2):
                    self.add(key, 7, model=model, tokens=12, amount=0.125)
        with patch("cpa_deck.ledger.MAX_GROUPS", 4):
            stats = self.read("one", "two")
        self.assertEqual(stats["diagnostics"]["groups"], 4)
        for key in ("one", "two"):
            row = stats["stats"][key_id(key)]
            self.assertEqual(row["requests_72h"], 4)
            self.assertEqual(row["total_tokens_24h"], 48)
            self.assertEqual(row["money_24h"]["amountUsd"], 0.5)
        with patch("cpa_deck.ledger.MAX_GROUPS", 3):
            blocked = self.read("one", "two")
        self.assertFalse(blocked["available"])
        self.assertEqual(blocked["diagnostics"]["reason"], "group-limit")
        self.assertEqual(blocked["stats"], {})
        self.add("two", 9, model="zzz", tokens=-1)
        bad = self.read("one", "two")
        self.assertFalse(bad["available"])
        self.assertFalse(bad["stats"] or bad["modelStats"])
        self.db.execute("BEGIN IMMEDIATE")
        self.db.rollback()

    def test_large_ledger_stays_bounded(self):
        self.add("key", 1, amount=2)
        for _ in range(15):
            self.db.execute("INSERT INTO request_events SELECT * FROM request_events")
        self.db.commit()
        result = self.read("key")
        self.assertTrue(result["available"])
        self.assertEqual(result["stats"][key_id("key")]["requests_24h"], 32768)
        with patch("cpa_deck.ledger.QUERY_BUDGET_SECONDS", 0):
            self.assertFalse(self.read("key")["available"])


def item(name, plan="pro-10x", stamp=STAMP, used=50):
    return dict(
        auth_index=name,
        refreshed_at=stamp,
        quota=dict(
            subscription=dict(plan=plan),
            quota=[
                dict(windowSeconds=604800, usedPercent=used),
                dict(windowSeconds=18000, usedPercent=60, resetAt=STAMP + 20),
            ],
        ),
    )


class QuotaTests(TestCase):
    def test_standalone_status_uses_individual_limits_not_plan_averages(self):
        def state(rows):
            quota = quotas({"a", "b"}, rows, STAMP)
            return pool_status("unknown", quota)

        rows = [item(i, plan="plus") for i in "ab"]
        for row in rows:
            for period in row["quota"]["quota"]:
                period["allowed"] = True
        self.assertEqual(state(rows), "estimated")
        rows[0]["quota"]["quota"][0]["usedPercent"] = 100
        rows[1]["quota"]["quota"][1]["allowed"] = False
        self.assertEqual(state(rows), "limited")
        self.assertEqual(state(rows[:1]), "unknown")
        rows[1]["refreshed_at"] = STAMP - 3700
        self.assertEqual(state(rows), "unknown")
        self.assertEqual(pool_status("online", {"sourceAvailable": False}), "online")

    def test_ambiguous_cache_metadata_cannot_make_a_previous_sample_current(self):
        valid = item("x", used=0)
        other = item("y", used=60)
        for changes in (
            dict(refreshed_at="invalid"),
            dict(refreshed_at=STAMP + 600),
            dict(refreshedAt=STAMP - 5),
            dict(authIndex="z"),
            dict(ok=False),
            dict(error="unconfirmed"),
            dict(httpStatusCode=429),
        ):
            bad = dict(valid, **changes)
            for first in (False, True):
                with self.subTest(changes=changes, first=first):
                    samples = [bad, valid] if first else [valid, bad]
                    result = quotas(set("xyz"), [other, *samples], STAMP)
                    self.assertEqual(result["cachedAccounts"], 1)
                    self.assertEqual(result["windows"][0]["remainingPct"], 40)
        same = dict(valid, authIndex="x", refreshedAt="2026-03-01T12:00:00Z")
        self.assertEqual(quotas({"x"}, [same], STAMP)["cachedAccounts"], 1)

    def test_explicit_quota_flags_must_be_booleans(self):
        for key in ("allowed", "limitReached"):
            for bad in ("false", "true", 0, 1, None, {}):
                with self.subTest(key=key, value=bad):
                    invalid = item("y", used=0)
                    invalid["quota"]["quota"][0][key] = bad
                    result = quotas({"x", "y"}, [item("x", used=70), invalid], STAMP)
                    self.assertEqual(result["windows"][0]["sampleCount"], 1)
                    self.assertEqual(result["windows"][0]["remainingPct"], 30)
        self.assertEqual(quotas({"x"}, [item("x")], STAMP)["windows"][0]["sampleCount"], 1)

    def test_subsecond_samples_and_conflicting_mirrors_are_order_independent(self):
        for earlier, later in (
            (STAMP - 0.9, STAMP - 0.1),
            ("2026-03-01T11:59:59.100Z", "2026-03-01T11:59:59.900Z"),
            ("2026-03-01T11:59:59.111222333Z", "2026-03-01T12:59:59.111222334+01:00"),
        ):
            old = item("x", stamp=earlier, used=5)
            new = item("x", stamp=later, used=90)
            for rows in ([old, new, new], [new, new, old]):
                q = quotas({"x"}, rows, STAMP)
                self.assertEqual(q["windows"][0]["remainingPct"], 10)
                self.assertEqual(q["freshness"]["updatedAt"], STAMP - 1)
        conflict = item("x", stamp=STAMP, used=100)
        valid = item("y")
        for rows in ([item("x"), conflict], [conflict, item("x")]):
            q = quotas({"x", "y"}, [*rows, old, valid, *rows], STAMP)
            self.assertEqual(q["cachedAccounts"], 1)
            self.assertFalse(q["freshness"]["ok"])
            self.assertEqual(q["windows"][0]["remainingPct"], 50)
            fresh = item("x", stamp=STAMP + 1)
            self.assertTrue(quotas({"x"}, [*rows, fresh], STAMP + 1)["freshness"]["ok"])

    def test_plan_allowlist_missing_stale_and_invalid_samples(self):
        for code in ["pro-5x", "pro-10x", "pro-20x", "pro-50x", "pro-100", "pro-200", "pro-500"]:
            q = quotas({"x"}, [item("x", code)], STAMP)
            self.assertNotEqual(q["plans"][0]["label"], "其他")
            self.assertEqual([w["windowSeconds"] for w in q["windows"]], [604800])
        for code in ["pro", "Pro 200", "business-premium", "business_premium"]:
            windows = quotas({"x"}, [item("x", code)], STAMP)["windows"]
            self.assertEqual([w["windowSeconds"] for w in windows], [604800])
        for code in ["plus", "business-standard"]:
            windows = quotas({"x"}, [item("x", code)], STAMP)["windows"]
            self.assertEqual([w["windowSeconds"] for w in windows], [18000, 604800])
        entries = [
            item("a", "plus"),
            item("a", "plus"),
            item("b", stamp=STAMP - 3601),
            item("c", stamp=STAMP + 5),
            item("ignored"),
            item("d", "plus", used=float("nan")),
        ]
        q = quotas(set("abcd"), entries, STAMP)
        self.assertEqual(q["cachedAccounts"], 2)
        self.assertFalse(q["freshness"]["ok"])
        self.assertEqual([w["sampleCount"] for w in q["windows"]], [2, 1])
        self.assertEqual(q["weeklyEstimate"]["sampleCount"], 1)
        self.assertTrue(q["weeklyEstimate"]["partial"])
        self.assertEqual(q["weeklyEstimate"]["remainingPct"], 50)

    def test_latest_sample_wins_and_missing_members_are_not_in_other_plans(self):
        older = item("x", "plus", STAMP - 50, used=10)
        newer = item("x", "pro-200", STAMP - 2, used=90)
        group = item("y", "pro-20x", STAMP, used=40)
        for rows in ([older, newer], [newer, older]):
            data = quotas(set("xyz"), [*rows, group, [], None, {"authIndex": {}}], STAMP)
            self.assertEqual(
                {"pro-200": 2, "unknown": 1}, {p["plan"]: p["count"] for p in data["plans"]}
            )
            self.assertEqual(len(data["windows"]), 1)
            window = data["windows"][0]
            self.assertEqual(
                (window["accountCount"], window["sampleCount"], window["remainingPct"]), (2, 2, 35)
            )

    def test_invalid_sample_cannot_poison_the_other_subscription(self):
        for raw in [False, "NaN", None, float("inf"), 10**400, -0.1]:
            invalid = item("a", "pro", used=raw)
            invalid["quota"]["quota"].extend([None, {"window": "invalid"}])
            data = quotas({"a", "b"}, [invalid, item("b", "business")], STAMP)
            self.assertEqual([w["plan"] for w in data["windows"]], ["business", "business"])

    def test_stale_pro_short_window_and_separate_limits_do_not_inflate_coverage(self):
        entry = item("a", "pro")
        entry["quota"]["quota"][0]["key"] = "example-model.weekly"
        summary = quotas({"a"}, [entry], STAMP)
        self.assertEqual(summary["windows"], [])
        self.assertEqual(summary["cachedAccounts"], 0)
        self.assertFalse(summary["freshness"]["ok"])

    def test_public_weekly_quota_respects_consent_and_existing_minimum(self):
        p = Pool("spruce", "Spruce", 8317, "", public_slug="demo", public_name="Demo")
        entries = [item("a", used=20), item("b", used=30), item("c", used=40)]
        for allowed, n, visible in [(False, 3, False), (True, 2, False), (True, 3, True)]:
            q = quotas(set("abc"), entries[:n], STAMP)
            stack = publication(
                replace(p, public_quota=allowed), {"available": False}, q, STAMP, {}, minimum=3
            )["stacks"][0]
            self.assertEqual(stack["weeklyQuota"]["available"], visible)
            if visible:
                self.assertNotIn("groups", stack["weeklyQuota"])
                self.assertEqual(stack["weeklyQuota"]["remainingPct"], 70)
                self.assertNotIn("auth_index", json.dumps(stack))

    def test_keeper_manual_refresh_is_opt_in_checked_before_dispatch_and_never_retried(self):
        from unittest.mock import Mock
        from cpa_deck.state import Problem

        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "accounts"
            with closing(sqlite3.connect(path)) as db:
                db.execute(
                    "CREATE TABLE usage_identities(identity,type,auth_type_name,disabled,is_deleted)"
                )
                db.executemany(
                    "INSERT INTO usage_identities VALUES(?,?,?,?,?)",
                    [
                        (k, "codex", "oauth", int(k == "off"), int(k == "gone"))
                        for k in ("a", "b", "off", "gone")
                    ],
                )
                db.commit()
            pool = Pool(
                "spruce",
                "Spruce",
                8317,
                "",
                keeper_port=8080,
                keeper_db=path,
                keeper_secret="sample",
            )
            enabled = replace(pool, keeper_refresh=True)
            cookie = Message()
            cookie.add_header("Set-Cookie", "cache_session=synthetic; Path=/; HttpOnly")
            with patch("cpa_deck.metrics.exchange") as send:
                for p, permission in [(pool, True), (enabled, False)]:
                    with self.assertRaises(Problem):
                        Keeper(p).enqueue(lambda: permission)
                send.assert_not_called()
                send.side_effect = [({}, cookie), ({}, {})]
                with self.assertRaises(Problem):
                    Keeper(enabled).enqueue(Mock(side_effect=[True, True, False]))
                self.assertEqual(
                    [c.args[1].split("/")[-1] for c in send.call_args_list], ["login", "logout"]
                )
            for reply, count in [
                (
                    dict(
                        tasks=[{"authIndex": "a"}],
                        rejected=[dict(authIndex="b", error="duplicate")],
                    ),
                    2,
                ),
                (dict(tasks=[{"authIndex": "a"}, {"authIndex": "foreign"}]), 1),
                (dict(tasks=[{"authIndex": "a"}], ok=False), 0),
                (dict(accepted=2), 0),
                ({}, 0),
                (None, 0),
            ]:
                responses = [({}, cookie), (reply, {}), ({}, {})]
                with patch("cpa_deck.metrics.exchange", side_effect=responses) as send:
                    res = Keeper(enabled).enqueue(lambda: True)
                    self.assertEqual(res, {"requested": 2, "acknowledged": count})
                    self.assertEqual(
                        [c.args[1].split("/")[-1] for c in send.call_args_list],
                        ["login", "refresh", "logout"],
                    )
                    self.assertEqual(send.call_args_list[1].args[4], {"auth_indexes": ["a", "b"]})
            with patch(
                "cpa_deck.metrics.exchange", side_effect=[({}, cookie), TimeoutError(), ({}, {})]
            ) as send:
                keeper = Keeper(enabled)
                self.assertFalse(keeper.enqueue(lambda: True)["sourceAvailable"])
                self.assertFalse(keeper.enqueue(lambda: True)["sourceAvailable"])
                self.assertEqual(send.call_count, 3)

    def test_keeper_only_reads_cache_and_logs_out(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "keeper.db"
            with closing(sqlite3.connect(path)) as db:
                db.execute(
                    "CREATE TABLE usage_identities(identity,type,auth_type_name,disabled,is_deleted)"
                )
                db.executemany(
                    "INSERT INTO usage_identities VALUES(?,?,?,?,?)",
                    [
                        ("a", "codex", "oauth", 0, 0),
                        ("b", "codex", "oauth", 1, 0),
                        ("c", "codex", "oauth", 0, 1),
                        ("d", "other", "oauth", 0, 0),
                        ("e", "codex", "api-key", 0, 0),
                    ],
                )
                db.commit()
            pool = Pool(
                "spruce",
                "Spruce",
                8317,
                "",
                keeper_port=8080,
                keeper_secret="synthetic",
                keeper_db=path,
            )
            headers = Message()
            headers.add_header("Set-Cookie", "cache_session=synthetic; Path=/; HttpOnly")
            failed = {"ok": False, "items": [item("a")]}
            with patch(
                "cpa_deck.metrics.exchange", side_effect=[({}, headers), (failed, {}), ({}, {})]
            ) as exchange:
                self.assertFalse(Keeper(pool).get(STAMP)["sourceAvailable"])
                self.assertTrue(exchange.call_args.args[1].endswith("/auth/logout"))
            for error in (None, Problem("limited"), Problem("upstream-auth")):
                replies = [({}, headers), error or ({"items": [item("a")]}, {}), ({}, {})]
                with patch("cpa_deck.metrics.exchange", side_effect=replies) as exchange:
                    keeper = Keeper(pool)
                    value = keeper.get(STAMP)
                    self.assertEqual(value["sourceAvailable"], error is None)
                    self.assertEqual(
                        [c.args[1] for c in exchange.call_args_list],
                        ["/api/v1/auth/login", "/api/v1/quota/cache", "/api/v1/auth/logout"],
                    )
                    for call in exchange.call_args_list:
                        self.assertEqual(call.args[2]["X-CPA-Usage-Keeper-Request"], "fetch")
                    self.assertEqual(exchange.call_args_list[1].args[4], {"auth_indexes": ["a"]})
                    self.assertEqual(
                        exchange.call_args_list[2].args[2]["Cookie"], "cache_session=synthetic"
                    )
                    if error:
                        keeper.get(STAMP)
                        self.assertEqual(exchange.call_count, 3)
                        self.assertEqual(
                            keeper.retry == float("inf"), error.code == "upstream-auth"
                        )
