# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#6: the upgrade from the previous PUBLIC release (packaging/windows/ci.py previous-upgrade-test).

Run:  python -m unittest tests.test_ci_previous_upgrade

What runs here is the platform-neutral part: which release is "the previous one" and what happens
when there is none, the download and its verification, and the order and the assertions of the
whole arm against a simulated Windows Installer (a fake msiexec that creates and removes files in
a temporary LOCALAPPDATA, with knobs that make an upgrade go wrong). Only CI proves the real
msiexec, the registry and the program itself.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import hashlib
import io
import os
import re
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))
sys.dont_write_bytecode = True

import ci  # noqa: E402
import first_install_ci  # noqa: E402

from whisperwriter import models  # noqa: E402


def quiet(fn, *args, **kwargs):
    with contextlib.redirect_stdout(io.StringIO()):
        return fn(*args, **kwargs)


ADAPTER = b'fake preview adapter'       # #208: its digest is the pinned one in these tests


def setUpModule():
    pins = {models.NEWEST.key: ('a-tag', hashlib.sha256(ADAPTER).hexdigest())}
    patcher = mock.patch.dict(ci.ADAPTER_PINS, pins)
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


def release(version, prerelease=False, draft=False, assets=True, tag=None):
    names = [ci.msi_name(version, ci.APP_VARIANT), ci.msi_name(version, ci.FULL_VARIANT),
             models.SUMS_FILE] if assets else []
    return {'tag_name': tag or f'win-v{version}', 'prerelease': prerelease, 'draft': draft,
            'assets': [{'name': n, 'state': 'uploaded'} for n in names]}


MODELS_RELEASE = {'tag_name': models.MODELS_TAG, 'prerelease': False, 'draft': False, 'assets': []}


