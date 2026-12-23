# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The program's own .desktop file (#49 step 8, whisperwriter/desktop_entry.py): written once, only by
install(); somebody else's is left alone; ours follows a program that was moved.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import shutil
import subprocess
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import desktop_entry  # noqa: E402


class DesktopEntry(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = folder.name
        self.system = os.path.join(self.home, 'system')
        self.environ = {'HOME': self.home, 'XDG_DATA_DIRS': self.system}
        self.path = os.path.join(
            self.home, '.local/share/applications/io.github.iblislin.whispernib.desktop')

    def install(self, program='/apps/W.AppImage'):
        return desktop_entry.install(self.environ, program)

    def read(self):
        with open(self.path, encoding='utf-8') as file:
            return file.read()

    def test_written_once(self):
        self.assertTrue(self.install())
        self.assertIn('Exec="/apps/W.AppImage"\n', self.read())
        self.assertFalse(self.install(), 'nothing new for the desktop to learn')

    def test_the_icon_is_a_copy_that_outlives_the_appimage(self):
        self.install()
        icon = next(line for line in self.read().splitlines() if line.startswith('Icon='))[5:]
        self.assertTrue(os.path.isfile(icon))
        self.assertFalse(icon.startswith(REPO), icon)

    def test_ours_follows_a_program_that_moved(self):
        self.install()
        desktop_entry.refresh(self.environ, '/new place/W.AppImage')
        self.assertIn('Exec="/new place/W.AppImage"\n', self.read())

    def test_refresh_writes_no_file_of_its_own(self):
        desktop_entry.refresh(self.environ, '/apps/W.AppImage')
        self.assertFalse(os.path.exists(self.path))

    def test_somebody_elses_file_is_used_and_not_changed(self):
        theirs = '[Desktop Entry]\nType=Application\nName=Mine\nExec=/mine\n'
        for path in (self.path,
                     os.path.join(self.system, 'applications', os.path.basename(self.path))):
            with self.subTest(path=path):
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, 'w', encoding='utf-8') as file:
                    file.write(theirs)
                self.assertFalse(self.install())
                desktop_entry.refresh(self.environ, '/apps/W.AppImage')
                with open(path, encoding='utf-8') as file:
                    self.assertEqual(file.read(), theirs)
                os.remove(path)
        self.assertFalse(os.path.exists(self.path))

    def test_the_file_of_a_development_build_goes_only_when_it_is_ours(self):
        old = os.path.join(os.path.dirname(self.path), 'whispernib.desktop')
        os.makedirs(os.path.dirname(old))
        for content, stays in (('[Desktop Entry]\nName=Mine\n', True),
                               (desktop_entry.text('/apps/old.AppImage'), False)):
            with self.subTest(stays=stays):
                with open(old, 'w', encoding='utf-8') as file:
                    file.write(content)
                self.assertTrue(self.install())
                self.assertEqual(os.path.exists(old), stays)
                os.remove(self.path)

    def test_the_windows_of_the_frozen_program_are_found_by_their_class(self):
        self.assertIn('\nStartupWMClass=WhisperNib\n', desktop_entry.text('/apps/W', frozen=True))
        self.assertNotIn('StartupWMClass', desktop_entry.text('/src/bin/whispernib', frozen=False))

    def test_the_path_is_quoted(self):
        self.assertEqual(desktop_entry.quoted('/a b/100%.AppImage'), '"/a b/100%%.AppImage"')
        self.assertEqual(desktop_entry.quoted('/a"$b'), '"/a\\\\"\\\\$b"')

    def test_a_path_cannot_add_a_line(self):
        with self.assertRaises(ValueError):
            self.install('/a\nExec=/evil')
        self.assertFalse(os.path.exists(self.path))

    def test_the_source_tree_starts_with_its_launcher(self):
        self.assertEqual(desktop_entry.program_file(frozen=False),
                         os.path.join(REPO, 'bin', 'whispernib'))

    @unittest.skipUnless(shutil.which('desktop-file-validate'), 'desktop-file-utils not installed')
    def test_the_file_is_valid(self):
        self.install('/a b/100%$HOME".AppImage')
        done = subprocess.run(['desktop-file-validate', self.path], capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stdout), (0, ''))


if __name__ == '__main__':
    unittest.main()
