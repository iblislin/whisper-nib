# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tests for transcription.transcribe_timed and post_process_content (issue #14, plan Task 6).

The engine is a stand-in (a fake whisper.cpp backend object), so no model, server or audio file is needed. Whatever it saves is checked against a temporary
recordings directory: a timed transcription must leave it empty.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_transcribe_timed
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

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter import decode_log  # noqa: E402
from whisperwriter import models  # noqa: E402
from whisperwriter import transcription  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402
from test_whispercpp_tokens import small_vocabulary_tokens, write_ggml  # noqa: E402

AUDIO = np.zeros(16000 * 2, dtype=np.int16)


class FakeBackend:
    """A WhisperCppBackend look-alike: records the options it is given and the calls made."""

    def __init__(self, opts, segments, prompt_source='local'):
        self.opts = opts
        self.segments = segments
        self.prompt_source = prompt_source
        self.updates = []
        self.calls = []

    def update_options(self, opts):
        self.updates.append(opts)
        self.opts = opts

    def transcribe_segments(self, audio, sample_rate=16000):
        self.calls.append(('segments', len(audio), sample_rate))
        return list(self.segments)

    def transcribe(self, audio, sample_rate=16000):
        raise AssertionError('the timed path must not ask for text')


class Env(unittest.TestCase):
    TOKENS = small_vocabulary_tokens(b' Kafka', b',', b' Docker')

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = self._tmp.name
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        cm.config['misc']['save_recordings'] = -1      # a dictation would keep every WAV
        cm.config['misc']['print_to_terminal'] = False
        self.cm = cm
        self.mo = cm.config['model_options']
        self.mo['use_api'] = False
        self.mo['common'].update(language='zh', initial_prompt='', hotwords='Kafka', temperature=0.0)
        self.model_path = os.path.join(self.tmp, 'ggml-tiny.bin')
        write_ggml(self.model_path, self.TOKENS)
        self.mo['whispercpp'].update(server_path='/opt/whisper-server', model_path=self.model_path)
        self.recordings = os.path.join(self.tmp, 'recordings')
        os.makedirs(self.recordings)
        for patcher in (mock.patch.dict(os.environ, {'WHISPER_RECORDINGS_DIR': self.recordings}),
                        mock.patch.object(ConfigManager, '_instance', cm),
                        mock.patch.object(transcription, '_say')):
            patcher.start()
            self.addCleanup(patcher.stop)

    def post(self, **options):
        section = self.cm.config['post_processing']
        section.update(options)

    def recorded(self):
        return sorted(os.listdir(self.recordings))

    def backend(self, segments=None, prompt_source='local'):
        opts = transcription.whispercpp_options()
        return FakeBackend(opts, segments if segments is not None else
                           [(0.0, 2.0, ' 第一句。'), (2.0, 3.5, ' ')], prompt_source)


class PostProcessContent(Env):
    def test_post_process_content_skips_typing_steps(self):
        self.post(remove_trailing_period=True, add_trailing_space=True,
                  remove_capitalization=True)
        self.assertEqual(transcription.post_process_content('Hello.'), 'Hello.')
        self.assertEqual(transcription.post_process_transcription('Hello.'), 'hello ',
                         'dictation keeps its three typing steps')

    def test_content_steps_still_apply(self):
        self.post(replacements=['kafka => Kafka'], exclamation_to_period=True,
                  collapse_punctuation=True, cjk_latin_spacing=True)
        self.assertEqual(transcription.post_process_content(' 用kafka好!! �'), '用 Kafka 好。')

    def test_post_process_transcription_is_content_plus_typing(self):
        self.post(remove_trailing_period=True, add_trailing_space=True,
                  remove_capitalization=False)
        self.assertEqual(transcription.post_process_transcription(' Done. '), 'Done ')


