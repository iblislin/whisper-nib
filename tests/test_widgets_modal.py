# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Every modal of the program (ui/widgets/modal.py; #16 F6, #203): fomantic-qt's `Modal` behind the
program's `Modal(title, text, parent)` / `exec()` / `confirm()` / `message()` call shape, in the
parent's window with a dimmer or, with no window to be in, in a frameless window of its own. The
adapter uses fomantic-qt's public API only; the last class pins that.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_widgets_modal
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import re
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QCoreApplication, QEvent, QEventLoop, QPoint, QSize, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QKeyEvent, QKeySequence, QShortcut  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QLineEdit, QWidget  # noqa: E402
from shiboken6 import isValid  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from fomantic_qt import modal as fomantic_modal  # noqa: E402
from fomantic_qt.config import css_px  # noqa: E402

from test_theme import themed  # noqa: E402
from wait_support import wait_for  # noqa: E402
from whispernib.ui import tokens  # noqa: E402
from whispernib.ui.widgets.modal import ACCEPT, REJECT, Modal  # noqa: E402
from whispernib.ui.widgets.widget_lists import all_widgets, top_level_widgets  # noqa: E402

MODAL_PY = os.path.join(REPO, 'src', 'whispernib', 'ui', 'widgets', 'modal.py')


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


def loop_until(done):
    if not wait_for(done):
        raise AssertionError('timed out')


def label_of(modal):
    return modal.findChildren(QLabel)[0]


class Base(unittest.TestCase):
    REAL_MODALS = True          # tests/modal_guard.py
    animated = False

    def setUp(self):
        themed(self)        # the application's em first: fomantic-qt freezes it at its first widget
        if not self.animated:       # the scale-in and scale-out are 300 ms each: only `Animation` waits
            patch = mock.patch.object(tokens, 'DURATION_FAST_MS', 0)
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

    def test_a_question_can_have_a_red_button_for_what_deletes(self):
        seen = []
        when_shown(lambda m: (seen.append([b.variant for b in m.actions()]), m.primary_button().click()))
        self.assertTrue(Modal.confirm(self.window(), 't', 'x', yes='刪除', variant='red'))
        when_shown(lambda m: (seen.append([b.variant for b in m.actions()]), m.primary_button().click()))
        Modal.confirm(self.window(), 't', 'x')
        self.assertEqual(seen, [['default', 'red'], ['default', 'primary']])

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

    def test_escape_rejects_without_a_role(self):
        m = self.modal('t', 'x', self.window())
        m.add_action('確定', ACCEPT, primary=True)
        when_shown(lambda modal: QTest.keyClick(modal, Qt.Key_Escape))
        self.assertEqual(m.exec(), Modal.Rejected)
        self.assertIsNone(m.clicked_role())

    def test_a_click_on_the_dimmer_does_nothing_as_the_programs_dimmer_never_did(self):
        m = self.modal('t', 'x', self.window())
        ok = m.add_action('確定', ACCEPT, primary=True)

        def click_beside_the_box(modal):
            QTest.mouseClick(modal, Qt.LeftButton, Qt.NoModifier, QPoint(5, 5))
            self.assertEqual(modal.phase(), 'shown')
            ok.click()
        when_shown(click_beside_the_box)
        self.assertEqual(m.exec(), Modal.Accepted)

    def test_three_roles_come_back_by_name(self):
        for role in ('discard', REJECT, 'apply'):
            with self.subTest(role=role):
                m = Modal('有尚未套用的修改', '要怎麼處理？', self.window())
                self.addCleanup(dispose, m)
                buttons = {r: m.add_action(r, r, primary=(r == 'apply')) for r in ('discard', REJECT, 'apply')}
                when_shown(lambda modal, b=buttons[role]: b.click())
                m.exec()
                self.assertEqual(m.clicked_role(), role)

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

    def test_exec_returns_when_the_box_starts_to_go_not_after_it_has_gone(self):
        m = self.modal('t', 'x', self.window())
        ok = m.add_action('確定', ACCEPT, primary=True)
        when_shown(lambda modal: ok.click())
        phases = []
        m.phaseChanged.connect(phases.append)
        m.exec()
        self.assertIn(m.phase(), ('out', 'hidden'))
        self.assertNotIn('hidden', phases[:-1])

    def test_dispose_deletes_the_modal_once_it_has_gone(self):
        window = self.window()
        m = Modal('t', 'x', window)
        ok = m.add_action('確定', ACCEPT, primary=True)
        when_shown(lambda modal: ok.click())
        m.exec()
        m.dispose()
        loop_until(lambda: (QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete),
                            not isValid(m))[1])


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


