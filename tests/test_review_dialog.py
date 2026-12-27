# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#13 / #14 in the interface: the shared review dialog (ui.review_dialog), the 「狀態」 page's notice
of a model's recommendations, the settings window's per-model scope line under each model-scoped
setting, and the 「設定檔」 export / import block. Synthetic data and temp files only.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_review_dialog
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from fomantic_qt.checkbox import Checkbox as FomanticCheckbox  # noqa: E402
from PySide6.QtCore import QPoint, Qt, QTimer  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog, QLabel  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from test_model_overrides import MODEL_PATH, R3_FILE, R32_FILE, as_configured  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whispernib import config_models  # noqa: E402
from whispernib import config_review  # noqa: E402
from whispernib import sound_devices  # noqa: E402
from whispernib.config_review import Row  # noqa: E402
from whispernib.ui.widgets.table import Table  # noqa: E402
from whispernib.ui import review_dialog  # noqa: E402
from whispernib.ui.review_dialog import IMPORT, MODEL, ReviewDialog  # noqa: E402
from whispernib.ui.status_page import StatusPage  # noqa: E402
from whispernib.utils import ConfigManager  # noqa: E402

R32 = 'whisper-turbo-zhtw-r3.2'
PROMPT = ('model_options', 'common', 'initial_prompt')
TEMPERATURE = ('model_options', 'common', 'temperature')
CONDITION = ('model_options', 'local', 'condition_on_previous_text')
REASON = {'en': 'The prompt makes r3 repeat punctuation.', 'zh_TW': '帶 prompt 時 r3 重複標點變多。'}


def model_rows():
    return [
        Row(TEMPERATURE, 0.0, 0.0, 0.2, expanded=False, checked=True, model=R32, reason=REASON),
        Row(CONDITION, True, True, False, expanded=False, checked=True, model=R32, reason=REASON),
        Row(PROMPT, None, '以下是會議紀錄。', None, expanded=True, checked=False, model=R32,
            reason=REASON),
    ]


