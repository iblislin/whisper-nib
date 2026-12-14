# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
transcripts.chunk_timing and its use in job.run_job: the per-chunk and per-file timing lines (#101).

The clock is a fake that moves only when a fake moves it: the gate's idle gap before each engine
entry and the transcribe call's own duration are fixed numbers (exact binary fractions, so the
expected lines are exact). FFmpeg is tests/fake_ffmpeg.py through transcript_job_support; no
model is needed.

Run:  QT_QPA_PLATFORM=offscreen /home/iblis/venv/whisper-nib-314/bin/python -m unittest tests.test_transcript_chunk_timing -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import hashlib
import os
import sys
import tempfile
import types
import unittest
from unittest import mock

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

from whisperwriter.transcription import TimedText  # noqa: E402
from whisperwriter.transcripts import chunk_timing, job, segmenter  # noqa: E402

import transcript_job_support as support  # noqa: E402

# A QApplication, never a QCoreApplication: see tests/test_transcript_job.py.
_APP = QApplication.instance() or QApplication([])
RATE = support.SAMPLE_RATE
SENTINEL = 'SENTINEL-transcript-text-7f3a'
START = 10.0


class FakeClock:
    """A monotonic clock (seconds) that moves only when a fake moves it."""

    def __init__(self, now=START):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class IdleGate:
    """The engine gate with its wait replaced by the idle gap before each entry, on the fake clock.
    One gap per chunk: the gate is entered once for each chunk that is transcribed."""

    def __init__(self, clock, gaps):
        self.clock = clock
        self.gaps = iter(gaps)

    @contextlib.contextmanager
    def transcript(self, cancelled, poll_s=0.2):
        self.clock.advance(next(self.gaps))
        yield True


class FakeEngine:
    """A running whisper.cpp backend, as far as the timing line can tell: its device name."""

    def __init__(self, device_name='CPU'):
        self.device_name = device_name


class TimedTranscribe:
    """transcribe(audio, model, context=None): moves the fake clock by the request's duration
    and answers one piece whose text is SENTINEL."""

    def __init__(self, clock, durations):
        self.clock = clock
        self.durations = iter(durations)

    def __call__(self, audio, model, context=None):
        self.clock.advance(next(self.durations))
        return [TimedText(0.2, 1.8, f' {SENTINEL}')]


class TimingCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        temp_dir = os.path.join(self.tmp, 'tmp')
        os.makedirs(temp_dir)
        patcher = mock.patch.object(tempfile, 'tempdir', temp_dir)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.ffmpeg_dir = support.FakeFfmpegDir(self.tmp)
        self.pcm = support.tone_pcm()
        self.samples = np.frombuffer(self.pcm, dtype=np.int16)
        self.audio_s = len(self.samples) / RATE
        self.spans = segmenter.split_sentences(self.samples)
        self.key = chunk_timing.file_key('in.mp4')

    def run_job(self, *, gaps, durations, cancelled=lambda: False):
        clock = FakeClock()
        transcribe = TimedTranscribe(clock, durations)
        model = FakeEngine()
        lines = []
        ffmpeg = self.ffmpeg_dir.make(self.pcm, duration_s=self.audio_s)
        job.run_job('in.mp4', ffmpeg=ffmpeg, engine=lambda: model, unavailable=lambda: None,
                    transcribe=transcribe, gate=IdleGate(clock, gaps), events=job.JobEvents(),
                    cancelled=cancelled, clock=clock, log=lines.append)
        return lines

    def chunk_lines(self, lines):
        return [line for line in lines if 'kind=chunk' in line]

    def file_lines(self, lines):
        return [line for line in lines if 'kind=file' in line]


