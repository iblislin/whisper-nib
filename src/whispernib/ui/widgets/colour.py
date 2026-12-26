# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Colour and text helpers every window shares: a QColor from a token, tooltip text wrapped like a
Fomantic popup, and a note line's level.

They were part of the former in-repo form module (#16, Task A2 moved them here: none of them has a
fomantic-qt counterpart, and every window uses them whichever widget library draws its boxes).
"""
import html

from PySide6.QtGui import QColor, QFontInfo, QFontMetrics
from PySide6.QtWidgets import QToolTip

from whisperwriter.ui import tokens
from whisperwriter.ui.stylesheet import NOTE_LEVEL, NOTE_LEVELS


def qcolor(css):
    """A QColor from '#RRGGBB' or 'rgba(r, g, b, a)' (a in 0..1), as the tokens are written."""
    css = css.strip()
    if css.startswith('rgba('):
        r, g, b, a = (part.strip() for part in css[5:-1].split(','))
        return QColor(int(r), int(g), int(b), round(float(a) * 255))
    return QColor(css)


def css_color(color):
    return f'rgba({color.red()}, {color.green()}, {color.blue()}, {color.alphaF():.3f})'


def popup_text(text, font=None, max_px=None):
    """Tooltip text that wraps at Semantic's popup max-width (250px at 14 px, scaled).

    Qt only word-wraps rich-text tooltips and picks its own width; a one-cell table of a
    fixed width is the rich-text way to cap it. Short text stays one line. `font` defaults to
    the tooltip's own font (QToolTip.font()), so the wrap decision is measured in the font the
    tooltip is drawn in. No `<p>`: a paragraph would bring its block margins into the popup.
    """
    if not text:
        return ''
    font = font or QToolTip.font()
    fm = QFontMetrics(font)
    max_px = max_px or tokens.scaled(tokens.POPUP_MAX_WIDTH_PX, max(1, QFontInfo(font).pixelSize()))
    body = html.escape(text).replace('\n', '<br>')
    if fm.horizontalAdvance(text) <= max_px and '\n' not in text:
        return f'<span style="white-space:pre">{body}</span>'
    return f'<table width="{max_px}" cellpadding="0" cellspacing="0"><tr><td>{body}</td></tr></table>'


def set_note(label, text, level='normal'):
    """Set a note line's text and its level: 'normal' (hint grey), 'warning' (Fomantic orange)
    or 'error' (Fomantic red). The level never carries the meaning alone: the text says it."""
    if level not in NOTE_LEVELS:
        raise ValueError(f'unknown note level: {level}')
    label.setText(text or '')
    if label.property(NOTE_LEVEL) != level:
        label.setProperty(NOTE_LEVEL, level)
        label.style().unpolish(label)
        label.style().polish(label)
