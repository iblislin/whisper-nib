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
import re
import shutil
import tempfile
import threading
import unittest
import wave
from unittest import mock

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.dont_write_bytecode = True

from whisperwriter import app_paths, decode_log, main, record_delete, training_exclusion  # noqa: E402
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
TS = re.compile(rb'"ts": "[^"]*"')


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
                    out[os.path.relpath(path, self.rec)] = TS.sub(b'"ts": 0', f.read())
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

    def finish(self, how):
        self.new_run()
        how()
        return self.tree()

    def test_a_killed_program_finishes_at_its_next_start(self):
        for step in self.every_step(Killed):
            with self.subTest(step=step):
                begun = os.path.exists(record_delete._note_path(self.rec, A))
                if not begun and self.tree() == self.after:
                    continue                    # the note was the last thing to go
                left = self.finish(lambda: record_delete.finish_open_deletions(self.rec))
                self.assertEqual(left, self.after if begun else self.before)

    def test_or_at_the_next_deletion(self):
        record_delete.delete_record(self.rec, A)
        record_delete.delete_record(self.rec, D)
        both = self.tree()
        for step in self.every_step(Killed):
            if os.path.exists(record_delete._note_path(self.rec, A)):
                with self.subTest(step=step):
                    left = self.finish(lambda: record_delete.delete_record(self.rec, D))
                    # the two names can stand in the other order there
                    self.assertEqual(training_exclusion.excluded_wavs(self.rec), {A, D})
                    left[training_exclusion.EXCLUSIONS_FILE] = both[training_exclusion.EXCLUSIONS_FILE]
                    self.assertEqual(left, both)

    def test_a_step_that_fails_is_tried_again(self):
        for step in self.every_step(PermissionError):
            with self.subTest(step=step):
                left = self.tree()
                left.pop(os.path.basename(record_delete._note_path(self.rec, A)), None)
                if left != self.after:
                    self.assertIn(A, record_delete._indexed(self.rec), 'it is still in the list')
                left = self.finish(lambda: record_delete.finish_open_deletions(self.rec))
                self.assertEqual(left, self.after)

    def test_a_sound_that_is_held_open_does_not_keep_the_texts(self):
        real = os.remove

        def held(path, *args, **kwargs):
            if os.path.basename(path) == 'free-001.wav':
                raise PermissionError(13, 'in use', path)
            return real(path, *args, **kwargs)
        with mock.patch.object(os, 'remove', held):
            for _ in range(2):          # the second time the rows that named the clip are gone
                with self.assertRaises(PermissionError):
                    record_delete.delete_record(self.rec, A)
            self.assertEqual(self.holding(END), ['index.tsv'])
            self.assertEqual(record_delete.finish_open_deletions(self.rec), 1)
        self.assertEqual(record_delete.finish_open_deletions(self.rec), 0)
        self.assertEqual(self.tree(), self.after)

    def test_a_note_holds_no_text(self):
        with self.ends_at(6, Killed), contextlib.suppress(Killed):
            record_delete.delete_record(self.rec, A)
        with open(record_delete._note_path(self.rec, A), encoding='utf-8') as f:
            self.assertEqual(json.load(f), {'segment': [SESSION, 1], 'ids': ['free-001'],
                                            'clips': ['free-001.wav']})

    def test_a_strange_note_reaches_nothing_else(self):
        outside = os.path.join(self.tmp, 'outside.wav')
        shutil.copy(self.path(B), outside)
        self.write_rows('.deleting-..json', {})
        self.write_rows('.deleting-notes.txt.json', {})
        self.write('.deleting-' + A + '.json', json.dumps(
            {'segment': 5, 'ids': [1, None], 'clips': ['../../outside.wav', '..', 7]}))
        record_delete.finish_open_deletions(self.rec)
        self.assertTrue(os.path.exists(outside))
        self.assertTrue(os.path.exists(self.path(B)))
        self.assertEqual(self.holding(END), [])


class HalfOfARewrite(Folder):
    def test_what_a_killed_rewrite_left_goes(self):
        self.fill()
        for name in ('index.tsv.tmp-delete', 'evalset/evalset.jsonl.tmp-delete',
                     'evalset/runs/one.jsonl.tmp-delete', 'decode.jsonl.tmp', 'prompts.jsonl.tmp'):
            self.write(name, TEXT)
        self.write('notes.tmp', 'of the user')
        record_delete.delete_record(self.rec, A)
        self.assertEqual(self.holding(END), [])
        self.assertIn('notes.tmp', self.tree())


