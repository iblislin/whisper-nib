# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#309: the line about models that nobody uses (unused_models.py, ui/unused_line.py).

- one line with the sum on the 「狀態」 page and in the model list, no dialog, nothing by itself;
- 「刪除」 asks again what may be deleted, deletes through the lists' controllers, and says what was
  freed, or that something is still there; 「保留」 is remembered over a restart;
- the disk is looked at once, on a worker, until something can have changed.

Temporary folders only (test_model_use.Case). Run:
  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_unused_models
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import shutil
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from i18n_support import use_language, zh_tw_module  # noqa: E402
zh_tw_module(globals())

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

import test_model_use as base  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whisperwriter import app_paths, error_log, main  # noqa: E402
from whisperwriter import model_delete, model_use, models, simulate, unused_models  # noqa: E402
from whisperwriter import update_ui, updater  # noqa: E402
from whisperwriter.ui import model_list, status_page  # noqa: E402

R4, R6, R6_PREVIEW, R7 = base.R4, base.R6, base.R6_PREVIEW, base.R7


class Case(base.Case):
    """The list's controller over the temporary folders, with no network, and the state behind the line.
    `self.today` is the day that the program believes in."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(app_paths, 'model_use_path', lambda environ=None: self.record)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.reported = []
        patcher = mock.patch.object(error_log, 'report',
                                    lambda e, stage=None, fallback=None: self.reported.append(stage))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.ctl = update_ui.ModelController(
            lambda: (object(), ''), lambda t, m: None, lambda p: None,
            models_dir=lambda: self.dir, digests=models.DigestCache(),
            release_cache=models.ResponseCache())
        # the checks of the files are not the subject here
        self.ctl.ensure_listing = self.ctl.start_checks = lambda: None
        self.addCleanup(self.ctl.shutdown)
        self.engine = None
        self.ctl.held = lambda: model_delete.in_use(self.options, False, self.engine)
        self.today = 30
        self.unused = self.restarted()
        self.new = self.put(R7.file)
        self.options['whispercpp']['model_path'] = self.new
        # before the folders go and the real functions come back
        self.addCleanup(lambda: [thread.join(30) for thread in threading.enumerate()
                                 if isinstance(thread, updater.Worker)])

    def restarted(self):
        """The state of another run of the program."""
        unused = unused_models.UnusedModels(
            self.ctl, lambda: (self.options, False, self.engine),
            clock=lambda: base.day(self.today))
        self.addCleanup(unused.deleteLater)
        self.looks = []
        real = model_use.look

        def look(*args, **kwargs):
            self.looks.append(threading.current_thread() is threading.main_thread())
            return real(*args, **kwargs)
        patcher = mock.patch.object(model_use, 'look', look)
        patcher.start()
        self.addCleanup(patcher.stop)
        return unused

    def old(self, *specs, size=1_000_000):
        """Files on record since day 0, on which the newest round was started."""
        paths = [self.put(spec.file, size=size) for spec in specs]
        self.start(0, self.new)
        return paths[0]

    def settle(self, unused=None):
        unused = unused or self.unused
        assert_within(self, lambda: unused._token is None, 'the look has ended')

    def page(self, unused=None):
        page = status_page.StatusPage()
        self.addCleanup(page.deleteLater)
        self.addCleanup(page.hide)
        page.set_unused_models(unused or self.unused)
        page.resize(900, 700)
        page.show()
        self.settle(unused)
        return page

    def panel(self, path=lambda: None):
        panel = model_list.ModelList(path_value=path)
        self.addCleanup(panel.deleteLater)
        self.addCleanup(panel.hide)
        panel.set_controller(self.ctl)
        panel.set_unused_models(self.unused)
        panel.show()
        self.settle()
        return panel


class TheLine(Case):
    def test_nothing_to_say_takes_no_place(self):
        self.old(R6)
        self.today = 29
        page = self.page()
        self.assertEqual(self.looks, [False])
        self.assertTrue(page.unused_line.isHidden())

    def test_one_file(self):
        self.old(R6)
        line = self.page().unused_line
        self.assertTrue(line.isVisible())
        self.assertEqual(line.text(), 'r6 的模型已經 30 天沒有使用，佔 1.0 MB。')
        self.assertIsNone(line.variant())
        self.assertEqual([(b.text(), b.variant) for b in (line.delete_button, line.keep_button)],
                         [('刪除', 'red'), ('保留', 'default')])

    def part(self, spec):
        for suffix in ('.part', '.part.json'):
            self.put(spec.file + suffix, size=500_000)

    def test_the_button_says_how_many_and_how_much_when_it_is_more_than_one(self):
        for what, make, text in (
                ('one model', lambda: self.old(R6), '刪除'),
                ('two models', lambda: self.old(R6, R4), '刪除 2 個模型（2.0 MB）'),
                ('a preview file is no model', lambda: self.old(R6, R6_PREVIEW),
                 '刪除 2 個檔案（2.0 MB）'),
                ('what one download left', lambda: self.part(R4), '刪除'),
                ('what two downloads left', lambda: (self.part(R4), self.part(R7)),
                 '刪除 2 個檔案（2.0 MB）'),
                ('a model and what a download left', lambda: (self.old(R6), self.part(R4)),
                 '刪除 2 個檔案（2.0 MB）')):
            with self.subTest(what):
                shutil.rmtree(self.dir)
                self.put(R7.file)
                make()
                if os.path.exists(self.record):
                    os.remove(self.record)
                self.start(0, self.new)
                self.unused.outdate()
                page = self.page()
                button = page.unused_line.delete_button
                self.assertEqual((button.text(), button.variant), (text, 'red'))
                page.hide()

    def test_the_button_in_english(self):
        self.addCleanup(use_language, 'zh_TW')
        use_language('en')
        self.old(R6, R4)
        self.assertEqual(self.page().unused_line.delete_button.text(), 'Delete 2 models (2.0 MB)')
        self.part(R7)
        self.start(0, self.new)
        self.unused.outdate()
        self.assertEqual(self.page().unused_line.delete_button.text(), 'Delete 3 files (3.0 MB)')

    def test_a_page_that_was_in_view_before_it_got_its_source(self):
        self.old(R6)
        page = status_page.StatusPage()
        self.addCleanup(page.deleteLater)
        self.addCleanup(page.hide)
        page.show()
        page.set_unused_models(self.unused)
        self.settle()
        self.assertTrue(page.unused_line.isVisible())

    def test_several_are_one_line_with_their_sum_on_both_pages(self):
        self.old(R6, R6_PREVIEW, R4)
        self.today = 45
        text = 'r6、r4 的模型已經 45 天沒有使用，佔 3.0 MB。'
        self.assertEqual(self.page().unused_line.text(), text)
        line = self.panel().unused_line
        self.assertEqual(line.text(), text)
        self.assertEqual(line.toolTip().splitlines(),
                         ['• r6 q8_0: 1.0 MB', '• r6 即時預覽: 1.0 MB', '• r4 q8_0: 1.0 MB'])

    def test_what_downloads_left(self):
        for suffix in ('.part', '.part.json'):
            self.put(R4.file + suffix, size=500_000)
        self.start(0, self.new)
        line = self.page().unused_line
        self.assertEqual(line.text(), '沒下載完的模型檔已經放了 30 天，佔 1.0 MB。')
        self.assertIn('r4 q8_0（沒下載完）', line.toolTip())
        self.old(R6)
        self.unused.outdate()
        self.settle()
        self.assertEqual(line.text(),
                         'r6 的模型已經 30 天沒有使用。加上沒下載完的檔案，共佔 2.0 MB。')

    def test_a_model_that_the_field_shows_is_not_offered(self):
        """「使用」 was clicked, 「套用」 not yet."""
        path = self.old(R6, R4)
        shown = [self.new]
        panel = self.panel(lambda: shown[0])
        self.assertIn('r6、r4', panel.unused_line.text())
        shown[0] = path
        panel.refresh()
        self.assertIn('r4 的', panel.unused_line.text())
        self.assertNotIn('r6', panel.unused_line.text())

    def test_a_download_that_runs_or_waits_is_not_offered(self):
        self.old(R6)
        line = self.page().unused_line
        for change in ({'download_key': R6.key}, {'queued': lambda key: key == R6.key}):
            with self.subTest(change), mock.patch.multiple(self.ctl, **change):
                self.ctl.stateChanged.emit()
                self.assertTrue(line.isHidden())
            self.ctl.stateChanged.emit()
            self.assertFalse(line.isHidden())


class Cost(Case):
    def test_the_disk_is_looked_at_once_and_never_by_the_gui_thread(self):
        self.old(R6)
        page = self.page()
        panel = self.panel()
        for _ in range(3):
            page.hide()
            page.show()
            panel.hide()
            panel.show()
            page._tick()
        self.assertEqual(self.looks, [False])

    def test_again_on_another_day_and_after_a_change(self):
        self.old(R6)
        page = self.page()
        self.today = 31
        page.hide()
        page.show()
        self.settle()
        self.assertEqual(len(self.looks), 2)
        self.assertIn('31 天', page.unused_line.text())
        self.unused.outdate()                       # in view: at once
        self.settle()
        self.assertEqual(len(self.looks), 3)
        page.hide()
        self.ctl.stateChanged.emit()                # out of view: when it is shown
        self.assertEqual(len(self.looks), 3)
        page.show()
        self.settle()
        self.assertEqual(len(self.looks), 4)

    def test_nothing_while_the_engine_loads(self):
        self.old(R6)
        self.unused.facts = lambda: None
        page = self.page()
        self.assertEqual(self.looks, [])
        self.unused.facts = lambda: (self.options, False, None)
        self.unused.outdate()                       # main, when the engine is there
        self.settle()
        self.assertTrue(page.unused_line.isVisible())

    def test_a_refresh_with_nothing_new_sets_nothing(self):
        self.old(R6)
        line = self.page().unused_line
        with mock.patch.object(line, 'setText') as text, \
                mock.patch.object(line, 'set_variant') as variant:
            line.refresh()
        text.assert_not_called()
        variant.assert_not_called()


class Keep(Case):
    def test_it_is_remembered_over_a_restart(self):
        path = self.old(R6)
        page = self.page()
        page.unused_line.keep_button.click()
        self.assertTrue(page.unused_line.isHidden())
        page.hide()
        self.today = 60
        again = self.page(self.restarted())
        self.assertTrue(self.looks)
        self.assertTrue(again.unused_line.isHidden())
        self.assertTrue(os.path.exists(path))

    def test_nothing_goes_without_a_click(self):
        path = self.old(R6)
        for self.today in (30, 100, 1000):
            self.page().hide()
        self.assertTrue(os.path.exists(path))


class Delete(Case):
    def test_the_files_go_and_the_line_says_where_they_come_from(self):
        path = self.old(R6)
        mine = self.put('ggml-my-own.bin')
        page = self.page()
        page.unused_line.delete_button.click()
        self.assertFalse(os.path.exists(path))
        self.assertTrue(os.path.exists(mine) and os.path.exists(self.new))
        line = page.unused_line
        self.assertEqual(line.text(), '已刪除，釋出 1.0 MB。需要時，可以在模型設定的「可用的模型」'
                                      '重新下載。')
        self.assertEqual(line.variant(), 'positive')
        self.assertTrue(line.actions_widget.isHidden())
        self.settle()
        self.assertTrue(line.isVisible())           # the look after it does not take it away
        page.hide()
        page.show()
        self.assertTrue(line.isHidden())

    def test_a_build_that_cannot_download_does_not_promise_it(self):
        self.old(R6)
        self.ctl.client_factory = lambda: (None, 'no token')
        page = self.page()
        page.unused_line.delete_button.click()
        self.assertEqual(page.unused_line.text(), '已刪除，釋出 1.0 MB。')

    def test_what_a_download_left(self):
        part = self.put(R6.file + '.part', size=1_000_000)
        self.start(0, self.new)
        page = self.page()
        page.unused_line.delete_button.click()
        self.assertFalse(os.path.exists(part))
        self.assertIn('釋出 1.0 MB', page.unused_line.text())

    def test_half_way(self):
        """The first file cannot be removed, the second goes: told, not hidden."""
        first, second = self.old(R6), self.old(R4)
        page = self.page()
        simulate.arm('model-delete')
        page.unused_line.delete_button.click()
        self.assertEqual([os.path.exists(p) for p in (first, second)], [True, False])
        self.assertEqual(self.reported, [error_log.MODEL_DELETE])
        line = page.unused_line
        self.assertEqual(line.text(), '有檔案沒有刪除。已釋出 1.0 MB。')
        self.assertEqual(line.variant(), 'warning')
        self.settle()
        page.hide()
        page.show()
        self.assertEqual(line.text(), 'r6 的模型已經 30 天沒有使用，佔 1.0 MB。')
        self.assertFalse(line.actions_widget.isHidden())

    def test_one_that_came_into_use_meanwhile_stays(self):
        path, other = self.old(R6), self.old(R4)
        page = self.page()
        self.options['whispercpp']['model_path'] = path
        page.unused_line.delete_button.click()
        self.assertTrue(os.path.exists(path))
        self.assertFalse(os.path.exists(other))

    def test_one_that_a_profile_selects_meanwhile_stays(self):
        path = self.old(R6)
        page = self.page()
        os.makedirs(self.profiles)
        with open(os.path.join(self.profiles, 'old.yaml'), 'w', encoding='utf-8') as f:
            f.write(f'model_options:\n  whispercpp:\n    model_path: {path!r}\n')
        page.unused_line.delete_button.click()
        self.settle()
        self.assertTrue(os.path.exists(path))
        self.assertTrue(page.unused_line.isHidden())

    def test_the_model_of_the_settings_below_a_profile_is_not_named(self):
        # #397; the settings are read by the GUI thread, which changes them
        path, by_gui_thread = self.old(R6), []

        def below():
            by_gui_thread.append(threading.current_thread() is threading.main_thread())
            return model_delete.Below(True, {'whispercpp': {'model_path': path}}, {})
        with mock.patch.object(model_delete, 'below_profile', below):
            self.assertTrue(self.page().unused_line.isHidden())
        self.assertEqual(by_gui_thread, [True])

    def test_one_that_went_by_itself(self):
        path = self.old(R6)
        page = self.page()
        os.remove(path)
        page.unused_line.delete_button.click()
        self.settle()
        self.assertTrue(page.unused_line.isHidden())
        self.assertEqual(self.reported, [])

    def test_not_while_the_file_is_checked(self):
        path = self.old(R6)
        panel = self.panel()
        with mock.patch.object(self.ctl, 'check', return_value='verifying'):
            panel.refresh()
            button = panel.unused_line.delete_button
            self.assertFalse(button.isEnabled())
            self.assertEqual(button.toolTip(), '正在檢查這個檔案。')
            self.unused.delete()
        self.assertTrue(os.path.exists(path))
        panel.refresh()
        self.assertTrue(button.isEnabled())

    def test_the_list_shows_what_happened(self):
        self.old(R6)
        panel = self.panel()
        self.assertEqual(panel.row_state(R6.key), 'downloaded')
        panel.unused_line.delete_button.click()
        self.assertEqual(panel.row_state(R6.key), 'absent')


class TheOldEngine(Case):
    """#272: the models of faster-whisper, asked about once, before and apart from the others."""

    def setUp(self):
        super().setUp()
        self.folder = os.path.join(self.dir, 'ct2', 'small')
        self.put('model.bin', self.folder, size=2_000_000)
        self.path = self.old(R6)

    def test_its_own_words_and_the_two_buttons(self):
        line = self.page().unused_line
        self.assertEqual(line.text(), '程式不再使用 faster-whisper，它的模型佔 2.0 MB。')
        self.assertEqual(line.toolTip(), '• faster-whisper: 2.0 MB')
        self.assertEqual([(b.text(), b.variant) for b in (line.delete_button, line.keep_button)],
                         [('刪除', 'red'), ('保留', 'default')])
        self.assertTrue(line.delete_button.isEnabled())

    def test_delete_takes_only_them_and_promises_no_download(self):
        page = self.page()
        page.unused_line.delete_button.click()
        self.assertFalse(os.path.exists(self.folder))
        self.assertTrue(os.path.exists(self.path))
        self.assertEqual(page.unused_line.text(), '已刪除，釋出 2.0 MB。')
        self.settle()
        page.hide()
        page.show()
        self.assertIn('r6 的模型', page.unused_line.text())      # now the next question

    def test_keep_is_asked_once(self):
        page = self.page()
        page.unused_line.keep_button.click()
        self.assertTrue(os.path.exists(self.folder))
        self.assertIn('r6 的模型', page.unused_line.text())
        page.hide()
        again = self.page(self.restarted())
        self.assertIn('r6 的模型', again.unused_line.text())

    def test_one_that_cannot_be_removed(self):
        page = self.page()
        simulate.arm('model-delete')
        page.unused_line.delete_button.click()
        self.assertEqual(self.reported, [error_log.MODEL_DELETE])
        self.assertTrue(os.path.exists(self.folder))
        self.assertEqual(page.unused_line.variant(), 'warning')


class Wiring(unittest.TestCase):
    def test_main(self):
        import inspect
        app = main.WhisperWriterApp
        self.assertIn('unused_models.UnusedModels(', inspect.getsource(app.setup_model_download))
        self.assertIn('window.set_unused_models(', inspect.getsource(app.attach_window))
        host = mock.Mock(settings_window=None)
        main._tell_window_the_engine_changed(host)
        host.unused_models.outdate.assert_called_once_with()

    def test_no_look_while_an_engine_is_built(self):
        facts = main.WhisperWriterApp.unused_model_facts
        for loading, reloading in ((True, False), (False, True)):
            self.assertIsNone(facts(mock.Mock(_engine_loading=loading, _backend_reloading=reloading)))
        host = mock.Mock(_engine_loading=False, _backend_reloading=False)
        self.assertIs(facts(host), host._models_in_use.return_value)


if __name__ == '__main__':
    unittest.main()
