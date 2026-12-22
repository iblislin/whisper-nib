# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tests for the eval-set scorer.

Run:  ~/venv/whisper-nib-314/bin/python tests/test_evalset_score.py -v

Every test builds a synthetic recordings dir under a TemporaryDirectory, so the real
recordings/ (the user's voice and dictation) is never read or written, and no real model
is ever loaded: the worker loop runs against a fake model.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from unittest import mock

import numpy as np
import soundfile as sf

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter.evalset import score, store

SR = 16000
MARKER = 'ZQXJ-PRIVATE-MARKER'

FREE = {'id': 'free-001', 'kind': 'free', 'wav': 'free-001.wav',
        'source_wav': 'a.wav', 'duration': 4.0, 'ref': '你好世界',
        'script_line': None, 'created': 't'}
READ = {'id': 'read-001', 'kind': 'read', 'wav': 'read-001.wav',
        'source_wav': None, 'duration': 5.0, 'ref': 'glab和snippet很好',
        'script_line': 3, 'created': 't'}
HYPS = {'free-001': '你好世', 'read-001': 'glab和很好'}


def write_records(rec, records):
    d = store.ensure_dir(rec)
    with open(os.path.join(d, 'evalset.jsonl'), 'w', encoding='utf-8') as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + '\n')
    return d


def write_wav(path, seconds=1.0):
    sf.write(path, np.zeros(int(SR * seconds), dtype=np.int16), SR, subtype='PCM_16')


def make_repo(root, hotwords=None):
    """A fake config repo: src/config.yaml with hotwords, one profile, and a terms file."""
    repo = os.path.join(root, 'repo')
    os.makedirs(os.path.join(repo, 'src'))
    os.makedirs(os.path.join(repo, 'profiles'))
    cfg = 'model_options:\n  common:\n    hotwords: ' + json.dumps(hotwords) + '\n'
    with open(os.path.join(repo, 'src', 'config.yaml'), 'w', encoding='utf-8') as f:
        f.write(cfg)
    with open(os.path.join(repo, 'profiles', 'p1.yaml'), 'w', encoding='utf-8') as f:
        f.write('model_options:\n  local:\n    model_path: /nonexistent\n')
    terms = os.path.join(root, 'terms.txt')
    with open(terms, 'w', encoding='utf-8') as f:
        f.write('glab\nsnippet\n')
    return repo, terms


class ScoreRecordsTest(unittest.TestCase):
    def test_score_records_aggregates(self):
        res = score.score_records([FREE, READ], HYPS, ['glab', 'snippet'])
        self.assertEqual(set(res), {'free', 'read', 'all', 'blind', 'assisted'})
        # free: 1 edit over 4 chars; no term occurs in the reference
        self.assertEqual(res['free']['clips'], 1)
        self.assertAlmostEqual(res['free']['cer'], 1 / 4)
        self.assertIsNone(res['free']['term_recall'])
        # read: "snippet" (7 chars) deleted from a 14-char reference; glab hit, snippet missed
        self.assertEqual(res['read']['clips'], 1)
        self.assertAlmostEqual(res['read']['cer'], 7 / 14)
        self.assertAlmostEqual(res['read']['term_recall'], 1 / 2)
        # all: sums, not a mean of means
        self.assertEqual(res['all']['clips'], 2)
        self.assertAlmostEqual(res['all']['cer'], 8 / 18)
        self.assertAlmostEqual(res['all']['term_recall'], 1 / 2)
        for kind in res.values():
            self.assertEqual(kind['fffd'], 0)
            self.assertEqual(kind['loops'], 0)

    def test_defects_are_counted_per_kind(self):
        hyps = {'free-001': '你好世界�', 'read-001': 'abcd' * 5}
        res = score.score_records([FREE, READ], hyps, [])
        self.assertEqual((res['free']['fffd'], res['free']['loops']), (1, 0))
        self.assertEqual((res['read']['fffd'], res['read']['loops']), (0, 1))
        self.assertEqual((res['all']['fffd'], res['all']['loops']), (1, 1))

    def test_record_without_hypothesis_is_not_counted(self):
        res = score.score_records([FREE, READ], {'free-001': '你好世界'}, [])
        self.assertEqual(res['all']['clips'], 1)
        self.assertEqual(res['read']['clips'], 0)
        self.assertIsNone(res['read']['cer'])
        self.assertAlmostEqual(res['free']['cer'], 0.0)

    def test_empty_input(self):
        res = score.score_records([], {}, ['glab'])
        self.assertEqual(res['all']['clips'], 0)
        self.assertIsNone(res['all']['cer'])
        self.assertIsNone(res['all']['term_recall'])