class KeysBesideTheBox(Base):
    """A click on the title or on the dimmed page takes the focus from the box. The window behind the
    question then got the next key: Esc closed it, Enter was its "OK"."""

    class Window(QWidget):
        def __init__(self):
            super().__init__()
            self.keys = []
            self.field = QLineEdit(self)        # where Tab would go

        def keyPressEvent(self, event):
            self.keys.append(event.key())

    def ask(self, *keys, click='title', blocking=True):
        """(window, modal, phase after the keys) of a question that gets `click`, then `keys` as the
        window system sends them: to the window, and Qt chooses the widget."""
        window = self.Window()
        window.resize(900, 600)
        window.show()
        window.activateWindow()
        self.addCleanup(dispose, window)
        loop_until(lambda: QApplication.activeWindow() is window)
        m = self.modal('t', 'x', window, blocking=blocking)
        m.add_action('取消', REJECT)
        yes = m.add_action('刪除', ACCEPT, primary=True)
        m.show_modal()
        loop_until(lambda: m.phase() == 'shown')
        self.assertIs(QApplication.focusWidget(), yes)
        box = m.box_geometry().toRect()
        at = {'title': QPoint(box.center().x(), box.top() + 12), 'dimmer': QPoint(5, 5), None: None}[click]
        if at is not None:
            QTest.mouseClick(window.windowHandle(), Qt.LeftButton, Qt.NoModifier, m.mapTo(window, at))
            self.assertIsNone(QApplication.focusWidget())       # (control: the click does what is told above)
        for key in keys:
            QTest.keyClick(window.windowHandle(), key)
        return window, m, m.phase()

    def test_escape_answers_the_question_and_not_the_window(self):
        for click in ('title', 'dimmer'):
            with self.subTest(click=click):
                window, m, phase = self.ask(Qt.Key_Escape, click=click)
                self.assertEqual((window.keys, m.result()), ([], Modal.Rejected))
                self.assertIn(phase, ('out', 'hidden'))     # (at once with less motion)

    def test_enter_and_other_keys_do_nothing(self):
        window, m, phase = self.ask(Qt.Key_Return, Qt.Key_Enter, Qt.Key_F5, Qt.Key_A)
        self.assertEqual((window.keys, phase), ([], 'shown'))

    def test_tab_goes_back_into_the_box(self):
        _window, m, _phase = self.ask(Qt.Key_Tab)
        self.assertIn(QApplication.focusWidget(), m.actions())

    def test_a_held_escape_does_not_answer(self):
        window, m, _phase = self.ask()
        QApplication.sendEvent(window, QKeyEvent(QEvent.Type.KeyPress, Qt.Key_Escape, Qt.NoModifier, '', True))
        self.assertEqual((window.keys, m.phase()), ([], 'shown'))

    def test_a_shortcut_of_the_window_waits_too(self):
        """Qt looks for a shortcut before it sends the key press (the correction window has Ctrl+0)."""
        for click in (None, 'title'):       # None: the focus is still on a button of the box
            with self.subTest(click=click):
                window, m, _phase = self.ask(click=click)
                fired = []
                shortcut = QShortcut(QKeySequence('Ctrl+0'), window)
                shortcut.activated.connect(lambda fired=fired: fired.append(1))
                QTest.keyClick(window.windowHandle(), Qt.Key_0, Qt.ControlModifier)
                self.assertEqual((fired, m.phase()), ([], 'shown'))
                m.reject()
                QTest.keyClick(window.windowHandle(), Qt.Key_0, Qt.ControlModifier)
                self.assertEqual(fired, [1])        # (control: it works when nothing waits)

    def test_the_window_has_its_keys_again_when_the_question_is_answered(self):
        window, m, _phase = self.ask(Qt.Key_Escape)
        loop_until(lambda: m.phase() == 'hidden')
        QTest.keyClick(window, Qt.Key_F5)
        self.assertEqual(window.keys, [Qt.Key_F5])

    def test_a_notice_that_blocks_nothing_leaves_the_keys_to_the_window(self):
        window, m, _phase = self.ask(click=None, blocking=False)
        QTest.keyClick(window, Qt.Key_F5)
        self.assertEqual((window.keys, m.phase()), ([Qt.Key_F5], 'shown'))


