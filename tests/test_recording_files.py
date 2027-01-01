# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
transcripts/recording_files (#216): what a recording leaves behind when the program dies, and the
FLAC that replaces its WAV. All sound is synthetic; the long recordings are sparse files.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_recording_files -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import json
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

import numpy as np

from test_transcript_store import REPO, StoreCase, TranscriptCue, store
from wait_support import LIMIT_S, assert_within, wait_out_timers
from whispernib import audio_clip, gui_thread
from whispernib.transcripts import folders
from whispernib.transcripts import recording_files as rf
from whispernib.transcripts import media
from whispernib.transcripts import session_audio as sa
from whispernib.ui import transcript_source as tsource

FIXTURES = os.path.join(REPO, 'tests', 'fixtures')
sys.path.insert(0, FIXTURES)
import recording_kill_probe as kill_probe  # noqa: E402

RATE, CHANNELS = 48000, 2


def noise(frames, seed=1):
    return np.random.default_rng(seed).integers(-3000, 3000, (frames, CHANNELS)).astype('<i2')


SOUND = noise(RATE)             # one second


class RecordingCase(StoreCase):
    def setUp(self):
        super().setUp()
        for patcher in (mock.patch.object(gui_thread, 'strict', True),
                        mock.patch.object(gui_thread, 'violations', [])):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.log = io.StringIO()

    def path(self, tid, name):
        return os.path.join(self.root, tid, name)

    def files(self, tid):
        return sorted(os.listdir(os.path.join(self.root, tid)))

    def writer(self, tid):
        writer = sa.SessionWriter(self.path(tid, 'audio.wav'), RATE, CHANNELS, max_s=3600,
                                  min_free_bytes=0)
        self.addCleanup(writer.close)       # one that "died" is still open until then
        return writer

    def finished(self, status=store.DONE, sound=SOUND):
        """A recording whose sound is a closed WAV."""
        tid = self.store.create_recording('talk', 'model', 'whisper.cpp').id
        writer = self.writer(tid)
        writer.append(sound.tobytes())
        writer.close()
        self.store.set_audio(tid, 'audio.wav', writer.seconds)
        self.store.set_status(tid, status)
        return tid

    def restart(self):
        """What the next start of the program sees; the old store writes no more."""
        self.store = self.make_store()
        with contextlib.redirect_stdout(self.log):
            return rf.recover(self.store)

    def assertSound(self, tid, name, sound=SOUND):
        transcript = self.make_store().load(tid)
        self.assertEqual(transcript.audio, name)
        self.assertEqual(transcript.duration_s, len(sound) / RATE)
        got = audio_clip.read_original(transcript.source_path)
        self.assertEqual(got.rate, RATE)
        np.testing.assert_array_equal(got.samples, sound)


class CrashMoments(RecordingCase):
    """The program stops after one step of a recording; the next start repairs it."""

    def setUp(self):
        super().setUp()
        self.tid = self.store.create_recording('talk', 'model', 'whisper.cpp').id
        self.steps = self.run_steps()

    def run_steps(self):
        """Every step of a recording, one per `next`."""
        writer = self.writer(self.tid)
        yield 'file made'
        self.store.set_audio(self.tid, 'audio.wav', None)
        yield 'named'
        writer.append(SOUND.tobytes()[:-3])         # one byte of the last frame waits in memory
        writer._file.write(b'x')                    # and a write was cut off inside a frame
        yield 'written'
        writer._keep_whole_frames()
        writer.append(SOUND.tobytes()[-3:])
        yield 'all written'
        writer.close()
        yield 'closed'
        self.store.set_audio(self.tid, 'audio.wav', writer.seconds)
        yield 'length set'
        self.store.append_cues(self.tid, [TranscriptCue(0.0, 1.0, 'all of it')], 1.0)
        self.store.set_status(self.tid, store.DONE)
        yield 'done'

    def stop_after(self, name):
        for step in self.steps:
            if step == name:
                return self.restart()
        self.fail(f'no step {name}')

    def test_before_any_sound(self):
        for step in ('file made', 'named'):
            with self.subTest(step=step):
                if step == 'named':
                    self.setUp()
                self.assertEqual(self.stop_after(step), [])
                transcript = self.store.load(self.tid)
                self.assertEqual((transcript.status, transcript.error), (store.FAILED, 'no_audio'))
                self.assertIn('audio.wav', self.files(self.tid))

    def test_in_the_middle_of_a_write(self):
        self.assertEqual(self.stop_after('written'), [self.tid])
        self.assertSound(self.tid, 'audio.wav', SOUND[:-1])

    def test_with_all_sound_and_no_text(self):
        for step in ('all written', 'closed', 'length set'):
            with self.subTest(step=step):
                self.setUp()
                self.assertEqual(self.stop_after(step), [self.tid])
                self.assertSound(self.tid, 'audio.wav')
                self.assertEqual(self.store.load(self.tid).status, store.INTERRUPTED)
                self.assertEqual(rf.unkept(self.store), [], 'the text comes first')
                self.assertEqual(self.restart(), [self.tid], 'the same at every start')

    def test_the_transcript_names_no_sound(self):
        for step in ('all written', 'closed'):
            with self.subTest(step=step):
                self.setUp()
                next(self.steps)
                self.store.set_audio = lambda *_args: None
                self.assertEqual(self.stop_after(step), [self.tid])
                self.assertSound(self.tid, 'audio.wav')

    def test_all_the_text_but_no_status(self):
        for step in self.steps:
            if step == 'length set':
                break
        self.store.append_cues(self.tid, [TranscriptCue(0.0, 0.9, 'all of it')], 1.0)
        self.store.flush()
        self.assertEqual(self.restart(), [])
        self.assertEqual(self.store.load(self.tid).status, store.DONE)
        self.assertEqual(rf.unkept(self.store), [self.tid])

    def convert_until(self, moment):
        """to_flac's steps on the disk, by hand: its own clean-up does not run in a crash."""
        wav, flac = (self.path(self.tid, name) for name in ('audio.wav', 'audio.flac'))
        frames = sa._Frames(wav)
        self.addCleanup(frames.close)
        if moment == 'half a part':
            with open(flac + '.part', 'wb') as f:
                f.write(b'fLaC half')
            return
        sa._encode(frames, flac + '.part', lambda: False)
        if moment == 'whole part':
            return
        os.replace(flac + '.part', flac)
        if moment == 'renamed':
            return
        frames.close()
        os.remove(wav)

    def test_in_the_conversion_of_a_finished_recording(self):
        for moment, name, again in (('half a part', 'audio.wav', True),
                                    ('whole part', 'audio.wav', True),
                                    ('renamed', 'audio.wav', True),
                                    ('wav removed', 'audio.flac', False)):
            with self.subTest(moment=moment):
                self.setUp()
                for _step in self.steps:
                    pass
                self.convert_until(moment)
                self.assertEqual(self.restart(), [])
                self.assertSound(self.tid, name)
                self.assertNotIn('audio.flac.part', self.files(self.tid))
                self.assertEqual(rf.unkept(self.store), [self.tid] if again else [])
                if again:
                    sa.to_flac(self.path(self.tid, 'audio.wav'))
                    self.store.set_audio(self.tid, 'audio.flac', 1.0)
                self.assertEqual(self.files(self.tid), ['audio.flac', 'transcript.json'])
                self.assertSound(self.tid, 'audio.flac')

    def test_an_interrupted_one_with_a_wav_and_what_a_conversion_left(self):
        for moment in ('whole part', 'renamed'):
            with self.subTest(moment=moment):
                self.setUp()
                for step in self.steps:
                    if step == 'length set':
                        break
                self.convert_until(moment)
                self.assertEqual(self.restart(), [self.tid])
                self.assertSound(self.tid, 'audio.wav')
                self.assertNotIn('audio.flac.part', self.files(self.tid))

    def test_an_interrupted_one_with_only_a_flac(self):
        for step in self.steps:
            if step == 'length set':
                break
        self.convert_until('wav removed')
        self.assertEqual(self.restart(), [self.tid])
        self.assertSound(self.tid, 'audio.flac')


class Recover(RecordingCase):
    def interrupted(self, **kwargs):
        return self.finished(status=store.INTERRUPTED, **kwargs)

    def test_a_broken_file_stays_as_it_is_and_the_others_go_on(self):
        first, broken, last = (self.interrupted() for _ in range(3))
        with open(self.path(broken, 'audio.wav'), 'r+b') as f:
            f.write(bytes(44))
        with open(self.path(broken, 'audio.flac.part'), 'wb') as f:
            f.write(b'maybe the only sound')
        before = {}
        for name in ('audio.wav', 'audio.flac.part'):
            with open(self.path(broken, name), 'rb') as f:
                before[name] = f.read()
        self.assertEqual(sorted(self.restart()), sorted([first, last]))
        transcript = self.make_store().load(broken)
        self.assertEqual((transcript.status, transcript.error), (store.FAILED, 'bad_file'))
        for name, data in before.items():
            with open(self.path(broken, name), 'rb') as f:
                self.assertEqual(f.read(), data)
        self.assertIn(f'{broken}: bad_file', self.log.getvalue())
        self.assertNotIn(self.root, self.log.getvalue())

    def test_a_broken_wav_next_to_a_whole_flac(self):
        tid = self.interrupted()
        shutil.copy(self.path(tid, 'audio.wav'), self.path(tid, 'copy.wav'))
        sa.to_flac(self.path(tid, 'copy.wav'))
        os.replace(self.path(tid, 'copy.flac'), self.path(tid, 'audio.flac'))
        with open(self.path(tid, 'audio.wav'), 'r+b') as f:
            f.write(bytes(44))
        self.assertEqual(self.restart(), [tid])
        self.assertSound(tid, 'audio.flac')

    def test_a_refusal_of_the_file_system_is_tried_again_at_the_next_start(self):
        tid = self.interrupted()
        with mock.patch.object(sa, 'repair', side_effect=sa.SessionAudioError('io')):
            self.assertEqual(self.restart(), [])
        transcript = self.make_store().load(tid)
        self.assertEqual((transcript.status, transcript.error), (store.INTERRUPTED, 'io'))
        self.assertEqual(self.restart(), [tid])

    def test_an_unexpected_fault_stops_only_one(self):
        self.interrupted()
        self.interrupted()
        real, calls = sa.repair, []

        def repair(path):
            calls.append(path)
            if len(calls) == 1:
                raise MemoryError
            return real(path)

        with mock.patch.object(sa, 'repair', repair):
            self.assertEqual(len(self.restart()), 1)

    def test_a_complete_text_that_waits_for_its_second_pass_is_not_done(self):
        waits, reviewed = self.interrupted(), self.interrupted()
        for tid in (waits, reviewed):
            self.store.append_cues(tid, [TranscriptCue(0.0, 1.0, 'all of it')], 1.0,
                                   sentence=(0.0, 1.0))
        self.store.review(reviewed, {}, 1.0)
        self.assertEqual(self.restart(), [waits])
        self.assertEqual(self.store.load(waits).status, store.INTERRUPTED)
        self.assertEqual(self.store.load(waits).pending, [[0.0, 1.0, 0, 1]])
        self.assertEqual(self.store.load(reviewed).status, store.DONE)

    def test_no_sound_at_all(self):
        tid = self.interrupted()
        os.remove(self.path(tid, 'audio.wav'))
        self.assertEqual(self.restart(), [])
        self.assertEqual(self.store.load(tid).error, 'no_audio')

    def test_a_recording_that_runs_is_not_touched(self):
        tid = self.store.create_recording('talk', 'model', 'whisper.cpp').id
        self.writer(tid)
        with mock.patch.object(sa, 'repair') as repair:
            self.assertEqual(rf.recover(self.store), [])
        repair.assert_not_called()
        self.assertEqual(self.store.load(tid).status, store.RECORDING)

    def leftovers(self, tid):
        """The other files that can be there when the user deletes the sound."""
        for name in ('audio.flac', 'audio.flac.part', 'other.part'):
            with open(self.path(tid, name), 'wb') as f:
                f.write(b'fLaC')

    def test_a_deletion_that_was_cut_off_is_finished(self):
        class Died(BaseException):
            pass

        real = os.remove
        for step in ('marked', 'one file gone', 'files gone', 'all done'):
            for status in (store.DONE, store.FAILED, store.CANCELLED, store.INTERRUPTED):
                with self.subTest(step=step, status=status):
                    tid = self.finished(status)
                    self.leftovers(tid)
                    room = {'marked': 0, 'one file gone': 1}.get(step, 99)
                    calls = []

                    def remove(path):
                        if len(calls) == room:
                            raise Died
                        calls.append(path)
                        real(path)

                    set_audio = {'side_effect': Died} if step == 'files gone' else {
                        'wraps': self.store.set_audio}
                    with mock.patch.object(os, 'remove', remove), \
                            mock.patch.object(self.store, 'set_audio', **set_audio), \
                            contextlib.suppress(Died):
                        self.store.delete_audio(tid)
                        self.assertEqual(step, 'all done')
                    self.assertEqual(self.restart(), [])
                    self.assertEqual(self.files(tid), ['transcript.json'])
                    self.assertEqual(rf.unkept(self.store), [])
                    transcript = self.make_store().load(tid)
                    self.assertEqual((transcript.status, transcript.audio, transcript.duration_s),
                                     (status, None, 1.0))

    def test_a_deletion_that_fails_again_is_tried_at_the_next_start(self):
        for status in (store.DONE, store.INTERRUPTED):
            with self.subTest(status=status):
                tid = self.finished(status)
                transcript = self.store.load(tid)       # held until it is saved
                transcript.audio_removed = True
                self.store.set_status(tid, status)
                with mock.patch.object(os, 'remove', side_effect=PermissionError(13, 'no')):
                    self.assertEqual(self.restart(), [])
                self.assertEqual(rf.unkept(self.store), [])
                keeper, answers = rf.FlacKeeper(self.store), []
                keeper.kept.connect(lambda *answer: answers.append(answer))
                keeper.keep(tid)
                self.assertEqual(answers, [(tid, False)])
                self.assertIn('audio.wav', self.files(tid))
                self.assertTrue(self.make_store().load(tid).audio_removed)
                self.assertEqual(self.restart(), [])
                self.assertEqual(self.files(tid), ['transcript.json'])

    def test_a_file_without_a_name_and_without_the_mark_is_left_alone(self):
        tid = self.finished()
        self.store.set_audio(tid, None, 1.0)
        self.leftovers(tid)
        before = self.files(tid)
        self.assertEqual(self.restart(), [])
        self.assertEqual(self.files(tid), before)
        self.assertIsNone(self.store.load(tid).audio)
        self.assertEqual(rf.unkept(self.store), [])

    def test_what_is_offered_for_a_conversion(self):
        ids = [self.finished(status) for status in (store.DONE, store.FAILED, store.CANCELLED)]
        for error in ('no_audio', 'bad_file'):
            self.store.set_status(self.finished(), store.DONE)
            self.store.set_status(self.finished(), store.FAILED, error)
        engine = self.finished()
        self.store.set_status(engine, store.FAILED, 'RuntimeError: the engine')
        self.finished(store.INTERRUPTED)
        done = [t.id for t in self.store.list() if t.status == store.DONE]
        self.assertEqual(sorted(rf.unkept(self.store)), sorted({*ids, *done, engine}))

    def test_only_a_wav_that_is_there_is_offered(self):
        tid = self.finished()
        self.assertEqual(rf.unkept(self.store), [tid], 'the control')
        os.rename(self.path(tid, 'audio.wav'), self.path(tid, 'audio.flac'))
        self.assertEqual(self.store.source_state(self.store.load(tid)), 'ok')
        self.assertEqual(rf.unkept(self.store), [])

    def test_file_transcripts_are_left_alone(self):
        tid = self.create().id
        self.store.set_status(tid, store.RUNNING)
        with open(self.path(tid, 'transcript.json'), 'rb') as f:
            before = f.read()
        self.assertEqual(self.restart(), [])
        self.assertEqual(rf.unkept(self.store), [])
        with open(self.path(tid, 'transcript.json'), 'rb') as f:
            self.assertEqual(f.read(), before)

    @unittest.skipUnless(os.path.exists('/proc/self/io'), 'counts the bytes that Linux reads')
    def test_no_recording_is_read_whole(self):
        bytes_4h = 4 * 3600 * RATE * CHANNELS * 2
        ids = []
        for _ in range(50):
            tid = self.store.create_recording('talk', 'model', 'whisper.cpp').id
            self.writer(tid)                            # the header of a running recording
            os.truncate(self.path(tid, 'audio.wav'), 44 + bytes_4h)
            ids.append(tid)

        def read_so_far():
            with open('/proc/self/io', encoding='ascii') as f:
                return int(f.readline().split()[1])     # rchar

        before = read_so_far()
        self.assertEqual(sorted(self.restart()), sorted(ids))
        self.assertLess(read_so_far() - before, 5_000_000)
        self.assertEqual({t.duration_s for t in self.store.list()}, {4 * 3600.0})


class Pause:
    """Stops the worker at one moment of to_flac until `go`."""

    def __init__(self, case, moment):
        self.reached, self._go = threading.Event(), threading.Event()
        case.addCleanup(self.go)
        name, after = {'before the part': ('_check_room', False), 'part written': ('_compare', False),
                       'compared': ('_compare', True), 'renamed': ('_sync_folder', False),
                       'over': ('to_flac', True)}[moment]
        real = getattr(sa, name)

        def paused(*args, **kwargs):
            if not after:
                self._wait()
            result = real(*args, **kwargs)
            if after:
                self._wait()
            return result

        self._patcher = mock.patch.object(sa, name, paused)
        self._patcher.start()

    def _wait(self):
        self.reached.set()
        self._go.wait(LIMIT_S)

    def go(self):
        """Also puts the real function back; may be called twice."""
        self._patcher.stop()
        self._go.set()


MOMENTS = ('before the part', 'part written', 'compared', 'renamed', 'over')


class KeeperCase(RecordingCase):
    def setUp(self):
        super().setUp()
        self.new_keeper()

    def new_keeper(self):
        self.keeper = keeper = rf.FlacKeeper(self.store)
        self.answers = []
        keeper.kept.connect(lambda tid, flac: self.answers.append((tid, flac)))
        self.addCleanup(keeper.stop)

    def keep(self, *ids):
        for tid in ids:
            self.keeper.keep(tid)

    def wait(self):
        assert_within(self, lambda: not self.keeper.busy(), 'the keeper to be done')

    def pause(self, moment):
        return Pause(self, moment)

    def reach(self, pause):
        self.assertTrue(pause.reached.wait(LIMIT_S))


class Keeper(KeeperCase):
    def test_the_wav_becomes_a_flac(self):
        lowered = []
        with mock.patch.object(rf.priority, 'lower_current_thread',
                               lambda: lowered.append(threading.current_thread().name)):
            tid = self.finished()
            self.keep(tid)
            self.assertTrue(self.keeper.busy())
            self.wait()
        self.assertEqual(self.answers, [(tid, True)])
        self.assertSound(tid, 'audio.flac')
        self.assertEqual(self.files(tid), ['audio.flac', 'transcript.json'])
        self.assertEqual(lowered, ['flac-keeper'])
        self.assertEqual(gui_thread.violations, [])

    def test_one_at_a_time_and_once_each(self):
        ids = [self.finished() for _ in range(3)]
        running, most = [], []
        real = sa.to_flac

        def to_flac(path, **kwargs):
            running.append(path)
            most.append(len(running))
            try:
                return real(path, **kwargs)
            finally:
                running.pop()

        with mock.patch.object(sa, 'to_flac', to_flac):
            self.keep(*ids, *ids)
            self.wait()
        self.assertEqual(self.answers, [(tid, True) for tid in ids])
        self.assertEqual(most, [1, 1, 1])
        self.keep(ids[0])
        self.assertEqual(self.answers[3:], [(ids[0], True)], 'it is one already')

    def test_what_is_refused(self):
        file_transcript = self.create().id
        self.store.set_status(file_transcript, store.DONE)
        removed = self.finished()
        self.store.delete_audio(removed)
        ids = [file_transcript, removed, 'abc-1']
        ids += [self.finished(status) for status in (store.RECORDING, store.QUEUED, store.RUNNING,
                                                     store.INTERRUPTED)]
        with mock.patch.object(sa, 'to_flac') as to_flac:
            self.keep(*ids)
        to_flac.assert_not_called()
        self.assertEqual(self.answers, [(tid, False) for tid in ids])
        self.assertTrue(os.path.exists(self.source))

    def test_a_player_holds_the_wav_open_on_windows(self):
        held, free = self.finished(), self.finished()
        wav, real = self.path(held, 'audio.wav'), os.remove
        calls = []

        def remove(path, *args, **kwargs):
            if path == wav:
                calls.append(path)
                raise PermissionError(13, 'Permission denied', path)
            return real(path, *args, **kwargs)

        with mock.patch.object(os, 'remove', remove), contextlib.redirect_stdout(self.log):
            self.keep(held, free)
            self.wait()
        self.assertEqual(self.answers, [(held, False), (free, True)])
        self.assertEqual(len(calls), 1, 'not in a loop')
        self.assertSound(held, 'audio.wav')
        self.assertEqual(self.files(held), ['audio.wav', 'transcript.json'])
        self.assertEqual(self.log.getvalue(), f'transcripts: flac {held}: in_use\n')
        # what 0.6.0-rc.1 left behind is the same: the next start tries again, and then it is a FLAC
        self.assertEqual(self.restart(), [])
        self.assertEqual(rf.unkept(self.store), [held])
        self.new_keeper()
        self.keep(*rf.unkept(self.store))
        self.wait()
        self.assertEqual(self.answers, [(held, True)])
        self.assertSound(held, 'audio.flac')
        self.assertEqual(self.files(held), ['audio.flac', 'transcript.json'])

    def test_a_fault_in_the_worker_is_an_answer(self):
        tid = self.finished()
        with mock.patch.object(sa, 'to_flac', side_effect=MemoryError), \
                contextlib.redirect_stdout(self.log):
            self.keep(tid)
            self.wait()
        self.assertEqual(self.answers, [(tid, False)])

    @unittest.skipIf(os.name == 'nt', 'Windows removes no open file: see release()')
    def test_a_transcript_deleted_at_any_moment_stays_deleted(self):
        for moment in MOMENTS:
            with self.subTest(moment=moment):
                self.new_keeper()
                tid, pause = self.finished(), self.pause(moment)
                self.keep(tid)
                self.reach(pause)
                self.assertEqual(self.store.delete([tid]), [])
                with contextlib.redirect_stdout(self.log):
                    pause.go()
                    self.wait()
                self.assertEqual(self.answers, [(tid, False)])
                self.assertNotIn(tid, os.listdir(self.root))

    def test_a_folder_that_went_away_holds_up_no_other_recording(self):          # #571
        for cached in (True, False):
            with self.subTest(cached=cached):
                gone, waits = self.finished(), self.finished()
                if not cached:              # as after a start: only its head was read
                    self.restart()
                self.new_keeper()
                pause = self.pause('over')
                self.keep(gone, waits)
                self.reach(pause)
                shutil.rmtree(os.path.join(self.root, gone))        # from outside: nobody tells the store
                with contextlib.redirect_stdout(self.log):
                    pause.go()
                    self.wait()
                self.assertEqual(self.answers, [(gone, False), (waits, True)])
                self.assertSound(waits, 'audio.flac')
                self.assertNotIn(self.root, self.log.getvalue())

    @unittest.skipIf(os.name == 'nt', 'Windows removes no open file: see release()')
    def test_sound_deleted_at_any_moment_stays_deleted(self):
        for moment in MOMENTS:
            with self.subTest(moment=moment):
                self.new_keeper()
                tid, pause = self.finished(), self.pause(moment)
                self.keep(tid)
                self.reach(pause)
                self.assertTrue(self.store.delete_audio(tid))
                with contextlib.redirect_stdout(self.log):
                    pause.go()
                    self.wait()
                self.assertEqual(self.answers, [(tid, False)])
                self.assertEqual(self.files(tid), ['transcript.json'])
                self.assertIsNone(self.make_store().load(tid).audio)

    @unittest.skipIf(os.name == 'nt', 'Windows removes no open file: see release()')
    def test_the_flac_appears_while_the_sound_is_deleted(self):
        tid = self.delete_while_the_flac_appears()
        self.wait()
        self.assertEqual(self.answers, [(tid, False)])
        self.assertEqual(self.files(tid), ['transcript.json'])

    @unittest.skipIf(os.name == 'nt', 'Windows removes no open file: see release()')
    def test_the_program_dies_after_that(self):
        tid = self.delete_while_the_flac_appears()
        self.assertEqual(self.files(tid), ['audio.flac', 'transcript.json'])
        self.assertEqual(self.restart(), [])                # the worker's report was never read
        self.assertEqual(self.files(tid), ['transcript.json'])
        self.assertIsNone(self.store.load(tid).audio)

    def delete_while_the_flac_appears(self):
        tid, pause = self.finished(), self.pause('compared')
        self.keep(tid)
        self.reach(pause)
        thread, real = self.keeper._current.thread, os.remove

        def remove(path, *args, **kwargs):
            # delete_audio has looked for audio.flac; now the worker gets it there and removes the WAV
            if path.endswith('.part') and threading.current_thread() is not thread:
                pause.go()
                thread.join(LIMIT_S)
                self.assertIn('audio.flac', self.files(tid))
            return real(path, *args, **kwargs)

        with mock.patch.object(os, 'remove', remove):
            self.assertTrue(self.store.delete_audio(tid))
        return tid

    def test_a_deletion_cancels_the_work(self):
        tid, pause = self.finished(), self.pause('before the part')
        self.keep(tid)
        self.reach(pause)
        self.assertFalse(self.keeper._current.cancel.is_set())
        self.store.set_draft(tid, 0, 'another change')
        self.assertFalse(self.keeper._current.cancel.is_set())
        with mock.patch.object(folders, 'delete', return_value=PermissionError(13, 'in use')):
            self.store.delete([tid])
        self.assertFalse(self.keeper._current.cancel.is_set(), 'the deletion failed: it is still there')
        self.store.set_audio(tid, None, 1.0)
        self.assertTrue(self.keeper._current.cancel.is_set())

    def test_release_closes_the_files_and_the_next_one_goes_on(self):
        first, second, third = (self.finished() for _ in range(3))
        pause = self.pause('part written')
        self.keep(first, second, third)
        self.reach(pause)
        self.keeper.release(second)
        self.assertEqual(self.answers, [(second, False)])
        pause.go()
        self.keeper.release(first)
        self.assertIn(self.answers[1], [(first, False), (first, True)])
        self.assertEqual(self.store.delete([first]), [])
        self.wait()
        self.assertEqual(self.answers[2:], [(third, True)])

    def test_stop_keeps_the_wav(self):
        tid, waiting = self.finished(), self.finished()
        real = sa._blocks

        def endless(sound, cancelled):              # a recording of many hours
            while True:
                started.set()
                yield from real(sound, cancelled)

        started = threading.Event()
        with mock.patch.object(sa, '_blocks', endless):
            self.keep(tid, waiting)
            self.assertTrue(started.wait(LIMIT_S))
            thread = self.keeper._current.thread
            self.keeper.stop()
            self.assertFalse(thread.is_alive())
        self.assertFalse(self.keeper.busy())
        self.assertEqual(self.answers, [(tid, False), (waiting, False)])
        for one in (tid, waiting):
            self.assertSound(one, 'audio.wav')
            self.assertEqual(self.files(one), ['audio.wav', 'transcript.json'])
        self.keep(tid)
        self.assertEqual(self.answers[2:], [(tid, False)])

    def test_stop_records_a_flac_that_is_already_there(self):
        tid = self.finished()
        self.keep(tid)
        self.keeper._current.thread.join(LIMIT_S)   # over, and its report is still queued
        self.keeper.stop()
        self.assertEqual(self.answers, [(tid, True)])
        self.assertSound(tid, 'audio.flac')

    def test_stop_does_not_wait_for_a_disk_that_hangs(self):
        tid, pause = self.finished(), self.pause('renamed')
        self.keep(tid)
        self.reach(pause)
        thread = self.keeper._current.thread
        with mock.patch.object(rf, 'STOP_WAIT_S', 0.05):
            self.keeper.stop()                      # returns: the pause would hold it for LIMIT_S
        self.assertTrue(thread.is_alive())
        pause.go()
        thread.join(LIMIT_S)
        self.assertEqual(self.restart(), [])        # its report never came
        self.assertSound(tid, 'audio.flac')


class AReaderHoldsTheWav(KeeperCase):
    """#574: Windows removes no file that another process has open, and an export's FFmpeg has the WAV
    open. Here `os.remove` fails for it while `self.held`."""

    def setUp(self):
        super().setUp()
        self.held, self.tries = True, 0
        self.tid = self.finished()
        wav, real = self.path(self.tid, 'audio.wav'), os.remove

        def remove(path, *args, **kwargs):
            if path == wav:
                self.tries += 1
                if self.held:
                    raise PermissionError(13, 'Permission denied', path)
            return real(path, *args, **kwargs)

        for patcher in (mock.patch.object(os, 'remove', remove),
                        contextlib.redirect_stdout(self.log)):
            patcher.__enter__()
            self.addCleanup(patcher.__exit__, None, None, None)

    def retry_after(self, *delays):
        patcher = mock.patch.object(rf, 'RETRY_S', delays, create=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def flac(self):
        assert_within(self, lambda: (self.tid, True) in self.answers, 'the FLAC')
        self.assertSound(self.tid, 'audio.flac')
        self.assertEqual(self.files(self.tid), ['audio.flac', 'transcript.json'])

    def refused(self, times):
        assert_within(self, lambda: self.answers == [(self.tid, False)] * times, f'{times} refusals')
        self.assertSound(self.tid, 'audio.wav')
        self.assertEqual(self.files(self.tid), ['audio.wav', 'transcript.json'])

    def test_it_is_tried_again_and_the_wav_becomes_a_flac(self):
        self.retry_after(0.05, 0.05, 30)
        self.keep(self.tid)
        self.refused(2)
        self.held = False
        self.flac()

    def test_the_tries_are_bounded(self):
        self.retry_after(0.01, 0.01)
        self.keep(self.tid)
        self.refused(3)
        wait_out_timers(self, 10)
        self.wait()
        self.assertEqual((self.tries, self.keeper._due), (3, {}))
        self.refused(3)

    def test_the_end_of_a_reader_tries_again(self):
        """Also after the last try of its own."""
        self.retry_after()
        self.keep(self.tid)
        self.refused(1)
        self.held = False
        self.keeper.reader_done(self.tid)
        self.flac()

    def test_a_reader_that_ends_before_the_report(self):
        self.retry_after()
        self.keep(self.tid)
        self.keeper._current.thread.join(LIMIT_S)   # refused, and its report is still queued
        self.held = False
        self.keeper.reader_done(self.tid)
        self.flac()

    def test_the_end_of_a_reader_starts_nothing_else(self):
        other = self.finished()
        self.keeper.reader_done(other)
        self.assertFalse(self.keeper.busy())
        self.assertEqual(self.answers, [])

    def test_the_program_ends_while_it_waits(self):
        self.retry_after(0.05)
        self.keep(self.tid)
        self.refused(1)
        self.keeper.stop()
        self.held = False
        wait_out_timers(self, 50)
        self.keeper.reader_done(self.tid)
        self.assertFalse(self.keeper.busy())
        self.assertEqual(self.tries, 1)
        self.refused(1)

    def test_a_released_one_is_not_tried_again(self):
        self.retry_after(0.05)
        self.keep(self.tid)
        self.refused(1)
        self.keeper.release(self.tid)           # before the store deletes, or a job reads it
        self.held = False
        wait_out_timers(self, 50)
        self.keeper.reader_done(self.tid)
        self.assertFalse(self.keeper.busy())
        self.assertEqual(self.tries, 1)


@unittest.skipUnless(hasattr(os, 'fork') and hasattr(os, 'sched_setaffinity'), 'needs Linux')
class ALineIsPlayed(KeeperCase):
    """#571: a line of a recording is played while the keeper changes its WAV to a FLAC, with the real
    FFmpeg. The keeper is held by an event, and its report by an event loop that does not run."""

    def setUp(self):
        super().setUp()
        self.tid = self.finished()
        self.store.append_cues(self.tid, [TranscriptCue(0.25, 0.75, 'a line')], 1.0)
        self.lines = tsource.TranscriptSource(self.store, self.tid, ffmpeg=media.ffmpeg_path())
        self.addCleanup(self.lines.wait_for_clips)
        self.want = self.play()
        self.assertEqual((len(self.want[1]), self.want[2]), (2 * 8000, ''), 'the control: half a second')

    def play(self):
        answers = []
        with contextlib.redirect_stdout(self.log):
            self.lines.load_audio('0', lambda *answer: answers.append(answer))
            assert_within(self, lambda: answers, 'the clip')
        self.assertEqual(len(answers), 1)
        return answers[0]

    def convert(self):
        """The WAV is gone and the FLAC there; the report still waits."""
        self.keep(self.tid)
        self.keeper._current.thread.join(LIMIT_S)
        self.assertEqual(self.files(self.tid), ['audio.flac', 'transcript.json'])
        self.assertEqual(self.store.load(self.tid).audio, 'audio.wav', 'the control: not reported yet')

    def decode(self, before):
        """media.decode_clip that calls `before` when it has its path and FFmpeg has not started."""
        real, paths = media.decode_clip, []

        def decode_clip(path, *args):
            paths.append(os.path.basename(path))
            before(len(paths))
            return real(path, *args)

        patcher = mock.patch.object(media, 'decode_clip', decode_clip)
        patcher.start()
        self.addCleanup(patcher.stop)
        return paths

    def test_before_the_report(self):
        self.convert()
        transcript = self.store.load(self.tid)
        self.assertEqual(self.store.source_state(transcript), 'ok')
        self.assertEqual(self.store.sound_path(transcript), self.path(self.tid, 'audio.flac'))
        self.assertEqual(self.play(), self.want)

    def test_the_wav_goes_before_ffmpeg_opens_it(self):
        pause = self.pause('compared')
        self.keep(self.tid)
        self.reach(pause)
        thread = self.keeper._current.thread

        def replace(run):
            if run == 1:
                pause.go()
                thread.join(LIMIT_S)
        paths = self.decode(replace)
        self.assertEqual(self.play(), self.want)
        self.assertEqual(paths, ['audio.wav', 'audio.flac'])

    def test_a_sound_that_is_gone_is_told_once(self):
        paths = self.decode(lambda run: os.remove(self.path(self.tid, 'audio.wav')))
        self.assertEqual(self.play()[1:], (None, tsource.translate(tsource.CONTEXT, tsource.CLIP_FAILED)))
        self.assertEqual(paths, ['audio.wav'], 'no second try')
        self.assertEqual(self.store.source_state(self.store.load(self.tid)), 'missing')
        self.assertEqual(self.play()[1:], (None, tsource.translate(tsource.CONTEXT, tsource.SOUND_GONE)))
        self.assertEqual(paths, ['audio.wav'], 'FFmpeg is not even asked')

    def test_what_the_user_deleted_is_not_found_under_the_other_name(self):
        self.assertTrue(self.store.delete_audio(self.tid))
        with open(self.path(self.tid, 'audio.flac'), 'wb') as f:    # a conversion can leave it for a moment
            f.write(b'x')
        self.assertEqual(self.store.source_state(self.store.load(self.tid)), 'missing')


class ChildProcesses(unittest.TestCase):
    def run_probe(self, name, *args):
        done = subprocess.run([sys.executable, '-I', '-X', 'faulthandler',
                               os.path.join(FIXTURES, name), *args],
                              env=dict(os.environ, QT_QPA_PLATFORM='offscreen'),
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        self.assertNotIn('Traceback', done.stderr)
        return done.stdout

    def test_deleting_the_keeper_while_its_worker_reports_never_crashes(self):
        self.assertIn('survived 500', self.run_probe('flac_keeper_probe.py', REPO, '500'))

    def test_killed_at_random_moments(self):
        rounds, seed = 40, 216
        with tempfile.TemporaryDirectory() as base:
            out = self.run_probe('recording_kill_probe.py', 'kill', REPO, base, str(seed), str(rounds))
            self.assertEqual(json.loads(out), [signal.SIGKILL] * rounds)
            out = self.run_probe('recording_kill_probe.py', 'recover', REPO, base)
            answers = json.loads(out.partition('ANSWERS ')[2])
            self.assertEqual(len(answers), rounds)
            seen = dict.fromkeys(('done', 'empty', 'resumable', 'killed after the text'), 0)
            for round_ in range(rounds):
                with self.subTest(round=round_, seed=seed):
                    first, again = answers[str(round_)]
                    self.assertEqual(first, again)
                    self.check_round(os.path.join(base, str(round_)), round_, first, seen)
        print(f'\n{rounds} kills: {seen}', file=sys.stderr)
        # measured: more than half of the kills meet the one, a third the other
        self.assertGreater(seen['resumable'], 4, 'the kills met recordings that ran')
        self.assertGreater(seen['killed after the text'], 0, 'and conversions')

    def check_round(self, folder, round_, resumable, seen):
        with open(os.path.join(folder, 'ack'), 'rb') as f:
            last, accepted = kill_probe.ACK.unpack(f.read())
        root = os.path.join(folder, 'transcripts')
        transcripts = store.TranscriptStore(root)
        listed = transcripts.list()
        numbers = sorted(int(t.source_name) for t in listed)
        self.assertEqual(numbers, list(range(len(numbers))))
        self.assertIn(len(numbers), (last + 1, last + 2))
        for name in set(os.listdir(root)) - {t.id for t in listed}:     # killed while it was made
            self.assertFalse([n for n in os.listdir(os.path.join(root, name)) if 'audio' in n])
        for t in listed:
            number = int(t.source_name)
            if t.status == store.FAILED:
                self.assertGreaterEqual(number, last)
                self.assertFalse(number == last and accepted)
                kind = 'empty'
            else:
                kind = 'resumable' if t.id in resumable else 'done'
                self.assertEqual(t.status, store.INTERRUPTED if t.id in resumable else store.DONE)
                got = audio_clip.read_original(t.source_path)
                self.assertEqual(got.samples.shape[1], CHANNELS)
                np.testing.assert_array_equal(
                    got.samples, kill_probe.source(round_, number)[:len(got.samples)])
                self.assertEqual(t.duration_s, len(got.samples) / RATE)
                if number == last:
                    self.assertGreaterEqual(len(got.samples), accepted)
                self.assertEqual([c.recognized for c in transcripts.load(t.id).cues],
                                 [f'line {i}' for i in range(t.line_count)])
                self.assertLessEqual(t.processed_s, t.duration_s)
            self.assertFalse([n for n in os.listdir(transcripts.folder(t.id)) if n.endswith('.part')])
            seen[kind] += 1
            if number == numbers[-1] and kind == 'done':
                seen['killed after the text'] += 1


if __name__ == '__main__':
    unittest.main()
