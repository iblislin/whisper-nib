# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tests for tools/nonspeech_score.py (#177): what counts as output, the per-group counts, the paired
comparison, the rule that a private clip's text is never printed, and that the `app` arm really asks the
server for VAD (a VAD arm that silently ran without it would report the no-VAD number under the VAD name).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_nonspeech_score
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import importlib.util
import io
import json
import tempfile
import types
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
_SPEC = importlib.util.spec_from_file_location('nonspeech_score', os.path.join(REPO, 'tools', 'nonspeech_score.py'))
sc = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(sc)


def row(cid, group, hyp, private=False):
    return {'id': cid, 'group': group, 'hyp': hyp, 'raw': hyp, 'private': private}


class Counting(unittest.TestCase):
    def test_empty_and_blank_are_no_output_and_a_mark_alone_is_output_without_words(self):
        self.assertFalse(sc.has_output(''))
        self.assertFalse(sc.has_output('  \n'))
        self.assertTrue(sc.has_output('。'))
        self.assertFalse(sc.has_words('。…'))
        self.assertTrue(sc.has_words('好。'))
        self.assertTrue(sc.has_words('3'))

    def test_summary_counts_per_group_and_in_total(self):
        rows = [row('1', 'silence', ''), row('2', 'silence', '好。'), row('3', 'typing', '。'),
                row('4', 'typing', ''), row('5', 'typing', '嗨')]
        s = sc.summarize(rows)
        self.assertEqual((s['clips'], s['any_output'], s['with_words']), (5, 3, 2))
        self.assertEqual(s['by_group'], {'silence': (2, 1, 1), 'typing': (3, 2, 1)})

    def test_paired_counts_only_the_clips_both_runs_have(self):
        a = [row('1', 'g', 'x'), row('2', 'g', 'x'), row('3', 'g', ''), row('4', 'g', ''), row('9', 'g', 'x')]
        b = [row('1', 'g', 'y'), row('2', 'g', ''), row('3', 'g', 'y'), row('4', 'g', '')]
        self.assertEqual(sc.paired(a, b), (1, 1, 1, 1))


class Privacy(unittest.TestCase):
    def run_summary(self, rows):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, 'run.jsonl')
            with open(path, 'w', encoding='utf-8') as f:
                for r in rows:
                    f.write(json.dumps(r, ensure_ascii=False) + '\n')
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                sc.main(['summary', '--show-text', path])
            return out.getvalue()

    def test_texts_of_a_public_run_are_shown_most_frequent_first(self):
        out = self.run_summary([row('1', 'g', '謝謝。'), row('2', 'g', '謝謝。'), row('3', 'g', '好')])
        self.assertIn('2 x 謝謝。', out)
        self.assertLess(out.index('謝謝。'), out.index('好'))

    def test_a_run_with_a_private_clip_never_prints_a_text(self):
        out = self.run_summary([row('1', 'own-silence', '一句秘密', private=True), row('2', 'g', '公開的字')])
        self.assertNotIn('一句秘密', out)
        self.assertNotIn('公開的字', out)
        self.assertIn('withheld', out)
        self.assertIn('2 clips', out)


class FakeBackend(object):
    made = []

    def __init__(self, opts, log=None, log_dir=None):
        self.opts = opts
        FakeBackend.made.append(self)

    def close(self):
        pass

    def transcribe(self, audio, rate):
        return ''


class AppArm(unittest.TestCase):
    def args(self, vad_model):
        return types.SimpleNamespace(server='/x/whisper-server', model='/x/model.bin', vad_model=vad_model,
                                     device='cpu', threads=2)

    def test_the_app_arm_sends_vad_to_the_server_and_the_no_vad_arm_does_not(self):
        from whisperwriter import whispercpp_backend
        with tempfile.NamedTemporaryFile(suffix='.bin') as vad, \
                mock.patch.object(whispercpp_backend, 'WhisperCppBackend', FakeBackend):
            on = sc.app_decoder(self.args(vad.name), vad=True)
            off = sc.app_decoder(self.args(vad.name), vad=False)
        self.assertTrue(on.describe['vad'])
        self.assertIn(('vad', 'true'), on.describe['fields'].items())
        self.assertIn(('vad_threshold', '0.5'), on.describe['fields'].items())
        self.assertFalse(off.describe['vad'])
        self.assertIn(('vad', 'false'), off.describe['fields'].items())
        self.assertNotIn('vad_threshold', off.describe['fields'])

    def test_the_shipped_options_are_the_ones_the_arm_decodes_with(self):
        from whisperwriter import whispercpp_backend
        with tempfile.NamedTemporaryFile(suffix='.bin') as vad, \
                mock.patch.object(whispercpp_backend, 'WhisperCppBackend', FakeBackend):
            sc.app_decoder(self.args(vad.name), vad=True)
        opts = FakeBackend.made[-1].opts
        self.assertEqual((opts['language'], opts['temperature'], opts['hotwords'], opts['suppress_nst']),
                         ('zh', 0.0, '', True))
        self.assertFalse(opts['condition_on_previous_text'])    # #325

    def test_a_missing_vad_model_stops_the_app_arm_instead_of_running_without_vad(self):
        from whisperwriter import whispercpp_backend
        with mock.patch.object(whispercpp_backend, 'WhisperCppBackend', FakeBackend):
            with contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(SystemExit):
                    sc.app_decoder(self.args('/nonexistent/silero.bin'), vad=True)


if __name__ == '__main__':
    unittest.main()
