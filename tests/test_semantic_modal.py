# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The themed modal dialog (Fomantic `ui tiny modal`): header, content, actions; the primary
action is a primary button and the default; Esc closes; it replaces raw QMessageBox.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_semantic_modal
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())   # rc.4 wave F: these tests pin the zh-TW wording, now the translation
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import Qt, QTimer  # noqa: E402
from PySide6.QtGui import QFontInfo  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QLabel  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui.widgets.widget_lists import set_style_sheet  # noqa: E402  (GC-safe, #119)
from whisperwriter.semantic_qt import Modal, Progress, build_stylesheet, tokens  # noqa: E402
from whisperwriter.semantic_qt.stylesheet import PRIMARY_VARIANT, ROLE, VARIANT  # noqa: E402
from whisperwriter.ui.widgets.widget_lists import top_level_widgets  # noqa: E402


class Base(unittest.TestCase):
    def modal(self, *args, **kw):
        m = Modal(*args, **kw)
        self.addCleanup(m.deleteLater)
        return m


class Structure(Base):
    def test_header_content_actions(self):
        m = self.modal('有新版本', '要現在下載 0.2.0-rc.4 嗎？')
        no = m.add_action('稍後', 'reject')
        yes = m.add_action('下載', 'accept', primary=True)
        self.assertEqual(m.header.text(), '有新版本')
        self.assertEqual(m.header.property(ROLE), 'modal-header')
        self.assertEqual(m.text_label.text(), '要現在下載 0.2.0-rc.4 嗎？')
        self.assertTrue(m.text_label.wordWrap())
        self.assertEqual(m.actions.property(ROLE), 'modal-actions')
        self.assertEqual(m.property(ROLE), 'modal')
        self.assertEqual(m.buttons(), [no, yes])
        self.assertEqual(yes.property(VARIANT), PRIMARY_VARIANT)
        self.assertIsNone(no.property(VARIANT))
        self.assertTrue(yes.isDefault())
        self.assertEqual(m.windowTitle(), '有新版本')

    def test_custom_content(self):
        m = self.modal('下載更新')
        progress = Progress()
        m.content_layout.addWidget(progress)
        self.assertIs(progress.parentWidget(), m.content)

    def test_tiny_modal_width(self):
        m = self.modal('x', 'y')
        base = QFontInfo(m.font()).pixelSize()
        available = m.screen().availableGeometry().width()
        self.assertEqual(m.width(), min(tokens.scaled(tokens.MODAL_WIDTH_PX, base), available))


class Behaviour(Base):
    def test_clicking_an_action_closes_with_its_role(self):
        m = self.modal('t', 'x')
        m.add_action('取消', 'reject')
        ok = m.add_action('確定', 'accept', primary=True)
        m.show()
        ok.click()
        self.assertEqual(m.clicked_role(), 'accept')
        self.assertEqual(m.result(), QDialog.Accepted)
        self.assertFalse(m.isVisible())

    def test_other_roles_reject_but_say_which(self):
        m = self.modal('t', 'x')
        b = m.add_action('還原', 'restore')
        m.show()
        b.click()
        self.assertEqual(m.clicked_role(), 'restore')
        self.assertEqual(m.result(), QDialog.Rejected)

    def test_primary_action_has_the_focus_when_shown(self):
        m = self.modal('t', 'x')
        m.add_action('稍後', 'reject')
        yes = m.add_action('下載', 'accept', primary=True)
        m.show()
        APP.processEvents()
        if QApplication.focusWidget() is None:
            self.skipTest('offscreen platform gave no focus')
        self.assertIs(QApplication.focusWidget(), yes)

    def test_escape_closes(self):
        m = self.modal('t', 'x')
        m.add_action('確定', 'accept', primary=True)
        m.show()
        APP.processEvents()
        QTest.keyClick(m, Qt.Key_Escape)
        self.assertFalse(m.isVisible())
        self.assertEqual(m.result(), QDialog.Rejected)
        self.assertIsNone(m.clicked_role())

    def test_confirm_helper(self):
        def click_primary():
            for w in top_level_widgets():
                if isinstance(w, Modal) and w.isVisible():
                    w.primary_button().click()
        QTimer.singleShot(0, click_primary)
        self.assertTrue(Modal.confirm(None, '刪除？', '確定要刪除嗎？', yes='刪除', no='取消'))

        def reject():
            for w in top_level_widgets():
                if isinstance(w, Modal) and w.isVisible():
                    w.reject()
        QTimer.singleShot(0, reject)
        self.assertFalse(Modal.confirm(None, '刪除？', '確定要刪除嗎？'))

    def test_message_helper(self):
        seen = []

        def close():
            for w in top_level_widgets():
                if isinstance(w, Modal) and w.isVisible():
                    seen.append((w.header.text(), [b.text() for b in w.buttons()]))
                    w.primary_button().click()
        QTimer.singleShot(0, close)
        Modal.message(None, '更新失敗', '連線逾時')
        self.assertEqual(seen, [('更新失敗', ['確定'])])


class Look(Base):
    def test_stylesheet_has_the_modal_parts(self):
        sheet = build_stylesheet(17)
        for role in ('modal', 'modal-header', 'modal-actions', 'modal-content'):
            self.assertIn(f'[{ROLE}="{role}"]', sheet)
        self.assertIn(tokens.MODAL_ACTIONS_BACKGROUND, sheet)
        self.assertIn(f'font-size: {tokens.px(tokens.MODAL_HEADER_FONT_EM, 17)}px', sheet)

    def test_rendered_white_with_a_grey_action_bar(self):
        sheet = APP.styleSheet()
        self.addCleanup(lambda: set_style_sheet(APP, sheet))
        set_style_sheet(APP, build_stylesheet(max(1, QFontInfo(APP.font()).pixelSize())))
        m = self.modal('標題', '內容')
        m.add_action('確定', 'accept', primary=True)
        m.show()
        APP.processEvents()
        image = m.grab().toImage()
        content = m.content.geometry().center()
        self.assertEqual(image.pixelColor(content.x(), m.content.geometry().top() + 2).name().upper(),
                         tokens.MODAL_BACKGROUND)
        bar = m.actions.geometry()
        self.assertEqual(image.pixelColor(bar.left() + 3, bar.bottom() - 3).name().upper(),
                         tokens.MODAL_ACTIONS_BACKGROUND)


if __name__ == '__main__':
    unittest.main()
