# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tests for tools/api_compat_gate.py (the oasdiff gate, issue #22, server plan Task 21).

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_api_compat_gate -v

The unit tests never need the oasdiff binary: they use a fake runner and a throw-away git
repository. ONE integration test runs the real binary; it is skipped with a printed reason when
the binary is absent (set REQUIRE_OASDIFF=1 and it fails instead, which is what CI does).
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SPEC = importlib.util.spec_from_file_location(
    'api_compat_gate', os.path.join(REPO, 'tools', 'api_compat_gate.py'))
gate = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(gate)

SPEC_PATH = 'docs/api/openapi.yaml'


def _finding(id_='response-required-property-removed', level=3,
             text='removed the required property `text` from the response with the `200` status'):
    return {'id': id_, 'text': text, 'level': level, 'operation': 'POST',
            'path': '/v1/audio/transcriptions', 'section': 'paths',
            'baseSource': {'file': '/some/where/openapi.yaml', 'line': 3}}


class FakeRunner:
    """Stands in for the oasdiff binary: records its calls, returns a canned (exit, stdout)."""

    def __init__(self, exit_code=0, findings=None, stdout=None):
        self.exit_code = exit_code
        self.stdout = stdout if stdout is not None else json.dumps(findings or [])
        self.calls = []

    def __call__(self, base_path, head_path, fail_on):
        with open(base_path, encoding='utf-8') as f:
            base_text = f.read()
        self.calls.append({'base_text': base_text, 'head_path': head_path, 'fail_on': fail_on})
        return self.exit_code, self.stdout


class DecideTests(unittest.TestCase):
    def test_breaking_in_patch_release_is_refused(self):
        self.assertIs(gate.decide('0.3.0', '0.3.1', True), False)

    def test_breaking_in_minor_bump_while_0x_is_allowed(self):
        self.assertIs(gate.decide('0.3.1', '0.4.0', True), True)

    def test_breaking_in_minor_bump_from_1_0_is_refused(self):
        self.assertIs(gate.decide('1.2.0', '1.3.0', True), False)

    def test_breaking_in_major_bump_from_1_0_is_allowed(self):
        self.assertIs(gate.decide('1.2.0', '2.0.0', True), True)

    def test_leaving_0x_for_1_0_counts_as_a_major_bump(self):
        self.assertIs(gate.decide('0.9.2', '1.0.0', True), True)

    def test_compatible_change_is_always_allowed(self):
        self.assertIs(gate.decide('0.3.0', '0.3.1', False), True)
        self.assertIs(gate.decide('1.2.0', '1.2.1', False), True)

    def test_breaking_without_any_version_bump_is_refused(self):
        self.assertIs(gate.decide('0.3.0', '0.3.0', True), False)


class PreviousTagTests(unittest.TestCase):
    TAGS = ['win-v0.2.0', 'win-v0.2.1', 'win-v0.2.1-rc.3', 'win-v0.2.3', 'win-v0.3.0-rc.1',
            'win-v0.10.0', 'v9.9.9', 'win-vbanana', 'win-v0.3.0']

    def test_picks_highest_version_below_the_release(self):
        self.assertEqual(gate.previous_tag(self.TAGS, '0.3.0'), 'win-v0.2.3')

    def test_ignores_release_candidates(self):
        # 0.3.0-rc.1 is lower than 0.3.0 on a naive compare, but it never counts as a release
        self.assertEqual(gate.previous_tag(['win-v0.2.1', 'win-v0.2.9-rc.4'], '0.3.0'),
                         'win-v0.2.1')

    def test_compares_numbers_not_strings(self):
        self.assertEqual(gate.previous_tag(self.TAGS, '0.11.0'), 'win-v0.10.0')

    def test_release_itself_and_higher_tags_are_excluded(self):
        self.assertEqual(gate.previous_tag(self.TAGS, '0.2.1'), 'win-v0.2.0')

    def test_no_lower_tag_gives_none(self):
        self.assertIsNone(gate.previous_tag(self.TAGS, '0.1.0'))
        self.assertIsNone(gate.previous_tag([], '0.3.0'))

    def test_release_version_may_carry_an_rc_suffix(self):
        self.assertEqual(gate.previous_tag(self.TAGS, '0.3.0-rc.2'), 'win-v0.2.3')

    def test_v_tags_count_next_to_win_v_ones(self):
        # #32: releases are vX.Y.Z from 0.3.0; win-vX.Y.Z is the old name and the 0.3.x mirror
        tags = ['win-v0.2.4', 'v0.3.0', 'v0.3.1-rc.1', 'v0.3.1', 'v1.0', 'v0.3.2-beta', 'models-r32',
                'vbanana', 'v.1.0.1']
        self.assertEqual(gate.previous_tag(tags, '0.3.1'), 'v0.3.0')
        self.assertEqual(gate.previous_tag(tags, '0.3.2'), 'v0.3.1')
        self.assertEqual(gate.previous_tag(tags, '0.3.0'), 'win-v0.2.4')
        self.assertEqual(gate.previous_tag(tags, '0.3.2-rc.1'), 'v0.3.1')
        self.assertIsNone(gate.previous_tag(tags, '0.2.0'))

    def test_a_version_with_both_tags_gives_the_v_tag_whatever_the_order(self):
        for tags in (['win-v0.3.0', 'v0.3.0'], ['v0.3.0', 'win-v0.3.0']):
            self.assertEqual(gate.previous_tag(tags, '0.3.1'), 'v0.3.0')
        # a mirror-only version (the old name) is still found, and a newer one beats an older pair
        self.assertEqual(gate.previous_tag(['v0.3.0', 'win-v0.3.0', 'win-v0.3.1'], '0.3.2'), 'win-v0.3.1')

    def test_the_prefix_of_a_tag_is_stripped_to_read_its_version(self):
        self.assertEqual(gate.tag_version('v0.3.0'), '0.3.0')
        self.assertEqual(gate.tag_version('win-v0.3.0'), '0.3.0')
        self.assertIsNone(gate.tag_version('0.3.0'))
        self.assertIsNone(gate.tag_version('models-r32'))


