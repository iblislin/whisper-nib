# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.6 item 5, the packaging side: the frozen Windows app counts the prompt tokens too.

The counters (src/whisperwriter/prompt_budget.py) need the `tokenizers` package and a multilingual Whisper
`tokenizer.json`; the MSI has neither a Hugging Face cache nor a CTranslate2 model folder. So the
bundle carries `tokenizers` (hash-locked, with the dependencies its metadata makes `pip check`
demand) and assets/whisper-tokenizer.json, which `find_tokenizer_file` falls back to, and the
frozen selftest counts a known string and CI compares the number.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_bundled_tokenizer
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter import prompt_budget  # noqa: E402

BUNDLED = os.path.join(REPO, 'assets', 'whisper-tokenizer.json')
PROBE = 'Claude Code, glab snippet, MCP'
PROBE_TOKENS = 11


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding='utf-8') as f:
        return f.read()


class TheBundledFile(unittest.TestCase):
    def test_it_is_the_multilingual_whisper_tokenizer_and_counts_a_known_string(self):
        self.assertTrue(os.path.isfile(BUNDLED))
        tokenizer = prompt_budget.load_tokenizer(BUNDLED)
        self.assertEqual(prompt_budget.count_tokens(PROBE, tokenizer), PROBE_TOKENS)
        self.assertEqual(prompt_budget.count_tokens('', tokenizer), 0)
        with open(BUNDLED, encoding='utf-8') as f:
            languages = {token['content'] for token in json.load(f)['added_tokens']}
        self.assertIn('<|zh|>', languages)      # multilingual, not the .en vocabulary

    def test_the_path_comes_from_the_bundle_dir_not_the_working_directory(self):
        with tempfile.TemporaryDirectory() as bundle:
            os.makedirs(os.path.join(bundle, 'assets'))
            with mock.patch('whisperwriter.app_paths.bundle_dir', return_value=bundle):
                self.assertEqual(prompt_budget.bundled_tokenizer_file(), None)      # not there
                open(os.path.join(bundle, 'assets', 'whisper-tokenizer.json'), 'w').close()
                self.assertEqual(prompt_budget.bundled_tokenizer_file(),
                                 os.path.join(bundle, 'assets', 'whisper-tokenizer.json'))
        self.assertEqual(prompt_budget.bundled_tokenizer_file(), BUNDLED)


class TheLookup(unittest.TestCase):
    def test_with_no_hub_cache_the_bundled_file_is_what_counts(self):
        with mock.patch.object(prompt_budget, 'default_cache_dirs', return_value=[]):
            self.assertEqual(prompt_budget.find_tokenizer_file(None, None), BUNDLED)
            self.assertEqual(prompt_budget.find_tokenizer_file(None, 'small'), BUNDLED)
            tokenizer = prompt_budget.tokenizer_for(None, None)
        self.assertEqual(prompt_budget.count_tokens(PROBE, tokenizer), PROBE_TOKENS)

    def test_a_models_own_file_and_a_cached_model_still_come_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            mine = os.path.join(tmp, 'tokenizer.json')
            open(mine, 'w').close()
            self.assertEqual(prompt_budget.find_tokenizer_file(tmp, None, cache_dirs=[]), mine)
            with mock.patch.object(prompt_budget, 'default_cache_dirs', return_value=[]):
                self.assertEqual(prompt_budget.find_tokenizer_file(tmp, None), mine)

    def test_an_english_only_choice_never_gets_the_multilingual_file(self):
        with mock.patch.object(prompt_budget, 'default_cache_dirs', return_value=[]):
            self.assertIsNone(prompt_budget.find_tokenizer_file(None, 'base.en'))

    def test_an_explicit_cache_list_means_only_there(self):
        # (the existing contract: a caller that names the folders to look in gets nothing else)
        self.assertIsNone(prompt_budget.find_tokenizer_file(None, None, cache_dirs=[]))
        self.assertEqual(prompt_budget.find_tokenizer_file(None, None, cache_dirs=[], bundled=BUNDLED),
                         BUNDLED)