class TheDialog(unittest.TestCase):
    def setUp(self):
        # the box scales in over 500 ms: a test that looks inside it does not wait for that
        from fomantic_qt import modal as fomantic_modal
        patch = mock.patch.dict(fomantic_modal.SETTINGS, {'duration': 0})
        patch.start()
        self.addCleanup(patch.stop)

    def make(self, rows=None, kind=MODEL):
        dialog = ReviewDialog(model_rows() if rows is None else rows, kind, R32)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_the_folded_rows_are_one_ticked_summary_line_shown_on_demand(self):
        d = self.make()
        d.show_modal()          # a modal that is not open has nothing visible in it
        self.assertIn('2', d.summary_text.text())
        self.assertTrue(d.summary_box.isChecked())
        self.assertFalse(d.items.isVisibleTo(d))
        d.toggle_items()
        self.assertTrue(d.items.isVisibleTo(d))
        self.assertEqual(len(d.items.findChildren(FomanticCheckbox)), 2)

    def test_unticking_the_summary_unticks_every_folded_row(self):
        d = self.make()
        d.summary_box.setChecked(False)
        self.assertEqual([r.checked for r in d.folded], [False, False])
        self.assertEqual(d.checked_rows(), [])

    def test_one_folded_row_can_be_unticked_on_its_own(self):
        d = self.make()
        d.item_boxes[id(d.folded[0])].setChecked(False)
        self.assertEqual([r.checked for r in d.folded], [False, True])
        self.assertEqual(d.summary_box.checkState(), Qt.PartiallyChecked)

    # the box on top says all, some or none (#460) ------------------------------------------
    def test_the_box_on_top_says_all_some_or_none(self):
        d = self.make()
        first, second = (d.item_boxes[id(row)] for row in d.folded)
        said = [d.summary_box.checkState()]
        for box, on in ((first, False), (second, False), (first, True), (second, True)):
            box.setChecked(on)
            said.append(d.summary_box.checkState())
        self.assertEqual(said, [Qt.Checked, Qt.PartiallyChecked, Qt.Unchecked, Qt.PartiallyChecked,
                                Qt.Checked])

    def test_the_box_on_top_starts_with_the_dash_when_only_some_are_ticked(self):
        rows = model_rows()
        rows[0].checked = False
        self.assertEqual(self.make(rows).summary_box.checkState(), Qt.PartiallyChecked)

    def test_a_click_on_the_dash_ticks_every_folded_row(self):
        ways = {'its text': lambda d: QTest.mouseClick(d.summary_text, Qt.LeftButton, Qt.NoModifier,
                                                       QPoint(2, 2)),
                'the box': lambda d: QTest.mouseClick(d.summary_box, Qt.LeftButton),
                'Space': lambda d: QTest.keyClick(d.summary_box, Qt.Key_Space),
                'a screen reader': lambda d: d.summary_box.toggle()}
        for name, way in ways.items():
            with self.subTest(name):
                d = self.make()
                d.show_modal()
                d.item_boxes[id(d.folded[0])].setChecked(False)
                way(d)
                self.assertEqual([r.checked for r in d.folded], [True, True])
                self.assertEqual([d.item_boxes[id(r)].checkState() for r in d.folded], [Qt.Checked] * 2)
                self.assertEqual(d.summary_box.checkState(), Qt.Checked)

    def test_a_screen_reader_hears_how_many_are_ticked(self):
        """The library's box tells a screen reader checked or not, and the dash as not checked."""
        d = self.make()
        said = [d.summary_box.accessibleDescription()]
        for row in d.folded:
            d.item_boxes[id(row)].setChecked(False)
            said.append(d.summary_box.accessibleDescription())
        self.assertEqual(said, ['2 / 2', '1 / 2', '0 / 2'])
        self.assertEqual(d.summary_box.accessibleName(), d.summary_text.text())

    def test_the_boxes_are_fomantics(self):
        d = self.make()
        boxes = [d.summary_box, *d.item_boxes.values()]
        self.assertEqual(len(boxes), 4)
        for box in boxes:
            self.assertIsInstance(box, FomanticCheckbox)

    def test_enter_and_esc_on_a_box_are_the_windows(self):
        d = self.make()
        d.show_modal()
        QTest.keyClick(d.summary_box, Qt.Key_Return)
        self.assertEqual(d.summary_box.checkState(), Qt.Checked)
        QTest.keyClick(d.summary_box, Qt.Key_Space)
        self.assertEqual(d.summary_box.checkState(), Qt.Unchecked, 'control: the box gets the keys')
        QTest.keyClick(d.summary_box, Qt.Key_Escape)
        assert_within(self, lambda: d.phase() == 'hidden', 'Esc closes the dialog')
        self.assertEqual(d.result(), QDialog.Rejected)

    def test_the_box_is_in_the_middle_of_the_first_line_of_its_text(self):
        d = self.make([Row(PROMPT, None, 'x ' * 400, None, expanded=False, checked=True, model=R32)])
        d.toggle_items()
        d.show_modal()
        APP.processEvents()
        long = d.items.findChild(QLabel)
        self.assertGreater(long.height(), 3 * d.summary_text.height(), 'control: it has many lines')
        for box, label, line in ((d.summary_box, d.summary_text, d.summary_text.height()),
                                 (d.item_boxes[id(d.folded[0])], long, long.fontMetrics().height())):
            middle = box.mapTo(d, box.rect().center()).y()
            self.assertLessEqual(abs(middle - (label.mapTo(d, QPoint(0, 0)).y() + line / 2)), 1.5)

    def test_a_laid_out_row_shows_default_current_proposed_and_reason_in_a_table(self):
        d = self.make()
        tables = d.findChildren(Table)
        self.assertEqual(len(tables), 1)
        table = tables[0]
        texts = ' | '.join(table.cell(r, c) for r in range(table.row_count())
                           for c in range(table.column_count()))
        for expected in ('預設', '目前', '建議', '理由', '以下是會議紀錄。', '（未設定）',
                         REASON['zh_TW']):
            self.assertIn(expected, texts)

    def test_a_click_on_the_text_toggles_the_box(self):
        d = self.make()
        d.show_modal()
        label = d.summary_text
        QTest.mouseClick(label, Qt.LeftButton, Qt.NoModifier, QPoint(2, 2))
        self.assertFalse(d.summary_box.isChecked())
        self.assertEqual([r.checked for r in d.folded], [False, False])

    def test_a_long_value_wraps_instead_of_widening_the_dialog(self):
        long = 'x ' * 400
        rows = [Row(PROMPT, None, long, None, expanded=False, checked=True, model=R32)]
        d = self.make(rows)
        d.toggle_items()
        d.show_modal()
        APP.processEvents()
        room = d.box_geometry().width()
        self.assertLessEqual(d.body.minimumSizeHint().width(), room)
        self.assertLessEqual(d.body.width(), room)

    def test_a_laid_out_row_can_be_ticked(self):
        d = self.make()
        d.item_boxes[id(d.laid_out[0])].setChecked(True)
        self.assertIn(d.laid_out[0], d.checked_rows())

    def test_no_folded_rows_no_summary(self):
        d = self.make([model_rows()[2]])
        self.assertFalse(hasattr(d, 'summary_box'))

    def test_the_import_case_names_the_file_and_imported_values(self):
        rows = [Row(('misc', 'save_recordings'), 20, 30, 99, expanded=True, checked=True),
                Row(PROMPT, config_review.MISSING, config_review.MISSING, None, expanded=False,
                    checked=True, model=R32)]
        d = ReviewDialog(rows, IMPORT, 'other.yaml')
        self.addCleanup(d.deleteLater)
        self.assertIn('other.yaml', d.windowTitle())
        self.assertTrue(d.item_boxes[id(rows[0])].isChecked())
        self.assertIn(R32, d.item_texts[id(rows[1])])

    def test_apply_is_the_primary_action_and_later_rejects(self):
        d = self.make()
        self.assertIs(d.primary_button(), d.apply_button)
        d.later_button.click()
        self.assertEqual(d.result(), QDialog.Rejected)

    def test_values_read_as_the_user_reads_them(self):
        self.assertEqual(review_dialog.value_text(PROMPT, None), '（未設定）')
        self.assertEqual(review_dialog.value_text(PROMPT, ''), '（未設定）')
        self.assertEqual(review_dialog.value_text(CONDITION, False), '關')
        self.assertEqual(review_dialog.value_text(TEMPERATURE, 0.2), '0.2')
        self.assertEqual(review_dialog.value_text(('model_options', 'common', 'hotwords'),
                                                  ['a', 'b']), 'a、b')


