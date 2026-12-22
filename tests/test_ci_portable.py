# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#2: the portable zips (packaging/windows/ci.py portable-zip / smoke-portable).

Run:  python -m unittest tests.test_ci_portable

The zips are built from a fake staged package; the rules the app applies to the unzipped folder
(where it finds its model, where its config goes, why the in-app updater stays off) are asked of
the real modules. Only CI proves the frozen program running from the unzipped folder.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import argparse
import contextlib
import hashlib
import io
import os
import re
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))
sys.dont_write_bytecode = True

import ci  # noqa: E402
import windows_workflow  # noqa: E402

from whisperwriter import app_paths, models, updater  # noqa: E402

BIG = (1 << 24) + 1          # above the size at which a .bin is stored, not deflated
ADAPTER = b'fake preview adapter'
FAKE_PINS = {models.NEWEST.key: ('a-tag', hashlib.sha256(ADAPTER).hexdigest())}


def setUpModule():
    # the fake package carries a fake adapter: its digest is the pinned one here
    patcher = mock.patch.dict(ci.ADAPTER_PINS, FAKE_PINS)
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


def quiet(fn, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*args, **kwargs)


def write(path, data=b'x'):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data)


def fake_stage(root, with_model, variant=None):
    """What `ci.py stage` leaves: the program, whisper.cpp, models\\, licences."""
    write(os.path.join(root, ci.APP_EXE), b'MZ exe')
    write(os.path.join(root, '_internal', 'build-info.json'), b'{"version": "0.2.2"}')
    write(os.path.join(root, '_internal', 'default-config.yaml'), b'a: 1\n')
    write(os.path.join(root, 'whisper.cpp', 'whisper-server.exe'), b'MZ server')
    write(os.path.join(root, 'ffmpeg', 'ffmpeg.exe'), b'MZ ffmpeg')
    write(os.path.join(root, 'models', ci.VAD_NAME), b'vad')
    write(os.path.join(root, 'models', 'variant.txt'), ((variant or ('q8_0' if with_model else 'app')) + '\n').encode())
    write(os.path.join(root, 'licenses', 'THIRD_PARTY_NOTICES.txt'), b'notices')
    if with_model:
        write(os.path.join(root, 'models', ci.INSTALLED_MODEL_NAME), b'\x07' * BIG)
        write(os.path.join(root, 'models', ci.bundled_adapter_name()), ADAPTER)
    return root


