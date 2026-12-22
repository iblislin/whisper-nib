# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A transcription that is only punctuation counts as no text (#231).

r7 answers non-speech with a lone 「。」. `transcription.is_only_punctuation()` names that case;
`transcription.transcribe()` turns such a result into '' for every backend, so the typing worker
skips it ('Nothing to insert'), no daily-statistics count is made, and the correction history
(which skips blank rows) does not offer it.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_punctuation_only

Synthetic only: no model, no network, a throwaway recordings directory.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from recording_support import write_before_returning  # noqa: E402
from whisperwriter import main  # noqa: E402
from whisperwriter import transcription  # noqa: E402
from whisperwriter.ui import correction_panel  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

AUDIO = np.zeros(16000, dtype=np.int16)


class Predicate(unittest.TestCase):
    def test_only_punctuation_is_recognised(self):
        for text in ('。', '，。', '.', '…', '  。 ', '\u3000。\u3000', '「」', '——', '。。。', '？！',
                     '\n。\n', '。 '):
            with self.subTest(text=text):
                self.assertTrue(transcription.is_only_punctuation(text))

    def test_anything_else_is_text(self):
        for text in ('好。', 'OK.', '3', '.5', 'hello', '好', '😀', '$', '+', '。a'):
            with self.subTest(text=text):
                self.assertFalse(transcription.is_only_punctuation(text))

    def test_an_empty_or_blank_result_is_not_a_punctuation_result(self):
        # already empty: the existing empty path, and no "dropped" line for it
        for text in ('', ' ', '\n', '\u3000'):
            with self.subTest(text=text):
                self.assertFalse(transcription.is_only_punctuation(text))


class Env(unittest.TestCase):
    """transcribe() with a fake engine, the real post-processing and a throwaway recordings
    directory (the pattern of tests/test_decode_log.py)."""

    raw = '。'

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = self._tmp.name
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        cm.config['misc']['save_recordings'] = 50
        cm.config['model_options']['use_api'] = False
        self.cm = cm
        self.said = []
        for patcher in (mock.patch.dict(os.environ, {'WHISPER_RECORDINGS_DIR': self.tmp}),
                        mock.patch.object(ConfigManager, '_instance', cm),
                        mock.patch.object(transcription, '_say', self.said.append)):
            patcher.start()
            self.addCleanup(patcher.stop)
        write_before_returning(self)

    def dictate(self, raw, backend='local'):
        time.sleep(0.003)       # saved names are millisecond timestamps
        if backend == 'api':
            self.cm.config['model_options']['use_api'] = True
            engine = mock.patch.object(transcription, 'transcribe_api', return_value=raw)
        else:
            engine = mock.patch.object(transcription, 'transcribe_local', return_value=raw)
        with engine:
            return transcription.transcribe(AUDIO, 'MODEL')


class ThroughTranscribe(Env):
    def test_a_lone_full_stop_comes_back_empty(self):
        self.assertEqual(self.dictate('。'), '')

    def test_it_holds_for_the_api_engine_too(self):
        self.assertEqual(self.dictate('。', backend='api'), '')

    def test_a_server_processed_result_is_dropped_as_well(self):
        raw = transcription.ServerProcessedText('。', raw_text='。')
        self.assertEqual(self.dictate(raw, backend='api'), '')

    def test_several_marks_and_whitespace_come_back_empty(self):
        self.assertEqual(self.dictate(' 「，。」 \n'), '')

    def test_speech_is_untouched(self):
        for raw in ('好。', 'OK.', '3', 'hello', '😀'):
            with self.subTest(raw=raw):
                result = self.dictate(raw)
                self.assertTrue(result.strip(), 'control: the text is kept')
                self.assertIn(raw.rstrip('.。'), result)

    def test_the_drop_is_logged_once_without_any_text_beyond_the_marks(self):
        self.dictate('。')
        dropped = [line for line in self.said if 'only punctuation' in line]
        self.assertEqual(len(dropped), 1, self.said)
        self.assertNotIn('好', dropped[0])

    def test_speech_logs_no_drop(self):
        self.dictate('好。')
        self.assertEqual([line for line in self.said if 'only punctuation' in line], [])

    def test_the_history_does_not_offer_it_and_the_recording_is_still_saved(self):
        self.dictate('。')
        self.assertEqual(len([f for f in os.listdir(self.tmp) if f.endswith('.wav')]), 1)
        self.assertEqual(correction_panel.read_recent(10), [])
        self.dictate('好。')
        self.assertEqual([text.strip() for _wav, text in correction_panel.read_recent(10)],
                         ['好。'])


class ThroughTheResultPath(Env):
    """What the app does with the result, as tests/test_chime.py drives an empty one."""

    def host(self):
        host = SimpleNamespace()
        host._session = None
        host.typist = mock.Mock()
        host.input_simulator = mock.Mock()
        host.daily_stats = mock.Mock()
        host.correction_popup = None
        host.chime = mock.Mock()
        host.key_listener = mock.Mock()
        host.record_daily_stats = lambda text: main.WhisperWriterApp.record_daily_stats(host, text)
        return host

    def deliver(self, raw):
        host = self.host()
        with mock.patch.object(main, '_recording_mode', return_value='press_to_toggle'):
            main.WhisperWriterApp.on_transcription_complete(host, self.dictate(raw))
        return host

    def test_a_lone_full_stop_is_submitted_as_an_empty_result_and_counted_nowhere(self):
        host = self.deliver('。')
        host.typist.submit.assert_called_once_with(host.input_simulator.typewrite, '')
        host.daily_stats.record_async.assert_not_called()

    def test_speech_is_submitted_and_counted(self):
        host = self.deliver('好。')
        args = host.typist.submit.call_args[0]
        self.assertEqual(args[0], host.input_simulator.typewrite)
        self.assertEqual(args[1].strip(), '好。')
        host.daily_stats.record_async.assert_called_once()


if __name__ == '__main__':
    unittest.main()
