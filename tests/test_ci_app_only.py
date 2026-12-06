# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.5 item 22, the packaging side: the app-only MSI next to the full q8_0 one.

- ci.py stages the app-only package (no ggml model, VAD and variant.txt 'app' stay) and the full
  one as before; its file names come from src/models.py;
- `fetch-models` asks the models release for exactly the files the constant names, and verifies;
- the no-model selftest report is judged by `check_no_model_report`, the model-present one by
  `check_selftest_report(model_source=...)`;
- the install steps leave a marker in the models folder and expect it back after each upgrade;
- the workflow builds, installs and smoke-tests both MSIs, keeps every smoke step of the full one,
  and SHA256SUMS.txt covers every asset (the f16 MSI of the versions below 0.2.1 is pinned in
  tests/test_windows_ci.py::F16Transition); WiX keeps ONE UpgradeCode and has no
  component for the models folder.

Run:  ~/venv/whisper-writer/bin/python -m unittest tests.test_ci_app_only

The Windows-only steps (msiexec, the frozen exe) run in the workflow itself.
"""
import contextlib
import io
import os
import re
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))
sys.path.insert(0, os.path.join(REPO, 'tools'))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.dont_write_bytecode = True

import ci  # noqa: E402
import models  # noqa: E402

Q8 = 'ggml-breeze-turbo-r32-q8_0.bin'
F16 = 'ggml-breeze-turbo-r32-f16.bin'


def write(path, data=b'x'):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data)


def quiet(fn, *a, **kw):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*a, **kw)


class Staging(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = self.tmp.name
        write(os.path.join(t, 'app', 'WhisperWriter.exe'))
        write(os.path.join(t, 'app', '_internal', 'default-config.yaml'))
        write(os.path.join(t, 'wcpp', 'whisper-server.exe'))
        write(os.path.join(t, 'wcpp', 'LICENSE'), b'MIT')
        for name in (Q8, F16, models.VAD_FILE):
            write(os.path.join(t, 'models', name), name.encode())

    def stage(self, variant):
        t = self.tmp.name
        out = os.path.join(t, 'stage')
        quiet(ci.main, ['stage', '--app', os.path.join(t, 'app'), '--whispercpp', os.path.join(t, 'wcpp'),
                        '--models', os.path.join(t, 'models'), '--variant', variant, '--out', out])
        return out

    def test_the_app_only_package_has_no_model_but_keeps_the_vad(self):
        out = self.stage('app')
        mdir = os.path.join(out, 'models')
        self.assertEqual(sorted(os.listdir(mdir)), [models.VAD_FILE, 'variant.txt'])
        with open(os.path.join(mdir, 'variant.txt'), encoding='utf-8') as f:
            self.assertEqual(f.read().strip(), 'app')
        self.assertTrue(os.path.isfile(os.path.join(out, 'WhisperWriter.exe')))
        self.assertTrue(os.path.isfile(os.path.join(out, 'whisper.cpp', 'whisper-server.exe')))
        self.assertTrue(os.path.isfile(os.path.join(out, 'licenses', 'WhisperWriter-LICENSE.txt')))

    def test_the_full_package_is_as_before(self):
        out = self.stage('q8_0')
        self.assertEqual(sorted(os.listdir(os.path.join(out, 'models'))),
                         [models.BUNDLED_FILE, models.VAD_FILE, 'variant.txt'])
        with open(os.path.join(out, 'models', models.BUNDLED_FILE), 'rb') as f:
            self.assertEqual(f.read(), Q8.encode())

    def test_restaging_the_other_kind_replaces_it(self):
        self.stage('q8_0')
        out = self.stage('app')
        self.assertFalse(os.path.exists(os.path.join(out, 'models', models.BUNDLED_FILE)))

    def test_an_unknown_variant_is_refused(self):
        with self.assertRaises(SystemExit):
            quiet(ci.stage, os.path.join(self.tmp.name, 'app'), os.path.join(self.tmp.name, 'wcpp'),
                  os.path.join(self.tmp.name, 'models'), 'bogus', os.path.join(self.tmp.name, 's'))

    def test_the_package_layout_matches_what_the_app_reads(self):
        # variant.txt is what updater.installed_variant and selftest read
        import updater
        out = self.stage('app')
        self.assertEqual(updater.installed_variant(out), 'app')


class FetchModels(unittest.TestCase):
    """The models release, its tag and its file names are src/models.py's, nobody else's."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.calls = []

    def runner(self, files):
        def run(cmd, check=False):
            self.calls.append(cmd)
            out = cmd[cmd.index('-D') + 1]
            for name, data in files.items():
                write(os.path.join(out, name), data)
        return run

    def sums(self, files):
        import hashlib
        return ''.join(f'{hashlib.sha256(d).hexdigest()}  {n}\n' for n, d in files.items()).encode()

    def test_it_asks_for_the_constants_files_and_verifies_them(self):
        files = {Q8: b'model', models.VAD_FILE: b'vad'}
        files[models.SUMS_FILE] = self.sums(files)
        paths = quiet(ci.fetch_models, self.tmp.name, repo='x/y', runner=self.runner(files))
        cmd = self.calls[0]
        self.assertEqual(cmd[:4], ['gh', 'release', 'download', models.MODELS_TAG])
        asked = [cmd[i + 1] for i, a in enumerate(cmd) if a == '-p']
        self.assertEqual(sorted(asked), sorted([Q8, models.VAD_FILE, models.SUMS_FILE]))
        self.assertEqual([os.path.basename(p) for p in paths], [Q8, models.VAD_FILE])

    def test_it_does_not_download_the_f16_model(self):
        files = {Q8: b'model', models.VAD_FILE: b'vad'}
        files[models.SUMS_FILE] = self.sums(files)
        quiet(ci.fetch_models, self.tmp.name, repo='x/y', runner=self.runner(files))
        self.assertNotIn(F16, self.calls[0])

    def test_the_f16_variant_asks_for_the_f16_model_and_the_vad_and_verifies_them(self):
        # the f16 MSI of the versions below 0.2.1 (tests/test_windows_ci.py::F16Transition)
        files = {F16: b'f16-model', models.VAD_FILE: b'vad'}
        files[models.SUMS_FILE] = self.sums(files)
        paths = quiet(ci.fetch_models, self.tmp.name, 'f16', repo='x/y', runner=self.runner(files))
        asked = [self.calls[0][i + 1] for i, a in enumerate(self.calls[0]) if a == '-p']
        self.assertEqual(sorted(asked), sorted([F16, models.VAD_FILE, models.SUMS_FILE]))
        self.assertEqual([os.path.basename(p) for p in paths], [F16, models.VAD_FILE])
        files[models.SUMS_FILE] = b'%s  %s\n' % (b'0' * 64, F16.encode())     # and a bad sum fails
        with self.assertRaises(SystemExit):
            quiet(ci.fetch_models, self.tmp.name, 'f16', repo='x/y', runner=self.runner(files))

    def test_a_wrong_checksum_fails(self):
        files = {Q8: b'model', models.VAD_FILE: b'vad', models.SUMS_FILE: b'%s  %s\n' % (b'0' * 64, Q8.encode())}
        with self.assertRaises(SystemExit):
            quiet(ci.fetch_models, self.tmp.name, repo='x/y', runner=self.runner(files))

    def test_a_missing_repo_fails_before_anything_runs(self):
        saved = os.environ.pop('GITHUB_REPOSITORY', None)
        try:
            with self.assertRaises(SystemExit):
                quiet(ci.fetch_models, self.tmp.name, runner=self.runner({}))
        finally:
            if saved is not None:
                os.environ['GITHUB_REPOSITORY'] = saved
        self.assertEqual(self.calls, [])