class ChunkAndSummaryLines(TimingCase):
    # Idle gaps 0.25 s, 0.125 s, 0 s; requests 0.5 s, 1.0 s, 0.625 s; wall 2.5 s.
    GAPS = (0.25, 0.125, 0.0)
    DURATIONS = (0.5, 1.0, 0.625)

    def test_one_line_per_chunk_with_exact_fields_and_the_gap_from_the_previous_response(self):
        lines = self.run_job(gaps=self.GAPS, durations=self.DURATIONS)
        self.assertEqual(len(self.spans), 3, 'the fixture must have three sentences')
        expected = []
        for index, (span, request_ms, gap_ms) in enumerate(
                zip(self.spans, (500, 1000, 625), (250, 125, 0))):
            audio = (span.end - span.start) / RATE
            expected.append(
                f'transcripts: timing kind=chunk file={self.key} chunk={index} '
                f'audio_s={audio:.2f} request_ms={request_ms} encode_ms=n/a decode_ms=n/a '
                f'gap_ms={gap_ms} backend=whispercpp device=CPU')
        self.assertEqual(self.chunk_lines(lines), expected)

    def test_the_summary_line_gives_audio_wall_and_the_realtime_factor(self):
        lines = self.run_job(gaps=self.GAPS, durations=self.DURATIONS)
        wall_s = 2.5        # 0.25 + 0.5 + 0.125 + 1.0 + 0 + 0.625
        self.assertEqual(
            self.file_lines(lines),
            [f'transcripts: timing kind=file file={self.key} audio_s={self.audio_s:.2f} '
             f'wall_s={wall_s:.2f} rtf={wall_s / self.audio_s:.3f}'])

    def test_exactly_one_line_per_chunk_and_one_summary_per_file(self):
        lines = self.run_job(gaps=self.GAPS, durations=self.DURATIONS)
        self.assertEqual(len(self.chunk_lines(lines)), 3)
        self.assertEqual(len(self.file_lines(lines)), 1)
        self.assertEqual(len(lines), 4)

    def test_no_line_carries_transcript_text_or_the_file_name(self):
        lines = self.run_job(gaps=self.GAPS, durations=self.DURATIONS)
        self.assertTrue(lines, 'the job must have logged something to test against')
        for line in lines:
            self.assertNotIn(SENTINEL, line)
            self.assertNotIn('in.mp4', line)

    def test_a_cancelled_file_gets_its_summary_with_audio_and_rtf_not_reported(self):
        lines = self.run_job(gaps=(), durations=(), cancelled=lambda: True)
        self.assertEqual(self.chunk_lines(lines), [])
        self.assertEqual(
            self.file_lines(lines),
            [f'transcripts: timing kind=file file={self.key} audio_s=n/a wall_s=0.00 rtf=n/a'])


class FileKey(unittest.TestCase):
    def test_eight_hex_digits_of_the_sha256_of_the_basename(self):
        expected = hashlib.sha256('in.mp4'.encode('utf-8')).hexdigest()[:8]
        self.assertEqual(chunk_timing.file_key('in.mp4'), expected)
        self.assertEqual(chunk_timing.file_key('/recordings/in.mp4'), expected)

    def test_different_basenames_get_different_keys(self):
        self.assertNotEqual(chunk_timing.file_key('a.mp4'), chunk_timing.file_key('b.mp4'))


class EngineLabel(unittest.TestCase):
    def test_a_whispercpp_backend_names_its_device_with_spaces_joined(self):
        self.assertEqual(chunk_timing.engine_label(FakeEngine('NVIDIA GeForce RTX 3090')),
                         ('whispercpp', 'NVIDIA_GeForce_RTX_3090'))

    def test_a_whispercpp_backend_whose_server_has_not_reported_a_device_is_unknown(self):
        self.assertEqual(chunk_timing.engine_label(FakeEngine(None)),
                         ('whispercpp', 'unknown'))

    def test_a_ctranslate2_model_names_its_device_on_model(self):
        engine = types.SimpleNamespace(model=types.SimpleNamespace(device='cuda'))
        self.assertEqual(chunk_timing.engine_label(engine), ('ctranslate2', 'cuda'))

    def test_anything_else_is_unknown(self):
        self.assertEqual(chunk_timing.engine_label('model-a'), ('unknown', 'unknown'))


if __name__ == '__main__':
    unittest.main()
