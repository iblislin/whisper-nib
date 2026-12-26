# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A dictation that was cut off while it was being transcribed (#296): its sound has a sign beside it, and the
next start finds it. All sound and all text is made up.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_cut_off_dictation
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import shutil
import subprocess
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from test_kept_recordings import AUDIO, ORIGINAL, WAIT, Folder  # noqa: E402
from whisperwriter import audio_clip, main, record_delete, training_exclusion, unfinished  # noqa: E402
from whisperwriter import transcription as tr  # noqa: E402

PROBE = os.path.join(REPO, 'tests', 'fixtures', 'cut_off_kill_probe.py')
DELETION_PROBE = os.path.join(REPO, 'tests', 'fixtures', 'deletion_kill_probe.py')
SEGMENT = tr.SessionSegment('20261225-101112-000', 3)


def rows_of(folder, name='index.tsv'):
    try:
        with open(os.path.join(folder, name), encoding='utf-8') as f:
            return [line.split('\t') for line in f.read().splitlines()]
    except FileNotFoundError:
        return []


class TheSign(Folder):
    """It is there from before the sound until after the row."""

    def signs(self):
        return unfinished.signs(self.dir)

    def test_it_is_there_while_the_engine_works_and_gone_after_the_row(self):
        seen = []

        def engine(*_args, **_kwargs):
            self.assertTrue(tr.finish_recordings(WAIT))
            seen.append((self.signs(), self.clips(), self.rows()))
            return 'text'
        for more in ({}, {'original': ORIGINAL}, {'session': SEGMENT}):
            with self.subTest(more=list(more)), mock.patch.object(tr, 'transcribe_local', engine):
                before = len(self.rows())
                tr.transcribe(AUDIO, **more)
                self.assertTrue(tr.finish_recordings(WAIT))
                signs, clips, rows = seen.pop()
                self.assertEqual((signs, len(rows)), ([clips[-1]], before))
                self.assertEqual((self.signs(), self.rows()[-1][0]), ([], clips[-1]))

    def test_it_comes_before_the_sound(self):
        gate, begun = self.hold_the_disk()
        saved = tr.hand_in_recording(AUDIO, 5)
        self.assertTrue(begun.wait(WAIT))
        self.assertEqual((len(self.signs()), self.clips()), (1, []))
        gate.set()
        self.assertEqual(self.signs(), [saved.result(WAIT)])

    def test_it_knows_the_place_in_a_continuous_recording(self):
        tr.hand_in_recording(AUDIO, 5, session=SEGMENT).result(WAIT)
        single = tr.hand_in_recording(AUDIO, 5).result(WAIT)
        segment = next(wav for wav in self.signs() if wav != single)
        self.assertEqual(unfinished.read(self.dir, segment), {'session': SEGMENT.session_id, 'number': 3})
        self.assertEqual(unfinished.read(self.dir, single), {})
        for torn in ('', '{"session": "2026', '[1]', '{"session": 5, "number": "x"}'):
            with open(unfinished.path(self.dir, segment), 'w', encoding='utf-8') as f:
                f.write(torn)
            self.assertEqual(unfinished.read(self.dir, segment), {}, torn)

    def test_an_empty_result_leaves_none_and_a_failed_engine_leaves_it(self):
        with mock.patch.object(tr, 'transcribe_local', return_value=''):
            tr.transcribe(AUDIO)
        self.assertTrue(tr.finish_recordings(WAIT))
        self.assertEqual((len(self.clips()), self.signs()), (1, []))
        with mock.patch.object(tr, 'transcribe_local', side_effect=RuntimeError('no engine')), \
                self.assertRaises(RuntimeError):
            tr.transcribe(AUDIO)
        self.assertTrue(tr.finish_recordings(WAIT))
        self.assertEqual((len(self.clips()), self.signs()), (2, self.clips()[1:]))

    def test_a_row_that_cannot_be_written_keeps_it(self):
        with mock.patch.object(tr, 'log_recording', side_effect=OSError(28, 'full')):
            tr.transcribe(AUDIO)
            self.assertTrue(tr.finish_recordings(WAIT))
        self.assertEqual(self.signs(), self.clips())

    def test_a_sound_that_cannot_be_written_leaves_none(self):
        with mock.patch.object(tr, '_write_whole', side_effect=OSError(28, 'full')):
            self.assertEqual(tr.transcribe(AUDIO).strip(), 'text')
            self.assertTrue(tr.finish_recordings(WAIT))
        self.assertEqual(os.listdir(self.dir), [])

    def test_a_disk_that_refuses_it_does_not_stop_the_dictation(self):
        with mock.patch.object(unfinished, 'open', side_effect=OSError(13, 'no'), create=True):
            self.assertEqual(tr.transcribe(AUDIO).strip(), 'text')
            self.assertTrue(tr.finish_recordings(WAIT))
        self.assertEqual([row[0] for row in self.rows()], self.clips())

    def test_the_limit_leaves_fifty_that_wait(self):
        """And they take no place from the others: a failure costs the user no recording."""
        self.misc['save_recordings'] = 1
        told = []
        with mock.patch.object(unfinished, 'listener', lambda _folder, wav, place: told.append((wav, place))), \
                mock.patch.object(tr, 'transcribe_local', side_effect=RuntimeError('no engine')):
            for _ in range(60):
                with self.assertRaises(RuntimeError):
                    tr.transcribe(AUDIO)
            self.assertTrue(tr.finish_recordings(WAIT))
        clips = self.clips()
        self.assertEqual((len(clips), self.signs()), (51, clips))       # 50 beside the limit of 1
        gone = [wav for wav, place in told if place is None]
        failed = [wav for wav, place in told if place == {'failed': True}]
        self.assertEqual((len(gone), sorted(gone) + clips), (9, failed))
        for _ in range(3):
            tr.transcribe(AUDIO)
        self.assertTrue(tr.finish_recordings(WAIT))
        # the limit of 1 is for the newest text now; the one being worked on is one of the fifty for a moment
        self.assertEqual(self.signs(), clips[2:])
        self.assertEqual(self.clips(), clips[2:] + [self.rows()[-1][0]])
        self.assertEqual(len(self.rows()), 3)

    def left_by_the_limit(self, keep, kinds):
        """The numbers of the recordings that stay; `kinds`: 'w' waits for its text, 'd' has it, the oldest
        first. Each sign goes with its recording, and none without it."""
        names = [f'2026-12-26_00-00-{n:03}.wav' for n in range(len(kinds))]
        with tempfile.TemporaryDirectory() as folder:
            for name, kind in zip(names, kinds):
                open(os.path.join(folder, name), 'wb').close()
                if kind == 'w':
                    unfinished.write(folder, name)
            tr._prune(folder, keep)
            left = [n for n, name in enumerate(names) if os.path.exists(os.path.join(folder, name))]
            self.assertEqual(unfinished.signs(folder), [names[n] for n in left if kinds[n] == 'w'])
        return left

    def test_the_fifty_are_a_protection_and_not_a_limit(self):
        """A limit that is far away deletes nothing, however many wait: it is the only copy of what was said."""
        for keep in (2147483647, 5000, 60, 10):
            self.assertEqual(self.left_by_the_limit(keep, 'w' * 60), list(range(60)), keep)
        self.assertEqual(self.left_by_the_limit(9, 'w' * 60), list(range(1, 60)))       # the control

    def test_the_others_go_by_their_time_whether_they_have_a_text_or_not(self):
        kinds = 'dw' * 5 + 'w' * 50 + 'd'       # 0 to 9 by turns, 50 protected ones, 60 the newest
        self.assertEqual(self.left_by_the_limit(4, kinds), list(range(7, 61)))
        self.assertEqual(self.left_by_the_limit(1, kinds), list(range(10, 61)))
        self.assertEqual(self.left_by_the_limit(2, 'dddw'), [1, 2, 3])
        self.assertEqual(self.left_by_the_limit(2, 'dddd'), [2, 3])

    def test_the_limit_is_kept_as_before(self):
        self.misc['save_recordings'] = 2
        for _ in range(4):
            tr.transcribe(AUDIO)
        self.assertTrue(tr.finish_recordings(WAIT))
        self.assertEqual(self.clips(), [row[0] for row in self.rows()][-2:])

    def test_a_failure_is_noted_but_not_when_the_program_ends(self):
        for ends, wanted in ((False, {'failed': True, 'session': SEGMENT.session_id, 'number': 3}),
                             (True, {'session': SEGMENT.session_id, 'number': 3})):
            with mock.patch.object(unfinished, 'program_ends', ends), \
                    mock.patch.object(tr, 'transcribe_local', side_effect=RuntimeError('no engine')):
                with self.assertRaises(RuntimeError):
                    tr.transcribe(AUDIO, session=SEGMENT)
                self.assertTrue(tr.finish_recordings(WAIT))
            self.assertEqual(unfinished.read(self.dir, self.signs()[-1]), wanted)

    def test_a_sign_does_not_grow_with_each_try_that_fails(self):
        wav = tr.hand_in_recording(AUDIO, 5, original=ORIGINAL).result(WAIT)
        unfinished.write(self.dir, wav, SEGMENT)
        unfinished.mark_failed(self.dir, wav)
        once = os.path.getsize(unfinished.path(self.dir, wav))
        for _ in range(3):
            unfinished.mark_failed(self.dir, wav)
        self.assertEqual(os.path.getsize(unfinished.path(self.dir, wav)), once)
        self.assertTrue(unfinished.read(self.dir, wav)['failed'])

    def test_no_reader_of_the_folder_takes_it_for_a_recording(self):
        wav = tr.hand_in_recording(AUDIO, 5, original=ORIGINAL).result(WAIT)
        [name] = [name for name in os.listdir(self.dir) if name != wav]
        self.assertFalse(audio_clip.is_clip_name(name))


