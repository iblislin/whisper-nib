# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Headless tests for the correction popup and its IPC path.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python tests/test_correction_popup.py

Every test points WHISPER_RECORDINGS_DIR at a temp dir holding synthetic text, so the
real recordings/ (the user's voice and dictation) is never read or written. DISPLAY must
still be set: input_simulation imports pynput, which connects to X at import time.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import wave

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
from button_form import is_labeled, wrong_forms  # noqa: E402
from widget_support import close_and_delete  # noqa: E402
zh_tw_module(globals())   # rc.4 wave F: these tests pin the zh-TW wording, now the translation
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from unittest import mock

from PySide6.QtCore import QObject, QPoint, QRect, QSize, Qt
from PySide6.QtNetwork import QLocalServer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

from whispernib.ui import correction_panel as cpn
from whispernib.ui import correction_popup as cp
from whispernib.audio_player import AudioPlayer
from label_writes import workers_done
from wait_support import assert_within, wait_out_timers

APP = QApplication.instance() or QApplication(sys.argv)

WAV_NAMES = [f'20261023-1015{i:02d}-123.wav' for i in range(12)]


def write_wav(path, frames=160):
    with wave.open(path, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b'\x00\x00' * frames)


class FakeStream:
    """Stands in for sounddevice.RawOutputStream: nothing reaches a sound card."""
    def __init__(self, samplerate, channels, callback):
        self.samplerate, self.channels, self.callback = samplerate, channels, callback
        self.started = self.closed = False

    def start(self):
        self.started = True

    def stop(self):
        pass

    def close(self):
        self.closed = True


def make_recordings(tmp, n_lines=12, wavs_for=(10, 11)):
    """Synthetic index.tsv in the real 3-field format, trailing space included."""
    with open(os.path.join(tmp, 'index.tsv'), 'w', encoding='utf-8') as f:
        for i in range(n_lines):
            f.write(f'{WAV_NAMES[i]}\t1.50\t測試句子編號{i} hello {i} \n')
    for i in wavs_for:
        write_wav(os.path.join(tmp, WAV_NAMES[i]))


def read_jsonl(path):
    """The rows of a label file, with every label given so far (#373)."""
    workers_done()
    if not os.path.exists(path):
        return []
    with open(path, encoding='utf-8') as f:
        return [json.loads(line) for line in f if line.strip()]


class PopupCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        os.environ[cp.RECORDINGS_DIR_ENV] = self.tmp
        # The popup remembers its position under %APPDATA%\WhisperWriter: keep that out of
        # the real ~/.config/WhisperWriter.
        self._orig_appdata = os.environ.get('APPDATA')
        self.appdata = os.path.join(self.tmp, 'appdata')
        os.environ['APPDATA'] = self.appdata
        make_recordings(self.tmp)
        self._orig_active = cp.active_window_id
        cp.active_window_id = lambda: '0xACTIVE'
        # Playback never opens a real audio device: the player gets fake output streams.
        self.streams = []
        self.player = AudioPlayer(stream_factory=self._fake_stream)
        # as on Windows, where the position is remembered (#258); the fixed window of the other
        # systems is in tests/test_correction_window.py
        with mock.patch.object(cp, 'FREE_SIZE', True):
            self.popup = cp.CorrectionPopup(player=self.player)
        self.pasted = []
        self.popup.paste_requested.connect(lambda text, target: self.pasted.append((text, target)))

    def open_with_its_clip(self):
        self.popup.open_popup()
        workers_done()

    def tearDown(self):
        close_and_delete(self.popup)
        workers_done()
        cp.active_window_id = self._orig_active
        os.environ.pop(cp.RECORDINGS_DIR_ENV, None)
        if self._orig_appdata is None:
            os.environ.pop('APPDATA', None)
        else:
            os.environ['APPDATA'] = self._orig_appdata
        self._tmp.cleanup()

    def _fake_stream(self, samplerate, channels, callback):
        stream = FakeStream(samplerate, channels, callback)
        self.streams.append(stream)
        return stream

    def corrections(self):
        return read_jsonl(os.path.join(self.tmp, 'corrections.jsonl'))

    def weak(self):
        return read_jsonl(os.path.join(self.tmp, 'corrections-weak.jsonl'))

    def wait_paste(self, count=1):
        """Until the popup has handed `count` texts over (it does so PASTE_DELAY_MS after the
        submit), instead of looking after a fixed PASTE_DELAY_MS + 150 ms."""
        assert_within(self, lambda: len(self.pasted) >= count, f'{count} delayed paste(s)')

    def wait_no_paste(self):
        """For a test that says NOTHING was pasted: runs until a timer of the paste delay, started
        now, has fired. A paste the submit scheduled (a timer of that length started earlier)
        has therefore run already; the positive control is every test that calls wait_paste."""
        wait_out_timers(self, cp.PASTE_DELAY_MS, 'a scheduled paste')

    def wait_exactly_one_paste(self):
        """One paste, and no second one behind it (once the list fired its Enter twice, #187)."""
        self.wait_paste()
        self.wait_no_paste()

    # -- opening -----------------------------------------------------------

    def test_open_lists_ten_newest_first_and_focuses_text(self):
        self.popup.open_popup()
        self.assertEqual(self.popup.list.count(), 12)  # all 12 fixture lines (cap is 100)
        self.assertEqual(self.popup.list.currentRow(), 0)
        newest = '測試句子編號11 hello 11'  # single trailing space stripped
        self.assertEqual(self.popup.edit.toPlainText(), newest)
        # Unlabelled rows lead with the blank status column (three U+3000).
        self.assertTrue(self.popup.list.item(0).text().startswith('10:15  測試句子編號11'))
        self.assertIs(self.popup.focusWidget(), self.popup.edit)
        self.assertEqual(self.popup.edit.textCursor().position(), len(newest))
        self.assertEqual(self.popup._prev, '0xACTIVE')  # recorded before show

    def spot_at(self, x, y):
        """Where the first open puts the frame for a pointer at (x, y): POINTER_INSET up-left of
        it, below the title bar, whose height only the style knows so far. The offscreen test
        screen is small, so the popup may be clamped up and left to stay on it."""
        screen = QApplication.primaryScreen().availableGeometry()
        title = self.popup.style().pixelMetric(cp.QStyle.PM_TitleBarHeight)
        return (max(screen.left(), min(x - cp.POINTER_INSET,
                                       screen.right() - self.popup.width() + 1)),
                max(screen.top(), min(y - cp.POINTER_INSET - title,
                                      screen.bottom() - self.popup.height() - title + 1)))

    def test_pointer_is_inside_popup(self):
        from PySide6.QtGui import QCursor
        screen = QApplication.primaryScreen().availableGeometry()
        # Mid-screen: top-left sits POINTER_INSET up-left of the pointer.
        QCursor.setPos(100, 100)
        self.popup.open_popup()
        self.assertEqual((self.popup.x(), self.popup.y()), self.spot_at(100, 100))
        self.assertTrue(self.popup.geometry().contains(QCursor.pos()))
        self.settle()       # from now on it knows the size of its frame
        self.popup.close()
        # Bottom-right corner: clamped onto the screen, pointer still inside.
        QCursor.setPos(screen.right() - 2, screen.bottom() - 2)
        self.popup.open_popup()
        self.assertTrue(screen.contains(self.popup.geometry()))
        self.assertTrue(self.popup.geometry().contains(QCursor.pos()))

    def test_read_recent_skips_junk(self):
        with open(os.path.join(self.tmp, 'index.tsv'), 'a', encoding='utf-8') as f:
            f.write('garbage line without tabs\n')
            f.write(f'{WAV_NAMES[0]}\t1.0\t   \n')  # blank dictation
        entries = cp.read_recent()
        self.assertEqual(len(entries), 12)  # the 12 good lines; both junk lines skipped
        self.assertEqual(entries[0][0], WAV_NAMES[11])

    # -- (a) edit ----------------------------------------------------------

    def test_edit_then_enter_records_label_links_wav_and_pastes(self):
        self.popup.open_popup()
        self.popup.edit.setPlainText('已經修正的句子 fixed')
        QTest.keyClick(self.popup.edit, Qt.Key_Return)
        self.wait_paste()
        rows = self.corrections()
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row['wav'], WAV_NAMES[11])
        self.assertEqual(row['draft'], '測試句子編號11 hello 11')
        self.assertEqual(row['corrected'], '已經修正的句子 fixed')
        self.assertEqual((row['action'], row['source']), ('edit', 'inline'))
        self.assertRegex(row['ts'], r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00$')
        src = os.path.join(self.tmp, WAV_NAMES[11])
        dst = os.path.join(self.tmp, 'labeled', WAV_NAMES[11])
        self.assertTrue(os.path.exists(dst))
        self.assertEqual(os.stat(src).st_ino, os.stat(dst).st_ino)
        self.assertEqual(self.weak(), [])
        self.assertEqual(self.pasted, [('已經修正的句子 fixed', '0xACTIVE')])
        # Stays open after submitting (user, 2026-10-23), with the new label shown.
        self.assertTrue(self.popup.isVisible())
        self.assertEqual(self.popup.list.item(0).data(Qt.UserRole), 'edit')

    def test_the_top_box_always_shows_the_recognised_text(self):
        # #106: whether a row was submitted is the list's status icon; the read-only box is the
        # recognition of every row, with no "not submitted yet" placeholder.
        with open(os.path.join(self.tmp, 'corrections.jsonl'), 'w', encoding='utf-8') as f:
            f.write(json.dumps({'wav': WAV_NAMES[10], 'action': 'edit',
                                'corrected': '先前送出的修正'}, ensure_ascii=False) + '\n')
            f.write(json.dumps({'wav': WAV_NAMES[9], 'action': 'exclude',
                                'corrected': None}) + '\n')
        self.popup.open_popup()
        self.assertTrue(self.popup.committed.isReadOnly())
        self.assertEqual(self.popup.committed.placeholderText(), '')
        for row, index in ((0, 11), (1, 10), (2, 9)):       # new, submitted earlier, excluded
            self.popup.list.setCurrentRow(row)
            self.assertEqual(self.popup.committed.toPlainText(),
                             f'測試句子編號{index} hello {index}')
        # the correction box below starts from what was submitted earlier, else the recognition
        self.popup.list.setCurrentRow(1)
        self.assertEqual(self.popup.edit.toPlainText(), '先前送出的修正')
        self.popup.list.setCurrentRow(2)
        self.assertEqual(self.popup.edit.toPlainText(), '測試句子編號9 hello 9')   # excluded: none
        # Submitting row 0 leaves the recognition on top, and the popup stays open.
        self.popup.list.setCurrentRow(0)
        self.popup.edit.setPlainText('剛剛送出的版本')
        QTest.keyClick(self.popup.edit, Qt.Key_Return)
        self.wait_paste()
        self.assertEqual(self.popup.committed.toPlainText(), '測試句子編號11 hello 11')

    def test_label_button_leaves_the_recognition_on_top(self):
        self.popup.open_popup()
        QTest.mouseClick(self.popup.verify_button, Qt.LeftButton)
        self.assertEqual(self.popup.committed.toPlainText(), '測試句子編號11 hello 11')

    def test_enter_on_the_list_pastes_once_although_it_fires_twice(self):
        self.popup.open_popup()
        self.popup.list.setFocus()
        QTest.keyClick(self.popup.list, Qt.Key_Return)
        self.wait_exactly_one_paste()
        self.assertEqual(len(self.pasted), 1)

    def test_a_weak_enter_does_not_downgrade_a_strong_label_on_screen(self):
        self.popup.open_popup()
        QTest.keyClick(self.popup.edit, Qt.Key_Return, Qt.ShiftModifier)   # accept
        self.popup._last_submit = 0.0                                      # skip debounce
        QTest.keyClick(self.popup.edit, Qt.Key_Return)                     # weak
        self.wait_exactly_one_paste()
        workers_done()          # a row shows a label once it is saved (#373)
        self.assertEqual(self.popup.list.item(0).data(Qt.UserRole), 'accept')

    def test_toggle_opens_refocuses_and_closes(self):
        self.popup.toggle()
        self.assertTrue(self.popup.isVisible())
        # Open but not the active window (focus went to the target after a paste):
        # toggle pulls focus back and retargets, instead of closing.
        self.popup.isActiveWindow = lambda: False
        cp.active_window_id = lambda: '0xNEWTARGET'
        self.popup.toggle()
        self.assertTrue(self.popup.isVisible())
        self.assertEqual(self.popup._prev, '0xNEWTARGET')
        self.popup.isActiveWindow = lambda: True
        self.popup.toggle()
        self.assertFalse(self.popup.isVisible())

    def test_toggle_closes_when_the_window_system_says_the_popup_is_active(self):
        # Maintainer 2026-12-14: with fcitx5's Chinese input on in the edit box, Mod4+q needed
        # two presses. The window manager's key grab makes Qt see the popup inactive for that
        # moment, while the window system's active window is still the popup itself.
        self.popup.toggle()
        self.assertTrue(self.popup.isVisible())
        self.popup.isActiveWindow = lambda: False
        own = str(int(self.popup.winId()))
        cp.active_window_id = lambda: own
        self.popup.toggle()
        self.assertFalse(self.popup.isVisible())

    def test_edit_without_wav_still_records(self):
        self.popup.open_popup()
        self.popup.list.setCurrentRow(3)  # wav for this row does not exist
        self.popup.edit.setPlainText('changed')
        QTest.keyClick(self.popup.edit, Qt.Key_Return)
        self.wait_paste()
        self.assertEqual(len(self.corrections()), 1)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, 'labeled', WAV_NAMES[8])))

    def test_ctrl_enter_inserts_newline_and_does_not_submit(self):
        self.popup.open_popup()
        QTest.keyClick(self.popup.edit, Qt.Key_Return, Qt.ControlModifier)
        self.wait_no_paste()
        self.assertTrue(self.popup.isVisible())
        self.assertIn('\n', self.popup.edit.toPlainText())
        self.assertEqual((self.corrections(), self.weak(), self.pasted), ([], [], []))

    # -- (b) unchanged -----------------------------------------------------

    def test_list_shows_label_status_column(self):
        def put(name, rows):
            with open(os.path.join(self.tmp, name), 'a', encoding='utf-8') as f:
                for r in rows:
                    f.write(json.dumps(r, ensure_ascii=False) + '\n')
        put('corrections.jsonl', [
            {'wav': WAV_NAMES[11], 'action': 'weak'},     # superseded below
            {'wav': WAV_NAMES[11], 'action': 'edit'},
            {'wav': WAV_NAMES[10], 'action': 'accept'},
            {'wav': WAV_NAMES[9], 'action': 'exclude'},
        ])
        put('corrections-weak.jsonl', [
            {'wav': WAV_NAMES[8], 'action': 'weak'},
            {'wav': WAV_NAMES[10], 'action': 'weak'},     # strong file wins
        ])
        self.popup.open_popup()
        heads = [self.popup.list.item(i).data(Qt.UserRole) for i in range(5)]
        self.assertEqual(heads, ['edit', 'accept', 'exclude', 'weak', None])
        # Status lives in the icon, so every row's text starts with the time: aligned.
        self.assertTrue(all(self.popup.list.item(i).text()[2] == ':' for i in range(5)))
        self.assertTrue(all(not self.popup.list.item(i).icon().isNull() for i in range(5)))

    def test_refresh_shows_a_new_dictation_and_keeps_selection_and_edit(self):
        self.popup.open_popup()
        self.popup.list.setCurrentRow(1)                 # WAV_NAMES[10]
        self.popup.edit.setPlainText('編輯到一半')
        with open(os.path.join(self.tmp, 'index.tsv'), 'a', encoding='utf-8') as f:
            f.write('20261023-235959-999.wav\t1.00\t剛剛的新口述 \n')
        self.popup.refresh()
        self.assertTrue(self.popup.list.item(0).text().endswith('剛剛的新口述'))
        self.assertEqual(self.popup.list.currentRow(), 2)  # same entry, one row down
        self.assertEqual(self.popup._entries[2][0], WAV_NAMES[10])
        self.assertEqual(self.popup.edit.toPlainText(), '編輯到一半')
        self.assertEqual(self.popup.list.count(), 13)  # 12 fixture lines + the new one

    def test_list_keeps_only_the_newest_max_entries(self):
        with open(os.path.join(self.tmp, 'index.tsv'), 'w', encoding='utf-8') as f:
            for i in range(150):
                f.write(f'20261023-{i // 60:02d}{i % 60:02d}00-000.wav\t1.0\t句子{i} \n')
        self.popup.open_popup()
        self.assertEqual(self.popup.list.count(), cp.MAX_ENTRIES)
        self.assertEqual(cp.MAX_ENTRIES, 100)
        self.assertTrue(self.popup.list.item(0).text().endswith('句子149'))
        self.assertTrue(self.popup.list.item(99).text().endswith('句子50'))
        # The window does not grow with the list: it scrolls.
        self.assertEqual(self.popup.height(), self.popup.default_size().height())
        self.assertLess(self.popup.list.height(), self.popup.height())

    def test_refresh_when_hidden_does_nothing(self):
        self.popup.refresh()
        self.assertEqual(self.popup.list.count(), 0)

    def test_new_label_shows_on_next_open(self):
        self.popup.open_popup()
        QTest.keyClick(self.popup.edit, Qt.Key_Return, Qt.ShiftModifier)
        self.popup.open_popup()
        workers_done()          # a row shows a label once it is saved (#373)
        self.assertEqual(self.popup.list.item(0).data(Qt.UserRole), 'accept')

    def _assert_verified_label(self):
        rows = self.corrections()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['wav'], WAV_NAMES[11])
        self.assertEqual(rows[0]['draft'], rows[0]['corrected'])
        self.assertEqual((rows[0]['action'], rows[0]['source']), ('accept', 'inline-verified'))
        src = os.path.join(self.tmp, WAV_NAMES[11])
        dst = os.path.join(self.tmp, 'labeled', WAV_NAMES[11])
        self.assertEqual(os.stat(src).st_ino, os.stat(dst).st_ino)
        self.assertEqual(self.weak(), [])
        self.assertEqual(self.pasted, [])

    def shift_enter_only_marks(self, action):
        """No paste, the clipboard as it was, one row for the record, and its light (#519)."""
        lit = []
        self.popup.state.labelGiven.connect(lit.append)
        QApplication.clipboard().setText('the user copied this')
        self.popup._last_submit = 0.0
        QTest.keyClick(self.popup.edit, Qt.Key_Return, Qt.ShiftModifier)
        self.wait_no_paste()
        workers_done()
        self.popup.state.labelGiven.disconnect(lit.append)
        self.assertEqual(QApplication.clipboard().text(), 'the user copied this')
        self.assertEqual([row['action'] for row in self.corrections()], [action])
        self.assertEqual(lit, [WAV_NAMES[11]])
        self.assertTrue(self.popup.isVisible())

    def test_shift_enter_on_unchanged_text_is_a_verified_label(self):
        self.popup.open_popup()
        for _twice in range(2):
            self.shift_enter_only_marks('accept')
            self._assert_verified_label()

    def test_shift_enter_on_a_correction_that_was_saved_before_only_marks(self):
        self.popup.open_popup()
        self.popup.edit.setPlainText('改過的句子')
        QTest.keyClick(self.popup.edit, Qt.Key_Return, Qt.ShiftModifier)
        self.wait_paste()
        workers_done()          # or the light of this label comes late and is counted as one of the next press
        self.popup.close()
        self.popup.open_popup()
        self.assertEqual(self.popup.edit.toPlainText(), '改過的句子')
        self.shift_enter_only_marks('edit')
        self.assertEqual(len(self.pasted), 1)
        self.popup._last_submit = 0.0
        QTest.keyClick(self.popup.edit, Qt.Key_Return)      # Enter pastes it again
        self.wait_paste(2)
        self.assertEqual(self.pasted[-1][0], '改過的句子')

    def test_enter_after_a_label_pastes_the_text_shown_and_leaves_the_label_as_strong(self):
        """#519: who labelled first and wants the text in the other window presses Enter."""
        for row, text, action in ((0, '改過的句子', 'edit'), (1, None, 'accept')):
            with self.subTest(action):
                self.popup.open_popup()
                self.popup.list.setCurrentRow(row)
                if text:
                    self.popup.edit.setPlainText(text)
                QTest.mouseClick(self.popup.verify_button, Qt.LeftButton)
                self.wait_no_paste()
                self.popup.close()
                self.popup.open_popup()
                self.popup.list.setCurrentRow(row)
                shown, before = self.popup.edit.toPlainText().strip(), len(self.pasted)
                self.popup._last_submit = 0.0
                QTest.keyClick(self.popup.edit, Qt.Key_Return)
                self.wait_paste(before + 1)
                workers_done()
                self.assertEqual(self.pasted[-1][0], shown)
                self.assertEqual(shown, text or shown)
                wav = WAV_NAMES[11 - row]
                self.assertEqual(cpn.label_statuses([wav]), {wav: action})      # as the files say
                self.assertEqual(self.popup.list.item(row).data(Qt.UserRole), action)

    def test_label_button_labels_but_neither_pastes_nor_closes(self):
        self.popup.open_popup()
        QTest.mouseClick(self.popup.verify_button, Qt.LeftButton)
        self.wait_no_paste()
        rows = self.corrections()
        self.assertEqual([(r['wav'], r['action'], r['source']) for r in rows],
                         [(WAV_NAMES[11], 'accept', 'inline-verified')])
        self.assertTrue(os.path.exists(os.path.join(self.tmp, 'labeled', WAV_NAMES[11])))
        self.assertEqual(self.pasted, [])
        self.assertTrue(self.popup.isVisible())
        self.assertEqual(self.popup.list.item(0).data(Qt.UserRole), 'accept')

    def test_label_button_on_edited_text_records_edit_and_stays_open(self):
        self.popup.open_popup()
        self.popup.edit.setPlainText('按鈕改過的句子')
        QTest.mouseClick(self.popup.verify_button, Qt.LeftButton)
        self.wait_no_paste()
        self.assertEqual([(r['action'], r['corrected']) for r in self.corrections()],
                         [('edit', '按鈕改過的句子')])
        self.assertEqual(self.pasted, [])
        self.assertTrue(self.popup.isVisible())
        self.assertEqual(self.popup.list.item(0).data(Qt.UserRole), 'edit')

    def test_verify_on_edited_text_records_an_edit(self):
        self.popup.open_popup()
        self.popup.edit.setPlainText('改過的句子')
        QTest.keyClick(self.popup.edit, Qt.Key_Return, Qt.ShiftModifier)
        self.wait_paste()
        rows = self.corrections()
        self.assertEqual([(r['action'], r['source'], r['corrected']) for r in rows],
                         [('edit', 'inline', '改過的句子')])

    def test_unchanged_enter_goes_to_weak_file_only(self):
        self.popup.open_popup()
        QTest.keyClick(self.popup.edit, Qt.Key_Return)
        self.wait_paste()
        self.assertEqual(self.corrections(), [])
        rows = self.weak()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['wav'], WAV_NAMES[11])
        self.assertEqual(rows[0]['draft'], rows[0]['corrected'])
        self.assertEqual((rows[0]['action'], rows[0]['source']), ('weak', 'inline-unchanged'))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, 'labeled')))
        self.assertEqual(self.pasted, [('測試句子編號11 hello 11', '0xACTIVE')])

    def test_whitespace_only_change_counts_as_unchanged(self):
        self.popup.open_popup()
        self.popup.edit.setPlainText('  測試句子編號11 hello 11 \n')
        QTest.keyClick(self.popup.edit, Qt.Key_Return)
        self.wait_paste()
        self.assertEqual(self.corrections(), [])
        self.assertEqual(len(self.weak()), 1)

    # -- (c) escape --------------------------------------------------------

    def test_escape_writes_and_pastes_nothing(self):
        self.popup.open_popup()
        self.popup.edit.setPlainText('would have been an edit')
        QTest.keyClick(self.popup.edit, Qt.Key_Escape)
        self.wait_no_paste()
        self.assertFalse(self.popup.isVisible())
        self.assertEqual((self.corrections(), self.weak(), self.pasted), ([], [], []))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, 'labeled')))

    def test_closing_popup_does_not_quit_the_app(self):
        # WhisperWriter has no other visible window, so without this Qt treated the
        # popup as the last window and quit the whole app on close (2026-10-23).
        quits = []
        QApplication.instance().lastWindowClosed.connect(lambda: quits.append(1))
        self.popup.open_popup()
        QTest.keyClick(self.popup.edit, Qt.Key_Escape)
        QApplication.processEvents()
        self.assertFalse(self.popup.testAttribute(Qt.WA_QuitOnClose))
        self.assertEqual(quits, [])

    def test_title_matches_the_awesome_float_rule_and_not_always_on_top(self):
        from whispernib.ui.correction_popup import WINDOW_TITLE
        self.assertEqual(self.popup.windowTitle(), WINDOW_TITLE)
        self.assertEqual(WINDOW_TITLE, 'WhisperNib correction')  # rc.lua matches this
        self.assertFalse(self.popup.windowFlags() & Qt.WindowStaysOnTopHint)

    # -- the window's frame and size: tests/test_correction_window.py (#258) -----------
    # -- remembering where the user put it ----------------------------------------

    def settle(self):
        """The time a window manager has to place the window is over: from now on a move is the
        user's."""
        wait_out_timers(self, cp.SETTLE_MS, "the window manager's own placement")

    def test_a_drag_is_saved_when_the_popup_closes_and_restored_on_open(self):
        self.popup.open_popup()
        self.settle()
        # x + the popup's width stays on the 800 px wide offscreen screen (was 37 when the
        # popup was 640 px wide; rc.4 made it wider).
        self.popup.move(17, 41)  # what a drag of the title bar does
        self.popup.close()
        self.assertEqual(cp.load_position(), QPoint(17, 41))
        self.assertTrue(os.path.isfile(os.path.join(self.appdata, 'WhisperNib', cp.POSITION_FILE)))   # fresh machine (#44)
        from PySide6.QtGui import QCursor
        QCursor.setPos(400, 400)  # the pointer is elsewhere: the saved spot wins
        self.popup.open_popup()
        self.assertEqual((self.popup.x(), self.popup.y()), (17, 41))

    def test_the_position_is_written_shortly_after_the_drag_settles(self):
        self.popup.open_popup()
        self.settle()
        self.popup.move(21, 22)
        self.assertIsNone(cp.load_position())  # debounced, not yet
        assert_within(self, lambda: cp.load_position() == QPoint(21, 22),
                      'the debounced write of the dragged position')
        self.assertEqual(cp.load_position(), QPoint(21, 22))

    def test_placement_at_the_pointer_is_never_saved(self):
        from PySide6.QtGui import QCursor
        QCursor.setPos(300, 200)
        self.popup.open_popup()
        self.popup.move(5, 5)  # a window manager that places it its own way as it opens
        self.popup.close()
        self.assertIsNone(cp.load_position())
        self.assertFalse(os.path.exists(os.path.join(self.appdata, 'WhisperNib', cp.POSITION_FILE)))

    def test_saved_position_off_every_screen_falls_back_to_the_pointer(self):
        from PySide6.QtGui import QCursor
        cp.save_position(QPoint(-9000, 12000))  # a monitor that is no longer connected
        QCursor.setPos(300, 200)
        self.popup.open_popup()
        self.assertEqual((self.popup.x(), self.popup.y()), self.spot_at(300, 200))
        self.assertTrue(self.popup.geometry().contains(QCursor.pos()))

    def test_saved_position_partly_off_screen_is_clamped_onto_it(self):
        screen = QApplication.primaryScreen().availableGeometry()
        self.popup.open_popup()     # from its first show on it knows the size of its frame
        self.settle()
        self.popup.close()
        # the title bar's middle is on screen, the window hangs off the right and the bottom
        cp.save_position(QPoint(screen.right() - 200, screen.bottom() - 100))
        self.popup.open_popup()
        self.assertTrue(screen.contains(self.popup.frameGeometry()))

    def test_unusable_position_files_are_ignored(self):
        os.makedirs(os.path.dirname(cp.position_path()))
        for text in ('', '{', '[]', '{"x": 1}', '{"x": "1", "y": 2}', '{"x": true, "y": 2}',
                     '{"x": 1.5, "y": 2}', 'null'):
            with open(cp.position_path(), 'w', encoding='utf-8') as f:
                f.write(text)
            self.assertIsNone(cp.load_position(), text)

    def test_fit_saved_position_picks_the_screen_that_still_holds_the_strip(self):
        left, right = QRect(0, 0, 1000, 800), QRect(1000, 0, 1000, 800)
        size = QSize(640, 600)
        # dragged onto the right-hand monitor, hanging off its right edge
        spot = cp.fit_saved_position(QPoint(1600, 50), size, 40, [left, right])
        self.assertEqual(spot, QPoint(1360, 50))
        # that monitor unplugged: nothing holds the strip any more
        self.assertIsNone(cp.fit_saved_position(QPoint(1600, 50), size, 40, [left]))
        # the strip's middle is just off the screen's right edge
        self.assertIsNone(cp.fit_saved_position(QPoint(1700, 50), size, 40, [left, right]))
        # inside is left alone
        self.assertEqual(cp.fit_saved_position(QPoint(100, 100), size, 40, [left, right]), QPoint(100, 100))

    def test_keyboard_behaviour_is_unchanged_by_the_strip(self):
        self.popup.open_popup()
        self.popup.edit.insertPlainText('好')  # QTest keys are ASCII only
        QTest.keyClick(self.popup.edit, Qt.Key_Return, Qt.ShiftModifier)
        self.assertTrue(self.popup.isVisible())  # still open after a paste
        self.wait_paste()
        self.assertTrue(self.pasted and self.popup.submission is None)
        QTest.keyClick(self.popup, Qt.Key_Escape)
        self.assertFalse(self.popup.isVisible())

    def test_list_uses_the_same_font_size_as_the_text_box(self):
        self.assertEqual(self.popup.list.font().pointSize(), self.popup.edit.font().pointSize())
        self.assertEqual(self.popup.list.font().pointSize(), cp.FONT_POINT_SIZE)

    def test_emptied_box_enter_is_a_cancel(self):
        # corrected="" would be a label claiming the audio holds no speech.
        self.popup.open_popup()
        self.popup.edit.setPlainText('   ')
        QTest.keyClick(self.popup.edit, Qt.Key_Return)
        self.wait_no_paste()
        self.assertFalse(self.popup.isVisible())
        self.assertEqual((self.corrections(), self.weak(), self.pasted), ([], [], []))

    # -- list behaviour ----------------------------------------------------

    def test_down_in_list_changes_selection_but_in_text_box_it_edits(self):
        self.popup.open_popup()
        QTest.keyClick(self.popup.edit, Qt.Key_Down)
        self.assertEqual(self.popup.list.currentRow(), 0)
        self.popup.list.setFocus()
        QTest.keyClick(self.popup.list, Qt.Key_Down)
        self.assertEqual(self.popup.list.currentRow(), 1)
        self.assertEqual(self.popup.edit.toPlainText(), '測試句子編號10 hello 10')

    def alt(self, key):
        QTest.keyClick(self.popup.edit, key, Qt.AltModifier)

    def test_alt_arrows_in_the_text_box_select_the_next_and_previous_row(self):
        self.popup.open_popup()
        self.alt(Qt.Key_Down)
        self.assertEqual(self.popup.list.currentRow(), 1)
        self.assertEqual(self.popup.edit.toPlainText(), '測試句子編號10 hello 10')
        self.assertIs(self.popup.focusWidget(), self.popup.edit)    # the keyboard stays there
        self.alt(Qt.Key_Up)
        self.assertEqual(self.popup.list.currentRow(), 0)
        self.alt(Qt.Key_Up)                                         # already the first row
        self.assertEqual(self.popup.list.currentRow(), 0)
        self.popup.list.setCurrentRow(self.popup.list.count() - 1)
        self.alt(Qt.Key_Down)                                       # already the last row
        self.assertEqual(self.popup.list.currentRow(), self.popup.list.count() - 1)

    def test_an_unsubmitted_edit_survives_moving_away_and_back(self):
        self.popup.open_popup()
        self.popup.edit.setPlainText('第一筆改到一半')
        self.alt(Qt.Key_Down)
        self.assertEqual(self.popup.edit.toPlainText(), '測試句子編號10 hello 10')
        self.popup.edit.setPlainText('第二筆也改了')
        self.alt(Qt.Key_Up)                                         # back up: draft restored
        self.assertEqual(self.popup.edit.toPlainText(), '第一筆改到一半')
        self.alt(Qt.Key_Down)                                       # and down again
        self.assertEqual(self.popup.edit.toPlainText(), '第二筆也改了')
        self.assertEqual((self.corrections(), self.weak(), self.pasted), ([], [], []))

    def test_a_draft_also_survives_a_click_in_the_list_and_a_refresh(self):
        self.popup.open_popup()
        self.popup.edit.setPlainText('還沒送出的修改')
        self.popup.list.setCurrentRow(3)
        self.popup.list.setCurrentRow(0)
        self.assertEqual(self.popup.edit.toPlainText(), '還沒送出的修改')
        self.popup.list.setCurrentRow(2)
        self.popup.refresh()
        self.popup.list.setCurrentRow(0)
        self.assertEqual(self.popup.edit.toPlainText(), '還沒送出的修改')

    def test_a_submitted_edit_is_no_longer_a_draft(self):
        self.popup.open_popup()
        self.popup.edit.setPlainText('送出的修改')
        QTest.keyClick(self.popup.edit, Qt.Key_Return)
        self.wait_paste()
        self.alt(Qt.Key_Down)
        self.alt(Qt.Key_Up)
        # the read-only box keeps the recognition; the text box starts from what was submitted
        # (it is no draft: nothing is kept for the row, and a draft would win over it)
        self.assertEqual(self.popup.committed.toPlainText(), '測試句子編號11 hello 11')
        self.assertEqual(self.popup.edit.toPlainText(), '送出的修改')
        self.assertNotIn(WAV_NAMES[11], self.popup.state.drafts)

    def test_drafts_survive_closing_and_reopening(self):
        # Win+Q closes the popup as readily as Esc; an edit is never lost by a close (it is
        # still never RECORDED: closing writes nothing).
        self.popup.open_popup()
        self.popup.edit.setPlainText('關掉前改的')
        QTest.keyClick(self.popup.edit, Qt.Key_Escape)
        self.popup.open_popup()
        self.assertEqual(self.popup.edit.toPlainText(), '關掉前改的')
        self.assertEqual((self.corrections(), self.weak(), self.pasted), ([], [], []))

    def test_enter_in_list_submits_exactly_once(self):
        self.popup.open_popup()
        self.popup.list.setFocus()
        QTest.keyClick(self.popup.list, Qt.Key_Return)
        self.wait_exactly_one_paste()
        self.assertEqual(len(self.weak()), 1)
        self.assertEqual(len(self.pasted), 1)

    def test_enter_in_list_submits_once_when_the_first_submit_is_slow(self):
        # #187: one Enter on the list used to reach submit() twice (itemActivated, then the
        # propagated key) and only a 0.4 s debounce, measured from the start of the first call,
        # kept the second out. A label write that takes longer (a loaded disk) let it through:
        # two weak labels and two pastes. Here the write blocks the GUI thread past the debounce.
        from whispernib.ui import correction_panel as panel_module
        # (Since #373 the write is on a worker, so the hand-over stands in for what holds the thread.)
        real = panel_module.CorrectionState._hand_over

        def slow_write(*args, **kwargs):
            time.sleep(panel_module.SUBMIT_DEBOUNCE_S + 0.15)
            return real(*args, **kwargs)

        self.popup.open_popup()
        self.popup.list.setFocus()
        with mock.patch.object(panel_module.CorrectionState, '_hand_over', slow_write):
            QTest.keyClick(self.popup.list, Qt.Key_Return)
        self.wait_exactly_one_paste()
        self.assertEqual(len(self.weak()), 1)
        self.assertEqual(len(self.pasted), 1)

    def test_play_button_plays_selected_wav(self):
        self.open_with_its_clip()
        self.assertTrue(self.popup.play_button.isEnabled())
        self.popup.play_button.click()
        self.assertEqual(self.player.source(), os.path.join(self.tmp, WAV_NAMES[11]))
        self.assertEqual(self.player.playbackState(), AudioPlayer.PlayingState)
        self.assertEqual(len(self.streams), 1)
        self.popup.list.setCurrentRow(5)  # no wav on disk for this one
        workers_done()
        self.assertFalse(self.popup.play_button.isEnabled())

    # -- playback and the timeline (rc.4) ---------------------------------------

    def playing(self):
        return self.player.playbackState() == AudioPlayer.PlayingState

    def test_the_button_toggles_play_and_pause_and_shows_which(self):
        self.open_with_its_clip()
        self.popup.play_button.click()
        self.assertTrue(self.playing())
        self.assertTrue(self.popup.timeline.isPlaying())
        self.popup.play_button.click()
        self.assertEqual(self.player.playbackState(), AudioPlayer.PausedState)
        self.assertFalse(self.popup.timeline.isPlaying())

    def test_no_keyboard_shortcut_plays(self):
        # Ctrl+Space toggles the input method under fcitx and the Windows Chinese IMEs
        # (user, 2026-12-05): play/pause is the button only.
        self.open_with_its_clip()
        for target in (self.popup.edit, self.popup.list, self.popup):
            QTest.keyClick(target, Qt.Key_Space, Qt.ControlModifier)
        self.assertFalse(self.playing())
        self.assertEqual(self.streams, [])

    def test_bare_space_types_into_the_text_box_and_does_not_play(self):
        self.open_with_its_clip()
        QTest.keyClick(self.popup.edit, Qt.Key_Space)
        self.assertEqual(self.popup.edit.toPlainText(), '測試句子編號11 hello 11 ')
        self.assertFalse(self.playing())
        self.assertEqual(self.streams, [])

    def test_changing_the_row_stops_playback_and_loads_that_row(self):
        self.open_with_its_clip()
        self.popup.play_button.click()
        self.popup.list.setCurrentRow(1)    # WAV_NAMES[10], also on disk
        self.assertFalse(self.playing())
        self.assertTrue(self.streams[0].closed)
        self.assertIsNone(self.player.source(), 'nothing of the row before is left to be played')
        workers_done()
        self.assertEqual(self.player.source(), os.path.join(self.tmp, WAV_NAMES[10]))
        self.assertTrue(self.popup.play_button.isEnabled())

    def test_hiding_the_popup_stops_playback(self):
        self.open_with_its_clip()
        self.popup.play_button.click()
        QTest.keyClick(self.popup.edit, Qt.Key_Escape)
        self.assertFalse(self.popup.isVisible())
        self.assertFalse(self.playing())
        self.assertTrue(self.streams[0].closed)

    def test_a_missing_wav_says_so_in_the_popup(self):
        self.popup.open_popup()
        self.popup.list.setCurrentRow(5)
        workers_done()
        self.assertEqual(self.popup.timeline.message(), cp.tr(cp.MISSING_AUDIO))
        self.assertTrue(self.popup.timeline.message_label.isVisible())
        self.popup.play_button.click()      # disabled: nothing happens
        self.assertEqual(self.streams, [])
        self.popup.list.setCurrentRow(0)
        workers_done()
        self.assertEqual(self.popup.timeline.message(), '')

    def test_an_unreadable_wav_says_so_in_the_popup(self):
        with open(os.path.join(self.tmp, WAV_NAMES[11]), 'wb') as f:
            f.write(b'garbage, not RIFF')
        self.open_with_its_clip()
        self.assertEqual(self.popup.timeline.message(), cp.tr(cp.UNREADABLE_AUDIO))
        self.assertFalse(self.popup.play_button.isEnabled())

    def test_an_audio_output_that_fails_says_so(self):
        def broken(samplerate, channels, callback):
            raise OSError('PortAudio library not found')
        self.player.stream_factory = broken
        self.open_with_its_clip()
        self.popup.play_button.click()
        self.assertEqual(self.popup.timeline.message(), cp.tr(cp.NO_AUDIO_OUTPUT))

    def test_timeline_shows_the_length_and_seeking_moves_the_player(self):
        write_wav(os.path.join(self.tmp, WAV_NAMES[11]), frames=16000 * 12 + 8000)  # 12.5 s
        self.open_with_its_clip()
        self.assertEqual(self.popup.timeline.time_label.text(), '0:00 / 0:12')
        self.popup.timeline.waveform.seekRequested.emit(3400)
        self.assertEqual(self.player.position(), 3400)
        self.assertEqual(self.popup.timeline.time_label.text(), '0:03 / 0:12')

    def test_arrow_keys_seek_only_when_the_waveform_has_focus(self):
        write_wav(os.path.join(self.tmp, WAV_NAMES[11]), frames=16000 * 5)
        self.open_with_its_clip()
        QTest.keyClick(self.popup.edit, Qt.Key_Right)      # the text box: moves the caret
        self.assertEqual(self.player.position(), 0)
        wave_widget = self.popup.timeline.waveform
        QTest.keyClick(wave_widget, Qt.Key_Right)
        QTest.keyClick(wave_widget, Qt.Key_Right)
        QTest.keyClick(wave_widget, Qt.Key_Left)
        self.assertEqual(self.player.position(), 1000)

    def test_tab_reaches_the_waveform(self):
        self.popup.open_popup()
        chain, widget = [], self.popup.edit
        for _ in range(50):
            widget = widget.nextInFocusChain()
            if widget is self.popup.edit:
                break
            # the popup itself takes focus too (the empty state's "any key closes")
            if widget.focusPolicy() & Qt.TabFocus and widget.isVisible() and widget is not self.popup:
                chain.append(widget)
        self.assertEqual(chain, [self.popup.list, self.popup.timeline.waveform])

    def test_waveform_is_drawn_from_the_wav(self):
        import struct
        loud = [0] * 8000 + [20000] * 8000      # silence, then loud
        with wave.open(os.path.join(self.tmp, WAV_NAMES[11]), 'wb') as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(struct.pack(f'<{len(loud)}h', *loud))
        self.open_with_its_clip()
        peaks = self.popup.timeline.waveform._peaks
        self.assertEqual(len(peaks), cp.PEAK_COUNT)
        self.assertEqual((peaks[0], peaks[-1]), (0.0, 1.0))

    # -- icons, shortcut table, size (rc.4) ---------------------------------------

    def test_buttons_use_phosphor_icons_not_glyphs(self):
        self.popup.open_popup()
        self.assertEqual(self.popup.play_button.text(), '')
        self.assertEqual(self.popup.play_button.icon_name(), 'play')
        self.assertEqual(self.popup.verify_button.text(), '標註')   # VERIFY_TEXT in zh_TW
        self.assertTrue(is_labeled(self.popup.verify_button))         # #450
        self.assertGreaterEqual(self.popup.verify_button.width(),
                                self.popup.verify_button.sizeHint().width())
        self.assertEqual(wrong_forms(self.popup), [])
        with open(cp.__file__, encoding='utf-8') as f:
            source = f.read()
        for glyph in ('▶', '✓', '↑', '↓'):
            self.assertNotIn(glyph, source)

    def test_icon_weight_follows_the_physical_size(self):
        self.assertEqual(cp.phosphor_weight(17, 1.0), 'regular')
        self.assertEqual(cp.phosphor_weight(17, 1.5), 'thin')     # 25.5 device px
        self.assertEqual(cp.phosphor_weight(20, 1.0), 'regular')
        self.assertEqual(cp.phosphor_weight(24, 1.0), 'thin')
        for name in ('play', 'pause', 'check', 'arrow-up', 'arrow-down'):
            for file_name in (f'{name}.svg', f'{name}-thin.svg'):   # Regular, Thin
                path = os.path.join(REPO, 'assets', 'phosphor', file_name)
                self.assertTrue(os.path.isfile(path), path)

    def test_play_icon_is_white_on_the_primary_button(self):
        icon = cp.phosphor_icon('play', cp.theme.BUTTON_TEXT_INVERTED, 64)
        image = icon.pixmap(64, 64).toImage()
        opaque = [image.pixelColor(x, y) for x in range(64) for y in range(64)
                  if image.pixelColor(x, y).alpha() == 255]
        self.assertTrue(opaque, 'control: the SVG rendered something')
        self.assertEqual({c.name() for c in opaque}, {'#ffffff'})

    def test_shortcut_table_lists_the_keys(self):
        self.popup.open_popup()
        rows = self.popup.shortcuts.rows()
        self.assertEqual(rows, [
            (['Enter'], '貼上修正後的文字'),
            (['Shift', 'Enter'], '確認，並取代上次貼上的內容'),
            (['arrow-up', 'arrow-down'], '清單中選擇上一筆／下一筆'),
            (['Alt', 'arrow-up', 'arrow-down'], '文字框中選擇上一筆／下一筆'),
            (['Esc'], '關閉視窗'),
            (['Win', 'Q'], '開啟／關閉這個視窗'),
        ])
        self.assertTrue(self.popup.shortcuts.isVisible())
        # a chord is joined by "+"; the arrow keys are alternatives and are not
        cells = self.popup.shortcuts._key_cells
        joiners = {i: [w.text() for w in cells[i].findChildren(QLabel) if w.text() == '+']
                   for i in cells}
        self.assertEqual([joiners[i] for i in (1, 2, 3, 5)], [['+'], [], ['+'], ['+']])
        self.assertNotIn('Ctrl', str(rows))     # no play/pause shortcut any more

    def test_keycaps_use_the_theme_key_role(self):
        # rc.4 wave E: no inline stylesheet per keycap; the app theme's `key` role draws them
        # (Fomantic `ui basic label`), and the "+" uses `key-plus`.
        self.popup.open_popup()
        caps = [c for cell in self.popup.shortcuts._key_cells.values()
                for c in cell.findChildren(QLabel, 'keycap')]
        self.assertGreater(len(caps), 5)
        for cap in caps:
            self.assertEqual(cap.property('semanticRole'), 'key')
            self.assertEqual(cap.styleSheet(), '')
        pluses = [w for cell in self.popup.shortcuts._key_cells.values()
                  for w in cell.findChildren(QLabel) if w.text() == '+']
        self.assertTrue(pluses)
        for plus in pluses:
            self.assertEqual(plus.property('semanticRole'), 'key-plus')
            self.assertEqual(plus.styleSheet(), '')

    def test_shortcut_table_shows_the_configured_hotkey(self):
        from whispernib.utils import ConfigManager
        with mock.patch.object(ConfigManager, 'get_config_value', return_value='ctrl+alt+f9'):
            self.popup.open_popup()
        self.assertEqual(self.popup.shortcuts.rows()[-1][0], ['Ctrl', 'Alt', 'F9'])
        self.popup.close()
        with mock.patch.object(ConfigManager, 'get_config_value', return_value='not a hotkey'):
            self.popup.open_popup()
        self.assertEqual(self.popup.shortcuts.rows()[-1][0], ['Win', 'Q'])

    def test_everything_fits_a_150_percent_1080p_screen(self):
        self.popup.open_popup()
        self.assertLessEqual(self.popup.frameGeometry().height(), cp.FIT_HEIGHT_PX)
        self.assertLessEqual(self.popup.width(), 1280)
        self.assertLessEqual(self.popup.layout().minimumSize().height(), self.popup.height())
        bottom = self.popup.shortcuts.mapTo(self.popup, QPoint(0, self.popup.shortcuts.height()))
        self.assertLessEqual(bottom.y(), self.popup.height())
        self.assertEqual(self.popup.list.viewport().height(), cp.VISIBLE_ROWS * self.popup._row_px)

    def assert_content_fits(self):
        self.assertLessEqual(self.popup.layout().minimumSize().height(), self.popup.height())
        bottom = self.popup.shortcuts.mapTo(self.popup, QPoint(0, self.popup.shortcuts.height()))
        self.assertLessEqual(bottom.y(), self.popup.height())
        self.assertEqual(self.popup.list.viewport().height(),
                         self.popup.visible_rows() * self.popup._row_px)

    def test_150_percent_1080p_shows_all_ten_rows_with_room_to_spare(self):
        screen = QRect(0, 0, 1280, cp.FIT_HEIGHT_PX)
        with mock.patch.object(cp, 'available_geometry', return_value=screen):
            self.popup.open_popup()
        self.assertEqual(self.popup.visible_rows(), cp.VISIBLE_ROWS)
        # with the title bar of Windows 11 at any scale, 31 logical px, and a frame of 1 px
        self.assertLessEqual(self.popup.height() + 32, cp.FIT_HEIGHT_PX - cp.FIT_MARGIN_PX)
        self.assert_content_fits()

    def test_a_short_screen_shows_fewer_history_rows_instead_of_clipping(self):
        short = QRect(0, 0, 1280, 520)
        # The popup opens at the pointer, held inside the REAL screen; a module earlier in the same
        # shard may have left the pointer too low for the pretended one.
        from PySide6.QtGui import QCursor
        QCursor.setPos(10, 10)
        with mock.patch.object(cp, 'available_geometry', return_value=short):
            self.popup.open_popup()
        self.assertLessEqual(self.popup.height(), short.height())
        self.assertLess(self.popup.visible_rows(), cp.VISIBLE_ROWS)
        self.assertGreaterEqual(self.popup.visible_rows(), cp.MIN_VISIBLE_ROWS)
        self.assert_content_fits()
        self.assertTrue(short.contains(self.popup.geometry()))
        self.popup.close()
        tall = QRect(0, 0, 1920, 1032)      # moved to a bigger screen: all ten again
        with mock.patch.object(cp, 'available_geometry', return_value=tall):
            self.popup.open_popup()
        self.assertEqual(self.popup.visible_rows(), cp.VISIBLE_ROWS)
        self.assert_content_fits()

    def test_no_literal_pixel_sizes(self):
        import re
        with open(cp.__file__, encoding='utf-8') as f:
            source = f.read()
        self.assertIn('setContentsMargins(', source)    # control: the pattern's call is used
        # A literal non-zero length; 0 is unit-less (as in CSS) and stays allowed.
        self.assertEqual(
            re.findall(r'(?:setFixed\w*|resize|setContentsMargins|setSpacing)\(\s*[1-9]', source), [])
        # Colours: no hex literal at all since rc.4 wave D moved the local tokens into the theme
        # (ui/tokens.py); control: the same pattern finds the tokens there.
        pattern = r"'#[0-9a-fA-F]{6}'"
        hex_lines = [line for line in source.split('\n') if re.search(pattern, line)]
        self.assertEqual(hex_lines, [])
        from whispernib.ui import tokens
        with open(tokens.__file__, encoding='utf-8') as f:
            self.assertRegex(f.read(), r"BODY_BACKGROUND = " + pattern)

    def test_explicit_prev_overrides_active_window(self):
        self.popup.open_popup('0xTRAY')
        QTest.keyClick(self.popup.edit, Qt.Key_Return)
        self.wait_paste()
        self.assertEqual(self.pasted[0][1], '0xTRAY')

    def test_reopen_while_visible_keeps_prev(self):
        self.popup.open_popup()
        cp.active_window_id = lambda: '0xPOPUPITSELF'
        self.popup.open_popup()
        self.assertEqual(self.popup._prev, '0xACTIVE')

    # -- empty -------------------------------------------------------------

    def test_missing_index_shows_message_and_closes_on_any_key(self):
        os.remove(os.path.join(self.tmp, 'index.tsv'))
        self.popup.open_popup()
        self.assertTrue(self.popup.isVisible())
        self.assertEqual(self.popup.empty_label.text(), '沒有最近的口述')   # 'no recent dictation'
        self.assertFalse(self.popup.edit.isVisible())
        QTest.keyClick(self.popup, Qt.Key_A)
        self.assertFalse(self.popup.isVisible())
        self.assertEqual((self.corrections(), self.weak(), self.pasted), ([], [], []))

    def test_empty_index_file(self):
        open(os.path.join(self.tmp, 'index.tsv'), 'w').close()
        self.popup.open_popup()
        self.assertTrue(self.popup.empty_label.isVisible())


