# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#310: whisperwriter.log and stall-traces.log have a size limit (rotating_log.RotatingTextLog).

Temporary directories only. Windows' refusal to rename an open file is played by os.replace
raising PermissionError. The stream writes the platform's line ends, as the plain text file
before it did; read() gives them back as \\n, sizes are asked of the disk.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_rotating_log
"""
import glob
import io
import logging
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import shutil
import stat
import tempfile
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import app_paths  # noqa: E402
from whisperwriter import debug_trace  # noqa: E402
from whisperwriter import rotating_log  # noqa: E402
from whisperwriter.rotating_log import RotatingTextLog  # noqa: E402

real_replace = os.replace


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.path = os.path.join(self.tmp, 'app.log')

    def open(self, **kwargs):
        log = RotatingTextLog(self.path, **kwargs)
        self.addCleanup(log.close)
        return log

    def raw(self, path=None):
        with open(path or self.path, 'rb') as f:
            return f.read()

    def read(self, path=None):
        return self.raw(path).replace(os.linesep.encode(), b'\n')

    def names(self):
        return sorted(os.listdir(self.tmp))

    def everything(self):
        """The kept files' content, oldest first."""
        files = sorted(glob.glob(self.path + '.[0-9]'), reverse=True) + [self.path]
        return b''.join(self.read(f) for f in files)


class Limits(Case):
    def test_the_sizes_are_2_MB_and_two_old_files(self):
        log = self.open()
        self.assertEqual((log.max_bytes, log.backups), (2 * 1024 * 1024, 2))

    def test_it_rotates_while_it_runs_and_keeps_whole_lines_and_two_old_files(self):
        log = self.open(max_bytes=1000)
        for number in range(200):
            print(f'line {number:04d} ' + 'x' * 40, file=log)
        self.assertEqual(self.names(), ['app.log', 'app.log.1', 'app.log.2'])
        for name in self.names():
            data = self.read(os.path.join(self.tmp, name))
            self.assertLessEqual(os.path.getsize(os.path.join(self.tmp, name)), 1000, name)
            self.assertTrue(data.endswith(b'\n'), name)
        lines = self.everything().decode().splitlines()
        first = int(lines[0].split()[1])
        self.assertEqual(lines, [f'line {n:04d} ' + 'x' * 40 for n in range(first, 200)])

    def test_the_limit_counts_utf_8_bytes_not_characters(self):
        log = self.open(max_bytes=100)
        line = '字' * 20 + '\n'                      # 21 characters, 61 bytes
        log.write(line)
        log.write(line)
        self.assertEqual(self.names(), ['app.log', 'app.log.1'])
        self.assertEqual(self.read().decode(), line)

    def test_a_file_from_an_older_version_is_rotated_at_the_first_start(self):
        with open(self.path, 'wb') as f:
            f.write(b'old\n' * 100)
        self.open(max_bytes=100)
        self.assertEqual(self.read(), b'')
        self.assertEqual(self.read(self.path + '.1'), b'old\n' * 100)

    def test_a_file_within_the_limit_is_appended_to(self):
        with open(self.path, 'wb') as f:
            f.write(b'old\n')
        self.open(max_bytes=100).write('new\n')
        self.assertEqual((self.read(), self.names()), (b'old\nnew\n', ['app.log']))

    def test_a_line_longer_than_the_limit_is_written_whole(self):
        log = self.open(max_bytes=20)
        log.write('short\n')
        log.write('y' * 50 + '\n')
        self.assertEqual(self.read(), b'y' * 50 + b'\n')
        self.assertEqual(self.read(self.path + '.1'), b'short\n')

    def test_an_unfinished_line_is_not_cut_by_rotation(self):
        log = self.open(max_bytes=20)
        log.write('0123456789\n')
        log.write('progress ')
        log.flush()
        log.write('goes on and on\n')
        self.assertIn(b'progress goes on and on\n', self.everything())
        self.assertTrue(any(b'progress goes on and on\n' in self.read(os.path.join(self.tmp, n))
                            for n in self.names()))


