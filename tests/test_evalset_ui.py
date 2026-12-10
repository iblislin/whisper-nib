# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Headless tests for the eval-set Qt tool.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python tests/test_evalset_ui.py -v

Every test builds a synthetic recordings dir under a TemporaryDirectory, so the real
recordings/ (the user's voice and dictation) is never read or written. `play` and
`Recorder` are replaced with fakes: no audio device is touched.
"""
import json
import os
import stat
import sys
import tempfile
import time
import unittest

import numpy as np
import soundfile as sf

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import sounddevice as sd
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPlainTextEdit, QWidget

from whisperwriter.evalset import store
from whisperwriter.evalset import ui

APP = QApplication.instance() or QApplication(sys.argv)

SR = 16000
# A string that must never reach a widget: it sits in the text column of index.tsv.
MARKER = 'ZQXMARKERzqx'

# (wav, seconds): one short, one mid, one long, so the queue has three clips.
ROWS = [
    ('20261101-000001-001.wav', 5.0),
    ('20261101-000002-002.wav', 15.0),
    ('20261101-000003-003.wav', 45.0),
]


def write_wav(path, seconds):
    sf.write(path, np.zeros(int(SR * seconds), dtype=np.int16), SR, subtype='PCM_16')


def make_recordings(tmp):
    with open(os.path.join(tmp, 'index.tsv'), 'w', encoding='utf-8') as f:
        for wav, _ in ROWS:
            f.write(f'{wav}\t1.50\t{MARKER} 測試 {wav} \n')
    for wav, seconds in ROWS:
        write_wav(os.path.join(tmp, wav), seconds)


def wait_until(cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        QTest.qWait(10)
    return cond()


def records(rec_dir):
    path = os.path.join(rec_dir, 'evalset', 'evalset.jsonl')
    if not os.path.exists(path):
        return []
    with open(path, encoding='utf-8') as f:
        return [json.loads(line) for line in f if line.strip()]


def all_visible_strings(win):
    """Every string any widget in the tree could show."""
    out = [win.windowTitle()]
    for w in [win] + win.findChildren(QWidget):
        for attr in ('text', 'toPlainText', 'placeholderText', 'toolTip', 'windowTitle'):
            fn = getattr(w, attr, None)
            if callable(fn):
                try:
                    out.append(str(fn()))
                except TypeError:
                    pass
    return out


class FakeRecorder:
    """Stands in for ui.Recorder; the class attributes let a test steer it."""
    audio = np.zeros(16000, dtype=np.int16)   # 1 s
    start_error = None
    instances = []

    def __init__(self):
        FakeRecorder.instances.append(self)
        self.started = False

    def start(self):
        if FakeRecorder.start_error is not None:
            raise FakeRecorder.start_error
        self.started = True

    def stop(self):
        self.started = False
        return FakeRecorder.audio


class UiTestCase(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.rec = self._td.name
        make_recordings(self.rec)

        self.played = []
        self._orig = (ui.play, ui.Recorder)
        ui.play = lambda path: self.played.append(path)
        ui.Recorder = FakeRecorder
        FakeRecorder.audio = np.zeros(16000, dtype=np.int16)
        FakeRecorder.start_error = None
        FakeRecorder.instances = []
        self.addCleanup(self._restore)

    def _restore(self):
        ui.play, ui.Recorder = self._orig

    def listen_window(self):
        win = ui.ListenWindow(self.rec)
        self.addCleanup(win.close)
        win.show()
        self.assertTrue(wait_until(lambda: win.is_ready), 'queue never finished loading')
        return win

    def read_window(self, lines=('第一句。', '第二句。', '第三句。')):
        script = os.path.join(self.rec, 'script.txt')
        with open(script, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
        win = ui.ReadWindow(self.rec, script)
        self.addCleanup(win.close)
        win.show()
        return win


class ListenTests(UiTestCase):
    def test_listen_never_shows_index_text(self):
        win = self.listen_window()
        strings = all_visible_strings(win)
        # Positive control: the walk really sees the progress label.
        self.assertTrue(any('35' in s for s in strings), strings)
        self.assertFalse([s for s in strings if MARKER in s])
        win.close()

    def test_save_disabled_when_empty(self):
        win = self.listen_window()
        self.assertFalse(win.save_button.isEnabled())
        win.ref_edit.setPlainText('   ')
        self.assertFalse(win.save_button.isEnabled())
        win.ref_edit.setPlainText('你好')
        self.assertTrue(win.save_button.isEnabled())

    def test_listen_save_advances_and_persists(self):
        queue = store.listen_queue(self.rec)
        self.assertGreaterEqual(len(queue), 2)
        win = self.listen_window()
        self.assertEqual(win.current_wav, queue[0][0])
        self.assertEqual(self.played[-1], os.path.join(self.rec, queue[0][0]))

        win.ref_edit.setPlainText('這是我聽到的內容')
        win.save_button.click()

        recs = records(self.rec)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]['kind'], 'free')
        self.assertEqual(recs[0]['ref'], '這是我聽到的內容')
        self.assertEqual(recs[0]['source_wav'], queue[0][0])
        self.assertEqual(win.current_wav, queue[1][0])
        self.assertEqual(win.ref_edit.toPlainText(), '')
        self.assertFalse(win.save_button.isEnabled())
        self.assertEqual(self.played[-1], os.path.join(self.rec, queue[1][0]))

    def test_skip_persists_and_advances(self):
        queue = store.listen_queue(self.rec)
        win = self.listen_window()
        win.skip_button.click()
        self.assertEqual(records(self.rec), [{'skipped': queue[0][0]}])
        self.assertEqual(win.current_wav, queue[1][0])
        self.assertNotIn(queue[0][0], [w for w, _ in store.listen_queue(self.rec)])

    def test_done_screen_when_queue_exhausted(self):
        win = self.listen_window()
        for _ in range(len(ROWS)):
            win.skip_button.click()
        self.assertIsNone(win.current_wav)
        self.assertFalse(win.done_label.isHidden())
        self.assertTrue(win.ref_edit.isHidden())
        self.assertFalse(win.save_button.isEnabled())

    def add_wavs(self, prefix, count, seconds):
        names = [f'{prefix}-{i:03d}.wav' for i in range(count)]
        for name in names:
            write_wav(os.path.join(self.rec, name), seconds)
        with open(os.path.join(self.rec, 'index.tsv'), 'a', encoding='utf-8') as f:
            f.write(''.join(f'{n}\t0.4\tx\n' for n in names))
        return names

    def test_skips_do_not_eat_the_quota(self):
        # 20 extra short clips + the fixture's one: 21 candidates, quota 15, 3 skipped.
        self.add_wavs('20261102-000000', 20, 4.0)
        win = self.listen_window()
        skipped = 0
        saved = 0
        while win.current_wav is not None and saved < 15:
            if skipped < 3 and store.bucket_of(win._duration) == 'short':
                win.skip_button.click()
                skipped += 1
                continue
            if store.bucket_of(win._duration) != 'short':
                win.skip_button.click()   # not under test; keep the focus on the short bucket
                continue
            win.ref_edit.setPlainText('聽到的')
            win.save_button.click()
            saved += 1
        self.assertEqual(saved, 15)
        self.assertEqual(store.progress(self.rec)['short'], 15)
        # Short quota met: the 3 leftover short candidates are never offered again.
        while win.current_wav is not None:
            self.assertNotEqual(store.bucket_of(win._duration), 'short')
            win.skip_button.click()

    def test_done_text_quota_met(self):
        self.add_wavs('20261102-000000', 20, 4.0)
        self.add_wavs('20261103-000000', 20, 15.0)
        self.add_wavs('20261104-000000', 20, 45.0)
        win = self.listen_window()
        while win.current_wav is not None:
            win.ref_edit.setPlainText('聽到的')
            win.save_button.click()
        self.assertEqual(store.progress(self.rec)['free'], 35)
        self.assertEqual(win.done_label.text(), '35 段都完成了，謝謝！')

    def test_done_text_candidates_exhausted_before_quota(self):
        win = self.listen_window()      # 1 short + 1 mid + 1 long, far below quota
        while win.current_wav is not None:
            win.ref_edit.setPlainText('聽到的')
            win.save_button.click()
        text = win.done_label.text()
        self.assertIn('已儲存 3 段', text)
        self.assertIn('沒有更多還沒標過的錄音', text)
        self.assertIn('短（3–10 秒）', text)
        self.assertNotIn('--recordings-dir', text)
        self.assertNotIn('都完成了', text)

    def test_done_text_no_candidates_names_recordings_dir(self):
        for name in os.listdir(self.rec):
            if name.endswith('.wav'):
                os.unlink(os.path.join(self.rec, name))
        win = self.listen_window()
        text = win.done_label.text()
        self.assertIn('--recordings-dir', text)
        self.assertIn(self.rec, text)
        self.assertNotIn('都完成了', text)

    def test_seek_slices_into_private_temp_and_cleans_up(self):
        queue = store.listen_queue(self.rec)
        duration = queue[0][1]
        win = self.listen_window()
        win.seek(+3)
        tmp = self.played[-1]
        evalset_dir = os.path.join(self.rec, 'evalset')
        self.assertEqual(os.path.dirname(tmp), evalset_dir)
        self.assertEqual(stat.S_IMODE(os.stat(tmp).st_mode), 0o600)
        self.assertAlmostEqual(sf.info(tmp).duration, duration - 3, delta=0.5)
        # The original recording is untouched and was never the thing played here.
        self.assertNotEqual(tmp, os.path.join(self.rec, queue[0][0]))
        win.close()
        self.assertFalse(os.path.exists(tmp))
        self.assertEqual([n for n in os.listdir(evalset_dir) if n.endswith('.wav')], [])

    def test_seek_back_past_start_replays_original(self):
        queue = store.listen_queue(self.rec)
        win = self.listen_window()
        win.seek(-3)
        self.assertEqual(self.played[-1], os.path.join(self.rec, queue[0][0]))

    def test_playback_error_shows_label_and_keeps_window(self):
        def broken(path):
            raise ui.PlaybackError('no player')
        ui.play = broken
        win = self.listen_window()
        self.assertNotEqual(win.status_label.text(), '')
        self.assertTrue(win.isVisible())

    def test_empty_queue_shows_done(self):
        for name in os.listdir(self.rec):
            if name.endswith('.wav'):
                os.unlink(os.path.join(self.rec, name))
        win = self.listen_window()
        self.assertIsNone(win.current_wav)
        self.assertFalse(win.done_label.isHidden())

    def test_save_commits_ime_preedit_first(self):
        calls = []

        class FakeIM:
            def commit(self):
                calls.append('commit')

        orig = ui.QGuiApplication
        ui.QGuiApplication = type('FakeGui', (), {'inputMethod': staticmethod(lambda: FakeIM())})
        self.addCleanup(setattr, ui, 'QGuiApplication', orig)
        win = self.listen_window()
        win.ref_edit.setPlainText('你好')
        win.save_button.click()
        self.assertEqual(calls, ['commit'])
        self.assertEqual(len(records(self.rec)), 1)


DRAFT_LINE = '草稿：原版 large-v3-turbo（請改到正確）'
MODEL = 'mobiuslabsgmbh/faster-whisper-large-v3-turbo@0123abcd'


class DraftTests(UiTestCase):
    """2026-12-10: a third-party model's draft prefills the box; the saved row says so."""

    def write_drafts(self, drafts):
        """drafts: {wav: text}; one drafts.jsonl line each."""
        d = store.ensure_dir(self.rec)
        with open(os.path.join(d, 'drafts.jsonl'), 'w', encoding='utf-8') as f:
            for wav, text in drafts.items():
                f.write(json.dumps({'wav': wav, 'draft': text, 'draft_model': MODEL,
                                    'revision': '0123abcd'}, ensure_ascii=False) + '\n')

    def queue(self):
        return [w for w, _ in store.listen_queue(self.rec)]

    def test_no_drafts_file_means_a_blank_box_and_no_draft_line(self):
        win = self.listen_window()
        self.assertEqual(win.ref_edit.toPlainText(), '')
        self.assertTrue(win.draft_label.isHidden())
        self.assertFalse([s for s in all_visible_strings(win) if '草稿' in s])

    def test_draft_prefills_the_box_with_the_cursor_at_the_start(self):
        q = self.queue()
        self.write_drafts({q[0]: '你好世介'})
        win = self.listen_window()
        self.assertEqual(win.current_wav, q[0])
        self.assertEqual(win.ref_edit.toPlainText(), '你好世介')
        self.assertEqual(win.ref_edit.textCursor().position(), 0)
        self.assertFalse(win.draft_label.isHidden())
        self.assertEqual(win.draft_label.text(), DRAFT_LINE)
        self.assertTrue(win.save_button.isEnabled())
        win.ref_edit.insertPlainText('X')           # still editable, typed at the cursor
        self.assertEqual(win.ref_edit.toPlainText(), 'X你好世介')

    def test_saved_row_is_assisted_and_keeps_the_draft(self):
        q = self.queue()
        self.write_drafts({q[0]: '你好世介'})
        win = self.listen_window()
        win.ref_edit.setPlainText('你好世界')
        win.save_button.click()
        row = records(self.rec)[0]
        self.assertIs(row['assisted'], True)
        self.assertEqual(row['draft'], '你好世介')
        self.assertEqual(row['draft_model'], MODEL)
        self.assertEqual(row['ref'], '你好世界')

    def test_clearing_the_box_and_retyping_is_still_assisted(self):
        q = self.queue()
        self.write_drafts({q[0]: '舊草稿'})
        win = self.listen_window()
        win.ref_edit.clear()
        win.ref_edit.setPlainText('全部重打')
        win.save_button.click()
        row = records(self.rec)[0]
        self.assertIs(row['assisted'], True)
        self.assertEqual(row['draft'], '舊草稿')

    def test_a_clip_without_a_draft_is_blank_blind_and_hides_the_line(self):
        q = self.queue()
        self.write_drafts({q[0]: '第一段草稿'})       # only the first clip has one
        win = self.listen_window()
        win.ref_edit.setPlainText('第一段')
        win.save_button.click()
        self.assertEqual(win.current_wav, q[1])
        self.assertEqual(win.ref_edit.toPlainText(), '')      # not the previous clip's draft
        self.assertTrue(win.draft_label.isHidden())
        self.assertFalse(win.save_button.isEnabled())
        win.ref_edit.setPlainText('第二段')
        win.save_button.click()
        first, second = records(self.rec)
        self.assertIs(first['assisted'], True)
        for key in ('assisted', 'draft', 'draft_model'):
            self.assertNotIn(key, second)

    def test_a_draft_does_not_leak_to_the_next_clip_after_a_skip(self):
        q = self.queue()
        self.write_drafts({q[0]: '第一段草稿', q[1]: '第二段草稿'})
        win = self.listen_window()
        win.skip_button.click()
        self.assertEqual(win.current_wav, q[1])
        self.assertEqual(win.ref_edit.toPlainText(), '第二段草稿')
        win.skip_button.click()
        self.assertEqual(win.current_wav, q[2])
        self.assertEqual(win.ref_edit.toPlainText(), '')
        self.assertTrue(win.draft_label.isHidden())

    def test_a_draft_for_an_already_saved_clip_is_never_shown(self):
        q = self.queue()
        store.save_clip(self.rec, kind='free', ref='先前存的', source_wav=q[0])
        before = records(self.rec)
        self.write_drafts({q[0]: '不該出現', q[1]: '第二段草稿'})
        win = self.listen_window()
        self.assertNotEqual(win.current_wav, q[0])
        self.assertFalse([s for s in all_visible_strings(win) if '不該出現' in s])
        self.assertEqual(records(self.rec), before)           # existing rows untouched

    def test_the_draft_line_hides_on_the_done_screen(self):
        q = self.queue()
        self.write_drafts({q[0]: '草稿'})
        win = self.listen_window()
        for _ in range(len(ROWS)):
            win.skip_button.click()
        self.assertIsNone(win.current_wav)
        self.assertTrue(win.draft_label.isHidden())


class ReadTests(UiTestCase):
    def test_read_save_uses_recorded_audio(self):
        win = self.read_window()
        self.assertEqual(win.ref_edit.toPlainText(), '第一句。')
        self.assertFalse(win.save_button.isEnabled())   # nothing recorded yet
        win.toggle_record()
        self.assertTrue(FakeRecorder.instances[-1].started)
        win.toggle_record()
        self.assertTrue(win.save_button.isEnabled())

        win.save_button.click()
        recs = records(self.rec)
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]['kind'], 'read')
        self.assertEqual(recs[0]['duration'], 1.0)
        self.assertEqual(recs[0]['ref'], '第一句。')
        self.assertEqual(recs[0]['script_line'], 0)
        self.assertEqual(win.ref_edit.toPlainText(), '第二句。')

    def test_edited_ref_is_saved_and_line_still_counts_as_done(self):
        win = self.read_window()
        win.toggle_record()
        win.toggle_record()
        win.ref_edit.setPlainText('我實際念的是這樣')
        win.save_button.click()
        self.assertEqual(records(self.rec)[0]['ref'], '我實際念的是這樣')
        self.assertEqual(store.saved_script_lines(self.rec), {0})
        win.close()
        # A new session resumes at the next line, whatever ref text was saved.
        again = self.read_window()
        self.assertEqual(again.ref_edit.toPlainText(), '第二句。')

    def test_record_error_shows_label(self):
        FakeRecorder.start_error = sd.PortAudioError('no input device')
        win = self.read_window()
        win.toggle_record()
        self.assertNotEqual(win.status_label.text(), '')
        self.assertTrue(win.isVisible())
        self.assertFalse(win.save_button.isEnabled())

    def test_empty_recording_is_not_savable(self):
        FakeRecorder.audio = np.zeros(0, dtype=np.int16)
        win = self.read_window()
        win.toggle_record()
        win.toggle_record()
        self.assertFalse(win.save_button.isEnabled())
        self.assertNotEqual(win.status_label.text(), '')

    def test_rerecord_discards_and_records_again(self):
        win = self.read_window()
        win.toggle_record()
        win.toggle_record()
        self.assertTrue(win.save_button.isEnabled())
        win.rerecord_button.click()
        self.assertFalse(win.save_button.isEnabled())
        self.assertTrue(FakeRecorder.instances[-1].started)

    def test_replay_plays_recorded_take_from_private_temp(self):
        win = self.read_window()
        win.toggle_record()
        win.toggle_record()
        win.replay_button.click()
        tmp = self.played[-1]
        self.assertEqual(os.path.dirname(tmp), os.path.join(self.rec, 'evalset'))
        self.assertEqual(stat.S_IMODE(os.stat(tmp).st_mode), 0o600)
        win.close()
        self.assertFalse(os.path.exists(tmp))

    def test_done_screen_when_script_exhausted(self):
        win = self.read_window(lines=('只有一句。',))
        win.toggle_record()
        win.toggle_record()
        win.save_button.click()
        self.assertFalse(win.done_label.isHidden())
        self.assertTrue(win.ref_edit.isHidden())

    def test_read_save_commits_ime_preedit_first(self):
        calls = []

        class FakeIM:
            def commit(self):
                calls.append('commit')

        orig = ui.QGuiApplication
        ui.QGuiApplication = type('FakeGui', (), {'inputMethod': staticmethod(lambda: FakeIM())})
        self.addCleanup(setattr, ui, 'QGuiApplication', orig)
        win = self.read_window()
        win.toggle_record()
        win.toggle_record()
        win.save_button.click()
        self.assertEqual(calls, ['commit'])
        self.assertEqual(len(records(self.rec)), 1)

    def test_script_line_is_raw_index_with_blank_lines(self):
        win = self.read_window(lines=('第一句。', '', '第三句。'))
        win.toggle_record()
        win.toggle_record()
        win.save_button.click()
        self.assertEqual(win.ref_edit.toPlainText(), '第三句。')
        win.toggle_record()
        win.toggle_record()
        win.save_button.click()
        self.assertEqual([r['script_line'] for r in records(self.rec)], [0, 2])
        self.assertEqual(store.saved_script_lines(self.rec), {0, 2})

    def test_missing_script_shows_error(self):
        win = ui.ReadWindow(self.rec, os.path.join(self.rec, 'nope.txt'))
        self.addCleanup(win.close)
        win.show()
        self.assertNotEqual(win.status_label.text(), '')
        self.assertTrue(win.isVisible())


class RecorderTests(unittest.TestCase):
    def test_recorder_stop_without_start_is_empty_int16(self):
        out = ui.Recorder().stop()
        self.assertEqual(out.dtype, np.int16)
        self.assertEqual(len(out), 0)


if __name__ == '__main__':
    unittest.main()
