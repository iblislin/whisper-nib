# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tests for tools/export_ios_settings.py.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_export_ios_settings

Everything runs in temporary directories: a fake config.yaml, a throwaway source repo
for source_commit, and a throwaway "iOS repo" with a bare origin, so publishing and the
no-op-when-unchanged path are exercised for real without touching either real checkout.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools'))
sys.dont_write_bytecode = True

import export_ios_settings as exp  # noqa: E402

GIT_ENV = {'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@example.invalid',
           'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@example.invalid',
           'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1'}


def sh(*args, cwd=None):
    return subprocess.run(args, cwd=cwd, check=True, capture_output=True, text=True,
                          env={**os.environ, **GIT_ENV}).stdout


def write_config(path, replacements, hotwords='Kafka, Claude Code', keep='文件'):
    with open(path, 'w', encoding='utf-8') as f:
        f.write('model_options:\n  common:\n    hotwords: ' + json.dumps(hotwords) + '\n'
                'post_processing:\n'
                '  opencc_config: s2tw\n'
                '  opencc_keep: ' + json.dumps(keep, ensure_ascii=False) + '\n'
                '  replacements: ' + json.dumps(replacements, ensure_ascii=False) + '\n'
                '  collapse_punctuation: true\n')


class SchemaDetection(unittest.TestCase):
    def pp(self, spec):
        return {'replacements': spec}

    def test_plain_rules_are_schema_1(self):
        self.assertEqual(exp.schema_version_for(self.pp('Darker=>Docker, 收按=>提案')), 1)
        self.assertEqual(exp.schema_version_for(self.pp('')), 1)
        self.assertEqual(exp.schema_version_for(self.pp('a~b=>x')), 1)  # "~" not leading

    def test_any_loose_rule_is_schema_2(self):
        self.assertEqual(exp.schema_version_for(self.pp('Darker=>Docker,  ~clode=>Claude')), 2)

    def test_min_app_build_table_covers_every_schema(self):
        self.assertEqual(set(exp.MIN_APP_BUILD), {1, 2})
        self.assertEqual(exp.MIN_APP_BUILD[1], 2)
        self.assertGreater(exp.MIN_APP_BUILD[2], exp.MIN_APP_BUILD[1])

    def test_replacement_problems(self):
        self.assertEqual(exp.replacement_problems(',, a=>b,'), [])
        self.assertEqual([p for p, _ in exp.replacement_problems('a=>b, foo, =>x, ~收按=>提案')], [2, 3, 4])


class Payload(unittest.TestCase):
    def test_defaults_fill_missing_keys_and_types(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, 'config.yaml')
            write_config(cfg, '~clode=>Claude')
            p = exp.build_payload(exp.load_config(cfg), 'abc1234')
        self.assertEqual(p['schema_version'], 2)
        self.assertEqual(p['min_app_build'], exp.MIN_APP_BUILD[2])
        self.assertEqual(p['source_commit'], 'abc1234')
        self.assertEqual(p['hotwords'], 'Kafka, Claude Code')
        pp = p['post_processing']
        self.assertEqual(set(pp), set(exp.POST_PROCESSING_STR_KEYS + exp.POST_PROCESSING_BOOL_KEYS))
        self.assertEqual(pp['opencc_config'], 's2tw')
        self.assertIs(pp['collapse_punctuation'], True)
        self.assertIs(pp['add_trailing_space'], True)       # schema default
        self.assertIs(pp['remove_capitalization'], False)   # schema default
        for key in exp.POST_PROCESSING_STR_KEYS:
            self.assertIsInstance(pp[key], str)


    def test_an_excluded_word_is_not_told_to_the_phone(self):      # #507
        sys.path.insert(0, os.path.join(REPO, 'src'))
        from whispernib import personal_dictionary as pd
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, 'config.yaml')
            write_config(cfg, '')
            hand = os.path.join(d, 'personal-dictionary.json')
            pd.HandFile(hand).change('kafka', pd.BLOCKED)
            with mock.patch('whispernib.app_paths.personal_dictionary_path', return_value=hand):
                p = exp.build_payload(exp.load_config(cfg), 'abc1234')
            with open(cfg, encoding='utf-8') as f:
                self.assertIn('Kafka', f.read(), 'the stored list stays')
        self.assertEqual(p['hotwords'], 'Claude Code')


