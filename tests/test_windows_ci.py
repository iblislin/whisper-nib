# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The platform-neutral steps of packaging/windows/ci.py (checksums, staging, notes, size).

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_windows_ci

The Windows-only steps (whisper-server, --selftest, msiexec) run in the workflow itself.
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
import subprocess
import sys
import tempfile
import threading
import types
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))
sys.path.insert(0, os.path.join(REPO, 'tools'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
sys.dont_write_bytecode = True

import ci  # noqa: E402
import windows_workflow  # noqa: E402
import fake_wcpp_fork  # noqa: E402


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
        write(os.path.join(t, 'app', 'WhisperNib.exe'))
        write(os.path.join(t, 'app', '_internal', 'default-config.yaml'))
        write(os.path.join(t, 'wcpp', 'whisper-server.exe'))
        fake_wcpp_fork.write_marker(os.path.join(t, 'wcpp'))
        write(os.path.join(t, 'wcpp', 'ggml-vulkan.dll'))
        write(os.path.join(t, 'wcpp', 'LICENSE'), b'MIT')
        write(os.path.join(t, 'wcpp', 'samples', 'jfk.wav'))
        for name in ('ggml-whisper-turbo-zhtw-r7.1-q8_0.bin', 'ggml-whisper-turbo-zhtw-r7.1-f16.bin',
                     'ggml-silero-v6.2.0.bin'):
            write(os.path.join(t, 'models', name), name.encode())
        write(os.path.join(t, 'models', 'adapter', ci.bundled_adapter_name()), b'adapter')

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
            self.assertEqual(f.read(), b'ggml-whisper-turbo-zhtw-r7.1-f16.bin', 'the chosen variant')
        with open(os.path.join(out, 'models', 'variant.txt'), encoding='utf-8') as f:
            self.assertEqual(f.read().strip(), 'f16')
        self.assertTrue(os.path.isfile(os.path.join(out, 'licenses', 'whisper.cpp-LICENSE.txt')))
        self.assertTrue(os.path.isfile(os.path.join(out, 'licenses', 'WhisperNib-LICENSE.txt')))
        self.assertFalse(os.path.exists(os.path.join(out, 'whisper.cpp', 'samples')), 'test audio not shipped')

    def test_the_cpu_variants_of_the_0_2_3_msi_less_the_two_dropped(self):
        # #15: the ggml-cpu-*.dll 0.2.3 shipped, from its file list
        shipped = sorted(p.split('/', 1)[1] for p in msi_023_files()
                         if p.startswith('whisper.cpp/ggml-cpu-'))
        self.assertEqual(len(shipped), 9)            # control: the fixture was read
        for name in shipped:
            write(os.path.join(self.tmp.name, 'wcpp', name))
        out = self.stage('app')
        staged = sorted(n for n in os.listdir(os.path.join(out, 'whisper.cpp'))
                        if n.startswith('ggml-cpu-'))
        self.assertEqual(staged, sorted(set(shipped) - {'ggml-cpu-cannonlake.dll',
                                                        'ggml-cpu-cascadelake.dll'}))
        # the baseline every x86-64 CPU can load, and what the GTX 1650 test PC loads today
        for kept in ('ggml-cpu-x64.dll', 'ggml-cpu-sse42.dll', 'ggml-cpu-sandybridge.dll',
                     'ggml-cpu-haswell.dll', 'ggml-cpu-skylakex.dll', 'ggml-cpu-icelake.dll',
                     'ggml-cpu-alderlake.dll'):
            self.assertIn(kept, staged)
        self.assertTrue(os.path.isfile(os.path.join(out, 'whisper.cpp', 'ggml-vulkan.dll')))

    def test_cpu_variants_without_the_baseline_fail_the_stage(self):
        write(os.path.join(self.tmp.name, 'wcpp', 'ggml-cpu-haswell.dll'))
        with self.assertRaises(SystemExit):
            self.stage('app')

    def test_restaging_replaces_the_previous_variant(self):
        self.stage('f16')
        out = self.stage('q8_0')
        with open(os.path.join(out, 'models', 'variant.txt'), encoding='utf-8') as f:
            self.assertEqual(f.read().strip(), 'q8_0')

    # --- #168: the whisper.cpp folder is the fork's build ----------------------------------------

    def wcpp(self, *parts):
        return os.path.join(self.tmp.name, 'wcpp', *parts)

    def stage_fails(self, **env):
        with mock.patch.dict(os.environ, env), self.assertRaises(SystemExit):
            self.stage('app')
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, 'stage')), 'nothing staged')

    def test_the_fixture_marker_is_a_build_of_the_patches_in_the_checkout(self):
        names = fake_wcpp_fork.patch_names()
        self.assertGreaterEqual(len(names), 13)                  # control: the patch folder was read
        self.assertEqual(ci.fork_patch_names(), names)
        with mock.patch.dict(os.environ, {'WHISPER_CPP_PATCHED_TREE': fake_wcpp_fork.pinned_tree()}):
            self.assertEqual(ci.check_fork_build(self.wcpp()), fake_wcpp_fork.pinned_tree())

    def test_a_folder_of_the_stock_server_is_not_staged(self):
        os.remove(self.wcpp(fake_wcpp_fork.MARKER))
        self.stage_fails()

    def test_a_build_of_an_older_patch_series_is_not_staged(self):
        names = fake_wcpp_fork.patch_names()
        fake_wcpp_fork.write_marker(self.wcpp(), patches=names[:-1])
        self.stage_fails()
        fake_wcpp_fork.write_marker(self.wcpp(), patches=names + ['9999-one-more.patch'])
        self.stage_fails()

    def test_the_patches_in_another_order_are_not_staged(self):
        fake_wcpp_fork.write_marker(self.wcpp(), patches=list(reversed(fake_wcpp_fork.patch_names())))
        self.stage_fails()

    def test_a_tree_other_than_the_pinned_one_is_not_staged(self):
        # the marker says one tree, the workflow's WHISPER_CPP_PATCHED_TREE another
        self.stage_fails(WHISPER_CPP_PATCHED_TREE='0' * 40)
        fake_wcpp_fork.write_marker(self.wcpp(), tree='not-a-tree')
        self.stage_fails()

    def test_the_server_ships_and_the_test_programs_and_the_marker_do_not(self):
        for name in ('whisper-stream-encode.exe', 'whisper-stream-decode.exe'):
            write(self.wcpp(name))
            write(self.wcpp('test-programs', name))
        write(self.wcpp('test-programs', 'ggml-vulkan.dll'))
        out = self.stage('app')
        shipped = sorted(os.listdir(os.path.join(out, 'whisper.cpp')))
        self.assertEqual(shipped, ['ggml-vulkan.dll', 'whisper-server.exe'])


MSI_023_FILES = os.path.join(REPO, 'tests', 'fixtures', 'msi-0.2.3-app-files.tsv')


def msi_023_files():
    """{path below the install folder: size} of the 0.2.3 app MSI (#15)."""
    files = {}
    with open(MSI_023_FILES, encoding='utf-8') as f:
        for line in f:
            if line.startswith('#') or not line.strip():
                continue
            size, path = line.rstrip('\n').split('\t')
            files[path] = int(size)
    return files


def bundle_entries(files):
    """{PyInstaller destination (below _internal/): size}, as whisperwriter.spec filters them."""
    return {p[len('_internal/'):]: s for p, s in files.items() if p.startswith('_internal/')}


class BundlePrune(unittest.TestCase):
    """#15: the files whisperwriter.spec drops from the PyInstaller bundle (bundle_prune.keep)."""

    def setUp(self):
        import bundle_prune
        self.keep = bundle_prune.keep
        self.entries = bundle_entries(msi_023_files())
        # control: the fixture was read, and holds files we know are in every build
        self.assertGreater(len(self.entries), 400)
        for known in ('python312.dll', 'PySide6/Qt6Core.dll', '_ssl.pyd'):
            self.assertIn(known, self.entries)

    def dropped(self):
        return sorted(p for p in self.entries if not self.keep(p))

    def test_the_unused_qt_files_are_dropped(self):
        for dest in ('opengl32sw.dll', 'PySide6\\opengl32sw.dll', 'PySide6/Qt6Quick.dll',
                     'PySide6/Qt6Pdf.dll', 'PySide6/plugins/generic/qtuiotouchplugin.dll',
                     'PySide6/plugins/networkinformation/qnetworklistmanager.dll',
                     'PySide6/plugins/platforminputcontexts/qtvirtualkeyboardplugin.dll'):
            self.assertFalse(self.keep(dest), dest)

    def test_what_the_app_loads_is_kept(self):
        for dest in ('python312.dll', 'PySide6/Qt6Core.dll', 'PySide6/Qt6Gui.dll',
                     'PySide6/Qt6Widgets.dll', 'PySide6/Qt6Network.dll', 'PySide6/QtNetwork.pyd',
                     'PySide6/Qt6Svg.dll', 'PySide6/plugins/platforms/qwindows.dll',
                     'PySide6/plugins/imageformats/qsvg.dll', 'PySide6/plugins/iconengines/qsvgicon.dll',
                     'PySide6/plugins/styles/qmodernwindowsstyle.dll'):
            self.assertTrue(self.keep(dest), dest)

    def test_qts_openssl_and_tls_plugins_are_dropped_pythons_are_kept(self):
        for dest in ('libssl-3-x64.dll', 'libcrypto-3-x64.dll', 'LIBCRYPTO-3-X64.DLL',
                     'PySide6\\plugins\\tls\\qopensslbackend.dll',
                     'PySide6/plugins/tls/qschannelbackend.dll',
                     'PySide6/plugins/tls/qcertonlybackend.dll'):
            self.assertFalse(self.keep(dest), dest)
        # Python's OpenSSL: _ssl.pyd and _hashlib.pyd import these (HTTPS of the updater and
        # the model download, sha256 of downloads)
        for dest in ('libssl-3.dll', 'libcrypto-3.dll', '_ssl.pyd', '_hashlib.pyd'):
            self.assertTrue(self.keep(dest), dest)

    def test_the_opencc_build_and_cli_files_are_dropped_the_converter_is_kept(self):
        for dest in ('opencc/clib/lib/opencc.lib', 'opencc\\clib\\lib\\marisa.lib',
                     'opencc/clib/bin/opencc.exe', 'opencc/clib/include/opencc/opencc.h',
                     'opencc/clib/lib/cmake/opencc/OpenCCConfig.cmake'):
            self.assertFalse(self.keep(dest), dest)
        kept = [p for p in self.entries if p.startswith('opencc') and self.keep(p)]
        # the extension module, its C++ runtime and every dictionary and config stay
        for dest in ('opencc/__init__.py', 'opencc/clib/opencc_clib.cp312-win_amd64.pyd',
                     'opencc/clib/share/opencc/s2twp.json',
                     'opencc/clib/share/opencc/TWPhrases.ocd2'):
            self.assertTrue(self.keep(dest), dest)
        self.assertTrue(any(p.startswith('opencc.libs/msvcp140') for p in kept), kept)
        shared = [p for p in self.entries if p.startswith('opencc/clib/share/')]
        self.assertGreater(len(shared), 30)
        self.assertTrue(all(self.keep(p) for p in shared))

    def test_against_the_0_2_3_bundle(self):
        # what the rules take out of the 0.2.3 bundle, file by file
        opencc_build = sorted(p for p in self.entries
                              if re.match(r'opencc/clib/(bin|include|lib)/', p))
        self.assertEqual(len(opencc_build), 34)
        self.assertEqual(self.dropped(), sorted([
            'libcrypto-3-x64.dll', 'libssl-3-x64.dll',
            'PySide6/plugins/tls/qcertonlybackend.dll',
            'PySide6/plugins/tls/qopensslbackend.dll',
            'PySide6/plugins/tls/qschannelbackend.dll',
            *opencc_build,
        ]))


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
            write(os.path.join(t, 'app', 'WhisperNib.exe'))
            write(os.path.join(t, 'wcpp', 'whisper-server.exe'))
            fake_wcpp_fork.write_marker(os.path.join(t, 'wcpp'))
            for name in ('ggml-whisper-turbo-zhtw-r7.1-q8_0.bin', 'ggml-silero-v6.2.0.bin',
                         os.path.join('adapter', ci.bundled_adapter_name())):
                write(os.path.join(t, 'models', name))
            write(os.path.join(t, 'NOTICES.txt'), b'third party')
            out = os.path.join(t, 'stage')
            self.run_ci('stage', '--app', os.path.join(t, 'app'), '--whispercpp', os.path.join(t, 'wcpp'),
                        '--models', os.path.join(t, 'models'), '--variant', 'q8_0', '--out', out,
                        '--notices', os.path.join(t, 'NOTICES.txt'))
            ldir = os.path.join(out, 'licenses')
            self.assertEqual(sorted(os.listdir(ldir)), [
                'GPL-3.0.txt', 'THIRD_PARTY_NOTICES.txt', 'WhisperNib-LICENSE.txt',
                'WhisperNib-NOTICE.txt'])
            # the program's own licence is the repository's LICENSE: Apache-2.0, not the GPL text
            with open(os.path.join(ldir, 'WhisperNib-LICENSE.txt'), encoding='utf-8') as f:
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
            # #14: without the FFmpeg build the notices would lack its LGPL text: refused
            with self.assertRaises(SystemExit):
                self.run_ci('notices', '--requirements', lock, '--whispercpp-licence', wlic,
                            '--whispercpp-version', 'v1.9.6', '--out', out)
            self.assertFalse(os.path.exists(out))
            ff = os.path.join(t, 'ffmpeg-out')
            write(os.path.join(ff, 'COPYING.LGPLv2.1'), b'GNU LESSER GENERAL PUBLIC LICENSE text')
            write(os.path.join(ff, 'CONFIGURE.txt'), b'--disable-gpl --disable-nonfree\n')
            write(os.path.join(ff, 'SOURCE.txt'), b'FFmpeg 9.1\nsource: https://ffmpeg.org/releases/'
                  b'ffmpeg-9.1.tar.xz\nsha256: ' + b'0' * 64 + b'\n')
            self.run_ci('notices', '--requirements', lock, '--whispercpp-licence', wlic,
                        '--whispercpp-version', 'v1.9.6', '--ffmpeg-dir', ff, '--out', out)
            with open(out, encoding='utf-8') as f:
                text = f.read()
        for n, v in versions.items():
            self.assertIn(f'{n} {v}', text)
        self.assertIn('MIT License whisper.cpp text', text)
        self.assertIn('Phosphor Icons', text)
        self.assertIn('GNU LESSER GENERAL PUBLIC LICENSE text', text)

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
        for name in ("'whisperwriter.ui.status_page'", "'whisperwriter.resources'", "'psutil'", "'whisperwriter.ui.widgets.vertical_tabs'",
                     "'whisperwriter.ui.widgets.table'"):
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
    """A release page keeps the intro, the general sections and only its own version section
    (`## X.Y.Z 更新內容`); a 0.0.<run> CI build keeps no version section at all."""

    CHANGELOG = ('完整的歷史更新內容見 [CHANGELOG]'
                 '(https://github.com/iblislin/whisper-nib/blob/main/CHANGELOG.md)。')
    SIZES = {'q8_0': '1 GiB', 'app': '2 GiB', 'f16': '3 GiB', 'portable': '4 GiB', 'portable_q8_0': '5 GiB'}
    SYNTHETIC = ('intro v@VERSION@\n\n'
                 '## 0.2.3 更新內容\n\n- old change\n\n'
                 '## 0.2.4 更新內容：a subtitle\n\n- new change @COMMIT@\n\n'
                 '## 下載哪一個\n\n| 檔案 | 大小 |\n|---|---|\n| `x.msi` | @SIZE_q8_0@ |\n')

    @staticmethod
    def version_headings(text):
        """The X.Y.Z of every version section left in a rendered text."""
        return re.findall(r'^## (\d+\.\d+\.\d+) 更新內容', text, re.MULTILINE)

    @staticmethod
    def real_template():
        with open(os.path.join(REPO, 'packaging', 'windows', 'release-notes.md'), encoding='utf-8') as f:
            return f.read()

    def test_placeholders(self):
        template = '## 0.1.0 更新內容\n\nv@VERSION@ @COMMIT@ @SIZE_q8_0@\n\n## 下載哪一個\n\n@SIZE_q8_0@\n'
        text = ci.render_notes(template, '0.1.0', 'abc123', {'q8_0': '0.82 GiB'})
        self.assertIn('\nv0.1.0 abc123 0.82 GiB\n', text)
        self.assertIn('\n0.82 GiB\n', text)
        self.assertNotIn('@', text)

    def test_a_release_keeps_only_its_own_version_section(self):
        text = ci.render_notes(self.real_template(), '0.2.3', 'abc', self.SIZES)
        self.assertEqual(self.version_headings(text), ['0.2.3'])
        self.assertIn('新增免安裝的 zip 版', text)            # the 0.2.3 section itself
        self.assertIn('## 下載哪一個', text)                  # general sections stay
        self.assertIn('## 系統需求', text)
        self.assertEqual(text.rstrip('\n').splitlines()[-1], self.CHANGELOG)
        self.assertNotIn('@', text)

    def test_a_prerelease_keeps_the_section_of_its_base_version(self):
        text = ci.render_notes(self.SYNTHETIC, '0.2.4-rc.1', 'abc', self.SIZES)
        self.assertEqual(self.version_headings(text), ['0.2.4'])
        self.assertIn('- new change abc', text)
        self.assertNotIn('- old change', text)
        self.assertIn('intro v0.2.4-rc.1', text)
        self.assertEqual(text.rstrip('\n').splitlines()[-1], self.CHANGELOG)

    def test_a_release_without_a_section_is_refused(self):
        for version in ('0.2.5', '0.2.5-rc.1'):
            with self.subTest(version=version):
                out = io.StringIO()
                with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
                    ci.render_notes(self.SYNTHETIC, version, 'abc', self.SIZES)
                self.assertIn('FAIL', out.getvalue())
                self.assertIn('0.2.5', out.getvalue())

    def test_a_ci_build_keeps_no_version_section_and_is_not_refused(self):
        text = ci.render_notes(self.real_template(), '0.0.123', 'abc', self.SIZES)
        self.assertEqual(self.version_headings(text), [])
        self.assertIn('## 下載哪一個', text)
        self.assertEqual(text.rstrip('\n').splitlines()[-1], self.CHANGELOG)

    @staticmethod
    def points_at_another_version(line):
        """A 見上方／見下方 followed on the same line by a version number: it sends the reader to
        a version section that a release page may no longer carry."""
        return re.search(r'見[上下]方[^\n]*?\d+\.\d+\.\d+', line) is not None

    def test_no_rendered_page_points_at_a_version_section(self):
        template = self.real_template()
        versions = re.findall(r'^## (\d+\.\d+\.\d+) 更新內容', template, re.MULTILINE) + ['0.0.123', '0.2.3-rc.1']
        self.assertGreater(len(versions), 5)                  # control: the real version sections
        # control: the detector flags the old wording and not a pointer to a general section
        self.assertTrue(self.points_at_another_version('（見上方 0.2.2。）'))
        self.assertFalse(self.points_at_another_version('（見下方〈下載哪一個〉）'))
        for version in versions:
            with self.subTest(version=version):
                text = ci.render_notes(template, version, 'abc', self.SIZES)
                for line in text.splitlines():
                    self.assertFalse(self.points_at_another_version(line), line[:120])

    def test_template_has_no_unknown_placeholders(self):
        with open(os.path.join(REPO, 'packaging', 'windows', 'release-notes.md'), encoding='utf-8') as f:
            template = f.read()
        zips = {'portable': '4', 'portable_q8_0': '5'}
        for version, sizes in (('0.1.4', {'q8_0': '1', 'app': '2', 'f16': '3', **zips}),   # below 0.2.1: f16 too
                               ('0.2.1', {'q8_0': '1', 'app': '2', **zips})):
            with self.subTest(version=version):
                text = ci.render_notes(template, version, 'abc', sizes)
                self.assertNotIn('@', text, 'every @PLACEHOLDER@ is filled')
                # the names the release really uploads (ci.release_assets), not the pre-rename ones
                self.assertIn(f'| `WhisperNib-{version}-q8_0.msi` |', text)
                self.assertIn(f'| `WhisperNib-{version}-app.msi` |', text)
                # ... and the app MSI under the old name, which the installed updaters need (Q6)
                self.assertIn(f'| `WhisperWriter-zhTW-{version}-app.msi` |', text)
                self.assertNotIn(f'WhisperWriter-zhTW-{version}-q8_0.msi', text,
                                 'no such file exists since the rename')
                self.assertEqual(('f16' in sizes), (f'WhisperWriter-zhTW-{version}-f16.msi' in text),
                                 'the f16 row is the one below 0.2.1 and keeps its old name')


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
                'token_probe': 'Claude Code, glab snippet, MCP', 'token_probe_count': 11,
                'keyring_backend': 'WinVaultKeyring', 'keyring_roundtrip': True,
                'accessibility': {'starts': True, 'generated': []},                     # #85
                'packed_model_problems': [],                                            # #274
                'skill_files': ci.repo_skill_files(), 'skill_export_ok': True,
                'skill_export_error': None, 'skill_export_entries': ci.repo_skill_files(),
                'skill_export_cr': 0, 'skill_export_stamped': True, 'library_held': False,
                # #68: the personal model training skill
                'training_skill_files': ci.repo_skill_files(ci.TRAINING_SKILL),
                'training_skill_export_ok': True, 'training_skill_export_error': None,
                'training_skill_export_entries': ci.repo_skill_files(ci.TRAINING_SKILL),
                'training_skill_export_cr': 0, 'training_skill_export_stamped': True,
                'fomantic_qt': {'fonts': 3, 'checkbox_font': True, 'divider_image': True,
                                'icons': 37, 'noto_flags': 10}}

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


