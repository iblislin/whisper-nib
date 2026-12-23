# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The live preview made by whisper-server (#208, src/whisperwriter/whisper_stream_wcpp.py).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_whisper_stream_wcpp

tests/fake_whisper_server.py is the server, a real process with the routes, take numbers and step
schedule of patch 0015; no whisper.cpp, model or GPU. Its text is one character per finished block.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import logging
import threading
import unittest
from unittest import mock

import numpy as np

from wait_support import assert_within, sleep_pump  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import test_whispercpp_backend as twb  # noqa: E402
import test_whispercpp_preview as twp  # noqa: E402
from fake_whisper_server import FakeStream  # noqa: E402
from whisperwriter import main, models, transcription, whisper_stream  # noqa: E402
from whisperwriter import result_thread as rt_mod  # noqa: E402
from whisperwriter import streaming_partials  # noqa: E402
from whisperwriter import whisper_stream_wcpp as wsw  # noqa: E402
from whisperwriter import whispercpp_backend as wcpp  # noqa: E402
from whisperwriter import whispercpp_preview as wp  # noqa: E402

FRAME = 480
C, P = FakeStream.COMMITTED, FakeStream.PROVISIONAL


class Case(twp.Files):
    def setUp(self):
        super().setUp()
        self.put(twp.Q8, twp.ADAPTER)
        self.hang = os.path.join(self.tmp.name, 'hang')

    def engine(self, stream=None, **control):
        return self.start(stream=stream or {}, using='Vulkan0', device_lines=twp.VULKAN, **control)

    def worker(self, engine):
        emitted = []
        worker = wsw.ServerPreviewWorker(engine, lambda *text: emitted.append(text))
        self.addCleanup(worker.close, 10.0)
        self.addCleanup(self.set_hang, False)
        return worker, emitted

    def set_hang(self, on):
        if on:
            open(self.hang, 'w').close()
        elif os.path.exists(self.hang):
            os.remove(self.hang)

    def say(self, worker, seconds):
        for _ in range(int(np.ceil(seconds * 16000 / FRAME))):
            worker.feed(np.full(FRAME, 1000, dtype=np.int16))

    def wait(self, condition, what):
        assert_within(self, condition, what, pump=sleep_pump)

    def posts(self, route=None):
        return [e for e in self.events() if route in (None, e.get('stream')) and 'stream' in e]

    def answers(self, route):
        return [e for e in self.events() if e.get('answered') == route]


