# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#439, on a real Windows: while bopomofo_taught.read_guarded reads, another program that wants the file for itself alone
is never refused. On a file of our own; nothing of an input method is touched.

The first opening after a save is the slow one, and where the first way of reading failed: another program was
refused in 149 of 300 openings while ours was still being opened. The control shows that the refusals are seen.

It runs in .github/workflows/bopomofo-file.yml, with nothing installed but Python:
python -m unittest tests.test_bopomofo_taught_windows
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ctypes
import random
import struct
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whispernib import bopomofo_taught as bt  # noqa: E402

ROUNDS = 150
SIZE = 150_000                  # that of the real file
REFUSED = 32                    # ERROR_SHARING_VIOLATION
# Another program: for each line (a time of perf_counter, which all processes share) it opens the file then, to read
# and write, and shares it with nobody; it answers with the error, 0 for none, and how long that took.
OTHER = '''
import ctypes, sys, time
from ctypes import wintypes as w
k = ctypes.WinDLL('kernel32', use_last_error=True)
k.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p, w.DWORD, w.DWORD, w.HANDLE]
k.CreateFileW.restype = w.HANDLE
k.CloseHandle.argtypes = [w.HANDLE]
print('ready', flush=True)
for line in sys.stdin:
    at = float(line)
    while time.perf_counter() < at:
        pass
    begun = time.perf_counter()
    handle = k.CreateFileW(sys.argv[1], 0xC0000000, 0, None, 3, 0, None)
    error = ctypes.get_last_error()
    took = time.perf_counter() - begun
    if handle != ctypes.c_void_p(-1).value:
        k.CloseHandle(handle)
        error = 0
    print(error, took, flush=True)
'''


