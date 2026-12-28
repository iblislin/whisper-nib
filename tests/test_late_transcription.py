# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A kept recording without a text gets it later (#296): the button 「轉寫」, from its thread to the files. The
engine is a stand-in, all sound and all text is made up.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_late_transcription
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import subprocess
import tempfile
import textwrap
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from test_cut_off_dictation import PROBE, REPO, rows_of  # noqa: E402
from test_kept_recordings import AUDIO, ORIGINAL, WAIT, Folder  # noqa: E402
import whole_lines  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whispernib import (api_watch, audio_clip, engine_gate, late_transcription, line_files, main,  # noqa: E402
                           record_delete, result_thread, unfinished, update_blockers)
from whispernib import transcription as tr  # noqa: E402
from whispernib.late_transcription import DONE, FAILED, GONE, LEFT, SILENT  # noqa: E402

SESSION = '20261225-101112-000'


def segment(number):
    return tr.SessionSegment(SESSION, number)


class Late(Folder):
    def setUp(self):
        super().setUp()
        for target, name, value in ((unfinished, 'listener', None), (unfinished, 'program_ends', False),
                                    (engine_gate, 'GATE', engine_gate.EngineGate())):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.said = 'the text '
        self.asked, self.begun, self.gate = [], threading.Event(), threading.Event()
        self.gate.set()
        patcher = mock.patch.object(tr, 'transcribe_local', self.engine)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.answers = []
        self.waits = False
        self.late = late_transcription.LateTranscriber(
            lambda: 'the engine', lambda: self.unavailable(), lambda *answer: self.answers.append(answer))
        self.addCleanup(lambda: self.late.end(WAIT))
        self.addCleanup(self.gate.set)

    def engine(self, audio, model=None, context=None):
        self.asked.append((len(audio), model))
        self.begun.set()
        self.assertTrue(self.gate.wait(WAIT))
        if isinstance(self.said, Exception):
            raise self.said
        return self.said

    def unavailable(self):
        if isinstance(self.waits, Exception):
            raise self.waits
        return self.waits

    def dictate(self, text='text', session=None, context=None):
        """A dictation; its name. `text` None: its recognition fails."""
        kept, self.said = self.said, RuntimeError('no engine') if text is None else text
        try:
            tr.transcribe(AUDIO, session=session, context=context)
        except RuntimeError:
            pass
        finally:
            self.said = kept
        self.assertTrue(tr.finish_recordings(WAIT))
        self.asked.clear(), self.begun.clear()
        return self.clips()[-1]

    def answer(self):
        assert_within(self, lambda: APP.processEvents() or self.answers, 'the answer')
        return self.answers.pop()

    def transcribe(self, wav):
        self.assertTrue(self.late.start(wav))
        return self.answer()

    def begin(self, wav):
        """Start, and stop in the engine's work."""
        self.gate.clear(), self.begun.clear()
        self.assertTrue(self.late.start(wav))
        self.assertTrue(self.begun.wait(WAIT))


