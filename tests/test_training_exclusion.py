# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#186: a record excluded from training never becomes a label anywhere, and a deleted record
leaves no copy of its audio or text in the recordings folder.

Covers whisperwriter.training_exclusion and whisperwriter.record_delete, and every label path
that asks the first: tools/build_r4_user_set.py, tools/normalize_labels.py, evalset.store,
bin/whisper-review, bin/whisper-review-web. The correction window's own guards (no label
written, the status shown, the menu) are in tests/test_correction_record_menu.py.

Every test builds a synthetic recordings folder under a TemporaryDirectory.

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.test_training_exclusion
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import tempfile
import unittest
import wave
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.dont_write_bytecode = True

from whisperwriter import decode_log, record_delete, training_exclusion  # noqa: E402
from whisperwriter.evalset import store  # noqa: E402


def load_path(name, path):
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


build = load_path('build_r4_user_set_186', os.path.join(REPO, 'tools', 'build_r4_user_set.py'))
normalize = load_path('normalize_labels_186', os.path.join(REPO, 'tools', 'normalize_labels.py'))

A = '20261201-100000-001.wav'      # the record under test
B = '20261201-100001-002.wav'      # a neighbour, always kept: the positive control
C = '20261201-100002-003.wav'      # the next segment of A's continuous session
SECRET = 'SECRET-私密-186'           # A's recognised text; must vanish on delete


def write_wav(path, seconds=1.0):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b'\x00\x01' * int(16000 * seconds))


def write_jsonl(path, rows, extra=''):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + '\n')
        f.write(extra)


def read_jsonl(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding='utf-8') as f:
        return [json.loads(line) for line in f if line.strip()]


