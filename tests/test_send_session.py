# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#321: in the correction window, Enter and Shift+Enter on a segment of a continuous recording send the
whole recording, because it was pasted in one piece; 「只貼這一段」 in the menu sends the one segment.

The popup, its history files and correction_paste.py are the real ones; the keys go to the Rig of
tests/test_replace_paste.py, which records them, so nothing reaches the desktop. All texts are made up.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_send_session
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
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

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from test_correction_popup import FakeStream, read_jsonl  # noqa: E402
from test_replace_paste import FakeClock, Rig  # noqa: E402
from label_writes import workers_done  # noqa: E402
from wait_support import assert_within, wait_out_timers  # noqa: E402
from widget_support import close_and_delete  # noqa: E402
from whispernib import error_log, input_simulation, main  # noqa: E402
from whispernib.audio_player import AudioPlayer  # noqa: E402
from whispernib.continuous_session import SessionBuffer  # noqa: E402
from whispernib.correction_paste import paste_correction  # noqa: E402
from whispernib.last_paste import LastPaste  # noqa: E402
from whispernib.ui import correction_panel as cpn  # noqa: E402
from whispernib.ui import correction_popup as cp  # noqa: E402

SID = '20261225-090000-000'
WINDOW = '111'
# Chinese, English and mixed ends, with the space of `add_trailing_space` and without
MIXES = (['今天開會。', '我們看 issue', '下週見'], ['Hello there. ', 'How are you. ', 'Fine. '],
         ['Hello', 'world', '你好 '], ['他說「你好', '世界」 ', 'OK，再見。 '])


def wav(number, minute=0):
    return f'20261225-09{minute:02d}{number:02d}-000.wav'


def backspaces(text):
    return ('run', ['xdotool', 'key', '--clearmodifiers', '--repeat', str(len(text)), '--delay', '8',
                    'BackSpace'])


PASTE = ('run', ['xdotool', 'key', '--clearmodifiers', 'ctrl+v'])


