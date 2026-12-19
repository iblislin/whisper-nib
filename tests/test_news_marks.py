# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#156: a blue dot on 「更新」 and 「模型」 while something is new and not looked at yet.

One test per rule of the issue; the orange dot (#94) is test_apply_bar.UnappliedMarks."""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest  # noqa: E402
from types import SimpleNamespace  # noqa: E402
from unittest import mock  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())   # these tests pin the zh-TW wording
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QObject, Signal  # noqa: E402

from test_apply_bar import Base  # noqa: E402
from whisperwriter.ui import theme  # noqa: E402
from whisperwriter.ui import settings_window as sw  # noqa: E402

UPDATES = 'updates'
MODELS = 'model_options'
UPDATES_SETTING = 'updates.auto_check'


class NewsMarks(Base):
    def setUp(self):
        super().setUp()
        self.w.tabs.setCurrentIndex(self.index('general') if 'general' in self.w.tab_pages
                                    else self.index(self.other()))

    def other(self):
        return next(c for c in self.w.tab_categories if c not in (UPDATES, MODELS))

    def index(self, category):
        return self.w.tabs.indexOf(self.w.tab_pages[category])

    def mark(self, category):
        return self.w.tabs.tab_mark(self.index(category))

    def button(self, category):
        return self.w.tabs.tab_button(self.index(category))

    def open(self, category):
        self.w.tabs.setCurrentIndex(self.index(category))

    def test_news_shows_a_blue_dot_saying_what_is_new(self):
        self.w.set_news(UPDATES, '0.3.5', '有新版本 0.3.5')
        self.w.set_news(MODELS, 'r6', '有新的模型 whisper-turbo-zhtw r6')
        self.assertEqual(self.mark(UPDATES), theme.BLUE)
        self.assertEqual(self.mark(MODELS), theme.BLUE)
        self.assertEqual(self.button(UPDATES).toolTip(), '有新版本 0.3.5')
        self.assertEqual(self.button(UPDATES).accessibleDescription(), '有新版本 0.3.5')
        self.assertEqual(self.button(MODELS).accessibleDescription(),
                         '有新的模型 whisper-turbo-zhtw r6')
        self.assertIsNone(self.mark(self.other()))

    def test_opening_the_page_removes_its_dot_only(self):
        self.w.set_news(UPDATES, '0.3.5', 'x')
        self.w.set_news(MODELS, 'r6', 'y')
        self.open(UPDATES)
        self.assertIsNone(self.mark(UPDATES))
        self.assertEqual(self.button(UPDATES).accessibleDescription(), '')
        self.assertEqual(self.mark(MODELS), theme.BLUE)

    def test_the_same_news_again_stays_without_a_dot_a_newer_one_shows_it(self):
        self.w.set_news(UPDATES, '0.3.5', 'x')
        self.open(UPDATES)
        self.open(self.other())
        self.w.set_news(UPDATES, '0.3.5', 'x')
        self.assertIsNone(self.mark(UPDATES))
        self.w.set_news(UPDATES, '0.3.6', '有新版本 0.3.6')
        self.assertEqual(self.mark(UPDATES), theme.BLUE)

    def test_a_new_window_has_forgotten_what_was_looked_at(self):
        """Kept in memory only: the next start (a new window) shows the dot again."""
        self.w.set_news(UPDATES, '0.3.5', 'x')
        self.open(UPDATES)
        again = sw.SettingsWindow()
        self.addCleanup(self.dispose, again)
        again.set_news(UPDATES, '0.3.5', 'x')
        self.assertEqual(again.tabs.tab_mark(again.tabs.indexOf(again.tab_pages[UPDATES])),
                         theme.BLUE)

    def test_orange_wins_and_blue_comes_back_after_apply(self):
        self.w.set_news(UPDATES, '0.3.5', 'x')
        self.toggle(UPDATES_SETTING)
        self.assertEqual(self.mark(UPDATES), theme.ORANGE)
        self.w.apply_button.click()
        self.assertEqual(self.mark(UPDATES), theme.BLUE)

    def test_a_page_in_front_is_looked_at_one_behind_is_not(self):
        self.open(UPDATES)
        with mock.patch.object(type(self.w), 'isActiveWindow', return_value=True):
            self.w.set_news(UPDATES, '0.3.5', 'x')
        self.assertIsNone(self.mark(UPDATES))
        with mock.patch.object(type(self.w), 'isActiveWindow', return_value=False):
            self.w.set_news(UPDATES, '0.3.6', 'x')
        self.assertEqual(self.mark(UPDATES), theme.BLUE)

    def test_a_minimised_window_is_not_looked_at(self):
        self.open(UPDATES)
        with mock.patch.object(type(self.w), 'isActiveWindow', return_value=True), \
                mock.patch.object(type(self.w), 'isMinimized', return_value=True):
            self.w.set_news(UPDATES, '0.3.5', 'x')
        self.assertEqual(self.mark(UPDATES), theme.BLUE)

    def test_clearing_the_news_removes_the_dot(self):
        self.w.set_news(UPDATES, '0.3.5', 'x')
        self.w.set_news(UPDATES, None)
        self.assertIsNone(self.mark(UPDATES))


class FakeController(QObject):
    stateChanged = Signal()

    def __init__(self):
        super().__init__()
        self.last_check = None

    def found(self, kind, value=None):
        self.last_check = (kind, value)
        self.stateChanged.emit()


class AppWindowNews(Base):
    """The wiring of AppWindow: the update controller's last check and the model round."""

    def setUp(self):
        super().setUp()
        from whisperwriter.ui.app_window import AppWindow
        self.app = AppWindow()
        self.addCleanup(self.dispose, self.app)
        self.controller = FakeController()
        with mock.patch.object(self.app.updates_block, 'set_controller'):
            self.app.set_update_controller(self.controller)

    def mark(self, category):
        tabs = self.app.tabs
        return tabs.tab_mark(tabs.indexOf(self.app.tab_pages[category]))

    def tip(self, category):
        tabs = self.app.tabs
        return tabs.tab_button(tabs.indexOf(self.app.tab_pages[category])).toolTip()

    def test_a_check_that_found_a_version_marks_updates(self):
        self.controller.found('available', SimpleNamespace(version='0.3.5'))
        self.assertEqual(self.mark(UPDATES), theme.BLUE)
        self.assertEqual(self.tip(UPDATES), '有新版本 0.3.5')

    def test_a_failed_check_shows_no_dot(self):
        # called directly: an exception in a slot of stateChanged would only be printed
        self.controller.last_check = ('error', SimpleNamespace(version='0.3.5'))
        self.app.show_update_news(self.controller)
        self.assertIsNone(self.mark(UPDATES))

    def test_the_latest_version_shows_no_dot(self):
        self.controller.found('latest', '0.3.4')
        self.assertIsNone(self.mark(UPDATES))

    def test_no_updater_no_dot(self):
        from whisperwriter.ui.app_window import AppWindow
        window = AppWindow()
        self.addCleanup(self.dispose, window)
        window.set_update_controller(None, 'not a frozen build')
        self.assertIsNone(window.tabs.tab_mark(window.tabs.indexOf(window.tab_pages[UPDATES])))

    def test_a_newer_model_round_marks_models(self):
        self.app.show_model_news(SimpleNamespace(key='r6', name='whisper-turbo-zhtw r6'))
        self.assertEqual(self.mark(MODELS), theme.BLUE)
        self.assertEqual(self.tip(MODELS), '有新的模型 whisper-turbo-zhtw r6')
        self.app.show_model_news(None)
        self.assertIsNone(self.mark(MODELS))


if __name__ == '__main__':
    unittest.main()
