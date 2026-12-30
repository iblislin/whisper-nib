# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#310: whispernib.log and stall-traces.log have a size limit (rotating_log.RotatingTextLog).
#540: the files of the log's former name become its older files.

Temporary directories only. Windows' refusal to rename an open file is played by os.replace
raising PermissionError. The stream writes the platform's line ends, as the plain text file
before it did; read() gives them back as \\n, sizes are asked of the disk.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_rotating_log
"""
import glob
import io
import logging
import os
import re
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import shutil
import stat
import subprocess
import tempfile
import threading
import tracemalloc
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whispernib import app_paths  # noqa: E402
from whispernib import debug_trace  # noqa: E402
from whispernib import rotating_log  # noqa: E402
from whispernib.rotating_log import RotatingTextLog  # noqa: E402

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
        return sorted(os.listdir(os.path.dirname(self.path)))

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

    def old_file(self, lines, name=None):
        data = b''.join(b'old %04d\n' % n for n in range(lines))      # 9 bytes a line
        with open(name or self.path, 'wb') as f:
            f.write(data)
        return data

    def test_a_large_file_of_an_older_version_keeps_its_last_lines_only(self):
        data = self.old_file(100)
        self.open(max_bytes=100)
        self.assertEqual(self.read(), b'')
        self.assertEqual(self.raw(self.path + '.1'), data[-99:])
        self.assertEqual(self.names(), ['app.log', 'app.log.1'])

    def test_a_line_that_starts_exactly_at_the_limit_is_kept(self):
        data = self.old_file(100)
        self.open(max_bytes=90)
        self.assertEqual(self.raw(self.path + '.1'), data[-90:])

    def test_one_line_longer_than_the_limit_is_not_thrown_away(self):
        with open(self.path, 'wb') as f:
            f.write(b'z' * 300 + b'\n')
        self.open(max_bytes=100)
        self.assertEqual(self.raw(self.path + '.1'), b'z' * 300 + b'\n')

    def test_a_large_file_is_not_read_into_memory_whole(self):
        with open(self.path, 'wb') as f:
            for _ in range(320):
                f.write((b'y' * 99 + b'\n') * 655)           # about 20 MB
        tracemalloc.start()
        try:
            self.open(max_bytes=1024 * 1024)
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        self.assertLess(peak, 1024 * 1024)
        self.assertLessEqual(os.path.getsize(self.path + '.1'), 1024 * 1024)

    def test_a_crash_in_the_middle_loses_no_new_line(self):
        class Crash(BaseException):
            pass

        def crash(*args):
            raise Crash

        def crash_at_the_move_of(end):
            def replace(source, target):
                if source.endswith(end):
                    raise Crash
                real_replace(source, target)
            return mock.patch.object(rotating_log.os, 'replace', replace)
        for where, patch in (('copy', mock.patch.object(RotatingTextLog, '_copy_tail', crash)),
                             ('the cut one', crash_at_the_move_of('.tail')),
                             ('the last', crash_at_the_move_of('.rotating'))):
            with self.subTest(where):
                # a folder for each case: the stream that "crashed" is never closed, and Windows
                # removes no file that is open
                folder = os.path.join(self.tmp, where)
                os.mkdir(folder)
                self.path = os.path.join(folder, 'app.log')
                self.old_file(100)
                # the removal of a left-over .tail at the start must not be the crash
                with patch, self.assertRaises(Crash):
                    with mock.patch.object(RotatingTextLog, '_take_in_leftovers', lambda s: None):
                        RotatingTextLog(self.path, max_bytes=100)
                after = self.open(max_bytes=100)
                kept = b''.join(self.raw(os.path.join(folder, n)) for n in self.names())
                self.assertIn(b'old 0099\n', kept)
                self.assertNotIn('app.log.rotating', self.names())
                self.assertNotIn('app.log.tail', self.names())
                for name in self.names():
                    self.assertLessEqual(os.path.getsize(os.path.join(folder, name)), 100, name)
                after.close()

    def test_a_file_left_aside_is_not_written_over(self):
        log = self.open(max_bytes=20)
        with open(self.path + '.rotating', 'wb') as f:
            f.write(b'left aside\n')
        log.write('0123456789012345\n')
        log.write('second\n')
        self.assertEqual(self.read(self.path + '.2'), b'left aside\n')
        self.assertEqual(self.read(self.path + '.1'), b'0123456789012345\n')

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


class WhatGoesWrong(Case):
    def only(self, log, replacement):
        """os.write replaced for this log's file number only."""
        real = os.write

        def write(fd, data):
            return replacement(real, fd, data) if fd == log.fileno() else real(fd, data)
        return mock.patch.object(rotating_log.os, 'write', write)

    def test_a_short_write_is_finished(self):
        log = self.open()
        with self.only(log, lambda real, fd, data: real(fd, data[:1])):
            log.write('all of it\n')
        self.assertEqual(self.read(), b'all of it\n')

    def test_a_full_disk_raises_nothing(self):
        log = self.open()

        def full(real, fd, data):
            raise OSError(28, 'No space left on device')
        with self.only(log, full):
            log.write('lost\n')
            log.flush()
        log.write('after\n')
        self.assertEqual(self.read(), b'after\n')

    def test_an_endless_line_does_not_stay_in_memory(self):
        log = self.open()
        log.write('p' * rotating_log.PARTIAL_LIMIT)
        self.assertEqual(os.path.getsize(self.path), rotating_log.PARTIAL_LIMIT)

    def test_a_print_from_inside_a_write_does_not_deadlock(self):
        log = self.open()
        inside = []

        def signal_handler_prints(real, fd, data):
            if not inside:
                inside.append(True)
                log.write('from the handler\n')
            return real(fd, data)
        with self.only(log, signal_handler_prints):
            worker = threading.Thread(target=log.write, args=('line\n',), daemon=True)
            worker.start()
            worker.join(10)
        stuck = worker.is_alive()
        if stuck:
            log._lock = threading.RLock()                    # or close() waits for ever
        self.assertFalse(stuck, 'write() did not come back')
        self.assertIn(b'from the handler\n', self.read())

    def test_a_second_thread_waits_until_the_first_has_written(self):
        log = self.open()
        entered, release, second_in = threading.Event(), threading.Event(), threading.Event()

        def slow(real, fd, data):
            if entered.is_set():
                second_in.set()
            else:
                entered.set()
                release.wait(10)
            return real(fd, data)
        with self.only(log, slow):
            first = threading.Thread(target=log.write, args=('first\n',))
            first.start()
            self.assertTrue(entered.wait(10))
            second = threading.Thread(target=log.write, args=('second\n',))
            second.start()
            self.assertFalse(second_in.wait(0.3), 'two threads were writing at once')
            release.set()
            first.join(10)
            second.join(10)
        self.assertTrue(second_in.is_set())                  # the control: the event does happen
        self.assertEqual(self.read(), b'first\nsecond\n')

    def test_an_error_that_is_no_OSError_during_a_rotation_does_not_mute_the_log(self):
        log = self.open(max_bytes=20)
        log.write('0123456789012345\n')
        with mock.patch.object(RotatingTextLog, '_shift', side_effect=MemoryError), \
                self.assertRaises(MemoryError):
            log.write('during\n')
        log.write('later\n')
        self.assertIn(b'later\n', self.everything())

    def test_no_free_file_number_at_a_rotation_loses_no_line(self):
        log = self.open(max_bytes=20)
        log.write('0123456789012345\n')
        with mock.patch.object(rotating_log.os, 'open', side_effect=OSError(24, 'too many')):
            for number in range(5):
                log.write(f'line {number}\n')
        self.assertEqual(self.read().count(b'\n'), 6)