class Case(unittest.TestCase):
    TEXTS = ('第一段話 ', '第二段話 ', '第三段話 ')

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(workers_done)
        self.tmp = tmp.name
        self.rig = Rig(self, FakeClock())
        self.limit, self.running, self.reported = 100, None, []
        for patch in (
                mock.patch.dict(os.environ, {cpn.RECORDINGS_DIR_ENV: self.tmp,
                                             'APPDATA': os.path.join(self.tmp, 'appdata')}),
                mock.patch.object(cp, 'active_window_id', lambda: WINDOW),
                mock.patch.object(cpn, 'history_length', lambda: self.limit),
                mock.patch.object(input_simulation, 'window_exists', lambda window: True),
                mock.patch.object(input_simulation, 'window_identity', lambda window: (1, 'editor')),
                mock.patch.object(error_log, 'report',
                                  lambda error, stage=None: self.reported.append((error, stage)))):
            patch.start()
            self.addCleanup(patch.stop)

        def player():
            return AudioPlayer(stream_factory=lambda *a, **k: FakeStream(16000, 1, None))
        self.state = cpn.CorrectionState()
        self.popup = cp.CorrectionPopup(player=player(), state=self.state)
        self.page = cpn.CorrectionPanel(state=self.state, pastes=False, player=player())
        self.addCleanup(close_and_delete, self.popup)
        self.addCleanup(close_and_delete, self.page)
        self.sent = []
        self.popup.paste_requested.connect(self.paste)

    def paste(self, text, target):
        """main.py's part: the real paste_correction()s, without the typing worker."""
        def corrected(text, target, submission, space, announce):
            self.sent.append((text, submission))
            paste_correction(self.rig.sim, text, target, submission, space, announce,
                             self.rig.refusals.append)
        host = SimpleNamespace(
            correction_popup=self.popup, input_simulator=self.rig.sim, _session=self.running,
            announce_paste=self.rig.announce, _paste_correction=corrected)
        real = main.ConfigManager.get_config_value
        with mock.patch.object(self.rig.sim, 'waits_for_the_clipboard', lambda: False), \
                mock.patch.object(main.ConfigManager, 'get_config_value',
                                  lambda *keys: keys[-1] == 'add_trailing_space' or real(*keys)):
            main.WhisperWriterApp.paste_correction(host, text, target)

    def record(self, texts, sid=SID, minute=0, numbers=None):
        """The rows the recorder writes for one session, in the order given."""
        with open(os.path.join(self.tmp, 'index.tsv'), 'a', encoding='utf-8') as index, \
                open(os.path.join(self.tmp, 'sessions.tsv'), 'a', encoding='utf-8') as sessions:
            for number, text in zip(numbers or range(1, len(texts) + 1), texts):
                index.write(f'{wav(number, minute)}\t1.50\t{text}\n')
                # (#289: recorded with WINDOW in front)
                self.rig.sim.entry_windows.note(
                    wav(number, minute), window=input_simulation.EntryWindow(WINDOW, (1, 'editor')))
                if sid:
                    sessions.write(f'{wav(number, minute)}\t{sid}\t{number}\t\n')

    def deliver(self, texts, sid=SID):
        """The paste of a session as main.py makes it. Returns the text."""
        buffer = SessionBuffer(WINDOW)
        buffer.set_session_id(sid)
        for text in texts:
            buffer.add(text)
        host = SimpleNamespace(input_simulator=self.rig.sim, rec_indicator=None, _session=None,
                               guiJob=SimpleNamespace(emit=lambda job: job()))
        main.WhisperWriterApp._deliver_session(host, buffer.target, buffer.text(),
                                               buffer.segment_count, buffer.session_id)
        self.rig.clock.advance(1.0)
        self.rig.events.clear()
        return buffer.text()

    def open(self, texts=None):
        """A session that was recorded and pasted, and the popup over it."""
        texts = self.TEXTS if texts is None else texts
        self.record(texts)
        whole = self.deliver(texts)
        self.popup.open_popup()
        APP.processEvents()
        return whole

    def select(self, number, text=None, minute=0):
        panel = self.popup.panel
        entry = [name for name, _text in self.state.entries].index(wav(number, minute))
        panel.list.setCurrentRow(panel._row_of_entry(entry))
        if text is not None:
            panel.edit.setPlainText(text)

    def send(self, verified=False, only_this=False):
        """Enter or Shift+Enter; the keys that went out."""
        before = len(self.sent)
        for told in (self.rig.events, self.rig.messages, self.rig.refusals):
            told.clear()
        self.popup._last_submit = 0.0
        if only_this:
            self.popup.panel.submit(verified, only_this=True)
        else:
            QTest.keyClick(self.popup.edit, Qt.Key_Return,
                           Qt.ShiftModifier if verified else Qt.NoModifier)
        assert_within(self, lambda: len(self.sent) > before, 'the paste')
        workers_done()
        self.rig.clock.advance(1.0)
        return self.rig.sends()

    def rows(self, name='corrections.jsonl'):
        return read_jsonl(os.path.join(self.tmp, name))

    def labels(self):
        return {(row['wav'], row['action'], row['corrected'])
                for row in self.rows() + self.rows('corrections-weak.jsonl')}


