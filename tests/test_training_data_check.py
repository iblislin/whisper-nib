# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#68: the training skill's data check (`tools/gpu-train/skill/whisper-personal-training/scripts/
check_data.py`) on a made-up recordings folder: synthetic tones, invented labels, nothing real.

One test per guard, each with the case that must pass beside it: the last row per clip decides;
only `accept` / `edit` are labels; an `exclude` record, or a name in training-exclusions.jsonl, is
counted as excluded and never used (#186's hook, `is_excluded`, and the app's own reader, held to
the same answer); a `silence` label is counted apart; a clip cut from an excluded record is left out
of the evaluation set; a clip named in the evaluation set (withdrawn ones too) stays out; a training
clip with the same AUDIO as an evaluation clip blocks; missing audio, a clip over 30 s and an empty
label are left out and counted; minutes and the English share are measured; no evaluation set, or
no usable clip, blocks; the minute and evaluation bands give the verdicts SKILL.md tells the user;
a format other than 16 kHz mono 16-bit warns; the report never holds a label. And parity: the
check keeps exactly the clips tools/build_r4_user_set.py (the build step) keeps.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python tools/run_tests_parallel.py --modules test_training_data_check
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import importlib.util
import io
import json
import struct
import tempfile
import unittest
import wave

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(REPO, 'tools', 'gpu-train', 'skill', 'whisper-personal-training', 'scripts')
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.dont_write_bytecode = True


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check_data = load(os.path.join(SCRIPTS, 'check_data.py'), 'training_check_data')

SECRET = '機密句子不可外流'           # a label that must never appear in the report


def write_wav(path, seconds, rate=16000, channels=1, width=2, tone=440):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    frames = int(seconds * rate)
    with wave.open(path, 'wb') as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(rate)
        # a different tone per file, so no two files share their bytes by accident
        sample = (tone % 1000) + 1
        w.writeframes(struct.pack('<h', sample) * frames * channels if width == 2
                      else bytes([sample % 256]) * frames * channels)


class Folder:
    """A recordings folder written row by row."""

    def __init__(self, testcase):
        tmp = tempfile.TemporaryDirectory()
        testcase.addCleanup(tmp.cleanup)
        self.root = tmp.name
        self.rows = []
        self.eval_rows = []
        self.exclusions = []
        self.tone = 100

    def exclude(self, wav, excluded=True):
        """One line of training-exclusions.jsonl, as the app appends it (#186)."""
        self.exclusions.append(json.dumps({'wav': wav, 'excluded': excluded,
                                           'ts': '2026-12-20T00:00:00+00:00'}))

    def raw_exclusion(self, line):
        self.exclusions.append(line)

    def label(self, wav, action='edit', text='今天測試 Docker 部署', seconds=5.0, audio=True, **kw):
        self.tone += 7
        kw.setdefault('tone', self.tone)
        if audio:
            write_wav(os.path.join(self.root, 'labeled', wav), seconds, **kw)
        self.rows.append({'wav': wav, 'action': action, 'draft': 'x', 'corrected': text})

    def row(self, **row):
        self.rows.append(row)

    def evalclip(self, cid, wav, ref='評估句子', seconds=4.0, withdrawn=False, source_wav=None, tone=None):
        self.tone += 7
        write_wav(os.path.join(self.root, 'evalset', wav), seconds, tone=tone or self.tone)
        row = {'id': cid, 'kind': 'free', 'wav': wav, 'ref': ref, 'duration': seconds}
        if source_wav:
            row['source_wav'] = source_wav
        if withdrawn:
            row.update(withdrawn=True, rev=2)
        self.eval_rows.append(row)

    def flush(self):
        with open(os.path.join(self.root, 'corrections.jsonl'), 'w', encoding='utf-8') as f:
            for r in self.rows:
                f.write(json.dumps(r, ensure_ascii=False) + '\n')
        if self.eval_rows:
            with open(os.path.join(self.root, 'evalset', 'evalset.jsonl'), 'w', encoding='utf-8') as f:
                for r in self.eval_rows:
                    f.write(json.dumps(r, ensure_ascii=False) + '\n')
        if self.exclusions:
            with open(os.path.join(self.root, 'training-exclusions.jsonl'), 'w', encoding='utf-8') as f:
                f.write(''.join(line + '\n' for line in self.exclusions))
        return self.root

    def report(self, *evalset_dirs):
        return check_data.check(self.flush(), evalset_dirs)


def levels(report):
    return {measure: level for measure, level, _text in report['verdicts']}


class WhatCountsAsTrainingData(unittest.TestCase):
    def setUp(self):
        self.f = Folder(self)
        self.f.evalclip('e1', 'eval-1.wav')

    def test_control_an_edit_and_an_accept_are_used(self):
        self.f.label('a.wav', 'edit')
        self.f.label('b.wav', 'accept')
        self.assertEqual(self.f.report()['train_clips'], 2)

    def test_the_last_row_per_clip_decides(self):
        self.f.label('a.wav', 'edit')
        self.f.row(wav='a.wav', action='weak', corrected='x')
        r = self.f.report()
        self.assertEqual((r['train_clips'], r['left_out']['not_a_label']), (0, 1))

    def test_a_weak_row_is_not_a_label(self):
        self.f.label('a.wav', 'weak')
        self.assertEqual(self.f.report()['left_out']['not_a_label'], 1)

    def test_an_excluded_record_is_counted_and_never_used(self):
        self.f.label('a.wav', 'edit')
        self.f.label('b.wav', 'edit')
        self.f.row(wav='b.wav', action='exclude')
        r = self.f.report()
        self.assertEqual((r['train_clips'], r['left_out']['excluded']), (1, 1))

    def test_the_exclusion_hook_is_the_one_place_that_decides(self):
        """#186: whatever is_excluded says leaves the record out, before any other rule."""
        self.f.label('a.wav', 'edit')
        self.f.label('b.wav', 'edit')
        real = check_data.is_excluded
        check_data.is_excluded = lambda row, wav, rec: wav == 'a.wav'
        self.addCleanup(setattr, check_data, 'is_excluded', real)
        r = self.f.report()
        self.assertEqual((r['train_clips'], r['left_out']['excluded']), (1, 1))

    def test_missing_audio_a_long_clip_and_an_empty_label_are_left_out(self):
        self.f.label('ok.wav')
        self.f.label('gone.wav', audio=False)
        self.f.label('long.wav', seconds=31.0)
        self.f.label('empty.wav', text='   ')
        r = self.f.report()
        self.assertEqual(r['train_clips'], 1)
        self.assertEqual((r['left_out']['missing_wav'], r['left_out']['too_long'],
                          r['left_out']['empty_text']), (1, 1, 1))

    def test_the_normalised_text_is_preferred(self):
        self.f.label('a.wav', text='   ')
        self.f.rows[-1]['corrected_normalized'] = '有正規化後的文字'
        self.assertEqual(self.f.report()['train_clips'], 1)

    def test_minutes_and_english_share(self):
        self.f.label('a.wav', text='部署到 Kubernetes', seconds=30.0)
        self.f.label('b.wav', text='純中文的句子', seconds=30.0)
        r = self.f.report()
        self.assertEqual(r['train_minutes'], 1.0)
        self.assertEqual(r['train_english_share'], 0.5)


class TheExclusionsFile(unittest.TestCase):
    """#186: training-exclusions.jsonl (append-only, the last line per wav wins, read with the
    app's rule); a silence label is an empty target, counted apart from training text."""

    def setUp(self):
        self.f = Folder(self)
        self.f.evalclip('e1', 'eval-1.wav')

    def test_an_excluded_record_in_the_file_is_counted_and_never_used(self):
        self.f.label('a.wav', 'edit')
        self.f.label('b.wav', 'edit')
        self.f.exclude('b.wav')
        r = self.f.report()
        self.assertEqual((r['train_clips'], r['left_out']['excluded']), (1, 1))

    def test_the_last_line_per_wav_decides_so_including_again_brings_it_back(self):
        self.f.label('a.wav', 'edit')
        self.f.label('b.wav', 'edit')
        self.f.exclude('b.wav')
        self.f.exclude('b.wav', False)
        r = self.f.report()
        self.assertEqual((r['train_clips'], r['left_out']['excluded']), (2, 0))

    def test_lines_the_app_ignores_are_ignored_here_too(self):
        self.f.label('a.wav', 'edit')
        self.f.label('c.wav', 'edit')
        self.f.label('d.wav', 'edit')
        self.f.raw_exclusion('{not json')
        self.f.raw_exclusion('[1, 2]')
        self.f.raw_exclusion(json.dumps({'wav': '../c.wav', 'excluded': True}))
        self.f.raw_exclusion(json.dumps({'wav': 'c.wav', 'excluded': 'yes'}))
        self.f.raw_exclusion(json.dumps({'wav': 'd.wav', 'excluded': True}))
        r = self.f.report()
        self.assertEqual((r['train_clips'], r['left_out']['excluded']), (2, 1))   # a and c kept, d out

    def test_the_check_and_the_app_read_the_same_set(self):
        """The skill copies the app's reader (it runs outside the repository, so it cannot import
        the module); this holds the copy to the app's answer on one shared fixture."""
        from whisperwriter import training_exclusion as app
        self.f.exclude('b.wav')
        self.f.exclude('x.wav')
        self.f.exclude('x.wav', False)
        self.f.exclude('c.wav', True)
        self.f.exclude('c.wav', False)
        self.f.exclude('c.wav', True)
        self.f.raw_exclusion('garbage')
        self.f.raw_exclusion('"a string"')
        self.f.raw_exclusion(json.dumps({'wav': 'sub/d.wav', 'excluded': True}))
        self.f.raw_exclusion(json.dumps({'wav': 'e.wav', 'excluded': 1}))
        self.f.raw_exclusion(json.dumps({'wav': 'f.wav', 'excluded': None}))
        root = self.f.flush()
        want = app.excluded_wavs(root)
        self.assertEqual(want, {'b.wav', 'c.wav'})              # control: the fixture means something
        self.assertEqual(check_data.excluded_wavs(root), want)
        empty = Folder(self).flush()                            # no file at all
        self.assertEqual(check_data.excluded_wavs(empty), app.excluded_wavs(empty))
        self.assertEqual(check_data.excluded_wavs(empty), set())

    def test_an_excluded_silence_label_counts_as_excluded(self):
        self.f.label('quiet.wav', 'silence', text='')
        self.f.exclude('quiet.wav')
        r = self.f.report()
        self.assertEqual((r['left_out']['excluded'], r['left_out']['silence']), (1, 0))

    def test_a_silence_label_is_counted_apart_and_is_not_training_text(self):
        self.f.label('a.wav', 'edit')
        self.f.label('quiet.wav', 'silence', text='')
        r = self.f.report()
        self.assertEqual((r['train_clips'], r['left_out']['silence'], r['left_out']['not_a_label']),
                         (1, 1, 0))

    def test_an_eval_clip_cut_from_an_excluded_record_is_not_in_the_set(self):
        f = Folder(self)
        f.label('src.wav', 'edit')
        f.label('kept.wav', 'edit')
        f.exclude('src.wav')
        f.evalclip('e1', 'eval-1.wav', source_wav='src.wav')
        f.evalclip('e2', 'eval-2.wav', source_wav='kept.wav')
        r = f.report()
        self.assertEqual(r['eval_clips'], 1)                    # control: the clip cut from kept.wav
        self.assertEqual(r['eval_audio_hashed'], 2)             # its audio still counts
        self.assertEqual(r['overlap_by_name'], 1)               # kept.wav is named in the set


class TheEvaluationSet(unittest.TestCase):
    def setUp(self):
        self.f = Folder(self)

    def test_no_evaluation_set_blocks(self):
        self.f.label('a.wav')
        r = self.f.report()
        self.assertTrue(r['blocking'])
        self.assertEqual(levels(r)['evaluation set'], 'block')

    def test_control_with_an_evaluation_set_nothing_blocks(self):
        self.f.label('a.wav')
        self.f.evalclip('e1', 'eval-1.wav')
        self.assertFalse(self.f.report()['blocking'])

    def test_a_clip_named_in_the_evaluation_set_stays_out_withdrawn_too(self):
        self.f.label('a.wav')
        self.f.label('src.wav')
        self.f.label('w.wav')
        self.f.evalclip('e1', 'eval-1.wav', source_wav='src.wav')
        self.f.evalclip('e2', 'w.wav', withdrawn=True)
        r = self.f.report()
        self.assertEqual((r['train_clips'], r['overlap_by_name']), (1, 2))
        self.assertEqual(r['eval_clips'], 1)            # the withdrawn one is not in the set
        self.assertFalse(r['blocking'])

    def test_the_same_audio_under_another_name_blocks(self):
        self.f.label('a.wav', tone=555)
        self.f.evalclip('e1', 'other-name.wav', seconds=5.0, tone=555)
        r = self.f.report()
        self.assertEqual(r['overlap_by_audio'], 1)
        self.assertTrue(r['blocking'])
        self.assertEqual(levels(r)['overlap'], 'block')

    def test_control_different_audio_does_not_block(self):
        self.f.label('a.wav', tone=555)
        self.f.evalclip('e1', 'other-name.wav', seconds=5.0, tone=556)
        r = self.f.report()
        self.assertEqual((r['overlap_by_audio'], r['blocking']), (0, False))

    def test_an_evaluation_set_from_another_computer(self):
        self.f.label('a.wav', tone=777)
        other = Folder(self)
        other.evalclip('x1', 'elsewhere.wav', seconds=5.0, tone=777)
        other.flush()
        r = self.f.report(other.root)
        self.assertEqual((r['eval_folders'], r['eval_clips'], r['overlap_by_audio']), (1, 1, 1))


class Verdicts(unittest.TestCase):
    def verdict(self, minutes, eval_clips=40):
        r = {'train_clips': 10 if minutes else 0, 'train_minutes': minutes, 'eval_clips': eval_clips,
             'eval_minutes': 10.0, 'overlap_by_name': 0, 'overlap_by_audio': 0,
             'train_audio_hashed': 10, 'eval_audio_hashed': 40, 'train_english_share': 0.5,
             'eval_english_share': 0.5, 'audio_formats': {'16000 Hz, 1 ch, 16-bit': 50}}
        return check_data.verdicts(r)

    def test_the_minute_bands(self):
        for minutes, level in ((5.0, 'too-little'), (25.0, 'borderline'), (39.5, 'enough'),
                               (60.0, 'enough'), (106.0, 'more-helps')):
            out, _blocking = self.verdict(minutes)
            self.assertEqual(out[0][1], level, minutes)
        out, blocking = self.verdict(0.0)
        self.assertEqual((out[0][1], blocking), ('block', True))

    def test_the_evaluation_bands(self):
        for clips, level in ((10, 'too-little'), (25, 'borderline'), (35, 'enough')):
            out, _b = self.verdict(50.0, clips)
            self.assertEqual(out[1][1], level, clips)

    def test_the_reference_points_and_their_limit_are_in_the_words(self):
        out, _b = self.verdict(50.0)
        self.assertIn('5.98 % to 4.07 %', out[0][2])

    def test_an_english_gap_warns(self):
        r = {'train_clips': 10, 'train_minutes': 50.0, 'eval_clips': 40, 'eval_minutes': 10.0,
             'overlap_by_name': 0, 'overlap_by_audio': 0, 'train_audio_hashed': 10,
             'eval_audio_hashed': 40, 'train_english_share': 0.1, 'eval_english_share': 0.7,
             'audio_formats': {}}
        out, _b = check_data.verdicts(r)
        self.assertEqual({m: lv for m, lv, _t in out}['English words'], 'warn')

    def test_another_audio_format_warns(self):
        f = Folder(self)
        f.label('a.wav')
        f.label('b.wav', rate=44100, channels=2)
        f.evalclip('e1', 'eval-1.wav')
        r = f.report()
        self.assertEqual(levels(r)['audio format'], 'warn')
        self.assertIn('44100 Hz, 2 ch, 16-bit', r['audio_formats'])


class Privacy(unittest.TestCase):
    def test_the_printed_and_json_reports_hold_no_label_and_no_file_name(self):
        f = Folder(self)
        f.label('2026-12-19_secret-name.wav', text=SECRET + ' Kafka')
        f.evalclip('e1', 'eval-secret.wav', ref=SECRET)
        root = f.flush()
        for argv in ([], ['--json']):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                code = check_data.main(['--recordings', root] + argv)
            self.assertEqual(code, 0)
            text = out.getvalue()
            self.assertIn('train_clips' if argv else 'usable for training', text)   # control
            self.assertGreater(len(text), 200)
            for needle in (SECRET, 'secret-name', 'eval-secret', root):
                self.assertNotIn(needle, text)

    def test_exit_codes(self):
        f = Folder(self)
        f.label('a.wav')
        root = f.flush()
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(check_data.main(['--recordings', root]), 2)          # no evaluation set
            self.assertEqual(check_data.main(['--recordings', os.path.join(root, 'nope')]), 1)


class ParityWithTheBuildStep(unittest.TestCase):
    """The data check and tools/build_r4_user_set.py keep the same clips (the check is what the
    user is told; the build step is what is trained on)."""

    def test_the_same_clips_are_kept(self):
        try:
            import soundfile  # noqa: F401
        except ImportError:
            self.skipTest('soundfile is not installed')
        build = load(os.path.join(REPO, 'tools', 'build_r4_user_set.py'), 'build_r4_user_set')
        f = Folder(self)
        f.label('a.wav')
        f.label('b.wav', 'accept')
        f.label('c.wav', 'weak')
        f.label('d.wav')
        f.row(wav='d.wav', action='exclude')
        f.label('e.wav', seconds=31.0)
        f.label('f.wav', audio=False)
        f.label('named.wav')
        f.evalclip('e1', 'named.wav')
        f.label('g.wav')
        f.exclude('g.wav')                       # #186: excluded in the file, not by a row
        f.label('quiet.wav', 'silence', text='')
        root = f.flush()
        report = check_data.check(root)
        rows, _n, _bad = build.last_rows_by_wav(os.path.join(root, 'corrections.jsonl'))
        from whisperwriter.evalset import store
        from whisperwriter import training_exclusion
        entries, _counts = build.select(rows, root, store.eval_wavs(root, strict=True),
                                        excluded=training_exclusion.excluded_wavs(root))
        training = [e for e in entries if not e.get('silence')]
        self.assertEqual(len(training), 2)                      # control: a and b
        self.assertEqual(report['train_clips'], len(training))
        silence = [e for e in entries if e.get('silence')]
        self.assertEqual(len(silence), 1)                       # control: quiet.wav
        self.assertEqual(report['left_out']['silence'], len(silence))


if __name__ == '__main__':
    unittest.main()
