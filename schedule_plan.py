#!/usr/bin/env python3
"""Zero-dependency schedule phase & maintenance gate for british-and-running-collection.

Coordinates Calgary (America/Edmonton) 4-hour staggered slots with
wtj-collections and youtubers-auto-saver with zero slot overlap:
- Before 2027-03-01: 23:11 daily (British + Running at limit 30).
- 2027-03-01 to 2027-03-20: 07:11 (British 40), 15:11 (Running 40), 23:11 (British 25 + Running 25);
  once British catches up, all 3 slots focus on Running at limit 40 (with odd-day 07:11 British maintenance).
- From 2027-03-21 onward: same 3 slots; from 2027-06-21 onward Running boosts to limit 45 if needed.
- Once both groups are caught up: maintenance check every 2 days on odd ordinal days
  (23:11 before 2027-03-01, 07:11 from 2027-03-01 onward).
"""
from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone, tzinfo
import json
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class _EdmontonFallbackTZ(tzinfo):
    """Exact America/Edmonton (MST/MDT) fallback for systems without OS tzdata."""

    def utcoffset(self, dt: Optional[datetime]) -> timedelta:
        return timedelta(hours=-6 if self._is_dst(dt) else -7)

    def dst(self, dt: Optional[datetime]) -> timedelta:
        return timedelta(hours=1 if self._is_dst(dt) else 0)

    def tzname(self, dt: Optional[datetime]) -> str:
        return "MDT" if self._is_dst(dt) else "MST"

    @staticmethod
    def _is_dst(dt: Optional[datetime]) -> bool:
        if dt is None:
            return False
        year = dt.year
        mar1 = date(year, 3, 1)
        second_sun_mar = 1 + ((6 - mar1.weekday()) % 7) + 7
        nov1 = date(year, 11, 1)
        first_sun_nov = 1 + ((6 - nov1.weekday()) % 7)
        naive = dt.replace(tzinfo=None)
        start = datetime(year, 3, second_sun_mar, 2, 0)
        end = datetime(year, 11, first_sun_nov, 2, 0)
        return start <= naive < end


try:
    CALGARY_TZ: tzinfo = ZoneInfo("America/Edmonton")
except ZoneInfoNotFoundError:
    CALGARY_TZ = _EdmontonFallbackTZ()
PHASE_2_START = date(2027, 3, 1)
PHASE_3_START = date(2027, 3, 21)
PHASE_4_START = date(2027, 6, 21)


def read_caught_up(cache_path: str | Path) -> bool:
    path = Path(cache_path)
    if not path.exists():
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return False
    return isinstance(data, dict) and data.get("caught_up") is True


def parse_slot_hour(cron_expr: str, now_utc: datetime) -> int:
    parts = (cron_expr or "").strip().split()
    if len(parts) >= 2 and parts[1].isdigit():
        return int(parts[1])
    return now_utc.astimezone(CALGARY_TZ).hour


