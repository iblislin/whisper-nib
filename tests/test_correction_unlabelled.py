# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#322: 「只看還沒標註的」 on the 「修正」 page. The list holds what has no label (weak evidence is
none); a row that gets one leaves and hands the selection to the next older; a row being edited
stays; session headers count what is shown; the Win+Q popup has no switch.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_correction_unlabelled
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from test_correction_history import APP, Shown, cpn, wav_name  # noqa: E402

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

from whisperwriter.ui.app_window import CorrectionPage  # noqa: E402


class Filtered(Shown):
    def ten(self, **options):
        """Ten entries, 9 the newest, and a panel that shows only the unlabelled."""
        self.write_index(10, **options)
        panel = self.panel(10)
        panel.set_unlabelled_only(True)
        return panel

    @staticmethod
    def keys(panel):
        """The entry numbers listed, from the top."""
        names = [wav_name(i) for i in range(20)]
        return [names.index(panel._entries_wav(row)) for row in range(panel.list.count())
                if panel._entries_wav(row) is not None]

    def choose(self, panel, i):
        panel.list.setCurrentRow(panel._row_of_entry(
            [wav for wav, _ in panel.entries].index(wav_name(i))))

    def chosen(self, panel):
        key = panel._entries_wav(panel.list.currentRow())
        return None if key is None else [wav_name(i) for i in range(20)].index(key)


class WhatIsListed(Filtered):
    def test_the_four_labels_leave_and_weak_evidence_stays(self):
        self.write_index(10)
        cpn.record_edit(wav_name(1), '句子1', '改1')
        cpn.record_verified(wav_name(2), '句子2')
        cpn.record_silence(wav_name(3), '句子3')
        cpn.training_exclusion.set_excluded(self.tmp, wav_name(4), True)
        cpn.record_weak(wav_name(5), '句子5')
        panel = self.panel(10)
        self.assertEqual(self.keys(panel), list(range(9, -1, -1)))      # control: off
        panel.set_unlabelled_only(True)
        self.assertEqual(self.keys(panel), [9, 8, 7, 6, 5, 0])
        self.assertEqual(panel.unlabelled_count(), 6)
        panel.set_unlabelled_only(False)
        self.assertEqual(self.keys(panel), list(range(9, -1, -1)))

    def test_a_header_counts_the_rows_that_are_shown_and_goes_with_the_last(self):
        self.write_index(10)
        self.write_sessions([[2, 3], [6, 7, 8]])
        cpn.record_verified(wav_name(7), '句子7')
        cpn.record_verified(wav_name(2), '句子2')
        cpn.record_verified(wav_name(3), '句子3')
        panel = self.panel(10)
        panel.set_unlabelled_only(True)
        headers = [panel.list.item(row).text() for row in range(panel.list.count())
                   if panel.list.item(row).data(cpn.HEADER_ROLE)]
        self.assertEqual(headers, [cpn.session_header(wav_name(6)[:-4], 2)])


class ALabelGiven(Filtered):
    def test_the_next_older_one_is_selected_and_the_keyboard_stays(self):
        panel = self.ten()
        self.choose(panel, 6)
        panel.edit.setFocus()
        panel.edit.setPlainText('改過的')
        panel.submit()
        self.assertEqual(self.keys(panel), [9, 8, 7, 5, 4, 3, 2, 1, 0])
        self.assertEqual(self.chosen(panel), 5)
        self.assertEqual(panel.edit.toPlainText(), '句子5')
        self.assertIs(panel.window().focusWidget(), panel.edit)

    def test_enter_on_the_list_goes_on_from_the_list(self):
        panel = self.ten()
        self.choose(panel, 6)
        panel.list.setFocus()
        QTest.keyClick(panel.list, Qt.Key_Return, Qt.ShiftModifier)
        # a plain Enter is weak evidence only: the row stays
        self.assertIn(6, self.keys(panel))
        panel.label_only()
        self.assertEqual(self.chosen(panel), 5)

    def test_a_plain_enter_on_an_unchanged_row_keeps_it(self):
        panel = self.ten()
        self.choose(panel, 6)
        panel.submit()
        self.assertEqual(cpn.label_statuses([wav_name(6)]), {wav_name(6): 'weak'})
        self.assertEqual(self.chosen(panel), 6)

    def test_at_the_end_the_one_above_and_with_none_left_a_text(self):
        panel = self.ten()
        self.choose(panel, 0)
        panel.label_only()
        self.assertEqual(self.chosen(panel), 1)
        for i in range(1, 10):
            self.choose(panel, i)
            panel.label_only()
        self.assertTrue(panel.is_empty)
        self.assertTrue(panel.empty_label.isVisible())
        self.assertFalse(panel.list.isVisible())
        self.assertFalse(panel.edit.isVisible())
        self.assertEqual(panel.unlabelled_count(), 0)
        self.assertIsNone(panel._shown_wav)
        self.assertEqual(panel.empty_label.text(),
                         cpn.translate('correction_popup', 'everything here has a label'))
        self.append(10, '新的')
        panel.state.reload()
        self.assertEqual((self.keys(panel), self.chosen(panel)), ([10], 10))
        self.assertEqual(panel.edit.toPlainText(), '新的')

    def test_the_menus_no_speech_and_exclude_count_too(self):
        panel = self.ten()
        self.choose(panel, 6)
        panel.edit.setPlainText('打到一半')       # the menu says what the row is: the draft waits
        panel.state.set_no_speech(wav_name(6), '句子6', True)
        self.assertEqual(self.chosen(panel), 5)
        self.assertEqual(panel.state.drafts[wav_name(6)], '打到一半')
        panel.state.set_excluded(wav_name(5), True)
        self.assertEqual(self.chosen(panel), 4)

    def test_alt_down_steps_over_what_is_not_listed(self):
        self.write_index(10)
        self.write_sessions([[3, 4]])
        cpn.record_verified(wav_name(5), '句子5')
        panel = self.panel(10)
        panel.set_unlabelled_only(True)
        self.choose(panel, 6)
        panel.edit.row_step.emit(1)
        self.assertEqual(self.chosen(panel), 4)     # over 5, and over the session's header


