#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Python currency check (issue #38): fail a release whose bundled Python is not the latest patch
of a branch that still gets Windows installers.

    python tools/python_currency.py windows --pinned 3.14.2 [--mode release|warn]
    python tools/python_currency.py image --base python:3.14-slim [--mode release|warn]
    python tools/python_currency.py image --dockerfile deploy/images/gateway/Dockerfile ...

Why: the Windows MSI bundled Python 3.12.10, the last 3.12 release with a Windows installer
(3.12.11 and later are source-only), so every build after that shipped a Python without the
later security fixes and nothing said so.

`windows`
    Compares the pinned version (the workflow's PYTHON_VERSION) with python.org:

    - the release-cycle record of the pinned minor (https://peps.python.org/api/release-cycle.json);
    - the installers: HEAD https://www.python.org/ftp/python/<v>/python-<v>-amd64.exe for v =
      the pinned version and then each following patch number, until the first 404. The first
      404 ends the list, so 3.12.10 (3.12.11 has no installer) is the newest 3.12 installer.
    - for information only: whether <next minor>.0 already has an installer (an `info:` line).

    Verdicts (pure function `windows_verdict`), checked in this order:

    - `end-of-life`          the branch is past its end of life
    - `branch-not-stable`    the branch is still feature / prerelease
    - `branch-not-in-bugfix` the branch is security-only: no more Windows installers will come,
                             so the next minor must be adopted now
    - `no-installer`         the pinned version has no Windows installer (or does not exist)
    - `newer-patch`          a newer patch with a Windows installer exists
    - `ok`

`image`
    Reads the minor out of a python base image reference (`python:3.14-slim`,
    `registry/library/python:3.14.2-slim@sha256:...`; a digest pin is fine) and checks it in the
    release-cycle data: bugfix passes, security-only passes with a warning (it does not hold the
    release back, but the next minor is due), end of life / prerelease / unknown fail.

Modes and exit codes
    --mode release (default)  any non-ok verdict is a `::error::` line and exit 1;
                              a check that could not run is a `::error::` line and exit 2
    --mode warn               the same findings are `::warning::` lines and exit 0
    A bad argument is exit 2 in both modes. A network failure is "could not check", never "ok":
    it is retried (3 attempts, 20 s timeout each), and after that it counts as a failed check.

The `::error::` / `::warning::` lines are GitHub Actions workflow commands. Standard library
only. Tests: tests/test_python_currency.py (no network; the fetchers are injected).
"""
import argparse
import datetime
import json
import re
import sys
import time
import urllib.error
import urllib.request
from collections import namedtuple

RELEASE_CYCLE_URL = 'https://peps.python.org/api/release-cycle.json'
INSTALLER_URL = 'https://www.python.org/ftp/python/{v}/python-{v}-amd64.exe'
TIMEOUT = 20
ATTEMPTS = 3
BACKOFF = 2.0
USER_AGENT = 'python-currency-check (+https://github.com/iblislin/whisper-nib)'

OK = 'ok'
NEWER_PATCH = 'newer-patch'
NOT_BUGFIX = 'branch-not-in-bugfix'
EOL = 'end-of-life'
NOT_STABLE = 'branch-not-stable'
NO_INSTALLER = 'no-installer'
UNKNOWN_BRANCH = 'unknown-branch'

EXIT_OK, EXIT_FAILED, EXIT_COULD_NOT_CHECK = 0, 1, 2


class CheckError(Exception):
    """The check could not be carried out (network, bad data). Never read as "ok"."""


class Verdict(namedtuple('Verdict', 'kind message newest')):
    __slots__ = ()

    def __new__(cls, kind, message, newest=None):
        return super().__new__(cls, kind, message, newest)

    @property
    def ok(self):
        return self.kind == OK


_VERSION = re.compile(r'^(\d+)\.(\d+)\.(\d+)$')
_IMAGE = re.compile(
    r'^(?:[A-Za-z0-9._:\-]+/)*python:(\d+)\.(\d+)(?:\.\d+)?(?:-[A-Za-z0-9._\-]+)?'
    r'(?:@sha256:[0-9a-f]{64})?$')
_EOL_DATE = re.compile(r'^(\d{4})-(\d{2})(?:-(\d{2}))?$')


def parse_version(text):
    """`X.Y.Z` (a final release) -> (X, Y, Z). Raises ValueError otherwise."""
    m = _VERSION.match(text.strip())
    if not m:
        raise ValueError('not a final Python version X.Y.Z: %r' % text)
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def image_minor(ref):
    """`python:3.14-slim` and friends -> (3, 14). Raises ValueError for anything else."""
    m = _IMAGE.match(ref.strip())
    if not m:
        raise ValueError('not a python image reference with a version tag: %r' % ref)
    return int(m.group(1)), int(m.group(2))


_ARG_DEFAULT = re.compile(r'^([A-Za-z_][A-Za-z0-9_]*)(?:=(.*))?$')
_VARIABLE = re.compile(r'\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}|\$([A-Za-z_][A-Za-z0-9_]*)')


def _instructions(text):
    """A Dockerfile as (KEYWORD, rest): continuation lines joined, comments and blanks dropped
    (a comment line inside a continued instruction too)."""
    out, buf = [], ''
    for line in text.splitlines():
        if line.lstrip().startswith('#') or (not buf and not line.strip()):
            continue
        if line.rstrip().endswith('\\'):
            buf += line.rstrip()[:-1] + ' '
            continue
        keyword, _, rest = (buf + line).strip().partition(' ')
        out.append((keyword.upper(), rest.strip()))
        buf = ''
    if buf.strip():
        keyword, _, rest = buf.strip().partition(' ')
        out.append((keyword.upper(), rest.strip()))
    return out


def dockerfile_bases(text):
    """The python base image of every `FROM` in a Dockerfile, with the global `ARG` defaults
    (the registry prefix, a version) expanded, in file order. Stages that build on another stage
    or on a non-python image are skipped. ValueError when a variable has no default, which would
    otherwise be guessed, and when the file has no python base at all (a check that found nothing
    to check is not a pass)."""
    args, bases, seen_from = {}, [], False
    for keyword, rest in _instructions(text):
        if keyword == 'ARG' and not seen_from:
            m = _ARG_DEFAULT.match(rest)
            if m:
                args[m.group(1)] = m.group(2)
            continue
        if keyword != 'FROM':
            continue
        seen_from = True
        words = [w for w in rest.split() if not w.startswith('--')]
        if not words:
            continue

        def expand(m):
            name = m.group(1) or m.group(3)
            value = args.get(name)
            if value is None:
                value = m.group(2)
            if value is None:
                raise ValueError('FROM uses ${%s}, which has no default in the Dockerfile'
                                 % name)
            return value
        ref = _VARIABLE.sub(expand, words[0])
        if ref.split('@')[0].rsplit('/', 1)[-1].split(':')[0] == 'python':
            bases.append(ref)
    if not bases:
        raise ValueError('no python base image in the Dockerfile')
    return bases


def installer_url(version):
    return INSTALLER_URL.format(v=version)


def _eol_started(record, today):
    """True when the record's end_of_life ("2028-10" or "2024-10-07") has begun by `today`.
    A month with no day counts from its first day (the stricter reading)."""
    m = _EOL_DATE.match(str(record.get('end_of_life', '')))
    if not m:
        return False
    return today >= datetime.date(int(m.group(1)), int(m.group(2)), int(m.group(3) or 1))


def windows_verdict(pinned, windows_versions, record, today=None):
    """Pure verdict for a Windows bundle.

    pinned            'X.Y.Z' as the workflow pins it
    windows_versions  versions that have a Windows amd64 installer (other minors are ignored)
    record            this minor's release-cycle record, or None when the data has no such branch
    """
    today = today or datetime.date.today()
    major, minor, patch = parse_version(pinned)
    branch = '%d.%d' % (major, minor)
    if record is None:
        return Verdict(UNKNOWN_BRANCH,
                       'Python %s: branch %s is not in the python.org release-cycle data'
                       % (pinned, branch))
    status = record.get('status')
    if status == 'end-of-life' or _eol_started(record, today):
        return Verdict(EOL, 'Python %s: branch %s is past its end of life; move to a supported '
                            'minor' % (pinned, branch))
    if status != 'security' and status != 'bugfix':
        return Verdict(NOT_STABLE, 'Python %s: branch %s is %s, not a released branch to bundle'
                       % (pinned, branch, status))
    if status == 'security':
        return Verdict(NOT_BUGFIX,
                       'Python %s: branch %s is security-only, so python.org builds no more '
                       'Windows installers for it and the bundle cannot get later security '
                       'fixes; move to a minor that is in bugfix' % (pinned, branch))
    same = sorted((parse_version(v) for v in windows_versions
                   if _VERSION.match(v) and parse_version(v)[:2] == (major, minor)))
    if (major, minor, patch) not in same:
        return Verdict(NO_INSTALLER, 'Python %s has no Windows amd64 installer on python.org'
                       % pinned)
    newest = '%d.%d.%d' % same[-1]
    if same[-1] > (major, minor, patch):
        return Verdict(NEWER_PATCH, 'Python %s is not the newest %s with a Windows installer: '
                       '%s is out' % (pinned, branch, newest), newest)
    return Verdict(OK, 'Python %s is the newest %s with a Windows installer and the branch is '
                       'in bugfix' % (pinned, branch), newest)


def image_verdict(minor_tuple, record, today=None):
    """Verdict for a base image's minor. Security-only is OK-with-warning: returned as NOT_BUGFIX
    and the caller decides it does not fail the release."""
    today = today or datetime.date.today()
    branch = '%d.%d' % minor_tuple
    if record is None:
        return Verdict(UNKNOWN_BRANCH,
                       'base image python:%s: branch is not in the python.org release-cycle '
                       'data' % branch)
    status = record.get('status')
    if status == 'end-of-life' or _eol_started(record, today):
        return Verdict(EOL, 'base image python:%s is past its end of life' % branch)
    if status == 'security':
        return Verdict(NOT_BUGFIX, 'base image python:%s is security-only (no bugfix releases '
                                   'any more); plan the move to a newer minor' % branch)
    if status == 'bugfix':
        return Verdict(OK, 'base image python:%s is in bugfix' % branch)
    return Verdict(NOT_STABLE, 'base image python:%s is %s, not a released branch'
                   % (branch, status))


# --------------------------------------------------------------------------------------------
# Network. Everything below takes its transport as an argument so the tests never touch it.

def _request(url, method):
    return urllib.request.Request(url, method=method, headers={'User-Agent': USER_AGENT})


def _retry(attempt_once, what, attempts, sleep):
    last = None
    for n in range(attempts):
        if n:
            sleep(BACKOFF * n)
        try:
            return attempt_once()
        except _Transient as exc:
            last = exc
    raise CheckError('%s: %s (after %d attempts)' % (what, last, attempts))


class _Transient(Exception):
    pass


def _open(url, method, opener, timeout):
    """-> (status, body). An HTTPError below 500 is an answer, not a failure; connection
    problems, timeouts, 429 and 5xx are _Transient."""
    try:
        with opener(_request(url, method), timeout=timeout) as response:
            return response.status, response.read() if method == 'GET' else b''
    except urllib.error.HTTPError as exc:
        if exc.code >= 500 or exc.code == 429:
            raise _Transient('HTTP %d' % exc.code)
        return exc.code, b''
    except (urllib.error.URLError, OSError) as exc:      # TimeoutError is an OSError
        raise _Transient(getattr(exc, 'reason', None) or exc)


def http_head(url, opener=urllib.request.urlopen, attempts=ATTEMPTS, sleep=time.sleep,
              timeout=TIMEOUT):
    """HEAD `url` -> status code. Retries transient failures; CheckError when they persist."""
    return _retry(lambda: _open(url, 'HEAD', opener, timeout)[0], 'HEAD ' + url, attempts, sleep)


def fetch_release_cycle(opener=urllib.request.urlopen, attempts=ATTEMPTS, sleep=time.sleep,
                        timeout=TIMEOUT):
    """The release-cycle JSON as a dict {'3.14': {...}, ...}; CheckError if it cannot be read."""
    status, body = _retry(lambda: _open(RELEASE_CYCLE_URL, 'GET', opener, timeout),
                          'GET ' + RELEASE_CYCLE_URL, attempts, sleep)
    if status != 200:
        raise CheckError('GET %s: HTTP %d' % (RELEASE_CYCLE_URL, status))
    try:
        data = json.loads(body)
    except ValueError as exc:
        raise CheckError('%s is not JSON: %s' % (RELEASE_CYCLE_URL, exc))
    if not isinstance(data, dict) or not data or not all(isinstance(v, dict) for v in data.values()):
        raise CheckError('%s has no release-cycle records' % RELEASE_CYCLE_URL)
    return data


def _has_installer(version, head):
    status = head(installer_url(version))
    if status == 200:
        return True
    if status == 404:
        return False
    raise CheckError('HEAD %s: unexpected HTTP %d' % (installer_url(version), status))


def windows_installer_versions(pinned, head):
    """Versions of the pinned minor with a Windows amd64 installer, from the pinned patch
    upwards, ending at the first 404. [] when the pinned version itself has none."""
    major, minor, patch = parse_version(pinned)
    found = []
    while True:
        version = '%d.%d.%d' % (major, minor, patch + len(found))
        if not _has_installer(version, head):
            return found
        found.append(version)


# --------------------------------------------------------------------------------------------
# Command line

def _emit(out, level, text):
    out.write('::%s::%s\n' % (level, text.replace('\r', ' ').replace('\n', ' ')))


def _report(out, mode, verdict, fails_release=True):
    """Print the verdict; return the exit code."""
    if verdict.ok:
        out.write('ok: %s\n' % verdict.message)
        return EXIT_OK
    if mode == 'release' and fails_release:
        _emit(out, 'error', '%s: %s' % (verdict.kind, verdict.message))
        return EXIT_FAILED
    _emit(out, 'warning', '%s: %s' % (verdict.kind, verdict.message))
    return EXIT_OK


def _could_not_check(out, mode, exc):
    text = 'could not check Python currency: %s' % exc
    _emit(out, 'error' if mode == 'release' else 'warning', text)
    return EXIT_COULD_NOT_CHECK if mode == 'release' else EXIT_OK


def _usage_error(out, text):
    _emit(out, 'error', text)
    return EXIT_COULD_NOT_CHECK


def _run_windows(args, fetch_cycle, head, today, out):
    try:
        major, minor, _ = parse_version(args.pinned)
    except ValueError as exc:
        return _usage_error(out, str(exc))
    try:
        records = fetch_cycle()
        versions = windows_installer_versions(args.pinned, head)
        verdict = windows_verdict(args.pinned, versions, records.get('%d.%d' % (major, minor)),
                                  today=today)
    except CheckError as exc:
        return _could_not_check(out, args.mode, exc)
    code = _report(out, args.mode, verdict)
    # Information only: the next minor. Its failure never changes the verdict.
    nxt = '%d.%d.0' % (major, minor + 1)
    try:
        if _has_installer(nxt, head):
            out.write('info: %s already has a Windows installer; the next minor upgrade can '
                      'start\n' % nxt)
    except CheckError:
        pass
    return code


def _image_targets(args):
    """[(label, image reference)]: the one --base, or every python FROM of each --dockerfile.
    ValueError for anything unreadable, before any network is touched."""
    if args.base is not None:
        return [(None, args.base)]
    targets = []
    for path in args.dockerfile:
        try:
            with open(path, encoding='utf-8') as f:
                refs = dockerfile_bases(f.read())
        except OSError as exc:
            raise ValueError('cannot read %s: %s' % (path, exc.strerror or exc))
        except ValueError as exc:
            raise ValueError('%s: %s' % (path, exc))
        targets += [(path, ref) for ref in refs]
    return targets


def _run_image(args, fetch_cycle, today, out):
    try:
        targets = [(label, image_minor(ref)) for label, ref in _image_targets(args)]
    except ValueError as exc:
        return _usage_error(out, str(exc))
    try:
        records = fetch_cycle()
    except CheckError as exc:
        return _could_not_check(out, args.mode, exc)
    code = EXIT_OK
    for label, minor_tuple in targets:
        verdict = image_verdict(minor_tuple, records.get('%d.%d' % minor_tuple), today=today)
        if label:
            verdict = Verdict(verdict.kind, '%s: %s' % (label, verdict.message), verdict.newest)
        # Security-only does not stop a release: warn, whatever the mode.
        code = max(code, _report(out, args.mode, verdict,
                                 fails_release=verdict.kind != NOT_BUGFIX))
    return code


def build_parser():
    parser = argparse.ArgumentParser(
        prog='python_currency.py',
        description='Fail a release whose Python is not current (issue #38).')
    sub = parser.add_subparsers(dest='command', required=True)
    for name, help_ in (('windows', 'the Python bundled in the Windows MSI'),
                        ('image', 'the Python minor of a container base image')):
        p = sub.add_parser(name, help=help_)
        p.add_argument('--mode', choices=('release', 'warn'), default='release',
                       help='release (default): fail on a bad verdict; warn: annotate only')
        if name == 'windows':
            p.add_argument('--pinned', required=True, metavar='X.Y.Z',
                           help="the workflow's PYTHON_VERSION")
        else:
            what = p.add_mutually_exclusive_group(required=True)
            what.add_argument('--base', metavar='IMAGE',
                              help='e.g. python:3.14-slim (a digest pin is fine)')
            what.add_argument('--dockerfile', metavar='PATH', action='append',
                              help='check every python FROM of this Dockerfile, its ARG '
                                   'defaults expanded (repeatable)')
    return parser


def main(argv=None, *, fetch_cycle=fetch_release_cycle, head=http_head, today=None, out=None):
    out = out or sys.stdout
    today = today or datetime.date.today()
    args = build_parser().parse_args(argv)
    if args.command == 'windows':
        return _run_windows(args, fetch_cycle, head, today, out)
    return _run_image(args, fetch_cycle, today, out)


if __name__ == '__main__':
    sys.exit(main())
