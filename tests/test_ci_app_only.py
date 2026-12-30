# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.5 item 22, the packaging side: the app-only MSI next to the full q8_0 one.

- ci.py stages the app-only package (no ggml model, VAD and variant.txt 'app' stay) and the full
  one as before; its file names come from src/whispernib/models.py;
- `fetch-models` asks the models release for exactly the files the constant names, and verifies;
- the no-model selftest report is judged by `check_no_model_report`, the model-present one by
  `check_selftest_report(model_source=...)`;
- the install steps leave a marker in the models folder and expect it back after each upgrade;
- the workflow builds, installs and smoke-tests both MSIs, keeps every smoke step of the full one,
  and SHA256SUMS.txt covers every asset (the f16 MSI of the versions below 0.2.1 is pinned in
  tests/test_windows_ci.py::F16Transition); WiX keeps ONE UpgradeCode;
- rc.6 item 1: the full MSIs install their model into the models folder as a PERMANENT component
  (`BundledModel`, only when the build names `-d ModelFile=`), the install dir holds no ggml model,
  the app-only MSI over a full one keeps it (`install-test --keeps-model`), and the uninstall
  leaves it (`uninstall-test --keeps-model`).

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_ci_app_only

The Windows-only steps (msiexec, the frozen exe) run in the workflow itself.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from types import SimpleNamespace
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
import fake_wcpp_fork  # noqa: E402
from whispernib import models  # noqa: E402

# #78: the full MSI bundles the NEWEST round of the model (r7.1, #177); r6, r4 and r3.2 are still
# listed in the app but no package carries them, so the files CI fetches and installs are r7.1's
Q8 = 'ggml-whisper-turbo-zhtw-r7.1-q8_0.bin'
F16 = 'ggml-whisper-turbo-zhtw-r7.1-f16.bin'
R32_Q8 = 'ggml-whisper-turbo-zhtw-r3.2-q8_0.bin'
R32_F16 = 'ggml-whisper-turbo-zhtw-r3.2-f16.bin'
OLD_Q8 = 'ggml-breeze-turbo-r32-q8_0.bin'           # #42: the name up to 0.2.0
OLD_F16 = 'ggml-breeze-turbo-r32-f16.bin'
OLD_VAD = 'ggml-silero-v6.2.0.bin'      # #306: the VAD file of the legacy release, and of ours up to 0.4
ADAPTER = b'fake preview adapter'       # #208: its digest is the pinned one in these tests
VAD_BYTES = b'fake vad'                 # #306: the same


def setUpModule():
    pins = {models.NEWEST.key: ('a-tag', hashlib.sha256(ADAPTER).hexdigest())}
    for patcher in (mock.patch.dict(ci.ADAPTER_PINS, pins),
                    mock.patch.object(ci, 'VAD_PIN', ('vad-tag', hashlib.sha256(VAD_BYTES).hexdigest()))):
        patcher.start()
        unittest.addModuleCleanup(patcher.stop)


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
        write(os.path.join(t, 'app', 'WhisperNib.exe'))
        write(os.path.join(t, 'app', '_internal', 'default-config.yaml'))
        write(os.path.join(t, 'wcpp', 'whisper-server.exe'))
        write(os.path.join(t, 'wcpp', 'LICENSE'), b'MIT')
        fake_wcpp_fork.write_marker(os.path.join(t, 'wcpp'))
        for name in (Q8, F16, models.VAD_FILE, os.path.join('adapter', ci.bundled_adapter_name())):
            write(os.path.join(t, 'models', name), name.encode())

    def stage(self, variant):
        t = self.tmp.name
        out = os.path.join(t, 'stage')
        quiet(ci.main, ['stage', '--app', os.path.join(t, 'app'), '--whispercpp', os.path.join(t, 'wcpp'),
                        '--models', os.path.join(t, 'models'), '--variant', variant, '--out', out,
                        '--app-audio', fake_app_audio.write_folder(os.path.join(t, 'app-audio'))])
        return out

    def test_the_app_only_package_has_no_model_but_keeps_the_vad(self):
        out = self.stage('app')
        mdir = os.path.join(out, 'models')
        self.assertEqual(sorted(os.listdir(mdir)), [models.VAD_FILE, 'variant.txt'])
        with open(os.path.join(mdir, 'variant.txt'), encoding='utf-8') as f:
            self.assertEqual(f.read().strip(), 'app')
        self.assertTrue(os.path.isfile(os.path.join(out, 'WhisperNib.exe')))
        self.assertTrue(os.path.isfile(os.path.join(out, 'whisper.cpp', 'whisper-server.exe')))
        self.assertTrue(os.path.isfile(os.path.join(out, 'licenses', 'WhisperNib-LICENSE.txt')))

    def test_the_full_package_is_as_before(self):
        out = self.stage('q8_0')
        self.assertEqual(sorted(os.listdir(os.path.join(out, 'models'))),
                         sorted([models.BUNDLED_FILE, models.VAD_FILE, 'variant.txt',
                                 ci.bundled_adapter_name()]))
        with open(os.path.join(out, 'models', models.BUNDLED_FILE), 'rb') as f:
            self.assertEqual(f.read(), Q8.encode())

    def test_restaging_the_other_kind_replaces_it(self):
        self.stage('q8_0')
        out = self.stage('app')
        self.assertFalse(os.path.exists(os.path.join(out, 'models', models.BUNDLED_FILE)))

    def test_an_unknown_variant_is_refused(self):
        with self.assertRaises(SystemExit):
            quiet(ci.stage, os.path.join(self.tmp.name, 'app'), os.path.join(self.tmp.name, 'wcpp'),
                  os.path.join(self.tmp.name, 'models'), 'bogus', os.path.join(self.tmp.name, 's'),
                  fake_app_audio.write_folder(os.path.join(self.tmp.name, 'app-audio')))

    def test_the_package_layout_matches_what_the_app_reads(self):
        # variant.txt is what updater.installed_variant and selftest read
        from whispernib import updater
        out = self.stage('app')
        self.assertEqual(updater.installed_variant(out), 'app')