class NothingIsWritten(Env):
    def test_transcribe_timed_writes_no_recording(self):
        self.assertEqual(ConfigManager.get_config_value('misc', 'save_recordings'), -1)
        transcription.transcribe_timed(AUDIO, self.backend())
        self.assertEqual(self.recorded(), [], 'no WAV, no index.tsv, no decode log, no stats')

    def test_transcribe_timed_never_calls_the_dictation_entry_point(self):
        with mock.patch.object(transcription, 'transcribe') as dictate, \
                mock.patch.object(transcription, 'save_recording') as save, \
                mock.patch.object(transcription, 'log_recording') as log, \
                mock.patch.object(transcription, 'log_decode') as decode:
            transcription.transcribe_timed(AUDIO, self.backend())
        for fake in (dictate, save, log, decode):
            fake.assert_not_called()

    def test_the_decode_note_is_cleared(self):
        decode_log.take_note()
        transcription.transcribe_timed(AUDIO, self.backend())
        self.assertIsNone(decode_log.take_note(), 'a note left behind would label the next dictation')

    def test_the_decode_note_is_cleared_when_the_engine_fails(self):
        backend = self.backend()
        backend.transcribe_segments = mock.Mock(side_effect=OSError('engine gone'))
        with self.assertRaises(OSError):
            transcription.transcribe_timed(AUDIO, backend)
        self.assertIsNone(decode_log.take_note())


class Refusals(Env):
    def test_transcribe_timed_refuses_api_mode(self):
        self.mo['use_api'] = True
        model = self.backend()
        with self.assertRaisesRegex(RuntimeError, 'transcripts need the local engine'):
            transcription.transcribe_timed(AUDIO, model)
        self.assertEqual(model.calls, [])

    def test_no_engine_is_the_no_model_error_not_a_second_engine(self):
        with mock.patch.object(transcription, 'create_local_model') as create:
            with self.assertRaises(models.NoModel):
                transcription.transcribe_timed(AUDIO, None)
        create.assert_not_called()


class TimedWhisperCpp(Env):
    def test_text_is_post_processed_and_empty_texts_dropped(self):
        self.post(replacements='', remove_trailing_period=True, add_trailing_space=True,
                  remove_capitalization=True)
        backend = self.backend([(0.0, 1.0, ' Hello.'), (1.0, 2.0, '  \ufffd '), (2.0, 3.0, ' ')])
        self.assertEqual(transcription.transcribe_timed(AUDIO, backend),
                         [transcription.TimedText(0.0, 1.0, 'Hello.')])

    def test_segments_come_from_the_backend_post_processed_and_empty_ones_dropped(self):
        backend = self.backend()
        self.assertEqual(transcription.transcribe_timed(AUDIO, backend),
                         [transcription.TimedText(0.0, 2.0, '第一句。')])
        self.assertEqual(backend.calls, [('segments', len(AUDIO), 16000)])
        self.assertEqual(backend.updates, [])

    def test_context_extends_the_prompt_when_the_vocabulary_is_readable(self):
        backend = self.backend()
        transcription.transcribe_timed(AUDIO, backend, context='前一句')
        self.assertEqual(len(backend.updates), 1)
        self.assertEqual(backend.updates[0]['hotwords'], 'Kafka 前一句')

    def test_context_is_dropped_when_the_prompt_count_needs_the_server(self):
        backend = self.backend(prompt_source='server probe')
        transcription.transcribe_timed(AUDIO, backend, context='前一句')
        self.assertEqual(backend.updates, [], 'each distinct prompt would cost one full-window request')
        self.assertEqual(backend.opts['hotwords'], 'Kafka')

    def test_context_is_dropped_when_the_model_vocabulary_cannot_be_read(self):
        # no hotwords: prompt_source is 'none', yet a context would still need a server count
        self.mo['common'].update(hotwords=[])
        with open(self.model_path, 'wb') as f:
            f.write(b'not a ggml file')
        backend = self.backend(prompt_source='none')
        transcription.transcribe_timed(AUDIO, backend, context='前一句')
        self.assertEqual(backend.updates, [])

    def test_dictation_keeps_its_context_even_with_an_unreadable_vocabulary(self):
        backend = self.backend(prompt_source='server probe')
        backend.transcribe = lambda audio, rate=16000: ' 文字'
        transcription.transcribe_local(AUDIO, backend, context='前一句')
        self.assertEqual(backend.updates[0]['hotwords'], 'Kafka 前一句',
                         'dictation behaviour is unchanged')

    def test_a_request_does_not_leak_into_the_next_ones_options(self):
        backend = self.backend()
        transcription.transcribe_timed(AUDIO, backend, context='前一句')
        transcription.transcribe_timed(AUDIO, backend)
        self.assertEqual(backend.updates[-1]['hotwords'], 'Kafka',
                         'the next call without a context adopts the configured prompt again')


if __name__ == '__main__':
    unittest.main()