class PackedModelsInTheFrozenApp(unittest.TestCase):
    """#274: a bundle without compression.zstd, _zstd or numpy fails, in the selftest and in CI."""

    def setUp(self):
        sys.path.insert(0, os.path.join(REPO, 'src'))
        self.addCleanup(sys.path.remove, os.path.join(REPO, 'src'))
        from whisperwriter import selftest
        self.selftest = selftest

    def report(self):
        report, out = {}, io.StringIO()
        with contextlib.redirect_stdout(out):
            self.selftest.add_packed_model(report)
        return report['packed_model_problems'], out.getvalue()

    def exit_status(self, problems):
        """Of a selftest whose run found `problems`."""
        found = {'post_chars': 5, 'packed_model_problems': problems}
        with mock.patch.object(self.selftest, 'run', lambda args: (None, found)):
            return self.selftest.main(['--selftest', 'x.wav']), found.get('error', '')

    def test_it_works_here_and_says_what_is_missing(self):
        self.assertEqual(self.report(), ([], 'selftest: packed models: ok\n'))
        self.assertEqual(self.exit_status([]), (0, ''))
        for name in ('compression.zstd', 'numpy'):
            with mock.patch.dict(sys.modules, {name: None}):
                problems, line = self.report()
            self.assertEqual(len(problems), 1)
            self.assertIn('packed models cannot be read: ', line)
            self.assertIn(name.split('.')[-1], line)
            status, error = self.exit_status(problems)
            self.assertEqual(status, 2)
            self.assertIn(problems[0], error)

    def test_data_that_comes_back_changed_is_a_problem(self):
        from whisperwriter import packed_model
        with mock.patch.object(packed_model.Reader, 'feed', lambda reader, data: [b'other']), \
                mock.patch.object(packed_model.Reader, 'finish', lambda reader: None):
            self.assertIn('came back as 5', self.report()[0][0])

    def test_ci_fails_a_report_with_a_problem_or_without_the_field(self):
        for found in ({'packed_model_problems': ['x']}, {'packed_model_problems': None}, {}):
            with self.subTest(found), self.assertRaises(SystemExit), \
                    contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
                ci.check_packed_model(found)
        with contextlib.redirect_stdout(io.StringIO()):
            ci.check_packed_model({'packed_model_problems': []})                 # control

    def test_the_pruning_keeps_zstd(self):
        import bundle_prune
        self.assertTrue(bundle_prune.keep('_zstd.pyd'))


class FomanticQtInTheFrozenApp(unittest.TestCase):
    """#16 Task A1: fomantic-qt reads its fonts, icons and flags from files next to its modules,
    so the frozen app must carry them. The selftest counts the files it finds where the package
    lives (inside the MSI that is _internal/fomantic_qt); CI fails a report that lacks any."""

    def good_report(self, tmp):
        return PydanticInTheFrozenApp('good_report').good_report(tmp)

    def check(self, rep):
        with contextlib.redirect_stdout(io.StringIO()):
            ci.check_selftest_report(rep)

    def test_the_selftest_counts_what_the_installed_package_has(self):
        sys.path.insert(0, os.path.join(REPO, 'src'))
        from whisperwriter import selftest
        report = {}
        with contextlib.redirect_stdout(io.StringIO()):
            selftest.add_fomantic(report)
        found = report['fomantic_qt']
        self.assertGreaterEqual(found['fonts'], 3)              # Regular, Bold, Italic
        self.assertTrue(found['checkbox_font'])
        self.assertTrue(found['divider_image'])
        self.assertGreater(found['icons'], 0)
        self.assertGreater(found['noto_flags'], 0)

    def test_a_report_with_every_file_passes_and_each_missing_kind_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.check(self.good_report(tmp))                    # control: the full report passes
            for spoil in ({'fonts': 0}, {'fonts': 2}, {'checkbox_font': False},
                          {'divider_image': False}, {'icons': 0}, {'noto_flags': 0}):
                rep = self.good_report(tmp)
                rep['fomantic_qt'] = dict(rep['fomantic_qt'], **spoil)
                with self.assertRaises(SystemExit, msg=str(spoil)):
                    self.check(rep)

    def test_a_report_that_could_not_import_the_package_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            for bad in (None, {'error': 'No module named fomantic_qt'}):
                rep = self.good_report(tmp)
                if bad is None:
                    del rep['fomantic_qt']
                else:
                    rep['fomantic_qt'] = bad
                with self.assertRaises(SystemExit, msg=str(bad)):
                    self.check(rep)

    def test_the_no_model_report_is_checked_too(self):
        sys.path.insert(0, os.path.join(REPO, 'tests'))
        from test_ci_app_only import no_model_report
        with contextlib.redirect_stdout(io.StringIO()):
            ci.check_no_model_report(no_model_report())          # control
            with self.assertRaises(SystemExit):
                ci.check_no_model_report(no_model_report(fomantic_qt={'fonts': 0}))


class ServerSkillInTheFrozenApp(unittest.TestCase):
    """#67: Settings > API saves the server setup skill from files the MSI ships
    (`<bundle>/server/skill/whisper-server-setup`). The selftest counts what the frozen app
    finds; CI fails a report whose count is not the repository's, so a spec that forgot the
    folder (or one file of it) fails the build instead of shipping a button that saves a
    partial zip."""

    def good_report(self, tmp):
        return PydanticInTheFrozenApp('good_report').good_report(tmp)

    def check(self, rep):
        with contextlib.redirect_stdout(io.StringIO()):
            ci.check_selftest_report(rep)

    def test_control_the_repository_has_the_skill_and_the_fixture_counts_it(self):
        expected = ci.repo_skill_files()
        self.assertGreater(expected, 3)                          # SKILL.md, 3 scripts, 3 assets
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self.good_report(tmp)['skill_files'], expected)
            self.check(self.good_report(tmp))                    # the full report passes

    def test_the_count_is_the_one_the_app_makes_of_the_same_folder(self):
        sys.path.insert(0, os.path.join(REPO, 'src'))
        from whisperwriter import skill_export
        self.assertEqual(ci.repo_skill_files(), len(skill_export.skill_files()))

    def test_a_count_that_differs_from_the_repositorys_fails(self):
        expected = ci.repo_skill_files()
        with tempfile.TemporaryDirectory() as tmp:
            for wrong in (0, 1, expected - 1, expected + 1, None, '7'):
                rep = self.good_report(tmp)
                rep['skill_files'] = wrong
                with self.assertRaises(SystemExit, msg=repr(wrong)):
                    self.check(rep)
            rep = self.good_report(tmp)
            del rep['skill_files']
            with self.assertRaises(SystemExit):
                self.check(rep)

    def test_a_failed_export_fails_the_build_and_says_why(self):
        """#126: the frozen app writes the zip with a release version; an exception there
        (the SKILL.md of a CRLF bundle was one) is a build failure, not a button that fails
        for the user."""
        with tempfile.TemporaryDirectory() as tmp:
            rep = self.good_report(tmp)
            rep.update(skill_export_ok=False,
                       skill_export_error='ValueError: SKILL.md has no front matter')
            out = io.StringIO()
            with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
                ci.check_selftest_report(rep)
            self.assertIn('no front matter', out.getvalue())

    def test_a_cr_in_an_exported_entry_fails_the_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            for bad in (1, 4, None, '0', True):
                rep = self.good_report(tmp)
                rep['skill_export_cr'] = bad
                with self.subTest(cr=bad), self.assertRaises(SystemExit):
                    self.check(rep)

    def test_a_report_that_says_nothing_about_the_export_fails(self):
        # an old selftest, or one that never ran the export, must not pass for a good one
        with tempfile.TemporaryDirectory() as tmp:
            for key in ('skill_export_ok', 'skill_export_cr', 'skill_export_entries',
                        'skill_export_stamped'):
                rep = self.good_report(tmp)
                del rep[key]
                with self.subTest(missing=key), self.assertRaises(SystemExit):
                    self.check(rep)

    def test_an_export_with_fewer_entries_or_without_the_stamp_fails(self):
        expected = ci.repo_skill_files()
        with tempfile.TemporaryDirectory() as tmp:
            for key, bad in (('skill_export_entries', expected - 1), ('skill_export_entries', 0),
                             ('skill_export_stamped', False), ('skill_export_stamped', None)):
                rep = self.good_report(tmp)
                rep[key] = bad
                with self.subTest(key=key, bad=bad), self.assertRaises(SystemExit):
                    self.check(rep)

    def test_the_no_model_and_the_load_only_reports_are_checked_too(self):
        sys.path.insert(0, os.path.join(REPO, 'tests'))
        from test_ci_app_only import no_model_report
        with contextlib.redirect_stdout(io.StringIO()):
            ci.check_no_model_report(no_model_report())          # control
            with self.assertRaises(SystemExit):
                ci.check_no_model_report(no_model_report(skill_files=0))
            with self.assertRaises(SystemExit):
                ci.check_no_model_report(no_model_report(skill_export_cr=2))
            with self.assertRaises(SystemExit):
                ci.check_no_model_report(no_model_report(skill_export_ok=False))

    def test_the_spec_bundles_every_file_of_the_folder_where_the_app_looks(self):
        with open(os.path.join(REPO, 'packaging', 'windows', 'whisperwriter.spec'),
                  encoding='utf-8') as f:
            spec = f.read()
        start = spec.index('SKILL_FOLDERS = ')
        fragment = spec[start:spec.index("# OpenCC's dictionaries", start)]
        scope = {'os': os, 'ROOT': REPO, 'datas': []}
        exec(compile(fragment, 'whisperwriter.spec (skill datas)', 'exec'), scope)   # noqa: S102
        sys.path.insert(0, os.path.join(REPO, 'src'))
        from whisperwriter import skill_export
        # where the bundle puts each file is where skill_export.skill_dir() reads it, file for file:
        # the server setup skill and (#68) the personal model training skill
        placed = sorted(os.path.join(dest, os.path.basename(src)).replace(os.sep, '/')
                        for src, dest in scope['datas'])
        wanted = sorted('/'.join(skill.relative) + '/' + name
                        for skill in skill_export.SKILLS
                        for name in skill_export.skill_files(skill=skill))
        self.assertGreater(len(skill_export.skill_files()), 3)  # control: there are files to place
        self.assertGreater(len(skill_export.skill_files(skill=skill_export.TRAINING)), 3)
        self.assertEqual(placed, wanted)
        self.assertTrue(all(os.path.isfile(src) for src, _dest in scope['datas']))