class FetchModels(unittest.TestCase):
    """The models release, its tag and its file names are src/whispernib/models.py's, nobody else's."""

    def setUp(self):
        from unittest import mock
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.calls = []
        # these fixtures are not the real model bytes; the "same bytes as the legacy release"
        # check (#42) is tested on its own in LegacyModels
        patcher = mock.patch.object(ci, 'LEGACY_RELEASE', {})
        patcher.start()
        self.addCleanup(patcher.stop)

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

    def full_files(self):
        """What the three releases of a full q8_0 package hold (the runner writes all of them)."""
        files = {Q8: b'model', ci.bundled_adapter_name(): ADAPTER}
        files[models.SUMS_FILE] = self.sums(files)
        files[models.VAD_FILE] = VAD_BYTES          # in no checksums file: only pinned
        return files

    def test_it_asks_for_the_constants_files_and_verifies_them(self):
        files = self.full_files()
        paths = quiet(ci.fetch_models, self.tmp.name, repo='x/y', runner=self.runner(files))
        cmd = self.calls[0]
        self.assertEqual(cmd[:4], ['gh', 'release', 'download', models.MODELS_TAG])
        asked = [cmd[i + 1] for i, a in enumerate(cmd) if a == '-p']
        self.assertEqual(sorted(asked), sorted([Q8, models.SUMS_FILE]))
        # #306: then the VAD file, from the release that its pin names
        self.assertEqual(self.calls[1], ['gh', 'release', 'download', 'vad-tag', '-R', 'x/y', '-D', self.tmp.name,
                                         '--clobber', '-p', models.VAD_FILE])
        # #208: then the preview adapter, from its own release into a folder of its own
        adapter = self.calls[2]
        self.assertEqual(adapter[:4], ['gh', 'release', 'download', 'a-tag'])
        self.assertEqual(adapter[adapter.index('-D') + 1], os.path.join(self.tmp.name, 'adapter'))
        asked = [adapter[i + 1] for i, a in enumerate(adapter) if a == '-p']
        self.assertEqual(sorted(asked), sorted([ci.bundled_adapter_name(), models.SUMS_FILE]))
        self.assertEqual([os.path.basename(p) for p in paths],
                         [Q8, models.VAD_FILE, ci.bundled_adapter_name()])

    def test_an_adapter_that_is_not_the_pinned_one_fails(self):
        # its release's own checksums agree with the file: only the pin refuses it
        files = self.full_files()
        files[ci.bundled_adapter_name()] = b'another file'
        files[models.SUMS_FILE] = self.sums({n: d for n, d in files.items() if n != models.SUMS_FILE})
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            ci.fetch_models(self.tmp.name, repo='x/y', runner=self.runner(files))
        self.assertIn('pinned', out.getvalue())

    def test_a_vad_file_that_is_missing_or_not_the_pinned_one_fails(self):
        for change, said in (({models.VAD_FILE: b'another file'}, 'pinned'), (None, 'is missing')):
            with self.subTest(said):
                files = dict(self.full_files(), **(change or {}))
                if change is None:
                    del files[models.VAD_FILE]
                    path = os.path.join(self.tmp.name, models.VAD_FILE)
                    if os.path.exists(path):
                        os.remove(path)
                out = io.StringIO()
                with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
                    ci.fetch_models(self.tmp.name, repo='x/y', runner=self.runner(files))
                self.assertIn(said, out.getvalue())

    def test_a_newest_round_without_a_pinned_adapter_fails(self):
        with mock.patch.dict(ci.ADAPTER_PINS, clear=True), self.assertRaises(SystemExit):
            quiet(ci.bundled_adapter_name)

    def test_it_does_not_download_the_f16_model(self):
        files = self.full_files()
        quiet(ci.fetch_models, self.tmp.name, repo='x/y', runner=self.runner(files))
        self.assertNotIn(F16, self.calls[0])

    def test_the_f16_variant_asks_for_the_f16_model_and_the_vad_and_verifies_them(self):
        # the f16 MSI of the versions below 0.2.1 (tests/test_windows_ci.py::F16Transition)
        files = {F16: b'f16-model', models.VAD_FILE: VAD_BYTES}
        files[models.SUMS_FILE] = self.sums({F16: files[F16]})
        paths = quiet(ci.fetch_models, self.tmp.name, 'f16', repo='x/y', runner=self.runner(files))
        asked = [self.calls[0][i + 1] for i, a in enumerate(self.calls[0]) if a == '-p']
        self.assertEqual(sorted(asked), sorted([F16, models.SUMS_FILE]))
        self.assertEqual([os.path.basename(p) for p in paths], [F16, models.VAD_FILE])
        files[models.SUMS_FILE] = b'%s  %s\n' % (b'0' * 64, F16.encode())     # and a bad sum fails
        with self.assertRaises(SystemExit):
            quiet(ci.fetch_models, self.tmp.name, 'f16', repo='x/y', runner=self.runner(files))

    def test_a_wrong_checksum_fails(self):
        files = {Q8: b'model', models.VAD_FILE: VAD_BYTES, models.SUMS_FILE: b'%s  %s\n' % (b'0' * 64, Q8.encode())}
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