def full_report(**over):
    log = tempfile.NamedTemporaryFile('w', suffix='.log', delete=False, encoding='utf-8')
    log.write('server | ready\napp    | started\n')
    log.close()
    rep = {'status': 0, 'backend': 'whispercpp', 'use_api': False, 'post_chars': 5, 'frozen': True,
           'server_in_job': True, 'server_in_job_checked': True, 'server_log': log.name,
           'vendor': 'cpu', 'update_token': 'absent', 'load_s': 1.0, 'transcribe_s': 2.0,
           'pydantic': '2.14.4', 'pydantic_core': '2.50.5', 'variant': 'q8_0',
           'model_source': 'bundled', 'model_file': models.BUNDLED_FILE}
    rep.update(over)
    return rep


def no_model_report(**over):
    rep = {'status': 0, 'frozen': True, 'no_model': True, 'model_source': None, 'model_file': None,
           'engine_started': False, 'whisper_server_children': [], 'missing_local': True,
           'missing_with_api': False, 'notice': 'x', 'no_model_problems': [], 'resource_problems': [],
           'resources': {'ram_bytes': 10 ** 8}, 'pydantic': '2', 'pydantic_core': '2',
           'update_token': 'absent', 'variant': 'app', 'version': '0.2.0-rc.5'}
    rep.update(over)
    return rep


