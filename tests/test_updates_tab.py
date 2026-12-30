# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The Updates page (rc.5 item 11) and, since #144, the whole update on it: the question, the
download, what it waits for, and its failures, over the real UpdateController with the real
worker threads; only the network and the installation are stand-ins.

Run:  ~/venv/whisper-nib-314/bin/python tools/run_tests_parallel.py --modules test_updates_tab
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import os
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QMenu  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from fomantic_qt.contrib.centered_progress import CenteredProgress  # noqa: E402
from updater_support import end_controller, end_worker  # noqa: E402
from wait_support import assert_within, wait_out_timers  # noqa: E402
from whispernib import app_info  # noqa: E402
from whispernib import app_paths  # noqa: E402
from whispernib import error_log  # noqa: E402
from whispernib import main  # noqa: E402
from whispernib import msi_ready  # noqa: E402
from whispernib import update_blockers  # noqa: E402
from whispernib import update_ui  # noqa: E402
from whispernib import update_toast  # noqa: E402
from whispernib import updater  # noqa: E402
from whispernib.input_simulation import (  # noqa: E402
    OWN_WINDOW, SCREEN_LOCKED, TYPING_STOPPED, PasteNotSent,
)
from whispernib.ui.widgets.modal import Modal  # noqa: E402
from whispernib.ui.widgets.table import Table  # noqa: E402
from whispernib.tray import Tray  # noqa: E402
from whispernib.typing_worker import OrderedWorker  # noqa: E402
from whispernib.ui import app_window as aw  # noqa: E402
from whispernib.ui import theme  # noqa: E402
from whispernib.ui.correction_popup import CorrectionPopup  # noqa: E402
from whispernib.ui.updates_block import UpdatesBlock  # noqa: E402
from test_settings_widgets import patched_config  # noqa: E402
from whispernib.utils import ConfigManager  # noqa: E402

NOTES = 'https://example.invalid/releases/v0.3.4'
SIZE = 109_800_000


def dispose(widget):
    """Hide and really delete a window now: deleteLater() alone waits for an event loop that
    unittest never runs, so every AppWindow would stay alive and each later theme restyle
    would walk all of them."""
    widget.hide()
    widget.deleteLater()
    APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def offer(version='0.3.4'):
    return updater.Update(version, f'v{version}', NOTES, {'name': 'x.msi', 'size': SIZE}, {})


class FakeUpdater:
    """Downloads what `steps` says, on the worker's thread: a tuple is a progress report, an
    Event is waited for (a cancel ends the wait, unless `deaf`), an exception is raised."""
    installed = '0.3.3'

    def __init__(self, folder):
        self.folder, self.steps, self.deaf, self.downloads = folder, [], False, 0
        self.path = os.path.join(folder, 'x.msi')
        self.ended = threading.Event()

    def download(self, _update, _folder, progress, cancel):
        self.downloads += 1
        self.ended.clear()
        try:
            for step in list(self.steps):
                if isinstance(step, tuple):
                    progress(*step)
                elif isinstance(step, Exception):
                    raise step
                else:
                    while not step.wait(0.002):
                        if cancel.is_set() and not self.deaf:
                            raise updater.Cancelled('cancelled')
            with open(self.path, 'wb') as f:
                f.write(b'msi')
            return self.path
        finally:
            self.ended.set()