class NoRichText(unittest.TestCase):
    """An imported or recommended value is shown as text, never rendered: a value holding
    markup must not be able to dress up the consent dialog (a link, an image, bold)."""

    MARKUP = '<b>x</b><a href="http://e">y</a>'

    def test_every_text_built_from_a_value_is_plain(self):
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QLabel
        rows = [Row(PROMPT, None, 'mine', self.MARKUP, expanded=False, checked=True),
                Row(('misc', 'save_recordings'), 20, 30, 99, expanded=True, checked=True),
                Row(PROMPT, None, self.MARKUP, self.MARKUP, expanded=True, checked=True,
                    model=self.MARKUP)]
        d = ReviewDialog(rows, IMPORT, self.MARKUP + '.yaml')
        self.addCleanup(d.deleteLater)
        d.toggle_items()
        shown = [label for label in d.findChildren(QLabel) if self.MARKUP in label.text()]
        # a table paints its cells as plain text (fomantic-qt, #205): they count for the control
        cells = [t.cell(r, c) for t in d.findChildren(Table) for r in range(t.row_count())
                 for c in range(t.column_count()) if self.MARKUP in str(t.cell(r, c))]
        self.assertGreaterEqual(len(shown) + len(cells), 4,
                                'control: the markup reached some labels and cells')
        for label in shown:
            self.assertEqual(label.textFormat(), Qt.PlainText, label.text())
        self.assertIn(self.MARKUP, d.item_texts[id(rows[0])])

    def test_the_status_notice_is_plain(self):
        from PySide6.QtCore import Qt
        page = StatusPage()
        self.addCleanup(page.deleteLater)
        page.set_model_review(self.MARKUP, 1)
        self.assertIn(self.MARKUP, page.review_message.text())
        self.assertFalse(page.review_message.is_rich())


