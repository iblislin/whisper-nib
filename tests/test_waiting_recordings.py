# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A recording without a text in the correction view (#296): its row, the message in the place of the two text
boxes, and the button, on the page and in the Win+Q window. Recordings and texts are made up.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_waiting_recordings
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import subprocess
import tempfile
import unittest
from unittest import mock

from label_writes import workers_done  # noqa: E402
from test_correction_panel import APP, REPO, Case, cpn, write_wav, zh_tw_module  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from whisperwriter import late_transcription  # noqa: E402
from whisperwriter.ui import waiting_note  # noqa: E402

zh_tw_module(globals())


class Waiting(Case):
    def setUp(self):
        super().setUp()
        self.times = [wav for wav, _text in cpn.read_recent()]      # newest first
        self.wav = self.name_between(self.times[3], self.times[2])
        self.asked = []
        self.state.transcriber = lambda wav: self.asked.append(wav) or self.starts
        self.starts = True

    def name_between(self, older, newer):
        """A recording of the time between two of the list, with its sound."""
        name = f'{older[:15]}-{int(older[16:19]) + 1:03d}.wav'
        self.assertTrue(older < name < newer)
        return self.recording(name)

    def recording(self, name):
        write_wav(os.path.join(self.tmp, name))
        return name

    def show(self, waiting=None):
        self.open_both()
        self.state.update_waiting({self.wav: {}} if waiting is None else waiting)
        APP.processEvents()

    def row_of(self, view, wav):
        return next(row for row in range(view.list.count()) if view._entries_wav(row) == wav)

    def select(self, wav, *views):
        for view in views or (self.panel, self.popup.panel):
            view.list.setCurrentRow(self.row_of(view, wav))
        workers_done()


class TheRow(Waiting):
    def test_it_stands_at_its_time_in_both_views(self):
        self.show()
        for view in (self.panel, self.popup.panel):
            keys = [view._entries_wav(row) for row in range(view.list.count())]
            self.assertEqual(keys, self.times[:3] + [self.wav] + self.times[3:])
            item = view.list.item(3)
            self.assertEqual(item.text(), f'{self.wav[9:11]}:{self.wav[11:13]}  還沒轉寫完')
            self.assertEqual(item.data(Qt.UserRole), cpn.WAITING_STATUS)
            self.assertFalse(item.icon().isNull())

    def test_older_and_newer_than_everything(self):
        old, new = self.recording('20200101-000000-000.wav'), self.recording('29991231-235959-999.wav')
        with mock.patch.object(cpn, 'history_length', return_value=2):
            self.show({old: {}, new: {}})
        self.assertEqual([wav for wav, _text in self.state.entries], [new] + self.times[:2] + [old])

    def test_it_joins_the_continuous_recording_it_is_a_part_of(self):
        with open(os.path.join(self.tmp, cpn.SESSIONS_FILE), 'w', encoding='utf-8') as f:
            f.write(f'{self.times[3]}\t{self.times[3][:-4]}\t1\t\n')
        self.show({self.wav: {'session': self.times[3][:-4], 'number': 2}})
        headers = [row for row in self.state.layout() if row[0] == 'header']
        self.assertEqual(headers, [('header', self.times[3][:-4], 2)])
        # one text and one without: nothing is sent as a whole
        self.assertFalse(self.state.is_segment(self.times[3]))
        self.assertFalse(self.state.is_segment(self.wav))

    def test_a_reload_looks_for_no_file_of_it(self):
        self.show()
        with mock.patch.object(os, 'listdir', side_effect=AssertionError), \
                mock.patch.object(os.path, 'exists', side_effect=AssertionError):
            self.state.reload()
        self.assertIn(self.wav, dict(self.state.entries))

    def test_one_that_has_its_line_by_now_is_a_dictation(self):
        self.show({self.times[1]: {}})
        self.assertEqual([wav for wav, _text in self.state.entries], self.times)
        self.assertNotEqual(self.state.statuses.get(self.times[1]), cpn.WAITING_STATUS)

    def test_it_counts_as_unlabelled(self):
        self.open_both()
        before = self.panel.unlabelled_count()
        self.state.update_waiting({self.wav: {}})
        self.assertEqual(self.panel.unlabelled_count(), before + 1)
        self.panel.set_unlabelled_only(True)
        self.assertEqual(self.panel.list.item(self.row_of(self.panel, self.wav)).data(Qt.UserRole),
                         cpn.WAITING_STATUS)


