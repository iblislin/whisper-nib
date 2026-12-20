# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The confirmation and the message (ui/widgets/modal.py; #16 F6, #203): fomantic-qt's `Modal` behind
the program's `Modal(title, text, parent)` / `exec()` / `confirm()` / `message()` call shape, in the
parent's window with a dimmer or, with no window to be in, in a frameless window of its own.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_widgets_modal
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402
from shiboken6 import isValid  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from fomantic_qt import modal as fomantic_modal  # noqa: E402
from fomantic_qt._textflow import text_width  # noqa: E402
from fomantic_qt.config import css_px  # noqa: E402

from test_theme import themed  # noqa: E402
from wait_support import wait_for  # noqa: E402
from whisperwriter.ui.widgets.modal import ACCEPT, REJECT, Modal  # noqa: E402
from whisperwriter.ui.widgets.widget_lists import all_widgets, top_level_widgets  # noqa: E402


def dispose(widget):
    """Hide and really delete now: a widget left shown is repainted by the next module's
    `processEvents`, which is fomantic-qt's first read of its em and freezes the configuration."""
    if isValid(widget):
        widget.hide()
        widget.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def open_modals():
    return [w for w in all_widgets(APP) if isinstance(w, Modal) and w.phase() != 'hidden']


def when_shown(action, tries=1000):
    """Run `action(modal)` as soon as a modal has scaled in (the event loop of `exec()` runs it)."""
    def poll(left=[tries]):
        for modal in open_modals():
            if modal.phase() == 'shown':
                action(modal)
                return
        left[0] -= 1
        if left[0]:
            QTimer.singleShot(20, poll)
    QTimer.singleShot(0, poll)


class Base(unittest.TestCase):
    animated = False

    def setUp(self):
        themed(self)        # the application's em first: fomantic-qt freezes it at its first widget
        if not self.animated:       # the scale-in and scale-out are 500 ms each: only `Animation` waits
            patch = mock.patch.dict(fomantic_modal.SETTINGS, {'duration': 0})
            patch.start()
            self.addCleanup(patch.stop)

    def window(self, width=900, height=500):
        w = QWidget()
        w.resize(width, height)
        w.show()
        APP.processEvents()
        self.addCleanup(dispose, w)
        return w

    def modal(self, *args, **kw):
        m = Modal(*args, **kw)
        self.addCleanup(dispose, m.window() if m._standalone is not None else m)
        return m


class Answers(Base):
    def test_confirm_returns_true_on_primary(self):
        when_shown(lambda m: m.primary_button().click())
        self.assertTrue(Modal.confirm(self.window(), '刪除？', '確定要刪除嗎？', yes='刪除', no='取消'))

    def test_confirm_returns_false_on_the_other_action_and_on_escape(self):
        when_shown(lambda m: m.actions()[0].click())
        self.assertFalse(Modal.confirm(self.window(), '刪除？', '確定要刪除嗎？'))
        when_shown(lambda m: QTest.keyClick(m, Qt.Key_Escape))
        self.assertFalse(Modal.confirm(self.window(), '刪除？', '確定要刪除嗎？'))

    def test_the_actions_are_cancel_then_the_primary_ok_by_default(self):
        seen = []
        when_shown(lambda m: (seen.append([b.text() for b in m.actions()]), m.primary_button().click()))
        Modal.confirm(self.window(), 't', 'x')
        self.assertEqual(seen, [['Cancel', 'OK']])

    def test_message_has_one_primary_action_and_waits_for_it(self):
        seen = []
        when_shown(lambda m: (seen.append((m.title(), m.text(), [b.text() for b in m.actions()])),
                              m.primary_button().click()))
        Modal.message(self.window(), '更新失敗', '連線逾時', ok='確定')
        self.assertEqual(seen, [('更新失敗', '連線逾時', ['確定'])])

    def test_the_clicked_role_and_exec_result(self):
        m = self.modal('t', 'x', self.window())
        m.add_action('還原', 'restore')
        ok = m.add_action('確定', ACCEPT, primary=True)
        when_shown(lambda modal: modal.actions()[0].click())
        self.assertEqual(m.exec(), Modal.Rejected)
        self.assertEqual(m.clicked_role(), 'restore')
        when_shown(lambda modal: ok.click())
        self.assertEqual(m.exec(), Modal.Accepted)
        self.assertEqual(m.clicked_role(), ACCEPT)

    def test_escape_and_a_click_on_the_dimmer_reject_without_a_role(self):
        m = self.modal('t', 'x', self.window())
        m.add_action('確定', ACCEPT, primary=True)
        when_shown(lambda modal: QTest.keyClick(modal, Qt.Key_Escape))
        self.assertEqual(m.exec(), Modal.Rejected)
        self.assertIsNone(m.clicked_role())
        when_shown(lambda modal: QTest.mouseClick(modal, Qt.LeftButton, Qt.NoModifier, modal.rect().topLeft()))
        self.assertEqual(m.exec(), Modal.Rejected)
        self.assertIsNone(m.clicked_role())

    def test_the_modal_that_waits_is_the_running_one(self):
        """What main.py's report asks the window system to bring to the front."""
        m = self.modal('t', 'x', self.window())
        ok = m.add_action('確定', ACCEPT, primary=True)
        seen = []
        self.assertIsNone(Modal.running())
        when_shown(lambda modal: (seen.append(Modal.running()), ok.click()))
        m.exec()
        self.assertEqual(seen, [m])
        self.assertIsNone(Modal.running())

    def test_three_roles_come_back_by_name(self):
        for role in ('discard', REJECT, 'apply'):
            with self.subTest(role=role):
                m = Modal('有尚未套用的修改', '要怎麼處理？', self.window())
                self.addCleanup(dispose, m)
                buttons = {r: m.add_action(r, r, primary=(r == 'apply')) for r in ('discard', REJECT, 'apply')}
                when_shown(lambda modal, b=buttons[role]: b.click())
                m.exec()
                self.assertEqual(m.clicked_role(), role)