class LatestVersionTest(unittest.TestCase):
    """2026-12-11: an edited clip is scored with its latest text, a withdrawn one not at all."""

    def test_load_records_uses_only_the_latest_version_of_a_clip(self):
        edited = dict(FREE, ref='改過的字', rev=2, edited_from='free-001#1', created='t2')
        with tempfile.TemporaryDirectory() as root:
            write_records(root, [FREE, READ, edited])
            recs = score.load_records(root)
        self.assertEqual([(r['id'], r['ref']) for r in recs],
                         [('free-001', '改過的字'), ('read-001', READ['ref'])])

    def test_load_records_drops_a_withdrawn_clip(self):
        gone = dict(FREE, rev=2, edited_from='free-001#1', withdrawn=True)
        with tempfile.TemporaryDirectory() as root:
            write_records(root, [FREE, READ, gone])
            recs = score.load_records(root)
        self.assertEqual([r['id'] for r in recs], ['read-001'])

    def test_scores_follow_the_edit(self):
        edited = dict(FREE, ref='你好世', rev=2)
        with tempfile.TemporaryDirectory() as root:
            write_records(root, [FREE, edited])
            res = score.score_records(score.load_records(root), {'free-001': '你好世'}, [])
        self.assertEqual(res['free']['clips'], 1)
        self.assertEqual(res['free']['cer'], 0.0)


class FillerScoreTest(unittest.TestCase):
    """2026-12-11: references are typed without filler words, so the primary CER removes the
    same fillers from both sides; the CER with fillers kept is reported beside it."""
    REC = dict(FREE, ref='今天天氣很好')
    HYP = {'free-001': '嗯，今天天氣呃很好'}

    def test_primary_cer_ignores_fillers_the_model_added(self):
        res = score.score_records([self.REC], self.HYP, [])
        self.assertEqual(res['free']['cer'], 0.0)
        self.assertAlmostEqual(res['free']['cer_kept'], 2 / 6)

    def test_both_sides_are_stripped(self):
        rec = dict(self.REC, ref='嗯今天天氣很好')
        res = score.score_records([rec], {'free-001': '今天天氣呃很好'}, [])
        self.assertEqual(res['free']['cer'], 0.0)
        # kept: ref 7 chars, hyp has 1 filler added and the ref one dropped = 2 edits
        self.assertAlmostEqual(res['free']['cer_kept'], 2 / 7)

    def test_without_fillers_both_numbers_agree(self):
        res = score.score_records([FREE, READ], HYPS, [])
        for kind in ('free', 'read', 'all'):
            self.assertEqual(res[kind]['cer'], res[kind]['cer_kept'])

    def test_kept_is_summed_not_averaged(self):
        recs = [self.REC, dict(READ, ref='abcd')]
        res = score.score_records(recs, dict(self.HYP, **{'read-001': 'abxd'}), [])
        self.assertAlmostEqual(res['all']['cer'], 1 / 10)
        self.assertAlmostEqual(res['all']['cer_kept'], 3 / 10)

    def test_a_reference_of_only_fillers_has_no_cer(self):
        res = score.score_records([dict(self.REC, ref='嗯')], {'free-001': '嗯呃'}, [])
        self.assertIsNone(res['free']['cer'])
        self.assertIsNotNone(res['free']['cer_kept'])

    def test_table_prints_both_columns(self):
        res = score.score_records([self.REC], self.HYP, [])
        buf = io.StringIO()
        score.print_table({'p1': res}, file=buf)
        lines = buf.getvalue().splitlines()
        self.assertIn('CER', lines[0])
        self.assertIn('CER(kept)', lines[0])
        free = [l for l in lines if l.split()[1] == 'free'][0]
        self.assertIn('0.00%', free)
        self.assertIn('33.33%', free)


