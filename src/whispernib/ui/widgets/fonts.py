# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Keep a widget at the application's base font.

A platform theme can give whole classes of widgets a font of their own (Windows has one for
list and tree views and their headers: QApplication keeps them in a per-class table), and a
widget of such a class then ignores the base font the application sets. A widget that must
read at the base font (the cells of a table, the items of a dropdown list) takes it explicitly
with `pin_base_font`.
"""
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication


def base_font():
    """The application's base font, with the attributes a widget would otherwise take from
    its class's platform font (family, size) set explicitly."""
    app_font = QApplication.font()
    font = QFont(app_font)
    font.setFamilies(app_font.families())
    if app_font.pointSizeF() > 0:
        font.setPointSizeF(app_font.pointSizeF())
    else:
        font.setPixelSize(app_font.pixelSize())
    return font


def pin_base_font(*widgets):
    """Give each widget the base font explicitly; returns the first widget."""
    font = base_font()
    for widget in widgets:
        widget.setFont(font)
    return widgets[0] if widgets else None
