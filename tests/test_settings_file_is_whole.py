# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The settings file is always a whole one (#400): a save that breaks off, because the disk is full or
another program has the file open, leaves the old file as it was. It was emptied first and then
written: 24 of 1,971 bytes were left.

Both ways of saving go through utils.write_settings_file: the whole settings (save_config) and one
list (change_list).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_settings_file_is_whole
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import errno
import io
import stat
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from test_model_overrides import HOTWORDS, Case  # noqa: E402
from whisperwriter import main, utils  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

POSIX = unittest.skipIf(os.name == 'nt', 'POSIX links, rights and folders')
NOT_ROOT = unittest.skipIf(hasattr(os, 'geteuid') and os.geteuid() == 0, 'root may write everywhere')


class FullDisk(io.TextIOWrapper):
    """The disk takes the first bytes of a file, then no more."""

    def write(self, text):
        super().write(text[:24])
        super().flush()
        raise OSError(errno.ENOSPC, 'No space left on device')


def full_disk():
    """Every file that is written from now on: the first bytes reach it, then the write fails."""
    real = os.fdopen

    def fdopen(fd, mode='r', *_args, **kwargs):
        return FullDisk(real(fd, 'wb'), encoding=kwargs.get('encoding')) if 'w' in mode else real(fd, mode)
    real_open = open

    def opened(path, mode='r', *args, **kwargs):
        if 'w' in mode:
            return FullDisk(real_open(path, 'wb'), encoding=kwargs.get('encoding'))
        return real_open(path, mode, *args, **kwargs)
    patches = contextlib.ExitStack()
    patches.enter_context(mock.patch.object(utils.os, 'fdopen', fdopen))
    patches.enter_context(mock.patch.object(utils, 'open', opened, create=True))
    return patches


class WholeFile(Case):
    def start(self):
        cm = self.load({'misc': {'save_recordings': 50}, 'model_options': {'common': {'hotwords': ['Kafka']}}})
        ConfigManager.save_config()
        for name in os.listdir(self.tmp):       # the copy of the file of the older version
            if name.endswith('.bak'):
                os.remove(self.path(name))
        return cm

    def change(self):
        ConfigManager.set_config_value(7, 'misc', 'save_recordings')
        ConfigManager.save_config()

    def one_list(self):
        ConfigManager.change_list(HOTWORDS, lambda words: [*words, 'Docker'])

    WAYS = ('change', 'one_list')

    def bytes(self, path=None):
        with open(path or self.path(), 'rb') as handle:
            return handle.read()

    def names(self):
        return sorted(os.listdir(self.tmp))

    def assert_saved(self, way):
        saved = self.saved()
        self.assertEqual((saved['misc']['save_recordings'], saved['model_options']['common']['hotwords']),
                         (7, ['Kafka']) if way == 'change' else (50, ['Kafka', 'Docker']))


class ASaveThatBreaksOff(WholeFile):
    def test_a_full_disk_leaves_the_old_file(self):
        for way in self.WAYS:
            with self.subTest(way):
                self.start()
                before = self.bytes()
                self.assertGreater(len(before), 1000)
                with full_disk(), self.assertRaises(OSError) as caught:
                    getattr(self, way)()
                self.assertEqual(caught.exception.errno, errno.ENOSPC)
                self.assertEqual(self.bytes(), before)
                self.assertEqual(self.names(), ['config.yaml', 'profiles'])

    def test_what_cannot_be_written_as_yaml_leaves_the_old_file(self):
        self.start()
        before = self.bytes()
        with mock.patch.object(utils.yaml, 'dump', side_effect=TypeError('not yaml')), \
                self.assertRaises(TypeError):
            self.change()
        self.assertEqual((self.bytes(), self.names()), (before, ['config.yaml', 'profiles']))

    def test_the_new_file_is_on_the_disk_before_it_takes_the_place(self):
        self.start()
        order = []
        real_sync, real_replace = os.fsync, os.replace
        with mock.patch.object(utils.os, 'fsync', lambda fd: (order.append('fsync'), real_sync(fd))), \
                mock.patch.object(utils.os, 'replace',
                                  lambda a, b: (order.append('replace'), real_replace(a, b))):
            self.change()
        self.assertEqual(order, ['fsync', 'replace'])


