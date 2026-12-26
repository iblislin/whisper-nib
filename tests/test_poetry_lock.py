# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#17: poetry.lock is the one lock; packaging/windows/requirements.txt, which the MSI workflow
installs with pip --require-hashes --no-deps, is generated from it:

    poetry export --only main,windows,build -o packaging/windows/requirements.txt

(poetry-plugin-export; hashes are written by default). These tests fail when the exported file
no longer matches the lock, so a change to pyproject.toml / poetry.lock without a fresh export
cannot reach the MSI build. They read both files directly: no Poetry is needed to run them.

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.test_poetry_lock
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import re
import sys
import tomllib
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))
sys.dont_write_bytecode = True

import notices  # noqa: E402

LOCK = os.path.join(REPO, 'poetry.lock')
EXPORT = os.path.join(REPO, 'packaging', 'windows', 'requirements.txt')
EXPORT_GROUPS = {'main', 'windows', 'build'}
REGENERATE = 'poetry export --only main,windows,build -o packaging/windows/requirements.txt'
_LINE = re.compile(r'^([A-Za-z0-9][A-Za-z0-9._-]*)==([^\s;\\]+)\s*(?:;([^\\]*))?')


def lock_entries(text, groups=EXPORT_GROUPS):
    """{(name, version): (marker or '', {sha256})} of the poetry.lock packages in `groups`."""
    out = {}
    for pkg in tomllib.loads(text).get('package', []):
        wanted = set(pkg.get('groups', ['main'])) & groups
        if not wanted:
            continue
        markers = pkg.get('markers', '')
        if isinstance(markers, dict):       # per group; any wanted group's marker may hold
            parts = [markers.get(g, '') for g in sorted(wanted)]
            markers = '' if '' in parts else ' or '.join(f'({m})' for m in parts)
        hashes = {f['hash'].removeprefix('sha256:') for f in pkg.get('files', [])}
        out[(notices.normalise(pkg['name']), pkg['version'])] = (markers, hashes)
    return out


def export_entries(text):
    """{(name, version): (marker or '', {sha256})} of a `poetry export` requirements file."""
    out = {}
    for block in re.split(r'\n(?=[A-Za-z])', text):
        m = _LINE.match(block)
        if m:
            out[(notices.normalise(m.group(1)), m.group(2))] = (
                (m.group(3) or '').strip(), set(re.findall(r'sha256:([0-9a-f]{64})', block)))
    return out


def on_target(entries, marker_ok=notices.applies_to_target):
    return {key: hashes for key, (marker, hashes) in entries.items() if marker_ok(marker)}


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


class ExportMatchesLock(unittest.TestCase):
    def setUp(self):
        self.lock = lock_entries(read(LOCK))
        self.export = export_entries(read(EXPORT))

    def test_both_sides_were_read(self):
        # control: an empty parse on either side would make every comparison below pass
        self.assertGreater(len(self.lock), 40)
        self.assertGreater(len(self.export), 40)
        self.assertIn(('pyside6-essentials', '6.12.1'), self.lock)
        self.assertIn(('pyside6-essentials', '6.12.1'), self.export)

    def test_the_same_packages_and_versions(self):
        self.assertEqual(sorted(set(self.export) - set(self.lock)), [],
                         f'in requirements.txt but not in poetry.lock; run: {REGENERATE}')
        self.assertEqual(sorted(set(self.lock) - set(self.export)), [],
                         f'in poetry.lock but not in requirements.txt; run: {REGENERATE}')

    def test_the_same_hashes_for_what_the_msi_installs(self):
        lock, export = on_target(self.lock), on_target(self.export)
        self.assertIn(('truststore', '0.10.5'), export)       # control: a windows-group package
        self.assertIn(('pyinstaller', '6.22.3'), export)      # control: the build group
        stale = sorted(k for k in lock if lock[k] != export.get(k))
        self.assertEqual(stale, [], f'hashes differ from poetry.lock; run: {REGENERATE}')

    def test_no_cuda_and_no_linux_only_package_reaches_the_msi(self):
        names = {name for name, _v in on_target(self.export)}
        self.assertIn('pydantic', names)                       # control
        for name in ('faster-whisper', 'ctranslate2', 'nvidia-cublas-cu12', 'nvidia-cudnn-cu12',
                     'nvidia-ml-py', 'evdev', 'python-xlib'):
            self.assertNotIn(name, names)

    def test_faster_whisper_is_for_a_developers_scripts_only(self):       # #272
        groups = {p['name']: set(p['groups']) for p in tomllib.loads(read(LOCK))['package']}
        for name in ('faster-whisper', 'ctranslate2', 'av', 'nvidia-cublas-cu12', 'nvidia-cudnn-cu12',
                     'nvidia-cuda-nvrtc-cu12'):
            self.assertEqual(groups[name], {'tools'}, name)
        with open(os.path.join(REPO, 'pyproject.toml'), 'rb') as f:
            self.assertIs(tomllib.load(f)['tool']['poetry']['group']['tools']['optional'], True)

    def test_one_pydantic_on_the_target(self):
        versions = [v for name, v in on_target(self.export) if name == 'pydantic']
        self.assertEqual(versions, ['2.14.4'])


class ExportParsing(unittest.TestCase):
    """The comparison itself must be able to fail."""

    LOCK_TEXT = '''
[[package]]
name = "six"
version = "1.17.0"
groups = ["main"]
files = [{file = "six.whl", hash = "sha256:''' + 'a' * 64 + '''"}]

[[package]]
name = "evdev"
version = "1.9.3"
groups = ["linux"]
files = [{file = "evdev.tar.gz", hash = "sha256:''' + 'b' * 64 + '''"}]
'''

    def test_a_stale_version_is_seen(self):
        lock = lock_entries(self.LOCK_TEXT)
        export = export_entries('six==1.16.0 ; python_version == "3.14" \\\n    --hash=sha256:' + 'a' * 64 + '\n')
        self.assertEqual(list(lock), [('six', '1.17.0')])     # evdev: not an exported group
        self.assertNotEqual(set(lock), set(export))

    def test_a_stale_hash_is_seen(self):
        lock = on_target(lock_entries(self.LOCK_TEXT))
        export = on_target(export_entries(
            'six==1.17.0 ; python_version == "3.14" \\\n    --hash=sha256:' + 'c' * 64 + '\n'))
        self.assertEqual(set(lock), set(export))
        self.assertNotEqual(lock, export)

    def test_per_group_markers(self):
        text = ('[[package]]\nname = "colorama"\nversion = "0.4.6"\ngroups = ["main", "linux"]\n'
                'markers = {main = "platform_system == \\"Windows\\"", linux = "sys_platform == \\"linux\\""}\n')
        self.assertEqual(lock_entries(text), {('colorama', '0.4.6'): ('(platform_system == "Windows")', set())})


if __name__ == '__main__':
    unittest.main()
