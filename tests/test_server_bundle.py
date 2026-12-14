# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tests for tools/server_bundle.py (issue #107): the files of the server Compose archive are the
ones the overlays mount (the otel/ folder was missing), the checkout-only overlay is left out, and
the archive's checksum line is written in the sha256sum format.

The real deploy/compose/ is read as it is; the synthetic cases build a small project in a
temporary folder, one form of reference each.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_server_bundle -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import hashlib
import importlib.util
import io
import os
import shutil
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOL = os.path.join(REPO, 'tools', 'server_bundle.py')
README = os.path.join(REPO, 'deploy', 'compose', 'README.md')

_spec = importlib.util.spec_from_file_location('server_bundle', TOOL)
sb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sb)


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def write(path, text=''):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)


def kinds(refs):
    return [(path, kind) for _, path, kind in refs]


class RealProjectTests(unittest.TestCase):
    """deploy/compose/ as it is in the repository."""

    def setUp(self):
        self.compose = sb.COMPOSE_DIR
        self.bundle = sb.bundle_files(self.compose)
        self.readme = read(README)

    def test_control_the_otel_mount_is_found(self):
        # the scan must see the mount the bug was about, or the checks below prove nothing
        refs = sb.references(os.path.join(self.compose, 'compose.otel.yaml'), self.compose)
        self.assertIn(('otel/collector.yaml', 'bundled'), kinds(refs))

    def test_the_otel_folder_is_in_the_bundle(self):
        self.assertIn('otel/collector.yaml', self.bundle)

    def test_the_checkout_only_overlay_is_left_out_and_the_others_are_in(self):
        self.assertNotIn('compose.cpu-ci.yaml', self.bundle)
        for name in sb.overlays(self.compose):
            if name not in sb.CHECKOUT_ONLY:
                self.assertIn(name, self.bundle)
        self.assertIn('README.md', self.bundle)

    def test_control_the_checkout_only_overlay_really_needs_a_checkout(self):
        # its build contexts leave the folder: that is why it cannot be in the archive
        refs = sb.references(os.path.join(self.compose, 'compose.cpu-ci.yaml'), self.compose)
        self.assertIn(('../..', 'outside'), kinds(refs))

    def test_every_mount_of_every_bundled_overlay_is_in_the_bundle(self):
        for name in sb.overlays(self.compose):
            if name in sb.CHECKOUT_ONLY:
                continue
            for number, path, kind in sb.references(os.path.join(self.compose, name), self.compose):
                if kind == 'bundled':
                    for file in sb._tree(self.compose, path):
                        self.assertIn(file, self.bundle, f'{name}:{number} mounts {path}')
                elif kind == 'operator':
                    top = path.split('/')[0]
                    self.assertIn(top, self.readme, f'{name}:{number} needs {top} from the operator')
                else:
                    self.fail(f'{name}:{number}: {path} is {kind}')

    def test_every_overlay_is_read_and_each_reference_has_a_known_kind(self):
        seen = 0
        for name in sb.overlays(self.compose):
            for number, path, kind in sb.references(os.path.join(self.compose, name), self.compose):
                seen += 1
                self.assertIn(kind, ('bundled', 'operator', 'outside'), f'{name}:{number} {path}')
                if kind == 'outside':
                    self.assertIn(name, sb.CHECKOUT_ONLY, f'{name}:{number} leaves the folder')
        self.assertGreater(seen, 0)

    def test_the_bundle_is_sorted_unique_and_every_file_exists(self):
        self.assertEqual(self.bundle, sorted(set(self.bundle)))
        for rel in self.bundle:
            self.assertTrue(os.path.isfile(os.path.join(self.compose, *rel.split('/'))), rel)

    def test_the_readme_says_what_the_archive_leaves_out_and_carries(self):
        lines = [line for line in self.readme.splitlines() if line.startswith('The release archive')]
        self.assertEqual(len(lines), 1, 'the README has one paragraph about the archive')
        self.assertIn('compose.cpu-ci.yaml', lines[0])
        self.assertIn('otel/', lines[0])
        self.assertIn('SHA256SUMS-server.txt', lines[0])


