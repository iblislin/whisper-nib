# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#354: what a deleted dictation leaves behind.

Nothing here asks a list of known files. The recordings folder is searched whole for the invented
words and for the bytes of the sound, so a place that nobody thought of is found; a control shows
that the same search finds them before the deletion. For a deletion that is cut short, every single
operation on a file is the last one of a run once, and the folder has to become the same, byte for
byte, as after a deletion that nobody disturbed.

Every folder is made under a TemporaryDirectory, and WHISPER_RECORDINGS_DIR points there;
`TheRealFolders` shows that a run cannot get to another one.

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.test_deletion_leaves_nothing
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import json
import shutil
import subprocess
import tempfile
import threading
import unittest
import wave
from unittest import mock

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.dont_write_bytecode = True

from whisperwriter import app_paths, decode_log, line_files, record_delete, training_exclusion  # noqa: E402
from whisperwriter import transcription as tr  # noqa: E402
from whisperwriter.evalset import score, store  # noqa: E402

SESSION = '20261201-100000-000'
A = '20261201-100000-001.wav'       # the one that is deleted
E = '20261201-100005-002.wav'       # nothing was recognised in it
C = '20261201-100010-003.wav'       # its context is the end of A's text, over E
D = '20261201-100015-004.wav'       # its context is C's text
B = '20261202-090000-005.wav'       # of another session, with words of A's text
TEXT = '貓頭鷹昨天把藍色的鑰匙放進抽屜 '
END = '鑰匙放進抽屜'                    # what a cut context has of it


class Killed(BaseException):
    """The program ends here."""


class Folder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.rec = os.path.join(tmp.name, 'recordings')
        os.makedirs(self.rec)
        env = mock.patch.dict(os.environ, {'WHISPER_RECORDINGS_DIR': self.rec})
        env.start()
        self.addCleanup(env.stop)
        self.new_run()
        self.addCleanup(self.new_run)

    def new_run(self):
        """What a program that starts has in memory."""
        record_delete._deleted_segments.clear()
        tr._not_removed.clear()
        tr._rows_left.clear()

    def path(self, *parts):
        return os.path.join(self.rec, *parts)

    def sound(self, wav):
        """Sound that only this clip has."""
        return np.random.default_rng(int(wav[-7:-4])).integers(-900, 900, 16000, np.int16).tobytes()

    def write_wav(self, wav):
        with wave.open(self.path(wav), 'wb') as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(self.sound(wav))

    def write(self, name, text):
        os.makedirs(os.path.dirname(self.path(name)), exist_ok=True)
        with open(self.path(name), 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)

    def write_rows(self, name, *rows):
        self.write(name, ''.join(json.dumps(row, ensure_ascii=False) + '\n' for row in rows))

    def tree(self):
        out = {}
        for folder, _dirs, names in os.walk(self.rec):
            for name in names:
                path = os.path.join(folder, name)
                with open(path, 'rb') as f:
                    out[os.path.relpath(path, self.rec)] = f.read()
        if training_exclusion.EXCLUSIONS_FILE in out:       # what it says, not how often and when
            out[training_exclusion.EXCLUSIONS_FILE] = ' '.join(
                sorted(training_exclusion.excluded_wavs(self.rec))).encode()
        return out

    def holding(self, needle):
        needle = needle if isinstance(needle, bytes) else needle.encode('utf-8')
        return sorted(name for name, data in self.tree().items() if needle in data)

    def contexts(self):
        with open(self.path('sessions.tsv'), encoding='utf-8') as f:
            return {line.split('\t')[0]: line.rstrip('\n').split('\t')[3] for line in f}

    def fill(self):
        """A recordings folder with everything in it that can hold A's text or sound."""
        texts = {A: TEXT, E: '', C: '第三段說的是別的事 ', D: '第四段 ', B: '抽屜 '}
        for wav in texts:
            self.write_wav(wav)
        for wav in (A, C):
            os.makedirs(self.path('labeled'), exist_ok=True)
            os.link(self.path(wav), self.path('labeled', wav))
        self.write('index.tsv', ''.join(f'{wav}\t1.00\t{text}\n' for wav, text in texts.items()))
        self.write('sessions.tsv', ''.join(f'{wav}\t{sid}\t{number}\t{context}\n' for wav, sid, number, context in (
            (A, SESSION, 1, ''), (E, SESSION, 2, TEXT), (C, SESSION, 3, END + ' '),
            (D, SESSION, 4, texts[C]), (B, '20261202-090000-000', 2, '抽屜 '))))
        for name in ('corrections.jsonl', 'corrections.jsonl.bak-20261201-000000',
                     'corrections-weak.jsonl', 'drafts.jsonl', '.drafts-abc.tmp',
                     'corrections.jsonl.tmp-normalize'):
            self.write_rows(name, *({'wav': wav, 'draft': texts[wav], 'corrected': texts[wav],
                                     'action': 'edit'} for wav in (A, C)))
        for name in ('.drafts-abc.tmp', 'corrections.jsonl.tmp-normalize'):     # of a run that was killed
            os.utime(self.path(name), (record_delete._STARTED - 60,) * 2)
        for wav in (A, C):
            decode_log.record(self.rec, wav, {}, hotwords=f'詞 {wav}')
            store.save_clip(self.rec, kind='free', ref=texts[wav], source_wav=wav)
        store.skip_clip(self.rec, A)
        self.write_rows('evalset/drafts.jsonl', {'wav': A, 'draft': TEXT, 'draft_model': 'm'},
                        {'wav': C, 'draft': 'x', 'draft_model': 'm'})
        for name in ('one-20261203-000000.jsonl', 'two-20261204-000000.jsonl'):
            self.write_rows(f'evalset/runs/{name}', {'id': 'free-001', 'hyp': TEXT, 'raw': TEXT},
                            {'id': 'free-002', 'hyp': texts[C], 'raw': texts[C]})