class TheRowBeingEdited(Filtered):
    def test_it_stays_when_a_dictation_arrives_and_another_row_is_labelled_elsewhere(self):
        panel = self.ten()
        self.choose(panel, 6)
        panel.edit.setPlainText('打到一半')
        self.append(10, '新的')
        panel.state.reload()
        cpn.record_verified(wav_name(3), '句子3')
        panel.state.set_label(wav_name(3), 'accept', '句子3')
        self.assertEqual(self.chosen(panel), 6)
        self.assertEqual(panel.edit.toPlainText(), '打到一半')

    def test_an_already_labelled_row_being_edited_stays_when_the_switch_goes_on(self):
        self.write_index(10)
        cpn.record_verified(wav_name(6), '句子6')
        panel = self.panel(10)
        panel.state.reload()
        self.choose(panel, 6)
        panel.edit.setPlainText('又改了')
        panel.set_unlabelled_only(True)
        self.assertEqual(self.chosen(panel), 6)
        self.assertEqual(panel.edit.toPlainText(), '又改了')
        self.append(10, '新的')
        panel.state.reload()
        self.assertEqual(self.chosen(panel), 6)
        self.assertEqual(panel.unlabelled_count(), 9)       # it is shown, and not counted (10 listed)

    def test_a_labelled_row_with_nothing_typed_hands_on_when_the_switch_goes_on(self):
        self.write_index(10)
        cpn.record_verified(wav_name(6), '句子6')
        panel = self.panel(10)
        self.choose(panel, 6)
        panel.set_unlabelled_only(True)
        self.assertEqual(self.chosen(panel), 5)


class TheSwitchOnThePage(Shown):
    def page(self):
        self.write_index(10)
        self.configure(10)
        state = cpn.CorrectionState()
        page = CorrectionPage(state)
        self.addCleanup(page.deleteLater)
        self.addCleanup(page.close)
        page.resize(900, 800)
        page.show()
        return page

    def test_it_is_off_at_the_start_and_counts_what_is_left(self):
        page = self.page()
        self.assertFalse(page.unlabelled_toggle.isChecked())
        self.assertIn('10', page.unlabelled_count.text())
        page.panel.label_only()
        self.assertIn('9', page.unlabelled_count.text())
        self.assertEqual(page.panel.list.count(), 10)
        page.unlabelled_toggle.click()
        self.assertEqual(page.panel.list.count(), 9)

    def test_the_line_is_between_the_bar_of_shares_and_the_list(self):
        page = self.page()
        stats = page.label_stats.geometry()
        toggle, count = page.unlabelled_toggle.geometry(), page.unlabelled_count.geometry()
        self.assertGreaterEqual(toggle.top(), stats.bottom())
        self.assertLessEqual(toggle.bottom(), page.panel.geometry().top() + 4)
        self.assertLess(toggle.right(), count.left())
        self.assertGreaterEqual(count.right(), stats.right() - 2)

    def test_the_popup_has_no_switch_and_lists_everything(self):
        from whisperwriter.ui.correction_popup import CorrectionPopup
        from whisperwriter.ui.widgets.toggle import Toggle
        page = self.page()
        popup = CorrectionPopup(state=page.panel.state)
        self.addCleanup(popup.deleteLater)
        page.unlabelled_toggle.click()
        page.panel.label_only()
        popup.panel.show_history()
        self.assertEqual(popup.panel.list.count(), 10)
        self.assertEqual(popup.findChildren(Toggle), [])


class ALongHistory(Filtered):
    def test_a_label_given_among_5000_touches_one_row(self):
        self.write_index(5000)
        for i in range(0, 5000, 2):
            cpn.record_verified(wav_name(i), f'句子{i}')
        panel = self.panel(5000)
        panel.set_unlabelled_only(True)
        self.assertEqual(panel.list.count(), 2500)
        self.assertEqual(self.made_new(panel, panel.label_only), 0)
        self.assertEqual(panel.list.count(), 2499)


if __name__ == '__main__':
    unittest.main()
