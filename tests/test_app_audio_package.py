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
import inspect
import io
import json
import re
import tempfile
import time
import tomllib
import unittest
import zipfile
from unittest import mock

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))
sys.path.insert(0, os.path.join(REPO, 'src'))

import ci  # noqa: E402
import fake_app_audio  # noqa: E402
import fake_wcpp_fork  # noqa: E402
import notices  # noqa: E402
from test_windows_ci import fake_pe_imports  # noqa: E402
from whispernib import app_capture, app_paths, selftest, win_job  # noqa: E402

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
        freeze = self.jobs['freeze']['steps'][self.index('freeze', 'ci.py build-info')]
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
        job, build = 'app-audio', self.jobs['freeze']
        self.assertLess(self.index(job, 'ci.py check-app-audio'), self.index(job, 'ci.py handoff-list'))
        self.assertEqual(self.job['outputs'], {'files': '${{ steps.handoff.outputs.files }}'})
        self.assertEqual(self.job['steps'][self.index(job, 'ci.py handoff-list')]['id'], 'handoff')
        self.assertIn('app-audio', build['needs'])
        (check,) = [i for i, s in enumerate(build['steps'])
                    if s.get('env') == {'HANDOFF': '${{ needs.app-audio.outputs.files }}'}]
        self.assertEqual(build['steps'][check]['run'], 'python packaging/windows/ci.py handoff-check')
        get = next(i for i, s in enumerate(build['steps']) if (s.get('with') or {}).get('name') == 'app-audio-win64')
        self.assertEqual(build['steps'][get]['with']['path'], 'app-audio-out')
        self.assertLess(get, check)
        self.assertLess(check, self.index('freeze', 'ci.py notices'))

    def test_every_download_is_tried_again(self):
        """At a release nothing is cached: the version is new."""
        for name in ('build.sh', 'licenses.sh'):
            with open(os.path.join(REPO, 'tools', 'app-audio', name), encoding='utf-8') as f:
                text = f.read()
            curls = [line for line in text.splitlines() if line.lstrip().startswith('curl ')]
            self.assertEqual(len(curls), 1, name)
            self.assertIn('--retry 5 --retry-all-errors', curls[0])
            if name == 'build.sh':
                for part in ('|| docker pull', '-e CARGO_NET_RETRY=5', 'Acquire::Retries'):
                    self.assertIn(part, text)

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

    def test_the_check_of_the_built_folder_reads_the_texts_and_both_workflows_run_it(self):
        built = os.path.dirname(self.folder)
        write(os.path.join(built, ci.APP_AUDIO_EXE), helper_exe())

        def check():
            said = io.StringIO()
            with contextlib.redirect_stdout(said):
                try:
                    ci.main(['check-app-audio', '--version', '0.5.0-rc.1', built])
                except SystemExit:
                    return False, said.getvalue()
            return True, said.getvalue()
        passed, said = check()
        self.assertTrue(passed, said)
        self.assertIn('23 crates, 13 crates in the Rust library', said)
        os.remove(os.path.join(self.folder, 'crates', 'wasapi-0.28.0', 'LICENSE-APACHE'))
        os.remove(os.path.join(self.folder, 'crates', 'wasapi-0.28.0', 'LICENSE-MIT'))
        passed, said = check()
        self.assertFalse(passed)
        self.assertIn('wasapi 0.28.0: licence or licence text not found', said)
        for name, job, folder in (('windows-msi.yml', 'app-audio', 'app-audio-out'), ('app-audio.yml', 'build', 'dist-1')):
            with open(os.path.join(REPO, '.github', 'workflows', name), encoding='utf-8') as f:
                runs = [s.get('run', '').strip() for s in yaml.safe_load(f)['jobs'][job]['steps']]
            self.assertIn(f'python3 packaging/windows/ci.py check-app-audio --version "$APP_VERSION" {folder}', runs)

    def test_the_build_takes_the_texts_before_it_compiles(self):
        with open(os.path.join(REPO, 'tools', 'app-audio', 'build.sh'), encoding='utf-8') as f:
            build = f.read()
        self.assertLess(build.index('sh /src/licenses.sh'), build.index('cargo test --locked'))
        with open(os.path.join(REPO, 'tools', 'app-audio', 'pins.env'), encoding='utf-8') as f:
            self.assertIn('\nRUST_VERSION=1.100.1\n', f.read(),
                          'another Rust: library-crates.txt has to follow its library/Cargo.lock')