class MixedErrorRateTest(unittest.TestCase):
    """#176: MER, per-script rates and aligned term numbers beside the CER, which is unchanged."""

    REC = dict(FREE, ref='我用gitlab開了merge request', kind='free')
    HYP = {'free-001': '我用git lab開了merge request'}

    def test_mer_counts_words_where_cer_counts_letters(self):
        res = score.score_records([self.REC], self.HYP, ['gitlab'])
        r = res['free']
        # reference units: 我 用 gitlab 開 了 merge request = 7; gitlab -> git lab = 1 substitution + 1 insertion
        self.assertAlmostEqual(r['mer'], 2 / 7)
        self.assertAlmostEqual(r['mer_en'], 2 / 3)
        self.assertEqual(r['mer_zh'], 0.0)
        self.assertEqual(r['mer_en_share'], 1.0)
        # the CER of the same clip is what it always was
        self.assertAlmostEqual(r['cer'], metrics_cer(self.REC['ref'], self.HYP['free-001']))

    def test_term_numbers_are_alignment_based(self):
        r = score.score_records([self.REC], self.HYP, ['gitlab', 'merge request'])['free']
        self.assertEqual(r['term_aligned_recall'], 0.5)       # merge request hit, gitlab missed
        self.assertEqual(r['term_aligned_precision'], 1.0)    # the one term it produced is right
        self.assertAlmostEqual(r['term_error_share'], 0.5)    # gitlab's substitution is 1 of the 2 errors
        # the count-based recall keeps its old definition: 'gitlab' is found after dropping the space
        self.assertAlmostEqual(r['term_recall'], 1.0)

    def test_fillers_are_stripped_for_mer_like_for_cer(self):
        rec = dict(self.REC, ref='嗯我用glab')
        r = score.score_records([rec], {'free-001': '我用glab'}, [])['free']
        self.assertEqual(r['mer'], 0.0)
        self.assertGreater(r['mer_kept'], 0.0)

    def test_empty_rows_have_no_mer(self):
        r = score.score_records([], {}, ['glab'])['all']
        self.assertIsNone(r['mer'])
        self.assertIsNone(r['mer_en_share'])

    def test_table_appends_the_mer_columns_after_the_old_ones(self):
        res = score.score_records([self.REC], self.HYP, [])
        buf = io.StringIO()
        score.print_table({'p1': res}, file=buf)
        header = buf.getvalue().splitlines()[0]
        self.assertLess(header.index('loops'), header.index('MER'))
        self.assertIn('MER-en', header)
        free = [l for l in buf.getvalue().splitlines() if l.split()[1] == 'free'][0]
        self.assertIn('28.57%', free)       # 2 / 7


def metrics_cer(ref, hyp):
    from whisperwriter.evalset import metrics
    d, n = metrics.cer_without_fillers(ref, hyp)
    return d / n


class NormalizedFillerTest(unittest.TestCase):
    """2026-12-11 merge of evalset-pause into main: the scorer takes ref_normalized when the
    clip has it, and the primary CER then strips fillers from both sides of THAT text."""

    def test_normalized_ref_is_used_and_fillers_are_stripped_from_it(self):
        rec = dict(FREE, ref='嗯這是隻有一個', ref_normalized='嗯這是只有一個')
        res = score.score_records([rec], {'free-001': '這是只有一個呃'}, [])
        self.assertEqual(res['free']['cer'], 0.0)
        # kept: ref_normalized has 7 chars; the hyp drops 嗯 and adds 呃 = 2 edits
        self.assertAlmostEqual(res['free']['cer_kept'], 2 / 7)

    def test_the_typed_ref_is_used_when_there_is_no_normalized_text(self):
        rec = dict(FREE, ref='嗯這是隻有一個')
        res = score.score_records([rec], {'free-001': '這是只有一個'}, [])
        self.assertAlmostEqual(res['free']['cer'], 1 / 6)

    def test_an_edited_clip_is_scored_on_its_new_text_not_a_stale_normalization(self):
        old = dict(FREE, ref='這是隻有一個', ref_normalized='這是只有一個', normalized_rules='v1')
        with tempfile.TemporaryDirectory() as root:
            write_records(root, [old])
            store.update_clip(root, 'free-001', '完全不同的字')
            recs = score.load_records(root)
        self.assertEqual(len(recs), 1)
        self.assertNotIn('ref_normalized', recs[0])
        res = score.score_records(recs, {'free-001': '完全不同的字'}, [])
        self.assertEqual(res['free']['cer'], 0.0)