class Case(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.rec = os.path.join(self._tmp.name, 'recordings')
        os.makedirs(self.rec)

    def path(self, *parts):
        return os.path.join(self.rec, *parts)


# -- the module itself --------------------------------------------------------------------------

class TheExclusionList(Case):
    def test_a_folder_from_before_the_change_excludes_nothing(self):
        # no training-exclusions.jsonl at all: every old record works as it did
        self.assertEqual(training_exclusion.excluded_wavs(self.rec), set())
        self.assertFalse(training_exclusion.is_excluded(self.rec, A))

    def test_exclude_then_include_the_last_line_wins(self):
        training_exclusion.set_excluded(self.rec, A, True)
        self.assertEqual(training_exclusion.excluded_wavs(self.rec), {A})
        training_exclusion.set_excluded(self.rec, A, False)
        self.assertEqual(training_exclusion.excluded_wavs(self.rec), set())
        training_exclusion.set_excluded(self.rec, A, True)
        self.assertTrue(training_exclusion.is_excluded(self.rec, A))

    def test_it_is_on_disk_so_a_restart_reads_it(self):
        training_exclusion.set_excluded(self.rec, A, True)
        # a "restart": a fresh interpreter-level read of the same folder, nothing cached
        fresh = load_path('training_exclusion_fresh',
                          os.path.join(REPO, 'src', 'whisperwriter', 'training_exclusion.py'))
        self.assertEqual(fresh.excluded_wavs(self.rec), {A})

    def test_the_file_holds_names_and_never_text(self):
        training_exclusion.set_excluded(self.rec, A, True)
        rows = read_jsonl(self.path(training_exclusion.EXCLUSIONS_FILE))
        self.assertEqual(set(rows[0]), {'wav', 'excluded', 'ts'})

    def test_bad_lines_are_ignored(self):
        with open(self.path(training_exclusion.EXCLUSIONS_FILE), 'w', encoding='utf-8') as f:
            f.write('{broken\n[1, 2]\n{"wav": "../x.wav", "excluded": true}\n'
                    '{"wav": "%s", "excluded": "yes"}\n{"wav": "%s", "excluded": true}\n' % (A, B))
        self.assertEqual(training_exclusion.excluded_wavs(self.rec), {B})

    def test_a_path_is_not_a_record_name(self):
        with self.assertRaises(ValueError):
            training_exclusion.set_excluded(self.rec, '../a.wav', True)

    def test_drop_excluded_filters_and_counts(self):
        training_exclusion.set_excluded(self.rec, A, True)
        kept, dropped = training_exclusion.drop_excluded(
            [{'wav': A}, {'wav': B}], self.rec, key=lambda r: r['wav'])
        self.assertEqual((kept, dropped), ([{'wav': B}], 1))

    def test_context_of_a_later_segment_only(self):
        sessions = {A: ('s1', 1), C: ('s1', 2), B: ('s2', 1)}
        self.assertTrue(training_exclusion.context_may_hold_excluded_text(sessions, C, {A}))
        self.assertFalse(training_exclusion.context_may_hold_excluded_text(sessions, A, {C}))
        self.assertFalse(training_exclusion.context_may_hold_excluded_text(sessions, B, {A}))


# -- the training set builder -------------------------------------------------------------------

class TrainingSet(Case):
    """tools/build_r4_user_set.py: strong labels in user_set.jsonl, 「這段沒有說話」 in
    user_silence.jsonl; an excluded record in neither."""

    def setUp(self):
        super().setUp()
        for wav in (A, B, C):
            write_wav(self.path('labeled', wav))
        self.rows = [
            {'wav': A, 'draft': SECRET, 'corrected': SECRET + ' fixed', 'action': 'edit'},
            {'wav': B, 'draft': 'b', 'corrected': '', 'action': 'silence'},
            {'wav': C, 'draft': 'c', 'corrected': 'third', 'action': 'accept'},
        ]
        write_jsonl(self.path('corrections.jsonl'), self.rows)
        with open(self.path('sessions.tsv'), 'w', encoding='utf-8') as f:
            f.write(f'{A}\ts1\t1\t\n{C}\ts1\t2\t{SECRET}\n')
        self.out = os.path.join(self._tmp.name, 'out')

    def run_build(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            path, counts, _minutes = build.build(self.rec, self.out, dry_run=True)
        speech = read_jsonl(path)
        silence = read_jsonl(os.path.join(os.path.dirname(path), build.SILENCE_MANIFEST_NAME))
        return speech, silence, counts

    def test_without_exclusions_every_label_is_exported(self):
        speech, silence, counts = self.run_build()
        self.assertEqual({r['audio'] for r in speech}, {A, C})
        self.assertEqual(silence, [{'audio': B, 'duration': 1.0, 'text': ''}])
        self.assertEqual(counts['excluded_by_user'], 0)

    def test_an_excluded_strong_label_is_not_exported(self):
        training_exclusion.set_excluded(self.rec, A, True)
        speech, silence, counts = self.run_build()
        self.assertNotIn(A, {r['audio'] for r in speech + silence})
        self.assertEqual(counts['excluded_by_user'], 1)

    def test_an_excluded_silence_label_is_not_exported(self):
        training_exclusion.set_excluded(self.rec, B, True)
        _speech, silence, _counts = self.run_build()
        self.assertEqual(silence, [])

    def test_the_context_that_may_be_excluded_text_is_dropped(self):
        training_exclusion.set_excluded(self.rec, A, True)
        speech, _silence, counts = self.run_build()
        (c_row,) = [r for r in speech if r['audio'] == C]
        self.assertEqual(c_row['context'], '')
        self.assertEqual(counts['context_dropped_for_exclusion'], 1)
        with open(os.path.join(self.out, 'dry', build.MANIFEST_NAME), encoding='utf-8') as f:
            self.assertNotIn(SECRET, f.read())

    def test_the_context_is_kept_when_nothing_before_is_excluded(self):
        speech, _silence, _counts = self.run_build()
        (c_row,) = [r for r in speech if r['audio'] == C]
        self.assertEqual(c_row['context'], SECRET)

    def test_including_again_restores_the_label(self):
        training_exclusion.set_excluded(self.rec, A, True)
        self.run_build()
        training_exclusion.set_excluded(self.rec, A, False)
        speech, _silence, _counts = self.run_build()
        self.assertIn(A, {r['audio'] for r in speech})


# -- the label normaliser -----------------------------------------------------------------------

class Normaliser(Case):
    def test_an_excluded_row_is_left_alone_and_never_printed(self):
        write_jsonl(self.path('corrections.jsonl'), [
            {'wav': A, 'corrected': SECRET + '！！', 'action': 'edit'},
            {'wav': B, 'corrected': 'b！！', 'action': 'edit'},
        ])
        training_exclusion.set_excluded(self.rec, A, True)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = normalize.main(['--recordings', self.rec])
        self.assertEqual(code, 0)
        rows = {r['wav']: r for r in read_jsonl(self.path('corrections.jsonl'))}
        self.assertNotIn('corrected_normalized', rows[A])
        self.assertIn('corrected_normalized', rows[B])     # control: the tool did run
        self.assertNotIn(SECRET, out.getvalue())
        self.assertIn('excluded from training, left as they are: 1', out.getvalue())

    def test_an_eval_clip_of_an_excluded_record_is_left_alone(self):
        write_jsonl(self.path('corrections.jsonl'), [])
        write_jsonl(self.path('evalset', 'evalset.jsonl'), [
            {'id': 'free-001', 'kind': 'free', 'wav': 'free-001.wav', 'source_wav': A,
             'ref': SECRET + '！！'},
            {'id': 'free-002', 'kind': 'free', 'wav': 'free-002.wav', 'source_wav': B, 'ref': 'b！！'},
        ])
        training_exclusion.set_excluded(self.rec, A, True)
        with contextlib.redirect_stdout(io.StringIO()):
            normalize.main(['--recordings', self.rec])
        rows = {r['id']: r for r in read_jsonl(self.path('evalset', 'evalset.jsonl'))}
        self.assertNotIn('ref_normalized', rows['free-001'])
        self.assertIn('ref_normalized', rows['free-002'])


# -- the eval-set tools -------------------------------------------------------------------------

class EvalSet(Case):
    def setUp(self):
        super().setUp()
        with open(self.path('index.tsv'), 'w', encoding='utf-8') as f:
            for wav in (A, B):
                write_wav(self.path(wav), seconds=4.0)
                f.write(f'{wav}\t1.00\ttext\n')

    def test_an_excluded_record_is_never_offered_for_labelling(self):
        self.assertEqual({w for w, _ in store.listen_queue(self.rec)}, {A, B})   # control
        training_exclusion.set_excluded(self.rec, A, True)
        self.assertEqual({w for w, _ in store.listen_queue(self.rec)}, {B})

    def test_a_saved_clip_of_an_excluded_record_drops_out_and_comes_back(self):
        store.save_clip(self.rec, kind='free', ref=SECRET, source_wav=A)
        store.save_clip(self.rec, kind='free', ref='other', source_wav=B)
        training_exclusion.set_excluded(self.rec, A, True)
        self.assertEqual([c['source_wav'] for c in store.saved_clips(self.rec)], [B])
        self.assertIn(A, store.eval_wavs(self.rec))     # still kept out of training
        training_exclusion.set_excluded(self.rec, A, False)
        self.assertEqual([c['source_wav'] for c in store.saved_clips(self.rec)], [A, B])


# -- the review tools ---------------------------------------------------------------------------

class ReviewTools(Case):
    def setUp(self):
        super().setUp()
        self.drafts = self.path('drafts.jsonl')
        self.corrections = self.path('corrections.jsonl')
        write_jsonl(self.drafts, [{'wav': A, 'draft': SECRET, 'avg_logprob': -1.0},
                                  {'wav': B, 'draft': 'b', 'avg_logprob': -0.5}])
        env = {'WHISPER_REVIEW_DRAFTS': self.drafts, 'WHISPER_REVIEW_CORRECTIONS': self.corrections,
               'WHISPER_REVIEW_WAVS': self.rec, 'WHISPER_REVIEW_SKIP_SENT_MATCH': '1'}
        old = {k: os.environ.get(k) for k in env}
        os.environ.update(env)
        self.addCleanup(lambda: [os.environ.pop(k) if v is None else os.environ.__setitem__(k, v)
                                 for k, v in old.items()])

    def test_the_terminal_review_skips_an_excluded_record(self):
        cli = load_path('whisper_review_186', os.path.join(REPO, 'bin', 'whisper-review'))
        drafts = cli.load_jsonl(self.drafts)
        self.assertEqual([d['wav'] for d in cli.pending_drafts(drafts)], [A, B])   # control
        training_exclusion.set_excluded(self.rec, A, True)
        self.assertEqual([d['wav'] for d in cli.pending_drafts(drafts)], [B])

    def test_the_terminal_review_does_not_write_back_what_was_deleted_meanwhile(self):       # #358
        cli = load_path('whisper_review_358', os.path.join(REPO, 'bin', 'whisper-review'))
        for answer in ('', 's', 'x', 'e'):
            with self.subTest(answer):
                training_exclusion.set_excluded(self.rec, A, False)
                if os.path.exists(self.corrections):
                    os.remove(self.corrections)
                answers = iter([answer, ''])

                def ask(_prompt):
                    training_exclusion.set_excluded(self.rec, A, True)      # the last step of a deletion
                    return next(answers)
                with mock.patch('builtins.input', ask), mock.patch.object(cli, 'play_wav'), \
                        mock.patch.object(cli, 'edit_text', side_effect=lambda text: text + ' edited'), \
                        contextlib.redirect_stdout(io.StringIO()) as said:
                    cli.run_review()
                self.assertEqual([row['wav'] for row in read_jsonl(self.corrections)], [B])
                self.assertIn('not saved', said.getvalue())

    def test_the_web_review_neither_offers_nor_records_an_excluded_record(self):
        web = load_path('whisper_review_web_186', os.path.join(REPO, 'bin', 'whisper-review-web'))
        self.assertEqual([c['wav'] for c in web.ReviewState().all_clips_json()], [A, B])
        training_exclusion.set_excluded(self.rec, A, True)
        state = web.ReviewState()
        self.assertEqual([c['wav'] for c in state.all_clips_json()], [B])
        with self.assertRaises(ValueError):
            state.append_correction(A, SECRET, SECRET, next(iter(web.ACTION_SOURCE)))
        self.assertEqual(read_jsonl(self.corrections), [])


# -- deleting a record --------------------------------------------------------------------------

class Delete(Case):
    """Every file the recordings folder holds about A loses it; B keeps everything."""

    def setUp(self):
        super().setUp()
        for wav in (A, B, C):
            write_wav(self.path(wav))
        for wav in (A, B):
            os.makedirs(self.path('labeled'), exist_ok=True)
            os.link(self.path(wav), self.path('labeled', wav))
        with open(self.path('index.tsv'), 'w', encoding='utf-8', newline='\n') as f:
            f.write(f'{B}\t1.00\tbee text \n{A}\t1.00\t{SECRET} \n{C}\t1.00\tsee text \n')
        with open(self.path('sessions.tsv'), 'w', encoding='utf-8', newline='\n') as f:
            f.write(f'{A}\ts1\t1\tbee text\n{C}\ts1\t2\t{SECRET}\n{B}\ts0\t1\t\n')
        corrections = [{'wav': A, 'draft': SECRET, 'corrected': SECRET + '改', 'action': 'edit'},
                       {'wav': B, 'draft': 'bee', 'corrected': 'bee', 'action': 'accept'}]
        torn = '{"wav": "%s", "corrected": "%s' % (A, SECRET)
        write_jsonl(self.path('corrections.jsonl'), corrections, extra=torn + '\n')
        write_jsonl(self.path('corrections.jsonl.bak-20261201-000000'), corrections)
        write_jsonl(self.path('corrections-weak.jsonl'),
                    [{'wav': A, 'draft': SECRET, 'corrected': SECRET, 'action': 'weak'},
                     {'wav': B, 'draft': 'bee', 'corrected': 'bee', 'action': 'weak'}])
        write_jsonl(self.path('drafts.jsonl'),
                    [{'wav': A, 'draft': SECRET}, {'wav': B, 'draft': 'bee'}])
        decode_log.record(self.rec, A, {'backend': 'x'}, initial_prompt=None,
                          hotwords=SECRET + ' hotwords')
        decode_log.record(self.rec, B, {'backend': 'x'})
        store.save_clip(self.rec, kind='free', ref=SECRET + ' eval', source_wav=A)
        clip = store.saved_clips(self.rec)[0]
        store.update_clip(self.rec, clip['id'], SECRET + ' eval 2')
        store.save_clip(self.rec, kind='free', ref='bee eval', source_wav=B)
        with open(self.path('evalset', 'evalset.jsonl'), 'a', encoding='utf-8') as f:
            f.write(json.dumps({'skipped': A}) + '\n')
        write_jsonl(self.path('evalset', 'evalset.jsonl.bak-20261201-000000'),
                    [{'id': clip['id'], 'source_wav': A, 'ref': SECRET}])
        write_jsonl(self.path('evalset', 'drafts.jsonl'),
                    [{'wav': A, 'draft': SECRET, 'draft_model': 'm'},
                     {'wav': B, 'draft': 'bee', 'draft_model': 'm'}])
        self.a_clip = os.path.join(self.rec, 'evalset', clip['wav'])

    def every_file(self):
        for root, _dirs, files in os.walk(self.rec):
            for name in files:
                yield os.path.join(root, name)

    def files_mentioning(self, needle):
        found = []
        for path in self.every_file():
            with open(path, 'rb') as f:
                if needle.encode('utf-8') in f.read():
                    found.append(os.path.relpath(path, self.rec))
        return sorted(found)

    def test_the_set_up_really_holds_the_text_everywhere(self):
        # control: without it, "no file mentions the text" would prove nothing
        self.assertEqual(self.files_mentioning(SECRET), sorted([
            'index.tsv', 'sessions.tsv', 'corrections.jsonl', 'corrections.jsonl.bak-20261201-000000',
            'corrections-weak.jsonl', 'drafts.jsonl', 'prompts.jsonl',
            os.path.join('evalset', 'evalset.jsonl'),
            os.path.join('evalset', 'evalset.jsonl.bak-20261201-000000'),
            os.path.join('evalset', 'drafts.jsonl')]))

    def test_no_file_keeps_its_text_or_its_audio(self):
        record_delete.delete_record(self.rec, A)
        self.assertEqual(self.files_mentioning(SECRET), [])
        self.assertFalse(os.path.exists(self.path(A)))
        self.assertFalse(os.path.exists(self.path('labeled', A)))
        self.assertFalse(os.path.exists(self.a_clip))

    def test_only_the_exclusion_list_still_names_it(self):
        record_delete.delete_record(self.rec, A)
        self.assertEqual(self.files_mentioning(A), [training_exclusion.EXCLUSIONS_FILE])
        self.assertTrue(training_exclusion.is_excluded(self.rec, A))

    def test_each_file_loses_exactly_the_record(self):
        record_delete.delete_record(self.rec, A)
        with open(self.path('index.tsv'), encoding='utf-8') as f:
            self.assertEqual(f.read(), f'{B}\t1.00\tbee text \n{C}\t1.00\tsee text \n')
        with open(self.path('sessions.tsv'), encoding='utf-8') as f:
            # C's context was A's text: blanked; B's line untouched
            self.assertEqual(f.read(), f'{C}\ts1\t2\t\n{B}\ts0\t1\t\n')
        for name in ('corrections.jsonl', 'corrections.jsonl.bak-20261201-000000',
                     'corrections-weak.jsonl', 'drafts.jsonl'):
            self.assertEqual([r['wav'] for r in read_jsonl(self.path(name))], [B], name)
        self.assertEqual([r['wav'] for r in read_jsonl(self.path(decode_log.DECODE_FILE))], [B])
        self.assertEqual([c['source_wav'] for c in store.saved_clips(self.rec)], [B])
        self.assertTrue(os.path.exists(self.path(B)))
        self.assertTrue(os.path.exists(self.path('labeled', B)))

    def test_a_second_run_finds_nothing_left_and_does_not_fail(self):
        record_delete.delete_record(self.rec, A)
        done = record_delete.delete_record(self.rec, A)
        self.assertEqual(sum(done.values()), 0)

    def test_a_record_name_cannot_reach_outside_the_folder(self):
        for bad in ('../x.wav', 'labeled', '', 'a/b.wav'):
            with self.assertRaises(ValueError, msg=bad):
                record_delete.delete_record(self.rec, bad)

    def test_an_append_while_the_lock_is_held_waits_and_is_kept(self):
        import threading
        from whisperwriter import transcription
        os.environ['WHISPER_RECORDINGS_DIR'] = self.rec
        self.addCleanup(os.environ.pop, 'WHISPER_RECORDINGS_DIR', None)
        appended = threading.Event()

        def append():
            transcription.log_recording('20261201-100009-009.wav', 1.0, 'late line')
            appended.set()
        with record_delete.WRITE_LOCK:
            thread = threading.Thread(target=append)
            thread.start()
            self.assertFalse(appended.wait(0.2))    # held off by the lock
            record_delete._scrub_index(self.rec, A)
        thread.join(5)
        self.assertTrue(appended.is_set())
        with open(self.path('index.tsv'), encoding='utf-8') as f:
            text = f.read()
        self.assertIn('late line', text)
        self.assertNotIn(SECRET, text)


if __name__ == '__main__':
    unittest.main()
