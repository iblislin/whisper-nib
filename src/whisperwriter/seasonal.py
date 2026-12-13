# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The seasonal icon of the floating REC label (#82): every year from 20 to 30 December, both days
included, the blinking `record` icon is a snowflake (Phosphor `snowflake`) or a Santa hat
(drawn by this project, assets/icons/santa-hat*.svg), half of the takes each. Everything else
about the label is the normal REC label's.

The date rules live here and nowhere else. "Today" is the user's local date, and is a parameter
of every function so a test names the day instead of waiting for it; `today()` is the one place
that reads the clock, and it honours the dev-only preview switch (`--simulate-date`,
simulate.py). Nothing here imports Qt.
"""
import datetime
import random

from whisperwriter import simulate

# (month, day) of the first and the last day of the window, both inside it
FIRST_DAY = (12, 20)
LAST_DAY = (12, 30)

NORMAL = 'record'
SEASONAL = ('snowflake', 'santa-hat')       # the draw: below 0.5 the first, else the second


def today():
    """The local calendar date, or the day `--simulate-date` asked for."""
    return simulate.simulated_date() or datetime.date.today()


def in_window(day):
    """Whether `day` (a date, or a datetime read by its calendar day) is from 20 to 30
    December, both included, of any year."""
    return FIRST_DAY <= (day.month, day.day) <= LAST_DAY


def take_icon(day, random_source=random.random):
    """The Phosphor icon name the REC label shows for a take that starts on `day`: `record`
    outside the window, else one of SEASONAL. `random_source` returns a float in [0, 1); the
    dice are not rolled outside the window."""
    if not in_window(day):
        return NORMAL
    return SEASONAL[0] if random_source() < 0.5 else SEASONAL[1]