class TheStatusNotice(unittest.TestCase):
    def setUp(self):
        self.page = StatusPage()
        self.addCleanup(self.page.deleteLater)

    def test_nothing_at_zero_rows(self):
        self.page.set_model_review(R32, 0)
        self.assertFalse(self.page.review_message.isVisibleTo(self.page))
        self.page.set_model_review(None, 3)
        self.assertFalse(self.page.review_message.isVisibleTo(self.page))

    def test_the_count_and_the_model(self):
        self.page.set_model_review(R32, 2)
        self.assertTrue(self.page.review_message.isVisibleTo(self.page))
        self.assertIn(R32, self.page.review_message.text())
        self.assertIn('2', self.page.review_message.text())

    def test_the_button_asks_for_the_review(self):
        seen = []
        self.page.modelReviewRequested.connect(lambda: seen.append(1))
        self.page.set_model_review(R32, 1)
        self.page.review_button.click()
        self.assertEqual(seen, [1])


class TheSettingsWindow(unittest.TestCase):
    """A real ConfigManager over a temp file (the layers exist), a real save to that file."""

    FILE = {'model_options': {'local': {'backend': 'whispercpp'}, 'whispercpp': {'model_path': R32_FILE},
                              'common': {'initial_prompt': 'G'}},
            'model_overrides': {R32: {'model_options': {'common': {'temperature': 0.3}}}}}

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, 'config.yaml')
        with open(self.path, 'w', encoding='utf-8') as f:
            yaml.safe_dump(self.FILE, f)
        saved = ConfigManager._instance
        self.addCleanup(setattr, ConfigManager, '_instance', saved)
        cm = self.cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        ConfigManager._instance = cm
        for patcher in (mock.patch.object(ConfigManager, 'model_resolver', staticmethod(as_configured)),
                        mock.patch('whispernib.app_paths.user_config_path', return_value=self.path),
                        mock.patch.dict(os.environ, {'WHISPERWRITER_PROFILE': ''}),
                        mock.patch.object(sound_devices, 'list_input_devices',
                                          return_value=(['Mic'], 'Mic')),
                        mock.patch('whispernib.ui.settings_window.credentials')):
            patcher.start()
            self.addCleanup(patcher.stop)
        with mock.patch('sys.stdout'):
            cm.load_user_config(self.path)
        from whispernib.ui import settings_window as sw
        self.sw = sw
        self.w = sw.SettingsWindow()
        self.addCleanup(self.w.deleteLater)

    def setting(self, keys):
        return self.w.settings['.'.join(keys)]

    def test_only_model_scoped_settings_have_a_scope_line(self):
        scoped = {s.path for s in self.w.settings.values() if s.scope_toggle is not None}
        expected = {'.'.join(k) for k in config_models.model_scoped_paths()}
        self.assertEqual(scoped, expected & set(self.w.settings))
        self.assertGreaterEqual(len(scoped), 4)

    def test_the_line_says_where_the_value_comes_from(self):
        self.assertIn(R32, self.setting(TEMPERATURE).scope_label.text())
        self.assertTrue(self.setting(TEMPERATURE).scope_toggle.isChecked())
        self.assertTrue(self.setting(TEMPERATURE).scope_reset.isVisibleTo(self.w))
        self.assertIn('所有模型', self.setting(PROMPT).scope_label.text())
        self.assertFalse(self.setting(PROMPT).scope_toggle.isChecked())
        self.assertFalse(self.setting(PROMPT).scope_reset.isVisibleTo(self.w))

    def test_the_revert_button_is_short_with_the_full_sentence_as_its_tooltip(self):
        """#8: 「改回共用值」 on the button, 「改回所有模型共用的值」 in the tooltip."""
        button = self.setting(TEMPERATURE).scope_reset
        self.assertEqual(button.text(), '改回共用值')
        self.assertEqual(button.toolTip(), '改回所有模型共用的值')

    def test_the_toggle_and_the_revert_button_do_not_touch(self):
        """#8: a standard gap (the form's field margin, in em) sits between the toggle's label
        and the button, in every row that carries the pair."""
        from whispernib.ui import theme
        self.w.show()
        APP.processEvents()
        base = max(1, self.w.fontInfo().pixelSize())
        want = theme.px(theme.FIELD_MARGIN_EM, base)
        self.assertGreater(want, 0)
        checked = 0
        for setting in self.w.settings.values():
            if setting.scope_toggle is None or not setting.scope_reset.isVisibleTo(self.w):
                continue
            toggle = setting.scope_toggle.geometry()
            button = setting.scope_reset.geometry()
            self.assertGreaterEqual(button.left() - toggle.right() - 1, want, setting.path)
            checked += 1
        self.assertGreaterEqual(checked, 1)      # control: at least one row really had the pair
        self.w.hide()

    def test_back_to_the_value_for_all_models(self):
        self.setting(TEMPERATURE).scope_reset.click()
        self.assertEqual(self.setting(TEMPERATURE).value(), 0.0)
        with open(self.path, encoding='utf-8') as f:
            self.assertNotIn('model_overrides', yaml.safe_load(f))
        self.assertFalse(self.w.has_unsaved_changes())

    def test_only_for_this_model_then_apply_keeps_the_global_value(self):
        self.setting(PROMPT).scope_toggle.setChecked(True)
        self.setting(PROMPT).set_value('M')
        self.w.apply_settings()
        self.assertEqual(self.cm.global_value(PROMPT), 'G')
        with open(self.path, encoding='utf-8') as f:
            saved = yaml.safe_load(f)
        self.assertEqual(saved['model_options']['common']['initial_prompt'], 'G')
        self.assertEqual(saved['model_overrides'][R32]['model_options']['common']['initial_prompt'],
                         'M')

    def test_switching_the_model_in_the_form_shows_the_new_models_values(self):
        self.setting(MODEL_PATH).set_value(R3_FILE)
        self.w.apply_settings()
        self.assertEqual(self.setting(TEMPERATURE).value(), 0.0)
        self.assertFalse(self.setting(TEMPERATURE).scope_toggle.isChecked())

    def test_the_transfer_block_is_on_the_misc_tab_not_in_the_action_bar(self):
        page = self.w.tab_pages['misc'].widget()
        self.assertIs(page.findChild(type(self.w.export_button), 'transfer_export_button'),
                      self.w.export_button)
        self.assertIsNotNone(page.findChild(type(self.w.import_button), 'transfer_import_button'))

    def test_the_transfer_block_is_one_field_over_an_icon_button_group(self):
        """#237: 「設定檔」 is the title of ONE field whose control is a `ui buttons` group of
        匯出 and 匯入 with Phosphor tray icons; no dividing header, no hint line, and the hint is
        the tooltip of the title and of both buttons."""
        from whispernib.ui.widgets.buttons import Buttons
        from whispernib.ui.widgets.form import Field
        from whispernib.ui.widgets.header import DividingHeader
        from whispernib.ui.settings_window import TRANSFER_HINT, TRANSFER_TITLE
        from whispernib.i18n import translate
        page = self.w.tab_pages['misc'].widget()
        field = page.findChild(Field, 'transfer_block')
        self.assertIs(field, self.w.transfer_field)
        self.assertEqual(field.label_text(), '設定檔')       # this module runs in zh-TW
        self.assertEqual(translate('settings_window', TRANSFER_TITLE), '設定檔')
        group = field.control
        self.assertIsInstance(group, Buttons)
        self.assertEqual(group.buttons, [self.w.export_button, self.w.import_button])
        self.assertEqual(self.w.export_button.icon_name(), 'tray-arrow-up')
        self.assertEqual(self.w.import_button.icon_name(), 'tray-arrow-down')
        for stem in ('tray-arrow-up', 'tray-arrow-down'):
            for weight in (stem, f'{stem}-thin'):
                self.assertTrue(os.path.isfile(os.path.join(
                    REPO, 'assets', 'phosphor', f'{weight}.svg')), weight)
        self.assertEqual((self.w.export_button.text(), self.w.import_button.text()),
                         ('匯出', '匯入'))
        hint = translate('settings_window', TRANSFER_HINT)
        self.assertEqual(field.description(), hint)
        for widget in (field.form, group, self.w.export_button, self.w.import_button):
            self.assertEqual(widget.toolTip(), hint)
        self.assertFalse(field.hint_label.isVisibleTo(page), 'the hint is no line of text')
        # the first thing of the page is this field: nothing in front of it makes the settings
        # under it look like part of the file, and its title is the only one of the block
        self.assertIs(page.layout().itemAt(0).widget(), field)
        self.assertEqual([h for h in page.findChildren(DividingHeader)
                          if h.text() == translate('settings_window', TRANSFER_TITLE)], [])

    def test_import_reviews_then_applies_the_ticked_rows(self):
        other = os.path.join(self.tmp, 'other.yaml')
        with open(other, 'w', encoding='utf-8') as f:
            yaml.safe_dump({'misc': {'save_recordings': 77},
                            'model_options': {'whispercpp': {'model_path': '/elsewhere'}}}, f)
        with mock.patch.object(ReviewDialog, 'exec', return_value=QDialog.Accepted):
            self.w.import_settings(other)
        self.assertEqual(self.cm.config['misc']['save_recordings'], 77)
        self.assertEqual(self.cm.config['model_options']['whispercpp']['model_path'], R32_FILE)
        self.assertEqual(self.w.settings['misc.save_recordings'].value(), 77)

    def test_import_later_changes_nothing(self):
        other = os.path.join(self.tmp, 'other.yaml')
        with open(other, 'w', encoding='utf-8') as f:
            yaml.safe_dump({'misc': {'save_recordings': 77}}, f)
        with mock.patch.object(ReviewDialog, 'exec', return_value=QDialog.Rejected):
            self.w.import_settings(other)
        self.assertNotEqual(self.cm.config['misc']['save_recordings'], 77)

    def test_no_dialog_of_an_import_stays_in_the_window(self):
        self.REAL_MODALS = True
        self.w.show()
        seen = []

        def answer(done):
            [dialog] = [d for d in self.w.findChildren(ReviewDialog) if d.phase() not in ('out', 'hidden')]
            seen.append(dialog)
            done(dialog)
        for number, done in enumerate((ReviewDialog.reject, ReviewDialog.accept, ReviewDialog.reject)):
            other = os.path.join(self.tmp, f'{number}.yaml')
            with open(other, 'w', encoding='utf-8') as f:
                yaml.safe_dump({'misc': {'save_recordings': 70 + number}}, f)
            QTimer.singleShot(0, lambda done=done: answer(done))
            self.w.import_settings(other)
        self.assertEqual((len(seen), self.cm.config['misc']['save_recordings']), (3, 71))   # the control
        assert_within(self, lambda: not self.w.findChildren(ReviewDialog), 'the three dialogs to go')

    def test_an_identical_file_says_so_without_a_review(self):
        from whispernib import config_transfer
        same = os.path.join(self.tmp, 'same.yaml')
        config_transfer.export_to(self.cm, same)
        with mock.patch.object(ReviewDialog, 'exec') as review, \
                mock.patch.object(self.sw.Modal, 'message') as message:
            self.w.import_settings(same)
        review.assert_not_called()
        message.assert_called_once()


