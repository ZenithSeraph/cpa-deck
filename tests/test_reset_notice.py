"""Synthetic TiboSay responses only. No network, user credentials or X posts."""

from contextlib import contextmanager
from datetime import datetime, timezone
from email.message import Message
import gzip
import json
from pathlib import Path
import socket
import sqlite3
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import Mock, patch

from cpa_deck import config, reset_notice as notices
from cpa_deck.managed import settings
from cpa_deck.pool_display import Choice, PoolDisplay, WeeklyVisibility
from tests.managed_support import config_text


NOW = 1800000000


def identity(value):
    return value


def utc(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat().replace("+00:00", ".000Z")


def example():
    return {
        "meta": {"api_version": "v1", "generated_at": utc(NOW)},
        "data": {
            "scheduled_reset": {
                "status": "scheduled",
                "reset_type": "regular",
                "cycle_id": "new",
                "announced_at": utc(NOW - 3600),
                "scheduled_for": utc(NOW + 3600),
                "source": {"type": "x_post", "author": "thsottiaux"},
                "text": "NEVER_DISPLAY",
            },
            "latest_reset": {
                "status": "executed",
                "cycle_id": "old",
                "announced_at": utc(NOW - 7200),
            },
            "oracle": {"scheduledOverdue": False, "scheduledForUtc": utc(NOW + 3600)},
            "radar": [{"text": "NEVER_DISPLAY"}],
        },
    }


def parse(value):
    return notices.announced_by(json.dumps(value).encode(), NOW)


class ResetNoticeTests(unittest.TestCase):
    def test_preferences_create_no_table_until_a_change_and_fail_closed(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "prefs.db"

            @contextmanager
            def database():
                db = sqlite3.connect(path)
                try:
                    with db:
                        yield db
                finally:
                    db.close()

            feed = notices.ResetNotices(database)
            scope, pool, auth = "ref-a", "8317", "actor"
            other = "ref-b"
            first = feed.choice(scope)
            self.assertTrue(first.enabled)
            same = feed.control(scope, first, pool, auth)
            allow = Mock(return_value=True)
            self.assertEqual(feed.save(scope, pool, same, auth, allow), 200)
            denial = Mock(side_effect=[True, True, False])
            off = dict(same, enabled=False)
            self.assertEqual(feed.save(scope, pool, off, auth, denial), 403)
            with database() as db:
                self.assertFalse(db.execute("SELECT name FROM sqlite_master").fetchall())
            self.assertEqual(feed.save(scope, pool, off, auth, allow), 200)
            self.assertFalse(feed.current(scope, first))
            disabled = feed.choice(scope)
            self.assertFalse(disabled.enabled)
            with patch.object(notices.threading, "Thread") as thread:
                feed.refresh_if_due(scope, first)
                feed.refresh_if_due(scope, disabled)
                thread.assert_not_called()
            self.assertFalse(notices.ResetNotices(database).choice(scope).enabled)
            self.assertTrue(feed.choice(other).enabled)
            with patch.object(feed, "database", side_effect=OSError) as broken:
                for _ in range(10):
                    self.assertEqual(feed.choice(scope), disabled)
                broken.assert_not_called()
                self.assertIsNone(feed.choice("new"))
                self.assertEqual(feed.save(scope, pool, same, auth, allow), 503)
                self.assertIsNone(feed.choice(scope))
            self.assertEqual(feed.choice(scope), disabled)
            on = dict(feed.control(scope, disabled, pool, auth), enabled=True)
            self.assertEqual(feed.save(other, pool, on, auth, allow), 409)
            self.assertEqual(feed.save(scope, pool, on, auth, allow), 200)
            self.assertEqual(feed.save(scope, pool, off, auth, allow), 409)
            self.assertTrue(feed.choice(scope).enabled)
            with patch.object(notices.threading, "Thread") as thread:
                feed.refresh_if_due(scope, first)
                thread.assert_not_called()
                feed.refresh_if_due(other, feed.choice(other))
                feed.refresh_if_due(scope, feed.choice(scope))
                thread.return_value.start.assert_called_once_with()
            with database() as db:
                db.execute("UPDATE reset_notice_settings SET revision='invalid'")
            restarted = notices.ResetNotices(database)
            self.assertIsNone(restarted.choice(scope))
            self.assertEqual(restarted.save(scope, pool, off, auth, allow), 503)
            self.assertTrue(restarted.choice(other).enabled)

    def test_slow_save_holds_only_the_changing_pool_and_never_starts_a_stale_lookup(self):
        started = threading.Event()
        release = threading.Event()

        class SlowCommit(sqlite3.Connection):
            def commit(self):
                started.set()
                if not release.wait(3):
                    raise sqlite3.OperationalError("commit not released")
                super().commit()

        with TemporaryDirectory() as folder:
            path = Path(folder) / "slow.db"

            @contextmanager
            def database():
                db = sqlite3.connect(path, factory=SlowCommit)
                try:
                    with db:
                        yield db
                finally:
                    db.close()

            feed = notices.ResetNotices(database)
            original, other = feed.choice("a"), feed.choice("b")
            command = feed.control("a", original, "8317", "actor")
            command["enabled"] = False
            results = []

            def save():
                results.append(feed.save("a", "8317", command, "actor", lambda: True))

            writer = threading.Thread(target=save)
            writer.start()
            try:
                self.assertTrue(started.wait(2))
                self.assertEqual(feed.choice("b"), other)
                self.assertIsNone(feed.choice("a"))
                with patch.object(notices.threading, "Thread") as task:
                    feed.refresh_if_due("a", original)
                    task.assert_not_called()
                    feed.refresh_if_due("b", other)
                    task.return_value.start.assert_called_once_with()
                self.assertFalse(results)
            finally:
                release.set()
                writer.join(4)
            self.assertEqual(results, [200])
            self.assertFalse(feed.choice("a").enabled)

    def test_weekly_choice_is_independent_persistent_and_never_in_public_responses(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "choices.db"

            @contextmanager
            def database():
                db = sqlite3.connect(path)
                try:
                    yield db
                finally:
                    db.close()

            feed = notices.ResetNotices(database)
            weekly = WeeklyVisibility(database)
            first = PoolDisplay("a", feed, weekly)
            controls = first.project({}, admin=("1", "user"))
            public = {"stacks": [{"weeklyQuota": {"groups": [1]}, "name": "Example"}]}
            hidden = {"stacks": [{"name": "Example"}]}
            body = dict(controls["weeklyVisibility"], enabled=False)
            self.assertEqual(feed.save("a", "1", body, "user", lambda: True), 409)
            self.assertEqual(weekly.save("a", "1", body, "user", lambda: True), 200)
            self.assertEqual(first.project(public), hidden)
            self.assertTrue(feed.choice("a").enabled)
            self.assertTrue(weekly.choice("b").enabled)
            self.assertFalse(WeeklyVisibility(database).choice("a").enabled)
            with database() as db:
                db.execute("UPDATE reset_notice_settings SET revision='broken'")
                db.commit()
            broken = PoolDisplay("a", None, WeeklyVisibility(database))
            self.assertEqual(broken.project(public), hidden)
            self.assertEqual(broken.project({}, admin=("1", "user")), {})
            self.assertIn("weeklyQuota", public["stacks"][0])

    def test_overlapping_display_changes_during_encoding_never_resurrect_public_data(self):
        feed = notices.ResetNotices()
        weekly = WeeklyVisibility()
        feed.choices["a"] = weekly.choices["a"] = Choice(True, "")
        feed._finish(int(notices.time.time()) + 600)
        public = {"stacks": [{"poolStatus": "online", "weeklyQuota": {"groups": [1]}}]}
        for order in ((weekly, feed), (feed, weekly)):
            feed.choices["a"] = weekly.choices["a"] = Choice(True, "")
            changes = list(order)

            def encode(data):
                raw = json.dumps(data)
                if changes:
                    changes.pop().choices["a"] = Choice(False, "off")
                return raw

            with patch.object(feed, "refresh_if_due") as refresh:
                raw = PoolDisplay("a", feed, weekly).response(public, encode)
                self.assertEqual(json.loads(raw), {"stacks": [{"poolStatus": "online"}]})
                refresh.assert_not_called()
            self.assertIn("weeklyQuota", public["stacks"][0])

    def test_both_site_switches_are_opt_in_booleans(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "test.toml"
            base = (
                '[site]\nadmin_host="admin.example.com"\nteam="example"\n'
                + 'audience="'
                + "0123456789abcdef" * 4
                + '"\nstate='
                + json.dumps(folder)
                + "\n"
            )
            pool = '[[pools]]\nid="spruce"\nname="Spruce"\nport=8317\nmanagement_file="mock"\n'

            def standalone(line):
                path.write_text(base + line + pool, encoding="utf8")
                with patch.object(config, "credential", return_value="mock"):
                    return config.load(path).tibosay

            def managed(line):
                return settings.parse((config_text() + line).encode(), str(path)).site.tibosay

            for read in (managed, standalone):
                self.assertIs(read(""), False)
                self.assertIs(read("tibosay = false\n"), False)
                self.assertIs(read("tibosay = true\n"), True)
                for value in ('"true"', "1", '["https://example.com"]'):
                    with self.assertRaises(ValueError):
                        read(f"tibosay = {value}\n")

    def test_only_a_current_regular_announcement_has_a_deadline(self):
        row = example()
        self.assertEqual(parse(row), NOW + 3600)
        row["data"].pop("oracle")
        self.assertEqual(parse(row), NOW + 3600)
        for field, value in (
            ("status", "executed"),
            ("status", "predicted"),
            ("reset_type", "banked"),
            ("reset_type", None),
            ("source", {"type": "observed", "author": "thsottiaux"}),
            ("source", {"type": "x_post", "author": "someone_else"}),
            ("source", {}),
            ("cycle_id", "old"),
            ("announced_at", utc(NOW + 600)),
            ("scheduled_for", utc(NOW)),
            ("scheduled_for", utc(NOW - 360)),
            ("scheduled_for", "2028-02-30T15:30:00Z"),
            ("scheduled_for", "2030-01-01T12:34:00"),
            ("scheduled_for", True),
        ):
            with self.subTest(field=field, value=value):
                report = example()
                report["data"].pop("oracle")
                report["data"]["scheduled_reset"][field] = value
                self.assertIsNone(parse(report))

    def test_forecast_watch_and_stale_or_inconsistent_data_never_trigger(self):
        for field, value in (
            ("scheduled_reset", None),
            ("scheduled_reset", {"status": "scheduled"}),
            ("latest_reset", {"status": "executed", "announced_at": utc(NOW - 1)}),
            ("oracle", {"scheduledOverdue": True}),
            ("oracle", {"scheduledForUtc": utc(NOW + 30)}),
        ):
            report = example()
            report["data"][field] = value
            report["data"]["active_watch"] = {"scheduled_for": utc(NOW + 1)}
            self.assertIsNone(parse(report))
        for change in ({"api_version": "v2"}, {"generated_at": utc(NOW - 1000)}):
            report = example()
            report["meta"].update(change)
            self.assertIsNone(parse(report))
        duplicate = b'{"meta":null,' + json.dumps(example()).encode()[1:]
        for raw in (duplicate, b"{", b"[]", b"\xff", b" " * notices.LIMIT + b"{}"):
            self.assertIsNone(notices.announced_by(raw, NOW))

    def test_fixed_destination_bounded_identity_and_gzip_no_redirects_or_secrets(self):
        plain = json.dumps(example()).encode()
        huge = b" " * notices.LIMIT + plain
        for status, encoding, body, valid in (
            (200, "identity", plain, True),
            (200, "gzip", gzip.compress(plain), True),
            (200, "gzip", gzip.compress(huge), False),
            (200, "identity", huge, False),
            (200, "br", plain, False),
            (302, "identity", plain, False),
            (429, "identity", plain, False),
        ):
            with (
                self.subTest(status=status, encoding=encoding, size=len(body)),
                patch.object(notices, "HTTPSConnection") as tls,
                patch.object(notices.time, "time", return_value=NOW),
            ):
                conn = tls.return_value
                response = conn.getresponse.return_value
                response.status = status
                response.headers = Message()
                response.headers["Content-Type"] = "application/json; charset=utf-8"
                response.getheader.return_value = encoding
                response.length = len(body)
                response.read.return_value = body
                self.assertEqual(notices._read(), NOW + 3600 if valid else None)
                tls.assert_called_once_with("tibosay.com", timeout=4)
                conn.request.assert_called_once_with(
                    "GET",
                    "/api/codex/v1/status",
                    headers={"Accept": "application/json", "Accept-Encoding": "gzip"},
                )
                conn.close.assert_called_once()
                if status != 200 or len(body) > notices.LIMIT:
                    response.read.assert_not_called()

    def test_slow_headers_body_and_connection_expiry(self):
        # A read timeout is an inactivity limit. Also reject a complete but late body.
        plain = json.dumps(example()).encode()
        for phase in ("connect", "headers", "body", "truncated", "closed"):
            with (
                self.subTest(phase=phase),
                patch.object(notices, "HTTPSConnection") as tls,
                patch.object(notices.threading, "Timer") as timer,
                patch.object(notices.time, "monotonic", return_value=100) as clock,
                patch.object(notices.time, "time", return_value=NOW),
            ):
                conn = tls.return_value
                response = Mock(status=200, headers=Message(), length=len(plain))
                response.headers["Content-Type"] = "application/json"
                response.getheader.return_value = "identity"

                def expire():
                    clock.return_value += notices.READ_BUDGET
                    _, stop = timer.call_args.args
                    stop(*timer.call_args.kwargs["args"])

                def request(*args, **kwargs):
                    clock.return_value += notices.READ_BUDGET if phase == "connect" else 1

                def headers():
                    if phase == "headers":
                        expire()
                    return response

                def body(size):
                    self.assertEqual(size, notices.LIMIT + 1)
                    if phase == "closed":
                        conn.sock.shutdown.side_effect = OSError
                    if phase in ("body", "closed"):
                        expire()
                    return plain[:-1] if phase == "truncated" else plain

                conn.request.side_effect = request
                conn.getresponse.side_effect = headers
                response.read.side_effect = body
                self.assertIsNone(notices._read())
                conn.close.assert_called_once()
                if phase == "connect":
                    timer.assert_not_called()
                    conn.getresponse.assert_not_called()
                    continue
                self.assertEqual(timer.call_args.args[0], notices.READ_BUDGET - 1)
                timer.return_value.start.assert_called_once()
                timer.return_value.cancel.assert_called_once()
                response.close.assert_called_once()
                if phase != "truncated":
                    conn.sock.shutdown.assert_called_once_with(socket.SHUT_RDWR)
                if phase == "headers":
                    response.read.assert_not_called()

    def test_one_nonblocking_refresh_for_all_pools_and_unchanged_status(self):
        feed = notices.ResetNotices()
        choice = Choice(True, "")
        feed.choices.update(a=choice, b=choice, c=Choice(False, "disabled"))
        started = threading.Event()
        release = threading.Event()
        complete = threading.Event()

        def read():
            started.set()
            release.wait(2)
            return NOW + 3600

        finish = feed._finish

        def done(value):
            finish(value)
            complete.set()

        def read_status(key):
            return PoolDisplay(key, feed, None).response(payload, identity)

        payload = {"unchanged": True}
        with (
            patch.object(notices, "_read", side_effect=read) as fetch,
            patch.object(feed, "_finish", side_effect=done),
            patch.object(notices.time, "time", return_value=NOW),
        ):
            try:
                self.assertIs(read_status("c"), payload)
                self.assertFalse(feed.pending)
                self.assertIs(read_status("a"), payload)
                self.assertTrue(started.wait(1))
                for _ in range(30):
                    self.assertIs(read_status("b"), payload)
                self.assertFalse(complete.is_set())
            finally:
                release.set()
            self.assertTrue(complete.wait(2))
            for _ in range(30):
                result = read_status("b")
                self.assertTrue(result["unchanged"])
                self.assertEqual(set(result["codexReset"]), {"by", "validFor"})
                self.assertEqual(result["codexReset"]["by"], NOW + 3600)
            fetch.assert_called_once_with()
            self.assertEqual(payload, {"unchanged": True})

    def test_expiry_failures_and_retry_budget_are_independent_of_pool_data(self):
        feed = notices.ResetNotices()
        payload = {"ok": True}
        choice = Choice(True, "")
        feed.choices["a"] = choice

        def status():
            return PoolDisplay("a", feed, None).response(payload, identity)

        with (
            patch.object(notices.time, "time", return_value=NOW) as clock,
            patch.object(notices.time, "monotonic", return_value=10) as tick,
            patch.object(notices.threading, "Thread") as thread,
        ):
            feed._finish(NOW + 40)
            self.assertEqual(status()["codexReset"]["validFor"], 40)
            clock.return_value += 40
            self.assertIs(status(), payload)
            thread.assert_not_called()
            feed._finish(NOW + 3600)
            tick.return_value += notices.INTERVAL + notices.GRACE
            self.assertIs(status(), payload)
            thread.return_value.start.assert_called_once_with()
            with patch.object(notices, "_read", side_effect=TimeoutError):
                feed._refresh()
            self.assertIs(status(), payload)
            thread.assert_called_once()
            tick.return_value += notices.INTERVAL
            thread.return_value.start = Mock(side_effect=RuntimeError)
            self.assertIs(status(), payload)
            self.assertFalse(feed.pending)
            self.assertIs(status(), payload)
            self.assertEqual(thread.call_count, 2)
