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
        for name in ('ggml-breeze-turbo-r32-q8_0.bin', 'ggml-breeze-turbo-r32-f16.bin', 'ggml-silero-v6.2.0.bin'):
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
        with open(os.path.join(out, 'models', 'ggml-breeze-turbo-r32.bin'), 'rb') as f:
            self.assertEqual(f.read(), b'ggml-breeze-turbo-r32-f16.bin', 'the chosen variant')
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

    def test_stage_installs_both_licences_and_the_notices(self):
        with tempfile.TemporaryDirectory() as t:
            write(os.path.join(t, 'app', 'WhisperWriter.exe'))
            write(os.path.join(t, 'wcpp', 'whisper-server.exe'))
            for name in ('ggml-breeze-turbo-r32-q8_0.bin', 'ggml-silero-v6.2.0.bin'):
                write(os.path.join(t, 'models', name))
            write(os.path.join(t, 'NOTICES.txt'), b'third party')
            out = os.path.join(t, 'stage')
            self.run_ci('stage', '--app', os.path.join(t, 'app'), '--whispercpp', os.path.join(t, 'wcpp'),
                        '--models', os.path.join(t, 'models'), '--variant', 'q8_0', '--out', out,
                        '--notices', os.path.join(t, 'NOTICES.txt'))
            ldir = os.path.join(out, 'licenses')
            self.assertEqual(sorted(os.listdir(ldir)), [
                'THIRD_PARTY_NOTICES.txt', 'WhisperWriter-LICENSE-APACHE.txt',
                'WhisperWriter-LICENSE.txt'])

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
        for name in ("'ui.app_window'", "'ui.window_base'", "'app_info'", "'diagnostics'"):
            self.assertTrue(name in spec, f'{name} missing from the spec')
        for gone in ("'ui.main_window'", "'ui.base_window'"):
            self.assertFalse(gone in spec, f'{gone} is still in the spec')

    def test_spec_imports_the_rc5_status_modules(self):
        # rc.5 items 16 and 21: the vertical tabs, the table, the status page, the resource
        # measurements and psutil (imported inside functions, so import discovery may miss it)
        with open(os.path.join(REPO, 'packaging', 'windows', 'whisperwriter.spec'), encoding='utf-8') as f:
            spec = f.read()
        for name in ("'ui.status_page'", "'resources'", "'psutil'", "'semantic_qt.vertical_tabs'",
                     "'semantic_qt.table'"):
            self.assertTrue(name in spec, f'{name} missing from the spec')

    def test_psutil_is_locked_with_hashes_for_the_msi(self):
        with open(os.path.join(REPO, 'packaging', 'windows', 'requirements.txt'), encoding='utf-8') as f:
            lock = f.read()
        import re
        block = re.search(r'^psutil==[\d.]+ \\\n((?:    --hash=sha256:[0-9a-f]{64} \\\n)+    --hash=sha256:[0-9a-f]{64}\n)',
                          lock, re.M)
        self.assertIsNotNone(block, 'psutil is not locked with hashes')
        with open(os.path.join(REPO, 'packaging', 'windows', 'requirements.in'), encoding='utf-8') as f:
            self.assertIn('psutil==', f.read())

    def test_spec_bundles_the_translations(self):
        # rc.4 wave F: our .qm files and Qt's own qtbase_zh_TW.qm (standard texts of Qt's
        # widgets) go to <bundle>/translations, where src/i18n.py looks
        with open(os.path.join(REPO, 'packaging', 'windows', 'whisperwriter.spec'), encoding='utf-8') as f:
            spec = f.read()
        self.assertIn("'whisperwriter_*.qm'", spec)
        self.assertIn("'qtbase_zh_TW.qm'", spec)
        self.assertIn("'i18n'", spec)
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
        self.assertEqual(wf.count('--notices build/cfg/THIRD_PARTY_NOTICES.txt'), 2)  # q8_0 and f16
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
            text = ci.render_notes(f.read(), '0.1.0', 'abc', {'q8_0': '1', 'app': '2'})
        self.assertNotIn('@', text, 'every @PLACEHOLDER@ is filled')
        self.assertIn('WhisperWriter-zhTW-0.1.0-q8_0.msi', text)
        self.assertIn('WhisperWriter-zhTW-0.1.0-app.msi', text)   # rc.5 item 22: the f16 MSI is gone
        self.assertNotIn('-f16.msi', text.split('## 下載哪一個')[1].split('## 系統需求')[0].replace(
            '舊版程式找不到 f16 的 MSI', ''))


class PydanticInTheFrozenApp(unittest.TestCase):
    """J1 (docs/config-pydantic-test-list.md): the frozen app must carry pydantic-core, the
    compiled half of the config models. The selftest reports what it imported; CI fails a
    report that lacks it."""

    def good_report(self, tmp):
        log = os.path.join(tmp, 'whisper-server.log')
        with open(log, 'w', encoding='utf-8') as f:
            f.write('server | ready\napp    | started\n')
        return {'status': 0, 'backend': 'whispercpp', 'use_api': False, 'post_chars': 5,
                'frozen': True, 'server_in_job': True, 'server_in_job_checked': True,
                'server_log': log, 'vendor': 'cpu', 'update_token': 'absent',
                'load_s': 1.0, 'transcribe_s': 2.0,
                'pydantic': '2.14.4', 'pydantic_core': '2.50.5'}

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
        import selftest
        self.assertEqual(selftest.dependency_versions(),
                         {'pydantic': pydantic.VERSION, 'pydantic_core': pydantic_core.__version__})

    def test_the_spec_collects_pydantic_core_and_the_models(self):
        with open(os.path.join(REPO, 'packaging', 'windows', 'whisperwriter.spec'),
                  encoding='utf-8') as f:
            spec = f.read()
        self.assertIn("'config_models'", spec)
        self.assertIn("collect_all('pydantic_core')", spec)


if __name__ == '__main__':
    unittest.main()
