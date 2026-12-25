#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The API compatibility gate (issue #22, server plan Task 21): fail a release that breaks
docs/api/openapi.yaml for existing apps unless its version number says so.

    python tools/api_compat_gate.py                             # a branch: against the last release
    python tools/api_compat_gate.py --release-version 0.3.1     # a release tag
    python tools/api_compat_gate.py --control                   # does it catch a breaking change?

What it does (rules: docs/api/compatibility.md):

1. Finds the release to compare with among the tags reachable from `--base-ref` (default HEAD):
   the highest `vX.Y.Z` or `win-vX.Y.Z`, with `--release-version` the highest strictly below it.
   Pre-release tags (`-rc.N`) never count. The version that decides in step 3 is the released one,
   on a branch `info.version` of the head spec: the version of the NEXT release (#394). A spec whose
   version is older than the last release, or another one than the release, is an error.
2. Extracts that tag's `docs/api/openapi.yaml` with `git show` and runs
   `oasdiff breaking <old> <head-spec> --fail-on ERR` (oasdiff exit 1 = breaking changes).
3. Decides with `decide()`:
   - no breaking change                                   -> pass
   - breaking change in a patch release                   -> FAIL
   - breaking change in a minor bump while 0.x, or in a
     major bump (the rule from 1.0 on)                    -> pass, the list is printed
   - no release tag (a checkout without tags), or no spec
     at that tag                                          -> exit 2; pass only with
                                                             `--allow-no-base`

Exit code: 0 = pass, 1 = breaking change the version bump does not allow, 2 = the gate could
not run (bad arguments, nothing to compare with, oasdiff missing or failing). A broken gate never
passes silently: until 0.4.1 "nothing to compare" was a pass, and on a branch it never compared.

`--control` takes the last release's own spec, takes a path away and wants the gate to refuse it;
it exits 2 when the gate does not. CI runs it beside every real run.

oasdiff is found with `--oasdiff PATH`, then `$OASDIFF`, then `PATH`. CI pins it (version and
the sha256 of the release tarball): docs/api/compatibility.md, section Enforcement.

Standard library only.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SPEC_PATH = 'docs/api/openapi.yaml'
NEUTRAL_PREFIX = 'v'
TAG_PREFIXES = ('win-v', NEUTRAL_PREFIX)    # #32: vX.Y.Z from 0.3.0, win-vX.Y.Z before (and as a mirror)

# A release of the project that this repository began as (2023): the highest number of all, and no release
# of ours.
FOREIGN_TAGS = ('v1.0.0',)

_VERSION = re.compile(r'^(\d+)\.(\d+)\.(\d+)(-.+)?$')
_LEVEL_NAMES = {1: 'INFO', 2: 'WARN', 3: 'ERR'}


class GateError(Exception):
    """The gate could not do its job (exit code 2)."""


def parse_version(text):
    """`X.Y.Z` or `X.Y.Z-suffix` -> (X, Y, Z, has_suffix). Raises ValueError otherwise."""
    m = _VERSION.match(text.strip())
    if not m:
        raise ValueError('not a version X.Y.Z: %r' % text)
    return int(m.group(1)), int(m.group(2)), int(m.group(3)), bool(m.group(4))


def decide(prev, new, breaking):
    """True = the release may go out, False = the gate fails it.

    A breaking change needs a minor bump while 0.x and a major bump from 1.0
    (docs/api/compatibility.md). Leaving 0.x for 1.0 is a major bump.
    """
    if not breaking:
        return True
    p, n = parse_version(prev)[:3], parse_version(new)[:3]
    if n[0] > p[0]:
        return True
    return n[0] == p[0] == 0 and n[1] > p[1]


def tag_version(tag):
    """The version text of a `vX.Y.Z...` or `win-vX.Y.Z...` tag, None for any other tag."""
    # the longer prefix first: 'win-v0.3.0' does not start with 'v', but keep the order explicit
    for prefix in TAG_PREFIXES:
        if tag.startswith(prefix):
            return tag[len(prefix):]
    return None


def previous_tag(tags, release_version=None):
    """The highest release tag strictly below `release_version` (None: the highest of all), or None.

    `vX.Y.Z` (from 0.3.0) and `win-vX.Y.Z` (the old name, and CI's mirror of every v release until
    0.4.0, #32) both count; with both tags of one version the v tag is returned, whatever the
    order of `tags`. Any tag with a pre-release suffix (`-rc.N`) is skipped, and a suffix on
    `release_version` itself is ignored (an rc is compared as its final version).
    """
    limit = None if release_version is None else parse_version(release_version)[:3]
    best, best_key = None, None
    for tag in tags:
        text = tag_version(tag)
        if text is None:
            continue
        try:
            major, minor, patch, prerelease = parse_version(text)
        except ValueError:
            continue
        key = (major, minor, patch)
        if prerelease or (limit is not None and key >= limit):
            continue
        if (best_key is None or key > best_key
                or (key == best_key and tag.startswith(NEUTRAL_PREFIX) and not best.startswith(NEUTRAL_PREFIX))):
            best, best_key = tag, key
    return best


def format_findings(oasdiff_output):
    """oasdiff's `-f json` list as one readable line per finding.

    Source file paths in the JSON are dropped on purpose. Output that is not a JSON list
    (an error message) is passed through line by line.
    """
    try:
        data = json.loads(oasdiff_output)
    except ValueError:
        return [line for line in oasdiff_output.strip().splitlines() if line.strip()]
    if not isinstance(data, list):
        return [oasdiff_output.strip()]
    lines = []
    for item in data:
        where = ' '.join(x for x in (item.get('operation'), item.get('path')) if x)
        level = _LEVEL_NAMES.get(item.get('level'), '?')
        lines.append('%s [%s] %s: %s' % (level, item.get('id', '?'), where or '-',
                                         item.get('text', '')))
    return lines


def spec_version(path):
    """`info.version` of a spec file, by a small scan of its `info:` block (no YAML library)."""
    in_info = False
    with open(path, encoding='utf-8') as f:
        for line in f:
            if re.match(r'^info:\s*$', line):
                in_info = True
            elif in_info and re.match(r'^\S', line):
                break
            elif in_info:
                m = re.match(r'^\s+version:\s*["\']?([^"\'\s#]+)', line)
                if m:
                    return m.group(1)
    raise GateError('no info.version in %s' % path)


def make_runner(binary):
    """A callable `(base_path, head_path, fail_on) -> (exit_code, stdout)` around oasdiff."""
    def run(base_path, head_path, fail_on):
        cmd = [binary, 'breaking', base_path, head_path, '--fail-on', fail_on, '-f', 'json']
        try:
            done = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        except FileNotFoundError:
            raise GateError('oasdiff binary not found: %s (set --oasdiff, $OASDIFF or PATH)'
                            % binary)
        except subprocess.TimeoutExpired:
            raise GateError('oasdiff did not finish within 300 s')
        return done.returncode, done.stdout or done.stderr
    return run


def _git(repo, *args):
    return subprocess.run(['git', '-C', repo, *args], capture_output=True, text=True)


def release_tags(repo, base_ref):
    listed = _git(repo, 'tag', '--list', *[p + '*' for p in TAG_PREFIXES], '--merged', base_ref)
    if listed.returncode != 0:
        raise GateError('git could not list tags from %s: %s' % (base_ref, listed.stderr.strip()))
    # one of our own with that name, some day, has a spec
    return [tag for tag in listed.stdout.split()
            if tag not in FOREIGN_TAGS or spec_at(repo, tag, SPEC_PATH) is not None]


def spec_at(repo, tag, spec_path):
    """The text of the spec at `tag`, or None when there is none."""
    shown = _git(repo, 'show', '%s:%s' % (tag, spec_path))
    return shown.stdout if shown.returncode == 0 else None


def _write(folder, name, text):
    path = os.path.join(folder, name)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)
    return path