class WhatIsSent(Case):
    def test_an_unchanged_session_gives_exactly_the_text_that_was_pasted(self):
        for minute, texts in enumerate(MIXES):
            with self.subTest(texts):
                sid = f'20261225-09{minute:02d}00-000'
                self.record(texts, sid, minute)
                whole = self.deliver(texts, sid)
                self.popup.close()
                self.popup.open_popup()
                self.select(2, minute=minute)
                keys = self.send()
                self.assertEqual(self.sent[-1][0], whole)
                self.assertEqual(keys, [('copy', whole), PASTE, ('copy', 'OLD')])

    def only_marks(self):
        """Shift+Enter: nothing is handed on and no key or copy goes out. `send` is the control."""
        self.rig.events.clear()
        before = len(self.sent)
        self.popup._last_submit = 0.0
        QTest.keyClick(self.popup.edit, Qt.Key_Return, Qt.ShiftModifier)
        wait_out_timers(self, cp.PASTE_DELAY_MS, 'a scheduled paste')
        workers_done()
        self.assertEqual((len(self.sent), self.rig.sends()), (before, []))

    def test_shift_enter_without_a_change_only_marks_the_selected_segment(self):
        """#519"""
        self.open()
        self.select(2)
        for _twice in range(2):
            self.only_marks()
            self.assertEqual([(row['wav'], row['action']) for row in self.rows()], [(wav(2), 'accept')])
        self.assertEqual(self.rows('corrections-weak.jsonl'), [])
        self.assertTrue(self.popup.isVisible())

    def test_shift_enter_again_after_a_correction_was_sent_only_marks(self):
        self.open()
        self.select(1, '第一段化')
        self.send(verified=True)
        self.only_marks()
        self.assertEqual([(row['wav'], row['action']) for row in self.rows()], [(wav(1), 'edit')])

    def corrected_on(self, panel, number, text, button=True):
        """A correction stored without a paste: the button 「標註」, or Enter on the page."""
        panel.show()
        panel.list.setCurrentRow(panel._row_of_entry(
            [name for name, _text in self.state.entries].index(wav(number))))
        panel.edit.setPlainText(text)
        panel._last_submit = 0.0
        if button:
            panel.verify_button.click()
        else:
            QTest.keyClick(panel.edit, Qt.Key_Return)
        workers_done()

    def test_a_correction_that_was_stored_and_not_sent_is_pasted_once(self):
        for texts, sent in ((('只有一段 ',), '改過的 '), (self.TEXTS, '改過的 第二段話 第三段話 ')):
            for where in ('popup', 'page', 'page, Enter'):
                with self.subTest(where, segments=len(texts)):
                    self.doCleanups()
                    self.setUp()
                    whole = self.open(texts)
                    self.select(1)
                    self.corrected_on(self.popup.panel if where == 'popup' else self.page, 1, '改過的',
                                      button=where != 'page, Enter')
                    self.select(1)
                    self.assertEqual(self.sent, [])
                    self.assertEqual(self.send(verified=True)[:3], [('copy', sent), backspaces(whole), PASTE])
                    self.only_marks()
                    self.assertEqual([(row['wav'], row['action']) for row in self.rows()], [(wav(1), 'edit')])

    def test_a_correction_that_enter_or_the_menu_sent_is_no_change_any_more(self):
        for only_this in (False, True):
            with self.subTest(only_this=only_this):
                self.doCleanups()
                self.setUp()
                self.open()
                self.corrected_on(self.popup.panel, 1, '第一段化')
                self.send(only_this=only_this)
                self.only_marks()

    def test_a_correction_that_was_stored_and_taken_back_is_no_change(self):
        self.open()
        self.corrected_on(self.page, 1, '第一段化')
        self.corrected_on(self.page, 1, '第一段話')
        self.select(1)
        self.only_marks()

    def test_the_document_still_has_the_correction_that_was_sent(self):
        """Sent, then the recognised text is stored again on the page: that one is not in the document."""
        self.open()
        self.select(1, '第一段化')
        self.send(verified=True)
        self.corrected_on(self.page, 1, '第一段話')
        self.select(1)
        self.send(verified=True)
        self.assertEqual(self.sent[-1][0], '第一段話 第二段話 第三段話 ')
        self.only_marks()

    def test_a_label_that_could_not_be_written_leaves_nothing_to_send(self):
        self.open()
        with mock.patch.object(cpn, 'append_rows', side_effect=OSError('disk full')):
            self.corrected_on(self.page, 1, '第一段化')
        self.select(1, '第一段話')          # the draft that came back is undone
        self.only_marks()

    def test_a_changed_segment_is_pasted_and_the_marked_one_gets_no_second_row(self):
        whole = self.open()
        self.select(2)
        self.only_marks()
        self.select(1, '第一段化')
        self.select(2)
        self.assertEqual(self.send(verified=True)[:3],
                         [('copy', '第一段化 第二段話 第三段話 '), backspaces(whole), PASTE])
        self.assertEqual([(row['wav'], row['action']) for row in self.rows()],
                         [(wav(2), 'accept'), (wav(1), 'edit')])

    def test_shift_enter_replaces_the_whole_with_every_changed_segment(self):
        whole = self.open()
        self.select(1, '第一段化')
        self.select(3, '第三段畫')
        self.select(2)
        self.assertEqual(self.send(verified=True),
                         [('copy', '第一段化 第二段話 第三段畫 '), backspaces(whole), PASTE,
                          ('copy', 'OLD')])
        self.assertEqual(self.rig.refusals, [])

    def test_enter_and_a_double_click_paste_the_whole_and_delete_nothing(self):
        whole = self.open()
        self.select(2)
        self.assertEqual(self.send(), [('copy', whole), PASTE, ('copy', 'OLD')])
        self.popup._last_submit = 0.0
        self.rig.events.clear()
        self.popup.list.itemActivated.emit(self.popup.list.currentItem())
        assert_within(self, lambda: len(self.sent) == 2, 'the paste of the double click')
        self.assertEqual(self.rig.sends(), [('copy', whole), PASTE, ('copy', 'OLD')])
        self.assertEqual(self.rig.messages, [])

    def test_the_menu_pastes_one_segment(self):
        self.open()
        self.select(2, '改過的第二段')
        panel = self.popup.panel
        panel._prepare_record_menu(wav(2))
        self.assertEqual(panel.only_this_action.text(), '只貼這一段')
        self.assertTrue(panel.only_this_action.isVisible())
        self.assertFalse(panel.only_this_action.icon().isNull())
        panel.only_this_action.trigger()
        assert_within(self, lambda: self.sent, 'the paste')
        self.assertEqual(self.rig.sends(), [('copy', '改過的第二段 '), PASTE, ('copy', 'OLD')])
        self.assertEqual(self.labels(), {(wav(2), 'edit', '改過的第二段')})

    def menu_of_the_first(self, excluded=False):
        """The menu open on segment 1. Returns (panel, the texts it hands on from now)."""
        self.open()
        if excluded:
            self.state.set_excluded(wav(1), True)
        self.select(1)
        panel, handed_on = self.popup.panel, []
        panel.submitted.connect(lambda text, _submission: handed_on.append(text))
        self.addCleanup(panel.record_menu.hide)
        panel.open_record_menu(wav(1), panel.mapToGlobal(panel.rect().center()))
        return panel, handed_on

    def push_out_the_first(self):
        self.limit = 3
        self.record(('新的一句 ',), sid=None, minute=1)
        self.state.reload()
        self.assertNotIn(wav(1), [name for name, _text in self.state.entries])

    def test_the_menu_pastes_nothing_when_its_segment_has_left_the_list(self):
        panel, handed_on = self.menu_of_the_first()
        self.push_out_the_first()
        panel.only_this_action.trigger()
        self.assertEqual(handed_on, [])
        self.assertEqual(self.labels(), set())

    def test_the_menu_pastes_its_segment_when_another_is_selected_meanwhile(self):
        panel, handed_on = self.menu_of_the_first()
        self.select(3, '打到一半')
        panel.only_this_action.trigger()
        assert_within(self, lambda: self.sent, 'the paste')     # not in the next test
        self.assertEqual(handed_on, ['第一段話'])
        self.assertEqual(self.labels(), {(wav(1), 'weak', '第一段話')})
        self.assertEqual(self.state.drafts, {wav(3): '打到一半'})

    def test_the_menu_does_not_exclude_what_it_offered_to_include(self):
        """Of a record that has left the list the state no longer knows that it is excluded."""
        panel, _handed_on = self.menu_of_the_first(excluded=True)
        self.assertEqual(panel.exclude_action.text(), '用於訓練')
        self.push_out_the_first()
        with mock.patch.object(self.state, 'set_excluded') as asked:
            panel.exclude_action.trigger()
        asked.assert_not_called()

    def test_a_second_shift_enter_replaces_the_corrected_whole(self):
        self.open()
        self.select(1, '第一段化一')
        self.send(verified=True)
        first = self.sent[-1][0]
        self.select(3, '第三段畫')
        self.assertEqual(self.send(verified=True)[:3],
                         [('copy', '第一段化一 第二段話 第三段畫 '), backspaces(first), PASTE])

    def test_the_segments_are_joined_in_the_order_they_were_spoken(self):
        # two workers: the third was recognised before the second
        self.record(('甲 ', '丙 ', '乙 '), numbers=(1, 3, 2))
        whole = self.deliver(('甲 ', '乙 ', '丙 '))
        self.popup.open_popup()
        self.select(1, '丁')
        self.assertEqual(self.send(verified=True)[:2], [('copy', '丁 乙 丙 '), backspaces(whole)])

    def test_a_segment_without_speech_is_left_out_and_keeps_its_label(self):
        whole = self.open()
        self.state.set_no_speech(wav(2), '第二段話', True)
        for selected in (3, 2):         # another one, then the very one
            self.select(selected)
            keys = self.send(verified=True)
            self.assertEqual(keys[:3], [('copy', '第一段話 第三段話 '), backspaces(whole), PASTE])
            self.assertEqual(self.state.statuses[wav(2)], 'silence')
            whole = self.sent[-1][0]
        self.assertEqual([label for label in self.labels() if label[0] == wav(2)],
                         [(wav(2), 'silence', '')])
        self.select(2, '還是有說話')
        self.send(verified=True)
        self.assertEqual(self.sent[-1][0], '第一段話 還是有說話 第三段話 ')
        self.assertEqual(self.state.statuses[wav(2)], 'edit')

    def test_when_no_segment_has_speech_nothing_is_deleted(self):
        self.open()
        for number, text in enumerate(self.TEXTS, 1):
            self.state.set_no_speech(wav(number), text.strip(), True)
        self.assertEqual(self.send(verified=True), [])

    def test_drafts_are_kept_while_the_window_is_closed(self):
        self.open()
        self.select(1, '第一段化')
        self.popup.close()
        self.popup.open_popup()
        self.send(verified=True)
        self.assertEqual(self.sent[-1][0], '第一段化 第二段話 第三段話 ')