ASSISTED = dict(FREE, id='free-002', wav='free-002.wav', source_wav='b.wav', ref='早安台灣',
                assisted=True, draft='早安臺灣', draft_model='m@1')


class SubsetTest(unittest.TestCase):
    """2026-12-10: draft-assisted clips are scored apart from fully blind ones."""
    HYPS2 = dict(HYPS, **{'free-002': '早安台'})

    def test_blind_and_assisted_are_split_and_all_is_the_union(self):
        res = score.score_records([FREE, READ, ASSISTED], self.HYPS2, [])
        self.assertEqual(res['blind']['clips'], 2)          # the free clip and the read clip
        self.assertEqual(res['assisted']['clips'], 1)
        self.assertEqual(res['all']['clips'], 3)
        self.assertAlmostEqual(res['assisted']['cer'], 1 / 4)
        self.assertAlmostEqual(res['blind']['cer'], (1 + 7) / (4 + 14))
        # combined sums both subsets: not a mean of means
        self.assertAlmostEqual(res['all']['cer'], (1 + 7 + 1) / (4 + 14 + 4))
        # a kind row still covers both subsets
        self.assertEqual(res['free']['clips'], 2)

    def test_an_old_row_without_the_flag_is_blind(self):
        res = score.score_records([FREE], HYPS, [])
        self.assertEqual((res['blind']['clips'], res['assisted']['clips']), (1, 0))
        self.assertIsNone(res['assisted']['cer'])

    def test_only_a_literal_true_is_assisted(self):
        for flag in (False, 'true', 1, None):
            rec = dict(ASSISTED, assisted=flag)
            res = score.score_records([rec], self.HYPS2, [])
            self.assertEqual((res['blind']['clips'], res['assisted']['clips']), (1, 0), flag)

    def test_defects_and_terms_are_split_too(self):
        recs = [dict(FREE, ref='glab 你好'), dict(ASSISTED, ref='snippet 早安')]
        hyps = {'free-001': 'glab 你好�', 'free-002': '早安'}
        res = score.score_records(recs, hyps, ['glab', 'snippet'])
        self.assertEqual((res['blind']['term_hit'], res['blind']['term_total']), (1, 1))
        self.assertEqual((res['assisted']['term_hit'], res['assisted']['term_total']), (0, 1))
        self.assertEqual((res['blind']['fffd'], res['assisted']['fffd']), (1, 0))

    def test_table_has_a_row_per_subset(self):
        res = score.score_records([FREE, READ, ASSISTED], self.HYPS2, [])
        buf = io.StringIO()
        score.print_table({'p1': res}, file=buf)
        rows = {line.split()[1]: line for line in buf.getvalue().splitlines()[1:]}
        self.assertEqual(list(rows), ['free', 'read', 'all', 'blind', 'assisted'])
        self.assertEqual(rows['blind'].split()[2], '2')
        self.assertEqual(rows['assisted'].split()[2], '1')
        self.assertEqual(rows['all'].split()[2], '3')

    def test_load_records_keeps_the_assisted_fields_and_the_old_rows(self):
        with tempfile.TemporaryDirectory() as root:
            write_records(root, [FREE, ASSISTED])
            recs = score.load_records(root)
        self.assertEqual([r['id'] for r in recs], ['free-001', 'free-002'])
        self.assertTrue(store.is_assisted(recs[1]))
        self.assertFalse(store.is_assisted(recs[0]))

    def test_main_prints_counts_only_for_assisted_rows(self):
        with tempfile.TemporaryDirectory() as root:
            repo, terms = make_repo(root)
            rec = os.path.join(root, 'rec')
            write_records(rec, [dict(FREE, ref=MARKER), dict(ASSISTED, ref=MARKER,
                                                             draft=MARKER + 'draft')])

            def fake_worker(profile, rec_dir, repo_dir, out_path):
                with open(out_path, 'w', encoding='utf-8') as f:
                    for cid in ('free-001', 'free-002'):
                        f.write(json.dumps({'id': cid, 'hyp': MARKER}) + '\n')

            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(score, 'free_vram_mib', return_value=8000), \
                    mock.patch.object(score, 'run_worker', side_effect=fake_worker), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = score.main(['--recordings-dir', rec, '--repo', repo,
                                   '--terms', terms, 'p1'])
            self.assertEqual(code, 0)
            self.assertNotIn(MARKER, out.getvalue() + err.getvalue())
            self.assertIn('assisted', out.getvalue())


