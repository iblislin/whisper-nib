# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tests for tools/build_r4_user_set.py (the round-4 user training-set builder).

Run:  PYTHONDONTWRITEBYTECODE=1 ~/venv/whisper-nib-314/bin/python tests/test_build_r4_user_set.py -v

Every test builds a synthetic recordings dir and output dir under a TemporaryDirectory,
so the real recordings/ (the user's voice and labels) is never read or written.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import importlib.util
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
_SPEC = importlib.util.spec_from_file_location(
    'build_r4_user_set', os.path.join(REPO, 'tools', 'build_r4_user_set.py'))
b = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(b)

SR = 16000
SECRET = 'SENTINEL-私密文字'   # must never appear on stdout/stderr

# wav -> seconds on disk under labeled/
WAVS = {
    '20261101-000001-001.wav': 2.0,    # accept
    '20261101-000002-002.wav': 4.0,    # edit
    '20261101-000003-003.wav': 5.0,    # eval clip (by source_wav)
    '20261101-000004-004.wav': 31.0,   # too long
    '20261101-000005-005.wav': 3.0,    # last row is exclude
    '20261101-000006-006.wav': 3.0,    # empty label after normalisation
    '20261101-000008-008.wav': 3.0,    # eval clip (by wav name)
    '20261101-000009-009.wav': 6.0,    # accepted, then edited later -> edit text wins
}
MISSING = '20261101-000007-007.wav'    # labelled, no wav in labeled/
BAD_HEADER = '20261101-000010-010.wav'  # file exists, not a wav

CORRECTIONS = [
    {'wav': '20261101-000001-001.wav', 'draft': 'd1', 'corrected': f'好！！{SECRET}',
     'action': 'accept', 'source': 'web', 'ts': 't1'},
    {'wav': '20261101-000002-002.wav', 'draft': 'DRAFT-NEVER-USED', 'corrected': ' 這 是 測 試 用 Docker 跑\n',
     'action': 'edit', 'source': 'inline', 'ts': 't2'},
    {'wav': '20261101-000003-003.wav', 'draft': 'd3', 'corrected': 'eval one',
     'action': 'edit', 'source': 'inline', 'ts': 't3'},
    {'wav': '20261101-000004-004.wav', 'draft': 'd4', 'corrected': 'too long',
     'action': 'accept', 'source': 'web', 'ts': 't4'},
    {'wav': '20261101-000005-005.wav', 'draft': 'd5', 'corrected': 'was accepted',
     'action': 'accept', 'source': 'web', 'ts': 't5'},
    {'wav': '20261101-000005-005.wav', 'draft': 'd5', 'corrected': None,
     'action': 'exclude', 'source': 'web', 'ts': 't6'},
    {'wav': '20261101-000006-006.wav', 'draft': 'd6', 'corrected': ' � ',
     'action': 'edit', 'source': 'inline', 'ts': 't7'},
    {'wav': MISSING, 'draft': 'd7', 'corrected': 'missing', 'action': 'accept',
     'source': 'web', 'ts': 't8'},
    {'wav': '20261101-000008-008.wav', 'draft': 'd8', 'corrected': 'eval two',
     'action': 'accept', 'source': 'web', 'ts': 't9'},
    {'wav': '20261101-000009-009.wav', 'draft': 'd9', 'corrected': 'old',
     'action': 'accept', 'source': 'web', 'ts': 't10'},
    {'wav': '20261101-000009-009.wav', 'draft': 'd9', 'corrected': '新的，，文字',
     'action': 'edit', 'source': 'inline', 'ts': 't11'},
    {'wav': BAD_HEADER, 'draft': 'd10', 'corrected': 'bad', 'action': 'edit',
     'source': 'inline', 'ts': 't12'},
    {'draft': 'no wav key', 'action': 'edit'},
]

EVAL_LINES = [
    {'id': 'e0001', 'kind': 'listen', 'wav': 'e0001.wav', 'source_wav': '20261101-000003-003.wav',
     'duration': 5.0, 'ref': 'x', 'script_line': None, 'created': 'c'},
    {'id': 'e0002', 'kind': 'read', 'wav': '20261101-000008-008.wav', 'source_wav': None,
     'duration': 3.0, 'ref': 'y', 'script_line': 1, 'created': 'c'},
    {'skipped': '20261101-000001-001.wav'},   # a skip marker is NOT an eval clip
]

EXPECTED_KEPT = {
    '20261101-000001-001.wav': f'好。{SECRET}',
    '20261101-000002-002.wav': '這是測試用 Docker 跑',
    '20261101-000009-009.wav': '新的，文字',
}


def write_wav(path, seconds):
    sf.write(path, np.zeros(int(SR * seconds), dtype=np.int16), SR, subtype='PCM_16')


def make_rec_dir(root, eval_lines=None):
    rec = os.path.join(root, 'recordings')
    labeled = os.path.join(rec, 'labeled')
    os.makedirs(labeled)
    for wav, dur in WAVS.items():
        write_wav(os.path.join(labeled, wav), dur)
    with open(os.path.join(labeled, BAD_HEADER), 'wb') as f:
        f.write(b'not a wav file at all')
    with open(os.path.join(rec, 'corrections.jsonl'), 'w', encoding='utf-8') as f:
        for row in CORRECTIONS:
            f.write(json.dumps(row, ensure_ascii=False) + '\n')
        f.write('{broken json\n')
    if eval_lines is not None:
        ev = os.path.join(rec, 'evalset')
        os.makedirs(ev)
        with open(os.path.join(ev, 'evalset.jsonl'), 'w', encoding='utf-8') as f:
            for row in eval_lines:
                f.write(json.dumps(row, ensure_ascii=False) + '\n')
    return rec


def run_main(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = b.main(argv)
    return code, out.getvalue(), err.getvalue()


def read_manifest(path):
    with open(path, encoding='utf-8') as f:
        return [json.loads(line) for line in f if line.strip()]


class NormalisationParity(unittest.TestCase):
    """The ported functions must reproduce the remote originals' own self-test cases."""

    LABEL_NORM_R31_CASES = [
        ('太好了！', '太好了。'), ('好!', '好.'), ('好！！！', '好。'), ('好，，嗎？？', '好，嗎？'),
        ('好，。', '好。'), ('好�嗎', '好嗎'), ('好，�，嗎', '好，嗎'),
        ('3.5 與 10:30', '3.5 與 10:30'), ('什麼?!', '什麼?.'), ('一，二，三。', '一，二，三。'), ('', ''),
    ]
    CLEAN_LABELS_CASES = [
        ('這 是 測 試', '這是測試'), ('用 Docker 跑', '用 Docker 跑'), ('GitLab 的 MR', 'GitLab 的 MR'),
        ('你好 ，世 界', '你好，世界'), ('hello world', 'hello world'),
    ]

    def test_label_norm_r31_cases(self):
        for src, want in self.LABEL_NORM_R31_CASES:
            with self.subTest(src=src):
                got = b.normalise_label(src)
                self.assertEqual(got, want)
                self.assertEqual(b.normalise_label(got), got)   # idempotent

    def test_clean_labels_cases(self):
        for src, want in self.CLEAN_LABELS_CASES:
            with self.subTest(src=src):
                self.assertEqual(b.clean_cjk_spacing(src), want)

    def test_order_clean_then_normalise(self):
        # clean first: the space between the two marks goes, then the run collapses.
        self.assertEqual(b.normalise('好， 。'), '好。')


class StrictEvalSet(unittest.TestCase):
    def test_missing_eval_set_fails_without_dry_run(self):
        with tempfile.TemporaryDirectory() as t:
            rec = make_rec_dir(t, eval_lines=None)
            out_dir = os.path.join(t, 'out')
            code, out, err = run_main(['--recordings', rec, '--out-dir', out_dir])
            self.assertEqual(code, 2)
            self.assertIn('FileNotFoundError', err)
            self.assertIn('--dry-run', err)
            self.assertFalse(os.path.exists(out_dir))   # nothing written anywhere

    def test_empty_eval_set_fails_without_dry_run(self):
        with tempfile.TemporaryDirectory() as t:
            rec = make_rec_dir(t, eval_lines=[{'skipped': 'x.wav'}])   # skip markers only
            out_dir = os.path.join(t, 'out')
            code, out, err = run_main(['--recordings', rec, '--out-dir', out_dir])
            self.assertEqual(code, 2)
            self.assertIn('ValueError', err)
            self.assertFalse(os.path.exists(out_dir))

    def test_dry_run_tolerates_missing_eval_set_and_writes_under_dry(self):
        with tempfile.TemporaryDirectory() as t:
            rec = make_rec_dir(t, eval_lines=None)
            out_dir = os.path.join(t, 'out')
            code, out, err = run_main(['--recordings', rec, '--out-dir', out_dir, '--dry-run'])
            self.assertEqual(code, 0)
            self.assertIn('WARNING --dry-run', err)
            dry = os.path.join(out_dir, 'dry', 'user_set.jsonl')
            self.assertTrue(os.path.isfile(dry))
            self.assertFalse(os.path.exists(os.path.join(out_dir, 'user_set.jsonl')))
            self.assertIn('DRY RUN', out)
            # no eval exclusion happened, so both eval clips are in the dry manifest
            names = {r['audio'] for r in read_manifest(dry)}
            self.assertIn('20261101-000003-003.wav', names)
            self.assertIn('20261101-000008-008.wav', names)
            self.assertIn('eval_set_size: 0', out)
            for d in (out_dir, os.path.dirname(dry)):
                self.assertEqual(stat.S_IMODE(os.stat(d).st_mode), 0o700, d)
            self.assertEqual(stat.S_IMODE(os.stat(dry).st_mode), 0o600)


class BuildWithEvalSet(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        t = self._t.name
        self.rec = make_rec_dir(t, eval_lines=EVAL_LINES)
        self.out_dir = os.path.join(t, 'out')
        self.code, self.out, self.err = run_main(['--recordings', self.rec, '--out-dir', self.out_dir])
        self.path = os.path.join(self.out_dir, 'user_set.jsonl')

    def tearDown(self):
        self._t.cleanup()

    def test_exit_and_location(self):
        self.assertEqual(self.code, 0, self.err)
        self.assertTrue(os.path.isfile(self.path))
        self.assertFalse(os.path.exists(os.path.join(self.out_dir, 'dry')))

    def test_kept_rows_and_labels(self):
        rows = read_manifest(self.path)
        self.assertEqual({r['audio']: r['text'] for r in rows}, EXPECTED_KEPT)
        self.assertEqual(set(rows[0]), {'audio', 'duration', 'text'})
        durs = {r['audio']: r['duration'] for r in rows}
        self.assertAlmostEqual(durs['20261101-000002-002.wav'], 4.0, places=2)

    def test_draft_never_used(self):
        with open(self.path, encoding='utf-8') as f:
            self.assertNotIn('DRAFT-NEVER-USED', f.read())

    def test_counts(self):
        expect = {
            'jsonl_lines': len(CORRECTIONS) + 1, 'malformed_lines': 1, 'eval_set_size': 3,
            'wavs_with_action': 10, 'accept': 4, 'edit': 5, 'other_action': 1,
            'in_eval_set': 2, 'missing_wav': 1, 'bad_header': 1, 'too_long': 1,
            'empty_label': 1, 'kept': 3,
        }
        for k, v in expect.items():
            with self.subTest(k=k):
                self.assertIn(f'{k}: {v}\n', self.out)
        self.assertIn('total_minutes: 0.20', self.out)   # (2 + 4 + 6) s

    def test_disjoint_from_eval_set(self):
        names = {r['audio'] for r in read_manifest(self.path)}
        self.assertFalse(names & b.store.eval_wavs(self.rec, strict=True))

    def test_permissions(self):
        self.assertEqual(stat.S_IMODE(os.stat(self.out_dir).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        self.assertFalse(os.path.exists(self.path + '.tmp'))

    def test_no_user_text_on_stdout_or_stderr(self):
        for text in [SECRET, '這是測試', '新的', 'DRAFT-NEVER-USED']:
            self.assertNotIn(text, self.out)
            self.assertNotIn(text, self.err)


class NormalizedLabels(unittest.TestCase):
    """tools/normalize_labels.py writes corrected_normalized next to corrected; the builder
    takes the normalised text when the row has it and the human text otherwise."""

    def test_the_normalised_text_wins_and_rows_without_it_are_unchanged(self):
        with tempfile.TemporaryDirectory() as t:
            rec = make_rec_dir(t, eval_lines=EVAL_LINES)
            path = os.path.join(rec, 'corrections.jsonl')
            with open(path, encoding='utf-8') as f:
                lines = f.read().split('\n')
            rows = [json.loads(line) if line.startswith('{"') else line for line in lines]
            for row in rows:
                if isinstance(row, dict) and row.get('wav') == '20261101-000002-002.wav':
                    row['corrected_normalized'] = '這是測試用 Docker 跑 NORMALIZED'
                    row['normalized_rules'] = 'v1:test'
            with open(path, 'w', encoding='utf-8') as f:
                f.write('\n'.join(json.dumps(r, ensure_ascii=False) if isinstance(r, dict) else r
                                  for r in rows))
            out_dir = os.path.join(t, 'out')
            code, _, err = run_main(['--recordings', rec, '--out-dir', out_dir])
            self.assertEqual(code, 0, err)
            kept = {r['audio']: r['text'] for r in read_manifest(os.path.join(out_dir, 'user_set.jsonl'))}
            self.assertEqual(kept['20261101-000002-002.wav'], '這是測試用 Docker 跑 NORMALIZED')
            for wav in ('20261101-000001-001.wav', '20261101-000009-009.wav'):
                self.assertEqual(kept[wav], EXPECTED_KEPT[wav])


class AssistedEvalRows(unittest.TestCase):
    """2026-12-10: a clip saved over a third-party draft is still an eval clip. The builder
    must keep excluding it (by its source wav and its own wav), and the draft text it carries
    must reach neither the manifest nor the output."""
    DRAFT = 'ASSISTED-DRAFT-TEXT-私密'
    ASSISTED_LINES = [
        {'id': 'free-001', 'kind': 'free', 'wav': 'free-001.wav',
         'source_wav': '20261101-000003-003.wav', 'duration': 5.0, 'ref': 'x',
         'script_line': None, 'created': 'c', 'assisted': True, 'draft_model': 'm@1',
         'draft': DRAFT},
        {'id': 'free-002', 'kind': 'free', 'wav': 'free-002.wav',
         'source_wav': '20261101-000008-008.wav', 'duration': 3.0, 'ref': 'y',
         'script_line': None, 'created': 'c'},     # an old, blind row beside it
    ]

    def test_an_assisted_clip_is_excluded_like_a_blind_one(self):
        with tempfile.TemporaryDirectory() as t:
            rec = make_rec_dir(t, eval_lines=self.ASSISTED_LINES)
            names = b.store.eval_wavs(rec, strict=True)
            self.assertEqual(names, {'free-001.wav', '20261101-000003-003.wav',
                                     'free-002.wav', '20261101-000008-008.wav'})
            out_dir = os.path.join(t, 'out')
            code, out, err = run_main(['--recordings', rec, '--out-dir', out_dir])
            self.assertEqual(code, 0, err)
            kept = {r['audio'] for r in read_manifest(os.path.join(out_dir, 'user_set.jsonl'))}
            self.assertFalse(kept & names)
            self.assertNotIn('20261101-000003-003.wav', kept)     # the assisted clip's source
            self.assertIn('20261101-000002-002.wav', kept)        # positive control: not empty
            with open(os.path.join(out_dir, 'user_set.jsonl'), encoding='utf-8') as f:
                self.assertNotIn(self.DRAFT, f.read())
            self.assertNotIn(self.DRAFT, out + err)


class DisjointnessAssertion(unittest.TestCase):
    def test_assert_disjoint_fires(self):
        with self.assertRaises(AssertionError):
            b.assert_disjoint(['a.wav', 'b.wav'], {'b.wav'})
        b.assert_disjoint(['a.wav'], {'b.wav'})   # no overlap: silent

    def test_build_asserts_even_if_filter_is_broken(self):
        """If select() ever stops excluding eval clips, build() must still refuse."""
        real_select = b.select

        def broken_select(rows, rec_dir, eval_set, max_seconds=b.MAX_SECONDS, sessions=None,
                          excluded=frozenset()):
            # ignores the eval set
            return real_select(rows, rec_dir, set(), max_seconds, sessions, excluded)

        with tempfile.TemporaryDirectory() as t:
            rec = make_rec_dir(t, eval_lines=EVAL_LINES)
            out_dir = os.path.join(t, 'out')
            with mock.patch.object(b, 'select', broken_select):
                with self.assertRaises(AssertionError):
                    b.build(rec, out_dir)
            self.assertFalse(os.path.exists(os.path.join(out_dir, 'user_set.jsonl')))

    def test_strict_read_is_used(self):
        """build() must ask the store for strict=True."""
        with tempfile.TemporaryDirectory() as t:
            rec = make_rec_dir(t, eval_lines=EVAL_LINES)
            with mock.patch.object(b.store, 'eval_wavs', wraps=b.store.eval_wavs) as spy:
                b.build(rec, os.path.join(t, 'out'))
            spy.assert_called_once_with(rec, strict=True)


class SessionFields(unittest.TestCase):
    """rc.5 item 26: a clip recorded in a continuous session carries its session id, segment
    number and context into the manifest; a clip that is not in sessions.tsv (and every clip
    when the sidecar is missing or broken) keeps exactly the three keys it always had."""
    S1 = '20261101-000000-100'

    def build(self, sidecar=None):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        rec = make_rec_dir(t.name, eval_lines=EVAL_LINES)
        if sidecar is not None:
            with open(os.path.join(rec, 'sessions.tsv'), 'wb') as f:
                f.write(sidecar)
        out_dir = os.path.join(t.name, 'out')
        code, out, err = run_main(['--recordings', rec, '--out-dir', out_dir])
        self.assertEqual(code, 0, err)
        rows = {r['audio']: r for r in read_manifest(os.path.join(out_dir, 'user_set.jsonl'))}
        return rows, out, err

    def sidecar(self):
        return (f'20261101-000001-001.wav\t{self.S1}\t1\t\n'
                f'20261101-000009-009.wav\t{self.S1}\t2\t前一段的文字 \n'
                f'{MISSING}\t{self.S1}\t3\tnot a kept clip\n').encode()

    def test_session_clips_carry_the_three_fields(self):
        rows, _out, _err = self.build(self.sidecar())
        self.assertEqual(rows['20261101-000001-001.wav'],
                         {'audio': '20261101-000001-001.wav', 'duration': 2.0,
                          'text': f'好。{SECRET}', 'session': self.S1, 'segment': 1, 'context': ''})
        self.assertEqual(rows['20261101-000009-009.wav']['session'], self.S1)
        self.assertEqual(rows['20261101-000009-009.wav']['segment'], 2)
        self.assertEqual(rows['20261101-000009-009.wav']['context'], '前一段的文字 ')

    def test_a_single_take_keeps_exactly_its_three_keys(self):
        rows, _out, _err = self.build(self.sidecar())
        self.assertEqual(set(rows['20261101-000002-002.wav']), {'audio', 'duration', 'text'})

    def test_the_labels_are_unchanged_by_the_sidecar(self):
        rows, _out, _err = self.build(self.sidecar())
        self.assertEqual({a: r['text'] for a, r in rows.items()}, EXPECTED_KEPT)

    def test_without_a_sidecar_every_row_has_three_keys(self):
        rows, _out, _err = self.build(None)
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(set(r) == {'audio', 'duration', 'text'} for r in rows.values()))

    def test_a_broken_sidecar_is_ignored(self):
        rows, _out, _err = self.build(b'\xff\xfe garbage\nonly\ttwo\n20261101-000001-001.wav\t\tx\ty\n')
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(set(r) == {'audio', 'duration', 'text'} for r in rows.values()))

    def test_the_last_line_for_a_wav_wins(self):
        rows, _out, _err = self.build(
            (f'20261101-000001-001.wav\t{self.S1}\t1\told\n'
             f'20261101-000001-001.wav\t{self.S1}\t2\tnew\n').encode())
        self.assertEqual((rows['20261101-000001-001.wav']['segment'],
                          rows['20261101-000001-001.wav']['context']), (2, 'new'))

    def test_the_count_is_printed_but_no_context_text_is(self):
        _rows, out, err = self.build(self.sidecar())
        self.assertIn('in_session: 2\n', out)
        for text in ('前一段的文字', 'not a kept clip', SECRET):
            self.assertNotIn(text, out)
            self.assertNotIn(text, err)


class Refusals(unittest.TestCase):
    def test_out_dir_inside_repo_refused(self):
        with tempfile.TemporaryDirectory() as t:
            rec = make_rec_dir(t, eval_lines=EVAL_LINES)
            with self.assertRaises(SystemExit):
                b.build(rec, os.path.join(REPO, 'recordings', 'r4-out-must-not-exist'))
            self.assertFalse(os.path.exists(os.path.join(REPO, 'recordings', 'r4-out-must-not-exist')))


# An eval set recorded on another machine (2026-12-11: the Windows eval set). Its wav files
# are its own recordings; source_wav names that machine's recordings, which are not here.
EXTERNAL_LINES = [
    {'id': 'free-001', 'kind': 'free', 'wav': 'free-001.wav',
     'source_wav': '20261210-120000-001.wav', 'duration': 1.5, 'ref': 'x',
     'script_line': None, 'created': 'c'},
    {'id': 'read-001', 'kind': 'read', 'wav': 'read-001.wav', 'source_wav': None,
     'duration': 2.5, 'ref': 'y', 'script_line': 1, 'created': 'c'},
    # names a local training wav: the name rule excludes it even across machines
    {'id': 'free-002', 'kind': 'free', 'wav': 'free-002.wav',
     'source_wav': '20261101-000002-002.wav', 'duration': 1.0, 'ref': 'z',
     'script_line': None, 'created': 'c'},
]


def make_external_evalset(root, lines=EXTERNAL_LINES, wavs=(('free-001.wav', 1.5),
                                                              ('read-001.wav', 2.5),
                                                              ('free-002.wav', 1.25))):
    """<root>/ext/evalset/ with evalset.jsonl and the clips' wavs; returns <root>/ext."""
    ext = os.path.join(root, 'ext')
    ev = os.path.join(ext, 'evalset')
    os.makedirs(ev)
    with open(os.path.join(ev, 'evalset.jsonl'), 'w', encoding='utf-8') as f:
        for row in lines:
            f.write(json.dumps(row, ensure_ascii=False) + '\n')
    for name, seconds in wavs:
        write_wav(os.path.join(ev, name), seconds)
    return ext


class ExternalEvalSet(unittest.TestCase):
    """2026-12-11: the r4 eval set was recorded on the Windows machine, so recordings/ here
    has no evalset/ at all. --evalset-dir names that eval set; the builder excludes its clips
    by name AND asserts by audio content (sha256), because the two machines name their files
    independently and a name check alone cannot prove the sets disjoint."""

    def run_build(self, t, ext_arg, local_eval=None):
        rec = make_rec_dir(t, eval_lines=local_eval)
        out_dir = os.path.join(t, 'out')
        code, out, err = run_main(['--recordings', rec, '--out-dir', out_dir,
                                   '--evalset-dir', ext_arg])
        return rec, out_dir, code, out, err

    def test_no_local_eval_set_is_fine_when_an_external_one_is_given(self):
        with tempfile.TemporaryDirectory() as t:
            ext = make_external_evalset(t)
            _rec, out_dir, code, out, err = self.run_build(t, ext)
            self.assertEqual(code, 0, err)
            kept = {r['audio'] for r in read_manifest(os.path.join(out_dir, 'user_set.jsonl'))}
            self.assertNotIn('20261101-000002-002.wav', kept)      # named by the external set
            self.assertIn('20261101-000001-001.wav', kept)         # positive control
            self.assertIn('eval_set_size: 5\n', out)               # 3 wav + 2 source_wav names
            self.assertIn('eval_audio_hashed: 3\n', out)
            self.assertIn(f'train_audio_hashed: {len(kept)}\n', out)

    def test_the_evalset_folder_itself_is_accepted_too(self):
        with tempfile.TemporaryDirectory() as t:
            ext = make_external_evalset(t)
            _rec, _out_dir, code, out, err = self.run_build(t, os.path.join(ext, 'evalset'))
            self.assertEqual(code, 0, err)
            self.assertIn('eval_audio_hashed: 3\n', out)

    def test_local_and_external_eval_sets_are_both_excluded(self):
        with tempfile.TemporaryDirectory() as t:
            ext = make_external_evalset(t)
            _rec, out_dir, code, out, err = self.run_build(t, ext, local_eval=EVAL_LINES)
            self.assertEqual(code, 0, err)
            kept = {r['audio'] for r in read_manifest(os.path.join(out_dir, 'user_set.jsonl'))}
            self.assertEqual(kept, {'20261101-000001-001.wav', '20261101-000009-009.wav'})
            self.assertIn('eval_set_size: 8\n', out)

    def test_same_audio_under_another_name_is_refused(self):
        """A training wav byte-identical to an eval wav must stop the build, though no name
        matches: 20261101-000001-001.wav is 2.0 s of silence, and so is this eval clip."""
        with tempfile.TemporaryDirectory() as t:
            ext = make_external_evalset(t, wavs=(('free-001.wav', 2.0), ('read-001.wav', 2.5),
                                                 ('free-002.wav', 1.25)))
            _rec, out_dir, code, out, err = self.run_build(t, ext)
            self.assertNotEqual(code, 0)
            self.assertIn('same audio', err)
            self.assertFalse(os.path.exists(os.path.join(out_dir, 'user_set.jsonl')))

    def test_assert_audio_disjoint_fires_and_passes(self):
        with tempfile.TemporaryDirectory() as t:
            a, c = os.path.join(t, 'a.wav'), os.path.join(t, 'c.wav')
            write_wav(a, 1.0)
            write_wav(c, 1.5)
            eval_hashes = {b.audio_sha256(a)}
            with self.assertRaises(AssertionError):
                b.assert_audio_disjoint([a], eval_hashes)
            # #247: the same sound in the other format is the same clip
            flac = os.path.join(t, 'a.flac')
            samples, rate = sf.read(a, dtype='int16')
            sf.write(flac, samples, rate)
            with self.assertRaises(AssertionError):
                b.assert_audio_disjoint([flac], eval_hashes)
            self.assertEqual(b.assert_audio_disjoint([c], eval_hashes), 1)

    def test_a_missing_or_empty_external_eval_set_is_an_error(self):
        with tempfile.TemporaryDirectory() as t:
            _rec, out_dir, code, _out, err = self.run_build(t, os.path.join(t, 'nowhere'))
            self.assertEqual(code, 2)
            self.assertIn('eval set', err)
            self.assertFalse(os.path.exists(os.path.join(out_dir, 'user_set.jsonl')))

    def test_an_external_eval_set_without_audio_is_an_error(self):
        with tempfile.TemporaryDirectory() as t:
            ext = make_external_evalset(t, wavs=())
            _rec, out_dir, code, _out, err = self.run_build(t, ext)
            self.assertEqual(code, 2)
            self.assertIn('no .wav', err)
            self.assertFalse(os.path.exists(os.path.join(out_dir, 'user_set.jsonl')))

    def test_the_external_read_is_strict_and_the_local_one_is_not(self):
        with tempfile.TemporaryDirectory() as t:
            ext = make_external_evalset(t)
            rec = make_rec_dir(t)
            with mock.patch.object(b.store, 'eval_wavs', wraps=b.store.eval_wavs) as spy:
                b.build(rec, os.path.join(t, 'out'), evalset_dirs=[ext])
            self.assertIn(mock.call(ext, strict=True), spy.call_args_list)
            self.assertIn(mock.call(rec, strict=False), spy.call_args_list)

    def test_nothing_but_counts_is_printed(self):
        with tempfile.TemporaryDirectory() as t:
            ext = make_external_evalset(t)
            _rec, _out_dir, code, out, err = self.run_build(t, ext)
            self.assertEqual(code, 0, err)
            for text in [SECRET, '這是測試', '新的']:
                self.assertNotIn(text, out + err)


if __name__ == '__main__':
    unittest.main()
