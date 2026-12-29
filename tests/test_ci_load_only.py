# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Windows CI time (#12): ONE smoke step transcribes, the others only load the model.

Measured on the windows-2022 runner (run 47760855747, 0.2.1-rc.1): loading the 0.9 GB model takes
1.3 s, but every whisper-server request takes 46-49 s whatever the clip's length (fixed 30 s
encoder window), and each installed-app selftest made two (the start-up prompt probe and the
transcription; since #49 the probe is computed from the model file). So the steps that prove "the engine starts from this layout / this model" pass
`--load-only` (or `--health-only` for the bare server), and exactly one step, the first install
of the full MSI, still transcribes jfk.wav and asserts its text.

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.test_ci_load_only
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import argparse
import contextlib
import io
import os
import re
import shlex
import sys
import tempfile
import unittest
from unittest import mock

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))
sys.path.insert(0, os.path.join(REPO, 'tools'))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
sys.dont_write_bytecode = True

import ci  # noqa: E402
import fake_font_check  # noqa: E402
import windows_workflow  # noqa: E402
import fake_app_audio  # noqa: E402
import pe_fixture  # noqa: E402


def quiet(fn, *a, **kw):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*a, **kw)


def server_log():
    f = tempfile.NamedTemporaryFile('w', suffix='.log', delete=False, encoding='utf-8')
    f.write('server | ready\napp    | started\n')
    f.close()
    return f.name


def report(**over):
    """A passing FULL report; the keys of a load-only one are set by `load_only_report`."""
    rep = {'status': 0, 'backend': 'whispercpp', 'use_api': False, 'frozen': True,
           'server_in_job': True, 'server_in_job_checked': True, 'server_log': server_log(),
           'vendor': 'cpu', 'update_token': 'absent', 'load_s': 1.0, 'pydantic': '2.14.4',
           'pydantic_core': '2.50.5', 'variant': 'q8_0', 'chime_found': True,
           'token_probe': 'Claude Code, glab snippet, MCP', 'token_probe_count': 11,
           'token_probe_table': True,
           'keyring_backend': 'WinVaultKeyring', 'keyring_roundtrip': True,
           'accessibility': {'starts': True, 'generated': []}, 'packed_model_problems': [],
           'dictionary': ci.repo_dictionary(), 'candidate_model': ci.candidate_model_pin(),
           'skill_files': ci.repo_skill_files(), 'skill_export_ok': True, 'skill_export_error': None,
           'skill_export_entries': ci.repo_skill_files(), 'skill_export_cr': 0,
           'skill_export_stamped': True, 'library_held': False, 'files_held': [],
           'version': '0.5.0', 'app_audio': fake_app_audio.answers('0.5.0'),      # #376
           # #68: the personal model training skill, as a passing selftest reports it
           'training_skill_files': ci.repo_skill_files(ci.TRAINING_SKILL),
           'training_skill_export_ok': True, 'training_skill_export_error': None,
           'training_skill_export_entries': ci.repo_skill_files(ci.TRAINING_SKILL),
           'training_skill_export_cr': 0, 'training_skill_export_stamped': True,
           'fonts': fake_font_check.GOOD,
           'fomantic_qt': {'fonts': 3, 'checkbox_font': True, 'divider_image': True, 'icons': 37,
                           'noto_flags': 10},
           'model_source': 'bundled', 'server_pid': 1234,
           'post_chars': 40, 'transcribe_s': 49.0, 'raw_text': ' ask not what your country can do'}
    rep.update(over)
    return rep


def load_only_report(**over):
    rep = report(load_only=True)
    for key in ('post_chars', 'transcribe_s', 'raw_text'):
        del rep[key]
    rep.update(over)
    return rep