class TheMessage(Waiting):
    def test_it_takes_the_place_of_the_two_boxes_and_gives_it_back(self):
        self.show()
        size = self.panel.size()
        for view in (self.panel, self.popup.panel):
            self.select(self.times[0], view)
            above, below = view.committed.geometry(), view.edit.geometry()
            others = view.list.geometry(), view.timeline.geometry()
            self.assertTrue(view.waiting_note.isHidden())
            self.select(self.wav, view)
            self.assertEqual((view.committed.isVisible(), view.edit.isVisible()), (False, False))
            self.assertTrue(view.waiting_note.isVisible())
            self.assertEqual(view.waiting_note.geometry(), above.united(below))
            self.assertEqual((view.list.geometry(), view.timeline.geometry()), others)
            self.select(self.times[0], view)
            self.assertEqual((view.committed.geometry(), view.edit.geometry()), (above, below))
            self.assertTrue(view.edit.isVisible() and view.waiting_note.isHidden())
        self.assertEqual(self.panel.size(), size)

    def test_the_words(self):
        self.show()
        self.select(self.wav)
        note = self.panel.waiting_note
        self.assertEqual((note.message.header_text(), note.text(), note.button.text()),
                         ('這段還沒轉寫完', '程式結束時還在轉寫。聲音還在。', '轉寫'))

    def test_its_audio_plays(self):
        self.show()
        self.select(self.wav, self.panel)
        self.assertIsNotNone(self.panel.player.source())
        self.panel.toggle_playback()
        self.assertEqual(self.panel.player.playbackState(), self.panel.player.PlayingState)

    def test_no_audio_no_button(self):
        self.show()
        with open(os.path.join(self.tmp, self.wav), 'wb') as f:
            f.write(b'no sound')
        self.select(self.wav, self.panel)
        self.assertFalse(self.panel.waiting_note.button.isVisible())
        self.assertEqual(self.panel.waiting_note.text(), '程式結束時還在轉寫。')
        other = self.recording('20200101-000000-000.wav')
        self.state.update_waiting({self.wav: {}, other: {}})
        self.select(other, self.panel)
        self.assertTrue(self.panel.waiting_note.button.isVisible())

    def test_enter_does_nothing(self):
        self.show()
        self.select(self.wav)
        closed, sent = [], []
        self.popup.panel.closeRequested.connect(lambda: closed.append(1))
        self.popup.panel.submitted.connect(lambda text, _submission: sent.append(text))
        for modifier in (Qt.NoModifier, Qt.ShiftModifier):
            self.popup.panel._last_submit = 0
            QTest.keyClick(self.popup.list, Qt.Key_Return, modifier)
            self.popup.panel._last_submit = 0
            QTest.keyClick(self.popup.panel, Qt.Key_Return, modifier)
        self.assertEqual((closed, sent, self.asked), ([], [], []))
        self.assertTrue(self.popup.isVisible())
        self.assertFalse(self.panel.verify_button.isEnabled())
        self.panel.label_only()
        workers_done()
        self.assertFalse(os.path.exists(os.path.join(self.tmp, 'corrections.jsonl')))
        # the control: the same key on a dictation
        self.select(self.times[0])
        self.assertTrue(self.panel.verify_button.isEnabled())
        self.popup.panel._last_submit = 0
        QTest.keyClick(self.popup.list, Qt.Key_Return)
        self.assertEqual(len(sent), 1)

    def test_the_keyboard_goes_to_the_list(self):
        self.show()
        self.popup.edit.setFocus()
        self.select(self.wav, self.popup.panel)
        self.assertIs(self.popup.panel.focusWidget(), self.popup.list)
        self.popup._take_focus()
        self.assertIs(self.popup.panel.focusWidget(), self.popup.list)

    def test_only_the_deletion_can_be_chosen(self):
        self.show()
        for wav, wanted in ((self.wav, (False, False, True)), (self.times[0], (True, True, True))):
            self.panel._prepare_record_menu(wav)
            self.assertEqual((self.panel.no_speech_action.isEnabled(), self.panel.exclude_action.isEnabled(),
                              self.panel.delete_action.isEnabled()), wanted)

    def test_deleting_it(self):
        self.show()
        self.select(self.wav)
        with mock.patch.object(cpn.CorrectionPanel, 'ask_delete', return_value=True):
            self.assertTrue(self.panel.delete_record(self.wav))
        APP.processEvents()
        self.assertEqual([wav for wav, _text in self.state.entries], self.times)
        self.assertEqual((self.panel.edit.isVisible(), self.panel.waiting_note.isVisible()), (True, False))

    def test_a_deletion_that_fails_leaves_it(self):
        self.show()
        self.select(self.wav)
        with mock.patch.object(cpn.CorrectionPanel, 'ask_delete', return_value=True), \
                mock.patch.object(cpn.record_delete, 'delete_record', side_effect=PermissionError(13, 'held')), \
                mock.patch.object(cpn.error_log, 'report'):
            self.assertFalse(self.panel.delete_record(self.wav))
        APP.processEvents()
        self.assertIn(self.wav, dict(self.state.entries))
        self.assertTrue(self.panel.waiting_note.isVisible())

    def test_it_is_the_only_row(self):
        os.remove(os.path.join(self.tmp, 'index.tsv'))
        self.open_both()
        self.assertTrue(self.panel.is_empty)
        self.state.update_waiting({self.wav: {}})
        APP.processEvents()
        self.assertFalse(self.panel.is_empty)
        self.assertTrue(self.panel.waiting_note.isVisible())
        self.assertFalse(self.panel.edit.isVisible())
        with mock.patch.object(cpn.CorrectionPanel, 'ask_delete', return_value=True):
            self.panel.delete_record(self.wav)
        self.assertTrue(self.panel.is_empty)
        self.assertFalse(self.panel.waiting_note.isVisible() or self.panel.edit.isVisible())


