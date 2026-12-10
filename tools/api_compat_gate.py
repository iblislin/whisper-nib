#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The API compatibility gate (issue #22, server plan Task 21): fail a release that breaks
docs/api/openapi.yaml for existing apps unless its version number says so.

    python tools/api_compat_gate.py --release-version 0.3.1
    python tools/api_compat_gate.py --base-ref origin/master --head-spec docs/api/openapi.yaml

What it does (rules: docs/api/compatibility.md):

1. Finds the previous release: the highest `vX.Y.Z` or `win-vX.Y.Z` tag strictly below
   `--release-version` among the tags reachable from `--base-ref` (default HEAD). Pre-release
   tags (`-rc.N`) never count. `--release-version` defaults to `info.version` of the head spec.
2. Extracts that tag's `docs/api/openapi.yaml` with `git show` and runs
   `oasdiff breaking <old> <head-spec> --fail-on ERR` (oasdiff exit 1 = breaking changes).
3. Decides with `decide()`:
   - no breaking change                                   -> pass
   - breaking change in a patch release                   -> FAIL
   - breaking change in a minor bump while 0.x, or in a
     major bump (the rule from 1.0 on)                    -> pass, the list is printed
   - no previous release tag, or no spec at that tag
     (the first release that has a spec)                  -> pass, prints `no base spec at <tag>`

Exit code: 0 = pass, 1 = breaking change the version bump does not allow, 2 = the gate could
not run (bad arguments, missing head spec, oasdiff missing or failing). A broken gate never
passes silently.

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


def previous_tag(tags, release_version):
    """The highest release tag strictly below `release_version`, or None.

    `vX.Y.Z` (from 0.3.0) and `win-vX.Y.Z` (the old name, and CI's mirror of every v release until
    0.4.0, #32) both count; with both tags of one version the v tag is returned, whatever the
    order of `tags`. Any tag with a pre-release suffix (`-rc.N`) is skipped, and a suffix on
    `release_version` itself is ignored (an rc is compared as its final version).
    """
    limit = parse_version(release_version)[:3]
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
        if prerelease or key >= limit:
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


def run_gate(repo, base_ref, head_spec, release_version, runner, spec_path=SPEC_PATH,
             fail_on='ERR'):
    """The decision flow. Prints a report on stdout and returns the exit code."""
    listed = _git(repo, 'tag', '--list', *[p + '*' for p in TAG_PREFIXES], '--merged', base_ref)
    if listed.returncode != 0:
        raise GateError('git could not list tags from %s: %s' % (base_ref, listed.stderr.strip()))
    tag = previous_tag(listed.stdout.split(), release_version)
    if tag is None:
        print('no previous release tag below %s; nothing to compare' % release_version)
        return 0
    shown = _git(repo, 'show', '%s:%s' % (tag, spec_path))
    if shown.returncode != 0:
        print('no base spec at %s (%s did not exist yet); nothing to compare' % (tag, spec_path))
        return 0
    prev_version = tag_version(tag)
    with tempfile.TemporaryDirectory() as tmp:
        base_path = os.path.join(tmp, 'base-openapi.yaml')
        with open(base_path, 'w', encoding='utf-8') as f:
            f.write(shown.stdout)
        code, output = runner(base_path, head_spec, fail_on)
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


def main(argv=None, runner=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--base-ref', default='HEAD',
                    help='only tags reachable from this ref count as releases (default HEAD)')
    ap.add_argument('--head-spec', default=os.path.join(REPO, SPEC_PATH),
                    help='the spec to check (default: docs/api/openapi.yaml of this repository)')
    ap.add_argument('--release-version', default=None,
                    help='X.Y.Z being released (default: info.version of --head-spec)')
    ap.add_argument('--repo', default=REPO, help=argparse.SUPPRESS)
    ap.add_argument('--oasdiff', default=None, help='path to the oasdiff binary')
    args = ap.parse_args(argv)
    try:
        if not os.path.isfile(args.head_spec):
            raise GateError('head spec not found: %s' % args.head_spec)
        release = args.release_version or spec_version(args.head_spec)
        try:
            parse_version(release)
        except ValueError:
            raise GateError('release version is not X.Y.Z: %r' % release)
        if runner is None:
            runner = make_runner(args.oasdiff or os.environ.get('OASDIFF')
                                 or shutil.which('oasdiff') or 'oasdiff')
        return run_gate(args.repo, args.base_ref, args.head_spec, release, runner)
    except GateError as exc:
        print('api_compat_gate: %s' % exc, file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
