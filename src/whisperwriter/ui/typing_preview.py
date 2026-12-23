# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The live preview beside the transcript typing speed (`misc.transcript_typing_ms`): the settings
window's `typing_sample` companion (maintainer request 2026-12-14).
"""
from PySide6.QtCore import QEvent, QSize, Qt, QTimer
from PySide6.QtWidgets import QLabel

from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.ui.tokens import TYPING_CHAR_MS, TYPING_PREVIEW_PAUSE_MS
from whisperwriter.ui.transcript_box import grapheme_ends

# The sample sentences the preview rotates through: dictation in Chinese with the English terms a
# user really says, each at most 20 characters. A specimen, like the font sample's line: they are
# not translated, and they live in this one constant.
TYPING_PREVIEW_SAMPLES = (
    '今天的 standup 改到下午三點',
    '請把 PR 的連結貼到群組',
    '這個 bug 明天再修',
)

# The accessible name of the preview (English source, translated where it is read).
TYPING_PREVIEW_NAME = QT_TRANSLATE_NOOP('settings_window', 'Typing speed preview')


class TypingPreview(QLabel):
    """A one-line label that types a sample sentence at the typing speed of the number input.

    Its size is fixed (`_reserve`), and that is what keeps the typing cheap: `QLabel.setText`
    calls `updateGeometry()` whatever the text, which lays the whole page out again, and Qt leaves
    that out only for a widget whose minimum size is its maximum size. A character is typed every
    20 ms, and one layout of the page took longer than that on a slow computer."""

    def __init__(self, font, parent=None):
        super().__init__(parent)
        self.setFont(font)
        self.setFocusPolicy(Qt.NoFocus)
        self.setAccessibleName(translate('settings_window', TYPING_PREVIEW_NAME))
        self._typing_ms = TYPING_CHAR_MS
        self._sample = -1           # the index of the sample in TYPING_PREVIEW_SAMPLES
        self._text = ''             # the sample being typed
        self._ends = []             # grapheme_ends(self._text)
        self._count = 0             # how many of its characters are shown
        self._pausing = False       # the sample is complete and kept for the pause
        self._active = False        # shown in the active window: the timer may run
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.advance)
        self._reserve()
        self._load_next_sample()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.FontChange, QEvent.StyleChange):
            self._reserve()

    def event(self, event):
        done = super().event(event)
        # (a child hears its window come and go by these two; ActivationChange stays at the window)
        if (event.type() in (QEvent.WindowActivate, QEvent.WindowDeactivate)
                and hasattr(self, '_timer')):
            self._follow_activation()
        return done

    def _follow_activation(self):
        """With another window in front the line stands as it is; it types on when this one is
        active again."""
        active = self.isVisible() and self.isActiveWindow()
        if active == self._active:
            return
        self._active = active
        if active:
            self._schedule_next()
        else:
            self._timer.stop()

    def _reserve(self):
        size = self._reserved_size()
        if self.minimumSize() != size or self.maximumSize() != size:
            self.setFixedSize(size)

    def sizeHint(self):
        """The width of the longest sample, whatever is typed: the line keeps its size while it types,
        so the row beside the number input never flips between one line and two as the text grows."""
        return self._reserved_size()

    def minimumSizeHint(self):
        return self._reserved_size()

    def _reserved_size(self):
        metrics = self.fontMetrics()
        width = max(metrics.horizontalAdvance(sample) for sample in TYPING_PREVIEW_SAMPLES)
        return QSize(width, metrics.height())

    def set_typing_ms(self, ms):
        """The edited value applies at once: the current sentence starts again from empty."""
        self._typing_ms = int(ms)
        self._restart()

    def pending_ms(self):
        """The delay of the scheduled step (the typing speed, or the pause), None when stopped."""
        return self._timer.interval() if self._timer.isActive() else None

    def advance(self):
        """One step: one more character of the sample, or, once the sample is complete and its pause
        is over, the next sample from empty. The timer calls it; a test may too."""
        if self._pausing:
            self._load_next_sample()
            self._restart()
            return
        self._count += 1
        self._show()
        self._schedule_next()

    def _restart(self):
        """The current sample from empty; with the typing off (0) the whole sample at once."""
        self._pausing = False
        self._count = len(self._ends) if self._typing_ms == 0 else 0
        self._show()
        self._schedule_next()

    def _schedule_next(self):
        if self._count >= len(self._ends):
            self._pausing = True
            self._schedule(TYPING_PREVIEW_PAUSE_MS)
        else:
            self._schedule(self._typing_ms)

    def _schedule(self, ms):
        """Arm the timer for the next step; while hidden or behind another window nothing runs."""
        if self._active:
            self._timer.start(ms)
        else:
            self._timer.stop()

    def _show(self):
        end = self._ends[self._count - 1] if self._count else 0
        self.setText(self._text[:end])

    def showEvent(self, event):
        super().showEvent(event)
        self._active = self.isActiveWindow()
        self._restart()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._active = False
        self._timer.stop()

    def _load_next_sample(self):
        self._sample = (self._sample + 1) % len(TYPING_PREVIEW_SAMPLES)
        self._text = TYPING_PREVIEW_SAMPLES[self._sample]
        self._ends = grapheme_ends(self._text)
