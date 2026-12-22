# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tests for tools/python_currency.py (issue #38: fail a release whose bundled Python is not the
latest patch of its branch).

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_python_currency -v

No network: every fetcher is injected. The recorded data below is a trimmed copy of
https://peps.python.org/api/release-cycle.json as it stood on 2026-12-10 (3.12 and 3.13 in
security, 3.14 in bugfix) and of the python.org installer list at the same date (3.12.10 is the
last 3.12 release with a Windows installer; 3.14.0 .. 3.14.2 have one).
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import datetime
import importlib.util
import io
import json
import os
import unittest
import urllib.error

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SPEC = importlib.util.spec_from_file_location(
    'python_currency', os.path.join(REPO, 'tools', 'python_currency.py'))
pc = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(pc)

TODAY = datetime.date(2026, 12, 10)

CYCLE = {
    '3.12': {'branch': '3.12', 'pep': 693, 'status': 'security',
             'first_release': '2023-10-02', 'end_of_life': '2028-10'},
    '3.13': {'branch': '3.13', 'pep': 719, 'status': 'security',
             'first_release': '2024-10-07', 'end_of_life': '2029-10'},
    '3.14': {'branch': '3.14', 'pep': 745, 'status': 'bugfix',
             'first_release': '2025-10-07', 'end_of_life': '2030-10'},
    '3.15': {'branch': '3.15', 'pep': 790, 'status': 'prerelease',
             'first_release': '2026-10-09', 'end_of_life': '2031-10'},
    '3.8': {'branch': '3.8', 'pep': 569, 'status': 'end-of-life',
            'first_release': '2019-10-14', 'end_of_life': '2024-10-07'},
}
V312 = ['3.12.%d' % n for n in range(0, 11)]       # 3.12.0 .. 3.12.10
V314 = ['3.14.0', '3.14.1', '3.14.2']


def cycle(minor, **override):
    record = dict(CYCLE[minor])
    record.update(override)
    return record


class FakeHead:
    """Stands in for the HEAD request: `urls` maps a URL to a status; anything else is 404."""

    def __init__(self, urls=(), error=None, statuses=None):
        self.urls = set(urls)
        self.statuses = dict(statuses or {})
        self.error = error
        self.calls = []

    def __call__(self, url):
        self.calls.append(url)
        if self.error is not None:
            raise self.error
        if url in self.statuses:
            return self.statuses[url]
        return 200 if url in self.urls else 404


def installer_urls(versions):
    return [pc.installer_url(v) for v in versions]


def fake_cycle(data=CYCLE, error=None):
    def fetch():
        if error is not None:
            raise error
        return data
    return fetch


def run(argv, *, data=CYCLE, cycle_error=None, head=None):
    out = io.StringIO()
    head = head or FakeHead(installer_urls(V314))
    code = pc.main(argv, fetch_cycle=fake_cycle(data, cycle_error), head=head, today=TODAY, out=out)
    return code, out.getvalue(), head


