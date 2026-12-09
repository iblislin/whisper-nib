# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tests for src/whisperwriter/postprocess.py: the content steps of the post-processing pipeline,
shared by the app and by a server that post-processes for its clients (#19).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_postprocess

The module must stay importable on its own: no Qt, no ConfigManager, no pydantic. The
behaviour of the passes themselves is pinned by tests/test_replacements_dsl.py,
tests/test_exclamation_context.py, tests/test_opencc_cache.py and the transcription spec
tests, which call them through whisperwriter.transcription (the names are re-exported).
"""
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(REPO, 'src')
sys.path.insert(0, SRC)
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter import config_models  # noqa: E402
from whisperwriter import postprocess  # noqa: E402
from whisperwriter import transcription  # noqa: E402

with open(os.path.join(REPO, 'tests', 'replacements_dsl_cases.json'), encoding='utf-8') as f:
    CASES = json.load(f)


class ContentSteps(unittest.TestCase):
    def test_content_steps_runs_the_shared_dsl_cases(self):
        self.assertGreaterEqual(len(CASES), 30)
        for case in CASES:
            with self.subTest(case['name']):
                self.assertEqual(
                    postprocess.content_steps(case['input'], {'replacements': case['spec']}),
                    case['expected'])

    def test_no_options_only_drops_fffd_and_strips(self):
        self.assertEqual(postprocess.content_steps('  a�b \n', {}), 'ab')

    def test_every_step_is_off_unless_asked_for(self):
        text = '你好!! hello世界'
        self.assertEqual(postprocess.content_steps(text, {}), text)
        self.assertEqual(postprocess.content_steps(text, {'opencc_config': 'off'}), text)

    def test_the_steps_run_in_the_documented_order(self):
        # Replacements run before exclamation-to-period: the '。' the second step makes is
        # never seen by the rule, and the first step's output is what the second one reads.
        options = {'replacements': ['。=>X'], 'exclamation_to_period': True}
        self.assertEqual(postprocess.content_steps('好!', options), '好。')
        # Collapse runs after exclamation-to-period: '好!!' is '好。。' by then.
        options = {'exclamation_to_period': True, 'collapse_punctuation': True}
        self.assertEqual(postprocess.content_steps('好!!', options), '好。')
        # Spacing runs last, after collapse.
        options = {'collapse_punctuation': True, 'cjk_latin_spacing': True}
        self.assertEqual(postprocess.content_steps('用Python,,好', options), '用 Python,好')

    def test_opencc_with_a_keep_list(self):
        # Uses the PyPI opencc package when the command line tool is absent; skip without it.
        try:
            import opencc  # noqa: F401
        except ImportError:
            self.skipTest('the opencc package is not installed')
        options = {'opencc_config': 's2twp', 'opencc_keep': ['软件']}
        postprocess._clear_opencc_converters()
        self.addCleanup(postprocess._clear_opencc_converters)
        converted = postprocess.content_steps('软件 和 网络', options)
        self.assertTrue(converted.startswith('软件'), converted)
        self.assertNotIn('网络', converted)

    def test_a_response_style_mapping_with_unknown_keys_is_tolerated(self):
        options = {'cjk_latin_spacing': True, 'a_future_step': True}
        self.assertEqual(postprocess.content_steps('用Python', options), '用 Python')


class Isolation(unittest.TestCase):
    def test_module_has_no_configmanager(self):
        self.assertNotIn('ConfigManager', vars(postprocess))
        self.assertNotIn('config_models', vars(postprocess))

    def test_importing_it_alone_pulls_in_no_qt_pydantic_or_application_module(self):
        probe = (
            'import sys\n'
            f'sys.path.insert(0, {SRC!r})\n'
            'import whisperwriter.postprocess\n'
            "banned = ('PySide6', 'pydantic', 'whisperwriter.utils',\n"
            "          'whisperwriter.config_models', 'whisperwriter.i18n')\n"
            'print(sorted(m for m in sys.modules if m in banned or m.startswith(banned)))\n')
        done = subprocess.run([sys.executable, '-c', probe], capture_output=True, text=True,
                              timeout=60, check=True, env={**os.environ, 'PYTHONPATH': ''})
        self.assertEqual(done.stdout.strip(), '[]', done.stderr)


class LogSink(unittest.TestCase):
    def tearDown(self):
        postprocess.set_logger(transcription._log_content_step)   # what the app installs

    def test_the_module_is_silent_until_a_sink_is_installed(self):
        postprocess.set_logger(None)
        with mock.patch('builtins.print') as printed:
            self.assertEqual(postprocess.apply_replacements('x', ['bad item']), 'x')
        printed.assert_not_called()

    def test_an_installed_sink_gets_the_messages(self):
        seen = []
        postprocess.set_logger(seen.append)
        self.assertEqual(postprocess.apply_replacements('Darker', ['Darker=>Docker', 'bad']),
                         'Docker')
        self.assertEqual(seen, ["ignoring malformed replacement 'bad'",
                                "replaced 'Darker' -> 'Docker' x1"])

    def test_the_app_routes_the_messages_to_console_print(self):
        # transcription installs the sink at import and nothing else resets it
        self.assertIs(postprocess._logger, transcription._log_content_step)
        with mock.patch.object(transcription.ConfigManager, 'console_print') as printed:
            transcription.apply_replacements('x', ['bad'])
        printed.assert_called_once_with("ignoring malformed replacement 'bad'")


class AppSeams(unittest.TestCase):
    def test_transcription_re_exports_the_moved_names(self):
        for name in ('apply_replacements', 'parse_replacement_rules', 'replacement_items',
                     'collapse_punctuation', 'exclamation_to_period', 'cjk_latin_spacing',
                     'drop_unmatched_close_paren', 'convert_keeping', 'convert_with_opencc',
                     'opencc_uses_package', 'REPLACEMENT_MALFORMED',
                     'REPLACEMENT_LOOSE_NON_ASCII', 'OPENCC_CLI_TIMEOUT_SECONDS',
                     '_simplified_form', '_opencc_converter', '_clear_opencc_converters'):
            self.assertIs(getattr(transcription, name), getattr(postprocess, name), name)

    def test_post_process_content_is_content_steps_over_the_config_section(self):
        section = {'cjk_latin_spacing': True}
        with mock.patch.object(transcription.ConfigManager, 'get_config_section',
                               return_value=section):
            self.assertEqual(transcription.post_process_content(' 用Python '), '用 Python')

    def test_the_copied_list_items_matches_config_models(self):
        for value in (None, '', 'a, b,,c', ['a', ' b ', '', 3, None], ('x', ' y'), 5, {}):
            with self.subTest(value=value):
                self.assertEqual(postprocess._list_items(value), config_models.list_items(value))


if __name__ == '__main__':
    unittest.main()
