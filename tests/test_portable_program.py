# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Which program is the portable one (#475): one rule, in app_paths, for the updater (which cannot replace it)
and for the two settings that keep its path (run_as_admin.py).

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.test_portable_program -v
"""
import json
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))

import ci  # noqa: E402
from whispernib import app_paths, run_as_admin, updater  # noqa: E402


class ProgramCase(unittest.TestCase):
    def program(self, variant):
        """The exe of a frozen program in a folder of its own; `variant` is what models/variant.txt says."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        if variant is not None:
            os.makedirs(os.path.join(tmp.name, 'models'))
            with open(os.path.join(tmp.name, 'models', 'variant.txt'), 'w', encoding='utf-8') as f:
                f.write(variant + '\n')
        with open(os.path.join(tmp.name, 'build-info.json'), 'w', encoding='utf-8') as f:
            json.dump({'version': '0.5.0'}, f)
        return os.path.join(tmp.name, 'WhisperNib.exe')

    def can_update(self, exe):
        with mock.patch.object(sys, 'executable', exe), \
                mock.patch.object(sys, '_MEIPASS', os.path.dirname(exe), create=True):
            return updater.can_update(frozen=True)


class OneRule(ProgramCase):
    def test_the_package_writes_the_word_the_program_reads(self):
        self.assertEqual(ci.PORTABLE_VARIANT, app_paths.PORTABLE_VARIANT)

    def test_an_installed_program(self):
        for variant in updater.VARIANTS:
            exe = self.program(variant)
            self.assertFalse(run_as_admin.portable(exe), variant)
            self.assertFalse(app_paths.is_portable(True, exe), variant)
            self.assertTrue(self.can_update(exe), variant)

    def test_the_portable_version(self):
        exe = self.program('portable')
        self.assertTrue(run_as_admin.portable(exe))
        self.assertTrue(app_paths.is_portable(True, exe))
        self.assertFalse(self.can_update(exe))
        self.assertIsNone(updater.installed_variant(os.path.dirname(exe)))

    def test_a_folder_that_says_nothing_is_not_taken_for_the_portable_one(self):
        exe = self.program(None)
        self.assertFalse(run_as_admin.portable(exe))
        self.assertFalse(self.can_update(exe))

    def test_from_source(self):
        exe = self.program('portable')
        self.assertFalse(app_paths.is_portable(False, exe))
        self.assertIsNone(run_as_admin.installed_exe(frozen=False))
        self.assertFalse(run_as_admin.portable(None))

    def test_the_linux_appimage(self):
        exe = self.program(updater.APPIMAGE_VARIANT)
        self.assertFalse(app_paths.is_portable(True, exe))
        self.assertTrue(self.can_update(exe))


if __name__ == '__main__':
    unittest.main()