class OutputTest(unittest.TestCase):
    def test_output_has_no_text(self):
        recs = [dict(FREE, ref=MARKER + ' 你好'), dict(READ, ref='glab ' + MARKER)]
        hyps = {'free-001': MARKER + ' 你好', 'read-001': 'glab ' + MARKER}
        res = score.score_records(recs, hyps, [MARKER])
        buf = io.StringIO()
        score.print_table({'p1': res}, file=buf)
        out = buf.getvalue()
        self.assertNotIn(MARKER, out)
        self.assertIn('p1', out)

    def test_table_prints_term_hits_beside_recall(self):
        res = score.score_records([READ], {'read-001': 'glab和很好'}, ['glab', 'snippet'])
        buf = io.StringIO()
        score.print_table({'p1': res}, file=buf)
        self.assertIn('50.00% (1/2)', buf.getvalue())

    def test_table_prints_na_for_missing_numbers(self):
        res = score.score_records([FREE], {'free-001': '你好世'}, [])
        buf = io.StringIO()
        score.print_table({'p1': res}, file=buf)
        self.assertIn('n/a', buf.getvalue())

    def test_main_prints_numbers_only(self):
        with tempfile.TemporaryDirectory() as root:
            repo, terms = make_repo(root)
            rec = os.path.join(root, 'rec')
            write_records(rec, [dict(FREE, ref=MARKER), dict(READ, ref=MARKER)])

            def fake_worker(profile, rec_dir, repo_dir, out_path):
                with open(out_path, 'w', encoding='utf-8') as f:
                    for cid in ('free-001', 'read-001'):
                        f.write(json.dumps({'id': cid, 'hyp': MARKER}) + '\n')

            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(score, 'free_vram_mib', return_value=8000), \
                    mock.patch.object(score, 'run_worker', side_effect=fake_worker), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = score.main(['--recordings-dir', rec, '--repo', repo,
                                   '--terms', terms, 'p1'])
            self.assertEqual(code, 0)
            self.assertNotIn(MARKER, out.getvalue() + err.getvalue())
            self.assertIn('2', out.getvalue())
            runs = os.path.join(rec, 'evalset', 'runs')
            files = os.listdir(runs)
            self.assertEqual(len(files), 1)
            self.assertTrue(files[0].startswith('p1-') and files[0].endswith('.jsonl'))