class NothingIsKept(Folder):
    """「保留錄音數」 0: no sound and no sign, whatever happens."""

    def left(self, keep, engine, session=None):
        self.misc['save_recordings'] = keep
        with mock.patch.object(tr, 'transcribe_local', engine):
            try:
                tr.transcribe(AUDIO, session=session)
            except RuntimeError:
                pass
        self.assertTrue(tr.finish_recordings(WAIT))
        return sorted(os.listdir(self.dir))

    def test_not_after_a_text_and_not_after_a_failure(self):
        for engine in (mock.Mock(return_value='text'), mock.Mock(side_effect=RuntimeError('no engine'))):
            for session in (None, SEGMENT):
                self.assertEqual(self.left(0, engine, session), [])
        self.assertTrue(self.left(1, engine))           # the control

    def test_not_while_the_engine_works(self):
        begun, gate = threading.Event(), threading.Event()

        def engine(*_args, **_kwargs):
            begun.set()
            gate.wait(WAIT)
            return 'text'
        for keep, wanted in ((0, 0), (1, 2)):           # 1 is the control: a sound and a sign
            begun.clear(), gate.clear()
            self.misc['save_recordings'] = keep
            with mock.patch.object(tr, 'transcribe_local', engine):
                thread = threading.Thread(target=tr.transcribe, args=(AUDIO,))
                thread.start()
                self.assertTrue(begun.wait(WAIT))
                self.assertTrue(tr.finish_recordings(WAIT))
                self.assertEqual(len(os.listdir(self.dir)), wanted)
                gate.set()
                thread.join(WAIT)


