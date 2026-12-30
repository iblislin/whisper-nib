# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The milestone gate of a release: tools/release_milestone.py, and where windows-msi.yml,
linux-appimage.yml and server.yml call it.

A tag `v0.3.6` or `win-v0.3.6` belongs to the milestone titled `0.3.6`. `check` fails a release
whose milestone has an open issue, warns when there is no such milestone and skips a pre-release;
`close` closes the milestone of a release that is published. `gh` is replaced by a fake that
answers from tables, so there is no network.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_release_milestone -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import importlib.util
import json
import unittest

import yaml

REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORKFLOWS = os.path.join(REPO_DIR, '.github', 'workflows')
_SPEC = importlib.util.spec_from_file_location(
    'release_milestone', os.path.join(REPO_DIR, 'tools', 'release_milestone.py'))
tool = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(tool)

REPO = 'owner/name'
MILESTONES = [
    {'number': 1, 'title': '0.3.5', 'state': 'closed', 'html_url': 'https://example/m/1'},
    {'number': 2, 'title': '0.3.6', 'state': 'open', 'html_url': 'https://example/m/2'},
    {'number': 3, 'title': '0.3.7', 'state': 'open', 'html_url': 'https://example/m/3'},
    {'number': 4, 'title': 'streaming: a name', 'state': 'closed', 'html_url': 'https://example/m/4'},
]
ISSUES = {1: [], 2: [{'number': 30, 'title': 'first'}, {'number': 28, 'title': '100% done\nsecond'}],
          3: [], 4: []}


class FakeGh:
    """Stands in for `gh api`: answers from the tables above and records every call."""

    def __init__(self, milestones=MILESTONES, issues=ISSUES):
        self.milestones = milestones
        self.issues = issues
        self.calls = []

    def __call__(self, *args):
        self.calls.append(args)
        endpoint = next(a for a in args if a.startswith('repos/'))
        if '--method' in args:
            return ''
        assert '--paginate' in args
        if endpoint.startswith(f'repos/{REPO}/milestones?'):
            assert 'state=all' in endpoint
            return ''.join(json.dumps(m) + '\n' for m in self.milestones)
        assert 'state=open' in endpoint
        number = int(endpoint.split('milestone=')[1].split('&')[0])
        return ''.join(json.dumps(i) + '\n' for i in self.issues[number])

    def writes(self):
        return [c for c in self.calls if '--method' in c]


def run(function, tag, gh=None, **kwargs):
    gh = gh or FakeGh()
    lines = []
    status = function(REPO, tag, gh=gh, out=lines.append, **kwargs)
    return status, lines, gh


class VersionFromTag(unittest.TestCase):
    def test_both_tag_forms_give_the_same_version(self):
        self.assertEqual(tool.version_from_tag('v0.3.6'), '0.3.6')
        self.assertEqual(tool.version_from_tag('win-v0.3.6'), '0.3.6')
        self.assertEqual(tool.version_from_tag('v0.3.6-rc.1'), '0.3.6-rc.1')
        self.assertEqual(tool.version_from_tag('win-v0.3.6-rc.1'), '0.3.6-rc.1')

    def test_another_form_is_refused(self):
        for tag in ('0.3.6', 'v', 'win-', 'win-v', '', 'x-v1.0'):
            with self.assertRaises(ValueError, msg=tag):
                tool.version_from_tag(tag)

    def test_a_prerelease_has_a_hyphen(self):
        self.assertTrue(tool.is_prerelease('0.3.6-rc.1'))
        self.assertFalse(tool.is_prerelease('0.3.6'))


class Check(unittest.TestCase):
    def test_open_issues_fail_and_are_listed(self):
        status, lines, _ = run(tool.check, 'v0.3.6')
        self.assertEqual(status, 1)
        self.assertTrue(lines[0].startswith('::error::Milestone 0.3.6 has 2 open issues.'))
        self.assertIn('https://example/m/2', lines[0])
        self.assertEqual(lines[1], '::error::#30 first')
        # A newline or a percent sign in a title cannot end or change the annotation.
        self.assertEqual(lines[2], '::error::#28 100%25 done%0Asecond')
        self.assertEqual(len(lines), 3)

    def test_the_win_v_tag_checks_the_same_milestone(self):
        status, lines, _ = run(tool.check, 'win-v0.3.6')
        self.assertEqual(status, 1)
        self.assertIn('Milestone 0.3.6 has 2 open issues', lines[0])

    def test_one_open_issue_is_singular(self):
        gh = FakeGh(issues={**ISSUES, 2: [{'number': 5, 'title': 'x'}]})
        _, lines, _ = run(tool.check, 'v0.3.6', gh)
        self.assertIn('has 1 open issue.', lines[0])

    def test_no_open_issue_passes(self):
        status, lines, _ = run(tool.check, 'v0.3.7')
        self.assertEqual(status, 0)
        self.assertFalse(any(line.startswith('::error::') for line in lines))

    def test_a_closed_milestone_without_open_issues_passes(self):
        status, _, _ = run(tool.check, 'v0.3.5')
        self.assertEqual(status, 0)

    def test_a_missing_milestone_warns_and_passes(self):
        status, lines, _ = run(tool.check, 'v9.9.9')
        self.assertEqual(status, 0)
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith('::warning::No milestone is named 9.9.9'))

    def test_a_prerelease_skips_the_gate(self):
        for tag in ('v0.3.6-rc.1', 'win-v0.3.6-rc.1'):
            status, lines, gh = run(tool.check, tag)
            self.assertEqual(status, 0)
            self.assertTrue(lines[0].startswith('::notice::'))
            self.assertEqual(gh.calls, [], 'no call to GitHub for a pre-release')

    def test_the_title_must_equal_the_version(self):
        status, lines, _ = run(tool.check, 'v0.3')
        self.assertEqual(status, 0)
        self.assertTrue(lines[0].startswith('::warning::'))


