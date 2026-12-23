# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
transcripts.job: the worker-thread pipeline of the offline transcriber (#14, plan Task 8).

FFmpeg is tests/fake_ffmpeg.py handing out synthetic tone bursts; the engine is a fake
`transcribe`; the gate is a real EngineGate. Nothing here needs FFmpeg or a model.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_transcript_job -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import glob
import io
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

from whisperwriter import engine_gate  # noqa: E402
from whisperwriter.transcription import TimedText  # noqa: E402
from whisperwriter.transcripts import job, segmenter, subtitles  # noqa: E402

import transcript_job_support as support  # noqa: E402

# A QApplication, never a QCoreApplication: the process keeps whichever is made first, and a
# module that makes widgets later in the same shard takes `QApplication.instance()` for a
# QApplication (its first widget then aborts the shard: "Cannot create a QWidget without
# QApplication", exit -6).
_APP = QApplication.instance() or QApplication([])
RATE = support.SAMPLE_RATE


class JobCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.temp_dir = os.path.join(self.tmp, 'tmp')
        os.makedirs(self.temp_dir)
        patcher = mock.patch.object(tempfile, 'tempdir', self.temp_dir)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch.object(job, 'WAIT_RETRY_S', 0.01)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.ffmpeg_dir = support.FakeFfmpegDir(self.tmp)
        self.gate = engine_gate.EngineGate()
        self.pcm = support.tone_pcm()
        self.samples = np.frombuffer(self.pcm, dtype=np.int16)
        self.spans = segmenter.split_sentences(self.samples)

    def run_job(self, ffmpeg=None, *, engine=lambda: 'model-a', unavailable=lambda: None,
                transcribe=None, cancelled=lambda: False, resume_after_s=0.0, **extra):
        ffmpeg = ffmpeg or self.ffmpeg_dir.make(self.pcm, duration_s=len(self.samples) / RATE)
        events = job.JobEvents()
        recorder = support.Recorder(events)
        job.run_job('in.mp4', ffmpeg=ffmpeg, engine=engine, unavailable=unavailable,
                    transcribe=transcribe or support.FakeTranscribe(), gate=self.gate,
                    events=events, cancelled=cancelled, resume_after_s=resume_after_s, **extra)
        return recorder

    def temp_files(self):
        return glob.glob(os.path.join(self.temp_dir, '*'))


class Cues(JobCase):
    def test_the_fixture_has_three_sentences(self):
        self.assertEqual(len(self.spans), 3)

    def test_cues_are_absolute_and_monotonic(self):
        fake = support.FakeTranscribe()
        rec = self.run_job(transcribe=fake)
        self.assertEqual(rec.of('finished'), [('done', None)])
        cues = rec.cues()
        self.assertEqual([c.recognized for c in cues], ['句0', '句1', '句2'])
        for cue, span in zip(cues, self.spans):
            # the engine said 0.2-1.8 s inside its sentence: absolute = span start + that
            self.assertAlmostEqual(cue.start, span.start / RATE + 0.2, places=6)
            self.assertAlmostEqual(cue.end, span.start / RATE + 1.8, places=6)
        starts = [c.start for c in cues]
        self.assertEqual(starts, sorted(starts))
        self.assertTrue(all(a.end <= b.start + 1e-9 for a, b in zip(cues, cues[1:])))

    def test_a_piece_is_clamped_to_its_sentence_and_to_the_previous_cue(self):
        def answer(index, audio):
            # starts before the sentence, ends after it; the next call starts before the last end
            return [TimedText(-5.0, 99.0, '甲')] if index == 0 else [TimedText(-5.0, 0.5, '乙')]
        rec = self.run_job(transcribe=support.FakeTranscribe(answer))
        first, second = rec.cues()[:2]
        self.assertAlmostEqual(first.start, self.spans[0].start / RATE, places=6)
        self.assertAlmostEqual(first.end, self.spans[0].end / RATE, places=6)
        self.assertGreaterEqual(second.start, self.spans[1].start / RATE - 1e-9)
        self.assertGreaterEqual(second.start, first.end)

    def test_no_cue_longer_than_seven_seconds(self):
        self.pcm = support.tone_pcm(bursts=(9.6,))
        self.samples = np.frombuffer(self.pcm, dtype=np.int16)
        rec = self.run_job(transcribe=support.FakeTranscribe(
            lambda i, audio: [TimedText(0.0, 9.8, '一二三四五六七八九十，一二三四五六七八九十，一二三四五六七八九十')]))
        cues = rec.cues()
        self.assertGreater(len(cues), 1)
        self.assertTrue(all(c.end - c.start <= subtitles.MAX_CUE_S + 1e-6 for c in cues), cues)

    def test_context_is_previous_cue_text(self):
        fake = support.FakeTranscribe()
        self.run_job(transcribe=fake)
        self.assertEqual([context for _n, _m, context in fake.calls], [None, '句0', '句1'])

    def test_every_sentence_reports_cues_and_progress(self):
        rec = self.run_job()
        processed = [p for _cues, p in rec.of('cues')]
        self.assertEqual(processed, [s.end / RATE for s in self.spans])
        total = len(self.samples) / RATE
        self.assertEqual(rec.of('progress')[-1], (self.spans[-1].end / RATE, total))
        self.assertEqual([p for (p,) in rec.of('phase')], ['decoding', 'transcribing'])


class Gate(JobCase):
    def test_paused_gate_sends_nothing_until_resumed(self):
        fake = support.FakeTranscribe()
        self.gate.set_paused('dictation', True)
        events = job.JobEvents()
        rec = support.Recorder(events)
        ffmpeg = self.ffmpeg_dir.make(self.pcm, duration_s=10.0)
        thread = threading.Thread(target=job.run_job, args=('in.mp4',), kwargs=dict(
            ffmpeg=ffmpeg, engine=lambda: 'm', unavailable=lambda: None, transcribe=fake,
            gate=self.gate, events=events, cancelled=lambda: False))
        thread.start()
        try:
            deadline = time.monotonic() + 20
            while not any(p == ('transcribing',) for p in rec.of('phase')):
                self.assertLess(time.monotonic(), deadline, 'the job never reached the gate')
                time.sleep(0.01)
            time.sleep(0.5)                 # long enough for a leak to show
            self.assertEqual(fake.calls, [])
            self.assertEqual(rec.of('finished'), [])
        finally:
            self.gate.set_paused('dictation', False)
            thread.join(30)
        self.assertFalse(thread.is_alive())
        self.assertEqual(len(fake.calls), 3)
        self.assertEqual(rec.of('finished'), [('done', None)])

    def test_the_gate_is_held_only_while_the_engine_works(self):
        holders = []
        fake = support.FakeTranscribe(
            lambda i, audio: holders.append(self.gate.state()['holder']) or [])
        self.run_job(transcribe=fake)
        self.assertEqual(holders, ['transcript'] * 3)
        self.assertIsNone(self.gate.state()['holder'])


class EngineLoss(JobCase):
    def test_engine_none_waits_then_continues_and_notices_change(self):
        answers = iter([None, None, 'model-a', 'model-a', 'model-b'])
        why = iter(['no_model', 'no_model'])
        fake = support.FakeTranscribe()
        rec = self.run_job(engine=lambda: next(answers), unavailable=lambda: next(why),
                           transcribe=fake)
        self.assertEqual(rec.of('finished'), [('done', None)])
        self.assertEqual([m for _n, m, _c in fake.calls], ['model-a', 'model-a', 'model-b'])
        self.assertEqual(rec.of('waiting'), [('no_model',), ('',)])      # shown once, then cleared
        self.assertEqual(len(rec.of('engineChanged')), 1)
        self.assertEqual(len(rec.cues()), 3, 'the sentence that waited was retried, not skipped')

    def test_a_missing_model_in_the_call_is_a_pause_too(self):
        from whisperwriter import models
        attempts = []

        def transcribe(audio, model, context=None):
            attempts.append(model)
            if len(attempts) == 1:
                raise models.NoModel('none yet')
            return [TimedText(0.0, 1.0, 'ok')]
        rec = self.run_job(transcribe=transcribe, unavailable=lambda: None)
        self.assertEqual(rec.of('finished'), [('done', None)])
        self.assertEqual(rec.of('waiting')[0], ('no_model',))

    def test_a_real_engine_failure_fails_the_job(self):
        def transcribe(audio, model, context=None):
            raise ValueError('boom')
        with contextlib.redirect_stderr(io.StringIO()) as err:      # the job prints the traceback
            rec = self.run_job(transcribe=transcribe)
        self.assertIn('ValueError: boom', err.getvalue())
        self.assertEqual(rec.of('finished'), [('failed', 'ValueError: boom')])
        self.assertEqual(self.temp_files(), [])


class Cancel(JobCase):
    def test_cancel_kills_decode_and_removes_temp(self):
        pid_file = os.path.join(self.tmp, 'ff.pid')
        ffmpeg = self.ffmpeg_dir.make(self.pcm, duration_s=10.0, hang=True, ignore_term=True,
                                      pid_file=pid_file, progress_us=[500000],
                                      progress_delay_s=0.0)
        started = time.monotonic()
        seen = []
        rec = self.run_job(ffmpeg, cancelled=lambda: seen.append(1) or len(seen) > 20)
        self.assertEqual(rec.of('finished'), [('cancelled', None)])
        self.assertLess(time.monotonic() - started, 30)
        with open(pid_file, encoding='utf-8') as f:
            pid = int(f.read())
        with self.assertRaises(ProcessLookupError):
            os.kill(pid, 0)
        self.assertEqual(self.temp_files(), [])

    def test_cancel_while_waiting_for_the_engine(self):
        asked = []
        rec = self.run_job(engine=lambda: None, unavailable=lambda: asked.append(1) or 'api',
                           cancelled=lambda: len(asked) >= 3)
        self.assertEqual(rec.of('finished'), [('cancelled', None)])
        self.assertEqual(rec.of('waiting'), [('api',)])
        self.assertEqual(self.temp_files(), [])

    def test_cancel_between_sentences_keeps_the_cues_so_far(self):
        fake = support.FakeTranscribe()
        rec = self.run_job(transcribe=fake, cancelled=lambda: len(fake.calls) >= 1)
        self.assertEqual(rec.of('finished'), [('cancelled', None)])
        self.assertEqual(len(rec.cues()), 1)
        self.assertEqual(self.temp_files(), [])


class Failures(JobCase):
    def test_decode_failure_finishes_failed_with_the_ffmpeg_line(self):
        events = job.JobEvents()
        rec = support.Recorder(events)
        job.run_job('CORRUPT.mp4', ffmpeg=self.ffmpeg_dir.make(self.pcm), engine=lambda: 'm',
                    unavailable=lambda: None, transcribe=support.FakeTranscribe(), gate=self.gate,
                    events=events, cancelled=lambda: False)
        (status, error), = rec.of('finished')
        self.assertEqual(status, 'failed')
        self.assertIn('Invalid data found when processing input', error)
        self.assertEqual(rec.cues(), [])
        self.assertEqual(self.temp_files(), [])

    def test_no_audio_track_fails_with_no_audio(self):
        ffmpeg = self.ffmpeg_dir.make(
            self.pcm, stderr="Input #0, mov,mp4, from 'x':\n  Duration: 00:00:05.00\n"
                             '  Stream #0:0: Video: h264\n')
        rec = self.run_job(ffmpeg)
        (status, error), = rec.of('finished')
        self.assertEqual((status, error.split(':')[0]), ('failed', 'no_audio'))

    def test_a_missing_ffmpeg_fails_with_no_ffmpeg(self):
        events = job.JobEvents()
        rec = support.Recorder(events)
        job.run_job('in.mp4', ffmpeg=None, engine=lambda: 'm', unavailable=lambda: None,
                    transcribe=support.FakeTranscribe(), gate=self.gate, events=events,
                    cancelled=lambda: False)
        (status, error), = rec.of('finished')
        self.assertEqual((status, error.split(':')[0]), ('failed', 'no_ffmpeg'))

    def test_silent_file_finishes_done_with_zero_cues(self):
        silent = np.zeros(5 * RATE, dtype=np.int16).tobytes()
        fake = support.FakeTranscribe()
        rec = self.run_job(self.ffmpeg_dir.make(silent, duration_s=5.0), transcribe=fake)
        self.assertEqual(rec.of('finished'), [('done', None)])
        self.assertEqual(rec.cues(), [])
        self.assertEqual(fake.calls, [])
        self.assertEqual(self.temp_files(), [])

    def test_the_temp_pcm_is_gone_after_success(self):
        self.run_job()
        self.assertEqual(self.temp_files(), [])


class Resume(JobCase):
    def test_resume_skips_finished_sentences(self):
        fake = support.FakeTranscribe()
        after = self.spans[0].end / RATE            # what processed_s was after sentence 0
        rec = self.run_job(transcribe=fake, resume_after_s=after)
        self.assertEqual(rec.of('finished'), [('done', None)])
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual([n for n, _m, _c in fake.calls],
                         [s.end - s.start for s in self.spans[1:]])
        self.assertEqual([p for _c, p in rec.of('cues')], [s.end / RATE for s in self.spans[1:]])
        self.assertGreaterEqual(rec.cues()[0].start, after)
        self.assertEqual(rec.of('progress')[1][0], after)       # the bar starts where it stopped

    def test_resume_does_not_repeat_a_sentence_whose_end_rounds_down(self):
        pcm = support.tone_pcm(bursts=(1.32, 2.0))
        first, second = segmenter.split_sentences(np.frombuffer(pcm, dtype=np.int16))
        after = first.end / RATE
        self.assertEqual(int(after * RATE), first.end - 1)      # else this test shows nothing
        fake = support.FakeTranscribe()
        rec = self.run_job(self.ffmpeg_dir.make(pcm, duration_s=len(pcm) / 2 / RATE),
                           transcribe=fake, resume_after_s=after)
        self.assertEqual([n for n, _m, _c in fake.calls], [second.end - second.start])
        self.assertEqual([p for _c, p in rec.of('cues')], [second.end / RATE])

    def test_resume_inside_a_sentence_sends_only_the_rest_of_it(self):
        """The text of a recording that began live was cut at other places (#218)."""
        first = self.spans[0]
        for left, sent in ((RATE, 3), (RATE // 10, 2)):     # a rest of 0.1 s is no speech
            with self.subTest(left=left):
                fake = support.FakeTranscribe()
                after = (first.end - left) / RATE
                rec = self.run_job(transcribe=fake, resume_after_s=after)
                lengths = [s.end - s.start for s in self.spans[1:]]
                self.assertEqual([n for n, _m, _c in fake.calls],
                                 ([left] if sent == 3 else []) + lengths)
                self.assertGreaterEqual(rec.cues()[0].start, after)

    def test_resume_after_everything_transcribes_nothing(self):
        fake = support.FakeTranscribe()
        rec = self.run_job(transcribe=fake, resume_after_s=self.spans[-1].end / RATE)
        self.assertEqual(fake.calls, [])
        self.assertEqual(rec.of('finished'), [('done', None)])


class LowPriority(JobCase):
    """#79: the FFmpeg runs (probe and decode) get the job's flag."""

    def flags(self, **over):
        with mock.patch.object(job.media, 'probe_duration', wraps=job.media.probe_duration) as probe, \
                mock.patch.object(job.media, 'decode_to_pcm', wraps=job.media.decode_to_pcm) as decode:
            rec = self.run_job(**over)
        self.assertEqual(rec.of('finished'), [('done', None)])
        return probe.call_args.kwargs, decode.call_args.kwargs

    def test_the_flag_reaches_the_probe_and_the_decode(self):
        probe, decode = self.flags(low_priority=True)
        self.assertIs(probe['low_priority'], True)
        self.assertIs(decode['low_priority'], True)

    def test_off_is_off(self):
        probe, decode = self.flags(low_priority=False)
        self.assertIs(probe['low_priority'], False)
        self.assertIs(decode['low_priority'], False)


if __name__ == '__main__':
    unittest.main()