class Case(unittest.TestCase):
    def setUp(self):
        out = contextlib.redirect_stdout(io.StringIO())
        out.__enter__()
        self.addCleanup(out.__exit__, None, None, None)
        patched_config(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.upd = FakeUpdater(tmp.name)
        self.gate = threading.Event()
        self.notes, self.clicks, self.installed, self.blockers = [], [], [], []
        self.ctl = update_ui.UpdateController(
            lambda _t, m: self.notes.append(m), lambda: self.fail('it quit'), auto_check=False,
            upd=self.upd, updates_dir=tmp.name, show_page=self.show_page,
            find_blockers=lambda: list(self.blockers),
            notify_click=lambda _t, m, on_click: (self.notes.append(m), self.clicks.append(on_click)))
        self.ctl.install = self.installed.append
        self.window = None
        # whatever a failed test left running ends here, not in the next test (#136)
        self.addCleanup(end_controller, self.ctl)
        self.addCleanup(self.let_the_download_end)

    def let_the_download_end(self):
        self.upd.deaf = True
        self.gate.set()

    def build(self):
        window = aw.AppWindow()
        self.addCleanup(dispose, window)
        window.set_update_controller(self.ctl, '')
        return window

    def show_page(self):
        """What main.WhisperWriterApp.open_updates_page does, the window built on demand."""
        if self.window is None:
            self.window = self.build()
        self.window.open_updates()

    @property
    def block(self):
        return self.window.updates_block

    def on_screen(self, *names):
        """The named parts of the block that are visible."""
        return [name for name in names if getattr(self.block, name).isVisible()]

    BUTTONS = ('install_button', 'decline_button', 'confirm_button', 'stop_button')

    def available(self):
        self.ctl.on_check_finished(offer(), None, False)

    def ask(self):
        self.available()
        self.ctl.start_update()

    def download(self, *steps):
        self.upd.steps = list(steps)
        self.ask()
        self.ctl.confirm()

    def reach(self, state):
        assert_within(self, lambda: self.ctl.state == state,
                      f'the state {state!r} (it is {self.ctl.state!r})')


class TheTab(Case):
    def setUp(self):
        super().setUp()
        self.window = aw.AppWindow()
        self.addCleanup(dispose, self.window)

    def test_the_tab_is_always_there_with_the_facts_on_top(self):
        w = self.window
        index = [w.tabs.tabText(i) for i in range(w.tabs.count())].index('更新')
        self.assertTrue(w.tabs.isTabVisible(index))
        self.assertIs(w.tab_pages['updates'].widget().layout().itemAt(0).widget(), self.block)

    def test_it_shows_the_version_and_the_channel(self):
        table = self.block.findChild(Table)
        self.assertEqual([table.cell(r, 0) for r in range(table.row_count())],
                         ['版本', '更新管道'])

    def test_without_an_updater_it_says_why_and_offers_nothing(self):
        self.window.set_update_controller(None, 'not a frozen <build>')
        self.window.open_updates()
        self.assertFalse(self.block.check_button.isEnabled())
        self.assertEqual(self.on_screen(*self.BUTTONS, 'row'), [])
        self.assertIn('not a frozen &lt;build&gt;', self.block.message.text())
        self.assertEqual(self.block.message.variant(), 'warning')

    def test_a_controller_taken_away_is_not_listened_to_any_more(self):
        self.window.set_update_controller(self.ctl, '')
        self.window.set_update_controller(None, 'x')
        self.available()
        self.assertNotIn('0.3.4', self.block.message.text())

    def test_the_about_button_comes_here_and_starts_one_check(self):
        # #244: the About button opens this page AND starts the check its own button starts
        w = self.window
        w.set_update_controller(self.ctl, '')
        w.tabs.setCurrentIndex(0)
        with mock.patch('whispernib.updater.Worker') as worker:
            w.about_page.check_button.click()
        self.assertIs(w.tabs.currentWidget(), w.tab_pages['updates'])
        worker.assert_called_once()
        self.assertEqual(self.ctl.state, 'checking')
        self.assertFalse(self.block.check_button.isEnabled())
        w.set_update_controller(None, 'not a frozen build')
        self.assertTrue(w.about_page.check_button.isEnabled())

    def test_a_second_about_click_while_the_check_runs_starts_no_second_one(self):
        # #244: a check already running means the About button only switches to this page
        w = self.window
        w.set_update_controller(self.ctl, '')
        with mock.patch('whispernib.updater.Worker') as worker:
            w.about_page.check_button.click()
            w.about_page.check_button.click()
        worker.assert_called_once()
        self.assertEqual(self.ctl.state, 'checking')
        self.assertIs(w.tabs.currentWidget(), w.tab_pages['updates'])


class TheCheck(Case):
    def setUp(self):
        super().setUp()
        self.show_page()

    def said(self):
        return self.block.message.variant(), self.block.message.text()

    def test_the_button_asks_for_a_manual_check_and_waits_for_it(self):
        self.assertFalse(self.block.message.isVisible(), 'nothing is said before a check')
        with mock.patch('whispernib.updater.Worker') as worker:
            self.block.check_button.click()
        worker.assert_called_once()
        self.assertEqual(self.ctl.state, 'checking')
        self.assertFalse(self.block.check_button.isEnabled())
        self.assertIn('正在檢查', self.said()[1])
        self.ctl.on_check_finished(None, None, True)
        self.assertEqual(self.said()[0], 'positive')
        self.assertIn('0.3.3 已是最新版本', self.said()[1])
        self.assertTrue(self.block.check_button.isEnabled())

    def test_a_failed_check_is_a_warning_with_the_reason_as_it_is(self):
        self.ctl.on_check_finished(None, updater.UpdateError('<img src=x>'), False)
        self.assertEqual(self.said()[0], 'warning')
        self.assertIn('檢查更新失敗', self.said()[1])
        self.assertIn('&lt;img src=x&gt;', self.said()[1])

    def test_why_nothing_was_checked_is_said_as_it_is(self):
        """#401: the AppImage's old file under its second name; no word of a check that failed."""
        self.ctl.last_check = ('told', 'rename <X.previous>')
        self.ctl.stateChanged.emit()
        self.assertEqual(self.said()[0], 'warning')
        self.assertIn('rename &lt;X.previous&gt;', self.said()[1])
        self.assertNotIn('檢查更新失敗', self.said()[1])

    def test_a_new_version_with_a_link_to_its_notes(self):
        self.available()
        self.assertEqual(self.ctl.state, 'available')
        self.assertIn('有新版本 0.3.4', self.said()[1])
        self.assertIn('0.3.3', self.said()[1])
        self.assertIn(f'<a href="{NOTES}">', self.said()[1])
        self.assertTrue(self.block.message.is_rich() and self.block.message.opens_links())
        self.assertEqual(self.on_screen(*self.BUTTONS, 'row'), ['install_button'])
        self.assertEqual(self.block.install_button.text(), '下載並更新')

    def test_a_manual_check_clears_the_failure_shown(self):
        self.available()
        self.ctl._fail('x')
        with mock.patch('whispernib.updater.Worker'):
            self.ctl.check(manual=False)
            self.assertEqual(self.ctl.state, 'failed', 'a check nobody asked for leaves it alone')
            self.ctl.on_check_finished(offer(), None, False)
            self.assertEqual(self.ctl.state, 'failed')
            self.block.check_button.click()
        self.assertEqual(self.ctl.state, 'checking')


class TheQuestion(Case):
    def test_from_the_tray_the_window_is_built_and_opens_on_it(self):
        menu = QMenu()
        self.addCleanup(menu.deleteLater)
        self.ctl.add_actions(menu, menu)
        self.available()
        self.assertIsNone(self.window, 'control: there is no window yet')
        self.ctl.update_action.trigger()
        self.assertTrue(self.window.isVisible())
        self.assertIs(self.window.tabs.currentWidget(), self.window.tab_pages['updates'])
        message = self.block.message
        self.assertEqual(message.header_text(), '要更新到 0.3.4 嗎？')
        self.assertIn('109.8 MB', message.text())
        self.assertIn(f'<a href="{NOTES}">', message.text())
        self.assertEqual(self.on_screen(*self.BUTTONS, 'row'), ['decline_button', 'confirm_button'])
        self.assertEqual(self.upd.downloads, 0)

    def test_from_the_notification_as_well(self):
        self.available()
        self.assertIn('有新版本 0.3.4', self.notes[-1])
        self.clicks[-1]()
        self.assertEqual(self.ctl.state, 'asking')
        self.assertTrue(self.block.confirm_button.isVisible())

    def test_enter_confirms_right_after_it_was_asked(self):
        self.upd.steps = [self.gate]
        self.ask()
        assert_within(self, lambda: self.block.confirm_button.hasFocus(), 'the focus on 「更新」')
        self.assertIn('109.8 MB', self.block.confirm_button.accessibleDescription())
        QTest.keyClick(self.block.confirm_button, Qt.Key_Return)
        self.assertEqual(self.ctl.state, 'downloading')
        # the second half of a double Enter neither cancels it nor closes the window
        assert_within(self, lambda: self.block.hasFocus(), 'the focus on the block')
        QTest.keyClick(QApplication.focusWidget(), Qt.Key_Return)
        self.assertEqual(self.ctl.state, 'downloading')
        self.assertTrue(self.window.isVisible())

    def test_a_key_still_held_down_does_not_answer_it(self):
        self.ask()
        for key in (Qt.Key_Return, Qt.Key_Space):
            APP.sendEvent(self.block.confirm_button, QKeyEvent(
                QEvent.KeyPress, key, Qt.NoModifier, '', True))
        self.assertEqual(self.ctl.state, 'asking')

    def test_esc_leaves_the_question_and_the_next_one_closes_the_window(self):
        self.ask()
        assert_within(self, lambda: self.block.confirm_button.hasFocus(), 'the focus on 「更新」')
        QTest.keyClick(self.block.confirm_button, Qt.Key_Escape)
        self.assertEqual(self.ctl.state, 'available')
        self.assertTrue(self.window.isVisible())
        assert_within(self, lambda: self.block.install_button.hasFocus(), 'the focus on 「下載並更新」')
        QTest.keyClick(self.block.install_button, Qt.Key_Escape)
        self.assertFalse(self.window.isVisible())

    def test_esc_on_another_page_closes_the_window(self):
        self.ask()
        self.window.tabs.setCurrentIndex(0)
        QTest.keyClick(self.window, Qt.Key_Escape)
        self.assertFalse(self.window.isVisible())
        self.assertEqual(self.ctl.state, 'asking')

    def test_cancel_downloads_nothing(self):
        self.ask()
        self.block.decline_button.click()
        self.assertEqual(self.ctl.state, 'available')
        self.assertEqual(self.upd.downloads, 0)

    def test_the_question_is_not_lost_while_another_page_is_shown(self):
        self.ask()
        self.window.tabs.setCurrentIndex(0)
        self.window.close()
        self.ctl.show_page()
        self.assertTrue(self.block.confirm_button.isVisible())


class TheDownload(Case):
    def test_it_counts_in_megabytes_with_a_decimal_that_moves(self):
        self.download((0, SIZE), (49_500_000, SIZE), self.gate)
        assert_within(self, lambda: self.block.row.text() == '已下載 49.5 / 109.8 MB', 'the bytes')
        self.assertEqual(self.ctl.state, 'downloading')
        self.assertEqual(self.on_screen(*self.BUTTONS, 'row'), ['row'])
        self.assertTrue(self.block.row.cancel_button.isVisible())
        self.assertFalse(self.block.check_button.isEnabled())
        # the percentage sits in the middle of the track (the maintainer, 2026-12-16)
        self.assertEqual(len(self.block.row.findChildren(CenteredProgress)), 1)

    def test_it_goes_on_with_the_window_closed_and_the_page_is_right_again(self):
        more = threading.Event()
        self.download((10_000_000, SIZE), more, (90_000_000, SIZE), self.gate)
        assert_within(self, lambda: self.ctl.progress[0] == 10_000_000, 'the first report')
        self.window.tabs.setCurrentIndex(0)
        self.window.close()
        more.set()
        assert_within(self, lambda: self.ctl.progress[0] == 90_000_000, 'the second report')
        self.ctl.start_update()                     # 「更新到 0.3.4…」 in the tray
        self.assertEqual(self.ctl.state, 'downloading', 'it asks nothing a second time')
        assert_within(self, lambda: self.block.row.text() == '已下載 90.0 / 109.8 MB', 'the page')
        self.assertEqual(self.upd.downloads, 1)

    def test_a_page_built_in_the_middle_shows_the_truth(self):
        self.show_page = lambda: None
        self.ctl.show_page = lambda: None
        self.download((49_500_000, SIZE), self.gate)
        assert_within(self, lambda: self.ctl.progress[0], 'the first report')
        self.window = self.build()
        self.window.open_updates()
        self.assertEqual(self.block.row.text(), '已下載 49.5 / 109.8 MB')
        self.gate.set()
        assert_within(self, lambda: self.installed, 'the installation')

    def test_a_page_built_after_a_failure_shows_the_place_it_stopped_at(self):
        self.ctl.show_page = lambda: None
        self.download((49_500_000, SIZE), updater.UpdateError('x'))
        self.reach('failed')
        self.window = self.build()
        self.window.open_updates()
        self.assertEqual(self.block.row.state, 'failed')
        self.assertAlmostEqual(self.block.row.percent, 45.08, places=1)

    def test_the_file_is_checked_then_installed(self):
        self.download((SIZE, SIZE), self.gate)
        self.reach('verifying')
        # #250: the steps in words, with a bar that shows no number
        self.assertEqual(self.on_screen('row', 'steps', 'stop_button'), ['steps', 'stop_button'])
        self.assertEqual(self.block.steps.states(), ['done', 'now', 'later', 'later'])
        self.assertEqual(self.block.steps.bar.line(), '正在檢查下載的檔案…')
        self.assertEqual(self.block.steps.bar.indeterminate(), 'sliding')
        self.assertFalse(self.block.steps.bar.show_text)
        self.assertEqual(self.block.message.header_text(), '正在更新到 0.3.4')
        self.gate.set()
        self.reach('installing')
        self.assertEqual(self.on_screen('row', 'steps', 'stop_button'), ['steps'])
        self.assertEqual(self.block.steps.states(), ['done', 'done', 'now', 'later'])
        self.assertIn('自動開啟', self.block.message.text())
        assert_within(self, lambda: self.installed, 'the installation')
        self.assertEqual(self.installed, [self.upd.path])
        self.assertEqual([n for n in self.notes if '準備好' in n], [], 'nothing was waited for')

    def test_a_failure_stays_on_the_page_with_its_reason_and_retry(self):
        self.download((49_500_000, SIZE), updater.UpdateError('連線 <中斷>'))
        self.reach('failed')
        self.assertIn('連線 &lt;中斷&gt;', self.block.message.text())
        self.assertIn('連線 <中斷>', self.notes[-1])
        self.assertEqual(self.on_screen(*self.BUTTONS, 'row'), ['row'])
        self.assertTrue(self.block.row.retry_button.isVisible())
        self.window.close()
        self.clicks[-1]()                           # the notification shows the failure, it does
        self.assertEqual(self.ctl.state, 'failed')  # not ask again
        self.assertTrue(self.block.row.retry_button.isVisible())
        self.upd.steps = [(1_000_000, SIZE), self.gate]
        self.block.row.retry_button.click()         # it was confirmed: no second question
        self.assertEqual(self.ctl.state, 'downloading')
        assert_within(self, lambda: self.block.row.text() == '已下載 1.0 / 109.8 MB', 'a new count')
        self.gate.set()
        assert_within(self, lambda: self.installed, 'the installation')

    def test_retry_asks_again_when_another_version_was_found_meanwhile(self):
        # #355: the answer was for 0.3.4; a check after the failure offers 0.3.5
        self.download(updater.UpdateError('x'))
        self.reach('failed')
        self.ctl.on_check_finished(offer('0.3.5'), None, False)
        self.assertEqual(self.ctl.state, 'failed')
        self.block.row.retry_button.click()
        self.assertEqual((self.ctl.state, self.upd.downloads), ('asking', 1))
        self.assertEqual(self.block.message.header_text(), '要更新到 0.3.5 嗎？')

    def test_a_restart_that_breaks_the_program_keeps_its_window(self):
        self.ctl.warn_restart = mock.Mock()
        self.download(updater.RestartBreaks(['a.dll'], True))
        self.reach('failed')
        self.ctl.warn_restart.assert_called_once_with(['a.dll'], True)
        self.assertEqual([n for n in self.notes if '更新失敗' in n], [], 'the window says it')

    def test_a_check_that_ends_during_it_changes_nothing(self):
        self.download((1, SIZE), self.gate)
        self.ctl.checking = True                    # begun before the question was answered
        self.ctl.on_check_finished(offer('0.3.5'), None, False)
        self.assertEqual(self.ctl.pending.version, '0.3.4')
        self.assertEqual(self.ctl.state, 'downloading')
        self.ctl.check(manual=True)
        self.assertFalse(self.ctl.checking)


class Cancelling(Case):
    def assert_cancelled(self):
        self.assertEqual(self.ctl.state, 'cancelled')
        self.assertIn('已取消更新', self.block.message.text())
        self.assertEqual(self.on_screen(*self.BUTTONS, 'row'), ['install_button'])

    def test_the_row_answers_at_once_and_waits_for_the_worker_before_another_begins(self):
        self.upd.deaf = True                        # a read that hangs on a dead line
        self.download((10_000_000, SIZE), self.gate, (20_000_000, SIZE))
        assert_within(self, lambda: self.ctl.progress[0], 'the first report')
        self.block.row.cancel_button.click()
        self.assert_cancelled()
        self.assertFalse(self.block.install_button.isEnabled())
        self.assertFalse(self.block.check_button.isEnabled())
        self.ctl.start_update()
        self.ctl.confirm()
        self.assertEqual(self.upd.downloads, 1)
        states = []
        self.ctl.stateChanged.connect(lambda: states.append(self.ctl.state))
        self.gate.set()                             # a late report, then the end of the download
        assert_within(self, lambda: not self.ctl.stopping, 'the worker to end')
        self.assertEqual(set(states), {'cancelled'}, 'the late report brings nothing back')
        self.assert_cancelled()
        self.assertTrue(self.block.install_button.isEnabled())
        self.assertFalse(os.path.exists(self.upd.path), 'the file that was complete after all')
        wait_out_timers(self, update_ui.INSTALL_DELAY_MS, 'an installation')
        self.assertEqual(self.installed, [])

    def test_in_the_instant_the_download_ends(self):
        # the worker has ended and its report is on its way to the GUI thread
        self.download()
        self.assertTrue(self.upd.ended.wait(20))
        self.ctl.cancel()
        assert_within(self, lambda: not self.ctl.stopping, 'the report')
        self.assert_cancelled()
        self.assertFalse(os.path.exists(self.upd.path))
        wait_out_timers(self, update_ui.INSTALL_DELAY_MS, 'an installation')
        self.assertEqual(self.installed, [])        # (positive control: TheDownload)

    def test_while_the_file_is_checked(self):
        self.download((SIZE, SIZE), self.gate)
        self.reach('verifying')
        self.ctl.cancel()
        assert_within(self, lambda: not self.ctl.stopping, 'the worker to end')
        self.assert_cancelled()

    def test_while_it_waits_for_the_user(self):
        self.blockers = ['dictation']
        self.download()
        self.reach('waiting')
        self.assertTrue(os.path.exists(self.upd.path), 'control')
        self.block.stop_button.click()
        self.assert_cancelled()
        self.assertFalse(os.path.exists(self.upd.path))
        self.blockers = []
        wait_out_timers(self, update_ui.LOOK_MS + update_ui.INSTALL_DELAY_MS, 'a look')
        self.assertEqual(self.installed, [])

    def test_the_program_is_ended_while_it_waits(self):
        # the AppImage's new file would stay hidden beside the old one, 110 MB, until the next update
        self.blockers = ['dictation']
        self.download()
        self.reach('waiting')
        QTimer.singleShot(0, APP.quit)
        APP.exec()
        self.assertFalse(os.path.exists(self.upd.path))

    def test_cancelling_when_there_is_nothing_to_cancel(self):
        self.ask()
        self.ctl.cancel()
        self.assertEqual(self.ctl.state, 'asking')

    def test_after_it_the_update_can_be_asked_for_again(self):
        self.download((1_000_000, SIZE), self.gate)
        assert_within(self, lambda: self.ctl.progress[0] == 1_000_000, 'the first report')
        self.ctl.cancel()
        assert_within(self, lambda: not self.ctl.stopping, 'the worker to end')
        self.block.install_button.click()
        self.assertEqual(self.ctl.state, 'asking')
        self.block.confirm_button.click()
        self.assertEqual(self.block.row.state, 'waiting', 'the bar begins at nothing')
        self.assertEqual(self.block.row.percent, 0)


class TheInstallation(Case):
    """#250: install() for real, up to the start of msiexec."""

    def setUp(self):
        super().setUp()
        del self.ctl.install                        # the class's own again
        self.order, self.threads = [], {}
        self.rest, self.quits = threading.Event(), []
        self.addCleanup(self.rest.set)
        self.ctl.quit_app = lambda: self.quits.append(1)
        self.ctl.exit_now = lambda code: self.did('exit')
        self.ctl.prepare_exit = self.release
        self.launch_error = None
        for name, stand_in in (
                ('installer_present', lambda *_a, **_k: True),
                ('installer_needs_elevation', lambda *_a, **_k: False),
                ('check_installer_allowed', lambda *_a, **_k: None),
                ('launch_installer', self.launch)):
            patch = mock.patch.object(updater, name, stand_in)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.object(update_toast.Notice, 'show', lambda _self: self.did('notice'))
        patch.start()
        self.addCleanup(patch.stop)
        self.cleared = []
        patch = mock.patch.object(update_toast.Notice, 'clear', lambda _self: self.cleared.append(1))
        patch.start()
        self.addCleanup(patch.stop)
        self.said = []                              # (the real one would wait for a click)
        patch = mock.patch.object(update_ui.Modal, 'message', lambda *a: self.said.append(a[2]))
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.end_installation)      # first of all: the stand-ins are still there

    def end_installation(self):
        """Also after a failed test: no worker goes on into the next one (#136)."""
        self.rest.set()
        end_worker(self.ctl)

    def did(self, what):
        self.order.append(what)
        self.threads[what] = threading.current_thread() is threading.main_thread()

    def release(self):
        self.did('release')

        def rest():
            self.rest.wait(20)
            self.did('engine closed')
        return rest

    def launch(self, *_a, **_k):
        self.did('msiexec')
        if self.launch_error is not None:
            raise self.launch_error
        return SimpleNamespace(pid=9)

    def pending_file(self):
        return os.path.exists(updater.pending_path(self.upd.folder))

    def pressing_host(self):
        """main's own press of the activation key, with everything around it quiet."""
        class Host:
            on_activation = main.WhisperWriterApp.on_activation
            hold_dictations = main.WhisperWriterApp.hold_dictations

            def __init__(self):
                self.started = []
                self.local_model, self.result_thread, self.input_simulator = object(), None, None
                self._last_activation = float('-inf')

            def start_result_thread(self):
                self.started.append(1)
                self.result_thread = SimpleNamespace(isRunning=lambda: True)

        host = Host()
        self.ctl.hold_dictations = host.hold_dictations
        self.ctl.find_blockers = lambda: update_blockers.find(host)
        return host

    def test_a_press_after_the_last_look_starts_no_recording(self):
        # #355: the key listener runs until begin_cleanup stops it
        host = self.pressing_host()
        release = self.ctl.prepare_exit

        def pressed_then_released():
            host.on_activation()
            return release()
        self.ctl.prepare_exit = pressed_then_released
        self.rest.set()
        self.download()
        assert_within(self, lambda: 'exit' in self.order, 'the end of the program')
        self.assertEqual(host.started, [])

    def test_a_press_before_the_last_look_is_waited_for_and_the_key_works_again(self):
        host = self.pressing_host()
        self.ctl.prepare_exit = self.release
        host.on_activation()                        # control: the key works before the update
        self.assertEqual(host.started, [1])
        self.download()
        self.reach('waiting')
        self.assertEqual((self.ctl.blockers, self.order), (['dictation'], []))

    def test_the_keys_are_given_back_when_the_release_is_called_off(self):
        held = []
        self.ctl.hold_dictations = held.append
        # something that begins between the look before the installation and the last one
        self.ctl.find_blockers = lambda: ['dictation'] if held else []
        self.download()
        self.reach('waiting')
        self.assertEqual((held[:2], self.order), ([True, False], []))
        self.ctl.cancel()

    def test_the_page_goes_on_while_the_engine_is_closed(self):
        self.download()
        assert_within(self, lambda: self.block.steps.isVisible() and self.order == ['release'],
                      'the release')
        turns = []                                  # the GUI thread is free: its timers run
        timer = QTimer()
        timer.timeout.connect(lambda: turns.append(1))
        timer.start(0)
        assert_within(self, lambda: len(turns) > 20, 'the event loop')
        timer.stop()
        self.assertEqual(self.block.steps.bar.line(), '正在關閉語音引擎…')
        self.assertEqual(self.order, ['release'], 'control: the engine is still being closed')
        self.rest.set()
        assert_within(self, lambda: 'exit' in self.order, 'the end')
        self.assertEqual(self.order, ['release', 'engine closed', 'notice', 'msiexec', 'exit'])
        self.assertEqual(self.threads, {'release': True, 'engine closed': False, 'notice': False,
                                        'msiexec': False, 'exit': False})
        self.assertTrue(self.pending_file())
        assert_within(self, lambda: self.block.steps.states() == ['done'] * 3 + ['now'], 'the page')
        self.assertIn('正在啟動安裝程式', self.block.steps.bar.line())

    def test_clicks_do_nothing_once_the_program_is_ending(self):
        self.download()
        assert_within(self, lambda: self.order == ['release'], 'the release')
        tabs = self.window.tabs
        before = tabs.currentIndex()
        QTest.mouseClick(self.block.check_button, Qt.LeftButton)
        QTest.keyClick(self.window, Qt.Key_Escape)
        self.assertEqual(tabs.currentIndex(), before)
        self.assertTrue(self.window.isVisible())
        self.launch_error = OSError('refused')
        self.rest.set()
        assert_within(self, lambda: self.quits, 'the program to quit')
        QTest.keyClick(self.window, Qt.Key_Escape)      # positive control: keys count again
        self.assertFalse(self.window.isVisible())

    def test_something_begun_in_the_last_instant_puts_it_off(self):
        looks = iter([[], [], ['dictation']])       # the third look is the worker's question
        self.ctl.find_blockers = lambda: next(looks, list(self.blockers))
        self.blockers = ['dictation']
        self.download()
        self.reach('waiting')
        self.assertEqual(self.order, [], 'nothing was released')
        self.assertFalse(self.pending_file())
        self.blockers = []
        self.rest.set()
        assert_within(self, lambda: 'exit' in self.order, 'the installation after all')

    def test_a_program_that_holds_a_file_is_named(self):
        free = threading.Event()
        self.addCleanup(free.set)

        def held(_folder, children_too=True, on_wait=None):
            if children_too:
                on_wait(['Backup'])
                free.wait(20)
        self.ctl.install_dir = self.upd.folder
        self.rest.set()
        with mock.patch.object(updater, 'check_files_free', held), \
                mock.patch.object(updater, 'check_nothing_queued', lambda _f: None):
            self.download()
            assert_within(self, lambda: self.ctl.programs == ['Backup'], 'the name')
            self.assertEqual(self.block.steps.bar.line(), '等待這些程式放開 WhisperNib 的檔案：Backup')
            self.assertEqual(self.block.steps.states(), ['done', 'done', 'now', 'later'])
            free.set()
            assert_within(self, lambda: 'exit' in self.order, 'the end')

    def test_a_release_that_fails_ends_the_program(self):
        def broken():
            raise RuntimeError('half way')
        self.ctl.prepare_exit = broken
        with mock.patch.object(sys, 'excepthook', lambda *_a: None), \
                contextlib.redirect_stderr(io.StringIO()):
            self.download()
            assert_within(self, lambda: self.quits, 'the program to quit')
        self.assertNotIn('msiexec', self.order)
        self.assertFalse(self.pending_file())
        self.assertEqual(len(self.said), 1)

    def test_a_failed_start_takes_the_notification_away(self):
        self.launch_error = OSError('refused')
        self.rest.set()
        self.download()
        assert_within(self, lambda: self.quits, 'the program to quit')
        self.assertEqual(self.cleared, [1])
        # said in a window: the tray icon, which shows the notifications, is gone (#130)
        self.assertEqual(self.said, ['更新沒有完成，WhisperNib 即將結束。請再開啟一次。\n\n原因：refused'])

    def test_the_notification_says_what_to_do_when_the_program_does_not_come_back(self):
        """A failed msiexec shows no error and starts nothing: this text is all that is left."""
        shown = []
        self.rest.set()
        with mock.patch.object(update_toast.Notice, 'show', lambda notice: shown.append(notice.text)):
            self.download()
            assert_within(self, lambda: 'exit' in self.order, 'the end')
        self.assertEqual(shown, ['大約半分鐘，完成後 WhisperNib 會自動開啟。如果過了幾分鐘還沒有開啟，請從「開始」'
                                 '功能表開啟，或重新安裝一次。'])

    def test_an_exit_before_the_answer_starts_no_installer(self):
        handover = update_ui.Handover(SimpleNamespace(send=lambda *_a: None))
        self.ctl._phase, self.ctl._handover = 'installing', handover
        self.ctl.cancel()                           # aboutToQuit
        with self.assertRaises(updater.Cancelled):
            handover()
        self.ctl.on_release_asked(handover)
        self.assertEqual(self.order, [], 'and the late question releases nothing')

    def test_the_log_has_the_time_of_every_step(self):
        self.rest.set()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.download((SIZE, SIZE))
            assert_within(self, lambda: 'exit' in self.order, 'the end')
        steps = [line.split(': ')[2] for line in out.getvalue().splitlines() if ': step: ' in line]
        self.assertEqual(steps, ['download verified', 'last checks', 'ready to install',
                                 'files released', 'msiexec started'])


