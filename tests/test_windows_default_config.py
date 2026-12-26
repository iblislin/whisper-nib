# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The MSI's default config (tools/make_windows_default_config.py) and the OpenCC it relies on.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_windows_default_config

The frozen Windows app has no OpenCC command-line tool and converts with the PyPI `opencc`
package instead (transcription.convert_with_opencc). The parity tests run the same text
through both on this machine; they are skipped where either is missing, and the selftest
in the Windows workflow checks the Windows side against OPENCC_PROBE_EXPECTED.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import os
import shutil
import subprocess
import sys
import unittest
from unittest import mock

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tools'))
sys.dont_write_bytecode = True

from whisperwriter import config_models  # noqa: E402
import make_windows_default_config as mk  # noqa: E402
from whisperwriter import selftest  # noqa: E402
from whisperwriter import transcription  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

# What selftest.OPENCC_PROBE must become under the shipped post-processing settings
# (s2tw, opencc_keep shielding 文件/參數). One home, shared with the Windows workflow,
# which compares the frozen app's output with it.
with open(os.path.join(REPO, 'packaging', 'windows', 'smoke-expect.json'), encoding='utf-8') as _f:
    OPENCC_PROBE_EXPECTED = json.load(_f)['opencc_probe']

PARITY_CORPUS = [
    '他用软件通过网络发送信息，程序打印出内存地址',
    '这个文件的参数和函数的类型都在设备上，权限也要检查',
    '我刚把 Kafka 的 consumer group 重设，然后在 GitLab 开了一个 MR',
    '云端服务器的数据库连接池满了，请帮我看一下日志',
    '鼠标、键盘与显示器；硬盘里的视频文件夹',
    '“引号”与「括号」——还有省略号……',
]


def schema_keys(schema):
    """The key path of every setting in a schema tree: a node that holds a 'value' is one."""
    found, pending = [], [((), schema)]
    while pending:
        trail, node = pending.pop()
        for name, child in node.items():
            if not isinstance(child, dict):
                continue
            if 'value' in child:
                found.append(trail + (name,))
            else:
                pending.append((trail + (name,), child))
    return found


def leaf_paths(tree):
    """The key path of every non-mapping value in a nested mapping."""
    found, pending = [], [((), tree)]
    while pending:
        trail, node = pending.pop()
        for name, child in node.items():
            if isinstance(child, dict):
                pending.append((trail + (name,), child))
            else:
                found.append(trail + (name,))
    return found


def overlaid(base, top):
    """A copy of `base` with `top` laid over it: where both hold a mapping the two are merged
    key by key, anywhere else the value from `top` replaces the one in `base`."""
    result = dict(base)
    for name, value in top.items():
        below = result.get(name)
        if isinstance(below, dict) and isinstance(value, dict):
            result[name] = overlaid(below, value)
        else:
            result[name] = value
    return result


class Helpers(unittest.TestCase):
    """The three tree helpers above, on hand-written trees (the tests below lean on them)."""

    def test_overlaid_merges_mappings_and_replaces_everything_else(self):
        base = {'a': {'x': 1, 'y': 2}, 'b': [1, 2], 'c': 3}
        top = {'a': {'y': 20, 'z': 30}, 'b': [9], 'd': {'k': 4}}
        self.assertEqual(overlaid(base, top),
                         {'a': {'x': 1, 'y': 20, 'z': 30}, 'b': [9], 'c': 3, 'd': {'k': 4}})
        self.assertEqual(base, {'a': {'x': 1, 'y': 2}, 'b': [1, 2], 'c': 3})   # base is untouched

    def test_overlaid_lets_a_scalar_replace_a_mapping_and_back(self):
        self.assertEqual(overlaid({'a': {'x': 1}}, {'a': 5}), {'a': 5})
        self.assertEqual(overlaid({'a': 5}, {'a': {'x': 1}}), {'a': {'x': 1}})

    def test_leaf_paths_lists_every_non_mapping_value(self):
        tree = {'a': {'b': {'c': 1}, 'd': None}, 'e': [1, 2], 'f': {}}
        self.assertEqual(sorted(leaf_paths(tree)), [('a', 'b', 'c'), ('a', 'd'), ('e',)])

    def test_schema_keys_lists_the_nodes_that_hold_a_value(self):
        schema = {'s': {'one': {'value': 1, 'type': 'int'}, 'sub': {'two': {'value': 2}}},
                  'top': {'value': 0}, 'note': 'text'}
        self.assertEqual(sorted(schema_keys(schema)), [('s', 'one'), ('s', 'sub', 'two'), ('top',)])