class AMarkEndsTheOldDraft(Case):
    """#350: a mark that empties a segment does not leave the old correction behind as a draft."""
    CORRECTION = '改過的第二段'

    def corrected_then_marked(self):
        whole = self.open()
        self.page.show()
        self.state.reload()
        self.page.list.setCurrentRow(self.page._row_of_entry(
            [name for name, _text in self.state.entries].index(wav(2))))
        self.select(2, self.CORRECTION)
        self.popup.verify_button.click()
        self.select(2)
        self.state.set_no_speech(wav(2), '第二段話', True)
        APP.processEvents()
        return whole

    def labelled(self, number):
        return cpn.label_statuses([wav(number)])[wav(number)]

    def test_the_box_shows_the_recognition_and_no_draft_is_born(self):
        self.corrected_then_marked()
        self.assertEqual(self.popup.edit.toPlainText().strip(), '第二段話')
        self.assertEqual(self.page.edit.toPlainText().strip(), '第二段話')
        self.select(3)
        self.assertNotIn(wav(2), self.state.drafts)

    def test_the_whole_recording_keeps_the_mark_and_leaves_the_segment_out(self):
        for selected in (3, 2):
            with self.subTest(selected=selected):
                self.doCleanups()
                self.setUp()
                self.corrected_then_marked()
                self.select(selected)
                self.send(verified=True)
                self.assertEqual(self.sent[-1][0], '第一段話 第三段話 ')
                self.assertEqual(self.labelled(2), 'silence')

    def test_undo_brings_the_correction_again(self):
        self.corrected_then_marked()
        self.state.set_no_speech(wav(2), '第二段話', False)
        workers_done()
        self.assertEqual(self.popup.edit.toPlainText(), self.CORRECTION)
        self.select(3)
        self.send(verified=True)
        self.assertEqual(self.sent[-1][0], f'第一段話 {self.CORRECTION} 第三段話 ')
        self.assertEqual(self.labelled(2), 'edit')

    def test_text_typed_after_the_correction_stays_and_is_not_pasted_over_the_mark(self):
        self.open()
        self.select(2, self.CORRECTION)
        self.popup.verify_button.click()
        self.select(2, '打到一半')
        self.state.set_no_speech(wav(2), '第二段話', True)
        self.assertEqual(self.popup.edit.toPlainText(), '打到一半')
        self.select(3)
        self.send(verified=True)
        self.assertEqual(self.sent[-1][0], '第一段話 第三段話 ')
        self.assertEqual(self.labelled(2), 'silence')
        self.assertEqual(self.state.drafts[wav(2)], '打到一半')
        self.select(2)
        self.assertEqual(self.popup.edit.toPlainText(), '打到一半')

    def test_the_recognised_text_typed_back_survives_the_mark_and_its_undo(self):
        """The draft is then what an untouched box would show as long as the mark is there."""
        for looks_away in (False, True):
            with self.subTest(looks_away=looks_away):
                self.doCleanups()
                self.setUp()
                self.open()
                self.page.show()
                self.select(2, self.CORRECTION)
                self.popup.verify_button.click()
                self.select(2, '第二段話')
                self.state.set_no_speech(wav(2), '第二段話', True)
                if looks_away:
                    self.select(3)
                    self.state.reload()
                    self.select(2)
                self.state.set_no_speech(wav(2), '第二段話', False)
                self.assertEqual(self.popup.edit.toPlainText(), '第二段話')
                self.assertEqual(self.state.drafts.get(wav(2)), '第二段話')
                self.popup.verify_button.click()        # sent: no draft any more
                self.assertNotIn(wav(2), self.state.drafts)

    def test_text_typed_after_the_mark_is_sent(self):
        self.open()
        self.select(2, '打到一半')
        self.state.set_no_speech(wav(2), '第二段話', True)
        self.select(2, '其實有說話')
        self.select(3)
        self.send(verified=True)
        self.assertEqual(self.sent[-1][0], '第一段話 其實有說話 第三段話 ')
        self.assertEqual(self.labelled(2), 'edit')

    def test_a_marked_segment_that_is_also_excluded_is_not_pasted(self):
        self.corrected_then_marked()
        self.state.set_excluded(wav(2), True)
        self.select(3)
        self.send(verified=True)
        self.assertEqual(self.sent[-1][0], '第一段話 第三段話 ')

    def test_an_emptied_box_is_not_filled_again_by_a_new_dictation(self):
        self.open()
        self.select(2, '')
        self.record(('新的一句 ',), sid=None, minute=1)
        self.state.reload()
        self.assertEqual(self.popup.edit.toPlainText(), '')