class TheText(Late):
    def test_it_gets_the_place_of_its_time(self):
        before, wav, after = self.dictate('one '), self.dictate(None), self.dictate('three ')
        self.assertEqual(self.transcribe(wav), (wav, DONE))
        self.assertEqual([(row[0], row[2]) for row in self.rows()],
                         [(before, 'one '), (wav, 'the text '), (after, 'three ')])
        self.assertEqual((unfinished.signs(self.dir), self.clips()), ([], [before, wav, after]))
        self.assertEqual(self.asked, [(len(AUDIO), 'the engine')])
        self.assertEqual(sorted(n for n in os.listdir(self.dir) if not audio_clip.is_clip_name(n)), ['index.tsv'])

    def test_the_newest_the_only_one_and_one_older_than_all(self):
        wav = self.dictate(None)
        self.assertEqual(self.transcribe(wav), (wav, DONE))         # there was no index.tsv
        newest = self.dictate(None)
        self.transcribe(newest)
        os.rename(self.path(wav), self.path('20200101-000000-000.wav'))
        with open(unfinished.path(self.dir, '20200101-000000-000.wav'), 'w', encoding='utf-8') as f:
            f.write('{}')
        self.transcribe('20200101-000000-000.wav')
        self.assertEqual([row[0] for row in self.rows()], ['20200101-000000-000.wav', wav, newest])

    def test_names_that_are_no_times_do_not_move_it(self):
        wav = self.dictate(None)
        with open(self.path('index.tsv'), 'w', encoding='utf-8') as f:
            f.write('zzz.wav\t1.00\tof the user\n20200101-000000-000.wav\t1.00\told\nnot a line\n')
        self.transcribe(wav)
        self.assertEqual([row[0] for row in self.rows()], ['zzz.wav', '20200101-000000-000.wav', 'not a line', wav])

    def test_a_flac_of_the_microphone(self):
        self.said = RuntimeError('no engine')
        with self.assertRaises(RuntimeError):
            tr.transcribe(AUDIO, original=ORIGINAL)
        self.assertTrue(tr.finish_recordings(WAIT))
        self.said, wav = 'text', self.clips()[0]
        self.asked.clear()
        self.assertTrue(wav.endswith('.flac'))
        self.assertEqual(self.transcribe(wav), (wav, DONE))
        self.assertEqual(self.asked[0][0], 1600)        # 4800 at 48 kHz

    def test_no_speech(self):
        for said in ('', '。'):
            wav, self.said = self.dictate(None), said
            self.assertEqual(self.transcribe(wav), (wav, SILENT))
            self.assertEqual((self.rows()[-1][0], self.rows()[-1][2].strip()), (wav, ''))
        self.assertEqual(unfinished.signs(self.dir), [])

    def test_the_options_of_the_decode_are_noted(self):
        def engine(*_args, **_kwargs):
            tr.decode_log.note_decode(backend='stand-in')
            return 'text'
        wav = self.dictate(None)
        with mock.patch.object(tr, 'transcribe_local', engine):
            self.transcribe(wav)
        with open(self.path('decode.jsonl'), encoding='utf-8') as f:
            [row] = [json.loads(line) for line in f]
        self.assertEqual((row['wav'], row['backend']), (wav, 'stand-in'))

    def test_the_limit_of_kept_recordings_set_to_none(self):
        """The setting says what is written from now on. The text goes to what is there already."""
        wav = self.dictate(None)
        self.misc['save_recordings'] = 0
        self.assertEqual(self.transcribe(wav), (wav, DONE))
        self.assertEqual((self.clips(), [row[0] for row in self.rows()]), ([wav], [wav]))


class Segments(Late):
    """Of a continuous recording."""

    def session_rows(self):
        return [(int(row[2]), row[3]) for row in self.rows('sessions.tsv')]

    def recorded(self):
        """Three segments, the second fails; the third has the first one's text as its context."""
        wavs = [self.dictate('first', segment(1)), self.dictate(None, segment(2), 'first'),
                self.dictate('third', segment(3), 'first')]
        self.transcribe(wavs[1])
        return wavs

    def test_the_line_of_the_session(self):
        wavs = self.recorded()
        self.assertEqual([row[0] for row in self.rows()], wavs)
        # the late one last: its text was no context of the third
        self.assertEqual(self.session_rows(), [(1, ''), (3, 'first'), (2, '')])
        from whispernib.ui import correction_panel as cpn
        self.assertEqual([wav for wav, _text in cpn.read_session(SESSION).segments], wavs)
        self.assertFalse(cpn.read_session(SESSION).missing)

    def test_lines_of_another_session_stay_together(self):
        self.recorded()
        with open(self.path('sessions.tsv'), 'a', encoding='utf-8') as f:
            f.write('29990101-000000-000.wav\t29990101-000000-000\t1\t\n')
        wav = self.dictate(None, segment(4))
        self.transcribe(wav)
        self.assertEqual([int(row[2]) for row in self.rows('sessions.tsv')], [1, 3, 2, 4, 1])

    def test_a_deleted_text_does_not_stay_as_a_context_behind_a_late_one(self):
        """#354: the late second text seems to stand between the first and the third."""
        wavs = self.recorded()
        record_delete.delete_record(self.dir, wavs[0])
        self.assertEqual(self.session_rows(), [(3, ''), (2, '')])

    def test_control_a_text_between_them_keeps_the_context(self):
        wavs = [self.dictate('first', segment(1)), self.dictate('second', segment(2), 'first'),
                self.dictate('third', segment(3), 'second')]
        record_delete.delete_record(self.dir, wavs[0])
        self.assertEqual(self.session_rows(), [(2, ''), (3, 'second')])

    def test_what_waits_for_the_engine_at_the_end_of_the_program_is_kept(self):
        """The real recorder: three segments are cut while the first is being transcribed."""
        self.gate.clear()
        recorder = result_thread.ContinuousRecorder('the engine')
        recorder.sample_rate, recorder.session_id = 16000, SESSION
        worker = threading.Thread(target=recorder._transcribe_jobs, args=(True,), daemon=True)
        worker.start()
        self.addCleanup(worker.join, WAIT)
        for _ in range(3):
            recorder._queue_segment(np_ones(), 100, ORIGINAL)
        self.assertTrue(self.begun.wait(WAIT))
        self.assertTrue(tr.finish_recordings(WAIT))
        recorder.cancel()                       # Exit
        places = [unfinished.read(self.dir, wav) for wav in unfinished.signs(self.dir)]
        self.assertEqual(places, [{'session': SESSION, 'number': n} for n in (1, 2, 3)])
        self.assertEqual(len(self.clips()), 3)
        self.gate.set()
        recorder._jobs.put(None)
        worker.join(WAIT)
        self.assertTrue(tr.finish_recordings(WAIT))
        # only the one that was being transcribed got its text
        self.assertEqual([len(self.rows()), len(unfinished.signs(self.dir))], [1, 2])

    def test_each_segment_is_kept_once(self):
        recorder = result_thread.ContinuousRecorder('the engine')
        recorder.sample_rate, recorder.session_id = 16000, SESSION
        for _ in range(3):
            recorder._queue_segment(np_ones(), 100, ORIGINAL)
        recorder._jobs.put(None)
        recorder._transcribe_jobs(False)
        self.assertTrue(tr.finish_recordings(WAIT))
        self.assertEqual((len(self.clips()), len(self.rows()), unfinished.signs(self.dir), recorder._kept),
                         (3, 3, [], {}))

    def test_nothing_is_written_with_none_kept(self):
        for keep, wanted in ((0, 0), (5, 3)):       # 5: the control
            self.misc['save_recordings'] = keep
            recorder = result_thread.ContinuousRecorder('the engine')
            recorder.sample_rate, recorder.session_id = 16000, SESSION
            for _ in range(3):
                recorder._queue_segment(np_ones(), 100, ORIGINAL)
            self.assertTrue(tr.finish_recordings(WAIT))
            self.assertEqual((len(self.clips()), len(os.listdir(self.dir))), (wanted, 2 * wanted))


