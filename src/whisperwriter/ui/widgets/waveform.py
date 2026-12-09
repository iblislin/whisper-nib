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

Self-contained like the rest of the package: PySide6 and the standard library only.
"""
from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QPushButton, QSizePolicy, QStackedWidget, QWidget,
)

from whisperwriter.ui import motion, tokens
from whisperwriter.ui.stylesheet import PRIMARY_VARIANT, VARIANT
from .colour import qcolor

# The unplayed bars' colour and the bar / gap / playhead widths (px at the 14 px rem, scaled)
# are theme tokens; their sources are in ui/tokens.py and docs/ui-theme.md.
from whisperwriter.ui.tokens import WAVE_BAR_PX, WAVE_GAP_PX, WAVE_PLAYHEAD_PX, WAVE_UNPLAYED  # noqa: E402

SEEK_STEP_MS = 1000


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


class Waveform(QWidget):
    """Peak bars that double as the seek bar. Positions and durations are milliseconds."""
    seekRequested = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._peaks = []
        self._duration = 0
        self._position = 0
        self.seek_step_ms = SEEK_STEP_MS
        self.setFocusPolicy(Qt.StrongFocus)     # Tab reaches it; Left/Right then seek
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

    # -- data ------------------------------------------------------------------------

    def setPeaks(self, peaks):
        self._peaks = [min(1.0, max(0.0, float(p))) for p in peaks]
        self.update()

    def setDuration(self, ms):
        self._duration = max(0, int(ms))
        self._position = min(self._position, self._duration)
        self.update()

    def duration(self):
        return self._duration

    def setPosition(self, ms):
        self._position = max(0, min(self._duration, int(ms)))
        self.update()

    def position(self):
        return self._position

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

    def paintEvent(self, event):
        base = self._base_px()
        bar = tokens.scaled(WAVE_BAR_PX, base)
        pitch = bar + tokens.scaled(WAVE_GAP_PX, base)
        width, height = self.width(), self.height()
        count = max(1, width // pitch)
        playhead = self._position / self._duration * width if self._duration else 0
        played, unplayed = qcolor(tokens.PRIMARY), qcolor(WAVE_UNPLAYED)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if not self.isEnabled():
            painter.setOpacity(tokens.DISABLED_OPACITY)     # slider.css `.ui.disabled.slider`
        painter.setPen(Qt.NoPen)
        radius = bar / 2
        for i, level in enumerate(peaks_for_bars(self._peaks, count)):
            x = i * pitch
            h = max(bar, round(level * height))
            painter.setBrush(played if self._duration and x + bar / 2 < playhead else unplayed)
            painter.drawRoundedRect(QRectF(x, (height - h) / 2, bar, h), radius, radius)
        if self._duration:
            line = tokens.scaled(WAVE_PLAYHEAD_PX, base)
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

    def __init__(self, play_icon, pause_icon, parent=None):
        super().__init__(parent)
        self._play_icon, self._pause_icon = play_icon, pause_icon
        self._playing = False
        self._duration = 0
        self._position = 0

        self.play_button = QPushButton()
        self.play_button.setProperty(VARIANT, PRIMARY_VARIANT)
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
        """`.ui.circular.icon.button`: a 1em icon plus the icon button's padding all round."""
        return tokens.px(1 + 2 * tokens.ICON_BUTTON_PADDING_EM[0], self._base_px())

    def icon_px(self):
        """The icon's logical size (Semantic `i.icon` is 1em); the owner picks its weight."""
        return tokens.px(1, self._base_px())

    def _apply_metrics(self):
        base = self._base_px()
        d = self.diameter()
        self.play_button.setFixedSize(d, d)
        self.play_button.setIconSize(QSize(self.icon_px(), self.icon_px()))
        # Circular: the radius is half the side; the icon is centred, so no padding.
        self.play_button.setStyleSheet(
            f'QPushButton {{ border-radius: {d // 2}px; padding: 0px; }}')
        self.waveform.setFixedHeight(d)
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

    def setIcons(self, play_icon, pause_icon):
        self._play_icon, self._pause_icon = play_icon, pause_icon
        self._show_icon()

    def setPlaying(self, playing):
        self._playing = bool(playing)
        self._show_icon()

    def isPlaying(self):
        return self._playing

    def _show_icon(self):
        self.play_button.setIcon(self._pause_icon if self._playing else self._play_icon)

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