class KeyringInTheFrozenApp(unittest.TestCase):
    """#48 P1: a freezer that leaves keyring's entry-point metadata out gives the app the `fail`
    backend and no error (credentials.py then keeps the key in a 0600 file). The selftest names the
    backend class and runs a round trip; CI compares both with smoke-expect.json and the failure
    names the expected and the actual backend."""

    def good_report(self, tmp):
        return PydanticInTheFrozenApp('good_report').good_report(tmp)

    def check(self, rep):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                ci.check_selftest_report(rep)
            except SystemExit:
                raise SystemExit(out.getvalue())
        return out.getvalue()

    def expected(self, **over):
        with open(os.path.join(REPO, 'packaging', 'windows', 'smoke-expect.json'),
                  encoding='utf-8') as f:
            expect = json.load(f)
        expect.update(over)
        return expect

    def test_the_expectation_is_the_windows_credential_manager_and_a_working_round_trip(self):
        expect = self.expected()
        self.assertEqual(expect['keyring_backend'], 'WinVaultKeyring')
        self.assertIs(expect['keyring_roundtrip'], True)

    def test_a_report_with_the_expected_backend_and_a_round_trip_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIn('keyring', self.check(self.good_report(tmp)))

    def test_the_fail_backend_fails_and_the_message_names_expected_and_actual(self):
        with tempfile.TemporaryDirectory() as tmp:
            rep = self.good_report(tmp)
            self.check(rep)                                     # control: the good report passes
            rep['keyring_backend'] = 'Keyring'                  # keyring.backends.fail.Keyring
            with self.assertRaises(SystemExit) as caught:
                self.check(rep)
            self.assertIn('WinVaultKeyring', str(caught.exception))
            self.assertIn("'Keyring'", str(caught.exception))

    def test_a_missing_backend_field_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            rep = self.good_report(tmp)
            del rep['keyring_backend']
            with self.assertRaises(SystemExit):
                self.check(rep)

    def test_a_round_trip_that_did_not_work_fails_when_one_is_expected(self):
        with tempfile.TemporaryDirectory() as tmp:
            for bad in (False, None):
                rep = self.good_report(tmp)
                rep['keyring_roundtrip'] = bad
                with self.assertRaises(SystemExit, msg=str(bad)):
                    self.check(rep)

    def test_a_null_round_trip_expectation_keeps_the_backend_assertion(self):
        # the escape hatch for a runner whose account has no usable Credential Manager
        # (smoke-expect.json: "keyring_roundtrip": null, with the reason); the backend stays asserted
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(
                ci, 'smoke_expect', lambda: self.expected(keyring_roundtrip=None)):
            rep = self.good_report(tmp)
            rep['keyring_roundtrip'] = False
            self.check(rep)                                     # not asserted any more
            rep['keyring_backend'] = 'Keyring'
            with self.assertRaises(SystemExit):
                self.check(rep)

    def test_the_no_model_report_is_checked_too(self):
        sys.path.insert(0, os.path.join(REPO, 'tests'))
        from test_ci_app_only import no_model_report
        with contextlib.redirect_stdout(io.StringIO()):
            ci.check_no_model_report(no_model_report())          # control
            with self.assertRaises(SystemExit):
                ci.check_no_model_report(no_model_report(keyring_backend='Keyring'))

    def test_the_spec_copies_keyrings_metadata_and_names_the_windows_backend(self):
        with open(os.path.join(REPO, 'packaging', 'windows', 'whisperwriter.spec'),
                  encoding='utf-8') as f:
            spec = f.read()
        self.assertIn("copy_metadata('keyring')", spec)
        self.assertIn("'keyring.backends.Windows'", spec)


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
        cls.steps = windows_workflow.steps(cls.doc)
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
                self.assertIn(s.get('if'), ("steps.f16.outputs.build == 'true'",
                                            "matrix.suite == 'chain' && needs.msi.outputs.f16 == 'true'"))
        self.assertEqual(self.doc['jobs']['msi']['outputs']['f16'], '${{ steps.f16.outputs.build }}')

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
        self.assertLess(self.index('Download and verify the f16 model'), self.index('Stage and build the f16 MSI'))
        self.assertLess(self.index('Stage and build the f16 MSI'), self.index('Install the f16 MSI over'))
        self.assertLess(self.index('Install the full MSI over the app-only one'), self.index('Install the f16 MSI over'))
        self.assertLess(self.index('Install the f16 MSI over'), self.index('Uninstall'))

    def test_uninstall_removes_the_product_that_is_installed(self):
        step = self.step('Uninstall')
        self.assertEqual(step['env']['F16'], '${{ needs.msi.outputs.f16 }}')
        self.assertIn("'f16' } else { 'q8_0' }", step['run'])
        # #44: the f16 MSI keeps its old asset name, the q8_0 one has the new name
        self.assertIn('$msi = if ($env:F16 -eq \'true\') { "out/WhisperWriter-zhTW-$env:VERSION-f16.msi" } '
                      'else { "out/WhisperNib-$env:VERSION-q8_0.msi" }', step['run'])
        self.assertIn('uninstall-test --msi $msi --keeps-model $variant', step['run'])

    def test_the_f16_asset_name_is_the_one_old_updaters_look_for(self):
        from whisperwriter import updater
        self.assertEqual(updater.msi_asset_name('$env:VERSION', 'f16'), 'WhisperWriter-zhTW-$env:VERSION-f16.msi')
        # the build, the digests, the install test, the uninstall and the publish step spell it;
        # nothing else does (#44: the f16 MSI exists only for rc.4-and-earlier updaters, so it
        # keeps the old name)
        self.assertEqual(self.text.count('WhisperWriter-zhTW-$env:VERSION-f16.msi'), 5)
        self.assertEqual(ci.release_assets('X', True)[3], 'out/WhisperWriter-zhTW-X-f16.msi')
        for version in ('0.2.0-rc.5', '0.2.0'):    # rc.4's updater: the same name + SHA256SUMS.txt
            self.assertEqual(updater.msi_asset_name(version, 'f16'), f'WhisperWriter-zhTW-{version}-f16.msi')

    def test_the_publish_step_covers_all_three_msis_and_sums_covers_every_asset(self):
        publish = self.step('Publish')
        self.assertEqual(self.doc['jobs']['release']['if'], "needs.msi.outputs.release == 'true'")
        run = publish['run']
        self.assertIn('$f16 = "out/WhisperWriter-zhTW-$env:VERSION-f16.msi"', run)
        self.assertEqual(publish['env']['F16'], '${{ needs.msi.outputs.f16 }}')
        # the list handed to sums and to the first upload is built once by ci.py, f16 only when
        # built (#44: ci.release_assets, RenameRelease below)
        self.assertIn('ci.py release-assets --version $env:VERSION --f16 $env:F16 --out out', run)
        self.assertIn('ci.py sums out/SHA256SUMS.txt @assets', run)
        self.assertIn('--clobber @msis', run)
        self.assertIn('out/WhisperWriter-zhTW-X-f16.msi', ci.release_assets('X', True))
        self.assertNotIn('out/WhisperWriter-zhTW-X-f16.msi', ci.release_assets('X', False))
        self.assertIn('--size q8_0=$q8 --size app=$app --size f16=$f16', run)
        uploads = re.findall(r'gh release upload \$env:TAG -R \$env:GITHUB_REPOSITORY --clobber ([^\n]+)', run)
        self.assertTrue(uploads[-1].endswith('out/SHA256SUMS.txt'), uploads)       # the sums go last

    def test_no_f16_input_or_hand_switch_is_left(self):
        self.assertNotIn('build_f16', self.text)
        self.assertNotIn('IN_F16', self.text)

    # -- the release notes follow the rule too ----------------------------------------------

    SIZES = {'q8_0': '0.83 GiB', 'app': '0.11 GiB', 'f16': '1.55 GiB',
             'portable': '0.08 GiB', 'portable_q8_0': '0.85 GiB'}

    def test_the_template_names_the_f16_msi_only_for_versions_that_have_one(self):
        for version in ('0.2.0-rc.5', '0.2.0'):
            with self.subTest(version=version):
                text = ci.render_notes(self.template, version, 'abc', self.SIZES)
                table = text.split('## 下載哪一個')[1].split('## 系統需求')[0]
                self.assertIn(f'WhisperWriter-zhTW-{version}-f16.msi', table)
                self.assertIn('1.55 GiB', table)
        text = ci.render_notes(self.template, '0.2.1', 'abc', {'q8_0': '1 GiB', 'app': '2 GiB',
                                                               'portable': '3 GiB', 'portable_q8_0': '4 GiB'})
        table = text.split('## 下載哪一個')[1].split('## 系統需求')[0]
        self.assertNotIn('-f16.msi', table)
        self.assertIn('| `WhisperNib-0.2.1-app.msi` |', table)
        self.assertIn('| `WhisperWriter-zhTW-0.2.1-app.msi` |', table, 'the copy the old updaters need')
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
        # header, rule, q8_0, app, the app MSI under its old name, the two portable zips (+ f16)
        for version, rows in (('0.2.0', 8), ('0.2.1', 7)):
            with self.subTest(version=version):
                text = ci.render_notes(self.template, version, 'abc', self.SIZES)
                body = text.split('## 下載哪一個')[1]
                block = body[body.index('| 檔案'):].split('\n\n')[0].splitlines()
                self.assertTrue(all(l.startswith('|') for l in block), block)
                self.assertEqual(len(block), rows)


def msi_condition(condition, properties):
    """Evaluate a Windows Installer condition of the only shape the .wxs uses for the rename
    shim: property names joined by OR (a property is true when set to a non-empty value).
    Anything else fails, so a condition rewritten into another shape cannot pass unnoticed."""
    tokens = condition.split()
    names = tokens[0::2]
    joiners = tokens[1::2]
    if not names or any(j != 'OR' for j in joiners) or len(tokens) % 2 == 0 \
            or not all(re.fullmatch(r'[A-Z][A-Z0-9_]*', n) for n in names):
        raise ValueError(f'not a plain OR of properties: {condition!r}')
    return any(bool(properties.get(n)) for n in names)


class RenameWix(unittest.TestCase):
    """#44 step 3 (docs/project-rename-design.md Q1, Q3, Q5): what the MSI is called, where it
    installs, and when it puts the rename shim at the old path."""

    @classmethod
    def setUpClass(cls):
        import xml.etree.ElementTree as ET
        cls.path = os.path.join(REPO, 'packaging', 'windows', 'WhisperWriter.wxs')
        with open(cls.path, encoding='utf-8') as f:
            cls.text = f.read()
        cls.root = ET.parse(cls.path).getroot()
        cls.components = {c.get('Id'): c for c in cls.root.iter() if c.tag.endswith('}Component')}

    def prop_search(self, prop):
        found = [p for p in self.root.iter() if p.tag.endswith('}Property') and p.get('Id') == prop]
        self.assertEqual(len(found), 1, prop)
        return list(found[0])

    # -- what never changes ----------------------------------------------------------------

    def test_the_upgrade_code_scope_language_and_schedule_never_change(self):
        package = self.root.find('{*}Package')
        self.assertEqual(package.get('UpgradeCode'), 'ac4a2375-0075-4f29-9fc8-4fe2bb8cbf66')
        self.assertEqual(ci.UPGRADE_CODE, '{AC4A2375-0075-4F29-9FC8-4FE2BB8CBF66}')
        self.assertEqual(package.get('Scope'), 'perUser')
        self.assertEqual(package.get('Language'), '1033')
        major = package.find('{*}MajorUpgrade')
        self.assertEqual(major.get('Schedule'), 'afterInstallInitialize',
                         'the older product is removed entirely before this one is installed, and '
                         'comes back when that fails: WiX\'s default leaves no version then')

    # -- the names (Q1, A2, A4, A5, A6, A7) ------------------------------------------------

    def test_the_product_is_named_whispernib(self):
        package = self.root.find('{*}Package')
        self.assertEqual(package.get('Name'), 'WhisperNib ($(var.Variant))')
        self.assertTrue(package.get('Name').startswith(ci.APP_DISPLAY_PREFIX))
        self.assertIn('WhisperNib', package.find('{*}MajorUpgrade').get('DowngradeErrorMessage'))
        self.assertEqual(package.find('{*}Feature').get('Title'), 'WhisperNib')
        self.assertTrue(package.find('{*}SummaryInformation').get('Description').startswith('WhisperNib '))
        for attr in (package.get('Name'), package.find('{*}SummaryInformation').get('Description')):
            self.assertNotIn('WhisperWriter', attr)
            self.assertTrue(attr.isascii())

    def test_the_install_folder_and_the_shortcut_target_are_the_new_names(self):
        install = next(d for d in self.root.iter() if d.get('Id') == 'INSTALLFOLDER')
        self.assertEqual(install.get('Name'), ci.INSTALL_DIR_NAME)
        legacy = next(d for d in self.root.iter() if d.get('Id') == 'LEGACYINSTALLFOLDER')
        self.assertEqual(legacy.get('Name'), ci.LEGACY_INSTALL_DIR_NAME)
        shortcut = self.components['StartMenuShortcut'].find('{*}Shortcut')
        self.assertEqual(shortcut.get('Name') + '.lnk', ci.SHORTCUT_NAME)
        self.assertEqual(shortcut.get('Target'), '[INSTALLFOLDER]' + ci.APP_EXE)

    def test_the_shortcut_component_is_new_and_keyed_under_the_new_name(self):
        c = self.components['StartMenuShortcut']
        self.assertNotEqual(c.get('Guid').lower(), 'd6fd36dc-ca4a-4abc-b8b1-52401c3e74a9')
        key = c.find('{*}RegistryValue')
        self.assertEqual((key.get('Root'), key.get('Key'), key.get('KeyPath')), ('HKCU', ci.APP_REG_KEY, 'yes'))
        self.assertNotEqual(key.get('Key'), ci.LEGACY_REG_KEY)

    def test_the_exe_the_spec_builds_is_the_one_the_msi_and_ci_name(self):
        sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))
        import exe_version
        self.assertEqual(exe_version.EXE_NAME, ci.APP_EXE)
        with open(os.path.join(REPO, 'packaging', 'windows', 'whisperwriter.spec'), encoding='utf-8') as f:
            spec = f.read()
        self.assertEqual(spec.count('name=APP_NAME'), 2)                 # EXE and COLLECT
        self.assertIn('APP_NAME = exe_version.PRODUCT', spec)
        self.assertIn('version=_version_file', spec)

    # -- the shim (Q3) --------------------------------------------------------------------

    def test_the_shim_is_installed_only_when_an_older_install_is_detected(self):
        shim = self.components['LegacyPathShim']
        cond = shim.get('Condition')
        self.assertFalse(msi_condition(cond, {}), 'a fresh install gets no shim')
        for prop in ('OLDNAMEPRODUCT', 'OLDINSTALLDIR', 'SHIMMARKER'):
            with self.subTest(detected=prop):
                self.assertTrue(msi_condition(cond, {prop: 'x'}))
                self.assertEqual(ci.shim_expected(prop == 'OLDNAMEPRODUCT', prop == 'OLDINSTALLDIR',
                                                  prop == 'SHIMMARKER'), True)
        self.assertTrue(msi_condition(cond, {'OLDNAMEPRODUCT': '{X}', 'OLDINSTALLDIR': 'C:\\', 'SHIMMARKER': '#1'}))
        self.assertFalse(ci.shim_expected(None, None, None))
        self.assertFalse(msi_condition(cond, {'WIX_UPGRADE_DETECTED': '{X}'}),
                         'an upgrade from an earlier WhisperNib alone (fresh, no shim) adds no shim')
        with self.assertRaises(ValueError):
            msi_condition('A AND B', {})                                 # the evaluator's own control

    def test_old_name_product_is_a_detect_only_row_below_the_first_whispernib_version(self):
        self.assertIn(f'<?define FirstNibVersion = "{ci.FIRST_NIB_VERSION}" ?>', self.text)
        upgrade = self.root.find('{*}Package/{*}Upgrade')
        self.assertEqual(upgrade.get('Id'), self.root.find('{*}Package').get('UpgradeCode'))
        row = upgrade.find('{*}UpgradeVersion')
        self.assertEqual(row.get('Property'), 'OLDNAMEPRODUCT')
        self.assertEqual(row.get('OnlyDetect'), 'yes', 'MajorUpgrade alone removes products')
        self.assertEqual(row.get('Maximum'), '$(var.FirstNibVersion)')
        self.assertEqual(row.get('IncludeMaximum'), 'no')
        from whisperwriter import updater
        key = lambda v: updater.version_key(updater.parse_version(v))   # noqa: E731
        self.assertLess(key('0.2.0'), key(ci.FIRST_NIB_VERSION))
        self.assertLess(key('0.2.1'), key(ci.FIRST_NIB_VERSION), 'the last old-name release is below it')

    def test_the_old_folder_and_the_marker_are_searched_where_the_shim_puts_them(self):
        (folder,) = self.prop_search('OLDINSTALLDIR')
        self.assertTrue(folder.tag.endswith('}DirectorySearch'))
        self.assertEqual(folder.get('Path'), r'[LocalAppDataFolder]Programs' + '\\' + ci.LEGACY_INSTALL_DIR_NAME)
        (marker,) = self.prop_search('SHIMMARKER')
        self.assertTrue(marker.tag.endswith('}RegistrySearch'))
        written = self.components['LegacyPathShim'].find('{*}RegistryValue')
        self.assertEqual((marker.get('Root'), marker.get('Key'), marker.get('Name')),
                         (written.get('Root'), written.get('Key'), written.get('Name')))
        self.assertEqual((written.get('Key'), written.get('Name')), (ci.APP_REG_KEY, ci.SHIM_MARKER_VALUE))
        self.assertEqual(written.get('KeyPath'), 'yes')

    def test_the_shim_is_the_old_exe_name_in_the_old_folder_built_from_the_shim_source(self):
        shim = self.components['LegacyPathShim']
        self.assertEqual(shim.get('Directory'), 'LEGACYINSTALLFOLDER')
        (f,) = shim.findall('{*}File')
        self.assertEqual(f.get('Name'), ci.LEGACY_EXE)
        self.assertEqual(f.get('Source'), '$(var.ShimPath)')
        self.assertIsNone(shim.get('Permanent'), 'uninstalling removes the shim')
        feature = self.root.find('{*}Package/{*}Feature')
        self.assertIn('LegacyPathShim', [r.get('Id') for r in feature.findall('{*}ComponentRef')])

    # -- the models folder (Q5) -------------------------------------------------------------

    def test_the_models_folder_follows_the_apps_folder_rule(self):
        from whisperwriter import app_paths
        searched = []
        for prop in ('LEGACYMODELSDIR', 'LEGACYUPDATESDIR'):
            (s,) = self.prop_search(prop)
            self.assertTrue(s.tag.endswith('}DirectorySearch'))
            prefix = '[LocalAppDataFolder]' + app_paths.LEGACY_APP_DIR_NAME + '\\'
            self.assertTrue(s.get('Path').startswith(prefix), s.get('Path'))
            searched.append(s.get('Path')[len(prefix):])
        self.assertEqual(sorted(searched), sorted(app_paths.LOCAL_DATA_MARKERS),
                         'the same "has content" markers as app_paths.local_data_dir_candidates')
        # the other SetDirectory is the desktop shortcut's (#139, test_first_install.py)
        (setdir,) = [e for e in self.root.iter() if e.tag.endswith('}SetDirectory')
                     and e.get('Id') != 'DesktopLinkFolder']
        self.assertEqual(setdir.get('Id'), 'MODELSFOLDER')
        self.assertEqual(setdir.get('Value'), '[LocalAppDataFolder]WhisperWriter\\models\\')
        cond = setdir.get('Condition')
        self.assertFalse(msi_condition(cond, {}), 'a fresh machine: the authored WhisperNib\\models')
        self.assertTrue(msi_condition(cond, {'LEGACYMODELSDIR': 'x'}))
        self.assertTrue(msi_condition(cond, {'LEGACYUPDATESDIR': 'x'}))
        data = next(d for d in self.root.iter() if d.get('Id') == 'UserDataFolder')
        self.assertEqual(data.get('Name'), app_paths.NEW_APP_DIR_NAME)