class WhatEarlierVersionsLeft(Folder):
    """A deletion before #354: the record is gone, its text is not."""

    def deleted_by_an_old_version(self):
        self.fill()
        record_delete.delete_record(self.rec, A)
        self.write('sessions.tsv', ''.join(f'{wav}\t{SESSION}\t{number}\t{context}\n' for wav, number, context in (
            (E, 2, TEXT), (C, 3, END + ' '), (D, 4, '第三段說的是別的事 '))))
        self.write_rows('evalset/runs/one-20261203-000000.jsonl', {'id': 'free-001', 'hyp': TEXT},
                        {'id': 'free-002', 'hyp': '第三段'})

    def test_it_goes_and_nothing_else(self):
        self.deleted_by_an_old_version()
        before = self.tree()
        self.assertEqual(self.holding(END), ['evalset/runs/one-20261203-000000.jsonl', 'sessions.tsv'])
        self.assertEqual(record_delete.clear_left_behind(self.rec), 3)
        self.assertEqual(self.holding(END), [])
        self.assertEqual(self.contexts(), {E: '', C: '', D: '第三段說的是別的事 '})
        after = self.tree()
        self.assertEqual({name for name in before if before[name] != after[name]},
                         {'sessions.tsv', os.path.join('evalset', 'runs', 'one-20261203-000000.jsonl')})
        self.assertEqual(record_delete.clear_left_behind(self.rec), 0)

    def test_a_folder_without_a_deletion_stays_as_it_is(self):
        self.fill()
        os.remove(self.path('evalset', 'free-001.wav'))
        # a row of the index that was never written, and a clip that nobody deleted here
        self.write('index.tsv', f'{C}\t1.00\t第三段說的是別的事 \n')
        self.write_rows('evalset/runs/x.jsonl', {'id': 'free-009', 'hyp': '別的'})
        training_exclusion.set_excluded(self.rec, A)        # excluded, and its audio is there
        before = self.tree()
        self.assertEqual(record_delete.clear_left_behind(self.rec), 0)
        self.assertEqual(self.tree(), before)

    def test_a_deletion_elsewhere_says_nothing_about_this_context(self):
        self.write('index.tsv', f'{C}\t1.00\t別的\n{D}\t1.00\t又別的\n')
        self.write('sessions.tsv', f'{C}\t{SESSION}\t3\t不見的一段\n{D}\t{SESSION}\t4\t別的\n')
        for gone in ('20261130-100000-001.wav', '20261201-100012-009.wav'):
            training_exclusion.set_excluded(self.rec, gone)
        self.assertEqual(record_delete.clear_left_behind(self.rec), 0)

    def test_without_a_list_of_clips_the_runs_stay(self):
        self.deleted_by_an_old_version()
        os.remove(self.path('evalset', 'evalset.jsonl'))
        record_delete.clear_left_behind(self.rec)
        self.assertIn(os.path.join('evalset', 'runs', 'one-20261203-000000.jsonl'), self.holding(END))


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


class TheRealFolders(Folder):
    def test_a_run_works_in_the_temporary_folder(self):
        self.assertEqual(app_paths.recordings_dir(), self.rec)
        self.assertTrue(os.path.realpath(self.rec).startswith(os.path.realpath(tempfile.gettempdir())))
        self.assertTrue(os.environ['HOME'].startswith(os.environ['WW_TEST_SANDBOX']))

    def test_only_the_program_itself_finishes_deletions_at_its_start(self):
        self.assertIs(main.WhisperWriterApp.finishes_deletions, False)
        with mock.patch.object(main, '_sweep_transcript_temp'), \
                mock.patch.object(main, '_finish_deletions') as finish, \
                mock.patch.object(main.threading, 'Thread', _AtOnce):
            main._start_transcript_sweep()
            finish.assert_not_called()
            main._start_transcript_sweep(True)
            finish.assert_called_once_with()

    def test_the_start_finishes_all_of_it(self):
        self.fill()
        os.makedirs(os.path.join(self.tmp, 'transcripts', '.deleting-0a-1b'))
        self.write_rows('.deleting-' + A + '.json', {})
        with mock.patch('whisperwriter.transcripts.store.transcripts_dir',
                        return_value=os.path.join(self.tmp, 'transcripts')):
            main._finish_deletions()
        self.assertEqual(self.holding(END), [])
        self.assertEqual(os.listdir(os.path.join(self.tmp, 'transcripts')), [])


class _AtOnce:
    def __init__(self, target, **_kwargs):
        self.start = target


if __name__ == '__main__':
    unittest.main()
