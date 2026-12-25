# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The 診斷 page's 「最近的錯誤」 (0.3.0 #69): the last 50 failures as a Fomantic table (time,
category, one plain line), each expandable in place to its advice and full traceback and
copyable; cleared on request; and, in dev mode only, the menu that arms a simulated failure.

The helper that logs a failure is called `blow`, never `fail`: unittest's own assertions call
`self.fail`, and a helper of that name turned every list comparison into a silent pass.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_recent_errors
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import error_log, simulate  # noqa: E402
from whisperwriter.ui import app_window, error_list, recent_errors  # noqa: E402
from test_theme import themed  # noqa: E402
from test_window_lifecycle import patched_config  # noqa: E402

OOM = 'CUDA failed with error out of memory'
ORDINAL = 'parallel_for failed: cudaErrorInvalidDevice: invalid device ordinal'


def raised(error):
    try:
        raise error
    except Exception as caught:
        return caught


class Base(unittest.TestCase):
    def setUp(self):
        themed(self)
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.times = iter(f'2026-12-11T10:00:{n:02d}' for n in range(60))
        self.log = error_log.ErrorLog(os.path.join(self.dir.name, 'errors.json'),
                                      wall=lambda: next(self.times))
        self.addCleanup(simulate.disarm)

    def block(self, dev_mode=False):
        block = recent_errors.RecentErrorsBlock(log=self.log, dev_mode=dev_mode)
        self.addCleanup(block.deleteLater)
        self.addCleanup(block.hide)
        block.refresh()
        return block

    def blow(self, error, **kwargs):
        """Log a failure; returns its entry."""
        return self.log.report(raised(error), **kwargs)


def cell(block, row, role):
    return block.model.index(row).data(role)


def detail_text(block, row):
    """All the words of an open row's detail, as the row paints them."""
    return ' '.join(part for part in cell(block, row, error_list.DETAIL_ROLE) or ())


class Listing(Base):
    def test_a_log_with_nothing_in_it_says_so_and_has_no_table_rows(self):
        block = self.block()
        self.assertEqual(block.row_count(), 0)
        self.assertEqual(block.empty_label.text(), '沒有錯誤紀錄')
        self.assertFalse(block.empty_label.isHidden())
        self.assertEqual(block.title_label.text(), '最近的錯誤')
        self.assertTrue(block.table.isHidden())

    def test_a_row_is_the_time_the_category_and_one_plain_line(self):
        self.blow(RuntimeError(ORDINAL))
        block = self.block()
        self.assertEqual(block.row_count(), 1)
        self.assertEqual(cell(block, 0, error_list.TIME_ROLE), '2026-12-11 10:00:00')
        self.assertEqual(cell(block, 0, error_list.CATEGORY_ROLE), 'GPU')
        self.assertIn('GPU 無法使用', cell(block, 0, error_list.SUMMARY_ROLE))
        self.assertTrue(block.empty_label.isHidden())
        self.assertFalse(block.table.isHidden())

    def test_the_header_names_the_columns(self):
        block = self.block()
        self.assertEqual(block.header_titles(), ['時間', '類別', '發生了什麼', ''])

    def test_the_newest_is_on_top(self):
        self.blow(RuntimeError('first'))
        self.blow(RuntimeError(OOM))
        block = self.block()
        self.assertEqual(cell(block, 0, error_list.CATEGORY_ROLE), 'GPU')
        self.assertEqual(cell(block, 1, error_list.CATEGORY_ROLE), '轉寫')

    def test_it_lists_what_survived_a_restart(self):
        self.blow(RuntimeError(OOM))
        reopened = error_log.ErrorLog(self.log.path)
        block = recent_errors.RecentErrorsBlock(log=reopened, dev_mode=False)
        self.addCleanup(block.deleteLater)
        block.refresh()
        self.assertEqual(block.row_count(), 1)

    def test_fifty_at_most(self):
        for number in range(error_log.LIMIT + 5):
            self.blow(RuntimeError(f'failure {number}'))
        self.assertEqual(self.block().row_count(), 50)

    def test_a_cpu_retry_is_marked_as_one(self):
        self.blow(RuntimeError(OOM), fallback='cpu')
        block = self.block()
        self.assertIn('已改用 CPU', cell(block, 0, error_list.SUMMARY_ROLE))

    def test_a_new_report_shows_after_a_refresh(self):
        block = self.block()
        self.blow(RuntimeError(OOM))
        block.refresh()
        self.assertEqual(block.row_count(), 1)
        self.assertFalse(block.table.isHidden())

    def test_a_new_report_is_one_inserted_row_not_a_rebuild(self):
        """#110: a failure that arrives is a row inserted on top; the others are left alone."""
        for number in range(3):
            self.blow(RuntimeError(f'failure {number}'))
        block = self.block()
        seen = []
        block.model.rowsInserted.connect(lambda _p, a, b: seen.append(('inserted', a, b)))
        block.model.modelReset.connect(lambda: seen.append(('reset',)))
        self.blow(RuntimeError(OOM))
        block.refresh()
        self.assertEqual(seen, [('inserted', 0, 0)])
        self.assertEqual(block.row_count(), 4)

    def test_a_refresh_of_the_same_list_builds_nothing(self):
        """#88: showing the page again re-reads the list; with nothing changed, the model and the
        view are not touched (a full list's 50 rows took half a second on every visit)."""
        for number in range(3):
            self.blow(RuntimeError(f'failure {number}'))
        block = self.block()
        with mock.patch.object(block.view, '_relayout', wraps=block.view._relayout) as relayout:
            block.refresh()
            block.refresh()
            self.assertEqual(relayout.call_count, 0)
            self.blow(RuntimeError(OOM))        # control: a changed list is laid out again
            block.refresh()
            self.assertGreater(relayout.call_count, 0)
        self.assertEqual(block.row_count(), 4)

    def test_an_emptied_list_is_shown_as_empty(self):
        self.blow(RuntimeError(OOM))
        block = self.block()
        self.log.clear()
        block.refresh()
        self.assertEqual(block.row_count(), 0)
        self.assertFalse(block.empty_label.isHidden())

    def test_a_row_says_its_whole_line_as_its_tooltip_and_to_a_screen_reader(self):
        from PySide6.QtCore import Qt
        self.blow(RuntimeError(OOM), fallback='cpu')
        block = self.block()
        summary = cell(block, 0, error_list.SUMMARY_ROLE)
        self.assertEqual(cell(block, 0, Qt.ToolTipRole), summary)
        spoken = cell(block, 0, Qt.AccessibleTextRole)
        for part in ('2026-12-11 10:00:00', 'GPU', summary):
            self.assertIn(part, spoken)