class Keyboard(Base):
    def test_the_primary_action_has_the_focus_once_shown(self):
        m = self.modal('t', 'x', self.window())
        m.add_action('稍後', REJECT)
        yes = m.add_action('下載', ACCEPT, primary=True)
        seen = []
        when_shown(lambda modal: (seen.append(QApplication.focusWidget()), yes.click()))
        m.exec()
        if seen[0] is None:
            self.skipTest('offscreen platform gave no focus')
        self.assertIs(seen[0], yes)

    def test_focus_stays_inside_the_modal_on_tab(self):
        host = self.window()
        outside = QWidget(host)
        outside.setFocusPolicy(Qt.StrongFocus)
        m = self.modal('t', 'x', host)
        no = m.add_action('稍後', REJECT)
        yes = m.add_action('下載', ACCEPT, primary=True)
        order = []

        def tab(modal):
            for _ in range(4):
                QTest.keyClick(modal.focusWidget() or modal, Qt.Key_Tab)
                order.append(QApplication.focusWidget())
            yes.click()
        when_shown(tab)
        m.exec()
        if order[0] is None:
            self.skipTest('offscreen platform gave no focus')
        self.assertEqual(order, [no, yes, no, yes])
        self.assertNotIn(outside, order)


class Placement(Base):
    def test_it_covers_the_parents_window_and_goes_with_the_animation(self):
        w = self.window(400, 300)
        child = QWidget(w)           # a parent that is not the window itself
        m = self.modal('標題', '內容', child)
        m.add_action('確定', ACCEPT, primary=True)
        self.assertIs(m.parentWidget(), w)
        self.assertEqual(m.phase(), 'hidden')
        m.show_modal()
        self.assertEqual(m.geometry(), w.rect())
        self.assertTrue(m.isVisible())
        m.hide_modal()
        loop_until(lambda: m.phase() == 'hidden')
        self.assertFalse(m.isVisible())

    def test_the_box_follows_a_resize_of_the_window(self):
        w = self.window(900, 500)
        m = self.modal('標題', '內容', w)
        m.add_action('確定', ACCEPT, primary=True)
        m.show_modal()
        loop_until(lambda: m.phase() == 'shown')
        w.resize(1200, 700)
        APP.processEvents()
        self.assertEqual(m.geometry(), w.rect())
        box = m.box_geometry()
        self.assertAlmostEqual(box.center().x(), w.width() / 2, delta=1)
        self.assertAlmostEqual(box.center().y(), w.height() / 2, delta=1)
        m.hide_modal()
        loop_until(lambda: m.phase() == 'hidden')

    def test_a_message_with_no_parent_shows_on_screen(self):
        """The shape of main.py's early start-up message: no window of the program exists."""
        seen = []

        def look(modal):
            host = modal.window()
            screen = host.screen().availableGeometry()
            seen.append((host.isVisible(), host.isWindow(), screen.contains(host.geometry()),
                         host.windowFlags() & Qt.FramelessWindowHint == Qt.FramelessWindowHint))
            modal.primary_button().click()
        when_shown(look)
        Modal.message(None, '另一個 WhisperNib 已在執行', '請在系統匣找它。')
        self.assertEqual(seen, [(True, True, True, True)])

    def test_a_window_that_is_not_on_screen_is_no_place_for_it(self):
        hidden = QWidget()
        hidden.resize(900, 500)
        self.addCleanup(dispose, hidden)
        m = Modal('t', 'x', hidden)
        self.addCleanup(dispose, m.window())
        self.assertIsNot(m.window(), hidden)
        self.assertIsNone(m.parentWidget().parentWidget())

    def test_the_window_of_a_modal_with_no_parent_is_as_big_as_the_box_and_its_shadow(self):
        m = self.modal('標題', '內容')
        m.add_action('確定', ACCEPT, primary=True)
        m.show_modal()
        loop_until(lambda: m.phase() == 'shown')
        lay, outset = m._layout, fomantic_modal.OUTSET
        host = m.window()
        self.assertLessEqual(abs(host.width() - (lay.width + 2 * outset)), 1.5)
        self.assertLessEqual(abs(host.height() - (lay.height + 2 * outset)), 1.5)
        self.assertEqual(m.geometry(), host.rect())
        m.hide_modal()
        loop_until(lambda: m.phase() == 'hidden')
        self.assertFalse(host.isVisible())

    def test_closing_the_window_ends_exec(self):
        w = self.window()
        m = self.modal('t', 'x', w)
        m.add_action('確定', ACCEPT, primary=True)
        QTimer.singleShot(100, lambda: (w.hide(), w.deleteLater()))
        self.assertEqual(m.exec(), Modal.Rejected)

    def test_deleting_the_modal_deletes_its_own_window(self):
        m = Modal('t', 'x')
        host = m.window()
        m.show_modal()
        m.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        APP.processEvents()
        self.assertNotIn(host, top_level_widgets(APP))


