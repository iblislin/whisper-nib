# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
An audio timeline: a waveform that is its own scrubber, with a circular play button.

Semantic UI has no audio component; this one is assembled from its parts so it reads as
one. The play/pause control is a `ui circular primary icon button`; the waveform takes the
place of a progress bar (`ui progress`'s PRIMARY for the played part); the time is plain
text at the right. Nothing here knows what is being played: the owner feeds durations,
positions and peak levels in, and listens to `playPauseRequested` / `seekRequested`.

- `Waveform`: bars of peak level; the played part is PRIMARY, the rest WAVE_UNPLAYED, with a
  thin playhead line. Click or drag seeks; Left/Right seek SEEK_STEP_MS while it has focus.
- `AudioTimeline`: [play/pause button] [waveform] [0:03 / 0:12]. `setMessage(text)` puts a
  message (e.g. a missing file) where the waveform was and disables the button.

The play / pause button is fomantic-qt's circular button (`ui/widgets/buttons.py`).
"""
from collections import deque
from itertools import chain

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QSizePolicy, QStackedWidget, QWidget,
)

from whispernib.ui import motion, tokens
from .buttons import Button
from .colour import qcolor

# The unplayed bars' colour and the bar / gap / playhead widths (px at the 14 px rem, scaled)
# are theme tokens; their sources are in ui/tokens.py and docs/ui-theme.md.
from whispernib.ui.tokens import WAVE_BAR_PX, WAVE_GAP_PX, WAVE_PLAYHEAD_PX, WAVE_UNPLAYED  # noqa: E402

SEEK_STEP_MS = 1000
PLAY_ICON, PAUSE_ICON = 'play', 'pause'      # the app's Phosphor icons (assets/phosphor/)


def format_time(ms):
    """'m:ss' for a position or duration in milliseconds (whole seconds, rounded down)."""
    seconds = max(0, int(ms)) // 1000
    return f'{seconds // 60}:{seconds % 60:02d}'


def peaks_for_bars(peaks, bars):
    """Resample peak levels (0..1) to `bars` values, keeping the loudest of each bar's span."""
    if not peaks:
        return [0.0] * bars
    n = len(peaks)
    out = []
    for i in range(bars):
        start = i * n // bars
        end = max(start + 1, (i + 1) * n // bars)
        out.append(max(peaks[start:end]))
    return out


def paint_peak_bars(painter, rect, peaks, bar_px, gap_px, color):
    """Draw `peaks` (0..1, oldest first) as rounded bars centred vertically in `rect`, the
    newest flush with its right edge (a scrolling live meter). One bar per peak; as many as
    fit are drawn, the oldest dropped. Each bar is at least `bar_px` tall, so silence is a dotted
    line. Same bar shape as `Waveform`; does not touch the painter's state beyond pen/brush."""
    pitch = bar_px + gap_px
    fit = int((rect.width() + gap_px) / pitch + 1e-6)     # lengths may be fractional px
    count = min(len(peaks), max(0, fit))
    painter.setPen(Qt.NoPen)
    painter.setBrush(color)
    radius = bar_px / 2
    for i, level in enumerate(peaks[len(peaks) - count:]):
        x = rect.right() - (count - i) * pitch + gap_px
        h = max(bar_px, min(1.0, max(0.0, level)) * rect.height())
        painter.drawRoundedRect(QRectF(x, rect.top() + (rect.height() - h) / 2, bar_px, h),
                                radius, radius)


class LevelEnvelope:
    """The bar heights of a LIVE level meter: a bar rises at once to a louder level (no
    animation, so the meter is never half a beat late) and falls by an ease-out curve over
    `fall_ms` after the loudest bar it follows.

    One value per pushed level; time is counted in `step_ms` per push (the feed's own period,
    one 30 ms peak), not read from a clock, so the envelope needs no timer of its own, a burst
    of pushes cannot skip a fall, and the result is the same on every run. A pushed level L
    shows as max(L, A * (1 - ease_out(age / fall_ms))): A is the last level that was not
    below the fall, and age the time since that bar. It never shows less than L itself.
    """

    def __init__(self, fall_ms=tokens.DURATION_FAST_MS, step_ms=30, easing=tokens.EASE_OUT):
        self._fall_ms = fall_ms
        self._step_ms = step_ms
        self._curve = motion.cubic_bezier_curve(*easing)
        self.reset()

    def reset(self):
        self._anchor = 0.0      # the level the current fall started from
        self._age_ms = 0        # time since that level was pushed

    def push(self, level):
        """The height (0..1) to draw for the next bar of raw height `level` (0..1)."""
        self._age_ms += self._step_ms
        progress = min(1.0, self._age_ms / self._fall_ms)
        fallen = self._anchor * (1.0 - self._curve.valueForProgress(progress))
        if level >= fallen:             # louder than the fall: rise at once, restart the fall
            self._anchor, self._age_ms = level, 0
            return level
        return fallen


class LevelGlide:
    """The level at any moment, from reports that come `every_s` seconds: a wave can move in every
    frame although it hears of the sound only now and then (#544). Times are seconds of the caller's clock.

    - At the moment of a report the level is the reported one; between two it goes straight from one to
      the other, so nothing is higher than what was reported.
    - What comes after a moment is known one report later. So who draws it shows the level of `every_s`
      ago (`shown_until`): the wave is that much behind the sound.
    - No report in time: the last level holds for `every_s` more, because one can be late, and then
      falls to 0 over `fall_ms` by an ease-out curve, as in LevelEnvelope.
    - What was shown never changes: a report that comes too late goes on from what is shown then.
    """

    def __init__(self, every_s, most, fall_ms=tokens.DURATION_FAST_MS, easing=tokens.EASE_OUT):
        """`most`: how many points are kept, a report each."""
        self._every_s = every_s
        curve = motion.cubic_bezier_curve(*easing)
        steps = max(1, round(fall_ms / 30))
        self._fall = [(every_s + fall_ms / 1000 * i / steps, 1 - curve.valueForProgress(i / steps))
                      for i in range(steps + 1)]        # (seconds after the last report, share left)
        self.points = deque(maxlen=most)                # (moment, level), oldest first
        self.clear()

    def clear(self):
        self.points.clear()
        self._flat_from = float('-inf')     # 0 from here on; None: the last report was not 0

    def shown_until(self, now):
        return now - self._every_s

    def report(self, now, level):
        """The level reported at the moment `now`."""
        shown = self.shown_until(now)
        if not self.points:
            self._add(shown, 0.0)
        elif shown > self.points[-1][0]:
            at = self.at([shown])[0]
            for point in [point for point in self._after_the_last() if point[0] < shown]:
                self._add(*point)
            self._add(shown, at)
        self._add(now, level)

    def _add(self, moment, level):
        if level > 0:
            self._flat_from = None
        elif self._flat_from is None:
            self._flat_from = moment
        self.points.append((moment, level))

    def _after_the_last(self):
        moment, level = self.points[-1]
        return [(moment + after, level * left) for after, left in self._fall] if level else []

    def flat_from(self):
        """The moment from which on the level is 0 if no other report comes."""
        return self.points[-1][0] + self._fall[-1][0] if self._flat_from is None else self._flat_from

    def at(self, moments):
        """The level at each of `moments`, which go from the newest to the oldest."""
        if not self.points:
            return [0.0] * len(moments)
        points = chain(reversed(self._after_the_last()), reversed(self.points))
        out = []
        later = earlier = next(points)
        for moment in moments:
            while earlier is not None and earlier[0] > moment:
                later, earlier = earlier, next(points, None)
            if earlier is None:                 # before the first report
                out.append(0.0)
            elif later[0] <= moment:            # after everything that is known
                out.append(later[1])
            else:
                share = (moment - earlier[0]) / (later[0] - earlier[0])
                out.append(earlier[1] + (later[1] - earlier[1]) * share)
        return out


class Waveform(QWidget):
    """Peak bars that double as the seek bar. Positions and durations are milliseconds."""
    seekRequested = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._peaks = []
        self._bars = []             # the peaks as bars of the width that was painted last
        self._duration = 0
        self._position = 0
        self.seek_step_ms = SEEK_STEP_MS
        self.setFocusPolicy(Qt.StrongFocus)     # Tab reaches it; Left/Right then seek
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    # -- data ------------------------------------------------------------------------

    def setPeaks(self, peaks):
        self._peaks = [min(1.0, max(0.0, float(p))) for p in peaks]
        self._bars = []
        self.update()

    def setDuration(self, ms):
        self._duration = max(0, int(ms))
        self._position = min(self._position, self._duration)
        self.update()

    def duration(self):
        return self._duration

    def setPosition(self, ms):
        """The playhead moves here once a frame: only the strip that it crossed is painted again."""
        before, self._position = self._playhead(), max(0, min(self._duration, int(ms)))
        now = self._playhead()
        if now != before:
            _bar, pitch, line = self._lengths()     # a bar changes its colour at its middle
            left, right = min(before, now) - line - pitch, max(before, now) + line + pitch
            self.update(QRectF(left, 0, right - left, self.height()).toAlignedRect())

    def position(self):
        return self._position

    def _playhead(self):
        """How far it has played, in px. (The line itself stays inside at the end.)"""
        return self._position / self._duration * self.width() if self._duration else 0

    # -- input -----------------------------------------------------------------------

    def _seek(self, ms):
        if not self._duration:
            return
        ms = max(0, min(self._duration, int(ms)))
        self.setPosition(ms)
        self.seekRequested.emit(ms)

    def _seek_to_x(self, x):
        if self.width() > 0:
            self._seek(round(x / self.width() * self._duration))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._seek_to_x(event.position().x())
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton:
            self._seek_to_x(event.position().x())
            event.accept()

    def keyPressEvent(self, event):
        step = {Qt.Key_Left: -1, Qt.Key_Right: 1}.get(event.key())
        if step is not None and self._duration:
            self._seek(self._position + step * self.seek_step_ms)
            event.accept()
            return
        super().keyPressEvent(event)

    # -- drawing ---------------------------------------------------------------------

    def _base_px(self):
        return max(1, self.fontInfo().pixelSize())

    def sizeHint(self):
        base = self._base_px()
        return QSize(tokens.px(12, base), tokens.px(2, base))

    def _lengths(self):
        """The width of a bar, from one bar to the next, and the playhead's width, in px."""
        base = self._base_px()
        bar = tokens.scaled(WAVE_BAR_PX, base)
        return bar, bar + tokens.scaled(WAVE_GAP_PX, base), tokens.scaled(WAVE_PLAYHEAD_PX, base)

    def paintEvent(self, event):
        bar, pitch, line = self._lengths()
        width, height = self.width(), self.height()
        count = max(1, width // pitch)
        if len(self._bars) != count:
            self._bars = peaks_for_bars(self._peaks, count)
        part = event.rect()
        playhead = self._playhead()
        played, unplayed = qcolor(tokens.PRIMARY), qcolor(WAVE_UNPLAYED)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            painter.setOpacity(tokens.DISABLED_OPACITY)     # slider.css `.ui.disabled.slider`
        painter.setPen(Qt.NoPen)
        radius = bar / 2
        for i in range(max(0, part.left() // pitch - 1), min(count, part.right() // pitch + 2)):
            x = i * pitch
            h = max(bar, round(self._bars[i] * height))
            painter.setBrush(played if self._duration and x + bar / 2 < playhead else unplayed)
            painter.drawRoundedRect(QRectF(x, (height - h) / 2, bar, h), radius, radius)
        if self._duration:
            painter.setBrush(qcolor(tokens.TEXT))
            painter.drawRect(QRectF(min(playhead, width - line), 0, line, height))
        if self.hasFocus():
            painter.setBrush(Qt.NoBrush)
            painter.setPen(QPen(qcolor(tokens.FOCUS_INPUT), 1))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5),
                                    tokens.RADIUS_PX, tokens.RADIUS_PX)
        painter.end()


class AudioTimeline(QWidget):
    """[circular primary play/pause button] [waveform] [m:ss / m:ss]."""
    playPauseRequested = Signal()
    seekRequested = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._playing = False
        self._duration = 0
        self._position = 0

        # `.ui.circular.icon.button`: fomantic-qt's circular button, its icon changed by set_icon
        self.play_button = Button('', 'primary', icon=PLAY_ICON, circular=True)
        # NoFocus: Enter/Space aimed at the text box must never press it; the owner gives it
        # a keyboard shortcut instead.
        self.play_button.setFocusPolicy(Qt.NoFocus)
        self.play_button.setCursor(Qt.PointingHandCursor)
        self.play_button.clicked.connect(self.playPauseRequested)

        self.waveform = Waveform()
        self.waveform.seekRequested.connect(self._on_seek)
        self.message_label = QLabel()
        self.message_label.setWordWrap(True)
        self.message_label.setStyleSheet(f'QLabel {{ color: {tokens.ERROR_TEXT}; }}')
        self._middle = QStackedWidget()
        self._middle.addWidget(self.waveform)
        self._middle.addWidget(self.message_label)

        self.time_label = QLabel()
        self.time_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.play_button)
        layout.addWidget(self._middle, 1)
        layout.addWidget(self.time_label)
        self._apply_metrics()
        self._show_icon()
        self._show_time()

    # -- metrics ---------------------------------------------------------------------

    def _base_px(self):
        return max(1, self.fontInfo().pixelSize())

    def diameter(self):
        """The circle's side: a 1em icon plus the icon button's padding all round."""
        return self.play_button.sizeHint().height()

    def _apply_metrics(self):
        base = self._base_px()
        self.waveform.setFixedHeight(self.diameter())
        self.layout().setSpacing(tokens.px(0.5, base))
        # Room for the widest time this duration can show, so the label never jitters.
        widest = format_time(self._duration).translate(str.maketrans('0123456789', '8' * 10))
        sample = f'{widest} / {widest}'
        self.time_label.setMinimumWidth(QFontMetrics(self.time_label.font()).horizontalAdvance(sample))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == event.Type.FontChange:
            self._apply_metrics()

    # -- state -----------------------------------------------------------------------

    def setPlaying(self, playing):
        self._playing = bool(playing)
        self._show_icon()

    def isPlaying(self):
        return self._playing

    def _show_icon(self):
        self.play_button.set_icon(PAUSE_ICON if self._playing else PLAY_ICON)

    def setDuration(self, ms):
        self._duration = max(0, int(ms))
        self.waveform.setDuration(self._duration)
        self._position = min(self._position, self._duration)
        self._apply_metrics()
        self._show_time()

    def setPosition(self, ms):
        self._position = max(0, min(self._duration, int(ms)))
        self.waveform.setPosition(self._position)
        self._show_time()

    def setPeaks(self, peaks):
        self.waveform.setPeaks(peaks)

    def _on_seek(self, ms):
        self._position = ms
        self._show_time()
        self.seekRequested.emit(ms)

    def _show_time(self):
        self.time_label.setText(f'{format_time(self._position)} / {format_time(self._duration)}')

    def setMessage(self, text):
        """Show `text` in place of the waveform (empty: back to the waveform)."""
        self.message_label.setText(text)
        self._middle.setCurrentWidget(self.message_label if text else self.waveform)
        self.play_button.setEnabled(not text)
        self.time_label.setVisible(not text)

    def message(self):
        return self.message_label.text()

