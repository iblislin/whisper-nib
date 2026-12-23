# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#247: the correction view decodes a long FLAC on a worker thread. The GUI thread never decodes one,
the newest row wins, nothing of the row before can be played meanwhile, and a deletion waits for the
file. A short clip is loaded at once, as before.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_long_clip
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import tempfile
import threading
import unittest
from unittest import mock

import numpy as np
import soundfile as sf

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication

APP = QApplication.instance() or QApplication(sys.argv)

from wait_support import assert_within
from widget_support import close_and_delete
from whisperwriter import audio_clip
from whisperwriter.audio_player import AudioPlayer
from whisperwriter.ui import correction_panel as cpn
from whisperwriter.ui.widgets.worker_relay import WorkerRelay

GATE_LIMIT_S = 20
RATE = 48000
NAMES = [f'20261223-10101{i}-000.flac' for i in range(5)]
LONG, SHORT = range(4), 4          # rows by the index in NAMES; the list shows the newest first


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name
        patcher = mock.patch.dict(os.environ, {cpn.RECORDINGS_DIR_ENV: self.dir})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.clips = {}
        with open(self.path('index.tsv'), 'w', encoding='utf-8') as f:
            for i, name in enumerate(NAMES):
                frames = RATE // 10 if i == SHORT else RATE * (i + 1)
                self.clips[name] = np.random.default_rng(i).integers(-9000, 9000, frames).astype(np.int16)
                sf.write(self.path(name), self.clips[name], RATE)
                f.write(f'{name}\t1.00\t第 {i} 句\n')
        limit = mock.patch.object(cpn, 'LONG_CLIP_BYTES', 50_000)
        limit.start()
        self.addCleanup(limit.stop)
        # every decode: which file, and on which thread
        self.reads, self.gate, self.begun = [], threading.Event(), threading.Event()
        self.gate.set()
        real = audio_clip.read_original

        def read(path, *args, **kwargs):
            self.reads.append((os.path.basename(path), threading.current_thread()))
            self.begun.set()
            if threading.current_thread() is not threading.main_thread():
                assert self.gate.wait(GATE_LIMIT_S), 'the decode was never released'
            return real(path, *args, **kwargs)
        reader = mock.patch.object(audio_clip, 'read_original', read)
        reader.start()
        self.addCleanup(reader.stop)
        self.state = cpn.CorrectionState()
        self.panel = cpn.CorrectionPanel(state=self.state, pastes=False, shortcuts=False, candidates=False,
                                         player=AudioPlayer(stream_factory=lambda *args: mock.Mock()))
        self.addCleanup(close_and_delete, self.panel)
        self.addCleanup(self.finish_reads)
        self.addCleanup(self.gate.set)
        self.panel.show()
        self.state.reload()         # shows the newest row, the short clip
        APP.processEvents()

    def path(self, name):
        return os.path.join(self.dir, name)

    def finish_reads(self):
        cpn._clip_pool().submit(int).result(GATE_LIMIT_S)
        APP.processEvents()

    def select(self, i):
        self.panel.list.setCurrentRow(self.panel._row_of_entry(
            [wav for wav, _text in self.state.entries].index(NAMES[i])))

    def shows(self, i):
        return self.panel.player.source() == self.path(NAMES[i])


