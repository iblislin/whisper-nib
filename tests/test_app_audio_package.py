# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The helper that records the sound of one program (#376) on its way into the Windows packages: the job
that builds it, the hand-over and the checks. Its sources: tests/test_app_audio_helper.py.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import io
import re
import tempfile
import unittest

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))

import ci  # noqa: E402
from test_windows_ci import fake_pe_imports  # noqa: E402

IMPORTS = ('KERNEL32.dll', 'msvcrt.dll', 'mmdevapi.dll', 'api-ms-win-core-synch-l1-2-0.dll')


def write(path, data=b'x'):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data)


def helper_exe(version='0.5.0-rc.1', imports=IMPORTS):
    """What the checks read of the real one: the import table and one string of the version resource."""
    return fake_pe_imports(imports) + 'ProductVersion\0'.encode('utf-16le') + b'\0\0' + f'{version}\0'.encode('utf-16le')


class Workflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(REPO, '.github', 'workflows', 'windows-msi.yml'), encoding='utf-8') as f:
            cls.jobs = yaml.safe_load(f)['jobs']
        cls.job = cls.jobs['app-audio']

    def index(self, job, part):
        found = [i for i, s in enumerate(self.jobs[job]['steps']) if part in s.get('run', '') + str(s.get('with', ''))]
        self.assertEqual(len(found), 1, (job, part))
        return found[0]

    def test_the_exe_gets_the_version_of_the_program(self):
        self.assertEqual(self.job['env'], {'APP_VERSION': '${{ needs.version.outputs.version }}'})
        self.assertIn('version', self.job['needs'])
        freeze = self.jobs['msi']['steps'][self.index('msi', 'ci.py build-info')]
        self.assertEqual(freeze['env']['VERSION'], self.job['env']['APP_VERSION'])
        with open(os.path.join(REPO, 'tools', 'app-audio', 'build.sh'), encoding='utf-8') as f:
            self.assertIn('-e APP_VERSION="${APP_VERSION:-', f.read())

    def test_a_cached_helper_is_of_this_source_and_this_version(self):
        steps = self.job['steps']
        restore = next(s for s in steps if 'cache/restore@' in s.get('uses', ''))
        self.assertEqual(restore['with'], {
            'path': 'app-audio-out',
            'key': "app-audio-${{ needs.version.outputs.version }}-${{ hashFiles('tools/app-audio/**') }}"})
        for s in steps:
            if 'cache/save@' in s.get('uses', '') or 'build.sh' in s.get('run', ''):
                self.assertEqual(s['if'], "steps.helper.outputs.cache-hit != 'true'")
        # a restored one is checked too
        self.assertNotIn('if', steps[self.index('app-audio', 'ci.py check-app-audio --version "$APP_VERSION"')])

    def test_the_build_checks_the_files_before_it_uses_them(self):
        job, build = 'app-audio', self.jobs['msi']
        self.assertLess(self.index(job, 'ci.py check-app-audio'), self.index(job, 'ci.py handoff-list'))
        self.assertEqual(self.job['outputs'], {'files': '${{ steps.handoff.outputs.files }}'})
        self.assertEqual(self.job['steps'][self.index(job, 'ci.py handoff-list')]['id'], 'handoff')
        self.assertIn('app-audio', build['needs'])
        check = self.index('msi', 'ci.py handoff-check')
        self.assertEqual(build['steps'][check]['env'], {'HANDOFF': '${{ needs.app-audio.outputs.files }}'})
        get = next(i for i, s in enumerate(build['steps']) if (s.get('with') or {}).get('name') == 'app-audio-win64')
        self.assertEqual(build['steps'][get]['with']['path'], 'app-audio-out')
        self.assertLess(get, check)
        self.assertLess(check, self.index('msi', 'ci.py notices'))

    def test_the_tests_of_the_helper_are_not_handed_on(self):
        run = self.job['steps'][self.index('app-audio', 'tools/app-audio/build.sh')]['run']
        self.assertRegex(run, r'(?s)build\.sh app-audio-out\n.*rm app-audio-out/app-audio-helper-tests\.exe')


class Check(unittest.TestCase):
    def problems(self, data, version='0.5.0-rc.1'):
        with tempfile.TemporaryDirectory() as folder:
            write(os.path.join(folder, ci.APP_AUDIO_EXE), data)
            return ci.app_audio_problems(folder, version)[0]

    def test_the_version_has_to_be_the_one_of_this_build(self):
        self.assertEqual(self.problems(helper_exe()), [])                                       # control
        self.assertRegex(self.problems(helper_exe('0.5.0-rc.2'))[0], r"'0\.5\.0-rc\.2'.*'0\.5\.0-rc\.1'")
        self.assertRegex(self.problems(helper_exe('0.5.0'))[0], 'carries the version')
        self.assertRegex(self.problems(fake_pe_imports(IMPORTS))[0], 'version None')

    def test_a_runtime_of_the_compiler_as_a_dll_is_refused(self):
        found = self.problems(helper_exe(imports=(*IMPORTS, 'libgcc_s_seh-1.dll')))
        self.assertEqual(len(found), 1, found)
        self.assertIn('libgcc_s_seh-1.dll', found[0])

    def test_no_exe_a_large_one_and_another_file(self):
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()), \
                self.assertRaises(SystemExit):
            ci.main(['check-app-audio', '--version', '0.5.0', folder])
        self.assertTrue(any('not under' in p for p in self.problems(helper_exe() + bytes(ci.APP_AUDIO_MAX_BYTES))))
        self.assertTrue(re.search('no MZ header', self.problems(b'text')[0]))


if __name__ == '__main__':
    unittest.main()