class WhatStays(Folder):
    def test_nothing_of_the_text_or_the_sound(self):
        self.fill()
        self.assertGreater(len(self.holding(END)), 10, 'the control: the search finds the text')
        self.assertEqual(self.holding(self.sound(A)),
                         sorted([A, os.path.join('labeled', A), os.path.join('evalset', 'free-001.wav')]))
        record_delete.delete_record(self.rec, A)
        self.assertEqual(self.holding(END), [])
        self.assertEqual(self.holding(self.sound(A)), [])
        self.assertEqual(self.holding(A), [training_exclusion.EXCLUSIONS_FILE])

    def test_what_belongs_to_the_others(self):
        self.fill()
        record_delete.delete_record(self.rec, A)
        self.assertEqual(self.contexts(), {E: '', C: '', D: '第三段說的是別的事 ', B: '抽屜 '})
        self.assertEqual(self.holding(self.sound(C)),
                         sorted([C, os.path.join('labeled', C), os.path.join('evalset', 'free-002.wav')]))
        for run in os.listdir(self.path('evalset', 'runs')):
            hyps, _raws = score.read_run(self.path('evalset', 'runs', run))
            self.assertEqual(list(hyps), ['free-002'])
        self.assertEqual([row['source_wav'] for row in store.saved_clips(self.rec)], [C])
        with open(self.path('prompts.jsonl'), encoding='utf-8') as f:
            self.assertEqual([json.loads(line)['text'] for line in f], [f'詞 {C}'])

    def test_a_segment_without_text_takes_no_context_with_it(self):
        self.fill()
        record_delete.delete_record(self.rec, E)
        self.assertEqual(self.contexts()[C], END + ' ', 'it is the text of A, which is there')

    def test_a_context_cut_anywhere_is_found(self):
        for length in range(2, len(TEXT)):      # its last character is a space
            with self.subTest(length):
                self.write('index.tsv', f'{A}\t1.00\t{TEXT}\n{C}\t1.00\t別的\n')
                self.write('sessions.tsv', f'{A}\t{SESSION}\t1\t\n{C}\t{SESSION}\t2\t{TEXT[-length:]}\n')
                record_delete.delete_record(self.rec, A)
                self.assertEqual(self.contexts(), {C: ''})

    def test_a_context_is_found_without_the_text_to_compare_with(self):
        """Its line in index.tsv could not be written, or the user has edited the file."""
        for index in (f'{C}\t1.00\t別的\n{D}\t1.00\t第四\n', f'{A}\t1.00\t改過\n{C}\t1.00\t別的\n{D}\t1.00\t第四\n'):
            with self.subTest(index):
                self.write('index.tsv', index)
                self.write('sessions.tsv', f'{A}\t{SESSION}\t1\t\n{E}\t{SESSION}\t2\t{END}\n'
                                           f'{C}\t{SESSION}\t3\t{END}\n{D}\t{SESSION}\t4\t別的\n')
                record_delete.delete_record(self.rec, A)
                self.assertEqual(self.contexts(), {E: '', C: '', D: '別的'})

    def test_a_neighbours_text_that_holds_the_same_word_stays(self):
        """A short text is easily a part of what somebody said next, or its end."""
        for said in ('我說好', '好', '好的'):
            with self.subTest(said):
                self.write('index.tsv', f'{A}\t1.00\t好\n{C}\t1.00\t{said}\n{D}\t1.00\t第四\n')
                self.write('sessions.tsv', f'{A}\t{SESSION}\t1\t\n{C}\t{SESSION}\t2\t好\n'
                                           f'{D}\t{SESSION}\t3\t{said}\n')
                record_delete.delete_record(self.rec, A)
                self.assertEqual(self.contexts(), {C: '', D: said})

    def test_the_line_of_the_session_is_missing(self):
        self.write('index.tsv', f'{A}\t1.00\t{TEXT}\n{C}\t1.00\t別的\n{D}\t1.00\t第四\n')
        self.write('sessions.tsv', f'{C}\t{SESSION}\t3\t{END}\n{D}\t{SESSION}\t4\t別的\n')
        record_delete.delete_record(self.rec, A)
        self.assertEqual(self.contexts(), {C: '', D: '別的'})

    def test_a_single_dictation_leaves_the_sessions_alone(self):
        self.write('index.tsv', f'{B}\t1.00\t我說抽屜在這裡\n{C}\t1.00\t別的\n')
        self.write('sessions.tsv', f'{C}\t{SESSION}\t2\t抽屜\n')
        record_delete.delete_record(self.rec, B)
        self.assertEqual(self.contexts(), {C: '抽屜'})

    def test_an_id_that_was_given_again_does_not_take_the_other_clip(self):
        self.fill()
        self.write_rows('evalset/evalset.jsonl.bak-20261130-000000',
                        {'id': 'free-002', 'wav': 'free-002.wav', 'source_wav': A, 'ref': TEXT})
        record_delete.delete_record(self.rec, A)
        self.assertEqual([row['source_wav'] for row in store.saved_clips(self.rec)], [C])
        self.assertTrue(os.path.exists(self.path('evalset', 'free-002.wav')))
        self.assertEqual(self.holding(END), [])


class WrittenAfterTheDeletion(Folder):
    """The next segment was being transcribed, with the deleted text as its context."""

    def test_its_context_is_not_written(self):
        self.fill()
        record_delete.delete_record(self.rec, D)
        tr.log_session_segment('20261201-100020-006.wav', SESSION, 5, '第四段 ')
        tr.log_recording('20261201-100020-006.wav', 1.0, '第五段')
        tr.log_session_segment('20261201-100025-007.wav', SESSION, 6, '第五段')
        found = self.contexts()
        self.assertEqual((found['20261201-100020-006.wav'], found['20261201-100025-007.wav']), ('', '第五段'))
        self.assertEqual(self.holding('第四段'), [])

    def test_also_when_the_next_ones_had_no_text(self):
        self.fill()
        record_delete.delete_record(self.rec, D)
        tr.log_session_segment('20261201-100020-006.wav', SESSION, 5, '')
        tr.log_recording('20261201-100020-006.wav', 1.0, '')
        tr.log_session_segment('20261201-100025-007.wav', SESSION, 6, '四段 ')
        self.assertEqual(self.contexts()['20261201-100025-007.wav'], '')

    def test_another_session_keeps_its_context(self):
        self.fill()
        record_delete.delete_record(self.rec, D)
        tr.log_session_segment(B, '20261203-000000-000', 5, '第四段 ')
        self.assertEqual(self.contexts()[B], '第四段 ')

    def test_it_is_not_written_when_nobody_can_say_whose_text_it_is(self):
        """#378: with index.tsv out of reach nothing says that somebody else said it."""
        import builtins
        self.fill()
        record_delete.delete_record(self.rec, A)
        real = builtins.open

        def held(path, *args, **kwargs):
            if path == self.path('index.tsv'):
                raise PermissionError(13, 'in use', path)
            return real(path, *args, **kwargs)
        self.assertEqual(record_delete.context_to_log(self.rec, SESSION, 5, END), END,
                         'control: C spoke since, so this is its text')
        with mock.patch.object(builtins, 'open', held):
            self.assertEqual(record_delete.context_to_log(self.rec, SESSION, 5, END), '')

    def test_a_profile_that_is_being_scored(self):
        """The recording goes while the scorer is at its clip, after it, or before it gets there."""
        for order, during in ((('free-001', 'free-002'), 'free-001'),
                              (('free-001', 'free-002'), 'free-002'),
                              (('free-002', 'free-001'), 'free-002')):
            with self.subTest(order=order, during=during):
                shutil.rmtree(self.rec)
                os.makedirs(self.rec)
                self.new_run()
                self.fill()
                records = [store.get_clip(self.rec, clip) for clip in order]
                run = self.path('evalset', 'runs', 'now.jsonl')
                texts = {'free-001': TEXT, 'free-002': '別的'}
                turn = iter(order)

                def transcribe(_audio, _model):
                    clip = next(turn)
                    if clip == during:
                        record_delete.delete_record(self.rec, A)
                    return texts[clip]
                with mock.patch.object(tr, 'transcribe_local', side_effect=transcribe), \
                        mock.patch.object(tr, 'post_process_transcription', side_effect=str):
                    self.assertGreater(score.transcribe_clips(self.rec, records, None, run), 0)
                self.assertEqual(self.holding(END), [])
                self.assertEqual(score.read_run(run)[0], {'free-002': '別的'})