class LongClips(Case):
    def test_a_short_clip_is_there_at_once(self):
        self.assertTrue(self.shows(SHORT))
        self.assertEqual(self.reads, [(NAMES[SHORT], threading.main_thread())])

    def test_a_long_one_is_decoded_by_the_worker_and_arrives_whole(self):
        self.select(2)
        assert_within(self, lambda: self.shows(2), 'the long clip')
        self.assertEqual([name for name, thread in self.reads if thread is threading.main_thread()],
                         [NAMES[SHORT]])
        samples = self.clips[NAMES[2]]
        player = self.panel.player
        self.assertEqual((player.duration(), player._rate, player._channels), (3000, RATE, 1))
        np.testing.assert_array_equal(player.samples(), samples)
        self.assertEqual(self.panel.timeline.waveform._peaks, cpn.waveform_peaks(samples))
        self.assertEqual(self.panel.timeline.message(), '')

    def test_until_then_the_row_before_cannot_be_played(self):
        self.gate.clear()
        self.panel.play_button.click()
        self.assertEqual(self.panel.player.playbackState(), AudioPlayer.PlayingState)       # control
        self.select(2)
        self.assertEqual(self.panel.player.playbackState(), AudioPlayer.StoppedState)
        self.assertIsNone(self.panel.player.source())
        self.assertEqual(self.panel.timeline.waveform._peaks, [])
        self.panel.play_button.click()
        self.assertEqual(self.panel.player.playbackState(), AudioPlayer.StoppedState)
        self.gate.set()
        assert_within(self, lambda: self.shows(2), 'the long clip')

    # -- play pressed while the clip is being read -------------------------------------------------

    def press_while_reading(self, i=2):
        """Row `i` is being read and play was pressed; the button already shows it."""
        self.gate.clear()
        self.select(i)
        self.panel.play_button.click()
        self.assertTrue(self.panel.timeline.isPlaying())
        self.assertEqual(self.panel.player.playbackState(), AudioPlayer.StoppedState)

    def playing(self):
        return self.panel.player.playbackState() == AudioPlayer.PlayingState

    def test_play_pressed_early_starts_when_the_clip_is_there(self):
        self.press_while_reading()
        self.gate.set()
        assert_within(self, lambda: self.shows(2) and self.playing(), 'the clip to play')
        self.assertTrue(self.panel.timeline.isPlaying())
        self.panel.play_button.click()          # from here on the button is the player's again
        self.assertEqual(self.panel.player.playbackState(), AudioPlayer.PausedState)

    def test_a_second_press_takes_it_back(self):
        self.press_while_reading()
        self.panel.play_button.click()
        self.assertFalse(self.panel.timeline.isPlaying())
        self.gate.set()
        assert_within(self, lambda: self.shows(2), 'the long clip')
        self.assertFalse(self.playing())

    def test_another_row_forgets_it(self):
        for other in (3, SHORT):
            self.press_while_reading()
            self.select(other)
            self.assertFalse(self.panel.timeline.isPlaying())
            self.gate.set()
            assert_within(self, lambda: self.shows(other), 'the other clip')
            self.finish_reads()
            self.assertFalse(self.playing(), other)

    def test_hiding_the_window_forgets_it(self):
        self.press_while_reading()
        self.panel.hide()
        self.assertFalse(self.panel.timeline.isPlaying())
        self.gate.set()
        assert_within(self, lambda: self.shows(2), 'the long clip')
        self.assertFalse(self.playing())

    def test_a_deletion_forgets_it(self):
        self.press_while_reading()
        threading.Timer(0.1, self.gate.set).start()
        # asked before the list is read again: with the last record gone no other row takes over
        at_deletion = []
        with mock.patch.object(cpn.record_delete, 'delete_record',
                               lambda *args: at_deletion.append(self.panel.timeline.isPlaying())):
            self.state.delete(NAMES[2])
        self.assertEqual(at_deletion, [False])
        self.finish_reads()
        self.assertFalse(self.playing())
        self.assertFalse(self.panel.timeline.isPlaying())

    def test_an_unreadable_clip_forgets_it(self):
        with open(self.path(NAMES[1]), 'r+b') as f:
            f.write(b'not a FLAC')
        self.press_while_reading(1)
        self.gate.set()
        assert_within(self, lambda: self.panel.timeline.message(), 'the message')
        self.assertFalse(self.panel.timeline.isPlaying())

    def test_the_newest_row_wins_and_the_rows_passed_over_are_not_decoded(self):
        self.gate.clear()
        self.select(3)
        self.assertTrue(self.begun.wait(GATE_LIMIT_S))
        assert_within(self, lambda: self.reads[-1][0] == NAMES[3], 'the first decode to begin')
        for i in (2, 1, 0):
            self.select(i)
        self.gate.set()
        assert_within(self, lambda: self.shows(0), 'the newest clip')
        self.finish_reads()
        self.assertTrue(self.shows(0))
        self.assertEqual([name for name, _thread in self.reads[1:]], [NAMES[3], NAMES[0]])

    def test_a_late_answer_does_not_replace_a_short_clip_chosen_after_it(self):
        self.gate.clear()
        self.select(3)
        self.select(SHORT)
        self.gate.set()
        self.finish_reads()
        self.assertTrue(self.shows(SHORT))

    def test_an_unreadable_long_clip_says_so(self):
        with open(self.path(NAMES[1]), 'r+b') as f:
            f.write(b'not a FLAC')
        self.select(1)
        assert_within(self, lambda: self.panel.timeline.message(), 'the message')
        self.assertEqual(self.panel.timeline.message(), cpn.tr(cpn.UNREADABLE_AUDIO))
        self.assertIsNone(self.panel.player.source())
        self.select(2)              # and the worker goes on
        assert_within(self, lambda: self.shows(2), 'the next clip')

    def test_a_deletion_waits_until_the_file_is_let_go(self):
        self.gate.clear()
        self.select(2)
        self.assertTrue(self.begun.wait(GATE_LIMIT_S))
        assert_within(self, lambda: self.reads[-1][0] == NAMES[2], 'the decode to begin')
        reading = self.panel._clip_reading
        done_when_deleted = []
        real = cpn.record_delete.delete_record

        def delete(*args):
            done_when_deleted.append(reading.done())
            return real(*args)
        threading.Timer(0.1, self.gate.set).start()
        with mock.patch.object(cpn.record_delete, 'delete_record', delete):
            self.state.delete(NAMES[2])
        self.assertEqual(done_when_deleted, [True])
        self.finish_reads()
        self.assertFalse(self.shows(2))

    def test_the_popup_and_the_page_each_get_their_clip(self):
        other = cpn.CorrectionPanel(state=self.state, pastes=False, shortcuts=False, candidates=False,
                                    player=AudioPlayer(stream_factory=lambda *args: mock.Mock()))
        self.addCleanup(close_and_delete, other)
        other.show()
        self.state.reload()
        self.gate.clear()
        cpn._clip_pool().submit(self.gate.wait, GATE_LIMIT_S)      # both requests wait their turn
        for i in (0, 2, 3):
            self.select(i)
        other.list.setCurrentRow(other._row_of_entry([w for w, _t in self.state.entries].index(NAMES[1])))
        self.assertNotEqual(self.panel._audio_token, other._audio_token,
                            'control: equal numbers would hide a mix-up')
        self.gate.set()
        assert_within(self, lambda: self.shows(3), 'the clip of the first view')
        assert_within(self, lambda: other.player.source() == self.path(NAMES[1]), 'that of the second')

    def test_the_worker_is_given_no_qobject_but_the_relay(self):
        pool = mock.Mock()
        with mock.patch.object(cpn, '_clip_pool', lambda: pool):
            self.select(2)
        (function, *args), _kwargs = pool.submit.call_args
        self.assertIsInstance(function, type(lambda: None), 'a plain function, not a bound method')
        qobjects = [a for a in args if isinstance(a, QObject)]
        self.assertEqual([type(q) for q in qobjects], [WorkerRelay])
        self.assertIsNone(qobjects[0].parent())
        self.panel._clip_reading = None     # it is a mock


class WhatIsLong(unittest.TestCase):
    def test_only_a_big_flac(self):
        with tempfile.TemporaryDirectory() as folder:
            for name, size, long in (('a.flac', cpn.LONG_CLIP_BYTES + 1, True), ('B.FLAC', 2 ** 21, True),
                                     ('c.flac', cpn.LONG_CLIP_BYTES, False), ('d.wav', 2 ** 24, False)):
                with open(os.path.join(folder, name), 'wb') as f:
                    f.truncate(size)
                self.assertEqual(cpn.is_long_clip(os.path.join(folder, name)), long, name)
            self.assertFalse(cpn.is_long_clip(os.path.join(folder, 'gone.flac')))


if __name__ == '__main__':
    unittest.main()