class Names(unittest.TestCase):
    def test_the_asset_names(self):
        self.assertEqual(ci.portable_zip_name('0.2.2', False), 'WhisperNib-0.2.2-portable.zip')
        self.assertEqual(ci.portable_zip_name('0.2.2', True), 'WhisperNib-0.2.2-q8_0-portable.zip')
        self.assertEqual(ci.portable_zip_name('0.2.3-rc.1', True), 'WhisperNib-0.2.3-rc.1-q8_0-portable.zip')

    def test_the_names_sit_beside_the_msis_and_the_release_lists_them(self):
        assets = ci.release_assets('0.2.2', False)
        for with_model in (False, True):
            self.assertIn('out/' + ci.portable_zip_name('0.2.2', with_model), assets)
        # the portable zips are told apart from the source zip by name, not by position
        self.assertEqual([a for a in assets if a.endswith('-portable.zip')],
                         ['out/WhisperNib-0.2.2-portable.zip', 'out/WhisperNib-0.2.2-q8_0-portable.zip'])
        self.assertEqual(len([a for a in ci.release_assets('0.2.0', True) if a.endswith('-portable.zip')]), 2)

    def test_the_subcommand_prints_the_name_and_nothing_else(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ci.main(['portable-name', '--version', '0.2.2'])
            ci.main(['portable-name', '--version', '0.2.2', '--with-model'])
        self.assertEqual(out.getvalue().split('\n')[:2], ['WhisperNib-0.2.2-portable.zip',
                                                           'WhisperNib-0.2.2-q8_0-portable.zip'])


class BuildTheZip(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def build(self, with_model):
        stage = fake_stage(os.path.join(self.tmp.name, 'stage-%s' % with_model), with_model)
        out = os.path.join(self.tmp.name, 'out', ci.portable_zip_name('0.2.2', with_model))
        quiet(ci.make_portable_zip, stage, out, with_model)
        return stage, out

    def test_one_top_level_folder_and_the_whole_package(self):
        stage, out = self.build(False)
        with zipfile.ZipFile(out) as z:
            names = z.namelist()
            self.assertTrue(names)
            self.assertTrue(all(n.startswith('WhisperNib/') for n in names), names)
            self.assertFalse(any(n.startswith('/') or '..' in n.split('/') or '\\' in n for n in names))
            for required in ('WhisperNib.exe', '_internal/build-info.json', 'whisper.cpp/whisper-server.exe',
                             f'models/{ci.VAD_NAME}', 'models/variant.txt', 'licenses/THIRD_PARTY_NOTICES.txt'):
                self.assertIn('WhisperNib/' + required, names)
            self.assertEqual(z.read('WhisperNib/WhisperNib.exe'), b'MZ exe')
            self.assertIsNone(z.testzip())

    def test_variant_txt_says_portable_and_the_stage_is_left_as_it_was(self):
        for with_model, was in ((False, 'app'), (True, 'q8_0')):
            stage, out = self.build(with_model)
            with zipfile.ZipFile(out) as z:
                self.assertEqual(z.read('WhisperNib/models/variant.txt'), b'portable\n')
            with open(os.path.join(stage, 'models', 'variant.txt'), encoding='utf-8') as f:
                self.assertEqual(f.read().strip(), was, 'the MSI is built from this very stage')

    def test_the_model_is_in_the_zip_exactly_for_the_full_one_under_the_staged_name(self):
        _, plain = self.build(False)
        _, full = self.build(True)
        entry = f'WhisperNib/models/{ci.INSTALLED_MODEL_NAME}'
        with zipfile.ZipFile(plain) as z:
            self.assertNotIn(entry, z.namelist())
        with zipfile.ZipFile(full) as z:
            self.assertEqual(z.read(entry), b'\x07' * BIG)
            self.assertEqual(z.getinfo(entry).compress_type, zipfile.ZIP_STORED, 'nothing to squeeze')
            self.assertEqual(z.getinfo('WhisperNib/WhisperNib.exe').compress_type, zipfile.ZIP_DEFLATED)

    def test_the_preview_adapter_is_in_the_zip_exactly_for_the_full_one(self):
        _, plain = self.build(False)
        _, full = self.build(True)
        entry = f'WhisperNib/models/{ci.bundled_adapter_name()}'
        with zipfile.ZipFile(plain) as z:
            self.assertNotIn(entry, z.namelist())
        with zipfile.ZipFile(full) as z:
            self.assertEqual(z.read(entry), ADAPTER)

    def test_a_stage_whose_adapter_does_not_match_its_kind_is_refused(self):
        out = os.path.join(self.tmp.name, 'o.zip')
        full = fake_stage(os.path.join(self.tmp.name, 'full'), True)
        os.remove(os.path.join(full, 'models', ci.bundled_adapter_name()))
        plain = fake_stage(os.path.join(self.tmp.name, 'plain'), False)
        write(os.path.join(plain, 'models', ci.bundled_adapter_name()), ADAPTER)
        for stage, with_model in ((full, True), (plain, False)):
            with self.subTest(with_model=with_model), self.assertRaises(SystemExit):
                quiet(ci.make_portable_zip, stage, out, with_model)

    def test_the_unzipped_folder_is_checked_for_the_pinned_adapter(self):
        stage = fake_stage(os.path.join(self.tmp.name, 'stage'), True)
        write(os.path.join(stage, 'models', 'variant.txt'), b'portable\n')
        quiet(ci.check_portable_layout, stage, True)                                    # control
        write(os.path.join(stage, 'models', ci.bundled_adapter_name()), b'another file')
        with self.assertRaises(SystemExit):
            quiet(ci.check_portable_layout, stage, True)

    def test_a_stage_of_the_wrong_kind_is_refused(self):
        full = fake_stage(os.path.join(self.tmp.name, 'full'), True)
        plain = fake_stage(os.path.join(self.tmp.name, 'plain'), False)
        out = os.path.join(self.tmp.name, 'o.zip')
        with self.assertRaises(SystemExit):
            quiet(ci.make_portable_zip, full, out, False)       # 0.9 GB nobody asked for
        with self.assertRaises(SystemExit):
            quiet(ci.make_portable_zip, plain, out, True)       # no model to ship
        self.assertFalse(os.path.exists(out))
        self.assertFalse(os.path.exists(out + '.part'))

    def test_a_stage_missing_a_part_of_the_program_is_refused(self):
        for gone in (ci.APP_EXE, os.path.join('whisper.cpp', 'whisper-server.exe'),
                     os.path.join('models', ci.VAD_NAME), os.path.join('models', 'variant.txt')):
            stage = fake_stage(os.path.join(self.tmp.name, 'stage-' + gone.replace(os.sep, '_')), False)
            os.remove(os.path.join(stage, gone))
            with self.subTest(gone=gone), self.assertRaises(SystemExit):
                quiet(ci.make_portable_zip, stage, os.path.join(self.tmp.name, 'o.zip'), False)

    def test_portable_requires_ffmpeg(self):
        # #14: the 「逐字稿」 window decodes with the bundled FFmpeg; a zip without it would open the
        # window with 「開始」 disabled on every machine
        stage = fake_stage(os.path.join(self.tmp.name, 'stage'), False)
        entries = [name for _path, name in quiet(ci.portable_entries, stage, False)]
        self.assertIn('WhisperNib/ffmpeg/ffmpeg.exe', entries)
        os.remove(os.path.join(stage, 'ffmpeg', 'ffmpeg.exe'))
        with self.assertRaises(SystemExit):
            quiet(ci.make_portable_zip, stage, os.path.join(self.tmp.name, 'o.zip'), False)

    def test_a_failed_build_leaves_nothing_under_the_real_name(self):
        stage = fake_stage(os.path.join(self.tmp.name, 'stage'), False)
        out = os.path.join(self.tmp.name, 'o.zip')
        write(out, b'the previous zip')
        with mock.patch.object(zipfile.ZipFile, 'write', side_effect=OSError('disk full')), \
                self.assertRaises(OSError):
            quiet(ci.make_portable_zip, stage, out, False)
        with open(out, 'rb') as f:
            self.assertEqual(f.read(), b'the previous zip')

    def test_the_size_limit_of_a_release_asset_is_checked_by_the_workflow_step(self):
        _, out = self.build(False)
        quiet(ci.cmd_check_size, argparse.Namespace(files=[out]))


class WhatTheAppDoesWithTheUnzippedFolder(unittest.TestCase):
    """The unzipped folder asked of the app's own modules (no mock of the rules)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dest = os.path.join(self.tmp.name, '非 ASCII 可攜版')
        self.env = {'APPDATA': os.path.join(self.tmp.name, 'Roaming'), 'LOCALAPPDATA': os.path.join(self.tmp.name, 'Local')}

    def unzip(self, with_model):
        stage = fake_stage(os.path.join(self.tmp.name, 'stage'), with_model)
        zip_path = os.path.join(self.tmp.name, 'p.zip')
        quiet(ci.make_portable_zip, stage, zip_path, with_model)
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(self.dest)
        folder = os.path.join(self.dest, 'WhisperNib')
        return folder, os.path.join(folder, ci.APP_EXE)

    def test_the_bundled_model_is_found_where_the_zip_puts_it(self):
        folder, exe = self.unzip(True)
        choice = models.resolve_model(models.BUNDLED_RELATIVE, self.env, frozen=True, executable=exe)
        self.assertEqual(choice.source, 'bundled')
        self.assertEqual(os.path.normpath(choice.path), os.path.join(folder, 'models', ci.INSTALLED_MODEL_NAME))

    def test_the_program_only_zip_has_no_model_to_find(self):
        _, exe = self.unzip(False)
        self.assertEqual(models.resolve_model(models.BUNDLED_RELATIVE, self.env, frozen=True, executable=exe),
                         models.NO_MODEL)
        self.assertTrue(models.model_missing({'local': {'backend': 'whispercpp'}, 'whispercpp': {}}, self.env,
                                             frozen=True, executable=exe))

    def test_a_downloaded_model_beats_the_bundled_one(self):
        _, exe = self.unzip(True)
        downloaded = os.path.join(models.models_dir(self.env), 'ggml-whisper-turbo-zhtw-r3.2-f16.bin')
        write(downloaded, b'f16')
        choice = models.resolve_model(models.BUNDLED_RELATIVE, self.env, frozen=True, executable=exe)
        self.assertEqual((choice.source, choice.path), ('models_dir', downloaded))

    def test_the_config_goes_under_appdata_never_next_to_the_program(self):
        folder, exe = self.unzip(True)
        config = app_paths.user_config_path(frozen=True, environ=self.env)
        self.assertTrue(config.startswith(self.env['APPDATA'] + os.sep), config)
        self.assertFalse(config.startswith(folder))
        self.assertNotIn('config.yaml', os.listdir(folder))
        self.assertEqual(app_paths.install_dir(True, exe), folder)

    def test_the_in_app_updater_stays_off_for_a_portable_folder(self):
        # its install step is an MSI: it would put a second copy on the machine
        folder, _ = self.unzip(False)
        self.assertEqual(ci.PORTABLE_VARIANT, 'portable')
        self.assertIsNone(updater.installed_variant(folder))
        enabled, reason = updater.availability(True, {'version': '0.2.2'}, updater.installed_variant(folder))
        self.assertFalse(enabled)
        self.assertEqual(reason, 'installed variant unknown')
        self.assertNotIn(ci.PORTABLE_VARIANT, updater.VARIANTS)

    def test_the_layout_check_accepts_what_the_zip_makes_and_refuses_the_rest(self):
        for with_model in (False, True):
            folder, _ = self.unzip(with_model)
            quiet(ci.check_portable_layout, folder, with_model)
            with self.assertRaises(SystemExit):
                quiet(ci.check_portable_layout, folder, not with_model)
            with open(os.path.join(folder, 'models', 'variant.txt'), 'w', encoding='utf-8') as f:
                f.write('q8_0\n')
            with self.assertRaises(SystemExit):
                quiet(ci.check_portable_layout, folder, with_model)
            import shutil
            shutil.rmtree(self.dest)


class SmokePortable(unittest.TestCase):
    """cmd_smoke_portable with the program replaced by a recorder."""

    NOTE = ci.NON_ASCII_NOTE + '; whisper-server is given it as UTF-8 (the server manifest sets its code page) (#79)'

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dest = os.path.join(self.tmp.name, '非 ASCII 可攜版')

    def zip_of(self, with_model, extra=None):
        stage = fake_stage(os.path.join(self.tmp.name, 'stage'), with_model)
        path = os.path.join(self.tmp.name, 'in.zip')
        quiet(ci.make_portable_zip, stage, path, with_model)
        if extra:
            with zipfile.ZipFile(path, 'a') as z:
                z.writestr(extra, b'stray')
        return path

    def run_smoke(self, with_model, log_text=None, zip_path=None, dest=None, report=None, appdata_file=None,
                  beside_exe=None, models_in_folder=None, version='0.2.2'):
        seen = {}

        def selftest(exe, wav, rep_path, extra=(), timeout=900, env=None):
            seen['exe'], seen['extra'], seen['env'] = exe, extra, env
            seen['appdata_empty_at_start'] = os.listdir(env['APPDATA']) == [] and os.listdir(env['LOCALAPPDATA']) == []
            seen['folder_exists'] = os.path.isfile(exe)
            log = os.path.join(self.tmp.name, 'whisper-server.log')
            write(log, (log_text if log_text is not None else self.NOTE + '\n').encode())
            if beside_exe:
                write(os.path.join(os.path.dirname(exe), beside_exe))
            if models_in_folder:
                write(os.path.join(models.models_dir(env), models_in_folder), b'm')
            rep = {'config_path': appdata_file or os.path.join(env['APPDATA'], 'WhisperNib', 'config.yaml'),
                   'server_log': log}
            return rep

        def check_report(rep, **kw):
            seen['report_kw'] = kw

        def check_no_model(rep, **kw):
            seen['no_model_kw'] = kw
        args = argparse.Namespace(zip=zip_path or self.zip_of(with_model), wav='jfk.wav', report=report or 'r.json',
                                  version=version, dest=dest or self.dest, with_model=with_model, load_only=True)
        with mock.patch.object(ci, 'run_selftest', selftest), \
                mock.patch.object(ci, 'check_selftest_report', check_report), \
                mock.patch.object(ci, 'check_no_model_report', check_no_model), \
                mock.patch.object(ci, 'check_server_manifest', lambda path: None), \
                mock.patch.object(ci, 'expected_probe', lambda: 'probe'), \
                mock.patch.object(ci, 'app_log_tail', lambda *a, **k: None):
            quiet(ci.cmd_smoke_portable, args)
        return seen

    def test_the_full_zip_loads_its_model_in_a_non_ascii_folder_with_an_empty_appdata(self):
        seen = self.run_smoke(True)
        self.assertTrue(seen['appdata_empty_at_start'])
        self.assertTrue(seen['folder_exists'])
        self.assertIn('非 ASCII 可攜版', seen['exe'])
        self.assertEqual(seen['extra'], ('--load-only',))
        kw = seen['report_kw']
        self.assertEqual((kw['variant'], kw['model_source'], kw['model_file'], kw['load_only'], kw['version']),
                         ('portable', 'bundled', ci.INSTALLED_MODEL_NAME, True, '0.2.2'))
        # APPDATA and LOCALAPPDATA are the run's own, not this machine's
        for key in ('APPDATA', 'LOCALAPPDATA'):
            self.assertNotEqual(seen['env'][key], os.environ.get(key))
        self.assertFalse(os.path.exists(self.dest), 'the unzipped folder is removed afterwards')

    def test_the_program_only_zip_takes_the_no_model_case(self):
        seen = self.run_smoke(False)
        self.assertEqual(seen['no_model_kw']['variant'], 'portable')
        self.assertNotIn('report_kw', seen)
        self.assertNotIn('--load-only', seen['extra'], 'there is no engine to stop; the no-model case runs whole')
        self.assertFalse(os.path.exists(self.dest))

    def test_the_folder_name_must_be_non_ascii_with_a_space(self):
        for dest in (os.path.join(self.tmp.name, 'ascii folder'), os.path.join(self.tmp.name, '非ASCII')):
            with self.subTest(dest=dest), self.assertRaises(SystemExit):
                self.run_smoke(True, dest=dest)
        self.assertTrue(ci.PORTABLE_DIR.isascii() is False and ' ' in ci.PORTABLE_DIR)

    def test_a_zip_with_entries_outside_the_one_folder_is_refused(self):
        self.run_smoke(True, zip_path=self.zip_of(True))            # the control: the plain zip passes
        for extra in ('stray.txt', '../escape.txt', 'Other/x', 'WhisperNib2/x'):
            with self.subTest(extra=extra), self.assertRaises(SystemExit):
                self.run_smoke(True, zip_path=self.zip_of(True, extra=extra))
            self.assertFalse(os.path.exists(os.path.join(self.tmp.name, '..', 'escape.txt')))

    def test_the_config_must_be_under_the_empty_appdata(self):
        with self.assertRaises(SystemExit):
            self.run_smoke(True, appdata_file=os.path.join(self.tmp.name, 'elsewhere', 'config.yaml'))

    def test_a_config_beside_the_program_fails(self):
        with self.assertRaises(SystemExit):
            self.run_smoke(True, beside_exe='config.yaml')

    def test_the_models_folder_must_stay_empty(self):
        with self.assertRaises(SystemExit):
            self.run_smoke(True, models_in_folder='ggml-whisper-turbo-zhtw-r3.2-q8_0.bin')

    def test_the_server_must_have_been_given_the_non_ascii_path_as_utf8(self):
        with self.assertRaises(SystemExit):
            self.run_smoke(True, log_text='nothing about the path\n')
        with self.assertRaises(SystemExit):
            self.run_smoke(True, log_text=ci.NON_ASCII_NOTE + '; as the 8.3 short name\n')

    def test_the_nonascii_smoke_uses_the_same_log_check(self):
        # the refactor must not have weakened #79: the shared check is what cmd_smoke_nonascii calls
        with open(os.path.join(REPO, 'packaging', 'windows', 'ci.py'), encoding='utf-8') as f:
            text = f.read()
        self.assertEqual(len(re.findall(r'^\s+check_non_ascii_log\(rep\)$', text, re.MULTILINE)), 2)
        self.assertEqual(len(re.findall(r'^def check_non_ascii_log\(rep\):$', text, re.MULTILINE)), 1)

    def test_the_subcommands_take_the_flags(self):
        for argv in (['smoke-portable', '--help'], ['portable-zip', '--help']):
            out = io.StringIO()
            with self.subTest(argv=argv), self.assertRaises(SystemExit), contextlib.redirect_stdout(out):
                ci.main(argv)
            self.assertIn('--with-model', out.getvalue())


class Workflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(REPO, '.github', 'workflows', 'windows-msi.yml'), encoding='utf-8') as f:
            cls.text = f.read()
        cls.steps = windows_workflow.steps(yaml.safe_load(cls.text))
        cls.names = [s.get('name', '') for s in cls.steps]

    def step(self, prefix):
        found = [s for s in self.steps if s.get('name', '').startswith(prefix)]
        self.assertEqual(len(found), 1, prefix)
        return found[0]

    def index(self, prefix):
        return next(i for i, n in enumerate(self.names) if n.startswith(prefix))

    def test_the_zips_are_built_from_the_stages_the_msis_come_from(self):
        run = self.step('Build the portable zips')['run']
        self.assertIn('portable-zip --stage build/stage-app --out "out/$zip"', run)
        self.assertIn('portable-zip --stage build/stage --with-model --out "out/$zipQ8"', run)
        self.assertIn('check-size "out/$zip" "out/$zipQ8"', run)
        # after both stages exist and both MSIs were built, before anything is published
        self.assertGreater(self.index('Build the portable zips'), self.index('Stage the app-only package'))
        self.assertGreater(self.index('Build the portable zips'), self.index('Build the q8_0 MSI'))
        self.assertLess(self.index('Build the portable zips'), self.index('Publish the MSIs'))

    def test_no_zip_name_is_spelled_out_in_the_yaml(self):
        # ci.py names every asset (portable-name), like the MSIs'
        scripts = '\n'.join(str(s.get('run', '')) for s in self.steps)
        self.assertNotRegex(scripts, r'WhisperNib-[^\s"]*portable\.zip')
        self.assertIn('portable-zip', scripts, 'control: the scan reads the scripts that build the zips')
        self.assertIn('portable-name --version $env:VERSION --with-model', self.step('Build the portable zips')['run'])

    def test_each_zip_is_smoked_unzipped_in_a_non_ascii_folder_load_only(self):
        for prefix, with_model in (('Smoke - the program-only portable zip', False), ('Smoke - the q8_0 portable zip', True)):
            step = self.step(prefix)
            run = step['run']
            self.assertIn('ci.py smoke-portable', run)
            self.assertIn('--load-only', run, 'the one full transcription stays the first MSI install')
            self.assertEqual('--with-model' in run, with_model)
            self.assertIn('--version $env:VERSION', run)
            self.assertNotIn('--dest', run, 'the default folder name is the non-ASCII one (tested in ci.py)')
            self.assertNotIn('if', step)
            self.assertGreater(self.index(prefix), self.index('Build the portable zips'))
            self.assertLess(self.index(prefix), self.index('Publish the MSIs'))
        self.assertTrue(re.search('[^\x00-\x7f]', ci.PORTABLE_DIR) and ' ' in ci.PORTABLE_DIR)

    def test_the_default_test_folder_is_the_non_ascii_one(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            ci.main(['smoke-portable', '--help'])
        self.assertIn(ci.PORTABLE_DIR, out.getvalue().replace('\n', ' '))

    def test_the_publish_step_uploads_the_zips_before_the_sums_and_lists_them_in_the_notes(self):
        publish = self.step('Publish the MSIs')['run']
        self.assertIn("$zips = @($assets | Where-Object { $_ -like '*-portable.zip' })", publish)
        self.assertIn('if ($zips.Count -ne 2)', publish)
        uploads = re.findall(r'gh release upload \$env:TAG -R \$env:GITHUB_REPOSITORY --clobber ([^\n]+)', publish)
        self.assertIn('@msis @zips', uploads[0])
        self.assertTrue(uploads[-1].endswith('out/SHA256SUMS.txt'), 'the sums stay last')
        self.assertIn('--size portable=$zip --size portable_q8_0=$zipQ8', publish)
        self.assertIn('ci.py sums out/SHA256SUMS.txt @assets', publish, 'the sums cover the zips: they are in @assets')

    def test_the_notes_have_a_row_for_each_zip_and_the_unblock_step(self):
        with open(os.path.join(REPO, 'packaging', 'windows', 'release-notes.md'), encoding='utf-8') as f:
            template = f.read()
        for version in ('0.2.2', '0.2.0'):
            text = ci.render_notes(template, version, 'abc', {'q8_0': '1', 'app': '2', 'f16': '3',
                                                              'portable': '4 GiB', 'portable_q8_0': '5 GiB'})
            self.assertIn(f'| `WhisperNib-{version}-portable.zip` | 無 | 4 GiB |', text)
            self.assertIn(f'| `WhisperNib-{version}-q8_0-portable.zip` | whisper-turbo-zhtw r7.1 q8_0 | 5 GiB |', text)
        section = text.split('## 免安裝版（zip）')[1].split('## 第一次執行')[0]
        self.assertIn('解除封鎖', section)
        self.assertLess(section.index('解除封鎖'), section.index('解壓縮到任何資料夾'),
                        'unblock BEFORE unzipping: the first thing the section says')
        self.assertIn('%APPDATA%', section)
        self.assertIn('不會自動更新', section)
        # the published file names are the ones ci.py makes
        for with_model in (False, True):
            self.assertIn(ci.portable_zip_name('@VERSION@', with_model), template)


if __name__ == '__main__':
    unittest.main()