class DefaultConfig(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = mk.build_config()
        with open(mk.TEMPLATE, encoding='utf-8') as f:
            cls.template = yaml.safe_load(f)
        cls.schema = ConfigManager.load_config_schema()

    def test_vocabulary_and_post_processing_come_from_the_template(self):
        self.assertEqual(self.config['model_options']['common'], self.template['model_options']['common'])
        self.assertEqual(self.config['post_processing'], self.template['post_processing'])
        self.assertIn('文件', self.config['post_processing']['opencc_keep'])   # control: the template was read

    def test_the_shipped_vocabulary_is_neutral(self):
        # issue #43: no maintainer's vocabulary in the shipped default; users add their own
        self.assertEqual(self.config['model_options']['common']['hotwords'], [])
        self.assertEqual(self.config['post_processing']['replacements'], [])
        self.assertIsNone(self.config['model_options']['common']['initial_prompt'])     # #315

    def test_switches_to_the_bundled_whisper_cpp(self):
        mo = self.config['model_options']
        self.assertFalse(mo['use_api'])
        self.assertEqual(mo['local']['backend'], 'whispercpp')
        self.assertTrue(mo['local']['vad_filter'])
        wc = mo['whispercpp']
        for key in ('server_path', 'model_path', 'vad_model_path'):
            self.assertFalse(os.path.isabs(wc[key]), f'{key} must be relative to the install dir')
        self.assertEqual(wc['server_path'], 'whisper.cpp/whisper-server.exe')
        self.assertEqual(wc['device'], 'gpu')
        self.assertTrue(wc['suppress_nst'])
        # a string after the YAML round trip, not YAML 1.1's bare-on/off boolean
        self.assertEqual(wc['flash_attn'], 'auto')
        self.assertIsNone(mo['api']['base_url'])    # not the template's tunnel; empty = OpenAI (#86)

    def test_windows_keys_from_the_template_survive(self):
        ro = self.config['recording_options']
        self.assertEqual(ro['activation_key'], self.template['recording_options']['activation_key'])
        self.assertEqual(self.config['correction_popup']['hotkey'], 'win+q')

    def test_a_new_user_starts_in_continuous_mode(self):
        # maintainer 2026-12-15: the shipped default is 「連續」, whatever the template (the
        # maintainer's own Windows twin) uses; an existing user's file is never re-seeded
        self.assertEqual(self.config['recording_options']['recording_mode'], 'continuous')

    def test_recordings_are_bounded(self):
        self.assertGreater(self.config['misc']['save_recordings'], 0)
        self.assertLess(self.config['misc']['save_recordings'], 10000)

    def test_every_key_is_a_schema_key(self):
        known = set(schema_keys(self.schema))
        self.assertGreater(len(known), 40, 'control: the schema was walked')
        self.assertGreater(len(list(leaf_paths(self.config))), 40, 'control: the config was walked')
        # rc.7 item 1: `schema_version` is the file's version, not a setting
        # (#254: misc.status_place is one setting whose value is a mapping)
        unknown = [p for p in leaf_paths(self.config)
                   if p not in known and p[:-1] not in known and p != ('schema_version',)]
        self.assertEqual(unknown, [])
        self.assertEqual(self.config['schema_version'], config_models.SCHEMA_VERSION)

    def test_render_round_trips_and_explains_itself(self):
        text = mk.render(self.config, commit='abc1234', date='2026-12-02')
        self.assertTrue(text.startswith('# WhisperNib'))
        self.assertIn('docs/replacements-dsl.md', text)
        self.assertEqual(yaml.safe_load(text), self.config)


def load_shipped_config():
    """A ConfigManager whose config is schema defaults + the MSI default config."""
    cm = ConfigManager()
    cm.schema = cm.load_config_schema()
    cm.config = cm.load_default_config()

    cm.config = overlaid(cm.config, mk.build_config())
    cm.config['misc']['print_to_terminal'] = False
    return cm


class OpenCCParity(unittest.TestCase):
    def setUp(self):
        transcription._simplified_form.cache_clear()
        self.addCleanup(transcription._simplified_form.cache_clear)
        p = mock.patch.object(ConfigManager, '_instance', load_shipped_config())
        p.start()
        self.addCleanup(p.stop)

    def require_both(self):
        if not shutil.which('opencc'):
            self.skipTest('no opencc CLI here')
        try:
            import opencc  # noqa: F401
        except ImportError:
            self.skipTest('no PyPI opencc here')

    def pypi(self, fn, *args):
        transcription._simplified_form.cache_clear()
        with mock.patch.object(transcription.shutil, 'which', return_value=None):
            return fn(*args)

    def cli(self, fn, *args):
        transcription._simplified_form.cache_clear()
        return fn(*args)

    def test_control_the_two_paths_really_differ(self):
        self.require_both()
        with mock.patch.object(transcription.subprocess, 'run', side_effect=AssertionError('CLI used')):
            self.pypi(transcription.convert_with_opencc, '软件', 's2tw')   # must not touch the CLI
        with mock.patch.object(transcription.subprocess, 'run',
                               wraps=subprocess.run) as run:
            self.cli(transcription.convert_with_opencc, '软件', 's2tw')
        run.assert_called_once()

    def test_frozen_build_never_calls_an_opencc_on_path(self):
        # CI run 46905573668: the runner has an unrelated opencc on PATH, spoken to in cp1252.
        try:
            import opencc  # noqa: F401
        except ImportError:
            self.skipTest('no PyPI opencc here')
        with mock.patch.object(transcription.sys, 'frozen', True, create=True), \
                mock.patch.object(transcription.shutil, 'which', return_value='/x/opencc'), \
                mock.patch.object(transcription.subprocess, 'run', side_effect=AssertionError('CLI used')):
            self.assertEqual(transcription.convert_with_opencc('软件', 's2tw'), '軟件')

    def test_conversion_is_identical(self):
        self.require_both()
        for config in ('s2tw', 's2twp', 't2s'):
            for text in PARITY_CORPUS:
                with self.subTest(config=config, text=text):
                    self.assertEqual(self.cli(transcription.convert_with_opencc, text, config),
                                     self.pypi(transcription.convert_with_opencc, text, config))

    def test_full_post_processing_is_identical(self):
        self.require_both()
        for text in PARITY_CORPUS + [selftest.OPENCC_PROBE]:
            with self.subTest(text=text):
                self.assertEqual(self.cli(transcription.post_process_transcription, text),
                                 self.pypi(transcription.post_process_transcription, text))

    def test_probe_expectation(self):
        try:
            import opencc  # noqa: F401
        except ImportError:
            self.skipTest('no PyPI opencc here')
        self.assertEqual(self.pypi(transcription.post_process_transcription, selftest.OPENCC_PROBE),
                         OPENCC_PROBE_EXPECTED)

    def test_probe_is_not_already_traditional(self):
        # The probe must change under conversion, or a dead OpenCC would pass the CI check.
        self.assertNotEqual(selftest.OPENCC_PROBE, OPENCC_PROBE_EXPECTED)


if __name__ == '__main__':
    unittest.main()