class Reports(unittest.TestCase):
    def check_full(self, rep, **kw):
        quiet(ci.check_selftest_report, rep, **kw)
        self.addCleanup(os.remove, rep['server_log'])

    def test_the_full_report_passes_with_the_expected_model_source(self):
        self.check_full(full_report(), model_source='bundled')

    def test_a_model_from_the_wrong_rule_fails(self):
        rep = full_report(model_source='models_dir')
        with self.assertRaises(SystemExit):
            quiet(ci.check_selftest_report, rep, model_source='bundled')
        self.check_full(rep, model_source='models_dir')       # control: the same report passes

    def test_a_full_install_that_found_no_model_fails_with_a_clear_reason(self):
        rep = full_report(no_model=True, model_source=None)
        self.addCleanup(os.remove, rep['server_log'])
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            ci.check_selftest_report(rep, model_source='bundled')
        self.assertIn('no-model case', out.getvalue())

    def test_the_no_model_report_passes(self):
        quiet(ci.check_no_model_report, no_model_report(), variant='app')

    def test_every_way_the_no_model_case_can_go_wrong_fails(self):
        bad = [{'status': 2, 'error': 'x'}, {'frozen': False}, {'no_model': False},
               {'model_source': 'bundled'}, {'engine_started': True},
               {'whisper_server_children': ['whisper-server.exe']}, {'missing_local': False},
               {'missing_with_api': True}, {'notice': ''}, {'no_model_problems': ['p']},
               {'resource_problems': ['p']}, {'resources': {'ram_bytes': 0}},
               {'pydantic_core': None}, {'variant': 'q8_0'}, {'update_token': 'maybe'}]
        for over in bad:
            with self.subTest(over=over), self.assertRaises(SystemExit):
                quiet(ci.check_no_model_report, no_model_report(**over), variant='app')

    def test_a_machine_that_has_a_model_cannot_pass_the_no_model_case(self):
        rep = no_model_report(no_model=None, model_source='models_dir', model_file=Q8)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            ci.check_no_model_report(rep, variant='app')
        self.assertIn('a model is on this machine', out.getvalue())


