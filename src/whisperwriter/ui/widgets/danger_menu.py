# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A QMenu with one entry that cannot be undone, on a soft red ground (#327): the colours of
Fomantic's negative message, a tone stronger under the pointer and the keyboard.

A style sheet cannot select one item of a QMenu, so that entry is painted a second time with the
rules of a QMenu that is never shown. Size, padding, icon column, keyboard and the disabled look
are those of the other entries: it is the same style drawing the same option.
"""
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QMenu, QStyle, QStyleOptionMenuItem

from whisperwriter.ui import tokens
from whisperwriter.ui.widgets.left_click_menu import left_click_only


class DangerMenu(QMenu):
    def __init__(self, parent=None):
        super().__init__(parent)
        left_click_only(self)
        self._danger = None
        self.danger_rules = QMenu(self)     # never shown: only its rules are used
        self.danger_rules.setStyleSheet(
            f'QMenu::item {{ background: {tokens.ERROR_BACKGROUND}; color: {tokens.ERROR_TEXT}; }}'
            f'QMenu::item:selected {{ background: {tokens.ERROR_ITEM_HOVER_BACKGROUND};'
            f' color: {tokens.ERROR_TEXT}; }}'
            f'QMenu::item:disabled {{ color: {tokens.DISABLED_TEXT}; }}')

    def set_danger(self, action):
        self._danger = action

    def paintEvent(self, event):
        super().paintEvent(event)
        action = self._danger
        if action is None or not action.isVisible():
            return
        rect = self.actionGeometry(action)
        if not event.region().intersects(rect):
            return
        option = QStyleOptionMenuItem()
        self.initStyleOption(option, action)
        option.rect = rect
        painter = QPainter(self)
        painter.setClipRect(rect)
        rules = self.danger_rules
        rules.ensurePolished()
        rules.style().drawControl(QStyle.CE_MenuItem, option, painter, rules)
        painter.end()