class Lines(Case):
    def test_the_line_ends_are_the_platforms(self):
        self.open().write('one\n')
        self.assertEqual(self.raw(), b'one' + os.linesep.encode())

    def test_a_complete_line_is_on_disk_at_once_and_flush_writes_the_rest(self):
        log = self.open()
        log.write('one\ntwo')
        self.assertEqual(self.read(), b'one\n')
        log.flush()
        self.assertEqual(self.read(), b'one\ntwo')

    def test_close_writes_every_threads_unfinished_line(self):
        log = self.open()
        worker = threading.Thread(target=log.write, args=('from the worker',))
        worker.start()
        worker.join()
        log.write('from main')
        log.close()
        self.assertIn(b'from the worker', self.read())
        self.assertIn(b'from main', self.read())

    def test_lines_from_several_threads_stay_whole(self):
        log = self.open(max_bytes=1024 * 1024)
        start = threading.Barrier(8)

        def work(letter):
            start.wait(10)
            for _ in range(200):
                log.write(letter * 10)             # print() writes the text ...
                log.write(letter * 10)
                log.write('\n')                    # ... and the end apart
        threads = [threading.Thread(target=work, args=(c,)) for c in 'abcdefgh']
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        lines = self.read().decode().splitlines()
        self.assertEqual(len(lines), 1600)
        self.assertEqual(set(lines), {c * 20 for c in 'abcdefgh'})


class ARenameThatIsRefused(Case):
    def setUp(self):
        super().setUp()
        self.now = 0.0
        self.tries = []
        self.refuse = True

        def replace(source, target):
            self.tries.append((source, target))
            if self.refuse:
                raise PermissionError(13, 'held by another process')
            real_replace(source, target)
        patcher = mock.patch.object(rotating_log.os, 'replace', replace)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_program_goes_on_in_the_same_file_and_waits_before_the_next_try(self):
        log = self.open(max_bytes=30, retry_s=60, clock=lambda: self.now)
        for number in range(10):
            log.write(f'line number {number}\n')              # raises nothing
        self.assertEqual(self.read().count(b'\n'), 10)
        self.assertEqual(self.names(), ['app.log'])
        self.assertEqual(len(self.tries), 1)
        self.now = 59.0
        log.write('still waiting\n')
        self.assertEqual(len(self.tries), 1)
        self.now, self.refuse = 61.0, False
        log.write('after the pause\n')
        self.assertEqual(self.read(), b'after the pause\n')
        self.assertEqual(self.read(self.path + '.1').count(b'\n'), 11)

    def test_an_old_file_that_cannot_be_moved_puts_the_current_one_back(self):
        for name, text in ((self.path + '.1', 'older\n'), (self.path, 'x' * 40 + '\n')):
            with open(name, 'w') as f:
                f.write(text)
        self.refuse = False

        def replace(source, target):
            if source.endswith('.1'):
                raise PermissionError(13, 'held')
            real_replace(source, target)
        with mock.patch.object(rotating_log.os, 'replace', replace):
            log = self.open(max_bytes=30)
            log.write('new\n')
        self.assertEqual(self.read(), b'x' * 40 + b'\nnew\n')
        self.assertEqual(self.read(self.path + '.1'), b'older\n')
        self.assertEqual(self.names(), ['app.log', 'app.log.1'])


