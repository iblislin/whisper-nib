# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Application-wide helpers for what a stylesheet cannot reach on its own.

`install_theme_helpers(app)`, called once after the stylesheet is set:

- the tooltip font is the application font (`QToolTip.setFont`): a platform may give tooltips
  their own smaller class font, as Windows does for menus;
- every scroll bar gets a `ScrollbarFade` (the thumb's 0.2 s fade and window-inactive colour);
- every tooltip is a Fomantic `ui popup` (#25, `tooltip_popup.TooltipPopups`): a plain-text
  tooltip of any widget or item-view row, with no change at the `setToolTip` call site; rich
  text and pop-up windows keep the themed `QToolTip`, wrapped through `popup_text`.

One event filter on the application does this; it looks at the tooltip event, and at the
events that dismiss a popup only while one is up, and returns at once for every other.
"""
from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QScrollBar, QToolTip

from .scrollbar import ScrollbarFade
from .tooltip_popup import DISMISS, TooltipPopups
from .widget_lists import all_widgets  # the GC-safe walk (#115); see widget_lists.py


class ThemeHelpers(QObject):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.tooltips = TooltipPopups(self)

    def uninstall(self):
        self.tooltips.hide(now=True)
        self.app.removeEventFilter(self)
        if getattr(self.app, _ATTR, None) is self:
            setattr(self.app, _ATTR, None)

    def eventFilter(self, obj, event):
        kind = event.type()
        if kind == QEvent.Polish:
            if isinstance(obj, QScrollBar):
                ScrollbarFade.install(obj)
        elif kind == QEvent.ToolTip:
            return self.tooltips.on_tooltip(obj, event)
        elif self.tooltips.active and (kind in DISMISS or kind == QEvent.Leave):
            self.tooltips.on_event(obj, event)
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
    for widget in all_widgets(app):
        if isinstance(widget, QScrollBar):
            ScrollbarFade.install(widget)
    return helpers


def remove_theme_helpers(app):
    helpers = theme_helpers(app)
    if helpers is not None:
        helpers.uninstall()
        setattr(app, _ATTR, None)
