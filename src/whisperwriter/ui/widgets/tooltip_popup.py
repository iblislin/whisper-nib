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

Text layout: fomantic-qt 0.1.0 / 0.2.0 `Popup` wraps at spaces only and folds newlines into
spaces, which would run a Chinese sentence out of the popup and lose a paragraph break. The
`TipPopup` here lays the text out itself (`wrap_paragraph`): a break between any two CJK
characters, none before a closing punctuation mark or after an opening one, a newline is a line
break. The measuring and painting calls are fomantic-qt's own, so the box is exactly its box.
That wrapper belongs upstream (`fomantic_qt._textflow.wrap`); when it lands there, this module's
layout shrinks to a call.
"""
import dataclasses

import shiboken6
from fomantic_qt import popup as fomantic_popup
from fomantic_qt._box import text_width
from fomantic_qt._textflow import lu_floor, lu_round, max_content
from fomantic_qt.config import root_px
from PySide6.QtCore import QEvent, QObject, QPointF, QRect, QRectF, QTimer
from PySide6.QtGui import Qt     # the QtGui flavour of Qt carries Qt.mightBeRichText
from PySide6.QtWidgets import QAbstractItemView, QApplication, QToolTip, QWidget

from whisperwriter.ui import tokens

from .colour import popup_text

# Events that dismiss a popup that is up (Qt's own QToolTip goes on the same ones).
DISMISS = frozenset({
    QEvent.MouseButtonPress, QEvent.MouseButtonDblClick, QEvent.Wheel, QEvent.KeyPress,
    QEvent.WindowDeactivate, QEvent.ApplicationDeactivate, QEvent.Hide,
})
# Qt hides a tooltip it shows itself after 10 s plus 40 ms a character; so does the popup.
LIFETIME_BASE_MS = 10000
LIFETIME_PER_CHAR_MS = 40

_CJK_RANGES = ((0x2E80, 0x303F), (0x3040, 0x30FF), (0x3100, 0x312F), (0x3400, 0x4DBF),
               (0x4E00, 0x9FFF), (0xAC00, 0xD7AF), (0xF900, 0xFAFF), (0xFE30, 0xFE4F),
               (0xFF00, 0xFFEF), (0x20000, 0x2FFFF))
_CLOSING = set('，。、；：？！．）〕］｝」』】〉》…‧～ー')   # never the first character of a line
_OPENING = set('（〔［｛「『【〈《')                     # never the last character of a line


def _is_cjk(char):
    code = ord(char)
    return any(low <= code <= high for low, high in _CJK_RANGES)


def break_units(paragraph):
    """A paragraph as (space_before, text) units that may be separated by a line break.

    A Latin word is one unit; every CJK character is one; a closing mark is glued to the
    unit before it and an opening mark to the unit after it, so neither can be left alone at
    the wrong end of a line."""
    units = []
    pending_space, pending_open, in_word = False, '', False
    for char in paragraph:
        if char.isspace():
            pending_space, in_word = True, False
        elif _is_cjk(char):
            in_word = False
            if char in _CLOSING and units and not pending_space:
                units[-1][1] += char
            elif char in _OPENING:
                pending_open += char
            else:
                units.append([pending_space, pending_open + char])
                pending_space, pending_open = False, ''
        elif in_word and not pending_space:
            units[-1][1] += char
        else:
            units.append([pending_space, pending_open + char])
            pending_space, pending_open, in_word = False, '', True
    if pending_open:
        units.append([pending_space, pending_open])
    return [(space, text) for space, text in units]


def wrap_paragraph(paragraph, width, px_size, weight):
    """Greedy wrap of one paragraph (no newline in it) into lines no wider than `width`; a
    unit wider than the line stays whole on a line of its own."""
    units = break_units(paragraph)
    if not units:
        return ['']
    lines, current = [], ''
    for space, text in units:
        candidate = current + (' ' if space and current else '') + text
        if not current or text_width(candidate, px_size, weight) <= width + 1e-6:
            current = candidate
        else:
            lines.append(current)
            current = text
    lines.append(current)
    return lines


def tip_layout(style, text):
    """fomantic_qt.popup.layout for a tooltip: the same chrome and line box arithmetic, with the
    CJK-aware wrap and newlines as line breaks."""
    box = style.box
    top, right, bottom, left = box.padding
    border = box.border_width
    chrome_w = border[3] + left + right + border[1]
    paragraphs = text.splitlines() or ['']
    widest = max(max_content(p, box.font_px, box.font_weight) for p in paragraphs)
    inner = min(widest, style.max_width - chrome_w)
    lines = [line for p in paragraphs
             for line in wrap_paragraph(p, inner, box.font_px, box.font_weight)]
    height = border[0] + lu_floor(top) + lu_floor(bottom) + border[2]
    height += len(lines) * lu_round(style.line_height)
    return fomantic_popup.Layout(inner + chrome_w, height, [], lines)


def _right_arrow_offset(position, target):
    """The offset that makes `fomantic_popup.place` point a right-aligned popup at a narrow target.

    For a target no wider than twice `arrow_pixels_from_edge` (a heatmap cell, a chart point)
    `place` shifts the popup so that the arrow, that many px from the popup's edge, is over the
    target's centre. For the `left` positions it does; for `top right` / `bottom right` it shifts
    the popup the other way (the box ends up 2 x (20 - w/2) px too far left, the arrow beside the
    target, not over it: measured on a 8 px cell, #25). Passing the doubled correction as the
    initial offset gives x = right - width + (20 - w/2). To go when fomantic-qt fixes `place`."""
    edge = fomantic_popup.SETTINGS['arrow_pixels_from_edge']
    if position in ('top right', 'bottom right') and target.width() <= edge * 2:
        return -2 * (edge - target.width() / 2)
    return 0.0


class TipPopup(fomantic_popup.Popup):
    """A `Popup` for one tooltip: anchored at a widget or at a rectangle of it, laid out by
    `tip_layout`, bounded by the window and the screen, never focused."""

    def __init__(self, target, text, anchor=None):
        super().__init__(target, text, hover=False)
        self._anchor = QRect(anchor) if anchor is not None else None
        self.setFocusPolicy(Qt.NoFocus)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)

    def style_now(self):
        # Fomantic states max-width in px at its 14 px rem; the program's lengths scale with its
        # one base font (ui-design.md), as `popup_text` did for QToolTip.
        style = super().style_now()
        max_width = tokens.scaled(tokens.POPUP_MAX_WIDTH_PX, round(root_px()))
        return dataclasses.replace(style, max_width=max_width)

    def layout(self):
        return tip_layout(self.style_now(), self._text)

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

    def _find_position(self):
        """popup.js `set.position` with this class's layout and boundary."""
        position, tried = self._requested, set()
        target, boundary = self.target_rect(), self._boundary()
        for _ in range(fomantic_popup.SETTINGS['max_search_depth'] + 1):
            style = fomantic_popup.resolve(position, self._size, self._inverted)
            style = dataclasses.replace(style, max_width=self.style_now().max_width)
            lay = tip_layout(style, self._text)
            rect = fomantic_popup.place(position, target, lay.width, lay.height, style.distance,
                                        _right_arrow_offset(position, target))
            if not fomantic_popup.offstage(rect, boundary):
                return position, rect
            position = fomantic_popup.next_position(position, tried)
        return None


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
        popup.destroyed.connect(self._forget)
        self._popup, self._target, self._text, self._anchor = popup, target, text, anchor
        popup.phaseChanged.connect(self._phase_changed)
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

    def _phase_changed(self, phase):
        if phase == 'hidden' and _alive(self._popup):
            popup, self._popup = self._popup, None
            popup.deleteLater()

    def _forget(self, *_):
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