@unittest.skipUnless(hasattr(os, 'fork'), 'the probe forks')
class KilledAtEachStep(unittest.TestCase):
    """The program is killed before each operation on a file, once: no whole sound is ever left that has
    neither a row nor a sign."""

    def kill(self, kind):
        """[(what is left after a kill: clips, signs, names with a row)], and the same of the whole run."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        done = subprocess.run([sys.executable, PROBE, folder.name, kind], capture_output=True, text=True, timeout=200)
        self.assertEqual(done.returncode, 0, done.stderr)

        def state(name):
            path = os.path.join(folder.name, name)
            return ([n for n in os.listdir(path) if audio_clip.is_clip_name(n)], unfinished.signs(path),
                    [row[0] for row in rows_of(path)])
        return [state(str(n)) for n in range(1, int(done.stdout) + 1)], state('whole')

    def test_a_sound_has_a_row_or_a_sign(self):
        for kind in ('single', 'segment', 'empty'):
            with self.subTest(kind):
                killed, (clips, signs, rows) = self.kill(kind)
                self.assertEqual((len(clips), signs, rows), (1, [], clips))
                for clips, signs, rows in killed:
                    self.assertEqual([wav for wav in clips if wav not in signs + rows], [])
                # nothing yet; the sign; the sound, which waits; its row, and the sign still
                steps = [tuple(map(len, state)) for state in killed]
                self.assertEqual(list(dict.fromkeys(steps)), [(0, 0, 0), (0, 1, 0), (1, 1, 0), (1, 1, 1)])

    def test_a_failure_keeps_the_sign(self):
        killed, (clips, signs, rows) = self.kill('fails')
        self.assertEqual((len(clips), signs, rows), (1, clips, []))
        self.assertTrue(killed)
        for clips, signs, rows in killed:
            self.assertEqual([wav for wav in clips if wav not in signs], [])


class LeftBehind(Folder):
    def cut_off(self, session=None, row=False):
        """A recording as an earlier run left it: with its sign, and its line when `row`."""
        wav = tr.hand_in_recording(AUDIO, 50, session=session).result(WAIT)
        if row:
            tr.log_recording(wav, 1.0, 'text ')
        os.utime(unfinished.path(self.dir, wav), (1, 1))
        return wav


class TheStart(LeftBehind):
    """What the next start of the program finds in the folder."""

    def test_the_cut_off_ones_and_no_others(self):
        tr.transcribe(AUDIO)
        self.assertTrue(tr.finish_recordings(WAIT))
        single, segment = self.cut_off(), self.cut_off(SEGMENT)
        done = self.cut_off(row=True)
        gone = self.cut_off()
        os.remove(self.path(gone))
        now = tr.hand_in_recording(AUDIO, 50).result(WAIT)
        self.assertEqual(unfinished.look(self.dir),
                         {single: {}, segment: {'session': SEGMENT.session_id, 'number': SEGMENT.number}})
        # the two that say nothing any more are gone, and the one of this run is not touched
        self.assertEqual(unfinished.signs(self.dir), [single, segment, now])
        self.assertIn(done, self.clips())

    def test_before_the_first_text_there_is_no_index(self):
        wav = self.cut_off()
        self.assertFalse(os.path.exists(self.path('index.tsv')))
        self.assertEqual(unfinished.look(self.dir), {wav: {}})

    def test_an_index_that_cannot_be_read_changes_nothing(self):
        self.cut_off(), self.cut_off()
        os.remove(self.path(self.clips()[0]))
        os.mkdir(self.path('index.tsv'))
        before = sorted(os.listdir(self.dir))
        with self.assertRaises(OSError):
            unfinished.look(self.dir)
        self.assertEqual(sorted(os.listdir(self.dir)), before)

    def test_a_folder_without_signs_is_listed_once_and_nothing_is_read(self):
        tr.transcribe(AUDIO)
        self.assertTrue(tr.finish_recordings(WAIT))
        with mock.patch.object(unfinished, 'open', side_effect=AssertionError, create=True), \
                mock.patch.object(os, 'listdir', wraps=os.listdir) as listdir:
            self.assertEqual(unfinished.look(self.dir), {})
        self.assertEqual(listdir.call_count, 1)

    def test_a_deletion_that_is_not_finished_hides_it(self):
        wav = self.cut_off()
        self.assertEqual(list(unfinished.look(self.dir)), [wav])        # the control
        record_delete._begin_note(self.dir, wav, ())
        self.assertEqual(unfinished.look(self.dir), {})
        self.assertEqual(unfinished.signs(self.dir), [wav])

    def test_what_a_kill_at_each_step_leaves(self):
        """A real process, ended before each operation on a file, and then the start."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        done = subprocess.run([sys.executable, PROBE, folder.name, 'segment'], capture_output=True, text=True,
                              timeout=200)
        self.assertEqual(done.returncode, 0, done.stderr)
        found = []
        for step in range(1, int(done.stdout) + 1):
            path = os.path.join(folder.name, str(step))
            for wav in unfinished.signs(path):
                os.utime(unfinished.path(path, wav), (1, 1))
            clips = [n for n in os.listdir(path) if audio_clip.is_clip_name(n)]
            unlisted = [wav for wav in clips if wav not in [row[0] for row in rows_of(path)]]
            waiting = unfinished.look(path)
            self.assertEqual(list(waiting), unlisted)
            self.assertEqual(unfinished.signs(path), unlisted)
            found += waiting.values()
        self.assertTrue(found)
        self.assertEqual([place for place in found if place != {'session': '20261225-101112-000', 'number': 3}], [])