class Reports(unittest.TestCase):
    def check(self, rep, **kw):
        self.addCleanup(os.remove, rep['server_log'])
        return quiet(ci.check_selftest_report, rep, **kw)

    def fails(self, rep, **kw):
        self.addCleanup(os.remove, rep['server_log'])
        with self.assertRaises(SystemExit):
            quiet(ci.check_selftest_report, rep, **kw)

    def test_a_load_only_report_passes_a_load_only_check(self):
        self.check(load_only_report(), load_only=True)

    def test_a_full_report_still_passes_the_default_check(self):
        self.check(report())

    def test_a_prompt_count_from_a_server_request_fails_a_load_only_run(self):
        # #49: the count is local; a request here would put 46 s back into every smoke step
        self.check(load_only_report(prompt_tokens=14, prompt_source='local'), load_only=True)
        self.fails(load_only_report(prompt_tokens=14, prompt_source='server probe'), load_only=True)

    def test_the_two_kinds_are_not_interchangeable(self):
        self.fails(load_only_report())                      # a full run was expected
        self.fails(report(), load_only=True)                # a load-only run was expected

    def test_the_full_run_must_hear_the_expected_word(self):
        self.fails(report(raw_text=' something else entirely'))
        self.fails(report(raw_text=None))
        self.check(report(raw_text=' ask what you can do for your COUNTRY'))     # case-insensitive

    def test_a_load_only_report_that_transcribed_is_refused(self):
        for over in ({'post_chars': 3}, {'raw_text': 'x'}, {'transcribe_s': 0.0}):
            with self.subTest(over=over):
                self.fails(load_only_report(**over), load_only=True)

    def test_a_load_only_report_needs_a_running_server(self):
        self.fails(load_only_report(server_pid=None), load_only=True)
        self.fails(load_only_report(server_in_job=False), load_only=True)

    def test_a_load_only_report_is_still_judged_on_everything_else(self):
        for over in ({'status': 2, 'error': 'x'}, {'frozen': False}, {'backend': 'faster'},
                     {'chime_found': False}, {'pydantic_core': None}, {'token_probe_count': 12},
                     {'model_source': 'models_dir'}):
            with self.subTest(over=over):
                self.fails(load_only_report(**over), load_only=True, model_source='bundled')


class Flags(unittest.TestCase):
    def test_the_flag_the_selftest_gets(self):
        self.assertEqual(ci.load_only_flag(True), ('--load-only',))
        self.assertEqual(ci.load_only_flag(False), ())

    def test_every_step_that_runs_the_installed_app_forwards_the_choice(self):
        calls = []

        def fake(exe, wav, rep, extra=(), timeout=900, env=None):
            calls.append(tuple(extra))
            return load_only_report(model_source='models_dir', model_file='m.bin', variant='app') \
                if '--load-only' in extra \
                else report(model_source='models_dir', model_file='m.bin', variant='app')
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(ci, 'run_selftest', fake), \
                mock.patch.object(ci, 'expected_probe', lambda: None), \
                mock.patch.object(ci, 'install_dir', lambda environ=None: tmp), \
                mock.patch.object(ci.models, 'models_dir', lambda env=None: os.path.join(tmp, 'm')):
            open(os.path.join(tmp, ci.APP_EXE), 'wb').close()
            src = os.path.join(tmp, 'm.bin')
            open(src, 'wb').close()
            for load_only in (True, False):
                args = argparse.Namespace(model=src, wav='x.wav', report='r.json', variant='app',
                                          load_only=load_only)
                with self.subTest(load_only=load_only):
                    shutil_rm = os.path.join(tmp, 'm')
                    if os.path.isdir(shutil_rm):
                        import shutil
                        shutil.rmtree(shutil_rm)
                    quiet(ci.cmd_models_dir_test, args)
        self.assertEqual(calls, [('--load-only',), ()])

    def test_smoke_kill_holds_a_load_only_app(self):
        seen = []

        class Stop(Exception):
            pass

        def popen(cmd, *a, **k):
            seen.append(cmd)
            raise Stop
        for load_only in (True, False):
            args = argparse.Namespace(exe='a.exe', wav='x.wav', load_only=load_only,
                                      report=os.path.join(tempfile.gettempdir(), 'ww-kill-report.json'))
            with mock.patch.object(ci.subprocess, 'Popen', popen), self.assertRaises(Stop):
                quiet(ci.cmd_smoke_kill, args)
        self.assertIn('--load-only', seen[0])
        self.assertNotIn('--load-only', seen[1])
        self.assertEqual(seen[0][-2:], ['--hold', '600'])

    def test_the_subcommands_take_the_flags(self):
        for argv in (['smoke-server', '--help'], ['smoke-selftest', '--help'], ['smoke-kill', '--help'],
                     ['smoke-nonascii', '--help'], ['install-test', '--help'], ['models-dir-test', '--help'],
                     ['previous-upgrade-test', '--help'], ['smoke-portable', '--help']):
            out = io.StringIO()
            with self.subTest(argv=argv), self.assertRaises(SystemExit), contextlib.redirect_stdout(out):
                ci.main(argv)
            self.assertRegex(out.getvalue(), r'--(load-only|health-only)')


