# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Every tooltip of the program as a Fomantic `ui popup` (#25, #16 task F10).

`TooltipPopups` is owned by the theme helpers (`ui/widgets/theme_helpers.py`), whose one
application-wide event filter hands it `QEvent.ToolTip` and, while a popup is up, the events
that dismiss it. A plain-text tooltip is shown as a fomantic-qt `Popup` anchored to the widget
(above it, centred; flipped, shifted or sided by Fomantic's own position search when there is
no room), so no `setToolTip(...)` call site changes.

What the popup is
- A child widget of the target's window (fomantic-qt's design): it is never a window of its own,
  so it cannot take focus or activation, and it stays inside the window. The boundary is the
  window cut to the screen it is on, so a window that is partly off screen still gets a popup
  that is entirely on screen.
- One popup at a time. Shown by the `QEvent.ToolTip` Qt sends when the pointer rests (that is
  the show delay; Fomantic's own 50 ms is not added), hidden 70 ms (Fomantic's hide delay) after
  the pointer leaves, at once on Esc, any key, a click, the wheel, a window or application
  deactivation, or when the target is hidden. It fades and scales in and out as Fomantic's popup
  does (200 ms, the Popup's own animation).

What stays QToolTip (the same theme-styled `QToolTip` as before; `popup_text` still wraps it)
- Rich text (`Qt.mightBeRichText`): the popup draws plain text only.
- A target in a pop-up window (combo box list, menu): a child of such a window would be clipped
  to it and die with it.
- A tooltip no position fits (a tiny window).
- A tooltip answered by something other than a widget (a QTabBar tab, a QMenu action).

Text layout, `max-width` and the position of a right-aligned popup over a narrow target are
fomantic-qt's own (0.2.1): CJK line breaking with kinsoku, a newline as a line break, a maximum
width that follows the configured root em, and `place()` pointing the arrow at the target's
centre. What `TipPopup` adds is only what a tooltip needs and the library's `Popup` does not
know: an anchor rectangle inside the target, a boundary cut to the screen, no focus, and a break
inside a word wider than the popup (`fit_text`).
"""
import shiboken6
from fomantic_qt import popup as fomantic_popup
from PySide6.QtCore import QEvent, QObject, QPointF, QRect, QRectF, QTimer
from PySide6.QtGui import Qt     # the QtGui flavour of Qt carries Qt.mightBeRichText
from PySide6.QtWidgets import QAbstractItemView, QApplication, QToolTip, QWidget

from .colour import popup_text

# Events that dismiss a popup that is up (Qt's own QToolTip goes on the same ones).
DISMISS = frozenset({
    QEvent.MouseButtonPress, QEvent.MouseButtonDblClick, QEvent.Wheel, QEvent.KeyPress,
    QEvent.WindowDeactivate, QEvent.ApplicationDeactivate, QEvent.Hide,
})
# Qt hides a tooltip it shows itself after 10 s plus 40 ms a character; so does the popup.
LIFETIME_BASE_MS = 10000
LIFETIME_PER_CHAR_MS = 40


# Where `fit_text` prefers to break a word wider than a line: after the last path separator, hyphen
# or underscore that fits (a path's and a file name's own parts), and only when there is none, or
# it would leave a stub, between any two characters.
BREAK_AFTER = '/\\-_'


def _longest_prefix(word, width, fits):
    """The number of leading characters of `word` that `fits` in `width` (at least one)."""
    low, high = 1, len(word)
    while low < high:
        mid = (low + high + 1) // 2
        if fits(word[:mid], width):
            low = mid
        else:
            high = mid - 1
    return low


def _break_word(word, width, fits):
    """`word` as pieces that each fit `width` (a lone character wider than it stays whole)."""
    pieces = []
    while not fits(word, width):
        count = _longest_prefix(word, width, fits)
        cut = max(word.rfind(mark, 0, count) for mark in BREAK_AFTER) + 1
        if cut * 3 < count:     # a separator so early that the piece would be a stub
            cut = count
        pieces.append(word[:cut])
        word = word[cut:]
    return pieces + [word]


def fit_text(text):
    """`text` with every word wider than the popup's text column broken into pieces on separate
    lines; the text itself when no word is that wide.

    fomantic-qt keeps a word whole on a line of its own however wide it is (CSS min-content) and
    draws it past the box, where the popup widget cuts it off. A tooltip's words are file names
    and paths, which have no spaces, so a long one ran out of the popup. The popup keeps Fomantic's
    `max-width` and padding: the column's width is the lib's own, `max-width` less the padding and
    border, and every other line is the lib's own wrapping."""
    style = fomantic_popup.resolve()
    box = style.box
    width = style.max_width - (box.border_width[3] + box.padding[3] + box.padding[1]
                               + box.border_width[1])

    def fits(piece, limit):
        return fomantic_popup.max_content(piece, box.font_px, box.font_weight) <= limit + 1e-6

    lines, changed = [], False
    for line in fomantic_popup.layout(style, text).content_lines:
        if fits(line, width):
            lines.append(line)
            continue
        changed = True      # a line of more than one word fits, so this is one word
        lines.extend(_break_word(line, width, fits))
    return '\n'.join(lines) if changed else text


class TipPopup(fomantic_popup.Popup):
    """A `Popup` for one tooltip: anchored at a widget or at a rectangle of it, bounded by the
    window and the screen, never focused."""

    def __init__(self, target, text, anchor=None):
        super().__init__(target, fit_text(text), hover=False)
        self._anchor = QRect(anchor) if anchor is not None else None
        self.setFocusPolicy(Qt.NoFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)

    def target_rect(self):
        if self._anchor is None:
            return super().target_rect()
        parent = self.parentWidget()
        return QRectF(self._target.mapTo(parent, self._anchor.topLeft()), self._anchor.size())

    def _boundary(self):
        """The window, cut to the screen it is on, in the parent's coordinates."""
        rect = super()._boundary()
        screen = self._target.screen()
        if screen is None:
            return rect
        parent = self.parentWidget()
        available = screen.availableGeometry()
        top_left = parent.mapFromGlobal(available.topLeft())
        return rect.intersected(QRectF(QPointF(top_left), available.size()))


def _alive(obj):
    return obj is not None and shiboken6.isValid(obj)


class TooltipPopups(QObject):
    """The tooltip controller of one application (owned by `ThemeHelpers`)."""

    def __init__(self, app):
        super().__init__(app)
        self._popup = None
        self._target = None
        self._text = ''
        self._anchor = None
        self._dismiss = QTimer(self)
        self._dismiss.setSingleShot(True)
        self._dismiss.timeout.connect(self.hide)
        self._life = QTimer(self)
        self._life.setSingleShot(True)
        self._life.timeout.connect(self.hide)

    # -- state -------------------------------------------------------------------------
    @property
    def active(self):
        """True while a popup is up (the filter only looks at dismissing events then)."""
        return _alive(self._popup) and self._popup.state() == 'visible'

    def popup(self):
        return self._popup if self.active else None

    # -- showing -----------------------------------------------------------------------
    def on_tooltip(self, obj, event):
        """A QEvent.ToolTip reached `obj`; True when the popup took it."""
        if not isinstance(obj, QWidget):
            return False
        text, anchor = self._tip_of(obj, event)
        if not text:
            return False
        if Qt.mightBeRichText(text):
            return False
        if self.show(obj, text, anchor, obj.toolTipDuration()):
            return True
        # nothing fits (a tiny or pop-up window): the themed QToolTip, wrapped like the popup
        self.hide(now=True)
        QToolTip.showText(event.globalPos(), popup_text(text), obj, anchor or QRect(),
                          obj.toolTipDuration())
        return True

    @staticmethod
    def _tip_of(obj, event):
        """(text, anchor rectangle in obj's coordinates or None) a ToolTip over `obj` asks for."""
        view = obj.parent()
        if isinstance(view, QAbstractItemView) and view.viewport() is obj:
            index = view.indexAt(event.pos())
            if index.isValid():
                text = index.data(Qt.ToolTipRole)
                if text:
                    return str(text), view.visualRect(index)
            return view.toolTip(), None
        return obj.toolTip(), None

    def show(self, target, text, anchor=None, duration=-1):
        """Show `text` for `target` (at `anchor`, a rectangle in target's coordinates); False
        when it cannot be a popup (the caller falls back to QToolTip)."""
        if not text or Qt.mightBeRichText(text):
            return False
        window = target.window()
        if window.windowType() in (Qt.Popup, Qt.ToolTip):
            return False
        self._dismiss.stop()
        if (self.active and self._target is target and self._text == text
                and self._anchor == anchor):
            return True
        self.hide(now=True)
        popup = TipPopup(target, text, anchor)
        if not popup.show_popup():
            popup.deleteLater()
            return False
        # Each signal says WHICH popup it is about: the old popup of a replaced tooltip is
        # destroyed (deleteLater) only after its successor is already `self._popup`, and a
        # handler that forgot "the current popup" would then drop the live one and leave it up
        # for good, out of reach of Leave, Esc and the timers.
        popup.destroyed.connect(lambda *_, gone=popup: self._forget(gone))
        self._popup, self._target, self._text, self._anchor = popup, target, text, anchor
        popup.phaseChanged.connect(lambda phase, p=popup: self._phase_changed(p, phase))
        life = duration if duration > 0 else LIFETIME_BASE_MS + LIFETIME_PER_CHAR_MS * len(text)
        self._life.start(life)
        return True

    # -- hiding ------------------------------------------------------------------------
    def hide(self, now=False):
        """Hide the popup (fading out, or at once with now=True) and forget it."""
        self._dismiss.stop()
        self._life.stop()
        popup = self._popup
        if not _alive(popup):
            self._popup = None
            return
        if now:
            self._popup = None
            popup.hide()
            popup.deleteLater()
        else:
            popup.hide_popup()

    def _phase_changed(self, popup, phase):
        if phase != 'hidden' or not _alive(popup):
            return
        if popup is self._popup:
            self._popup = None
        popup.deleteLater()

    def _forget(self, popup):
        if popup is self._popup:
            self._popup = None

    def on_event(self, obj, event):
        """An event that may dismiss the popup that is up (the filter calls this only then)."""
        kind = event.type()
        target = self._target
        if kind == QEvent.Leave:
            if obj is target:
                self._dismiss.start(fomantic_popup.SETTINGS['delay']['hide'])
        elif kind == QEvent.Hide:
            if obj is target:
                self.hide()
        else:       # a key (Esc included), a click, the wheel, a deactivation
            self.hide()


def controller(app=None):
    """The installed `TooltipPopups`, or None when the theme helpers are not installed."""
    from .theme_helpers import theme_helpers
    helpers = theme_helpers(app or QApplication.instance())
    return helpers.tooltips if helpers is not None else None


def show_tip(widget, text, anchor=None, global_pos=None):
    """Show `text` as `widget`'s tooltip, at `anchor` (a QRect in the widget's coordinates; the
    whole widget when None). For a widget that answers QEvent.ToolTip itself (the heatmap's
    cell, a chart's point). True when the popup showed it; False when there is none installed
    (the caller then uses QToolTip) or the text does not fit as a popup."""
    popups = controller()
    return popups is not None and popups.show(widget, text, anchor)


def hide_tip():
    """Hide the popup that is up (a QEvent.ToolTip where there is nothing to say)."""
    popups = controller()
    if popups is not None:
        popups.hide()