class Text(Base):
    def test_every_text_can_be_selected_and_copied(self):
        """An error message: it was a selectable QLabel, and it still is."""
        m = self.modal('匯入失敗', '無法讀取這個檔案。', self.window())
        self.assertTrue(label_of(m).textInteractionFlags() & Qt.TextSelectableByMouse)

    def test_a_text_that_looks_like_html_is_html_only_for_who_says_so(self):
        """An error text can quote a file of somebody else, a picture or a link in it included."""
        text = 'a<br><br>b <a href="https://example.org">link</a> <img src="file:///x.png">'
        m = self.modal('t', text, self.window())
        self.assertIn('&lt;a href=', label_of(m).text())
        self.assertIn('&lt;img', label_of(m).text())
        m = self.modal('t', text, self.window(), rich=True)
        self.assertEqual(label_of(m).textFormat(), Qt.RichText)
        self.assertTrue(label_of(m).openExternalLinks())
        self.assertIn('<a href=', label_of(m).text())

    def test_a_question_can_be_rich_too(self):
        seen = []
        when_shown(lambda modal: (seen.append(label_of(modal).text()), modal.reject()))
        Modal.confirm(self.window(), 't', 'a<br>b', rich=True)
        self.assertIn('a<br>b', seen[0])

    def test_a_plain_text_with_a_newline_keeps_it_and_shows_markup_as_it_is(self):
        m = self.modal('t', 'line one\nline two with a & b', self.window())
        self.assertIn('line one<br>line two with a &amp; b', label_of(m).text())

    def test_rich_true_makes_a_text_without_a_tag_rich(self):
        m = self.modal('t', 'plain', self.window(), rich=True)
        self.assertTrue(label_of(m).textInteractionFlags() & Qt.LinksAccessibleByMouse)

    def test_the_title_and_the_text_change_while_it_is_open(self):
        m = self.modal('t', 'one line', self.window())
        m.add_action('確定', ACCEPT, primary=True)
        m.show_modal()
        height = m.box_geometry().height()
        m.set_title('another')
        m.set_text('word ' * 120)
        self.assertEqual((m.title(), m.windowTitle()), ('another', 'another'))
        self.assertGreater(m.box_geometry().height(), height)
        m.hide_modal()


class Content(Base):
    def test_a_content_widget_is_in_the_modal(self):
        content = QCheckBox('Also revoke the key')
        m = self.modal('Sign out', 'Sign out?', self.window(), content=content)
        m.add_action('確定', ACCEPT, primary=True)
        m.show_modal()
        self.assertTrue(content.isVisible())
        self.assertIs(m.content(), content)
        m.hide_modal()

    def test_the_primary_action_takes_the_focus_although_the_content_has_a_stop(self):
        m = self.modal('t', 'x', self.window(), content=QLineEdit())
        m.add_action('稍後', REJECT)
        yes = m.add_action('下載', ACCEPT, primary=True)
        seen = []
        when_shown(lambda modal: (seen.append(QApplication.focusWidget()), yes.click()))
        m.exec()
        if seen[0] is None:
            self.skipTest('offscreen platform gave no focus')
        self.assertIs(seen[0], yes)


