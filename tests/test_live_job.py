# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
transcripts.live_job: the job of a recording that is still running (#218).

Most tests run the job on the calling thread in the time of a fake clock
(transcript_job_support.LiveWorld), so nothing here depends on the speed of the machine. The tests
of the gate use a thread and a real EngineGate, and wait for states, never for a time.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_live_job -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import sys
import threading
import types
import unittest
from typing import NamedTuple
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

from whisperwriter import engine_gate, transcripts  # noqa: E402
from whisperwriter.transcription import TimedText  # noqa: E402
from whisperwriter.transcripts import live_job  # noqa: E402

import transcript_job_support as support  # noqa: E402
from wait_support import assert_within, sleep_pump  # noqa: E402

_APP = QApplication.instance() or QApplication([])      # see test_transcript_job
RATE = support.SAMPLE_RATE
THREE = [(1.0, 3.0), (4.0, 6.0), (7.0, 9.0)]


def every(step, length, total):
    """Sentences of `length` seconds, one in each `step`, until `total`."""
    return [(float(at), float(at + length)) for at in range(0, total, step)]


class LiveCase(unittest.TestCase):
    def setUp(self):
        self.gate = engine_gate.EngineGate()
        self.logged = []

    def job(self, world, events, **extra):
        kwargs = dict(engine=lambda: 'model-a', unavailable=lambda: None, gate=self.gate,
                      cancelled=lambda: False, events=events, log=self.logged.append)
        kwargs.update(world.arguments())
        kwargs.update(extra)
        live_job.run_live_job(world.reader, **kwargs)

    def run_job(self, world, **extra):
        events = live_job.LiveEvents()
        recorder = support.LiveRecorder(events)
        self.job(world, events, **extra)
        self.assertEqual(len(recorder.of('finished')), 1)
        self.assertTrue(world.reader.closed)
        self.assertEqual(self.gate.state(),
                         {'holder': None, 'waiting_dictation': 0, 'paused_reasons': []})
        with self.gate.transcript(lambda: False) as entered:    # no ticket is left behind
            self.assertTrue(entered)
        return recorder

    def assert_done(self, recorder):
        self.assertEqual(recorder.of('finished'), [('done', None)], self.logged)


class FirstPass(LiveCase):
    def test_a_sentence_appears_while_the_recording_goes_on(self):
        world = support.LiveWorld(THREE, 60.0)
        rec = self.run_job(world)
        self.assert_done(rec)
        self.assertEqual(world.requests, THREE)
        for sent, (_start, end) in zip(world.sent_at, THREE):
            self.assertLess(sent, end + 1.0)        # the pause of 0.5 s, one poll, the tail
        self.assertEqual([c.recognized for c in rec.cues()], ['句0', '句1', '句2'])
        self.assertAlmostEqual(rec.cues()[1].start, 4.2)
        self.assertEqual([(p, span) for _cues, p, span in rec.of('sentence')],
                         [(end, (start, end)) for start, end in THREE])
        self.assertEqual([context for _n, _m, context in world.fake.calls], [None, '句0', '句1'])

    def test_stop_sends_the_last_sentence(self):
        world = support.LiveWorld([(1.0, 3.0), (4.0, 6.0)], 6.0)     # no pause after the last one
        self.assert_done(self.run_job(world))
        self.assertEqual(world.requests, [(1.0, 3.0), (4.0, 6.0)])
        self.assertEqual(world.reader.finished, 1)

    def test_sound_written_just_before_the_end_is_read(self):
        """The writer appends its last block and closes between the job's read and its question."""
        world = support.LiveWorld([(1.0, 3.0)], 5.0)
        size = [2.0]
        world.available = lambda: round(size[0] * RATE)
        reader = world.reader = support.GrowingFakeReader(world.available, lambda: True)
        read = reader.read

        def read_then_grow(count):
            samples = read(count)
            if not len(samples):
                size[0] = 5.0
            return samples
        reader.read = read_then_grow
        self.assert_done(self.run_job(world, recording_ended=lambda: size[0] == 5.0))
        self.assertEqual(world.requests, [(1.0, 3.0)])
        self.assertEqual(reader.position, 5 * RATE)

    def test_resume_neither_loses_nor_repeats(self):
        # An end at an odd sample: int(end / 16000 * 16000) is one sample less.
        sentences = [(1.0, 3.0), (3.5, 64002 / RATE), (6.0, 8.0), (9.0, 11.0)]
        self.assertLess(int(sentences[1][1] * RATE), 64002)
        whole = support.LiveWorld(sentences, 20.0)
        self.run_job(whole)
        first = support.LiveWorld(sentences, 20.0)
        rec = self.run_job(first, cancelled=lambda: len(first.requests) == 2)
        self.assertEqual(rec.of('finished'), [('cancelled', None)])
        done_s = rec.of('sentence')[-1][1]
        # The segmenter of the second run returns every span: the job itself skips the old ones.
        second = support.LiveWorld(sentences, 20.0, now=20.0)
        rec = self.run_job(second, resume_after_s=done_s, cue_count=2)
        self.assert_done(rec)
        self.assertEqual(first.requests + second.requests, whole.requests)
        self.assertGreaterEqual(rec.cues()[0].start, done_s)

    def test_a_resumed_job_does_not_read_everything_before_it_sends(self):
        sentences = every(10, 5, 3600)
        world = support.LiveWorld(sentences, 3600.0, now=3600.0)
        read_at_first = []
        world.fake.answer = lambda index, audio: read_at_first.append(world.reader.position) or []
        self.assert_done(self.run_job(world))
        self.assertLess(read_at_first[0], 600 * RATE)
        self.assertEqual(world.requests, sentences)

    def test_the_default_segmenter_starts_where_the_last_run_stopped(self):
        world = support.LiveWorld(THREE, 10.0, now=10.0)
        made = []

        def make(start_at):
            made.append(start_at)
            return support.ScriptedSegmenter(THREE, start_at)
        fake = types.SimpleNamespace(LiveSegmenter=make)
        with mock.patch.dict(sys.modules, {'whisperwriter.transcripts.live_segmenter': fake}), \
                mock.patch.object(transcripts, 'live_segmenter', fake, create=True):
            self.assert_done(self.run_job(world, segmenter=None, resume_after_s=6.0))
        self.assertEqual(made, [6 * RATE])
        self.assertEqual(world.requests, THREE[2:])


class EngineLoss(LiveCase):
    def test_the_engine_goes_away_in_a_sentence(self):
        world = support.LiveWorld(THREE, 12.0)
        engines = ['model-a']
        sent = []

        def transcribe(audio, model, context=None):
            sent.append(world._spans[id(audio)])
            if len(sent) == 2:
                engines[:] = [None, None, 'model-b']
                raise ConnectionError('gone')
            return world.transcribe(audio, model, context)

        def engine():
            return engines.pop(0) if len(engines) > 1 else engines[0]
        rec = self.run_job(world, engine=engine, transcribe=transcribe,
                           unavailable=lambda: None if engines[0] else 'reloading')
        self.assert_done(rec)
        self.assertEqual(sent, [THREE[0], THREE[1], THREE[1], THREE[2]])
        self.assertEqual([span for _c, _p, span in rec.of('sentence')], THREE)
        self.assertEqual(rec.of('waiting'), [('reloading',), ('',)])
        self.assertEqual(len(rec.of('engineChanged')), 1)

    def test_api_mode_sends_nothing(self):
        world = support.LiveWorld(THREE, 30.0)
        rec = self.run_job(world, engine=lambda: None, unavailable=lambda: 'api',
                           cancelled=lambda: world.now > 60.0)
        self.assertEqual(rec.of('finished'), [('cancelled', None)])
        self.assertEqual(world.requests, [])
        self.assertEqual(rec.of('waiting'), [('api',)])
        self.assertEqual(rec.of('sentence'), [])

    def test_a_real_failure_ends_the_job_without_its_message_in_the_log(self):
        world = support.LiveWorld(THREE, 12.0)

        def transcribe(audio, model, context=None):
            raise ValueError('recognized words')
        rec = self.run_job(world, transcribe=transcribe)
        self.assertEqual(rec.of('finished'), [('failed', 'ValueError: recognized words')])
        self.assertIn('ValueError', self.logged[0])
        self.assertNotIn('recognized words', ''.join(self.logged))

    def test_a_file_that_cannot_be_read_fails_the_job(self):
        world = support.LiveWorld(THREE, 12.0)
        world.reader.read = mock.Mock(side_effect=OSError('gone'))
        rec = self.run_job(world)
        self.assertEqual(rec.of('finished'), [('failed', 'OSError: gone')])

    def test_read_span_is_required(self):
        rec = self.run_job(support.LiveWorld(THREE, 12.0), read_span=None)
        self.assertEqual(rec.of('finished')[0][0], 'failed')


class Lag(LiveCase):
    def test_silence_has_no_lag_and_no_request(self):
        world = support.LiveWorld([], 3600.0)
        rec = self.run_job(world)
        self.assert_done(rec)
        self.assertEqual(world.requests, [])
        self.assertEqual(rec.lags(), [0.0])

    def test_an_engine_slower_than_the_sound(self):
        sentences = every(5, 4, 600)        # 4 s of speech in 5 s, 8 s of work for each
        world = support.LiveWorld(sentences, 600.0, engine_s=lambda audio_s: 2.0 * audio_s)
        rec = self.run_job(world, context_window_s=12.0, catch_up=False)
        self.assert_done(rec)
        self.assertEqual(world.requests, sentences)     # nothing dropped, nothing merged
        lags = rec.lags()
        top = lags.index(max(lags))
        self.assertGreater(lags[top], 150.0)
        self.assertEqual(lags[top:], sorted(lags[top:], reverse=True))
        self.assertEqual(lags[-1], 0.0)
        # world.read_span checks that the job holds the sound of one request at a time.

    def test_the_lag_grows_while_the_engine_is_away(self):
        sentences = every(5, 4, 60)
        world = support.LiveWorld(sentences, 60.0)
        rec = self.run_job(world, engine=lambda: 'm' if world.now > 50 else None,
                           unavailable=lambda: 'reloading')
        self.assert_done(rec)
        self.assertGreaterEqual(max(rec.lags()), 36.0)
        self.assertEqual(world.requests, sentences)

    def test_the_lag_is_not_reported_more_than_once_a_second(self):
        world = support.LiveWorld(every(5, 4, 600), 600.0, now=600.0)     # all there at once
        rec = self.run_job(world)
        lags = rec.lags()
        self.assertLess(len(lags), 10)      # no time passes: 120 sentences are no 120 reports
        self.assertEqual(lags[-1], 0.0)


class CatchUp(LiveCase):
    WINDOW = 12.0       # not the window of any Whisper model: the length is a parameter

    def answer(self):
        """Two pieces a second long for each request, so a window's lines are the engine's own."""
        return lambda index, audio: [TimedText(0.0, 1.0, f'甲{index}'), TimedText(1.0, 2.0, '乙')]

    def test_far_behind_sends_whole_windows(self):
        sentences = every(3, 2, 300)
        world = support.LiveWorld(sentences, 300.0, engine_s=lambda audio_s: 4.0)
        world.fake.answer = self.answer()
        rec = self.run_job(world, context_window_s=self.WINDOW)
        self.assert_done(rec)
        self.assertLess(len(world.requests), len(sentences))
        self.assertEqual(world.requests[0], sentences[0])       # not behind yet: one sentence
        self.assertTrue(all(end - start <= self.WINDOW - 0.5 for start, end in world.requests))
        # Every sentence is in exactly one request, and no request cuts one.
        for start, end in sentences:
            self.assertEqual(sum(a <= start and end <= b for a, b in world.requests), 1)
            self.assertEqual(sum(a < end and start < b for a, b in world.requests), 1)
        self.assertLess(max(rec.lags()), 3 * self.WINDOW)       # it did catch up
        self.assertEqual(len(rec.cues()), 2 * len(world.requests))
        self.assertEqual([span for _c, _p, span in rec.of('sentence')], world.requests)

    def test_not_behind_or_no_known_window_sends_sentences(self):
        sentences = every(3, 2, 60)
        on_time = support.LiveWorld(sentences, 60.0, engine_s=lambda audio_s: 0.5)
        self.run_job(on_time, context_window_s=self.WINDOW)
        self.assertEqual(on_time.requests, sentences)
        unknown = support.LiveWorld(sentences, 60.0, engine_s=lambda audio_s: 4.0)
        self.run_job(unknown)
        self.assertEqual(unknown.requests, sentences)


class FakeSentence(NamedTuple):
    start: float
    end: float
    first_cue: int
    end_cue: int


class FakeSecondPass:
    """second_pass.SecondPass with windows of `size` sentences."""

    def __init__(self, size=2):
        self.size = size
        self.pending = []
        self.asked = []

    def add(self, sentence):
        self.pending.append(sentence)

    def next_window(self, now_s, ended):
        self.asked.append((now_s, ended))
        if len(self.pending) >= self.size or (ended and self.pending):
            return self.pending[:self.size]
        return None

    def done(self, window):
        del self.pending[:len(window)]
        return window[-1].end


class SecondPass(LiveCase):
    def setUp(self):
        super().setUp()
        # align() cuts the second text at '/'; accept() returns what differs, by position.
        fake = types.SimpleNamespace(
            Sentence=FakeSentence,
            align=lambda first, second: second.split('/'),
            accept=lambda first, aligned: {i: new for i, (old, new) in
                                           enumerate(zip(first, aligned)) if new and new != old})
        for patcher in (
                mock.patch.dict(sys.modules, {'whisperwriter.transcripts.second_pass': fake}),
                mock.patch.object(transcripts, 'second_pass', fake, create=True)):
            patcher.start()
            self.addCleanup(patcher.stop)

    @staticmethod
    def world(sentences, total_s, **kwargs):
        """A request of one sentence says 一N; a longer one 新N/二N, one text for each line."""
        world = support.LiveWorld(sentences, total_s, **kwargs)

        def answer(index, audio):
            if len(audio) > 2 * RATE:
                return [TimedText(0.0, 1.0, f'新{index}/'), TimedText(1.0, 2.0, f'二{index}')]
            return [TimedText(0.0, 1.0, f'一{index}')]
        world.fake.answer = answer
        return world

    def test_a_window_is_reviewed_when_nothing_else_waits(self):
        world = self.world(THREE, 20.0)
        passes = FakeSecondPass()
        rec = self.run_job(world, second_pass=passes, cue_count=5)
        self.assert_done(rec)
        self.assertEqual(world.requests, [THREE[0], THREE[1], (1.0, 6.0), THREE[2]])
        self.assertEqual(rec.of('reviewed'), [({5: '新2', 6: '二2'}, 6.0), ({}, 9.0)])
        self.assertEqual([s for s in rec.events if s[0] in ('reviewed', 'finished')][-1][0],
                         'finished')

    def test_the_sentence_in_progress_is_not_a_pause(self):
        """next_window hears how far the sound is settled, not how far it is recorded."""
        world = self.world([(1.0, 3.0), (4.0, 14.0)], 30.0)
        passes = FakeSecondPass(size=9)
        with mock.patch.object(passes, 'next_window', wraps=passes.next_window) as asked:
            self.run_job(world, second_pass=passes)
            self.assertIn(4.0, [call.args[0] for call in asked.call_args_list])
            self.assertFalse([c for c in asked.call_args_list if 4.0 < c.args[0] < 14.0])

    def test_a_sentence_goes_before_a_window(self):
        world = self.world(every(3, 2, 30), 30.0, now=30.0)
        self.run_job(world, second_pass=FakeSecondPass())
        self.assertEqual(world.requests[:10], every(3, 2, 30))
        self.assertEqual(len(world.requests), 15)

    def test_a_catch_up_window_is_not_sent_again(self):
        world = self.world(every(3, 2, 12), 12.0, now=12.0)
        rec = self.run_job(world, second_pass=FakeSecondPass(size=1), context_window_s=7.0)
        self.assertEqual(world.requests, [(0.0, 5.0), (6.0, 8.0), (9.0, 11.0)])
        self.assertEqual([changed for changed, _s in rec.of('reviewed')], [{}] * 3)

    def test_a_window_that_fails_keeps_the_first_pass(self):
        world = self.world(THREE, 20.0)
        answer = world.fake.answer

        def failing(index, audio):
            if len(audio) > 2 * RATE:
                raise ValueError('recognized words')
            return answer(index, audio)
        world.fake.answer = failing
        rec = self.run_job(world, second_pass=FakeSecondPass())
        self.assert_done(rec)
        self.assertEqual(rec.of('reviewed'), [({}, 6.0), ({}, 9.0)])
        self.assertEqual(len(self.logged), 1)
        self.assertNotIn('recognized words', self.logged[0])

    def test_the_windows_of_an_earlier_run(self):
        pending = [[1.0, 3.0, 4, 5], [4.0, 6.0, 5, 6]]
        for texts, expected in (({3: '前', 4: '舊', 5: '舊'}, {4: '新0', 5: '二0'}), ({}, {})):
            world = self.world(THREE[:2], 20.0, now=20.0)
            rec = self.run_job(world, second_pass=FakeSecondPass(), pending=pending, texts=texts,
                               resume_after_s=6.0, cue_count=6)
            self.assert_done(rec)
            self.assertEqual(rec.of('reviewed'), [(expected, 6.0)])
            if texts:
                self.assertEqual(world.fake.calls[0][2], '前')      # the line before the window

    def test_a_window_gives_way_to_a_sentence_that_arrives(self):
        """A dictation holds the engine while the window waits; then a sentence is spoken."""
        world = self.world(THREE, 20.0)
        gate, holding = self.gate, []

        def next_window(now_s, ended):
            window = FakeSecondPass.next_window(passes, now_s, ended)
            if window and not holding:
                holding.append(True)
                gate.set_paused('dictation', True)
            return window
        passes = FakeSecondPass()
        passes.next_window = next_window
        looks = []

        def cancelled():
            if gate.state()['paused_reasons']:
                world.now += 0.5                    # the recording goes on
                looks.append(world.now)
                if world.now > 10.0:
                    gate.set_paused('dictation', False)
            return False
        rec = self.run_job(world, second_pass=passes, cancelled=cancelled)
        self.assert_done(rec)
        self.assertTrue(looks)
        self.assertEqual(world.requests, [THREE[0], THREE[1], THREE[2], (1.0, 6.0)])


class AtTheGate(LiveCase):
    """With threads and the real gate."""

    def start(self, world, **extra):
        self.stop = threading.Event()
        events = live_job.LiveEvents()
        recorder = support.LiveRecorder(events)
        thread = threading.Thread(target=self.job, args=(world, events),
                                  kwargs={'cancelled': self.stop.is_set, **extra}, daemon=True)
        self.addCleanup(thread.join, 30)
        self.addCleanup(self.stop.set)
        self.addCleanup(self.gate.set_paused, 'dictation', False)
        thread.start()
        return recorder, thread

    def within(self, condition, what):
        assert_within(self, condition, what, pump=sleep_pump)

    def test_a_dictation_pauses_the_sentences_and_the_lag_grows(self):
        world = support.LiveWorld(THREE, 20.0, now=3.6)
        world.wait = lambda seconds, cancelled: cancelled()
        self.gate.set_paused('dictation', True)
        rec, thread = self.start(world, wait=lambda seconds, cancelled: sleep_pump(1))
        self.within(lambda: 2.0 in rec.lags(), 'the first sentence to wait')
        world.now = 6.6                             # the second one is spoken meanwhile
        self.within(lambda: 4.0 in rec.lags(), 'the lag to grow during the dictation')
        self.assertEqual(world.requests, [])
        self.gate.set_paused('dictation', False)
        self.within(lambda: len(rec.of('sentence')) == 2, 'both sentences')
        world.now = 20.0
        self.within(lambda: rec.of('finished'), 'the end')
        self.assertEqual(rec.of('finished'), [('done', None)])
        self.assertEqual(world.requests, THREE)

    def test_cancelled_while_it_waits_lets_the_files_go_on(self):
        world = support.LiveWorld(THREE, 20.0, now=20.0)
        with self.gate.dictation():
            rec, thread = self.start(world)
            self.within(lambda: 6.0 in rec.lags(), 'the job to wait for the gate')
            entered = threading.Event()

            def file_job():
                with self.gate.transcript(lambda: False) as ok:
                    if ok:
                        entered.set()
            file_thread = threading.Thread(target=file_job, daemon=True)
            file_thread.start()
            self.stop.set()
            self.within(lambda: rec.of('finished'), 'the job to end')
        self.assertEqual(rec.of('finished'), [('cancelled', None)])
        self.assertEqual(world.requests, [])
        self.assertTrue(entered.wait(20))
        file_thread.join(20)

    def test_a_request_holds_the_level_of_a_recording(self):
        holders = []
        world = support.LiveWorld(THREE, 12.0)
        world.fake.answer = lambda i, audio: holders.append(self.gate.state()['holder']) or []
        self.run_job(world)
        self.assertEqual(holders, ['recording'] * 3)


if __name__ == '__main__':
    unittest.main()