class Expanding(Base):
    def setUp(self):
        super().setUp()
        self.blow(RuntimeError(ORDINAL), stage='transcribe')
        self.block_ = self.block()

    def test_a_row_expands_in_place_to_its_advice_and_traceback(self):
        block = self.block_
        self.assertIsNone(cell(block, 0, error_list.DETAIL_ROLE))
        block.toggle_details(0)
        text = detail_text(block, 0)
        self.assertIn('請重新開機', text)
        self.assertIn('Traceback (most recent call last)', text)
        self.assertIn('invalid device ordinal', text)

    def test_the_button_says_what_it_will_do(self):
        block = self.block_
        delegate = block.view.delegate()
        index = block.model.index(0)
        self.assertEqual(delegate.button_text(index, 'details'), '詳細')
        self.assertEqual(delegate.button_text(index, 'copy'), '複製')
        block.toggle_details(0)
        self.assertEqual(delegate.button_text(index, 'details'), '收合')

    def test_it_collapses_again(self):
        block = self.block_
        block.toggle_details(0)
        block.toggle_details(0)
        self.assertIsNone(cell(block, 0, error_list.DETAIL_ROLE))

    def test_an_expanded_row_stays_expanded_across_a_refresh(self):
        block = self.block_
        block.toggle_details(0)
        self.blow(RuntimeError('another'))          # a newer failure pushes it down a row
        block.refresh()
        self.assertEqual(block.row_count(), 2)
        self.assertIsNone(cell(block, 0, error_list.DETAIL_ROLE))
        self.assertIsNotNone(cell(block, 1, error_list.DETAIL_ROLE))

    def test_failures_that_look_alike_expand_one_at_a_time(self):
        # the same second, the same failure: the rows of a retry storm
        self.log = error_log.ErrorLog(os.path.join(self.dir.name, 'same.json'),
                                      wall=lambda: '2026-12-11T11:00:00')
        for _ in range(3):
            self.blow(RuntimeError(OOM))
        block = self.block()
        block.toggle_details(1)
        self.assertEqual([cell(block, i, error_list.DETAIL_ROLE) is not None for i in range(3)],
                         [False, True, False])

    def test_an_expanded_row_stays_expanded_when_a_look_alike_arrives_on_top(self):
        self.log = error_log.ErrorLog(os.path.join(self.dir.name, 'same.json'),
                                      wall=lambda: '2026-12-11T11:00:00')
        for _ in range(2):
            self.blow(RuntimeError(OOM))
        block = self.block()
        block.toggle_details(1)
        self.blow(RuntimeError(OOM))
        block.refresh()
        self.assertEqual([cell(block, i, error_list.DETAIL_ROLE) is not None for i in range(3)],
                         [False, False, True])

    def test_clearing_forgets_which_rows_were_open(self):
        # the same second and the same failure again after the clear: the same key
        self.log = error_log.ErrorLog(os.path.join(self.dir.name, 'same.json'),
                                      wall=lambda: '2026-12-11T11:00:00')
        self.blow(RuntimeError(OOM))
        block = self.block()
        block.toggle_details(0)
        block.clear()
        self.blow(RuntimeError(OOM))
        block.refresh()
        self.assertEqual(block.row_count(), 1)
        self.assertIsNone(cell(block, 0, error_list.DETAIL_ROLE))

    def test_the_detail_notes_a_retry_on_the_cpu(self):
        self.blow(RuntimeError(OOM), fallback='cpu')
        block = self.block_
        block.refresh()
        block.toggle_details(0)
        self.assertIn('改用 CPU 重試並完成', detail_text(block, 0))

    def test_the_detail_has_the_exception_line_and_the_traceback_apart(self):
        block = self.block_
        block.toggle_details(0)
        advice, note, error, trace = cell(block, 0, error_list.DETAIL_ROLE)
        self.assertEqual(note, '')
        self.assertTrue(error.startswith('RuntimeError: '))
        self.assertTrue(trace.startswith('Traceback (most recent call last)'))


