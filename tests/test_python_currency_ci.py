# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The CI wiring of tools/python_currency.py (issue #38 part 2): the checks exist where a release is
built, they run in `release` mode on a release tag and only warn elsewhere, and a weekly run
exists. tests/test_python_currency.py tests the tool; this file tests that the workflows call it.

The `run:` scripts are executed (bash, with stand-ins for python and python3 that print their
arguments), so what is pinned is what the step does for a given GITHUB_REF, not how its text is
spelled. No network.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_python_currency_ci -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import shutil
import stat
import subprocess
import tempfile
import unittest

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORKFLOWS = os.path.join(REPO, '.github', 'workflows')

TAGS = ('refs/tags/v0.3.0', 'refs/tags/v0.3.0-rc.1', 'refs/tags/win-v0.3.0')
NOT_RELEASES = ('refs/heads/main', 'refs/heads/srv-43', 'refs/pull/7/merge',
                'refs/tags/nightly', 'refs/tags/x-v1')


def load(name):
    with open(os.path.join(WORKFLOWS, name), encoding='utf-8') as f:
        return yaml.safe_load(f)


def triggers(doc):
    return doc.get('on', doc.get(True))      # YAML 1.1 reads a bare `on` as True


def step_running(steps, needle):
    found = [s for s in steps if needle in str(s.get('run', ''))]
    return found[0] if len(found) == 1 else None