class WaitingForTheUser(Case):
    def test_it_says_what_for_once_and_goes_on_by_itself(self):
        self.blockers = ['dictation', 'settings']
        self.download()
        self.reach('waiting')
        self.assertEqual(self.block.message.header_text(), '0.3.4 已準備好')
        self.assertIn('錄音', self.block.message.text())
        self.assertIn('設定', self.block.message.text())
        self.assertEqual(self.on_screen(*self.BUTTONS, 'row'), ['stop_button'])
        self.assertEqual(len([n for n in self.notes if '準備好' in n]), 1)
        self.blockers = ['settings']
        assert_within(self, lambda: '錄音' not in self.block.message.text(), 'the shorter list')
        self.assertEqual(self.installed, [])
        self.assertEqual(len([n for n in self.notes if '準備好' in n]), 1, 'said once')
        self.window.close()
        self.clicks[-1]()
        self.assertTrue(self.block.stop_button.isVisible())
        self.blockers = []
        assert_within(self, lambda: self.installed, 'the installation')
        self.assertFalse(self.ctl._look_timer.isActive())

    def test_another_installation_is_named_and_waited_for(self):
        running = [True]                            # #211
        self.ctl._other_installation = msi_ready.BusyWait(lambda: running[0])
        self.download()
        self.reach('waiting')
        self.assertIn('另一個安裝', self.block.message.text())
        self.assertIn('另一個安裝', [n for n in self.notes if '準備好' in n][0])
        self.assertEqual(self.on_screen(*self.BUTTONS, 'row'), ['stop_button'])
        self.assertEqual(self.installed, [])
        running[0] = False
        assert_within(self, lambda: self.installed, 'the installation')

    def test_the_wait_for_another_installation_can_be_cancelled(self):
        self.ctl._other_installation = msi_ready.BusyWait(lambda: True)
        self.download()
        self.reach('waiting')
        QTest.mouseClick(self.block.stop_button, Qt.LeftButton)
        self.assertEqual(self.ctl.state, 'cancelled')
        self.assertFalse(self.ctl._look_timer.isActive())
        self.assertEqual(self.installed, [])
        self.assertFalse(os.path.exists(self.upd.path))

    def test_after_ten_minutes_of_another_installation_it_goes_on(self):
        now = [0.0]
        self.ctl._other_installation = msi_ready.BusyWait(lambda: True, lambda: now[0])
        self.download()
        self.reach('waiting')
        now[0] = msi_ready.WAIT_S - 1
        self.ctl._install_when_free()
        self.assertEqual((self.ctl.state, self.installed), ('waiting', []))
        now[0] = msi_ready.WAIT_S
        assert_within(self, lambda: self.installed, 'the installation')

    def test_a_file_that_is_no_package_is_a_failure_that_says_what_to_do(self):
        with mock.patch.object(msi_ready, 'package_error', lambda path: 1620):
            self.download()
            self.reach('failed')
        self.assertIn('1620', self.block.message.text())
        self.assertIn('防毒', self.block.message.text())
        self.assertEqual(self.installed, [])

    def test_something_that_begins_in_the_last_moment_stops_it(self):
        self.download()
        self.reach('installing')
        self.blockers = ['dictation']               # the key was pressed right now
        self.reach('waiting')
        self.assertEqual(self.installed, [])
        self.blockers = []
        assert_within(self, lambda: self.installed, 'the installation')

    def test_a_check_after_the_wait_that_fails_is_a_failure_like_any_other(self):
        self.blockers = ['settings']
        checks = []

        def before_install():
            checks.append(1)
            if len(checks) == 2:
                raise updater.UpdateError('磁碟空間不足')
        self.ctl.before_install = before_install
        self.download()
        self.reach('waiting')
        self.blockers = []
        self.reach('failed')
        self.assertIn('磁碟空間不足', self.block.message.text())
        self.assertEqual(self.installed, [])


