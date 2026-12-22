# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#16 (Task A1): WhisperNib depends on the published fomantic-qt wheel, and the frozen Windows
build carries it whole.

fomantic-qt reads fonts, icons and flag images from files next to its modules, so a freezer that
collects only the .py files breaks it at the first widget. These tests pin the three links of
that chain that can be checked off Windows: the dependency is pinned exactly with hashes (the MSI
installs with `pip --require-hashes`), the installed package has the data files its code reads,
and the PyInstaller spec collects them (and bundle_prune does not drop them again). The frozen
app's own selftest proves the same inside the MSI (CI: ci.py check_selftest_report).

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_fomantic_dependency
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
from pathlib import Path

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'packaging', 'windows'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import bundle_prune  # noqa: E402

PYPROJECT = os.path.join(REPO, 'pyproject.toml')
LOCK = os.path.join(REPO, 'poetry.lock')
EXPORT = os.path.join(REPO, 'packaging', 'windows', 'requirements.txt')
SPEC = os.path.join(REPO, 'packaging', 'windows', 'whisperwriter.spec')


def read(path):
    with open(path, encoding='utf-8') as f:
        return f.read()


def pinned_version():
    """The version `pyproject.toml` pins fomantic-qt to, or None when it is not pinned exactly."""
    for line in tomllib.loads(read(PYPROJECT))['project']['dependencies']:
        m = re.fullmatch(r'fomantic-qt==(\d+(?:\.\d+)*)', line.strip())
        if m:
            return m.group(1)
    return None


def package_dir():
    import fomantic_qt
    return Path(fomantic_qt.__file__).resolve().parent


class Pin(unittest.TestCase):
    def test_pyproject_pins_one_exact_release(self):
        self.assertIsNotNone(pinned_version(), 'pyproject.toml needs "fomantic-qt==<version>"')

    def test_the_lock_holds_it_in_the_main_group(self):
        version = pinned_version()
        packages = [p for p in tomllib.loads(read(LOCK))['package'] if p['name'] == 'fomantic-qt']
        self.assertEqual([p['version'] for p in packages], [version])
        self.assertIn('main', packages[0]['groups'])
        self.assertTrue(packages[0]['files'], 'the lock records no file hashes for it')

    def test_the_msi_requirements_carry_it_with_a_hash(self):
        version = pinned_version()
        text = read(EXPORT)
        # control: the parse below must see other packages' blocks as well
        self.assertRegex(text, r'(?m)^pyside6-essentials==6\.12\.1 ')
        block = re.search(rf'(?ms)^fomantic-qt=={re.escape(version or "?")}\b.*?(?=^\S|\Z)', text)
        self.assertIsNotNone(block, f'fomantic-qt=={version} is not in packaging/windows/requirements.txt')
        self.assertRegex(block.group(0), r'--hash=sha256:[0-9a-f]{64}')


class InstalledPackage(unittest.TestCase):
    def test_the_installed_version_is_the_pinned_one(self):
        import importlib.metadata
        self.assertEqual(importlib.metadata.version('fomantic-qt'), pinned_version())

    def test_fonts_load_from_the_installed_package(self):
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication(sys.argv)     # noqa: F841
        import fomantic_qt
        from fomantic_qt import fonts
        # the Qt family name the bundled Lato (TrueType, renamed, 0.3.1) registers
        self.assertEqual(fomantic_qt.load_fonts(), 'FQT Latin')
        self.assertTrue(Path(fonts.FONT_DIR).is_relative_to(package_dir()))
        self.assertTrue((Path(fonts.FONT_DIR) / 'FQTLatin-Regular.ttf').is_file())

    def test_the_data_files_its_code_reads_are_inside_the_package(self):
        root = package_dir()
        for rel in ('assets/fonts/lato/FQTLatin-Regular.ttf',
                    'assets/fonts/lato/FQTLatin-Bold.ttf',
                    'assets/fonts/fomantic/Checkbox.woff',
                    'assets/images/fomantic/divider-horizontal.png'):
            self.assertTrue((root / rel).is_file(), rel)
        self.assertTrue(list((root / 'icons' / 'phosphor').rglob('*.svg')),
                        'no Phosphor icons in the package')
        self.assertTrue(list((root / 'noto').rglob('*.png')), 'no flag images in the package')


class FrozenBuild(unittest.TestCase):
    def setUp(self):
        self.spec = read(SPEC)

    def test_the_spec_collects_the_package_data(self):
        self.assertIn("collect_data_files('fomantic_qt'", self.spec)

    def test_the_spec_imports_every_module_of_the_package(self):
        # nothing imports fomantic_qt statically until a family adopts it, and every family
        # imports its own submodule; the whole package is listed so a freezer never misses one
        self.assertIn("collect_submodules('fomantic_qt')", self.spec)

    def test_the_spec_imports_what_it_calls(self):
        statement = re.search(r'from PyInstaller\.utils\.hooks import (\(.*?\)|[^\n]*)', self.spec, re.S)
        self.assertIsNotNone(statement)
        self.assertIn('collect_data_files', statement.group(1))
        self.assertIn('collect_submodules', statement.group(1))

    def test_the_bundle_filter_keeps_every_data_file_of_the_package(self):
        root = package_dir()
        data = [p for p in root.rglob('*') if p.is_file() and p.suffix not in ('.py', '.pyc')
                and '__pycache__' not in p.parts]
        self.assertGreater(len(data), 40)                           # control: it found them
        dropped = [str(p.relative_to(root.parent)) for p in data
                   if not bundle_prune.keep(str(p.relative_to(root.parent)))]
        self.assertEqual(dropped, [])
        self.assertFalse(bundle_prune.keep('opencc/clib/bin/opencc.exe'))   # control: keep() filters


if __name__ == '__main__':
    unittest.main()