class PickPrevious(unittest.TestCase):
    """Which release a build upgrades from, and the rule when there is none."""

    def pick(self, version, releases):
        return quiet(ci.pick_previous, version, releases)

    def test_it_is_the_newest_final_release_older_than_the_build(self):
        releases = [release('0.2.2'), release('0.3.0'), release('0.2.9'), MODELS_RELEASE, release('0.2.5')]
        for version, want in (('0.3.1', '0.3.0'), ('0.3.0', '0.2.9'), ('0.2.10', '0.2.9'),
                              ('0.2.6-rc.1', '0.2.5'), ('0.2.3', '0.2.2')):
            with self.subTest(version=version):
                previous, note = self.pick(version, releases)
                self.assertEqual(previous.version, want)
                self.assertEqual(previous.tag, f'win-v{want}')
                self.assertIsNone(note)

    def test_a_release_candidate_of_the_build_is_older_than_its_final_and_never_the_previous_one(self):
        # 0.2.3-rc.1 builds against 0.2.2; the finished 0.2.3 is newer than the rc, so it is not it
        previous, _ = self.pick('0.2.3-rc.1', [release('0.2.2'), release('0.2.3')])
        self.assertEqual(previous.version, '0.2.2')
        previous, _ = self.pick('0.2.3', [release('0.2.2'), release('0.2.3-rc.2', tag='win-v0.2.3-rc.2')])
        self.assertEqual(previous.version, '0.2.2', 'an -rc tag is never the previous public release')

    def test_a_draft_or_a_pre_release_is_not_a_public_release(self):
        releases = [release('0.2.2'), release('0.2.4', prerelease=True), release('0.2.5', draft=True)]
        previous, _ = self.pick('0.3.0', releases)
        self.assertEqual(previous.version, '0.2.2')

    def test_other_tags_are_ignored(self):
        previous, _ = self.pick('0.3.0', [release('0.2.2'), release('0.2.9', tag='models-r32'),
                                          release('0.2.9', tag='v0.2.9-beta'), release('0.2.9', tag='v1.0'),
                                          release('0.2.9', tag='win-v0.2.9-beta')])
        self.assertEqual(previous.version, '0.2.2')

    def test_a_v_release_is_a_release_too_and_is_ordered_with_the_win_v_ones(self):
        # #32: win-v0.2.4 < v0.3.0 < v0.3.1, whatever the prefix
        releases = [release('0.2.4'), release('0.3.0', tag='v0.3.0'), release('0.3.1', tag='v0.3.1')]
        for version, want, tag in (('0.3.0', '0.2.4', 'win-v0.2.4'), ('0.3.1', '0.3.0', 'v0.3.0'),
                                   ('0.3.2', '0.3.1', 'v0.3.1'), ('0.3.1-rc.1', '0.3.0', 'v0.3.0')):
            with self.subTest(version=version):
                previous, note = self.pick(version, releases)
                self.assertEqual((previous.version, previous.tag), (want, tag))
                self.assertIsNone(note)

    def test_a_v_rc_is_never_the_previous_release(self):
        previous, _ = self.pick('0.3.0', [release('0.2.4'), release('0.3.0-rc.2', tag='v0.3.0-rc.2'),
                                          release('0.3.0-rc.1', tag='win-v0.3.0-rc.1')])
        self.assertEqual(previous.version, '0.2.4')

    def test_with_both_tags_of_a_version_the_v_release_is_the_previous_one(self):
        # the win-v mirror holds only what the old updaters fetch (no full MSI): taking it would
        # fail the step for a reason that is not an upgrade problem
        mirror = release('0.3.0')
        mirror['assets'] = [a for a in mirror['assets'] if 'q8_0' not in a['name']]
        v = release('0.3.0', tag='v0.3.0')
        for listing in ([v, mirror], [mirror, v]):
            previous, _ = self.pick('0.3.1', listing)
            self.assertEqual(previous.tag, 'v0.3.0')
            self.assertIn('WhisperNib-0.3.0-q8_0.msi', {a['name'] for a in previous.assets})

    def test_a_version_with_only_its_mirror_still_works(self):
        previous, _ = self.pick('0.3.1', [release('0.3.0')])
        self.assertEqual(previous.tag, 'win-v0.3.0')

    def test_the_assets_of_the_release_come_with_it(self):
        previous, _ = self.pick('0.3.0', [release('0.2.2')])
        self.assertEqual({a['name'] for a in previous.assets},
                         {'WhisperNib-0.2.2-app.msi', 'WhisperNib-0.2.2-q8_0.msi', 'SHA256SUMS.txt'})

    def test_the_first_public_release_has_no_previous_one_and_that_is_not_a_failure(self):
        for version in ('0.2.2', '0.2.2-rc.1', '0.2.2-rc.7'):
            for releases in ([], [MODELS_RELEASE], [release('0.2.2')]):
                with self.subTest(version=version, releases=len(releases)):
                    previous, note = self.pick(version, releases)
                    self.assertIsNone(previous)
                    self.assertIn('first public release', note)

    def test_a_build_below_the_first_public_release_is_not_this_steps_business(self):
        # the default version of a manual run is 0.0.<run number>
        for version in ('0.0.57', '0.1.4', '0.2.1', '0.2.1-rc.3'):
            with self.subTest(version=version):
                previous, note = self.pick(version, [release('0.2.2')])
                self.assertIsNone(previous)
                self.assertIn('below the first public release', note)

    def test_no_previous_release_fails_for_every_later_build(self):
        # THE rule of #6: a missing release is a failure, not a pass
        for version in ('0.2.3', '0.2.3-rc.1', '0.3.0', '1.0.0'):
            for label, releases in (('none at all', []),
                                    ('only the models release', [MODELS_RELEASE]),
                                    ('only a newer one', [release('9.9.9')]),
                                    ('only itself, or its final', [release(version.split('-')[0])])):
                with self.subTest(version=version, releases=label), self.assertRaises(SystemExit):
                    self.pick(version, releases)

    def test_the_failure_says_what_held_the_previous_release_back(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            ci.pick_previous('0.2.3', [release('0.2.2', prerelease=True)])
        self.assertIn('win-v0.2.2', out.getvalue())
        self.assertIn('pre-release', out.getvalue())

    def test_a_bad_version_is_refused(self):
        for version in ('', '0.2', 'v0.2.2', '0.2.2-beta.1', '0.2.2-rc'):
            with self.subTest(version=version), self.assertRaises(SystemExit):
                self.pick(version, [])

    def test_the_numeric_msi_version(self):
        self.assertEqual(ci.numeric_version('0.2.3-rc.4'), '0.2.3')
        self.assertEqual(ci.numeric_version('0.2.3'), '0.2.3')

    def test_the_first_public_release_constant_is_what_the_wix_file_calls_the_first_nib_version(self):
        self.assertEqual('.'.join(map(str, ci.FIRST_PUBLIC_VERSION)), ci.FIRST_NIB_VERSION)


class Listing(unittest.TestCase):
    def test_pages_of_gh_api_are_flattened(self):
        text = '[{"tag_name": "a"}, {"tag_name": "b"}]\n[{"tag_name": "c"}]\n'
        self.assertEqual([r['tag_name'] for r in ci.parse_json_pages(text)], ['a', 'b', 'c'])
        self.assertEqual(ci.parse_json_pages('[]'), [])
        self.assertEqual(ci.parse_json_pages(''), [])

    def test_the_listing_asks_the_api_for_every_page(self):
        seen = []

        def runner(cmd, **kw):
            seen.append(cmd)
            return mock.Mock(stdout='[{"tag_name": "win-v0.2.2"}]')
        got = quiet(ci.list_releases, 'o/r', runner=runner)
        self.assertEqual(got, [{'tag_name': 'win-v0.2.2'}])
        self.assertEqual(seen[0][:2], ['gh', 'api'])
        self.assertIn('repos/o/r/releases?per_page=100', seen[0])
        self.assertIn('--paginate', seen[0])


class Download(unittest.TestCase):
    def previous(self, **kw):
        return ci.Previous('0.2.2', 'win-v0.2.2', release('0.2.2', **kw)['assets'])

    def test_a_previous_release_without_its_msis_is_a_failure_not_a_reason_to_go_older(self):
        quiet(ci.check_previous_assets, self.previous())
        for dropped in ('WhisperNib-0.2.2-app.msi', 'WhisperNib-0.2.2-q8_0.msi', 'SHA256SUMS.txt'):
            prev = self.previous()
            prev = prev._replace(assets=[a for a in prev.assets if a['name'] != dropped])
            with self.subTest(dropped=dropped), self.assertRaises(SystemExit):
                quiet(ci.check_previous_assets, prev)
        starting = self.previous()._replace(assets=[dict(a, state='starter') for a in self.previous().assets])
        with self.assertRaises(SystemExit):
            quiet(ci.check_previous_assets, starting)

    def fake_gh(self, tamper=False, leave_out=()):
        calls = []

        def runner(cmd, check=False, **kw):
            calls.append(cmd)
            out = cmd[cmd.index('-D') + 1]
            files = {'WhisperNib-0.2.2-app.msi': b'app bytes', 'WhisperNib-0.2.2-q8_0.msi': b'full bytes'}
            lines = []
            for name, data in files.items():
                lines.append(f'{hashlib.sha256(data).hexdigest()}  {name}')
                if name not in leave_out:
                    with open(os.path.join(out, name), 'wb') as f:
                        f.write(data + (b'!' if tamper and name.endswith('app.msi') else b''))
            with open(os.path.join(out, models.SUMS_FILE), 'w') as f:
                f.write('\n'.join(lines) + '\n')
        return runner, calls

    def test_the_two_msis_and_the_sums_are_downloaded_by_exact_name_and_verified(self):
        runner, calls = self.fake_gh()
        with tempfile.TemporaryDirectory() as tmp:
            got = quiet(ci.download_previous, self.previous(), 'o/r', tmp, runner=runner)
            self.assertEqual({v: os.path.basename(p) for v, p in got.items()},
                             {'app': 'WhisperNib-0.2.2-app.msi', 'q8_0': 'WhisperNib-0.2.2-q8_0.msi'})
        cmd = calls[0]
        self.assertEqual(cmd[:4], ['gh', 'release', 'download', 'win-v0.2.2'])
        self.assertIn('o/r', cmd)
        patterns = [cmd[i + 1] for i, a in enumerate(cmd) if a == '-p']
        self.assertEqual(sorted(patterns), sorted(['SHA256SUMS.txt', 'WhisperNib-0.2.2-app.msi',
                                                   'WhisperNib-0.2.2-q8_0.msi']))

    def test_a_download_that_does_not_match_the_sums_fails(self):
        runner, _ = self.fake_gh(tamper=True)
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(SystemExit):
            quiet(ci.download_previous, self.previous(), 'o/r', tmp, runner=runner)

    def test_a_missing_download_fails(self):
        runner, _ = self.fake_gh(leave_out=('WhisperNib-0.2.2-q8_0.msi',))
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises((SystemExit, OSError)):
            quiet(ci.download_previous, self.previous(), 'o/r', tmp, runner=runner)


# --- the whole arm, against a simulated Windows Installer ---------------------------------------

class FakeWindows:
    """A machine for the arm: a fake msiexec that installs into a temporary LOCALAPPDATA, and the
    few Windows calls ci.py makes. `knobs` make a step go wrong, one way each."""

    CODE = '{00000000-0000-0000-0000-00000000000%d}'

    def __init__(self, root, **knobs):
        self.env = {'APPDATA': os.path.join(root, 'Roaming'), 'LOCALAPPDATA': os.path.join(root, 'Local')}
        for p in self.env.values():
            os.makedirs(p)
        self.knobs = knobs
        self.calls = []              # ('/i' | '/x', msi file name)
        self.products = []           # [(code, name)]
        self.versions = {}
        self.desktop = os.path.join(root, 'Desktop')
        os.makedirs(self.desktop)
        self.reg = {(first_install_ci.USER_SHELL_FOLDERS, 'Desktop'): self.desktop}
        self.serial = 0
        self.selftests = []          # (report name, load_only)
        self.shim_runs = 0
        self.by_hand = []            # MSIs opened with the full interface (#139)
        self.program = None          # the previous release's program while it runs
        self.compared = []           # (msiexec calls before it, package) of each package whose versions were read

    def file_versions(self, path):
        name = os.path.basename(path)
        self.compared.append((len(self.calls), name))
        back = self.knobs.get('library_goes_back') == re.search(r'-(app|q8_0)\.msi', name).group(1)
        new = '-0.2.2-' not in name
        return {f'{n}.dll': '1.0' if back and new and n == 5 else '2.0' for n in range(ci.MIN_VERSIONED_FILES)}

    # -- what msiexec does ----------------------------------------------------------------------
    def msiexec(self, *args, log):
        flag, path = args
        name = os.path.basename(path)
        self.calls.append((flag, name))
        m = re.fullmatch(r'WhisperNib-(\d+\.\d+\.\d+)(?:-rc\.\d+)?-(app|q8_0)\.msi', name)
        version, variant = m.group(1), m.group(2)
        local = self.env['LOCALAPPDATA']
        prog = os.path.join(local, 'Programs', ci.INSTALL_DIR_NAME)
        if flag == '/x':
            self.products.clear()
            self.remove_tree(prog)
            if os.path.isdir(os.path.join(local, 'Programs', ci.LEGACY_INSTALL_DIR_NAME)):
                self.remove_tree(os.path.join(local, 'Programs', ci.LEGACY_INSTALL_DIR_NAME))
            self.reg.pop((ci.APP_REG_KEY, ci.SHIM_MARKER_VALUE), None)
            self.remove_file(ci.start_menu(ci.SHORTCUT_NAME, self.env))
            if self.knobs.get('uninstall_leaves_exe'):
                self.write(os.path.join(prog, ci.APP_EXE))
            if self.knobs.get('uninstall_wipes_model'):
                self.remove_file(ci.model_in_folder('q8_0', self.env))
            return
        is_previous = version == self.knobs.get('previous', '0.2.2')
        side = self.knobs.get('side_by_side') or self.knobs.get('side_by_side_new_first')
        if not (side and not is_previous):
            self.products.clear()
        self.serial += 1
        code = self.CODE % self.serial
        if self.knobs.get('side_by_side_new_first') and not is_previous:
            self.products.insert(0, (code, f'{ci.APP_DISPLAY_PREFIX} ({variant})'))
        else:
            self.products.append((code, f'{ci.APP_DISPLAY_PREFIX} ({variant})'))
        self.versions[code] = '0.0.1' if self.knobs.get('wrong_version') and not is_previous else version
        self.write(os.path.join(prog, ci.APP_EXE))
        self.write(os.path.join(prog, 'whisper.cpp', 'whisper-server.exe'))
        self.write(os.path.join(prog, 'models', ci.VAD_NAME))
        self.write(os.path.join(prog, 'models', 'variant.txt'), (variant + '\n').encode())
        self.write(ci.start_menu(ci.SHORTCUT_NAME, self.env))
        model = ci.model_in_folder('q8_0', self.env)
        if variant == 'q8_0':
            self.write(model, b'm' * 64)
            # #208: this build's full MSI brings the preview adapter; the previous release's did not
            if not is_previous and not self.knobs.get('full_msi_lacks_adapter'):
                self.write(ci.adapter_in_folder(self.env), ADAPTER)
        elif self.knobs.get('app_msi_removes_model') and not is_previous:
            self.remove_file(model)
        if is_previous and self.knobs.get('previous_installs_shim'):
            self.write(ci.shim_path(self.env), b'MZ' + b'\0' * 1000)
            self.reg[(ci.APP_REG_KEY, ci.SHIM_MARKER_VALUE)] = 1
        elif not is_previous and self.knobs.get('upgrade_drops_shim'):
            self.remove_tree(os.path.join(local, 'Programs', ci.LEGACY_INSTALL_DIR_NAME))
        if not is_previous and self.knobs.get('upgrade_adds_shim'):
            self.write(ci.shim_path(self.env), b'MZ' + b'\0' * 1000)
            self.reg[(ci.APP_REG_KEY, ci.SHIM_MARKER_VALUE)] = 1
        if not is_previous and self.knobs.get('upgrade_wipes_data'):
            self.remove_file(ci.data_marker(self.env))
        if not is_previous and self.knobs.get('upgrade_moves_data'):
            self.write(os.path.join(self.env['APPDATA'], ci.app_paths.LEGACY_APP_DIR_NAME, 'config.yaml'))
        link = os.path.join(self.desktop, ci.SHORTCUT_NAME)
        if not is_previous and self.knobs.get('upgrade_makes_link') and not os.path.exists(link):
            self.write(link)
        if not is_previous and self.knobs.get('upgrade_removes_own_link'):
            self.remove_file(link)

    def run_by_hand(self, msi, label, shots, driver):
        self.msiexec('/i', msi, log=None)
        self.by_hand.append(os.path.basename(msi))
        text = first_install_ci.PROGRESS_UPDATING.format(version=ci.numeric_version(ci.VERSION_RE.search(msi).group(0)))
        seen = [('WhisperNib', first_install_ci.MSI_DIALOG, (('Static', text), (first_install_ci.PROGRESS_BAR, '')))]
        if self.knobs.get('update_shows_a_page'):
            seen.append((first_install_ci.PAGE_TITLE, first_install_ci.MSI_DIALOG, (('Button', first_install_ci.PAGE_INSTALL),)))
        if self.program is not None and not self.knobs.get('no_question_while_running'):
            driver.said.append(first_install_ci.IN_USE_TEXT)
            if not self.knobs.get('program_left_running'):
                self.program.poll.return_value = self.program.returncode = 0
        return 0, [] if self.knobs.get('update_shows_nothing') else seen

    def start_program(self):
        self.program = mock.Mock(returncode=None)
        self.program.poll.return_value = None
        return self.program

    def queued(self, operations, folder):
        return ['base_library.zip'] if self.knobs.get('running_queues_a_file') and self.by_hand[1:] else []

    @staticmethod
    def write(path, data=b'x'):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'wb') as f:
            f.write(data)

    @staticmethod
    def remove_file(path):
        if os.path.exists(path):
            os.remove(path)

    @staticmethod
    def remove_tree(path):
        import shutil
        shutil.rmtree(path, ignore_errors=True)

    # -- what the app reports -------------------------------------------------------------------
    def model_file(self):
        return os.path.basename(ci.model_in_folder('q8_0', self.env))

    def report(self, exe):
        return {'executable': exe, 'config_path': os.path.join(ci.data_folders(self.env)[0], 'config.yaml'),
                'model_file': self.model_file()}

    def run_selftest(self, exe, wav, report, extra=(), timeout=900, env=None):
        self.selftests.append((os.path.basename(report), '--load-only' in extra))
        rep = self.report(exe)
        if self.knobs.get('selftest_runs_old_exe'):
            rep['executable'] = ci.shim_path(self.env)
        return rep

    def run_through_shim(self, wav, report, load_only, timeout=600):
        self.shim_runs += 1
        self.selftests.append((os.path.basename(report), load_only))
        return self.report(ci.installed_exe(self.env))

    # -- the patches ------------------------------------------------------------------------------
    def patches(self):
        return [
            mock.patch.dict(os.environ, self.env),
            mock.patch.object(ci, 'msiexec', self.msiexec),
            mock.patch.object(ci, 'installed_products', lambda: list(self.products)),
            mock.patch.object(ci, 'installed_version', lambda code: self.versions[code]),
            mock.patch.object(ci, 'file_versions', self.file_versions),
            mock.patch.object(ci, 'read_hkcu', lambda key, name: self.reg.get((key, name))),
            mock.patch.object(ci, 'hkcu_key_exists', lambda key: any(k == key for k, _ in self.reg)),
            mock.patch.object(ci, 'run_selftest', self.run_selftest),
            mock.patch.object(ci, 'run_through_shim', self.run_through_shim),
            mock.patch.object(ci, 'check_selftest_report', lambda rep, **kw: self.checked.append(kw)),
            mock.patch.object(ci, 'expected_probe', lambda: 'probe'),
            mock.patch.object(first_install_ci, 'run_by_hand', self.run_by_hand),
            mock.patch.object(first_install_ci, 'start_program', self.start_program),
            mock.patch.object(first_install_ci.install_files, 'queued_here', self.queued),
        ]

    checked = None