class NothingIsDeleted(Case):
    def refused(self, keys, sent):
        self.assertEqual(keys, [('copy', sent), PASTE, ('copy', 'OLD')])
        self.assertEqual(len(self.rig.refusals), 1)
        self.assertEqual(len(self.rig.messages), 1)

    def refuses_to_replace(self, whole, **how):
        """Shift+Enter with the row shown corrected (it is the last segment, and `whole` ends with it):
        the corrected whole is pasted, and nothing is deleted."""
        self.popup.edit.setPlainText(self.popup.edit.toPlainText().strip() + '呢')
        self.refused(self.send(verified=True, **how), whole.rstrip() + '呢 ')

    def test_when_a_segment_was_deleted(self):
        self.open()
        self.state.delete(wav(1))
        self.refuses_to_replace('第二段話 第三段話 ')
        self.assertIn('請手動刪除原本的文字', self.rig.messages[0])
        self.send()
        self.assertIn('少了幾段', self.rig.messages[0])

    def test_when_a_middle_one_is_not_in_the_history(self):
        self.record(('甲 ', '丙 '), numbers=(1, 3))
        self.deliver(('甲 ', '乙 ', '丙 '))
        self.popup.open_popup()
        self.refuses_to_replace('甲 丙 ')

    def test_but_a_segment_that_failed_was_not_pasted_either(self):
        self.record(('甲 ', '丙 '), numbers=(1, 3))
        whole = self.deliver(('甲 ', '丙 '))
        self.popup.open_popup()
        self.popup.edit.setPlainText('丁')
        self.assertIn(backspaces(whole), self.send(verified=True))

    def test_when_the_user_typed_after_the_paste(self):
        whole = self.open()
        self.rig.key()
        self.refuses_to_replace(whole)

    def test_when_the_last_paste_was_another_session_with_the_same_text(self):
        whole = self.open()
        self.deliver(self.TEXTS, '20261225-080000-000')
        self.refuses_to_replace(whole)

    def test_when_nobody_said_which_session_was_pasted(self):
        whole = self.open()
        self.deliver(self.TEXTS, None)
        self.refuses_to_replace(whole)

    def test_when_a_newer_dictation_is_in_the_list(self):
        whole = self.open()
        self.record(('新的 ',), sid=None, minute=9)
        self.state.reload()
        self.select(3)
        self.refuses_to_replace(whole)

    def test_for_one_segment_of_a_pasted_whole(self):
        self.open()
        self.refuses_to_replace('第三段話 ', only_this=True)

    def test_when_it_is_too_long(self):
        whole = self.open(('長' * 600 + ' ', '話' * 600 + ' '))
        self.refuses_to_replace(whole)

    def test_while_the_session_is_still_going_on(self):
        self.record(self.TEXTS[:2])
        self.running = SessionBuffer(WINDOW)
        self.running.set_session_id(SID)
        self.deliver(('以前的話 ',), None)
        self.popup.open_popup()
        self.refuses_to_replace('第一段話 第二段話 ')
        self.assertEqual(self.send()[1:], [PASTE, ('copy', 'OLD')])
        self.assertIn('少了幾段', self.rig.messages[0])


