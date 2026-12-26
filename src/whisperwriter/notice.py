# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""A message for the status label, with the short sentence that stands beside it during a take (#434)."""


class Notice(str):
    """The message, as a str. `short` says the same in less room: one side of the recording label has
    755 px on a screen 1920 px wide."""

    def __new__(cls, text, short=None):
        made = super().__new__(cls, text)
        made.short = short or str(text)
        return made


def short_form(text):
    """The short sentence of `text`; a plain str is its own."""
    return getattr(text, 'short', text)