@unittest.skipUnless(shutil.which('bash'), 'bash is not installed')
class WorkflowStepsRun(unittest.TestCase):
    """Each step's script, run with a recording stand-in for the interpreter."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.bin = os.path.join(tmp.name, 'bin')
        os.mkdir(self.bin)
        for name in ('python', 'python3'):
            path = os.path.join(self.bin, name)
            with open(path, 'w', encoding='utf-8') as f:
                f.write('#!/bin/sh\necho "CALL $*"\n')
            os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)

    def run_step(self, step, **env):
        full = {'PATH': self.bin + os.pathsep + os.environ.get('PATH', '/usr/bin:/bin'),
                'HOME': self.bin}
        full.update(env)
        done = subprocess.run(['bash', '-c', step['run']], cwd=REPO, env=full,
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        return [line[5:] for line in done.stdout.splitlines() if line.startswith('CALL ')]

    # ---- the Windows MSI -------------------------------------------------------------------

    def windows_step(self):
        doc = load('windows-msi.yml')
        steps = doc['jobs']['freeze']['steps']
        step = step_running(steps, 'python_currency.py windows')
        self.assertIsNotNone(step, 'windows-msi.yml has no (single) python_currency.py step')
        return doc, steps, step

    def test_the_windows_job_checks_the_pinned_version_after_installing_it_and_before_freezing(self):
        _doc, steps, step = self.windows_step()
        names = [s.get('name', '') for s in steps]
        here = names.index(step['name'])
        self.assertLess(names.index('Set up Python'), here)
        self.assertLess(here, names.index('Freeze the app (PyInstaller)'))

    def test_the_windows_step_passes_the_workflows_pinned_version(self):
        doc, _steps, step = self.windows_step()
        pinned = str(doc['env']['PYTHON_VERSION'])
        self.assertRegex(pinned, r'^\d+\.\d+\.\d+$')
        self.assertEqual(step.get('shell'), 'bash')       # the job's default is pwsh
        for ref in TAGS + NOT_RELEASES:
            calls = self.run_step(step, GITHUB_REF=ref, PYTHON_VERSION=pinned)
            self.assertEqual(len(calls), 1, ref)
            self.assertIn('tools/python_currency.py windows --pinned %s ' % pinned, calls[0] + ' ')

    def test_the_windows_step_is_release_mode_on_a_release_tag_and_warn_otherwise(self):
        doc, _steps, step = self.windows_step()
        pinned = str(doc['env']['PYTHON_VERSION'])
        for ref in TAGS:
            calls = self.run_step(step, GITHUB_REF=ref, PYTHON_VERSION=pinned)
            self.assertTrue(calls[0].endswith('--mode release'), (ref, calls))
        for ref in NOT_RELEASES:
            calls = self.run_step(step, GITHUB_REF=ref, PYTHON_VERSION=pinned)
            self.assertTrue(calls[0].endswith('--mode warn'), (ref, calls))

    # ---- the server images -----------------------------------------------------------------

    def server_job(self):
        doc = load('server.yml')
        job = doc['jobs'].get('python-currency')
        self.assertIsNotNone(job, 'server.yml has no python-currency job')
        step = step_running(job['steps'], 'python_currency.py image')
        self.assertIsNotNone(step)
        return doc, job, step

    def test_the_server_job_checks_every_image_dockerfile_it_builds(self):
        doc, _job, step = self.server_job()
        calls = self.run_step(step, GITHUB_REF='refs/heads/main')
        self.assertEqual(len(calls), 1, calls)
        shipped = sorted(
            n for n in os.listdir(os.path.join(REPO, 'deploy', 'images'))
            if os.path.isfile(os.path.join(REPO, 'deploy', 'images', n, 'Dockerfile')))
        python_based = []
        for name in shipped:
            with open(os.path.join(REPO, 'deploy', 'images', name, 'Dockerfile'),
                      encoding='utf-8') as f:
                text = f.read()
            if '/library/python:' in text:
                python_based.append(name)
        self.assertGreaterEqual(len(python_based), 1)      # the control: the walk read files
        for name in python_based:
            self.assertIn('--dockerfile deploy/images/%s/Dockerfile' % name, calls[0], name)
        # every named Dockerfile exists, so a path cannot rot into a usage error at release time
        for word in calls[0].split():
            if word.startswith('deploy/images/'):
                self.assertTrue(os.path.isfile(os.path.join(REPO, word)), word)

    def test_the_server_job_is_release_mode_on_a_release_tag_and_warn_otherwise(self):
        _doc, _job, step = self.server_job()
        for ref in TAGS:
            calls = self.run_step(step, GITHUB_REF=ref)
            self.assertIn('--mode release', calls[0], ref)
        for ref in NOT_RELEASES:
            calls = self.run_step(step, GITHUB_REF=ref)
            self.assertIn('--mode warn', calls[0], ref)

    def test_a_release_waits_for_the_server_check(self):
        doc, _job, _step = self.server_job()
        self.assertIn('python-currency', doc['jobs']['publish']['needs'])

    # ---- the weekly run --------------------------------------------------------------------

    def weekly(self):
        doc = load('python-currency.yml')
        steps = [s for job in doc['jobs'].values() for s in job['steps']]
        step = step_running(steps, 'python_currency.py windows')
        self.assertIsNotNone(step)
        return doc, step

    def test_the_weekly_run_is_scheduled_and_can_be_started_by_hand(self):
        doc, _step = self.weekly()
        on = triggers(doc)
        self.assertEqual(len(on['schedule']), 1)
        fields = on['schedule'][0]['cron'].split()
        self.assertEqual(len(fields), 5)
        self.assertRegex(fields[4], r'^[0-6]$')           # one day of the week: weekly
        self.assertIn('workflow_dispatch', on)
        self.assertNotIn('push', on)
        self.assertNotIn('pull_request', on)

    def test_the_weekly_run_fails_by_default_and_checks_both_things(self):
        # Release mode on the schedule (maintainer, 2026-12-10): a finding fails the run, so
        # GitHub notifies; a green run with warnings only would go unseen.
        doc, step = self.weekly()
        pinned = str(load('windows-msi.yml')['env']['PYTHON_VERSION'])
        calls = self.run_step(step, MODE='release', GITHUB_REF='refs/heads/main')
        self.assertEqual(len(calls), 2, calls)
        self.assertIn('windows --pinned %s --mode release' % pinned, calls[0])
        self.assertIn('image --mode release --dockerfile deploy/images/gateway/Dockerfile '
                      '--dockerfile deploy/images/accounts/Dockerfile', calls[1])
        # the mode comes from the manual input, defaulting to release on a schedule
        self.assertIn("inputs.mode || 'release'", step['env']['MODE'])
        self.assertEqual(triggers(doc)['workflow_dispatch']['inputs']['mode']['default'],
                         'release')

    def test_the_weekly_run_passes_a_release_request_through(self):
        _doc, step = self.weekly()
        calls = self.run_step(step, MODE='release')
        self.assertTrue(all('--mode release' in c for c in calls), calls)

    def test_the_weekly_run_fails_when_either_check_fails(self):
        # An interpreter stand-in that fails the image check only.
        _doc, step = self.weekly()
        path = os.path.join(self.bin, 'python3')
        with open(path, 'w', encoding='utf-8') as f:
            f.write('#!/bin/sh\necho "CALL $*"\ncase "$*" in *" image "*) exit 1;; esac\n')
        full = {'PATH': self.bin + os.pathsep + os.environ.get('PATH', '/usr/bin:/bin'),
                'MODE': 'release'}
        done = subprocess.run(['bash', '-c', step['run']], cwd=REPO, env=full,
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn('CALL tools/python_currency.py windows', done.stdout)   # it still ran both


class StepTextTests(unittest.TestCase):
    """Things that are not about what a ref does."""

    def test_every_action_in_the_new_workflow_is_pinned_by_commit_sha(self):
        import re
        with open(os.path.join(WORKFLOWS, 'python-currency.yml'), encoding='utf-8') as f:
            uses = re.findall(r'uses:\s*(\S+)', f.read())
        self.assertGreaterEqual(len(uses), 1)
        for ref in uses:
            self.assertRegex(ref, r'@[0-9a-f]{40}$', ref)

    def test_the_weekly_workflow_holds_no_write_permission(self):
        doc = load('python-currency.yml')
        self.assertEqual(doc['permissions'], {'contents': 'read'})


if __name__ == '__main__':
    unittest.main()
