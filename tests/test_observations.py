"""Synthetic, in-process observations. No journal or upstream access."""

from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from cpa_deck.managed import settings
from tests.managed_support import configure


def setUpModule():
    global server, inc, ops
    tmp = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(tmp.cleanup)
    configure(tmp.name)
    unittest.addModuleCleanup(setattr, settings, "_active", None)
    from cpa_deck.managed import server, incidents as inc, ops_runtime as ops


HEADER = "[2025-06-01 14:22:00] [abcd1234] [info ] [access.go:42] "
PEER = "192.0.2.123"
PATH = "/v1/responses"
UNIT = "spruce.service"


def line(at, index, code=200, *, message=None, unit=UNIT):
    if message is None:
        message = f'{HEADER}{code} | 4ms | {PEER} | POST    "{PATH}"'
    return json.dumps(
        dict(
            _SYSTEMD_UNIT=unit,
            _TRANSPORT="stdout",
            __CURSOR=f"s=abc;i={index}",
            __REALTIME_TIMESTAMP=str(int(at * 1000000)),
            MESSAGE=message,
        )
    ).encode()


class Observations(unittest.TestCase):
    def setUp(self):
        self.pool = server.stack_by_id("spruce")
        self.other = server.stack_by_id("ocean")
        self.now = int(time.time())
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.object(ops, "DB_PATH", str(Path(tmp) / "history.db")))
        self.enterContext(patch.object(ops, "_ready_path", None))

    def run_page(self, lines, now=None, more=False):
        with patch.object(inc, "journal", return_value=(lines, more)) as read:
            inc.collect(self.pool, now or self.now, 0.5)
        return read.call_args.args

    def test_failures_isolated_success_and_later_recovery_remain_visible(self):
        self.run_page([], self.now - 600)
        start = self.now - 340
        warning = (
            HEADER
            + "502 | 1.5s | upstream execution failed: auth=private-data err="
            + json.dumps(
                dict(error=dict(headers={"retry-after": "180", "retry-after-ms": "180000"}))
            )
        )
        rows = [line(start - 3, "a", message=warning)]
        codes = [503] * 30 + [200, 429, 499, 502] + [503] * 42
        for i, code in enumerate(codes):
            rows.append(line(start + 3 * i, i, code))
        rows[14], rows[16] = rows[16], rows[14]
        self.run_page(rows, self.now - 60)
        case = inc.snapshot(self.pool)["cases"][0]
        self.assertEqual((case["failures"], case["requests"]), (73, 76))
        self.assertEqual((case["start"], case["end"]), (start, start + 225))
        self.assertEqual(case["retrySeconds"], 180)
        self.assertEqual(case["status"], "waiting")
        self.assertEqual(case["codes"], {"200": 1, "429": 1, "499": 1, "502": 1, "503": 72})
        self.assertFalse(inc.snapshot(self.other)["cases"])
        self.run_page([rows[-1]])
        self.assertNotIn("recoveredAt", inc.snapshot(self.pool)["cases"][0])
        new = [line(self.now - 5, 200 + i) for i in range(117)]
        args = self.run_page([rows[-1], *new])
        self.assertEqual(args[:2], (UNIT, "s=abc;i=75"))
        result = inc.snapshot(self.pool)
        self.assertEqual(result["cases"][0]["recoveredAt"], self.now - 5)
        self.assertEqual(result["cases"][0]["requests"], 76)
        self.assertEqual(inc.snapshot(dict(self.pool, name="Updated")), result)
        with patch.object(ops, "_ready_path", None):
            self.run_page([new[-1]])
            self.assertEqual(inc.snapshot(self.pool), result)
        self.assertEqual([e["status"] for e in ops.snapshot()["events"]], ["resolved", "active"])
        self.assertEqual(
            inc.snapshot(dict(self.pool, billingIntroducedAt="2025-02-01T00:00:00Z"))["cases"], []
        )
        with ops.db() as db:
            stored = " ".join(db.iterdump())
        for secret in (PEER, "private-data", "abcd1234", "retry-after", PATH):
            self.assertNotIn(secret, stored)
        with patch.object(inc.time, "time", return_value=self.now + inc.DAY + 1):
            self.assertFalse(inc.snapshot(self.pool)["cases"])

    def test_streak_and_evidence_are_not_replaced_by_an_idle_window(self):
        t = self.now
        self.run_page([], t - 20)
        rows = [line(t - 5, i, 503) for i in range(3)]
        self.run_page(rows)
        entry = inc.snapshot(self.pool)
        self.assertEqual(entry["cases"][0]["status"], "active")
        active = self.stack(serviceHistory=entry)
        self.assertEqual(server.build_alerts([active], [])[0]["category"], "service")
        self.run_page(
            [
                rows[-1],
                line(t - 4, 4, 200),
                line(t - 3, 5, 200),
                line(t - 2, 6, 400),
                line(t - 1, 7),
            ]
        )
        self.assertEqual(inc.snapshot(self.pool)["cases"][0]["status"], "waiting")
        with patch.object(inc.time, "time", return_value=t + 600):
            self.run_page([line(t - 1, 7)], t + 600)
            self.assertEqual(inc.snapshot(self.pool)["cases"][0]["status"], "waiting")
        self.assertEqual([e["status"] for e in ops.snapshot()["events"]], ["active"])

    def test_catchup_and_rollover_never_replay_old_alerts_or_pretend_success(self):
        t = self.now
        rows = [line(t - 70, i, 503) for i in range(4)]
        self.run_page(rows, more=True)
        self.assertTrue(inc.snapshot(self.pool)["catchingUp"])
        args = self.run_page([rows[-1], line(t - 40, 4)], t + 5)
        self.assertEqual(args[3], t)
        self.assertEqual(inc.snapshot(self.pool)["cases"][0]["requests"], 4)
        self.run_page([line(t - 20, 5)], t + 10)
        args = self.run_page([line(t - 20, i) for i in range(5, 10)], t + 15)
        self.assertIsNone(args[1])
        result = inc.snapshot(self.pool)
        self.assertTrue(result["partial"])
        self.assertEqual(result["cases"][0]["status"], "unknown")
        self.assertNotIn("recoveredAt", result["cases"][0])
        self.assertEqual(ops.snapshot()["events"], [])

    def test_same_second_streaks_do_not_join_across_invalid_entries_or_pages(self):
        t = self.now
        first = [line(t - 12, i, code) for i, code in enumerate([502] * 3 + [200] * 2)]
        wait = (
            HEADER
            + '502 | 2ms | upstream execution failed: x err={"error":{"headers":{"retry-after":"180"}}}'
        )
        start = [line(t - 13, "wait", message=wait)] + first
        for invalid in (line(t + 7, 8), line(t - 12, 8, message="x" * 33000)):
            state = {}
            with patch.object(
                inc, "journal", return_value=([*start, invalid, line(t - 10, 9)], False)
            ):
                inc.advance(self.pool, state, t, 0.5)
            result = inc.present(state, t)
            self.assertTrue(result["partial"])
            self.assertIsNone(result["confirmedAt"])
            self.assertEqual(result["cases"][0]["status"], "unknown")
        more = [line(t - 10, 9), *[line(t - 5, j + 10, 503) for j in range(3)]]
        self.run_page(start, more=True)
        self.run_page([first[-1], more[0]], more=True)
        self.assertEqual(inc.snapshot(self.pool)["cases"][0]["status"], "unknown")
        self.run_page(more)
        result = inc.snapshot(self.pool)
        (repeated,) = result["cases"]
        self.assertTrue(repeated["repeated"])
        self.assertEqual(repeated["status"], "active")
        self.assertEqual(repeated["requests"], 9)
        self.assertNotIn("retrySeconds", repeated)

    def test_repeated_bursts_preserve_counts_without_churning_alerts(self):
        t = self.now
        self.run_page([], t - 185)
        codes = ([503] * 3 + [200] * 3) * 30
        rows = [line(t - 180 + i, i, code) for i, code in enumerate(codes)]
        self.run_page(rows[:90], t - 90)
        self.run_page(rows[89:], t)
        history = inc.snapshot(self.pool)
        (case,) = inc.for_pool(history)["cases"]
        self.assertEqual(case["codes"], {"503": 90, "200": 87})
        self.assertEqual(case["end"], t - 4)
        self.assertEqual(case["streakAt"], t - 1)
        self.assertEqual(case["verifyFrom"], t - 4 + inc.WINDOW)
        self.assertEqual(case["status"], "active")
        self.assertTrue(case["repeated"])
        self.assertFalse(history["partial"])
        self.assertIsNone(history["confirmedAt"])
        self.assertEqual([e["status"] for e in ops.snapshot()["events"]], ["active"])
        with patch.object(inc.time, "time", return_value=t + 300):
            self.run_page([rows[-1]], t + 300)
            self.assertEqual(inc.snapshot(self.pool)["cases"][0]["status"], "waiting")
            self.assertEqual(inc.snapshot(self.pool)["cases"][0]["verifyFrom"], t - 4 + inc.WINDOW)
            self.run_page([rows[-1], line(t + 300, 180)], t + 300)
            self.assertEqual(inc.snapshot(self.pool)["cases"][0]["status"], "recovered")
            self.assertNotIn("verifyFrom", inc.snapshot(self.pool)["cases"][0])
            self.assertEqual(
                [e["status"] for e in ops.snapshot()["events"]], ["resolved", "active"]
            )

    def test_rare_errors_and_recurrence_after_an_already_reported_recovery(self):
        t = self.now
        self.run_page([], t - 120)
        rows = [line(t - 90, i, 500 if i in (0, 490, 999) else 200) for i in range(1000)]
        self.run_page(rows, t - 80)
        entry = inc.snapshot(self.pool)
        self.assertEqual(entry["cases"][0]["requests"], 1000)
        self.assertEqual(
            server.build_alerts([self.stack(serviceHistory=entry)], [])[0]["severity"], "warn"
        )
        tail = [line(t - 60, i) for i in range(1000, 1003)]
        self.run_page([rows[-1], *tail], t - 50)
        self.run_page(
            [
                tail[-1],
                *[line(t - 30, 1003 + i, c) for i, c in enumerate(([502] * 3 + [201] * 3) * 5)],
            ]
        )
        (case,) = inc.snapshot(self.pool)["cases"]
        self.assertEqual(case["requests"], 1030)
        self.assertTrue(case["repeated"])
        self.assertEqual(
            [e["status"] for e in ops.snapshot()["events"]], ["active", "resolved", "active"]
        )

    def test_recurrence_window_begins_at_the_last_error_not_the_first_success(self):
        for separation, count in ((300, 1), (301, 2), (501, 2)):
            state = {}
            for at, code in (
                (0, 503),
                (separation - 1, 200),
                (separation, 503),
                (separation + 1, 200),
            ):
                for _ in range(3):
                    inc._sample(state, self.now - 600 + at, code, None)
            self.assertEqual(len(state["cases"]), count)
            self.assertEqual(bool(state["cases"][-1].get("repeated")), count == 1)

    def test_expiration_boundary_frozen_horizon_and_clock_reversal(self):
        t = self.now
        state = {}
        for at in (t - 4 * inc.DAY, t - inc.DAY - 2, t):
            with patch.object(inc, "journal", return_value=([line(at, at)], False)):
                inc.advance(self.pool, state, at, 0.5)
        self.assertIsNone(inc.present(state, t)["confirmedAt"])
        self.assertFalse(inc.present(state, t - 60)["available"])
        with patch.object(inc, "journal", return_value=([], False)) as read:
            inc.advance(self.pool, state, t - 60, 0.5)
        self.assertIsNone(read.call_args.args[1])
        self.assertTrue(inc.present(state, t - 60)["partial"])
        state = {}
        for i in range(5):
            inc._sample(state, t - inc.DAY + i - 3, 500, None)
        inc._expire(state, t - inc.DAY)
        case = inc.present(state, t)["cases"][0]
        self.assertTrue(case["crossesWindow"])
        self.assertEqual(case["requests"], 5)
        self.assertFalse(inc.present(state, t + 2)["cases"])

    def test_historical_backfill_and_high_volume_are_bounded_and_passive(self):
        t = self.now
        rows = [
            line(t - 3150 + i // 6 * 500 + i % 6, i, code)
            for i, code in enumerate(([500] * 3 + [201] * 3) * 7)
        ]
        with patch.object(inc, "MAX_CASES", 3), patch.object(inc, "PAGE", 8):
            for start in range(0, len(rows), 8):
                self.run_page(rows[max(0, start - 1) : start + 10])
            with patch.object(inc, "journal", side_effect=AssertionError):
                history = inc.snapshot(self.pool)
                self.assertEqual(len(history["cases"]), 3)
                self.assertTrue(history["partial"])
                self.assertTrue(history["limited"])
                self.assertEqual(history["lastSample"], t - 145)
                self.assertFalse(history["catchingUp"])
                self.assertEqual(ops.snapshot()["events"], [])

    def test_progress_survives_the_transition_between_frozen_and_live_reads(self):
        t = self.now - 300
        self.assertEqual(inc.snapshot(self.pool)["coverage"], "pending")
        pages = [line(t - 1500 + i // 4, i, 503 if i < 3 else 200) for i in range(4097)]
        for i in range(5):
            start = i * 1024
            clock = t + 60 * i
            self.run_page(pages[max(0, start - 1) : start + 1026], clock)
            with patch.object(inc.time, "time", return_value=clock):
                value = inc.for_pool(inc.snapshot(self.pool))
            self.assertTrue(value["catchingUp"])
            self.assertFalse(value["available"])
            self.assertEqual(inc.for_pool(value), value)
            self.assertNotIn("cursor", json.dumps(value))
            self.assertNotIn("recoveredAt", value["cases"][0])
            if i < 4:
                self.assertEqual(value["coverage"], "backfill")
                self.assertEqual(value["processedAt"], (t - 1500 + start // 4 + 255) // 60 * 60)
                self.assertNotIn("through", value)
            else:
                self.assertEqual(value["coverage"], "catchup")
                self.assertEqual((value["through"], value["lagMinutes"]), (t, 4))
                self.assertNotIn("processedAt", value)
        self.run_page([pages[-1]], self.now)
        history = inc.snapshot(self.pool)
        self.assertEqual(history["coverage"], "current")
        self.assertEqual(history["lastSample"], t - 476)
        self.assertTrue(history["cases"][0]["historical"])
        self.assertEqual(history["cases"][0]["status"], "recovered")
        self.assertFalse(history["partial"])
        self.assertEqual(ops.snapshot()["events"], [])

    def test_idle_stale_and_failed_sources_do_not_imply_recovery(self):
        t = self.now
        self.run_page([], t - 10)
        self.assertEqual(inc.snapshot(self.pool)["coverage"], "empty")
        rows = [line(t - 5, i, 500) for i in range(3)]
        self.run_page(rows)
        with patch.object(inc.time, "time", return_value=t + 181):
            old = inc.snapshot(self.pool)
            self.assertEqual((old["coverage"], old["cases"][0]["status"]), ("stale", "unknown"))
            self.assertFalse(old["catchingUp"])
        with patch.object(inc, "journal", side_effect=TimeoutError):
            inc.collect(self.pool, t, 0.2)
        failed = inc.for_pool(inc.snapshot(self.pool))
        self.assertEqual(failed["coverage"], "failed")
        self.assertEqual(failed["cases"][0]["status"], "unknown")
        self.assertFalse(failed["available"] or failed["catchingUp"])
        self.assertEqual(inc.snapshot(self.other)["coverage"], "pending")
        self.run_page([rows[-1]], t + 600)
        with patch.object(inc.time, "time", return_value=t + 600):
            quiet = inc.snapshot(self.pool)
            self.assertEqual(quiet["coverage"], "current")
            self.assertEqual(quiet["cases"][0]["status"], "waiting")
            self.assertIsNone(quiet["confirmedAt"])
        self.assertEqual([e["status"] for e in ops.snapshot()["events"]], ["active"])

    def test_overload_seeks_recent_data_without_joining_the_two_segments(self):
        t = self.now
        for rate, batch in ((24, 1024), (2, 40)):
            state = {}
            base = t - 1000
            start_indexes = []

            def source(unit, cursor, since, until, timeout, *, newest=False):
                self.assertEqual(unit, UNIT)
                start = int(cursor.split("=")[-1]) if cursor else (since - base) * rate
                start = max(0, start)
                end = (min(until, t + 360) - base) * rate
                if newest:
                    start = max(start, end - batch)
                start_indexes.append(start)
                stop = min(start + batch + int(bool(cursor)), end)
                rows = []
                for idx in range(start, stop):
                    code = 503 if idx < 3 else 429 if idx < (t - base) * rate else 200
                    rows.append(line(base + idx // rate, idx, code))
                return (rows[::-1] if newest else rows), stop < end

            with patch.object(inc, "journal", side_effect=source) as read:
                for minute in range(7):
                    now = t + minute * 60
                    inc.advance(self.pool, state, now, 0.4)
                    self.assertEqual(read.call_count, minute + 1)
                    self.assertEqual(bool(state.get("shortened")), minute == 6)
                self.assertEqual(start_indexes[:6], [0, *[i * batch - 1 for i in range(1, 6)]])
                self.assertEqual(start_indexes[-1], (t + 360 - base) * rate - batch)
                inc.advance(self.pool, state, t + 420, 0.4)
            value = inc.for_pool(inc.present(state, t + 420))
            self.assertTrue(value["hasGap"] and value["partial"] and value["shortened"])
            self.assertTrue(value["available"])
            self.assertFalse(value["limited"])
            self.assertEqual(value["cases"][0]["status"], "unknown")
            self.assertNotIn("recoveredAt", value["cases"][0])
            self.assertEqual(value["cases"][0]["requests"], 3)
            inc._expire(state, t + 421)
            self.assertNotIn("shortened", state)

    def test_dense_rolling_cutoff_does_not_restart_from_the_first_line(self):
        t = self.now
        base = t - inc.DAY
        state = {}
        starts = []

        def page(unit, cursor, since, until, timeout, *, newest=False):
            start = int(cursor.split("=")[-1]) if cursor else (since - base) * 24
            end = (until - base) * 24
            if newest:
                start = end - 1025
            starts.append(start)
            rows = [line(base + i // 24, i) for i in range(start, min(end, start + 1026))]
            return (rows[::-1] if newest else rows), False

        with patch.object(inc, "journal", side_effect=page):
            for i in range(7):
                inc.advance(self.pool, state, t + 60 * i, 0.4)
        self.assertEqual(starts[:6], [0, 1023, 2047, 3071, 4095, 5119])
        result = inc.present(state, t + 360)
        self.assertTrue(result["shortened"])
        self.assertEqual(result["coverage"], "current")
        self.assertEqual(result["through"], t + 360)
        self.assertEqual(result["start"], t + 317)

    def test_slow_backfill_retains_the_quiet_tail_and_exact_cursor_overlap(self):
        t = self.now
        for last_at in (t - 5, t - 600):
            with self.subTest(last_at=last_at):
                state = {}
                rows = [line(t - 600, i, message="startup") for i in range(6144)]
                rows.extend(line(last_at, i, 503) for i in range(6144, 6147))

                def read(cmd, end, limit):
                    if "--reverse" in cmd:
                        self.assertIn("--lines=1025", cmd)
                        self.assertIn(f"--since=@{t - 600}", cmd)
                        self.assertIn(f"--until=@{t + 360}", cmd)
                        page = rows[:-1026:-1]
                    else:
                        self.assertIn("--lines=+1026", cmd)
                        start = int(state["cursor"].split("=")[-1]) if "cursor" in state else 0
                        page = rows[start : start + 1026]
                    return page, False, sum(map(len, page))

                with patch.object(inc, "_page", side_effect=read) as journal:
                    for i in range(7):
                        inc.advance(self.pool, state, t + 60 * i, 0.4)
                    self.assertEqual(journal.call_count, 7)
                summary = inc.for_pool(inc.present(state, t + 360))
                self.assertEqual(summary["coverage"], "current")
                self.assertFalse(summary["shortened"] or summary["hasGap"])
                self.assertEqual(summary["cases"][0]["codes"], {"503": 3})
                self.assertEqual(state["cursor"], "s=abc;i=6146")

    def test_reverse_overflow_only_skips_an_identifiable_record(self):
        t = self.now
        meta = json.loads(line(t - 1, 999))
        meta.pop("MESSAGE")
        with patch.object(
            inc, "_page", side_effect=[([], True, 65536), ([json.dumps(meta).encode()], False, 160)]
        ) as read:
            rows, truncated = inc.journal(UNIT, None, t - 60, t, 0.4, newest=True)
        self.assertTrue(truncated)
        self.assertEqual(inc._record(rows[0], UNIT), ("s=abc;i=999", (t - 1) * 1000000, None))
        cmd = read.call_args.args[0]
        self.assertIn("--reverse", cmd)
        self.assertIn("--lines=1", cmd)
        self.assertIn("--output-fields=_SYSTEMD_UNIT,_TRANSPORT", cmd)

    def test_busy_storage_does_not_consume_events(self):
        with ops.db() as db:
            db.execute("BEGIN EXCLUSIVE")
            with patch.object(inc, "journal") as read:
                inc.poll([self.pool])
                self.assertFalse(inc.snapshot(self.pool)["available"])
            read.assert_not_called()
        self.run_page([line(self.now - 2, 1)])
        self.assertTrue(inc.snapshot(self.pool)["available"])

    def test_oversize_record_is_skipped_only_with_verified_metadata(self):
        t = self.now
        rows = [line(t - 1, i, 500) for i in range(1, 7)]
        meta = []
        for raw in rows:
            entry = json.loads(raw)
            entry.pop("MESSAGE")
            meta.append(json.dumps(entry).encode())
        # The first data page ends inside row 3. The next fits the inclusive
        # anchor only. Then row 3 itself becomes the oversize anchor.
        pages = [
            (rows[:2], True, 800_000),
            (rows[1:2], True, 900_000),
            (meta[1:3], False, 512),
            ([], True, 65536),
            (meta[2:4], False, 512),
            (rows[3:], False, 1024),
        ]
        state = {}
        with patch.object(inc, "_page", side_effect=pages) as read:
            for i in (2, 3, 6):
                inc.advance(self.pool, state, t, 0.5)
                self.assertEqual(state["cursor"], f"s=abc;i={i}")
        self.assertEqual(read.call_count, 6)
        self.assertIn("--cursor=s=abc;i=4", read.call_args.args[0])
        self.assertNotIn(
            "--output-fields=MESSAGE,_SYSTEMD_UNIT,_TRANSPORT", read.call_args_list[2].args[0]
        )
        value = inc.present(state, t)
        self.assertTrue(value["partial"])
        self.assertFalse(value["catchingUp"])
        self.assertEqual(value["cases"][0]["requests"], 3)

    @unittest.skipUnless(os.name == "posix", "The journal reader uses POSIX pipes")
    def test_bounded_pipe_discards_fragments_and_reaps_timeouts(self):
        def read(code, bound, seconds=4):
            return inc._page([sys.executable, "-I", "-c", code], time.monotonic() + seconds, bound)

        self.assertEqual(read("print('ok')", 32), ([b"ok"], False, 3))
        lines, more, size = read("print('ok'); print('x'*1500000)", inc.MAX_BYTES)
        self.assertEqual((lines, more, size), ([b"ok"], True, inc.MAX_BYTES))
        with self.assertRaises(ValueError):
            read("print('ok',end='')", 32)
        with self.assertRaises(OSError):
            read("print('ok'); raise SystemExit(1)", 32)
        created = []
        create = subprocess.Popen

        def capture(*args, **kwargs):
            created.append(create(*args, **kwargs))
            return created[-1]

        with (
            patch.object(inc.subprocess, "Popen", side_effect=capture),
            self.assertRaises(TimeoutError),
        ):
            read("import time;print('ok',flush=True);time.sleep(5)", 32, 0.2)
        self.assertIsNotNone(created[0].poll())
        self.assertTrue(created[0].stdout.closed)

    def test_fair_rotation_and_no_write_lock_during_journal_reads(self):
        pools = [dict(self.pool, slug=f"demo{i}") for i in range(7)]
        times = []
        tick = [0]

        def slow(cfg, now, timeout):
            times.append(cfg["slug"])
            self.assertLessEqual(timeout, 0.8)
            tick[0] += timeout

        with (
            patch.object(inc, "collect", side_effect=slow),
            patch.object(inc.time, "monotonic", side_effect=lambda: tick[0]),
        ):
            for minute in range(7):
                with patch.object(inc.time, "time", return_value=self.now + minute * 60):
                    inc.poll(pools)
        self.assertEqual([times.count(cfg["slug"]) for cfg in pools], [4] * 7)
        with ops.db() as other:

            def read(*args):
                other.execute("BEGIN IMMEDIATE")
                other.rollback()
                return [line(self.now - 10, 1)], False

            with patch.object(inc, "journal", side_effect=read):
                inc.collect(self.pool, self.now, 0.5)
        self.assertTrue(inc.snapshot(self.pool)["available"])

    def test_same_second_boundary_uses_cursor_not_time_or_request_id(self):
        t = self.now
        rows = [line(t - 20, i, 503) for i in range(inc.PAGE * 2 + 1)]
        self.run_page(rows[: inc.PAGE + 1])
        self.run_page(rows[inc.PAGE - 1 :])
        self.run_page(rows[2 * inc.PAGE - 1 :])
        self.run_page(rows[-1:])
        self.assertEqual(inc.snapshot(self.pool)["cases"][0]["failures"], len(rows))

    def test_failed_atomic_commit_and_timeout_recover_without_recount(self):
        t = self.now
        self.run_page([line(t - 10, 0)], t - 8)
        rows = [line(t - 10, 0)] + [line(t - 3, i, 500) for i in range(1, 4)]
        with patch.object(ops, "_event", side_effect=sqlite3.OperationalError):
            with self.assertRaises(sqlite3.OperationalError):
                self.run_page(rows)
        self.assertEqual(inc.snapshot(self.pool)["cases"], [])
        self.assertEqual(self.run_page(rows)[1], "s=abc;i=0")
        with patch.object(inc, "journal", side_effect=TimeoutError):
            inc.collect(self.pool, t, 0.1)
        self.assertFalse(inc.snapshot(self.pool)["available"])
        self.assertEqual(self.run_page(rows[3:])[1], "s=abc;i=3")
        self.assertEqual(inc.snapshot(self.pool)["cases"][0]["requests"], 3)
        self.assertEqual(len(ops.snapshot()["events"]), 1)

    def test_slow_pool_does_not_block_other_pool_or_publish_raw_errors(self):
        def read(unit, *args):
            if unit == UNIT:
                raise OSError("private-data")
            return [line(self.now - 1, 1, unit=unit)], False

        with patch.object(inc, "journal", side_effect=read):
            inc.poll([self.pool, self.other])
        self.assertFalse(inc.snapshot(self.pool)["available"])
        self.assertTrue(inc.snapshot(self.other)["available"])
        self.assertNotIn("private-data", json.dumps(inc.snapshot(self.pool)))
        for bad in ([b"{"], [line(self.now - 3, "a", unit="ocean.service")], [b"x" * 65536]):
            self.run_page(bad)
            self.assertFalse(inc.snapshot(self.pool)["available"])

    def test_exact_logger_envelope_and_wait_whitelist(self):
        post = json.loads(line(self.now, 1))["MESSAGE"]
        for route in (
            "responses",
            "responses/compact",
            "chat/completions",
            "completions",
            "messages",
        ):
            self.assertEqual(inc.parse(post.replace(PATH, "/v1/" + route)), (200, None))
        for fake in (
            post.replace("POST", "GET"),
            post + "?extra",
            post + "\nextra",
            post.replace(PATH, "/v1/admin"),
            "err=" + post,
            HEADER + "502 | 9ms | upstream execution failed: " + post,
            None,
        ):
            self.assertEqual(inc.parse(fake), (None, None))
        for value, expected in [
            ({"retry-after": "12"}, 12),
            ({"retry-after-ms": 1500}, 2),
            ({"Retry-After": 0}, None),
            ({"retry-after": "12", "retry-after-ms": "10"}, None),
            ({"other": "9999"}, None),
            ({"retry-after": "99999999"}, None),
        ]:
            message = (
                HEADER
                + "502 | 3s | upstream execution failed: x err="
                + json.dumps({"error": {"headers": value}})
            )
            self.assertEqual(inc.parse(message), (None, expected))

    def stack(self, **kw):
        return {"id": self.pool["id"], "name": self.pool["name"], "checks": [], **kw}

    def test_pool_rename_loss_of_evidence_and_positive_recovery(self):
        def observe(stack):
            alerts = server.build_alerts([stack], [])
            ops._observe_alerts(alerts, sources=server.alert_sources([stack]))
            return [e["status"] for e in ops.snapshot()["events"]]

        failing = self.stack(
            checks=[server.make_check("unit", "systemd", False)],
            recentHealth=dict(available=True, errorEvents=2, lastError={"at": self.now - 25}),
        )
        self.assertEqual(observe(failing), ["active"] * 2)
        self.assertEqual(observe(dict(failing, name="Renamed")), ["active"] * 2)
        self.assertEqual(observe(self.stack(unavailable=True)), ["active"] * 2)
        up = self.stack(
            checks=[server.make_check("unit", "systemd", True)],
            recentHealth=dict(available=True, errorEvents=0),
        )
        self.assertEqual(observe(up), ["resolved", "active", "active"])
        self.assertEqual(
            observe(dict(up, serviceHistory={"confirmedAt": self.now})),
            ["resolved"] * 2 + ["active"] * 2,
        )

    def test_host_disabled_still_projects_bound_local_prices_without_reading_logs(self):
        from dataclasses import replace
        from cpa_deck.managed import price_jobs

        cfg = self.pool
        features = replace(
            server.F, host=False, prices=True, maintenance=True, scheduled_updates=True
        )
        price = dict(stale=True, source="scheduled", available=7, covered=6, private="hidden")
        for bound in (False, True):
            site = replace(server.CONFIG.site, price_time="02:35:00" if bound else "")
            with (
                patch.object(
                    server, "CONFIG", replace(server.CONFIG, site=site, features=features)
                ),
                patch.object(server, "F", features),
                patch.object(server, "run_cmd") as external,
                patch.object(inc, "snapshot") as history,
                patch.object(server, "build_cliproxy_stack", return_value=self.stack()),
                patch.object(price_jobs, "results", return_value={"spruce": price}) as read,
            ):
                stack, _, _ = server.get_pool_status(cfg, context=server.new_status_collection())
                public = server.public_stack_status(stack)
                local = server.pool_stack(stack, cfg)
                self.assertNotIn("billingRefresh", public)
                self.assertNotIn("serviceHistory", local)
                self.assertEqual(read.call_count, int(bound))
                if bound:
                    self.assertEqual(
                        local["billingRefresh"],
                        dict(stale=True, source="scheduled", available=7, covered=6, pending=[]),
                    )
                else:
                    self.assertNotIn("billingRefresh", local)
                history.assert_not_called()
                external.assert_not_called()

    def test_external_price_rows_must_match_generation_time_and_invocation(self):
        from cpa_deck.managed import price_jobs

        t = self.now

        def iso(at):
            return datetime.fromtimestamp(at, timezone.utc).isoformat()

        def good(slug, at):
            return dict(
                pool=slug,
                status="passed",
                after=dict(fetched_at=iso(at)),
                priceSync=dict(status="passed", unpricedModels=[], advertisedModels=5),
            )

        def report(at, run, *pools, complete=True):
            job = dict(
                scope=price_jobs.REPORT, pools=pools, status="passed" if complete else "incomplete"
            )
            return json.dumps(
                {
                    "__REALTIME_TIMESTAMP": str(at * 1000000),
                    "MESSAGE": json.dumps(job),
                    "_SYSTEMD_INVOCATION_ID": run,
                }
            )

        def read(*messages):
            with patch.object(server, "run_cmd", return_value=(True, "\n".join(messages), "", 0)):
                return server.read_billing_refresh()

        failed = json.dumps(
            {
                "__REALTIME_TIMESTAMP": str(t * 1000000),
                "MESSAGE_ID": "d9b373ed55a64feb8242e02dbe79a49c",
                "INVOCATION_ID": "two",
            }
        )
        self.enterContext(patch.object(price_jobs, "configured", return_value=False))
        self.enterContext(
            patch.object(
                server,
                "CLIPROXY_STACKS",
                [dict(self.pool, billingIntroducedAt=iso(t - 3600)), self.other],
            )
        )
        old = report(t - 3700, "one", good("spruce", t - 3701), good("ocean", t - 29 * 3600))
        self.assertNotIn("spruce", read(old))
        current = good("spruce", t - 15)
        for rows in ([current, current], [good("spruce", t - 3601)], [good("spruce", t - 4)]):
            self.assertNotIn("spruce", read(report(t - 10, "two", *rows)))
        result = read(old, failed, report(t - 10, "two", current, complete=False))
        self.assertEqual(result["spruce"]["covered"], 5)
        self.assertEqual(result["spruce"]["source"], "external")
        self.assertIsNone(result["spruce"]["sampledAt"])
        other = result["ocean"]
        self.assertFalse(other["ok"])
        self.assertTrue(other["stale"])
        self.assertEqual(other["refreshedAt"], t - 29 * 3600)
        self.assertIsNone(other["covered"])
        self.assertFalse(
            read(failed, report(t - 10, "other", current, complete=False))["spruce"]["ok"]
        )

    def test_unclassified_old_alerts_are_never_resolved_by_missing_data(self):
        target = self.pool["id"]
        ops._observe_alerts([dict(target=target, title="Legacy", scope="Example")])
        ops._observe_alerts([], sources=server.alert_sources([self.stack()]))
        self.assertEqual([e["status"] for e in ops.snapshot()["events"]], ["active"])
        with ops.db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM alerts").fetchone()[0], 0)
        rows = [
            dict(kind="billing_membership", pool=target, status=status, detail="private-data")
            for status in ("failed", "resolved")
        ]
        subset = server.pool_operations_snapshot(self.pool, dict(events=rows))
        subset = server.pool_operations_snapshot(self.pool, subset)
        self.assertEqual([r["category"] for r in subset["events"]], ["membership"] * 2)
        self.assertEqual([r["status"] for r in subset["events"]], ["active", "resolved"])
        self.assertNotIn("private-data", str(subset))

    def test_pool_events_and_snapshots_exclude_foreign_fields(self):
        event = dict(
            kind="alert",
            title="private-data",
            detail="private-data",
            operationId="private-data",
            createdAt=self.now,
            pool=self.pool["id"],
            status="active",
            category="upstream",
        )
        rows = [
            event,
            dict(event, status="resolved", category="private-data"),
            dict(event, pool=self.other["id"]),
            dict(event, pool="host"),
            dict(event, poolRef="different"),
        ]
        projected = server.pool_operations_snapshot(self.pool, {"ok": True, "events": rows})
        self.assertEqual(
            [(r["kind"], r["status"]) for r in projected["events"]],
            [("alert", "active"), ("alert", "resolved")],
        )
        self.assertNotIn("private-data", json.dumps(projected))
        self.assertNotIn("operationId", json.dumps(projected))
        self.assertEqual(
            server.pool_operations_snapshot(self.pool, projected)["events"], projected["events"]
        )
        bad = {
            "private-data": True,
            "cursor": "private-data",
            "coverage": "private-data",
            "processedAt": "private-data",
            "lagMinutes": True,
            "cases": [
                dict(
                    start=42,
                    status="private-data",
                    codes={"private-data": 8, "503": 3},
                    requests="private-data",
                    any="private-data",
                )
            ],
        }
        result = inc.for_pool(deepcopy(bad))
        self.assertNotIn("private-data", json.dumps(result))
        self.assertEqual(result["cases"][0]["codes"], {"503": 3})
        self.assertEqual(result["cases"][0]["status"], "unknown")