class Worker(Case):
    def test_the_text_comes_in_order_with_one_request_a_step(self):
        engine = self.engine()
        worker, emitted = self.worker(engine)
        for k in range(1, 6):
            self.say(worker, 4.05 if k == 1 else 2.0)
            self.wait(lambda: len(emitted) == k, f'step {k}')
        self.assertEqual(emitted, [(C * k, P) for k in range(1, 6)])
        self.assertEqual([e['stream'] for e in self.posts()], ['begin'] + ['feed'] * 5)
        self.assertEqual({e['take'] for e in self.posts('feed')}, {1})
        self.assertEqual(len(worker.step_seconds), 5)

    def test_every_sample_is_sent_once_and_the_piece_after_a_cut_goes_on(self):
        for cut_at in (24.0, 25.0, 26.0):
            with self.subTest(cut_at=cut_at):
                self.record = os.path.join(self.tmp.name, f'record-{cut_at}.jsonl')
                engine = self.engine(stream_run={'cut_at': cut_at})
                worker, emitted = self.worker(engine)
                for _ in range(400):            # 40 s in 0.1 s bits, each taken before the next
                    self.say(worker, 0.09)
                    self.wait(lambda: worker._queue.empty(), 'the frames to be taken')
                # 12 steps and the cut; then the steps that 36 s - cut_at have the sound for
                steps = 12 + sum(1 for k in range(1, 12) if wsw.need(k) <= 36.0 - cut_at)
                self.wait(lambda: emitted and emitted[-1][0] == C * steps, f'{steps} steps')
                sent = [e['bytes'] // 2 for e in self.posts('feed')]
                self.assertEqual(sum(sent), worker._sent)
                self.assertLessEqual(len(sent), steps + 25)
                worker.close(10.0)

    def test_a_long_backlog_is_sent_in_bodies_the_server_takes(self):
        engine = self.engine(stream_run={'hang_while': self.hang})
        self.set_hang(True)
        worker, emitted = self.worker(engine)
        self.say(worker, 4.05)
        self.wait(lambda: self.posts('begin'), 'the begin')
        self.say(worker, 130.0)
        self.set_hang(False)
        self.wait(lambda: sum(e['bytes'] for e in self.posts('feed')) >= 130 * 32000, 'the backlog')
        self.assertLessEqual(max(e['bytes'] for e in self.posts('feed')), 1920000)
        self.wait(lambda: emitted, 'a preview')
        self.assertFalse(worker.failed)

    def test_a_recording_too_short_for_a_step_asks_nothing(self):
        engine = self.engine()
        worker, emitted = self.worker(engine)
        self.say(worker, 3.9)
        worker.reset()
        self.say(worker, 3.9)
        self.wait(lambda: worker._queue.empty(), 'the frames to be taken')
        worker.close(10.0)
        self.assertEqual((self.posts(), emitted), ([], []))
        worker, emitted = self.worker(engine)       # control: with the sound of a step it asks
        self.say(worker, 4.05)
        self.wait(lambda: emitted, 'a preview')

    def test_a_reset_starts_the_next_segment_as_a_new_take(self):
        engine = self.engine()
        worker, emitted = self.worker(engine)
        self.say(worker, 6.1)
        self.wait(lambda: emitted and emitted[-1] == (C * 2, P), 'two steps')
        worker.reset()
        self.wait(lambda: emitted[-1] == ('', ''), 'the preview to be cleared')
        self.say(worker, 4.05)
        self.wait(lambda: emitted[-1] == (C, P), 'the next segment')
        self.assertEqual(len(self.posts('reset')), 1)
        self.assertEqual([e['take'] for e in self.posts('feed')][-1], 2)

    def test_the_end_of_the_recording_stops_a_feed_that_runs(self):
        engine = self.engine(stream_run={'feed_s': 60})
        worker, emitted = self.worker(engine)
        self.say(worker, 4.05)
        self.wait(lambda: self.posts('feed'), 'the feed')
        worker.close()
        self.wait(lambda: self.answers('feed'), 'the feed to stop')
        self.assertEqual(self.answers('feed')[0]['status'], 409)
        self.assertEqual([e['take'] for e in self.posts('cancel')], [1])
        self.wait(lambda: not worker.is_alive(), "the worker's end")
        self.assertEqual(emitted, [])
        self.assertFalse(worker.failed)

    def test_close_returns_while_the_server_hangs(self):
        engine = self.engine(stream_run={'hang_while': self.hang})
        with mock.patch.multiple(wsw, CANCEL_TIMEOUT_S=60.0, FEED_TIMEOUT_S=60.0):
            worker, emitted = self.worker(engine)
            self.say(worker, 4.05)
            self.wait(lambda: emitted, 'the first step')
            self.set_hang(True)
            self.say(worker, 2.0)
            self.wait(lambda: len(self.posts('feed')) == 2, 'the feed that hangs')
            closing = threading.Thread(target=worker.close)
            closing.start()
            self.addCleanup(closing.join, 10)
            self.addCleanup(self.set_hang, False)
            self.wait(lambda: not closing.is_alive(), 'close() to return')
            self.assertEqual(len(self.answers('feed')), 1, 'the server still hangs')
            self.set_hang(False)
            self.wait(lambda: not worker.is_alive(), "the worker's end")
        self.assertEqual(len(emitted), 1)

    def test_a_late_cancel_does_not_end_the_next_take(self):
        engine = self.engine()
        first, emitted = self.worker(engine)
        self.say(first, 4.05)
        self.wait(lambda: emitted, 'the first take')
        late, cancel = [], first._cancel
        with mock.patch.object(first, '_cancel', late.append):
            first.close(10.0)
            self.wait(lambda: late, 'the cancel, held back here')
        second, emitted = self.worker(engine)
        self.say(second, 4.05)
        self.wait(lambda: emitted, 'the second take')
        cancel(late[0])
        self.assertEqual(self.answers('cancel')[-1]['status'], 200)
        self.say(second, 2.0)
        self.wait(lambda: emitted[-1] == (C * 2, P), 'the second take to go on')
        self.assertFalse(second.failed)

    def test_an_end_before_the_take_has_its_number_still_ends_it(self):
        engine = self.engine(stream_run={'hang_while': self.hang})
        self.set_hang(True)
        worker, emitted = self.worker(engine)
        self.say(worker, 4.05)
        self.wait(lambda: self.posts('begin'), 'the begin')
        worker.close()
        self.set_hang(False)
        self.wait(lambda: self.answers('cancel'), 'the cancel')
        self.assertEqual([e['take'] for e in self.posts('cancel')], [1])
        self.assertEqual((self.posts('feed'), emitted), ([], []))


class Failure(Case):
    """Any failure ends the preview, with one line in the log and no text in it."""

    def end(self, engine, worker, emitted, seconds=8.1):
        with self.assertLogs(level='INFO') as logs:
            self.say(worker, seconds)
            self.wait(lambda: not worker.is_alive(), "the worker's end")
        self.assertTrue(worker.failed)
        warnings = [r for r in logs.records if r.levelno >= logging.WARNING]
        self.assertEqual(len(warnings), 1, logs.output)
        said = '\n'.join(logs.output) + self.server_log_text()
        self.assertNotIn(C, said)
        self.assertNotIn(P, said)
        if emitted:
            self.assertEqual(emitted[-1], ('', ''))
        before = worker._queue.qsize()
        self.say(worker, 1.0)
        self.assertEqual(worker._queue.qsize(), before, 'frames pile up for nobody')
        return logs.output

    def one_step(self, **run):
        engine = self.engine(stream_run=run)
        worker, emitted = self.worker(engine)
        self.say(worker, 4.05)
        self.wait(lambda: emitted, 'the first step')
        return engine, worker, emitted

    def test_the_server_reports_a_failed_step(self):
        said = self.end(*self.one_step(fail_feed=2))
        self.assertIn('HTTP 500, status failed, code -5', said[0])

    def test_an_answer_that_is_no_json_is_not_quoted(self):
        self.end(*self.one_step(garble_feed=2))

    def test_the_server_dies_during_a_feed(self):
        engine, worker, emitted = self.one_step(die_feed=2)
        self.end(engine, worker, emitted)
        # the connection breaks a moment before the process has ended
        self.wait(lambda: not engine.server.alive(), "the server's end")

    def test_the_server_was_gone_before_the_recording(self):
        engine = self.engine()
        engine.server.proc.kill()
        engine.server.proc.wait()
        worker, emitted = self.worker(engine)
        self.end(engine, worker, emitted)
        self.assertEqual(emitted, [])

    def test_slow_steps_in_a_row_end_the_preview_and_the_take(self):
        engine = self.engine(stream_run={'step_ms': 1999.9})     # and 0.5 ms for the decoder
        worker, emitted = self.worker(engine)
        self.end(engine, worker, emitted, seconds=12.1)
        self.assertEqual([e['take'] for e in self.posts('cancel')], [1])

    def test_one_slow_step_and_the_backlog_after_it_do_not_end_the_preview(self):
        # Measured on Vulkan: one step of the first take after a start took 4.8 s. The sound that
        # waited comes back as several steps of one feed; each counts by its own time, not the feed's.
        engine = self.engine(stream_run={'first_step_ms': 5000.0, 'step_ms': 700.0,
                                         'hang_while': self.hang})
        worker, emitted = self.worker(engine)
        self.set_hang(True)
        self.say(worker, 4.05)
        self.wait(lambda: self.posts('begin'), 'the begin')
        self.set_hang(False)
        self.wait(lambda: len(emitted) == 1, 'the slow step')
        for steps in (5, 9):        # twice 8 s of sound that waits while the server is busy
            before = len(self.posts('feed'))
            self.set_hang(True)
            self.say(worker, 2.01)
            self.wait(lambda: len(self.posts('feed')) == before + 1, 'the feed that is held')
            self.say(worker, 6.0)
            self.set_hang(False)
            self.wait(lambda: emitted[-1] == (C * steps, P), f'{steps} steps')
        self.assertEqual(worker.step_seconds, [5.0005] + [0.7005] * 8)
        self.assertEqual([final for final, _ in emitted], [C, C * 2, C * 5, C * 6, C * 9],
                         'three steps in one feed, twice, and no text lost')
        self.assertFalse(worker.failed)
        self.say(worker, 2.01)
        self.wait(lambda: emitted[-1] == (C * 10, P), 'the preview to go on')

    def test_steps_within_the_budget_go_on(self):
        engine = self.engine(stream_run={'step_ms': 1999.0})
        worker, emitted = self.worker(engine)
        self.say(worker, 12.1)
        self.wait(lambda: emitted and emitted[-1][0] == C * 5, 'five steps')
        self.assertFalse(worker.failed)


class NextRecording(Case):
    def test_a_server_restarted_between_two_takes_is_found_on_its_new_port(self):
        engine = self.engine()
        worker, emitted = self.worker(engine)
        self.say(worker, 4.05)
        self.wait(lambda: emitted, 'the first take')
        worker.close(10.0)
        old, free = engine.server.port, wcpp.free_port

        def another_port():
            port = free()
            return port if port != old else another_port()
        with mock.patch.object(wcpp, 'free_port', another_port):
            engine.update_options(dict(engine.opts, threads=2))
        self.assertNotEqual(engine.server.port, old)
        worker, emitted = self.worker(engine)
        self.say(worker, 4.05)
        self.wait(lambda: emitted, 'the second take')


class Choice(Case):
    """start_preview: the server's stream, else PyTorch's, else the partials; never two."""

    def choose(self, engine):
        recorder = mock.Mock(local_model=engine)
        with mock.patch.object(whisper_stream, 'start_for_take', return_value='PYTORCH') as torch, \
                mock.patch.object(streaming_partials, 'start_for_take', return_value='PARTIALS'):
            got = rt_mod.start_preview(recorder)
        if isinstance(got, wsw.ServerPreviewWorker):
            self.addCleanup(got.close, 10.0)
            torch.assert_not_called()
        return got, recorder

    def test_the_servers_stream_comes_first_and_reaches_the_signal(self):
        worker, recorder = self.choose(self.engine())
        self.assertIsInstance(worker, wsw.ServerPreviewWorker)
        self.say(worker, 4.05)
        self.wait(lambda: recorder.previewSignal.emit.called, 'the preview')
        recorder.previewSignal.emit.assert_called_once_with(streaming_partials.current_take(), C, P)

    def test_without_the_stream_pytorch_is_tried_and_then_the_partials(self):
        engine = self.engine(stream={'*': {'fail': [-4, 'stream']}})
        self.assertEqual(self.choose(engine)[0], 'PYTORCH')
        self.assertEqual(self.choose(None)[0], 'PYTORCH')

    def test_each_recording_reads_the_setting_and_the_language_again(self):
        engine = self.engine()
        self.cm.config['misc']['whisper_stream_preview'] = False
        self.assertEqual(self.choose(engine)[0], 'PYTORCH')     # which reads the setting itself
        self.cm.config['misc']['whisper_stream_preview'] = True
        self.cm.config['model_options']['common']['language'] = 'en'
        self.assertEqual(self.choose(engine)[0], 'PARTIALS')
        self.cm.config['model_options']['common']['language'] = None
        self.assertIsInstance(self.choose(engine)[0], wsw.ServerPreviewWorker)

    def test_the_pytorch_model_is_not_loaded_beside_the_servers_stream(self):
        with mock.patch.object(whisper_stream, 'preload') as preload:
            main._preload_whisper_stream(self.engine())
            preload.assert_not_called()
            main._preload_whisper_stream(self.engine(stream={'*': {'fail': [-4, 'stream']}}))
            preload.assert_called_once_with()

    def test_the_status_page_speaks_of_the_server_only_when_pytorch_does_not_do_it(self):
        engine = self.engine(stream={'*': {'fail': [-7, 'adapter']}})
        options = self.cm.config['model_options']
        with mock.patch.object(whisper_stream, 'available', return_value=True):
            self.assertEqual(main._preview_problem(options, engine), '')
        with mock.patch.object(whisper_stream, 'available', return_value=False):
            self.assertTrue(main._preview_problem(options, engine))


class Language(Case):
    def flag(self):
        argv = self.argvs()[-1]
        return argv[argv.index('--stream-language') + 1] if '--stream-language' in argv else None

    def options(self, language):
        self.cm = self.configure(twp.Q8, stream={}, using='Vulkan0', device_lines=twp.VULKAN)
        self.cm.config['model_options']['common']['language'] = language
        return transcription.whispercpp_options()

    def test_chinese_is_passed_on_and_automatic_detection_leaves_the_servers_default(self):
        for language, flag in (('zh', 'zh'), (None, None)):
            self.options(language)
            self.assertTrue(self.build().preview.ready)
            self.assertEqual(self.flag(), flag)

    def test_another_language_starts_the_server_without_the_preview_and_says_why(self):
        for language in ('en', 'ja', 'yue'):
            self.assertNotIn('stream_adapter', self.options(language))
            state = wp.state(self.cm.config['model_options'], True)
            self.assertEqual(state.reason, wp.OTHER_LANGUAGE)
            self.assertIn('Chinese', wp.text(state))

    def test_saving_another_language_restarts_the_server_only_when_the_preview_comes_or_goes(self):
        host = twp.Host(self, self.engine())
        common = self.cm.config['model_options']['common']
        with mock.patch.object(main, '_refresh_transcripts_engine'), \
                mock.patch.object(main, '_warm_opencc_in_background'), \
                mock.patch.object(wcpp.app_paths, 'log_dir', return_value=self.log_dir):
            for language, starts in ((None, 1), ('en', 2), ('ja', 2), ('zh', 3)):
                common['language'] = language
                host.on_settings_applied('live', ['model_options.common.language'])
                self.assertEqual(len(self.started()), starts, language)
            self.cm.config['misc']['whisper_stream_preview'] = False
            common['language'] = 'en'
            host.on_settings_applied('live', ['model_options.common.language'])
            self.assertEqual(len(self.started()), 3)
        self.assertEqual(models.asset_of(host.local_model.running_model).round, 'r7.1')
        self.assertEqual(self.started(), [(twp.Q8, twp.ADAPTER), (twp.Q8, None), (twp.Q8, twp.ADAPTER)])

    def test_a_recording_never_restarts_the_server_for_the_language(self):
        engine = self.engine()
        self.cm.config['model_options']['common']['language'] = 'en'
        transcription.transcribe_local(twb.SILENCE, engine)
        self.assertEqual(len(self.started()), 1)
        self.assertEqual(self.requests()[-1]['fields']['language'], 'en')


if __name__ == '__main__':
    unittest.main()