class RenameShimSource(unittest.TestCase):
    """packaging/windows/shim/LegacyPathShim.cs: built by the .NET Framework's csc.exe (C# 5)."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(REPO, 'packaging', 'windows', 'shim', 'LegacyPathShim.cs'), encoding='utf-8') as f:
            cls.text = f.read()
        with open(os.path.join(REPO, '.github', 'workflows', 'windows-msi.yml'), encoding='utf-8') as f:
            cls.workflow = f.read()

    def test_it_targets_the_names_ci_checks(self):
        self.assertIn(f'NewFolderName = "{ci.INSTALL_DIR_NAME}"', self.text)
        self.assertIn(f'NewExeName = "{ci.APP_EXE}"', self.text)

    def test_it_starts_and_never_waits_or_takes_the_lock(self):
        self.assertIn('Process.Start(info).Dispose()', self.text)
        for word in ('WaitForExit', 'Mutex', 'NamedPipe', 'whisperwriter-'):
            self.assertNotIn(word, self.text)

    def test_a_program_set_to_run_as_administrator_is_started_through_the_shell(self):
        # #159: CreateProcess of a program with the RUNASADMIN layer fails with 740 from an
        # unelevated process (measured on the Windows test machine); the shell asks UAC instead.
        self.assertIn('ErrorElevationRequired = 740', self.text)
        self.assertIn('e.NativeErrorCode != ErrorElevationRequired', self.text)
        self.assertIn('info.UseShellExecute = true;', self.text)

    def test_the_source_stays_csharp_5(self):
        code = '\n'.join(l for l in self.text.splitlines() if not l.strip().startswith('//'))
        self.assertNotRegex(code, r'\$"')            # string interpolation (C# 6)
        self.assertNotIn('nameof(', code)            # C# 6
        self.assertNotRegex(code, r'\)\s*=>')        # expression-bodied members (C# 6)
        self.assertNotIn('?.', code)                 # null-conditional (C# 6)

    def test_the_workflow_builds_it_before_any_msi_and_every_msi_gets_it(self):
        build = self.workflow.index('- name: Build the rename shim')
        self.assertLess(build, self.workflow.index('- name: Build the q8_0 MSI'))
        self.assertIn(r"Microsoft.NET\Framework64\v4.0.30319\csc.exe", self.workflow)
        # backslashes: the .NET Framework csc reads a forward-slashed path as options (CS1504)
        self.assertIn(r'/out:build\shim\WhisperWriter.exe packaging\windows\shim\LegacyPathShim.cs',
                      self.workflow)
        self.assertIn('ci.py check-shim build/shim/WhisperWriter.exe', self.workflow)
        # q8_0, app, f16, and the update test's newer app MSI (#77)
        self.assertEqual(self.workflow.count('wix build packaging/windows/WhisperWriter.wxs '), 4)
        self.assertEqual(self.workflow.count('-d "ShimPath=$shim"'), 4)
        self.assertEqual(self.workflow.count('$shim = (Resolve-Path build/shim/WhisperWriter.exe).Path'), 4)

    def test_it_passes_the_working_directory_through(self):
        # a hand-made shortcut's "Start in" reaches the new exe: WorkingDirectory is never set
        code = '\n'.join(l for l in self.text.splitlines() if not l.strip().startswith('//'))
        self.assertNotIn('WorkingDirectory', code)
        self.assertIn('UseShellExecute = false', code)

    def test_the_workflow_embeds_the_app_icon_and_checks_it(self):
        self.assertIn(r'/win32icon:assets\whispernib-logo.ico', self.workflow)
        self.assertIn('ci.py check-shim build/shim/WhisperWriter.exe --icon assets/whispernib-logo.ico', self.workflow)

    def test_check_shim_accepts_a_small_executable_and_refuses_the_rest(self):
        with tempfile.TemporaryDirectory() as t:
            small = os.path.join(t, 'a.exe')
            write(small, b'MZ' + b'\0' * 100)
            with contextlib.redirect_stdout(io.StringIO()):
                ci.main(['check-shim', small])
            for data in (b'PK' + b'\0' * 100, b'MZ' + b'\0' * ci.SHIM_MAX_BYTES):
                write(small, data)
                with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
                    ci.main(['check-shim', small])


def fake_ico(sizes):
    """An .ico file's directory (the image bytes do not matter to the check)."""
    import struct
    head = struct.pack('<HHH', 0, 1, len(sizes))
    return head + b''.join(struct.pack('<BBBBHHII', w % 256, h % 256, 0, 0, 1, 32, 0, 0) for w, h in sizes)


def fake_pe(icon_sizes=None, pe32_plus=False):
    """A minimal PE image whose only resource, when `icon_sizes` is given, is one RT_GROUP_ICON
    listing those sizes: header, one .rsrc section at RVA 0x1000 / file offset 0x200."""
    import struct
    rsrc = b''
    if icon_sizes is not None:
        def directory(entry_id, target):
            return struct.pack('<IIHHHH', 0, 0, 0, 0, 0, 1) + struct.pack('<II', entry_id, target)
        group = struct.pack('<HHH', 0, 1, len(icon_sizes)) + b''.join(
            struct.pack('<BBBBHHIH', w % 256, h % 256, 0, 0, 1, 32, 0, i + 1) for i, (w, h) in enumerate(icon_sizes))
        rsrc = (directory(ci.RT_GROUP_ICON, 0x80000000 | 0x18)      # root -> type
                + directory(1, 0x80000000 | 0x30)                    # type -> name 1
                + directory(0x409, 0x48)                             # name -> language -> data entry
                + struct.pack('<IIII', 0x1000 + 0x58, len(group), 0, 0)
                + group)
    opt_size = 240 if pe32_plus else 224
    dos = b'MZ' + b'\0' * 0x3A + struct.pack('<I', 0x40)
    coff = b'PE\0\0' + struct.pack('<HHIIIHH', 0x8664, 1, 0, 0, 0, opt_size, 0x22)
    opt = bytearray(opt_size)
    struct.pack_into('<H', opt, 0, 0x20B if pe32_plus else 0x10B)
    if rsrc:
        struct.pack_into('<II', opt, (112 if pe32_plus else 96) + 16, 0x1000, len(rsrc))
    section = b'.rsrc\0\0\0' + struct.pack('<IIII', len(rsrc) or 1, 0x1000, max(len(rsrc), 1), 0x200) + b'\0' * 16
    head = dos + coff + bytes(opt) + section
    return head + b'\0' * (0x200 - len(head)) + rsrc


class ShimIcon(unittest.TestCase):
    """#44 Q3, user question 2026-12-08: shortcuts made by hand to the old WhisperWriter.exe take
    their icon from it, so the shim carries the app icon with all its sizes."""

    APP_SIZES = [(16, 16), (20, 20), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]

    def test_the_app_icon_has_the_sizes_this_test_assumes(self):
        with open(os.path.join(REPO, 'assets', 'whispernib-logo.ico'), 'rb') as f:
            self.assertEqual(ci.ico_sizes(f.read()), self.APP_SIZES)

    def test_the_resource_reader_finds_the_icon_group(self):
        for plus in (False, True):
            with self.subTest(pe32_plus=plus):
                self.assertEqual(ci.pe_icon_groups(fake_pe(self.APP_SIZES, plus)), [self.APP_SIZES])
        self.assertEqual(ci.pe_icon_groups(fake_pe(None)), [])
        with self.assertRaises(ValueError):
            ci.pe_icon_groups(b'PK' + b'\0' * 100)

    def check(self, exe_bytes, ico_bytes):
        with tempfile.TemporaryDirectory() as t:
            exe, ico = os.path.join(t, 'WhisperWriter.exe'), os.path.join(t, 'app.ico')
            write(exe, exe_bytes)
            write(ico, ico_bytes)
            with contextlib.redirect_stdout(io.StringIO()):
                ci.main(['check-shim', exe, '--icon', ico])

    def test_check_shim_wants_the_same_icon_sizes(self):
        self.check(fake_pe(self.APP_SIZES), fake_ico(self.APP_SIZES))            # control: passes
        for label, exe in (('no icon', fake_pe(None)), ('3 of 8 sizes', fake_pe(self.APP_SIZES[:3]))):
            with self.subTest(label), self.assertRaises(SystemExit):
                self.check(exe, fake_ico(self.APP_SIZES))


class ExeVersion(unittest.TestCase):
    """packaging/windows/exe_version.py: WhisperNib.exe's version resource (A6)."""

    def setUp(self):
        sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))
        import exe_version
        self.ev = exe_version

    def test_numeric_part(self):
        self.assertEqual(self.ev.numeric('0.2.2'), (0, 2, 2, 0))
        self.assertEqual(self.ev.numeric('0.2.2-rc.3'), (0, 2, 2, 0))
        with self.assertRaises(ValueError):
            self.ev.numeric('0.2')

    def test_the_names_windows_shows(self):
        s = self.ev.strings('0.2.2-rc.1')
        self.assertEqual((s['FileDescription'], s['ProductName'], s['OriginalFilename']),
                         ('WhisperNib', 'WhisperNib', 'WhisperNib.exe'))
        self.assertEqual(s['ProductVersion'], '0.2.2-rc.1')

    def test_the_text_is_one_expression_of_pyinstallers_classes(self):
        made = []

        def record(name):
            def ctor(*a, **kw):
                made.append(name)
                return (name, a, kw)
            return ctor
        names = ('VSVersionInfo', 'FixedFileInfo', 'StringFileInfo', 'StringTable', 'StringStruct',
                 'VarFileInfo', 'VarStruct')
        # eval of our own generated text, no builtins: the same way PyInstaller reads the file
        value = eval(self.ev.version_text("0.2.2-rc.1"), {'__builtins__': {}},   # noqa: S307
                     {n: record(n) for n in names})
        self.assertEqual(value[0], 'VSVersionInfo')
        self.assertEqual(value[2]['ffi'][2]['filevers'], (0, 2, 2, 0))
        structs = [a for a in made if a == 'StringStruct']
        self.assertEqual(len(structs), len(self.ev.strings('0.2.2')))