class Close(unittest.TestCase):
    def test_closes_an_open_milestone(self):
        status, _, gh = run(tool.close, 'v0.3.7')
        self.assertEqual(status, 0)
        self.assertEqual(gh.writes(), [
            ('--method', 'PATCH', f'repos/{REPO}/milestones/3', '-f', 'state=closed')])

    def test_the_second_workflow_finds_it_closed_and_does_nothing(self):
        status, lines, gh = run(tool.close, 'win-v0.3.5')
        self.assertEqual(status, 0)
        self.assertEqual(gh.writes(), [])
        self.assertIn('already closed', lines[0])

    def test_a_missing_milestone_is_left_alone(self):
        status, _, gh = run(tool.close, 'v9.9.9')
        self.assertEqual(status, 0)
        self.assertEqual(gh.writes(), [])

    def test_a_prerelease_is_left_alone(self):
        status, _, gh = run(tool.close, 'v0.3.7-rc.1')
        self.assertEqual(status, 0)
        self.assertEqual(gh.calls, [])

    def test_dry_run_changes_nothing(self):
        status, lines, gh = run(tool.close, 'v0.3.7', dry_run=True)
        self.assertEqual(status, 0)
        self.assertEqual(gh.writes(), [])
        self.assertTrue(lines[0].startswith('Dry run:'))


def load(name):
    with open(os.path.join(WORKFLOWS, name), encoding='utf-8') as f:
        return yaml.safe_load(f)['jobs']


def needs(job):
    n = job.get('needs', [])
    return {n} if isinstance(n, str) else set(n)


def needed_by(jobs, name):
    """Every job `name` waits for, directly or through another job."""
    seen, todo = set(), list(needs(jobs[name]))
    while todo:
        job = todo.pop()
        if job not in seen:
            seen.add(job)
            todo.extend(needs(jobs[job]))
    return seen


# workflow file -> (the jobs that build, the job whose success means "published")
WORKFLOWS_AND_JOBS = {
    'windows-msi.yml': ({'engine', 'ffmpeg', 'app-audio', 'freeze', 'trials', 'msi', 'update-msi', 'install-tests', 'reuse'},
                        'release'),
    'linux-appimage.yml': ({'build'}, 'release'),
    'server.yml': ({'images', 'compose-smoke', 'publish'}, 'release-assets'),
}


class WorkflowWiring(unittest.TestCase):
    def each(self):
        for name, (builds, published) in WORKFLOWS_AND_JOBS.items():
            with self.subTest(workflow=name):
                yield name, load(name), builds, published

    def test_the_gate_reads_issues_and_checks_only_a_tag_push(self):
        for name, jobs, _, _ in self.each():
            gate = jobs['milestone-gate']
            self.assertEqual(gate['permissions'], {'contents': 'read', 'issues': 'read'})
            self.assertNotIn('needs', gate)
            # No `if` on the job: a skipped gate would skip every job that needs it.
            self.assertNotIn('if', gate)
            checks = [s for s in gate['steps'] if 'release_milestone.py check' in s.get('run', '')]
            self.assertEqual(len(checks), 1)
            self.assertEqual(checks[0]['if'], "github.event_name == 'push' && github.ref_type == 'tag'")
            self.assertEqual(checks[0]['run'].strip(), 'python3 tools/release_milestone.py check "$TAG"')
            self.assertEqual(checks[0]['env']['TAG'], '${{ github.ref_name }}')

    def test_every_build_job_waits_for_the_gate(self):
        for name, jobs, builds, _ in self.each():
            for build in builds:
                self.assertIn('milestone-gate', needed_by(jobs, build), build)

    def test_the_close_job_is_last_and_needs_every_other_job(self):
        for name, jobs, _, published in self.each():
            close = jobs['milestone-close']
            self.assertEqual(needs(close), set(jobs) - {'milestone-close'})
            condition = close['if']
            self.assertIn("github.event_name == 'push'", condition)
            self.assertIn("github.ref_type == 'tag'", condition)
            self.assertIn(f"needs.{published}.result == 'success'", condition)
            # #561: green, but the page still waits for another platform: the milestone stays open
            self.assertIn(f"needs.{published}.outputs.public == 'true'", condition)
            self.assertIn("!contains(needs.*.result, 'failure')", condition)
            self.assertIn("!contains(needs.*.result, 'cancelled')", condition)
            # success() is false when a needed job was skipped.
            self.assertNotIn('success()', condition)
            runs = [s.get('run', '') for s in close['steps']]
            self.assertIn('python3 tools/release_milestone.py close "$TAG"', [r.strip() for r in runs])

    def test_only_the_close_job_can_write_issues(self):
        for name, jobs, _, _ in self.each():
            self.assertEqual(jobs['milestone-close']['permissions'],
                             {'contents': 'read', 'issues': 'write'})
            for job_name, job in jobs.items():
                if job_name != 'milestone-close':
                    self.assertNotEqual(job.get('permissions', {}).get('issues'), 'write', job_name)

    def test_the_token_is_the_workflows_own(self):
        own = {'${{ github.token }}', '${{ secrets.GITHUB_TOKEN }}'}
        for name, jobs, _, _ in self.each():
            for job_name in ('milestone-gate', 'milestone-close'):
                steps = [s for s in jobs[job_name]['steps'] if 'release_milestone.py' in s.get('run', '')]
                self.assertEqual(len(steps), 1, job_name)
                self.assertIn(steps[0]['env']['GH_TOKEN'], own)


if __name__ == '__main__':
    unittest.main()