class WhatCountsAsBusy(Case):
    """update_blockers.find over a stand-in for the application with a real window."""

    def setUp(self):
        super().setUp()
        self.window = aw.AppWindow()
        self.addCleanup(dispose, self.window)
        self.app = SimpleNamespace(settings_window=self.window)

    def found(self):
        return update_blockers.find(self.app)

    def test_nothing(self):
        self.assertEqual(self.found(), [])
        self.assertEqual(update_blockers.find(SimpleNamespace()), [])

    def test_a_transcript_that_could_not_be_saved(self):          # #351
        unsaved = ['1']
        self.app.transcripts_store = SimpleNamespace(unsaved=lambda: unsaved)
        self.assertEqual(self.found(), ['unsaved'])
        unsaved.clear()
        self.assertEqual(self.found(), [])
        self.assertIn('逐字稿', update_ui.blocker_text('unsaved'))

    def test_the_sound_of_a_window_that_is_recorded(self):          # #376
        running = [True]
        self.app.program_recording = SimpleNamespace(recording=lambda: running[0], holds_an_update=lambda: False)
        self.assertEqual(self.found(), ['recording'])
        running[0] = False
        self.assertEqual(self.found(), [])
        self.assertIn('錄製', update_ui.blocker_text('recording'))

    def test_a_recording_and_its_text_until_it_is_typed(self):
        running = [True]
        self.app.result_thread = SimpleNamespace(isRunning=lambda: running[0])
        self.assertEqual(self.found(), ['dictation'])
        running[0] = False
        self.assertEqual(self.found(), [])
        self.app.typist, typed = OrderedWorker('typing'), threading.Event()
        self.addCleanup(self.app.typist.close)
        self.addCleanup(typed.set)
        self.app.typist.submit(typed.wait, 20)
        self.assertEqual(self.found(), ['dictation'])
        typed.set()
        assert_within(self, lambda: self.found() == [], 'the text to be typed')

    def test_a_correction_submitted_in_the_popup_until_its_paste_went_out(self):
        popup = CorrectionPopup(player=mock.Mock())
        self.addCleanup(dispose, popup)
        self.app.correction_popup = popup
        pasted = []
        popup.paste_requested.connect(lambda text, _target: pasted.append((text, popup.pastes_pending)))
        with mock.patch('whispernib.ui.correction_popup.is_wayland', return_value=False):
            popup._submitted('甲', None)
            popup._submitted('乙', None)
        self.assertEqual(self.found(), ['dictation'])
        assert_within(self, lambda: len(pasted) == 2, 'both pastes')
        self.assertEqual(pasted, [('甲', 1), ('乙', 0)])
        self.assertEqual(self.found(), [])

    def refuse(self, reason, now, locked):
        """A dictation typed by the real worker, refused by the real simulator's own exception."""
        app = self.app
        app.typist = OrderedWorker('typing', on_error=lambda e: update_blockers.note_failure(
            app, {'code': error_log.classify(e, 'paste')[1]}))
        self.addCleanup(app.typist.close)
        for patch in (mock.patch.object(update_blockers.session_lock, 'is_locked', lambda: locked[0]),
                      mock.patch.object(update_blockers.UnpastedText.__init__, '__defaults__',
                                        (lambda: now[0],))):
            patch.start()
            self.addCleanup(patch.stop)

        def typewrite():
            raise PasteNotSent(reason)
        with contextlib.redirect_stderr(io.StringIO()):
            app.typist.submit(typewrite)
            self.assertTrue(app.typist.drain(20), 'a refused paste leaves the worker free')

    def test_a_text_refused_by_the_lock_screen_waits_for_the_unlock_and_two_minutes(self):
        for reason in (SCREEN_LOCKED, TYPING_STOPPED):      # (the lock may have stopped the typing, #448)
            with self.subTest(reason):
                now, locked = [1000.0], [True]
                self.refuse(reason, now, locked)
                self.assertEqual(self.found(), ['clipboard'])
                now[0] += 10 * 3600                         # a night
                self.assertEqual(self.found(), ['clipboard'])
                locked[0] = False                           # the two minutes begin now
                self.assertEqual(self.found(), ['clipboard'])
                now[0] += update_blockers.TIME_TO_PASTE_S - 1
                self.assertEqual(self.found(), ['clipboard'])
                now[0] += 1
                self.assertEqual(self.found(), [])
                locked[0] = True                            # locked again: that text had its time
                self.assertEqual(self.found(), [])

    def test_an_unknown_lock_state_does_not_hold_it_for_ever(self):
        now, locked = [1000.0], [None]
        self.refuse(SCREEN_LOCKED, now, locked)
        self.assertEqual(self.found(), ['clipboard'])
        now[0] += update_blockers.TIME_TO_PASTE_S
        self.assertEqual(self.found(), [])

    def test_a_text_refused_by_our_own_window_has_two_minutes_from_then(self):
        now, locked = [1000.0], [False]
        self.refuse(OWN_WINDOW, now, locked)
        now[0] += update_blockers.TIME_TO_PASTE_S - 1
        self.assertEqual(self.found(), ['clipboard'])
        now[0] += 1
        self.assertEqual(self.found(), [])

    def test_another_failure_waits_for_nothing(self):
        update_blockers.note_failure(self.app, {'code': 'cuda-oom'})
        self.assertEqual(self.found(), [])

    def test_settings_changed_and_not_applied(self):
        setting = self.window.settings['updates.auto_check']
        setting.set_value(not setting.value())
        self.assertTrue(self.window.unapplied_settings(), 'control')
        self.assertEqual(self.found(), ['settings'])
        self.window.reset_settings()
        self.assertEqual(self.found(), [])

    def test_a_correction_being_typed_only_while_it_is_on_screen(self):
        panel = self.window.correction_page.panel
        panel._shown_wav = 'a.wav'
        panel.state.drafts['a.wav'] = 'x'
        self.assertEqual(self.found(), [])
        self.window.show()
        self.window.tabs.setCurrentIndex(self.window.correction_index)
        panel._shown_wav, panel.state.drafts['a.wav'] = 'a.wav', 'x'
        self.assertEqual(self.found(), ['correction'])
        panel.state.drafts.clear()
        self.assertEqual(self.found(), [])

    def test_a_draft_of_another_row_than_the_shown_one(self):
        # #355: typed, then another row chosen; the draft lives in memory only
        self.window.show()
        self.window.tabs.setCurrentIndex(self.window.correction_index)
        panel = self.window.correction_page.panel
        panel.state.entries = [('a.wav', 'one'), ('b.wav', 'two')]
        panel._shown_wav = 'a.wav'
        panel.state.drafts['b.wav'] = 'two, corrected'
        self.assertEqual(self.found(), ['correction'])
        panel.state.committed['b.wav'] = 'two, corrected'       # sent since: no draft any more
        self.assertEqual(self.found(), [])
        panel.state.committed.clear()
        panel.state.drafts = {'gone.wav': 'x'}                  # a row no list can show
        self.assertEqual(self.found(), [])

    def test_an_open_dialog(self):
        dialog = QDialog()
        dialog.setModal(True)
        self.addCleanup(dispose, dialog)
        dialog.show()
        self.assertEqual(self.found(), ['dialog'])
        dialog.close()
        self.assertEqual(self.found(), [])

    def test_a_question_of_our_own_holds_the_update_back_until_it_is_answered(self):
        # #375: a Modal of ours is no modal window of Qt, and the update went over the open question
        self.REAL_MODALS = True         # tests/modal_guard.py
        self.window.show()
        for where, parent in (('over the window', self.window), ('in a window of its own', None)):
            with self.subTest(where):
                self.installed.clear()
                self.ctl.find_blockers = lambda: update_blockers.find(self.app)
                seen = []

                def while_it_is_open():
                    try:
                        self.ctl._ready = 'x.msi'
                        self.ctl.pending = offer()
                        self.ctl._install_when_free()
                        seen.append((self.ctl.state, self.ctl.blockers, list(self.installed)))
                    finally:
                        Modal.running().reject()
                QTimer.singleShot(0, while_it_is_open)
                question = Modal('Delete?', 'This transcript', parent)
                self.addCleanup(question.dispose)
                question.add_action('Cancel')
                question.exec()
                self.assertEqual(seen, [('waiting', ['dialog'], [])])
                assert_within(self, lambda: self.installed, 'the installation, after the answer')

    def test_a_notice_that_nobody_waits_for_does_not_hold_it_back(self):
        self.window.show()
        notice = Modal('A notice', 'It stays while the program goes on', self.window, blocking=False)
        self.addCleanup(notice.dispose)
        notice.show_modal()
        self.assertEqual(self.found(), [])

    def test_work_in_the_background(self):
        for name, part in (
                ('transcripts', {'transcripts_queue': SimpleNamespace(holds_an_update=lambda: True)}),
                # the text of a recording that has ended, beside a queue that has nothing to do (#218)
                ('transcripts', {'transcripts_queue': SimpleNamespace(holds_an_update=lambda: False),
                                 'program_recording': SimpleNamespace(recording=lambda: False,
                                                                      holds_an_update=lambda: True)}),
                ('export', {'transcripts_view': SimpleNamespace(audio_exporting=lambda: True)}),
                ('model', {'model_controller': SimpleNamespace(downloading=True)}),
                ('engine', {'_backend_reloading': True}),
                ('engine', {'_engine_loading': True}),
                ('dictation', {'_activating': True})):      # #355: the key is down, no recorder yet
            with self.subTest(part=part):
                self.assertEqual(update_blockers.find(SimpleNamespace(**part)), [name])

    def test_every_name_has_a_text(self):
        names = {'dictation', 'clipboard', 'settings', 'correction', 'dialog', 'transcripts', 'unsaved', 'export',
                 'model', 'engine', 'installer', 'recording'}
        self.assertEqual(set(update_ui.BLOCKERS), names)
        for name in names:
            self.assertNotEqual(update_ui.blocker_text(name), update_ui.BLOCKERS[name], 'translated')