def evaluate_british_running_slot(
    cron_expr: str,
    now_utc: Optional[datetime] = None,
    british_caught_up: bool = False,
    running_caught_up: bool = False,
) -> dict:
    current_utc = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    local_dt = current_utc.astimezone(CALGARY_TZ)
    local_day = local_dt.date()
    ord_day = local_day.toordinal()
    slot_hour = parse_slot_hour(cron_expr, current_utc)

    if british_caught_up and running_caught_up:
        maint_hour = 23 if local_day < PHASE_2_START else 7
        if slot_hour == maint_hour and (ord_day % 2 == 1):
            return {
                "active": True,
                "groups": ["british", "running"],
                "batch": 30,
                "scan_pages": 45,
                "reason": f"British & Running maintenance check ({local_day.isoformat()}, {slot_hour:02d}:11 every 2 days)",
            }
        return {
            "active": False,
            "groups": [],
            "batch": 0,
            "scan_pages": 0,
            "reason": f"Both collections caught up; skipping slot {slot_hour:02d}:11 on {local_day.isoformat()}",
        }

    if local_day < PHASE_2_START:
        if slot_hour == 23:
            groups = []
            if not british_caught_up or (ord_day % 2 == 1):
                groups.append("british")
            if not running_caught_up or (ord_day % 2 == 1):
                groups.append("running")
            return {
                "active": True,
                "groups": groups,
                "batch": 30,
                "scan_pages": 45,
                "reason": f"Phase 1 nightly sync ({local_day.isoformat()}, groups={'+'.join(groups)} at limit 30)",
            }
        return {
            "active": False,
            "groups": [],
            "batch": 0,
            "scan_pages": 0,
            "reason": f"Slot {slot_hour:02d}:11 activates starting {PHASE_2_START.isoformat()}",
        }

    if slot_hour not in (7, 15, 23):
        return {
            "active": False,
            "groups": [],
            "batch": 0,
            "scan_pages": 0,
            "reason": f"Slot {slot_hour:02d}:11 is not assigned to British & Running",
        }

    running_batch = 45 if local_day >= PHASE_4_START else 40
    phase_tag = (
        "Phase 4 Jun 21 boost"
        if local_day >= PHASE_4_START
        else ("Phase 3 Mar 21 boost" if local_day >= PHASE_3_START else "Phase 2 Mar 1 boost")
    )

    if not british_caught_up and not running_caught_up:
        if slot_hour == 7:
            return {
                "active": True,
                "groups": ["british"],
                "batch": 40,
                "scan_pages": 45,
                "reason": f"{phase_tag} ({local_day.isoformat()}, 07:11 british at limit 40)",
            }
        if slot_hour == 15:
            return {
                "active": True,
                "groups": ["running"],
                "batch": running_batch,
                "scan_pages": 45,
                "reason": f"{phase_tag} ({local_day.isoformat()}, 15:11 running at limit {running_batch})",
            }
        return {
            "active": True,
            "groups": ["british", "running"],
            "batch": 25,
            "scan_pages": 45,
            "reason": f"{phase_tag} ({local_day.isoformat()}, 23:11 british+running at limit 25 each)",
        }

    if british_caught_up and not running_caught_up:
        groups = ["british", "running"] if (slot_hour == 7 and (ord_day % 2 == 1)) else ["running"]
        return {
            "active": True,
            "groups": groups,
            "batch": running_batch,
            "scan_pages": 45,
            "reason": f"{phase_tag} ({local_day.isoformat()}, {slot_hour:02d}:11 {'+'.join(groups)} at limit {running_batch})",
        }

    # running_caught_up and not british_caught_up
    groups = ["british", "running"] if (slot_hour == 7 and (ord_day % 2 == 1)) else ["british"]
    return {
        "active": True,
        "groups": groups,
        "batch": 40,
        "scan_pages": 45,
        "reason": f"{phase_tag} ({local_day.isoformat()}, {slot_hour:02d}:11 {'+'.join(groups)} at limit 40)",
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate British & Running scheduled cron slot")
    parser.add_argument("--cron", default="", help="GitHub Actions github.event.schedule string")
    parser.add_argument("--british-cache", default=".cache/british.json")
    parser.add_argument("--running-cache", default=".cache/running.json")
    parser.add_argument("--github-output", default="", help="Path to GITHUB_OUTPUT file")
    args = parser.parse_args(argv)

    decision = evaluate_british_running_slot(
        args.cron,
        british_caught_up=read_caught_up(args.british_cache),
        running_caught_up=read_caught_up(args.running_cache),
    )
    print(decision["reason"], flush=True)
    if args.github_output:
        lines = [
            f"slot_active={'true' if decision['active'] else 'false'}",
            f"slot_groups={' '.join(decision['groups'])}",
            f"slot_batch={decision['batch']}",
            f"slot_scan_pages={decision['scan_pages']}",
            f"slot_reason={decision['reason']}",
        ]
        with open(args.github_output, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