class TheSelftestReport(unittest.TestCase):
    def test_it_counts_the_known_string_with_the_bundled_file(self):
        from whisperwriter import selftest
        report = {}
        with contextlib.redirect_stdout(io.StringIO()):
            selftest.add_tokenizer(report)
        self.assertEqual(report['token_probe'], PROBE)
        self.assertEqual(report['token_probe_count'], PROBE_TOKENS)
        self.assertIsNone(report['token_probe_reason'])
        self.assertIs(report['token_probe_table'], True)        # #381

    def test_a_missing_package_is_reported_with_its_reason_not_a_number(self):
        from whisperwriter import selftest
        report = {}
        with mock.patch.object(prompt_budget, 'tokenizer_for',
                               side_effect=prompt_budget.TokenizerUnavailable(prompt_budget.REASON_NO_PACKAGE)), \
                contextlib.redirect_stdout(io.StringIO()):
            selftest.add_tokenizer(report)
        self.assertIsNone(report['token_probe_count'])
        self.assertIn('tokenizers', report['token_probe_reason'])

    def test_the_expected_number_is_the_one_in_the_smoke_expectations(self):
        expect = json.loads(read('packaging', 'windows', 'smoke-expect.json'))
        self.assertEqual(expect['token_probe'], PROBE)
        self.assertEqual(expect['token_probe_count'], PROBE_TOKENS)

    def test_ci_fails_a_selftest_that_could_not_count_or_counted_wrong(self):
        import ci
        good = {'token_probe': PROBE, 'token_probe_count': PROBE_TOKENS, 'token_probe_reason': None,
                'token_probe_table': True}
        with contextlib.redirect_stdout(io.StringIO()):
            ci.check_tokenizer(good)
            for bad in ({'token_probe_count': None, 'token_probe_reason': 'no package'},
                        {'token_probe_count': PROBE_TOKENS + 1},
                        {'token_probe': 'other'}, {'token_probe_count': 0}, {'token_probe_table': False}):
                with self.subTest(bad=bad), self.assertRaises(SystemExit):
                    ci.check_tokenizer(dict(good, **bad))
            with self.assertRaises(SystemExit):
                ci.check_tokenizer({})

    def test_both_selftest_checks_include_it(self):
        import ci
        from test_ci_app_only import full_report, no_model_report
        rep = full_report(token_probe_count=None)
        self.addCleanup(os.remove, rep['server_log'])
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit):
                ci.check_selftest_report(rep)
            with self.assertRaises(SystemExit):
                ci.check_no_model_report(no_model_report(token_probe_count=None))


class ThePackaging(unittest.TestCase):
    def test_the_spec_bundles_tokenizers_and_the_file_and_still_leaves_huggingface_hub_out(self):
        spec = read('packaging', 'windows', 'whisperwriter.spec')
        excludes = spec[spec.index('excludes = ['):]
        self.assertNotIn("'tokenizers'", excludes)
        self.assertIn("'huggingface_hub'", excludes)
        self.assertIn("os.path.join(ASSETS, 'whisper-tokenizer.json'), 'assets'", spec)
        self.assertIn("os.path.join(ASSETS, 'whisper-tokens.bin'), 'assets'", spec)     # #381
        self.assertIn("'tokenizers'", spec[:spec.index('excludes = [')])          # a hidden import
        self.assertIn("'whisperwriter.prompt_budget'", spec)

    def test_tokenizers_is_locked_with_hashes_and_so_is_everything_pip_check_wants(self):
        lock = read('packaging', 'windows', 'requirements.txt')
        for name in ('tokenizers', 'huggingface-hub', 'click', 'filelock', 'fsspec', 'hf-xet'):
            # #17: exported from poetry.lock, so each line carries an environment marker
            block = re.search(rf'^{re.escape(name)}==[\w.]+(?: ;[^\\\n]*)? \\\n'
                              rf'((?:    --hash=sha256:[0-9a-f]{{64}} \\\n)*'
                              rf'    --hash=sha256:[0-9a-f]{{64}}\n)', lock, re.M)
            with self.subTest(package=name):
                self.assertIsNotNone(block, f'{name} is not locked with hashes')
        self.assertIn('"tokenizers==', read('pyproject.toml'))

    def test_the_licence_notice_covers_the_package_and_the_vocabulary_file(self):
        import notices
        self.assertIn('tokenizers', notices.FALLBACKS)
        self.assertTrue(os.path.isfile(notices.FALLBACKS['tokenizers'][1]))
        names = [e.name for e in notices.hand_entries(None, 'v1.9.6', None, REPO)]
        self.assertTrue([n for n in names if 'whisper-tokenizer.json' in n])
        self.assertIn('whisper-tokenizer.json', read('LICENSING.md'))


if __name__ == '__main__':
    unittest.main()