class TheChannelShown(Case):
    """#314: the tables of 「更新」 and 「關於」 show the channel in force, not the one at start."""

    def rows(self, window):
        return [table.cell(app_info.CHANNEL_ROW, 1)
                for table in (window.updates_block.table, window.about_page.table)]

    def test_after_an_apply_both_tables_and_the_copied_text_name_the_new_channel(self):
        def facts(config, frozen=None):
            return app_info.version_facts(config, True, {'version': '0.4.0'}, 'appimage', '6', '6')

        with mock.patch.object(app_info, 'current_facts', facts):
            window = self.build()
        self.assertEqual(self.rows(window), ['stable', 'stable'])
        ConfigManager.set_config_value('beta', 'updates', 'channel')
        with mock.patch.object(app_paths, 'is_frozen', return_value=True):
            window.show_update_channel()
        self.assertEqual(self.rows(window), ['beta', 'beta'])
        self.assertIn('beta', window.about_page.text())

    def test_run_from_source_the_row_stays(self):
        window = self.build()
        before = self.rows(window)
        ConfigManager.set_config_value('beta', 'updates', 'channel')
        window.show_update_channel()
        self.assertEqual(self.rows(window), before)


class AppliedLive(Case):
    """#209: updates.auto_check and updates.channel follow Apply, with no restart."""

    def setUp(self):
        super().setUp()
        self.upd.channel = 'stable'
        self.ctl.start()

    def checks(self):
        """(the first check is waiting, the daily timer is running)"""
        return (self.ctl._first_check is not None and self.ctl._first_check.isActive(),
                self.ctl.timer is not None and self.ctl.timer.isActive())

    def announce(self, version):
        """An update announced on the channel the updater has, with its tray item."""
        self.ctl.add_actions(QMenu(), None)
        self.ctl.on_check_finished(offer(version), None, False)

    # -- auto_check -----------------------------------------------------------------------

    def test_turning_it_on_starts_the_first_check_and_the_daily_timer(self):
        self.assertEqual(self.checks(), (False, False), 'control: it was off at the start')
        self.ctl.apply_settings(True, 'stable')
        self.assertEqual(self.checks(), (True, True))
        self.assertEqual(self.ctl._first_check.interval(), updater.FIRST_CHECK_DELAY_S * 1000)
        self.assertTrue(self.ctl._first_check.isSingleShot())
        self.assertEqual(self.ctl.timer.interval(), updater.CHECK_INTERVAL_S * 1000)

    def test_the_first_check_asks_for_an_automatic_check(self):
        self.ctl.apply_settings(True, 'stable')
        with mock.patch.object(self.ctl, 'check') as check:
            self.ctl._first_check.timeout.emit()
            self.ctl.timer.timeout.emit()
        self.assertEqual([c.kwargs for c in check.call_args_list], [{'manual': False}] * 2)

    def test_turning_it_off_stops_both(self):
        self.ctl.apply_settings(True, 'stable')
        self.ctl.apply_settings(False, 'stable')
        self.assertEqual(self.checks(), (False, False))
        self.assertFalse(self.ctl.auto_check)

    def test_turning_it_on_again_starts_them_again_and_twice_changes_nothing(self):
        self.ctl.apply_settings(True, 'stable')
        self.ctl.apply_settings(False, 'stable')
        self.ctl.apply_settings(True, 'stable')
        timers = (self.ctl._first_check, self.ctl.timer)
        self.ctl.apply_settings(True, 'stable')
        self.assertEqual(self.checks(), (True, True))
        self.assertEqual((self.ctl._first_check, self.ctl.timer), timers, 'no second timer')

    def test_a_change_before_the_start_is_left_to_the_start(self):
        ctl = update_ui.UpdateController(
            lambda _t, _m: None, lambda: None, auto_check=False, upd=self.upd,
            updates_dir=self.upd.folder)
        self.addCleanup(end_controller, ctl)
        with mock.patch('whispernib.updater.Worker') as worker:
            ctl.apply_settings(True, 'beta')
        worker.assert_not_called()
        self.assertIsNone(ctl.timer)
        self.assertEqual(self.upd.channel, 'beta')
        ctl.start()
        self.assertTrue(ctl.timer.isActive() and ctl._first_check.isActive())

    def test_without_an_updater_nothing_is_scheduled(self):
        self.ctl.updater = None
        self.ctl.apply_settings(True, 'beta')
        self.assertEqual(self.checks(), (False, False))

    # -- channel --------------------------------------------------------------------------

    def switch(self, channel, auto_check=False):
        with mock.patch('whispernib.updater.Worker') as worker:
            self.ctl.apply_settings(auto_check, channel)
        return worker

    def test_the_next_check_uses_the_new_channel(self):
        worker = self.switch('beta')
        self.assertEqual(self.upd.channel, 'beta')
        worker.assert_called_once()

    def test_an_unknown_channel_is_the_stable_one(self):
        self.upd.channel = 'beta'
        self.switch('nightly')
        self.assertEqual(self.upd.channel, 'stable')

    def test_the_same_channel_checks_nothing(self):
        worker = self.switch('stable')
        worker.assert_not_called()

    def test_an_rc_announced_on_beta_is_withdrawn_when_stable_is_chosen(self):
        self.upd.channel = 'beta'
        window = self.build()
        self.announce('0.3.4-rc.1')
        self.assertEqual((self.ctl.state, self.ctl.pending.version), ('available', '0.3.4-rc.1'))
        self.assertIn('0.3.4-rc.1', self.ctl.announced)
        self.assertTrue(self.ctl.update_action.isVisible(), 'control: the tray item is on')
        self.assertEqual(window.tabs.tab_mark(window.tabs.indexOf(window.tab_pages['updates'])),
                         theme.BLUE, 'control: the dot is on')
        self.assertIn('0.3.4-rc.1', window.updates_block.message.text(), 'control: the page says so')
        changed = mock.Mock()
        self.ctl.stateChanged.connect(changed)
        worker = self.switch('stable')
        self.assertIsNone(self.ctl.pending)
        self.assertNotIn('0.3.4-rc.1', self.ctl.announced)
        self.assertIsNone(self.ctl.last_check)
        self.assertEqual(self.ctl.state, 'checking', 'nothing on offer, the check at once runs')
        self.assertFalse(self.ctl.update_action.isVisible())
        changed.assert_called()
        self.assertIsNone(window.tabs.tab_mark(window.tabs.indexOf(window.tab_pages['updates'])))
        self.assertNotIn('0.3.4-rc.1', window.updates_block.message.text())
        worker.assert_called_once()           # and one check runs at once

    def test_a_question_about_the_withdrawn_version_goes_away_with_it(self):
        self.upd.channel = 'beta'
        self.announce('0.3.4-rc.1')
        self.ctl.start_update()
        self.assertEqual(self.ctl.state, 'asking')
        self.switch('stable')
        self.assertNotEqual(self.ctl.state, 'asking')
        self.assertIsNone(self.ctl._phase)
        self.assertIsNone(self.ctl.pending)

    def test_a_version_the_new_channel_offers_too_stays(self):
        self.announce('0.3.4')
        self.switch('beta')
        self.assertEqual(self.ctl.pending.version, '0.3.4')
        self.assertEqual(self.ctl.last_check[0], 'available')
        self.assertIn('0.3.4', self.ctl.announced)

    def test_a_download_under_way_is_not_withdrawn(self):
        self.upd.channel = 'beta'
        self.upd.steps = [self.gate]
        self.announce('0.3.4-rc.1')
        self.ctl.start_update()
        self.ctl.confirm()
        self.reach('downloading')
        self.switch('stable')
        self.assertEqual(self.ctl.state, 'downloading')
        self.assertEqual(self.ctl.pending.version, '0.3.4-rc.1')

    def test_a_check_running_for_the_old_channel_is_asked_again(self):
        self.upd.channel = 'beta'
        with mock.patch('whispernib.updater.Worker') as worker:
            self.ctl.check(manual=False)
            self.ctl.apply_settings(False, 'stable')
            worker.assert_called_once()                   # not a second one beside it
            self.ctl.on_check_finished(offer('0.3.4-rc.1'), None, False)   # the old channel's answer
            self.assertEqual(worker.call_count, 2)        # asked again
        self.assertIsNone(self.ctl.pending, 'the old answer was dropped')
        self.assertEqual(self.ctl.state, 'checking')

    def test_it_checks_at_once_also_with_the_automatic_checks_off(self):
        self.assertFalse(self.ctl.auto_check)
        self.switch('beta').assert_called_once()