class LegacyModels(unittest.TestCase):
    """#42: the legacy models release (models-r32) that every installed 0.2.0 reads is checked
    read-only on each run, and the new release must carry the very same bytes."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.calls = []

    def test_the_recorded_legacy_release_is_what_0_2_0_needs(self):
        self.assertEqual(sorted(ci.LEGACY_RELEASE), sorted([OLD_Q8, OLD_F16, OLD_VAD]))
        self.assertEqual(ci.LEGACY_RELEASE[OLD_Q8][0], 874188075)
        self.assertEqual(ci.LEGACY_RELEASE[OLD_F16][0], 1624555275)
        for size, digest in ci.LEGACY_RELEASE.values():
            self.assertRegex(digest, r'^[0-9a-f]{64}$')

    def test_the_legacy_name_of_each_new_file(self):
        self.assertEqual(ci.legacy_name(R32_Q8), OLD_Q8)
        self.assertEqual(ci.legacy_name(R32_F16), OLD_F16)
        self.assertEqual(ci.legacy_name(OLD_VAD), OLD_VAD)
        self.assertIsNone(ci.legacy_name(models.VAD_FILE))          # #306: another file, never in that release
        # #78, #152, #177: r4, r6 and r7.1 are new models, they never had a legacy name and shares no bytes with one
        self.assertIsNone(ci.legacy_name(Q8))
        self.assertIsNone(ci.legacy_name(F16))
        self.assertIsNone(ci.legacy_name('ggml-something-new.bin'))

    def sums(self, lines):
        path = os.path.join(self.tmp.name, 'SHA256SUMS.txt')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(''.join(f'{d}  {n}\n' for n, d in lines.items()))
        return path

    def test_the_new_release_must_carry_the_legacy_bytes(self):
        same = {R32_Q8: ci.LEGACY_RELEASE[OLD_Q8][1], R32_F16: ci.LEGACY_RELEASE[OLD_F16][1],
                OLD_VAD: ci.LEGACY_RELEASE[OLD_VAD][1]}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ci.check_same_bytes_as_legacy(self.sums(same))
        self.assertEqual(out.getvalue().count('ok: '), 3)
        for name in same:
            with self.subTest(name=name), self.assertRaises(SystemExit):
                quiet(ci.check_same_bytes_as_legacy, self.sums(dict(same, **{name: 'f' * 64})))

    def test_the_newest_rounds_release_has_its_own_bytes_but_the_same_vad(self):
        # r7.1's SHA256SUMS.txt: new digests for the models (no legacy file to match), the VAD
        # unchanged; a changed VAD is still caught
        newest = {Q8: 'a' * 64, F16: 'b' * 64, OLD_VAD: ci.LEGACY_RELEASE[OLD_VAD][1]}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ci.check_same_bytes_as_legacy(self.sums(newest))
        self.assertEqual(out.getvalue().count('ok: '), 1)           # only the VAD had a legacy file
        with self.assertRaises(SystemExit):
            quiet(ci.check_same_bytes_as_legacy, self.sums(dict(newest, **{OLD_VAD: 'f' * 64})))

    def runner(self, assets, sums_text):
        def run(cmd, check=False, capture_output=False, text=False):
            self.calls.append(cmd)
            if cmd[:3] == ['gh', 'release', 'view']:
                return SimpleNamespace(stdout=json.dumps({'assets': assets}))
            return SimpleNamespace(stdout=sums_text)
        return run

    def real_release(self):
        assets = [{'name': n, 'size': s, 'state': 'uploaded'} for n, (s, _) in ci.LEGACY_RELEASE.items()]
        assets.append({'name': models.SUMS_FILE, 'size': 282, 'state': 'uploaded'})
        sums = ''.join(f'{d}  {n}\n' for n, (_, d) in ci.LEGACY_RELEASE.items())
        return assets, sums

    def test_check_legacy_models_passes_on_the_untouched_release(self):
        assets, sums = self.real_release()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ci.check_legacy_models('x/y', runner=self.runner(assets, sums))
        self.assertEqual(out.getvalue().count('ok: '), 3)
        self.assertEqual(self.calls[0][:4], ['gh', 'release', 'view', 'models-r32'])
        self.assertEqual(self.calls[1][:4], ['gh', 'release', 'download', 'models-r32'])
        self.assertNotIn('--clobber', self.calls[1])
        self.assertEqual(self.calls[1][self.calls[1].index('-O') + 1], '-')   # nothing written

    def test_check_legacy_models_fails_on_any_change(self):
        assets, sums = self.real_release()
        cases = {
            'a model removed': ([a for a in assets if a['name'] != OLD_Q8], sums),
            'the sums removed': ([a for a in assets if a['name'] != models.SUMS_FILE], sums),
            'a size changed': ([dict(a, size=1) if a['name'] == OLD_F16 else a for a in assets], sums),
            'a digest changed': (assets, sums.replace(ci.LEGACY_RELEASE[OLD_Q8][1], 'e' * 64)),
            'a name dropped from the sums': (assets, ''.join(
                line + '\n' for line in sums.splitlines() if OLD_F16 not in line)),
        }
        for label, (a, s) in cases.items():
            with self.subTest(label), self.assertRaises(SystemExit):
                quiet(ci.check_legacy_models, 'x/y', runner=self.runner(a, s))

    def test_the_subcommands_exist(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ci.main(['model-file', '--staged'])
            ci.main(['model-file', '--variant', 'q8_0'])
        self.assertEqual(out.getvalue().split(), [models.BUNDLED_FILE, Q8])
        for argv in (['check-legacy-models', '--help'], ['previous-upgrade-test', '--help']):
            with self.subTest(argv=argv), self.assertRaises(SystemExit) as cm:
                quiet(ci.main, argv)
            self.assertEqual(cm.exception.code, 0)

    def test_check_no_legacy_names_on_a_fresh_install(self):
        env = {'LOCALAPPDATA': self.tmp.name}
        folder = models.models_dir(env)
        write(os.path.join(folder, Q8))
        write(os.path.join(folder, ci.MARKER_NAME))
        quiet(ci.check_no_legacy_names, env)                       # the new name only: fine
        write(os.path.join(folder, OLD_Q8))
        with self.assertRaises(SystemExit):
            quiet(ci.check_no_legacy_names, env)
        os.remove(os.path.join(folder, OLD_Q8))
        os.remove(os.path.join(folder, Q8))
        with self.assertRaises(SystemExit):                        # and the new name must be there
            quiet(ci.check_no_legacy_names, env)


def training_skill_fields():
    """#68: what a passing selftest says about the personal model training skill."""
    n = ci.repo_skill_files(ci.TRAINING_SKILL)
    return {'training_skill_files': n, 'training_skill_export_ok': True,
            'training_skill_export_error': None, 'training_skill_export_entries': n,
            'training_skill_export_cr': 0, 'training_skill_export_stamped': True}


def full_report(**over):
    log = tempfile.NamedTemporaryFile('w', suffix='.log', delete=False, encoding='utf-8')
    log.write('server | ready\napp    | started\n')
    log.close()
    rep = {'status': 0, 'backend': 'whispercpp', 'use_api': False, 'post_chars': 5, 'frozen': True,
           'raw_text': ' ask not what your country can do for you', 'server_in_job': True, 'server_in_job_checked': True, 'server_log': log.name,
           'vendor': 'cpu', 'update_token': 'absent', 'load_s': 1.0, 'transcribe_s': 2.0,
           'pydantic': '2.14.4', 'pydantic_core': '2.50.5', 'variant': 'q8_0', 'chime_found': True,
           'token_probe': 'Claude Code, glab snippet, MCP', 'token_probe_count': 11,
           'token_probe_table': True,
           'keyring_backend': 'WinVaultKeyring', 'keyring_roundtrip': True,
           'accessibility': {'starts': True, 'generated': []}, 'packed_model_problems': [],
           'dictionary': ci.repo_dictionary(), 'candidate_model': ci.candidate_model_pin(),
           'skill_files': ci.repo_skill_files(), 'skill_export_ok': True, 'skill_export_error': None,
           'skill_export_entries': ci.repo_skill_files(), 'skill_export_cr': 0,
           'skill_export_stamped': True, 'library_held': False, 'files_held': [],
           'version': '0.5.0', 'app_audio': fake_app_audio.answers('0.5.0'),      # #376
           **training_skill_fields(),
           'fonts': fake_font_check.GOOD,
           'fomantic_qt': {'fonts': 3, 'checkbox_font': True, 'divider_image': True, 'icons': 37,
                           'noto_flags': 10},
           'model_source': 'bundled', 'model_file': models.BUNDLED_FILE}
    rep.update(over)
    return rep


