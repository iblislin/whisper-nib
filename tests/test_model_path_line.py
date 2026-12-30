# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#563: the line of the model path field says which model is used, and never another one than the list under
it marks. Invented folders of files (test_model_list's: a temporary models folder, no bundled model of the
machine, a fake release), in the settings window of the local engine.
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtGui import QAccessible  # noqa: E402

from whispernib import models  # noqa: E402
from test_model_list import ListCase, pump  # noqa: E402

R71 = next(a for a in models.assets_of('r7.1') if a.variant == 'q8_0')
R81 = next(a for a in models.assets_of('r8.1') if a.variant == 'q8_0')
R6 = next(a for a in models.assets_of('r6') if a.variant == 'q8_0')
OTHER = 'ggml-somebody-else.bin'


class LineCase(ListCase):
    def put_at(self, name, age_s=0, data=b'm', folder=None):
        """A model file that is `age_s` seconds old."""
        path = self.put(name, data, folder)
        then = 1_800_000_000 - age_s
        os.utime(path, (then, then))
        return path

    def line(self):
        self.list.refresh()
        return self.setting.widget.display.text()

    def problem(self):
        prompt = self.setting.widget.prompt
        return '' if prompt.isHidden() else prompt.text()

    def choose(self, path):
        self.setting.widget.set_value(path, user=True)

    def marked(self):
        """The rows that say 「使用中」."""
        return [key for key in self.list.keys() if self.list.row_state(key) == 'in_use']

    def engine_takes(self):
        """What the engine would start with: its own call."""
        return models.resolve_model(self.setting.peek()).path

    def assert_one_model(self):
        """The line, the mark and the engine speak of the same file."""
        self.list.refresh()
        taken = self.engine_takes()
        shown = self.problem() or self.setting.widget.display.text()
        if taken is None:
            if not self.setting.peek():
                self.assertNotIn('ggml-', shown)
            self.assertEqual(self.marked(), [])
            return
        self.assertIn(os.path.basename(taken), shown)
        key = models.catalogue_key(taken)
        self.assertEqual(self.marked(), [key] if key else [])


class NeverTwoModels(LineCase):
    def test_no_model_at_all(self):
        self.assertEqual(self.line(), '沒有模型，請從下面的清單下載。')
        self.assertEqual(self.problem(), '')
        self.assertFalse(self.setting.widget.clear_button.isEnabled())
        self.assert_one_model()

    def test_one_model(self):
        self.put_at(R71.file)
        self.assertEqual(self.line(), f'自動：{R71.file}')
        self.assertIn(os.path.join(self.dir, R71.file), self.setting.widget.display.field.toolTip())
        self.assert_one_model()

    def test_several_of_our_rounds_the_newest_round_and_not_the_newest_file(self):
        self.put_at(R71.file, age_s=100)
        self.put_at(R6.file)
        self.assertEqual(self.line(), f'自動：{os.path.basename(self.engine_takes())}')
        self.assert_one_model()
        self.put_at(R81.file)
        self.assert_one_model()

    def test_a_newer_model_of_another_source(self):
        self.put_at(R71.file, age_s=100)
        self.put_at(OTHER)
        self.assertEqual(self.line(), f'自動：{OTHER}')
        self.assertEqual(self.marked(), [])
        self.assert_one_model()

    def test_a_chosen_file_is_shown_as_it_is_and_clearing_it_is_the_way_back(self):
        self.put_at(R81.file)
        chosen = self.put_at(R6.file, age_s=100)
        self.choose(chosen)
        self.assertEqual(self.line(), chosen)
        self.assertEqual(self.problem(), '')
        self.assert_one_model()
        clear = self.setting.widget.clear_button
        self.assertEqual(clear.text(), '自動')
        self.assertEqual(QAccessible.queryAccessibleInterface(clear).text(QAccessible.Name), '自動')
        other = self.window.settings['misc.log_dir'].widget.clear_button
        self.assertEqual(other.text(), '預設', 'only the model path: a folder goes back to the default one')
        self.assertTrue(clear.isEnabled())
        self.assertEqual(clear.toolTip(), '改回自動選擇模型')
        clear.click()
        self.assertIsNone(self.setting.peek())
        self.assertEqual(self.line(), f'自動：{os.path.basename(self.engine_takes())}')
        self.assert_one_model()

    def test_a_chosen_file_that_is_gone(self):
        self.put_at(R71.file)
        self.choose(os.path.join(self.root, 'gone', 'ggml-gone.bin'))
        self.list.refresh()
        self.assertEqual(self.problem(), f'找不到這個檔案，改用 {R71.file}。')
        self.assertTrue(self.setting.widget.clear_button.isEnabled())
        self.assert_one_model()

    def test_a_chosen_file_that_is_gone_and_no_other(self):
        self.choose(os.path.join(self.root, 'gone', 'ggml-gone.bin'))
        self.list.refresh()
        self.assertEqual(self.problem(), '找不到這個檔案，也沒有其他模型。請從下面的清單下載。')
        self.assert_one_model()

    def test_a_chosen_file_that_is_empty(self):
        empty = self.put_at('ggml-empty.bin', data=b'', folder=os.path.join(self.root, 'own'))
        self.choose(empty)
        self.list.refresh()
        self.assertEqual(self.problem(), '這個檔案是空的，也沒有其他模型。請從下面的清單下載。')
        self.put_at(R71.file)
        self.list.refresh()
        self.assertEqual(self.problem(), f'這個檔案是空的，改用 {R71.file}。')
        self.assert_one_model()

    def test_the_shipped_default_path_is_not_a_choice(self):
        self.put_at(R71.file)
        self.choose(models.bundled_model_paths()[0])
        self.assertEqual(self.line(), f'自動：{R71.file}')
        self.assertEqual(self.problem(), '')
        self.assertFalse(self.setting.widget.clear_button.isEnabled())
        self.assert_one_model()