class TheButton(Waiting):
    def button(self, view=None):
        return (view or self.panel).waiting_note.button

    def test_a_click_asks_for_the_text(self):
        self.show()
        self.select(self.wav)
        self.starts = False         # it could not start: nothing shows that it runs
        for view in (self.panel, self.popup.panel):
            QTest.mouseClick(self.button(view), Qt.LeftButton)
        self.assertEqual(self.asked, [self.wav] * 2)
        self.starts = True
        for _twice in range(2):
            for view in (self.panel, self.popup.panel):
                QTest.mouseClick(self.button(view), Qt.LeftButton)
                self.state.ask_transcribe(self.wav)
        self.assertEqual(self.asked, [self.wav] * 3)
        self.assertTrue(self.button()._loading and self.button(self.popup.panel)._loading)

    def test_while_the_engine_cannot(self):
        self.state.transcriber_refusal = lambda: '模型載入中，請稍候'
        self.show()
        self.select(self.wav)
        self.assertEqual((self.button().isEnabled(), self.button().toolTip()), (False, '模型載入中，請稍候'))
        self.state.transcriber_refusal = lambda: ''
        self.state.waitingChanged.emit()
        self.assertEqual((self.button().isEnabled(), self.button().toolTip()), (True, ''))

    def test_one_at_a_time(self):
        other = self.recording('20200101-000000-000.wav')
        self.show({self.wav: {}, other: {}})
        self.select(self.wav, self.panel)
        self.select(other, self.popup.panel)
        self.state.set_waiting_state(self.wav, waiting_note.RUNNING)
        self.assertTrue(self.button()._loading and not self.button().isEnabled())
        self.assertFalse(self.button(self.popup.panel).isEnabled())
        self.assertEqual(self.button(self.popup.panel).toolTip(), '正在轉寫另一段。')
        self.state.ask_transcribe(other)
        self.assertEqual(self.asked, [])

    def test_what_came_of_it(self):
        self.show()
        self.select(self.wav)
        message = self.panel.waiting_note
        self.state.set_waiting_state(self.wav, waiting_note.FAILED)
        self.assertEqual((message.text(), self.button().isVisible(), self.button().isEnabled()),
                         ('這次沒有成功，聲音還在。', True, True))
        self.state.set_waiting_state(self.wav, waiting_note.SILENT)
        self.assertEqual((message.text(), self.button().isVisible()), ('沒有聽到說話。', False))
        self.state.reload()         # it has its line, an empty one
        self.assertEqual([wav for wav, _text in self.state.entries], self.times)

    def test_the_text_comes_into_the_row_that_is_shown(self):
        self.show()
        self.select(self.wav)
        QTest.mouseClick(self.button(), Qt.LeftButton)
        with open(os.path.join(self.tmp, 'index.tsv'), encoding='utf-8') as f:
            lines = f.read().splitlines()
        lines.insert(lines.index(next(line for line in lines if line.startswith(self.times[2]))),
                     f'{self.wav}\t0.50\t終於有字了 ')
        with open(os.path.join(self.tmp, 'index.tsv'), 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
        self.state.transcribed(self.wav, late_transcription.DONE)
        for view in (self.panel, self.popup.panel):
            self.assertEqual(view._entries_wav(view.list.currentRow()), self.wav)
            self.assertTrue(view.edit.isVisible() and view.waiting_note.isHidden())
            self.assertEqual((view.committed.toPlainText(), view.edit.toPlainText()), ('終於有字了',) * 2)
            self.assertTrue(view.verify_button.isEnabled())
            self.assertEqual(view.list.currentItem().text(), f'{self.wav[9:11]}:{self.wav[11:13]}  終於有字了')
        self.assertEqual((self.state.drafts, self.state.waiting, self.state.waiting_states), ({}, {}, {}))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, 'corrections.jsonl')))

    def test_a_row_deleted_while_it_runs(self):
        other = self.recording('20200101-000000-000.wav')
        self.show({self.wav: {}, other: {}})
        self.select(self.wav)
        self.state.ask_transcribe(self.wav)
        self.state.delete(self.wav)
        self.assertNotIn(self.wav, dict(self.state.entries))
        self.select(other)
        self.assertEqual((self.button().isEnabled(), self.button().toolTip()), (False, '正在轉寫另一段。'))
        self.state.transcribed(self.wav, late_transcription.GONE)
        self.assertTrue(self.button().isEnabled())
        self.assertNotIn(self.wav, dict(self.state.entries))