class NonAsciiFolder(unittest.TestCase):
    """#79: the staged app is copied into a folder named with Chinese characters and a space, and
    the selftest runs from there; it passes only when whisper-server.exe carries the UTF-8 code
    page manifest AND the backend's log says it handed the path over as UTF-8."""

    UTF8_NOTE = ci.NON_ASCII_NOTE + '; whisper-server is given it as UTF-8 (the server manifest sets its code page) (#79)'
    SHORT_NOTE = ci.NON_ASCII_NOTE + '; whisper-server is given it as the 8.3 short name GGML-T~1.BIN (#79)'

    def run_it(self, log_lines, dest_name=None, manifest=pe_fixture.UTF8_MANIFEST):
        seen = {}
        with tempfile.TemporaryDirectory() as tmp:
            stage = os.path.join(tmp, 'stage')
            os.makedirs(os.path.join(stage, 'whisper.cpp'))
            open(os.path.join(stage, ci.APP_EXE), 'wb').close()
            with open(os.path.join(stage, 'whisper.cpp', 'whisper-server.exe'), 'wb') as f:
                f.write(pe_fixture.pe_with_manifest(manifest))
            log = os.path.join(tmp, 'whisper-server.log')
            with open(log, 'w', encoding='utf-8') as f:
                f.write(''.join(line + '\n' for line in log_lines))

            def fake(exe, wav, rep, extra=(), timeout=900, env=None):
                seen['exe'], seen['extra'] = exe, tuple(extra)
                seen['existed'] = os.path.isfile(exe)
                return load_only_report(server_log=log)
            dest = os.path.join(tmp, ci.NON_ASCII_DIR if dest_name is None else dest_name)
            args = argparse.Namespace(stage=stage, dest=dest, wav='x.wav', report='r.json', load_only=True)
            out = io.StringIO()
            with mock.patch.object(ci, 'run_selftest', fake), mock.patch.object(ci, 'expected_probe', lambda: None), \
                    contextlib.redirect_stdout(out):
                try:
                    ci.cmd_smoke_nonascii(args)
                finally:
                    seen['left_behind'] = os.path.exists(dest)
                    seen['printed'] = out.getvalue()
        return seen

    def test_the_selftest_runs_from_the_non_ascii_copy_and_the_copy_is_removed(self):
        seen = self.run_it(['server | ready', 'app    | ' + self.UTF8_NOTE])
        self.assertFalse(seen['exe'].isascii(), seen['exe'])
        self.assertIn(' ', os.path.basename(os.path.dirname(seen['exe'])))
        self.assertTrue(seen['existed'])
        self.assertEqual(seen['extra'], ('--load-only',))
        self.assertFalse(seen['left_behind'])

    def test_the_model_path_the_server_is_given_is_printed(self):
        seen = self.run_it(['server | ready', 'app    | ' + self.UTF8_NOTE])
        self.assertIn(os.path.join(ci.NON_ASCII_DIR, 'models', ci.INSTALLED_MODEL_NAME), seen['printed'])
        self.assertIn(self.UTF8_NOTE, seen['printed'], 'the backend line is printed too')

    def test_no_8_3_names_are_needed(self):
        # the runner's D: has none; nothing here asks for a short path
        with mock.patch('whispernib.whispercpp_backend.windows_short_path', side_effect=AssertionError):
            self.run_it(['server | ready', 'app    | ' + self.UTF8_NOTE])

    def test_a_load_without_the_workaround_line_does_not_count(self):
        with self.assertRaises(SystemExit):
            self.run_it(['server | ready', 'app    | started'])

    def test_the_short_path_fallback_does_not_prove_the_manifest_route(self):
        with self.assertRaises(SystemExit):
            self.run_it(['server | ready', 'app    | ' + self.SHORT_NOTE])

    def test_a_server_without_the_manifest_fails_before_the_app_runs(self):
        with self.assertRaises(SystemExit):
            self.run_it(['server | ready', 'app    | ' + self.UTF8_NOTE], manifest=pe_fixture.PLAIN_MANIFEST)

    def test_an_ascii_folder_proves_nothing_and_is_refused(self):
        for name in ('ascii folder', '非ASCII'):      # no non-ASCII characters / no space
            with self.subTest(name=name), self.assertRaises(SystemExit):
                self.run_it(['server | ready', 'app    | ' + self.UTF8_NOTE], dest_name=name)

    def test_the_default_folder_name_qualifies(self):
        self.assertFalse(ci.NON_ASCII_DIR.isascii())
        self.assertIn(' ', ci.NON_ASCII_DIR)


