# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#240, #539, windows-msi.yml as freeze -> trials, MSIs and the update test's MSI beside each other ->
install tests (a matrix, one fresh runner per suite) -> gate -> release: what keeps a skipped, removed
or failed job or suite from passing, what keeps the released files the tested ones, and the two
caches. The gate's own script is run here with bash.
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
import reuse_run  # noqa: E402

SUITES = ['chain', 'desktop-shortcut', 'first-install', 'previous-upgrade']
# what the gate's script calls the results of the jobs it needs
RESULTS = ['FREEZE', 'TRIALS', 'BUILD', 'UPDATE_MSI', 'TESTS']
NOT_A_PASS = ('failure', 'cancelled', 'skipped')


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
        self.assertEqual(check['env']['HANDOFF'].splitlines(),
                         ['${{ needs.msi.outputs.installers }}', '${{ needs.update-msi.outputs.files }}'])
        self.assertEqual(self.tests['needs'], ['msi', 'update-msi'])
        self.assertEqual(self.report['env']['HANDOFF_ID'], '${{ needs.msi.outputs.handoff_id }}-'
                                                           '${{ needs.update-msi.outputs.handoff_id }}')
        self.assertNotIn('if', check)
        downloads = [i for i, s in enumerate(self.tests['steps'])
                     if str(s.get('uses', '')).startswith('actions/download-artifact@')]
        self.assertEqual(len(downloads), 3)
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
        self.assertEqual(self.gate['needs'], ['reuse', 'freeze', 'trials', 'msi', 'update-msi', 'install-tests'])
        # always, but for a run that only fills the engine's cache (what started the run says so), and
        # for a tag that reuses a run (#539): there publish-gate judges (class Runs below)
        self.assertEqual(self.gate['if'], "${{ always() && (github.event_name == 'workflow_dispatch' "
                                          "|| github.ref_type == 'tag') && needs.reuse.outputs.reuse != 'true' }}")
        env = self.step['env']
        self.assertEqual({var: env[var] for var in RESULTS}, {
            'FREEZE': '${{ needs.freeze.result }}', 'TRIALS': '${{ needs.trials.result }}',
            'BUILD': '${{ needs.msi.result }}', 'UPDATE_MSI': '${{ needs.update-msi.result }}',
            'TESTS': '${{ needs.install-tests.result }}'})
        self.assertEqual({var: env[var] for var in ('STAGED_ID', 'TRIED_ID', 'BUILD_ID', 'UPDATE_ID')}, {
            'STAGED_ID': '${{ needs.freeze.outputs.staged_id }}', 'TRIED_ID': '${{ needs.trials.outputs.passed }}',
            'BUILD_ID': '${{ needs.msi.outputs.handoff_id }}',
            'UPDATE_ID': '${{ needs.update-msi.outputs.handoff_id }}'})
        for suite in SUITES:
            var = suite.upper().replace('-', '_')
            self.assertEqual(env[var], '${{ needs.install-tests.outputs.%s }}' % suite)
            self.assertRegex(self.step['run'], rf'for suite in [A-Z_ ]*\b{var}\b')

    def run_gate(self, **changes):
        env = {**dict.fromkeys(RESULTS, 'success'), 'STAGED_ID': 'st', 'TRIED_ID': 'st',
               'BUILD_ID': 'abc', 'UPDATE_ID': 'def',
               **{s.upper().replace('-', '_'): 'abc-def' for s in SUITES}, **changes,
               'PATH': os.environ['PATH']}
        return subprocess.run(['bash', '--noprofile', '--norc', '-eo', 'pipefail', '-c', self.step['run']],
                              env=env, capture_output=True, text=True)

    @unittest.skipUnless(shutil.which('bash'), 'bash is not on this system')
    def test_green_only_when_every_suite_reported_for_these_files(self):
        self.assertEqual(self.run_gate().returncode, 0, self.run_gate().stdout)
        suites = [s.upper().replace('-', '_') for s in SUITES]
        for changes in (*({job: result} for job in RESULTS for result in NOT_A_PASS),
                        {'CHAIN': ''}, {'FIRST_INSTALL': ''},
                        {'DESKTOP_SHORTCUT': ''}, {'PREVIOUS_UPGRADE': ''}, {'CHAIN': 'other files'},
                        {'TRIED_ID': ''}, {'TRIED_ID': 'other files'}, {'STAGED_ID': '', 'TRIED_ID': ''},
                        {'BUILD_ID': '', **dict.fromkeys(suites, '-def')},
                        {'UPDATE_ID': '', **dict.fromkeys(suites, 'abc-')},
                        {'BUILD_ID': '', 'UPDATE_ID': '', **dict.fromkeys(suites, '-')}):
            with self.subTest(**changes):
                result = self.run_gate(**changes)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn('::error::', result.stdout)