def no_model_report(**over):
    rep = {'status': 0, 'frozen': True, 'no_model': True, 'model_source': None, 'model_file': None,
           'engine_started': False, 'whisper_server_children': [], 'missing_local': True,
           'missing_with_api': False, 'notice': 'x', 'no_model_problems': [], 'resource_problems': [],
           'resources': {'ram_bytes': 10 ** 8}, 'pydantic': '2', 'pydantic_core': '2', 'chime_found': True,
           'token_probe': 'Claude Code, glab snippet, MCP', 'token_probe_count': 11,
           'token_probe_table': True,
           'keyring_backend': 'WinVaultKeyring', 'keyring_roundtrip': True,
           'accessibility': {'starts': True, 'generated': []}, 'packed_model_problems': [],
           'dictionary': ci.repo_dictionary(), 'candidate_model': ci.candidate_model_pin(),
           'skill_files': ci.repo_skill_files(), 'skill_export_ok': True, 'skill_export_error': None,
           'skill_export_entries': ci.repo_skill_files(), 'skill_export_cr': 0,
           'skill_export_stamped': True, 'library_held': False, 'files_held': [],
           'app_audio': fake_app_audio.answers('0.2.0-rc.5'),
           **training_skill_fields(),
           'fonts': fake_font_check.GOOD,
           'fomantic_qt': {'fonts': 3, 'checkbox_font': True, 'divider_image': True, 'icons': 37,
                           'noto_flags': 10},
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

    def models_with(self, *names):
        for name in names:
            write(os.path.join(models.models_dir(self.env), name))
        if Q8 in names:         # #208: the q8_0 MSI brings the preview adapter with its model
            write(ci.adapter_in_folder(self.env), ADAPTER)

    def test_the_layout_checks(self):
        # rc.6 item 1: the full MSI's model is in the MODELS folder (a permanent component), not in
        # the install dir; the app-only MSI has neither
        self.models_with(Q8)
        quiet(ci.check_variant_layout, 'q8_0', self.install_dir('q8_0', False), self.env)
        quiet(ci.check_variant_layout, 'app', self.install_dir('app', False), self.env)
        wrong = self.install_dir('app', False)
        write(os.path.join(wrong, 'models', 'variant.txt'), b'q8_0\n')
        with self.assertRaises(SystemExit):
            quiet(ci.check_variant_layout, 'app', wrong, self.env)

    def test_the_old_layout_with_the_model_in_the_install_dir_fails(self):
        self.models_with(Q8)
        for variant in ('app', 'q8_0'):
            with self.subTest(variant=variant), self.assertRaises(SystemExit):
                quiet(ci.check_variant_layout, variant, self.install_dir(variant, True), self.env)

    def test_a_full_install_without_its_model_in_the_models_folder_fails(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            ci.check_variant_layout('q8_0', self.install_dir('q8_0', False), self.env)
        self.assertIn(Q8, out.getvalue())
        self.models_with(F16)                       # the other variant's file is not its model
        with self.assertRaises(SystemExit):
            quiet(ci.check_variant_layout, 'q8_0', self.install_dir('q8_0', False), self.env)
        self.models_with(Q8)
        quiet(ci.check_variant_layout, 'q8_0', self.install_dir('q8_0', False), self.env)   # control

    def test_the_preview_adapter_must_be_in_the_models_folder_and_be_the_pinned_one(self):
        # #208: what the q8_0 MSI installed, what an app-only update left, what an uninstall left
        self.models_with(Q8)
        quiet(ci.check_adapter_kept, 'q8_0', self.env)                                      # control
        write(ci.adapter_in_folder(self.env), b'another file')
        for check in (lambda: ci.check_adapter_kept('q8_0', self.env),
                      lambda: ci.check_variant_layout('q8_0', self.install_dir('q8_0', False), self.env)):
            with self.assertRaises(SystemExit):
                quiet(check)
        os.remove(ci.adapter_in_folder(self.env))
        with self.assertRaises(SystemExit):
            quiet(ci.check_adapter_kept, 'q8_0', self.env)
        quiet(ci.check_adapter_kept, 'f16', self.env)                   # no other MSI brings one

    def test_an_adapter_left_in_the_install_dir_fails(self):
        self.models_with(Q8)
        for variant in ('app', 'q8_0'):
            d = self.install_dir(variant, False)
            write(os.path.join(d, 'models', ci.bundled_adapter_name()), ADAPTER)
            with self.subTest(variant=variant), self.assertRaises(SystemExit):
                quiet(ci.check_variant_layout, variant, d, self.env)

    def test_install_and_uninstall_check_the_adapter_that_must_stay(self):
        # the app-only MSI over the full one (--keeps-model q8_0) and the uninstall after it
        import inspect
        self.assertIn('check_adapter_kept(model)', inspect.getsource(ci.cmd_install_test))
        self.assertIn('check_adapter_kept(args.keeps_model)', inspect.getsource(ci.cmd_uninstall_test))

    def release_sums(self, name, data):
        import hashlib
        path = os.path.join(self.tmp.name, 'SHA256SUMS.txt')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(f'{hashlib.sha256(data).hexdigest()}  {name}\n{"1" * 64}  other.bin\n')
        return path

    def test_the_installed_model_must_be_the_releases_file(self):
        # #78: the MSI's bundled model has the sha256 the models release lists
        write(os.path.join(models.models_dir(self.env), Q8), b'the release bytes')
        sums = self.release_sums(Q8, b'the release bytes')
        quiet(ci.check_model_matches_release, 'q8_0', sums, self.env)
        write(os.path.join(models.models_dir(self.env), Q8), b'another build')
        with self.assertRaises(SystemExit):
            quiet(ci.check_model_matches_release, 'q8_0', sums, self.env)

    def test_the_release_must_list_the_installed_model_and_the_file_must_be_there(self):
        write(os.path.join(models.models_dir(self.env), Q8), b'm')
        bare = os.path.join(self.tmp.name, 'SHA256SUMS.txt')
        with open(bare, 'w', encoding='utf-8') as f:
            f.write(f'{"1" * 64}  something-else.bin\n')
        with self.assertRaises(SystemExit):
            quiet(ci.check_model_matches_release, 'q8_0', bare, self.env)
        os.remove(os.path.join(models.models_dir(self.env), Q8))
        with self.assertRaises(SystemExit):
            quiet(ci.check_model_matches_release, 'q8_0', self.release_sums(Q8, b'm'), self.env)

    def test_install_test_takes_the_release_sums(self):
        from unittest import mock
        seen = []
        with mock.patch.object(ci, 'cmd_install_test', seen.append):
            ci.main(['install-test', '--msi', 'a.msi', '--variant', 'q8_0', '--log', 'l',
                     '--sums', 'S'])
            ci.main(['install-test', '--msi', 'a.msi', '--variant', 'q8_0', '--log', 'l'])
        self.assertEqual([a.sums for a in seen], ['S', None])

    def test_install_test_checks_the_installed_model_only_when_given_the_sums(self):
        # the checks of cmd_install_test that need Windows are out of reach here: assert on the
        # source that the release check is wired to `--sums` and to a full variant only
        import inspect
        source = inspect.getsource(ci.cmd_install_test)
        self.assertIn('args.sums', source)
        self.assertIn('check_model_matches_release(args.variant, args.sums)', source)
        self.assertIn('args.variant != APP_VARIANT', source)

    def test_check_model_kept_wants_the_variants_file_and_not_an_empty_one(self):
        with self.assertRaises(SystemExit):
            quiet(ci.check_model_kept, 'q8_0', self.env)
        write(os.path.join(models.models_dir(self.env), Q8), b'')
        with self.assertRaises(SystemExit):
            quiet(ci.check_model_kept, 'q8_0', self.env)
        self.models_with(F16)
        with self.assertRaises(SystemExit):
            quiet(ci.check_model_kept, 'q8_0', self.env)          # f16 is not q8_0
        write(os.path.join(models.models_dir(self.env), Q8), b'model')
        quiet(ci.check_model_kept, 'q8_0', self.env)

    def test_make_newest_makes_the_variants_model_the_one_the_app_picks(self):
        # the f16 install lands next to the q8_0 one that is still there (permanent): the selftest
        # must be able to name the model under test, so it is made the newest first
        self.models_with(Q8, F16)
        folder = models.models_dir(self.env)
        os.utime(os.path.join(folder, F16), (1, 1))
        os.utime(os.path.join(folder, Q8), (2, 2))
        self.assertEqual(os.path.basename(models.downloaded_models(self.env)[0][0]), Q8)
        quiet(ci.make_newest, 'f16', self.env)
        self.assertEqual(os.path.basename(models.downloaded_models(self.env)[0][0]), F16)

    def test_the_selftest_with_a_model_names_the_file_it_used(self):
        rep = full_report(model_source='models_dir', model_file=Q8)
        self.addCleanup(os.remove, rep['server_log'])
        quiet(ci.check_selftest_report, rep, model_source='models_dir', model_file=Q8)
        with self.assertRaises(SystemExit):
            quiet(ci.check_selftest_report, rep, model_source='models_dir', model_file=F16)

    def test_an_isolated_models_folder_is_that_of_a_throwaway_local_app_data(self):
        env = ci.isolated_models_env(self.tmp.name, base={'LOCALAPPDATA': 'C:\\real', 'X': '1'})
        self.assertEqual(env['X'], '1')
        self.assertNotEqual(env['LOCALAPPDATA'], 'C:\\real')
        self.assertTrue(models.models_dir(env).startswith(self.tmp.name))
        self.assertEqual(models.downloaded_models(env), [])

    def test_the_model_file_subcommand_prints_the_catalogue_name(self):
        for key, name in (('q8_0', Q8), ('f16', F16)):
            out = io.StringIO()
            with self.subTest(key=key), contextlib.redirect_stdout(out):
                ci.main(['model-file', '--variant', key])
            self.assertEqual(out.getvalue(), name + '\n')

    def test_the_subcommands_exist(self):
        for argv in (['fetch-models', '--help'], ['models-dir-test', '--help'], ['install-test', '--help'],
                     ['no-model-test', '--help'], ['uninstall-test', '--help'], ['model-file', '--help']):
            with self.subTest(argv=argv), self.assertRaises(SystemExit) as cm, \
                    contextlib.redirect_stdout(io.StringIO()):
                ci.main(argv)
            self.assertEqual(cm.exception.code, 0)


class SelftestSteps(unittest.TestCase):
    """no-model-test and models-dir-test run the installed exe with a models folder of their own
    and never touch the real one, where the full MSI's permanent model is."""

    def setUp(self):
        from unittest import mock
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.install = os.path.join(self.tmp.name, 'install')
        write(os.path.join(self.install, ci.APP_EXE))
        self.real = {'LOCALAPPDATA': os.path.join(self.tmp.name, 'real')}
        write(os.path.join(models.models_dir(self.real), Q8), b'permanent')
        self.seen = []
        self.reports = []

        def fake_selftest(exe, wav, report, extra=(), timeout=900, env=None):
            folder = models.models_dir(env)
            self.seen.append((env['LOCALAPPDATA'], sorted(os.listdir(folder)) if os.path.isdir(folder) else []))
            return self.reports.pop(0)
        patches = [mock.patch.object(ci, 'install_dir', lambda environ=None: self.install),
                   mock.patch.object(ci, 'run_selftest', fake_selftest),
                   mock.patch.object(ci, 'expected_probe', lambda: None)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_the_no_model_case_runs_in_a_folder_that_holds_no_model(self):
        self.reports.append(no_model_report())
        args = ci.argparse.Namespace(wav='x.wav', report='r.json', variant='app')
        quiet(ci.cmd_no_model_test, args)
        local, listing = self.seen[0]
        self.assertNotEqual(local, self.real['LOCALAPPDATA'])
        self.assertEqual(listing, [])
        self.assertEqual(os.listdir(models.models_dir(self.real)), [Q8])        # untouched

    def test_the_no_model_case_fails_when_the_report_says_a_model_was_found(self):
        self.reports.append(no_model_report(no_model=None, model_source='models_dir', model_file=Q8))
        with self.assertRaises(SystemExit):
            quiet(ci.cmd_no_model_test, ci.argparse.Namespace(wav='x.wav', report='r.json', variant='app'))

    def test_the_models_dir_case_puts_its_model_in_its_own_folder_and_leaves_the_real_one(self):
        src = os.path.join(self.tmp.name, 'src', Q8)
        write(src, b'downloaded')
        rep = full_report(model_source='models_dir', model_file=Q8, variant='app')
        self.addCleanup(os.remove, rep['server_log'])
        self.reports.append(rep)
        quiet(ci.cmd_models_dir_test, ci.argparse.Namespace(
            model=src, wav='x.wav', report='r.json', variant='app', load_only=False))
        local, listing = self.seen[0]
        self.assertNotEqual(local, self.real['LOCALAPPDATA'])
        self.assertEqual(listing, [Q8])
        with open(os.path.join(models.models_dir(self.real), Q8), 'rb') as f:
            self.assertEqual(f.read(), b'permanent')                            # not overwritten, not removed


class Workflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(REPO, '.github', 'workflows', 'windows-msi.yml'), encoding='utf-8') as f:
            cls.text = f.read()
        cls.doc = yaml.safe_load(cls.text)
        cls.steps = windows_workflow.steps(cls.doc)
        cls.names = [s.get('name', '') for s in cls.steps]

    def step(self, prefix):
        found = [s for s in self.steps if s.get('name', '').startswith(prefix)]
        self.assertEqual(len(found), 1, f'{prefix!r}: {[s.get("name") for s in found]}')
        return found[0]

    def run_of(self, prefix):
        return self.step(prefix)['run']

    def index(self, prefix):
        return self.names.index(self.step(prefix)['name'])

    def test_the_yaml_parses_and_names_its_jobs(self):
        # one Windows job builds every MSI, another tests them in a matrix (#240); #14 added the Linux job that cross-builds
        # FFmpeg for it (tests/test_windows_ci.py FFmpegWorkflow); the first and the last job are the
        # milestone gate and the job that closes the milestone (tests/test_release_milestone.py).
        # The win-v mirror of a v release (#32) ended with 0.4.0. #376: app-audio builds the helper
        # (tests/test_app_audio_package.py), with the version that a job of its own decides. #539: engine
        # builds whisper.cpp or takes it from the cache (tests/test_windows_engine_cache.py); the program
        # is frozen once, and its trials, the MSIs and the update test's MSI run beside each other
        # (tests/test_windows_ci_jobs.py). reuse, manifest and publish-gate: a tag publishes the files of a
        # green run by hand (tests/test_reuse_run.py)
        self.assertEqual(list(self.doc['jobs']), ['milestone-gate', 'reuse', 'engine', 'ffmpeg', 'version', 'app-audio',
                                                  'freeze', 'trials', 'msi', 'update-msi', 'install-tests', 'install-gate',
                                                  'manifest', 'publish-gate', 'release', 'milestone-close'])
        self.assertEqual([n for n, j in self.doc['jobs'].items() if j['runs-on'].startswith('windows')],
                         ['engine', 'freeze', 'trials', 'msi', 'update-msi', 'install-tests'])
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
        self.assertIn('ci.py smoke-server --health-only --server build/stage/whisper.cpp/whisper-server.exe',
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
        self.assertIn('WhisperNib-$env:VERSION-app.msi', build)
        self.assertIn('check-size', build)
        install = self.run_of('Install the app-only MSI')
        self.assertIn('ci.py install-test', install)
        self.assertIn('--variant app', install)
        self.assertIn('--wav wcpp-out/samples/jfk.wav', install)       # the selftest runs
        self.assertIn('models-dir-test', self.run_of('Smoke - the app-only install uses a model'))

    def test_the_app_only_msi_over_the_full_one_keeps_the_model_and_selects_it(self):
        # rc.6 item 1: the full MSI's model is a permanent component of the MODELS folder, so a
        # manual app-only install over it leaves it there and the app still uses it
        install = self.step('Install the app-only MSI')
        self.assertIn('--keeps-model q8_0', install['run'])
        self.assertIn('keeps the model', install['name'])
        # the no-model case moved to a step that does not need the model to be gone: its own
        # throwaway models folder, so the permanent file is never deleted
        no_model = self.step('Smoke - the app-only install with no model')['run']
        self.assertIn('ci.py no-model-test', no_model)
        self.assertIn('--wav wcpp-out/samples/jfk.wav', no_model)
        self.assertLess(self.index('Install the app-only MSI'),
                        self.index('Smoke - the app-only install with no model'))
        self.assertLess(self.index('Smoke - the app-only install with no model'),
                        self.index('Smoke - the app-only install uses a model'))
        self.assertLess(self.index('Smoke - the app-only install uses a model'),
                        self.index('Install the full MSI over the app-only one'))

    def test_the_full_msis_are_built_with_the_name_their_model_gets_in_the_models_folder(self):
        # the file name comes from src/whispernib/models.py through ci.py, never spelled in the workflow
        for prefix, variant in (('Build the q8_0 MSI', 'q8_0'), ('Build the f16 MSI', 'f16')):
            run = self.run_of(prefix)
            with self.subTest(step=prefix):
                self.assertIn(f'ci.py model-file --variant {variant}', run)
                self.assertIn('-d "ModelFile=$modelFile"', run)
        self.assertNotIn('ModelFile', self.run_of('Build the app-only MSI'))

    def test_each_full_msis_installed_model_is_compared_with_the_releases_sums(self):
        # #78: the models come from the newest round's release (models.MODELS_TAG, through
        # ci.py fetch-models, verified there) and the model each full MSI installed is compared
        # with the same SHA256SUMS.txt
        self.assertIn('ci.py fetch-models --out models', self.run_of('Download and verify models'))
        for prefix in ('Install the q8_0 MSI and run it', 'Install the f16 MSI over the full one'):
            with self.subTest(step=prefix):
                self.assertIn('--sums models/SHA256SUMS.txt', self.run_of(prefix))
        # the app-only MSI carries no model, so there is nothing to compare
        self.assertNotIn('--sums', self.run_of('Install the app-only MSI'))
        for rnd in ('r7.1', 'r6', 'r4'):
            self.assertNotIn(f'whisper-turbo-zhtw-{rnd}', self.text)    # models.py names the round, not the YAML

    def test_the_uninstall_smoke_asserts_the_model_remains(self):
        run = self.run_of('Uninstall')
        self.assertIn('--keeps-model $variant', run)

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
        self.assertEqual(self.text.count("steps.f16.outputs.build == 'true'"), 3)     # fetch, stage, upload
        self.assertEqual(self.text.count("needs.freeze.outputs.f16 == 'true'"), 2)    # download, build
        self.assertEqual(self.text.count("needs.msi.outputs.f16 == 'true'"), 1)      # install test
        self.assertEqual(self.text.count('-d Version=$env:MSI_VERSION'), 3)       # q8_0, app, f16

    def test_the_models_release_is_named_by_the_shared_constant_only(self):
        self.assertNotIn(models.MODELS_TAG, self.text)
        self.assertNotIn(Q8, self.text.replace('models/' + Q8, ''))
        self.assertNotIn('MODELS_TAG', self.text)
        self.assertIn('ci.py fetch-models --out models', self.run_of('Download and verify models'))
        # and the file the models-dir step copies is the one the constant names (#42: asked of
        # ci.py, never spelled out in the YAML)
        run = self.run_of('Smoke - the app-only install uses a model')
        self.assertIn('ci.py model-file --variant q8_0', run)
        self.assertIn('--model "models/$model"', run)

    def test_no_model_file_name_is_spelled_out_in_the_yaml(self):
        # #42 (design note A7): every model file name comes from ci.py / src/whispernib/models.py
        for name in [a.file for a in models.MODEL_ASSETS] + [models.BUNDLED_FILE] + \
                [a.file for a in models.ADAPTER_ASSETS] + ci.legacy_model_names():
            self.assertNotIn(name, self.text)
        self.assertNotIn('breeze', self.text)
        # CPU, stream (#208) and lavapipe smoke
        self.assertEqual(self.text.count('ci.py model-file --staged'), 3)
        self.assertIn('ci.py model-file --variant f16', self.run_of('Build the f16 MSI'))

    def test_the_legacy_models_release_is_checked_read_only(self):
        step = self.step('Check the legacy models release is untouched')
        self.assertEqual(step['run'], 'python packaging/windows/ci.py check-legacy-models')
        self.assertIn('GH_TOKEN', step['env'])
        self.assertEqual(self.index('Check the legacy models release'),
                         self.index('Download and verify models') + 1)

    def test_the_first_install_shows_only_the_new_name(self):
        self.assertIn('--fresh', self.run_of('Install the q8_0 MSI and run it'))
        self.assertEqual(self.text.count('--fresh'), 1)

    def test_the_legacy_upgrade_arm_is_gone(self):
        # #6: win-v0.2.0 is not a release of this repository; its arm and everything only it used
        # were removed, and a step that skips when a release is missing must not come back
        self.assertNotIn('win-v0.2.0', self.text)
        self.assertNotIn('legacy-upgrade-test', self.text)
        for name in ('cmd_legacy_upgrade_test', 'LEGACY_VERSION', 'seed_gpu_preferences',
                     'check_gpu_preferences', 'gpu_pref_paths', 'GPU_PREFS_KEY'):
            self.assertFalse(hasattr(ci, name), name)
        with self.assertRaises(SystemExit):
            quiet(ci.main, ['legacy-upgrade-test', '--help'])

    def test_the_upgrade_from_the_previous_release_runs_on_its_own_machine(self):
        step = self.step('Upgrade from the previous public release')
        self.assertLess(self.index('Upgrade from the previous public release'), self.index('Publish the MSIs'))
        # no condition but its suite (#240: a fresh runner, nothing installed before it): with no
        # previous release the step must FAIL (ci.py decides when none is expected)
        self.assertEqual(step['if'], "matrix.suite == 'previous-upgrade'")
        self.assertNotIn('continue-on-error', step)
        run = step['run']
        self.assertIn('ci.py previous-upgrade-test', run)
        self.assertIn('--version $env:VERSION', run)
        self.assertIn('--app-msi out/WhisperNib-$env:VERSION-app.msi', run)
        self.assertIn('--full-msi out/WhisperNib-$env:VERSION-q8_0.msi', run)
        self.assertIn('GH_TOKEN', step['env'])
        self.assertNotIn('exit 0', run)
        self.assertNotIn('skipped', run)

    def test_sha256sums_covers_every_asset_and_is_uploaded_last(self):
        publish = self.run_of('Publish the MSIs')
        # ci.py names every asset; the sums cover them all
        self.assertIn('ci.py sums out/SHA256SUMS.txt @assets', publish)
        self.assertIn('ci.py release-assets --version $env:VERSION --f16 $env:F16 --out out', publish)
        self.assertNotIn('legacy-app-copy', publish)                    # #470
        self.assertIn("$msis = @($assets | Where-Object { $_ -like '*.msi' })", publish)
        assets = re.findall(r'gh release upload \$env:TAG -R \$env:GITHUB_REPOSITORY --clobber ([^\n]+)', publish)
        uploaded = ' '.join(assets)
        for var in ('@msis', '$src', 'out/SHA256SUMS.txt'):
            self.assertIn(var, uploaded)
        self.assertTrue(assets[-1].endswith('out/SHA256SUMS.txt'), assets)
        self.assertIn("needs.version.outputs.release == 'true'", self.doc['jobs']['release']['if'])
        self.assertIn('--size q8_0=$q8 --size app=$app --size f16=$f16', publish)

    def test_no_step_maps_the_update_token(self):
        # #44: 0.2.2 embeds no token, so no step reads that secret (or any other repository secret)
        self.assertEqual(re.findall(r'secrets\.WW_UPDATE_TOKEN', self.text), [])
        self.assertEqual([s['name'] for s in self.steps if 'WW_UPDATE_TOKEN' in str(s.get('env', {}))], [])
        self.assertTrue(self.steps, 'control: the workflow steps were parsed')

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

    def test_lzx_without_a_speech_model_mszip_with_one(self):
        # #429: the weights hardly compress and LZX made the model MSI's build 4 minutes longer
        levels = re.search(r'<\?if \$\(var\.Variant\) = "app" \?>\s*<\?define CabinetLevel = "(\w+)" \?>\s*'
                           r'<\?else\?>\s*<\?define CabinetLevel = "(\w+)" \?>\s*<\?endif\?>', self.text)
        self.assertIsNotNone(levels)
        self.assertEqual(levels.groups(), ('high', 'mszip'))
        self.assertEqual(self.root.find('.//{*}MediaTemplate').get('CompressionLevel'), '$(var.CabinetLevel)')

    def local_app_data(self):
        return next(d for d in self.root.findall('.//{*}StandardDirectory')
                    if d.get('Id') == 'LocalAppDataFolder')

    def test_the_models_folder_is_a_directory_of_the_package(self):
        # rc.6 item 1: %LOCALAPPDATA%\<data folder>\models is a Directory of its own, next to
        # Programs\<install folder>, and the only thing the package puts there is the model.
        # #44 step 3: the authored names are the new ones (a SetDirectory points MODELSFOLDER at
        # the old folder on an upgraded machine, test_windows_ci.RenameWix), and the old install
        # folder is a Directory of its own for the rename shim.
        folder = self.local_app_data()
        tops = [(d.get('Id'), d.get('Name')) for d in folder.findall('{*}Directory')]
        self.assertEqual(tops, [('UserProgramsFolder', 'Programs'), ('UserDataFolder', 'WhisperNib')])
        data = folder.find("{*}Directory[@Id='UserDataFolder']")
        self.assertEqual([(d.get('Id'), d.get('Name')) for d in data.findall('{*}Directory')],
                         [('MODELSFOLDER', 'models')])
        self.assertEqual([d.get('Name') for d in self.root.findall('.//{*}Directory')],
                         # None: DesktopLinkFolder, no folder of its own (#139, test_first_install.py)
                         ['Programs', 'WhisperNib', None, 'WhisperWriter-zhTW', 'WhisperNib', 'models'])

    def test_the_model_is_a_permanent_component_of_the_models_folder(self):
        components = {c.get('Id'): c for c in self.root.findall('.//{*}Component')}
        self.assertEqual(sorted(components), ['BundledAdapter', 'BundledModel', 'DesktopShortcut',
                                              'DesktopShortcutOwner', 'LegacyPathShim',
                                              'StartMenuShortcut'])
        adapter = components['BundledAdapter']                          # #208: the same rules
        self.assertEqual(adapter.get('Directory'), 'MODELSFOLDER')
        self.assertEqual(adapter.get('Permanent'), 'yes')
        self.assertEqual([(f.get('Name'), f.get('Source'), f.get('KeyPath'))
                          for f in adapter.findall('{*}File')],
                         [('$(var.AdapterFile)', '!(bindpath.App)\\models\\$(var.AdapterFile)', 'yes')])
        model = components['BundledModel']
        self.assertEqual(model.get('Directory'), 'MODELSFOLDER')
        self.assertEqual(model.get('Permanent'), 'yes',
                         'an upgrade or an uninstall must never remove the model')
        files = model.findall('{*}File')
        self.assertEqual(len(files), 1)
        self.assertEqual(files[0].get('Name'), '$(var.ModelFile)')       # the catalogue name
        self.assertEqual(files[0].get('Source'), '!(bindpath.App)\\models\\' + models.BUNDLED_FILE)
        self.assertEqual(files[0].get('KeyPath'), 'yes')
        self.assertIsNone(components['StartMenuShortcut'].get('Permanent'))
        # nothing removes the models folder or the file on uninstall; the one RemoveFolder is the
        # rename shim's, for the old install folder it alone occupies (#44), and the one RemoveFile
        # the desktop shortcut's (#139)
        self.assertEqual([f.get('Name') for f in self.root.findall('.//{*}RemoveFile')], ['WhisperNib.lnk'])
        removers = self.root.findall('.//{*}RemoveFolder')
        self.assertEqual(len(removers), 1)
        self.assertIs(removers[0], components['LegacyPathShim'].find('{*}RemoveFolder'))
        self.assertEqual(components['LegacyPathShim'].get('Directory'), 'LEGACYINSTALLFOLDER')

    def test_the_model_component_exists_only_when_the_build_names_a_model_file(self):
        # the app-only MSI is built without -d ModelFile: no component, no reference
        ifdefs = [m for m in re.finditer(r'<\?ifdef ModelFile\?>(.*?)<\?endif\?>', self.text, re.DOTALL)]
        self.assertEqual(len(ifdefs), 2)
        inside = ' '.join(m.group(1) for m in ifdefs)
        self.assertIn('<Component Id="BundledModel"', inside)
        self.assertIn('<ComponentRef Id="BundledModel"', inside)
        outside = re.sub(r'<\?ifdef ModelFile\?>.*?<\?endif\?>', '', self.text, flags=re.DOTALL)
        self.assertNotIn('BundledModel', outside.replace('Id="BundledModelFile"', ''))
        feature = self.root.find('.//{*}Feature')
        self.assertIn('BundledModel', [r.get('Id') for r in feature.findall('{*}ComponentRef')])

    def test_the_install_folder_harvest_leaves_the_staged_model_out(self):
        # the staged package still carries models\ggml-whisper-turbo-zhtw.bin (the smoke steps run
        # the staged folder as it is); the MSI installs that one file under its catalogue name in
        # the models folder instead of into the install dir, so the cab holds it once
        files = self.root.find('.//{*}Feature/{*}Files')
        self.assertEqual(files.get('Directory'), 'INSTALLFOLDER')
        # WiX 5 has no Exclude attribute on <Files> (WIX0004, rc.6 tag run 47622549355): the
        # exclusion is a child <Exclude Files="..."/>.
        self.assertIsNone(files.get('Exclude'))
        self.assertEqual([e.get('Files') for e in files.findall('{*}Exclude')],
                         ['!(bindpath.App)\\models\\' + models.BUNDLED_FILE,
                          '!(bindpath.App)\\models\\*.gguf'])

    def test_only_the_q8_0_msi_is_built_with_the_adapter(self):
        ifdefs = re.findall(r'<\?ifdef AdapterFile\?>(.*?)<\?endif\?>', self.text, re.DOTALL)
        self.assertEqual(len(ifdefs), 2)
        self.assertIn('<Component Id="BundledAdapter"', ' '.join(ifdefs))
        self.assertIn('<ComponentRef Id="BundledAdapter"', ' '.join(ifdefs))
        with open(os.path.join(REPO, '.github', 'workflows', 'windows-msi.yml'), encoding='utf-8') as f:
            workflow = f.read()
        self.assertEqual(workflow.count('-d "AdapterFile=$adapterFile"'), 1)
        self.assertIn('-d Variant=q8_0 `\n            -d "ModelFile=$modelFile" -d "AdapterFile=', workflow)
        self.assertIn('ci.py smoke-stream', workflow)

    def test_the_comment_says_the_models_folder_is_outside(self):
        self.assertIn('LOCALAPPDATA%\\WhisperWriter\\models', self.text)
        self.assertIn('permanent', self.text.lower())


class Spec(unittest.TestCase):
    def test_the_models_module_is_in_the_bundle(self):
        with open(os.path.join(REPO, 'packaging', 'windows', 'whisperwriter.spec'), encoding='utf-8') as f:
            self.assertIn("'whispernib.models'", f.read())

    def test_the_update_controller_and_models_import_in_a_bare_interpreter(self):
        # ci.py imports models before Qt exists: it must need nothing but the standard library
        import subprocess
        code = ("import sys; sys.path.insert(0, 'src'); from whispernib import models; "
                "sys.exit(0 if not any(m.startswith(('PySide6', 'whispernib.i18n')) for m in sys.modules) else 1)")
        r = subprocess.run([sys.executable, '-I', '-c', code], cwd=REPO, capture_output=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == '__main__':
    unittest.main()
