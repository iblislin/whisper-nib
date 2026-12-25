# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tests for tools/evalset_drafts.py (third-party-model drafts for the eval tool's listen mode).

Run:  ~/venv/whisper-nib-314/bin/python tests/test_evalset_drafts.py -v

Every test builds a synthetic recordings dir with silent wavs under a TemporaryDirectory, so
the real recordings/ (the user's voice and dictation) is never read, and no model is loaded:
the transcriber is a fake.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import hashlib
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
sys.path.insert(0, os.path.join(REPO, 'src'))
_SPEC = importlib.util.spec_from_file_location(
    'evalset_drafts', os.path.join(REPO, 'tools', 'evalset_drafts.py'))
d = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(d)

from whisperwriter import transcription
from whisperwriter.evalset import store

SR = 16000
MARKER = 'ZQXINDEXTEXTzqx'      # sits in index.tsv's text column; a plan must never carry it
WAVS = [('20261101-000001-001.wav', 5.0), ('20261101-000002-002.wav', 6.0),
        ('20261101-000003-003.wav', 15.0), ('20261101-000004-004.wav', 45.0),
        ('20261101-000005-005.wav', 2.0)]       # too short: never planned


def write_wav(path, seconds):
    sf.write(path, np.zeros(int(SR * seconds), dtype=np.int16), SR, subtype='PCM_16')


def make_rec(root):
    rec = os.path.join(root, 'rec')
    os.makedirs(rec)
    with open(os.path.join(rec, 'index.tsv'), 'w', encoding='utf-8') as f:
        for wav, seconds in WAVS:
            write_wav(os.path.join(rec, wav), seconds)
            f.write(f'{wav}\t0.4\t{MARKER} {wav}\n')
    return rec


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = d.main(argv)
    return code, out.getvalue(), err.getvalue()


def jsonl(path):
    with open(path, encoding='utf-8') as f:
        return [json.loads(line) for line in f if line.strip()]


class PlanTest(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.rec = make_rec(self._t.name)
        self.plan = os.path.join(self._t.name, 'plan.json')

    def test_plan_is_the_windows_own_queue(self):
        code, out, err = run(['plan', '--recordings-dir', self.rec, '-o', self.plan])
        self.assertEqual(code, 0, err)
        with open(self.plan, encoding='utf-8') as f:
            data = json.load(f)
        names = [c['wav'] for c in data['clips']]
        self.assertEqual(names, [w for w, _ in store.draft_plan(self.rec)])
        self.assertEqual(sorted(names), sorted(w for w, s in WAVS if s >= 3))
        self.assertEqual(set(data['clips'][0]), {'wav', 'duration', 'bucket'})
        self.assertIn('4 clips (', out)

    def test_plan_carries_no_text_and_is_private(self):
        run(['plan', '--recordings-dir', self.rec, '-o', self.plan])
        with open(self.plan, encoding='utf-8') as f:
            self.assertNotIn(MARKER, f.read())
        self.assertEqual(stat.S_IMODE(os.stat(self.plan).st_mode), 0o600)

    def test_an_empty_plan_is_a_failure(self):
        with tempfile.TemporaryDirectory() as t:
            code, _out, _err = run(['plan', '--recordings-dir', t, '-o', self.plan])
        self.assertEqual(code, 1)

    def test_plan_leaves_saved_and_skipped_clips_out(self):
        store.save_clip(self.rec, kind='free', ref='x', source_wav=WAVS[0][0])
        store.skip_clip(self.rec, WAVS[1][0])
        run(['plan', '--recordings-dir', self.rec, '-o', self.plan])
        with open(self.plan, encoding='utf-8') as f:
            names = [c['wav'] for c in json.load(f)['clips']]
        self.assertEqual(sorted(names), sorted([WAVS[2][0], WAVS[3][0]]))


class FakeTranscriber:
    """Stands in for transcription.transcribe_local: one fixed text per wav length."""
    def __init__(self, texts):
        self.texts = texts          # {seconds: text}
        self.calls = []

    def __call__(self, audio, model=None, context=None):
        self.calls.append((len(audio) / SR, model))
        return self.texts.get(len(audio) / SR, 'x')


class DraftTest(unittest.TestCase):
    META = {'draft_model': 'org/stock@rev123', 'model_id': 'large-v3-turbo',
            'model_repo': 'org/stock', 'revision': 'rev123', 'language': 'zh',
            'postproc': 'content-steps-abc', 'app_version': '9.9', 'decode': {'vad_filter': True}}

    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.addCleanup(self._t.cleanup)
        self.rec = make_rec(self._t.name)
        self.out = os.path.join(self._t.name, 'drafts.jsonl')
        self.model = os.path.join(self._t.name, 'ggml.bin')
        with open(self.model, 'wb') as f:
            f.write(b'stock')

    def patched(self, texts):
        fake = FakeTranscriber(texts)
        return fake, mock.patch.object(transcription, 'transcribe_local', fake), \
            mock.patch.object(transcription, 'post_process_content', lambda t: t.strip())

    def test_rows_hold_the_text_the_model_and_the_order(self):
        fake, a, b = self.patched({5.0: ' 第一句 ', 6.0: '第二句', 15.0: '第三句'})
        names = [WAVS[0][0], WAVS[1][0], WAVS[2][0]]
        with a, b, contextlib.redirect_stderr(io.StringIO()):
            written, empty = d.draft_clips(self.rec, names, 'MODEL', self.META, self.out)
        self.assertEqual((written, empty), (3, 0))
        rows = jsonl(self.out)
        self.assertEqual([r['wav'] for r in rows], names)
        self.assertEqual([r['draft'] for r in rows], ['第一句', '第二句', '第三句'])
        for r in rows:
            for key, value in self.META.items():
                self.assertEqual(r[key], value)
            self.assertIn('created', r)
        self.assertTrue(all(model == 'MODEL' for _, model in fake.calls))
        self.assertEqual(stat.S_IMODE(os.stat(self.out).st_mode), 0o600)
        self.assertFalse(os.path.exists(self.out + '.tmp'))

    def test_the_window_reads_what_the_tool_wrote(self):
        fake, a, b = self.patched({5.0: '第一句'})
        with a, b, contextlib.redirect_stderr(io.StringIO()):
            d.draft_clips(self.rec, [WAVS[0][0]], 'MODEL', self.META, self.out)
        os.makedirs(os.path.join(self.rec, 'evalset'))
        os.replace(self.out, os.path.join(self.rec, 'evalset', 'drafts.jsonl'))
        self.assertEqual(store.load_drafts(self.rec),
                         {WAVS[0][0]: {'draft': '第一句', 'draft_model': 'org/stock@rev123'}})

    def test_an_empty_draft_gets_no_row(self):
        fake, a, b = self.patched({5.0: '   ', 6.0: '有字'})
        with a, b, contextlib.redirect_stderr(io.StringIO()):
            written, empty = d.draft_clips(self.rec, [WAVS[0][0], WAVS[1][0]], 'M',
                                           self.META, self.out)
        self.assertEqual((written, empty), (1, 1))
        self.assertEqual([r['wav'] for r in jsonl(self.out)], [WAVS[1][0]])

    def test_a_clip_kept_in_its_original_quality_reaches_the_model_at_16k_mono(self):
        # #247: 5.0 s is what the fake transcriber sees only when 48 kHz stereo became 16 kHz mono
        name = '20261101-000009-009.flac'
        sf.write(os.path.join(self.rec, name), np.zeros((48000 * 5, 2), dtype=np.int16), 48000,
                 subtype='PCM_16')
        fake, a, b = self.patched({5.0: '一句'})
        with a, b, contextlib.redirect_stderr(io.StringIO()):
            d.draft_clips(self.rec, [name], 'M', self.META, self.out)
        self.assertEqual([r['draft'] for r in jsonl(self.out)], ['一句'])

    def run_cmd(self, argv, texts=None):
        """cmd_draft with the model, configuration and model lookup replaced by fakes."""
        fake, a, b = self.patched(texts or {})
        prov = {'language': 'zh', 'decode': {'vad_filter': True},
                'post_processing': {'opencc_config': 's2tw', 'replacements': []}}
        with a, b, \
                mock.patch.object(d, 'configure_stock', return_value=prov) as cfg, \
                mock.patch.object(transcription, 'create_local_model',
                                  return_value='MODEL') as create, \
                mock.patch.object(d, 'STOCK_SHA256', hashlib.sha256(b'stock').hexdigest()):
            code, out, err = run(argv + ['--model', self.model])
        return code, out, err, cfg, create

    def test_cmd_draft_from_a_recordings_dir_covers_the_plan(self):
        code, out, err, _cfg, _create = self.run_cmd(
            ['draft', '--recordings-dir', self.rec, '-o', self.out],
            {5.0: '甲', 6.0: '乙', 15.0: '丙', 45.0: '丁'})
        self.assertEqual(code, 0, err)
        self.assertEqual([r['wav'] for r in jsonl(self.out)],
                         [w for w, _ in store.draft_plan(self.rec)])
        self.assertIn('4 written', out)
        self.assertIn('ggerganov/whisper.cpp/ggml-large-v3-turbo.bin@', out)
        for text in ('甲', '乙', '丙', '丁', MARKER):      # counts only, never a transcript
            self.assertNotIn(text, out + err)
        self.assertEqual(jsonl(self.out)[0]['postproc'],
                         d.postproc_version({'opencc_config': 's2tw', 'replacements': []}))

    def test_cmd_draft_from_a_plan_and_a_folder_of_copies(self):
        plan = os.path.join(self._t.name, 'plan.json')
        run(['plan', '--recordings-dir', self.rec, '-o', plan])
        copies = os.path.join(self._t.name, 'copies')
        os.makedirs(copies)
        with open(plan, encoding='utf-8') as f:
            clips = json.load(f)['clips']
        for c in clips:
            os.link(os.path.join(self.rec, c['wav']), os.path.join(copies, c['wav']))
        code, out, err, _cfg, _create = self.run_cmd(
            ['draft', '--plan', plan, '--wav-dir', copies, '-o', self.out], {5.0: '甲'})
        self.assertEqual(code, 0, err)
        self.assertEqual(len(jsonl(self.out)), 4)

    def test_a_missing_wav_is_refused_before_any_model_loads(self):
        plan = os.path.join(self._t.name, 'plan.json')
        run(['plan', '--recordings-dir', self.rec, '-o', plan])
        copies = os.path.join(self._t.name, 'copies')
        os.makedirs(copies)
        code, _out, err, cfg, create = self.run_cmd(
            ['draft', '--plan', plan, '--wav-dir', copies, '-o', self.out])
        self.assertEqual(code, 2)
        self.assertIn('4 of 4 planned wavs are not in', err)
        cfg.assert_not_called()
        create.assert_not_called()
        self.assertFalse(os.path.exists(self.out))

    def test_another_model_than_the_stock_one_is_refused_before_it_loads(self):
        for content in (b'a fine-tune', None):
            with self.subTest(content=content):
                if content is None:
                    os.unlink(self.model)
                else:
                    with open(self.model, 'wb') as f:
                        f.write(content)
                code, _out, err, cfg, create = self.run_cmd(
                    ['draft', '--recordings-dir', self.rec, '-o', self.out])
                self.assertEqual(code, 2)
                self.assertIn('huggingface.co' if content is None else 'SHA-256 differs', err)
                cfg.assert_not_called()
                create.assert_not_called()
                self.assertFalse(os.path.exists(self.out))

    def test_an_existing_output_needs_force(self):
        with open(self.out, 'w') as f:
            f.write('old\n')
        code, _out, err, cfg, _create = self.run_cmd(
            ['draft', '--recordings-dir', self.rec, '-o', self.out])
        self.assertEqual(code, 2)
        cfg.assert_not_called()
        with open(self.out) as f:
            self.assertEqual(f.read(), 'old\n')
        code, _out, err, _cfg, _create = self.run_cmd(
            ['draft', '--recordings-dir', self.rec, '-o', self.out, '--force'], {5.0: '甲'})
        self.assertEqual(code, 0, err)

    def test_postproc_version_follows_the_options(self):
        a = d.postproc_version({'opencc_config': 's2tw', 'replacements': []})
        self.assertEqual(a, d.postproc_version({'replacements': [], 'opencc_config': 's2tw'}))
        self.assertNotEqual(a, d.postproc_version({'opencc_config': 's2tw',
                                                   'replacements': ['a=>b']}))


class StockConfigTest(unittest.TestCase):
    """configure_stock really takes the maintainer's vocabulary out of the effective config."""

    def test_hotwords_prompt_replacements_and_model_path_are_gone(self):
        from whisperwriter.utils import ConfigManager
        with tempfile.TemporaryDirectory() as root:
            repo = os.path.join(root, 'repo')
            os.makedirs(os.path.join(repo, 'src'))
            with open(os.path.join(repo, 'src', 'config.yaml'), 'w', encoding='utf-8') as f:
                f.write('model_options:\n'
                        '  common:\n    hotwords: [SECRETWORD, glab]\n'
                        '    initial_prompt: "SECRETPROMPT"\n    temperature: 0.2\n'
                        '  whispercpp:\n    model_path: /nonexistent/finetune\n    device: cpu\n'
                        '  local:\n    vad_filter: false\n'
                        'post_processing:\n  replacements: ["Darker=>Docker"]\n'
                        '  opencc_config: s2tw\n')
            old_cwd, old_env = os.getcwd(), os.environ.get('WHISPERWRITER_PROFILE')
            self.addCleanup(setattr, ConfigManager, '_instance', None)

            def restore():
                os.chdir(old_cwd)
                if old_env is None:
                    os.environ.pop('WHISPERWRITER_PROFILE', None)
                else:
                    os.environ['WHISPERWRITER_PROFILE'] = old_env
            self.addCleanup(restore)
            ConfigManager._instance = None

            # Positive control: the file's vocabulary does load before it is taken out.
            os.chdir(repo)
            ConfigManager.initialize()
            self.assertEqual(ConfigManager.get_config_section('model_options', 'common')
                             ['initial_prompt'], 'SECRETPROMPT')
            ConfigManager._instance = None

            with contextlib.redirect_stdout(io.StringIO()):
                prov = d.configure_stock(repo, '/nonexistent/stock.bin')
            common = ConfigManager.get_config_section('model_options', 'common')
            post = ConfigManager.get_config_section('post_processing')
            self.assertFalse(common['hotwords'])
            self.assertFalse(common['initial_prompt'])
            self.assertEqual(common['language'], 'zh')
            self.assertEqual(transcription.local_backend(), transcription.BACKEND_WHISPERCPP)
            self.assertEqual(ConfigManager.get_config_section('model_options', 'whispercpp')['model_path'],
                             '/nonexistent/stock.bin')
            self.assertEqual(post['replacements'], [])
            self.assertEqual(post['opencc_config'], 's2tw')       # the app's own pipeline stays
            # decoding options are the file's own, and recorded
            self.assertEqual(prov['decode']['temperature'], 0.2)
            self.assertIs(prov['decode']['vad_filter'], False)
            self.assertEqual(prov['decode']['device'], 'cpu')
            self.assertNotIn('SECRET', json.dumps(prov, ensure_ascii=False))


if __name__ == '__main__':
    unittest.main()