# a daemon thread that never comes back out of write(), as the interpreter leaves one it stops
# there, and the main thread ends the program
HELD_AT_THE_END = '''
import os, sys, threading, time
sys.path.insert(0, sys.argv[1])
from whispernib.rotating_log import RotatingTextLog
log = RotatingTextLog(sys.argv[2])
sys.stdout = sys.stderr = log
print('before the end')
inside, real = threading.Event(), os.write

def write(fd, data):
    if threading.current_thread() is not threading.main_thread():
        inside.set()
        time.sleep(1000)
    return real(fd, data)
os.write = write
threading.Thread(target=print, args=('never written',), daemon=True).start()
if not inside.wait(20):
    os._exit(3)
sys.exit(0)
'''


class TheEndOfTheProgram(Case):
    def test_a_thread_stopped_while_it_writes_does_not_hold_up_the_end(self):
        done = subprocess.run(
            [sys.executable, '-c', HELD_AT_THE_END, os.path.join(REPO, 'src'), self.path],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.read(), b'before the end\n')

    def test_before_the_end_a_busy_stream_is_waited_for_however_long(self):
        log = self.open()
        taken = threading.Event()

        def hold():
            with log._lock:
                taken.set()
                threading.Event().wait(rotating_log.END_WAIT_S * 2)      # longer than the limit
        holder = threading.Thread(target=hold)
        holder.start()
        self.assertTrue(taken.wait(10))
        log.write('waited\n')
        holder.join(10)
        self.assertEqual(self.read(), b'waited\n')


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