class CutShort(Folder):
    """Every operation on a file is the last one of a run once."""
    CALLS = ('open', 'replace', 'remove', 'unlink')

    def setUp(self):
        super().setUp()
        self.fill()
        self.write_rows('drafts.jsonl.bak-20261201-000000', {'wav': A, 'draft': TEXT})
        self.kept = os.path.join(self.tmp, 'as it was')
        shutil.copytree(self.rec, self.kept)
        self.before = self.tree()
        record_delete.delete_record(self.rec, A)
        self.after = self.tree()
        self.assertNotEqual(self.before, self.after)
        self.put_back()

    def put_back(self):
        shutil.rmtree(self.rec)
        shutil.copytree(self.kept, self.rec)
        self.new_run()

    @contextlib.contextmanager
    def ends_at(self, step, error):
        """The operation number `step` raises `error`; after Killed no other happens either."""
        self.count, self.hit = 0, False

        def guard(real):
            def call(*args, **kwargs):
                if self.hit and error is Killed:
                    raise Killed()
                if threading.current_thread() is threading.main_thread():
                    self.count += 1
                    if self.count == step:
                        self.hit = True
                        raise error()
                return real(*args, **kwargs)
            return call
        with contextlib.ExitStack() as stack:
            for name in self.CALLS:
                stack.enter_context(mock.patch.object(os, name, guard(getattr(os, name))))
            stack.enter_context(mock.patch.object(
                record_delete.training_exclusion, 'set_excluded',
                guard(training_exclusion.set_excluded)))
            yield

    def every_step(self, error):
        step = 0
        while True:
            step += 1
            self.put_back()
            with self.subTest(step=step), self.ends_at(step, error):
                try:
                    record_delete.delete_record(self.rec, A)
                except (Killed, OSError):
                    pass
            if not self.hit:
                break
            yield step
        self.assertGreater(step, 20, 'the control: there were steps')

    def again(self):
        """What the user does who sees it in the list after the next start. When nothing but the note is
        left, it is in no list any more, and the start itself takes the note."""
        tree = self.tree()
        tree.pop(record_delete._note_name(A), None)
        if tree == self.after:
            record_delete.finish_open_deletions(self.rec)
        else:
            self.assertIn(A, record_delete._indexed(self.rec), 'it is still in the list')
            self.new_run()
            record_delete.delete_record(self.rec, A)
        self.assertEqual(self.tree(), self.after)

    def test_deleting_again_after_the_program_was_killed_leaves_nothing(self):
        self.assertEqual([name for name, data in self.after.items() if END.encode() in data], [])
        for step in self.every_step(Killed):
            with self.subTest(step=step):
                self.again()

    @unittest.skipUnless(hasattr(os, 'fork'), 'the exception above stands for the kill there')
    def test_the_same_with_processes_that_really_end_there(self):
        """An exception still runs `finally`, and a kill does not (os._exit in the probe)."""
        results = os.path.join(self.tmp, 'killed')
        os.makedirs(results)
        probe = os.path.join(REPO, 'tests', 'fixtures', 'deletion_kill_probe.py')
        run = subprocess.run([sys.executable, probe, self.kept, A, results],
                             capture_output=True, text=True, timeout=120)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertGreater(int(run.stdout), 30, 'the control: that many were killed')
        self.assertEqual(len(os.listdir(results)), int(run.stdout))
        halves = 0
        for step in sorted(os.listdir(results), key=int):
            with self.subTest(step=step):
                self.rec = os.path.join(results, step)
                halves += any(name.endswith(('.tmp', '.tmp-delete')) for name in self.tree()
                              if name not in self.before)
                self.again()
        self.assertGreater(halves, 5, 'the control: what `finally` would have removed was there')

    def test_the_same_after_a_step_that_failed(self):
        for step in self.every_step(PermissionError):
            with self.subTest(step=step):
                self.again()

    def next_start(self):
        """What the program does by itself (#358). Before the first operation nothing is open."""
        self.new_run()
        record_delete.finish_open_deletions(self.rec)
        self.assertEqual([name for name in self.tree() if name.startswith(record_delete.NOTE_PREFIX)], [])

    def test_the_next_start_finishes_what_a_kill_or_a_failure_left(self):
        for error in (Killed, PermissionError):
            untouched = 0
            for step in self.every_step(error):
                with self.subTest(error=error, step=step):
                    self.next_start()
                    if self.tree() == self.before:
                        untouched += 1
                    else:
                        self.assertEqual(self.tree(), self.after)
            self.assertEqual(untouched, 1 if error is Killed else 0, 'only before the note is there')

    @unittest.skipUnless(hasattr(os, 'fork'), 'the exception above stands for the kill there')
    def test_the_next_start_after_processes_that_really_end_there(self):
        results = os.path.join(self.tmp, 'killed')
        os.makedirs(results)
        probe = os.path.join(REPO, 'tests', 'fixtures', 'deletion_kill_probe.py')
        run = subprocess.run([sys.executable, probe, self.kept, A, results],
                             capture_output=True, text=True, timeout=120)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertGreater(int(run.stdout), 30, 'the control: that many were killed')
        for step in sorted(os.listdir(results), key=int):
            with self.subTest(step=step):
                self.rec = os.path.join(results, step)
                self.next_start()
                # halves of rewrites go at a deletion that is later than they are (HalfOfARewrite)
                left = {name: data for name, data in self.tree().items()
                        if not name.endswith(('.tmp-delete', '.tmp')) or name in self.after}
                self.assertEqual(left, self.before if step == '1' else self.after)

    def test_a_sound_that_is_held_open_keeps_what_says_whose_it_is(self):
        real = os.remove

        def held(path, *args, **kwargs):
            if os.path.basename(path) == 'free-001.wav':
                raise PermissionError(13, 'in use', path)
            return real(path, *args, **kwargs)
        with mock.patch.object(os, 'remove', held):
            for _ in range(2):
                with self.assertRaises(PermissionError):
                    record_delete.delete_record(self.rec, A)
        self.assertEqual(self.holding(END), [os.path.join('evalset', 'drafts.jsonl'),
                                             os.path.join('evalset', 'evalset.jsonl'), 'index.tsv'])
        self.again()


