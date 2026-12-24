# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#314: 「自動檢查更新」 and 「更新管道」 are offered wherever the program can update itself, and only
there. The environment is the real detection (config_models.detect_capabilities) with the frozen
program faked: the bundle's folders hold the two files the updater reads.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_update_settings_offered
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import shutil
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import app_paths  # noqa: E402
from whisperwriter import config_models  # noqa: E402

SETTINGS = (('updates', 'auto_check'), ('updates', 'channel'))
OFFERED, GREYED, HIDDEN = 'offered', 'greyed', 'hidden'


def shown(testcase, platform, variant=None):
    """How both settings show for a program on `platform`: run from source with no `variant`,
    else the frozen program whose models/variant.txt says it."""
    tmp = tempfile.TemporaryDirectory()
    testcase.addCleanup(tmp.cleanup)
    if variant is not None:
        os.makedirs(os.path.join(tmp.name, 'models'))
        with open(os.path.join(tmp.name, 'models', 'variant.txt'), 'w', encoding='utf-8') as f:
            f.write(variant + '\n')
        with open(os.path.join(tmp.name, 'build-info.json'), 'w', encoding='utf-8') as f:
            json.dump({'version': '0.4.0'}, f)
    # shutil.which looks for Windows' own modules once sys.platform says win32
    with mock.patch.object(shutil, 'which', lambda _name: None), \
            mock.patch.object(sys, 'platform', platform), \
            mock.patch.object(sys, 'frozen', variant is not None, create=True), \
            mock.patch.object(app_paths, 'bundle_dir', lambda *a, **k: tmp.name), \
            mock.patch.object(app_paths, 'install_dir', lambda *a, **k: tmp.name):
        environment = config_models.Environment(platform, config_models.detect_capabilities())
    got = set()
    for keys in SETTINGS:
        verdict = config_models.applicability(keys, {}, environment)
        got.add(OFFERED if verdict.applies else HIDDEN if verdict.hidden else GREYED)
    testcase.assertEqual(len(got), 1, 'the two settings go together')
    return got.pop()


class WhereTheyAreOffered(unittest.TestCase):
    def test_the_appimage_offers_both(self):
        self.assertEqual(shown(self, 'linux', 'appimage'), OFFERED)

    def test_the_windows_installs_offer_both(self):
        for variant in ('q8_0', 'f16', 'app'):
            self.assertEqual(shown(self, 'win32', variant), OFFERED, variant)

    def test_a_linux_program_run_from_source_does_not_show_them(self):
        self.assertEqual(shown(self, 'linux'), HIDDEN)

    def test_the_windows_portable_package_cannot_update_itself_and_does_not_offer_them(self):
        self.assertEqual(shown(self, 'win32', 'portable'), GREYED)

    def test_on_windows_from_source_they_stay_greyed(self):
        self.assertEqual(shown(self, 'win32'), GREYED)


if __name__ == '__main__':
    unittest.main()
