# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.5 item 11: the Updates tab -- version + channel, 「檢查更新」 with a result Message, 「下載並更新」
into the existing Progress-in-Modal flow; 關於's button jumps here; the tray item stays.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_updates_tab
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
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QObject, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import update_ui  # noqa: E402
from whisperwriter import updater  # noqa: E402
from whisperwriter.semantic_qt import Message, Table  # noqa: E402
from test_settings_widgets import patched_config  # noqa: E402
from test_updater import full_release  # noqa: E402
from whisperwriter.ui import app_window as aw  # noqa: E402


def dispose(widget):
    """Hide and really delete a window now: deleteLater() alone waits for an event loop that
    unittest never runs, so every AppWindow would stay alive and each later theme restyle
    would walk all of them."""
    widget.hide()
    widget.deleteLater()
    APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def build(testcase):
    patched_config(testcase)
    w = aw.AppWindow()
    testcase.addCleanup(dispose, w)
    return w


class FakeController(QObject):
    """What the tab reads from update_ui.UpdateController."""
    stateChanged = Signal()

    def __init__(self):
        super().__init__()
        self.checking = False
        self.last_check = None
        self.pending = None
        self.downloading = False
        self.updater = SimpleNamespace(installed='0.2.0-rc.5')
        self.calls = []

    def check(self, manual):
        self.calls.append(('check', manual))

    def start_update(self):
        self.calls.append(('update',))


def title_index(w, title):
    return [w.tabs.tabText(i) for i in range(w.tabs.count())].index(title)


class TheTab(unittest.TestCase):
    def setUp(self):
        self.w = build(self)
        self.block = self.w.updates_block

    def test_the_tab_is_always_there_with_the_facts_on_top(self):
        self.assertTrue(self.w.tabs.isTabVisible(title_index(self.w, '更新')))
        layout = self.w.tab_pages['updates'].widget().layout()
        self.assertIs(layout.itemAt(0).widget(), self.block)

    def test_it_shows_the_version_and_the_channel(self):
        table = self.block.findChild(Table)
        names = [table.cell(r, 0).text() for r in range(table.row_count())]
        self.assertEqual(names, ['版本', '更新管道'])

    def test_without_an_updater_it_says_why_and_offers_nothing(self):
        self.w.set_update_controller(None, 'not a frozen build')
        self.assertFalse(self.block.check_button.isEnabled())
        self.assertFalse(self.block.install_button.isVisibleTo(self.block))
        message = self.block.message
        self.assertTrue(message.isVisibleTo(self.block))
        self.assertIn('not a frozen build', message.content.text())
        self.assertEqual(message.property('semanticMessage'), 'warning')


class WithAController(unittest.TestCase):
    def setUp(self):
        self.w = build(self)
        self.block = self.w.updates_block
        self.ctl = FakeController()
        self.w.set_update_controller(self.ctl, '')

    def settle(self):
        self.ctl.stateChanged.emit()

    def test_check_asks_the_controller_for_a_manual_check(self):
        self.assertTrue(self.block.check_button.isEnabled())
        self.block.check_button.click()
        self.assertEqual(self.ctl.calls, [('check', True)])

    def test_nothing_is_said_before_a_check(self):
        self.assertFalse(self.block.message.isVisibleTo(self.block))
        self.assertFalse(self.block.install_button.isVisibleTo(self.block))

    def test_while_checking_the_button_waits_and_the_message_says_so(self):
        self.ctl.checking = True
        self.settle()
        self.assertFalse(self.block.check_button.isEnabled())
        self.assertIn('正在檢查', self.block.message.content.text())

    def test_the_latest_version_is_a_positive_message(self):
        self.ctl.last_check = ('latest', '0.2.0-rc.5')
        self.settle()
        self.assertEqual(self.block.message.property('semanticMessage'), 'positive')
        self.assertIn('已是最新版本', self.block.message.content.text())
        self.assertIn('0.2.0-rc.5', self.block.message.content.text())
        self.assertFalse(self.block.install_button.isVisibleTo(self.block))

    def test_a_new_version_enables_download_and_update(self):
        update = updater.pick_update([full_release('0.2.0')], '0.1.2', 'q8_0')
        self.ctl.pending = update
        self.ctl.last_check = ('available', update)
        self.settle()
        self.assertEqual(self.block.message.property('semanticMessage'), 'info')
        self.assertIn('0.2.0', self.block.message.content.text())
        self.assertTrue(self.block.install_button.isVisibleTo(self.block))
        self.assertTrue(self.block.install_button.isEnabled())
        self.assertEqual(self.block.install_button.text(), '下載並更新')
        self.block.install_button.click()
        self.assertEqual(self.ctl.calls, [('update',)])

    def test_while_downloading_the_update_button_waits(self):
        update = updater.pick_update([full_release('0.2.0')], '0.1.2', 'q8_0')
        self.ctl.pending, self.ctl.last_check = update, ('available', update)
        self.ctl.downloading = True
        self.settle()
        self.assertFalse(self.block.install_button.isEnabled())

    def test_a_failed_check_is_a_warning_with_the_reason(self):
        self.ctl.last_check = ('error', '無法連線到 GitHub')
        self.settle()
        self.assertEqual(self.block.message.property('semanticMessage'), 'warning')
        self.assertIn('無法連線到 GitHub', self.block.message.content.text())
        self.assertIn('檢查更新失敗', self.block.message.content.text())

    def test_going_back_to_no_controller_disconnects_it(self):
        self.w.set_update_controller(None, 'x')
        self.ctl.last_check = ('latest', '9')
        self.settle()
        self.assertNotIn('9', self.block.message.content.text())