class Publishing(unittest.TestCase):
    def setUp(self):
        self.wf = load()
        self.jobs = self.wf['jobs']

    def test_the_release_tags_and_the_version_they_give(self):
        # #32: v* is the release tag, win-v* the old name
        triggers = self.wf['on'] if 'on' in self.wf else self.wf[True]   # YAML reads `on` as True
        self.assertEqual(triggers['push']['tags'], ['v*', 'win-v*'])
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
                                    r'gh release (create|upload|edit|delete)|release_draft\.py|git (push|tag)\b', name)

    def test_the_release_waits_for_the_gate_and_publishes_the_checked_files(self):
        release = self.jobs['release']
        self.assertEqual(release['if'], "${{ !cancelled() && needs.publish-gate.result == 'success' "
                                        "&& needs.version.outputs.release == 'true' }}")
        check = step(release, 'Check the files are the ones that were tested')
        self.assertIn('ci.py handoff-check', check['run'])
        wanted = ['${{ needs.msi.outputs.installers }}', '${{ needs.msi.outputs.zips }}', '${{ needs.reuse.outputs.files }}']
        self.assertEqual(check['env']['HANDOFF'].splitlines(), wanted)
        self.assertNotIn('if', check)
        # what is uploaded are these files on this job's disk, and the page is compared with the same list
        publish = release['steps'][-2]
        self.assertEqual(publish['env']['TESTED'].splitlines(), wanted)
        order = [publish['run'].index(part) for part in ('archive --format=zip', 'ci.py sums', 'release_draft.py attach')]
        self.assertEqual(order, sorted(order))
        downloads = [(s['name'], s.get('if')) for s in release['steps'] if 'ownload' in s['name']]
        self.assertEqual([c for _, c in downloads], ["needs.publish-gate.outputs.mode == 'reuse'"]
                         + ["needs.publish-gate.outputs.mode == 'build'"] * 3, downloads)
        names = [s.get('name') for s in release['steps']]
        self.assertEqual(names[-3:], [check['name'], 'Publish the MSIs, source zip, checksums and notes',
                                      'Make the page public when every platform is there'])
        self.assertEqual(sum(str(s.get('uses', '')).startswith('actions/download-artifact@')
                             for s in release['steps']), 3)
        # made on Ubuntu now, the source zip keeps the CRLF text of the Windows-made ones
        self.assertIn('git -c core.autocrlf=true archive --format=zip', publish['run'])

    def test_every_file_the_others_get_has_its_digest_taken_after_the_last_build_step(self):
        for job, digests, parts in (
                ('freeze', 'Pack the staged packages, with their digests',
                 ('staged/app/app.tar', 'staged/q8_0/q8_0.tar', 'staged/f16/f16.tar')),
                ('msi', 'Digests of the files under test',
                 ('-app.msi', '-q8_0.msi', '-f16.msi', 'jfk.wav', 'portable-name')),
                ('update-msi', "Digests of the update test's files", ('$env:NEXT_MSI', 'busy-installation.msi'))):
            with self.subTest(job=job):
                steps = self.jobs[job]['steps']
                digests = step(self.jobs[job], digests)
                at = steps.index(digests)
                made = [i for i, s in enumerate(steps) if re.search(
                    r'wix build |ci\.py (portable-zip|stage|restage-version)|csc\.exe', s.get('run', ''))]
                uploads = [i for i, s in enumerate(steps) if s['name'].startswith('Upload the ')]
                self.assertTrue(made and uploads)
                self.assertLess(max(made), at)
                self.assertLess(at, min(uploads))
                for part in parts:
                    self.assertIn(part, digests['run'])
        for job in ('msi', 'update-msi'):
            self.assertEqual(self.jobs[job]['outputs']['handoff_id'], '${{ steps.handoff.outputs.id }}')


