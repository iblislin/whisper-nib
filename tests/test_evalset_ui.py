# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Headless tests for the eval-set Qt tool.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python tests/test_evalset_ui.py -v

Every test builds a synthetic recordings dir under a TemporaryDirectory, so the real
recordings/ (the user's voice and dictation) is never read or written. The windows' player is
the app's AudioPlayer on a fake output stream, and `Recorder` is a fake: no audio device is
touched and nothing is heard.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import os
import stat
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np
import soundfile as sf

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import sounddevice as sd
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPlainTextEdit, QWidget

from button_form import is_labeled, wrong_forms
from wait_support import assert_within
from widget_support import close_and_delete
from whispernib.audio_player import AudioPlayer
from whispernib.evalset import store
from whispernib.evalset import ui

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


class FakeSd:
    """The query calls of sounddevice on an imaginary machine: an output device, a USB mic and
    the built-in mic, which is the default input. UiTestCase patches it over sounddevice, so no
    test depends on the machine it runs on."""
    DEVICES = [
        {'name': 'Speakers', 'hostapi': 1, 'max_input_channels': 0},
        {'name': 'USB Mic', 'hostapi': 1, 'max_input_channels': 1},
        {'name': 'Built-in Mic', 'hostapi': 1, 'max_input_channels': 1},
    ]
    HOSTAPIS = [{'name': 'MME'}, {'name': 'WASAPI'}]
    DEFAULT_INPUT = 2

    def query_devices(self, index=None, kind=None):
        if kind == 'input':
            return dict(self.DEVICES[self.DEFAULT_INPUT])
        return list(self.DEVICES) if index is None else self.DEVICES[index]

    def query_hostapis(self, index):
        return self.HOSTAPIS[index]


def device_named(index):
    """``{'name', 'host_api'}`` of FakeSd's device at ``index``; None is the default input."""
    fake = FakeSd()
    device = fake.query_devices(index) if index is not None else fake.query_devices(kind='input')
    return {'name': device['name'], 'host_api': fake.query_hostapis(device['hostapi'])['name']}


class FakeRecorder:
    """Stands in for ui.Recorder. ``device_for`` says which device the stream reports having
    opened for a requested index; the class attributes let a test steer it."""
    audio = np.zeros(16000, dtype=np.int16)   # 1 s
    start_error = None
    instances = []
    device_for = staticmethod(device_named)

    def __init__(self, device=None):
        FakeRecorder.instances.append(self)
        self.requested = device
        self.device = FakeRecorder.device_for(device)
        self.started = False

    def start(self):
        if FakeRecorder.start_error is not None:
            raise FakeRecorder.start_error
        self.started = True

    def stop(self):
        self.started = False
        return FakeRecorder.audio


class FakeStream:
    """The output stream an AudioPlayer opens: it makes no sound and keeps what was done to it.
    ``error`` (a class attribute) is raised by start() when set, as a broken device would."""
    error = None
    instances = []

    def __init__(self, samplerate, channels, callback):
        self.started = self.stopped = self.closed = False
        FakeStream.instances.append(self)

    def start(self):
        if FakeStream.error is not None:
            raise FakeStream.error
        self.started = True

    def stop(self):
        self.stopped = True

    def close(self):
        self.closed = True


class FakePlayer(AudioPlayer):
    """The app's AudioPlayer on a FakeStream. Every clip the window loads is appended to
    ``played``, which the test shares across the windows it opens."""

    def __init__(self, parent, played):
        super().__init__(parent, stream_factory=FakeStream)
        self._played = played

    def setSource(self, path):
        loaded = super().setSource(path)
        if loaded:
            self._played.append(path)
        return loaded


class UiTestCase(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.rec = self._td.name
        make_recordings(self.rec)

        self.played = []
        # confirm() is the one modal the windows open; the fake answers without a dialog
        self.confirms = []
        self.confirm_answer = True
        self._orig = (ui.new_player, ui.Recorder, ui.confirm)
        ui.new_player = lambda parent: FakePlayer(parent, self.played)
        ui.Recorder = FakeRecorder
        ui.confirm = self._fake_confirm
        FakeRecorder.audio = np.zeros(16000, dtype=np.int16)
        FakeRecorder.start_error = None
        FakeRecorder.instances = []
        FakeRecorder.device_for = staticmethod(device_named)
        FakeStream.error = None
        FakeStream.instances = []
        # The machine's audio devices are FakeSd's, whatever the machine running the test has.
        for name in ('query_devices', 'query_hostapis'):
            patch = mock.patch.object(ui.sd, name, getattr(FakeSd(), name))
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(self._restore)

    def _fake_confirm(self, parent, title, text, yes=None, no=None):
        self.confirms.append((title, text, yes, no))
        return self.confirm_answer

    def _restore(self):
        ui.new_player, ui.Recorder, ui.confirm = self._orig

    def listen_window(self):
        win = ui.ListenWindow(self.rec)
        self.addCleanup(close_and_delete, win)
        win.show()
        # The queue is read on a worker thread (ms normally); a loaded full suite can hold the
        # process for seconds, so wait with the suite's limit, not a fixed 5 s (#163, #135).
        assert_within(self, lambda: win.is_ready, 'the listen queue to finish loading')
        return win

    def read_window(self, lines=('第一句。', '第二句。', '第三句。'), sound_device=None):
        script = os.path.join(self.rec, 'script.txt')
        with open(script, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
        win = ui.ReadWindow(self.rec, script, sound_device=sound_device)
        self.addCleanup(close_and_delete, win)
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

    def test_playback_error_is_shown_in_the_window_and_keeps_it(self):
        FakeStream.error = OSError('no output device')
        win = self.listen_window()
        self.assertIn('無法播放', win.status_label.text())
        self.assertIn('no output device', win.status_label.text())
        self.assertTrue(win.isVisible())

    def test_a_second_play_stops_the_first(self):
        win = self.listen_window()
        first = FakeStream.instances[-1]
        self.assertTrue(first.started)
        win.replay()
        second = FakeStream.instances[-1]
        self.assertIsNot(first, second)
        self.assertTrue(first.stopped and first.closed)
        self.assertTrue(second.started)
        self.assertEqual(win.player.playbackState(), AudioPlayer.PlayingState)

    def test_closing_the_window_stops_the_sound(self):
        win = self.listen_window()
        stream = FakeStream.instances[-1]
        self.assertTrue(stream.started)
        win.close()
        self.assertTrue(stream.stopped and stream.closed)
        self.assertEqual(win.player.playbackState(), AudioPlayer.StoppedState)

    def test_an_empty_clip_says_it_has_no_sound(self):
        win = self.listen_window()
        empty = os.path.join(self.rec, 'empty.wav')
        sf.write(empty, np.zeros(0, dtype=np.int16), SR, subtype='PCM_16')
        self.assertFalse(win._play(empty))
        self.assertIn('沒有聲音', win.status_label.text())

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

    def test_a_take_records_the_device_it_was_opened_from(self):
        win = self.read_window(sound_device='USB Mic')
        win.toggle_record()
        win.toggle_record()
        win.save_button.click()
        rec = records(self.rec)[0]
        self.assertEqual(rec['input_device'], 'USB Mic')
        self.assertEqual(rec['host_api'], 'WASAPI')

    def test_a_take_whose_device_cannot_be_named_records_null(self):
        FakeRecorder.device_for = staticmethod(lambda index: None)
        win = self.read_window()
        win.toggle_record()
        win.toggle_record()
        win.save_button.click()
        rec = records(self.rec)[0]
        self.assertIn('input_device', rec)
        self.assertIsNone(rec['input_device'])
        self.assertIsNone(rec['host_api'])

    def test_a_take_keeps_its_device_while_a_saved_clip_is_open(self):
        win = self.read_window(sound_device='USB Mic')
        win.toggle_record()
        win.toggle_record()
        win.save_button.click()                     # read-001 saved; line 2 is shown
        win.toggle_record()                         # line 2 is taken from the same microphone
        win.toggle_record()
        win.open_done('read-001')                   # the take is parked here
        win.cancel_edit()                           # and comes back
        self.assertTrue(win.save_button.isEnabled())
        win.save_button.click()
        rec = records(self.rec)[-1]
        self.assertEqual(rec['script_line'], 1)
        self.assertEqual((rec['input_device'], rec['host_api']), ('USB Mic', 'WASAPI'))

    def test_a_playback_error_on_opening_a_saved_clip_stays_on_the_line(self):
        win = self.read_window()
        win.toggle_record()
        win.toggle_record()
        win.save_button.click()
        FakeStream.error = OSError('gone')
        win.open_done('read-001')
        self.assertIn('無法播放', win.status_label.text())

    def test_a_saved_clip_without_device_fields_still_opens(self):
        store.ensure_dir(self.rec)
        write_wav(os.path.join(self.rec, 'evalset', 'read-001.wav'), 1.0)
        old = {'id': 'read-001', 'kind': 'read', 'wav': 'read-001.wav', 'source_wav': None,
               'duration': 1.0, 'ref': '舊的紀錄', 'script_line': 0,
               'created': '2026-12-01T00:00:00+0800'}
        with open(os.path.join(self.rec, 'evalset', 'evalset.jsonl'), 'a',
                  encoding='utf-8') as f:
            f.write(json.dumps(old, ensure_ascii=False) + '\n')
        win = self.read_window()
        self.assertEqual(win._done_ids, ['read-001'])
        win.open_done('read-001')
        self.assertEqual(win.ref_edit.toPlainText(), '舊的紀錄')
        self.assertNotIn('input_device', store.get_clip(self.rec, 'read-001'))

    def test_closing_the_read_window_stops_the_sound(self):
        win = self.read_window()
        win.toggle_record()
        win.toggle_record()
        win.replay_button.click()
        stream = FakeStream.instances[-1]
        self.assertTrue(stream.started)
        win.close()
        self.assertTrue(stream.stopped and stream.closed)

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
        self.addCleanup(close_and_delete, win)
        win.show()
        self.assertNotEqual(win.status_label.text(), '')
        self.assertTrue(win.isVisible())


def table_rows(table):
    """The text of every body cell of a table, zero-width breaks removed."""
    return [[table.cell(r, c) for c in range(table.column_count())]
            for r in range(table.row_count())]


HINT = '贅詞（嗯、呃…）不用打'


class HintTests(UiTestCase):
    """2026-12-11: references are typed without filler words, and the window says so."""

    def test_listen_shows_the_hint_right_under_the_box(self):
        win = self.listen_window()
        self.assertEqual(win.filler_hint_label.text(), HINT)
        self.assertFalse(win.filler_hint_label.isHidden())
        lay = win.layout_
        self.assertEqual(lay.indexOf(win.filler_hint_label), lay.indexOf(win.ref_edit) + 1)

    def test_read_shows_the_hint_right_under_the_box(self):
        win = self.read_window()
        self.assertEqual(win.filler_hint_label.text(), HINT)
        lay = win.layout_
        self.assertEqual(lay.indexOf(win.filler_hint_label), lay.indexOf(win.ref_edit) + 1)

    def test_the_hint_is_not_read_modes_key_hint(self):
        # read mode already has a key-hint line above the box; it must stay a different label
        win = self.read_window()
        self.assertIsNot(win.filler_hint_label, win.hint_label)
        self.assertNotIn('贅詞', win.hint_label.text())


class DoneListTests(UiTestCase):
    """2026-12-11: saved clips are listed (「已完成」) and can be opened again to be corrected."""

    def saved(self, wav=ROWS[0][0], ref='原本的字'):
        return store.save_clip(self.rec, kind='free', ref=ref, source_wav=wav)

    def test_the_list_has_a_row_per_saved_clip(self):
        self.saved(ROWS[0][0], '第一段的字')
        store.save_clip(self.rec, kind='free', ref='有草稿的', source_wav=ROWS[1][0],
                        draft='草稿', draft_model='m@1')
        win = self.listen_window()
        self.assertEqual(win.done_title.text(), '已完成（2 段）')
        self.assertEqual(table_rows(win.done_table),
                         [['1', '盲聽', '5.0 秒', '第一段的字'],
                          ['2', '有草稿', '15.0 秒', '有草稿的']])

    def test_headers_name_the_columns(self):
        win = self.listen_window()
        self.assertEqual(list(win.done_table.headers),
                         ['編號', '類型', '長度', '內容'])

    def test_long_text_is_cut_to_20_characters(self):
        self.saved(ref='一二三四五六七八九十' * 3)
        win = self.listen_window()
        self.assertEqual(table_rows(win.done_table)[0][3], '一二三四五六七八九十' * 2 + '…')
        self.saved(ROWS[1][0], '一二三四五六七八九十' * 2)         # exactly 20: not cut
        win2 = self.listen_window()
        self.assertEqual(table_rows(win2.done_table)[1][3], '一二三四五六七八九十' * 2)

    def test_newlines_do_not_break_a_row(self):
        self.saved(ref='上\n下')
        win = self.listen_window()
        self.assertEqual(table_rows(win.done_table)[0][3], '上 下')

    def test_the_list_shows_only_this_windows_kind(self):
        self.saved()
        store.save_clip(self.rec, kind='read', ref='念的', source_wav=None,
                        audio=np.zeros(16000, dtype=np.int16), script_line=0)
        self.assertEqual(len(table_rows(self.listen_window().done_table)), 1)
        read = self.read_window()
        self.assertEqual(table_rows(read.done_table), [['1', '盲聽', '1.0 秒', '念的']])

    def test_the_list_grows_when_a_clip_is_saved_and_keeps_the_latest_text(self):
        win = self.listen_window()
        self.assertEqual(table_rows(win.done_table), [])
        win.ref_edit.setPlainText('新存的')
        win.save_button.click()
        self.assertEqual(table_rows(win.done_table)[0][3], '新存的')
        self.assertEqual(win.done_title.text(), '已完成（1 段）')

    def test_an_unchanged_list_is_not_rebuilt(self):
        # a rebuild lays the whole table out again (and, with the old grid table, made a native
        # window per cell on Windows); a skip or a visit that changes nothing must not pay for
        # that. The table's row tuple is new on every set_rows (#205).
        self.saved(ROWS[0][0], 'A')
        self.saved(ROWS[1][0], 'B')
        win = self.listen_window()
        cell = win.done_table.rows
        win.skip_button.click()                               # the list is the same afterwards
        self.assertIs(win.done_table.rows, cell)
        win.open_done('free-001')
        win.cancel_edit()
        self.assertIs(win.done_table.rows, cell)
        win.open_done('free-001')
        win.ref_edit.setPlainText('A2')
        win.save_button.click()                               # the text changed: rebuilt
        self.assertIsNot(win.done_table.rows, cell)
        self.assertEqual(table_rows(win.done_table)[0][3], 'A2')

    def test_clicking_a_row_opens_the_clip(self):
        clip = self.saved()
        win = self.listen_window()
        table = win.done_table
        QTest.mouseClick(table, Qt.LeftButton, Qt.NoModifier,
                         table.cell_rect(0, 3).center().toPoint())
        self.assertEqual(win.editing_id, clip['id'])

    def test_opening_plays_the_saved_audio_and_loads_the_text(self):
        clip = self.saved(ref='存好的字')
        win = self.listen_window()
        pending = win.current_wav
        win.open_done(clip['id'])
        self.assertEqual(self.played[-1], os.path.join(self.rec, 'evalset', clip['wav']))
        self.assertEqual(win.ref_edit.toPlainText(), '存好的字')
        self.assertEqual(win.editing_id, clip['id'])
        self.assertFalse(win.edit_label.isHidden())
        self.assertIn('第 1 段', win.edit_label.text())
        self.assertTrue(win.save_button.text().startswith('更新'))
        self.assertFalse(win.withdraw_button.isHidden())
        self.assertFalse(win.cancel_edit_button.isHidden())
        self.assertFalse(win.skip_button.isEnabled())
        self.assertNotEqual(win.current_wav, pending)        # the pending clip is parked

    def test_the_buttons_with_an_icon_are_labeled_ones(self):       # #450
        listen = self.listen_window()
        self.assertTrue(is_labeled(listen.play_button))
        read = self.read_window()
        for button, icon in ((read.record_button, 'record'), (read.replay_button, 'play')):
            self.assertEqual(button.icon_name(), icon)
            self.assertTrue(is_labeled(button))
        for window in (listen, read):
            self.assertEqual(wrong_forms(window), [])
        read.toggle_record()
        self.assertEqual((read.record_button.icon_name(), read.record_button.text()),
                         ('stop', '停止 (Space)'))
        self.assertTrue(is_labeled(read.record_button))
        read.toggle_record()
        self.assertEqual(read.record_button.icon_name(), 'record')

    def test_edit_mode_has_the_play_pause_and_seek_controls(self):
        clip = self.saved()
        win = self.listen_window()
        win.open_done(clip['id'])
        for button in (win.play_button, win.pause_button, win.back_button, win.forward_button):
            self.assertTrue(button.isEnabled())
        win.seek(+3)
        tmp = self.played[-1]
        self.assertEqual(os.path.dirname(tmp), os.path.join(self.rec, 'evalset'))
        self.assertAlmostEqual(sf.info(tmp).duration, 5.0 - 3, delta=0.5)
        win.toggle_pause()
        self.assertEqual(win.pause_button.text(), ui.RESUME_TEXT)
        win.toggle_pause()
        self.assertEqual(win.pause_button.text(), ui.PAUSE_TEXT)
        win.replay()
        self.assertEqual(self.played[-1], os.path.join(self.rec, 'evalset', clip['wav']))

    def test_update_saves_a_new_version_and_returns_to_the_pending_clip(self):
        clip = self.saved(ref='原本的字')
        win = self.listen_window()
        pending = win.current_wav
        win.open_done(clip['id'])
        win.ref_edit.setPlainText('改好的字')
        win.save_button.click()
        rows = records(self.rec)
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[-1]['id'], rows[-1]['ref'], rows[-1]['rev']),
                         (clip['id'], '改好的字', 2))
        self.assertEqual(rows[0], clip)                       # the old row is as it was
        self.assertIsNone(win.editing_id)
        self.assertEqual(win.current_wav, pending)
        self.assertEqual(self.played[-1], os.path.join(self.rec, pending))
        self.assertEqual(table_rows(win.done_table)[0][3], '改好的字')
        self.assertTrue(win.edit_label.isHidden())
        self.assertTrue(win.withdraw_button.isHidden())
        self.assertTrue(win.save_button.text().startswith('儲存'))
        self.assertTrue(win.skip_button.isEnabled())
        self.assertEqual(store.progress(self.rec)['free'], 1)

    def test_update_is_only_enabled_for_a_changed_text(self):
        clip = self.saved(ref='原本的字')
        win = self.listen_window()
        win.open_done(clip['id'])
        self.assertFalse(win.save_button.isEnabled())
        win.ref_edit.setPlainText('原本的字。')
        self.assertTrue(win.save_button.isEnabled())
        win.ref_edit.setPlainText('  ')
        self.assertFalse(win.save_button.isEnabled())
        win.ref_edit.setPlainText('原本的字')
        self.assertFalse(win.save_button.isEnabled())

    def test_going_back_restores_the_text_typed_for_the_pending_clip(self):
        clip = self.saved()
        win = self.listen_window()
        pending = win.current_wav
        win.ref_edit.setPlainText('寫到一半')
        win.open_done(clip['id'])
        self.assertEqual(win.ref_edit.toPlainText(), '原本的字')
        win.cancel_edit_button.click()
        self.assertIsNone(win.editing_id)
        self.assertEqual(win.current_wav, pending)
        self.assertEqual(win.ref_edit.toPlainText(), '寫到一半')
        self.assertEqual(len(records(self.rec)), 1)           # nothing was saved

    def test_opening_another_clip_keeps_the_first_pending_clip(self):
        a = self.saved(ROWS[0][0], 'A')
        b = self.saved(ROWS[1][0], 'B')
        win = self.listen_window()
        pending = win.current_wav
        win.open_done(a['id'])
        win.open_done(b['id'])
        self.assertEqual(win.ref_edit.toPlainText(), 'B')
        win.cancel_edit_button.click()
        self.assertEqual(win.current_wav, pending)

    def test_a_clip_can_be_opened_from_the_done_screen(self):
        clip = self.saved(ref='存好的字')
        win = self.listen_window()
        for _ in range(2):
            win.skip_button.click()
        self.assertIsNone(win.current_wav)
        self.assertFalse(win.done_label.isHidden())
        win.open_done(clip['id'])
        self.assertTrue(win.done_label.isHidden())
        self.assertFalse(win.ref_edit.isHidden())
        self.assertEqual(win.ref_edit.toPlainText(), '存好的字')
        win.ref_edit.setPlainText('改了')
        win.save_button.click()
        self.assertIsNone(win.current_wav)                    # back on the done screen
        self.assertFalse(win.done_label.isHidden())
        self.assertTrue(win.ref_edit.isHidden())
        self.assertEqual(records(self.rec)[-1]['ref'], '改了')

    def test_a_click_before_the_queue_has_loaded_is_ignored(self):
        clip = self.saved()
        win = ui.ListenWindow(self.rec)
        self.addCleanup(close_and_delete, win)
        win.is_ready = False
        win.open_done(clip['id'])
        self.assertIsNone(win.editing_id)

    def test_an_unknown_or_withdrawn_clip_does_not_open(self):
        clip = self.saved()
        win = self.listen_window()
        win.open_done('free-099')
        self.assertIsNone(win.editing_id)
        store.withdraw_clip(self.rec, clip['id'])
        win.open_done(clip['id'])
        self.assertIsNone(win.editing_id)

    # -- withdrawing --------------------------------------------------------------------

    def test_withdraw_asks_first_and_does_nothing_when_declined(self):
        clip = self.saved()
        win = self.listen_window()
        win.open_done(clip['id'])
        self.confirm_answer = False
        win.withdraw_button.click()
        self.assertEqual(len(self.confirms), 1)
        self.assertEqual(len(records(self.rec)), 1)
        self.assertEqual(win.editing_id, clip['id'])         # still editing it

    def test_withdraw_confirmed_appends_a_version_and_requeues_the_recording(self):
        clip = self.saved(ref='存好的字')
        win = self.listen_window()
        pending = win.current_wav
        win.open_done(clip['id'])
        win.withdraw_button.click()
        title, text, yes, no = self.confirms[0]
        self.assertIn('退回', title + text + str(yes))
        rows = records(self.rec)
        self.assertEqual(len(rows), 2)
        self.assertIs(rows[-1]['withdrawn'], True)
        self.assertEqual(rows[0], clip)
        self.assertEqual(store.saved_clips(self.rec), [])
        self.assertEqual(table_rows(win.done_table), [])
        self.assertEqual(win.done_title.text(), '已完成（0 段）')
        self.assertIsNone(win.editing_id)
        self.assertEqual(win.current_wav, pending)           # back where it was
        # the withdrawn recording is next in line, without reloading the window
        win.skip_button.click()
        self.assertEqual(win.current_wav, clip['source_wav'])
        self.assertEqual(win.ref_edit.toPlainText(), '')

    def test_withdraw_from_the_done_screen_offers_the_clip_at_once(self):
        clip = self.saved()
        win = self.listen_window()
        for _ in range(2):
            win.skip_button.click()
        win.open_done(clip['id'])
        win.withdraw_button.click()
        self.assertEqual(win.current_wav, clip['source_wav'])
        self.assertTrue(win.done_label.isHidden())

    def test_pause_works_again_after_the_done_screen(self):      # #473
        clip = self.saved()
        win = self.listen_window()
        for _ in range(2):
            win.skip_button.click()
        self.assertFalse(win.pause_button.isEnabled())
        win.open_done(clip['id'])
        self.assertTrue(win.pause_button.isEnabled())
        win.withdraw_button.click()
        self.assertTrue(win.pause_button.isEnabled())

    def test_a_withdrawn_clip_comes_back_in_a_new_window_too(self):
        clip = self.saved()
        win = self.listen_window()
        win.open_done(clip['id'])
        win.withdraw_button.click()
        win.close()
        again = self.listen_window()
        self.assertIn(clip['source_wav'],
                      [again.current_wav] + [w for w, _ in again._queue])

    def test_progress_label_follows_a_withdrawal(self):
        clip = self.saved()
        win = self.listen_window()
        self.assertTrue(win.progress_label.text().startswith('1 / 35'))
        win.open_done(clip['id'])
        win.withdraw_button.click()
        self.assertTrue(win.progress_label.text().startswith('0 / 35'))

    # -- read mode ----------------------------------------------------------------------

    def save_take(self, win, ref=None):
        win.toggle_record()
        win.toggle_record()
        if ref is not None:
            win.ref_edit.setPlainText(ref)
        win.save_button.click()

    def test_read_mode_opens_edits_and_returns(self):
        win = self.read_window()
        self.save_take(win)
        self.assertEqual(win.ref_edit.toPlainText(), '第二句。')
        win.open_done('read-001')
        self.assertEqual(self.played[-1], os.path.join(self.rec, 'evalset', 'read-001.wav'))
        self.assertEqual(win.ref_edit.toPlainText(), '第一句。')
        self.assertFalse(win.record_button.isEnabled())
        self.assertFalse(win.rerecord_button.isEnabled())
        self.assertTrue(win.replay_button.isEnabled())
        self.assertTrue(win.save_button.text().startswith('更新'))
        self.assertFalse(win.save_button.isEnabled())         # unchanged
        win.ref_edit.setPlainText('我念的其實是這個')
        win.save_button.click()
        self.assertEqual(records(self.rec)[-1]['ref'], '我念的其實是這個')
        self.assertEqual(records(self.rec)[-1]['rev'], 2)
        self.assertIsNone(win.editing_id)
        self.assertEqual(win.ref_edit.toPlainText(), '第二句。')   # back at the pending line
        self.assertTrue(win.record_button.isEnabled())
        self.assertTrue(win.save_button.text().startswith('儲存'))

    def test_read_mode_replay_plays_the_saved_clip_while_editing(self):
        win = self.read_window()
        self.save_take(win)
        win.open_done('read-001')
        win.replay_button.click()
        self.assertEqual(self.played[-1], os.path.join(self.rec, 'evalset', 'read-001.wav'))

    def test_read_mode_keeps_an_unsaved_take_across_a_visit(self):
        win = self.read_window()
        self.save_take(win)
        win.toggle_record()
        win.toggle_record()                                   # a take for line 2, not saved
        win.ref_edit.setPlainText('第二句，改了')
        win.open_done('read-001')
        win.cancel_edit_button.click()
        self.assertEqual(win.ref_edit.toPlainText(), '第二句，改了')
        self.assertTrue(win.save_button.isEnabled())          # the take is still there
        win.save_button.click()
        self.assertEqual([r['script_line'] for r in records(self.rec)], [0, 1])

    def test_read_mode_withdraw_gives_the_line_back(self):
        win = self.read_window()
        self.save_take(win)
        win.open_done('read-001')
        win.withdraw_button.click()
        self.assertEqual(store.saved_script_lines(self.rec), set())
        self.assertEqual(win.ref_edit.toPlainText(), '第二句。')
        self.save_take(win)                                   # line 2 saved...
        self.assertEqual(win.ref_edit.toPlainText(), '第一句。')   # ...and line 1 is next again
        self.assertEqual(table_rows(win.done_table)[0][0], '2')

    def test_read_mode_cannot_open_a_clip_while_recording(self):
        win = self.read_window()
        self.save_take(win)
        win.toggle_record()                                   # recording now
        win.open_done('read-001')
        self.assertIsNone(win.editing_id)
        win.toggle_record()


class NearDraftGuardTests(UiTestCase):
    """2026-12-11: a long clip saved with (nearly) the draft's text asks first. A 48 s clip was
    once saved 16 s after the previous one with one character changed."""
    DRAFT = '這是一段很長的草稿文字內容'

    def setUp(self):
        super().setUp()
        self.long_wav = '20261105-000000-001.wav'
        write_wav(os.path.join(self.rec, self.long_wav), 48.0)
        self.edge_wav = '20261105-000000-002.wav'
        write_wav(os.path.join(self.rec, self.edge_wav), 20.0)
        self.over_wav = '20261105-000000-003.wav'
        write_wav(os.path.join(self.rec, self.over_wav), 20.5)
        with open(os.path.join(self.rec, 'index.tsv'), 'a', encoding='utf-8') as f:
            for wav in (self.long_wav, self.edge_wav, self.over_wav):
                f.write(f'{wav}\t0.4\tx\n')

    def window_on(self, wav, draft=DRAFT):
        if draft is not None:
            d = store.ensure_dir(self.rec)
            with open(os.path.join(d, 'drafts.jsonl'), 'w', encoding='utf-8') as f:
                f.write(json.dumps({'wav': wav, 'draft': draft, 'draft_model': MODEL},
                                   ensure_ascii=False) + '\n')
        win = self.listen_window()
        while win.current_wav != wav:
            win.skip_button.click()
            self.assertIsNotNone(win.current_wav)
        return win

    def test_the_draft_as_it_is_asks_first(self):
        win = self.window_on(self.long_wav)
        win.save_button.click()
        self.assertEqual(len(self.confirms), 1)

    def test_one_or_two_changed_characters_ask(self):
        self.confirm_answer = False          # decline, so the clip stays unsaved for the next try
        for text in ('這是一段很長的草稿文字內', '這是一段很長的草稿文字內容。', '那是一段很長的草稿文字內容。'):
            self.confirms.clear()
            win = self.window_on(self.long_wav)
            win.ref_edit.setPlainText(text)
            win.save_button.click()
            self.assertEqual(len(self.confirms), 1, text)

    def test_declining_saves_nothing_and_stays_on_the_clip(self):
        win = self.window_on(self.long_wav)
        before = records(self.rec)
        self.confirm_answer = False
        win.save_button.click()
        self.assertEqual(records(self.rec), before)
        self.assertEqual(win.current_wav, self.long_wav)
        self.assertEqual(win.ref_edit.toPlainText(), self.DRAFT)

    def test_accepting_saves_as_usual(self):
        win = self.window_on(self.long_wav)
        win.save_button.click()
        rows = records(self.rec)
        self.assertEqual(rows[-1]['source_wav'], self.long_wav)
        self.assertIs(rows[-1]['assisted'], True)

    def test_three_changed_characters_do_not_ask(self):
        win = self.window_on(self.long_wav)
        win.ref_edit.setPlainText('這是一段很長的草稿文字內容，加三字')
        self.assertGreater(len('，加三字'), ui.NEAR_DRAFT_EDITS)
        win.save_button.click()
        self.assertEqual(self.confirms, [])
        self.assertEqual(records(self.rec)[-1]['source_wav'], self.long_wav)

    def test_a_clip_of_20_seconds_or_less_does_not_ask(self):
        win = self.window_on(self.edge_wav)
        win.save_button.click()
        self.assertEqual(self.confirms, [])
        self.assertEqual(records(self.rec)[-1]['source_wav'], self.edge_wav)

    def test_just_over_20_seconds_asks(self):
        win = self.window_on(self.over_wav)
        win.save_button.click()
        self.assertEqual(len(self.confirms), 1)

    def test_a_clip_without_a_draft_never_asks(self):
        win = self.window_on(self.long_wav, draft=None)
        win.ref_edit.setPlainText('隨便打的')
        win.save_button.click()
        self.assertEqual(self.confirms, [])
        self.assertEqual(records(self.rec)[-1]['source_wav'], self.long_wav)

    def test_updating_a_saved_clip_never_asks(self):
        win = self.window_on(self.long_wav)
        self.confirm_answer = True
        win.save_button.click()                               # saved after one confirmation
        self.confirms.clear()
        win.open_done('free-001')
        win.ref_edit.setPlainText(self.DRAFT + '。')           # one character off the draft
        win.save_button.click()
        self.assertEqual(self.confirms, [])
        self.assertEqual(records(self.rec)[-1]['rev'], 2)

    def test_the_question_names_the_reason_in_plain_words(self):
        win = self.window_on(self.long_wav)
        win.save_button.click()
        title, text, yes, no = self.confirms[0]
        self.assertIn('草稿', text)
        self.assertTrue(yes and no)

    def test_ordinary_saves_never_ask(self):
        win = self.listen_window()
        for _ in range(2):
            win.ref_edit.setPlainText('聽到的')
            win.save_button.click()
        self.assertEqual(self.confirms, [])


class MicrophoneTests(UiTestCase):
    """Which microphone a read take comes from: the stored one, the system default, or, when the
    stored one is gone, nothing until the user chooses the default for the window."""

    def test_the_configured_microphone_is_used_and_shown(self):
        win = self.read_window(sound_device='USB Mic')
        self.assertIn('USB Mic', win.mic_label.text())
        self.assertTrue(win.default_mic_button.isHidden())
        win.toggle_record()
        self.assertEqual(FakeRecorder.instances[-1].requested, 1)
        self.assertIn('USB Mic', win.mic_label.text())

    def test_the_default_setting_records_from_the_system_default_and_says_which(self):
        win = self.read_window()
        self.assertIn('系統預設', win.mic_label.text())
        self.assertIn('Built-in Mic', win.mic_label.text())
        win.toggle_record()
        self.assertIsNone(FakeRecorder.instances[-1].requested)

    def test_a_missing_microphone_is_shown_and_no_other_one_is_used(self):
        win = self.read_window(sound_device='Gone Mic')
        self.assertIn('Gone Mic', win.mic_label.text())
        self.assertIn(ui.ERROR_STYLE, win.mic_label.styleSheet())
        self.assertFalse(win.default_mic_button.isHidden())
        win.toggle_record()
        self.assertEqual(FakeRecorder.instances, [])        # nothing was opened
        self.assertFalse(win.recording)
        self.assertIn('Gone Mic', win.status_label.text())
        self.assertIn(ui.ERROR_STYLE, win.status_label.styleSheet())

    def test_the_default_button_goes_on_with_the_system_default_for_this_window(self):
        win = self.read_window(sound_device='Gone Mic')
        win.default_mic_button.click()
        self.assertTrue(win.default_mic_button.isHidden())
        self.assertIn('系統預設', win.mic_label.text())
        win.toggle_record()
        win.toggle_record()
        win.save_button.click()
        self.assertIsNone(FakeRecorder.instances[-1].requested)
        self.assertEqual(records(self.rec)[0]['input_device'], 'Built-in Mic')
        # The stored setting was not changed: a new window starts from it again.
        again = self.read_window(sound_device='Gone Mic')
        self.assertFalse(again.default_mic_button.isHidden())

    def test_the_default_can_be_chosen_after_the_done_screen(self):     # #473
        win = self.read_window(lines=('只有一句。',))
        win.toggle_record()
        win.toggle_record()
        win.save_button.click()
        win.close()
        again = self.read_window(lines=('只有一句。',), sound_device='Gone Mic')
        self.assertFalse(again.done_label.isHidden())
        again.open_done(records(self.rec)[0]['id'])
        again.withdraw_button.click()
        self.assertTrue(again.default_mic_button.isEnabled())
        again.default_mic_button.click()
        again.toggle_record()
        self.assertTrue(again.recording)


class ConfiguredDeviceTests(UiTestCase):
    def test_none_and_blank_mean_the_system_default(self):
        for value in (None, '', '  '):
            self.assertEqual(ui.configured_device(value), (None, None))

    def test_a_present_name_resolves_to_its_index(self):
        self.assertEqual(ui.configured_device('USB Mic'), (1, None))

    def test_an_absent_name_is_reported_and_is_not_the_default(self):
        self.assertEqual(ui.configured_device('Gone Mic'), (None, 'Gone Mic'))

    def test_an_old_index_is_accepted_and_checked(self):
        self.assertEqual(ui.configured_device(2), (2, None))
        self.assertEqual(ui.configured_device(9), (None, 9))

    def test_the_launcher_reads_recording_options_sound_device(self):
        class FakeConfig:
            asked = []

            @classmethod
            def initialize(cls):
                cls.asked.append('initialize')

            @classmethod
            def get_config_value(cls, *keys):
                cls.asked.append(keys)
                return 'USB Mic'

        with mock.patch('whispernib.utils.ConfigManager', FakeConfig):
            self.assertEqual(ui.configured_sound_device(), 'USB Mic')
        self.assertEqual(FakeConfig.asked, ['initialize', ('recording_options', 'sound_device')])


class RecorderTests(unittest.TestCase):
    def test_the_stream_opens_the_requested_device(self):
        opened = []

        class FakeInputStream:
            def __init__(self, **kwargs):
                opened.append(kwargs['device'])

            def start(self):
                pass

            def stop(self):
                pass

            def close(self):
                pass

        with mock.patch.object(ui.sd, 'InputStream', FakeInputStream), \
                mock.patch.object(ui, 'input_device_of', return_value=None):
            ui.Recorder(1).start()
            ui.Recorder().start()
        self.assertEqual(opened, [1, None])

    def test_recorder_stop_without_start_is_empty_int16(self):
        out = ui.Recorder().stop()
        self.assertEqual(out.dtype, np.int16)
        self.assertEqual(len(out), 0)

    def test_start_keeps_the_device_of_the_stream_it_opened(self):
        class FakeInputStream:
            def __init__(self, **kwargs):
                pass

            def start(self):
                pass

            def stop(self):
                pass

            def close(self):
                pass

        named = {'name': 'Office Mic', 'host_api': 'MME'}
        with mock.patch.object(ui.sd, 'InputStream', FakeInputStream), \
                mock.patch.object(ui, 'input_device_of', return_value=named) as device_of:
            rec = ui.Recorder()
            self.assertIsNone(rec.device)
            rec.start()
        device_of.assert_called_once()
        self.assertEqual(rec.device, named)


class InputDeviceOfTests(unittest.TestCase):
    def test_names_the_device_and_its_host_api(self):
        self.assertEqual(ui.input_device_of(SimpleNamespace(device=1), FakeSd()),
                         {'name': 'USB Mic', 'host_api': 'WASAPI'})

    def test_a_duplex_stream_names_its_input_device(self):
        self.assertEqual(ui.input_device_of(SimpleNamespace(device=(1, 0)), FakeSd()),
                         {'name': 'USB Mic', 'host_api': 'WASAPI'})

    def test_a_device_without_input_channels_is_unknown(self):
        self.assertIsNone(ui.input_device_of(SimpleNamespace(device=0), FakeSd()))

    def test_a_device_that_cannot_be_queried_is_unknown(self):
        self.assertIsNone(ui.input_device_of(SimpleNamespace(device=9), FakeSd()))


if __name__ == '__main__':
    unittest.main()