class TheFormerName(Case):
    """#540. A small number in a line is an older line. Here the two names lie in one folder; the class
    below runs the same tests with the new name in a folder of its own."""
    folder = ''

    def setUp(self):
        super().setUp()
        self.former = os.path.join(self.tmp, 'former.log')
        self.path = self.at('app.log')

    def at(self, name):
        return os.path.join(self.tmp, '' if name.startswith('former') else self.folder, name)

    def names(self):
        """The files of both folders."""
        places = {self.tmp, os.path.dirname(self.path)}
        found = [os.path.join(place, n) for place in places if os.path.isdir(place) for n in os.listdir(place)]
        files = [f for f in found if os.path.isfile(f)]
        self.assertEqual(sorted(files), sorted(self.at(os.path.basename(f)) for f in files), 'in the wrong folder')
        return sorted(os.path.basename(f) for f in files)

    def clear(self):
        for name in self.names():
            os.remove(self.at(name))

    def open(self, **kwargs):
        return super().open(former=self.former, **kwargs)

    def write(self, files):
        for name, text in files.items():
            os.makedirs(os.path.dirname(self.at(name)), exist_ok=True)
            with open(self.at(name), 'w', newline='') as f:
                f.write(text)

    def lines(self):
        """All kept lines in the order of age that the names say: a file of the former name is newer
        than all of the new name, a higher number is older."""
        def age(name):
            base, _, number = name.partition('.log')
            return (base == 'former', -int(number[1:] or 0))
        return ''.join(self.read(self.at(n)).decode() for n in sorted(self.names(), key=age)).split()

    OLD = {'former.log.2': '1\n', 'former.log.1': '2\n', 'former.log': '3\n'}

    def test_the_old_files_follow_the_new_one_in_the_order_of_age(self):
        self.write(self.OLD)
        self.open().write('4\n')
        self.assertEqual(self.read(), b'4\n')
        self.assertEqual([self.read(f'{self.path}.{n}') for n in (1, 2, 3)], [b'3\n', b'2\n', b'1\n'])
        self.assertEqual(self.names(), ['app.log', 'app.log.1', 'app.log.2', 'app.log.3'])

    def test_the_next_rotation_brings_them_within_the_limit(self):
        self.write(self.OLD)
        log = self.open(max_bytes=20)
        log.write('0123456789\n')
        self.assertIn('app.log.3', self.names())                # not at once
        log.write('0123456789\n')
        self.assertEqual(self.names(), ['app.log', 'app.log.1', 'app.log.2'])
        self.assertEqual(self.read(self.path + '.2'), b'3\n')   # the newest of the old ones

    def test_only_numbers_of_this_log_are_dropped(self):
        others = ['app.log.20261230', 'app.log.3.txt', 'myapp.log.3', 'app.log.old',
                  # what lies in `logs`
                  'whisper-server.log', 'whisper-server.log.1', 'whisper-server.log.5', 'updater.log',
                  'msiexec-update-2.log', 'audio-input.log.2', 'stall-traces.log.2', 'cursor-trace.log.1']
        self.write({**self.OLD, **dict.fromkeys(others, 'x\n')})
        log = self.open(max_bytes=20)
        for _ in range(9):
            log.write('0123456789\n')
        self.assertEqual(self.names(), sorted([*others, 'app.log', 'app.log.1', 'app.log.2']))
        self.assertEqual({self.read(self.at(name)) for name in others}, {b'x\n'})

    def test_a_large_old_file_is_cut_as_before(self):
        self.write({'former.log.1': 'older\n', 'former.log': 'line 1234\n' * 100})
        self.open(max_bytes=100)
        self.assertEqual(self.raw(self.path + '.1'), b'line 1234\n' * 10)
        self.assertEqual(self.raw(self.path + '.2'), b'older\n')
        self.assertEqual(self.names(), ['app.log', 'app.log.1', 'app.log.2'])

    def test_no_file_of_the_old_name_is_left_not_even_of_a_broken_rotation(self):
        """They can hold dictated text, and nothing would ever drop them."""
        self.write({'former.log.1': '1\n', 'former.log.rotating': '2\n', 'former.log.tail': '2\n',
                    'former.log': '3\n'})
        self.open()
        self.assertEqual(self.names(), ['app.log', 'app.log.1', 'app.log.2', 'app.log.3'])
        self.assertEqual(self.lines(), ['1', '2', '3'])

    def test_back_to_the_older_version_and_here_again(self):
        self.write({'app.log.2': '1\n', 'app.log.1': '2\n', 'app.log': '3\n',
                    'former.log.2': '4\n', 'former.log.1': '5\n', 'former.log': '6\n'})
        self.open().write('7\n')
        self.assertEqual(self.lines(), list('1234567'))
        self.assertEqual(self.read(), b'7\n')

    def test_a_start_broken_off_after_any_rename_is_finished_by_the_next(self):
        class Crash(BaseException):
            pass
        real = rotating_log._move
        files = {'app.log.1': '1\n', 'app.log': '2\n',
                 'former.log.2': '3\n', 'former.log.1': '4\n', 'former.log': '5\n'}
        broken_off = 0
        for after in range(100):
            self.clear()
            self.write(files)
            left = [after]

            def move(source, target):
                if not left[0]:
                    raise Crash
                left[0] -= 1
                real(source, target)
            try:
                with mock.patch.object(rotating_log, '_move', move):
                    RotatingTextLog(self.path, former=self.former).close()
            except Crash:
                broken_off += 1
            with self.subTest(renames=after):
                self.assertEqual(self.lines(), list('12345'))    # as the crash left it
                log = RotatingTextLog(self.path, former=self.former)
                log.write('6\n')
                log.close()
                self.assertEqual(self.lines(), list('123456'))
                self.assertFalse([n for n in self.names() if n.startswith('former')])
            if left[0]:
                break
        self.assertGreater(broken_off, 5)

    def test_nothing_of_the_old_name_is_left_wherever_a_start_was_broken_off(self):
        """The same for every rename and removal, with what a broken rotation of 0.5.0 left, and with a file
        that is too large. The old files can hold dictated text: they must end in the row that has a limit."""
        class Crash(BaseException):
            pass
        real = {name: getattr(os, name) for name in ('rename', 'replace', 'remove')}
        cases = {'broken rotation': ({'app.log': '1\n', 'former.log.1': '2\n', 'former.log.rotating': '3\n',
                                      'former.log.tail': '3\n', 'former.log': '4\n'}, set('1234')),
                 'too large': ({'app.log': '1\n', 'former.log.1': '2\n', 'former.log': '3\n' * 99 + '4\n'},
                               set('1234'))}
        for title, (files, expected) in cases.items():
            broken_off = 0
            for after in range(100):
                self.clear()
                self.write(files)
                left = [after]

                def step(name, left=left):
                    def call(*args):
                        if not left[0]:
                            raise Crash
                        left[0] -= 1
                        real[name](*args)
                    return call
                try:
                    with mock.patch.multiple(rotating_log.os, **{name: step(name) for name in real}):
                        RotatingTextLog(self.path, former=self.former, max_bytes=50).close()
                except Crash:
                    broken_off += 1
                with self.subTest(title, steps=after):
                    RotatingTextLog(self.path, former=self.former, max_bytes=50).close()
                    self.assertFalse([n for n in self.names() if not re.fullmatch(r'app\.log(\.\d)?', n)])
                    self.assertEqual(set(self.lines()), expected)
                    # and the limit does reach them
                    log = RotatingTextLog(self.path, former=self.former, max_bytes=50)
                    for _ in range(3):
                        log.write('n' * 49 + '\n')
                    log.close()
                    self.assertEqual(set(self.lines()), {'n' * 49})
                if left[0]:
                    break
            self.assertGreater(broken_off, 5, title)

    def held(self, *names):
        """These files cannot be renamed, as on Windows while another process has them open."""
        real = os.rename

        def rename(source, target):
            if os.path.basename(source) in names:
                raise PermissionError(13, 'held by another process')
            real(source, target)
        return mock.patch.object(rotating_log.os, 'rename', rename)

    def test_a_held_file_leaves_the_log_at_the_old_name_until_the_next_start(self):
        for name in self.OLD:
            with self.subTest(name):
                self.clear()
                self.write(self.OLD)
                with self.held(name):
                    log = self.open()
                log.write('4\n')
                log.close()
                self.assertEqual(self.read(self.former), b'3\n4\n')
                self.assertEqual(self.lines(), list('1234'))
                log = self.open()
                log.write('5\n')
                log.close()
                self.assertEqual(self.read(), b'5\n')
                self.assertEqual(self.lines(), list('12345'))

    def test_a_held_file_of_the_new_name_too(self):
        self.write({'app.log': '1\n', 'former.log': '2\n'})
        with self.held('app.log'):
            self.open().write('3\n')
        self.assertEqual((self.read(), self.read(self.former)), (b'1\n', b'2\n3\n'))

    def test_a_log_that_stays_at_the_old_name_rotates_there(self):
        self.write({'former.log': '1\n'})
        with self.held('former.log'):
            log = self.open(max_bytes=20)
        for number in range(2, 5):
            log.write(f'{number}\n')
        log.write('0123456789012345\n')
        log.close()
        self.assertEqual(self.names(), ['former.log', 'former.log.1'])

    def test_an_old_file_that_cannot_be_opened_does_not_stop_the_start(self):
        self.write({'former.log': '1\n'})
        real_open = os.open

        def refuse(path, *args, **kwargs):
            if path == self.former:
                raise PermissionError(13, 'held')
            return real_open(path, *args, **kwargs)
        with self.held('former.log'), mock.patch.object(rotating_log.os, 'open', refuse):
            self.open().write('2\n')
        self.assertEqual((self.read(self.former), self.read()), (b'1\n', b'2\n'))

    @unittest.skipIf(os.name == 'nt' or getattr(os, 'geteuid', lambda: 1)() == 0, 'a folder has no such mode')
    def test_a_read_only_folder(self):
        self.write(self.OLD)
        os.chmod(self.tmp, 0o500)
        self.addCleanup(os.chmod, self.tmp, 0o700)
        self.open().write('4\n')
        self.assertEqual(self.read(self.former), b'3\n4\n')
        self.assertEqual(self.lines(), list('1234'))

    def test_two_programs_at_once_write_over_nothing(self):
        """The other one does the same just before each rename of this one."""
        self.write(self.OLD)
        real = rotating_log._move
        inside = []

        def move(source, target):
            if not inside:
                inside.append(True)
                other = RotatingTextLog(self.path, former=self.former)
                other.write('4\n')
                other.close()
            real(source, target)
        with mock.patch.object(rotating_log, '_move', move):
            self.open()
        self.assertTrue(inside)
        self.assertEqual(sorted(self.lines()), list('1234'))

    def test_a_second_program_beside_the_first_writes_the_same_file(self):
        self.write(self.OLD)
        first = self.open()
        first.write('4\n')
        with self.held('app.log'):                      # the first one has it open
            second = self.open()
        second.write('5\n')
        first.write('6\n')
        self.assertEqual(self.read(), b'4\n5\n6\n')
        self.assertFalse([n for n in self.names() if n.startswith('former')])

    def test_a_second_program_beside_one_that_stayed_at_the_old_name_writes_there_too(self):
        self.write({'former.log': '1\n'})
        with self.held('former.log'):
            first, second = self.open(), self.open()
            first.write('2\n')
            second.write('3\n')
        self.assertEqual((self.names(), self.read(self.former)), (['former.log'], b'1\n2\n3\n'))

    def test_the_older_version_beside_this_one_and_a_second_program_make_one_row_afterwards(self):
        """0.5.0 started with --selftest while this version runs: the only way in which there are two logs."""
        first = self.open()
        first.write('1\n')
        older = RotatingTextLog(self.former)
        older.write('2\n')
        older.close()
        with self.held('app.log'):
            second = self.open()
        second.write('3\n')
        first.write('4\n')
        first.close()
        second.close()
        self.assertEqual((self.read(), self.read(self.former)), (b'1\n4\n', b'2\n3\n'))
        self.open().write('5\n')
        self.assertEqual(self.names(), ['app.log', 'app.log.1', 'app.log.2'])
        self.assertEqual(self.lines(), list('14235'))           # by the age of the files

    def test_the_older_version_after_this_one_and_this_one_again_many_times(self):
        expected = []
        for number in range(6):
            log = RotatingTextLog(self.former) if number % 2 else RotatingTextLog(self.path, former=self.former)
            log.write(f'{number}\n')
            log.close()
            expected.append(str(number))
            self.assertEqual(self.lines(), expected)

    def test_a_new_file_that_cannot_be_opened_does_not_stop_the_start(self):
        real_open = os.open

        def refuse(path, *args, **kwargs):
            if path == self.path:
                raise PermissionError(13, 'no')
            return real_open(path, *args, **kwargs)
        with mock.patch.object(rotating_log.os, 'open', refuse):
            log = self.open()
            log.write('1\n')
            log.close()
        self.assertEqual(self.names(), ['former.log'])
        self.open().write('2\n')
        self.assertEqual((self.names(), self.lines()), (['app.log', 'app.log.1'], ['1', '2']))

    def test_a_rename_never_writes_over_a_file(self):
        self.write({'a': 'a', 'b': 'b'})
        with self.assertRaises(FileExistsError):
            rotating_log._move(self.at('a'), self.at('b'))
        self.assertEqual(self.names(), ['a', 'b'])

    def test_without_old_files_nothing_is_renamed(self):
        self.write({'app.log': '1\n', 'app.log.1': '0\n'})
        with mock.patch.object(rotating_log, '_move', side_effect=AssertionError):
            self.open().write('2\n')
        self.assertEqual(self.read(), b'1\n2\n')