class ParseVersion(unittest.TestCase):
    def test_final_release(self):
        self.assertEqual(pc.parse_version('3.14.2'), (3, 14, 2))

    def test_rejects_what_is_not_a_final_x_y_z(self):
        for bad in ('3.14', '3.14.2rc1', '3.14.2-slim', 'v3.14.2', '', '3.x.2'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                pc.parse_version(bad)


class VerdictTable(unittest.TestCase):
    def verdict(self, pinned, versions, minor, **override):
        return pc.windows_verdict(pinned, versions, cycle(minor, **override), today=TODAY)

    def test_current_patch_in_bugfix_is_ok(self):
        v = self.verdict('3.14.2', V314, '3.14')
        self.assertEqual(v.kind, pc.OK)
        self.assertTrue(v.ok)

    def test_older_patch_when_a_newer_one_exists(self):
        v = self.verdict('3.14.1', V314, '3.14')
        self.assertEqual(v.kind, pc.NEWER_PATCH)
        self.assertEqual(v.newest, '3.14.2')
        self.assertIn('3.14.2', v.message)
        self.assertFalse(v.ok)

    def test_3_12_10_while_3_12_is_security_only(self):
        # The bug that opened #38: 3.12.10 is the last 3.12 Windows installer, and nothing newer
        # is on the list, so "no newer patch" must not be read as "current".
        v = self.verdict('3.12.10', V312, '3.12')
        self.assertEqual(v.kind, pc.NOT_BUGFIX)
        self.assertFalse(v.ok)
        self.assertIn('3.12', v.message)

    def test_eol_status_wins_over_everything(self):
        v = self.verdict('3.12.10', V312, '3.12', status='end-of-life')
        self.assertEqual(v.kind, pc.EOL)

    def test_eol_date_in_the_past_wins_even_if_status_is_stale(self):
        v = self.verdict('3.14.2', V314, '3.14', end_of_life='2026-10')
        self.assertEqual(v.kind, pc.EOL)

    def test_eol_month_counts_from_its_first_day(self):
        before = pc.windows_verdict('3.14.2', V314, cycle('3.14', end_of_life='2027-01'),
                                    today=datetime.date(2026, 12, 31))
        inside = pc.windows_verdict('3.14.2', V314, cycle('3.14', end_of_life='2027-01'),
                                    today=datetime.date(2027, 1, 1))
        self.assertEqual(before.kind, pc.OK)
        self.assertEqual(inside.kind, pc.EOL)

    def test_full_date_eol_is_understood_too(self):
        v = pc.windows_verdict('3.8.20', ['3.8.20'], CYCLE['3.8'], today=TODAY)
        self.assertEqual(v.kind, pc.EOL)

    def test_a_branch_still_in_prerelease_is_not_a_bundle_target(self):
        v = self.verdict('3.15.0', ['3.15.0'], '3.15')
        self.assertEqual(v.kind, pc.NOT_STABLE)

    def test_pinned_without_an_installer(self):
        v = self.verdict('3.14.9', V314, '3.14')
        self.assertEqual(v.kind, pc.NO_INSTALLER)

    def test_empty_installer_list_is_not_ok(self):
        v = self.verdict('3.14.2', [], '3.14')
        self.assertEqual(v.kind, pc.NO_INSTALLER)

    def test_installers_of_another_minor_are_ignored(self):
        v = self.verdict('3.14.2', V314 + ['3.15.0', '3.13.9'], '3.14')
        self.assertEqual(v.kind, pc.OK)

    def test_unknown_branch(self):
        v = pc.windows_verdict('3.99.0', ['3.99.0'], None, today=TODAY)
        self.assertEqual(v.kind, pc.UNKNOWN_BRANCH)
        self.assertFalse(v.ok)

    def test_only_ok_is_ok(self):
        kinds = {pc.OK, pc.NEWER_PATCH, pc.NOT_BUGFIX, pc.EOL, pc.NOT_STABLE,
                 pc.NO_INSTALLER, pc.UNKNOWN_BRANCH}
        self.assertEqual(len(kinds), 7)
        for kind in kinds:
            self.assertEqual(pc.Verdict(kind, 'm').ok, kind == pc.OK)


class InstallerProbe(unittest.TestCase):
    def test_url_is_the_amd64_installer(self):
        self.assertEqual(pc.installer_url('3.14.2'),
                         'https://www.python.org/ftp/python/3.14.2/python-3.14.2-amd64.exe')

    def test_walks_patch_numbers_until_the_first_404(self):
        head = FakeHead(installer_urls(V312))
        self.assertEqual(pc.windows_installer_versions('3.12.10', head), ['3.12.10'])
        self.assertEqual(head.calls[-1], pc.installer_url('3.12.11'))

    def test_collects_every_newer_patch(self):
        head = FakeHead(installer_urls(V314))
        self.assertEqual(pc.windows_installer_versions('3.14.0', head),
                         ['3.14.0', '3.14.1', '3.14.2'])

    def test_pinned_without_installer_gives_an_empty_list(self):
        head = FakeHead(installer_urls(V312))
        self.assertEqual(pc.windows_installer_versions('3.12.11', head), [])

    def test_an_unexpected_status_is_a_check_failure_not_a_404(self):
        head = FakeHead(statuses={pc.installer_url('3.14.2'): 403})
        with self.assertRaises(pc.CheckError):
            pc.windows_installer_versions('3.14.2', head)

    def test_network_failure_is_a_check_failure(self):
        head = FakeHead(error=pc.CheckError('timed out'))
        with self.assertRaises(pc.CheckError):
            pc.windows_installer_versions('3.14.2', head)


class FakeOpener:
    """urlopen stand-in: a list of outcomes (exceptions are raised, others returned)."""

    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.calls = []

    def __call__(self, request, timeout=None):
        self.calls.append((request.get_method(), request.full_url, timeout))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class Response:
    def __init__(self, status=200, body=b''):
        self.status = status
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def http_error(code):
    return urllib.error.HTTPError('https://x/', code, 'err', {}, None)


class HttpLayer(unittest.TestCase):
    def setUp(self):
        self.sleeps = []

    def head(self, outcomes, attempts=3):
        opener = FakeOpener(outcomes)
        status = pc.http_head('https://x/f', opener=opener, attempts=attempts,
                              sleep=self.sleeps.append)
        return status, opener

    def test_200(self):
        status, opener = self.head([Response(200)])
        self.assertEqual(status, 200)
        self.assertEqual(opener.calls[0][0], 'HEAD')
        self.assertIsNotNone(opener.calls[0][2], 'a timeout is always set')

    def test_404_is_an_answer_and_is_not_retried(self):
        status, opener = self.head([http_error(404)])
        self.assertEqual(status, 404)
        self.assertEqual(len(opener.calls), 1)

    def test_retries_a_dropped_connection_then_succeeds(self):
        status, opener = self.head([urllib.error.URLError('reset'), TimeoutError(), Response(200)])
        self.assertEqual(status, 200)
        self.assertEqual(len(opener.calls), 3)
        self.assertEqual(len(self.sleeps), 2)

    def test_retries_a_503(self):
        status, _ = self.head([http_error(503), Response(200)])
        self.assertEqual(status, 200)

    def test_gives_up_after_the_last_attempt(self):
        with self.assertRaises(pc.CheckError):
            self.head([urllib.error.URLError('down')] * 3)

    def test_persistent_503_is_a_check_failure(self):
        with self.assertRaises(pc.CheckError):
            self.head([http_error(503)] * 3)

    def test_other_http_errors_are_returned_for_the_caller_to_judge(self):
        status, opener = self.head([http_error(403)])
        self.assertEqual(status, 403)
        self.assertEqual(len(opener.calls), 1)

    def test_release_cycle_is_parsed(self):
        body = json.dumps(CYCLE).encode()
        data = pc.fetch_release_cycle(opener=FakeOpener([Response(200, body)]),
                                      attempts=1, sleep=self.sleeps.append)
        self.assertEqual(data['3.14']['status'], 'bugfix')

    def test_release_cycle_that_is_not_json_is_a_check_failure(self):
        with self.assertRaises(pc.CheckError):
            pc.fetch_release_cycle(opener=FakeOpener([Response(200, b'<html>')]),
                                   attempts=1, sleep=self.sleeps.append)

    def test_release_cycle_without_branches_is_a_check_failure(self):
        for body in (b'[]', b'{}', b'"x"'):
            with self.subTest(body=body), self.assertRaises(pc.CheckError):
                pc.fetch_release_cycle(opener=FakeOpener([Response(200, body)]),
                                       attempts=1, sleep=self.sleeps.append)

    def test_release_cycle_http_error_is_a_check_failure(self):
        with self.assertRaises(pc.CheckError):
            pc.fetch_release_cycle(opener=FakeOpener([http_error(404)]),
                                   attempts=1, sleep=self.sleeps.append)


class ImageMinor(unittest.TestCase):
    def test_tags(self):
        cases = {
            'python:3.14-slim': (3, 14),
            'python:3.14.2-slim-bookworm': (3, 14),
            'python:3.13': (3, 13),
            'docker.io/library/python:3.14-alpine': (3, 14),
            'registry.example/proxy/python:3.14-slim@sha256:' + 'a' * 64: (3, 14),
            'python:3.14-slim-bookworm@sha256:' + 'b' * 64: (3, 14),
        }
        for ref, want in cases.items():
            with self.subTest(ref=ref):
                self.assertEqual(pc.image_minor(ref), want)

    def test_refuses_what_it_cannot_read(self):
        for ref in ('ubuntu:24.04', 'python:slim', 'python:latest', 'python', '',
                    'python@sha256:' + 'a' * 64, 'mypython:3.14'):
            with self.subTest(ref=ref), self.assertRaises(ValueError):
                pc.image_minor(ref)


class WindowsCli(unittest.TestCase):
    def test_current_in_release_mode_passes(self):
        code, out, _ = run(['windows', '--pinned', '3.14.2'])
        self.assertEqual(code, 0)
        self.assertIn('ok', out.splitlines()[0])
        self.assertNotIn('::error', out)
        self.assertNotIn('::warning', out)

    def test_default_mode_is_release(self):
        code, _, _ = run(['windows', '--pinned', '3.14.1'])
        self.assertEqual(code, 1)

    def test_newer_patch_fails_release_with_an_error_annotation(self):
        code, out, _ = run(['windows', '--pinned', '3.14.1', '--mode', 'release'])
        self.assertEqual(code, 1)
        self.assertRegex(out, r'(?m)^::error[^\n]*3\.14\.2')

    def test_newer_patch_only_warns_in_warn_mode(self):
        code, out, _ = run(['windows', '--pinned', '3.14.1', '--mode', 'warn'])
        self.assertEqual(code, 0)
        self.assertRegex(out, r'(?m)^::warning[^\n]*3\.14\.2')
        self.assertNotIn('::error', out)

    def test_3_12_10_fails_release(self):
        head = FakeHead(installer_urls(V312))
        code, out, _ = run(['windows', '--pinned', '3.12.10'], head=head)
        self.assertEqual(code, 1)
        self.assertRegex(out, r'(?m)^::error[^\n]*bugfix')

    def test_branch_eol_fails_release(self):
        code, out, _ = run(['windows', '--pinned', '3.8.20'],
                           head=FakeHead(installer_urls(['3.8.20'])))
        self.assertEqual(code, 1)
        self.assertIn('::error', out)

    def test_network_failure_on_the_cycle_is_could_not_check_not_ok(self):
        code, out, _ = run(['windows', '--pinned', '3.14.2'],
                           cycle_error=pc.CheckError('timed out'))
        self.assertEqual(code, 2)
        self.assertIn('could not check', out)
        self.assertRegex(out, r'(?m)^::error')
        self.assertNotRegex(out, r'(?m)^ok')

    def test_network_failure_on_an_installer_probe_is_could_not_check(self):
        code, out, _ = run(['windows', '--pinned', '3.14.2'],
                           head=FakeHead(error=pc.CheckError('connection reset')))
        self.assertEqual(code, 2)
        self.assertIn('could not check', out)

    def test_network_failure_in_warn_mode_warns_and_exits_zero(self):
        code, out, _ = run(['windows', '--pinned', '3.14.2', '--mode', 'warn'],
                           cycle_error=pc.CheckError('timed out'))
        self.assertEqual(code, 0)
        self.assertRegex(out, r'(?m)^::warning[^\n]*could not check')
        self.assertNotRegex(out, r'(?m)^ok')

    def test_unreadable_pinned_version_is_a_usage_error_in_both_modes(self):
        for mode in ('release', 'warn'):
            with self.subTest(mode=mode):
                code, out, _ = run(['windows', '--pinned', '3.14', '--mode', mode])
                self.assertEqual(code, 2)
                self.assertIn('::error', out)

    def test_branch_missing_from_the_cycle_data_fails_release(self):
        data = {k: v for k, v in CYCLE.items() if k != '3.14'}
        code, out, _ = run(['windows', '--pinned', '3.14.2'], data=data)
        self.assertEqual(code, 1)
        self.assertIn('::error', out)

    def test_next_minor_installer_is_reported_for_information_only(self):
        head = FakeHead(installer_urls(V314 + ['3.15.0']))
        code, out, _ = run(['windows', '--pinned', '3.14.2'], head=head)
        self.assertEqual(code, 0)
        self.assertIn('info: 3.15.0', out)
        self.assertIn(pc.installer_url('3.15.0'), head.calls)

    def test_next_minor_probe_failure_does_not_change_the_verdict(self):
        class FailsOnNext(FakeHead):
            def __call__(self, url):
                if '3.15.0' in url:
                    raise pc.CheckError('reset')
                return super().__call__(url)
        code, out, _ = run(['windows', '--pinned', '3.14.2'],
                           head=FailsOnNext(installer_urls(V314)))
        self.assertEqual(code, 0)
        self.assertNotIn('info: 3.15.0 has', out)


class ImageCli(unittest.TestCase):
    def test_bugfix_branch_passes(self):
        code, out, _ = run(['image', '--base', 'python:3.14-slim'])
        self.assertEqual(code, 0)
        self.assertNotIn('::', out)

    def test_security_only_warns_even_in_release_mode(self):
        code, out, _ = run(['image', '--base', 'python:3.13-slim', '--mode', 'release'])
        self.assertEqual(code, 0)
        self.assertRegex(out, r'(?m)^::warning[^\n]*security')

    def test_eol_fails_release(self):
        code, out, _ = run(['image', '--base', 'python:3.8-slim', '--mode', 'release'])
        self.assertEqual(code, 1)
        self.assertIn('::error', out)

    def test_eol_only_warns_in_warn_mode(self):
        code, out, _ = run(['image', '--base', 'python:3.8-slim', '--mode', 'warn'])
        self.assertEqual(code, 0)
        self.assertIn('::warning', out)

    def test_digest_pinned_reference(self):
        code, _, _ = run(['image', '--base', 'python:3.14-slim@sha256:' + 'c' * 64])
        self.assertEqual(code, 0)

    def test_network_failure_is_could_not_check(self):
        code, out, _ = run(['image', '--base', 'python:3.14-slim'],
                           cycle_error=pc.CheckError('timed out'))
        self.assertEqual(code, 2)
        self.assertIn('could not check', out)

    def test_network_failure_in_warn_mode_warns(self):
        code, out, _ = run(['image', '--base', 'python:3.14-slim', '--mode', 'warn'],
                           cycle_error=pc.CheckError('timed out'))
        self.assertEqual(code, 0)
        self.assertRegex(out, r'(?m)^::warning[^\n]*could not check')

    def test_unreadable_base_is_a_usage_error(self):
        code, out, _ = run(['image', '--base', 'ubuntu:24.04'])
        self.assertEqual(code, 2)
        self.assertIn('::error', out)

    def test_prerelease_minor_is_not_acceptable(self):
        code, _, _ = run(['image', '--base', 'python:3.15-slim'])
        self.assertEqual(code, 1)

    def test_unknown_minor_fails_release(self):
        code, _, _ = run(['image', '--base', 'python:3.99-slim'])
        self.assertEqual(code, 1)


DIGEST = '@sha256:' + 'd' * 64

# The shape of deploy/images/gateway/Dockerfile: a global ARG, a registry-prefixed FROM pinned
# by digest, a stage name, a second FROM, comments and a continued line between them.
GATEWAY_LIKE = '''\
# comment FROM python:2.7
ARG BASE_REGISTRY=docker.io

# Multi-arch index digest of python:3.14-slim
FROM ${BASE_REGISTRY}/library/python:3.14-slim%(d)s AS build
RUN echo hi \\
    && true
FROM ${BASE_REGISTRY}/library/python:3.14-slim%(d)s
COPY --from=build /opt /opt
''' % {'d': DIGEST}


class DockerfileBases(unittest.TestCase):
    def test_reads_every_python_from_with_the_registry_argument_expanded(self):
        self.assertEqual(pc.dockerfile_bases(GATEWAY_LIKE),
                         ['docker.io/library/python:3.14-slim' + DIGEST] * 2)

    def test_the_expanded_reference_is_one_image_minor_can_read(self):
        for ref in pc.dockerfile_bases(GATEWAY_LIKE):
            self.assertEqual(pc.image_minor(ref), (3, 14))

    def test_only_python_stages_are_returned(self):
        text = ('ARG R=docker.io\nFROM ${R}/library/python:3.14-slim AS a\n'
                'FROM ghcr.io/example/other:1 AS b\nFROM a\nFROM scratch\n')
        self.assertEqual(pc.dockerfile_bases(text), ['docker.io/library/python:3.14-slim'])

    def test_platform_flag_default_value_and_plain_variable_forms(self):
        text = ('ARG V=3.14\nARG R\nFROM --platform=linux/amd64 python:$V-slim\n'
                'FROM ${R:-quay.io}/library/python:${V}\n')
        self.assertEqual(pc.dockerfile_bases(text),
                         ['python:3.14-slim', 'quay.io/library/python:3.14'])

    def test_keyword_case_and_a_comment_between_continued_lines(self):
        text = 'from python:3.14-slim \\\n  # note\n  as base\n'
        self.assertEqual(pc.dockerfile_bases(text), ['python:3.14-slim'])

    def test_an_unresolvable_variable_is_refused_not_guessed(self):
        with self.assertRaises(ValueError):
            pc.dockerfile_bases('FROM ${MIRROR}/library/python:3.14-slim\n')

    def test_a_dockerfile_with_no_python_base_is_refused(self):
        with self.assertRaises(ValueError):
            pc.dockerfile_bases('FROM debian:13\nRUN true\n')

    def test_a_run_line_that_mentions_from_is_not_a_base(self):
        text = 'FROM python:3.14-slim\nRUN echo FROM python:2.7\n'
        self.assertEqual(pc.dockerfile_bases(text), ['python:3.14-slim'])


class DockerfileCli(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def write(self, name, text):
        path = os.path.join(self.tmp.name, name)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)
        return path

    def test_a_current_dockerfile_passes_and_names_the_file(self):
        path = self.write('Dockerfile', GATEWAY_LIKE)
        code, out, _ = run(['image', '--dockerfile', path])
        self.assertEqual(code, 0)
        self.assertIn(path, out)
        self.assertNotIn('::', out)

    def test_an_end_of_life_base_fails_release_and_names_the_file(self):
        path = self.write('Dockerfile', GATEWAY_LIKE.replace('3.14', '3.8'))
        code, out, _ = run(['image', '--dockerfile', path, '--mode', 'release'])
        self.assertEqual(code, 1)
        self.assertRegex(out, r'(?m)^::error[^\n]*Dockerfile')

    def test_the_same_in_warn_mode_only_warns(self):
        path = self.write('Dockerfile', GATEWAY_LIKE.replace('3.14', '3.8'))
        code, out, _ = run(['image', '--dockerfile', path, '--mode', 'warn'])
        self.assertEqual(code, 0)
        self.assertIn('::warning', out)

    def test_several_dockerfiles_one_bad_one_fails_all_are_reported(self):
        good = self.write('good', GATEWAY_LIKE)
        bad = self.write('bad', GATEWAY_LIKE.replace('3.14', '3.8'))
        code, out, _ = run(['image', '--dockerfile', good, '--dockerfile', bad])
        self.assertEqual(code, 1)
        self.assertIn(good, out)
        self.assertIn(bad, out)

    def test_an_unreadable_file_or_one_without_a_python_base_is_a_usage_error(self):
        code, out, _ = run(['image', '--dockerfile', os.path.join(self.tmp.name, 'missing')])
        self.assertEqual(code, 2)
        self.assertIn('::error', out)
        code, out, _ = run(['image', '--dockerfile', self.write('d', 'FROM debian:13\n')])
        self.assertEqual(code, 2)

    def test_base_and_dockerfile_are_alternatives_and_one_is_required(self):
        for argv in (['image'], ['image', '--base', 'python:3.14-slim', '--dockerfile', 'x']):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit):
                run(argv)

    def test_a_network_failure_is_could_not_check_for_a_dockerfile_too(self):
        path = self.write('Dockerfile', GATEWAY_LIKE)
        code, out, _ = run(['image', '--dockerfile', path], cycle_error=pc.CheckError('x'))
        self.assertEqual(code, 2)
        self.assertIn('could not check', out)

    def test_the_repositorys_own_dockerfiles_are_all_readable(self):
        # Control against the real files: the parser must find a python base in each of them.
        found = 0
        for name in ('gateway', 'accounts'):
            path = os.path.join(REPO, 'deploy', 'images', name, 'Dockerfile')
            with open(path, encoding='utf-8') as f:
                bases = pc.dockerfile_bases(f.read())
            self.assertTrue(bases, name)
            found += len(bases)
        self.assertGreaterEqual(found, 4)


if __name__ == '__main__':
    unittest.main()
