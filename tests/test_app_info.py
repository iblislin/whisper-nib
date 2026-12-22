# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
app_info: what the 「關於」 section says about this build (rc.4 wave E).

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_app_info
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import subprocess
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())   # rc.4 wave F: these tests pin the zh-TW wording, now the translation

from whisperwriter import app_info  # noqa: E402

FROZEN_INFO = {'version': '0.2.0-rc.4', 'commit': '6d4f8c2' + '0' * 33, 'build_date': '2026-12-06'}


def config(use_api=False, backend='whispercpp', channel='beta'):
    return {'model_options': {'use_api': use_api, 'local': {'backend': backend}},
            'updates': {'channel': channel}}


def runner(outputs):
    """A fake subprocess.run answering `git <args>` from {args tuple: stdout or Exception}."""
    def run(cmd, **_kw):
        answer = outputs.get(tuple(cmd[3:]))     # cmd = ['git', '-C', repo, ...]
        if isinstance(answer, BaseException):
            raise answer
        if answer is None:
            return subprocess.CompletedProcess(cmd, 128, '', 'fatal')
        return subprocess.CompletedProcess(cmd, 0, answer + '\n', '')
    return run


class SourceVersion(unittest.TestCase):
    def test_git_describe_when_tags_exist(self):
        run = runner({('describe', '--tags', '--always', '--dirty'): 'win-v0.2.0-rc.3-45-g6d4f8c2',
                      ('rev-parse', '--short', 'HEAD'): '6d4f8c2',
                      ('log', '-1', '--format=%cs'): '2026-12-06'})
        self.assertEqual(app_info.source_build('/repo', run),
                         {'version': 'win-v0.2.0-rc.3-45-g6d4f8c2', 'commit': '6d4f8c2',
                          'build_date': '2026-12-06'})

    def test_dev_sha_when_describe_fails(self):
        run = runner({('rev-parse', '--short', 'HEAD'): '6d4f8c2'})
        self.assertEqual(app_info.source_build('/repo', run)['version'], 'dev (6d4f8c2)')

    def test_dev_without_git(self):
        def run(cmd, **_kw):
            raise FileNotFoundError('git')
        info = app_info.source_build('/repo', run)
        self.assertEqual(info['version'], 'dev')
        self.assertIsNone(info['commit'])


class Facts(unittest.TestCase):
    def facts(self, **kw):
        defaults = dict(config=config(), frozen=True, build=FROZEN_INFO, variant='q8_0',
                        qt_version='6.12.1', pyside_version='6.12.1')
        defaults.update(kw)
        return dict(app_info.version_facts(**defaults))

    def test_frozen_build(self):
        facts = self.facts()
        self.assertEqual(facts['版本'], '0.2.0-rc.4')
        self.assertEqual(facts['更新管道'], 'beta')
        self.assertEqual(facts['Commit'], '6d4f8c2')    # short form shown
        self.assertEqual(facts['建置日期'], '2026-12-06')
        self.assertEqual(facts['模型'], 'q8_0')
        self.assertEqual(facts['辨識方式'], '本機（whispercpp）')
        self.assertEqual(facts['Qt / PySide6'], '6.12.1 / 6.12.1')

    def test_api_mode_and_f16(self):
        facts = self.facts(config=config(use_api=True), variant='f16')
        self.assertEqual(facts['辨識方式'], 'API')
        self.assertEqual(facts['模型'], 'f16')

    def test_source_run_has_no_channel_or_variant(self):
        facts = self.facts(frozen=False, variant=None,
                           build={'version': 'dev (6d4f8c2)', 'commit': '6d4f8c2', 'build_date': None})
        self.assertEqual(facts['版本'], 'dev (6d4f8c2)')
        self.assertIn('原始碼', facts['更新管道'])
        self.assertIn('原始碼', facts['模型'])
        self.assertEqual(facts['建置日期'], '未知')

    def test_build_without_date_says_unknown(self):
        facts = self.facts(build={'version': '0.1.4', 'commit': 'abc'})
        self.assertEqual(facts['建置日期'], '未知')

    def test_text_is_one_line_per_fact(self):
        text = app_info.facts_text([('版本', '1'), ('Commit', 'abc')])
        self.assertEqual(text, 'WhisperNib\n版本：1\nCommit：abc\n')

    def test_live_facts_run_here(self):
        # control on the real process: a source checkout with git
        facts = dict(app_info.current_facts(config()))
        self.assertTrue(facts['版本'])
        self.assertRegex(facts['Qt / PySide6'], r'^\d+\.\d+')


class LicenceFiles(unittest.TestCase):
    def test_source_checkout(self):
        self.assertEqual(app_info.licence_path('apache', frozen=False), os.path.join(REPO, 'LICENSE'))
        self.assertIsNone(app_info.licence_path('notices', frozen=False))

    def test_installed_build_reads_the_licenses_folder(self):
        import tempfile
        from unittest import mock
        with tempfile.TemporaryDirectory() as install:
            os.makedirs(os.path.join(install, 'licenses'))
            for name in ('THIRD_PARTY_NOTICES.txt', 'WhisperNib-LICENSE.txt'):
                with open(os.path.join(install, 'licenses', name), 'w') as f:
                    f.write('x')
            with mock.patch.object(app_info.app_paths, 'install_dir', return_value=install):
                self.assertEqual(app_info.licence_path('notices', frozen=True),
                                 os.path.join(install, 'licenses', 'THIRD_PARTY_NOTICES.txt'))
                self.assertEqual(app_info.licence_path('apache', frozen=True),
                                 os.path.join(install, 'licenses', 'WhisperNib-LICENSE.txt'))
                os.remove(os.path.join(install, 'licenses', 'WhisperNib-LICENSE.txt'))
                self.assertIsNone(app_info.licence_path('apache', frozen=True))   # not staged


class Licence(unittest.TestCase):
    def test_notice_says_the_licence_the_disclaimer_and_the_origin(self):
        text = app_info.licence_notice()     # as shown (zh_TW in this module)
        self.assertIn('"AS IS"', app_info.LICENCE_NOTICE)   # the English source says it too
        for needle in ('Apache License 2.0', '0.2.0-rc.8', 'GPL-3.0', '不附帶任何明示或默示的擔保',
                       'src.zip', 'Sav Bell', 'WhisperWriter', '圖示（logo）'):
            self.assertIn(needle, text)

    def test_notice_no_longer_claims_the_program_is_gpl_as_a_whole(self):
        text = app_info.licence_notice()
        self.assertNotIn('整個程式依 GNU', text)
        self.assertNotIn('as a whole', app_info.LICENCE_NOTICE)


if __name__ == '__main__':
    unittest.main()