class Publish(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = self.tmp.name
        self.cfg = os.path.join(d, 'config.yaml')
        self.out = os.path.join(d, 'ios-settings.json')
        self.src = os.path.join(d, 'src')
        self.ios = os.path.join(d, 'ios')
        self.origin = os.path.join(d, 'origin.git')
        sh('git', 'init', '-q', '-b', 'main', self.src)
        sh('git', 'commit', '-q', '--allow-empty', '-m', 'src', cwd=self.src)
        sh('git', 'init', '-q', '--bare', '-b', 'main', self.origin)
        sh('git', 'init', '-q', '-b', 'main', self.ios)
        sh('git', 'commit', '-q', '--allow-empty', '-m', 'init', cwd=self.ios)
        sh('git', 'remote', 'add', 'origin', self.origin, cwd=self.ios)
        sh('git', 'push', '-q', 'origin', 'main', cwd=self.ios)
        self.old_env = dict(os.environ)
        os.environ.update(GIT_ENV)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old_env)
        self.tmp.cleanup()

    def run_export(self, *extra):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = exp.main(['--config', self.cfg, '--out', self.out,
                           '--ios-repo', self.ios, '--source-repo', self.src, *extra])
        return rc, buf.getvalue()

    def origin_count(self):
        return int(sh('git', '--git-dir', self.origin, 'rev-list', '--count', 'main'))

    def test_first_run_commits_and_pushes_then_unchanged_is_a_noop(self):
        write_config(self.cfg, 'Darker=>Docker, ~clode=>Claude')
        rc, out = self.run_export('--trailer', 'X-Test: 1')
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.origin_count(), 2)
        msg = sh('git', '--git-dir', self.origin, 'log', '-1', '--format=%B', 'main')
        self.assertTrue(msg.startswith('settings: sync from whisper-writer '), msg)
        self.assertIn('X-Test: 1', msg)
        with open(os.path.join(self.ios, exp.IOS_REL_PATH), encoding='utf-8') as f:
            published = json.load(f)
        self.assertEqual(published['schema_version'], 2)
        with open(self.out, encoding='utf-8') as f:
            self.assertEqual(json.load(f), published)

        # A new source commit and a new timestamp alone are not a change.
        sh('git', 'commit', '-q', '--allow-empty', '-m', 'unrelated', cwd=self.src)
        rc, out = self.run_export()
        self.assertEqual(rc, 0)
        self.assertIn('unchanged', out)
        self.assertEqual(self.origin_count(), 2)

        # A real change is published again.
        write_config(self.cfg, 'Darker=>Docker')
        rc, out = self.run_export()
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.origin_count(), 3)
        self.assertIn('schema_version: 2 -> 1', out)

    def test_dry_run_writes_nothing_and_prints_counts_not_text(self):
        write_config(self.cfg, 'Darker=>Docker, ~clode=>Claude', hotwords='SecretTerm, Other')
        rc, out = self.run_export('--dry-run')
        self.assertEqual(rc, 0)
        self.assertIn('replacements: 0 rules (0 loose) -> 2 rules (1 loose)', out)
        self.assertIn('hotwords:', out)
        self.assertNotIn('SecretTerm', out)
        self.assertNotIn('Darker', out)
        self.assertFalse(os.path.exists(os.path.join(self.ios, exp.IOS_REL_PATH)))
        self.assertFalse(os.path.exists(self.out))
        self.assertEqual(self.origin_count(), 1)

    def test_invalid_rule_refuses_to_export(self):
        write_config(self.cfg, 'Darker=>Docker, ~收按=>提案')
        with contextlib.redirect_stderr(io.StringIO()):
            rc, _ = self.run_export()
        self.assertEqual(rc, 2)
        self.assertFalse(os.path.exists(os.path.join(self.ios, exp.IOS_REL_PATH)))

    def test_only_the_settings_file_is_committed(self):
        with open(os.path.join(self.ios, 'other.txt'), 'w') as f:
            f.write('x')
        sh('git', 'add', 'other.txt', cwd=self.ios)
        write_config(self.cfg, 'Darker=>Docker')
        rc, out = self.run_export('--no-push')
        self.assertEqual(rc, 0, out)
        files = sh('git', 'show', '--name-only', '--format=', 'HEAD', cwd=self.ios).split()
        self.assertEqual(files, [exp.IOS_REL_PATH])
        self.assertEqual(self.origin_count(), 1)


if __name__ == '__main__':
    unittest.main()
