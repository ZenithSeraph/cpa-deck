"""Reviewable public choices and section-by-section redaction."""

import json
import sqlite3
import unittest
from contextlib import contextmanager
from copy import deepcopy

from cpa_deck import publication
from cpa_deck.plans import weekly_estimate
from cpa_deck.pool_display import WeeklyVisibility
from tests.support import MEMBER, OWNER, PUBLIC, site


class PublicationTests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:")
        self.addCleanup(self.connection.close)
        self.pages = publication.Publications(self.database)
        self.offered = frozenset(publication.FIELDS)
        self.grants = set(publication.REQUIRED.values())
        self.pages.initialize([("old", self.offered)])

    @contextmanager
    def database(self):
        with self.connection:
            yield self.connection

    def request(self, changes, scope="new", grant=None, authorize=lambda: True, version=None):
        controls = self.pages.control(scope, "one", "binding", self.offered, self.grants)
        body = dict(pool="one", version=version or controls["version"], changes=changes)
        return self.pages.save(
            scope,
            "one",
            body,
            "binding",
            authorize,
            self.offered,
            self.grants if grant is None else grant,
        )

    def test_first_open_and_upgrade_have_distinct_defaults_and_retire_old_precision_once(self):
        self.assertFalse(self.pages.get("new").enabled)
        self.assertTrue(self.pages.get("old").enabled)
        self.assertTrue(self.pages.get("old").legacy)
        weekly = WeeklyVisibility(
            self.database, default=lambda s: self.pages.get(s).legacy, publications=self.pages
        )
        self.assertFalse(weekly.choice("new").enabled)
        choice = weekly.choice("old")
        self.assertTrue(choice.enabled)
        previous = self.pages.control("old", "one", "binding", self.offered, self.grants)
        change = weekly.control("old", choice, "one", "binding")
        change["enabled"] = False
        self.assertEqual(weekly.save("old", "one", change, "binding", lambda: True), 200)
        self.assertFalse(self.pages.get("old").legacy)
        self.assertEqual(self.request({"status": False}, "old", version=previous["version"]), 409)
        again = publication.Publications(self.database)
        again.initialize([("old", self.offered), ("new", self.offered)])
        self.assertEqual(again.get("new"), publication.NEW)
        self.assertEqual(again.get("old"), self.pages.get("old"))

    def test_capabilities_revision_and_reopening_do_not_restore_money_controls(self):
        options = self.pages.control("new", "one", "binding", self.offered, set())["options"]
        self.assertEqual(set(options), self.offered - publication.REQUIRED.keys())
        self.assertEqual(self.request({"summary": 1}), 400)
        self.assertEqual(self.request({"page": True}, grant=set()), 403)
        self.assertEqual(self.request({"unknown": False}), 403)
        self.assertEqual(self.request({"page": True, "amount": True}), 409)
        self.assertEqual(self.request({"page": True}), 200)
        self.assertEqual(self.request({"remaining": True}, grant={"concurrency"}), 403)
        checks = iter((True, True, False))
        self.assertEqual(self.request({"remaining": True}, authorize=lambda: next(checks)), 403)
        self.assertFalse(self.pages.get("new").limits)
        self.assertEqual(self.request({"remaining": True, "concurrency": True}), 200)
        self.assertEqual(self.request({"ranking": False}, grant=set()), 200)
        self.assertFalse(self.pages.get("new").limits)
        self.assertEqual(self.request({"ranking": True, "amount": True}), 409)
        self.assertEqual(self.request({"ranking": True}), 200)
        self.assertEqual(self.request({"amount": True}, grant={"limits"}), 200)
        self.assertEqual(self.request({"page": False}), 200)
        self.assertEqual(self.request({"page": True}), 200)
        self.assertFalse(self.pages.get("new").limits)
        self.assertFalse(self.pages.get("old").limits)

    def test_weighted_weekly_uses_fresh_supported_groups_and_keeps_zero(self):
        def sample(plan, pct, n=1, seconds=604800):
            return dict(plan=plan, remainingPct=pct, sampleCount=n, windowSeconds=seconds)

        quota = dict(
            sourceAvailable=True,
            codexAccounts=5,
            windows=[
                sample("plus", 100, 2),
                sample("plus", 0, 2, 18000),
                sample("pro-200", 0),
                sample("pro-100", 60),
                sample("unknown", 50),
            ],
        )
        estimate = weekly_estimate(quota)
        self.assertEqual(estimate["remainingPct"], 25)
        self.assertEqual(estimate["sampleCount"], 4)
        self.assertTrue(estimate["partial"])
        self.assertFalse(weekly_estimate(quota, 3)["available"])
        self.assertFalse(weekly_estimate(dict(quota, sourceAvailable=False))["available"])
        quota["windows"] = [sample("pro-500", 0)]
        self.assertEqual(weekly_estimate(quota)["remainingPct"], 0)
        quota["windows"].append(sample("pro-500", 40))
        self.assertFalse(weekly_estimate(quota)["available"])

    def test_every_window_and_model_omits_hidden_cost_rank_and_unapproved_fields(self):
        def row(label, calls, amount):
            window = dict(requests=calls, totalTokens=calls, money=dict(amountUsd=amount))
            limits = dict(amount="80", period="weekly", remaining="68", concurrency=2)
            return dict(label=label, usage24h=window, usage72h=window, limits=limits)

        rows = [row("ALPHA", 1, 100), row("BETA", 9, 1)]
        rows[0]["history"] = "some"
        summary = dict(available=True, usage24h=rows[0]["usage24h"], usage72h=rows[0]["usage72h"])
        model = dict(summary, model="sample", label="sample", keyUsage=rows)
        report = dict(available=True, remainingPct=60, partial=False, accountCount=1, sampleCount=1)
        stack = dict(
            poolStatus="online",
            usageSummary=summary,
            keyUsage=rows,
            billingCoverage={"startedAt": 1},
            modelUsage=[model],
            weeklyQuota=dict(report, plans=[dict(plan="plus", count=1)]),
        )
        before = deepcopy(stack)
        fields = {"models", "ranking", "concurrency", "plans"}
        result = publication.project_stack(stack, fields, True, 1)
        for text in ("ALPHA", "BETA", "amount", 'weekly"', "money", "billingCoverage", "count"):
            self.assertNotIn(text, json.dumps(result))
        self.assertNotIn("poolStatus", result)
        self.assertNotIn("usageSummary", result)
        for source in (result, result["modelUsage"][0]):
            for window in ("keyUsage24h", "keyUsage72h"):
                first, last = source[window]
                self.assertEqual(first["label"], "#1")
                self.assertEqual(first["limits"], {"concurrency": 2})
                self.assertNotIn("limits", last)
        visible = publication.project_stack(stack, self.offered, True, 1)
        self.assertEqual(visible["weeklyQuota"], report)
        self.assertEqual(visible["keyUsage24h"][0]["label"], "ALPHA")
        self.assertEqual(stack, before)

    def test_new_page_cannot_be_opened_by_a_daily_administrator(self):
        with site(public_slug="one", public_name="Demo", public_quota=True) as s:
            path = "/ops-pool-api/spruce/quota/display"
            suffix = "?compact=2&noticePool=" + s.a.number
            s.grant(permissions=[])
            mine = s.data("/ops-pool-api/spruce/status" + suffix, MEMBER)
            self.assertNotIn("page", mine["publicSettings"]["options"])
            self.assertFalse(mine["weeklyVisibility"]["enabled"])
            body = dict(
                pool=s.a.number, version=mine["publicSettings"]["version"], changes={"page": True}
            )
            self.assertEqual(s.request(path, MEMBER, body).status_code, 403)
            self.assertEqual(s.request("/one/", None, headers={"Host": PUBLIC}).status_code, 404)
            controls = s.data("/ops-api/status" + suffix)["publicSettings"]
            self.assertFalse(controls["published"])
            body["version"] = controls["version"]
            self.assertTrue(s.data(path, OWNER, body)["ok"])
            self.assertEqual(s.request("/one/", None, headers={"Host": PUBLIC}).status_code, 200)
            self.assertEqual(s.request(path, OWNER, body).status_code, 409)
