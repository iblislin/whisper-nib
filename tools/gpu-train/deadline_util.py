#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Parse an ISO-8601 deadline string that MUST carry an explicit UTC offset.

This project's containers run in UTC (a 2026-09-29 incident: a naive deadline
string "2026-09-29T06:30:00" was silently parsed as container-local time --
which IS UTC here -- so a job meant to stop at 06:30 CST instead ran until
06:30 UTC = 14:30 CST, 8 hours late). To make that exact class of bug
impossible in this pipeline, parse_deadline() REQUIRES an explicit UTC
offset on every deadline string and raises ValueError on any naive
(offset-less) string rather than silently guessing a timezone.
"""
import datetime
import sys


def parse_deadline(iso_string: str) -> float:
    """Parse an ISO-8601 datetime string that carries an explicit UTC offset
    and return its Unix epoch seconds (float).

    Raises ValueError if the string has no offset (a naive datetime) --
    a naive string's timezone is ambiguous, and guessing was exactly the
    cause of the 8-hour scheduling bug this function exists to prevent.
    """
    dt = datetime.datetime.fromisoformat(iso_string)
    if dt.tzinfo is None:
        raise ValueError(
            f"deadline {iso_string!r} has no UTC offset (naive datetime) -- "
            "refusing to guess a timezone; write it as e.g. "
            "'2026-09-29T06:30:00+08:00'"
        )
    return dt.timestamp()


def _selftest() -> bool:
    ok = True

    # Case 1: a +08:00 (CST) offset must parse to the correct epoch.
    # Cross-checked independently: `date -d '2026-09-29T06:30:00+08:00' +%s`
    # on a workstation and Python's own .timestamp() both agree on
    # 1790634600.
    epoch = parse_deadline("2026-09-29T06:30:00+08:00")
    expected = 1790634600.0
    case_ok = abs(epoch - expected) < 1e-6
    ok = ok and case_ok
    print(f"[{'OK' if case_ok else 'FAIL'}] '2026-09-29T06:30:00+08:00' -> "
          f"epoch {epoch} (expected {expected})")

    # Case 2: a naive string (no offset) must be REJECTED, never silently
    # treated as UTC or as container-local time.
    try:
        parse_deadline("2026-09-29T06:30:00")
        print("[FAIL] naive datetime string '2026-09-29T06:30:00' was NOT rejected")
        ok = False
    except ValueError as e:
        print(f"[OK] naive datetime string correctly rejected: {e}")

    # Case 3: the same wall-clock digits under +00:00 vs +08:00 must differ
    # by exactly 8 hours -- proves the offset is actually being applied, not
    # ignored. "06:30+08:00" is EARLIER in absolute time than "06:30+00:00"
    # (an event at UTC+8 06:30 has already happened by the time UTC clocks
    # read 06:30), so epoch_utc - epoch = +8h, not epoch - epoch_utc.
    epoch_utc = parse_deadline("2026-09-29T06:30:00+00:00")
    diff_h = (epoch_utc - epoch) / 3600.0
    case_ok = abs(diff_h - 8.0) < 1e-9
    ok = ok and case_ok
    print(f"[{'OK' if case_ok else 'FAIL'}] +00:00 is {diff_h}h later than +08:00 for identical "
          f"wall-clock digits (expected 8.0h)")

    print("ALL DEADLINE SELFTEST CASES PASSED" if ok else "DEADLINE SELFTEST FAILURE")
    return ok


if __name__ == "__main__":
    sys.exit(0 if _selftest() else 1)