class OlderThanTheList(Waiting):
    """The list goes back 2 dictations here. A recording that waits is listed all the same, and stays when it
    has its text: nobody would have seen that text otherwise."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(cpn, 'history_length', return_value=2)
        patch.start()
        self.addCleanup(patch.stop)
        self.sent = []
        self.popup.panel.submitted.connect(lambda text, _submission: self.sent.append(text))
        self.show()
        self.select(self.wav)
        self.index(self.wav, '終於有字了 ', before=self.times[2])
        self.state.transcribed(self.wav, late_transcription.DONE)
        APP.processEvents()

    def index(self, wav, text, before=None):
        """A line of index.tsv; the last one, or that before the recording `before`."""
        path = os.path.join(self.tmp, 'index.tsv')
        with open(path, encoding='utf-8') as f:
            lines = f.read().splitlines()
        at = next((i for i, line in enumerate(lines) if before and line.startswith(before)), len(lines))
        lines.insert(at, f'{wav}\t0.50\t{text}')
        with open(path, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')

    def enter(self):
        self.popup.panel._last_submit = 0
        QTest.keyClick(self.popup.edit, Qt.Key_Return)

    def assert_shown(self, text='終於有字了'):
        for view in (self.panel, self.popup.panel):
            self.assertEqual(view._entries_wav(view.list.currentRow()), self.wav)
            self.assertEqual(view.edit.toPlainText(), text)
            self.assertTrue(view.edit.isVisible())

    def test_it_stays_selected_with_its_text(self):
        self.assert_shown()
        self.assertEqual([wav for wav, _text in self.state.entries], self.times[:2] + [self.wav])
        self.enter()
        self.assertEqual(self.sent, ['終於有字了'])

    def test_it_stays_while_it_is_edited_and_the_user_dictates(self):
        QTest.keyClicks(self.popup.edit, '!')
        self.index('29991231-235959-999.wav', '新的')
        self.state.dictated()
        self.assert_shown('終於有字了!')
        self.assertEqual([wav for wav, _text in self.state.entries],
                         ['29991231-235959-999.wav', self.times[0], self.wav])
        self.enter()
        self.assertEqual(self.sent, ['終於有字了!'])

    def test_another_entry_and_back(self):
        self.select(self.times[0])
        self.state.reload()
        self.select(self.wav)
        self.assert_shown()

    def test_deleting_it(self):
        with mock.patch.object(cpn.CorrectionPanel, 'ask_delete', return_value=True):
            self.assertTrue(self.panel.delete_record(self.wav))
        for _twice in range(2):
            self.assertEqual([wav for wav, _text in self.state.entries], self.times[:2])
            self.state.reload()


class TheSelectedOneGoes(Waiting):
    """Enter never sends an entry that took the place of another without the user's doing."""

    def setUp(self):
        super().setUp()
        self.sent = []
        self.popup.panel.submitted.connect(lambda text, _submission: self.sent.append(text))

    def enter(self):
        for widget in (self.popup.edit, self.popup.list):
            self.popup.panel._last_submit = 0
            QTest.keyClick(widget, Qt.Key_Return)

    def silent(self):
        """It has no speech in it, and goes at the next dictation."""
        self.show()
        self.select(self.wav)
        self.state.set_waiting_state(self.wav, waiting_note.SILENT)
        self.state.dictated()
        self.assertEqual(self.popup.panel._shown_wav, self.times[2], 'control: another took its place')

    def test_no_speech_was_heard(self):
        self.silent()
        self.enter()
        self.state.reload()
        QTest.keyClicks(self.popup.edit, 'x')       # typed for the one that has gone
        self.enter()
        self.assertEqual(self.sent, [])
        self.assertTrue(self.popup.isVisible())

    def test_the_user_selects_it(self):
        def click(widget):
            QTest.mouseClick(widget.viewport(), Qt.LeftButton)

        def click_the_row():
            view = self.popup.list
            QTest.mouseClick(view.viewport(), Qt.LeftButton, Qt.NoModifier,
                             view.visualItemRect(view.currentItem()).center())
        for doing in (click_the_row, lambda: click(self.popup.edit),
                      lambda: QTest.keyClick(self.popup.list, Qt.Key_Up),
                      lambda: QTest.keyClick(self.popup.edit, Qt.Key_Down, Qt.AltModifier)):
            self.sent.clear()
            self.silent()
            doing()
            self.enter()
            self.assertEqual(len(self.sent), 2)
            self.popup.close()

    def test_only_this_one_from_the_menu(self):
        self.silent()
        self.popup.panel._prepare_record_menu(self.times[2])
        self.popup.panel._last_submit = 0
        self.popup.panel._menu_only_this()
        self.assertEqual(len(self.sent), 1)

    def test_it_opens_again(self):
        self.silent()
        self.popup.close()
        self.popup.open_popup()
        self.enter()
        self.assertEqual(len(self.sent), 2)

    def test_deleted_here_or_in_the_other_view(self):
        self.show()
        for view, wanted in ((self.popup.panel, 2), (self.panel, 0)):
            self.sent.clear()
            wav = self.state.entries[0][0]
            self.select(wav)
            with mock.patch.object(cpn.CorrectionPanel, 'ask_delete', return_value=True):
                self.assertTrue(view.delete_record(wav))
            self.enter()
            self.assertEqual(len(self.sent), wanted)


