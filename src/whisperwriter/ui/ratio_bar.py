# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`RatioBar`: one horizontal proportion bar, Fomantic's `ui multiple progress` (#105, maintainer
2026-12-14): a track holding two coloured segments side by side, as wide as their shares.

fomantic-qt's `Progress` draws ONE bar with a percentage (its bar has a 2.5em minimum width, which
would distort a small share), and 2.9.4's progress.css has no multiple form, so this composes the
track and the segments from the same tokens (`ui/tokens.py`, docs/ui-theme.md): the track colour
(`PROGRESS_TRACK`, `rgba(0,0,0,.1)`), its radius (`PROGRESS_RADIUS_PX`, 4 px at the 14 px rem) and
the height of `.ui.small.progress .bar` (`PROGRESS_SMALL_*`, 1em of the 13/14 rem font). The
segments are clipped to the track's rounded shape, so only the bar's two outer ends are round and
the joint between the colours is straight; they hold no text. The width eases for
`PROGRESS_FILL_MS` when the shares change (`.bar { transition: width .1s ease }`), with the
program's own curve `EASE_IN_OUT`: the shares follow no running job.

The two counts are the first and the second segment, left to right. The widths are exact: the
first is `round(width * first / (first + second))` px and the second takes the rest, so no pixel
is lost. With nothing counted the bar is an empty track and divides by nothing. Each segment has a
tooltip (its `text`, `Popup` look through `show_tip`) that the caller supplies as plain text.
"""
from PySide6.QtCore import QEvent, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QPainter, QPainterPath
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from whisperwriter.ui import motion, tokens
from whisperwriter.ui.widgets.colour import qcolor
from whisperwriter.ui.widgets.live_animation import live_animation, while_alive
from whisperwriter.ui.widgets.tooltip_popup import hide_tip, show_tip

# Not narrower than this (em of the base font) so the bar stays a bar in a very narrow window.
MIN_WIDTH_EM = 4.0


def segment_widths(total, first, second):
    """The two segments' widths in a bar `total` px wide: `first` takes its rounded share and
    `second` the rest; (0, 0) when nothing is counted or the bar has no width."""
    whole = first + second
    if total <= 0 or whole <= 0:
        return 0, 0
    width = round(total * first / whole)
    return width, total - width


class RatioBar(QWidget):
    def __init__(self, colours, parent=None):
        """`colours`: the two segments' colour tokens (CSS strings), left to right."""
        super().__init__(parent)
        self._colours = tuple(qcolor(colour) for colour in colours)
        self._counts = (0, 0)
        self._tips = ('', '')
        self._shown_first = 0.0         # the first segment's share as painted (eased)
        self._animation = live_animation(self)
        self._animation.setDuration(tokens.PROGRESS_FILL_MS)
        self._animation.setEasingCurve(motion.cubic_bezier_curve(*tokens.EASE_IN_OUT))
        self._animation.valueChanged.connect(while_alive(self, self._eased))
        self._base = max(1, self.fontInfo().pixelSize())
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setAttribute(Qt.WA_Hover, False)
        self.setMouseTracking(True)

    # -- what the caller sets --------------------------------------------------------------
    def set_counts(self, first, second, tips=('', '')):
        """The two counts (the segments' shares) and the tooltip text of each segment. The
        first segment's share eases to its new value, unless the bar was or becomes empty."""
        old_whole = sum(self._counts)
        self._counts = (int(first), int(second))
        self._tips = tuple(tips)
        whole = sum(self._counts)
        target = self._counts[0] / whole if whole else 0.0
        self._animation.stop()
        if old_whole and whole and abs(target - self._shown_first) > 1e-9:
            self._animation.setStartValue(self._shown_first)
            self._animation.setEndValue(target)
            self._animation.start()
        else:
            self._shown_first = target
        self.update()

    def settle(self):
        """Finish the width transition at once (a test, or a screenshot)."""
        self._animation.stop()
        whole = sum(self._counts)
        self._shown_first = self._counts[0] / whole if whole else 0.0
        self.update()

    def counts(self):
        return self._counts

    def _eased(self, value):
        self._shown_first = float(value)
        self.update()

    # -- geometry --------------------------------------------------------------------------
    def bar_height(self):
        """`.ui.small.progress .bar`: 1em of the small font (13/14 of the base font)."""
        small = max(1, round(self._base * tokens.PROGRESS_SMALL_FONT_EM))
        return tokens.px(tokens.PROGRESS_SMALL_BAR_HEIGHT_EM, small)

    def radius(self):
        return tokens.scaled(tokens.PROGRESS_RADIUS_PX, self._base)

    def sizeHint(self):
        return QSize(tokens.px(MIN_WIDTH_EM, self._base) * 4, self.bar_height())

    def minimumSizeHint(self):
        return QSize(tokens.px(MIN_WIDTH_EM, self._base), self.bar_height())

    def segment_rects(self):
        """The targets: the rectangles the two segments end at (an empty list for an empty
        bar, one rectangle when one count is zero)."""
        widths = segment_widths(self.width(), *self._counts)
        rects, left = [], 0
        for index, width in enumerate(widths):
            if width:
                rects.append((index, QRect(left, 0, width, self.height())))
            left += width
        return rects

    def segment_at(self, x):
        """Index (0 or 1) of the segment under x (widget coordinates), or None."""
        for index, rect in self.segment_rects():
            if rect.left() <= x < rect.right() + 1:
                return index
        return None

    def tip_at(self, x):
        index = self.segment_at(x)
        return self._tips[index] if index is not None else ''

    # -- events ----------------------------------------------------------------------------
    def event(self, event):
        if event.type() == QEvent.FontChange:
            self._base = max(1, self.fontInfo().pixelSize())
            self.updateGeometry()
        elif event.type() == QEvent.ToolTip:
            text = self.tip_at(event.pos().x())
            if text:
                anchor = next(rect for index, rect in self.segment_rects()
                              if index == self.segment_at(event.pos().x()))
                if not show_tip(self, text, anchor):
                    QToolTip.showText(event.globalPos(), text, self, anchor)
                return True
            hide_tip()
            return True
        return super().event(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        track = QRectF(self.rect())
        radius = self.radius()
        outline = QPainterPath()
        outline.addRoundedRect(track, radius, radius)
        painter.fillPath(outline, qcolor(tokens.PROGRESS_TRACK))
        whole = sum(self._counts)
        if whole:
            painter.setClipPath(outline)
            painter.setRenderHint(QPainter.Antialiasing, False)
            first = round(self.width() * self._shown_first)
            first = min(max(first, 0), self.width())
            if self._counts[0] == 0:
                first = 0
            elif self._counts[1] == 0:
                first = self.width()
            if first:
                painter.fillRect(QRect(0, 0, first, self.height()), self._colours[0])
            if first < self.width():
                painter.fillRect(QRect(first, 0, self.width() - first, self.height()),
                                 self._colours[1])
        painter.end()