def run_gate(repo, base_ref, head_spec, release_version, runner, spec_path=SPEC_PATH,
             fail_on='ERR', branch=False, allow_no_base=False):
    """The decision flow. Prints a report on stdout and returns the exit code. `branch`: nothing is
    being released; `release_version` is the version of the next release."""
    def nothing_to_compare(why):
        print('%s; nothing to compare' % why)
        if allow_no_base:
            return 0
        print('FAIL: a gate that compares nothing says nothing (a checkout without its tags? '
              '`git fetch --tags`). `--allow-no-base` is for a repository without a release.')
        return 2

    tag = previous_tag(release_tags(repo, base_ref), None if branch else release_version)
    if tag is None:
        return nothing_to_compare('no previous release tag' if branch
                                  else 'no previous release tag below %s' % release_version)
    prev_version = tag_version(tag)
    if branch and parse_version(release_version)[:3] < parse_version(prev_version)[:3]:
        raise GateError('info.version of the spec is %s, but %s is released: set it to the version of '
                        'the next release (and `version` of pyproject.toml)' % (release_version, tag))
    base = spec_at(repo, tag, spec_path)
    if base is None:
        return nothing_to_compare('no base spec at %s (%s did not exist yet)' % (tag, spec_path))
    with tempfile.TemporaryDirectory() as tmp:
        code, output = runner(_write(tmp, 'base-openapi.yaml', base), head_spec, fail_on)
    if code == 0:
        print('no breaking changes against %s' % tag)
        return 0
    if code != 1:
        print('oasdiff failed (exit %d):' % code)
        for line in format_findings(output)[:10]:    # a usage dump can be long
            print('  ' + line)
        return 2
    print('breaking changes against %s:' % tag)
    for line in format_findings(output):
        print('  ' + line)
    if decide(prev_version, release_version, True):
        print('allowed: %s -> %s is a bump that may carry breaking changes '
              '(minor while 0.x, major from 1.0)' % (prev_version, release_version))
        return 0
    print('FAIL: %s -> %s must not break the API (compatibility rules: '
          'docs/api/compatibility.md). Bump the minor version while 0.x (major from 1.0), '
          'or make the change compatible.' % (prev_version, release_version))
    return 1