class Fit(Base):
    """The Review Focus checks of #16: the program's em, zh-TW text, the window's width."""

    def lay(self, title, text, buttons, parent=None):
        m = self.modal(title, text, parent)
        for label in buttons:
            m.add_action(label, ACCEPT)
        return m, m._compute_layout()

    def test_the_box_is_wider_than_the_design_at_the_programs_larger_text(self):
        em = css_px(14.0)
        self.assertGreater(em, 14.0, 'control: the theme gave fomantic-qt the application em')
        _m, lay = self.lay('t', 'x', ['OK'])
        self.assertAlmostEqual(lay.width, css_px(510.0), delta=1)
        self.assertGreater(lay.width, 510.0)

    def test_three_actions_fit_inside_the_box_in_both_languages(self):
        for labels in (['Discard changes', 'Keep editing', 'Apply and close'],
                       ['放棄修改', '繼續編輯', '套用並關閉']):
            with self.subTest(labels=labels):
                _m, lay = self.lay('t', 'x', labels)
                self.assertGreaterEqual(min(r.left() for r in lay.buttons), 0)
                self.assertLessEqual(max(r.right() for r in lay.buttons), lay.width)

    def test_zh_tw_text_fits_the_content_width(self):
        text = ('無法讀取這個檔案。\n\n第 3 行：缺少「language」欄位，請確認檔案是由 WhisperNib 匯出的設定。'
                '路徑是 /home/someone/一個很長很長的資料夾名稱/another-long-folder-name/設定檔.yaml')
        m, lay = self.lay('匯入失敗', text, ['確定'])
        style = fomantic_modal.resolve('tiny')
        room = lay.width - 2 * style.content_pad
        for line in lay.content_lines:
            self.assertLessEqual(text_width(line, style.content_px, 400), room + 0.5, line)
        self.assertIn('', lay.content_lines, 'a blank line stays a blank line (the paragraph break)')
        self.assertEqual(''.join(lay.content_lines).replace(' ', ''),
                         text.replace('\n', '').replace(' ', ''))

    def test_the_box_follows_its_window_layout_width(self):
        """In a narrow window the box is a share of it (modal.css's tablet and mobile tiers)."""
        narrow = self.window(500, 400)
        wide = self.window(1400, 400)
        _a, small = self.lay('t', 'x', ['OK'], narrow)
        _b, big = self.lay('t', 'x', ['OK'], wide)
        self.assertAlmostEqual(small.width, 0.95 * 500, delta=1)
        self.assertGreater(big.width, small.width)

    def test_adding_an_action_to_a_shown_modal_lays_it_out(self):
        m = self.modal('t', 'x', self.window())
        m.add_action('A', REJECT)
        m.show_modal()
        loop_until(lambda: m.phase() == 'shown')
        late = m.add_action('B', ACCEPT, primary=True)
        self.assertTrue(late.isVisible())
        self.assertGreater(late.width(), 0)
        self.assertTrue(m._box.rect().contains(late.geometry()))
        m.hide_modal()
        loop_until(lambda: m.phase() == 'hidden')


class Animation(Base):
    animated = True

    def test_it_scales_in_then_out_and_exec_waits_for_the_end(self):
        m = self.modal('t', 'x', self.window())
        ok = m.add_action('確定', ACCEPT, primary=True)
        phases = []
        m.phaseChanged.connect(phases.append)
        when_shown(lambda modal: ok.click())
        self.assertEqual(m.exec(), Modal.Accepted)
        self.assertEqual(phases, ['in', 'shown', 'out', 'hidden'])
        self.assertEqual(m.phase(), 'hidden')

    def test_with_motion_reduced_it_appears_and_goes_at_once(self):
        with mock.patch('whisperwriter.ui.widgets.modal.motion.motion_reduced', return_value=True):
            m = self.modal('t', 'x', self.window())
        self.assertEqual([a.duration() for a in m.animations()], [0, 0])


def loop_until(done):
    if not wait_for(done):
        raise AssertionError('timed out')


if __name__ == '__main__':
    unittest.main()