class TheFileNumber(Case):
    def test_it_stays_the_same_and_always_means_this_log_or_nothing(self):
        log = self.open(max_bytes=20)
        number = log.fileno()
        seen = []

        def replace(source, target):
            # while the file is renamed the number must still be taken, and by the null device
            seen.append(stat.S_ISCHR(os.fstat(number).st_mode))    # not a regular file
            real_replace(source, target)
        with mock.patch.object(rotating_log.os, 'replace', replace):
            log.write('0123456789012345\n')
            log.write('second\n')
        self.assertTrue(seen)
        self.assertTrue(all(seen))
        self.assertEqual(log.fileno(), number)
        os.write(number, b'kept number\n')               # what faulthandler does
        self.assertEqual(self.read(), b'second\nkept number\n')
        self.assertFalse(os.get_inheritable(number))     # a child would block the next rename

    def test_a_file_that_cannot_be_opened_again_is_tried_at_the_next_line(self):
        log = self.open(max_bytes=20)
        log.write('0123456789012345\n')
        real_open = os.open

        def refuse(path, *args, **kwargs):
            if path == self.path:
                raise PermissionError(13, 'no')
            return real_open(path, *args, **kwargs)
        with mock.patch.object(rotating_log.os, 'open', refuse):
            log.write('lost\n')                           # raises nothing
        log.write('back\n')
        self.assertEqual(self.read(), b'back\n')


class AStandInForStdout(Case):
    def test_it_offers_what_is_used_of_sys_stdout(self):
        log = self.open()
        self.assertEqual((log.encoding, log.errors, log.isatty(), log.writable(), log.closed),
                         ('utf-8', 'backslashreplace', False, True, False))
        log.writelines(['a\n', 'b\n'])
        log.write('\udcff\n')                             # a file name's surrogate
        self.assertEqual(self.read(), b'a\nb\n\\udcff\n')
        log.close()
        self.assertTrue(log.closed)
        with self.assertRaises(ValueError):
            log.write('x\n')
        with self.assertRaises(ValueError):
            log.fileno()
        log.flush()

    def test_the_time_stamps_and_logging_wrap_it(self):
        log = self.open()
        stamped = debug_trace.StampedStream(log, clock=lambda: 0)
        print('stamped', file=stamped, flush=True)
        self.assertEqual(stamped.fileno(), log.fileno())
        handler = logging.StreamHandler(log)
        handler.emit(logging.makeLogRecord({'msg': 'logged'}))
        text = self.read().decode()
        self.assertRegex(text, r'^\d{4}-\d\d-\d\d [\d:,]+ stamped\nlogged\n$')


class WhereItIsUsed(Case):
    def prepare(self, stdout, stderr):
        with mock.patch.object(app_paths, 'is_frozen', return_value=True), \
                mock.patch.object(app_paths, 'user_data_dir', return_value=self.tmp), \
                mock.patch.object(app_paths, 'user_config_path',
                                  return_value=os.path.join(self.tmp, 'config.yaml')), \
                mock.patch.object(app_paths, 'seed_user_config', return_value=False), \
                mock.patch.object(app_paths.os, 'chdir'), \
                mock.patch.object(app_paths.sys, 'platform', 'win32'), \
                mock.patch.object(sys, 'stdout', stdout), mock.patch.object(sys, 'stderr', stderr):
            app_paths.prepare_frozen_environment()
            return sys.stdout, sys.stderr

    def test_the_windowed_program_gets_one_limited_stream_for_both(self):
        out, err = self.prepare(None, None)
        self.addCleanup(out.close)
        self.assertIsInstance(out, RotatingTextLog)
        self.assertIs(out, err)
        self.assertEqual(out.name, os.path.join(self.tmp, app_paths.LOG_FILE))

    def test_streams_that_exist_are_left_alone(self):
        mine = (io.StringIO(), io.StringIO())
        self.assertEqual(self.prepare(*mine), mine)
        self.assertEqual(os.listdir(self.tmp), [])

    def test_the_stall_log_has_the_same_limit(self):
        detector = debug_trace.StallDetector(path=os.path.join(self.tmp, 'stall-traces.log'))
        detector.open_log(0.0, 0.0)
        self.addCleanup(detector.stop)
        self.assertIsInstance(detector._file, RotatingTextLog)
        self.assertEqual((detector._file.max_bytes, detector._file.backups), (2 * 1024 * 1024, 2))


if __name__ == '__main__':
    unittest.main()