CONTROL_PATH = '/v1/models'


def run_control(repo, base_ref, runner, spec_path=SPEC_PATH):
    """Show that the gate works here and now: the last release's spec passes against itself, and is
    refused in a patch release once CONTROL_PATH is gone. 0 when both hold, else 2."""
    tag = previous_tag(release_tags(repo, base_ref))
    spec = spec_at(repo, tag, spec_path) if tag else None
    if spec is None:
        raise GateError('the control needs a release with a spec')
    # the path with everything under it, up to the next line that is indented as little
    broken, cut = re.subn(r'^  %s:\n(?:(?: {3,}.*)?\n)*' % re.escape(CONTROL_PATH), '', spec, flags=re.M)
    if cut != 1:
        raise GateError('the control found no path %s in the spec of %s' % (CONTROL_PATH, tag))
    major, minor, patch = parse_version(tag_version(tag))[:3]
    release = '%d.%d.%d' % (major, minor, patch + 1)
    codes = []
    with tempfile.TemporaryDirectory() as tmp:
        for title, text in (('the same spec', spec), ('without %s' % CONTROL_PATH, broken)):
            print('control, %s:' % title)
            codes.append(run_gate(repo, base_ref, _write(tmp, 'head.yaml', text), release, runner,
                                  spec_path, branch=True))
    if codes == [0, 1]:
        print('control passed: the breaking change was caught')
        return 0
    print('CONTROL FAILED: exit codes %s, wanted [0, 1]. What this gate says means nothing.' % codes)
    return 2


def main(argv=None, runner=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--base-ref', default='HEAD',
                    help='only tags reachable from this ref count as releases (default HEAD)')
    ap.add_argument('--head-spec', default=os.path.join(REPO, SPEC_PATH),
                    help='the spec to check (default: docs/api/openapi.yaml of this repository)')
    ap.add_argument('--release-version', default=None,
                    help='X.Y.Z being released (default: a branch, whose next release is info.version '
                         'of --head-spec)')
    ap.add_argument('--allow-no-base', action='store_true',
                    help='pass when there is no release, or none with a spec, to compare with')
    ap.add_argument('--control', action='store_true',
                    help='only show that a breaking change of the last release\'s spec is caught')
    ap.add_argument('--repo', default=REPO, help=argparse.SUPPRESS)
    ap.add_argument('--oasdiff', default=None, help='path to the oasdiff binary')
    args = ap.parse_args(argv)
    try:
        if not os.path.isfile(args.head_spec):
            raise GateError('head spec not found: %s' % args.head_spec)
        described = spec_version(args.head_spec)
        release = args.release_version or described
        try:
            numbers, wanted = parse_version(described)[:3], parse_version(release)[:3]
        except ValueError:
            raise GateError('release version is not X.Y.Z: %r (info.version %r)' % (release, described))
        if numbers != wanted:
            raise GateError('%s is being released, but info.version of the spec is %s'
                            % (release, described))
        if runner is None:
            runner = make_runner(args.oasdiff or os.environ.get('OASDIFF')
                                 or shutil.which('oasdiff') or 'oasdiff')
        if args.control:
            return run_control(args.repo, args.base_ref, runner)
        return run_gate(args.repo, args.base_ref, args.head_spec, release, runner,
                        branch=args.release_version is None, allow_no_base=args.allow_no_base)
    except GateError as exc:
        print('api_compat_gate: %s' % exc, file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
