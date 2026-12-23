# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`LabelledProgress`: the progress bar of the transcripts queue and of the audio export row
(maintainer 2026-12-20): fomantic-qt's `CenteredProgress`, the percentage in the middle of the track
(white where the bar passes under it, dark where it does not), and under the bar the line of
words the caller has (「解碼中」, 「匯出 3 / 12」), which is fomantic-qt's `.ui.progress > .label`.
Both texts are in the regular weight (`PROGRESS_FONT_WEIGHT`, set once by `theme.configure_fomantic`
through fomantic-qt's theme variables).

It is the same look as the Updates page's `DownloadRow`: primary bar, the percentage inside, the
words below. The core `Progress` takes its label at construction and reserves the room for it
then, so the label is built with one blank and the words are set later with `set_line`: the room
is there whether or not there is a line, and an item does not change its height when the line
comes and goes.

The sheen (`active`) runs while the bar is shown and has a value (the program's own `Progress`,
which was painted, did the same until #202 removed it).
"""
from fomantic_qt.contrib.centered_progress import CenteredProgress


class LabelledProgress(CenteredProgress):
    def __init__(self, parent=None):
        super().__init__(0.0, ' ', width=None, auto_success=False, color='primary', parent=parent)
        self.label_text = ''            # the room is reserved (the blank above); nothing is drawn

    def set_percent(self, percent, label=None):
        """The bar at `percent` (0..100); `label`, when given, is the line under it ('' for none)."""
        if label is not None:
            self.set_line(label)
        self.active = self.isVisible() and percent > 0
        super().set_percent(percent)

    def set_line(self, text):
        """The words under the bar ('' for none; the room stays)."""
        if text != self.label_text:
            self.label_text = text
            self.update()

    def line(self):
        return self.label_text

    def _sync_active(self):
        # the same percentage again: that is the public call after which the bar looks at `active`
        # (a private name of the library would be gone one day, and an exception in a show event
        # crashes PySide, fomantic-qt #60)
        self.active = self.isVisible() and self.percent() > 0
        super().set_percent(self.percent())

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_active()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._sync_active()