class TheNoteOfAnOpenDeletion(Folder):
    """#358. What it must never do: delete something that the user has made since, or anybody else's."""

    def held(self, name):
        real = os.remove

        def remove(path, *args, **kwargs):
            if path == self.path(name):
                raise PermissionError(13, 'in use', path)
            return real(path, *args, **kwargs)
        return mock.patch.object(os, 'remove', remove)

    def fill(self):
        shutil.rmtree(self.rec)         # of the case before
        os.makedirs(self.rec)
        super().fill()

    def open_deletion(self):
        self.fill()
        with open(self.path('evalset', 'evalset.jsonl'), encoding='utf-8') as f:
            rows = [json.loads(line) for line in f]
        self.write_rows('evalset/evalset.jsonl', *({**row, 'created': '2020-01-01T00:00:00+0800'} for row in rows))
        with self.held(A), self.assertRaises(PermissionError):
            record_delete.delete_record(self.rec, A)
        note, = (name for name in self.tree() if name.startswith(record_delete.NOTE_PREFIX))
        self.new_run()
        return note

    def label(self, wav, ts):
        """A label of the correction window with this time."""
        from whisperwriter.ui import correction_panel as cpn
        with mock.patch.object(cpn, 'utc_ts', lambda: ts):
            cpn.record_edit(wav, TEXT if wav == A else 'x', '改過的')

    def assert_kept(self):
        before = self.tree()
        for name in [name for name in before if name.startswith(record_delete.NOTE_PREFIX)]:
            before.pop(name)
        for when in ('at the next start', 'nor at a later one'):
            self.assertEqual(record_delete.finish_open_deletions(self.rec), 0, when)
            self.assertEqual(self.tree(), before, when)
        self.assertIn(A, record_delete._indexed(self.rec))

    def test_it_holds_a_name_and_numbers_and_no_text(self):
        note = self.open_deletion()
        self.assertEqual(note, f'.deleting-{A}.open')
        there = json.loads(self.tree()[note])
        self.assertEqual({part: sorted(names) for part, names in there.items()}, {
            'work': ['corrections-weak.jsonl', 'corrections.jsonl', 'evalset/evalset.jsonl'],
            'choice': ['training-exclusions.jsonl'],
            'sound': ['', 'evalset', 'labeled']})
        numbers = [n for times in there['work'].values() for n in times] + [
            n for sounds in there['sound'].values() for sound in sounds for n in sound]
        self.assertEqual(len(there['sound']['']), 1, 'the one that was held')
        for number in numbers:
            self.assertIsInstance(number, (int, float, type(None)))
        for told in (A, TEXT.strip(), 'free-001'):
            self.assertNotIn(told.encode(), self.tree()[note])

    def test_what_is_still_held_waits_for_the_start_after(self):
        note = self.open_deletion()
        with self.held(A):
            self.assertEqual(record_delete.finish_open_deletions(self.rec), 0)
        self.assertIn(note, self.tree())
        self.assertEqual(record_delete.finish_open_deletions(self.rec), 1)
        self.assertEqual(self.holding(END) + self.holding(self.sound(A)), [])
        self.assertNotIn(note, self.tree())

    def test_a_recording_that_the_user_worked_on_since_is_kept(self):
        from whisperwriter.ui import correction_panel as cpn
        work = {'a correction': lambda: cpn.record_edit(A, TEXT, '改過的'),
                'verified': lambda: cpn.record_verified(A, TEXT),
                'used again': lambda: cpn.record_weak(A, TEXT),
                'a clip': lambda: store.save_clip(self.rec, kind='free', ref='x', source_wav=A),
                'no clip': lambda: store.skip_clip(self.rec, A)}
        for name, does in work.items():
            with self.subTest(name):
                self.open_deletion()
                does()
                self.assert_kept()

    def test_a_choice_about_training_since_keeps_it(self):
        """#389: left out of training, deleted, a file was held; then 「用於訓練」."""
        excluded = training_exclusion.set_excluded
        for name, before, since in (('used again', [True], [False]), ('left out', [], [True]),
                                    ('there and back', [], [True, False]), ('and there', [True], [False, True])):
            with self.subTest(name):
                self.fill()
                for choice in before:
                    excluded(self.rec, A, choice)
                with self.held(A), self.assertRaises(PermissionError):
                    record_delete.delete_record(self.rec, A)
                self.new_run()
                for choice in since:
                    excluded(self.rec, A, choice)
                self.assert_kept()

    def test_a_choice_from_before_the_deletion_and_one_about_another_do_not(self):
        for before in ([], [True], [True, False]):
            with self.subTest(before):
                self.fill()
                for choice in before:
                    training_exclusion.set_excluded(self.rec, A, choice)
                with self.held(A), self.assertRaises(PermissionError):
                    record_delete.delete_record(self.rec, A)
                self.new_run()
                training_exclusion.set_excluded(self.rec, C, True)
                self.assertEqual(record_delete.finish_open_deletions(self.rec), 1)
                self.assertEqual(self.holding(END), [])

    def test_what_the_deletion_itself_leaves_out_is_no_choice(self):
        """Its last two steps: out of training, then the line in index.tsv. That line is held, twice, or the
        program is killed between the two."""
        def held(src, dst, real=os.replace):
            if os.path.basename(dst) == 'index.tsv':
                raise PermissionError(13, 'in use', dst)
            return real(src, dst)
        for name in ('held', 'killed'):
            with self.subTest(name):
                self.fill()
                if name == 'killed':
                    self.killed('replace', 'index.tsv')
                else:
                    with mock.patch.object(os, 'replace', held):
                        with self.assertRaises(PermissionError):
                            record_delete.delete_record(self.rec, A)
                        self.new_run()
                        self.assertEqual(record_delete.finish_open_deletions(self.rec), 0)
                self.assertIn(A, record_delete._indexed(self.rec), 'control')
                self.assertEqual(record_delete.finish_open_deletions(self.rec), 1)
                self.assertEqual(self.holding(END), [])

    def killed(self, before_op, name):
        """The deletion ends for good right before `before_op` of the file `name`."""
        real = getattr(os, before_op)

        def call(*args, **kwargs):
            if os.path.basename(args[-1] if before_op == 'replace' else args[0]) == name:
                raise Killed()
            return real(*args, **kwargs)
        with mock.patch.object(os, before_op, call), self.assertRaises(Killed):
            record_delete.delete_record(self.rec, A)
        self.new_run()

    def test_the_clock_went_back_before_the_user_labelled_it_again(self):
        """Also when the program was killed, and the rows of the old labels are still there, or gone."""
        old, hour_ago = '2026-12-25T10:00:00+00:00', '2026-12-25T09:00:00+00:00'
        for what, op, name in (('sound held', None, None), ('killed at the sound', 'remove', A),
                               ('killed after the labels', 'replace', 'decode.jsonl')):
            for again in (hour_ago, old):
                if again == old and name == 'decode.jsonl':
                    continue        # one label of that second went, one came: see the docstring of _work_on
                with self.subTest(what, again=again):
                    self.fill()
                    self.label(A, old)
                    if op is None:
                        with self.held(A), self.assertRaises(PermissionError):
                            record_delete.delete_record(self.rec, A)
                        self.new_run()
                    else:
                        self.killed(op, name)
                    self.label(A, again)
                    self.assert_kept()
                    shutil.rmtree(self.rec)
                    os.makedirs(self.rec)

    def test_a_label_of_the_same_second_as_the_one_that_has_gone(self):
        """After a deletion that failed, the note tells what is left, so that this can be told apart."""
        ts, real = '2026-12-25T10:00:00+00:00', os.replace
        for held in ('sessions.tsv', 'index.tsv'):
            with self.subTest(held):
                self.fill()
                self.write_rows('corrections.jsonl')
                self.label(A, ts)

                def replace(src, dst):
                    if os.path.basename(dst) == held:
                        raise PermissionError(13, 'in use', dst)
                    return real(src, dst)
                with mock.patch.object(os, 'replace', replace), self.assertRaises(PermissionError):
                    record_delete.delete_record(self.rec, A)
                self.assertNotIn('corrections.jsonl', self.holding(A), 'the control: it has gone')
                self.label(A, ts)
                self.assert_kept()

    def test_a_label_that_comes_while_the_deletion_fails_is_no_old_one(self):
        """bin/whisper-review saves one after its file was rewritten and before the deletion gives up: the
        note that is written again must not take it for one that was there."""
        ts = '2026-12-25T10:00:00+00:00'
        for start, where, last in ((start, *step) for step in ((decode_log, 'prune'), (record_delete, '_scrub_index'))
                                   for start in (False, True)):     # the user's deletion, and that of a start
            with self.subTest(last, start=start):
                self.fill()
                self.label(A, ts)
                if start:
                    self.killed('remove', A)

                def fails(*_args):
                    self.label(A, '2026-12-25T10:00:07+00:00')
                    raise PermissionError(13, 'in use')
                with mock.patch.object(where, last, fails):
                    if start:
                        self.assertEqual(record_delete.finish_open_deletions(self.rec), 0)
                    else:
                        with self.assertRaises(PermissionError):
                            record_delete.delete_record(self.rec, A)
                self.assertIn('corrections.jsonl', self.holding(A), 'the control')
                self.assert_kept()

    def test_a_label_that_comes_between_the_look_and_the_deletion_of_a_start(self):
        """The note says what was there when the user deleted, not when a start tried again."""
        self.fill()
        self.killed('remove', A)
        real = record_delete.delete_record

        def late(*args, **kwargs):
            self.label(A, '2026-12-25T10:00:07+00:00')
            return real(*args, **kwargs)

        def replace(src, dst, real=os.replace):
            if os.path.basename(dst) == 'corrections.jsonl':
                raise PermissionError(13, 'in use', dst)
            return real(src, dst)
        with mock.patch.object(record_delete, 'delete_record', late), mock.patch.object(os, 'replace', replace):
            self.assertEqual(record_delete.finish_open_deletions(self.rec), 0)
        self.assert_kept()

    def test_the_time_of_a_label_is_the_same_number_in_every_time_zone(self):
        """A computer that travels between the deletion and the next start."""
        self.assertEqual([record_delete._seconds(when) for when in (
            '2026-01-01T00:00:00', '2026-01-01T08:00:00+0800', 'x', None, 5)], [1767225600] * 2 + [None] * 3)

    def test_labels_that_were_there_when_it_was_deleted_do_not_keep_it(self):
        """Whatever their time says, and those of others say nothing."""
        for op, name in (('remove', A), ('replace', 'decode.jsonl')):
            with self.subTest(name):
                self.fill()
                for ts in ('2020-01-01T00:00:00+00:00', '2999-01-01T00:00:00+00:00', 'no time'):
                    self.label(A, ts)
                self.killed(op, name)
                self.label(C, '2999-01-01T00:00:00+00:00')
                self.assertEqual(record_delete.finish_open_deletions(self.rec), 1)
                self.assertEqual(self.holding(END) + self.holding(record_delete.NOTE_PREFIX), [])
                self.assertFalse(os.path.exists(self.path(record_delete._note_name(A))))

    def test_a_sound_that_was_put_back_is_kept(self):
        """From a backup, after a deletion that was cut short: with a time of its own, and, when the deletion
        had failed and not been killed, also with the very bytes and time that it had."""
        clip = os.path.join('evalset', 'free-001.wav')      # its row stays as long as a sound is there
        for name in (A, os.path.join('labeled', A), clip):
            for same in (False, True):
                with self.subTest(name, same=same):
                    self.fill()
                    path, kept = self.path(name), os.path.join(self.tmp, 'backup.wav')
                    shutil.copy2(path, kept)

                    def replace(src, dst, real=os.replace):
                        if os.path.basename(dst) == 'sessions.tsv':
                            raise PermissionError(13, 'in use', dst)
                        return real(src, dst)
                    with self.held(A) if name == clip else mock.patch.object(os, 'replace', replace), \
                            self.assertRaises(PermissionError):
                        record_delete.delete_record(self.rec, A)
                    self.assertFalse(os.path.exists(path), 'the control')
                    shutil.copy2(kept, path)
                    if not same:
                        os.utime(path, (1, 1))
                    self.assert_kept()

    def test_another_sound_in_the_place_of_the_old_one_is_kept(self):
        """The program was killed before the sound went; one as long as it, with another time, is there now."""
        for name in (A, os.path.join('labeled', A), os.path.join('evalset', 'free-001.wav')):
            with self.subTest(name):
                self.fill()
                self.killed('remove', A)
                os.remove(self.path(name))          # it can be a hard link of the others
                with open(self.path(name), 'wb') as f:
                    f.write(b'\0' * os.path.getsize(self.path(C)))
                os.utime(self.path(name), (1, 1))
                self.assert_kept()

    def test_a_note_that_cannot_be_read_now_waits(self):
        """Held for a moment is not empty: the deletion was forgotten without a word."""
        import builtins
        note, real = self.open_deletion(), builtins.open

        def held(path, *args, **kwargs):
            if path == self.path(note):
                raise PermissionError(13, 'in use', path)
            return real(path, *args, **kwargs)
        before = self.tree()
        with mock.patch.object(builtins, 'open', held):
            self.assertEqual(record_delete.finish_open_deletions(self.rec), 0)
        self.assertEqual(self.tree(), before)
        self.assertEqual(record_delete.finish_open_deletions(self.rec), 1)
        self.assertEqual(self.holding(END), [])

    def test_when_it_cannot_be_decided_the_recording_is_kept(self):
        """An empty note is one of an earlier version, or of a kill in the middle of writing it."""
        for content in (b'', b'{"corrections.jsonl": [', b'[]', b'null', b'{}', b'\xff',
                        b'{"evalset/evalset.jsonl": 1, "corrections.jsonl": 1, "corrections-weak.jsonl": 1}'):
            with self.subTest(content):
                note = self.open_deletion()
                with open(self.path(note), 'wb') as f:
                    f.write(content)
                self.assert_kept()

    def test_it_is_kept_when_the_labels_could_not_be_read_as_it_was_deleted(self):
        import builtins
        real = builtins.open

        def held(path, *args, **kwargs):
            if path == self.path('corrections.jsonl'):
                raise PermissionError(13, 'in use', path)
            return real(path, *args, **kwargs)
        for labelled in (True, False):
            with self.subTest(labelled=labelled):
                self.fill()
                if not labelled:
                    for name in ('corrections.jsonl', 'corrections-weak.jsonl', 'evalset/evalset.jsonl'):
                        self.write_rows(name)
                with mock.patch.object(builtins, 'open', held), self.assertRaises(PermissionError):
                    record_delete.delete_record(self.rec, A)
                self.assert_kept()

    def test_a_label_file_that_is_torn_or_gone(self):
        def torn():
            with open(self.path('corrections.jsonl'), 'ab') as f:
                f.write(b'{"wav": "' + A.encode() + b'", "corr')
        for name, does in {'torn': torn, 'gone': lambda: os.remove(self.path('corrections.jsonl'))}.items():
            with self.subTest(name):
                self.fill()
                self.killed('remove', A)
                does()
                self.assert_kept()

    def test_a_note_of_a_recording_that_is_in_no_list_removes_nothing_but_itself(self):
        self.fill()
        for wav in (A, '20261201-100012-009.wav'):
            with self.subTest(wav):
                record_delete.delete_record(self.rec, A)
                before = self.tree()
                self.write(record_delete._note_name(wav), '')
                self.assertEqual(record_delete.finish_open_deletions(self.rec), 0)
                self.assertEqual(self.tree(), before)

    def test_without_a_readable_index_nothing_happens(self):
        note = self.open_deletion()
        os.rename(self.path('index.tsv'), self.path('kept'))
        os.mkdir(self.path('index.tsv'))
        before = self.tree()
        self.assertEqual(record_delete.finish_open_deletions(self.rec), 0)
        self.assertEqual(self.tree(), before)
        self.assertIn(note, before)

    def test_labels_that_cannot_be_read_stop_it_until_the_next_start(self):
        """Nothing says then whether the user has worked on it since. The file is held, or gets held
        at any later look, or breaks in the middle of the read."""
        import builtins

        class Breaks:
            def __init__(self, f):
                self.f = f

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                self.f.close()

            def read(self, *_args):
                raise OSError(5, 'Input/output error')
            readlines = __iter__ = read

        for name in ('corrections.jsonl', 'corrections-weak.jsonl', os.path.join('evalset', 'evalset.jsonl'),
                     'index.tsv'):
            for how in (1, 2, 3, 'read'):
                with self.subTest(name, how=how):
                    note, real, looks = self.open_deletion(), builtins.open, []
                    if name.startswith('corr'):
                        from whisperwriter.ui import correction_panel as cpn
                        (cpn.record_edit if name == 'corrections.jsonl' else
                         lambda wav, text, _new: cpn.record_weak(wav, text))(A, TEXT, '改過的')
                    elif name != 'index.tsv':
                        store.save_clip(self.rec, kind='free', ref='x', source_wav=A)

                    def held(path, *args, **kwargs):
                        if path != self.path(name):
                            return real(path, *args, **kwargs)
                        looks.append(path)
                        if how == 'read':
                            return Breaks(real(path, *args, **kwargs))
                        if len(looks) >= how:
                            raise PermissionError(13, 'in use', path)
                        return real(path, *args, **kwargs)
                    before = self.tree()
                    with mock.patch.object(builtins, 'open', held):
                        self.assertEqual(record_delete.finish_open_deletions(self.rec), 0)
                    self.assertTrue(looks, 'the control')
                    if name == 'index.tsv' and how in (2, 3):
                        pass        # it was read, and what is held later stops the deletion itself
                    else:
                        after = self.tree()
                        if how in (2, 3):
                            before.pop(note), after.pop(note, None)     # it was read once: kept
                        self.assertEqual(after, before)
                    self.assertIn(A, record_delete._indexed(self.rec))
                    shutil.rmtree(self.rec)
                    os.makedirs(self.rec)

    def test_one_that_breaks_does_not_stop_the_others(self):
        self.open_deletion()
        with self.held(B), self.assertRaises(PermissionError):
            record_delete.delete_record(self.rec, B)
        self.assertLess(A, B, 'the one that breaks is the first')
        real = record_delete.delete_record

        def breaks(rec_dir, wav, *args):
            if wav == A:
                raise ValueError('something else')
            return real(rec_dir, wav, *args)
        with mock.patch.object(record_delete, 'delete_record', breaks):
            self.assertEqual(record_delete.finish_open_deletions(self.rec), 1)
        indexed = record_delete._indexed(self.rec)
        self.assertEqual((A in indexed, B in indexed), (True, False))

    def test_a_damaged_row_with_a_name_that_no_file_can_have(self):
        self.fill()
        with open(self.path('evalset', 'evalset.jsonl'), 'a', encoding='utf-8') as f:
            f.write(json.dumps({'id': 'free-009', 'wav': 'a\0b.wav', 'source_wav': A, 'created': None}) + '\n')
        record_delete.delete_record(self.rec, A)
        self.assertEqual(self.holding(END) + self.holding(self.sound(A)), [])
        self.assertNotIn(os.path.join('evalset', 'evalset.jsonl'), self.holding(A))

    def test_names_that_are_no_recording_are_left_alone(self):
        self.fill()
        for name in ('.deleting-notes.txt.open', '.deleting-.open', '.deleting-..wav', '.deleting-x.wav'):
            self.write(name, 'the user made it')
        before = self.tree()
        self.assertEqual(record_delete.finish_open_deletions(self.rec), 0)
        self.assertEqual(self.tree(), before)

    def test_a_disk_that_takes_no_note_does_not_stop_the_deletion(self):
        self.fill()
        real = os.open

        def full(path, *args, **kwargs):
            if record_delete.NOTE_PREFIX in str(path):
                raise OSError(28, 'No space left on device')
            return real(path, *args, **kwargs)
        with mock.patch.object(os, 'open', full):
            record_delete.delete_record(self.rec, A)
        self.assertEqual(self.holding(END), [])

    def test_a_recording_is_not_counted_twice_by_the_clean_up(self):
        """The clean-up to the number of recordings looks at the names that end in .wav."""
        self.open_deletion()
        tr.save_recording(np.ones(160, np.int16), 6)
        self.assertTrue(all(os.path.exists(self.path(wav)) for wav in (A, B, C, D, E)))