def make_args(tmp, version='0.2.3', load_only=True):
    old = os.path.join(tmp, 'prev')
    os.makedirs(old, exist_ok=True)
    return mock.Mock(version=version, app_msi=os.path.join(tmp, 'out', f'WhisperNib-{version}-app.msi'),
                     full_msi=os.path.join(tmp, 'out', f'WhisperNib-{version}-q8_0.msi'), wav='jfk.wav',
                     log_dir=os.path.join(tmp, 'logs'), report_dir=os.path.join(tmp, 'logs'),
                     load_only=load_only, repo='o/r')


class TheWholeArm(unittest.TestCase):
    """cmd_previous_upgrade_test from the release list to the last uninstall."""

    def run_arm(self, version='0.2.3', releases=None, **knobs):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        win = FakeWindows(self.tmp.name, **knobs)
        win.checked = []
        args = make_args(self.tmp.name, version)
        listing = [release('0.2.2'), MODELS_RELEASE] if releases is None else releases
        prev_dir = os.path.join(self.tmp.name, 'prev')

        def download(previous, repo, out, runner=None):
            return {v: os.path.join(prev_dir, ci.msi_name(previous.version, v)) for v in (ci.APP_VARIANT, ci.FULL_VARIANT)}
        with contextlib.ExitStack() as stack:
            for p in win.patches():
                stack.enter_context(p)
            stack.enter_context(mock.patch.object(ci, 'list_releases', lambda repo: listing))
            stack.enter_context(mock.patch.object(ci, 'download_previous', download))
            quiet(ci.cmd_previous_upgrade_test, args)
        return win

    def test_the_happy_path_in_the_order_the_arm_documents(self):
        win = self.run_arm()
        self.assertEqual(win.calls, [
            ('/i', 'WhisperNib-0.2.2-q8_0.msi'), ('/i', 'WhisperNib-0.2.3-app.msi'),
            ('/i', 'WhisperNib-0.2.3-q8_0.msi'), ('/x', 'WhisperNib-0.2.3-q8_0.msi'),
            ('/i', 'WhisperNib-0.2.2-app.msi'), ('/i', 'WhisperNib-0.2.3-app.msi'),
            ('/x', 'WhisperNib-0.2.3-app.msi'),
            # by hand, then by hand with the program running (#139)
            *[('/i', 'WhisperNib-0.2.2-app.msi'), ('/i', 'WhisperNib-0.2.3-app.msi'),
              ('/x', 'WhisperNib-0.2.3-app.msi')] * 2])
        self.assertEqual(win.by_hand, ['WhisperNib-0.2.3-app.msi'] * 2)
        self.assertEqual(win.compared, [(0, f'WhisperNib-{version}-{variant}.msi') for variant in ('app', 'q8_0')
                                        for version in ('0.2.2', '0.2.3')], 'before anything is installed')
        self.assertEqual(win.products, [], 'the arm ends with nothing installed')
        self.assertEqual([name for name, _ in win.selftests],
                         ['selftest-previous-full-to-app.json', 'selftest-previous-app-to-full.json',
                          'selftest-previous-app-to-app.json'])
        self.assertTrue(all(load_only for _, load_only in win.selftests))
        self.assertEqual(win.shim_runs, 0, 'the previous release installed no shim: nothing to start through')
        # every upgrade is judged by the real report check, with the model rule and the version
        self.assertEqual(len(win.checked), 3)
        for kw in win.checked:
            self.assertEqual(kw['model_source'], 'models_dir')
            self.assertEqual(kw['version'], '0.2.3')
            self.assertTrue(kw['load_only'])
        self.assertEqual([kw['variant'] for kw in win.checked], ['app', 'q8_0', 'app'])

    def test_a_release_candidate_build_upgrades_the_same_way(self):
        win = self.run_arm(version='0.2.3-rc.1')
        self.assertEqual(win.calls[0], ('/i', 'WhisperNib-0.2.2-q8_0.msi'))
        self.assertEqual(win.checked[0]['version'], '0.2.3-rc.1')

    def test_the_model_and_the_data_survive_the_whole_arm(self):
        win = self.run_arm()
        self.assertTrue(os.path.isfile(ci.model_in_folder('q8_0', win.env)))
        self.assertTrue(os.path.isfile(ci.data_marker(win.env)))
        self.assertFalse(os.path.exists(ci.install_dir(win.env)))

    def test_no_previous_release_fails_and_installs_nothing(self):
        for releases in ([], [MODELS_RELEASE], [release('0.2.2', prerelease=True)]):
            with self.subTest(releases=len(releases)), self.assertRaises(SystemExit):
                self.run_arm(releases=releases)

    def test_the_first_public_release_runs_nothing_and_does_not_fail(self):
        for version in ('0.2.2', '0.2.2-rc.1'):
            win = self.run_arm(version=version, releases=[MODELS_RELEASE])
            self.assertEqual(win.calls, [])
            self.assertEqual(win.selftests, [])

    def test_a_build_below_the_first_public_release_runs_nothing(self):
        self.assertEqual(self.run_arm(version='0.0.57').calls, [])

    def test_a_broken_previous_release_fails_before_any_install(self):
        broken = release('0.2.2', assets=False)
        with self.assertRaises(SystemExit):
            self.run_arm(releases=[broken])

    def test_a_machine_with_a_product_already_on_it_is_refused(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        win = FakeWindows(self.tmp.name)
        win.checked = []
        win.products.append(('{x}', 'WhisperNib (q8_0)'))
        with contextlib.ExitStack() as stack:
            for p in win.patches():
                stack.enter_context(p)
            stack.enter_context(mock.patch.object(ci, 'list_releases', lambda repo: [release('0.2.2')]))
            with self.assertRaises(SystemExit):
                quiet(ci.cmd_previous_upgrade_test, make_args(self.tmp.name))
        self.assertEqual(win.calls, [])

    # -- each way an upgrade can go wrong is caught --------------------------------------------------

    def test_each_failure_is_caught(self):
        cases = {
            'a second install beside the old one': dict(side_by_side=True),
            'a second install, listed first by Windows': dict(side_by_side_new_first=True),
            'the product keeps a wrong version': dict(wrong_version=True),
            'the app-only MSI removes the model': dict(app_msi_removes_model=True),
            'the full MSI brings no preview adapter': dict(full_msi_lacks_adapter=True),
            'the upgrade deletes the user data': dict(upgrade_wipes_data=True),
            'the upgrade switches to another data folder': dict(upgrade_moves_data=True),
            'the uninstall leaves the program': dict(uninstall_leaves_exe=True),
            'the uninstall deletes the model': dict(uninstall_wipes_model=True),
            'the selftest ran the old exe': dict(selftest_runs_old_exe=True),
            'a shim appears with no older install': dict(upgrade_adds_shim=True),
            'the shim is lost on upgrade': dict(previous_installs_shim=True, upgrade_drops_shim=True),
            # #139
            'the upgrade puts a shortcut on the desktop': dict(upgrade_makes_link=True),
            "the upgrade removes the user's own shortcut": dict(upgrade_removes_own_link=True),
            'an update by hand shows a page': dict(update_shows_a_page=True),
            'an update by hand shows no progress': dict(update_shows_nothing=True),
            'the running program is not mentioned': dict(no_question_while_running=True),
            'the program runs on over its replaced files': dict(program_left_running=True),
            'a file waits for the next restart': dict(running_queues_a_file=True),
            'a library of the app package goes back in version': dict(library_goes_back='app'),
            'a library of the full package goes back in version': dict(library_goes_back='q8_0'),
        }
        self.run_arm()          # the control: the same arm with no knob passes
        for label, knobs in cases.items():
            with self.subTest(label), self.assertRaises(SystemExit):
                self.run_arm(**knobs)

    def test_a_previous_release_that_installed_a_shim_gets_it_checked_and_started(self):
        win = self.run_arm(previous_installs_shim=True)
        self.assertGreaterEqual(win.shim_runs, 3, 'every upgrade starts the program through the old path')
        self.assertFalse(os.path.exists(os.path.join(win.env['LOCALAPPDATA'], 'Programs',
                                                     ci.LEGACY_INSTALL_DIR_NAME)))


class TheUnitsOfTheArm(unittest.TestCase):
    def test_the_shim_is_seen_by_its_folder_or_its_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {'APPDATA': os.path.join(tmp, 'R'), 'LOCALAPPDATA': os.path.join(tmp, 'L')}
            reg = {}
            with mock.patch.object(ci, 'read_hkcu', lambda key, name: reg.get((key, name))):
                self.assertFalse(ci.shim_installed(env))
                reg[(ci.APP_REG_KEY, ci.SHIM_MARKER_VALUE)] = 1
                self.assertTrue(ci.shim_installed(env))
                reg.clear()
                os.makedirs(ci.legacy_install_dir(env))
                self.assertTrue(ci.shim_installed(env))

    def test_the_data_folders_follow_the_apps_rule(self):
        from whisperwriter import app_paths
        with tempfile.TemporaryDirectory() as tmp:
            env = {'APPDATA': os.path.join(tmp, 'R'), 'LOCALAPPDATA': os.path.join(tmp, 'L')}
            roaming, local, others = ci.data_folders(env)
            self.assertEqual(os.path.basename(roaming), app_paths.NEW_APP_DIR_NAME)
            self.assertEqual(os.path.basename(local), app_paths.NEW_APP_DIR_NAME)
            self.assertEqual([os.path.basename(o) for o in others], [app_paths.LEGACY_APP_DIR_NAME] * 2)
            os.makedirs(os.path.join(env['APPDATA'], app_paths.LEGACY_APP_DIR_NAME, 'recordings'))
            self.assertEqual(os.path.basename(ci.data_folders(env)[0]), app_paths.LEGACY_APP_DIR_NAME,
                             'an old install\'s folder with content is the one in use')

    def test_the_markers_are_written_where_the_app_keeps_user_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {'APPDATA': os.path.join(tmp, 'R'), 'LOCALAPPDATA': os.path.join(tmp, 'L')}
            markers = ci.write_upgrade_markers(env)
            self.assertEqual(len(markers), 2)
            self.assertTrue(all(os.path.isfile(m) for m in markers))
            self.assertEqual(os.path.dirname(os.path.dirname(markers[0])), ci.data_folders(env)[0])
            self.assertEqual(os.path.dirname(markers[1]), models.models_dir(env))


if __name__ == '__main__':
    unittest.main()