@unittest.skipUnless(sys.platform == 'win32', 'the oplocks of Windows')
class AnotherProgram(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, 'OWN.UPT')
        self.body = bytearray(os.urandom(SIZE))
        self.random = random.Random(439)
        self.other = subprocess.Popen([sys.executable, '-c', OTHER, self.path], stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, text=True)
        self.addCleanup(self.end_the_other)
        self.assertEqual(self.other.stdout.readline().strip(), 'ready')

    def end_the_other(self):
        self.other.stdin.close()
        self.other.wait(20)
        self.other.stdout.close()

    def save(self):
        """The file is another one now, so the next opening is the slow one."""
        self.body[self.random.randrange(SIZE)] ^= 0xFF
        with open(self.path, 'wb') as f:
            f.write(self.body)

    def rounds(self, read, after_a_save):
        """(the errors of the other program, its longest opening, what `read` gave each time)."""
        self.save()
        errors, longest, results = [], 0.0, []
        for _ in range(ROUNDS):
            if after_a_save:
                self.save()
            time.sleep(0.02)
            begin = time.perf_counter() + 0.003
            self.other.stdin.write(f'{begin + self.random.random() * 0.014!r}\n')
            self.other.stdin.flush()
            while time.perf_counter() < begin:
                pass
            results.append(read())
            error, took = self.other.stdout.readline().split()
            errors.append(int(error))
            longest = max(longest, float(took))
        return errors, longest, results

    def guarded(self):
        try:
            data = bt.read_guarded(self.path, SIZE)
        except bt.NotNow:
            return 'not now'
        self.assertEqual(data, bytes(self.body))
        return 'read'

    def test_it_is_never_refused_while_we_read(self):
        for after_a_save in (True, False):
            with self.subTest(after_a_save=after_a_save):
                errors, longest, results = self.rounds(self.guarded, after_a_save)
                print(f'after a save: {after_a_save}; the other program: {len(errors)} openings, refused '
                      f'{errors.count(REFUSED)}, the longest {longest * 1000:.1f} ms; we: read {results.count("read")}, '
                      f'not now {results.count("not now")}')
                self.assertEqual(set(errors), {0})
                self.assertGreater(results.count('read'), 0, 'control: we do read')

    def test_control_a_plain_opening_is_in_its_way(self):
        def plain():
            try:
                with open(self.path, 'rb') as f:
                    f.read()
                    time.sleep(0.01)
            except PermissionError:     # the other one was first and has it alone: this round shows nothing
                pass
        errors, _longest, _results = self.rounds(plain, True)
        self.assertGreater(errors.count(REFUSED), ROUNDS // 10)

    def test_while_somebody_has_it_alone_nothing_is_read(self):
        self.save()
        calls = bt.Windows()
        handle = calls._k.CreateFileW(self.path, 0xC0000000, 0, None, 3, 0, None)
        self.assertNotEqual(handle, ctypes.c_void_p(-1).value)
        try:
            self.assertEqual(self.guarded(), 'not now')
        finally:
            calls.close(handle)
        self.assertEqual(self.guarded(), 'read')

    def test_an_opening_that_waits_for_somebody_is_ended(self):
        """Somebody else has a lock on the file and does not let go: our opening would wait for ever."""
        self.save()
        calls = bt.Windows()
        kit = calls.prepare(1)
        guard = calls.open_attributes(self.path)
        calls.lock(guard, kit)
        held = calls.open_to_read(self.path)        # so that ours is one that breaks the lock
        try:
            begun = time.monotonic()
            with self.assertRaises((bt.NotNow, OSError)):
                bt.read_guarded(self.path, SIZE, seconds=0.2)
            self.assertLess(time.monotonic() - begun, 30)
        finally:
            for handle in (held, guard):
                calls.close(handle)
            calls.drop(kit, True)

    def test_somebody_who_comes_when_the_alarm_has_rung_already(self):
        """Our time is over, the first ring ended nothing, and then another program wants the file: it waits for our
        lock, and our opening waits for it. Only another ring ends that."""
        self.save()
        test, seconds = self, 0.2

        class Late(bt.Windows):
            def open_to_read(self, path):
                time.sleep(seconds + 0.1)           # (the ring falls into no call of Windows)
                test.other.stdin.write(f'{time.perf_counter()!r}\n')
                test.other.stdin.flush()
                time.sleep(0.3)                     # it is in its opening now
                return super().open_to_read(path)
        begun = time.monotonic()
        with self.assertRaises(bt.NotNow):
            bt.read_guarded(self.path, SIZE, Late(), seconds=seconds)
        self.assertLess(time.monotonic() - begun, 5)
        error, took = self.other.stdout.readline().split()
        print(f'the other program: error {error}, it waited {float(took) * 1000:.0f} ms')
        self.assertEqual(int(error), 0)
        self.assertGreater(float(took), 0.2, 'control: it did wait for us')

    def test_a_file_that_somebody_reads_is_one_for_later(self):
        self.save()
        with open(self.path, 'rb'):
            print('while somebody reads it:', self.guarded())       # not now, or read; never an error
        self.assertEqual(self.guarded(), 'read')

    def test_no_handle_is_left(self):
        self.save()
        for _ in range(50):
            self.guarded()
        os.remove(self.path)                        # it would stay while a handle is open
        self.assertFalse(os.path.exists(self.path))
        self.assertEqual(bt._KEPT, [])
        self.assertEqual([t for t in threading.enumerate() if t.name == bt.ALARM], [])

    def test_a_program_that_runs_is_found(self):
        self.assertIs(bt.tool_runs(), False)
        with mock.patch.object(bt, 'TOOL', os.path.basename(sys.executable).lower()):
            self.assertIs(bt.tool_runs(), True, 'control: this Python is in the list')

    def test_who_is_signed_in_at_the_desktop(self):
        """The SIDs of Windows itself. A runner has nobody at a desktop perhaps: then the answer is no."""
        own, person = bt.accounts()
        print(f'a desktop: {person is not None}; it is this account: {bt.of_the_person()}; elevated: '
              f'{bool(ctypes.windll.shell32.IsUserAnAdmin())}')
        whoami = subprocess.run(['whoami', '/user', '/fo', 'csv', '/nh'], capture_output=True, text=True, check=True)
        parts = [own[0], int.from_bytes(own[2:8], 'big'), *struct.unpack(f'<{own[1]}I', own[8:])]
        self.assertEqual('S-' + '-'.join(map(str, parts)), whoami.stdout.strip().rsplit(',', 1)[1].strip('"'))
        self.assertIs(bt.of_the_person(), person == own)


if __name__ == '__main__':
    unittest.main()