class WhatCannotBeLookedAt(Folder):
    """#358: "it could not be read" is not "there is nothing". Each file and folder that the deletion looks at
    is held for one look, at any of its looks: then the deletion says that it failed, or nothing is left."""

    def once(self, name, look):
        """The file or folder `name` cannot be read at look number `look`, and can be before and after."""
        import builtins
        path, looks = self.path(name) if name else self.rec, [0]

        def guard(real):
            def call(target, *args, **kwargs):
                if os.path.abspath(str(target)) == path and 'w' not in ''.join(a for a in args if isinstance(a, str)):
                    looks[0] += 1
                    if looks[0] == look:
                        raise PermissionError(13, 'in use', target)
                return real(target, *args, **kwargs)
            return call
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(builtins, 'open', guard(builtins.open)))
        stack.enter_context(mock.patch.object(os, 'listdir', guard(os.listdir)))
        return stack, looks

    def test_one_look_that_fails(self):
        self.fill()
        self.write_rows('drafts.jsonl.bak-20261201-000000', {'wav': A, 'draft': TEXT})
        names = ['', 'evalset', os.path.join('evalset', 'runs')] + sorted(
            name for name in self.tree() if name.endswith(('.jsonl', '.tsv')) or '.bak-' in name)
        self.assertGreater(len(names), 10, 'the control')
        failed = 0
        for name in names:
            look = 0
            while True:
                look += 1
                shutil.rmtree(self.rec)
                os.makedirs(self.rec)
                self.new_run()
                self.fill()
                self.write_rows('drafts.jsonl.bak-20261201-000000', {'wav': A, 'draft': TEXT})
                stack, looks = self.once(name, look)
                with self.subTest(name or 'the folder', look=look):
                    with stack:
                        try:
                            record_delete.delete_record(self.rec, A)
                            told = False
                        except PermissionError:
                            told = True
                    looked = looks[0]
                    if told:
                        failed += 1
                        self.assertIn(A, record_delete._indexed(self.rec), 'still in the list')
                        record_delete.delete_record(self.rec, A)
                    self.assertEqual(self.holding(END) + self.holding(self.sound(A)), [])
                if looked < look:
                    break
        self.assertGreater(failed, 10, 'the control')