class TermsTest(unittest.TestCase):
    def test_terms_merge_file_and_hotwords_without_duplicates(self):
        with tempfile.TemporaryDirectory() as root:
            path = os.path.join(root, 'terms.txt')
            with open(path, 'w', encoding='utf-8') as f:
                f.write('glab\n\nGitLab\n  snippet  \n')
            merged = score.build_terms(path, 'GLAB, K8s, gitlab ,, MCP,snippet')
            self.assertEqual(merged, ['glab', 'GitLab', 'snippet', 'K8s', 'MCP'])

    def test_terms_union_of_several_hotword_strings(self):
        self.assertEqual(score.build_terms('/nonexistent/terms.txt', 'a, B', None, 'b, c'),
                         ['a', 'B', 'c'])

    def test_main_uses_one_term_list_with_every_profiles_hotwords(self):
        with tempfile.TemporaryDirectory() as root:
            repo, terms = make_repo(root, hotwords='base')
            with open(os.path.join(repo, 'profiles', 'p2.yaml'), 'w') as f:
                f.write('model_options:\n  common:\n    hotwords: only-p2, GLAB\n')
            rec = os.path.join(root, 'rec')
            write_records(rec, [FREE])

            def fake_worker(profile, rec_dir, repo_dir, out_path):
                with open(out_path, 'w', encoding='utf-8') as f:
                    f.write(json.dumps({'id': 'free-001', 'hyp': 'x'}) + '\n')

            seen = []
            real = score.score_records

            def spy(records, hyps, terms_, raws=None):
                seen.append(list(terms_))
                return real(records, hyps, terms_, raws)

            with mock.patch.object(score, 'free_vram_mib', return_value=8000), \
                    mock.patch.object(score, 'run_worker', side_effect=fake_worker), \
                    mock.patch.object(score, 'score_records', side_effect=spy), \
                    contextlib.redirect_stdout(io.StringIO()):
                code = score.main(['--recordings-dir', rec, '--repo', repo,
                                   '--terms', terms, 'p1', 'p2'])
            self.assertEqual(code, 0)
            self.assertEqual(len(seen), 2)
            self.assertEqual(seen[0], seen[1])
            # terms.txt first, then p1's (= base) hotwords, then p2's; GLAB dedupes against glab
            self.assertEqual(seen[0], ['glab', 'snippet', 'base', 'only-p2'])

    def test_terms_without_file_or_hotwords(self):
        self.assertEqual(score.build_terms('/nonexistent/terms.txt', None), [])
        self.assertEqual(score.build_terms('/nonexistent/terms.txt', 'a, b'), ['a', 'b'])

    def test_profile_hotwords_overlay_wins_over_base(self):
        with tempfile.TemporaryDirectory() as root:
            repo, _ = make_repo(root, hotwords='base one, base two')
            self.assertEqual(score.profile_hotwords(repo, 'none'), 'base one, base two')
            self.assertEqual(score.profile_hotwords(repo, 'p1'), 'base one, base two')
            with open(os.path.join(repo, 'profiles', 'p2.yaml'), 'w') as f:
                f.write('model_options:\n  common:\n    hotwords: from profile\n')
            self.assertEqual(score.profile_hotwords(repo, 'p2'), 'from profile')

    def test_the_external_profiles_directory_is_searched_first(self):
        # #43: same lookup order as ConfigManager (utils.profile_dirs)
        with tempfile.TemporaryDirectory() as root:
            repo, _ = make_repo(root, hotwords='base')
            ext = os.path.join(root, 'ext')
            os.makedirs(ext)
            with open(os.path.join(ext, 'p1.yaml'), 'w') as f:
                f.write('model_options:\n  common:\n    hotwords: external\n')
            with mock.patch.dict(os.environ, {score.PROFILES_DIR_ENV: ext}):
                self.assertEqual(score.profile_file(repo, 'p1'), os.path.join(ext, 'p1.yaml'))
                self.assertEqual(score.profile_hotwords(repo, 'p1'), 'external')
            with mock.patch.dict(os.environ, {score.PROFILES_DIR_ENV: os.path.join(root, 'nope')}):
                self.assertEqual(score.profile_file(repo, 'p1'), os.path.join(repo, 'profiles', 'p1.yaml'))
                self.assertIsNone(score.profile_file(repo, 'absent'))
            # unset variable: the platform's default folder (XDG on Linux)
            xdg = os.path.join(root, 'cfg')
            os.makedirs(os.path.join(xdg, 'whisperwriter', 'profiles'))
            with open(os.path.join(xdg, 'whisperwriter', 'profiles', 'p1.yaml'), 'w') as f:
                f.write('{}\n')
            env = {k: v for k, v in os.environ.items() if k != score.PROFILES_DIR_ENV}
            env['XDG_CONFIG_HOME'] = xdg
            with mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch.object(sys, 'platform', 'linux'):
                self.assertEqual(score.profile_file(repo, 'p1'),
                                 os.path.join(xdg, 'whisperwriter', 'profiles', 'p1.yaml'))