class InstallSteps(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = {'LOCALAPPDATA': self.tmp.name, 'APPDATA': self.tmp.name}

    def install_dir(self, variant, bundled):
        d = os.path.join(self.tmp.name, f'install-{variant}-{bundled}')
        write(os.path.join(d, 'models', models.VAD_FILE))
        write(os.path.join(d, 'models', 'variant.txt'), (variant + '\n').encode())
        if bundled:
            write(os.path.join(d, 'models', models.BUNDLED_FILE))
        return d

    def test_the_marker_lives_in_the_models_folder_outside_the_install_dir(self):
        path = ci.models_marker(self.env)
        self.assertEqual(os.path.dirname(path), models.models_dir(self.env))
        self.assertEqual(os.path.basename(path), ci.MARKER_NAME)
        self.assertNotIn('Programs', path)

    def test_the_marker_is_not_a_model(self):
        path = ci.write_models_marker(self.env)
        self.assertTrue(os.path.isfile(path))
        self.assertIsNone(models.resolve_model(None, environ=self.env, frozen=True,
                                               executable=os.path.join(self.tmp.name, 'x.exe')).path)

    def test_removing_the_marker_removes_an_empty_models_folder_only(self):
        path = ci.write_models_marker(self.env)
        ci.remove_models_marker(path)
        self.assertFalse(os.path.exists(os.path.dirname(path)))
        path = ci.write_models_marker(self.env)
        write(os.path.join(os.path.dirname(path), Q8))
        ci.remove_models_marker(path)
        self.assertTrue(os.path.isfile(os.path.join(os.path.dirname(path), Q8)))
        self.assertFalse(os.path.exists(path))

    def test_the_layout_checks(self):
        quiet(ci.check_variant_layout, 'q8_0', self.install_dir('q8_0', True))
        quiet(ci.check_variant_layout, 'app', self.install_dir('app', False))
        for variant, bundled in (('app', True), ('q8_0', False)):
            with self.subTest(variant=variant), self.assertRaises(SystemExit):
                quiet(ci.check_variant_layout, variant, self.install_dir(variant, bundled))
        wrong = self.install_dir('app', False)
        write(os.path.join(wrong, 'models', 'variant.txt'), b'q8_0\n')
        with self.assertRaises(SystemExit):
            quiet(ci.check_variant_layout, 'app', wrong)

    def test_the_subcommands_exist(self):
        for argv in (['fetch-models', '--help'], ['models-dir-test', '--help'], ['install-test', '--help']):
            with self.subTest(argv=argv), self.assertRaises(SystemExit) as cm, \
                    contextlib.redirect_stdout(io.StringIO()):
                ci.main(argv)
            self.assertEqual(cm.exception.code, 0)


class Workflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(REPO, '.github', 'workflows', 'windows-msi.yml'), encoding='utf-8') as f:
            cls.text = f.read()
        cls.doc = yaml.safe_load(cls.text)
        cls.steps = cls.doc['jobs']['msi']['steps']
        cls.names = [s.get('name', '') for s in cls.steps]

    def step(self, prefix):
        found = [s for s in self.steps if s.get('name', '').startswith(prefix)]
        self.assertEqual(len(found), 1, f'{prefix!r}: {[s.get("name") for s in found]}')
        return found[0]

    def run_of(self, prefix):
        return self.step(prefix)['run']

    def index(self, prefix):
        return self.names.index(self.step(prefix)['name'])

    def test_the_yaml_parses_with_one_job(self):
        self.assertEqual(list(self.doc['jobs']), ['msi'])
        # PyYAML reads the bare key `on` as True
        self.assertIn('workflow_dispatch', self.doc.get('on', self.doc.get(True)))

    def test_every_smoke_step_of_the_full_msi_is_kept(self):
        kept = ['Stage q8_0', 'Smoke - bundled whisper-server on the CPU',
                'Smoke - frozen app selftest', 'Updater check (dry run, no download)',
                'Smoke - killing the app kills whisper-server', 'Software Vulkan runtime (lavapipe)',
                'Smoke - whisper-server on lavapipe', 'Build the q8_0 MSI',
                'Install the q8_0 MSI and run it', 'Uninstall']
        for prefix in kept:
            self.step(prefix)
        self.assertIn('ci.py smoke-server --server build/stage/whisper.cpp/whisper-server.exe',
                      self.run_of('Smoke - bundled'))
        self.assertIn('--variant q8_0', self.run_of('Smoke - frozen app selftest'))
        self.assertIn('--model-source bundled', self.run_of('Smoke - frozen app selftest'))
        self.assertIn('ci.py smoke-kill', self.run_of('Smoke - killing'))
        self.assertIn('ci.py update-check', self.run_of('Updater check'))
        self.assertIn('--variant q8_0', self.run_of('Install the q8_0 MSI'))
        self.assertIn('--wav wcpp-out/samples/jfk.wav', self.run_of('Install the q8_0 MSI'))

    def test_the_app_only_msi_is_built_installed_and_selftested_without_a_model(self):
        self.assertIn('--variant app --out build/stage-app', self.run_of('Stage the app-only package'))
        build = self.run_of('Build the app-only MSI')
        self.assertIn('-d Variant=app', build)
        self.assertIn('-d Version=$env:MSI_VERSION', build)
        self.assertIn('WhisperWriter-zhTW-$env:VERSION-app.msi', build)
        self.assertIn('check-size', build)
        install = self.run_of('Install the app-only MSI')
        self.assertIn('ci.py install-test', install)
        self.assertIn('--variant app', install)
        self.assertIn('--wav wcpp-out/samples/jfk.wav', install)       # the selftest runs, no-model case
        self.assertIn('models-dir-test', self.run_of('Smoke - the app-only install uses a model'))

    def test_the_msis_upgrade_each_other_in_both_directions(self):
        names = [n for n in self.names]
        full_first = self.index('Install the q8_0 MSI and run it')
        app_over = self.index('Install the app-only MSI')
        full_over = self.index('Install the full MSI over the app-only one')
        self.assertLess(full_first, app_over)
        self.assertLess(app_over, full_over)
        self.assertLess(full_over, self.index('Uninstall'))
        self.assertIn('-q8_0.msi', self.run_of('Install the full MSI over'))
        self.assertIn('--variant q8_0', self.run_of('Install the full MSI over'))
        self.assertTrue(names)

    def test_the_f16_msi_is_built_only_by_the_version_rule(self):
        # (the rule and its steps are pinned in tests/test_windows_ci.py::F16Transition; here only
        # that the app-only work did not bring a hand switch back and that every MSI is counted)
        self.assertNotIn('build_f16', self.text)
        self.assertNotIn('IN_F16', self.text)
        self.assertEqual(self.text.count("steps.f16.outputs.build == 'true'"), 3)
        self.assertEqual(self.text.count('-d Version=$env:MSI_VERSION'), 3)       # q8_0, app, f16

    def test_the_models_release_is_named_by_the_shared_constant_only(self):
        self.assertNotIn(models.MODELS_TAG, self.text)
        self.assertNotIn(Q8, self.text.replace('models/' + Q8, ''))
        self.assertNotIn('MODELS_TAG', self.text)
        self.assertIn('ci.py fetch-models --out models', self.run_of('Download and verify models'))
        # and the file the models-dir step copies is the one the constant names
        self.assertIn(f'models/{models.MODEL_ASSETS[0].file}',
                      self.run_of('Smoke - the app-only install uses a model'))

    def test_sha256sums_covers_every_asset_and_is_uploaded_last(self):
        publish = self.run_of('Publish the MSIs')
        self.assertIn('ci.py sums out/SHA256SUMS.txt @msis $src', publish)
        assets = re.findall(r'gh release upload \$env:TAG -R \$env:GITHUB_REPOSITORY --clobber ([^\n]+)', publish)
        uploaded = ' '.join(assets)
        for var in ('@msis', '$src', 'out/SHA256SUMS.txt'):
            self.assertIn(var, uploaded)
        self.assertIn('$msis = @($q8, $app)', publish)               # (f16 is added by the version rule)
        self.assertTrue(assets[-1].endswith('out/SHA256SUMS.txt'), assets)
        self.assertEqual(self.step('Publish the MSIs')['if'], "steps.v.outputs.release == 'true'")
        self.assertIn('--size q8_0=$q8 --size app=$app --size f16=$f16', publish)

    def test_the_secret_is_still_mapped_only_where_it_is_needed(self):
        # (the "Version and mode" step maps only `secrets.WW_UPDATE_TOKEN != ''`, a boolean)
        holders = [s['name'] for s in self.steps
                   if re.search(r'secrets\.WW_UPDATE_TOKEN(?! !=)', str(s.get('env', {})))]
        self.assertEqual(sorted(holders), sorted([
            'Freeze the app (PyInstaller)', 'Updater check (dry run, no download)']))
        self.assertEqual(len(re.findall(r'secrets\.WW_UPDATE_TOKEN', self.text)), 3)

    def test_each_msi_is_built_from_its_own_stage(self):
        self.assertIn('Resolve-Path build/stage)', self.run_of('Build the q8_0 MSI'))
        self.assertIn('Resolve-Path build/stage-app)', self.run_of('Build the app-only MSI'))
        self.assertEqual(self.text.count('--notices build/cfg/THIRD_PARTY_NOTICES.txt'), 3)   # + the f16 one