class RenameRelease(unittest.TestCase):
    """#44 Q6: the release carries the app MSI under both names, same bytes, both in the sums."""

    def test_the_asset_list(self):
        self.assertEqual(ci.release_assets('0.2.2', False), [
            'out/WhisperNib-0.2.2-q8_0.msi', 'out/WhisperNib-0.2.2-app.msi',
            'out/WhisperWriter-zhTW-0.2.2-app.msi',
            'out/WhisperNib-0.2.2-portable.zip', 'out/WhisperNib-0.2.2-q8_0-portable.zip',
            'out/whisper-nib-0.2.2-src.zip'])
        from whisperwriter import updater
        # what an installed 0.2.0 / 0.2.1 updater looks for is in the list
        self.assertIn('out/' + updater.msi_asset_name('0.2.2', 'app'), ci.release_assets('0.2.2', False))
        self.assertIn('out/' + updater.renamed_msi_asset_name('0.2.2', 'app'), ci.release_assets('0.2.2', False))
        self.assertEqual(ci.msi_name('0.2.2', 'app'), updater.renamed_msi_asset_name('0.2.2', 'app'))

    def test_the_old_name_copy_has_the_same_bytes_and_both_verify_against_the_sums(self):
        with tempfile.TemporaryDirectory() as t:
            write(os.path.join(t, 'WhisperNib-0.2.2-app.msi'), b'msi bytes')
            write(os.path.join(t, 'WhisperNib-0.2.2-q8_0.msi'), b'full')
            write(os.path.join(t, 'whisper-nib-0.2.2-src.zip'), b'zip')
            write(os.path.join(t, 'WhisperNib-0.2.2-portable.zip'), b'portable')
            write(os.path.join(t, 'WhisperNib-0.2.2-q8_0-portable.zip'), b'portable with model')
            with contextlib.redirect_stdout(io.StringIO()):
                ci.main(['legacy-app-copy', '--version', '0.2.2', '--out', t])
                files = ci.release_assets('0.2.2', False, out=t)
                sums = os.path.join(t, 'SHA256SUMS.txt')
                ci.main(['sums', sums, *files])
                ci.main(['verify-sha256', sums, *files])
            with open(sums, encoding='utf-8') as f:
                listed = ci.parse_sums(f.read())
            self.assertEqual(listed['WhisperWriter-zhTW-0.2.2-app.msi'], listed['WhisperNib-0.2.2-app.msi'])
            self.assertEqual(len(listed), 6)

    def test_the_subcommand_prints_the_list(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ci.main(['release-assets', '--version', '0.2.2', '--f16', 'false'])
        self.assertEqual(out.getvalue().split(), ci.release_assets('0.2.2', False))


class RenameChecks(unittest.TestCase):
    """The Windows-side checks of ci.py with the registry and LOCALAPPDATA faked."""

    def setUp(self):
        from unittest import mock
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = {'LOCALAPPDATA': os.path.join(self.tmp.name, 'L'), 'APPDATA': os.path.join(self.tmp.name, 'R')}
        self.reg = {}
        for p in (mock.patch.dict(os.environ, self.env),
                  mock.patch.object(ci, 'read_hkcu', lambda key, name: self.reg.get((key, name))),
                  mock.patch.object(ci, 'hkcu_key_exists', lambda key: any(k == key for k, _ in self.reg))):
            p.start()
            self.addCleanup(p.stop)

    def run_check(self, fn):
        with contextlib.redirect_stdout(io.StringIO()):
            fn()

    def test_a_fresh_install_has_no_shim(self):
        self.run_check(ci.check_no_shim)
        write(ci.shim_path(), b'MZ')
        with self.assertRaises(SystemExit):
            self.run_check(ci.check_no_shim)

    def test_a_marker_without_a_shim_fails_the_fresh_check(self):
        self.reg[(ci.APP_REG_KEY, ci.SHIM_MARKER_VALUE)] = 1
        with self.assertRaises(SystemExit):
            self.run_check(ci.check_no_shim)

    def test_the_shim_check(self):
        write(ci.shim_path(), b'MZ' + b'\0' * 1000)
        self.reg[(ci.APP_REG_KEY, ci.SHIM_MARKER_VALUE)] = 1
        self.run_check(ci.check_shim)
        write(os.path.join(ci.legacy_install_dir(), 'whisper.cpp', 'whisper-server.exe'))
        with self.assertRaises(SystemExit):
            self.run_check(ci.check_shim)                            # not alone in its folder

    def test_the_shim_check_wants_the_marker_and_a_small_file(self):
        write(ci.shim_path(), b'MZ' + b'\0' * 1000)
        with self.assertRaises(SystemExit):
            self.run_check(ci.check_shim)
        self.reg[(ci.APP_REG_KEY, ci.SHIM_MARKER_VALUE)] = 1
        write(ci.shim_path(), b'MZ' + b'\0' * (ci.SHIM_MAX_BYTES + 1))   # the old PyInstaller exe
        with self.assertRaises(SystemExit):
            self.run_check(ci.check_shim)

    def test_the_shortcut_check(self):
        write(ci.start_menu(ci.SHORTCUT_NAME))
        self.run_check(ci.check_shortcuts)
        write(ci.start_menu(ci.LEGACY_SHORTCUT_NAME))
        with self.assertRaises(SystemExit):
            self.run_check(ci.check_shortcuts)
        os.remove(ci.start_menu(ci.LEGACY_SHORTCUT_NAME))
        self.reg[(ci.LEGACY_REG_KEY, 'StartMenuShortcut')] = 1
        with self.assertRaises(SystemExit):
            self.run_check(ci.check_shortcuts)

    def test_the_report_must_come_from_the_new_exe(self):
        self.run_check(lambda: ci.check_runs_new_exe({'executable': ci.installed_exe()}))
        with self.assertRaises(SystemExit):
            self.run_check(lambda: ci.check_runs_new_exe({'executable': ci.shim_path()}))
        with self.assertRaises(SystemExit):
            self.run_check(lambda: ci.check_runs_new_exe({}))


# --- #77: the in-app update arm (update-test); its platform-neutral parts --------------------

def event_xml(*events):
    ns = 'http://schemas.microsoft.com/win/2004/08/events/event'
    body = ''.join(
        f'<Event xmlns="{ns}"><System><EventID>4688</EventID>'
        f'<TimeCreated SystemTime="{when}"/></System><EventData>'
        f'<Data Name="ProcessId">{hex(creator)}</Data><Data Name="NewProcessId">{hex(pid)}</Data>'
        f'<Data Name="NewProcessName">{new}</Data><Data Name="ParentProcessName">{parent}</Data>'
        '</EventData></Event>' for new, parent, pid, creator, when in events)
    return f'<Events>{body}</Events>'


def ev(new, parent, pid, creator, when='2026-12-08T14:30:18.000Z'):
    return ci.ProcEvent(new, parent, pid, creator, when)


EXE = r'C:\Users\runneradmin\AppData\Local\Programs\WhisperNib\WhisperNib.exe'
MSIEXEC = r'C:\Windows\System32\msiexec.exe'


class ClosedWhileStarting(unittest.TestCase):
    """#248, ci.py close-while-starting: the judgement, and the walk with a stand-in for Windows."""

    OBSERVERS = ['Qt6121ThemeChangeObserverWindow', 'Qt6121ScreenChangeObserverWindow', 'IME']
    OURS, TRAY = 'Qt6121QWindowToolSaveBits', 'Qt6121TrayIconMessageWindowClass'
    NO_WINDOW = ci.Closed('at once', 0, 351, 0.0, None, None, 'none', [], 0, False)
    TOO_EARLY = ci.Closed('at the first window', 2, 351, 5.0, None, None, 'app start', OBSERVERS, 0, False)
    HELD = ci.Closed('held', 2, 0, 3.0, 3.4, 0, 'app start', [OURS, *OBSERVERS], 0, True)
    UP = ci.Closed('when it was up', 2, 0, 0.5, 0.8, 0, 'engine ready', [TRAY, OURS, *OBSERVERS], 0, True)
    CANCELLED = UP._replace(when=f'3 s, by a {ci.CANCELLED}', ended_s=None, code=None, told=False)
    ROWS = len(ci.CLOSE_HELD_S) + 2 + len(ci.CLOSE_AFTER_S)

    def test_a_cancelled_log_off_must_not_end_it(self):
        self.assertEqual(ci.judge_closed([self.HELD, self.CANCELLED, self.UP]), [])
        for bad in ({'ended_s': 0.3, 'code': 0, 'told': True}, {'told': True}):
            with self.subTest(bad):
                (wrong,) = ci.judge_closed([self.HELD, self.CANCELLED._replace(**bad), self.UP])
                self.assertIn('it ended or was about to', wrong)

    def test_a_program_with_a_window_that_hears_it_must_end(self):
        self.assertEqual(ci.judge_closed([self.TOO_EARLY, self.HELD, self.NO_WINDOW, self.UP]), [])
        for windows in ([self.OURS], [self.TRAY]):
            with self.subTest(windows):
                stays = self.HELD._replace(when='then', windows=windows + self.OBSERVERS, ended_s=None, code=None)
                (wrong,) = ci.judge_closed([self.HELD, stays, self.NO_WINDOW, self.UP])
                self.assertIn('asked then', wrong)

    def test_the_rows_of_main_without_the_window_fail(self):
        # run 51426460762: nobody to hear it, so no row by itself is a fault, but the step must not pass
        held = self.TOO_EARLY._replace(phase='Qt ready')
        up = self.UP._replace(windows=[self.TRAY, *self.OBSERVERS])
        (wrong,) = ci.judge_closed([self.TOO_EARLY, held, self.NO_WINDOW, up])
        self.assertIn('nothing here is about #248', wrong)

    def test_it_must_end_well(self):
        for bad, said in (({'code': 1}, 'ended with 1'), ({'servers': 1}, 'left whisper-server'),
                          ({'told': False}, 'open text is lost')):
            with self.subTest(said):
                (wrong,) = ci.judge_closed([self.HELD, self.UP._replace(**bad)])
                self.assertIn(said, wrong)

    def test_nothing_measured_is_no_success(self):
        for rows in ([], [self.NO_WINDOW], [self.HELD, self.NO_WINDOW]):
            with self.subTest(rows=len(rows)):
                self.assertTrue(any('prove nothing' in wrong for wrong in ci.judge_closed(rows)))

    def test_only_rows_of_a_running_loop_say_nothing_about_the_start(self):
        # run 51419952504: every row with a window ended, and every one of them in the event loop
        (wrong,) = ci.judge_closed([self.NO_WINDOW, self.UP, self.UP])
        self.assertIn('nothing here is about #248', wrong)

    def test_the_phases_are_those_the_program_prints_before_its_loop(self):
        with open(os.path.join(REPO, 'src', 'whisperwriter', 'main.py'), encoding='utf-8') as f:
            source = f.read()
        for phase in ci.BEFORE_THE_LOOP:
            self.assertEqual(source.count(f"log_startup_phase('{phase}')"), 1, phase)
        self.assertEqual(source.count(f"print('{ci.ENDED_LINE}"), 1)

    STAYS = len(ci.CLOSE_HELD_S)        # the row of the cancelled log-off

    def walk(self, ends=lambda row: row != ClosedWhileStarting.STAYS, phase='app start'):
        """Run the step; `ends(row)`: whether the program ends; `phase`: what its log says last.
        Returns (status, the text, what was done to each program)."""
        done = []

        class App:
            pid = 7

            def __init__(self, _cmd):
                self.returncode, self.row, self.asked = None, len(done), threading.Event()
                self.log = f'Startup: {phase} at +0.49 s\nrow {self.row}\n'
                done.append([])
                state.app = self

            def poll(self):
                return None

            def wait(self, _timeout):
                if self.asked.is_set() and not ends(self.row):
                    self.asked.clear()          # the wait of the clean-up, after taskkill, succeeds
                    raise ci.subprocess.TimeoutExpired('x', 0)
                self.returncode = 0
                self.log += ci.ENDED_LINE
        state = types.SimpleNamespace(app=None)

        def sleep(seconds):
            if seconds == ci.HELD_FOR_S:        # as on Windows: the question comes while it is held
                self.assertTrue(state.app.asked.wait(10))
            elif seconds != 1 or not state.app.asked.is_set():
                done[-1].append(seconds)

        def ask(app, how='asked'):
            done[-1].append(how)
            app.asked.set()
            return 2, 0, 0.5
        out = io.StringIO()
        with mock.patch.object(ci.subprocess, 'Popen', App), mock.patch.object(ci.subprocess, 'run') as run, \
                mock.patch.object(ci.time, 'sleep', sleep), mock.patch.object(ci, 'ask_to_close', ask), \
                mock.patch.object(ci, 'say_log_off', lambda app: ask(app, 'log-off')), \
                mock.patch.object(ci, 'say_cancelled', lambda app: ask(app, 'cancelled')), \
                mock.patch.object(ci, 'windows_of', lambda pid: [self.OURS]), \
                mock.patch.object(ci, 'set_suspended', lambda app, on: done[-1].append('stop' if on else 'go')), \
                mock.patch.object(ci, 'servers_running', lambda: 0), \
                mock.patch.object(ci, 'app_log_since', lambda _: (state.app.log if state.app else '', 0)), \
                mock.patch.object(ci, 'app_log_tail'), contextlib.redirect_stdout(out):
            try:
                ci.main(['close-while-starting', '--exe', 'x.exe'])
                status = 0
            except SystemExit as stop:
                status = stop.code
        self.assertEqual(run.call_count, len(done), 'every program is ended, also the one that stayed')
        return status, out.getvalue(), done

    def test_it_is_held_while_it_is_asked_before_the_loop(self):
        status, text, done = self.walk()
        self.assertEqual(status, 0, text)
        self.assertEqual(done, [[held, 'stop', 'asked', 'go'] for held in ci.CLOSE_HELD_S]
                         + [[3, 'cancelled'], [3, 'log-off']] + [[after, 'asked'] for after in ci.CLOSE_AFTER_S])
        self.assertEqual(text.count(f'STILL RUNS after {ci.STAYS_S} s'), 1)
        self.assertEqual(text.count('phase "app start"'), self.ROWS)

    def test_every_moment_is_tried_and_printed_also_after_a_wrong_one(self):
        status, text, done = self.walk(ends=lambda row: row not in (1, self.STAYS))
        self.assertNotEqual(status, 0)
        self.assertEqual((len(done), text.count('the answer 0'), text.count('STILL RUNS')),
                         (self.ROWS, self.ROWS, 2))

    def test_it_fails_when_it_always_came_too_late(self):
        status, text, _done = self.walk(phase='tray shown')
        self.assertNotEqual(status, 0)
        self.assertEqual(text.count('STILL RUNS'), 1, 'the cancelled log-off only')

    def test_the_workflow_runs_it_as_a_step_of_its_own(self):
        with open(os.path.join(REPO, '.github', 'workflows', 'windows-msi.yml'), encoding='utf-8') as f:
            self.assertEqual(f.read().count('run: python packaging/windows/ci.py close-while-starting '), 1)


class UpdateArm(unittest.TestCase):
    def quiet(self, fn):
        with contextlib.redirect_stdout(io.StringIO()):
            return fn()

    def test_next_version_is_numeric_and_higher(self):
        self.assertEqual(ci.next_version('0.2.2-rc.1'), '0.2.3')
        self.assertEqual(ci.next_version('0.0.57'), '0.0.58')
        self.assertEqual(ci.next_version('1.9.9'), '1.9.10')
        with self.assertRaises(SystemExit):
            self.quiet(lambda: ci.next_version('0.2'))

    def test_restage_changes_only_the_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = os.path.join(tmp, 'stage')
            write(os.path.join(stage, 'WhisperNib.exe'), b'exe')
            write(os.path.join(stage, '_internal', 'build-info.json'),
                  b'{"version": "0.2.2-rc.1", "commit": "abc"}')
            out = os.path.join(tmp, 'next')
            self.quiet(lambda: ci.main(['restage-version', '--stage', stage, '--version', '0.2.3', '--out', out]))
            import json
            with open(os.path.join(out, '_internal', 'build-info.json'), encoding='utf-8') as f:
                self.assertEqual(json.load(f), {'version': '0.2.3', 'commit': 'abc'})
            with open(os.path.join(out, 'WhisperNib.exe'), 'rb') as f:
                self.assertEqual(f.read(), b'exe')
            with open(os.path.join(stage, '_internal', 'build-info.json'), encoding='utf-8') as f:
                self.assertIn('0.2.2-rc.1', f.read(), 'the original stage is untouched')

    LOG = ('MSI (s) (A0:B0) [12:00:05:250]: Doing action: InstallValidate\n'
           'MSI (s) (A0:B0) [12:00:05:300]: Doing action: RemoveExistingProducts\n'
           'MSI (s) (A0:B0) [12:00:20:000]: Product: WhisperNib (app) -- Installation completed successfully.\n'
           'MSI (s) (A0:B0) [12:00:20:000]: Windows Installer installed the product. Installation '
           'success or error status: 0.\n')

    def test_the_log_check_passes_an_ordered_clean_install(self):
        margin = ci.check_update_log(self.LOG, 12 * 3600 + 4.0)
        self.assertAlmostEqual(margin, 1.25, places=3)

    def test_the_log_check_fails_each_way_it_can(self):
        later = 12 * 3600 + 6.0          # the app ended after InstallValidate began
        in_use = self.LOG + ('MSI (s) (A0:B0) [12:00:05:260]: RESTART MANAGER: Detected that application '
                             'with id 4242, friendly name \'WhisperNib\', holds file[s] in use.\n')
        reboot = self.LOG.replace('status: 0.', 'status: 3010.')
        close = 12 * 3600 + 5.25 - 0.29  # it ended before, but not long enough before (#211)
        for text, clock in ((self.LOG, later), (self.LOG, close), (in_use, 12 * 3600), (reboot, 12 * 3600),
                            ('no actions\n', 12 * 3600)):
            with self.subTest(text=text[-60:], clock=clock), self.assertRaises(SystemExit):
                self.quiet(lambda: ci.check_update_log(text, clock))
        self.assertAlmostEqual(self.quiet(lambda: ci.check_update_log(self.LOG, close - 0.02)), 0.31, places=3)

    def test_the_margin_is_printed_with_our_sequences_first_line(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ci.update_margin('MSI (s) (A0:B0) [12:00:04:150]: Doing action: INSTALL\n' + self.LOG, 12 * 3600 + 4.25)
        self.assertIn('ended 1.000 s before InstallValidate (INSTALL 1.100 s before it', out.getvalue())

    def test_a_utf16_log_is_decoded(self):
        raw = self.LOG.encode('utf-16')
        self.assertEqual(ci.action_clock(ci.decode_msi_log(raw), 'InstallValidate'), 12 * 3600 + 5.25)

    def test_process_events_are_parsed_with_their_time(self):
        events = ci.parse_process_creations(event_xml((MSIEXEC, EXE, 0x200, 0x100, '2026-12-08T14:30:18.5Z')))
        self.assertEqual(events, [ci.ProcEvent(MSIEXEC, EXE, 0x200, 0x100, '2026-12-08T14:30:18.5Z')])

    def test_the_query_has_an_absolute_lower_bound(self):
        # run 48080957259: a window reaching 60 s back from "now" held the three --selftest
        # launches of the steps before, and the manual install was blamed for them
        q = ci.events_query('2026-12-08T14:30:17.862Z')
        self.assertEqual(q, "*[System[(EventID=4688) and TimeCreated[@SystemTime>='2026-12-08T14:30:17.862Z']]]")
        self.assertNotIn('timediff', q)
        self.assertRegex(ci.utc_now(), r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$')

    def test_the_manual_install_check(self):
        python = r'C:\hostedtoolcache\windows\Python\3.14.11\x64\python.exe'
        self.quiet(lambda: ci.check_manual_install([], EXE))
        self.quiet(lambda: ci.check_manual_install([ev(MSIEXEC, python, 300, 200)], EXE))
        for events, why in (([ev(EXE, MSIEXEC, 400, 300)], 'relaunched by msiexec'),
                            ([ev(EXE, python, 400, 200)], 'any start of the exe in its window')):
            with self.subTest(why=why), self.assertRaises(SystemExit):
                self.quiet(lambda: ci.check_manual_install(events, EXE))

    def test_events_are_printed_in_full(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            ci.print_events('manual install', [ev(EXE, MSIEXEC, 400, 300)])
        self.assertIn('2026-12-08T14:30:18.000Z  pid 400 <- creator 300  ' + EXE + '  (parent ' + MSIEXEC + ')',
                      out.getvalue())

    def test_relaunch_lines(self):
        text = ('MSI (s) (90:BC) [14:30:20:097]: Skipping action: RelaunchApp (condition is false)\n'
                'Property(S): SecureCustomProperties = OLDNAMEPRODUCT;WWRELAUNCH\n'
                'MSI (s) (90:BC) [14:30:20:112]: other\n')
        self.assertEqual(len(ci.relaunch_lines(text)), 2)

    def test_the_process_tree(self):
        good = [ev(MSIEXEC, EXE, 200, 100),                                   # the app starts msiexec
                ev(MSIEXEC, r'C:\Windows\System32\services.exe', 300, 4),    # the installer service
                ev(EXE, MSIEXEC, 400, 300)]                                   # the relaunch
        self.assertEqual(self.quiet(lambda: ci.check_process_tree(good, 100, EXE)), 400)
        ps = r'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe'
        for events, why in (
                (good[1:], 'no msiexec from the app: the audit is void'),
                (good + [ev(ps, EXE, 500, 100)], 'the app started PowerShell'),
                (good + [ev(ps, MSIEXEC, 500, 300)], 'msiexec started PowerShell'),
                (good[:2], 'no relaunch')):
            with self.subTest(why=why), self.assertRaises(SystemExit):
                self.quiet(lambda: ci.check_process_tree(events, 100, EXE))
        # a PowerShell of the runner itself, outside the update's tree, is only noted
        other = good + [ev(ps, r'C:\actions\Runner.Worker.exe', 600, 50)]
        self.assertEqual(self.quiet(lambda: ci.check_process_tree(other, 100, EXE)), 400)

    def test_the_workflow_runs_the_arm_on_every_build(self):
        with open(os.path.join(REPO, '.github', 'workflows', 'windows-msi.yml'), encoding='utf-8') as f:
            text = f.read()
        import yaml
        steps = windows_workflow.steps(yaml.safe_load(text))
        names = [s.get('name', '') for s in steps]
        i = names.index('In-app update from a local MSI (msiexec, relaunch, outcome, no PowerShell)')
        self.assertIn('ci.py update-test', steps[i]['run'])
        # only the suite picks it: it runs on tag and workflow_dispatch builds alike
        self.assertEqual(steps[i]['if'], "matrix.suite == 'chain'")
        self.assertIn('ci.py next-version', text)
        self.assertIn('ci.py restage-version', text)
        # after the Uninstall step, so the machine is clean
        self.assertLess(names.index('Uninstall'), i)


class VersionsThatGoBack(unittest.TestCase):
    """An update loses a file whose version is lower than the installed one's (measured)."""

    DIRECTORIES = [('TARGETDIR', '', 'SourceDir'), ('LocalAppDataFolder', 'TARGETDIR', '.:Local'),
                   ('INSTALLFOLDER', 'LocalAppDataFolder', 'w8ig0|WhisperNib'), ('d1', 'INSTALLFOLDER', '_internal')]

    def test_the_paths_come_from_the_tables(self):
        files = [('l1.exe|WhisperNib.exe', '0.4.0.0', 'INSTALLFOLDER'), ('python314.dll', '3.14.1.0', 'd1')]
        self.assertEqual(ci.installed_paths(self.DIRECTORIES, files),
                         {'SourceDir/WhisperNib/WhisperNib.exe': '0.4.0.0',
                          'SourceDir/WhisperNib/_internal/python314.dll': '3.14.1.0'})

    def test_lower_and_gone_are_found_and_nothing_else(self):
        old = {'a': '2.0.0.0', 'b': '1.9.0.0', 'c': '3.0', 'd': '1.0', 'e': '', 'f': '1.0', 'g': '1.0.0.0'}
        new = {'a': '1.0.0.0', 'b': '1.10.0.0', 'c': '', 'd': '1.0', 'e': '1.0', 'h': '0.1', 'g': '1.0'}
        self.assertEqual(ci.lower_versions(old, new),
                         (5, [('a', '2.0.0.0', '1.0.0.0'), ('c', '3.0', ''), ('g', '1.0.0.0', '1.0')]))

    def check(self, old, new):
        packages = {'old.msi': old, 'new.msi': new}
        with contextlib.redirect_stdout(io.StringIO()) as out:
            ci.check_file_versions('old.msi', 'new.msi', read=packages.get)
        return out.getvalue()

    def test_the_step_fails_with_the_list(self):
        old = {f'f{n}': '1.2.0.0' for n in range(ci.MIN_VERSIONED_FILES)}
        self.assertIn('none goes back', self.check(old, dict(old, f0='1.3.0.0')))
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.check(old, dict(old, f7='1.1.0.0'))

    def test_tables_that_were_not_read_do_not_pass(self):
        for few in ({}, {'a': '1.0'}, {f'f{n}': '' for n in range(500)}):
            with self.subTest(len(few)), self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                self.check(few, few)

    def test_the_upgrade_test_compares_both_packages_before_it_installs(self):
        import inspect
        source = inspect.getsource(ci.cmd_previous_upgrade_test)
        self.assertLess(source.index('check_file_versions(old[FULL_VARIANT], args.full_msi)'),
                        source.index('run_previous_upgrade('))
        self.assertIn('check_file_versions(old[APP_VARIANT], args.app_msi)', source)


class AnUpdateThatFails(unittest.TestCase):
    """#211, ci.py update-test: the parts that need no Windows."""

    def fails(self, check, *args):
        with self.assertRaises(SystemExit), contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            check(*args)

    def test_only_the_newer_package_has_the_file_that_cannot_be_written(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage, out = os.path.join(tmp, 'stage'), os.path.join(tmp, 'out')
            os.makedirs(os.path.join(stage, '_internal'))
            with open(os.path.join(stage, '_internal', 'build-info.json'), 'w') as f:
                f.write('{"version": "1.0.0"}')
            ci.restage_version(stage, '1.0.1', out)
            self.assertEqual(ci.tree_digest(out).keys() - ci.tree_digest(stage).keys(), {ci.UPDATE_ONLY_FILE})

    # The lines of a real log (docs/windows-msi.md, the test product), an update that failed late. The
    # removal writes its own log into the middle, and skips its own RemoveExistingProducts.
    LATE = ('MSI (s) (84:70) [22:49:51:076]: Doing action: RemoveExistingProducts\r\n'
            'Action start 22:49:51: RemoveExistingProducts.\r\n'
            'MSI (s) (84:AC) [22:49:51:216]: Doing action: RemoveExistingProducts\r\n'
            'Action ended 22:49:51: RemoveExistingProducts. Return value 0.\r\n'
            'Action ended 22:49:52: INSTALL. Return value 1.\r\n'
            'Action ended 22:49:52: RemoveExistingProducts. Return value 1.\r\n'
            'Action ended 22:49:52: InstallFiles. Return value 1.\r\n'
            'MSI (s) (84:70) [22:49:53:000]: MainEngineThread is returning 1603\r\n')

    def test_the_update_must_fail_and_only_after_the_removal(self):
        def said(text):
            with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(out):
                try:
                    ci.check_failed_after_removal(text)
                except SystemExit as error:
                    return f'{out.getvalue()} {error}'
            return ''
        self.assertEqual(said(self.LATE), '')
        self.assertIn('did NOT fail', said(self.LATE.replace('returning 1603', 'returning 0')))
        self.assertIn('did NOT fail', said(self.LATE.replace('returning 1603', 'returning 3010')))
        self.assertIn('not 1602', said(self.LATE.replace('returning 1603', 'returning 1602')))
        begun = self.LATE.replace('RemoveExistingProducts. Return value 1.', 'RemoveExistingProducts. Return value 3.')
        self.assertIn('TOO EARLY', said(begun))
        self.assertIn('TOO EARLY', said('MainEngineThread is returning 1603\r\n'))

    def test_nobody_holds_a_file_in_the_folder_that_is_in_the_way(self):
        # the program's own check for files in use would refuse the update before msiexec starts
        import inspect
        source = inspect.getsource(ci.check_failed_update)
        written, started = source.index("f.write('ci.py update-test"), source.index('run_install_step(')
        self.assertLess(written, started)
        self.assertIn('\n    app, exited, argv = run_install_step(', source, 'inside a `with`, the file is still open')

    def test_the_older_version_must_be_back_file_by_file(self):
        before = {'a': '1', 'b': '2'}
        ci.check_same_tree(before, dict(before))
        for after in ({'a': '1'}, {'a': '1', 'b': 'x'}, {'a': '1', 'b': '2', 'c': '3'}, {}):
            with self.subTest(after=after):
                self.fails(ci.check_same_tree, before, after)
        self.fails(ci.check_same_tree, {}, {})

    def test_the_report_of_the_program_itself_is_understood(self):
        # the line that report_last_result prints, for each kind of outcome
        from whisperwriter import update_ui
        import inspect
        self.assertIn('previous update result {result.get("exit_code")!r} for {result.get("version")!r}',
                      inspect.getsource(update_ui.UpdateController.report_last_result))
        line = 'updater: previous update result {!r} for {!r}\n'
        ci.check_failed_report('x\n' + line.format(1603, '1.0.1'), '1.0.1')
        ci.check_failed_report(line.format('?', '1.0.1'), '1.0.1')
        for text in ('', line.format(0, '1.0.1'), line.format(1603, '1.0.2'), line.format(1603, '1.0.1') * 2):
            with self.subTest(text):
                self.fails(ci.check_failed_report, text, '1.0.1')

    def test_the_failing_update_comes_first_and_its_log_is_kept(self):
        import inspect
        source = inspect.getsource(ci.cmd_update_test)
        self.assertLess(source.index('check_failed_update('), source.index('log_start = '))
        self.assertLess(source.index('check_failed_update('), source.index('app, exited, argv = run_install_step('))

    def test_the_log_lines_of_both_relaunch_actions_are_shown(self):
        text = 'a\nDoing action: RelaunchAfterFailure\nSkipping action: RelaunchApp\nb'
        self.assertEqual(len(ci.relaunch_lines(text)), 2)


class MsiexecRefuses(unittest.TestCase):
    """#211, ci.py update-test: msiexec ends before our package runs. The whole of both checks runs here,
    with a stand-in for everything of Windows."""
    HEAD = 'MSI (c) (C4:78) [12:00:00:000]: Resetting cached policy values\r\n'
    BUSY_LOG = 'MSI (s) (84:4C) [12:00:00:100]: Doing action: INSTALL\r\n'
    APP, AGAIN = 100, 400

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = tmp.name
        self.updates, self.logs = os.path.join(self.tmp, 'updates'), os.path.join(self.tmp, 'logs')
        os.makedirs(self.updates)
        os.makedirs(self.logs)
        self.app_log = os.path.join(self.tmp, 'app.log')
        self.msi = os.path.join(self.updates, 'new.msi')
        write(self.msi, b'msi')
        self.args = SimpleNamespace(log_dir=self.logs, new_version='1.0.1', new_msi=os.path.join(self.tmp, 'new.msi'))
        # what the stand-ins do, for a test to change
        self.busy, self.took, self.code = False, 0.1, 1618
        self.starts = [ev(EXE, EXE, self.AGAIN, self.APP)]
        self.said = "updater: previous update result 1618 for '1.0.1'\n"
        self.error, self.ran = 'cannot open the file (error 1620)', []
        from whisperwriter import msi_ready, updater
        real_wait = ci.wait_for
        for owner, name, stand_in in (
                (ci.subprocess, 'Popen', self.popen), (ci.subprocess, 'run', self.run_tool),
                (ci, 'run_install_step', self.install_step), (ci, 'process_creations', lambda _since: self.events),
                (ci, 'installed_products', lambda: [('{1}', 'WhisperNib')]), (ci, 'install_dir', lambda: self.tmp),
                (ci, 'bundle_version', lambda _dir: '1.0.0'), (ci, 'app_log_tail', lambda _n: None),
                (ci, 'print_busy', lambda _when: self.busy), (ci.time, 'sleep', lambda _s: None),
                (ci, 'wait_for', lambda what, ready, _s, step=0: real_wait(what, ready, 0.2, 0)),
                (msi_ready, 'installer_busy', lambda: self.busy),
                (msi_ready, 'package_error', lambda path: 1620 if 'broken' in path else 0),
                (updater, 'updates_dir', lambda: self.updates),
                (updater, 'install_never_began', lambda process, _log: process.seen)):
            patch = mock.patch.object(owner, name, stand_in)
            patch.start()
            self.addCleanup(patch.stop)

    def popen(self, cmd):
        self.ran.append(cmd)
        self.events = [ev(EXE, r'C:\python.exe', self.APP, 7)]
        if cmd[0] == EXE:                       # the install step of a broken file
            write(cmd[cmd.index('--report') + 1],
                  json.dumps({'result': 'error', 'error': self.error}).encode())
            return SimpleNamespace(pid=self.APP, wait=lambda timeout: 2, kill=lambda: None)
        log = cmd[cmd.index('/l*v') + 1]
        if ci.BUSY_MSI in cmd[2]:
            self.busy = True
            write(log, self.BUSY_LOG.encode())
            return SimpleNamespace(poll=lambda: None, wait=lambda timeout: 1603, returncode=None)
        code = 1620 if 'broken' in cmd[2] else self.code
        write(log, (self.HEAD + f'MainEngineThread is returning {code}\r\n').encode())

        def wait(timeout):
            if self.took is None:
                raise subprocess.TimeoutExpired('msiexec', timeout)
            return code
        return SimpleNamespace(seen=None if self.took is None else code, wait=wait, kill=lambda: self.ran.append('killed'))

    def run_tool(self, cmd, **_kw):
        if 'waitfor.exe' in cmd and cmd[0] == 'taskkill':
            self.busy = False
        self.ran.append(cmd)
        return SimpleNamespace(stdout='waitfor.exe  12 Console', returncode=0)

    def install_step(self, exe, msi, _sums, _version, _report):
        self.ran.append('the program')
        self.events = [ev(EXE, r'C:\python.exe', self.APP, 7), ev(MSIEXEC, EXE, 200, self.APP), *self.starts]
        write(self.app_log, self.said.encode())
        log = os.path.join(self.tmp, 'msiexec-update.log')
        write(log, b'x')
        return SimpleNamespace(pid=self.APP), None, ['msiexec.exe', '/i', msi, '/l*v', log, 'WWRELAUNCH=1']

    def check(self, while_busy=True):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                if while_busy:
                    ci.check_update_while_busy(self.args, EXE, self.msi, 'sums', self.app_log)
                else:
                    ci.check_update_no_package(self.args, EXE, self.msi)
            except SystemExit as error:
                return f'FAILED {out.getvalue()} {error}'
        return out.getvalue()

    def test_a_1618_that_the_program_answers(self):
        said = self.check()
        self.assertNotIn('FAILED', said)
        self.assertIn('started itself again, once, and said why once', said)
        self.assertFalse(self.busy, 'the other installation was ended')
        self.assertIn(['taskkill', '/T', '/F', '/PID', str(self.AGAIN)], self.ran)

    def test_two_starts_or_msiexecs_or_none_fail(self):
        for starts in ([], self.starts + [ev(EXE, MSIEXEC, 500, 300)], [ev(EXE, MSIEXEC, 500, 300)],
                       self.starts + [ev(EXE, EXE, 500, self.APP)]):
            self.starts = starts
            self.assertIn('FAILED', self.check(), starts)
            self.assertFalse(self.busy, 'ended after a failure too')

    def test_a_wrong_or_a_second_report_fails(self):
        for said in ('', self.said * 2, self.said.replace('1618', '1603'), self.said.replace('1.0.1', '1.0.2')):
            self.said = said
            self.assertIn('FAILED', self.check(), said)

    def test_a_refusal_that_takes_too_long_is_printed_and_the_program_is_not_run(self):
        self.took = None
        said = self.check()
        self.assertIn('NOT COVERED', said)
        self.assertNotIn('FAILED', said)
        self.assertIn('killed', self.ran)
        self.assertNotIn('the program', self.ran)
        self.assertFalse(self.busy)

    def test_another_code_than_1618_fails(self):
        self.code = 1603
        self.assertIn('msiexec ended with 1603, not 1618', self.check())

    def test_a_file_that_is_no_package(self):
        said = self.check(while_busy=False)
        self.assertNotIn('FAILED', said)
        self.assertIn('refused before anything was released', said)
        self.assertEqual(os.listdir(self.updates), ['new.msi'], 'the broken file is gone')
        self.error = 'something else'
        self.assertIn('did not refuse the file with 1620', self.check(while_busy=False))

    def test_windows_may_call_a_file_that_is_no_package_1619(self):
        from whisperwriter import msi_ready
        self.error = 'cannot open the file (error 1619)'
        for code, refused in ((1619, True), (1603, False), (0, False)):
            with mock.patch.object(msi_ready, 'package_error', lambda path: code if 'broken' in path else 0):
                self.assertEqual('FAILED' not in self.check(while_busy=False), refused, code)

    def test_the_figures_of_a_refusal(self):
        def wrong(code=1618, took=0.2, seen=1618, asked=0.2, text=self.HEAD):
            return ci.refusal_problems(code, 1618, took, seen, asked, text)
        from whisperwriter import updater
        limit = updater.SEQUENCE_WAIT_S
        self.assertEqual(wrong(), [])
        self.assertEqual(wrong(took=3.07, asked=3.07), [], 'a real 1618: it waited for it')
        self.assertEqual(wrong(took=limit + 3, seen=None, asked=limit + 0.01), [], 'it left at its limit')
        self.assertEqual(wrong(code=None, took=60, seen=None, asked=limit + 0.01), [])
        for change in ({'code': 1603, 'seen': 1603}, {'seen': None}, {'asked': limit + 0.6, 'took': limit + 3},
                       {'text': self.BUSY_LOG}):
            self.assertEqual(len(wrong(**change)), 1, change)

    def test_who_started_it(self):
        events = [ev(EXE, r'C:\python.exe', 100, 7), ev(EXE, EXE, 400, 100), ev(EXE, EXE, 401, 400),
                  ev(EXE, MSIEXEC, 500, 300), ev(MSIEXEC, EXE, 200, 100)]
        self.assertEqual(ci.starts_of(events, EXE, 100), ([400], [500]))

    def test_the_workflow_builds_the_other_installation_and_hands_it_on(self):
        with open(os.path.join(REPO, '.github', 'workflows', 'windows-msi.yml'), encoding='utf-8') as f:
            text = f.read()
        self.assertIn(f'-o build/update-test/{ci.BUSY_MSI}', text)
        self.assertIn(f"$env:NEXT_MSI, 'build/update-test/{ci.BUSY_MSI}'", text, 'handoff-check refuses a stranger')
        import inspect
        source = inspect.getsource(ci.cmd_update_test)
        order = [source.index(f'    {name}(args') for name in (
            'check_update_no_package', 'check_update_while_busy', 'check_failed_update')]
        self.assertEqual(order, sorted(order))


def fake_pe_imports(imports=(), delay_imports=()):
    """A minimal PE32+ image whose import table (and delay-load table) names `imports`: enough
    for ci.pe_imports, which reads nothing else."""
    import struct
    section_rva, section_raw = 0x1000, 0x200
    body = bytearray()
    names = {}
    for name in list(imports) + list(delay_imports):
        names[name] = len(body)
        body += name.encode('ascii') + b'\0'
    while len(body) % 4:
        body += b'\0'
    import_at = len(body)
    for name in imports:
        body += struct.pack('<IIIII', 0, 0, 0, section_rva + names[name], 0)
    body += b'\0' * 20
    delay_at = len(body)
    for name in delay_imports:
        body += struct.pack('<IIIIIIII', 1, section_rva + names[name], 0, 0, 0, 0, 0, 0)
    body += b'\0' * 32
    opt_size = 240
    data = bytearray(section_raw)
    data[0:2] = b'MZ'
    struct.pack_into('<I', data, 0x3C, 0x40)
    data[0x40:0x44] = b'PE\0\0'
    struct.pack_into('<HHIIIHH', data, 0x44, 0x8664, 1, 0, 0, 0, opt_size, 0x22)
    opt = 0x58
    struct.pack_into('<H', data, opt, 0x20B)
    struct.pack_into('<I', data, opt + 108, 16)
    dirs = opt + 112
    struct.pack_into('<II', data, dirs + 8 * 1, section_rva + import_at, len(imports) * 20)
    if delay_imports:
        struct.pack_into('<II', data, dirs + 8 * 13, section_rva + delay_at, len(delay_imports) * 32)
    table = opt + opt_size
    data[table:table + 8] = b'.idata\0\0'
    struct.pack_into('<IIII', data, table + 8, len(body), section_rva, len(body), section_raw)
    return bytes(data + body)


FFMPEG_LIBS = ('avcodec-63.dll', 'avformat-63.dll', 'avutil-61.dll', 'swresample-7.dll', 'avfilter-12.dll')


def fake_ffmpeg_dir(root, exe_imports=None, extra=None):
    """What build-ffmpeg.sh leaves, with fake PE files importing only what a clean build does."""
    exe_imports = exe_imports or ('KERNEL32.dll', 'msvcrt.dll', 'SHELL32.dll') + FFMPEG_LIBS
    write(os.path.join(root, 'ffmpeg.exe'), fake_pe_imports(exe_imports))
    for name in FFMPEG_LIBS:
        write(os.path.join(root, name), fake_pe_imports(('KERNEL32.dll', 'msvcrt.dll', 'avutil-61.dll')))
    write(os.path.join(root, 'CONFIGURE.txt'), b'--disable-gpl --disable-nonfree\n')
    write(os.path.join(root, 'COPYING.LGPLv2.1'), b'GNU LESSER GENERAL PUBLIC LICENSE\n')
    write(os.path.join(root, 'SOURCE.txt'), b'FFmpeg 9.1\n')
    for name, data in (extra or {}).items():
        write(os.path.join(root, name), data)
    return root


LGPL_BUILDCONF = """configuration:
    --target-os=mingw32
    --enable-shared
    --disable-gpl
    --disable-nonfree
    --disable-everything
"""
LGPL_L = """ffmpeg is free software; you can redistribute it and/or
modify it under the terms of the GNU Lesser General Public
License as published by the Free Software Foundation; either
version 2.1 of the License, or (at your option) any later version.
"""


class StubRunner:
    """Answers `ffmpeg.exe -buildconf` and `ffmpeg.exe -L` like a real build would."""

    def __init__(self, buildconf=LGPL_BUILDCONF, licence=LGPL_L):
        self.answers = {'-buildconf': buildconf, '-L': licence}
        self.calls = []

    def __call__(self, cmd, **kwargs):
        import subprocess
        self.calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout=self.answers[cmd[-1]], stderr='')


class FFmpegInTheBuild(unittest.TestCase):
    """#14 (plan Task P1): the decode-only LGPL FFmpeg, staged where the frozen app looks for it
    and checked by `ci.py check-ffmpeg` before anything ships it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def check(self, folder, runner=None, samples=96000, clips=None):
        """`clips` stands for the WAV / FLAC clip check (the stub exe cannot write one); the
        default is a clean answer. The real check is in FFmpegClips."""
        return ci.ffmpeg_problems(folder, runner=runner or StubRunner(), decode=lambda exe: samples,
                                  clips=clips or (lambda exe: ([], [])))

    def test_the_folder_is_where_media_looks(self):
        from whisperwriter.transcripts import media
        self.assertEqual((ci.FFMPEG_DIR, ci.FFMPEG_EXE), media.BUNDLED_FFMPEG)

    def test_stage_copies_ffmpeg_folder(self):
        t = self.tmp.name
        write(os.path.join(t, 'app', 'WhisperNib.exe'))
        write(os.path.join(t, 'wcpp', 'whisper-server.exe'))
        fake_wcpp_fork.write_marker(os.path.join(t, 'wcpp'))
        write(os.path.join(t, 'models', 'ggml-silero-v6.2.0.bin'))
        ff = fake_ffmpeg_dir(os.path.join(t, 'ffmpeg-out'))
        out = os.path.join(t, 'stage')
        with contextlib.redirect_stdout(io.StringIO()):
            ci.main(['stage', '--app', os.path.join(t, 'app'), '--whispercpp', os.path.join(t, 'wcpp'),
                     '--models', os.path.join(t, 'models'), '--variant', 'app', '--out', out,
                     '--ffmpeg', ff])
        self.assertEqual(sorted(os.listdir(os.path.join(out, 'ffmpeg'))), sorted(os.listdir(ff)))
        with open(os.path.join(out, 'ffmpeg', 'ffmpeg.exe'), 'rb') as f:
            self.assertEqual(f.read()[:2], b'MZ')
        # a folder without ffmpeg.exe is refused
        os.remove(os.path.join(ff, 'ffmpeg.exe'))
        with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
            ci.main(['stage', '--app', os.path.join(t, 'app'), '--whispercpp', os.path.join(t, 'wcpp'),
                     '--models', os.path.join(t, 'models'), '--variant', 'app', '--out', out,
                     '--ffmpeg', ff])

    def test_pe_imports_reads_the_import_and_delay_load_tables(self):
        data = fake_pe_imports(('KERNEL32.dll', 'avutil-61.dll'), delay_imports=('bcrypt.dll',))
        self.assertEqual(ci.pe_imports(data), ['KERNEL32.dll', 'avutil-61.dll', 'bcrypt.dll'])
        self.assertEqual(ci.pe_imports(fake_pe_imports(())), [])
        with self.assertRaises(ValueError):
            ci.pe_imports(b'not a PE file' * 10)

    def test_a_clean_lgpl_build_passes(self):
        runner = StubRunner()
        problems, measured = self.check(fake_ffmpeg_dir(os.path.join(self.tmp.name, 'ff')), runner)
        self.assertEqual(problems, [])
        self.assertEqual(sorted(c[-1] for c in runner.calls), ['-L', '-buildconf'])
        self.assertEqual(measured['samples'], 96000)
        self.assertIn('SHELL32.dll', measured['imports']['ffmpeg.exe'])

    def test_check_ffmpeg_rejects_gpl_buildconf(self):
        folder = fake_ffmpeg_dir(os.path.join(self.tmp.name, 'ff'))
        for flag in ('--enable-gpl', '--enable-nonfree', '--enable-libx264', '--enable-libx265'):
            with self.subTest(flag=flag):
                problems, _ = self.check(folder, StubRunner(buildconf=LGPL_BUILDCONF + f'    {flag}\n'))
                self.assertTrue(any(flag in p for p in problems), problems)

    def test_a_buildconf_that_prints_no_configuration_is_a_problem(self):
        # an ffmpeg.exe that printed nothing must not pass as "no forbidden flag found"
        problems, _ = self.check(fake_ffmpeg_dir(os.path.join(self.tmp.name, 'ff')), StubRunner(buildconf=''))
        self.assertTrue(problems)

    def test_the_licence_must_be_the_lesser_gpl(self):
        gpl = LGPL_L.replace('Lesser ', '').replace('version 2.1', 'version 2')
        problems, _ = self.check(fake_ffmpeg_dir(os.path.join(self.tmp.name, 'ff')), StubRunner(licence=gpl))
        self.assertTrue(any('Lesser' in p for p in problems), problems)

    def test_check_ffmpeg_rejects_mingw_runtime_import(self):
        for runtime in ('libwinpthread-1.dll', 'libgcc_s_seh-1.dll', 'libstdc++-6.dll', 'zlib1.dll'):
            with self.subTest(runtime=runtime):
                folder = fake_ffmpeg_dir(os.path.join(self.tmp.name, runtime),
                                         exe_imports=('KERNEL32.dll', 'msvcrt.dll', runtime))
                problems, _ = self.check(folder)
                self.assertTrue(any(runtime in p for p in problems), problems)

    def test_an_oversized_folder_is_a_problem(self):
        folder = fake_ffmpeg_dir(os.path.join(self.tmp.name, 'ff'),
                                 extra={'pad.bin': b'\0' * ci.FFMPEG_MAX_BYTES})
        problems, measured = self.check(folder)
        self.assertGreaterEqual(measured['bytes'], ci.FFMPEG_MAX_BYTES)
        self.assertTrue(any('MiB' in p for p in problems), problems)

    def test_a_missing_library_or_text_is_a_problem(self):
        for gone in ('avcodec-63.dll', 'swresample-7.dll', 'COPYING.LGPLv2.1', 'SOURCE.txt', 'CONFIGURE.txt'):
            with self.subTest(gone=gone):
                folder = fake_ffmpeg_dir(os.path.join(self.tmp.name, gone))
                os.remove(os.path.join(folder, gone))
                problems, _ = self.check(folder)
                self.assertTrue(problems, gone)

    def test_the_fixture_must_decode_to_its_length(self):
        folder = fake_ffmpeg_dir(os.path.join(self.tmp.name, 'ff'))
        self.assertEqual(self.check(folder, samples=96000 + 700)[0], [])
        problems, _ = self.check(folder, samples=48000)
        self.assertTrue(any('samples' in p for p in problems), problems)
        self.assertTrue(os.path.isfile(ci.FFMPEG_FIXTURE), 'the fixture the check decodes is committed')

    def test_no_run_checks_only_the_files(self):
        runner = StubRunner()
        problems, measured = ci.ffmpeg_problems(fake_ffmpeg_dir(os.path.join(self.tmp.name, 'ff')),
                                                runner=runner, decode=None, run_it=False)
        self.assertEqual((problems, runner.calls), ([], []))
        self.assertNotIn('samples', measured)


class FFmpegClips(unittest.TestCase):
    """#123: `ci.py check-ffmpeg` proves the built ffmpeg can WRITE a WAV and a FLAC clip, and that
    the clip keeps the source's sample rate and channels. The real cut runs with the system FFmpeg
    here (never skipped: a machine without one fails with the install hint); the build's own
    ffmpeg.exe runs the same code on the Windows runner."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    @staticmethod
    def system_ffmpeg():
        from whisperwriter.transcripts import media
        exe = media.ffmpeg_path()
        if exe is None:
            raise AssertionError('no ffmpeg found: install ffmpeg (docs/dev-setup.md), or set '
                                 f'{media.FFMPEG_ENV} to its path')
        return exe

    def stub_cut(self, rate_of=None, bits=16, frames_of=None, fail=None):
        """A `cut` that writes a marker file and an `info` that answers what the stub says."""
        facts = {}

        def cut(path, exe, fmt, out):
            if fail and fail in os.path.basename(path):
                from whisperwriter.transcripts import media
                raise media.MediaError('decode_failed', 'Unsupported codec')
            with open(out, 'wb') as f:
                f.write(b'x')
            facts[out] = os.path.basename(path)

        def info(out, fmt):
            name = facts[out]
            rate, channels = ci.FFMPEG_CLIP_SOURCES[name]
            rate = rate_of(name, fmt) if rate_of else rate
            frames = (frames_of(name, fmt) if frames_of else ci.FFMPEG_CLIP_LENGTH_S) * rate
            return rate, channels, bits, int(frames)
        return cut, info

    def test_a_real_ffmpeg_writes_both_formats_of_every_fixture_and_keeps_rate_and_channels(self):
        problems, results = ci.clip_problems(self.system_ffmpeg())
        self.assertEqual(problems, [])
        self.assertEqual(len(results), len(ci.FFMPEG_CLIP_SOURCES) * len(ci.FFMPEG_CLIP_FORMATS))
        self.assertEqual({(r[0], r[1]) for r in results},
                         {(n, f) for n in ci.FFMPEG_CLIP_SOURCES for f in ci.FFMPEG_CLIP_FORMATS})
        for name, _fmt, rate, channels, bits, seconds in results:
            self.assertEqual((rate, channels), ci.FFMPEG_CLIP_SOURCES[name])
            self.assertEqual(bits, 16)
            self.assertAlmostEqual(seconds, ci.FFMPEG_CLIP_LENGTH_S, delta=ci.FFMPEG_CLIP_TOLERANCE_S)

    def test_the_sources_really_have_the_rates_the_check_expects(self):
        """The table is the check's truth; the fixtures are what it is measured against."""
        import wave
        with wave.open(os.path.join(ci.FIXTURES_DIR, 'tones.wav'), 'rb') as w:
            self.assertEqual((w.getframerate(), w.getnchannels()), ci.FFMPEG_CLIP_SOURCES['tones.wav'])
        self.assertEqual(len({rate for rate, _ in ci.FFMPEG_CLIP_SOURCES.values()}), 3,
                         'three different rates: a resample to one rate cannot pass')

    def test_a_clean_answer_passes_with_the_stub(self):
        cut, info = self.stub_cut()
        problems, results = ci.clip_problems('ffmpeg.exe', cut=cut, info=info)
        self.assertEqual((problems, len(results)), ([], 6))

    def test_a_resample_to_another_rate_is_a_problem(self):
        cut, info = self.stub_cut(rate_of=lambda name, fmt: 16000)
        problems, _ = ci.clip_problems('ffmpeg.exe', cut=cut, info=info)
        self.assertEqual(len(problems), 6, problems)
        self.assertTrue(all('must keep both' in p for p in problems), problems)

    def test_only_the_flac_that_changed_the_rate_is_named(self):
        cut, info = self.stub_cut(rate_of=lambda name, fmt: 44100 if fmt == 'flac' else
                                  ci.FFMPEG_CLIP_SOURCES[name][0])
        problems, _ = ci.clip_problems('ffmpeg.exe', cut=cut, info=info)
        self.assertEqual(sorted(p.split(':')[0] for p in problems),
                         ['tones.mkv -> flac', 'tones.wav -> flac'],
                         'tones.mp4 is 44.1 kHz already; the WAV clips were not touched')

    def test_a_clip_that_is_not_16_bit_or_the_wrong_length_is_a_problem(self):
        cut, info = self.stub_cut(bits=24)
        self.assertTrue(any('24-bit' in p for p in ci.clip_problems('f', cut=cut, info=info)[0]))
        cut, info = self.stub_cut(frames_of=lambda name, fmt: 0.5)
        self.assertTrue(any('0.500 s long' in p for p in ci.clip_problems('f', cut=cut, info=info)[0]))

    def test_a_build_that_cannot_write_a_format_names_the_source_and_the_format(self):
        cut, info = self.stub_cut(fail='tones.mp4')
        problems, results = ci.clip_problems('ffmpeg.exe', cut=cut, info=info)
        self.assertEqual(sorted(p.split(':')[0] for p in problems),
                         ['tones.mp4 -> flac', 'tones.mp4 -> wav'])
        self.assertIn('Unsupported codec', problems[0])
        self.assertEqual(len(results), 4, 'the others were still checked')

    def test_a_file_that_is_not_a_wav_or_a_flac_cannot_be_read_back(self):
        path = os.path.join(self.tmp.name, 'x')
        with open(path, 'wb') as f:
            f.write(b'not audio at all' * 5)
        for fmt in ('wav', 'flac'):
            with self.subTest(fmt=fmt), self.assertRaises(ValueError):
                ci.audio_file_info(path, fmt)

    def test_check_ffmpeg_fails_when_the_clips_do(self):
        folder = fake_ffmpeg_dir(os.path.join(self.tmp.name, 'ff'))
        bad = (['tones.mp4 -> wav: decode_failed: no muxer'], [])
        problems, _ = ci.ffmpeg_problems(folder, runner=StubRunner(), decode=lambda exe: 96000,
                                         clips=lambda exe: bad)
        self.assertEqual(problems, bad[0])

    def test_the_file_only_check_runs_no_clip(self):
        called = []
        problems, measured = ci.ffmpeg_problems(
            fake_ffmpeg_dir(os.path.join(self.tmp.name, 'ff')), runner=StubRunner(), run_it=False,
            clips=lambda exe: called.append(exe) or ([], []))
        self.assertEqual((problems, called), ([], []))
        self.assertNotIn('clips', measured)


class DecodeFixtures(unittest.TestCase):
    """`ci.py decode-fixtures`: the staged ffmpeg.exe, on the real Windows runner, decodes every
    media fixture through media.decode_to_pcm, also from a folder named with Chinese characters
    and spaces (Review Focus 2), and reports a file without audio as no_audio."""

    def fake_decode(self, answers):
        from whisperwriter.transcripts import media
        seen = []

        def decode(path, exe):
            seen.append(path)
            answer = answers.get(os.path.basename(path), ci.FFMPEG_FIXTURE_SAMPLES)
            if isinstance(answer, str):
                raise media.MediaError(answer, 'stub')
            return answer
        return decode, seen

    def test_every_fixture_is_decoded_and_a_clean_run_passes(self):
        decode, seen = self.fake_decode({'video-no-audio.mp4': 'no_audio'})
        problems, results = ci.fixture_decode_problems('ffmpeg.exe', decode=decode)
        self.assertEqual(problems, [])
        names = sorted(os.path.basename(p) for p in seen)
        on_disk = sorted(n for n in os.listdir(ci.FIXTURES_DIR) if not n.startswith('.'))
        self.assertGreaterEqual(len(on_disk), 9, 'control: the fixtures were listed')
        for name in on_disk:
            self.assertIn(name, names)
        non_ascii = [p for p in seen if re.search('[^\x00-\x7f]', p) and ' ' in os.path.basename(os.path.dirname(p))]
        self.assertEqual(len(non_ascii), 1, seen)
        self.assertEqual(len(results), len(seen))

    def test_a_wrong_count_a_failure_or_audio_where_there_is_none_is_a_problem(self):
        for answers in ({'tones.ogg': 1000}, {'tones.mkv': 'decode_failed'},
                        {'video-no-audio.mp4': ci.FFMPEG_FIXTURE_SAMPLES}):
            with self.subTest(answers=answers):
                if 'video-no-audio.mp4' not in answers:
                    answers = dict(answers, **{'video-no-audio.mp4': 'no_audio'})
                decode, _ = self.fake_decode(answers)
                problems, _ = ci.fixture_decode_problems('ffmpeg.exe', decode=decode)
                self.assertEqual(len(problems), 1, problems)

    def test_the_workflow_decodes_with_the_staged_ffmpeg_on_windows(self):
        import yaml
        with open(os.path.join(REPO, '.github', 'workflows', 'windows-msi.yml'), encoding='utf-8') as f:
            steps = yaml.safe_load(f)['jobs']['msi']['steps']
        names = [s.get('name', '') for s in steps]
        i = next(i for i, n in enumerate(names) if n.startswith('Smoke - the staged FFmpeg decodes'))
        self.assertIn('ci.py decode-fixtures build/stage/ffmpeg/ffmpeg.exe', steps[i]['run'])
        self.assertGreater(i, names.index('Stage q8_0'))
        self.assertNotIn('if', steps[i])


class FFmpegBuildScript(unittest.TestCase):
    """packaging/windows/build-ffmpeg.sh: the configure line is the licence's single source."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(REPO, 'packaging', 'windows', 'build-ffmpeg.sh'), encoding='utf-8') as f:
            cls.text = f.read()
        cls.configure = cls.text.split('configure_args=(', 1)[1].split('\n)', 1)[0].split()

    def test_lgpl_decode_only_shared(self):
        for flag in ('--disable-gpl', '--disable-nonfree', '--enable-shared', '--disable-static',
                     '--disable-everything', '--disable-autodetect', '--disable-network',
                     '--enable-muxer=pcm_s16le,wav,flac', '--enable-encoder=pcm_s16le,flac'):
            self.assertIn(flag, self.configure)
        for flag in self.configure:
            self.assertFalse(flag.startswith(('--enable-gpl', '--enable-nonfree', '--enable-version3',
                                              '--enable-lib')), flag)

    def flags(self, name):
        """The comma-separated values of every `--enable-<name>=` option."""
        values = []
        for flag in self.configure:
            if flag.startswith(f'--enable-{name}='):
                values.extend(flag.split('=', 1)[1].split(','))
        return values

    def test_it_can_write_the_wav_and_flac_clips_of_each_transcript_segment(self):
        """#123: the exporter's two formats, and nothing else it did not ask for."""
        self.assertEqual(sorted(self.flags('muxer')), ['flac', 'pcm_s16le', 'wav'])
        self.assertEqual(sorted(self.flags('encoder')), ['flac', 'pcm_s16le'])

    def test_every_format_the_exporter_offers_has_its_encoder_and_muxer_in_the_build(self):
        from whisperwriter.transcripts import media
        for fmt, (encoder, muxer) in media.CLIP_FORMATS.items():
            with self.subTest(fmt=fmt):
                self.assertIn(encoder, self.flags('encoder'))
                self.assertIn(muxer, self.flags('muxer'))

    def test_the_conversion_to_16_bit_has_its_filters(self):
        """`-sample_fmt s16` inserts aresample / aformat; without them FLAC from a float decode fails."""
        for name in ('aresample', 'aformat'):
            self.assertIn(name, self.flags('filter'))

    def test_still_no_external_library_and_no_video_or_lossy_encoder(self):
        for flag in self.configure:
            self.assertFalse(flag.startswith('--enable-lib'), flag)
        for lossy in ('libmp3lame', 'aac', 'libx264', 'libx265', 'libopus', 'libvorbis', 'h264',
                      'mpeg4', 'png', 'mjpeg'):
            self.assertNotIn(lossy, self.flags('encoder'))

    def test_the_tarball_is_checked_before_it_is_unpacked(self):
        self.assertLess(self.text.index('sha256sum -c'), self.text.index('tar -C'))

    def test_an_option_configure_ignores_fails_the_build(self):
        self.assertIn("grep -n 'did not match anything'", self.text)


class FFmpegWorkflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import yaml
        with open(os.path.join(REPO, '.github', 'workflows', 'windows-msi.yml'), encoding='utf-8') as f:
            cls.workflow = yaml.safe_load(f)
        cls.jobs = cls.workflow['jobs']
        cls.msi_steps = cls.jobs['msi']['steps']

    def msi_step(self, prefix):
        found = [s for s in self.msi_steps if s.get('name', '').startswith(prefix)]
        self.assertEqual(len(found), 1, prefix)
        return found[0]

    def msi_index(self, prefix):
        return next(i for i, s in enumerate(self.msi_steps) if s.get('name', '').startswith(prefix))

    def test_the_version_and_tarball_hash_are_pinned(self):
        env = self.workflow['env']
        self.assertRegex(str(env['FFMPEG_VERSION']), r'^\d+\.\d+(\.\d+)?$')
        self.assertRegex(env['FFMPEG_SHA256'], r'^[0-9a-f]{64}$')

    def test_the_ffmpeg_job_cross_builds_on_ubuntu_cached_and_uploads(self):
        job = self.jobs['ffmpeg']
        self.assertTrue(job['runs-on'].startswith('ubuntu-'))
        steps = job['steps']
        text = '\n'.join(str(s.get('run', '')) + str(s.get('with', '')) + str(s.get('uses', '')) for s in steps)
        self.assertIn('mingw-w64', text)
        self.assertIn('build-ffmpeg.sh --version "$FFMPEG_VERSION" --sha256 "$FFMPEG_SHA256" --out ffmpeg-out', text)
        self.assertIn("ffmpeg-${{ env.FFMPEG_VERSION }}-${{ hashFiles('packaging/windows/build-ffmpeg.sh') }}", text)
        self.assertIn('ci.py check-ffmpeg --no-run ffmpeg-out', text)
        for s in steps:
            if 'uses' in s:
                self.assertRegex(s['uses'], r'@[0-9a-f]{40}$', 'actions pinned by commit')

    def test_the_msi_job_gets_the_build_and_checks_it_before_staging(self):
        self.assertEqual(self.jobs['msi']['needs'], ['milestone-gate', 'ffmpeg'])   # the gate: tests/test_release_milestone.py
        get = self.msi_step('Download the FFmpeg build')
        self.assertRegex(get['uses'], r'^actions/download-artifact@[0-9a-f]{40}$')
        self.assertIn('ci.py check-ffmpeg ffmpeg-out', self.msi_step('Check the bundled FFmpeg')['run'])
        self.assertLess(self.msi_index('Download the FFmpeg build'), self.msi_index('Third-party notices'))
        self.assertLess(self.msi_index('Check the bundled FFmpeg'), self.msi_index('Stage q8_0'))
        self.assertIn('--ffmpeg-dir ffmpeg-out', self.msi_step('Third-party notices')['run'])

    def test_every_stage_carries_the_ffmpeg_build(self):
        stages = [line for s in self.msi_steps for line in str(s.get('run', '')).splitlines()
                  if 'ci.py stage ' in line]
        self.assertEqual(len(stages), 3, 'control: q8_0, app-only, f16')
        for line in stages:
            self.assertIn('--ffmpeg ffmpeg-out', line)


# what PyInstaller 6.22.3's bootloader/src/pyi_exception_dialog.c has around the icon (#148)
DIALOG_SOURCE = '''    /* Load the icon; LoadIconMetric() gives modern icon, but requires
     * Microsoft.Windows.Common-Controls version='6.0.0.0' dependency
     * in the manifest. */
#if 0
    dialog->hErrorIcon = LoadIconW(NULL, IDI_ERROR);
#else
    LoadIconMetric(NULL, IDI_ERROR, LIM_LARGE, &dialog->hErrorIcon);
#endif

    /*
     * Create UI controls
'''
# the imports of PyInstaller 6.22.3's runw.exe (and of WhisperNib.exe 0.3.4), and of its run.exe
WINDOWED_IMPORTS = ('USER32.dll', 'COMCTL32.dll', 'KERNEL32.dll', 'ADVAPI32.dll', 'GDI32.dll')
CONSOLE_IMPORTS = ('USER32.dll', 'KERNEL32.dll', 'ADVAPI32.dll')


class BootloaderWithoutComctl32(unittest.TestCase):
    """#148: the launcher must not import COMCTL32 (ordinal 380, LoadIconMetric)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def pe(self, name, imports=(), delay_imports=()):
        path = os.path.join(self.tmp.name, 'pe', name)
        write(path, fake_pe_imports(imports, delay_imports))
        return path

    def run_main(self, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                ci.main(argv)
            except SystemExit as e:
                return e.code, out.getvalue()
        return 0, out.getvalue()

    def test_a_launcher_importing_comctl32_fails(self):
        code, out = self.run_main(['check-no-comctl32', self.pe('WhisperNib.exe', WINDOWED_IMPORTS)])
        self.assertEqual(code, 1)
        self.assertIn('imports COMCTL32.dll', out)
        self.assertIn('USER32.dll, COMCTL32.dll, KERNEL32.dll', out, 'prints what it read')

    def test_a_launcher_without_comctl32_passes(self):
        code, out = self.run_main(['check-no-comctl32', self.pe('WhisperNib.exe', CONSOLE_IMPORTS + ('GDI32.dll',))])
        self.assertEqual(code, 0, out)
        self.assertIn('ok: 1 file(s), none imports COMCTL32', out)

    def test_a_delay_loaded_or_lowercase_comctl32_also_fails(self):
        delayed = self.pe('delayed.exe', CONSOLE_IMPORTS, delay_imports=('COMCTL32.dll',))
        lower = self.pe('lower.exe', ('comctl32.dll',))
        problems, measured = ci.comctl32_problems([delayed, lower])
        self.assertEqual(len(problems), 2, problems)
        self.assertEqual(measured[delayed][-1], 'COMCTL32.dll', 'control: the delay-load table was read')

    def test_one_bad_file_among_several_fails_and_names_it(self):
        good = self.pe('run.exe', CONSOLE_IMPORTS)
        bad = self.pe('runw.exe', WINDOWED_IMPORTS)
        code, out = self.run_main(['check-no-comctl32', good, bad])
        self.assertEqual(code, 1)
        self.assertIn(f'{bad} imports COMCTL32.dll', out)
        self.assertNotIn(f'{good} imports COMCTL32.dll', out)

    def test_a_file_that_is_no_pe_image_fails(self):
        path = os.path.join(self.tmp.name, 'not.exe')
        write(path, b'not a PE file' * 10)
        code, _out = self.run_main(['check-no-comctl32', path])
        self.assertEqual(code, 1)
        code, _out = self.run_main(['check-no-comctl32', os.path.join(self.tmp.name, 'missing.exe')])
        self.assertEqual(code, 1)

    def sdist(self, source=DIALOG_SOURCE, version='6.22.3', built=None, newline='\n'):
        """A stand-in for the unpacked sdist: PKG-INFO, the dialog source, and the four
        bootloaders (`built`: name -> imports; default the prebuilt ones of the sdist)."""
        src = os.path.join(self.tmp.name, f'pyinstaller-{version}')
        write(os.path.join(src, 'PKG-INFO'), f'Metadata-Version: 2.4\nName: pyinstaller\nVersion: {version}\n'.encode())
        write(os.path.join(src, ci.BOOTLOADER_SOURCE), source.replace('\n', newline).encode())
        if built is None:
            built = {'run.exe': CONSOLE_IMPORTS, 'run_d.exe': CONSOLE_IMPORTS,
                     'runw.exe': WINDOWED_IMPORTS, 'runw_d.exe': WINDOWED_IMPORTS}
        for name, imports in built.items():
            write(os.path.join(src, ci.BOOTLOADER_DIR, name), fake_pe_imports(imports))
        return src

    def dialog_source(self, src):
        with open(os.path.join(src, ci.BOOTLOADER_SOURCE), encoding='utf-8', newline='') as f:
            return f.read()

    def test_the_patch_replaces_loadiconmetric_and_removes_the_prebuilt_bootloaders(self):
        src = self.sdist()
        code, out = self.run_main(['patch-bootloader', src])
        self.assertEqual(code, 0, out)
        text = self.dialog_source(src)
        self.assertNotIn('LoadIconMetric(NULL', text)
        self.assertIn('    dialog->hErrorIcon = LoadIconW(NULL, IDI_ERROR);\n\n    /*', text)
        self.assertNotIn('#if 0', text)
        self.assertIn('LoadIconMetric() gives modern icon', text, 'the comment above is kept')
        self.assertEqual(os.listdir(os.path.join(src, ci.BOOTLOADER_DIR)), [])

    def test_the_patch_keeps_crlf_line_ends(self):
        src = self.sdist(newline='\r\n')
        self.assertEqual(self.run_main(['patch-bootloader', src])[0], 0)
        text = self.dialog_source(src)
        self.assertIn('LoadIconW(NULL, IDI_ERROR);\r\n', text)
        self.assertNotIn('LoadIconMetric(NULL', text)
        self.assertEqual(text.count('\n'), text.count('\r\n'))

    def test_a_changed_source_is_not_patched_blindly(self):
        for source in (DIALOG_SOURCE.replace('LIM_LARGE', 'LIM_SMALL'), DIALOG_SOURCE + DIALOG_SOURCE):
            src = self.sdist(source)
            code, out = self.run_main(['patch-bootloader', src])
            self.assertEqual(code, 1, out)
            self.assertEqual(self.dialog_source(src), source, 'left as it was')
        src = self.sdist()
        self.assertEqual(self.run_main(['patch-bootloader', src])[0], 0)
        self.assertEqual(self.run_main(['patch-bootloader', src])[0], 1, 'a second patch finds nothing')

    def test_install_copies_the_built_bootloaders(self):
        clean = {name: CONSOLE_IMPORTS for name in ci.BOOTLOADER_EXES}
        src = self.sdist(built=clean)
        dest = os.path.join(self.tmp.name, 'site', 'Windows-64bit-intel')
        for name in ci.BOOTLOADER_EXES:
            write(os.path.join(dest, name), fake_pe_imports(WINDOWED_IMPORTS))
        with contextlib.redirect_stdout(io.StringIO()):
            ci.install_bootloader(src, dest, installed_version='6.22.3')
        problems, measured = ci.comctl32_problems([os.path.join(dest, n) for n in ci.BOOTLOADER_EXES])
        self.assertEqual(problems, [])
        self.assertEqual(len(measured), 4)

    def test_install_refuses_comctl32_another_version_or_a_missing_build(self):
        dest = os.path.join(self.tmp.name, 'site', 'Windows-64bit-intel')
        write(os.path.join(dest, 'runw.exe'), b'wheel')
        clean = {name: CONSOLE_IMPORTS for name in ci.BOOTLOADER_EXES}
        cases = [self.sdist(),                                                    # the prebuilt runw.exe
                 self.sdist(built=clean, version='6.22.2'),                       # another version
                 self.sdist(built={n: CONSOLE_IMPORTS for n in ci.BOOTLOADER_EXES[:3]})]   # no runw_d.exe
        for src in cases:
            with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
                ci.install_bootloader(src, dest, installed_version='6.22.3')
            with open(os.path.join(dest, 'runw.exe'), 'rb') as f:
                self.assertEqual(f.read(), b'wheel', 'nothing copied')

    def test_the_workflow_builds_from_the_pinned_sdist_and_checks_the_launcher(self):
        import yaml
        with open(os.path.join(REPO, '.github', 'workflows', 'windows-msi.yml'), encoding='utf-8') as f:
            workflow = yaml.safe_load(f)
        env = workflow['env']
        with open(os.path.join(REPO, 'packaging', 'windows', 'requirements.txt'), encoding='utf-8') as f:
            requirements = f.read()
        pin = re.search(r'^pyinstaller==(\S+) ;.*?(?=^\S)', requirements, re.M | re.S)
        self.assertIsNotNone(pin, 'control: requirements.txt pins pyinstaller')
        self.assertEqual(str(env['PYINSTALLER_VERSION']), pin.group(1))
        self.assertRegex(env['PYINSTALLER_SDIST_SHA256'], r'^[0-9a-f]{64}$')
        self.assertIn(f'--hash=sha256:{env["PYINSTALLER_SDIST_SHA256"]}', pin.group(0))
        steps = workflow['jobs']['msi']['steps']
        names = [s.get('name', '') for s in steps]
        build = names.index("Build PyInstaller's bootloader without COMCTL32 (#148)")
        check = names.index('Check the launcher imports no COMCTL32 (#148)')
        freeze = names.index('Freeze the app (PyInstaller)')
        install = names.index('Install the bootloader without COMCTL32 (#148)')
        self.assertLess(names.index('Install Python dependencies (hash-locked)'), build)
        self.assertLess(build, install)
        self.assertLess(install, freeze)
        # built or restored from the cache, it is installed (and checked) on every run
        self.assertEqual(steps[build]['if'], "steps.bl.outputs.cache-hit != 'true'")
        self.assertNotIn('if', steps[install])
        self.assertIn('ci.py install-bootloader bootloader-out', steps[install]['run'])
        self.assertEqual(check, freeze + 1)
        run = steps[build]['run']
        for part in ('Get-FileHash -Algorithm SHA256', '$env:PYINSTALLER_SDIST_SHA256',
                     'ci.py patch-bootloader $src', 'python ./waf all', 'ci.py keep-bootloader $src bootloader-out'):
            self.assertIn(part, run)
        self.assertLess(run.index('Get-FileHash'), run.index('tar -xzf'))
        self.assertLess(run.index('patch-bootloader'), run.index('waf all'))
        self.assertIn('ci.py check-no-comctl32 build/dist/WhisperNib/' + ci.APP_EXE, steps[check]['run'])


if __name__ == '__main__':
    unittest.main()
