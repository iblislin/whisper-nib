# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.5 item 26, the writing half: `recordings/sessions.tsv`, the sidecar of the continuous recorder.

One line per saved segment of a continuous session, `wav \\t session id \\t segment number
(1-based) \\t context`, appended next to the index.tsv row of the same WAV. index.tsv itself is
byte-for-byte what it was. A WAV that is not in the sidecar (a single take, an older recording)
is a single take to every reader.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_session_sidecar
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import re
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from recording_support import write_before_returning  # noqa: E402
from whisperwriter import transcription  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

AUDIO = np.zeros(16000, dtype=np.int16)
SESSION_ID = re.compile(r'^\d{8}-\d{6}-\d{3}$')


class Env(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = self._tmp.name
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        cm.config['misc']['save_recordings'] = 50
        self.cm = cm
        for patcher in (mock.patch.dict(os.environ, {'WHISPER_RECORDINGS_DIR': self.tmp}),
                        mock.patch.object(ConfigManager, '_instance', cm),
                        mock.patch.object(transcription, '_say')):
            patcher.start()
            self.addCleanup(patcher.stop)
        write_before_returning(self)

    def path(self, name):
        return os.path.join(self.tmp, name)

    def read_bytes(self, name):
        with open(self.path(name), 'rb') as f:
            return f.read()

    def lines(self, name):
        return self.read_bytes(name).decode('utf-8').split('\n')[:-1]


class LogSessionSegment(Env):
    def test_one_line_with_the_four_fields_and_a_bare_newline(self):
        transcription.log_session_segment('20261206-101500-001.wav', '20261206-101400-123', 2,
                                          'the text before')
        self.assertEqual(self.read_bytes('sessions.tsv'),
                         '20261206-101500-001.wav\t20261206-101400-123\t2\tthe text before\n'.encode())

    def test_it_appends_and_never_rewrites(self):
        transcription.log_session_segment('a.wav', 's', 1, '')
        transcription.log_session_segment('b.wav', 's', 2, 'x')
        self.assertEqual(self.lines('sessions.tsv'), ['a.wav\ts\t1\t', 'b.wav\ts\t2\tx'])

    def test_tabs_and_newlines_in_the_context_are_flattened_like_index_tsv(self):
        transcription.log_session_segment('a.wav', 's', 2, 'one\ttwo\nthree')
        self.assertEqual(self.lines('sessions.tsv'), ['a.wav\ts\t2\tone two three'])

    def test_the_file_name_is_a_constant_next_to_the_index(self):
        self.assertEqual(transcription.SESSIONS_FILE, 'sessions.tsv')
        self.assertEqual(transcription.INDEX_FILE, 'index.tsv')


class TranscribeWritesBoth(Env):
    def transcribe(self, text='今天的句子', **kwargs):
        with mock.patch.object(transcription, 'transcribe_local', return_value=text) as local:
            result = transcription.transcribe(AUDIO, **kwargs)
        return result, local

    def test_the_sidecar_names_the_wav_that_index_tsv_names(self):
        _text, _local = self.transcribe(
            session=transcription.SessionSegment('20261206-101400-123', 2),
            context='前一段')
        index = self.lines('index.tsv')
        side = self.lines('sessions.tsv')
        self.assertEqual((len(index), len(side)), (1, 1))
        wav = index[0].split('\t')[0]
        self.assertTrue(os.path.exists(self.path(wav)), 'control: that wav was saved')
        self.assertEqual(side[0], f'{wav}\t20261206-101400-123\t2\t前一段')

    def test_index_tsv_keeps_exactly_its_three_fields(self):
        self.transcribe(session=transcription.SessionSegment('s', 1))
        fields = self.lines('index.tsv')[0].split('\t')
        self.assertEqual(len(fields), 3)
        self.assertRegex(fields[0], r'^\d{8}-\d{6}-\d{3}\.wav$')
        self.assertRegex(fields[1], r'^\d+\.\d\d$')
        self.assertEqual(fields[2], '今天的句子 ')       # add_trailing_space, as always

    def test_a_dictation_without_a_session_leaves_no_sidecar(self):
        self.transcribe()
        self.assertFalse(os.path.exists(self.path('sessions.tsv')))
        self.assertEqual(len(self.lines('index.tsv')), 1)

    def test_nothing_saved_means_nothing_in_the_sidecar(self):
        self.cm.config['misc']['save_recordings'] = 0
        self.transcribe(session=transcription.SessionSegment('s', 1))
        self.assertFalse(os.path.exists(self.path('sessions.tsv')))
        self.assertFalse(os.path.exists(self.path('index.tsv')))

    def test_no_context_is_an_empty_field(self):
        self.transcribe(session=transcription.SessionSegment('s', 1))
        self.assertTrue(self.lines('sessions.tsv')[0].endswith('\ts\t1\t'))

    def test_the_context_is_what_was_sent_to_the_model(self):
        # prompt_with_context sends only the last CONTEXT_MAX_CHARS characters of it.
        long_context = 'x' * 50 + 'y' * transcription.CONTEXT_MAX_CHARS
        _text, local = self.transcribe(session=transcription.SessionSegment('s', 3),
                                       context=long_context)
        sent = local.call_args.kwargs['context']
        self.assertEqual(sent, long_context)             # transcribe_local does the trimming
        recorded = self.lines('sessions.tsv')[0].split('\t', 3)[3]
        self.assertEqual(recorded, 'y' * transcription.CONTEXT_MAX_CHARS)
        self.assertEqual(recorded, transcription.prompt_with_context(None, long_context))

    def test_a_failing_sidecar_does_not_lose_the_text_or_the_index_row(self):
        real_open = open

        def refuse_sessions(path, *args, **kwargs):
            if str(path).endswith('sessions.tsv'):
                raise OSError('disk full')
            return real_open(path, *args, **kwargs)

        with mock.patch('builtins.open', refuse_sessions):
            text, _ = self.transcribe(session=transcription.SessionSegment('s', 1))
        self.assertEqual(text.strip(), '今天的句子')
        self.assertEqual(len(self.lines('index.tsv')), 1)


# -- the continuous recorder hands the session over -----------------------------------------------

from whisperwriter import result_thread as rt_mod  # noqa: E402
from test_continuous_recording import (  # noqa: E402
    Base, Stream, key, wait_until)


class RecorderSession(Base):
    def run_session(self, segments=3):
        s = Stream()
        segs = [s.segment() for _ in range(segments)]
        recorder = self.start([frame for seg in segs for frame in seg])
        wait_until(lambda: recorder.segments_cut == segments, f'{segments} segments')
        recorder.stop_recording()
        self.finish(recorder)
        return recorder, segs

    def sessions(self, segs):
        return [self.transcriber.sessions[key(seg)] for seg in segs]

    def test_every_segment_gets_the_same_session_id_and_its_own_number(self):
        _recorder, segs = self.run_session(3)
        got = self.sessions(segs)
        self.assertEqual([s.number for s in got], [1, 2, 3])
        self.assertEqual(len({s.session_id for s in got}), 1)
        self.assertRegex(got[0].session_id, SESSION_ID)

    def test_the_owner_is_told_the_id_before_anything_is_recognised(self):      # #321
        told = []
        with mock.patch.object(rt_mod.ContinuousRecorder, 'note_session_id', staticmethod(
                lambda session_id: told.append((session_id, len(self.transcriber.sessions))))):
            _recorder, segs = self.run_session(2)
        self.assertEqual(told, [(self.sessions(segs)[0].session_id, 0)])

    def test_the_session_id_is_the_start_time_of_the_session(self):
        from datetime import datetime
        before = datetime.now().replace(microsecond=0)
        _recorder, segs = self.run_session(1)
        after = datetime.now()
        stamp = datetime.strptime(self.sessions(segs)[0].session_id[:15], '%Y%m%d-%H%M%S')
        self.assertTrue(before <= stamp <= after, (before, stamp, after))

    def test_the_next_session_has_another_id_and_starts_again_at_one(self):
        _recorder, first = self.run_session(2)
        id_one = self.sessions(first)[0].session_id
        self.transcriber.sessions.clear()
        _recorder, second = self.run_session(2)
        got = self.sessions(second)
        self.assertNotEqual(got[0].session_id, id_one)
        self.assertEqual([s.number for s in got], [1, 2])

    def test_end_to_end_the_sidecar_lines_follow_the_segments_with_their_context(self):
        # The real transcribe() (only the engine is faked): one sidecar line per saved segment,
        # in segment order, each naming the wav index.tsv names, each carrying the text of the
        # segment before it (use_previous_context is on by default).
        # the fake microphone gives 16 kHz only; test_capture.py has the original quality
        self.cm.config['misc'].update(save_recordings=50, recording_quality='small')
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {'WHISPER_RECORDINGS_DIR': tmp}), \
                mock.patch.object(rt_mod, 'transcribe', transcription.transcribe), \
                mock.patch.object(transcription, '_say'), \
                mock.patch.object(transcription, 'transcribe_local',
                                  side_effect=lambda audio, model, context=None: f'T{int(audio[0])}'):
            self.run_session(3)
            self.assertTrue(transcription.finish_recordings(20))
            with open(os.path.join(tmp, 'sessions.tsv'), encoding='utf-8') as f:
                side = [line.split('\t') for line in f.read().split('\n')[:-1]]
            with open(os.path.join(tmp, 'index.tsv'), encoding='utf-8') as f:
                index = [line.split('\t') for line in f.read().split('\n')[:-1]]
            self.assertEqual(len(side), 3)
            self.assertEqual([row[0] for row in side], [row[0] for row in index])
            self.assertEqual([row[2] for row in side], ['1', '2', '3'])
            self.assertEqual(len({row[1] for row in side}), 1)
            self.assertEqual(side[0][3], '')
            self.assertEqual(side[1][3], index[0][2])      # the previous segment's text, exactly as sent
            self.assertEqual(side[2][3], index[1][2])
            for row in side:
                self.assertTrue(os.path.exists(os.path.join(tmp, row[0])), row[0])

    def test_a_discarded_too_short_segment_takes_no_number(self):
        self.cm.config['recording_options']['min_duration'] = 400    # ms
        s = Stream()
        seg1 = s.segment(speech=12)                  # 16 frames, 480 ms: kept
        short = s.segment(speech=6)                  # 10 frames, 300 ms: thrown away
        seg2 = s.segment(speech=12)
        recorder = self.start(seg1 + short + seg2)
        wait_until(lambda: recorder.segments_cut == 2, 'two kept segments')
        recorder.stop_recording()
        self.finish(recorder)
        self.assertEqual(len(self.transcriber.calls), 2)       # control: the short one was dropped
        self.assertEqual([x.number for x in self.sessions([seg1, seg2])], [1, 2])


if __name__ == '__main__':
    unittest.main()
