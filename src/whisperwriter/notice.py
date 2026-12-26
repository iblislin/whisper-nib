# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""A message for the status label, with the short sentence that stands beside it during a take (#434)."""
from whisperwriter.i18n import QT_TRANSLATE_NOOP

# What a failed paste says, of a dictation (error_log.entry_label) and, short, of a correction
# (correction_paste.MESSAGES). In the context of the corrections: the label's font is made from it.
PRESS_CTRL_V = QT_TRANSLATE_NOOP('correction_paste', 'the paste failed; press Ctrl+V')
TEXT_IN_THE_WINDOW = QT_TRANSLATE_NOOP(
    'correction_paste', 'the paste failed; the text is in the correction window')
PART_TYPED = QT_TRANSLATE_NOOP('correction_paste', 'only a part was typed; delete it, then press Ctrl+V')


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