class OnWindowsTheFileIsOpenElsewhere(WholeFile):
    def refused(self, times):
        """os.replace is refused `times` times, as Windows does while a program has the file open."""
        self.tries, real = 0, os.replace

        def replace(a, b):
            self.tries += 1
            if self.tries <= times:
                raise PermissionError(errno.EACCES, 'Access is denied', a, 5, b)
            real(a, b)
        patches = contextlib.ExitStack()
        self.waits = []
        patches.enter_context(mock.patch.object(utils, 'WINDOWS', True))
        patches.enter_context(mock.patch.object(utils.os, 'replace', replace))
        patches.enter_context(mock.patch.object(utils.time, 'sleep', self.waits.append))
        return patches

    def test_a_moment_is_waited_for(self):
        for way in self.WAYS:
            with self.subTest(way):
                self.start()
                with self.refused(2):
                    getattr(self, way)()
                self.assertEqual((self.tries, len(self.waits)), (3, 2))
                self.assert_saved(way)
                self.assertEqual(self.names(), ['config.yaml', 'profiles'])

    def test_longer_is_told_and_the_old_file_stays(self):
        for way in self.WAYS:
            with self.subTest(way):
                self.start()
                before = self.bytes()
                with self.refused(10 ** 6), self.assertRaises(PermissionError):
                    getattr(self, way)()
                self.assertEqual((self.bytes(), self.names()), (before, ['config.yaml', 'profiles']))
                self.assertGreater(self.tries, 2)
                self.assertLessEqual(sum(self.waits), 1, 'the window stands still meanwhile')


class WhatTheFileIs(WholeFile):
    @POSIX
    def test_a_link_into_another_folder_stays_a_link(self):
        for way in self.WAYS:
            with self.subTest(way):
                self.start()
                dotfiles = os.path.join(self.tmp, f'dotfiles-{way}')
                os.makedirs(dotfiles)
                target = os.path.join(dotfiles, 'whispernib.yaml')
                os.rename(self.path(), target)
                os.symlink(os.path.join(f'dotfiles-{way}', 'whispernib.yaml'), self.path())
                getattr(self, way)()
                self.assertTrue(os.path.islink(self.path()))
                self.assertFalse(os.path.islink(target))
                self.assert_saved(way)
                self.assertEqual(os.listdir(dotfiles), ['whispernib.yaml'])
                os.remove(self.path())

    @POSIX
    def test_a_link_to_a_file_that_is_not_there_yet_is_filled(self):
        self.start()
        target = self.path('later.yaml')
        os.remove(self.path())
        os.symlink(target, self.path())
        self.change()
        self.assertTrue(os.path.islink(self.path()))
        self.assertIn(b'save_recordings: 7', self.bytes(target))

    @POSIX
    def test_the_rights_stay_and_a_new_file_gets_the_usual_ones(self):
        self.start()
        for mode in (0o600, 0o640, 0o664):
            for way in self.WAYS:
                with self.subTest(way, mode=oct(mode)):
                    self.start()
                    os.chmod(self.path(), mode)
                    getattr(self, way)()
                    self.assertEqual(stat.S_IMODE(os.stat(self.path()).st_mode), mode)
        os.remove(self.path())
        before = os.umask(0o027)
        self.addCleanup(os.umask, before)
        self.change()
        self.assertEqual(stat.S_IMODE(os.stat(self.path()).st_mode), 0o640)

    @POSIX
    def test_the_owner_is_given_back_or_the_file_is_written_in_place(self):
        """Another owner, as when root runs the program: a rename alone would make the file root's."""
        self.start()
        me = os.stat(self.path())
        real = os.stat

        def stat_(path, *args, **kwargs):
            found = real(path, *args, **kwargs)
            if path != self.path():
                return found
            values = list(found)
            values[stat.ST_UID] = me.st_uid + 1
            return os.stat_result(values)
        given = []
        with mock.patch.object(utils.os, 'stat', stat_), \
                mock.patch.object(utils.os, 'fchown', lambda fd, uid, gid: given.append((uid, gid))):
            self.change()
        self.assertEqual(given, [(me.st_uid + 1, me.st_gid)])
        self.assertNotEqual(real(self.path()).st_ino, me.st_ino, 'the control: a new file')
        inode = real(self.path()).st_ino
        with mock.patch.object(utils.os, 'stat', stat_), \
                mock.patch.object(utils.os, 'fchown', side_effect=PermissionError(errno.EPERM, 'no')), \
                contextlib.redirect_stdout(io.StringIO()) as said:
            ConfigManager.set_config_value(8, 'misc', 'save_recordings')
            ConfigManager.save_config()
        self.assertEqual((self.saved()['misc']['save_recordings'], real(self.path()).st_ino), (8, inode))
        self.assertIn('not safe', said.getvalue())
        self.assertEqual(self.names(), ['config.yaml', 'profiles'])

    @POSIX
    def test_a_link_put_in_the_place_of_the_new_file_gives_nothing_away(self):
        """Somebody else who may write in the folder: rights are given to the open file, not to its name."""
        for way in self.WAYS:
            with self.subTest(way):
                self.start()
                os.chmod(self.path(), 0o664)
                victim = self.write('secret\n', 'victim')
                os.chmod(victim, 0o600)
                real, swapped = os.fdopen, []

                def fdopen(fd, *args, **kwargs):
                    [new] = [name for name in self.names() if name.endswith('.tmp')]
                    os.remove(self.path(new))
                    os.symlink(victim, self.path(new))
                    swapped.append(new)
                    return real(fd, *args, **kwargs)
                with mock.patch.object(utils.os, 'fdopen', fdopen):
                    getattr(self, way)()
                self.assertEqual(len(swapped), 1)
                self.assertEqual(stat.S_IMODE(os.stat(victim).st_mode), 0o600)
                self.assertEqual(self.bytes(victim), b'secret\n')
                os.remove(self.path())
                os.remove(victim)

    @POSIX
    @NOT_ROOT
    def test_a_folder_that_takes_no_new_file_is_written_as_before_and_the_log_says_so(self):
        for way in self.WAYS:
            with self.subTest(way):
                self.start()
                os.chmod(self.tmp, 0o555)
                try:
                    with contextlib.redirect_stdout(io.StringIO()) as said:
                        getattr(self, way)()
                finally:
                    os.chmod(self.tmp, 0o755)
                self.assert_saved(way)
                self.assertIn('not safe', said.getvalue())
                self.assertNotIn(self.tmp, said.getvalue())

    @POSIX
    def test_a_file_that_is_mounted_by_itself_is_written_as_before(self):
        """A container's bind mount: rename says EBUSY, and writing into the file works."""
        self.start()
        with mock.patch.object(utils.os, 'replace', side_effect=OSError(errno.EBUSY, 'busy')), \
                contextlib.redirect_stdout(io.StringIO()):
            self.change()
        self.assert_saved('change')
        self.assertEqual(self.names(), ['config.yaml', 'profiles'])

    @NOT_ROOT
    def test_a_file_that_is_write_protected_is_not_replaced(self):
        """A rename does not ask for the rights of the file it replaces."""
        for way in self.WAYS:
            with self.subTest(way):
                self.start()
                before = self.bytes()
                os.chmod(self.path(), stat.S_IREAD)
                try:
                    with self.assertRaises(PermissionError):
                        getattr(self, way)()
                    self.assertEqual((self.bytes(), self.names()), (before, ['config.yaml', 'profiles']))
                finally:
                    os.chmod(self.path(), stat.S_IREAD | stat.S_IWRITE)