TAG = {'event_name': 'push', 'ref_type': 'tag'}
BY_HAND = {'event_name': 'workflow_dispatch', 'ref_type': 'branch'}
ON_MAIN = {'event_name': 'push', 'ref_type': 'branch'}
# what decides, publishes or tidies up; every other job builds or tests
NOT_WORK = {'milestone-gate', 'reuse', 'version', 'manifest', 'publish-gate', 'release', 'milestone-close'}


class Runs(unittest.TestCase):
    """#539: which jobs of the workflow run, for each kind of run and each job that ends badly. The conditions
    are the workflow's own; GitHub's rules are: a condition without a status function has success() before
    it, and success() is false when any job before it, also an indirect one, failed or was skipped."""

    def setUp(self):
        self.jobs = load()['jobs']
        self.work = [name for name in self.jobs if name not in NOT_WORK]

    def before(self, name):
        found = needs = self.jobs[name].get('needs', [])
        found = set([needs] if isinstance(needs, str) else needs)
        for n in list(found):
            found |= self.before(n)
        return found

    def true(self, name, github, results, outputs, cancelled):
        condition = str(self.jobs[name].get('if', '')).strip().removeprefix('${{').removesuffix('}}')
        success = all(results[n] == 'success' for n in self.before(name))
        if not re.search(r'\b(always|cancelled|failure|success)\(\)', condition):
            condition = f'success() && ({condition or "true"})'
        needs = self.jobs[name].get('needs', [])
        needs = [needs] if isinstance(needs, str) else needs

        def need(match):
            job, _, output = match.group(1).partition('.outputs.')
            self.assertIn(job.removesuffix('.result'), needs, f'{name} does not need it: GitHub gives an empty value')
            return repr(outputs.get((job, output), '') if output else results[job.removesuffix('.result')])
        text = re.sub(r"contains\(needs\.\*\.result, '(\w+)'\)",
                      lambda m: str(m.group(1) in [results[n] for n in needs]), condition)
        text = re.sub(r'needs\.([\w-]+\.(?:result|outputs\.\w+))', need, text)
        text = re.sub(r'github\.(\w+)', lambda m: repr(github[m.group(1)]), text)
        for old, new in (('always()', 'True'), ('cancelled()', str(cancelled)), ('success()', str(success)),
                         ('true)', 'True)'), ('&&', ' and '), ('||', ' or ')):
            text = text.replace(old, new)
        text = re.sub(r'!(?!=)', ' not ', text)
        # only brackets, comparisons, plain words in quotes and these five names are left: nothing that eval
        # could run. A condition with anything else fails here
        self.assertRegex(text, r"^(?:[()\s]|==|!=|'[\w-]*'|True|False|and|or|not)+$", name)
        return eval(' '.join(text.split()))

    def run_it(self, github, reuse='', ends=None, cancelled=False, public='true'):
        """{job: result}. `reuse` is that job's answer; `ends` says which jobs do not succeed when they run;
        `public` is what `release` says of the page (#561)."""
        results, outputs = {}, {('reuse', 'reuse'): reuse, ('release', 'public'): public,
                                ('version', 'release'): 'true' if github['ref_type'] == 'tag' else 'false'}
        ends = ends or {}
        todo = list(self.jobs)
        while todo:
            name = next(n for n in todo if self.before(n) <= set(results))
            todo.remove(name)
            if not self.true(name, github, results, outputs, cancelled):
                results[name] = 'skipped'
            elif name in ends:
                results[name] = ends[name]
            elif name == 'install-gate':
                results[name] = 'success' if all(results[n] == 'success' for n in self.jobs[name]['needs']) else 'failure'
            elif name == 'publish-gate':
                needs = {n: {'result': results[n], 'outputs': {'reuse': reuse} if n == 'reuse' else {}}
                         for n in self.jobs[name]['needs']}
                mode, bad = reuse_run.decide(needs)
                results[name], outputs[name, 'mode'] = 'failure' if bad else 'success', mode or ''
            else:
                results[name] = 'success'
        self.mode = outputs.get(('publish-gate', 'mode'), '')
        return results

    def test_a_tag_that_builds_everything(self):
        results = self.run_it(TAG, 'false')
        self.assertEqual({n for n, r in results.items() if r != 'success'}, {'manifest'})
        self.assertEqual(self.mode, 'build')

    def test_a_tag_that_reuses_a_run_builds_nothing_and_publishes(self):
        results = self.run_it(TAG, 'true')
        self.assertEqual({n for n, r in results.items() if r == 'skipped'}, {*self.work, 'manifest'})
        self.assertEqual({n for n, r in results.items() if r == 'success'}, NOT_WORK - {'manifest'})
        self.assertEqual(self.mode, 'reuse')

    def test_one_job_that_does_not_succeed_and_nothing_is_published(self):
        # a new job is found here by itself
        self.assertLessEqual({'engine', 'ffmpeg', 'app-audio', 'freeze', 'trials', 'msi', 'update-msi', 'install-tests',
                              'install-gate'}, set(self.work), 'control: the jobs were read')
        for name in [*self.work, 'milestone-gate', 'reuse', 'version', 'publish-gate']:
            for end in NOT_A_PASS:
                results = self.run_it(TAG, 'false', {name: end})
                self.assertEqual((results['release'], results['milestone-close']), ('skipped', 'skipped'), (name, end))
            self.assertNotIn('continue-on-error', self.jobs[name], name)

    def test_a_red_reuse_builds_nothing_and_publishes_nothing(self):
        for answer in ('', 'true', 'false'):             # red after its answer: the currency check
            for end in ('failure', 'cancelled'):
                results = self.run_it(TAG, answer, {'reuse': end})
                for name in (*self.work, 'release', 'milestone-close'):
                    if name != 'install-gate':
                        self.assertEqual(results[name], 'skipped', (name, answer, end))
                self.assertNotEqual(results['install-gate'], 'success')
                self.assertEqual(results['publish-gate'], 'failure')

    def test_a_cancelled_run_publishes_nothing(self):
        for answer in ('true', 'false'):
            self.assertEqual(self.run_it(TAG, answer, cancelled=True)['release'], 'skipped')

    def test_a_release_that_failed_leaves_the_milestone_open(self):
        for answer in ('true', 'false'):
            for end in ('failure', 'cancelled'):
                self.assertEqual(self.run_it(TAG, answer, {'release': end})['milestone-close'], 'skipped')

    def test_a_page_that_waits_for_another_platform_leaves_the_milestone_open(self):
        for answer in ('true', 'false'):
            for public in ('false', ''):
                results = self.run_it(TAG, answer, public=public)
                self.assertEqual((results['release'], results['milestone-close']), ('success', 'skipped'))

    def test_a_run_by_hand_writes_the_manifest_last_and_only_when_all_is_green(self):
        results = self.run_it(BY_HAND)
        self.assertEqual({n for n, r in results.items() if r == 'skipped'}, {'publish-gate', 'release', 'milestone-close'})
        self.assertEqual(self.before('manifest'), {*self.work, 'version', 'reuse', 'milestone-gate'})
        for name in self.work:
            for end in NOT_A_PASS:
                self.assertEqual(self.run_it(BY_HAND, ends={name: end})['manifest'], 'skipped', (name, end))

    def test_a_push_to_main_and_the_schedule_run_the_engine_only(self):
        for event in ('push', 'schedule'):
            results = self.run_it({**ON_MAIN, 'event_name': event})
            self.assertEqual({n for n, r in results.items() if r != 'skipped'}, {'milestone-gate', 'reuse', 'engine'})

    def test_the_gate_names_every_job_that_builds_or_tests(self):
        gate = self.jobs['publish-gate']
        self.assertEqual(set(gate['needs']), {*self.work, *reuse_run.ALWAYS})
        self.assertEqual(gate['if'], "${{ always() && github.ref_type == 'tag' }}")
        self.assertEqual(gate['steps'][-1]['env'], {'NEEDS': '${{ toJSON(needs) }}'})
        self.assertEqual(gate['steps'][-1]['run'], 'python3 packaging/windows/reuse_run.py decide')
        self.assertEqual(gate['outputs'], {'mode': '${{ steps.decide.outputs.mode }}'})