class ParseFindingsTests(unittest.TestCase):
    def test_json_list_becomes_readable_lines(self):
        lines = gate.format_findings(json.dumps([_finding()]))
        self.assertEqual(len(lines), 1)
        self.assertIn('response-required-property-removed', lines[0])
        self.assertIn('POST /v1/audio/transcriptions', lines[0])
        self.assertIn('removed the required property `text`', lines[0])

    def test_source_file_paths_are_not_printed(self):
        self.assertNotIn('/some/where', ' '.join(gate.format_findings(json.dumps([_finding()]))))

    def test_empty_list_is_no_lines(self):
        self.assertEqual(gate.format_findings('[]'), [])

    def test_non_json_output_is_passed_through_as_text(self):
        self.assertEqual(gate.format_findings('boom: something\n'), ['boom: something'])


class RepoCase(unittest.TestCase):
    """A throw-away repository with real tags."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.repo = os.path.join(self.tmp, 'repo')
        os.makedirs(os.path.join(self.repo, 'docs', 'api'))
        self.git('init', '-q')
        self.git('config', 'user.email', 'test@example.invalid')
        self.git('config', 'user.name', 'Test')
        self.git('config', 'commit.gpgsign', 'false')
        self.git('config', 'tag.gpgsign', 'false')

    def git(self, *args):
        subprocess.run(['git', '-C', self.repo, *args], check=True, capture_output=True)

    def commit(self, name, spec=None, tag=None):
        if spec is not None:
            with open(os.path.join(self.repo, SPEC_PATH), 'w', encoding='utf-8') as f:
                f.write(spec)
        else:
            with open(os.path.join(self.repo, name), 'w', encoding='utf-8') as f:
                f.write(name)
        self.git('add', '-A')
        self.git('commit', '-q', '-m', name)
        if tag:
            self.git('tag', tag)

    def head_spec(self, text='HEAD-SPEC'):
        path = os.path.join(self.tmp, 'head.yaml')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)
        return path

    def run_gate(self, runner, release='0.3.1', **kw):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = gate.run_gate(self.repo, kw.get('base_ref', 'HEAD'), self.head_spec(),
                                 release, runner, spec_path=SPEC_PATH, branch=kw.get('branch', False),
                                 allow_no_base=kw.get('allow_no_base', True))
        return code, out.getvalue()


class GateFlowTests(RepoCase):
    """The decision flow."""

    def test_compares_head_with_the_spec_of_the_previous_release_tag(self):
        self.commit('a', spec='OLD-SPEC', tag='win-v0.3.0')
        self.commit('b', spec='NEWER-SPEC-NOT-RELEASED')
        runner = FakeRunner()
        code, out = self.run_gate(runner)
        self.assertEqual(code, 0)
        self.assertEqual(len(runner.calls), 1)
        self.assertEqual(runner.calls[0]['base_text'], 'OLD-SPEC')
        self.assertEqual(runner.calls[0]['fail_on'], 'ERR')
        self.assertIn('win-v0.3.0', out)

    def test_no_breaking_change_passes(self):
        self.commit('a', spec='S', tag='win-v0.3.0')
        code, out = self.run_gate(FakeRunner(exit_code=0))
        self.assertEqual(code, 0)
        self.assertIn('no breaking changes', out.lower())

    def test_breaking_change_in_a_patch_release_fails_and_lists_it(self):
        self.commit('a', spec='S', tag='win-v0.3.0')
        code, out = self.run_gate(FakeRunner(exit_code=1, findings=[_finding()]), release='0.3.1')
        self.assertEqual(code, 1)
        self.assertIn('removed the required property `text`', out)
        self.assertIn('0.3.0', out)
        self.assertIn('0.3.1', out)

    def test_breaking_change_in_a_minor_bump_passes_but_prints_the_list(self):
        self.commit('a', spec='S', tag='win-v0.3.1')
        code, out = self.run_gate(FakeRunner(exit_code=1, findings=[_finding()]), release='0.4.0')
        self.assertEqual(code, 0)
        self.assertIn('removed the required property `text`', out)
        self.assertIn('allowed', out.lower())

    def test_no_spec_at_the_previous_tag_passes_without_calling_oasdiff(self):
        self.commit('a', tag='win-v0.2.3')           # a release that predates docs/api
        runner = FakeRunner(exit_code=1, findings=[_finding()])
        code, out = self.run_gate(runner, release='0.3.0')
        self.assertEqual(code, 0)
        self.assertEqual(runner.calls, [])
        self.assertIn('no base spec at win-v0.2.3', out)

        self.assertEqual(self.run_gate(runner, release='0.3.0', allow_no_base=False)[0], 2)
        self.assertEqual(runner.calls, [])

    def test_no_previous_release_tag_at_all_passes_only_when_that_is_allowed(self):
        self.commit('a')
        runner = FakeRunner(exit_code=1, findings=[_finding()])
        for allowed, want in ((True, 0), (False, 2)):
            code, out = self.run_gate(runner, release='0.3.0', allow_no_base=allowed)
            self.assertEqual(code, want)
            self.assertEqual(runner.calls, [])
            self.assertIn('no previous release tag', out)

    def test_a_branch_is_compared_with_the_last_release(self):
        """#394: also when that release has the version the description still says."""
        self.commit('a', spec='OLD', tag='v0.3.0')
        self.commit('b', spec='RELEASED', tag='v0.4.0')
        self.commit('c', spec='LATER')
        for version, breaking, want in (('0.4.0', False, 0), ('0.4.0', True, 1), ('0.4.1', True, 1),
                                        ('0.5.0', True, 0)):
            runner = FakeRunner(exit_code=int(breaking), findings=[_finding()])
            code, out = self.run_gate(runner, release=version, branch=True)
            self.assertEqual((code, runner.calls[0]['base_text']), (want, 'RELEASED'), version)

    def test_the_tag_of_the_project_this_one_began_as_is_no_release(self):
        self.commit('a', tag='v1.0.0')              # 2023, without a spec
        self.commit('b', spec='RELEASED', tag='v0.4.0')
        runner = FakeRunner()
        self.assertEqual(self.run_gate(runner, release='0.4.1', branch=True)[0], 0)
        self.assertEqual(runner.calls[0]['base_text'], 'RELEASED')
        self.git('tag', '-f', 'v1.0.0')             # one of our own has a spec, and counts
        with self.assertRaises(gate.GateError):
            self.run_gate(runner, release='0.4.1', branch=True)

    def test_a_description_older_than_the_last_release_is_an_error(self):
        self.commit('a', spec='S', tag='v0.4.0')
        with self.assertRaises(gate.GateError) as caught:
            self.run_gate(FakeRunner(), release='0.3.0', branch=True)
        self.assertIn('0.4.0', str(caught.exception))
        self.assertIn('info.version', str(caught.exception))

    def test_rc_tags_are_never_the_base(self):
        self.commit('a', spec='RELEASED', tag='win-v0.3.0')
        self.commit('b', spec='RC-SPEC', tag='win-v0.3.1-rc.1')
        runner = FakeRunner()
        self.run_gate(runner, release='0.3.2')
        self.assertEqual(runner.calls[0]['base_text'], 'RELEASED')

    def test_a_v_tag_is_the_base_and_the_mirror_on_the_same_commit_changes_nothing(self):
        self.commit('a', spec='OLD', tag='win-v0.2.4')
        self.commit('b', spec='RELEASED', tag='v0.3.0')
        self.git('tag', 'win-v0.3.0')                 # the CI mirror: same commit, old name
        runner = FakeRunner()
        code, out = self.run_gate(runner, release='0.3.1')
        self.assertEqual((code, runner.calls[0]['base_text']), (0, 'RELEASED'))
        self.assertIn('against v0.3.0', out)

    def test_oasdiff_failing_to_run_is_an_error_not_a_pass(self):
        self.commit('a', spec='S', tag='win-v0.3.0')
        code, out = self.run_gate(FakeRunner(exit_code=102, stdout='Error: failed to load'),
                                  release='0.3.1')
        self.assertEqual(code, 2)
        self.assertIn('failed to load', out)

    def test_base_ref_limits_which_tags_count(self):
        self.commit('a', spec='ON-BRANCH', tag='win-v0.3.0')
        self.git('checkout', '-q', '-b', 'side')
        self.commit('b', spec='ONLY-ON-SIDE', tag='win-v0.3.2')
        self.git('checkout', '-q', '-')
        runner = FakeRunner()
        self.run_gate(runner, release='0.3.5', base_ref='HEAD')
        self.assertEqual(runner.calls[0]['base_text'], 'ON-BRANCH')