class TheExactReplacement(unittest.TestCase):
    """#85: the guard of its own knows sessions too."""

    def setUp(self):
        self.last = LastPaste(monitor_ok=lambda: True)
        self.last.arm('甲 乙 ', WINDOW)
        self.last.note_session_paste(2, SID)

    def test_only_the_very_session_with_the_very_text(self):
        ask = self.last.exact_blocker
        self.assertIsNone(ask('甲 乙 ', WINDOW, 0, SID))
        self.assertEqual(ask('甲 乙 ', WINDOW, 0), 'text-mismatch')
        self.assertEqual(ask('甲 乙 ', WINDOW, 0, 'another'), 'text-mismatch')
        self.assertEqual(ask('甲 丙 ', WINDOW, 0, SID), 'text-mismatch')

    def test_after_it_was_replaced_in_place(self):
        self.last.replaced_in_place('甲 丁 ', WINDOW)
        self.last.mark_correction_of('甲 乙 ', SID, 2)
        self.assertEqual(self.last.expected_for('甲 乙 ', '甲 乙 '), '甲 丁 ')
        self.assertIsNone(self.last.exact_blocker('甲 丁 ', WINDOW, 0, SID))
        self.assertIn('disarmed', self.last.replace_blocker('甲 丁 ', WINDOW, 0, SID))


