# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
app_capture (#376): which capture this system has, and the invented one of dev mode, over a real session.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_app_capture -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest

import numpy as np

import test_transcript_queue as tq
from wait_support import assert_within
from whisperwriter import app_capture, audio_clip
from whisperwriter.app_capture import fake
from whisperwriter.transcripts import live_session as ls


class WhichOne(unittest.TestCase):
    def test_the_invented_one_only_in_dev_mode_and_when_asked_for(self):
        for argv, environ, wanted in (([], {}, False), (['--fake-capture'], {}, False),
                                      (['--dev'], {}, False),
                                      (['--dev', '--fake-capture'], {}, True),
                                      (['--fake-capture'], {'WHISPERNIB_DEV': '1'}, True)):
            with self.subTest(argv, environ=environ):
                self.assertEqual(isinstance(app_capture.backend(argv, environ), fake.FakeCapture), wanted)


class TheInventedPrograms(tq.QueueCase):
    AFTER_S = 0.3

    def record(self, key):
        """A finished recording of `key`: (its state at the end, its transcript)."""
        capture, ended = fake.FakeCapture(self.AFTER_S), []
        session = ls.LiveSession(self.store, capture, source=key, name='x', log=lambda _line: None)
        session.finished.connect(lambda *args: ended.append(args))
        self.addCleanup(session.interrupt)
        tid = session.start()
        if key in (fake.TALKS, fake.PAUSES):
            enough = self.AFTER_S + 4 * ls.GAP_S        # a shorter gap could be sound that is late
            assert_within(self, lambda: session.state().elapsed_s > enough, 'some time')
            session.stop()
        assert_within(self, lambda: ended, 'the end')
        return session.state(), self.store.load(tid)

    def test_what_each_one_does(self):
        for key, reason in ((fake.TALKS, ls.STOP_USER), (fake.PAUSES, ls.STOP_USER),
                            (fake.ENDS, ls.STOP_TARGET), (fake.FAILS, ls.STOP_CAPTURE),
                            (fake.WRONG, ls.STOP_VIOLATION)):
            with self.subTest(key):
                state, transcript = self.record(key)
                self.assertEqual(state.stop_reason, reason)
                if key == fake.WRONG:
                    continue        # what was held back at that moment is thrown away, perhaps all
                sound = audio_clip.read_original(transcript.source_path).samples
                self.assertEqual(sound.shape[1], 2)
                self.assertGreater(np.abs(sound).max(), 1000, 'there is a tone')
                if key == fake.PAUSES:
                    self.assertEqual(np.abs(sound[-4800:]).max(), 0, 'then nothing')

    def test_every_program_in_the_list_can_be_recorded(self):
        self.assertEqual({source.key for source in fake.FakeCapture().list_sources()},
                         {fake.TALKS, fake.PAUSES, fake.ENDS, fake.FAILS, fake.WRONG})


if __name__ == '__main__':
    unittest.main()
