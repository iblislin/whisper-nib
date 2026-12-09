# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Application-wide helpers for what a stylesheet cannot reach on its own.

`install_theme_helpers(app)`, called once after the stylesheet is set:

- the tooltip font is the application font (`QToolTip.setFont`): a platform may give tooltips
  their own smaller class font, as Windows does for menus;
- every scroll bar gets a `ScrollbarFade` (the thumb's 0.2 s fade and window-inactive colour);
- a plain-text tooltip is shown through `popup_text`, so it wraps at the popup's max width
  like a rich one instead of running across the screen on one line.

One event filter on the application does this; it looks at two event types and returns at
once for every other.
"""
from PySide6.QtCore import QEvent, QObject, QRect
from PySide6.QtGui import Qt
from PySide6.QtWidgets import QScrollBar, QToolTip, QWidget

from .colour import popup_text
from .scrollbar import ScrollbarFade


class ThemeHelpers(QObject):
    def __init__(self, app):
        super().__init__(app)
        self.app = app

    def uninstall(self):
        self.app.removeEventFilter(self)
        if getattr(self.app, _ATTR, None) is self:
            setattr(self.app, _ATTR, None)

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind == QEvent.Polish:
            if isinstance(obj, QScrollBar):
                ScrollbarFade.install(obj)
        elif kind == QEvent.ToolTip:
            if isinstance(obj, QWidget):
                text = obj.toolTip()
                if text and not Qt.mightBeRichText(text):
                    QToolTip.showText(event.globalPos(), popup_text(text), obj, QRect(),
                                      obj.toolTipDuration())
                    return True
        return False


_ATTR = '_semantic_theme_helpers'


def theme_helpers(app):
    """The helpers installed on app, or None."""
    return getattr(app, _ATTR, None)


def install_theme_helpers(app):
    """Install the helpers on app (a QApplication) once; returns the filter object.

    Calling it again (e.g. after the font changed) refreshes the tooltip font and keeps the
    one filter that is already installed."""
    QToolTip.setFont(app.font())
    helpers = theme_helpers(app)
    if helpers is None:
        helpers = ThemeHelpers(app)
        app.installEventFilter(helpers)
        setattr(app, _ATTR, helpers)
    for widget in app.allWidgets():
        if isinstance(widget, QScrollBar):
            ScrollbarFade.install(widget)
    return helpers


def remove_theme_helpers(app):
    helpers = theme_helpers(app)
    if helpers is not None:
        helpers.uninstall()
        setattr(app, _ATTR, None)