class Labels(Case):
    def test_shift_enter_confirms_only_the_selected_segment(self):
        self.open()
        self.select(1, '第一段化')
        self.select(2)
        self.send(verified=True)
        self.assertEqual(self.labels(), {(wav(1), 'edit', '第一段化'), (wav(2), 'accept', '第二段話'),
                                         (wav(3), 'weak', '第三段話')})
        self.assertEqual(self.state.drafts, {})
        self.assertEqual(self.state.statuses, {wav(1): 'edit', wav(2): 'accept', wav(3): 'weak'})

    def test_enter_confirms_none(self):
        self.open()
        self.send()
        self.assertEqual(self.labels(), {(wav(n), 'weak', text.strip())
                                         for n, text in enumerate(self.TEXTS, 1)})

    def test_a_segment_that_has_a_label_and_was_not_touched_gets_no_other(self):
        self.open()
        self.select(1, '第一段化')
        self.select(2)
        self.send()
        self.select(3, '第三段畫')
        self.send()
        self.assertEqual([row['wav'] for row in self.rows()], [wav(1), wav(3)])
        self.assertEqual({row['wav'] for row in self.rows('corrections-weak.jsonl')}, {wav(2), wav(3)})
        self.assertEqual(self.sent[-1][0], '第一段化 第二段話 第三段畫 ')

    def test_an_excluded_segment_gets_no_label_and_its_text_is_sent(self):
        self.open()
        self.state.set_excluded(wav(1), True)
        self.select(1, '第一段化')
        self.select(2)
        for _twice in range(2):
            self.send(verified=True)
            self.assertEqual(self.sent[-1][0], '第一段化 第二段話 第三段話 ')
        self.assertNotIn(wav(1), {name for name, *_rest in self.labels()})

    def test_labels_that_cannot_be_written_are_told_and_the_drafts_stay(self):
        self.open()
        self.select(1, '第一段化')
        self.select(2)
        with mock.patch.object(cpn, 'append_rows', side_effect=OSError('disk full')):
            self.send(verified=True)
        self.assertEqual(self.labels(), set())
        self.assertEqual([stage for _error, stage in self.reported], [error_log.LABEL])
        self.assertEqual(error_log.classify(*self.reported[0]), ('export', 'labels-not-saved'))
        self.assertEqual(self.state.drafts, {wav(1): '第一段化'})
        self.assertEqual(self.sent[-1][0], '第一段化 第二段話 第三段話 ')

    def test_one_that_fails_in_the_middle_leaves_no_label_at_all(self):
        self.open()
        self.select(1, '第一段化')
        self.select(3, '第三段畫')

        def protect(name, _directory):
            if name == wav(3):
                raise OSError('no link')
        with mock.patch.object(cpn, 'protect_labeled_wav', protect):
            self.send(verified=True)
        self.assertEqual(self.labels(), set())
        self.assertEqual(len(self.reported), 1)