class SyntheticProjectTests(unittest.TestCase):
    """A small project in a temporary folder: one form of reference per line."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='server-bundle-')
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.dir = os.path.join(self.tmp, 'compose')
        os.makedirs(self.dir)
        write(os.path.join(self.dir, 'README.md'), 'Read me.\n')
        write(os.path.join(self.dir, 'gateway.env'), 'A=1\n')
        write(os.path.join(self.dir, 'quoted.txt'), 'q\n')
        write(os.path.join(self.dir, 'tree', 'top.txt'), 't\n')
        write(os.path.join(self.dir, 'tree', 'sub', 'leaf.yaml'), 'l: 1\n')
        write(os.path.join(self.dir, 'compose.yaml'), '\n'.join([
            'services:',
            '  gateway:',
            '    env_file:',
            '      - ./gateway.env',
            '    volumes:',
            '      - ${DATA_DIR:-./secrets/data}:/data',
            '      - /var/run/docker.sock:/var/run/docker.sock:ro',
            '      - named-volume:/var/lib/x',
            '      - ./tree:/tree:ro   # a trailing comment',
            '      - "./quoted.txt:/q:ro"',
            '    ports:',
            '      - "127.0.0.1:18180:8000"',
            '#      - ./commented-out.txt:/c',
            'secrets:',
            '  backend_key:',
            '    file: ${BACKEND_KEY_FILE:-./secrets/backend-key}',
            '',
        ]))
        write(os.path.join(self.dir, 'compose.long.yaml'), '\n'.join([
            'services:',
            '  backend:',
            '    volumes:',
            '      - type: bind',
            '        source: ./tree',
            '        target: /tree',
            '      - type: volume',
            '        source: named_data',
            '        target: /data',
            '',
        ]))
        write(os.path.join(self.dir, 'compose.cpu-ci.yaml'), 'services:\n  g:\n    build:\n'
                                                             '      context: ../..\n')

    def refs(self, name):
        return sb.references(os.path.join(self.dir, name), self.dir)

    def test_each_form_of_reference_is_found_with_its_kind(self):
        self.assertEqual(kinds(self.refs('compose.yaml')), [
            ('gateway.env', 'bundled'),
            ('secrets/data', 'operator'),
            ('tree', 'bundled'),
            ('quoted.txt', 'bundled'),
            ('secrets/backend-key', 'operator'),
        ])

    def test_the_long_bind_syntax_is_found(self):
        self.assertEqual(kinds(self.refs('compose.long.yaml')), [('tree', 'bundled')])

    def test_a_directory_mount_bundles_every_file_below_it(self):
        bundle = sb.bundle_files(self.dir)
        self.assertIn('tree/top.txt', bundle)
        self.assertIn('tree/sub/leaf.yaml', bundle)
        self.assertIn('quoted.txt', bundle)
        self.assertIn('gateway.env', bundle)

    def test_the_bundle_leaves_out_operator_paths_and_the_checkout_only_overlay(self):
        bundle = sb.bundle_files(self.dir)
        self.assertEqual(bundle, sorted(bundle))
        self.assertFalse(any(f.startswith('secrets') for f in bundle), bundle)
        self.assertNotIn('compose.cpu-ci.yaml', bundle)
        self.assertEqual(sb.references(os.path.join(self.dir, 'compose.cpu-ci.yaml'), self.dir),
                         [(4, '../..', 'outside')])

    def test_a_mount_that_is_missing_stops_the_bundle_and_names_the_line(self):
        write(os.path.join(self.dir, 'compose.typo.yaml'), 'services:\n  g:\n    volumes:\n'
                                                           '      - ./tre:/tre\n')
        with self.assertRaises(sb.BundleError) as cm:
            sb.bundle_files(self.dir)
        self.assertIn('compose.typo.yaml:4', str(cm.exception))
        self.assertIn('missing', str(cm.exception))

    def test_a_reference_outside_the_folder_stops_the_bundle(self):
        write(os.path.join(self.dir, 'compose.build.yaml'), 'services:\n  g:\n    build:\n'
                                                            '      context: ../src\n')
        with self.assertRaises(sb.BundleError) as cm:
            sb.bundle_files(self.dir)
        self.assertIn('outside', str(cm.exception))

    def test_stage_copies_the_bundle_keeping_its_folders(self):
        dest = os.path.join(self.tmp, 'stage')
        copied = sb.stage(dest, self.dir)
        self.assertEqual(copied, sb.bundle_files(self.dir))
        for rel in copied:
            with open(os.path.join(self.dir, *rel.split('/')), 'rb') as a, \
                    open(os.path.join(dest, *rel.split('/')), 'rb') as b:
                self.assertEqual(a.read(), b.read(), rel)
        self.assertFalse(os.path.exists(os.path.join(dest, 'compose.cpu-ci.yaml')))


class ChecksumTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='server-bundle-sums-')
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_the_digest_is_sha256_of_the_bytes(self):
        path = os.path.join(self.tmp, 'abc.bin')
        write(path, 'abc')
        self.assertEqual(sb.sha256_of(path),
                         'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad')

    def test_a_line_is_digest_two_spaces_and_the_basename(self):
        nested = os.path.join(self.tmp, 'release')
        path = os.path.join(nested, 'whisper-server-compose-0.3.0.tar.gz')
        write(path, 'payload')
        expected = hashlib.sha256(b'payload').hexdigest()
        self.assertEqual(sb.sums_lines([path]),
                         [f'{expected}  whisper-server-compose-0.3.0.tar.gz'])

    def test_the_sums_file_ends_with_a_newline_and_lists_the_files_in_order(self):
        a = os.path.join(self.tmp, 'a.tar.gz')
        b = os.path.join(self.tmp, 'b.tar.gz')
        write(a, '1')
        write(b, '2')
        out = os.path.join(self.tmp, 'SHA256SUMS-server.txt')
        with contextlib.redirect_stdout(io.StringIO()):
            rc = sb.main(['sums', out, a, b])
        self.assertEqual(rc, 0)
        text = read(out)
        self.assertTrue(text.endswith('\n'))
        self.assertEqual([line.split('  ')[1] for line in text.splitlines()], ['a.tar.gz', 'b.tar.gz'])
        for line in text.splitlines():
            digest, name = line.split('  ')
            self.assertRegex(digest, r'^[0-9a-f]{64}$')


if __name__ == '__main__':
    unittest.main()
