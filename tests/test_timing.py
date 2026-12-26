"""Synthetic indexed Billing events, with no credentials or model calls."""

from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import patch

from cpa_deck import timing


class TimingTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(directory).absolute() / "events.db"
        self.db = self.enterContext(closing(sqlite3.connect(self.path)))
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute(
            """CREATE TABLE request_events(id INTEGER PRIMARY KEY, at INTEGER,
                billing_model TEXT, upstream_model TEXT, failed INTEGER,
                stream INTEGER, ttft_ms INTEGER, latency_ms INTEGER, scope TEXT)"""
        )
        self.db.execute("CREATE INDEX by_time ON request_events(at,id,failed)")
        self.end = int(time.time())
        self.enterContext(patch.object(timing, "_cache", {}))

    def add(self, values, at=None):
        self.db.executemany(
            "INSERT INTO request_events VALUES (NULL,?,?,?,?,?,?,?, 'private-data')",
            [((self.end - 50) * 10**9 if at is None else at, *row) for row in values],
        )
        self.db.commit()

    def test_streams_denominators_and_clock_boundaries(self):
        samples = [("a", "x", 0, 1, n, 11 * n) for n in range(1, 21)]
        self.add(samples)
        bad = [
            ("b", "x", 0, 1, 0, 30),
            ("b", "x", 0, 1, None, -1),
            ("b", "x", 0, 1, -1, None),
            ("b", "x", 1, 1, 2, 2),
            ("b", "x", 0, 0, 1, 1),
            ("b", "x", 0, None, 1, 1),
            ("b", "x", 0, 1, 100, 0),
            ("b", "x", 2, 1, 1, 1),
        ]
        self.add(bad)
        edge = [("", "fallback", 0, 1, 2, 3)] * 2
        start = self.end - 86400
        self.add(edge, start * 10**9)
        self.add(edge, start * 10**9 - 1)
        self.add(edge, self.end * 10**9)
        data = timing._read(self.path, 24, self.end)
        self.assertTrue(data["available"])
        self.assertNotIn("private-data", str(data))
        groups = {g["model"]: g for g in data["models"]}
        self.assertEqual(set(groups), {"a", "b", "fallback"})
        self.assertEqual(groups["a"]["first"], dict(n=20, p50=10, p95=19))
        self.assertEqual(groups["a"]["duration"], dict(n=20, p50=110, p95=209))
        self.assertEqual(groups["b"]["first"], dict(n=1, p50=100, p95=100))
        self.assertEqual(groups["b"]["duration"], dict(n=1, p50=30, p95=30))
        self.assertEqual(groups["b"]["zero"], 1)
        self.assertEqual(groups["fallback"]["requests"], 2)
        self.assertEqual(data["total"]["requests"], 30)
        self.assertEqual(data["total"]["streams"], 26)
        self.assertEqual(data["total"]["failed"], 1)
        self.assertEqual(data["total"]["nonStream"], 1)
        self.assertEqual(data["total"]["unknown"], 2)
        self.assertEqual(timing._read(self.path, 72, self.end)["total"]["requests"], 32)
        self.assertEqual(self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone(), (0, 0, 0))

    def test_unscoped_rows_do_not_displace_client_samples(self):
        self.add([("client", "", 0, 1, 5, 10)] * 2)
        for value in (None, "", " ", "\t", "\u00a0", "\u3000"):
            self.add([("internal", "", 1, 0, 0, 2)])
            self.db.execute(
                "UPDATE request_events SET scope=? WHERE id=last_insert_rowid()", (value,)
            )
            self.db.commit()
        with patch.object(timing, "ROWS", 2):
            for hours in (24, 72):
                data = timing._read(self.path, hours, self.end)
                self.assertTrue(data["available"])
                self.assertFalse(data["limited"])
                self.assertEqual(data["total"]["streams"], 2)
                self.assertEqual([m["model"] for m in data["models"]], ["client"])

    def test_bounded_latest_set_and_read_only_cache_isolation(self):
        self.add([("a", "", 0, 1, n, n + 1) for n in range(8)])
        with (
            patch.object(timing, "ROWS", 3),
            patch.object(timing, "_read", wraps=timing._read) as query,
        ):
            first = timing.read(self.path, 24, "a")
            self.assertTrue(first["limited"])
            self.assertEqual(first["total"]["first"], dict(n=3, p50=6, p95=7))
            first["total"]["first"]["n"] = 99
            first["models"][0]["first"]["p50"] = 999
            self.add([("b", "", 0, 1, 200, 800)])
            repeated = timing.read(self.path, 24, "a")
            self.assertEqual(repeated["total"]["first"]["n"], 3)
            self.assertEqual(repeated["models"][0]["first"]["p50"], 6)
            self.assertEqual(query.call_count, 1)
            for hours, scope in [(72, "a"), (24, "b")]:
                self.assertEqual(timing.read(self.path, hours, scope)["total"]["first"]["p95"], 200)
            self.assertEqual(query.call_count, 3)
            with patch.object(timing.time, "monotonic", return_value=time.monotonic() + 21):
                self.assertEqual(timing.read(self.path, 24, "a")["total"]["first"]["p95"], 200)
            self.assertEqual(query.call_count, 4)
        self.assertFalse(timing._active)

    def test_busy_missing_legacy_or_over_budget_is_not_a_zero_sample(self):
        self.assertFalse(timing.read(None, 24, "a")["available"])
        self.assertFalse(timing.read(self.path, 48, "a")["available"])
        absent = self.path.with_name("absent.db")
        self.assertFalse(timing.read(absent, 24, "a")["available"])
        self.assertFalse(absent.exists())
        with patch.object(timing, "_active", {("a", self.path, 24)}):
            self.assertEqual(timing.read(self.path, 24, "a")["reason"], "busy")
        empty = timing.read(self.path, 24, "empty")
        self.assertTrue(empty["available"])
        self.assertEqual(empty["total"]["first"]["n"], 0)
        self.add([("a", "", 0, 1, 1, 1)])
        for field in ("SECONDS", "MODELS"):
            with patch.object(timing, field, 0):
                self.assertFalse(timing.read(self.path, 24, "a")["available"])
                self.assertFalse(timing._active)
        self.db.execute("DROP INDEX by_time")
        self.assertEqual(timing.read(self.path, 24, "a")["reason"], "schema")
        self.db.execute("DROP TABLE request_events")
        self.assertFalse(timing.read(self.path, 24, "a")["available"])
        self.assertFalse(timing._active)
