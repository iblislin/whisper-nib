# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#322: 「只看還沒標註的」 on the 「修正」 page. The list holds what has no label (weak evidence is
none); a row that gets one leaves and hands the selection to the next newer (#392); a row being edited
stays; session headers count what is shown; the Win+Q popup has no switch.
#344: a continuous recording is listed whole while one of its segments has no label.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_correction_unlabelled
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from label_writes import workers_done  # noqa: E402
from test_correction_history import APP, Shown, cpn, wav_name  # noqa: E402

from PySide6.QtCore import QPoint, Qt  # noqa: E402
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
        names = [wav_name(i) for i in range(40)]
        return [names.index(panel._entries_wav(row)) for row in range(panel.list.count())
                if panel._entries_wav(row) is not None]

    def choose(self, panel, i):
        panel.list.setCurrentRow(panel._row_of_entry(
            [wav for wav, _ in panel.entries].index(wav_name(i))))

    def chosen(self, panel):
        key = panel._entries_wav(panel.list.currentRow())
        return None if key is None else [wav_name(i) for i in range(40)].index(key)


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

    def test_a_header_counts_the_whole_recording_and_one_all_labelled_is_not_listed(self):
        self.write_index(10)
        self.write_sessions([[2, 3], [6, 7, 8]])
        cpn.record_verified(wav_name(7), '句子7')
        cpn.record_verified(wav_name(2), '句子2')
        cpn.record_verified(wav_name(3), '句子3')
        panel = self.panel(10)
        panel.set_unlabelled_only(True)
        headers = [panel.list.item(row).text() for row in range(panel.list.count())
                   if panel.list.item(row).data(cpn.HEADER_ROLE)]
        self.assertEqual(headers, [cpn.session_header(wav_name(6)[:-4], 3)])
        self.assertEqual(self.keys(panel), [9, 8, 7, 6, 5, 4, 1, 0])
        self.assertEqual(panel.unlabelled_count(), 7)       # the labelled segment is not counted


class ALabelGiven(Filtered):
    def test_the_next_newer_one_is_selected_and_the_keyboard_stays(self):
        panel = self.ten()
        self.choose(panel, 6)
        panel.edit.setFocus()
        panel.edit.setPlainText('改過的')
        panel.submit()
        self.assertEqual(self.keys(panel), [9, 8, 7, 5, 4, 3, 2, 1, 0])
        self.assertEqual(self.chosen(panel), 7)
        self.assertEqual(panel.edit.toPlainText(), '句子7')
        self.assertIs(panel.window().focusWidget(), panel.edit)

    def test_enter_on_the_list_goes_on_from_the_list(self):
        panel = self.ten()
        self.choose(panel, 6)
        panel.list.setFocus()
        QTest.keyClick(panel.list, Qt.Key_Return, Qt.ShiftModifier)
        # a plain Enter is weak evidence only: the row stays
        self.assertIn(6, self.keys(panel))
        panel.label_only()
        self.assertEqual(self.chosen(panel), 7)

    def test_a_plain_enter_on_an_unchanged_row_keeps_it(self):
        panel = self.ten()
        self.choose(panel, 6)
        panel.submit()
        workers_done()
        self.assertEqual(cpn.label_statuses([wav_name(6)]), {wav_name(6): 'weak'})
        self.assertEqual(self.chosen(panel), 6)

    def test_from_the_bottom_to_the_top_and_with_none_left_a_text(self):
        panel = self.ten()
        self.choose(panel, 0)
        for i in range(10):
            self.assertEqual(self.chosen(panel), i)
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
        self.assertEqual(self.chosen(panel), 7)
        self.assertEqual(panel.state.drafts[wav_name(6)], '打到一半')
        panel.state.set_excluded(wav_name(7), True)
        self.assertEqual(self.chosen(panel), 8)

    def test_from_the_top_with_nothing_newer_it_goes_down(self):
        panel = self.ten()
        self.choose(panel, 9)
        for i in range(9, -1, -1):
            self.assertEqual(self.chosen(panel), i)
            panel.label_only()

    def test_from_the_middle_up_first_and_then_what_is_left_below(self):
        panel = self.ten()
        self.choose(panel, 6)
        seen = []
        while not panel.is_empty:
            seen.append(self.chosen(panel))
            panel.label_only()
        self.assertEqual(seen, [6, 7, 8, 9, 5, 4, 3, 2, 1, 0])

    def test_a_dictation_that_comes_in_waits_for_its_turn(self):
        panel = self.ten()
        self.choose(panel, 8)
        self.append(10, '新的')
        panel.state.reload()
        self.assertEqual(self.chosen(panel), 8)
        for expected in (9, 10, 7):
            panel.label_only()
            self.assertEqual(self.chosen(panel), expected)

    def test_alt_down_steps_over_what_is_not_listed(self):
        self.write_index(10)
        self.write_sessions([[3, 4]])
        cpn.record_verified(wav_name(5), '句子5')
        panel = self.panel(10)
        panel.set_unlabelled_only(True)
        self.choose(panel, 6)
        panel.edit.row_step.emit(1)
        self.assertEqual(self.chosen(panel), 4)     # over 5, and over the session's header


class AContinuousRecording(Filtered):
    def session(self, *groups, labelled=(), count=10, length=None):
        self.write_index(count)
        self.write_sessions(list(groups))
        for i in labelled:
            cpn.record_verified(wav_name(i), f'句子{i}')
        panel = self.panel(length or count)
        panel.set_unlabelled_only(True)
        return panel

    @staticmethod
    def headers(panel):
        return [panel.list.item(row).text() for row in range(panel.list.count())
                if panel.list.item(row).data(cpn.HEADER_ROLE)]

    def header(self, first, count):
        return cpn.session_header(wav_name(first)[:-4], count)

    def test_a_labelled_segment_stays_marked_and_the_selection_goes_to_one_that_waits(self):
        panel = self.session([3, 4, 5, 6], labelled=[5])
        self.choose(panel, 4)
        panel.label_only()
        self.assertEqual(self.keys(panel), list(range(9, -1, -1)))
        self.assertEqual(self.headers(panel), [self.header(3, 4)])
        self.assertEqual(self.chosen(panel), 6)                  # not 5, which has its label
        self.assertEqual(panel.edit.toPlainText(), '句子6')
        row = panel._row_of_entry([wav for wav, _ in panel.entries].index(wav_name(4)))
        workers_done()
        self.assertEqual(panel._row_specs[row][3], 'accept')     # the mark
        self.assertEqual(panel.unlabelled_count(), 8)

    def order(self, panel, first):
        """The entries in the order in which they get their label, from `first` on."""
        self.choose(panel, first)
        seen = []
        while not panel.is_empty:
            seen.append(self.chosen(panel))
            panel.label_only()
        return seen

    def test_it_is_heard_as_it_was_said_and_left_upwards(self):
        # #392: after sentence 3 of 5 it went down, over 2 and 1, to another recording
        panel = self.session([1, 2], [3, 4, 5], labelled=[4])
        self.assertEqual(self.order(panel, 0), [0, 1, 2, 3, 5, 6, 7, 8, 9])

    def test_one_that_is_entered_from_above_begins_at_its_first_sentence(self):
        panel = self.session([1, 2], [3, 4, 5, 6], labelled=[3, 7])
        self.assertEqual(self.order(panel, 8), [8, 9, 4, 5, 6, 1, 2, 0])

    def test_from_its_top_down_when_nothing_newer_is_left(self):
        panel = self.session([7, 8, 9])
        self.assertEqual(self.order(panel, 9), list(range(9, -1, -1)))

    def test_the_last_label_takes_all_rows_and_the_header_and_the_place_holds(self):
        panel = self.session(list(range(20, 30)), labelled=range(21, 30), count=40)
        panel.resize(600, 500)
        APP.processEvents()
        bar = panel.list.verticalScrollBar()
        self.choose(panel, 20)
        # the recording's header and first segments are above the view, its end is in it
        bar.setValue(panel._row_of_entry(
            [wav for wav, _ in panel.entries].index(wav_name(22))))
        panel.label_only()
        self.assertEqual(self.headers(panel), [])
        self.assertEqual(panel.list.count(), 30)
        self.assertEqual(self.chosen(panel), 30)
        # that one was above the view: it is in sight now, with the one after it, and no more
        top = panel.list.itemAt(QPoint(panel.list.viewport().width() // 2, panel.row_px() // 2))
        self.assertEqual(panel._entries_wav(panel.list.row(top)), wav_name(31))

    def test_the_place_holds_when_the_recording_leaves_around_the_top_of_the_view(self):
        panel = self.session(list(range(20, 30)), labelled=range(21, 30), count=40)
        panel.resize(600, 500)
        APP.processEvents()
        bar = panel.list.verticalScrollBar()
        self.choose(panel, 0)                   # far from the view: only the place holds it
        bar.setValue(panel._row_of_entry(
            [wav for wav, _ in panel.entries].index(wav_name(22))))
        cpn.record_verified(wav_name(20), '句子20')
        panel.state.set_label(wav_name(20), 'accept', '句子20')
        self.assertEqual(self.chosen(panel), 0)
        top = panel.list.itemAt(QPoint(panel.list.viewport().width() // 2, panel.row_px() // 2))
        self.assertEqual(panel._entries_wav(panel.list.row(top)), wav_name(19))

    def test_a_label_taken_away_brings_the_recording_back(self):
        panel = self.session([3, 4], labelled=[3])
        self.choose(panel, 4)
        panel.state.set_no_speech(wav_name(4), '句子4', True)
        self.assertEqual(self.headers(panel), [])
        panel.state.set_no_speech(wav_name(4), '句子4', False)
        workers_done()
        self.assertEqual(self.headers(panel), [self.header(3, 2)])
        self.assertEqual(self.keys(panel), list(range(9, -1, -1)))
        self.assertEqual(self.chosen(panel), 5)                  # the selection does not jump back

    def test_a_labelled_segment_that_the_user_selects_stays_selected(self):
        panel = self.session([3, 4, 5], labelled=[4])
        self.choose(panel, 4)
        self.append(10, '新的')
        panel.state.reload()
        cpn.record_verified(wav_name(8), '句子8')
        panel.state.set_label(wav_name(8), 'accept', '句子8')
        self.assertEqual(self.chosen(panel), 4)
        for step, expected in ((1, 3), (-1, 4), (-1, 5), (-1, 6)):
            panel.edit.row_step.emit(step)
            self.assertEqual(self.chosen(panel), expected)

    def test_a_deletion_inside_a_recording_goes_to_one_that_waits(self):
        panel = self.session([3, 4, 5, 6], labelled=[4])
        self.choose(panel, 3)
        panel.ask_delete = lambda: True
        panel.delete_record(wav_name(3))
        self.assertEqual(self.headers(panel), [self.header(3, 3)])
        self.assertEqual(self.chosen(panel), 5)                  # not 4, which has its label

    @contextlib.contextmanager
    def held(self, held_name):
        """Another program has this file open: neither removed nor replaced (#354)."""
        def guard(real):
            def call(path, *args, **kwargs):
                if os.path.basename(args[0] if args else path) == held_name:
                    raise PermissionError(13, 'in use', path)
                return real(path, *args, **kwargs)
            return call
        with mock.patch.object(os, 'remove', guard(os.remove)), \
                mock.patch.object(os, 'replace', guard(os.replace)):
            yield

    def fails_while_held(self, name):
        """The row and what was typed for it stay, and the next deletion takes both (#354)."""
        panel = self.ten()
        with open(os.path.join(self.tmp, 'corrections.jsonl.bak-1'), 'w', encoding='utf-8') as f:
            f.write('{"wav": "%s", "corrected": "x", "action": "skip"}\n' % wav_name(5))
        self.choose(panel, 5)
        panel.edit.setPlainText('打到一半')
        panel.ask_delete = lambda: True
        with self.held(name), mock.patch.object(cpn.error_log, 'report') as report:
            self.assertFalse(panel.delete_record(wav_name(5)))
        report.assert_called_once()
        self.assertIn(5, self.keys(panel), 'the notice says that it is still in the list')
        self.assertEqual(panel.state.drafts.get(wav_name(5)), '打到一半')
        self.assertEqual((self.chosen(panel), panel.edit.toPlainText()), (5, '打到一半'))
        self.assertFalse(cpn.training_exclusion.is_excluded(self.tmp, wav_name(5)))
        self.assertTrue(panel.delete_record(wav_name(5)))
        self.assertNotIn(5, self.keys(panel))
        self.assertNotIn(wav_name(5), panel.state.drafts)
        self.assertTrue(cpn.training_exclusion.is_excluded(self.tmp, wav_name(5)))

    def test_a_deletion_that_fails_at_the_sound(self):
        self.fails_while_held(wav_name(5))

    def test_a_deletion_that_fails_at_a_backup(self):
        self.fails_while_held('corrections.jsonl.bak-1')

    def test_a_deletion_that_fails_at_the_index(self):
        self.fails_while_held('index.tsv')

    def test_one_that_the_user_had_excluded_stays_excluded_when_a_deletion_fails(self):
        self.write_index(10)
        panel = self.panel(10)
        panel.state.set_excluded(wav_name(5), True)
        panel.ask_delete = lambda: True
        for name in (wav_name(5), 'index.tsv'):
            with self.subTest(name), self.held(name), mock.patch.object(cpn.error_log, 'report'):
                self.assertFalse(panel.delete_record(wav_name(5)))
                self.assertTrue(cpn.training_exclusion.is_excluded(self.tmp, wav_name(5)))
                self.assertIn(5, self.keys(panel))

    def test_a_recording_that_gets_a_segment_comes_back_whole(self):
        panel = self.session([8, 9], labelled=[8, 9], length=20)
        self.assertEqual(self.headers(panel), [])
        self.append(10, '新的')
        self.write_sessions([[8, 9, 10]])
        panel.state.reload()
        self.assertEqual(self.headers(panel), [self.header(8, 3)])
        self.assertEqual(self.keys(panel), list(range(10, -1, -1)))

    def test_two_runs_of_one_recording_are_both_whole(self):
        panel = self.session([2, 3, 6, 7], labelled=[2, 3, 6])
        self.assertEqual(self.headers(panel), [self.header(2, 2), self.header(2, 2)])

    def test_unsent_texts_are_kept_when_the_recording_leaves(self):
        panel = self.session([3, 4, 5], labelled=[3, 4])
        self.choose(panel, 4)
        panel.edit.setPlainText('沒送出的四')
        self.choose(panel, 3)
        panel.edit.setPlainText('沒送出的三')
        cpn.record_verified(wav_name(5), '句子5')         # labelled in the other view
        panel.state.set_label(wav_name(5), 'accept', '句子5')
        # the row being typed in stays, alone; the other draft waits
        self.assertEqual(self.headers(panel), [self.header(3, 1)])
        self.assertEqual(self.chosen(panel), 3)
        self.assertEqual(panel.edit.toPlainText(), '沒送出的三')
        panel.set_unlabelled_only(False)
        self.choose(panel, 4)
        self.assertEqual(panel.edit.toPlainText(), '沒送出的四')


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
        self.assertEqual(self.chosen(panel), 7)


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
    def test_a_label_in_a_recording_among_5000_makes_no_row_new(self):
        self.write_index(5000)
        self.write_sessions([[n, n + 1, n + 2] for n in range(0, 4998, 3)])
        panel = self.panel(5000)
        panel.set_unlabelled_only(True)
        rows = panel.list.count()
        self.choose(panel, 2)               # a segment in the middle of the list
        self.assertEqual(self.made_new(panel, panel.label_only), 0)      # its mark comes later, in place
        self.assertEqual(panel.list.count(), rows)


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
