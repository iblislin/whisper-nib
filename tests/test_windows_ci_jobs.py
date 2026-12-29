# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#240, windows-msi.yml as build -> install tests (a matrix, one fresh runner per suite) -> gate ->
release: what keeps a skipped, removed or failed suite from passing, what keeps the released files
the tested ones, and the two caches. The gate's own script is run here with bash.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import hashlib
import io
import re
import shutil
import subprocess
import tempfile
import unittest

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))

import ci  # noqa: E402

SUITES = ['chain', 'desktop-shortcut', 'first-install', 'previous-upgrade']


def load():
    with open(os.path.join(REPO, '.github', 'workflows', 'windows-msi.yml'), encoding='utf-8') as f:
        return yaml.safe_load(f)


def step(job, name):
    found = [s for s in job['steps'] if s.get('name') == name]
    assert len(found) == 1, (name, [s.get('name') for s in job['steps']])
    return found[0]


class Suites(unittest.TestCase):
    def setUp(self):
        self.jobs = load()['jobs']
        self.tests = self.jobs['install-tests']
        self.report = step(self.tests, 'Report that every test of this suite ran and passed')

    def test_one_fresh_runner_per_suite_and_none_stops_another(self):
        self.assertEqual(self.tests['strategy'], {'fail-fast': False, 'matrix': {'suite': SUITES}})
        self.assertNotIn('if', self.tests)
        self.assertNotIn('continue-on-error', self.tests)

    def test_every_test_step_belongs_to_a_suite_and_the_report_requires_it(self):
        seen = {}
        for s in self.tests['steps']:
            self.assertNotIn('continue-on-error', s)
            condition = s.get('if')
            if condition is None or condition == 'always()':
                continue
            m = re.fullmatch(r"matrix\.suite == '([a-z-]+)'( && needs\.msi\.outputs\.f16 == 'true')?", condition)
            self.assertIsNotNone(m, condition)
            self.assertIn(m.group(1), SUITES)
            self.assertIn('id', s, s['name'])
            seen.setdefault(m.group(1), []).append((s['id'], bool(m.group(2))))
        self.assertEqual(sorted(seen), SUITES)
        run = self.report['run']
        table = run[run.index('$want = @{'):run.index('}[$env:SUITE]')]
        required = {}
        for line in table.splitlines()[1:]:
            name, _, ids = line.strip().partition(' = ')
            if name:
                required[name.strip("'")] = re.findall(r"'([a-z_0-9]+)'", ids)
        self.assertEqual(sorted(required), SUITES)
        for suite in SUITES:
            self.assertEqual(sorted(required[suite]), sorted(i for i, f16 in seen[suite] if not f16), suite)
        f16 = [i for i, conditional in seen['chain'] if conditional]
        self.assertEqual(f16, ['install_f16'])
        self.assertIn("if ($env:SUITE -eq 'chain' -and $env:F16 -eq 'true') { $want += 'install_f16' }", run)
        self.assertIn("if ($outcome -ne 'success') { throw", run)
        self.assertEqual(self.report['id'], 'passed')
        self.assertNotIn('if', self.report)          # success() only: never after a failed step
        self.assertEqual(self.tests['outputs'],
                         {s: '${{ steps.passed.outputs.%s }}' % s for s in SUITES})

    def test_the_chain_keeps_its_order(self):
        names = [s.get('id') for s in self.tests['steps'] if "== 'chain'" in str(s.get('if'))]
        self.assertEqual(names, ['deps', 'models','install_q8', 'app_audio', 'app_over_full', 'no_model', 'models_dir',
                                 'full_over_app', 'install_f16', 'uninstall', 'update', 'unclosed'])

    def test_the_suites_without_the_dependencies_need_the_standard_library_only(self):
        # only `chain` installs the requirements; what the other three run must import without
        # them (-I -S: no site-packages at all)
        code = ('import sys; sys.dont_write_bytecode = True; sys.path.insert(0, sys.argv[1]); '
                'import ci, msi_ui, first_install_ci')
        result = subprocess.run([sys.executable, '-I', '-S', '-c', code,
                                 os.path.join(REPO, 'packaging', 'windows')], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_the_tests_run_the_handed_over_files_and_build_nothing(self):
        runs = '\n'.join(s.get('run', '') for s in self.tests['steps'])
        for built in ('wix build', 'PyInstaller --noconfirm', 'ci.py stage', 'ci.py portable-zip'):
            self.assertNotIn(built, runs)
        names = [s.get('name') for s in self.tests['steps']]
        check = step(self.tests, 'Check the files are the ones the build job made')
        self.assertIn('ci.py handoff-check', check['run'])
        self.assertEqual(check['env']['HANDOFF'], '${{ needs.msi.outputs.installers }}')
        self.assertNotIn('if', check)
        downloads = [i for i, s in enumerate(self.tests['steps'])
                     if str(s.get('uses', '')).startswith('actions/download-artifact@')]
        self.assertEqual(len(downloads), 2)
        first_test = next(i for i, s in enumerate(self.tests['steps'])
                          if 'matrix.suite' in str(s.get('if')) and s['id'] != 'deps')
        self.assertLess(max(downloads), names.index(check['name']))
        self.assertLess(names.index(check['name']), first_test)


class Gate(unittest.TestCase):
    def setUp(self):
        self.jobs = load()['jobs']
        self.gate = self.jobs['install-gate']
        self.step = step(self.gate, 'Every install test ran and passed')

    def test_it_always_runs_and_reads_every_suite(self):
        self.assertEqual(self.gate['needs'], ['msi', 'install-tests'])
        # always, but for a run that only fills the engine's cache (#539): what started the run says
        # so, never the result of a job (tests/test_windows_engine_cache.py)
        self.assertEqual(self.gate['if'], "${{ always() && (github.event_name == 'workflow_dispatch' "
                                          "|| github.ref_type == 'tag') }}")
        env = self.step['env']
        self.assertEqual(env['BUILD'], '${{ needs.msi.result }}')
        self.assertEqual(env['TESTS'], '${{ needs.install-tests.result }}')
        for suite in SUITES:
            var = suite.upper().replace('-', '_')
            self.assertEqual(env[var], '${{ needs.install-tests.outputs.%s }}' % suite)
            self.assertRegex(self.step['run'], rf'for suite in [A-Z_ ]*\b{var}\b')

    def run_gate(self, **changes):
        env = {'BUILD': 'success', 'TESTS': 'success', 'HANDOFF_ID': 'abc',
               **{s.upper().replace('-', '_'): 'abc' for s in SUITES}, **changes,
               'PATH': os.environ['PATH']}
        return subprocess.run(['bash', '--noprofile', '--norc', '-eo', 'pipefail', '-c', self.step['run']],
                              env=env, capture_output=True, text=True)

    @unittest.skipUnless(shutil.which('bash'), 'bash is not on this system')
    def test_green_only_when_every_suite_reported_for_these_files(self):
        self.assertEqual(self.run_gate().returncode, 0, self.run_gate().stdout)
        for changes in ({'BUILD': 'failure'}, {'BUILD': 'skipped'}, {'TESTS': 'failure'},
                        {'TESTS': 'skipped'}, {'TESTS': 'cancelled'}, {'CHAIN': ''}, {'FIRST_INSTALL': ''},
                        {'DESKTOP_SHORTCUT': ''}, {'PREVIOUS_UPGRADE': ''}, {'CHAIN': 'other files'},
                        {'HANDOFF_ID': '', **{s.upper().replace('-', '_'): '' for s in SUITES}}):
            with self.subTest(**changes):
                result = self.run_gate(**changes)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn('::error::', result.stdout)


class Publishing(unittest.TestCase):
    def setUp(self):
        self.wf = load()
        self.jobs = self.wf['jobs']

    def test_the_release_tags_and_the_version_and_title_they_give(self):
        # #32: v* is the release tag, win-v* the old name; the title names no system
        triggers = self.wf['on'] if 'on' in self.wf else self.wf[True]   # YAML reads `on` as True
        self.assertEqual(triggers['push']['tags'], ['v*', 'win-v*'])
        publish = step(self.jobs['release'], 'Publish the MSIs, source zip, checksums and notes')['run']
        self.assertIn('--title "WhisperNib $env:VERSION"', publish)
        found = [m for s in self.jobs['version']['steps']
                 for m in re.findall(r"\$version = \$env:REF_NAME -replace '([^']+)', ''", s.get('run', ''))]
        self.assertEqual(len(found), 1)
        for ref, version in (('v0.4.0', '0.4.0'), ('v0.4.0-rc.1', '0.4.0-rc.1'),
                             ('win-v0.3.0-rc.1', '0.3.0-rc.1')):
            self.assertEqual(re.sub(found[0], '', ref), version, ref)

    def test_only_the_release_may_write_the_repository(self):
        # no job makes a second release any more: the win-v mirror (#32) ended with 0.4.0
        self.assertEqual(self.wf['permissions'], {'contents': 'read'})
        writers = [name for name, job in self.jobs.items()
                   if job.get('permissions', {}).get('contents') == 'write']
        self.assertEqual(writers, ['release'])
        for name, job in self.jobs.items():
            if name not in writers:
                self.assertNotRegex('\n'.join(s.get('run', '') for s in job['steps']),
                                    r'gh release (create|upload|edit|delete)|git (push|tag)\b', name)

    def test_the_release_waits_for_the_gate_and_publishes_the_checked_files(self):
        release = self.jobs['release']
        self.assertEqual(release['needs'], ['msi', 'install-gate'])
        self.assertEqual(release['if'], "needs.msi.outputs.release == 'true'")   # success() is implied
        check = step(release, 'Check the files are the ones that were tested')
        self.assertIn('ci.py handoff-check', check['run'])
        self.assertEqual(check['env']['HANDOFF'].split(),
                         '${{ needs.msi.outputs.installers }} ${{ needs.msi.outputs.zips }}'.split())
        names = [s.get('name') for s in release['steps']]
        self.assertEqual(names[-1], 'Publish the MSIs, source zip, checksums and notes')
        self.assertEqual(names[-2], check['name'])
        self.assertEqual(sum(str(s.get('uses', '')).startswith('actions/download-artifact@')
                             for s in release['steps']), 3)
        # made on Ubuntu now, the source zip keeps the CRLF text of the Windows-made ones
        self.assertIn('git -c core.autocrlf=true archive --format=zip', release['steps'][-1]['run'])

    def test_every_file_the_others_get_has_its_digest_taken_after_the_last_build_step(self):
        build = self.jobs['msi']
        names = [s.get('name', '') for s in build['steps']]
        digests = step(build, 'Digests of the files under test')
        at = names.index(digests['name'])
        for i, s in enumerate(build['steps']):
            if re.search(r'wix build |ci\.py (portable-zip|stage|restage-version)', s.get('run', '')):
                self.assertLess(i, at, s['name'])
        uploads = [i for i, s in enumerate(build['steps'])
                   if s.get('name', '').startswith('Upload the ') and 'MSIs' in s['name'] + 'MSIs']
        self.assertTrue(uploads)
        self.assertLess(at, min(uploads))
        for part in ('-app.msi', '-q8_0.msi', '-f16.msi', '$env:NEXT_MSI', 'jfk.wav', 'portable-name'):
            self.assertIn(part, digests['run'])
        self.assertEqual(build['outputs']['handoff_id'], '${{ steps.handoff.outputs.id }}')


class Handoff(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(tmp.name)
        os.makedirs('out')
        for name, data in (('out/a.msi', b'one'), ('out/b.zip', b'two')):
            with open(name, 'wb') as f:
                f.write(data)
        self.listing = '\n'.join(ci.handoff_list([os.path.join('out', 'a.msi'), 'out/b.zip']))

    def check(self, listing):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                ci.handoff_check(listing)
            except SystemExit as e:
                return e.code, out.getvalue()
        return 0, out.getvalue()

    def test_the_listing_is_sha256_and_a_forward_slashed_path(self):
        self.assertEqual(self.listing.splitlines()[0], f'{hashlib.sha256(b"one").hexdigest()}  out/a.msi')

    def test_unchanged_files_pass(self):
        code, out = self.check(self.listing)
        self.assertEqual(code, 0, out)
        self.assertEqual(out.count('ok: '), 2)

    def test_a_changed_a_missing_or_an_extra_package_fails(self):
        with open('out/a.msi', 'wb') as f:
            f.write(b'rebuilt')
        self.assertEqual(self.check(self.listing)[0], 1)
        os.remove('out/a.msi')
        self.assertIn('is missing', self.check(self.listing)[1])
        with open('out/a.msi', 'wb') as f:
            f.write(b'one')
        with open('out/c.msi', 'wb') as f:
            f.write(b'three')
        code, out = self.check(self.listing)
        self.assertEqual(code, 1)
        self.assertIn('out/c.msi is not one of the files', out)

    def test_no_listing_fails(self):
        self.assertEqual(self.check('')[0], 1)
        self.assertEqual(self.check('\n\n')[0], 1)


class Caches(unittest.TestCase):
    def setUp(self):
        self.build = load()['jobs']['msi']

    def cache(self, restore, save):
        a, b = step(self.build, restore), step(self.build, save)
        self.assertTrue(a['uses'].startswith('actions/cache/restore@'))
        self.assertTrue(b['uses'].startswith('actions/cache/save@'))
        self.assertEqual(a['with']['path'], b['with']['path'])
        self.assertEqual(b['with']['key'], '${{ steps.%s.outputs.cache-primary-key }}' % a['id'])
        self.assertEqual(b['if'], "steps.%s.outputs.cache-hit != 'true'" % a['id'])
        return a

    def test_the_bootloader_is_cached_by_version_and_patch(self):
        a = self.cache("Restore PyInstaller's bootloader", "Save PyInstaller's bootloader")
        self.assertEqual(a['with']['key'], 'pyi-bootloader-${{ env.PYINSTALLER_VERSION }}-'
                                           '${{ steps.blpatch.outputs.digest }}')
        self.assertIn('ci.py bootloader-patch-digest', step(self.build, 'Name the bootloader patch')['run'])

    def test_wix_is_cached_by_version_and_checked_on_every_run(self):
        a = self.cache('Restore WiX', 'Save WiX')
        self.assertEqual(a['with']['key'], 'wix-${{ env.WIX_VERSION }}')
        self.assertEqual(step(self.build, 'Install WiX ${{ env.WIX_VERSION }}')['if'],
                         "steps.wix.outputs.cache-hit != 'true'")
        path = step(self.build, 'Put WiX on the PATH')
        self.assertNotIn('if', path)
        self.assertIn("'wix.exe') --version", path['run'])

    def test_the_patch_digest_follows_the_patch(self):
        before = ci.bootloader_patch_digest()
        self.assertRegex(before, r'^[0-9a-f]{64}$')
        kept = ci.BOOTLOADER_PATCHED
        try:
            ci.BOOTLOADER_PATCHED = kept + ' '
            self.assertNotEqual(ci.bootloader_patch_digest(), before)
        finally:
            ci.BOOTLOADER_PATCHED = kept

    def test_the_kept_bootloader_is_what_install_bootloader_reads(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, out, dest = (os.path.join(tmp, n) for n in ('src', 'out', 'dest'))
            os.makedirs(os.path.join(src, ci.BOOTLOADER_DIR))
            os.makedirs(dest)
            with open(os.path.join(src, 'PKG-INFO'), 'w') as f:
                f.write('Version: 9.9\n')
            for name in ci.BOOTLOADER_EXES:
                with open(os.path.join(src, ci.BOOTLOADER_DIR, name), 'wb') as f:
                    f.write(name.encode())
            with contextlib.redirect_stdout(io.StringIO()):
                ci.keep_bootloader(src, out)
            self.assertEqual(ci.sdist_version(out), '9.9')
            self.assertEqual(sorted(os.listdir(os.path.join(out, ci.BOOTLOADER_DIR))),
                             sorted(ci.BOOTLOADER_EXES))
            os.remove(os.path.join(src, ci.BOOTLOADER_DIR, 'runw.exe'))
            with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
                ci.keep_bootloader(src, out)


if __name__ == '__main__':
    unittest.main()
