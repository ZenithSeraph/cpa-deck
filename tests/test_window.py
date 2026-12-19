"""Site-local maintenance windows with no sleeps or system tasks."""

from datetime import datetime
import unittest
from unittest.mock import patch
from pathlib import Path
import tempfile

from cpa_deck import maintenance_window as w, schedules
from cpa_deck.managed.maintenance import Rejected


class ClockWindowTests(unittest.TestCase):
    def test_local_time_and_midnight(self):
        def limit(stamp):
            return w.latest(
                "Asia/Tokyo",
                "23:45-00:45",
                15,
                datetime.fromisoformat(stamp + "+09:00").timestamp(),
            )

        self.assertEqual(limit("2026-04-30T23:50"), limit("2026-05-01T00:29"))
        for stamp in ("2026-04-30T23:44", "2026-05-01T00:30", "2026-05-01T00:46"):
            with self.assertRaisesRegex(Rejected, "window"):
                limit(stamp)
        self.assertIsNone(w.latest("UTC", "", 60, 0))
        for bad in (None, False, "3:00-5:00", "03:01-05:00", "23:00-24:00", "12:00-12:00"):
            self.assertFalse(w.valid(bad))

    def test_reserve_accounts_for_dst_and_missing_or_repeated_end(self):
        def us(stamp, window, minutes):
            return w.latest(
                "America/New_York", window, minutes, datetime.fromisoformat(stamp).timestamp()
            )

        with self.assertRaisesRegex(Rejected, "window"):
            us("2026-03-08T01:50-05:00", "00:30-03:10", 25)
        with self.assertRaisesRegex(Rejected, "window"):
            us("2026-03-08T01:10-05:00", "00:30-02:30", 5)
        limit = us("2026-11-01T00:45-04:00", "00:30-01:45", 15)
        self.assertEqual(limit, datetime.fromisoformat("2026-11-01T01:30-04:00").timestamp())
        with self.assertRaisesRegex(Rejected, "window"):
            us("2026-11-01T01:15-05:00", "00:30-01:45", 15)

    def test_window_only_no_systemd_and_untouched_seconds(self):
        times = dict(keeper="02:45:31", deck="05:00:00", prices="03:40:00")
        clock = dict(
            times=times,
            timezone="Etc/UTC",
            deckActive=False,
            window="",
            reserve={"keeper": 20, "prices": 5, "deck": 15},
        )
        request = dict(times=times, timezone=clock["timezone"], window="02:00-04:00")
        desired = schedules.validate(request, clock)
        with self.assertRaisesRegex(Rejected, "window"):
            schedules.validate(dict(request, window="02:00-03:45"), clock)
        with self.assertRaisesRegex(Rejected, "window"):
            schedules.validate(request, dict(clock, deckActive=True))
        with (
            tempfile.TemporaryDirectory() as root,
            patch.object(schedules, "actual", return_value=clock),
            patch.object(schedules, "run") as run,
            patch.object(schedules, "trusted"),
        ):
            folder = Path(root)
            schedules.apply({k: k + ".timer" for k in times}, folder, clock, desired)
            self.assertEqual(schedules.saved(folder), desired)
            run.assert_not_called()
        self.assertEqual(desired["times"]["keeper"], "02:45:31")