class IntoTheEmptyWindow(Waiting):
    """#398: the Enter that was to close the empty window does not send the dictation that comes just then."""

    def setUp(self):
        super().setUp()
        self.sent = []
        self.popup.panel.submitted.connect(lambda text, _submission: self.sent.append(text))
        with open(os.path.join(self.tmp, 'index.tsv'), encoding='utf-8') as f:
            self.lines = f.read()
        self.write('')
        self.open_both()
        self.assertTrue(self.popup.panel.is_empty, 'control')

    def write(self, lines):
        with open(os.path.join(self.tmp, 'index.tsv'), 'w', encoding='utf-8') as f:
            f.write(lines)

    def dictated(self):
        self.write(self.lines)
        self.state.dictated()
        self.assertFalse(self.popup.panel.is_empty, 'control: it is shown')

    def enter(self):
        for widget in (self.popup, self.popup.panel, self.popup.list, self.popup.edit):
            self.popup.panel._last_submit = 0
            QTest.keyClick(widget, Qt.Key_Return)

    def test_enter_sends_nothing_and_leaves_no_label(self):
        self.dictated()
        self.enter()
        self.assertEqual((self.sent, self.popup.isVisible()), ([], True))
        workers_done()
        self.assertFalse(os.path.exists(os.path.join(self.tmp, 'corrections-weak.jsonl')))

    def test_the_user_selects_a_row_or_clicks_in_the_box(self):
        for doing in (lambda: QTest.keyClick(self.popup.list, Qt.Key_Down),
                      lambda: QTest.mouseClick(self.popup.edit.viewport(), Qt.LeftButton)):
            self.dictated()
            doing()
            self.enter()
            self.assertEqual(len(self.sent), 4)
            self.sent.clear()
            self.write('')
            self.state.reload()

    def test_the_next_dictation_changes_nothing_about_it(self):
        self.dictated()
        self.write(self.lines + '29991231-235959-999.wav\t新的\n')
        self.state.dictated()
        self.enter()
        self.assertEqual(self.sent, [])

    def test_it_opens_again(self):
        self.dictated()
        self.popup.close()
        self.popup.open_popup()
        self.enter()
        self.assertEqual(len(self.sent), 4)

    def test_everything_had_a_label(self):
        # empty because of 「只看還沒標註的」, in the page beside it
        self.dictated()
        for wav, _text in self.state.entries:
            self.state.set_label(wav, 'accept')
        self.panel.set_unlabelled_only(True)
        self.assertTrue(self.panel.is_empty, 'control')
        self.write(self.lines + '29991231-235959-999.wav\t新的\n')
        self.state.dictated()
        self.assertFalse(self.panel.is_empty, 'control')
        self.panel._last_submit = 0
        QTest.keyClick(self.panel.list, Qt.Key_Return)
        workers_done()
        self.assertFalse(os.path.exists(os.path.join(self.tmp, 'corrections-weak.jsonl')))

    def test_the_empty_window_still_closes(self):
        QTest.keyClick(self.popup, Qt.Key_Return)
        self.assertFalse(self.popup.isVisible())


