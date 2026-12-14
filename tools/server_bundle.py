#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The server Compose bundle (#107): which files `whisper-server-compose-<version>.tar.gz` carries,
and the checksum line of that archive.

    python3 tools/server_bundle.py list               # the bundle's files, relative to deploy/compose/
    python3 tools/server_bundle.py stage DEST         # copy them into DEST, keeping their folders
    python3 tools/server_bundle.py sums OUT FILE...   # `sha256  name` lines, as sha256sum writes them

Why: the bundle was `cp deploy/compose/*.yaml deploy/compose/README.md`. That missed `otel/`,
which compose.otel.yaml mounts, and it carried compose.cpu-ci.yaml, which builds from a checkout.
The list is now computed from the overlays' own references, so a new mount is bundled without
anyone remembering it, and a reference the bundle cannot carry stops the release.

The files:
  - every `deploy/compose/*.yaml` except CHECKOUT_ONLY (compose.cpu-ci.yaml);
  - README.md;
  - every existing path an overlay mounts or names, a directory with all of its files.
The rendered .env.example is not in the list: server.yml writes it with the release's version and
image prefix.

The references are read line by line, not with a YAML parser: the release job runs on a runner
with the standard library only (as tools/python_currency.py does). A reference is a relative path
(`./`, `../`) that is the value of `source`, `file`, `context` or `env_file`, the source of a
short-syntax volume (`- SRC:DST[:mode]`), or a list item. `${NAME:-default}` takes its default.
Each relative reference is one of:
  bundled   exists under deploy/compose/: it is in the archive;
  operator  not in the repository, under one of OPERATOR_DIRS: the operator makes it (README),
            so the archive does not carry it;
  outside   is the folder itself or leaves it (a checkout path such as `../..`);
  missing   none of the above (a typo, or a new mount nobody has decided on).
`outside` and `missing` are refused in a bundled overlay, so `list` and `stage` fail on them.
"""
import argparse
import hashlib
import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
COMPOSE_DIR = os.path.join(os.path.dirname(HERE), 'deploy', 'compose')

# Overlays that build from a checkout: they cannot run from the archive, so they are not in it.
CHECKOUT_ONLY = frozenset({'compose.cpu-ci.yaml'})
# Folders the operator creates next to the compose files (README, section 2 and section 5).
OPERATOR_DIRS = frozenset({'secrets', 'localai-models'})
EXTRA_FILES = ('README.md',)

_KEYED = re.compile(r'^\s*(?:-\s+)?(?:source|file|context|env_file)\s*:\s*(?P<value>\S.*?)\s*$')
_VOLUME = re.compile(r'^\s*-\s*(?P<value>(?:\$\{[^}]*\}|[^\s:$])+):/\S*\s*$')
_ITEM = re.compile(r'^\s*-\s*(?P<value>\.\.?/[^\s:]*)\s*$')
_INTERPOLATION = re.compile(r'\$\{[A-Za-z_][A-Za-z0-9_]*(?::?-(?P<default>[^}]*))?\}')
_TRAILING_COMMENT = re.compile(r'\s+#.*$')


class BundleError(ValueError):
    """A reference the bundle cannot carry, or a file it cannot read."""


def _expand(text):
    """`${NAME:-./x}` -> `./x`; a variable without a default -> the empty string."""
    return _INTERPOLATION.sub(lambda m: m.group('default') or '', text).strip()


def _relative(value):
    return value == os.curdir or value.startswith(('./', '../'))


def classify(value, compose_dir=COMPOSE_DIR):
    """(normalised path, kind) of one relative reference, `kind` as in the module docstring."""
    rel = os.path.normpath(value)
    if rel == os.curdir or rel == os.pardir or rel.startswith(os.pardir + os.sep):
        return rel, 'outside'
    if os.path.lexists(os.path.join(compose_dir, rel)):
        return rel, 'bundled'
    if rel.split(os.sep)[0] in OPERATOR_DIRS:
        return rel, 'operator'
    return rel, 'missing'


def references(path, compose_dir=COMPOSE_DIR):
    """Every relative path the overlay file at `path` names: [(line number, path, kind)]."""
    found = []
    with open(path, encoding='utf-8') as f:
        lines = f.read().splitlines()
    for number, line in enumerate(lines, 1):
        if line.lstrip().startswith('#'):
            continue
        line = _TRAILING_COMMENT.sub('', line.replace('"', '').replace("'", ''))
        match = _KEYED.match(line) or _VOLUME.match(line) or _ITEM.match(line)
        if match is None:
            continue
        value = _expand(match.group('value'))
        if not _relative(value):
            continue
        rel, kind = classify(value, compose_dir)
        found.append((number, rel.replace(os.sep, '/'), kind))
    return found


def overlays(compose_dir=COMPOSE_DIR):
    """The compose*.yaml files of the folder, sorted, checkout-only ones included."""
    return sorted(f for f in os.listdir(compose_dir) if f.endswith('.yaml'))


def _tree(compose_dir, rel):
    """The file `rel`, or every file below the folder `rel`, as posix paths relative to the folder."""
    full = os.path.join(compose_dir, *rel.split('/'))
    if os.path.isfile(full):
        return [rel]
    found = []
    for root, dirs, files in os.walk(full):
        dirs.sort()
        for name in sorted(files):
            found.append(os.path.relpath(os.path.join(root, name), compose_dir).replace(os.sep, '/'))
    return found


def bundle_files(compose_dir=COMPOSE_DIR):
    """The archive's files, sorted, as posix paths relative to the compose folder."""
    shipped = [f for f in overlays(compose_dir) if f not in CHECKOUT_ONLY]
    files = set(shipped) | set(EXTRA_FILES)
    for name in shipped:
        for number, rel, kind in references(os.path.join(compose_dir, name), compose_dir):
            if kind == 'bundled':
                files.update(_tree(compose_dir, rel))
            elif kind in ('outside', 'missing'):
                raise BundleError(f'{name}:{number}: the reference to {rel} is {kind}; the archive '
                                  f'cannot carry it (add the file under deploy/compose/, or add '
                                  f'the overlay to CHECKOUT_ONLY)')
    return sorted(files)


def stage(dest, compose_dir=COMPOSE_DIR):
    """Copy the bundle's files into `dest`, keeping their folders. Returns the files copied."""
    copied = bundle_files(compose_dir)
    for rel in copied:
        source = os.path.join(compose_dir, *rel.split('/'))
        target = os.path.join(dest, *rel.split('/'))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copy(source, target)
    return copied


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def sums_lines(paths):
    """`<sha256>  <basename>` per file, the format of sha256sum and of packaging/windows/ci.py sums."""
    return [f'{sha256_of(p)}  {os.path.basename(p)}' for p in paths]


def main(argv=None):
    parser = argparse.ArgumentParser(description='The server Compose bundle (#107).')
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('list', help="the bundle's files, relative to deploy/compose/")
    stage_parser = commands.add_parser('stage', help='copy the bundle into a folder')
    stage_parser.add_argument('dest')
    sums_parser = commands.add_parser('sums', help='write sha256sum-style lines for the files')
    sums_parser.add_argument('out')
    sums_parser.add_argument('files', nargs='+')
    args = parser.parse_args(argv)
    try:
        if args.command == 'list':
            print('\n'.join(bundle_files()))
        elif args.command == 'stage':
            stage(args.dest)
        else:
            lines = sums_lines(args.files)
            with open(args.out, 'w', encoding='utf-8', newline='\n') as f:
                f.write('\n'.join(lines) + '\n')
            print('\n'.join(lines))
    except (BundleError, OSError) as error:
        print(f'server_bundle: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
