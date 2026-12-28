# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.5 item 23: the engine-reload overlay of the main window.

While the engine reloads, the content area (not the tab column, not the action bar) gets a
Fomantic `ui active inverted dimmer` with a `ui text loader`: 「正在重新載入引擎…」, the elapsed
seconds and, when this model's previous load time is known, 「上次約 N 秒」. The tab column keeps
working; the bottom action bar is disabled until the reload is over. The same overlay covers the
first load after a model download (item 22).

SECRETS: see tests/test_diagnostics.py; never assert on os.environ.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_reload_overlay
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import tempfile
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib import load_times  # noqa: E402
from whispernib import main  # noqa: E402
from whispernib.ui.widgets.dimmer import Dimmer  # noqa: E402
from whispernib.ui.widgets.loader import Loader  # noqa: E402
from whispernib.ui import settings_window as sw  # noqa: E402
from test_app_window import build, dispose  # noqa: E402
from test_window_lifecycle import build_app, patched_config  # noqa: E402


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def shown(testcase):
    w = build(testcase)
    w.resize(900, 700)
    w.show()
    APP.processEvents()
    return w


def dimmers(w):
    return w.findChildren(Dimmer)


def action_bar(w):
    return [w.reset_button, w.apply_button, w.ok_button]


def enabled_state(w):
    return [b.isEnabled() for b in action_bar(w)]