class IpcCase(unittest.TestCase):
    """The real server handlers from main.py against the real bin/whisper-correct."""

    def setUp(self):
        from whispernib import main
        self.name = f'wwtest-{os.getpid()}'
        os.environ['WHISPERWRITER_IPC_NAME'] = self.name
        W = main.WhisperWriterApp
        opened = self.opened = []
        closed = self.closed = []

        class Popup:
            visible = False

            def isVisible(self):
                return self.visible

            def close(self):
                closed.append(1)
                self.visible = False

            def toggle(self):
                # Stand-in for CorrectionPopup.toggle with the popup focused when visible;
                # the real focus-aware branches are tested on the real popup.
                if self.visible:
                    self.close()
                else:
                    opened.append(None)

        class Host(QObject):
            start_ipc_server = W.start_ipc_server
            on_ipc_connection = W.on_ipc_connection
            on_ipc_ready = W.on_ipc_ready

            def open_correction_popup(self, prev=None):
                opened.append(prev)

            def toggle_correction_popup(self):
                self.correction_popup.toggle()

        self.host = Host()
        self.host.correction_popup = Popup()
        self.host.start_ipc_server()

    def tearDown(self):
        self.host.ipc_server.close()
        os.environ.pop('WHISPERWRITER_IPC_NAME', None)

    def run_client(self, name=None, args=()):
        # WHISPERWRITER_PYTHON: the launcher line of bin/whisper-correct; HOME may be a throwaway one
        env = dict(os.environ, QT_QPA_PLATFORM='offscreen', WHISPERWRITER_PYTHON=sys.executable)
        if name:
            env['WHISPERWRITER_IPC_NAME'] = name
        proc = subprocess.Popen([os.path.join(REPO, 'bin', 'whisper-correct'), *args], env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        deadline = time.time() + 10
        while proc.poll() is None and time.time() < deadline:
            QTest.qWait(20)  # keep the server's event loop turning while the client runs
        # The client exits once its line is written, before the server has read it (#66: on
        # a loaded machine 100 ms was not enough). A served request ends in an open or a
        # close; wait for that (PySide6's QTest has no qWaitFor), and only 100 ms where nothing
        # is expected to happen (a client that failed found no server by that name, so there is
        # nothing that could still arrive: the wait is a courtesy, not a proof).
        if proc.returncode == 0:
            assert_within(self, lambda: self.opened or self.closed,
                          'the server to act on the client\'s request', step_ms=20)
        else:
            QTest.qWait(100)
        out, err = proc.communicate()
        return proc.returncode, err.decode()

    def test_client_makes_server_open_popup(self):
        code, err = self.run_client()
        self.assertEqual((code, err), (0, ''))
        self.assertEqual(self.opened, [None])

    def test_default_toggle_closes_an_open_popup(self):
        self.host.correction_popup.visible = True
        code, err = self.run_client()
        self.assertEqual((code, err), (0, ''))
        self.assertEqual((self.opened, self.closed), ([], [1]))

    def test_explicit_open_never_closes(self):
        self.host.correction_popup.visible = True
        code, _ = self.run_client(args=('open',))
        self.assertEqual(code, 0)
        self.assertEqual((self.opened, self.closed), ([None], []))

    def test_client_without_server_exits_1(self):
        code, err = self.run_client(name=f'wwtest-nobody-{os.getpid()}')
        self.assertEqual(code, 1)
        self.assertIn('not running', err)
        self.assertEqual(self.opened, [])

    def test_other_text_is_ignored(self):
        from PySide6.QtNetwork import QLocalSocket
        for payload in (b'close\n', b'OPEN\n', b'\n'):
            s = QLocalSocket()
            s.connectToServer(self.name)
            self.assertTrue(s.waitForConnected(1000))
            s.write(payload)
            s.waitForBytesWritten(1000)
            # The server answers every line it has read, understood or not, by hanging up: the
            # hang-up is the proof that this payload was read and ignored, so the assertion below
            # is not a hope that 100 ms was long enough.
            assert_within(self, lambda: s.state() == QLocalSocket.UnconnectedState,
                          f'the server to read {payload!r} and hang up')
            s.abort()
        self.assertEqual(self.opened, [])

    def test_socket_is_user_only(self):
        # QLocalServer.UserAccessOption: the socket file must not be reachable by others.
        mode = os.stat(self.host.ipc_server.fullServerName()).st_mode & 0o777
        self.assertEqual(mode & 0o077, 0, oct(mode))


if __name__ == '__main__':
    unittest.main(verbosity=2)
