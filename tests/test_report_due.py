import unittest
from datetime import datetime, timedelta, timezone

from analyze import report_due as R


def utc(*a):
    return datetime(*a, tzinfo=timezone.utc)


class ReportDueTest(unittest.TestCase):
    def test_latest_slot_is_the_newest_sunday_or_wednesday_1530(self):
        self.assertEqual(R.latest_slot(utc(2026, 12, 3, 11, 0)), utc(2026, 11, 29, 15, 30) + timedelta(days=3))  # Wed 12/2 15:30
        self.assertEqual(R.latest_slot(utc(2026, 12, 2, 15, 29)), utc(2026, 11, 29, 15, 30))                      # just before Wed's slot
        self.assertEqual(R.latest_slot(utc(2026, 12, 6, 15, 30)), utc(2026, 12, 6, 15, 30))
        self.assertEqual(R.latest_slot(utc(2026, 12, 5, 0, 0)), utc(2026, 12, 2, 15, 30))

    def test_regression_missed_midweek_cron_is_caught_up_by_a_later_run(self):
        # 2026-12-02 15:30Z cron was lost: the Mon 11/30 report is older than the Wed slot, so the next daily run (12/3) must produce it
        last = "2026-11-30T08:14:29+00:00"
        self.assertTrue(R.is_due(utc(2026, 12, 2, 15, 58), last))
        self.assertTrue(R.is_due(utc(2026, 12, 3, 11, 0), last))

    def test_not_due_once_the_slot_is_covered(self):
        self.assertFalse(R.is_due(utc(2026, 12, 3, 11, 0), "2026-12-02T16:10:00+00:00"))
        self.assertFalse(R.is_due(utc(2026, 12, 2, 15, 29), "2026-11-30T08:14:29+00:00"))   # slot not reached yet
        self.assertFalse(R.is_due(utc(2026, 12, 1, 9, 0), "2026-11-30T08:14:29+00:00"))     # Monday report already covers Sunday's slot

    def test_grace_delays_the_alert_and_missing_report_is_due(self):
        last = "2026-11-30T08:14:29Z"
        self.assertFalse(R.is_due(utc(2026, 12, 2, 20, 0), last, timedelta(hours=12)))
        self.assertTrue(R.is_due(utc(2026, 12, 3, 4, 0), last, timedelta(hours=12)))
        self.assertTrue(R.is_due(utc(2026, 12, 3, 4, 0), None))

    def test_naive_timestamp_is_treated_as_utc(self):
        self.assertFalse(R.is_due(utc(2026, 12, 3, 11, 0), "2026-12-02T16:10:00"))


if __name__ == "__main__":
    unittest.main()
