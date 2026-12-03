"""Is a weekly report due? Used by radar.yml and the watchdog instead of trusting the cron that fired.

GitHub delays scheduled runs by hours and sometimes drops them, so a step gated on `github.event.schedule` skipped the mid-week
refresh whenever its own cron was lost. Instead the report is due when the newest slot (Mon / Thu 00:30 JST) is later than the last report,
which also makes any later run catch up.

    python -m analyze.report_due [--last ISO] [--grace-hours H]   -> prints 1 (due) or 0
"""
import argparse
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SLOT_WEEKDAYS = (2, 6)       # Wed and Sun 15:30 UTC = Thu and Mon 00:30 JST (the radar.yml crons)
SLOT_TIME = (15, 30)


def latest_slot(now):
    now = now.astimezone(timezone.utc)
    for back in range(8):
        day = now - timedelta(days=back)
        if day.weekday() in SLOT_WEEKDAYS:
            slot = day.replace(hour=SLOT_TIME[0], minute=SLOT_TIME[1], second=0, microsecond=0)
            if slot <= now:
                return slot
    raise AssertionError("unreachable: a slot exists in any 8-day span")


def parse(ts):
    d = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def is_due(now, last_report, grace=timedelta(0)):
    """True when the newest slot is at least `grace` old and no report was generated since it. No readable last report counts as due."""
    slot = latest_slot(now)
    if now < slot + grace:
        return False
    return last_report is None or parse(last_report) < slot


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--last", help="last_successful_report_at (default: data/trends.json)")
    ap.add_argument("--grace-hours", type=float, default=0)
    a = ap.parse_args(argv)
    last = a.last
    if last is None:
        path = ROOT / "data" / "trends.json"
        last = json.loads(path.read_text(encoding="utf-8")).get("last_successful_report_at") if path.exists() else None
    print(1 if is_due(datetime.now(timezone.utc), last, timedelta(hours=a.grace_hours)) else 0)
    return 0


if __name__ == "__main__":
    sys.exit(main())