class TheProgramStarts(LeftBehind):
    """main.py hands them to the window, whether that is built already or later."""

    def window(self):
        shown = []
        return SimpleNamespace(correction_state=SimpleNamespace(update_waiting=shown.append, reload=mock.Mock())), shown

    def test_the_window_is_there(self):
        wav = self.cut_off()
        window, shown = self.window()
        main._finish_deletions(SimpleNamespace(settings_window=window))
        self.assertEqual(shown, [{wav: {}}])

    def test_the_window_is_built_later(self):
        wav = self.cut_off()
        host = SimpleNamespace(settings_window=None)
        main._finish_deletions(host)
        self.assertEqual(host.waiting, {wav: {}})
        host.settings_window, shown = self.window()
        main._waiting_changed(host, {'b.wav': {'failed': True}})
        main._show_waiting(host)        # once only
        self.assertEqual(shown, [{wav: {}, 'b.wav': {'failed': True}}])

    def test_nothing_was_cut_off(self):
        window, shown = self.window()
        main._finish_deletions(SimpleNamespace(settings_window=window))
        self.assertEqual(shown, [])

    def test_the_deletions_come_first(self):
        wav, kept = self.cut_off(), self.cut_off()
        with mock.patch.object(record_delete, '_remove_file', side_effect=PermissionError(13, 'held')), \
                self.assertRaises(OSError):
            record_delete.delete_record(self.dir, wav)
        window, shown = self.window()
        main._finish_deletions(SimpleNamespace(settings_window=window))
        self.assertEqual(shown, [{kept: {}}])
        self.assertEqual(self.clips(), [kept])