class EmptyEvalsetTest(unittest.TestCase):
    def test_empty_evalset_prints_zero_clips_and_loads_no_model(self):
        from whisperwriter import transcription
        with tempfile.TemporaryDirectory() as root:
            repo, terms = make_repo(root)
            rec = os.path.join(root, 'rec')
            os.makedirs(rec)
            out = io.StringIO()
            with mock.patch.object(transcription, 'create_local_model',
                                   side_effect=AssertionError('model loaded')), \
                    mock.patch.object(score, 'run_worker',
                                      side_effect=AssertionError('worker launched')), \
                    mock.patch.object(score, 'free_vram_mib',
                                      side_effect=AssertionError('vram queried')), \
                    contextlib.redirect_stdout(out):
                code = score.main(['--recordings-dir', rec, '--repo', repo,
                                   '--terms', terms, 'p1'])
            self.assertEqual(code, 0)
            self.assertIn('0 clips', out.getvalue())
            # nothing is created in a recordings dir that had no eval set
            self.assertEqual(os.listdir(rec), [])

    def test_unknown_profile_is_an_error(self):
        with tempfile.TemporaryDirectory() as root:
            repo, terms = make_repo(root)
            rec = os.path.join(root, 'rec')
            os.makedirs(rec)
            err = io.StringIO()
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                code = score.main(['--recordings-dir', rec, '--repo', repo,
                                   '--terms', terms, 'no-such-profile'])
            self.assertEqual(code, 1)
            self.assertIn('no-such-profile', err.getvalue())

    def test_low_vram_exits_2_without_loading(self):
        with tempfile.TemporaryDirectory() as root:
            repo, terms = make_repo(root)
            rec = os.path.join(root, 'rec')
            write_records(rec, [FREE])
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.object(score, 'free_vram_mib', return_value=1000), \
                    mock.patch.object(score, 'run_worker',
                                      side_effect=AssertionError('worker launched')), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = score.main(['--recordings-dir', rec, '--repo', repo,
                                   '--terms', terms, 'p1'])
            self.assertEqual(code, 2)
            self.assertIn('systemctl --user stop whispernib.service',
                          out.getvalue() + err.getvalue())