class Copying(Base):
    def test_copy_puts_the_whole_entry_on_the_clipboard(self):
        self.blow(RuntimeError(ORDINAL))
        block = self.block()
        QApplication.clipboard().clear()
        block.copy_entry(0)
        text = QApplication.clipboard().text()
        for expected in ('2026-12-11 10:00:00', 'RuntimeError', ORDINAL, 'Traceback',
                         'GPU 無法使用'):
            self.assertIn(expected, text)

    def test_the_copied_text_is_plain_text_a_person_can_paste_into_a_report(self):
        entry = self.blow(RuntimeError(ORDINAL))
        text = recent_errors.entry_text(entry)
        self.assertTrue(text.startswith('2026-12-11 10:00:00'))
        self.assertTrue(text.rstrip().endswith(ORDINAL))


class Clearing(Base):
    def test_clear_empties_the_list_and_the_file(self):
        self.blow(RuntimeError(OOM))
        block = self.block()
        self.assertEqual(block.clear_button.kind, 'red')
        block.clear_button.click()
        self.assertEqual(block.row_count(), 0)
        self.assertFalse(block.empty_label.isHidden())
        self.assertEqual(error_log.ErrorLog(self.log.path).entries(), [])

    def test_clear_is_disabled_when_there_is_nothing_to_clear(self):
        block = self.block()
        self.assertFalse(block.clear_button.isEnabled())
        self.blow(RuntimeError(OOM))
        block.refresh()
        self.assertTrue(block.clear_button.isEnabled())


class DevMenu(Base):
    def test_it_is_not_there_unless_the_switch_was_given(self):
        block = self.block(dev_mode=False)
        self.assertIsNone(block.trigger_button)

    def test_in_dev_mode_it_offers_the_five_kinds(self):
        block = self.block(dev_mode=True)
        self.assertIsNotNone(block.trigger_button)
        self.assertEqual(block.trigger_button.text(), '觸發測試錯誤')
        self.assertEqual([a.data() for a in block.trigger_actions()], list(simulate.KINDS))

    def test_choosing_one_arms_it_and_says_what_will_happen(self):
        block = self.block(dev_mode=True)
        asked = []
        block.simulateRequested.connect(asked.append)
        block.trigger_actions()[0].trigger()
        self.assertEqual(simulate.armed(), ['cuda-oom'])
        self.assertEqual(asked, ['cuda-oom'])
        self.assertIn('下一次', block.armed_label.text())
        self.assertFalse(block.armed_label.isHidden())

    def test_every_kind_has_a_menu_text_and_a_note(self):
        for kind in simulate.KINDS:
            self.assertTrue(recent_errors.kind_title(kind))
            self.assertTrue(recent_errors.kind_note(kind))


class OnThePage(Base):
    def setUp(self):
        super().setUp()
        patched_config(self)

    def test_the_diagnostics_page_holds_it_and_refreshes_it_with_itself(self):
        self.blow(RuntimeError(OOM))
        page = app_window.DiagnosticsPage(error_log_source=lambda: self.log, dev_mode=False)
        self.addCleanup(page.deleteLater)
        page.refresh()
        self.assertEqual(page.errors.row_count(), 1)
        self.blow(RuntimeError(ORDINAL))
        page.refresh()
        self.assertEqual(page.errors.row_count(), 2)

    def test_it_is_the_first_block_of_the_page(self):
        page = app_window.DiagnosticsPage(error_log_source=lambda: self.log, dev_mode=False)
        self.addCleanup(page.deleteLater)
        layout = page.layout()
        widgets = [layout.itemAt(i).widget() for i in range(layout.count())]
        self.assertLess(widgets.index(page.errors), widgets.index(page.body))

    def test_the_page_forwards_a_simulation_request(self):
        page = app_window.DiagnosticsPage(error_log_source=lambda: self.log, dev_mode=True)
        self.addCleanup(page.deleteLater)
        asked = []
        page.simulateRequested.connect(asked.append)
        page.errors.trigger_actions()[3].trigger()
        self.assertEqual(asked, ['paste'])


if __name__ == '__main__':
    unittest.main()