class ServerManifestCheck(unittest.TestCase):
    """check-server-manifest: the staged whisper-server.exe carries activeCodePage UTF-8."""

    def exe(self, data):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = os.path.join(folder.name, 'whisper-server.exe')
        with open(path, 'wb') as f:
            f.write(data)
        return path

    def test_a_manifest_with_utf8_passes(self):
        quiet(ci.cmd_check_server_manifest, argparse.Namespace(
            path=self.exe(pe_fixture.pe_with_manifest(pe_fixture.UTF8_MANIFEST))))

    def test_everything_else_fails_the_build(self):
        for name, data in (('another manifest', pe_fixture.pe_with_manifest(pe_fixture.PLAIN_MANIFEST)),
                           ('no manifest', pe_fixture.pe_with_resources([(14, b'icon group')])),
                           ('no resources', bytes(pe_fixture.pe_with_manifest('<a/>')[:0x240])),
                           ('not an executable', b'PK\x03\x04' + bytes(100)),
                           ('empty', b'')):
            with self.subTest(name), self.assertRaises(SystemExit):
                quiet(ci.cmd_check_server_manifest, argparse.Namespace(path=self.exe(data)))

    def test_a_missing_file_fails_too(self):
        with self.assertRaises(SystemExit):
            quiet(ci.cmd_check_server_manifest, argparse.Namespace(
                path=os.path.join(tempfile.gettempdir(), 'no-such-whisper-server.exe')))

    def test_the_subcommand_is_registered(self):
        out = io.StringIO()
        with self.assertRaises(SystemExit), contextlib.redirect_stdout(out):
            ci.main(['check-server-manifest', '--help'])
        self.assertIn('path', out.getvalue())