class TheFormerNameAndAFolder(TheFormerName):
    """The new name lies in a folder that nobody has made yet."""
    folder = 'logs'

    def test_the_folder_is_made(self):
        self.assertFalse(os.path.exists(os.path.dirname(self.path)))
        self.open().write('1\n')
        self.assertEqual(self.read(), b'1\n')

    def test_a_folder_that_cannot_be_made_does_not_stop_the_start(self):
        in_its_place = os.path.join(self.tmp, 'logs')
        for files, expected in (({}, b'2\n'), ({'former.log': '1\n'}, b'1\n2\n')):
            with self.subTest(files):
                with open(in_its_place, 'w'):
                    pass
                for name, text in files.items():
                    with open(self.at(name), 'w', newline='') as f:
                        f.write(text)
                log = self.open()
                log.write('2\n')
                log.close()
                self.assertEqual(self.read(self.former), expected)
                os.remove(in_its_place)
                self.open().close()
                self.assertEqual(self.read(self.path + '.1'), expected)
                self.assertFalse(os.path.exists(self.former))
                shutil.rmtree(in_its_place)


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
        self.assertEqual(out.name, os.path.join(self.tmp, app_paths.APP_LOG_FOLDER, 'whispernib.log'))

    def test_the_log_of_an_installation_up_to_0_5_0_is_taken_over(self):
        """#540, for both places where the log can lie."""
        for folder in ('', 'logs'):
            with self.subTest(folder), mock.patch.object(app_paths, 'APP_LOG_FOLDER', folder):
                with open(os.path.join(self.tmp, 'whisperwriter.log'), 'w') as f:
                    f.write('before the update\n')
                out, _err = self.prepare(None, None)
                print('after it', file=out)
                out.close()
                log = os.path.join(self.tmp, folder, 'whispernib.log')
                self.assertEqual((self.read(log), self.read(log + '.1')), (b'after it\n', b'before the update\n'))
                self.assertFalse(os.path.exists(os.path.join(self.tmp, 'whisperwriter.log')))
                os.remove(log)
                os.remove(log + '.1')

    def test_a_program_with_a_terminal_leaves_the_old_log_alone(self):
        """The program from source does not come here at all (test_app_paths)."""
        with open(os.path.join(self.tmp, 'whisperwriter.log'), 'w') as f:
            f.write('old\n')
        self.prepare(io.StringIO(), io.StringIO())
        self.assertEqual(self.names(), ['whisperwriter.log'])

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