class TheNumberOfAClip(Folder):
    """#358: the number of an evaluation clip can be given again. The clip that has it then belongs to
    another recording, whatever a deletion that is still open knew of the old one."""

    def backup_held(self):
        real = os.replace

        def replace(src, dst):
            if dst.endswith('.bak-20261130-000000'):
                raise PermissionError(13, 'in use', dst)
            return real(src, dst)
        return mock.patch.object(os, 'replace', replace)

    def half_deleted(self):
        """A is deleted while another program holds a backup of evalset.jsonl open."""
        self.fill()
        for name in os.listdir(self.path('evalset', 'runs')):
            os.remove(self.path('evalset', 'runs', name))
        self.write_rows('evalset/evalset.jsonl.bak-20261130-000000',
                        {'id': 'free-001', 'wav': 'free-001.wav', 'source_wav': A, 'ref': TEXT})
        self.write_rows('evalset/evalset.jsonl', {'id': 'free-001', 'wav': 'free-001.wav', 'source_wav': A,
                                                  'ref': TEXT})
        os.remove(self.path('evalset', 'free-002.wav'))
        with self.backup_held(), self.assertRaises(PermissionError):
            record_delete.delete_record(self.rec, A)
        self.assertFalse(os.path.exists(self.path('evalset', 'free-001.wav')))

    def test_it_is_not_given_again_while_the_deletion_is_open(self):
        self.half_deleted()
        clip = store.save_clip(self.rec, kind='free', ref='別的', source_wav=D)
        self.assertNotEqual(clip['id'], 'free-001')

    def test_the_file_itself_is_the_last_one_that_is_rewritten(self):
        """Also after what a killed tool has left, whose name sorts before it."""
        self.fill()
        others = ('.evalset-abc.tmp', 'evalset.jsonl.bak-1', 'evalset.jsonl.tmp-normalize')
        for name in others:
            shutil.copy2(self.path('evalset', 'evalset.jsonl'), self.path('evalset', name))
            os.utime(self.path('evalset', name), (1, 1))
        real, order = record_delete._rewrite, []

        def rewrite(path, transform):
            order.append(os.path.basename(path))
            return real(path, transform)
        with mock.patch.object(record_delete, '_rewrite', rewrite):
            record_delete.delete_record(self.rec, A)
        order = [name for name in order if 'evalset' in name]
        self.assertEqual(sorted(order[:-1]), sorted(others))
        self.assertEqual(order[-1], 'evalset.jsonl')

    def test_rows_that_cannot_be_read_stay_with_their_clip(self):
        """Without them nothing says which clip is the recording's: it would lie there for ever."""
        import builtins
        self.fill()
        real, looks = builtins.open, []

        def held(path, *args, **kwargs):
            if path == self.path('evalset', 'evalset.jsonl') and 'b' not in ''.join(map(str, args)):
                looks.append(path)
                raise PermissionError(13, 'in use', path)
            return real(path, *args, **kwargs)
        with mock.patch.object(builtins, 'open', held), self.assertRaises(PermissionError):
            record_delete.delete_record(self.rec, A)
        self.assertEqual(len(looks), 1, 'the control')
        self.assertIn(os.path.join('evalset', 'evalset.jsonl'), self.holding(A))
        self.new_run()
        # nothing has happened: the user is told, and deletes it again
        self.assertEqual(record_delete.finish_open_deletions(self.rec), 0)
        self.assertIn(os.path.join('evalset', 'free-001.wav'), self.holding(self.sound(A)))
        record_delete.delete_record(self.rec, A)
        self.assertEqual(self.holding(END) + self.holding(self.sound(A)), [])

    def test_a_clip_that_has_it_all_the_same_stays_byte_for_byte(self):
        self.half_deleted()
        self.write_rows('evalset/evalset.jsonl', {'id': 'free-001', 'wav': 'free-001.wav', 'source_wav': D,
                                                  'ref': '別的'})       # as an earlier version left it
        os.link(self.path(D), self.path('evalset', 'free-001.wav'))
        self.write_rows('evalset/runs/new.jsonl', {'id': 'free-001', 'hyp': '別的', 'raw': '別的'})
        before = {name: data for name, data in self.tree().items()
                  if name.startswith('evalset') and '.bak-' not in name and 'drafts' not in name}
        self.assertEqual(len(before), 3, 'the control')
        record_delete.delete_record(self.rec, A)
        after = self.tree()
        self.assertEqual({name: after.get(name) for name in before}, before)
        self.assertEqual(self.holding(END), [])