def np_ones():
    import numpy as np
    return np.ones(16000, dtype=np.int16)


class WhileItWorks(Late):
    def test_one_at_a_time(self):
        first, second = self.dictate(None), self.dictate(None)
        self.begin(first)
        self.assertFalse(self.late.start(first))
        self.assertFalse(self.late.start(second))
        self.gate.set()
        self.assertEqual(self.answer(), (first, DONE))
        self.late._thread.join(WAIT)
        self.assertEqual((len(self.asked), len(self.rows())), (1, 1))
        self.assertEqual(self.transcribe(second), (second, DONE))

    def test_the_next_one_need_not_wait_for_the_end_of_the_thread(self):
        """The answer is there, so the window offers the next one; the thread that gave it still ends."""
        first, second = self.dictate(None), self.dictate(None)
        held, go_on = threading.Event(), threading.Event()
        deliver = late_transcription.WorkerRelay.deliver

        def held_up(relay, value):
            deliver(relay, value)
            if value[0] == first:
                held.set()
                go_on.wait(WAIT)
        self.addCleanup(go_on.set)
        with mock.patch.object(late_transcription.WorkerRelay, 'deliver', held_up):
            self.assertEqual(self.transcribe(first), (first, DONE))
            self.assertTrue(held.wait(WAIT))
            before = self.late._thread
            self.assertTrue(before.is_alive())          # the control: it has not ended
            self.assertFalse(self.late.running())
            self.assertFalse(self.late.end(0))          # the end of the program does wait for it
            self.late._turns.ends.clear()
            self.assertEqual(self.transcribe(second), (second, DONE))
            go_on.set()
            before.join(WAIT)
            self.assertFalse(before.is_alive())
        self.assertEqual((len(self.asked), len(self.rows())), (2, 2))

    def test_asked_again_after_the_text_is_there(self):
        wav = self.dictate(None)
        self.transcribe(wav)
        self.late._thread.join(WAIT)
        self.assertEqual(self.transcribe(wav), (wav, GONE))
        self.assertEqual((len(self.asked), len(self.rows())), (1, 1))

    def test_a_deletion_wins(self):
        for session in (None, segment(1)):
            wav = self.dictate(None, session)
            self.begin(wav)
            record_delete.delete_record(self.dir, wav)
            self.gate.set()
            self.assertEqual(self.answer(), (wav, GONE))
            self.late._thread.join(WAIT)
            left = [name for name in os.listdir(self.dir) if wav in name]
            self.assertEqual((left, [row for row in self.rows() + self.rows('sessions.tsv')]), ([], []))

    def test_also_one_that_could_not_be_finished(self):
        wav = self.dictate(None)
        self.dictate('another')
        self.begin(wav)
        with mock.patch.object(record_delete, '_remove_file', side_effect=PermissionError(13, 'in use')), \
                self.assertRaises(PermissionError):
            record_delete.delete_record(self.dir, wav)
        self.gate.set()
        self.assertEqual(self.answer(), (wav, LEFT))
        self.assertNotIn(wav, [row[0] for row in self.rows()])
        self.late._thread.join(WAIT)
        self.assertEqual(record_delete.finish_open_deletions(self.dir), 1)
        self.assertEqual([name for name in os.listdir(self.dir) if wav in name], [])

    def test_a_deletion_between_the_look_and_the_line(self):
        """At every moment: the thread that deletes gets the lock at another one each time."""
        for pause in (0, 0.0005, 0.001, 0.002, 0.004):
            wav = self.dictate(None)
            self.begin(wav)
            deleter = threading.Thread(target=lambda: (time.sleep(pause), record_delete.delete_record(self.dir, wav)))
            self.gate.set()
            deleter.start()
            deleter.join(WAIT)
            self.answer()
            self.late._thread.join(WAIT)
            self.assertEqual([name for name in os.listdir(self.dir) if wav in name], [])
            self.assertNotIn(wav, [row[0] for row in self.rows()])

    def refuse(self, times):
        """Windows, where another program has index.tsv open: it cannot be replaced, `times` times."""
        real, self.refused = os.replace, 0

        def replace(source, target):
            if os.path.basename(target) == 'index.tsv' and self.refused < times:
                self.refused += 1
                raise PermissionError(13, 'Access is denied', target)
            return real(source, target)
        for target, name, value in ((os, 'replace', replace), (line_files, 'LOCKS', False)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_another_program_has_the_list_open_for_a_moment(self):
        # #448: a virus scanner, for example. The recognition was done, and its text was lost
        self.dictate('one ')
        wav = self.dictate(None)
        self.refuse(2)
        self.assertEqual(self.transcribe(wav), (wav, DONE))
        self.assertEqual([row[2] for row in self.rows()], ['one ', 'the text '])
        self.assertEqual((self.refused, unfinished.signs(self.dir)), (2, []))

    def test_and_when_it_stays_open_the_user_is_told(self):
        self.dictate('one ')
        wav = self.dictate(None)
        self.refuse(10 ** 6)
        with mock.patch.object(late_transcription.error_log, 'report') as report:
            self.assertEqual(self.transcribe(wav), (wav, FAILED))
        self.assertIsInstance(report.call_args.args[0], PermissionError)
        self.assertEqual([row[2] for row in self.rows()], ['one '])
        self.assertTrue(unfinished.has(self.dir, wav), 'the button is still there')
        self.assertIn(wav, self.clips())
        self.assertEqual([name for name in os.listdir(self.dir) if name.endswith(record_delete.TMP_SUFFIX)], [])

    def test_nobody_waits_long_for_the_lock_meanwhile(self):
        # The labels' writer takes WRITE_LOCK, and a deletion waits for that one on the GUI thread, 5 s at most.
        # A segment's text goes into two files, one after the other.
        self.assertLess(2 * sum(record_delete.REPLACE_WAITS_S), 1)
        # a deletion holds it for many files, so it does not wait at all: the next start finishes it
        wav = self.dictate('one ')
        self.refuse(10 ** 6)
        with mock.patch.object(record_delete.time, 'sleep') as sleep, self.assertRaises(PermissionError):
            record_delete.delete_record(self.dir, wav)
        sleep.assert_not_called()
        self.assertEqual(self.refused, 1)

    def test_the_engine_fails(self):
        wav, self.said = self.dictate(None, segment(2)), RuntimeError('out of memory')
        with open(unfinished.path(self.dir, wav), 'w', encoding='utf-8') as f:
            json.dump({'session': SESSION, 'number': 2}, f)         # as one that was cut off
        told = []
        with mock.patch.object(late_transcription.error_log, 'report') as report, \
                mock.patch.object(unfinished, 'listener', lambda _folder, name, place: told.append((name, place))):
            self.assertEqual(self.transcribe(wav), (wav, FAILED))
        self.assertEqual(report.call_args.kwargs, {'stage': 'transcribe'})
        place = {'session': SESSION, 'number': 2, 'failed': True}
        self.assertEqual((told, unfinished.read(self.dir, wav)), ([(wav, place)], place))
        self.assertEqual((self.rows(), self.clips()), ([], [wav]))
        self.late._thread.join(WAIT)
        self.said = 'at last'
        self.assertEqual(self.transcribe(wav), (wav, DONE))

    def test_a_sound_that_cannot_be_read(self):
        wav = self.dictate(None)
        with open(self.path(wav), 'wb') as f:
            f.write(b'no sound')
        with mock.patch.object(late_transcription.error_log, 'report') as report:
            self.assertEqual(self.transcribe(wav), (wav, FAILED))
        self.assertEqual((report.call_count, self.asked), (1, []))


class TheEngine(Late):
    """The settings change, and the engine is rebuilt: main.py's side of it."""

    def host(self, **more):
        host = SimpleNamespace(local_model='the engine', result_thread=None, _engine_error=None, _engine_loading=False,
                               _backend_reloading=False, _backend_reload_pending=False)
        host.__dict__.update(more)
        self.late._engine, self.late._turns.unavailable = lambda: host.local_model, lambda: main._late_waits(host)
        return host

    def test_it_is_rebuilt_while_this_waits(self):
        wav, host = self.dictate(None), self.host(local_model=None, _backend_reloading=True)
        self.assertTrue(self.late.start(wav))
        time.sleep(2 * tr.ENGINE_POLL_S)
        self.assertEqual((self.asked, self.answers), ([], []))
        host.local_model = 'the new engine'
        host._backend_reloading = False
        self.assertEqual(self.answer(), (wav, DONE))
        self.assertEqual([model for _length, model in self.asked], ['the new engine'])

    def test_it_is_not_closed_under_it(self):
        """main._build_engine closes the old engine behind the gate."""
        wav, order = self.dictate(None), []
        self.begin(wav)
        old = SimpleNamespace(close=lambda: order.append(('closed', len(self.rows()))))
        with mock.patch.object(main, 'create_local_model', lambda: 'new'), \
                mock.patch.object(main, '_warm_opencc_in_background'):
            rebuild = threading.Thread(target=main.WhisperWriterApp._build_engine, args=(None, old))
            rebuild.start()
            assert_within(self, lambda: engine_gate.GATE.state()['waiting_dictation'], 'the rebuild waits')
            self.assertEqual(order, [])
            self.gate.set()
            rebuild.join(WAIT)
        self.assertEqual(len(order), 1)
        self.assertEqual(self.answer(), (wav, DONE))

    def test_the_server_is_chosen_meanwhile(self):
        wav, host = self.dictate(None), self.host(_backend_reloading=True)
        self.assertTrue(self.late.start(wav))
        with mock.patch.object(tr, 'transcribe_api', lambda audio: 'from the server'), \
                mock.patch.dict(tr.ConfigManager._instance.config['model_options'], use_api=True):
            host.local_model, host._backend_reloading = None, False
            self.assertEqual(self.answer(), (wav, DONE))
        self.assertEqual(self.rows()[0][2].strip(), 'from the server')

    def test_there_is_none(self):
        for more in ({'_engine_error': RuntimeError('no such file')}, {'local_model': None}):
            wav = self.dictate(None)
            self.host(**more)
            with mock.patch.object(late_transcription.error_log, 'report') as report:
                self.assertEqual(self.transcribe(wav), (wav, FAILED))
            self.assertEqual((report.call_count, self.asked), (1, []))
            self.late._thread.join(WAIT)

    def test_why_the_button_waits(self):
        with mock.patch.object(main.models, 'model_missing', return_value=True), \
                mock.patch.object(main.models, 'no_model_notice', return_value='no model'):
            for more, wanted in (({}, ''), ({'_engine_loading': True}, main.ENGINE_LOADING),
                                 ({'_backend_reloading': True}, main.ENGINE_RELOADING),
                                 ({'_engine_error': 'x'}, main.ENGINE_FAILED.format(error='x')),
                                 ({'local_model': None}, 'no model')):
                self.assertEqual(main._why_no_engine(self.host(**more)), wanted)


class TheDictationGoesFirst(Late):
    def test_nothing_begins_while_the_user_dictates(self):
        wav = self.dictate(None)
        running = SimpleNamespace(isRunning=lambda: self.talks)
        host = SimpleNamespace(local_model='the engine', result_thread=running, _engine_error=None)
        self.talks, self.late._turns.unavailable = True, lambda: main._late_waits(host)
        self.assertTrue(self.late.start(wav))
        time.sleep(2 * tr.ENGINE_POLL_S)
        self.assertEqual(self.asked, [])
        self.talks = False
        self.assertEqual(self.answer(), (wav, DONE))

    def test_one_that_comes_meanwhile_waits_only_for_the_one_at_work(self):
        first, second = self.dictate(None), self.dictate(None)
        self.begin(first)
        order = []
        dictation = threading.Thread(target=lambda: (tr.transcribe(AUDIO), order.append('dictated')))
        dictation.start()
        assert_within(self, lambda: engine_gate.GATE.state()['waiting_dictation'], 'the dictation waits')
        self.gate.set()
        dictation.join(WAIT)
        self.answer()
        self.late._thread.join(WAIT)
        self.assertEqual(self.transcribe(second), (second, DONE))
        self.assertTrue(tr.finish_recordings(WAIT))
        self.assertEqual(order, ['dictated'])
        self.assertEqual([row[0] for row in self.rows()], self.clips())     # each at its place


class ASlowServer(Late):
    """One that is alive is waited for up to 5 minutes (#357), and the thread holds the gate all that time."""

    def setUp(self):
        super().setUp()
        self.watches, self.free = [], threading.Event()
        self.addCleanup(self.free.set)

    def engine(self, audio, model=None, context=None):
        watch = api_watch.Watch('http://server/v1', 1)
        self.watches.append(watch)

        def call():
            self.begun.set()
            self.assertTrue(self.free.wait(WAIT))
            return 'the text '
        return watch.run(call)

    def dictate(self, text='text', session=None, context=None):
        with mock.patch.object(tr, 'transcribe_local', side_effect=RuntimeError('no server')):
            return super().dictate(text, session, context)

    def begin(self, wav):
        self.assertTrue(self.late.start(wav))
        self.assertTrue(self.begun.wait(WAIT))

    def past_the_limit(self):
        watch = self.watches[-1]
        with watch._changed:
            watch._long = True
            watch._changed.notify_all()
        assert_within(self, lambda: watch._told, 'the wait is known to be a long one')

    def let_in(self):
        """A dictation gets to the gate, and out of it."""
        entered = threading.Event()

        def dictation():
            with engine_gate.GATE.dictation():
                entered.set()
        thread = threading.Thread(target=dictation)
        thread.start()
        self.addCleanup(thread.join, WAIT)
        self.addCleanup(self.free.set)
        return entered

    def ends_well(self, wav):
        self.waits = False
        self.free.set()
        self.assertEqual(self.answer(), (wav, DONE))
        self.assertEqual(len(self.watches), 2, 'sent again')
        self.assertEqual(self.rows()[0][2].strip(), 'the text')

    def test_it_makes_way_for_a_dictation(self):
        wav = self.dictate(None)
        self.begin(wav)
        self.past_the_limit()
        entered = self.let_in()
        self.assertFalse(entered.wait(0.3), 'the control: the gate is held')
        self.waits = True               # main._late_waits: the recorder runs
        self.late.make_way()
        self.assertTrue(entered.wait(WAIT))
        self.assertEqual((self.answers, unfinished.read(self.dir, wav).get('failed')), ([], True), 'as it was before')
        self.ends_well(wav)

    def test_also_when_the_wait_gets_long_while_the_user_dictates(self):
        wav = self.dictate(None)
        self.begin(wav)
        self.late.make_way()
        entered, self.waits = self.let_in(), True
        self.assertFalse(entered.wait(0.3), 'before the usual limit it stays')
        self.assertEqual(len(self.watches), 1)
        self.past_the_limit()
        self.assertTrue(entered.wait(WAIT))
        self.ends_well(wav)

    def test_the_end_of_the_program_ends_the_request(self):
        wav = self.dictate(None)
        with open(unfinished.path(self.dir, wav), 'w', encoding='utf-8') as f:
            f.write('{}')                       # cut off, not failed
        self.begin(wav)
        self.assertTrue(self.late.end(WAIT))
        self.assertIsNotNone(self.watches[0]._gave_up)
        APP.processEvents()
        self.assertEqual((self.answers, unfinished.look(self.dir), unfinished.read(self.dir, wav)), ([], {}, {}))
        self.assertTrue(unfinished.has(self.dir, wav))

    def test_a_dictation_that_the_user_gave_up_is_listed_with_its_button(self):
        told = []
        with mock.patch.object(unfinished, 'listener', lambda _folder, wav, place: told.append((wav, place))), \
                mock.patch.object(tr, 'transcribe_local', side_effect=api_watch.WaitEnded('given up')):
            with self.assertRaises(api_watch.WaitEnded):
                tr.transcribe(AUDIO)
            self.assertTrue(tr.finish_recordings(WAIT))
        self.assertEqual(told, [(self.clips()[-1], {'failed': True})])

    def test_the_end_of_the_program_is_no_failure_of_a_dictation(self):
        """#357: the end cancels the wait for the server, so the dictation raises before anything is torn down."""
        seen = []
        recorder = SimpleNamespace(isRunning=lambda: True, wait=lambda _ms: True,
                                   cancel=lambda: seen.append(unfinished.program_ends))
        host = SimpleNamespace(app=SimpleNamespace(exec=lambda: 0), result_thread=recorder)
        with mock.patch.object(unfinished, 'listener', lambda *_: None), \
                mock.patch.object(main.signal_wakeup, 'install'), mock.patch.object(main, '_end_paste'), \
                mock.patch.object(main.sigterm, 'received', return_value=False), self.assertRaises(SystemExit):
            main.WhisperWriterApp.run(host)
        self.assertEqual(seen, [True])


class OthersWriteToo(Late):
    """The line gets into the middle of a file that others append to."""

    def test_another_process(self):
        wavs = [self.dictate(None) for _ in range(12)]
        code = textwrap.dedent('''
            import sys
            sys.path.insert(0, sys.argv[1])
            from whispernib import line_files
            print('begins', flush=True)
            for n in range(1500):
                line_files.append(sys.argv[2], f'2999{n:04d}-000000-000.wav\\t1.00\\tof the other\\n')
        ''')
        other = subprocess.Popen([sys.executable, '-c', code, os.path.join(REPO, 'src'), self.path('index.tsv')],
                                 stdout=subprocess.PIPE, text=True)
        self.addCleanup(other.stdout.close)
        self.assertEqual(other.stdout.readline(), 'begins\n')
        for wav in wavs:
            self.assertEqual(self.transcribe(wav), (wav, DONE))
            self.late._thread.join(WAIT)
        self.assertEqual(other.wait(WAIT), 0)
        names = [row[0] for row in self.rows()]
        self.assertEqual(sorted(names), wavs + [f'2999{n:04d}-000000-000.wav' for n in range(1500)])
        self.assertTrue(line_files.LOCKS or sys.platform == 'win32')

    def test_dictations_that_end_in_the_same_moment(self):
        wavs = [self.dictate(None) for _ in range(12)]
        self.misc['save_recordings'] = -1       # no limit: the others dictate as long as it takes, on a slow machine 582
        stop = threading.Event()

        def dictate():
            while not stop.is_set():
                tr.transcribe(AUDIO)
        threads = [threading.Thread(target=dictate) for _ in range(3)]
        for thread in threads:
            thread.start()
        try:
            for wav in wavs:
                self.assertEqual(self.transcribe(wav), (wav, DONE))
                self.late._thread.join(WAIT)
        finally:
            stop.set()
            for thread in threads:
                thread.join(WAIT)
        self.assertTrue(tr.finish_recordings(WAIT))
        names = [row[0] for row in self.rows()]
        self.assertEqual(names[:12], wavs)
        self.assertEqual(sorted(names), self.clips())
        self.assertGreater(len(names), 20, 'the control: others did write')

    @unittest.skipUnless(hasattr(os, 'fork'), 'the probe forks')
    def test_a_kill_at_each_step(self):
        """No half: at the next start the recording waits still, or it has its text; and then the same run
        again gives the whole."""
        with tempfile.TemporaryDirectory() as results:
            done = subprocess.run([sys.executable, PROBE, results, 'late'], capture_output=True, text=True, timeout=200)
            self.assertEqual(done.returncode, 0, done.stderr)
            waited = 0
            for step in range(1, int(done.stdout) + 1):
                folder = os.path.join(results, str(step))
                first, wav, last = sorted(n for n in os.listdir(folder) if audio_clip.is_clip_name(n))
                for sign in unfinished.signs(folder):
                    os.utime(unfinished.path(folder, sign), (1, 1))
                waiting = unfinished.look(folder)
                listed = [row[0] for row in rows_of(folder)]
                self.assertEqual(listed, [first, last] if waiting else [first, wav, last], step)
                if waiting:
                    waited += 1
                    self.assertEqual(waiting, {wav: {'session': SESSION, 'number': 3, 'failed': True}})
                    with mock.patch.dict(os.environ, {'WHISPER_RECORDINGS_DIR': folder}):
                        tr.transcribe_waiting(wav, lambda: None, lambda: False, lambda: False)
                self.assertEqual([row[0] for row in rows_of(folder)], [first, wav, last])
                self.assertEqual([row[:3] for row in rows_of(folder, 'sessions.tsv')],
                                 [[first, SESSION, '2'], [wav, SESSION, '3']])
            self.assertGreater(waited, 3)


EXIT = textwrap.dedent('''
    import os, sys, threading, time
    from types import SimpleNamespace
    from unittest import mock
    from PySide6.QtCore import QTimer
    from whispernib import main, transcription as tr, unfinished
    from whispernib.ui.correction_panel import CorrectionState
    folder, way = sys.argv[1:]
    begun = threading.Event()

    def engine(*_args, **_kwargs):          # whisper-server: a request fails when the program closes it
        begun.set()
        if way == 'closed':
            closed.wait(60)
            raise ConnectionError('the server has gone')
        time.sleep(60)
    closed = threading.Event()
    tr.transcribe_local = engine

    class App(main.WhisperWriterApp):
        def initialize_components(self):
            self.input_simulator = None
            self.local_model = mock.Mock(close=closed.set)
            self.key_listener = mock.Mock()
            self.typist = main.OrderedWorker('typing')
        def notify(self, *_args, **_kwargs): pass
        def show_window(self): pass
    main.single_instance.release = lambda: None
    app = App()
    [wav] = unfinished.signs(folder)
    unfinished.listener = lambda *_args: None
    app.settings_window = None

    def begin():
        app.settings_window = SimpleNamespace(correction_state=CorrectionState())
        main._attach_late_transcriber(app)
        app.settings_window.correction_state.update_waiting({wav: {}})
        app.settings_window.correction_state.ask_transcribe(wav)
        app.settings_window = None
        look = QTimer(app)
        look.timeout.connect(lambda: begun.is_set() and (look.stop(), end()))
        look.start(20)

    def end():
        print('ends', time.monotonic(), flush=True)
        app.exit_app()
    QTimer.singleShot(0, begin)
    QTimer.singleShot(30000, lambda: os._exit(9))
    app.run()
''')


class TheProgramEnds(Late):
    def test_exit_does_not_wait_and_the_recording_is_listed_again(self):
        for way in ('works on', 'closed'):
            with self.subTest(way):
                wav = self.dictate(None)
                with open(unfinished.path(self.dir, wav), 'w', encoding='utf-8') as f:
                    f.write('{}')                       # cut off, not failed
                env = dict(os.environ, QT_QPA_PLATFORM='offscreen', PYTHONPATH=os.path.join(REPO, 'src'),
                           PYTHONUNBUFFERED='1', WHISPER_RECORDINGS_DIR=self.dir)
                done = subprocess.run([sys.executable, '-c', whole_lines.SOURCE + EXIT, self.dir, way],
                                      capture_output=True, text=True, timeout=50, env=env)
                over = time.monotonic()
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertNotIn('Traceback', done.stderr)
                began = float(next(line for line in done.stdout.splitlines() if line.startswith('ends')).split()[1])
                self.assertLess(over - began, 15, 'the 60 s of the engine are not waited for')
                # with a thread in the engine the process ends at once: nothing is torn down under it
                self.assertEqual('Exit: a dictation was still' in done.stdout, way == 'works on')
                os.utime(unfinished.path(self.dir, wav), (1, 1))
                self.assertEqual(unfinished.look(self.dir), {wav: {}})
                self.assertEqual(self.rows(), [])
                record_delete.delete_record(self.dir, wav)

    def test_an_update_waits_for_it(self):
        wav = self.dictate(None)
        app = SimpleNamespace(late_transcriber=self.late)
        self.assertNotIn('dictation', update_blockers.find(app))
        self.begin(wav)
        self.assertIn('dictation', update_blockers.find(app))
        self.gate.set()
        self.answer()
        self.late._thread.join(WAIT)
        self.assertNotIn('dictation', update_blockers.find(app))

    def test_one_that_waits_for_its_turn_stops_at_once(self):
        wav, self.waits = self.dictate(None), True
        self.assertTrue(self.late.start(wav))
        self.assertTrue(self.late.end(WAIT))
        self.assertFalse(self.late.start(wav))
        APP.processEvents()
        self.assertEqual((self.answers, self.asked, unfinished.signs(self.dir)), ([], [], [wav]))


if __name__ == '__main__':
    unittest.main()