class ReviewFindings(TheSettingsWindow):
    """The independent review of the branch (2026-12-08): stale form values after a model
    switched by a download, and scope changes that must not eat an unapplied edit."""

    def switch_model_behind_the_window(self, path=R3_FILE):
        # what a download does: the model in use changes and no model-scoped value is applied
        # (the form agrees with the path: only the model-scoped fields are stale)
        self.cm.config['model_options']['whispercpp']['model_path'] = path
        field = self.setting(MODEL_PATH)
        field.set_value(path)
        self.w._mark_setting_clean(field)
        return ConfigManager.refresh_model()

    def test_a_download_switch_then_apply_writes_no_stale_value(self):
        self.assertEqual(self.setting(TEMPERATURE).value(), 0.3)       # r32's override
        self.assertTrue(self.switch_model_behind_the_window())
        # the window was NOT told: it still shows 0.3; the user edits something else
        self.w.settings['misc.save_recordings'].set_value(5)
        self.w.apply_settings()
        self.assertEqual(self.cm.global_value(TEMPERATURE), 0.0)
        self.assertEqual(self.cm.config['model_options']['common']['temperature'], 0.0)
        self.assertEqual(list(self.cm.model_overrides), [R32])

    def test_show_model_scoped_values_after_a_switch_shows_the_new_model(self):
        self.switch_model_behind_the_window()
        self.w.show_model_scoped_values()
        self.assertEqual(self.setting(TEMPERATURE).value(), 0.0)
        self.assertFalse(self.w.has_unsaved_changes())

    def test_back_to_all_models_keeps_an_unapplied_edit(self):
        self.setting(TEMPERATURE).set_value(0.7)        # not applied
        self.setting(TEMPERATURE).scope_reset.click()
        self.assertEqual(self.setting(TEMPERATURE).value(), 0.7)
        self.assertEqual(self.cm.model_overrides, {})
        self.assertEqual(self.cm.config['model_options']['common']['temperature'], 0.0)
        self.assertTrue(self.w.has_unsaved_changes())
        self.w.apply_settings()
        self.assertEqual(self.cm.global_value(TEMPERATURE), 0.7)

    def test_back_to_all_models_without_an_edit_shows_the_value_for_all_models(self):
        self.setting(TEMPERATURE).scope_reset.click()
        self.assertEqual(self.setting(TEMPERATURE).value(), 0.0)
        self.assertFalse(self.w.has_unsaved_changes())