class HalfOfARewrite(Folder):
    """The temporary file of a rewrite that was killed holds the text of the other records."""
    NAMES = ('index.tsv.tmp-delete', 'evalset/evalset.jsonl.tmp-delete',
             'evalset/runs/one.jsonl.tmp-delete', 'decode.jsonl.tmp', 'prompts.jsonl.tmp')

    def test_that_of_an_earlier_run_goes_and_a_newer_one_stays(self):
        for age, stays in ((-60, []), (60, sorted(map(os.path.normpath, self.NAMES)))):
            with self.subTest(age):
                self.fill()
                for name in (*self.NAMES, 'notes.tmp', 'transcript.json.tmp'):
                    self.write(name, 'half of it')
                    when = record_delete._STARTED + age
                    os.utime(self.path(name), (when, when))
                # one of ours that this deletion writes is used up by it
                with mock.patch.object(record_delete, '_rewrite', return_value=0), \
                        mock.patch.object(decode_log, 'prune', return_value=0):
                    record_delete.delete_record(self.rec, A)
                self.assertEqual(self.holding('half of it'),
                                 sorted([*stays, 'notes.tmp', 'transcript.json.tmp']))
                shutil.rmtree(self.rec)
                os.makedirs(self.rec)


class SomebodyWritesInTheMiddle(Folder):
    """#378: a program that takes no lock adds a label while the deletion writes the file again, between
    its reading and the rename."""

    def adds(self, times):
        """Before the second look at the file (the one right before the rename), `times` times."""
        path, real, looks, new = self.path('corrections.jsonl'), record_delete._read_stat, [], []

        def look(looked):
            if looked == path:
                looks.append(looked)
                if len(looks) % 2 == 0 and len(new) < times:
                    new.append(json.dumps({'wav': C, 'corrected': f'new {len(new)}'}).encode() + b'\n')
                    with open(path, 'ab') as f:
                        f.write(new[-1])
            return real(looked)
        return new, mock.patch.object(record_delete, '_read_stat', look)

    def test_the_new_label_stays_and_the_deleted_one_goes(self):
        self.fill()
        new, adding = self.adds(2)
        with adding:
            record_delete.delete_record(self.rec, A)
        self.assertEqual(len(new), 2, 'control: two came in the middle')
        for line in new:
            self.assertEqual(self.holding(line), ['corrections.jsonl'])
        self.assertEqual(self.holding(END), [])

    def test_one_that_never_stops_is_an_error_and_loses_nothing(self):
        self.fill()
        before = self.tree()['corrections.jsonl']
        new, adding = self.adds(1000)
        with adding, self.assertRaises(record_delete.FileChanged):
            record_delete.delete_record(self.rec, A)
        self.assertEqual(self.tree()['corrections.jsonl'], before + b''.join(new))
        self.assertIn('index.tsv', self.holding(A), 'it is still in the list')
        self.assertFalse([name for name in self.tree() if name.endswith(record_delete.TMP_SUFFIX)])


@unittest.skipUnless(os.path.isdir('/proc/self/fd'), 'it looks there for the files that are open')
class AsOnWindows(Folder):
    """#378: Windows does not replace a file that is open, and there the program takes no lock."""

    def test_no_file_is_open_when_it_is_replaced(self):
        self.fill()
        real, replaced = os.replace, []

        def is_open(path):
            for number in os.listdir('/proc/self/fd'):
                with contextlib.suppress(OSError):      # (that of the listing itself has gone)
                    if os.path.samefile(f'/proc/self/fd/{number}', path):
                        return True
            return False

        def replace(source, target):
            if is_open(target):
                raise PermissionError(13, 'in use', target)
            replaced.append(os.path.basename(target))
            return real(source, target)
        with open(self.path('index.tsv'), 'rb'), self.assertRaises(PermissionError):
            replace(self.path('index.tsv'), self.path('index.tsv'))         # control: it sees an open one
        with mock.patch.object(line_files, 'LOCKS', False), mock.patch.object(os, 'replace', replace):
            record_delete.delete_record(self.rec, A)
        self.assertIn('index.tsv', replaced)
        self.assertIn('corrections.jsonl', replaced)
        self.assertEqual(self.holding(END), [])


class AToolThatIsWriting(Folder):
    """The temporary file of tools/refresh_drafts.py or tools/normalize_labels.py while it runs."""

    def test_it_is_left_alone_and_an_old_one_is_cleaned(self):
        for name in ('.drafts-abc.tmp', 'corrections.jsonl.tmp-normalize'):
            for age, cleaned in ((60, False), (-60, True)):
                with self.subTest(name, age=age):
                    shutil.rmtree(self.rec)
                    os.makedirs(self.rec)
                    self.fill()
                    when = record_delete._STARTED + age
                    os.utime(self.path(name), (when, when))
                    before, inode = self.tree()[name], os.stat(self.path(name)).st_ino
                    record_delete.delete_record(self.rec, A)
                    self.assertEqual(self.tree()[name] != before, cleaned)
                    if not cleaned:
                        self.assertEqual(os.stat(self.path(name)).st_ino, inode)