class TheAboutButton(unittest.TestCase):
    def test_it_jumps_to_the_updates_tab_and_checks_nothing_by_itself(self):
        w = build(self)
        ctl = FakeController()
        w.set_update_controller(ctl, '')
        w.tabs.setCurrentIndex(0)
        w.about_page.check_button.click()
        self.assertEqual(w.tabs.currentIndex(), title_index(w, '更新'))
        self.assertEqual(ctl.calls, [])

    def test_the_button_stays_usable_without_an_updater(self):
        w = build(self)
        w.set_update_controller(None, 'not a frozen build')
        self.assertTrue(w.about_page.check_button.isEnabled())


class TheController(unittest.TestCase):
    """UpdateController keeps what the tab shows: last_check, and a signal when it changes."""

    def make(self, upd=True):
        self.notes = []
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        u = SimpleNamespace(installed='0.1.2', check=lambda: (None, [])) if upd else None
        ctl = update_ui.UpdateController(lambda t, m: self.notes.append(m), lambda: None,
                                         auto_check=False, upd=u,
                                         reason='' if upd else 'update token absent',
                                         updates_dir=self.tmp.name)
        self.changes = []
        ctl.stateChanged.connect(lambda: self.changes.append(1))
        return ctl

    def test_a_check_result_is_kept_and_announced_to_the_tab(self):
        ctl = self.make()
        update = updater.pick_update([full_release('0.1.3')], '0.1.2', 'q8_0')
        ctl.on_check_finished(update, None, False)
        self.assertEqual(ctl.last_check, ('available', update))
        ctl.on_check_finished(None, None, True)
        self.assertEqual(ctl.last_check, ('latest', '0.1.2'))
        with contextlib.redirect_stdout(io.StringIO()):
            ctl.on_check_finished(None, updater.UpdateError('boom'), True)
        self.assertEqual(ctl.last_check[0], 'error')
        self.assertIn('boom', ctl.last_check[1])
        self.assertEqual(len(self.changes), 3)

    def test_a_check_in_flight_is_a_state_too(self):
        ctl = self.make()
        with mock.patch('whisperwriter.updater.Worker'):
            ctl.check(manual=True)
        self.assertTrue(ctl.checking)
        self.assertEqual(len(self.changes), 1)

    def test_a_download_in_flight_is_a_state(self):
        from whisperwriter.semantic_qt import Modal
        ctl = self.make()
        update = updater.pick_update([full_release('0.1.3')], '0.1.2', 'q8_0')
        ctl.on_check_finished(update, None, False)
        self.changes.clear()
        with mock.patch.object(update_ui, 'confirm_update', return_value=True), \
                mock.patch.object(update_ui, 'DownloadModal'), \
                mock.patch('whisperwriter.updater.Worker'), contextlib.redirect_stdout(io.StringIO()):
            ctl.start_update()
        self.assertTrue(ctl.downloading)
        self.assertTrue(self.changes)
        ctl.on_download_finished(None, updater.Cancelled())
        self.assertFalse(ctl.downloading)
        self.assertIsNotNone(Modal)


if __name__ == '__main__':
    unittest.main()