class LeftOver(WholeFile):
    def test_the_next_start_removes_what_a_kill_left(self):
        self.start()
        old = time.time() - 24 * 3600
        ours = ['config.yaml.a1b2c3d4.tmp', 'config.yaml.v5.bak.x_y2z3w4.tmp',
                'config.yaml.v5.2026-12-24.bak.abcdefgh.tmp']
        kept = ['config.yaml.v5.bak', 'config.yaml.mine.tmp', 'other.yaml.a1b2c3d4.tmp', 'config.yaml.tmp']
        for name in [*ours, *kept]:
            self.write('x: 1\n', name)
            os.utime(self.path(name), (old, old))
        self.write('x: 1\n', 'config.yaml.newfile1.tmp')        # another program of ours writes it now
        main._sweep_settings_temp()
        self.assertEqual(self.names(), sorted([*kept, 'config.yaml', 'config.yaml.newfile1.tmp', 'profiles']))

    def test_a_kill_between_leaves_a_name_that_the_start_knows(self):
        self.start()
        with mock.patch.object(utils.os, 'replace', side_effect=KeyboardInterrupt), \
                mock.patch.object(utils.os, 'remove'), self.assertRaises(KeyboardInterrupt):
            self.change()
        [left] = [name for name in self.names() if name.endswith('.tmp')]
        os.utime(self.path(left), (1, 1))
        main._sweep_settings_temp()
        self.assertEqual(self.names(), ['config.yaml', 'profiles'])

    @POSIX
    def test_beside_the_target_of_a_link_too(self):
        self.start()
        dotfiles = self.path('dotfiles')
        os.makedirs(dotfiles)
        os.rename(self.path(), os.path.join(dotfiles, 'nib.yaml'))
        os.symlink(os.path.join(dotfiles, 'nib.yaml'), self.path())
        left = os.path.join(dotfiles, 'nib.yaml.a1b2c3d4.tmp')
        self.write('x: 1\n', left)
        os.utime(left, (1, 1))
        main._sweep_settings_temp()
        self.assertEqual(os.listdir(dotfiles), ['nib.yaml'])

    def test_a_folder_that_cannot_be_read_does_not_reach_the_user(self):
        self.start()
        with mock.patch.object(utils.os, 'listdir', side_effect=OSError('gone')):
            main._sweep_settings_temp()


if __name__ == '__main__':
    unittest.main()