class ControlTests(RepoCase):
    """`--control`: the gate shows that it catches a change that breaks the API."""

    SPEC = 'info:\n  version: 0.4.0\npaths:\n  /health:\n    get: {}\n  /v1/models:\n    get: {}\n'

    def control(self, runner):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            return gate.run_control(self.repo, 'HEAD', runner), out.getvalue()

    def test_it_takes_a_path_away_from_the_last_release(self):
        self.commit('a', spec=self.SPEC, tag='v0.4.0')
        seen = []

        def text(path):
            with open(path, encoding='utf-8') as f:
                return f.read()

        def runner(base, head, fail_on):
            seen.append([text(base), text(head)])
            return int(seen[-1][0] != seen[-1][1]), '[]'
        self.assertEqual(self.control(runner)[0], 0)
        same, broken = seen
        self.assertEqual(same, [self.SPEC, self.SPEC])
        self.assertEqual(broken[0], self.SPEC)
        self.assertNotIn('  /v1/models:\n', broken[1])

    def test_a_gate_that_sees_nothing_or_too_much_fails_it(self):
        self.commit('a', spec=self.SPEC, tag='v0.4.0')
        for answer in (0, 1, 102):
            code, out = self.control(lambda *a, answer=answer: (answer, '[]'))
            self.assertEqual(code, 2, answer)
            self.assertIn('CONTROL FAILED', out)

    def test_no_release_or_no_such_path_fails_it(self):
        self.commit('a')
        with self.assertRaises(gate.GateError):
            self.control(FakeRunner())
        self.commit('b', spec='info:\n  version: 0.4.0\n', tag='v0.4.0')
        with self.assertRaises(gate.GateError):
            self.control(FakeRunner())