class Staged(unittest.TestCase):
    """#539: the frozen program is staged once; its trials, the MSIs and the update test's MSI start from
    these files, beside each other."""

    USERS = {'trials': ['q8'], 'msi': ['app', 'q8', 'f16'], 'update-msi': ['app']}

    def setUp(self):
        self.jobs = load()['jobs']

    def test_each_job_checks_the_files_it_takes_before_it_uses_them(self):
        outputs = self.jobs['freeze']['outputs']
        self.assertEqual({k: v for k, v in outputs.items() if k.startswith('staged_')},
                         {'staged_' + k: '${{ steps.staged.outputs.%s }}' % k for k in ('app', 'q8', 'f16', 'id')})
        folders = {'app': 'staged/app', 'q8': 'staged/q8_0', 'f16': 'staged/f16'}
        artifact = 'windows-staged-%s-${{ github.run_number }}'
        for name, taken in self.USERS.items():
            with self.subTest(job=name):
                job = self.jobs[name]
                self.assertEqual(job['needs'], ['version', 'freeze'])
                self.assertNotIn('if', job)
                check = next(s for s in job['steps'] if s['name'].startswith('Check and unpack the staged package'))
                self.assertEqual(check['env']['HANDOFF'].split('\n')[:len(taken)],
                                 ['${{ needs.freeze.outputs.staged_%s }}' % k for k in taken])
                self.assertLess(check['run'].index('ci.py handoff-check'), check['run'].index('ci.py unpack-folders'))
                self.assertNotIn('if', check)
                downloads = [s for s in job['steps'] if s.get('uses', '').startswith('actions/download-artifact@')]
                self.assertEqual([(s['with']['name'], s['with']['path']) for s in downloads],
                                 [(artifact % folders[k].split('/')[1], folders[k]) for k in taken])
                self.assertLess(max(job['steps'].index(s) for s in downloads), job['steps'].index(check))
                uses = [i for i, s in enumerate(job['steps']) if 'build/' in s.get('run', '')]
                self.assertLess(job['steps'].index(check), min(uses))
        uploads = {s['with']['name']: s['with']['path'] for s in self.jobs['freeze']['steps']
                   if s['name'].startswith('Upload the staged')}
        self.assertEqual(uploads, {artifact % f.split('/')[1]: f'{f}/{f.split("/")[1]}.tar' for f in folders.values()})

    def test_the_trials_report_the_files_at_their_end_only(self):
        job = self.jobs['trials']
        self.assertEqual(job['outputs'], {'passed': '${{ steps.passed.outputs.id }}'})
        report = step(job, 'Report that every trial passed')
        self.assertEqual((report['id'], report['env']),
                         ('passed', {'STAGED_ID': '${{ needs.freeze.outputs.staged_id }}'}))
        self.assertNotIn('if', report)           # success() only: never after a failed step
        self.assertEqual([s['name'] for s in job['steps'][job['steps'].index(report) + 1:]],
                         ['Upload logs and reports'])
        loose = [s['name'] for s in job['steps'] if s.get('continue-on-error') or 'if' in s]
        self.assertEqual(loose, ['Software Vulkan runtime (lavapipe)',
                                 'Smoke - whisper-server on lavapipe (best effort)', 'Upload logs and reports'])

    def test_the_jobs_without_the_dependencies_use_the_standard_library_only(self):
        # msi and update-msi install nothing: each ci.py command of theirs that runs off Windows runs
        # here without site-packages (-I -S), the portable zips' trial up to the program's start
        for name in ('msi', 'update-msi'):
            self.assertNotIn('pip install', str(self.jobs[name]['steps']))
        code = '''
import io, os, sys, zipfile
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
import ci
from whispernib import pe_resources
for command in (['model-file', '--variant', 'q8_0'], ['model-file', '--adapter'], ['next-version', '--version', '0.6.0'],
                ['portable-name', '--version', '0.6.0', '--with-model']):
    ci.main(command)
ci.expected_probe(), ci.models.downloaded_models({'LOCALAPPDATA': os.getcwd(), 'APPDATA': os.getcwd()})
os.makedirs('stage/_internal')
open('stage/_internal/build-info.json', 'w').write('{"version": "0.6.0"}')
ci.main(['pack-folders', 'staged/app.tar', 'stage'])
ci.main(['unpack-folders', 'staged/app.tar'])
ci.main(['restage-version', '--stage', 'stage', '--version', '0.6.1', '--out', 'next'])
os.environ['HANDOFF'] = ci.handoff_list(['staged/app.tar'])[0]
ci.main(['handoff-check'])
'''
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run([sys.executable, '-I', '-S', '-c', code, os.path.join(REPO, 'packaging', 'windows')],
                                    cwd=tmp, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_what_is_packed_comes_back_the_same(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.addCleanup(os.chdir, os.getcwd())
            os.chdir(tmp)
            os.makedirs('build/stage/空 的')
            os.makedirs('build/stage/_internal')
            for name, data in (('build/stage/_internal/' + 'a' * 120 + '.dll', b'\0MZ'), ('build/stage/說 明.txt', b'x'),
                               ('build/shim.exe', b'shim'), ('build/other', b'not packed')):
                with open(name, 'wb') as f:
                    f.write(data)
            with contextlib.redirect_stdout(io.StringIO()):
                ci.main(['pack-folders', 'staged/app/app.tar', 'build/stage', 'build/shim.exe'])
                tar = os.path.abspath('staged/app/app.tar')
                os.mkdir('there')
                os.chdir('there')
                ci.main(['unpack-folders', tar])

            def tree(top):
                return {os.path.relpath(os.path.join(d, n), top): os.path.isdir(os.path.join(d, n))
                        or ci.sha256(os.path.join(d, n)) for d, ds, fs in os.walk(top) for n in ds + fs}
            want = tree('../build')
            self.assertEqual(want.pop('other'), ci.sha256('../build/other'))
            self.assertEqual(len(want), 6)
            self.assertEqual(tree('build'), want)
            for bad in ('missing', '../build', tar):
                with self.subTest(path=bad), contextlib.redirect_stdout(io.StringIO()), self.assertRaises(SystemExit):
                    ci.pack_folders('x.tar', [bad])
            os.chdir(REPO)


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
        self.jobs = load()['jobs']
        self.build = self.jobs['freeze']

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
        names = [s['name'] for s in self.build['steps']]
        self.assertLess(names.index('Check that WiX runs'), names.index('Save WiX'), 'a broken one is not saved')
        # it goes on with the staged packages to the two jobs that build an MSI
        self.assertIn(' wix-tool\n', step(self.build, 'Pack the staged packages, with their digests')['run'])
        for path in (step(self.build, 'Check that WiX runs'), step(self.jobs['msi'], 'Put WiX on the PATH'),
                     step(self.jobs['update-msi'], 'Put WiX on the PATH')):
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