# speaks as the helper does; what it says of itself comes from `SAYS` (tools/app-audio/README.md)
STAND_IN = """#!{python}
import json, sys
says = json.loads({says!r})
option = sys.argv[1]
if option == '--version':
    print('app-audio-helper ' + says['version'])
elif option == '--probe':
    print(says['probe'])
    sys.exit(says.get('probe_exit', 0))
else:
    if 'record_error' in says:
        print(json.dumps(dict(event='error', code=says['record_error'], message='words')), file=sys.stderr)
        sys.exit(3)
    assert option == '--pid' and sys.argv[3:4] in ([], ['--seconds']), sys.argv
    print(json.dumps(dict(event='started', **says['format']), separators=(',', ':')), file=sys.stderr, flush=True)
    sys.stdout.buffer.write(bytes(says['bytes']))
    sys.stdout.buffer.flush()
    if not sys.argv[3:]:        # until stdin closes, as for the program itself
        sys.stdin.buffer.read()
    sys.exit(says['exit'])
"""
FORMAT = {'rate': 48000, 'channels': 2, 'bits': 16}


@unittest.skipIf(sys.platform == 'win32', 'the stand-in is a script with a #! line')
class Answers(unittest.TestCase):
    """The frozen app's self-test starts the helper, and CI reads what it said."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.install = tmp.name
        self.in_job = True          # (Linux has no job objects)

    def helper(self, **says):
        path = os.path.join(self.install, *app_capture.HELPER)
        says = {'version': '0.5.0', 'probe': json.dumps(fake_app_audio.answers('0.5.0')['probe']),
                'format': FORMAT, 'bytes': 192000, 'exit': 0} | says
        write(path, STAND_IN.format(python=sys.executable, says=json.dumps(says)).encode())
        os.chmod(path, 0o755)
        return path

    def report(self, wait_s=3.0):
        report = {'version': '0.5.0'}
        with mock.patch.object(app_paths, 'install_dir', lambda: self.install), \
                mock.patch.object(win_job, 'in_app_job', return_value=self.in_job), \
                mock.patch.object(selftest, 'APP_AUDIO_WAIT_S', wait_s), contextlib.redirect_stdout(io.StringIO()):
            selftest.add_app_audio(report)
        return report

    def check(self, report, **over):
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            try:
                ci.check_app_audio(report, **over)
            except SystemExit:
                return False, said.getvalue()
        return True, said.getvalue()

    def test_the_place_is_the_one_that_is_staged(self):
        self.assertEqual(app_capture.HELPER, (ci.APP_AUDIO_DIR, ci.APP_AUDIO_EXE))

    def test_a_helper_that_answers_passes_and_a_stopped_service_is_an_answer(self):
        self.helper()
        report = self.report()
        self.assertEqual(report['app_audio'], fake_app_audio.answers('0.5.0'))
        self.assertIn('recorded, and ended', self.check(report)[1])
        without = fake_app_audio.answers('0.5.0', service=False)
        self.helper(probe=json.dumps(without['probe']), probe_exit=3)
        report = self.report()
        self.assertEqual(report['app_audio'], without)
        passed, said = self.check(report)
        self.assertTrue(passed)
        self.assertIn('the Windows Audio service does not run', said)

    def test_a_report_without_an_answer_fails(self):
        self.assertIsNone(self.report()['app_audio'], 'no helper beside the program')
        self.assertFalse(self.check(self.report())[0])
        self.assertFalse(self.check({'version': '0.5.0'})[0], 'a self-test that does not say')
        for says in ({'version': '0.4.9'}, {'probe': ''}, {'probe': '[]'},
                     {'probe': '{"supported":false,"stage":"activate"}', 'probe_exit': 3}):
            with self.subTest(says):
                self.helper(**says)
                self.assertFalse(self.check(self.report())[0])

    def test_a_file_that_cannot_be_started_is_reported_and_raises_nothing(self):
        os.chmod(self.helper(), 0o644)
        report = self.report()
        self.assertEqual(report['app_audio']['error'], 'capture_blocked')
        self.assertFalse(self.check(report)[0])

    def test_a_program_that_cannot_record_with_it_fails(self):
        for says in ({'bytes': 0}, {'format': {'rate': 48000}}, {'format': {'rate': 16000, 'channels': 1}}):
            with self.subTest(says):
                self.helper(**says)
                self.assertFalse(self.check(self.report())[0])
        self.helper()
        self.assertTrue(self.check(self.report())[0], 'control')
        self.in_job = False
        self.assertFalse(self.check(self.report())[0], 'it would outlive a crash of the program')

    def test_a_recording_that_fails_at_once_is_not_waited_for(self):
        self.helper(record_error='initialize_failed')
        began = time.monotonic()
        report = self.report(wait_s=60.0)
        self.assertLess(time.monotonic() - began, 30.0)
        self.assertEqual(report['app_audio']['recording']['events'], ['error'])
        self.assertFalse(self.check(report)[0])

    def test_where_the_service_was_started_a_stopped_one_is_no_answer(self):
        without = {'version': '0.5.0', 'app_audio': fake_app_audio.answers('0.5.0', service=False)}
        self.assertTrue(self.check(without)[0], 'control')
        self.assertFalse(self.check(without, needs_audio=True)[0])
        self.assertTrue(self.check({'version': '0.5.0', 'app_audio': fake_app_audio.answers('0.5.0')},
                                   needs_audio=True)[0])

    def test_the_install_after_the_start_of_the_service_needs_a_recording(self):
        with open(os.path.join(REPO, '.github', 'workflows', 'windows-msi.yml'), encoding='utf-8') as f:
            steps = yaml.safe_load(f)['jobs']['install-tests']['steps']
        ids = [step.get('id') for step in steps]
        needs = [step.get('id') for step in steps if '--needs-audio' in step.get('run', '')]
        self.assertEqual(needs, ['app_over_full'])
        self.assertEqual(ids.index('app_over_full'), ids.index('app_audio') + 1, 'the first self-test after it')
        # and the option gets as far as the check
        with mock.patch.object(ci, 'cmd_install_test') as run:
            for options, wanted in (([], False), (['--needs-audio'], True)):
                ci.main(['install-test', '--msi', 'x', '--variant', 'app', '--log', 'x', '--wav', 'x', *options])
                self.assertIs(run.call_args.args[0].needs_audio, wanted)
        source = inspect.getsource(ci.cmd_install_test)
        self.assertIn('check_app_audio(rep, needs_audio=args.needs_audio)', source)

    def test_both_kinds_of_report_are_checked(self):
        from test_ci_app_only import no_model_report
        from test_ci_load_only import load_only_report
        for check, make in ((ci.check_no_model_report, no_model_report),
                            (lambda rep: ci.check_selftest_report(rep, load_only=True), load_only_report)):
            with contextlib.redirect_stdout(io.StringIO()):
                check(make())                                                               # control
                with self.assertRaises(SystemExit):
                    check(make(app_audio=None))

    def test_the_recording_of_the_install_test(self):
        def problems(**says):
            with contextlib.redirect_stdout(io.StringIO()):
                return ci.app_audio_recording_problems([self.helper(**says)], os.getpid())
        self.assertEqual(problems(), [])
        self.assertEqual(len(problems(bytes=0)), 1)
        self.assertEqual(len(problems(bytes=192002)), 1, 'half a frame')
        self.assertEqual(len(problems(exit=5)), 1)
        self.assertEqual(len(problems(format={'rate': 16000, 'channels': 1, 'bits': 16})), 1)

    def test_the_install_test_starts_the_audio_service_first(self):
        with open(os.path.join(REPO, '.github', 'workflows', 'windows-msi.yml'), encoding='utf-8') as f:
            steps = yaml.safe_load(f)['jobs']['install-tests']['steps']
        run = next(s['run'] for s in steps if s.get('id') == 'app_audio')
        self.assertLess(run.index('Start-Service Audiosrv'), run.index('ci.py app-audio-test'))

    def test_the_helper_ends_by_its_window(self):
        def wrong(*rows, control=ci.ENDED_BY_CTRL_C):
            return ci.judge_audio_close([('control', False, 0, control, ''), *rows])
        said = '{"event":"stopped","reason":"asked_to_end"}'
        good = ('--list --watch', True, 0, 0, ''), ('--pid', True, 0, 0, said)
        self.assertEqual(wrong(*good), [])
        self.assertEqual(wrong(*good, control=None), [], 'it stayed')
        self.assertIn('does not tell', wrong(*good, control=0)[0])
        self.assertIn('351, it still runs', wrong(('--pid', True, 351, None, ''))[0])
        for name in ('--list --watch', '--pid'):        # closed as the control is
            self.assertIn('ended with 3221225786', wrong((name, True, 0, ci.ENDED_BY_CTRL_C, ''))[0])
        other = said.replace('asked_to_end', 'stdin_closed')
        self.assertIn('not because its window', wrong(('--pid', True, 0, 0, other))[0])
        with open(os.path.join(REPO, '.github', 'workflows', 'app-audio.yml'), encoding='utf-8') as f:
            runs = [step.get('run', '') for step in yaml.safe_load(f)['jobs']['windows']['steps']]
        started = next(i for i, run in enumerate(runs) if 'Start-Service Audiosrv' in run)
        self.assertGreater(next(i for i, run in enumerate(runs) if 'ci.py app-audio-close' in run), started)


if __name__ == '__main__':
    unittest.main()