class WorkerTest(unittest.TestCase):
    def test_worker_never_calls_transcribe_and_writes_private_run_file(self):
        from whisperwriter import transcription
        with tempfile.TemporaryDirectory() as root:
            rec = os.path.join(root, 'rec')
            d = write_records(rec, [FREE])
            write_wav(os.path.join(d, FREE['wav']))
            out_path = os.path.join(root, 'run.jsonl')
            seen = []

            def fake_local(audio, model):
                seen.append((audio.dtype, model))
                return 'raw hypothesis '

            with mock.patch.object(transcription, 'transcribe',
                                   side_effect=AssertionError('transcribe() saves a recording')), \
                    mock.patch.object(transcription, 'transcribe_local', side_effect=fake_local), \
                    mock.patch.object(transcription, 'post_process_transcription',
                                      side_effect=lambda t: t.strip().upper()):
                n = score.transcribe_clips(rec, [FREE], 'FAKE-MODEL', out_path)
            self.assertEqual(n, 1)
            self.assertEqual(seen, [(np.dtype('int16'), 'FAKE-MODEL')])
            with open(out_path, encoding='utf-8') as f:
                rows = [json.loads(line) for line in f]
            self.assertEqual(rows, [{'id': 'free-001', 'hyp': 'RAW HYPOTHESIS',
                                 'raw': 'raw hypothesis '}])
            self.assertEqual(stat.S_IMODE(os.stat(out_path).st_mode), 0o600)
            # the recordings dir gained no new wav and no index.tsv
            self.assertEqual(sorted(os.listdir(rec)), ['evalset'])
            self.assertEqual(os.listdir(d).count('index.tsv'), 0)

    def test_defects_are_scored_on_raw_output_not_post_processed(self):
        from whisperwriter import transcription
        with tempfile.TemporaryDirectory() as root:
            rec = os.path.join(root, 'rec')
            d = write_records(rec, [FREE, READ])
            write_wav(os.path.join(d, FREE['wav']))
            write_wav(os.path.join(d, READ['wav']))
            out_path = os.path.join(root, 'run.jsonl')
            raw_by_call = iter(['a�b', '你好' + '，' * 16 + '世界'])

            def post(text):  # what real post-processing does to these two defects
                return transcription.collapse_punctuation(text.replace('�', ''))

            with mock.patch.object(transcription, 'transcribe_local',
                                   side_effect=lambda audio, model: next(raw_by_call)), \
                    mock.patch.object(transcription, 'post_process_transcription',
                                      side_effect=post):
                score.transcribe_clips(rec, [FREE, READ], 'FAKE-MODEL', out_path)
            hyps, raws = score.read_run(out_path)
            self.assertEqual(raws['free-001'], 'a�b')
            self.assertEqual(hyps['free-001'], 'ab')
            self.assertEqual(hyps['read-001'], '你好，世界')
            res = score.score_records([FREE, READ], hyps, [], raws)
            self.assertEqual((res['free']['fffd'], res['free']['loops']), (1, 0))
            self.assertEqual((res['read']['fffd'], res['read']['loops']), (0, 1))
            self.assertEqual((res['all']['fffd'], res['all']['loops']), (1, 1))
            # without raws the defects are invisible: that is the bug this guards against
            blind = score.score_records([FREE, READ], hyps, [])
            self.assertEqual((blind['all']['fffd'], blind['all']['loops']), (0, 0))

    def test_run_worker_drops_worker_stdout(self):
        done = mock.Mock(returncode=0)
        with mock.patch.object(score.subprocess, 'run', return_value=done) as run:
            score.run_worker('p1', '/rec', '/repo', '/out.jsonl')
        kwargs = run.call_args.kwargs
        self.assertIs(kwargs['stdout'], score.subprocess.DEVNULL)
        self.assertNotIn('stderr', kwargs)  # stderr stays inherited for tracebacks

    def test_worker_main_prints_nothing_derived_from_a_hypothesis(self):
        from whisperwriter import transcription
        from whisperwriter.utils import ConfigManager
        with tempfile.TemporaryDirectory() as root:
            repo, _ = make_repo(root)
            with open(os.path.join(repo, 'src', 'config.yaml'), 'w', encoding='utf-8') as f:
                f.write('misc:\n  print_to_terminal: true\n'
                        'post_processing:\n  replacements: "Darker=>Docker"\n')
            rec = os.path.join(root, 'rec')
            d = write_records(rec, [FREE])
            write_wav(os.path.join(d, FREE['wav']))
            out_path = os.path.join(root, 'run.jsonl')

            # worker_main chdirs, sets the profile env var and fills the ConfigManager
            # singleton: put all three back, tempdir cleanup runs last.
            old_cwd, old_env = os.getcwd(), os.environ.get(score.PROFILE_ENV)
            self.addCleanup(setattr, ConfigManager, '_instance', None)

            def restore():
                os.chdir(old_cwd)
                if old_env is None:
                    os.environ.pop(score.PROFILE_ENV, None)
                else:
                    os.environ[score.PROFILE_ENV] = old_env
            self.addCleanup(restore)
            ConfigManager._instance = None

            out = io.StringIO()
            with mock.patch.object(transcription, 'create_local_model', return_value='FAKE'), \
                    mock.patch.object(transcription, 'transcribe_local',
                                      return_value='用 Darker 跑'), \
                    contextlib.redirect_stdout(out):
                code = score.worker_main('none', rec, repo, out_path)
            self.assertEqual(code, 0)
            hyps, _ = score.read_run(out_path)
            self.assertIn('Docker', hyps['free-001'])  # the replacement did run...
            for word in ('Darker', 'Docker', 'replaced'):  # ...but said nothing about it
                self.assertNotIn(word, out.getvalue())

    def test_run_files_live_in_a_private_runs_dir(self):
        with tempfile.TemporaryDirectory() as root:
            rec = os.path.join(root, 'rec')
            write_records(rec, [FREE])
            path = score.new_run_path(rec, 'p1')
            runs = os.path.dirname(path)
            self.assertEqual(runs, os.path.join(rec, 'evalset', 'runs'))
            self.assertEqual(stat.S_IMODE(os.stat(runs).st_mode), 0o700)
            self.assertRegex(os.path.basename(path), r'^p1-\d{8}-\d{6}\.jsonl$')


if __name__ == '__main__':
    unittest.main()
