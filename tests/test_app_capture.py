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
from unittest import mock

import numpy as np

import test_transcript_queue as tq
from wait_support import assert_within
from whispernib import app_capture, audio_clip, config_models
from whispernib.app_capture import fake
from whispernib.transcripts import live_session as ls


class WhichOne(unittest.TestCase):
    def test_the_invented_one_only_in_dev_mode_and_when_asked_for(self):
        for argv, environ, wanted in (([], {}, False), (['--fake-capture'], {}, False),
                                      (['--dev'], {}, False),
                                      (['--dev', '--fake-capture'], {}, True),
                                      (['--fake-capture'], {'WHISPERNIB_DEV': '1'}, True)):
            with self.subTest(argv, environ=environ):
                self.assertEqual(isinstance(app_capture.backend(argv, environ), fake.FakeCapture), wanted)
                self.assertEqual(app_capture.available(argv, environ), wanted, 'the setting follows it')

    def test_windows_has_one_as_long_as_the_switch_says_so(self):
        from whispernib.app_capture import windows
        for platform, frozen, there, shown, wanted in (
                ('win32', True, True, True, True), ('win32', True, False, True, True),     # (the page says: missing)
                ('win32', False, True, True, True), ('win32', False, False, True, False),
                ('win32', True, True, False, False), ('linux', True, True, True, False)):
            with self.subTest(platform, frozen=frozen, there=there, shown=shown), \
                    mock.patch.object(app_capture.sys, 'platform', platform), \
                    mock.patch.object(app_capture.app_paths, 'is_frozen', return_value=frozen), \
                    mock.patch.object(app_capture.os.path, 'isfile', return_value=there), \
                    mock.patch.object(app_capture, 'SHOWN_ON_WINDOWS', shown):
                self.assertEqual(app_capture.available([], {}), wanted)
                self.assertEqual(isinstance(app_capture.backend([], {}), windows.WindowsCapture), wanted)

    def test_its_settings_are_not_shown_where_no_program_can_be_recorded(self):
        for key in ('capture_max_hours', 'capture_live_text'):
            for platform in ('linux', 'win32'):
                for there in (False, True):
                    environment = config_models.Environment(platform, frozenset({'app_capture'} if there else ()))
                    verdict = config_models.applicability(('misc', key), lambda _path: None, environment)
                    self.assertEqual((verdict.applies, verdict.hidden), (there, not there), (key, platform))
        for there in (False, True):
            with mock.patch.object(app_capture, 'available', return_value=there):
                self.assertEqual('app_capture' in config_models.detect_capabilities(), there)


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
