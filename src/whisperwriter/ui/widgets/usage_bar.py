# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`UsageBar`: how much of a limit is used (#224: the tokens of the hotwords), as a `ui progress` with the
percentage in its middle and a line of words under it: `LabelledProgress`'s look (fomantic-qt's
`CenteredProgress`) without the moving sheen, since nothing is in progress.

The colour follows the share (maintainer, 2026-12-23; `prompt_budget.level`): `primary` up to 75 %, `orange` above it, `red` from
90 %, Fomantic's own colours. A colour never says it alone: the owner's line does.

The percentage is white where the bar passes under it (fomantic-qt's choice; white on orange has a contrast of 2.94; the maintainer chose white, 2026-12-26).
"""
from fomantic_qt.contrib.centered_progress import CenteredProgress

from whisperwriter import prompt_budget

COLOURS = {'normal': 'primary', 'warning': 'orange', 'error': 'red'}


def usage_colour(percent):
    return COLOURS[prompt_budget.level(percent, 100)]


class UsageBar(CenteredProgress):
    def __init__(self, parent=None):
        # the blank label reserves the room of the line (see LabelledProgress)
        super().__init__(0.0, ' ', width=None, auto_success=False, color='primary', parent=parent)
        self.label_text = ''

    def set_usage(self, used, limit, line):
        """`used` of `limit`, with `line` under the bar. More than the limit is a full bar."""
        share = min(100.0, 100.0 * used / limit)
        self.set_color(usage_colour(share))
        # never 100 % while something is left, nor 0 % while something is used
        self.set_percent(int(share) if share >= 1 or not used else 1)
        self.set_line(line)

    def set_line(self, text):
        """The words under the bar; also what a screen reader gets."""
        self.setAccessibleName(text)
        if text != self.label_text:
            self.label_text = text
            self.update()

    def line(self):
        return self.label_text