class InTheApplication(unittest.TestCase):
    """main.py's side, on a host without a running program."""

    def host(self):
        host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        main.QObject.__init__(host)
        return host

    def test_the_window_is_built_when_it_does_not_exist_yet(self):
        host, window = self.host(), mock.Mock()
        host._ensure_settings_window = lambda: window
        host.open_updates_page()
        window.open_updates.assert_called_once_with()

    def test_a_refused_paste_is_noted_when_the_failure_is_shown(self):
        host = self.host()
        host.error_toaster = mock.Mock()
        host.show_error({'code': 'screen-locked', 'category': 'paste', 'stage': 'paste'})
        # (a recording of an earlier module may count as being written)
        with mock.patch.object(update_blockers.session_lock, 'is_locked', return_value=True), \
                mock.patch.object(update_blockers.transcription, 'writing_recordings', return_value=False):
            self.assertEqual(update_blockers.find(host), ['clipboard'])

    def test_a_click_on_a_notification(self):
        tray = Tray(APP, on_open_window=mock.Mock(), on_correct=mock.Mock(), on_open_logs=mock.Mock(),
                    on_exit=mock.Mock())
        self.addCleanup(tray.deleteLater)
        host, clicked = self.host(), mock.Mock()
        host.tray = tray
        with contextlib.redirect_stdout(io.StringIO()):
            host.notify('t', 'an update', clicked)
            tray.icon.messageClicked.emit()
            clicked.assert_called_once_with()
            host.notify('t', 'something else')      # the newest message is the one clicked
            tray.icon.messageClicked.emit()
        clicked.assert_called_once_with()