class Overlay(unittest.TestCase):
    def setUp(self):
        self.w = shown(self)
        self.clock = FakeClock()
        self.w.reload_overlay.clock = self.clock

    def test_there_is_no_overlay_until_a_reload_starts(self):
        self.assertEqual(dimmers(self.w), [])
        self.assertFalse(self.w.reload_overlay.is_active())

    def test_it_shows_on_reload_start_and_hides_on_finish(self):
        self.w.set_reloading(True)
        [dimmer] = dimmers(self.w)
        self.assertTrue(dimmer.inverted())                  # ui inverted dimmer
        self.assertTrue(dimmer.isVisibleTo(self.w))
        self.assertTrue(self.w.reload_overlay.is_active())
        self.w.set_reloading(False)
        self.assertEqual(dimmers(self.w), [])
        self.assertFalse(self.w.reload_overlay.is_active())
        self.assertEqual(self.w.findChildren(Loader), [])

    def test_it_covers_the_content_area_and_neither_the_tab_column_nor_the_action_bar(self):
        self.w.set_reloading(True)
        [dimmer] = dimmers(self.w)
        page = self.w.tabs.currentWidget()
        page_rect = page.parentWidget().geometry()
        self.assertEqual(dimmer.geometry(), page_rect)
        top_left = dimmer.mapTo(self.w, dimmer.rect().topLeft())
        column_right = self.w.tabs.column_scroll().mapTo(
            self.w, self.w.tabs.column_scroll().rect().topRight()).x()
        self.assertGreaterEqual(top_left.x(), column_right)
        bar_top = min(b.mapTo(self.w, b.rect().topLeft()).y() for b in action_bar(self.w))
        bottom = dimmer.mapTo(self.w, dimmer.rect().bottomLeft()).y()
        self.assertLess(bottom, bar_top)

    def test_the_loader_says_what_is_happening(self):
        self.w.set_reloading(True)
        [loader] = self.w.findChildren(Loader)
        self.assertTrue(loader.inverted)                    # ui text loader in an inverted dimmer
        self.assertTrue(loader.is_running())
        self.assertIn('正在重新載入引擎…', loader.text())
        self.assertEqual(loader.text(), self.w.reload_overlay.text())
        self.assertNotIn('%', loader.text())                # no percentage: nothing reports one

    def test_the_loader_is_centred_in_the_content_area(self):
        self.w.set_reloading(True)
        APP.processEvents()
        [dimmer] = dimmers(self.w)
        [loader] = self.w.findChildren(Loader)
        centre = loader.geometry().center()
        self.assertLessEqual(abs(centre.x() - dimmer.width() // 2), 2)
        self.assertLessEqual(abs(centre.y() - dimmer.height() // 2), 2)

    def test_the_elapsed_seconds_count_up(self):
        self.w.set_reloading(True)
        self.assertIn('已經過 0 秒', self.w.reload_overlay.text())
        self.clock.now += 7.4
        self.w.reload_overlay.tick()
        self.assertIn('已經過 7 秒', self.w.reload_overlay.text())
        self.clock.now += 60
        self.w.reload_overlay.tick()
        self.assertIn('已經過 67 秒', self.w.reload_overlay.text())
        [loader] = self.w.findChildren(Loader)
        self.assertEqual(loader.text(), self.w.reload_overlay.text())

    def test_the_text_is_refreshed_by_a_timer_while_it_is_up(self):
        self.w.set_reloading(True)
        timer = self.w.reload_overlay.timer
        self.assertTrue(timer.isActive())
        self.assertLessEqual(timer.interval(), 1000)        # at least once a second
        self.w.set_reloading(False)
        self.assertFalse(timer.isActive())

    def test_last_time_appears_only_when_known(self):
        self.w.set_reloading(True)
        self.assertNotIn('上次約', self.w.reload_overlay.text())
        self.w.set_reloading(False)
        self.w.set_reloading(True, 20.4)
        self.assertIn('上次約 20 秒', self.w.reload_overlay.text())
        self.w.set_reloading(False)
        self.w.set_reloading(True, None)
        self.assertNotIn('上次約', self.w.reload_overlay.text())

    def test_a_very_short_last_time_still_reads_as_a_second(self):
        self.w.set_reloading(True, 0.2)
        self.assertIn('上次約 1 秒', self.w.reload_overlay.text())

    def test_a_second_start_does_not_stack_a_second_overlay(self):
        self.w.set_reloading(True)
        self.w.set_reloading(True, 5)
        self.assertEqual(len(dimmers(self.w)), 1)
        self.assertEqual(len(self.w.findChildren(Loader)), 1)
        self.assertIn('上次約 5 秒', self.w.reload_overlay.text())

    def test_stopping_with_nothing_up_is_harmless(self):
        self.w.set_reloading(False)
        self.assertEqual(dimmers(self.w), [])

    def test_the_status_page_still_says_so_too(self):
        # the 「狀態」 page's own message (item 21) is unchanged
        self.w.set_reloading(True)
        self.assertTrue(self.w.status_page.reloading_message.isVisibleTo(self.w.status_page))


class ActionBar(unittest.TestCase):
    def setUp(self):
        self.w = shown(self)

    def test_the_action_bar_is_disabled_while_it_is_up_and_restored_after(self):
        before = enabled_state(self.w)
        self.assertEqual(before, [True, False, True])        # clean form: Apply waits for an edit
        self.w.set_reloading(True)
        self.assertEqual(enabled_state(self.w), [False, False, False])
        self.w.set_reloading(False)
        self.assertEqual(enabled_state(self.w), before)

    def test_apply_comes_back_when_there_is_an_unapplied_edit(self):
        setting = next(s for s in self.w.settings.values() if s.kind == 'toggle')
        setting.set_value(not setting.value())
        self.w.refresh_validation()
        self.assertTrue(self.w.apply_button.isEnabled())
        self.w.set_reloading(True)
        self.assertFalse(self.w.apply_button.isEnabled())
        self.w.set_reloading(False)
        self.assertTrue(self.w.apply_button.isEnabled())

    def test_apply_and_restart_waits_too_and_a_mere_restart_does_not(self):
        """#505"""
        setting = next(s for s in self.w.settings.values() if s.kind == 'toggle')
        before = setting.value()
        for value, during in ((not before, False), (before, True)):
            setting.set_value(value)
            self.w.refresh_validation()
            self.assertTrue(self.w.restart_now_button.isEnabled())
            self.w.set_reloading(True)
            self.w.refresh_validation()
            self.assertEqual(self.w.restart_now_button.isEnabled(), during)
            self.w.set_reloading(False)
            self.assertTrue(self.w.restart_now_button.isEnabled())

    def test_a_validation_refresh_while_it_is_up_does_not_wake_the_bar(self):
        self.w.set_reloading(True)
        self.w.refresh_validation()
        self.assertEqual(enabled_state(self.w), [False, False, False])

    def test_an_invalid_form_stays_unapplicable_after_the_reload(self):
        with mock.patch.object(type(self.w), 'invalid_settings',
                               return_value=[(mock.Mock(label='x'), 'is wrong')]):
            self.w.refresh_validation()
            self.w.set_reloading(True)
            self.w.set_reloading(False)
            self.assertFalse(self.w.ok_button.isEnabled())
        self.assertTrue(self.w.reset_button.isEnabled())

    def test_enter_does_nothing_while_it_is_up(self):
        applied = []
        self.w.settings_applied.connect(lambda level, paths: applied.append(level))
        self.w.set_reloading(True)
        QTest.keyClick(self.w.ok_button, Qt.Key_Return)
        self.assertEqual(applied, [])
        self.assertTrue(self.w.isVisible())


class TabColumn(unittest.TestCase):
    def setUp(self):
        self.w = shown(self)

    def test_the_tab_column_still_switches_pages(self):
        self.w.set_reloading(True)
        first = self.w.tabs.currentIndex()
        for index in range(self.w.tabs.count()):
            self.assertTrue(self.w.tabs.tab_button(index).isEnabled(), index)
        other = (first + 1) % self.w.tabs.count()
        QTest.mouseClick(self.w.tabs.tab_button(other), Qt.LeftButton)
        self.assertEqual(self.w.tabs.currentIndex(), other)
        # the overlay is still there over the new page, same size
        [dimmer] = dimmers(self.w)
        self.assertTrue(dimmer.isVisibleTo(self.w))
        self.assertEqual(dimmer.geometry(), self.w.tabs.currentWidget().parentWidget().geometry())

    def test_keyboard_navigation_of_the_column_still_works(self):
        self.w.set_reloading(True)
        self.w.tabs.setCurrentIndex(0)
        QTest.keyClick(self.w.tabs.tab_button(0), Qt.Key_Down)
        self.assertEqual(self.w.tabs.currentIndex(), 1)

    def test_the_pages_cannot_be_edited_meanwhile_and_can_after(self):
        self.w.set_reloading(True)
        pages = [self.w.tabs.widget(i) for i in range(self.w.tabs.count())]
        self.assertFalse(any(p.isEnabled() for p in pages))
        self.w.set_reloading(False)
        self.assertTrue(all(p.isEnabled() for p in pages))


class WindowHiddenWhileItRuns(unittest.TestCase):
    def test_a_window_opened_during_the_reload_shows_it(self):
        w = build(self)
        w.resize(900, 700)
        w.set_reloading(True)        # the window is in the tray: nothing on screen yet
        w.show()
        APP.processEvents()
        [dimmer] = dimmers(w)
        self.assertTrue(dimmer.isVisibleTo(w))
        self.assertEqual(dimmer.geometry(), w.tabs.currentWidget().parentWidget().geometry())
        [loader] = w.findChildren(Loader)
        self.assertTrue(loader.isVisible())
        self.assertTrue(loader.is_running())

    def test_the_window_closed_during_the_reload_stops_nothing(self):
        w = shown(self)
        w.set_reloading(True)
        w.hide()
        APP.processEvents()
        self.assertTrue(w.reload_overlay.is_active())
        w.set_reloading(False)
        self.assertEqual(dimmers(w), [])


class WiringBase(unittest.TestCase):
    """A real window and a real host whose engine build blocks until the test releases it:
    never a real model, never the user's configuration."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = load_times.LoadTimes(os.path.join(tmp.name, 'load-times.json'))
        self.window = shown(self)
        self.cm = patched_config(self)      # after the window: the config main.py reads
        # and what the window's Apply writes into it: no preview worker for the status page (#235,
        # see patched_config)
        self.window.settings['misc.whisper_stream_preview'].set_value(False)
        self.window.mark_clean()
        self.clock = FakeClock()
        self.window.reload_overlay.clock = self.clock
        self.host = build_app(self, self.window)
        self.host.load_times = self.store
        self.host._clock = self.clock
        self.host.local_model = mock.Mock(name='old')
        self.host.result_thread = None
        self.host.attach_backend_notices = mock.Mock()
        self.release = threading.Event()
        self.addCleanup(self.release.set)
        self.key = '/models/ggml-a.bin'
        for p in (mock.patch.object(load_times, 'model_key', side_effect=lambda options: self.key),
                  mock.patch.object(main, 'create_local_model', side_effect=self.create)):
            p.start()
            self.addCleanup(p.stop)
        self.error = None

    def create(self):
        # setUp's cleanup sets it, so the limit is only for a test that hangs. 5 s was over before the
        # last tab switch on a loaded machine: the reload ended and the overlay rightly went away.
        self.release.wait(120)
        if self.error:
            raise self.error
        return mock.Mock(name='new')

    def pump(self, until):
        for _ in range(300):
            APP.processEvents()
            if until():
                return True
            threading.Event().wait(0.01)
        return until()

    def finish(self):
        self.release.set()
        self.assertTrue(self.pump(lambda: not self.host._backend_reloading))


class Wiring(WiringBase):
    """main.WhisperWriterApp drives the overlay from the reload it already runs."""

    def test_the_overlay_is_up_for_a_reload_and_gone_after(self):
        self.host.rebuild_backend()
        self.assertEqual(len(dimmers(self.window)), 1)
        self.assertIn('正在重新載入引擎…', self.window.reload_overlay.text())
        self.assertEqual(enabled_state(self.window), [False, False, False])
        self.finish()
        self.assertEqual(dimmers(self.window), [])
        self.assertEqual(enabled_state(self.window), [True, False, True])

    def test_a_failed_reload_releases_the_window_too(self):
        self.error = RuntimeError('model file missing')
        self.host.rebuild_backend()
        self.assertEqual(len(dimmers(self.window)), 1)
        self.finish()
        self.assertEqual(dimmers(self.window), [])
        self.assertEqual(enabled_state(self.window), [True, False, True])

    def test_nothing_is_known_the_first_time(self):
        self.host.rebuild_backend()
        self.assertNotIn('上次約', self.window.reload_overlay.text())
        self.finish()

    def test_the_load_time_is_remembered_for_the_model_path_and_shown_next_time(self):
        self.host.rebuild_backend()
        self.clock.now += 12.4
        self.finish()
        self.assertAlmostEqual(self.store.get(self.key), 12.4)
        self.release.clear()
        self.host.rebuild_backend()
        self.assertIn('上次約 12 秒', self.window.reload_overlay.text())
        self.finish()

    def test_another_model_path_has_its_own_history(self):
        self.store.record('/models/ggml-a.bin', 12.0)
        self.key = '/models/ggml-b.bin'
        self.host.rebuild_backend()
        self.assertNotIn('上次約', self.window.reload_overlay.text())
        self.clock.now += 3.0
        self.finish()
        self.assertAlmostEqual(self.store.get('/models/ggml-b.bin'), 3.0)
        self.assertEqual(self.store.get('/models/ggml-a.bin'), 12.0)

    def test_a_failed_load_records_nothing(self):
        self.error = RuntimeError('boom')
        self.host.rebuild_backend()
        self.clock.now += 5
        self.finish()
        self.assertIsNone(self.store.get(self.key))

    def test_api_mode_records_nothing(self):
        self.key = None
        self.host.rebuild_backend()
        self.finish()
        self.assertFalse(os.path.exists(self.store.path))

    def test_a_host_without_a_store_just_works(self):
        del self.host.load_times
        self.host.rebuild_backend()
        self.finish()
        self.assertEqual(dimmers(self.window), [])

    def test_the_first_load_after_a_model_download_has_the_overlay(self):
        # item 22: the file lands, on_model_installed starts the engine without a restart
        self.cm.config['model_options']['use_api'] = False
        self.cm.config['model_options']['local']['backend'] = 'whispercpp'
        self.host.local_model = None            # the app-only install had no engine
        # #65: a download rebuilds only when the file is now the model in use; on an app-only
        # install with no path set that is the newest download, i.e. this very file.
        from whispernib import models
        with mock.patch.object(models, 'resolve_model',
                               return_value=models.ModelChoice('/models/ggml-a.bin', 'models_dir')):
            self.host.on_model_installed('/models/ggml-a.bin')
        self.assertEqual(len(dimmers(self.window)), 1)
        self.assertIn('正在重新載入引擎…', self.window.reload_overlay.text())
        self.assertNotIn('上次約', self.window.reload_overlay.text())   # never loaded: unknown
        self.assertEqual(enabled_state(self.window), [False, False, False])
        self.clock.now += 9
        self.finish()
        self.assertEqual(dimmers(self.window), [])
        self.assertAlmostEqual(self.store.get(self.key), 9.0)

    def test_a_reload_asked_while_one_runs_keeps_the_overlay_until_the_last_is_done(self):
        self.host.rebuild_backend()
        self.host.reload_backend()              # queued behind the first
        self.release.set()
        self.assertTrue(self.pump(lambda: not self.host._backend_reloading and
                                  not getattr(self.host, '_backend_reload_pending', False)))
        self.assertTrue(self.pump(lambda: dimmers(self.window) == []))


class TabSwitchWhileReloading(WiringBase):
    """Maintainer report 2026-12-10: Apply a setting that rebuilds the engine, click another tab
    and back while it runs, and the spinner was gone while the backdrop stayed. The stack of
    pages raises the page it shows above everything else in it, the dimmer included, so a page
    shown after the overlay came up sat on top of the loader. The overlay must be what the
    user sees, on every page, whenever it is up."""

    def apply_a_reload_setting(self):
        w = self.window
        w.settings_applied.connect(self.host.on_settings_applied)   # what connect_window does
        w.tabs.setCurrentIndex(w.tabs.indexOf(w.tab_pages['model_options']))
        APP.processEvents()
        setting = w.settings['model_options.whispercpp.device']
        self.assertEqual(w.level_of(setting.path), 'reload_backend')
        setting.set_value('cpu' if setting.value() != 'cpu' else 'gpu')
        w.refresh_validation()
        # nothing may be written: not the .env of the working directory, not a configuration file
        with mock.patch.object(sw, 'credentials'), mock.patch.object(sw.ConfigManager, 'save_config'):
            QTest.mouseClick(w.apply_button, Qt.LeftButton)
        APP.processEvents()
        self.assertTrue(self.host._backend_reloading)       # the synthetic build is blocked

    def switch_to(self, index):
        QTest.mouseClick(self.window.tabs.tab_button(index), Qt.LeftButton)
        APP.processEvents()

    def assert_overlay_whole(self, where):
        """The backdrop is up, and with it a loader the user can see and that turns."""
        w = self.window
        [dimmer] = dimmers(w)
        [loader] = w.findChildren(Loader)
        self.assertTrue(dimmer.isVisible(), where)
        self.assertTrue(loader.isVisible(), where)
        self.assertTrue(loader.is_running(), where)
        # on top: what the user would hit at the loader's text is the backdrop (the loader lets the
        # mouse through to it), not a page
        point = w.mapFromGlobal(loader.mapToGlobal(loader.rect().center()))
        self.assertIs(w.childAt(point), dimmer, where)
        # and it really turns: the arc moves between two frames
        # (waited for, not looked at after 120 ms: a process held for longer than that on a loaded
        # machine comes out of the wait without one animation tick, 19 times of 20 when provoked)
        before = loader.turn()
        self.assertTrue(self.pump(lambda: loader.turn() != before), where)
        # the backdrop covers the whole content area, whichever page is shown
        self.assertEqual(dimmer.geometry(), w.tabs.currentWidget().parentWidget().geometry(), where)

    def test_the_spinner_stays_over_every_page_it_is_switched_to(self):
        self.apply_a_reload_setting()
        model = self.window.tabs.currentIndex()
        self.assert_overlay_whole('after apply')
        for index in (0, model, 1, model, self.window.tabs.count() - 1, model):
            self.switch_to(index)
            self.assert_overlay_whole('on tab %d' % index)
        self.finish()       # the build thread ends before the window is torn down

    def test_it_goes_away_whole_when_the_reload_ends_on_another_tab(self):
        self.apply_a_reload_setting()
        model = self.window.tabs.currentIndex()
        self.switch_to(0)
        self.switch_to(model)
        self.switch_to(0)
        self.finish()
        self.assertEqual(dimmers(self.window), [])
        self.assertEqual(self.window.findChildren(Loader), [])
        self.assertTrue(all(self.window.tabs.widget(i).isEnabled()
                            for i in range(self.window.tabs.count())))
        self.assertEqual(enabled_state(self.window), [True, False, True])
        # the page shown is plainly on top again and takes the mouse
        page = self.window.tabs.currentWidget()
        self.assertTrue(page.isVisible())
        point = self.window.mapFromGlobal(page.mapToGlobal(page.rect().center()))
        child = self.window.childAt(point)
        self.assertTrue(child is page or page.isAncestorOf(child))

    def test_the_backdrop_follows_the_window_when_it_is_resized(self):
        self.apply_a_reload_setting()
        self.window.resize(1000, 760)
        APP.processEvents()
        self.assert_overlay_whole('after a resize')
        self.finish()

    def test_a_second_reload_after_the_first_is_whole_too(self):
        self.apply_a_reload_setting()
        self.switch_to(0)
        self.finish()
        self.release.clear()
        self.host.rebuild_backend()
        self.switch_to(self.window.tabs.indexOf(self.window.tab_pages['model_options']))
        self.assert_overlay_whole('second reload')
        self.finish()


class Strings(unittest.TestCase):
    def test_the_texts_are_translated_and_use_the_unit_tokens(self):
        w = shown(self)
        w.reload_overlay.clock = FakeClock()
        w.set_reloading(True, 8)
        text = w.reload_overlay.text()
        self.assertEqual(text.splitlines(), ['正在重新載入引擎…', '已經過 0 秒', '上次約 8 秒'])


class Timing(unittest.TestCase):
    def test_the_overlay_fades_in_like_a_dimmer(self):
        w = shown(self)
        w.set_reloading(True)
        [dimmer] = dimmers(w)
        [animation] = dimmer.animations()
        self.assertEqual(animation.duration(), 500)            # dimmer.css: the module's 500 ms fade
        dimmer.finish()
        self.assertEqual(dimmer.phase(), 'shown')
        self.assertEqual(dimmer.opacity(), 1.0)
        self.assertAlmostEqual(dimmer.background().alphaF(), 0.85, places=2)


if __name__ == '__main__':
    unittest.main()