class AFailedOne(Waiting):
    """Its recognition failed: another thing than a program that ended."""

    def test_the_row_and_the_message_say_so(self):
        other = self.recording('20200101-000000-000.wav')
        self.show({self.wav: {'failed': True}, other: {}})
        self.select(self.wav)
        note = self.panel.waiting_note
        self.assertEqual(self.panel.list.currentItem().text()[7:], '沒有轉寫成功')
        self.assertEqual((note.message.header_text(), note.text(), note.button.text()),
                         ('這段沒有轉寫成功', '聲音還在。', '轉寫'))
        self.select(other)          # the control
        self.assertEqual((self.panel.list.currentItem().text()[7:], note.message.header_text()),
                         ('還沒轉寫完', '這段還沒轉寫完'))

    def test_a_cut_off_one_that_fails_becomes_one(self):
        self.show()
        self.select(self.wav)
        self.state.ask_transcribe(self.wav)
        self.state.update_waiting({self.wav: {'failed': True}})
        self.state.transcribed(self.wav, late_transcription.FAILED)
        note = self.panel.waiting_note
        self.assertEqual((note.message.header_text(), note.text()), ('這段沒有轉寫成功', '這次沒有成功，聲音還在。'))
        self.assertTrue(note.button.isEnabled())
        self.assertEqual(self.panel.list.currentItem().text()[7:], '沒有轉寫成功')

    def test_one_that_is_too_long_for_the_server(self):
        """#383: it says why, and can be sent all the same."""
        self.show({self.wav: {'failed': True, 'reason': 'too-long'}})
        self.select(self.wav)
        note = self.panel.waiting_note
        self.assertEqual((note.message.header_text(), note.text()),
                         ('這段沒有轉寫成功', '伺服器說它太長。你還是可以送出。'))
        note.button.click()
        self.assertEqual(self.asked, [self.wav])
        self.state.transcribed(self.wav, late_transcription.FAILED)
        self.assertEqual(note.text(), '這次沒有成功，聲音還在。')

    def test_without_its_audio(self):
        self.show({self.wav: {'failed': True}})
        os.remove(os.path.join(self.tmp, self.wav))
        self.select(self.times[0], self.panel)
        self.select(self.wav, self.panel)
        self.assertEqual((self.panel.waiting_note.text(), self.panel.waiting_note.button.isVisible()), ('', False))