class Workflow(unittest.TestCase):
    """The workflow's default path (no software-Vulkan run) makes exactly one transcription."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(REPO, '.github', 'workflows', 'windows-msi.yml'), encoding='utf-8') as f:
            cls.steps = windows_workflow.steps(yaml.safe_load(f))

    CHECKS = ('smoke-server', 'smoke-selftest', 'smoke-kill', 'smoke-nonascii', 'install-test',
              'models-dir-test', 'previous-upgrade-test', 'smoke-portable')

    def invocations(self):
        """(step name, subcommand, argv) of every ci.py command that runs the app or the server,
        in the steps the default run takes (the lavapipe step is `swrast` only)."""
        found = []
        for step in self.steps:
            if 'swrast' in str(step.get('if', '')):
                continue
            for line in str(step.get('run', '')).splitlines():
                m = re.search(r'ci\.py (\S+)(.*)$', line)
                # install-test without --wav installs and checks the layout only
                if m and m.group(1) in self.CHECKS and (m.group(1) != 'install-test' or '--wav' in m.group(2)):
                    found.append((step['name'], m.group(1), shlex.split(m.group(2), posix=False)))
        return found

    def test_the_smoke_steps_are_found(self):
        # the control for everything below: the scan sees the commands it is about to judge
        found = {(name.split(' (')[0], cmd) for name, cmd, _ in self.invocations()}
        self.assertGreaterEqual(len(found), 8, found)
        self.assertIn(('Install the q8_0 MSI and run it', 'install-test'), found)
        self.assertIn(('Upgrade from the previous public release', 'previous-upgrade-test'),
                      {(n[:len('Upgrade from the previous public release')], c) for n, c, _ in self.invocations()})
        self.assertEqual(sum(c == 'smoke-portable' for _, c, _ in self.invocations()), 2)

    def test_exactly_one_step_makes_a_request(self):
        full = [(name, cmd) for name, cmd, argv in self.invocations()
                if '--load-only' not in argv and '--health-only' not in argv]
        self.assertEqual(full, [('Install the q8_0 MSI and run it', 'install-test')])

    def test_the_one_full_run_is_the_first_install_of_the_shipped_msi(self):
        (_, _, argv), = [i for i in self.invocations() if i[0] == 'Install the q8_0 MSI and run it']
        self.assertIn('--wav', argv)
        self.assertIn('--fresh', argv)
        names = [s.get('name', '') for s in self.steps]
        for later in ('Install the app-only MSI', 'Smoke - the app-only install uses a model',
                      'Upgrade from the previous public release'):
            self.assertGreater(
                [i for i, n in enumerate(names) if n.startswith(later)][0],
                names.index('Install the q8_0 MSI and run it'))

    def test_the_server_manifest_is_embedded_cached_and_checked(self):
        # #79: embedded at build time, part of the build's cache key, checked on the staged exe
        names = [s.get('name', '') for s in self.steps]
        check = [i for i, s in enumerate(self.steps) if 'ci.py check-server-manifest' in str(s.get('run', ''))]
        self.assertEqual(len(check), 1)
        self.assertIn('build/stage/whisper.cpp/whisper-server.exe', self.steps[check[0]]['run'])
        self.assertLess(names.index('Stage q8_0'), check[0])
        self.assertLess(check[0], names.index('Smoke - bundled whisper-server on the CPU'))
        restore = [s for s in self.steps if s.get('id') == 'wcpp'][0]
        self.assertIn('packaging/windows/whisper-server.manifest', restore['with']['key'])
        with open(os.path.join(REPO, 'packaging', 'windows', 'build-whispercpp.ps1'), encoding='utf-8') as f:
            script = f.read()
        for needle in ('whisper-server.manifest', 'mt.exe', '-outputresource', 'activeCodePage'):
            self.assertIn(needle, script)

    def test_the_other_steps_keep_the_checks_they_had(self):
        by_name = {n: argv for n, _, argv in self.invocations()}
        self.assertIn('--model-source', by_name['Smoke - frozen app selftest (config, backend, OpenCC, job object)'])
        self.assertIn('--keeps-model', [a for n, a in by_name.items() if n.startswith('Install the app-only MSI')][0])


if __name__ == '__main__':
    unittest.main()