class BeyondTheList(Case):
    def test_a_segment_past_the_limit_is_sent_as_it_was_recognised(self):
        self.limit = 1
        whole = self.open()
        self.assertEqual(len(self.state.entries), 1)
        self.assertEqual(self.popup.shortcuts.rows()[0][1], '貼上整段連續錄音')
        self.select(3, '第三段畫')
        self.assertEqual(self.send(verified=True)[:2],
                         [('copy', '第一段話 第二段話 第三段畫 '), backspaces(whole)])

    def test_or_with_the_correction_it_got_before(self):
        self.record(self.TEXTS)
        cpn.record_edit(wav(1), '第一段話', '第一段化')
        self.limit = 1
        self.deliver(self.TEXTS)
        self.popup.open_popup()
        self.send()
        self.assertEqual(self.sent[-1][0], '第一段化 第二段話 第三段話 ')
        self.assertEqual(len(self.rows()), 1)


class SingleDictationsAndThePage(Case):
    def key_table(self):
        return [text for _keys, text in self.popup.shortcuts.rows()[:2]]

    def test_a_session_of_one_segment_is_a_single_dictation(self):
        whole = self.open(('只有一段 ',))
        self.popup.edit.setPlainText('只有一句')
        self.assertEqual(self.key_table(), ['貼上修正後的文字', '確認，並取代上次貼上的內容'])
        self.popup.panel._prepare_record_menu(wav(1))
        self.assertFalse(self.popup.panel.only_this_action.isVisible())
        self.assertEqual(self.send(verified=True)[1:3], [backspaces(whole), PASTE])
        self.assertIsNone(self.sent[-1][1].session_id)

    def test_the_key_table_and_the_button_follow_the_selected_row(self):
        self.open()
        self.record(('單句 ',), sid=None, minute=1)
        self.state.reload()
        self.select(2)
        self.assertEqual(self.key_table(), ['貼上整段連續錄音', '取代整段連續錄音'])
        self.assertEqual(self.popup.verify_button.toolTip(), '只標註這一段，不貼上、不關閉')
        self.select(1, minute=1)
        self.assertEqual(self.key_table(), ['貼上修正後的文字', '確認，並取代上次貼上的內容'])
        self.assertEqual(self.popup.verify_button.toolTip(), '只標註，不貼上、不關閉')

    def test_the_page_labels_one_segment_as_before(self):
        self.record(self.TEXTS)
        self.page.show()
        self.state.reload()
        self.page._prepare_record_menu(wav(3))
        self.assertFalse(self.page.only_this_action.isVisible())
        self.assertEqual(self.page.verify_button.toolTip(), '只標註，不貼上、不關閉')
        self.page.edit.setPlainText('第三段畫')
        self.page.submit()
        self.assertEqual(self.labels(), {(wav(3), 'edit', '第三段畫')})


if __name__ == '__main__':
    unittest.main()