def changelog_versions(text):
    """[(X, Y, Z, whether it is a candidate)] of the headings `## X.Y.Z[-rc.N]`, newest first."""
    found = re.findall(r'^## (\d+\.\d+\.\d+(?:-rc\.\d+)?)\b', text, re.M)
    return [gate.parse_version(version) for version in found]


def left_behind(version, changelog):
    """Why the description's version is not that of the next release, or None."""
    versions, here = changelog_versions(changelog), gate.parse_version(version)
    # changes that are not released, with or without the version they are for: `## 未發佈（0.5.0）`
    coming = re.search(r'^## 未發佈(?:（(\d+\.\d+\.\d+)）)?\s*$', changelog, re.M)
    named = [gate.parse_version(coming[1])] if coming and coming[1] else []
    newest = max(v[:3] for v in versions + named)
    if here[3]:
        return 'info.version carries no -rc.N'
    if here[:3] < newest:
        return 'the CHANGELOG is at %d.%d.%d already' % newest
    released = [v[:3] for v in versions if not v[3]]
    if here[:3] in released and coming:
        return 'that version is released, and the CHANGELOG has changes after it'
    return None


class TheVersionInTheDescription(unittest.TestCase):
    """#394: it stood at 0.3.0 until 0.4.1, and the gate compared nothing on a branch."""

    def test_it_is_the_one_of_the_next_release(self):
        with open(os.path.join(REPO, 'CHANGELOG.md'), encoding='utf-8') as f:
            changelog = f.read()
        version = gate.spec_version(os.path.join(REPO, SPEC_PATH))
        self.assertIsNone(left_behind(version, changelog),
                          'set info.version of docs/api/openapi.yaml and version of pyproject.toml')

    def test_when_it_counts_as_left_behind(self):
        for version, headings, behind in (
                ('0.4.1', '## 0.4.1-rc.1\n## 0.4.0\n', False),
                ('0.4.1', '## 未發佈\n## 0.4.1-rc.1\n## 0.4.0\n', False),
                ('0.4.1', '## 0.4.1\n## 0.4.1-rc.1\n', False),              # the release itself
                ('0.4.1', '## 未發佈\n## 0.4.1\n## 0.4.1-rc.1\n', True),
                ('0.5.0', '## 未發佈\n## 0.4.1\n', False),
                ('0.4.1', '## 未發佈（0.5.0）\n## 0.4.1-rc.1\n', True),
                ('0.5.0', '## 未發佈（0.5.0）\n## 0.4.1-rc.1\n', False),
                ('0.4.1', '## 0.5.0-rc.1\n## 0.4.1\n', True),
                ('0.3.0', '## 0.4.1-rc.1\n## 0.4.0\n', True),
                ('0.4.1-rc.1', '## 0.4.1-rc.1\n', True)):
            self.assertEqual(left_behind(version, headings) is not None, behind, (version, headings))


