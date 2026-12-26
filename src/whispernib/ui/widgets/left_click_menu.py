# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Only the left button chooses an entry of a menu (#362, the maintainer's rule, 2026-12-25).

    self.menu = left_click_only(QMenu(self))

Qt takes any button: a second right click on the tray icon, by a hand that had moved a little, chose
「結束」 and ended the program. Now a click with another button inside the menu does nothing and the menu
stays open. So does the way to press the right button, keep it down, move to an entry and let go: the
menu waits for a left click. A click outside closes the menu and the keyboard works, both as ever.

A filter and not a menu class with mouse events of its own: what an entry does would then run inside
Python's call into Qt, which keeps Python's lock (.claude/rules/pyside-pitfalls.md, rule 11).

It holds for the menus that this program makes. The desktop draws the tray menu itself on some Linux
desktops, and Qt makes the menu with Copy and Paste of a text box.
`tests/test_left_click_menu.py` finds a QMenu in src/ that was not given to it.
"""
from PySide6.QtCore import QEvent, QObject, Qt

CLICKS = (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
          QEvent.Type.MouseButtonDblClick)


class _LeftClickOnly(QObject):
    def eventFilter(self, menu, event):
        return (event.type() in CLICKS and event.button() != Qt.MouseButton.LeftButton
                and menu.rect().contains(event.position().toPoint()))


def left_click_only(menu):
    """Returns `menu`."""
    menu.installEventFilter(_LeftClickOnly(menu))
    return menu