class Narrow(LineCase):
    """At the narrowest window a long name keeps its end, and a long message is not cut."""

    def show_narrow(self):
        self.show_list()
        self.window.resize(self.window.minimumSizeHint().width(), 900)
        for _ in range(20):
            pump(lambda: False, limit=1)

    def test_the_end_of_the_name_stays_in_view(self):
        self.put_at(R71.file)
        self.show_narrow()
        self.setting.widget.setFixedWidth(360)
        self.assertTrue(pump(lambda: '…' in self.setting.widget.display.text()))
        shown = self.setting.widget.display.text()
        self.assertTrue(shown.startswith('自動：…'), shown)    # the label in front is never cut
        self.assertTrue(shown.endswith('r7.1-q8_0.bin'), shown)
        self.assertIn(R71.file, self.setting.widget.display.field.toolTip())

    def test_a_message_of_two_lines_is_whole(self):
        self.choose(os.path.join(self.root, 'gone', 'ggml-gone.bin'))
        self.show_narrow()
        self.setting.widget.setFixedWidth(200)
        prompt = self.setting.widget.prompt
        one_line = prompt.heightForWidth(4000)
        self.assertTrue(pump(lambda: prompt.width() <= 200 and prompt.height() >= prompt.heightForWidth(
            prompt.width()) > one_line), (prompt.width(), prompt.height(), prompt.text()))
        self.assertGreater(prompt.height(), one_line, 'control: the message did wrap')


class FollowsTheList(LineCase):
    def test_a_download_use_and_a_deletion_change_it_on_the_open_page(self):
        self.show_list()
        display = self.setting.widget.display
        self.assertEqual(display.text(), '沒有模型，請從下面的清單下載。')
        with mock.patch.object(self.list, 'ask_delete', lambda *_: (True, False)):
            self.list.act('q8_0')       # 「下載」
            self.assertTrue(pump(lambda: self.list.row_state('q8_0') == 'in_use'))
            name = os.path.basename(self.engine_takes())
            self.assertEqual(display.text(), f'自動：{name}')
            own = self.put_at(R71.file, age_s=100)
            self.list.refresh()
            self.assertEqual(display.text(), f'自動：{R71.file}')
            self.list.act('q8_0')       # 「使用」; the tooltip has the whole of a path that the display shortens
            self.assertEqual(display.field.toolTip(), os.path.join(self.dir, name))
            self.choose(None)
            self.assertEqual(display.text(), f'自動：{R71.file}')
            self.choose(os.path.join(self.dir, name))
            self.list.delete_row('r7.1-q8_0')
        self.assertFalse(os.path.exists(own))
        self.choose(None)
        self.assertEqual(display.text(), f'自動：{name}')
        with mock.patch.object(self.list, 'ask_delete', lambda *_: (True, False)):
            os.remove(os.path.join(self.dir, name))
            self.list.refresh()
        self.assertEqual(display.text(), '沒有模型，請從下面的清單下載。')


if __name__ == '__main__':
    unittest.main()