class TheAppWiring(TheSettingsWindow):
    """main.WhisperWriterApp's notice and review, over a stand-in for the app: the r3.2 in use
    recommends no prompt, and this file's global prompt 'G' is one the user wrote."""

    def app(self, window):
        import types
        from whispernib import main
        fake = types.SimpleNamespace(settings_window=window)
        for name in ('model_review_rows', 'refresh_model_review', 'open_model_review'):
            setattr(fake, name, types.MethodType(getattr(main.WhisperWriterApp, name), fake))
        return fake

    def test_the_notice_counts_the_rows(self):
        window = mock.Mock()
        self.app(window).refresh_model_review()
        window.set_model_review.assert_called_with(R32, 1)

    def test_no_model_no_notice(self):
        window = mock.Mock()
        with mock.patch.object(self.cm, 'current_model_id', return_value=None):
            self.app(window).refresh_model_review()
        window.set_model_review.assert_called_with(None, 0)

    def test_later_records_nothing_and_the_notice_stays(self):
        window = self.w
        window.set_model_review = mock.Mock()
        with mock.patch.object(ReviewDialog, 'exec', return_value=QDialog.Rejected):
            self.app(window).open_model_review()
        self.assertEqual(self.cm.model_reviews, {})
        window.set_model_review.assert_called_with(R32, 1)

    def test_a_read_only_file_is_refused_without_any_change(self):
        window = self.w
        window.set_model_review = mock.Mock()
        self.cm.read_only = True
        with mock.patch.object(ReviewDialog, 'exec', return_value=QDialog.Accepted) as review, \
                mock.patch('whispernib.ui.widgets.modal.Modal.message') as message:
            self.app(window).open_model_review()
        review.assert_not_called()
        message.assert_called_once()
        self.assertEqual(self.cm.model_reviews, {})
        self.assertEqual(self.cm.model_overrides,
                         {R32: {'model_options': {'common': {'temperature': 0.3}}}})

    def test_apply_with_the_laid_out_row_unticked_declines_it_and_the_notice_goes(self):
        window = self.w
        window.set_model_review = mock.Mock()
        with mock.patch.object(ReviewDialog, 'exec', return_value=QDialog.Accepted):
            self.app(window).open_model_review()
        self.assertEqual(self.cm.model_reviews[R32]['declined'],
                         {'model_options.common.initial_prompt': None})
        self.assertEqual(self.cm.config['model_options']['common']['initial_prompt'], 'G')
        window.set_model_review.assert_called_with(R32, 0)
        with open(self.path, encoding='utf-8') as f:
            self.assertIn('model_reviews', yaml.safe_load(f))


if __name__ == '__main__':
    unittest.main()