@unittest.skipIf(sys.platform == 'win32', 'the tool is a script for Linux (fcntl)')
class AToolThatMakesDrafts(Folder):
    """tools/refresh_drafts.py has decoded a recording, or has its old draft, when it is deleted."""
    ENGINE = '''
import os, sys, types
sys.path.insert(0, {src!r})
from whisperwriter import record_delete
class WhisperModel:
    def __init__(self, *_args, **_more):
        pass
    def transcribe(self, path, **_more):
        folder, name = os.path.split(path)
        if name == {last!r}:
            for wav in {gone!r}:
                record_delete.delete_record(folder, wav)
        text = {texts!r}[name]
        return [types.SimpleNamespace(text=text, avg_logprob=0.0, compression_ratio=1.0, no_speech_prob=0.0)], \\
            types.SimpleNamespace(duration=1.0)
'''

    def test_the_text_does_not_come_back(self):
        texts = {wav: f'文字{number}號' for number, wav in enumerate((A, C, D, B))}
        for wav in texts:
            self.write_wav(wav)
        self.write('index.tsv', ''.join(f'{wav}\t1.00\t{text}\n' for wav, text in texts.items()))
        self.write_rows('drafts.jsonl', {'wav': A, 'draft': texts[A]}, {'wav': B, 'draft': texts[B]})
        fake = os.path.join(self.tmp, 'fake')
        os.makedirs(fake)
        with open(os.path.join(fake, 'faster_whisper.py'), 'w', encoding='utf-8') as f:
            f.write(self.ENGINE.format(src=os.path.join(REPO, 'src'), last=D, gone=[A, C], texts=texts))
        config = os.path.join(self.tmp, 'config.yaml')
        with open(config, 'w', encoding='utf-8') as f:
            f.write('{}\n')
        run = subprocess.run(
            [sys.executable, os.path.join(REPO, 'tools', 'refresh_drafts.py')], capture_output=True, text=True,
            timeout=120, env={**os.environ, 'PYTHONPATH': fake, 'PATH': fake, 'WHISPER_REFRESH_AUDIO_DIR': self.rec,
                              'WHISPER_REFRESH_DRAFTS': self.path('drafts.jsonl'), 'WHISPER_REFRESH_CONFIG': config,
                              'WHISPER_REFRESH_LOCK': os.path.join(self.tmp, 'lock')})
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn(C, run.stdout, 'the control: it was decoded')
        self.assertEqual(self.holding(texts[A]) + self.holding(texts[C]), [])
        with open(self.path('drafts.jsonl'), encoding='utf-8') as f:
            self.assertEqual({row['wav']: row['draft'] for row in map(json.loads, f)},
                             {D: texts[D], B: texts[B]})


class TheNeighbours(Folder):
    """#354: never more than what belongs to the deleted recording."""

    def check(self, *gone):
        before = self.tree()
        for wav in gone:
            record_delete.delete_record(self.rec, wav)
        after = self.tree()
        ids = {A: 'free-001', C: 'free-002'}
        mine = [*(wav.encode() for wav in gone), *(f'"{ids[wav]}"'.encode() for wav in gone if wav in ids)]
        for name, data in before.items():
            if name.endswith('.wav'):
                if os.path.basename(name) in (*gone, *(ids.get(wav, '') + '.wav' for wav in gone)):
                    self.assertNotIn(name, after)
                else:
                    self.assertEqual(after[name], data, name)
            elif name not in ('sessions.tsv', 'prompts.jsonl'):     # `contexts` and the test above
                kept = [line for line in data.split(b'\n') if not any(one in line for one in mine)]
                self.assertEqual(after[name].split(b'\n'), kept or [b''], name)
        self.assertEqual(set(after) - set(before), {training_exclusion.EXCLUSIONS_FILE})

    def test_one_recording(self):
        self.fill()
        self.check(A)
        self.assertEqual(self.contexts(), {E: '', C: '', D: '第三段說的是別的事 ', B: '抽屜 '})

    def test_a_group_one_after_the_other(self):
        for order in ((A, E, C), (C, E, A)):
            with self.subTest(order):
                self.fill()
                self.check(*order)
                self.assertEqual(self.contexts(), {D: '', B: '抽屜 '})
                self.assertEqual(self.holding(END) + self.holding('第三段') + self.holding(self.sound(C)), [])
                shutil.rmtree(self.rec)
                os.makedirs(self.rec)
                self.new_run()

    def test_by_age(self):
        """The oldest go when there are more than the user keeps: the sound and its decode row. The text
        stays in the list, and a clip that was labelled or taken into the evaluation set too."""
        self.fill()
        before = self.tree()
        new = tr.save_recording(np.ones(160, np.int16), 4)      # five are there: A and E go
        after = self.tree()
        self.assertEqual(self.holding(self.sound(E)), [])
        self.assertEqual({n for n in before if n not in after}, {A, E})
        self.assertEqual({n for n in after if n not in before}, {new})
        self.assertEqual({n for n in after if n in before and after[n] != before[n]}, set())


class OneFileThatCannotBeRemoved(Folder):
    """The clean-up to the number of recordings that the user keeps."""
    OLD = [f'20261101-00000{n}-000.wav' for n in range(6)]

    def save(self):
        real = os.remove

        def held(path, *args, **kwargs):
            if os.path.basename(path) == self.OLD[0] and self.held:
                raise PermissionError(13, 'in use', path)
            return real(path, *args, **kwargs)
        with mock.patch.object(os, 'remove', held), contextlib.redirect_stdout(self.said):
            return tr.save_recording(np.zeros(160, np.int16), 3)

    def test_the_others_go_and_it_is_tried_again(self):
        for wav in self.OLD:
            self.write_wav(wav)
            decode_log.record(self.rec, wav, {})
        self.held, self.said = True, io.StringIO()
        with mock.patch.object(tr, '_say', lambda text: self.said.write(text + '\n')):
            first = self.save()
            self.assertEqual(sorted(n for n in os.listdir(self.rec) if n.endswith('.wav')),
                             [self.OLD[0], *self.OLD[4:], first])
            rows = [obj['wav'] for _line, obj in decode_log._read_jsonl(self.path('decode.jsonl'))]
            self.assertEqual(rows, [self.OLD[0], *self.OLD[4:]])
            for _ in range(3):
                self.save()
            self.assertEqual(self.said.getvalue().count(self.OLD[0]), 1, 'said once')
            self.assertEqual(len([n for n in os.listdir(self.rec) if n.endswith('.wav')]), 4)
            self.held = False
            self.save()
        self.assertFalse(os.path.exists(self.path(self.OLD[0])))
        self.assertEqual(len([n for n in os.listdir(self.rec) if n.endswith('.wav')]), 3)


class RowsThatCannotBeRewritten(Folder):
    """#358: the old recordings are gone, and decode.jsonl is held open in that moment."""
    OLD = [f'20261101-00000{n}-000.wav' for n in range(4)]

    def rows(self, name='decode.jsonl', key='wav'):
        return [obj[key] for _line, obj in decode_log._read_jsonl(self.path(name))]

    def test_the_next_recording_tries_again(self):
        for wav in self.OLD:
            self.write_wav(wav)
            decode_log.record(self.rec, wav, {}, hotwords=f'詞 {wav}')
        with mock.patch.object(tr, '_say') as said, \
                mock.patch.object(decode_log, '_rewrite', side_effect=PermissionError(13, 'in use')):
            tr.save_recording(np.zeros(160, np.int16), 3)
            tr.save_recording(np.zeros(160, np.int16), 3)
        self.assertEqual(said.call_count, 2)
        self.assertEqual(self.rows(), self.OLD, 'the control: nothing was written')
        tr.save_recording(np.zeros(160, np.int16), 3)
        self.assertEqual(self.rows(), [])
        self.assertEqual(self.rows('prompts.jsonl', 'text'), [])
        self.assertEqual(tr._rows_left, {})


class TheRealFolders(Folder):
    def test_a_run_works_in_the_temporary_folder(self):
        self.assertEqual(app_paths.recordings_dir(), self.rec)
        self.assertTrue(os.path.realpath(self.rec).startswith(os.path.realpath(tempfile.gettempdir())))
        self.assertTrue(os.environ['HOME'].startswith(os.environ['WW_TEST_SANDBOX']))


if __name__ == '__main__':
    unittest.main()