class HowOftenItIsReported(unittest.TestCase):
    """#143: the worker reads 64 KiB at a time and reports at most ten times a second."""

    def run_it(self, values, step_s):
        now, seen = [100.0], []
        report = updater.LimitedProgress(lambda *v: seen.append(v), clock=lambda: now[0])
        for value in values:
            report(value, 1000)
            now[0] += step_s
        before = len(seen)
        report.finish()
        report.finish()
        return seen, before

    def test_a_fast_line(self):
        seen, _before = self.run_it(range(1000), 0.001)     # a second of 1000 blocks
        self.assertEqual(seen[0], (0, 1000))
        self.assertLessEqual(len(seen), 12)
        self.assertEqual(seen[-1], (999, 1000))

    def test_a_slow_line_reports_every_block_and_the_last_one_once(self):
        seen, before = self.run_it(range(5), 1.0)
        self.assertEqual([v[0] for v in seen], [0, 1, 2, 3, 4])
        self.assertEqual(before, 5)

    def test_nobody_listens(self):
        report = updater.LimitedProgress(None)
        report(1, 2)
        report.finish()

    def test_one_read_moves_the_decimal(self):
        self.assertLess(updater.CHUNK, 100_000)


class TheBlockAlone(unittest.TestCase):
    def test_a_progress_report_does_not_style_the_message_again(self):
        block = UpdatesBlock([('a', 'b')])
        self.addCleanup(dispose, block)
        ctl = update_ui.UpdateController(lambda *_a: None, lambda: None, upd=mock.Mock(installed='1'),
                                         updates_dir='/nonexistent')
        self.addCleanup(end_controller, ctl)
        ctl.pending = offer()
        block.set_controller(ctl, '')
        ctl.cancel_event = threading.Event()        # as a download has it: the cleanup cancels
        ctl._enter(update_ui.DOWNLOADING)
        with mock.patch.object(block.message, 'set_variant') as styled:
            for done in range(1, 50):
                ctl.on_download_progress(done, SIZE)
        styled.assert_not_called()


if __name__ == '__main__':
    unittest.main()
