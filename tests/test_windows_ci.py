# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The platform-neutral steps of packaging/windows/ci.py (checksums, staging, notes, size).

Run:  ~/venv/whisper-writer/bin/python -m unittest tests.test_windows_ci

The Windows-only steps (whisper-server, --selftest, msiexec) run in the workflow itself.
"""
import contextlib
import hashlib
import io
import os
import re
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))
sys.path.insert(0, os.path.join(REPO, 'tools'))
sys.dont_write_bytecode = True

import ci  # noqa: E402


def write(path, data=b'x'):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as f:
        f.write(data)


class Checksums(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_parse_sums_formats(self):
        sums = ci.parse_sums('AB  a.bin\ncd *b.bin\n\n# comment\n')
        self.assertEqual(sums, {'a.bin': 'ab', 'b.bin': 'cd'})

    def test_verify_and_write(self):
        f = os.path.join(self.tmp.name, 'm.bin')
        write(f, b'model')
        sums = os.path.join(self.tmp.name, 'SHA256SUMS.txt')
        with contextlib.redirect_stdout(io.StringIO()):
            ci.main(['sums', sums, f])
            ci.main(['verify-sha256', sums, f])
        with open(sums, encoding='utf-8') as fh:
            self.assertEqual(fh.read(), f'{hashlib.sha256(b"model").hexdigest()}  m.bin\n')

    def test_mismatch_fails(self):
        f = os.path.join(self.tmp.name, 'm.bin')
        write(f, b'model')
        sums = os.path.join(self.tmp.name, 'SHA256SUMS.txt')
        with open(sums, 'w', encoding='utf-8') as fh:
            fh.write('00  m.bin\n')
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
            ci.main(['verify-sha256', sums, f])


class Staging(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = self.tmp.name
        write(os.path.join(t, 'app', 'WhisperWriter.exe'))
        write(os.path.join(t, 'app', '_internal', 'default-config.yaml'))
        write(os.path.join(t, 'wcpp', 'whisper-server.exe'))
        write(os.path.join(t, 'wcpp', 'ggml-vulkan.dll'))
        write(os.path.join(t, 'wcpp', 'LICENSE'), b'MIT')
        write(os.path.join(t, 'wcpp', 'samples', 'jfk.wav'))
        for name in ('ggml-whisper-turbo-zhtw-r3.2-q8_0.bin', 'ggml-whisper-turbo-zhtw-r3.2-f16.bin',
                     'ggml-silero-v6.2.0.bin'):
            write(os.path.join(t, 'models', name), name.encode())

    def stage(self, variant):
        t = self.tmp.name
        out = os.path.join(t, 'stage')
        with contextlib.redirect_stdout(io.StringIO()):
            ci.main(['stage', '--app', os.path.join(t, 'app'), '--whispercpp', os.path.join(t, 'wcpp'),
                     '--models', os.path.join(t, 'models'), '--variant', variant, '--out', out])
        return out

    def test_layout_matches_the_default_config(self):
        import make_windows_default_config as mk
        out = self.stage('f16')
        for rel in (mk.SERVER_FILE, mk.MODEL_FILE, mk.VAD_MODEL_FILE):
            self.assertTrue(os.path.isfile(os.path.join(out, *rel.split('/'))), rel)
        with open(os.path.join(out, 'models', 'ggml-whisper-turbo-zhtw.bin'), 'rb') as f:
            self.assertEqual(f.read(), b'ggml-whisper-turbo-zhtw-r3.2-f16.bin', 'the chosen variant')
        with open(os.path.join(out, 'models', 'variant.txt'), encoding='utf-8') as f:
            self.assertEqual(f.read().strip(), 'f16')
        self.assertTrue(os.path.isfile(os.path.join(out, 'licenses', 'whisper.cpp-LICENSE.txt')))
        self.assertTrue(os.path.isfile(os.path.join(out, 'licenses', 'WhisperWriter-LICENSE.txt')))
        self.assertFalse(os.path.exists(os.path.join(out, 'whisper.cpp', 'samples')), 'test audio not shipped')

    def test_restaging_replaces_the_previous_variant(self):
        self.stage('f16')
        out = self.stage('q8_0')
        with open(os.path.join(out, 'models', 'variant.txt'), encoding='utf-8') as f:
            self.assertEqual(f.read().strip(), 'q8_0')


class Licences(unittest.TestCase):
    """rc.4 wave E: build date, both licence texts and THIRD_PARTY_NOTICES in the install."""

    def run_ci(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ci.main(list(argv))
        return out.getvalue()

    def test_build_info_carries_a_build_date(self):
        import json
        with tempfile.TemporaryDirectory() as t:
            path = os.path.join(t, 'build-info.json')
            self.run_ci('build-info', '--version', '0.2.0-rc.4', '--commit', 'abc', '--out', path,
                        '--date', '2026-12-06')
            with open(path, encoding='utf-8') as f:
                self.assertEqual(json.load(f), {'version': '0.2.0-rc.4', 'commit': 'abc',
                                                'build_date': '2026-12-06'})
            self.run_ci('build-info', '--version', '0.2.0', '--commit', 'abc', '--out', path)
            with open(path, encoding='utf-8') as f:
                self.assertRegex(json.load(f)['build_date'], r'^\d{4}-\d{2}-\d{2}$')

    def test_stage_installs_the_licence_the_notice_the_gpl_text_and_the_notices(self):
        with tempfile.TemporaryDirectory() as t:
            write(os.path.join(t, 'app', 'WhisperWriter.exe'))
            write(os.path.join(t, 'wcpp', 'whisper-server.exe'))
            for name in ('ggml-whisper-turbo-zhtw-r3.2-q8_0.bin', 'ggml-silero-v6.2.0.bin'):
                write(os.path.join(t, 'models', name))
            write(os.path.join(t, 'NOTICES.txt'), b'third party')
            out = os.path.join(t, 'stage')
            self.run_ci('stage', '--app', os.path.join(t, 'app'), '--whispercpp', os.path.join(t, 'wcpp'),
                        '--models', os.path.join(t, 'models'), '--variant', 'q8_0', '--out', out,
                        '--notices', os.path.join(t, 'NOTICES.txt'))
            ldir = os.path.join(out, 'licenses')
            self.assertEqual(sorted(os.listdir(ldir)), [
                'GPL-3.0.txt', 'THIRD_PARTY_NOTICES.txt', 'WhisperWriter-LICENSE.txt',
                'WhisperWriter-NOTICE.txt'])
            # the program's own licence is the repository's LICENSE: Apache-2.0, not the GPL text
            with open(os.path.join(ldir, 'WhisperWriter-LICENSE.txt'), encoding='utf-8') as f:
                self.assertIn('Apache License', f.read(2000))
            with open(os.path.join(ldir, 'GPL-3.0.txt'), encoding='utf-8') as f:
                self.assertIn('GNU GENERAL PUBLIC LICENSE', f.read(2000))

    def test_notices_fails_for_a_package_that_is_not_installed(self):
        with tempfile.TemporaryDirectory() as t:
            lock = os.path.join(t, 'requirements.txt')
            write(lock, b'six==1.17.0 \\\n    --hash=sha256:a\nnot-a-real-package-x==1.0 \\\n')
            wlic = os.path.join(t, 'LICENSE')
            write(wlic, b'MIT License whisper.cpp')
            with self.assertRaises(SystemExit):
                self.run_ci('notices', '--requirements', lock, '--whispercpp-licence', wlic,
                            '--whispercpp-version', 'v1.9.6', '--out', os.path.join(t, 'N.txt'))
            self.assertFalse(os.path.exists(os.path.join(t, 'N.txt')))

    def test_notices_written_for_installed_packages(self):
        # control on the real venv: six and pydantic are installed here
        import importlib.metadata as md
        versions = {n: md.version(n) for n in ('six', 'pydantic')}
        with tempfile.TemporaryDirectory() as t:
            lock = os.path.join(t, 'requirements.txt')
            write(lock, ''.join(f'{n}=={v} \\\n    --hash=sha256:a\n' for n, v in versions.items()).encode())
            wlic = os.path.join(t, 'LICENSE')
            write(wlic, b'MIT License whisper.cpp text')
            out = os.path.join(t, 'N.txt')
            self.run_ci('notices', '--requirements', lock, '--whispercpp-licence', wlic,
                        '--whispercpp-version', 'v1.9.6', '--out', out)
            with open(out, encoding='utf-8') as f:
                text = f.read()
        for n, v in versions.items():
            self.assertIn(f'{n} {v}', text)
        self.assertIn('MIT License whisper.cpp text', text)
        self.assertIn('Phosphor Icons', text)

    def test_spec_imports_the_one_window_modules(self):
        with open(os.path.join(REPO, 'packaging', 'windows', 'whisperwriter.spec'), encoding='utf-8') as f:
            spec = f.read()
        for name in ("'whisperwriter.ui.app_window'", "'whisperwriter.ui.window_base'", "'whisperwriter.app_info'", "'whisperwriter.diagnostics'"):
            self.assertTrue(name in spec, f'{name} missing from the spec')
        for gone in ("'whisperwriter.ui.main_window'", "'whisperwriter.ui.base_window'"):
            self.assertFalse(gone in spec, f'{gone} is still in the spec')

    def test_spec_imports_the_rc5_status_modules(self):
        # rc.5 items 16 and 21: the vertical tabs, the table, the status page, the resource
        # measurements and psutil (imported inside functions, so import discovery may miss it)
        with open(os.path.join(REPO, 'packaging', 'windows', 'whisperwriter.spec'), encoding='utf-8') as f:
            spec = f.read()
        for name in ("'whisperwriter.ui.status_page'", "'whisperwriter.resources'", "'psutil'", "'whisperwriter.semantic_qt.vertical_tabs'",
                     "'whisperwriter.semantic_qt.table'"):
            self.assertTrue(name in spec, f'{name} missing from the spec')

    def test_psutil_is_locked_with_hashes_for_the_msi(self):
        with open(os.path.join(REPO, 'packaging', 'windows', 'requirements.txt'), encoding='utf-8') as f:
            lock = f.read()
        import re
        # #17: exported from poetry.lock, so each line carries an environment marker
        block = re.search(r'^psutil==[\d.]+(?: ;[^\\\n]*)? \\\n((?:    --hash=sha256:[0-9a-f]{64} \\\n)+'
                          r'    --hash=sha256:[0-9a-f]{64}\n)', lock, re.M)
        self.assertIsNotNone(block, 'psutil is not locked with hashes')
        with open(os.path.join(REPO, 'pyproject.toml'), encoding='utf-8') as f:
            self.assertIn('"psutil==', f.read())

    def test_spec_bundles_the_translations(self):
        # rc.4 wave F: our .qm files and Qt's own qtbase_zh_TW.qm (standard texts of Qt's
        # widgets) go to <bundle>/translations, where src/whisperwriter/i18n.py looks
        with open(os.path.join(REPO, 'packaging', 'windows', 'whisperwriter.spec'), encoding='utf-8') as f:
            spec = f.read()
        self.assertIn("'whisperwriter_*.qm'", spec)
        self.assertIn("'qtbase_zh_TW.qm'", spec)
        self.assertIn("'whisperwriter.i18n'", spec)
        self.assertEqual(spec.count(".qm'), 'translations')"), 2)   # both go to translations/

    def test_workflow_compiles_the_translations_before_freezing(self):
        with open(os.path.join(REPO, '.github', 'workflows', 'windows-msi.yml'), encoding='utf-8') as f:
            wf = f.read()
        self.assertIn('tools/update_translations.py --release', wf)
        self.assertLess(wf.index('--require-hashes'), wf.index('tools/update_translations.py'))
        self.assertLess(wf.index('tools/update_translations.py'), wf.index('PyInstaller --noconfirm'))

    def test_workflow_generates_and_stages_the_notices(self):
        with open(os.path.join(REPO, '.github', 'workflows', 'windows-msi.yml'), encoding='utf-8') as f:
            wf = f.read()
        self.assertTrue('ci.py notices' in wf, 'the workflow runs `ci.py notices`')
        self.assertEqual(wf.count('--notices build/cfg/THIRD_PARTY_NOTICES.txt'), 3)  # q8_0, app and f16
        # generated after the hash-locked install and the whisper.cpp build, before staging
        self.assertLess(wf.index('--require-hashes'), wf.index('ci.py notices'))
        self.assertLess(wf.index('ci.py notices'), wf.index('ci.py stage'))


class UpgradeCode(unittest.TestCase):
    def test_ci_queries_the_upgrade_code_the_msi_declares(self):
        import re
        with open(os.path.join(REPO, 'packaging', 'windows', 'WhisperWriter.wxs'), encoding='utf-8') as f:
            declared = re.search(r'UpgradeCode="([0-9a-fA-F-]+)"', f.read()).group(1)
        self.assertEqual(ci.UPGRADE_CODE, '{' + declared.upper() + '}')


class Notes(unittest.TestCase):
    def test_placeholders(self):
        text = ci.render_notes('v@VERSION@ @COMMIT@ @SIZE_q8_0@', '0.1.0', 'abc123', {'q8_0': '0.82 GiB'})
        self.assertEqual(text, 'v0.1.0 abc123 0.82 GiB')

    def test_template_has_no_unknown_placeholders(self):
        with open(os.path.join(REPO, 'packaging', 'windows', 'release-notes.md'), encoding='utf-8') as f:
            template = f.read()
        for version, sizes in (('0.1.0', {'q8_0': '1', 'app': '2', 'f16': '3'}),   # below 0.2.1: f16 too
                               ('0.2.1', {'q8_0': '1', 'app': '2'})):
            with self.subTest(version=version):
                text = ci.render_notes(template, version, 'abc', sizes)
                self.assertNotIn('@', text, 'every @PLACEHOLDER@ is filled')
                self.assertIn(f'WhisperWriter-zhTW-{version}-q8_0.msi', text)
                self.assertIn(f'WhisperWriter-zhTW-{version}-app.msi', text)


class PydanticInTheFrozenApp(unittest.TestCase):
    """J1 (docs/config-pydantic-test-list.md): the frozen app must carry pydantic-core, the
    compiled half of the config models. The selftest reports what it imported; CI fails a
    report that lacks it."""

    def good_report(self, tmp):
        log = os.path.join(tmp, 'whisper-server.log')
        with open(log, 'w', encoding='utf-8') as f:
            f.write('server | ready\napp    | started\n')
        return {'status': 0, 'backend': 'whispercpp', 'use_api': False, 'post_chars': 5,
                'raw_text': ' ask not what your country can do for you', 'frozen': True, 'server_in_job': True, 'server_in_job_checked': True,
                'server_log': log, 'vendor': 'cpu', 'update_token': 'absent',
                'load_s': 1.0, 'transcribe_s': 2.0,
                'pydantic': '2.14.4', 'pydantic_core': '2.50.5', 'chime_found': True,
                'token_probe': 'Claude Code, glab snippet, MCP', 'token_probe_count': 11}

    def check(self, rep):
        with contextlib.redirect_stdout(io.StringIO()):
            ci.check_selftest_report(rep)

    def test_a_report_without_pydantic_core_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            rep = self.good_report(tmp)
            self.check(rep)                         # control: the full report passes
            del rep['pydantic_core']
            with self.assertRaises(SystemExit):
                self.check(rep)

    def test_the_selftest_reports_the_versions_it_imported(self):
        sys.path.insert(0, os.path.join(REPO, 'src'))
        import pydantic
        import pydantic_core
        from whisperwriter import selftest
        self.assertEqual(selftest.dependency_versions(),
                         {'pydantic': pydantic.VERSION, 'pydantic_core': pydantic_core.__version__})

    def test_the_spec_collects_pydantic_core_and_the_models(self):
        with open(os.path.join(REPO, 'packaging', 'windows', 'whisperwriter.spec'),
                  encoding='utf-8') as f:
            spec = f.read()
        self.assertIn("'whisperwriter.config_models'", spec)
        self.assertIn("collect_all('pydantic_core')", spec)


class F16Transition(unittest.TestCase):
    """rc.5 item 22, the f16 transition: rc.4-and-earlier updaters only look for an MSI of their
    own variant, so every version below 0.2.1 (rc.5 ... the final 0.2.0) also publishes a full
    f16 MSI; from 0.2.1 the workflow stops building it, decided from the version, not by hand."""

    @classmethod
    def setUpClass(cls):
        import yaml
        sys.path.insert(0, os.path.join(REPO, 'src'))
        with open(os.path.join(REPO, '.github', 'workflows', 'windows-msi.yml'), encoding='utf-8') as f:
            cls.text = f.read()
        cls.doc = yaml.safe_load(cls.text)
        cls.steps = cls.doc['jobs']['msi']['steps']
        cls.names = [s.get('name', '') for s in cls.steps]
        with open(os.path.join(REPO, 'packaging', 'windows', 'release-notes.md'), encoding='utf-8') as f:
            cls.template = f.read()

    def step(self, prefix):
        found = [s for s in self.steps if s.get('name', '').startswith(prefix)]
        self.assertEqual(len(found), 1, f'{prefix!r}: {[s.get("name") for s in found]}')
        return found[0]

    def index(self, prefix):
        return self.names.index(self.step(prefix)['name'])

    # -- the rule ---------------------------------------------------------------------------

    def test_versions_below_0_2_1_build_an_f16_msi(self):
        for version in ('0.2.0-rc.5', '0.2.0-rc.6', '0.2.0-rc.10', '0.2.0', '0.1.4', '0.1.0', '0.0.37'):
            with self.subTest(version=version):
                self.assertTrue(ci.f16_wanted(version))

    def test_from_0_2_1_there_is_none(self):
        for version in ('0.2.1', '0.2.1-rc.1', '0.2.2', '0.3.0', '1.0.0', '0.10.0', '0.2.10'):
            with self.subTest(version=version):
                self.assertFalse(ci.f16_wanted(version))

    def test_a_version_the_workflow_would_refuse_is_refused_here_too(self):
        for version in ('', '0.2', 'v0.2.0', '0.2.0-beta', '0.2.0-rc', '0.2.0-rc.1x'):
            with self.subTest(version=version), contextlib.redirect_stdout(io.StringIO()), \
                    self.assertRaises(SystemExit):
                ci.f16_wanted(version)

    def test_the_subcommand_prints_true_or_false_and_nothing_else(self):
        for version, expected in (('0.2.0', 'true'), ('0.2.0-rc.5', 'true'), ('0.2.1', 'false')):
            out = io.StringIO()
            with self.subTest(version=version), contextlib.redirect_stdout(out):
                ci.main(['f16-wanted', '--version', version])
            self.assertEqual(out.getvalue(), expected + '\n')

    # -- the workflow follows the rule ------------------------------------------------------

    def test_the_decision_is_made_from_the_computed_version_not_an_input(self):
        inputs = self.doc.get('on', self.doc.get(True))['workflow_dispatch']['inputs']
        self.assertNotIn('build_f16', inputs)
        self.assertEqual(sorted(inputs), ['version', 'vulkan_swrast'])
        decide = self.step('Decide the f16 MSI')
        self.assertEqual(decide['id'], 'f16')
        self.assertIn('ci.py f16-wanted --version $env:VERSION', decide['run'])
        self.assertEqual(decide['env']['VERSION'], '${{ steps.v.outputs.version }}')
        self.assertIn('build=', decide['run'])
        self.assertIn('GITHUB_OUTPUT', decide['run'])
        # the version exists before it is used, Python before the script runs
        self.assertLess(self.index('Version and mode'), self.index('Decide the f16 MSI'))
        self.assertLess(self.index('Set up Python'), self.index('Decide the f16 MSI'))

    def test_every_f16_step_is_skipped_unless_the_rule_says_build(self):
        f16_steps = [s for s in self.steps if 'f16' in s.get('name', '').lower()
                     and not s.get('name', '').startswith('Decide the f16 MSI')]
        self.assertGreaterEqual(len(f16_steps), 3)
        for s in f16_steps:
            with self.subTest(step=s['name']):
                self.assertEqual(s.get('if'), "steps.f16.outputs.build == 'true'")

    def test_the_f16_msi_is_built_from_its_own_stage_and_replaces_the_full_one(self):
        fetch = self.step('Download and verify the f16 model')
        self.assertIn('ci.py fetch-models --variant f16 --out models', fetch['run'])
        build = self.step('Stage and build the f16 MSI')['run']
        self.assertIn('--variant f16 --out build/stage-f16', build)
        self.assertIn('--notices build/cfg/THIRD_PARTY_NOTICES.txt', build)
        self.assertIn('-d Variant=f16', build)
        self.assertIn('-d Version=$env:MSI_VERSION', build)
        self.assertIn('Resolve-Path build/stage-f16)', build)
        self.assertIn('check-size', build)
        install = self.step('Install the f16 MSI over')['run']
        self.assertIn('install-test --msi out/WhisperWriter-zhTW-$env:VERSION-f16.msi --variant f16', install)
        self.assertIn('--wav wcpp-out/samples/jfk.wav', install)       # and it transcribes
        self.assertLess(self.index('Install the full MSI over the app-only one'),
                        self.index('Download and verify the f16 model'))
        self.assertLess(self.index('Download and verify the f16 model'), self.index('Stage and build the f16 MSI'))
        self.assertLess(self.index('Stage and build the f16 MSI'), self.index('Install the f16 MSI over'))
        self.assertLess(self.index('Install the f16 MSI over'), self.index('Uninstall'))

    def test_uninstall_removes_the_product_that_is_installed(self):
        step = self.step('Uninstall')
        self.assertEqual(step['env']['F16'], '${{ steps.f16.outputs.build }}')
        self.assertIn("'f16' } else { 'q8_0' }", step['run'])
        self.assertIn('uninstall-test --msi out/WhisperWriter-zhTW-$env:VERSION-$variant.msi', step['run'])

    def test_the_f16_asset_name_is_the_one_old_updaters_look_for(self):
        from whisperwriter import updater
        self.assertEqual(updater.msi_asset_name('$env:VERSION', 'f16'), 'WhisperWriter-zhTW-$env:VERSION-f16.msi')
        # the build, the install test and the publish step spell it; nothing else does
        self.assertEqual(self.text.count('WhisperWriter-zhTW-$env:VERSION-f16.msi'), 3)
        for version in ('0.2.0-rc.5', '0.2.0'):    # rc.4's updater: the same name + SHA256SUMS.txt
            self.assertEqual(updater.msi_asset_name(version, 'f16'), f'WhisperWriter-zhTW-{version}-f16.msi')

    def test_the_publish_step_covers_all_three_msis_and_sums_covers_every_asset(self):
        publish = self.step('Publish')
        self.assertEqual(publish['if'], "steps.v.outputs.release == 'true'")
        run = publish['run']
        self.assertIn('$f16 = "out/WhisperWriter-zhTW-$env:VERSION-f16.msi"', run)
        self.assertEqual(publish['env']['F16'], '${{ steps.f16.outputs.build }}')
        # the list handed to sums and to the first upload is built once, f16 only when built
        self.assertIn("if ($env:F16 -eq 'true') { $msis += $f16 }", run)
        self.assertIn('ci.py sums out/SHA256SUMS.txt @msis $src', run)
        self.assertIn('--clobber @msis', run)
        self.assertIn('--size q8_0=$q8 --size app=$app --size f16=$f16', run)
        uploads = re.findall(r'gh release upload \$env:TAG -R \$env:GITHUB_REPOSITORY --clobber ([^\n]+)', run)
        self.assertTrue(uploads[-1].endswith('out/SHA256SUMS.txt'), uploads)       # the sums go last

    def test_no_f16_input_or_hand_switch_is_left(self):
        self.assertNotIn('build_f16', self.text)
        self.assertNotIn('IN_F16', self.text)

    # -- the release notes follow the rule too ----------------------------------------------

    SIZES = {'q8_0': '0.83 GiB', 'app': '0.11 GiB', 'f16': '1.55 GiB'}

    def test_the_template_names_the_f16_msi_only_for_versions_that_have_one(self):
        for version in ('0.2.0-rc.5', '0.2.0'):
            with self.subTest(version=version):
                text = ci.render_notes(self.template, version, 'abc', self.SIZES)
                table = text.split('## 下載哪一個')[1].split('## 系統需求')[0]
                self.assertIn(f'WhisperWriter-zhTW-{version}-f16.msi', table)
                self.assertIn('1.55 GiB', table)
        text = ci.render_notes(self.template, '0.2.1', 'abc', {'q8_0': '1 GiB', 'app': '2 GiB'})
        table = text.split('## 下載哪一個')[1].split('## 系統需求')[0]
        self.assertNotIn('-f16.msi', table)
        self.assertIn('WhisperWriter-zhTW-0.2.1-app.msi', table)
        self.assertNotIn('@', text)

    def test_the_markers_never_reach_the_published_notes(self):
        for version in ('0.2.0', '0.2.1'):
            text = ci.render_notes(self.template, version, 'abc', self.SIZES)
            self.assertNotIn('f16:begin', text)
            self.assertNotIn('f16:end', text)
            self.assertNotIn('<!--', text)
        self.assertEqual(self.template.count('f16:begin'), self.template.count('f16:end'))
        self.assertGreaterEqual(self.template.count('f16:begin'), 2)

    def test_the_table_stays_a_table_with_and_without_the_f16_row(self):
        for version, rows in (('0.2.0', 5), ('0.2.1', 4)):          # header, rule, q8_0, app (+ f16)
            with self.subTest(version=version):
                text = ci.render_notes(self.template, version, 'abc', self.SIZES)
                body = text.split('## 下載哪一個')[1]
                block = body[body.index('| 檔案'):].split('\n\n')[0].splitlines()
                self.assertTrue(all(l.startswith('|') for l in block), block)
                self.assertEqual(len(block), rows)


if __name__ == '__main__':
    unittest.main()