class MainTests(unittest.TestCase):
    def test_a_release_with_another_version_than_the_description_is_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'o.yaml')
            with open(path, 'w', encoding='utf-8') as f:
                f.write('info:\n  version: 0.4.0\n')
            for release in ('0.4.1', '0.5.0-rc.1'):
                err = io.StringIO()
                with contextlib.redirect_stderr(err):
                    code = gate.main(['--head-spec', path, '--release-version', release],
                                     runner=FakeRunner())
                self.assertEqual(code, 2)
                self.assertIn('0.4.0', err.getvalue())

    def test_missing_head_spec_is_exit_2(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            code = gate.main(['--head-spec', '/nonexistent/openapi.yaml',
                              '--release-version', '0.3.0'], runner=FakeRunner())
        self.assertEqual(code, 2)
        self.assertIn('/nonexistent/openapi.yaml', err.getvalue())

    def test_bad_release_version_is_exit_2(self):
        with contextlib.redirect_stderr(io.StringIO()):
            code = gate.main(['--release-version', 'three'], runner=FakeRunner())
        self.assertEqual(code, 2)

    def test_release_version_defaults_to_the_head_specs_info_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'o.yaml')
            with open(path, 'w', encoding='utf-8') as f:
                f.write('openapi: 3.1.0\ninfo:\n  title: t\n  version: 0.4.2\npaths: {}\n')
            self.assertEqual(gate.spec_version(path), '0.4.2')

    def test_missing_oasdiff_binary_is_exit_2_with_a_reason(self):
        runner = gate.make_runner('/nonexistent/oasdiff-binary')
        with self.assertRaises(gate.GateError) as cm:
            runner(__file__, __file__, 'ERR')
        self.assertIn('oasdiff', str(cm.exception))


FIXTURE_BASE = """\
openapi: 3.1.0
info: {title: t, version: 0.3.0}
paths:
  /v1/x:
    post:
      operationId: x
      requestBody:
        content:
          application/json:
            schema:
              type: object
              properties:
                a: {type: string}
      responses:
        '200':
          description: ok
          content:
            application/json:
              schema:
                type: object
                required: [text]
                properties:
                  text: {type: string}
"""
# a REQUIRED request field appears: breaking per docs/api/compatibility.md
FIXTURE_BREAKING = FIXTURE_BASE.replace(
    "              type: object\n              properties:\n                a:",
    "              type: object\n              required: [b]\n              properties:\n"
    "                b: {type: string}\n                a:")


class OasdiffIntegrationTests(unittest.TestCase):
    def setUp(self):
        binary = os.environ.get('OASDIFF') or shutil.which('oasdiff')
        if not binary:
            if os.environ.get('REQUIRE_OASDIFF') == '1':
                self.fail('REQUIRE_OASDIFF=1 but no oasdiff binary (set OASDIFF or put it on PATH)')
            self.skipTest('oasdiff binary not found (set OASDIFF=<path> or put it on PATH); '
                          'CI sets REQUIRE_OASDIFF=1 so this test cannot be skipped there')
        self.binary = binary
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def write(self, name, text):
        path = os.path.join(self.tmp, name)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)
        return path

    def test_a_new_required_request_field_is_reported_as_breaking(self):
        runner = gate.make_runner(self.binary)
        base = self.write('base.yaml', FIXTURE_BASE)
        self.assertEqual(runner(base, self.write('same.yaml', FIXTURE_BASE), 'ERR')[0], 0)
        code, out = runner(base, self.write('new.yaml', FIXTURE_BREAKING), 'ERR')
        self.assertEqual(code, 1)
        lines = gate.format_findings(out)
        self.assertTrue(any('request-property-became-required' in l or 'required' in l
                            for l in lines), lines)


if __name__ == '__main__':
    unittest.main()
