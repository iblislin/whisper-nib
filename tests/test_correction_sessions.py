# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.5 item 26, the reading half: continuous sessions grouped in the correction list.

`recordings/sessions.tsv` (written by the continuous recorder, tests/test_session_sidecar.py)
tells which WAV is segment N of which session. The list -- in the popup AND the embedded 修正
page, through the one shared CorrectionState -- draws the rows of a session with a continuous
thin PRIMARY line on their left, and puts a small header 「連續錄音 HH:MM · N 段」 (English
"Continuous HH:MM · N segments"; one segment: 「連續錄音 HH:MM · 1 段」, "· 1 segment", #125)
before the session's top row (the list is newest first). A session of one row counts too. A
single take is unmarked. The header cannot be selected and the keyboard moves over it; a
missing or malformed sidecar is simply "everything is a single take".

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_correction_sessions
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
from i18n_support import back_to_source, use_language, zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui import correction_panel as cpn  # noqa: E402
from whisperwriter.ui import correction_popup as cp  # noqa: E402
from whisperwriter.audio_player import AudioPlayer  # noqa: E402
from test_correction_popup import FakeStream, WAV_NAMES, make_recordings  # noqa: E402
from label_writes import workers_done  # noqa: E402
from widget_support import close_and_delete  # noqa: E402
from whisperwriter.ui import theme  # noqa: E402

SID_A = '20261023-101400-100'      # three segments: WAV_NAMES[5], [6], [7]
SID_B = '20261023-100900-000'      # two segments: WAV_NAMES[1], [2]
SID_C = '20261023-101000-000'      # a session of which only one row is in the list: WAV_NAMES[10]

SIDECAR = [
    (WAV_NAMES[5], SID_A, 1, ''), (WAV_NAMES[6], SID_A, 2, '測試句子編號5 hello 5 '),
    (WAV_NAMES[7], SID_A, 3, '測試句子編號6 hello 6 '),
    (WAV_NAMES[1], SID_B, 1, ''), (WAV_NAMES[2], SID_B, 2, '測試句子編號1 hello 1 '),
    (WAV_NAMES[10], SID_C, 4, 'earlier'),
]


def write_sidecar(directory, rows=SIDECAR, raw=None):
    with open(os.path.join(directory, 'sessions.tsv'), 'wb') as f:
        if raw is not None:
            f.write(raw)
        else:
            for wav, sid, number, context in rows:
                f.write(f'{wav}\t{sid}\t{number}\t{context}\n'.encode())


class Env(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.addCleanup(workers_done)
        self.tmp = self._tmp.name
        patcher = mock.patch.dict(os.environ, {cpn.RECORDINGS_DIR_ENV: self.tmp,
                                               'APPDATA': os.path.join(self.tmp, 'appdata')})
        patcher.start()
        self.addCleanup(patcher.stop)
        make_recordings(self.tmp)


class ReadSessions(Env):
    def test_the_sidecar_maps_each_wav_to_its_session_segment_and_context(self):
        write_sidecar(self.tmp)
        got = cpn.read_sessions(WAV_NAMES)
        self.assertEqual(got[WAV_NAMES[6]],
                         cpn.SessionInfo(SID_A, 2, '測試句子編號5 hello 5 '))
        self.assertEqual(got[WAV_NAMES[1]], cpn.SessionInfo(SID_B, 1, ''))
        self.assertEqual(set(got), {w for w, *_ in SIDECAR})

    def test_a_wav_that_is_not_in_the_sidecar_is_a_single_take(self):
        write_sidecar(self.tmp)
        self.assertNotIn(WAV_NAMES[0], cpn.read_sessions(WAV_NAMES))

    def test_only_the_asked_wavs_are_returned(self):
        write_sidecar(self.tmp)
        self.assertEqual(set(cpn.read_sessions([WAV_NAMES[5]])), {WAV_NAMES[5]})

    def test_a_missing_sidecar_is_no_sessions(self):
        self.assertEqual(cpn.read_sessions(WAV_NAMES), {})

    def test_malformed_lines_are_skipped_and_good_ones_survive(self):
        with open(os.path.join(self.tmp, 'sessions.tsv'), 'wb') as f:
            f.write(b'garbage without tabs\n')
            f.write(f'{WAV_NAMES[5]}\t{SID_A}\tnot-a-number\tctx\n'.encode())
            f.write(f'{WAV_NAMES[6]}\t\t2\tctx\n'.encode())                  # no session id
            f.write(f'{WAV_NAMES[7]}\t{SID_A}\t0\tctx\n'.encode())            # numbers start at 1
            f.write(b'\xff\xfe\x00\x01 not utf-8 \xc3\x28\n')
            f.write(f'{WAV_NAMES[1]}\t{SID_B}\t1\tok\n'.encode())
            f.write(f'{WAV_NAMES[2]}\t{SID_B}\t2'.encode())                   # no context, no \n
        got = cpn.read_sessions(WAV_NAMES)
        self.assertEqual(got, {WAV_NAMES[1]: cpn.SessionInfo(SID_B, 1, 'ok'),
                               WAV_NAMES[2]: cpn.SessionInfo(SID_B, 2, '')})

    def test_a_sidecar_that_is_not_text_at_all_never_raises(self):
        write_sidecar(self.tmp, raw=bytes(range(256)) * 40)
        self.assertEqual(cpn.read_sessions(WAV_NAMES), {})

    def test_crlf_endings_are_tolerated(self):
        write_sidecar(self.tmp, raw=f'{WAV_NAMES[1]}\t{SID_B}\t1\tctx\r\n'.encode())
        self.assertEqual(cpn.read_sessions(WAV_NAMES)[WAV_NAMES[1]].context, 'ctx')

    def test_an_unreadable_sidecar_is_no_sessions(self):
        write_sidecar(self.tmp)
        with mock.patch('builtins.open', side_effect=PermissionError('no')):
            self.assertEqual(cpn.read_sessions(WAV_NAMES), {})

    def test_the_state_reads_it_on_every_reload(self):
        state = cpn.CorrectionState()
        state.reload()
        self.assertEqual(state.sessions, {})
        write_sidecar(self.tmp)
        state.reload()
        self.assertEqual(state.sessions[WAV_NAMES[5]].session_id, SID_A)

    def test_a_malformed_sidecar_does_not_break_the_state(self):
        write_sidecar(self.tmp, raw=b'\x00\x01\x02')
        state = cpn.CorrectionState()
        state.reload()
        self.assertEqual(len(state.entries), 12)
        self.assertEqual(state.sessions, {})


class Layout(unittest.TestCase):
    """cpn.session_layout(entries, sessions): the list rows, headers included."""
    def entries(self, n):
        return [(f'w{i}.wav', f'text {i} ') for i in range(n)]

    def info(self, sid, number):
        return cpn.SessionInfo(sid, number, '')

    def test_without_sessions_every_entry_is_a_plain_row(self):
        rows = cpn.session_layout(self.entries(3), {})
        self.assertEqual(rows, [('entry', 0, False), ('entry', 1, False), ('entry', 2, False)])

    def test_two_neighbouring_segments_get_a_header_and_the_line(self):
        sessions = {'w1.wav': self.info('S', 2), 'w2.wav': self.info('S', 1)}
        rows = cpn.session_layout(self.entries(4), sessions)
        self.assertEqual(rows, [('entry', 0, False), ('header', 'S', 2), ('entry', 1, True),
                                ('entry', 2, True), ('entry', 3, False)])

    def test_the_header_counts_the_segments_shown(self):
        sessions = {f'w{i}.wav': self.info('S', 4 - i) for i in range(4)}
        rows = cpn.session_layout(self.entries(4), sessions)
        self.assertEqual(rows[0], ('header', 'S', 4))

    def test_one_visible_segment_gets_a_header_and_the_line(self):
        sessions = {'w1.wav': self.info('S', 4)}
        rows = cpn.session_layout(self.entries(3), sessions)
        self.assertEqual(rows, [('entry', 0, False), ('header', 'S', 1), ('entry', 1, True),
                                ('entry', 2, False)])

    def test_a_wav_outside_the_sidecar_next_to_a_group_stays_plain(self):
        sessions = {'w0.wav': self.info('S', 2), 'w1.wav': self.info('S', 1)}
        rows = cpn.session_layout(self.entries(3), sessions)
        self.assertEqual(rows, [('header', 'S', 2), ('entry', 0, True), ('entry', 1, True),
                                ('entry', 2, False)])

    def test_two_sessions_next_to_each_other_are_two_groups(self):
        sessions = {'w0.wav': self.info('B', 2), 'w1.wav': self.info('B', 1),
                    'w2.wav': self.info('A', 2), 'w3.wav': self.info('A', 1)}
        rows = cpn.session_layout(self.entries(4), sessions)
        self.assertEqual([r for r in rows if r[0] == 'header'], [('header', 'B', 2), ('header', 'A', 2)])
        self.assertEqual(rows[0], ('header', 'B', 2))
        self.assertEqual(rows[3], ('header', 'A', 2))

    def test_a_take_between_two_segments_of_one_session_splits_the_run(self):
        # Never produced by the recorder; if the files say so, a run is what is adjacent. Each
        # side is a run of one, so each is labelled on its own (#125), and the take is plain.
        sessions = {'w0.wav': self.info('S', 3), 'w2.wav': self.info('S', 2)}
        rows = cpn.session_layout(self.entries(3), sessions)
        self.assertEqual(rows, [('header', 'S', 1), ('entry', 0, True), ('entry', 1, False),
                                ('header', 'S', 1), ('entry', 2, True)])

    def test_every_entry_appears_once_and_in_order(self):
        sessions = {'w1.wav': self.info('S', 2), 'w2.wav': self.info('S', 1)}
        rows = cpn.session_layout(self.entries(5), sessions)
        self.assertEqual([i for kind, i, _ in rows if kind == 'entry'], list(range(5)))


class Header(unittest.TestCase):
    def test_zh_tw_text(self):
        self.assertEqual(cpn.session_header('20261023-101400-100', 3), '連續錄音 10:14 · 3 段')

    def test_zh_tw_text_for_one_segment(self):
        self.assertEqual(cpn.session_header('20261023-101400-100', 1), '連續錄音 10:14 · 1 段')

    def test_zh_tw_text_for_two_segments(self):
        self.assertEqual(cpn.session_header('20261023-101400-100', 2), '連續錄音 10:14 · 2 段')

    def test_the_time_is_the_start_of_the_session(self):
        self.assertTrue(cpn.session_header('20261206-090500-001', 2).startswith('連續錄音 09:05'))

    def test_an_id_that_is_not_a_time_shows_dashes(self):
        self.assertEqual(cpn.session_header('weird', 2), '連續錄音 --:-- · 2 段')


class HeaderInEnglish(unittest.TestCase):
    def setUp(self):
        back_to_source()
        self.addCleanup(use_language, 'zh_TW')

    def test_english_text(self):
        self.assertEqual(cpn.session_header('20261023-101400-100', 3),
                         'Continuous 10:14 · 3 segments')

    def test_english_text_for_one_segment_is_singular(self):
        self.assertEqual(cpn.session_header('20261023-101400-100', 1),
                         'Continuous 10:14 · 1 segment')

    def test_english_text_for_two_segments_is_plural(self):
        self.assertEqual(cpn.session_header('20261023-101400-100', 2),
                         'Continuous 10:14 · 2 segments')


class Case(Env):
    def setUp(self):
        super().setUp()
        write_sidecar(self.tmp)
        patcher = mock.patch.object(cp, 'active_window_id', lambda: '0xACTIVE')
        patcher.start()
        self.addCleanup(patcher.stop)
        factory = lambda samplerate, channels, callback: FakeStream(samplerate, channels, callback)  # noqa: E731
        self.state = cpn.CorrectionState()
        self.panel = cpn.CorrectionPanel(state=self.state, pastes=False, shortcuts=False,
                                         player=AudioPlayer(stream_factory=factory))
        self.popup = cp.CorrectionPopup(player=AudioPlayer(stream_factory=factory), state=self.state)
        self.addCleanup(close_and_delete, self.popup)
        self.addCleanup(close_and_delete, self.panel)

    def show(self):
        self.panel.show()
        self.state.reload()
        APP.processEvents()

    def texts(self):
        return [self.panel.list.item(r).text() for r in range(self.panel.list.count())]

    def selected_wav(self):
        return self.panel._shown_wav

    def row_of(self, wav):
        index = [w for w, _ in self.state.entries].index(wav)
        return self.panel._row_of_entry(index)

    # newest first: entry i is WAV_NAMES[11 - i]; with the headers the list reads
    #   e11 [H C] e10 e9 e8 [H A] e7 e6 e5 e4 e3 [H B] e2 e1 e0
    # ('C' is the one-row session of SID_C, #125; its header says 1 segment.)
    EXPECTED = [11, 'C', 10, 9, 8, 'A', 7, 6, 5, 4, 3, 'B', 2, 1, 0]


class GroupedList(Case):
    def test_headers_stand_before_the_top_row_of_each_session(self):
        self.show()
        self.assertEqual(self.panel.list.count(), 15)
        for row, expected in enumerate(self.EXPECTED):
            text = self.panel.list.item(row).text()
            if expected == 'A':
                self.assertEqual(text, '連續錄音 10:14 · 3 段')
            elif expected == 'B':
                self.assertEqual(text, '連續錄音 10:09 · 2 段')
            elif expected == 'C':
                self.assertEqual(text, '連續錄音 10:10 · 1 段')
            else:
                self.assertIn(f'hello {expected}', text)

    def test_a_session_with_one_row_has_a_header_and_a_single_take_has_none(self):
        self.show()
        headers = [self.panel.list.item(r).text() for r in range(15)
                   if self.panel.list.item(r).text().startswith('連續錄音')]
        self.assertEqual(headers, ['連續錄音 10:10 · 1 段', '連續錄音 10:14 · 3 段',
                                   '連續錄音 10:09 · 2 段'])
        # the one-row session's row carries the line (WAV_NAMES[10] = row 2); singles do not
        self.assertTrue(self.panel.list.item(2).data(cpn.GROUP_ROLE))
        self.assertFalse(self.panel.list.item(0).data(cpn.GROUP_ROLE))
        self.assertFalse(self.panel.list.item(14).data(cpn.GROUP_ROLE))

    def test_the_state_entries_stay_the_plain_history(self):
        self.show()
        self.assertEqual([w for w, _ in self.state.entries], list(reversed(WAV_NAMES)))

    def test_the_header_is_neither_selectable_nor_enabled(self):
        self.show()
        item = self.panel.list.item(5)              # the header of session A
        self.assertFalse(item.flags() & Qt.ItemIsSelectable)
        self.assertFalse(item.flags() & Qt.ItemIsEnabled)

    def test_the_rows_keep_their_height_so_the_list_still_shows_exactly_ten(self):
        self.show()
        heights = {self.panel.list.item(r).sizeHint().height() for r in range(15)}
        self.assertEqual(heights, {self.panel.row_px()})
        self.assertEqual(self.panel.list.viewport().height(), cpn.VISIBLE_ROWS * self.panel.row_px())

    def test_the_popup_shows_the_same_groups(self):
        self.show()
        self.popup.open_popup()
        APP.processEvents()
        self.assertEqual([self.popup.list.item(r).text() for r in range(self.popup.list.count())],
                         self.texts())

    def test_without_a_sidecar_the_list_is_the_plain_list(self):
        os.remove(os.path.join(self.tmp, 'sessions.tsv'))
        self.show()
        self.assertEqual(self.panel.list.count(), 12)
        self.assertFalse(any(t.startswith('連續錄音') for t in self.texts()))

    def test_a_malformed_sidecar_gives_the_plain_list(self):
        write_sidecar(self.tmp, raw=b'\xff\x00 broken\nlines\twith\ttabs\n')
        self.show()
        self.assertEqual(self.panel.list.count(), 12)

    def test_a_new_dictation_keeps_the_selection_across_the_headers(self):
        self.show()
        self.panel.list.setCurrentRow(self.row_of(WAV_NAMES[6]))
        with open(os.path.join(self.tmp, 'index.tsv'), 'a', encoding='utf-8') as f:
            f.write('20261023-101599-123.wav\t1.50\tbrand new dictation \n')
        self.state.reload()
        APP.processEvents()
        self.assertEqual(self.selected_wav(), WAV_NAMES[6])
        self.assertEqual(self.panel.list.currentRow(), self.row_of(WAV_NAMES[6]))
        self.assertEqual(self.panel.list.count(), 16)


class Selection(Case):
    def test_the_newest_row_is_selected_on_open(self):
        self.show()
        self.assertEqual(self.panel.list.currentRow(), 0)
        self.assertEqual(self.selected_wav(), WAV_NAMES[11])

    def test_down_skips_the_header_and_up_comes_back_over_it(self):
        self.show()
        self.panel.list.setCurrentRow(4)                  # e8, just above the header of A
        self.panel.list.setFocus()
        QTest.keyClick(self.panel.list, Qt.Key_Down)
        self.assertEqual(self.selected_wav(), WAV_NAMES[7])
        self.assertEqual(self.panel.list.currentRow(), 6)
        QTest.keyClick(self.panel.list, Qt.Key_Up)
        self.assertEqual(self.selected_wav(), WAV_NAMES[8])
        self.assertEqual(self.panel.list.currentRow(), 4)

    def test_keys_skip_the_header_of_a_one_row_session_both_ways(self):
        self.show()
        self.panel.list.setFocus()
        self.assertEqual(self.selected_wav(), WAV_NAMES[11])
        QTest.keyClick(self.panel.list, Qt.Key_Down)      # over the header of C (row 1)
        self.assertEqual(self.selected_wav(), WAV_NAMES[10])
        self.assertEqual(self.panel.list.currentRow(), 2)
        QTest.keyClick(self.panel.list, Qt.Key_Up)        # and back over it
        self.assertEqual(self.selected_wav(), WAV_NAMES[11])
        self.assertEqual(self.panel.list.currentRow(), 0)

    def test_walking_down_visits_every_entry_once_in_order(self):
        self.show()
        self.panel.list.setFocus()
        seen = [self.selected_wav()]
        for _ in range(11):
            QTest.keyClick(self.panel.list, Qt.Key_Down)
            seen.append(self.selected_wav())
        self.assertEqual(seen, list(reversed(WAV_NAMES)))
        QTest.keyClick(self.panel.list, Qt.Key_Down)       # the end: nothing further
        self.assertEqual(self.selected_wav(), WAV_NAMES[0])

    def test_the_edit_box_follows_the_selection_over_a_header(self):
        self.show()
        self.panel.list.setCurrentRow(4)
        self.panel.list.setFocus()
        QTest.keyClick(self.panel.list, Qt.Key_Down)
        self.assertEqual(self.panel.edit.toPlainText(), '測試句子編號7 hello 7')

    def test_alt_down_and_up_from_the_text_box_step_over_the_header(self):
        self.show()
        self.panel.list.setCurrentRow(4)
        self.panel.edit.setFocus()
        self.panel._step_row(1)
        self.assertEqual(self.selected_wav(), WAV_NAMES[7])
        self.panel._step_row(-1)
        self.assertEqual(self.selected_wav(), WAV_NAMES[8])
        self.assertIs(self.panel.focusWidget(), self.panel.edit)

    def test_alt_up_at_the_top_and_alt_down_at_the_bottom_stay_put(self):
        self.show()
        self.panel._step_row(-1)
        self.assertEqual(self.selected_wav(), WAV_NAMES[11])
        self.panel.list.setCurrentRow(self.panel.list.count() - 1)
        self.panel._step_row(1)
        self.assertEqual(self.selected_wav(), WAV_NAMES[0])

    def test_home_and_end_land_on_entries(self):
        self.show()
        self.panel.list.setFocus()
        QTest.keyClick(self.panel.list, Qt.Key_End)
        self.assertEqual(self.selected_wav(), WAV_NAMES[0])
        QTest.keyClick(self.panel.list, Qt.Key_Home)
        self.assertEqual(self.selected_wav(), WAV_NAMES[11])

    def test_clicking_a_header_changes_nothing(self):
        self.show()
        self.panel.list.setCurrentRow(4)
        APP.processEvents()
        rect = self.panel.list.visualItemRect(self.panel.list.item(5))
        QTest.mouseClick(self.panel.list.viewport(), Qt.LeftButton, Qt.NoModifier, rect.center())
        self.assertEqual(self.panel.list.currentRow(), 4)
        self.assertEqual(self.selected_wav(), WAV_NAMES[8])

    def test_code_that_lands_on_a_header_is_moved_to_the_top_row_below_it(self):
        self.show()
        self.panel.list.setCurrentRow(5)            # the header of session A
        self.assertEqual(self.panel.list.currentRow(), 6)
        self.assertEqual(self.selected_wav(), WAV_NAMES[7])

    def test_a_row_below_a_header_can_still_be_clicked(self):
        self.show()
        rect = self.panel.list.visualItemRect(self.panel.list.item(7))
        QTest.mouseClick(self.panel.list.viewport(), Qt.LeftButton, Qt.NoModifier, rect.center())
        self.assertEqual(self.selected_wav(), WAV_NAMES[6])

    def test_a_label_lands_on_the_selected_entry_not_a_shifted_one(self):
        self.show()
        self.panel.list.setCurrentRow(self.row_of(WAV_NAMES[6]))
        self.panel.edit.setPlainText('corrected inside the session')
        self.panel.verify_button.click()
        self.assertEqual(self.state.statuses, {WAV_NAMES[6]: 'edit'})
        workers_done()
        self.assertEqual(self.panel.list.item(self.row_of(WAV_NAMES[6])).data(Qt.UserRole), 'edit')
        self.assertEqual(self.panel.committed.toPlainText(),
                         self.state.display_text(WAV_NAMES[6], dict(self.state.entries)[WAV_NAMES[6]]))
        for row in range(self.panel.list.count()):
            if row != self.row_of(WAV_NAMES[6]):
                self.assertNotEqual(self.panel.list.item(row).data(Qt.UserRole), 'edit', row)

    def test_a_label_set_elsewhere_shows_on_the_right_row(self):
        self.show()
        wav = WAV_NAMES[5]
        self.state.set_label(wav, 'accept', 'x')
        self.assertEqual(self.panel.list.item(self.row_of(wav)).data(Qt.UserRole), 'accept')


class OneRowSessionOnTop(Env):
    """#125: the newest take is the only row of its session. The list opens on that entry,
    with the session's header above it, never on the header."""
    def setUp(self):
        super().setUp()
        write_sidecar(self.tmp, rows=[(WAV_NAMES[11], SID_C, 1, '')])
        patcher = mock.patch.object(cp, 'active_window_id', lambda: '0xACTIVE')
        patcher.start()
        self.addCleanup(patcher.stop)
        factory = lambda samplerate, channels, callback: FakeStream(samplerate, channels, callback)  # noqa: E731
        self.state = cpn.CorrectionState()
        self.panel = cpn.CorrectionPanel(state=self.state, pastes=False, shortcuts=False,
                                         player=AudioPlayer(stream_factory=factory))
        self.addCleanup(close_and_delete, self.panel)

    def show(self):
        self.panel.show()
        self.state.reload()
        APP.processEvents()

    def test_the_header_stands_above_the_newest_entry(self):
        self.show()
        self.assertEqual(self.panel.list.count(), 13)     # 12 entries and one header
        self.assertEqual(self.panel.list.item(0).text(), '連續錄音 10:10 · 1 段')
        self.assertTrue(self.panel.list.item(1).data(cpn.GROUP_ROLE))

    def test_the_list_opens_on_the_entry_not_the_header(self):
        self.show()
        self.assertEqual(self.panel.list.currentRow(), 1)
        self.assertEqual(self.panel._shown_wav, WAV_NAMES[11])
        self.assertFalse(self.panel.list.item(0).isSelected())
        self.assertIn('hello 11', self.panel.list.item(1).text())


class Drawing(Case):
    """The left line: PRIMARY, thin, continuous over the rows of a session, absent elsewhere."""
    def image(self):
        self.show()
        self.panel.list.verticalScrollBar().setValue(0)
        self.panel.show()
        APP.processEvents()
        return self.panel.list.viewport().grab().toImage()

    def left_edge(self, image, row, x=0):
        rect = self.panel.list.visualItemRect(self.panel.list.item(row))
        return [QColor(image.pixel(x, y)) for y in range(rect.top(), rect.bottom() + 1)]

    def test_the_rows_of_a_session_carry_a_primary_line_on_their_left(self):
        image = self.image()
        primary = QColor(theme.PRIMARY)
        for row in (6, 7, 8):                           # e7 e6 e5 of session A
            colours = self.left_edge(image, row)
            self.assertTrue(all(c.rgb() == primary.rgb() for c in colours), row)

    def test_a_one_row_session_carries_the_line_too(self):
        image = self.image()
        primary = QColor(theme.PRIMARY)
        self.assertTrue(all(c.rgb() == primary.rgb() for c in self.left_edge(image, 2)))   # e10

    def test_the_line_is_continuous_from_the_first_row_to_the_last(self):
        image = self.image()
        top = self.panel.list.visualItemRect(self.panel.list.item(6)).top()
        bottom = self.panel.list.visualItemRect(self.panel.list.item(8)).bottom()
        primary = QColor(theme.PRIMARY).rgb()
        self.assertEqual([y for y in range(top, bottom + 1) if QColor(image.pixel(0, y)).rgb() != primary], [])

    def test_the_line_is_thin_and_a_theme_length(self):
        image = self.image()
        primary = QColor(theme.PRIMARY).rgb()
        rect = self.panel.list.visualItemRect(self.panel.list.item(7))
        y = (rect.top() + rect.bottom()) // 2
        run = 0
        while QColor(image.pixel(run, y)).rgb() == primary:
            run += 1
        self.assertEqual(run, theme.scaled(theme.SESSION_LINE_PX, self.panel._base_px))
        self.assertLessEqual(run, self.panel.row_px() // 4)

    def test_single_takes_and_headers_have_no_line(self):
        image = self.image()
        primary = QColor(theme.PRIMARY).rgb()
        for row in (0, 1, 3, 4, 5, 9, 10, 11, 14):     # singles, and the three headers (1, 5, 11)
            colours = self.left_edge(image, row)
            self.assertFalse(any(c.rgb() == primary for c in colours), row)

    def test_the_other_session_has_its_own_line(self):
        image = self.image()
        self.panel.list.verticalScrollBar().setValue(self.panel.list.verticalScrollBar().maximum())
        APP.processEvents()
        image = self.panel.list.viewport().grab().toImage()      # the last ten rows: 5..14
        primary = QColor(theme.PRIMARY).rgb()
        for row in (12, 13):
            self.assertTrue(all(c.rgb() == primary for c in self.left_edge(image, row)), row)

    def test_a_selected_row_keeps_its_line(self):
        self.show()
        self.panel.list.setCurrentRow(6)
        image = self.image()
        self.assertEqual(self.panel.list.currentRow(), 6)
        primary = QColor(theme.PRIMARY).rgb()
        self.assertTrue(all(c.rgb() == primary for c in self.left_edge(image, 6)))

    def test_the_header_text_is_a_theme_size_and_colour_not_a_literal(self):
        self.assertEqual(theme.SESSION_HEADER_FONT_EM, 0.85714286)
        self.assertEqual(theme.SESSION_HEADER_TEXT, theme.HINT_TEXT)


if __name__ == '__main__':
    unittest.main()
