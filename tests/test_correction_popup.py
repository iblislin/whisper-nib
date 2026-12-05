# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Headless tests for the correction popup and its IPC path.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python tests/test_correction_popup.py

Every test points WHISPER_RECORDINGS_DIR at a temp dir holding synthetic text, so the
real recordings/ (the user's voice and dictation) is never read or written. DISPLAY must
still be set: input_simulation imports pynput, which connects to X at import time.
"""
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
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from unittest import mock

from PySide6.QtCore import QObject, QPoint, QRect, QSize, Qt
from PySide6.QtNetwork import QLocalServer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

import ui.correction_popup as cp

APP = QApplication.instance() or QApplication(sys.argv)

WAV_NAMES = [f'20261023-1015{i:02d}-123.wav' for i in range(12)]


def write_wav(path):
    with wave.open(path, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b'\x00\x00' * 160)


def make_recordings(tmp, n_lines=12, wavs_for=(10, 11)):
    """Synthetic index.tsv in the real 3-field format, trailing space included."""
    with open(os.path.join(tmp, 'index.tsv'), 'w', encoding='utf-8') as f:
        for i in range(n_lines):
            f.write(f'{WAV_NAMES[i]}\t1.50\t測試句子編號{i} hello {i} \n')
    for i in wavs_for:
        write_wav(os.path.join(tmp, WAV_NAMES[i]))


def read_jsonl(path):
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
        self.played = []
        self._orig_play = cp.play_wav
        cp.play_wav = self.played.append
        self.popup = cp.CorrectionPopup()
        self.pasted = []
        self.popup.paste_requested.connect(lambda text, target: self.pasted.append((text, target)))

    def tearDown(self):
        self.popup.close()
        cp.active_window_id = self._orig_active
        cp.play_wav = self._orig_play
        os.environ.pop(cp.RECORDINGS_DIR_ENV, None)
        if self._orig_appdata is None:
            os.environ.pop('APPDATA', None)
        else:
            os.environ['APPDATA'] = self._orig_appdata
        self._tmp.cleanup()

    def corrections(self):
        return read_jsonl(os.path.join(self.tmp, 'corrections.jsonl'))

    def weak(self):
        return read_jsonl(os.path.join(self.tmp, 'corrections-weak.jsonl'))

    def wait_paste(self):
        QTest.qWait(cp.PASTE_DELAY_MS + 150)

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

    def test_pointer_is_inside_popup(self):
        from PySide6.QtGui import QCursor
        screen = QApplication.primaryScreen().availableGeometry()
        # Mid-screen: top-left sits POINTER_INSET up-left of the pointer.
        QCursor.setPos(100, 100)
        self.popup.open_popup()
        # The offscreen test screen is small (800x600), so a tall popup may be clamped up
        # to stay on it; expect exactly what the clamp should produce.
        want_y = max(screen.top(), min(100 - cp.POINTER_INSET, screen.bottom() - self.popup.height() + 1))
        self.assertEqual((self.popup.x(), self.popup.y()), (100 - cp.POINTER_INSET, want_y))
        self.assertTrue(self.popup.geometry().contains(QCursor.pos()))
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

    def test_committed_box_shows_what_was_last_submitted(self):
        with open(os.path.join(self.tmp, 'corrections.jsonl'), 'w', encoding='utf-8') as f:
            f.write(json.dumps({'wav': WAV_NAMES[10], 'action': 'edit',
                                'corrected': '先前送出的修正'}, ensure_ascii=False) + '\n')
            f.write(json.dumps({'wav': WAV_NAMES[9], 'action': 'exclude',
                                'corrected': None}) + '\n')
        self.popup.open_popup()
        self.assertTrue(self.popup.committed.isReadOnly())
        self.assertEqual(self.popup.committed.toPlainText(), '')          # row 0: nothing yet
        self.assertEqual(self.popup.committed.placeholderText(), cp.NOT_COMMITTED)
        self.popup.list.setCurrentRow(1)
        self.assertEqual(self.popup.committed.toPlainText(), '先前送出的修正')
        self.popup.list.setCurrentRow(2)                                   # excluded: none
        self.assertEqual(self.popup.committed.toPlainText(), '')
        # Submitting row 0 shows the submitted text at once, and the popup stays open.
        self.popup.list.setCurrentRow(0)
        self.popup.edit.setPlainText('剛剛送出的版本')
        QTest.keyClick(self.popup.edit, Qt.Key_Return)
        self.wait_paste()
        self.assertEqual(self.popup.committed.toPlainText(), '剛剛送出的版本')

    def test_label_button_also_updates_the_committed_box(self):
        self.popup.open_popup()
        QTest.mouseClick(self.popup.verify_button, Qt.LeftButton)
        self.assertEqual(self.popup.committed.toPlainText(), '測試句子編號11 hello 11')

    def test_enter_on_the_list_pastes_once_although_it_fires_twice(self):
        self.popup.open_popup()
        self.popup.list.setFocus()
        QTest.keyClick(self.popup.list, Qt.Key_Return)
        self.wait_paste()
        self.assertEqual(len(self.pasted), 1)

    def test_a_weak_enter_does_not_downgrade_a_strong_label_on_screen(self):
        self.popup.open_popup()
        QTest.keyClick(self.popup.edit, Qt.Key_Return, Qt.ShiftModifier)   # accept
        self.wait_paste()
        self.popup._last_submit = 0.0                                      # skip debounce
        QTest.keyClick(self.popup.edit, Qt.Key_Return)                     # weak
        self.wait_paste()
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
        self.wait_paste()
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
        self.assertEqual(self.popup.height(), max(cp.POPUP_HEIGHT, self.popup.height()))
        self.assertLess(self.popup.list.height(), self.popup.height())

    def test_refresh_when_hidden_does_nothing(self):
        self.popup.refresh()
        self.assertEqual(self.popup.list.count(), 0)

    def test_new_label_shows_on_next_open(self):
        self.popup.open_popup()
        QTest.keyClick(self.popup.edit, Qt.Key_Return, Qt.ShiftModifier)
        self.wait_paste()
        self.popup.open_popup()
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
        self.assertEqual(self.pasted, [('測試句子編號11 hello 11', '0xACTIVE')])

    def test_shift_enter_on_unchanged_text_is_a_verified_label(self):
        self.popup.open_popup()
        QTest.keyClick(self.popup.edit, Qt.Key_Return, Qt.ShiftModifier)
        self.wait_paste()
        self._assert_verified_label()

    def test_label_button_labels_but_neither_pastes_nor_closes(self):
        self.popup.open_popup()
        QTest.mouseClick(self.popup.verify_button, Qt.LeftButton)
        self.wait_paste()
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
        self.wait_paste()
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
        self.wait_paste()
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
        from ui.correction_popup import WINDOW_TITLE
        self.assertEqual(self.popup.windowTitle(), WINDOW_TITLE)
        self.assertEqual(WINDOW_TITLE, 'WhisperWriter correction')  # rc.lua matches this
        self.assertFalse(self.popup.windowFlags() & Qt.WindowStaysOnTopHint)

    def test_fixed_size_dialog_so_a_tiling_wm_floats_it(self):
        # min == max in WM_NORMAL_HINTS plus dialog type is what keeps awesome from tiling it.
        self.assertTrue(self.popup.windowFlags() & Qt.Dialog == Qt.Dialog)
        self.assertEqual(self.popup.minimumSize(), self.popup.maximumSize())
        self.assertEqual((self.popup.width(), self.popup.height()), (cp.POPUP_WIDTH, cp.POPUP_HEIGHT))
        # ...and the content must actually fit in that fixed size.
        self.assertLessEqual(self.popup.layout().minimumSize().height(), cp.POPUP_HEIGHT)

    # -- the title strip: the only way to move the frameless popup on Windows ----------

    def press_strip(self, button=Qt.LeftButton):
        QTest.mousePress(self.popup.title_strip, button, Qt.NoModifier, QPoint(20, 5))

    def test_title_strip_is_the_top_row_and_says_what_the_window_is(self):
        self.popup.open_popup()
        strip = self.popup.title_strip
        self.assertEqual(strip.text(), '修正最近的口述')
        self.assertTrue(strip.isVisible())
        self.assertEqual(strip.cursor().shape(), Qt.SizeAllCursor)
        top = strip.mapTo(self.popup, QPoint(0, 0))
        self.assertEqual(top.y(), cp.BORDER_PX)  # the first thing inside the border
        self.assertLess(strip.geometry().bottom(), self.popup.list.mapTo(self.popup, QPoint(0, 0)).y())
        # still the fixed-size dialog that keeps a tiling WM floating it, content included
        self.assertEqual(self.popup.minimumSize(), self.popup.maximumSize())
        self.assertLessEqual(self.popup.layout().minimumSize().height(), self.popup.height())
        self.assertIs(self.popup.focusWidget(), self.popup.edit)  # the strip takes no focus

    def test_press_on_the_strip_asks_the_window_system_to_move(self):
        self.popup.open_popup()
        handle = mock.Mock()
        handle.startSystemMove.return_value = True
        with mock.patch.object(self.popup, 'windowHandle', return_value=handle):
            self.press_strip()
        handle.startSystemMove.assert_called_once_with()
        self.assertIsNone(self.popup._manual_origin)  # no manual drag on top of the native one

    def test_other_buttons_and_other_widgets_do_not_start_a_move(self):
        self.popup.open_popup()
        handle = mock.Mock()
        with mock.patch.object(self.popup, 'windowHandle', return_value=handle):
            self.press_strip(Qt.RightButton)
            QTest.mousePress(self.popup.edit, Qt.LeftButton, Qt.NoModifier, QPoint(5, 5))
        handle.startSystemMove.assert_not_called()

    def test_manual_move_only_when_the_system_move_is_declined(self):
        self.popup.open_popup()
        self.popup.move(100, 100)
        handle = mock.Mock()
        handle.startSystemMove.return_value = False
        with mock.patch.object(self.popup, 'windowHandle', return_value=handle):
            self.popup._begin_move(QPoint(150, 110))
        self.popup._manual_move(QPoint(180, 150))
        self.assertEqual((self.popup.x(), self.popup.y()), (130, 140))
        self.popup._end_manual_move()
        self.popup._manual_move(QPoint(500, 500))
        self.assertEqual((self.popup.x(), self.popup.y()), (130, 140))  # released: ignored

    def test_manual_move_without_a_window_handle(self):
        self.popup.open_popup()
        self.popup.move(50, 60)
        with mock.patch.object(self.popup, 'windowHandle', return_value=None):
            self.popup._begin_move(QPoint(60, 70))
        self.popup._manual_move(QPoint(70, 90))
        self.assertEqual((self.popup.x(), self.popup.y()), (60, 80))

    # -- remembering where the user put it ----------------------------------------

    def test_a_strip_drag_is_saved_when_the_popup_closes_and_restored_on_open(self):
        self.popup.open_popup()
        handle = mock.Mock()
        handle.startSystemMove.return_value = True
        with mock.patch.object(self.popup, 'windowHandle', return_value=handle):
            self.press_strip()
        self.popup.move(37, 41)  # what the window system's move would have done
        self.popup.close()
        self.assertEqual(cp.load_position(), QPoint(37, 41))
        self.assertTrue(os.path.isfile(os.path.join(self.appdata, 'WhisperWriter', cp.POSITION_FILE)))
        from PySide6.QtGui import QCursor
        QCursor.setPos(400, 400)  # the pointer is elsewhere: the saved spot wins
        self.popup.open_popup()
        self.assertEqual((self.popup.x(), self.popup.y()), (37, 41))

    def test_the_position_is_written_shortly_after_the_drag_settles(self):
        self.popup.open_popup()
        with mock.patch.object(self.popup, 'windowHandle', return_value=None):
            self.press_strip()
        self.popup.move(21, 22)
        self.assertIsNone(cp.load_position())  # debounced, not yet
        QTest.qWait(cp.SAVE_POSITION_DELAY_MS + 200)
        self.assertEqual(cp.load_position(), QPoint(21, 22))

    def test_placement_at_the_pointer_is_never_saved(self):
        from PySide6.QtGui import QCursor
        QCursor.setPos(300, 200)
        self.popup.open_popup()
        self.popup.move(5, 5)  # a window manager's own move (Meta+drag) is not the strip
        self.popup.close()
        self.assertIsNone(cp.load_position())
        self.assertFalse(os.path.exists(os.path.join(self.appdata, 'WhisperWriter', cp.POSITION_FILE)))

    def test_saved_position_off_every_screen_falls_back_to_the_pointer(self):
        from PySide6.QtGui import QCursor
        cp.save_position(QPoint(-9000, 12000))  # a monitor that is no longer connected
        QCursor.setPos(300, 200)
        self.popup.open_popup()
        screen = QApplication.primaryScreen().availableGeometry()
        want_x = max(screen.left(), min(300 - cp.POINTER_INSET, screen.right() - self.popup.width() + 1))
        want_y = max(screen.top(), min(200 - cp.POINTER_INSET, screen.bottom() - self.popup.height() + 1))
        self.assertEqual((self.popup.x(), self.popup.y()), (want_x, want_y))
        self.assertTrue(self.popup.geometry().contains(QCursor.pos()))

    def test_saved_position_partly_off_screen_is_clamped_onto_it(self):
        screen = QApplication.primaryScreen().availableGeometry()
        # the strip's middle is on screen, the window hangs off the right and the bottom
        cp.save_position(QPoint(screen.right() - 200, screen.bottom() - 100))
        self.popup.open_popup()
        self.assertTrue(screen.contains(self.popup.geometry()))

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
        self.wait_paste()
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

    def test_enter_in_list_submits_exactly_once(self):
        self.popup.open_popup()
        self.popup.list.setFocus()
        QTest.keyClick(self.popup.list, Qt.Key_Return)
        self.wait_paste()
        self.assertEqual(len(self.weak()), 1)
        self.assertEqual(len(self.pasted), 1)

    def test_play_button_plays_selected_wav(self):
        self.popup.open_popup()
        self.assertTrue(self.popup.play_button.isEnabled())
        self.popup.play_button.click()
        self.assertEqual(self.played, [os.path.join(self.tmp, WAV_NAMES[11])])
        self.popup.list.setCurrentRow(5)  # no wav on disk for this one
        self.assertFalse(self.popup.play_button.isEnabled())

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
        self.assertEqual(self.popup.empty_label.text(), 'no recent dictation')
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
        import main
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

        self.host = Host()
        self.host.correction_popup = Popup()
        self.host.start_ipc_server()

    def tearDown(self):
        self.host.ipc_server.close()
        os.environ.pop('WHISPERWRITER_IPC_NAME', None)

    def run_client(self, name=None, args=()):
        env = dict(os.environ, QT_QPA_PLATFORM='offscreen')
        if name:
            env['WHISPERWRITER_IPC_NAME'] = name
        proc = subprocess.Popen([os.path.join(REPO, 'bin', 'whisper-correct'), *args], env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        deadline = time.time() + 10
        while proc.poll() is None and time.time() < deadline:
            QTest.qWait(20)  # keep the server's event loop turning while the client runs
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
            QTest.qWait(100)
            s.abort()
        self.assertEqual(self.opened, [])

    def test_socket_is_user_only(self):
        # QLocalServer.UserAccessOption: the socket file must not be reachable by others.
        mode = os.stat(self.host.ipc_server.fullServerName()).st_mode & 0o777
        self.assertEqual(mode & 0o077, 0, oct(mode))


if __name__ == '__main__':
    unittest.main(verbosity=2)