class ADeletionWins(LeftBehind):
    """#358: a recording that waits for its text has no line, so its sign says that it is in the list."""

    def test_a_deletion_leaves_nothing(self):
        for session in (None, SEGMENT):
            wav = self.cut_off(session)
            record_delete.delete_record(self.dir, wav)
            left = [name for name in os.listdir(self.dir) if wav in name]
            self.assertEqual((left, unfinished.look(self.dir)), ([], {}))

    @unittest.skipUnless(hasattr(os, 'fork'), 'the probe forks')
    def test_one_that_is_killed_at_any_step_is_finished_by_the_next_start(self):
        for row in (False, True):       # True: with its line, and the sign that a kill left beside it
            with self.subTest(row=row), tempfile.TemporaryDirectory() as results:
                wav = self.cut_off(SEGMENT, row=row)
                kept = self.cut_off()
                done = subprocess.run([sys.executable, DELETION_PROBE, self.dir, wav, results],
                                      capture_output=True, text=True, timeout=300)
                self.assertEqual(done.returncode, 0, done.stderr)
                steps = int(done.stdout)
                self.assertGreater(steps, 3)
                half = 0
                for step in range(1, steps + 1):
                    path = os.path.join(results, str(step))
                    os.utime(unfinished.path(path, wav), (1, 1)) if unfinished.has(path, wav) else None
                    begun = os.path.exists(os.path.join(path, record_delete._note_name(wav)))
                    half += begun and not os.path.exists(os.path.join(path, wav))
                    intact = os.path.exists(os.path.join(path, wav))
                    record_delete.finish_open_deletions(path)
                    waiting = unfinished.look(path)
                    names = [name for name in os.listdir(path) if wav in name]
                    if names:       # killed before the note was whole: nothing was taken away
                        self.assertTrue(intact, step)
                        self.assertEqual(wav in waiting, not row)
                    else:
                        self.assertNotIn(wav, waiting)
                        self.assertNotIn(wav, [r[0] for r in rows_of(path)])
                    self.assertIn(kept, waiting)
                    self.assertTrue(os.path.exists(os.path.join(path, kept)))
                self.assertTrue(half, 'the control: some kill leaves the sign and no sound')

    @unittest.skipUnless(hasattr(os, 'fork'), 'the probe forks')
    def test_a_sound_that_is_put_back_after_a_kill_is_listed_again(self):
        """Somebody wants it: the sound is new, so the start keeps it. With the very size and time that the
        note has it is the one that was deleted, and goes."""
        wav, kept = self.cut_off(SEGMENT), self.cut_off()
        with tempfile.TemporaryDirectory() as results, tempfile.TemporaryDirectory() as results_same:
            for folder, same in ((results, False), (results_same, True)):
                done = subprocess.run([sys.executable, DELETION_PROBE, self.dir, wav, folder],
                                      capture_output=True, text=True, timeout=300)
                self.assertEqual(done.returncode, 0, done.stderr)
                put_back = []
                for step in range(1, int(done.stdout) + 1):
                    path = os.path.join(folder, str(step))
                    sound = os.path.join(path, wav)
                    if os.path.exists(sound) or not unfinished.has(path, wav):
                        continue
                    shutil.copy2(self.path(wav), sound)
                    if not same:
                        os.utime(sound)
                    noted = os.path.exists(os.path.join(path, record_delete._note_name(wav)))
                    put_back.append(noted)
                    os.utime(unfinished.path(path, wav), (1, 1))
                    # the last kill is after the note went: nothing is open; and the one before is after the
                    # deletion left it out of training, which with a sound looks like the user's choice (#389)
                    stays = not (same and noted) or training_exclusion.is_excluded(path, wav)
                    gone = record_delete.finish_open_deletions(path)
                    waiting = unfinished.look(path)
                    with self.subTest(same=same, step=step):
                        self.assertEqual((gone, wav in waiting, os.path.exists(sound)), (not stays, stays, stays))
                        self.assertFalse(os.path.exists(os.path.join(path, record_delete._note_name(wav))))
                        self.assertEqual(waiting.get(wav), {'session': SEGMENT.session_id, 'number': 3}
                                         if stays else None)
                        self.assertIn(kept, waiting)
                self.assertEqual(set(put_back), {True, False}, 'with the note still there, and just after it')


if __name__ == '__main__':
    unittest.main()
