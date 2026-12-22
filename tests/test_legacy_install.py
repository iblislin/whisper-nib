# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#44 step 3, Q3: the renamed Windows install copies the GPU preference Windows keeps for the
old exe paths (HKCU\\Software\\Microsoft\\DirectX\\UserGpuPreferences) to the new paths, never
overwriting, never deleting, at most once per old value. A dictionary stands in for the
registry.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_legacy_install
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import legacy_install as li  # noqa: E402

PROGRAMS = r'C:\Users\u\AppData\Local\Programs'
NEW_DIR = PROGRAMS + r'\WhisperNib'
NEW_EXE = NEW_DIR + r'\WhisperNib.exe'
NEW_SERVER = NEW_DIR + r'\whisper.cpp\whisper-server.exe'
OLD_EXE = PROGRAMS + r'\WhisperWriter-zhTW\WhisperWriter.exe'
OLD_SERVER = PROGRAMS + r'\WhisperWriter-zhTW\whisper.cpp\whisper-server.exe'
REG_SZ = 1
HIGH = 'GpuPreference=2;'
SAVING = 'GpuPreference=1;'


class FakeRegistry:
    def __init__(self, prefs=None, copied=()):
        self.prefs = dict(prefs or {})           # name -> (data, type)
        self._copied = list(copied)
        self.writes = []

    def values(self, key):
        assert key == li.GPU_PREFS_KEY
        return dict(self.prefs)

    def set_value(self, key, name, data, kind):
        assert key == li.GPU_PREFS_KEY
        self.writes.append(name)
        self.prefs[name] = (data, kind)

    def copied(self):
        return list(self._copied)

    def set_copied(self, paths):
        self._copied = list(paths)


def run(reg, install_dir=NEW_DIR, exe=NEW_EXE):
    return li.copy_gpu_preferences(reg, install_dir, exe, log=lambda m: None)


class Pairs(unittest.TestCase):
    def test_the_app_and_its_server_carry_over(self):
        self.assertEqual(li.path_pairs(NEW_DIR, NEW_EXE), [(OLD_EXE, NEW_EXE), (OLD_SERVER, NEW_SERVER)])

    def test_nothing_when_the_program_still_runs_from_the_old_folder(self):
        old_dir = PROGRAMS + r'\whisperwriter-ZHTW'                 # case does not matter
        self.assertEqual(li.path_pairs(old_dir, old_dir + r'\WhisperWriter.exe'), [])


class Copy(unittest.TestCase):
    def test_both_values_are_copied_and_the_old_ones_stay(self):
        reg = FakeRegistry({OLD_EXE: (HIGH, REG_SZ), OLD_SERVER: (HIGH, REG_SZ)})
        self.assertEqual(run(reg), [(OLD_EXE, NEW_EXE, 'copied'), (OLD_SERVER, NEW_SERVER, 'copied')])
        self.assertEqual(reg.prefs[NEW_EXE], (HIGH, REG_SZ))
        self.assertEqual(reg.prefs[NEW_SERVER], (HIGH, REG_SZ))
        self.assertEqual(reg.prefs[OLD_EXE], (HIGH, REG_SZ), 'never deleted')
        self.assertEqual(reg.prefs[OLD_SERVER], (HIGH, REG_SZ), 'never deleted')

    def test_a_value_the_new_path_already_has_is_never_overwritten(self):
        reg = FakeRegistry({OLD_EXE: (HIGH, REG_SZ), NEW_EXE: (SAVING, REG_SZ)})
        self.assertEqual(run(reg), [(OLD_EXE, NEW_EXE, 'kept')])
        self.assertEqual(reg.prefs[NEW_EXE], (SAVING, REG_SZ))
        self.assertEqual(reg.writes, [])

    def test_the_comparison_ignores_case_like_windows(self):
        reg = FakeRegistry({OLD_EXE.lower(): (HIGH, REG_SZ), NEW_EXE.upper(): (SAVING, REG_SZ)})
        self.assertEqual(run(reg), [(OLD_EXE, NEW_EXE, 'kept')])
        self.assertEqual(reg.writes, [])

    def test_no_old_value_means_nothing_happens_and_nothing_is_remembered(self):
        reg = FakeRegistry({r'C:\other.exe': (HIGH, REG_SZ)})
        self.assertEqual(run(reg), [])
        self.assertEqual(reg.writes, [])
        self.assertEqual(reg.copied(), [], 'a later run may still find an old value')

    def test_a_copied_value_is_not_copied_again_after_the_user_removed_it(self):
        reg = FakeRegistry({OLD_EXE: (HIGH, REG_SZ)})
        run(reg)
        del reg.prefs[NEW_EXE]                               # the user removed it in Settings
        self.assertEqual(run(reg), [])
        self.assertNotIn(NEW_EXE, reg.prefs)

    def test_a_kept_pair_is_remembered_too(self):
        reg = FakeRegistry({OLD_EXE: (HIGH, REG_SZ), NEW_EXE: (SAVING, REG_SZ)})
        run(reg)
        del reg.prefs[NEW_EXE]
        self.assertEqual(run(reg), [])

    def test_the_server_alone_is_copied_when_only_it_had_a_value(self):
        reg = FakeRegistry({OLD_SERVER: (HIGH, REG_SZ)})
        self.assertEqual(run(reg), [(OLD_SERVER, NEW_SERVER, 'copied')])
        self.assertEqual(reg.copied(), [OLD_SERVER])

    def test_the_value_type_is_kept(self):
        reg = FakeRegistry({OLD_EXE: (HIGH, 2)})             # REG_EXPAND_SZ
        run(reg)
        self.assertEqual(reg.prefs[NEW_EXE], (HIGH, 2))


class Wiring(unittest.TestCase):
    def test_carry_over_never_raises(self):
        logged = []
        self.assertEqual(li.carry_over(NEW_DIR, NEW_EXE, log=logged.append), [])   # no winreg here
        self.assertTrue(logged and 'not carried over' in logged[0], logged)

    def test_main_calls_it_after_the_claim_for_the_frozen_windows_app_only(self):
        with open(os.path.join(REPO, 'src', 'whisperwriter', 'main.py'), encoding='utf-8') as f:
            text = f.read()
        claim = text.index('_CLAIM = single_instance.claim_at_entry')
        prepared = text.index('frozen_paths = app_paths.prepare_frozen_environment()')
        call = text.index('legacy_install.carry_over(app_paths.install_dir(), sys.executable)')
        selftest = text.index("if '--selftest' in sys.argv:")
        self.assertLess(claim, prepared)
        self.assertLess(prepared, call)
        self.assertLess(call, selftest, 'CI runs the selftest, so it runs the copy too')
        guard = text[prepared:call]
        self.assertIn("frozen_paths is not None and sys.platform == 'win32' and not guest", guard)
        # imported lazily, never at module level
        tree = ast.parse(text)
        top = [n for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))]
        self.assertFalse(any('legacy_install' in ast.dump(n) for n in top))

    def test_the_spec_bundles_the_module(self):
        with open(os.path.join(REPO, 'packaging', 'windows', 'whisperwriter.spec'), encoding='utf-8') as f:
            self.assertIn("'whisperwriter.legacy_install'", f.read())


if __name__ == '__main__':
    unittest.main()
