# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#112: installing the server setup skill into Claude Code's skills folder
(src/whisperwriter/skill_install.py).

What is pinned: the target folder follows CLAUDE_CONFIG_DIR (else ~/.claude, which here is the
sandbox's HOME, never the user's); a fresh install writes exactly the zip's files with SKILL.md
stamped and the scripts executable; an existing folder is replaced, not merged, and no `.bak` or
hidden sibling is left; a failure in the middle of the copy, or at the rename, leaves the old
folder exactly as it was; a backup that cannot be removed is reported.

Run: ~/venv/whisper-nib-314/bin/python tools/run_tests_parallel.py --modules test_skill_install
"""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import simulate, skill_export, skill_install  # noqa: E402


def tree(root):
    """{relative path: bytes} of every file under `root`."""
    found = {}
    for folder, _dirs, names in os.walk(root):
        for name in names:
            path = os.path.join(folder, name)
            with open(path, 'rb') as f:
                found[os.path.relpath(path, root).replace(os.sep, '/')] = f.read()
    return found


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.skills = os.path.join(self.tmp.name, 'skills')
        self.dest = os.path.join(self.skills, 'whisper-server-setup')

    def plant_old(self):
        os.makedirs(os.path.join(self.dest, 'scripts'))
        for name, text in (('SKILL.md', 'old skill'), ('scripts/old.sh', 'old script'),
                           ('notes.txt', 'the old folder had this file too')):
            with open(os.path.join(self.dest, *name.split('/')), 'w', encoding='utf-8') as f:
                f.write(text)
        return tree(self.dest)

    def siblings(self):
        return sorted(os.listdir(self.skills))


class Target(unittest.TestCase):
    def test_claude_config_dir_is_respected(self):
        env = {'CLAUDE_CONFIG_DIR': '/somewhere/else'}
        self.assertEqual(skill_install.target(env),
                         os.path.join('/somewhere/else', 'skills', 'whisper-server-setup'))

    def test_without_it_the_folder_is_dot_claude_in_the_home(self):
        self.assertEqual(skill_install.target({}),
                         os.path.join(os.path.expanduser('~'), '.claude', 'skills', 'whisper-server-setup'))
        self.assertEqual(skill_install.target({'CLAUDE_CONFIG_DIR': '   '}), skill_install.target({}))

    def test_a_tilde_in_it_is_the_home(self):
        self.assertEqual(skill_install.config_dir({'CLAUDE_CONFIG_DIR': '~/.config/claude-alt'}),
                         os.path.join(os.path.expanduser('~'), '.config', 'claude-alt'))

    def test_the_default_target_is_inside_the_sandbox_not_the_users_real_home(self):
        # control for every test of this file: the sandbox is on, so ~ is a throwaway directory
        root = os.path.realpath(sandboxed.ROOT)
        self.assertTrue(os.path.realpath(skill_install.target({})).startswith(root + os.sep),
                        (skill_install.target({}), root))

    def test_the_live_environment_variable_is_what_target_reads(self):
        with mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': '/x/y'}):
            self.assertEqual(skill_install.target(), os.path.join('/x', 'y', 'skills', 'whisper-server-setup'))


class Fresh(Case):
    def test_a_fresh_install_writes_the_zips_files_stamped_and_executable(self):
        result = skill_install.install('0.3.0-rc.12', self.dest)
        self.assertEqual(result, skill_install.Installed(self.dest, False, None))
        files = tree(self.dest)
        self.assertEqual(sorted(files), skill_export.skill_files())
        self.assertIn(b'whispernib-version: "0.3.0-rc.12"', files['SKILL.md'])
        expected = {name: data for name, data, _mode in skill_export.skill_contents('0.3.0-rc.12')}
        self.assertEqual(files, expected)               # byte for byte what the zip holds
        if os.name == 'posix':
            for name in files:
                executable = os.access(os.path.join(self.dest, *name.split('/')), os.X_OK)
                self.assertEqual(executable, name.endswith('.sh'), name)

    def test_the_skills_folder_is_made_when_it_is_missing(self):
        self.assertFalse(os.path.exists(self.skills))
        skill_install.install(None, self.dest)
        self.assertTrue(os.path.isfile(os.path.join(self.dest, 'SKILL.md')))

    def test_no_version_keeps_the_skills_own(self):
        skill_install.install(None, self.dest)
        self.assertEqual(tree(self.dest)['SKILL.md'],
                         open(os.path.join(skill_export.skill_dir(), 'SKILL.md'), 'rb').read())

    def test_nothing_else_is_left_in_the_skills_folder(self):
        skill_install.install('0.3.0', self.dest)
        self.assertEqual(self.siblings(), ['whisper-server-setup'])

    def test_exists(self):
        with mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': self.tmp.name}):
            self.assertFalse(skill_install.exists())
            skill_install.install('0.3.0')
            self.assertTrue(skill_install.exists())
            self.assertEqual(skill_install.target(), self.dest)


class Overwrite(Case):
    def test_an_existing_folder_is_replaced_not_merged(self):
        self.plant_old()
        result = skill_install.install('0.3.0', self.dest)
        self.assertEqual((result.path, result.replaced, result.leftover), (self.dest, True, None))
        files = tree(self.dest)
        self.assertEqual(sorted(files), skill_export.skill_files())
        self.assertNotIn('notes.txt', files)
        self.assertNotIn('scripts/old.sh', files)
        self.assertEqual(self.siblings(), ['whisper-server-setup'])     # no .bak, no hidden folder

    def test_a_stale_backup_of_an_earlier_crash_does_not_block_the_next_install(self):
        self.plant_old()
        os.makedirs(self.dest + '.bak')
        with open(os.path.join(self.dest + '.bak', 'x'), 'w') as f:
            f.write('stale')
        skill_install.install('0.3.0', self.dest)
        self.assertEqual(self.siblings(), ['whisper-server-setup'])

    def test_a_backup_that_cannot_be_removed_is_told_to_the_caller(self):
        self.plant_old()
        real = skill_install._remove
        calls = []

        def remove(path):
            calls.append(path)
            if path.endswith('.bak') and len(calls) > 2:        # the removal after the swap
                raise PermissionError('held open')
            return real(path)
        with mock.patch.object(skill_install, '_remove', side_effect=remove):
            result = skill_install.install('0.3.0', self.dest)
        self.assertEqual(result.leftover, self.dest + '.bak')
        self.assertEqual(sorted(tree(self.dest)), skill_export.skill_files())     # the new one is in


class Failures(Case):
    def test_a_failure_in_the_middle_of_the_copy_keeps_the_old_folder_untouched(self):
        old = self.plant_old()
        real_open = open
        opened = []

        def failing_open(path, *args, **kwargs):
            if '.whisper-server-setup.new' in str(path) and 'w' in (args[0] if args else kwargs.get('mode', '')):
                opened.append(path)
                if len(opened) == 3:
                    raise OSError(28, 'No space left on device', path)
            return real_open(path, *args, **kwargs)
        with mock.patch('builtins.open', side_effect=failing_open):
            with self.assertRaises(OSError):
                skill_install.install('0.3.0', self.dest)
        self.assertGreaterEqual(len(opened), 3)                 # control: it did fail MID-copy
        self.assertEqual(tree(self.dest), old)
        self.assertEqual(self.siblings(), ['whisper-server-setup'])   # the half copy is gone too

    def test_the_simulated_full_disk_leaves_the_old_folder_and_is_spent_after_one_use(self):
        old = self.plant_old()
        self.addCleanup(simulate.disarm)
        simulate.arm('export')
        with self.assertRaises(OSError):
            skill_install.install('0.3.0', self.dest)
        self.assertEqual(tree(self.dest), old)
        skill_install.install('0.3.0', self.dest)               # control: the next one works
        self.assertEqual(sorted(tree(self.dest)), skill_export.skill_files())

    def test_a_failed_rename_into_place_puts_the_old_folder_back(self):
        old = self.plant_old()
        real = os.rename

        def rename(src, dst):
            if os.path.basename(src).startswith('.whisper-server-setup.new'):
                raise PermissionError('denied')       # the rollback (backup -> dest) goes through
            return real(src, dst)
        with mock.patch.object(skill_install.os, 'rename', side_effect=rename):
            with self.assertRaises(PermissionError):
                skill_install.install('0.3.0', self.dest)
        self.assertEqual(tree(self.dest), old)
        self.assertEqual(self.siblings(), ['whisper-server-setup'])

    def test_a_skill_md_without_its_version_line_raises_and_changes_nothing(self):
        old = self.plant_old()
        with tempfile.TemporaryDirectory() as root:
            with open(os.path.join(root, 'SKILL.md'), 'w', encoding='utf-8') as f:
                f.write('---\nname: x\n---\nno version line\n')
            with self.assertRaises(ValueError):
                skill_install.install('0.3.0', self.dest, root=root)
        self.assertEqual(tree(self.dest), old)
        self.assertEqual(self.siblings(), ['whisper-server-setup'])

    @unittest.skipUnless(os.name == 'posix' and os.geteuid() != 0, 'needs POSIX permissions and not root')
    def test_a_folder_that_cannot_be_written_is_a_permission_error_and_nothing_is_made(self):
        os.makedirs(self.skills)
        os.chmod(self.skills, 0o500)
        self.addCleanup(os.chmod, self.skills, 0o700)
        with self.assertRaises(PermissionError):
            skill_install.install('0.3.0', self.dest)
        self.assertEqual(self.siblings(), [])


if __name__ == '__main__':
    unittest.main()
