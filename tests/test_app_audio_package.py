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
import tomllib
import unittest
import zipfile

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))

import ci  # noqa: E402
import fake_app_audio  # noqa: E402
import fake_wcpp_fork  # noqa: E402
import notices  # noqa: E402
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


class Packages(unittest.TestCase):
    """<install>\\app-audio\\app-audio-helper.exe in both MSIs and both zips, and no package without it."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = tmp.name
        write(self.path('app', 'WhisperNib.exe'))
        write(self.path('wcpp', 'whisper-server.exe'))
        fake_wcpp_fork.write_marker(self.path('wcpp'))
        for name in (ci.MODEL_NAME[ci.FULL_VARIANT], ci.VAD_NAME, os.path.join('adapter', ci.bundled_adapter_name())):
            write(self.path('models', name))
        write(self.path('ffmpeg', ci.FFMPEG_EXE))
        write(self.path('NOTICES.txt'))
        self.helper = fake_app_audio.write_folder(self.path('app-audio-out'))

    def path(self, *parts):
        return os.path.join(self.root, *parts)

    def stage(self, variant='app', helper=True):
        out = self.path('stage')
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            try:
                ci.main(['stage', '--app', self.path('app'), '--whispercpp', self.path('wcpp'), '--models',
                         self.path('models'), '--variant', variant, '--out', out, '--ffmpeg', self.path('ffmpeg'),
                         '--notices', self.path('NOTICES.txt'), *(['--app-audio', self.helper] if helper else [])])
            except SystemExit:
                return None, said.getvalue()
        return out, said.getvalue()

    def test_every_package_has_the_exe_and_nothing_else_of_its_folder(self):
        for variant, with_model in (('app', False), ('q8_0', True)):
            out, said = self.stage(variant)
            self.assertIsNotNone(out, said)
            self.assertEqual(os.listdir(os.path.join(out, 'app-audio')), ['app-audio-helper.exe'])
            zipped = self.path(variant + '.zip')
            with contextlib.redirect_stdout(io.StringIO()):
                ci.make_portable_zip(out, zipped, with_model)
            with zipfile.ZipFile(zipped) as z:
                self.assertEqual(z.read('WhisperNib/app-audio/app-audio-helper.exe'), fake_app_audio.CONTENT)

    def test_nothing_is_staged_without_the_helper(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertIsNone(self.stage(helper=False)[0])
        os.remove(os.path.join(self.helper, ci.APP_AUDIO_EXE))
        out, said = self.stage()
        self.assertIsNone(out)
        self.assertIn('app-audio-helper.exe', said)
        self.assertFalse(os.path.exists(self.path('stage')))

    def test_a_zip_without_the_helper_is_refused_when_made_and_when_unzipped(self):
        out, _said = self.stage()
        write(os.path.join(out, 'models', 'variant.txt'), b'portable\n')
        os.makedirs(os.path.join(out, '_internal'))
        with contextlib.redirect_stdout(io.StringIO()):
            ci.check_portable_layout(out, False)                                                # control
            os.remove(os.path.join(out, 'app-audio', 'app-audio-helper.exe'))
            for refused in (lambda: ci.check_portable_layout(out, False),
                            lambda: ci.make_portable_zip(out, self.path('x.zip'), False)):
                with self.assertRaises(SystemExit):
                    refused()

    def test_the_msi_takes_the_whole_staged_folder(self):
        """WhisperWriter.wxs needs no line for the helper: it harvests everything but the models."""
        with open(os.path.join(REPO, 'packaging', 'windows', 'WhisperWriter.wxs'), encoding='utf-8') as f:
            text = re.sub(r'(?s)<!--.*?-->', '', f.read())
        self.assertIn('<Files Include="!(bindpath.App)\\**" Directory="INSTALLFOLDER">', text)
        excluded = re.findall(r'<Exclude Files="([^"]+)"', text)
        self.assertTrue(excluded)
        for pattern in excluded:
            self.assertTrue(pattern.startswith('!(bindpath.App)\\models\\'), pattern)

    def test_every_stage_of_the_workflow_carries_it(self):
        with open(os.path.join(REPO, '.github', 'workflows', 'windows-msi.yml'), encoding='utf-8') as f:
            stages = [line for line in f if 'ci.py stage ' in line]
        self.assertEqual(len(stages), 3, 'control: q8_0, app-only, f16')
        for line in stages:
            self.assertIn('--app-audio app-audio-out', line)


class Notices(unittest.TestCase):
    """Everything that is inside the exe is named in THIRD_PARTY_NOTICES.txt, with its text."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ours, self.library = notices.helper_crates(REPO)
        self.folder = fake_app_audio.write_licences(os.path.join(tmp.name, 'licenses'),
                                                    dict.fromkeys(self.ours + self.library))

    def result(self):
        entries, problems = notices.app_audio_entries(self.folder, REPO)
        return entries, problems + notices.hand_problems(entries)

    def test_the_crates_are_those_of_the_lock_file_and_of_the_library(self):
        with open(os.path.join(REPO, 'tools', 'app-audio', 'Cargo.lock'), encoding='utf-8') as f:
            locked = tomllib.loads(f.read())['package']
        self.assertEqual(self.ours, [(p['name'], p['version']) for p in locked if 'source' in p])
        self.assertEqual(len(self.ours), 23)
        self.assertLessEqual({'addr2line', 'object', 'miniz_oxide', 'adler2', 'memchr'}, {n for n, _v in self.library})

    def test_every_part_is_named_with_its_text(self):
        entries, problems = self.result()
        self.assertEqual(problems, [])
        text = notices.render([], entries)
        for name, version in self.ours + self.library:
            self.assertIn(f'\n{name} {version}: MIT OR Apache-2.0\n', text)
            self.assertIn(f'(c) the author of {name} {version}\n', text)
        for name in notices.RUST_TEXTS:
            self.assertIn(f'{name} of the standard library', text)
        self.assertIn("the notice of the helper's MinGW-w64", text)
        self.assertIn("the exception of the helper's GCC", text)
        self.assertEqual([e.version for e in entries], ['', '1.100.1', '10.0.0-3', '12.2.0-14+deb12u1+25.2+b1'])
        self.assertEqual(entries[2].source, 'https://snapshot.debian.org/package/mingw-w64/10.0.0-3')
        self.assertEqual(text.count('one Apache text for all crates'), 2, 'once for ours, once for the library')

    def test_a_part_without_its_text_fails_the_build(self):
        gone = [os.path.join('crates', f'{n}-{v}') for n, v in (self.ours[0], self.library[-2])]
        gone += [os.path.join('rust', n) for n in notices.RUST_TEXTS]
        gone += ['MINGW-W64-RUNTIME.txt', 'GCC-RUNTIME-EXCEPTION.txt', 'crates.txt', 'SOURCE.txt']
        for name in gone:
            with self.subTest(name):
                here, there = os.path.join(self.folder, name), self.folder + '-kept'
                os.rename(here, there)
                self.assertTrue(self.result()[1])
                os.rename(there, here)
        self.assertEqual(self.result()[1], [], 'control: all are back')
        self.folder = None
        self.assertGreater(len(self.result()[1]), len(self.ours + self.library))

    def test_the_build_takes_the_texts_before_it_compiles(self):
        with open(os.path.join(REPO, 'tools', 'app-audio', 'build.sh'), encoding='utf-8') as f:
            build = f.read()
        self.assertLess(build.index('sh /src/licenses.sh'), build.index('cargo test --locked'))
        with open(os.path.join(REPO, 'tools', 'app-audio', 'pins.env'), encoding='utf-8') as f:
            self.assertIn('\nRUST_VERSION=1.100.1\n', f.read(),
                          'another Rust: library-crates.txt has to follow its library/Cargo.lock')


if __name__ == '__main__':
    unittest.main()