class Wix(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path = os.path.join(REPO, 'packaging', 'windows', 'WhisperWriter.wxs')
        with open(cls.path, encoding='utf-8') as f:
            cls.text = f.read()
        cls.root = ET.parse(cls.path).getroot()

    def test_the_file_is_well_formed_and_has_one_upgrade_code(self):
        self.assertEqual(len(re.findall(r'UpgradeCode="', self.text)), 1)
        self.assertEqual(self.root.find('.//{*}Package').get('UpgradeCode'),
                         'ac4a2375-0075-4f29-9fc8-4fe2bb8cbf66')

    def test_the_variant_names_the_product_so_one_replaces_the_other(self):
        package = self.root.find('.//{*}Package')
        self.assertIn('$(var.Variant)', package.get('Name'))
        self.assertIsNotNone(self.root.find('.//{*}MajorUpgrade[@AllowSameVersionUpgrades="yes"]'))

    def test_nothing_in_the_package_is_a_component_of_the_models_folder(self):
        directories = [d.get('Name') or d.get('Id') for d in self.root.findall('.//{*}Directory')]
        standard = [d.get('Id') for d in self.root.findall('.//{*}StandardDirectory')]
        self.assertEqual(directories, ['Programs', 'WhisperWriter-zhTW'])
        self.assertEqual(standard, ['LocalAppDataFolder', 'ProgramMenuFolder'])
        # LocalAppDataFolder holds only Programs\WhisperWriter-zhTW: the models folder
        # (%LOCALAPPDATA%\WhisperWriter\models) is never named by a Directory or a Component
        folder = next(d for d in self.root.findall('.//{*}StandardDirectory')
                      if d.get('Id') == 'LocalAppDataFolder')
        self.assertEqual([d.get('Name') for d in folder.findall('.//{*}Directory')],
                         ['Programs', 'WhisperWriter-zhTW'])
        self.assertEqual([c.get('Id') for c in self.root.findall('.//{*}Component')],
                         ['StartMenuShortcut'], 'the only hand-written component is the shortcut')
        self.assertFalse(re.search(r'RemoveFolder|RemoveFile', self.text))

    def test_the_comment_says_the_models_folder_is_outside(self):
        self.assertIn('LOCALAPPDATA%\\WhisperWriter\\models', self.text)


class Spec(unittest.TestCase):
    def test_the_models_module_is_in_the_bundle(self):
        with open(os.path.join(REPO, 'packaging', 'windows', 'whisperwriter.spec'), encoding='utf-8') as f:
            self.assertIn("'models'", f.read())

    def test_the_update_controller_and_models_import_in_a_bare_interpreter(self):
        # ci.py imports models before Qt exists: it must need nothing but the standard library
        import subprocess
        code = ("import sys; sys.path.insert(0, 'src'); import models; "
                "sys.exit(0 if not any(m.startswith(('PySide6', 'i18n')) for m in sys.modules) else 1)")
        r = subprocess.run([sys.executable, '-I', '-c', code], cwd=REPO, capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == '__main__':
    unittest.main()