class Placement(Base):
    def test_it_covers_the_parents_window(self):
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
            box = modal.box_geometry().toAlignedRect()
            box.moveTopLeft(host.mapToGlobal(box.topLeft()))     # the window is wider than a screen may be
            seen.append((host.isVisible(), host.isWindow(), screen.contains(box),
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

    def test_the_window_of_a_modal_with_no_parent_is_as_tall_as_the_box_and_its_shadow(self):
        m = self.modal('標題', '內容')
        m.add_action('確定', ACCEPT, primary=True)
        m.show_modal()
        loop_until(lambda: m.phase() == 'shown')
        host, outset = m.window(), fomantic_modal.OUTSET
        box = m.box_size(QSize(1000, 1000))
        self.assertEqual(host.width(), 1000)
        self.assertLessEqual(abs(host.height() - (box.height() + 2 * outset)), 1.5)
        self.assertEqual(m.geometry(), host.rect())
        g = m.box_geometry()
        self.assertAlmostEqual(g.center().x(), host.width() / 2, delta=1)
        m.hide_modal()
        loop_until(lambda: m.phase() == 'hidden')
        self.assertFalse(host.isVisible())

    def test_its_window_follows_a_text_that_changes(self):
        m = self.modal('標題', '內容')
        m.add_action('確定', ACCEPT, primary=True)
        m.show_modal()
        loop_until(lambda: m.phase() == 'shown')
        height = m.window().height()
        m.set_text('一行很長的內容 ' * 80)
        self.assertGreater(m.window().height(), height)
        self.assertEqual(m.geometry(), m.window().rect())

    def test_closing_the_window_ends_exec(self):
        w = self.window()
        m = self.modal('t', 'x', w)
        m.add_action('確定', ACCEPT, primary=True)
        QTimer.singleShot(100, lambda: (w.hide(), w.deleteLater()))
        self.assertEqual(m.exec(), Modal.Rejected)

    def test_the_window_does_not_own_the_loop_that_runs(self):
        # Deleted with the window, the loop would go on in freed memory (#268). That crashes only
        # now and then without the environment of tools/run_tests_parallel.py.
        w = self.window()
        m = self.modal('t', 'x', w)
        owned = []

        def look():
            owned.append(w.findChildren(QEventLoop))
            m.reject()
        QTimer.singleShot(0, look)
        m.exec()
        self.assertEqual(owned, [[]])

    def test_deleting_the_modal_deletes_its_own_window(self):
        m = Modal('t', 'x')
        host = m.window()
        m.show_modal()
        m.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        APP.processEvents()
        self.assertNotIn(host, top_level_widgets(APP))

    def test_a_notice_that_does_not_block_lets_the_window_be_used(self):
        w = self.window(900, 500)
        m = self.modal('t', 'x', w, blocking=False)
        m.add_action('確定', ACCEPT, primary=True)
        m.show_modal()
        loop_until(lambda: m.phase() == 'shown')
        probe = QCheckBox('behind', w)
        probe.move(20, 20)
        probe.show()
        QTest.mouseClick(probe, Qt.LeftButton, Qt.NoModifier, QPoint(5, 5))
        self.assertTrue(probe.isChecked())
        self.assertEqual(m.phase(), 'shown')
        m.hide_modal()


class Fit(Base):
    """The Review Focus checks of #16: the program's em, zh-TW text, the window's width."""

    def box(self, title, text, buttons, parent=None):
        m = self.modal(title, text, parent)
        for label in buttons:
            m.add_action(label, ACCEPT)
        return m

    def test_the_box_is_wider_than_the_design_at_the_programs_larger_text(self):
        self.assertGreater(css_px(14.0), 14.0, 'control: the theme gave fomantic-qt the application em')
        size = self.box('t', 'x', ['OK']).box_size(QSize(1000, 700))
        self.assertAlmostEqual(size.width(), css_px(510.0), delta=1)
        self.assertGreater(size.width(), 510.0)

    def test_three_actions_fit_inside_the_box_in_both_languages(self):
        for labels in (['Discard changes', 'Keep editing', 'Apply and close'],
                       ['放棄修改', '繼續編輯', '套用並關閉']):
            with self.subTest(labels=labels):
                m = self.box('t', 'x', labels, self.window(1000, 600))
                m.show_modal()
                box = m.box_geometry()
                left = min(b.mapTo(m, QPoint(0, 0)).x() for b in m.buttons)
                right = max(b.mapTo(m, QPoint(b.width(), 0)).x() for b in m.buttons)
                self.assertGreaterEqual(left, box.left())
                self.assertLessEqual(right, box.right())
                m.hide_modal()

    def test_zh_tw_text_wraps_inside_the_box(self):
        text = ('無法讀取這個檔案。\n\n第 3 行：缺少「language」欄位，請確認檔案是由 WhisperNib 匯出的設定。')
        m = self.box('匯入失敗', text, ['確定'], self.window(1000, 600))
        m.show_modal()
        label = label_of(m)
        g = m.box_geometry()
        self.assertLessEqual(label.mapTo(m, QPoint(label.width(), 0)).x(), g.right())
        self.assertGreater(label.height(), 3 * label.fontMetrics().height())    # it wrapped
        self.assertIn('<br><br>', label.text())                                 # the break stayed
        m.hide_modal()

    def test_the_box_follows_the_width_of_a_narrow_window(self):
        narrow, wide = self.window(500, 400), self.window(1400, 400)
        small = self.box('t', 'x', ['OK'], narrow).box_size()
        big = self.box('t', 'x', ['OK'], wide).box_size()
        self.assertAlmostEqual(small.width(), 0.95 * 500, delta=1)
        self.assertGreater(big.width(), small.width())

    def test_a_text_taller_than_the_window_scrolls_and_the_actions_stay(self):
        win = self.window(1000, 400)
        m = self.box('t', 'long text ' * 600, ['OK'], win)
        m.show_modal()
        self.assertLessEqual(m.box_geometry().height(), 0.8 * 400 + 1)
        self.assertLess(m.buttons[0].mapTo(win, QPoint(0, m.buttons[0].height())).y(), win.height())
        m.hide_modal()


class Animation(Base):
    animated = True

    def test_it_scales_in_then_out_and_exec_waits_for_the_start_of_the_end(self):
        m = self.modal('t', 'x', self.window())
        ok = m.add_action('確定', ACCEPT, primary=True)
        phases = []
        m.phaseChanged.connect(phases.append)
        when_shown(lambda modal: ok.click())
        self.assertEqual(m.exec(), Modal.Accepted)
        self.assertEqual(phases, ['in', 'shown', 'out'])
        loop_until(lambda: m.phase() == 'hidden')

    def test_it_takes_300_ms_for_the_box_and_the_dimmer_not_fomantics_500(self):
        m = self.modal('t', 'x', self.window())
        self.assertEqual(tokens.DURATION_FAST_MS, 300)
        self.assertEqual([a.duration() for a in m.animations()], [tokens.DURATION_FAST_MS] * 2)

    def test_with_motion_reduced_it_appears_and_goes_at_once(self):
        with mock.patch('whispernib.ui.widgets.modal.motion.motion_reduced', return_value=True):
            m = self.modal('t', 'x', self.window())
        self.assertEqual([a.duration() for a in m.animations()], [0, 0])


class PublicApiOnly(unittest.TestCase):
    """The adapter reads no private name of fomantic-qt (an underscore name of its modules or of a
    `Modal`): a release of the library may rename any of them."""

    def test_no_private_name_of_the_library_is_used(self):
        with open(MODAL_PY, encoding='utf-8') as f:
            tree = ast.parse(f.read())
        found = []
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith('fomantic_qt'):
                found += [(node.lineno, a.name) for a in node.names if a.name.startswith('_')]
                if any(part.startswith('_') for part in node.module.split('.')):
                    found.append((node.lineno, node.module))
            if isinstance(node, ast.Attribute) and node.attr.startswith('_') and not node.attr.startswith('__'):
                # `self._x` is the adapter's own; `fomantic_modal._x` or `modal._x` is the library's
                if not (isinstance(node.value, ast.Name) and node.value.id in ('self', 'cls', 'Modal')):
                    found.append((node.lineno, node.attr))
        self.assertEqual(found, [])

    def test_the_names_of_the_library_it_does_not_own_are_not_set_on_self(self):
        """`self._box`, `self._layout` ... would be reads of the library's own state."""
        with open(MODAL_PY, encoding='utf-8') as f:
            source = f.read()
        for name in ('_box', '_layout', '_snapshot', '_compute_layout', '_opacity', '_scale', '_phase',
                     '_size', '_use_body', '_label', '_scroll', '_holder', '_content', '_dimmer'):
            with self.subTest(name=name):
                self.assertIsNone(re.search(rf'self\.{name}\b', source))

    def test_the_scan_finds_a_private_name_it_is_given(self):
        """Control: the scan above reads a name that is there."""
        tree = ast.parse('import fomantic_qt.modal as m\nx = m.Modal._compute_layout\n'
                         'from fomantic_qt._textflow import wrap\n')
        names = [n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)]
        self.assertIn('_compute_layout', names)
        imports = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
        self.assertTrue(any(part.startswith('_') for part in imports[0].module.split('.')))


if __name__ == '__main__':
    unittest.main()