ROOM = r"""
import json, os, sys, tempfile
repo, language = sys.argv[1:]
sys.path[:0] = [os.path.join(repo, 'src'), os.path.join(repo, 'tests')]
from PySide6.QtWidgets import QApplication, QFrame, QScrollArea
app = QApplication(sys.argv[:1])
from whisperwriter.ui import theme
theme.apply_theme(app)
from i18n_support import use_language
if language != 'en':
    use_language(language)
from whisperwriter.ui import correction_panel as cpn, correction_popup as cp, waiting_note
from whisperwriter.ui.app_window import CorrectionPage
from test_correction_popup import make_recordings, write_wav
tmp = sys.stdin.readline().strip()
os.environ[cpn.RECORDINGS_DIR_ENV], os.environ['APPDATA'] = tmp, os.path.join(tmp, 'appdata')
cp.active_window_id = lambda: '0xACTIVE'
make_recordings(tmp)
wav = '20260101-101010-101.wav'
write_wav(os.path.join(tmp, wav))
state = cpn.CorrectionState()
page, popup, scroll = CorrectionPage(state), cp.CorrectionPopup(state=state), QScrollArea()
scroll.setWidgetResizable(True)
scroll.setFrameShape(QFrame.NoFrame)
scroll.setWidget(page)
scroll.resize(page.minimumSizeHint().width(), 400)
scroll.show()
state.update_waiting({wav: {}})
popup.open_popup()
popup._free = True
popup._set_size(popup._smallest)
out = []
for name in (waiting_note.NOT_YET, 'too long', waiting_note.FAILED, waiting_note.SILENT):
    state.update_waiting({wav: {waiting_note.FAILED: {'failed': True},
                                'too long': {'failed': True, 'reason': 'too-long'}}.get(name, {})})
    state.set_waiting_state(wav, waiting_note.NOT_YET if name == 'too long' else name)
    for kind, view in (('page', page.panel), ('popup', popup.panel)):
        view.list.setCurrentRow(next(r for r in range(view.list.count()) if view._entries_wav(r) == wav))
        for _ in range(5):
            app.processEvents()
        note, message = view.waiting_note, view.waiting_note.message
        out.append({'where': [language, name, kind], 'gap': view.layout().spacing(),
                    'above': note.y() - view.list.geometry().bottom() - 1,
                    'below': view.timeline.y() - note.geometry().bottom() - 1,
                    'whole': note.rect().contains(message.geometry())
                    and message.height() >= message.heightForWidth(message.width()),
                    'label': note.label.height() >= note.label.heightForWidth(note.label.width())})
print(json.dumps(out), flush=True)
os._exit(0)
"""


class TheRoom(unittest.TestCase):
    """The message is whole, and touches nothing, where the boxes are at their smallest: with the theme and
    the fonts of the program, so in a process of its own."""

    def test_on_the_smallest_page_and_in_the_smallest_window(self):
        for language in ('zh_TW', 'en'):
            with tempfile.TemporaryDirectory() as folder:
                done = subprocess.run([sys.executable, '-c', ROOM, REPO, language], input=folder + '\n',
                                      capture_output=True, text=True, timeout=120,
                                      env=dict(os.environ, QT_QPA_PLATFORM='offscreen'))
            self.assertEqual(done.returncode, 0, done.stderr[-2000:])
            found = json.loads(done.stdout.splitlines()[-1])
            self.assertEqual(len(found), 8)
            for place in found:
                with self.subTest(place['where']):
                    self.assertEqual((place['above'], place['whole'], place['label']), (place['gap'], True, True))
                    self.assertGreaterEqual(place['below'], place['gap'])


if __name__ == '__main__':
    unittest.main()
