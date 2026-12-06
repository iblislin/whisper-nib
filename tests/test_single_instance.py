# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The single-instance guard (0.2.1 issue #5; design in docs/single-instance-design.md).

In-process tests pin the lock (Linux flock, Windows named mutex through a fake kernel32) and the
claim loop's decisions with a fake clock. Process tests run tests/single_instance_helper.py,
which uses the real module: raced launch pairs end with exactly one primary every time, a
SIGKILLed holder does not block the next launch, and a hung primary gives NOT_RESPONDING within
a bounded time.
"""
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import single_instance  # noqa: E402
from single_instance import NOT_RESPONDING, PRIMARY, WOKE  # noqa: E402

HELPER = os.path.join(REPO, 'tests', 'single_instance_helper.py')
POSIX = os.name == 'posix'


# --------------------------------------------------------------------------------------------
# where the lock lives
# --------------------------------------------------------------------------------------------

class LockPathSpec(unittest.TestCase):
    def test_xdg_runtime_dir_is_preferred(self):
        with tempfile.TemporaryDirectory() as d:
            path = single_instance.lock_path('ww-x', environ={'XDG_RUNTIME_DIR': d})
            self.assertEqual(path, os.path.join(d, 'ww-x.lock'))

    def test_without_a_runtime_dir_the_per_user_data_dir_is_used_never_tmp(self):
        with tempfile.TemporaryDirectory() as home:
            env = {'APPDATA': home}
            path = single_instance.lock_path('ww-x', environ=env)
            self.assertEqual(path, os.path.join(home, 'WhisperWriter', 'ww-x.lock'))
            env = {'XDG_RUNTIME_DIR': os.path.join(home, 'missing'), 'APPDATA': home}
            self.assertEqual(single_instance.lock_path('ww-x', environ=env),
                             os.path.join(home, 'WhisperWriter', 'ww-x.lock'))

    def test_the_default_name_is_the_sockets_and_carries_the_user(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('WHISPERWRITER_IPC_NAME', None)
            name = single_instance.instance_name()
        user = str(os.getuid()) if hasattr(os, 'getuid') else os.environ.get('USERNAME', 'user')
        self.assertEqual(name, f'whisperwriter-{user}')

    def test_the_mutex_name_is_session_local_and_has_no_backslash_after_the_prefix(self):
        self.assertEqual(single_instance.mutex_name('whisperwriter-bob'),
                         'Local\\whisperwriter-bob')
        self.assertEqual(single_instance.mutex_name('a\\b'), 'Local\\a_b')


# --------------------------------------------------------------------------------------------
# the Linux lock
# --------------------------------------------------------------------------------------------

@unittest.skipUnless(POSIX, 'flock is the POSIX lock')
class PosixLockSpec(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, 'sub', 'ww.lock')

    def lock(self):
        lock = single_instance.PosixLock(self.path)
        self.addCleanup(lock.release)
        return lock

    def test_first_takes_it_second_is_refused_until_released(self):
        a, b = self.lock(), self.lock()
        self.assertTrue(a.try_acquire())
        self.assertFalse(b.try_acquire())
        self.assertIsNone(b.fd)                 # the loser holds nothing while it retries
        a.release()
        self.assertTrue(b.try_acquire())

    def test_the_holder_writes_its_pid_and_the_file_is_never_removed(self):
        a = self.lock()
        self.assertTrue(a.try_acquire())
        with open(self.path, encoding='ascii') as f:
            self.assertEqual(f.read().strip(), str(os.getpid()))
        a.release()
        self.assertTrue(os.path.exists(self.path))

    def test_the_file_is_private_to_the_user(self):
        a = self.lock()
        self.assertTrue(a.try_acquire())
        self.assertEqual(os.stat(self.path).st_mode & 0o077, 0)

    def test_the_lock_fd_is_not_inherited_by_child_processes(self):
        a = self.lock()
        self.assertTrue(a.try_acquire())
        self.assertFalse(os.get_inheritable(a.fd))

    def test_release_twice_and_acquire_twice_are_harmless(self):
        a = self.lock()
        self.assertTrue(a.try_acquire())
        self.assertTrue(a.try_acquire())
        a.release()
        a.release()

    def test_an_unexpected_error_is_raised_not_reported_as_busy(self):
        with open(os.path.join(self.dir.name, 'file'), 'w'):
            pass
        lock = single_instance.PosixLock(os.path.join(self.dir.name, 'file', 'ww.lock'))
        with self.assertRaises(OSError):
            lock.try_acquire()


# --------------------------------------------------------------------------------------------
# the Windows lock (a fake kernel32, so it runs on Linux)
# --------------------------------------------------------------------------------------------

class FakeKernel32:
    """Named mutexes as a dict of name -> open handle count, like the object manager."""

    def __init__(self):
        self.objects = {}
        self.handles = {}
        self.next = 100
        self.last_error = 0
        self.fail_with = None
        self.calls = []

    def CreateMutexW(self, attrs, initial_owner, name):
        self.calls.append(('CreateMutexW', attrs, initial_owner, name))
        if self.fail_with is not None:
            self.last_error = self.fail_with
            return None
        existed = self.objects.get(name, 0) > 0
        self.objects[name] = self.objects.get(name, 0) + 1
        self.next += 1
        self.handles[self.next] = name
        self.last_error = single_instance.ERROR_ALREADY_EXISTS if existed else 0
        return self.next

    def CloseHandle(self, handle):
        self.calls.append(('CloseHandle', handle))
        name = self.handles.pop(handle)
        self.objects[name] -= 1
        return 1

    def get_last_error(self):
        return self.last_error

    def kill_process_holding(self, handle):
        """The kernel closes every handle of a dead process."""
        self.CloseHandle(handle)


class WindowsMutexSpec(unittest.TestCase):
    def setUp(self):
        self.k = FakeKernel32()

    def mutex(self):
        return single_instance.WindowsMutex('Local\\ww-test', kernel32=self.k)

    def test_created_not_owned_not_inheritable(self):
        m = self.mutex()
        self.assertTrue(m.try_acquire())
        self.assertEqual(self.k.calls[0], ('CreateMutexW', None, False, 'Local\\ww-test'))

    def test_already_exists_is_busy_and_the_losers_handle_is_closed_at_once(self):
        a, b = self.mutex(), self.mutex()
        self.assertTrue(a.try_acquire())
        self.assertFalse(b.try_acquire())
        self.assertIsNone(b.handle)
        self.assertEqual(self.k.objects['Local\\ww-test'], 1)    # only the holder's handle

    def test_a_retrying_loser_gets_it_once_the_holder_dies(self):
        # Without closing the loser's handle, its own handle would keep the object alive and
        # every retry would see ERROR_ALREADY_EXISTS: the hand-over would deadlock on itself.
        a, b = self.mutex(), self.mutex()
        self.assertTrue(a.try_acquire())
        for _ in range(3):
            self.assertFalse(b.try_acquire())
        self.k.kill_process_holding(a.handle)
        self.assertTrue(b.try_acquire())

    def test_release_closes_the_handle(self):
        a, b = self.mutex(), self.mutex()
        self.assertTrue(a.try_acquire())
        a.release()
        a.release()
        self.assertTrue(b.try_acquire())

    def test_access_denied_means_someone_else_has_it(self):
        self.k.fail_with = single_instance.ERROR_ACCESS_DENIED
        self.assertFalse(self.mutex().try_acquire())

    def test_any_other_failure_is_an_error(self):
        self.k.fail_with = 87     # ERROR_INVALID_PARAMETER
        with self.assertRaises(OSError):
            self.mutex().try_acquire()


class MakeLockSpec(unittest.TestCase):
    def test_windows_gets_the_mutex_others_the_flock(self):
        k = FakeKernel32()
        lock = single_instance.make_lock('ww-n', platform='win32', kernel32=k)
        self.assertIsInstance(lock, single_instance.WindowsMutex)
        self.assertEqual(lock.name, 'Local\\ww-n')
        with tempfile.TemporaryDirectory() as d:
            lock = single_instance.make_lock('ww-n', platform='linux',
                                             environ={'XDG_RUNTIME_DIR': d})
            self.assertIsInstance(lock, single_instance.PosixLock)
            self.assertEqual(lock.path, os.path.join(d, 'ww-n.lock'))


# --------------------------------------------------------------------------------------------
# the claim loop's decisions (fake lock, fake waker, fake clock)
# --------------------------------------------------------------------------------------------

class FakeLock:
    def __init__(self, free_after=None, error=None):
        self.free_after = free_after      # attempts refused before it is free; None: never
        self.error = error
        self.attempts = 0
        self.released = 0

    def try_acquire(self):
        self.attempts += 1
        if self.error:
            raise self.error
        return self.free_after is not None and self.attempts > self.free_after

    def release(self):
        self.released += 1


class FakeWaker:
    def __init__(self, ack_after=None):
        self.ack_after = ack_after        # steps before the primary answers; None: never
        self.steps = 0
        self.closed = False

    def step(self):
        self.steps += 1
        return self.ack_after is not None and self.steps > self.ack_after

    def close(self):
        self.closed = True


class WakerForegroundSpec(unittest.TestCase):
    def test_the_launch_passes_its_foreground_right_on_before_asking(self):
        # Windows lets only the process the user just started take the foreground; like
        # bin/whisper-correct, the waking launch hands that right to the primary.
        order = []
        waker = single_instance.Waker('wwtest-nobody-listens-here',
                                      ensure_app=lambda: order.append('app'),
                                      allow_foreground=lambda: order.append('allow'))
        self.assertFalse(waker.step())
        self.assertFalse(waker.step())
        waker.close()
        self.assertEqual(order, ['allow', 'app', 'app'])

    def test_allow_foreground_does_nothing_off_windows(self):
        with mock.patch.object(sys, 'platform', 'linux'):
            single_instance.allow_foreground()     # must not touch ctypes.windll


class ClaimSpec(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.lines = []
        self.addCleanup(single_instance.release)

    def claim(self, lock, waker, timeout_s=20.0):
        def sleep(s):
            self.now += s
        return single_instance.claim(timeout_s=timeout_s, lock=lock, waker=waker,
                                     clock=lambda: self.now, sleep=sleep,
                                     log=self.lines.append)

    def test_a_free_lock_makes_this_launch_the_primary_without_touching_the_socket(self):
        lock, waker = FakeLock(free_after=0), FakeWaker()
        self.assertEqual(self.claim(lock, waker), PRIMARY)
        self.assertEqual(waker.steps, 0)
        self.assertIs(single_instance.held(), lock)

    def test_a_running_primary_that_answers_means_woke(self):
        lock, waker = FakeLock(), FakeWaker(ack_after=2)
        self.assertEqual(self.claim(lock, waker), WOKE)
        self.assertTrue(waker.closed)
        self.assertIsNone(single_instance.held())

    def test_a_primary_that_quits_meanwhile_hands_over_the_lock(self):
        # restart / update: the old process is exiting, its socket already closed
        lock, waker = FakeLock(free_after=5), FakeWaker()
        self.assertEqual(self.claim(lock, waker), PRIMARY)
        self.assertTrue(waker.closed)

    def test_nobody_answering_ends_not_responding_at_the_deadline_never_silently(self):
        lock, waker = FakeLock(), FakeWaker()
        self.assertEqual(self.claim(lock, waker, timeout_s=3.0), NOT_RESPONDING)
        self.assertGreaterEqual(self.now, 3.0)
        self.assertLess(self.now, 3.0 + 2 * single_instance.RETRY_INTERVAL_S)
        self.assertTrue(waker.closed)
        self.assertTrue(any('not responding' in line for line in self.lines), self.lines)

    def test_the_lock_is_tried_once_more_at_the_deadline(self):
        lock = FakeLock(free_after=None)
        waker = FakeWaker()
        self.claim(lock, waker, timeout_s=1.0)
        self.assertEqual(lock.attempts, waker.steps + 1)

    def test_a_lock_that_cannot_be_taken_at_all_fails_open(self):
        lock, waker = FakeLock(error=PermissionError(13, 'denied')), FakeWaker()
        self.assertEqual(self.claim(lock, waker), PRIMARY)
        self.assertIsNone(single_instance.held())
        self.assertTrue(any('guard is off' in line for line in self.lines), self.lines)

    def test_release_lets_go_of_the_held_lock_once(self):
        lock = FakeLock(free_after=0)
        self.claim(lock, FakeWaker())
        single_instance.release()
        single_instance.release()
        self.assertEqual(lock.released, 1)
        self.assertIsNone(single_instance.held())


# --------------------------------------------------------------------------------------------
# real processes
# --------------------------------------------------------------------------------------------

@unittest.skipUnless(POSIX, 'process tests use SIGKILL and a POSIX lock directory')
class ProcessSpec(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.procs = []
        self.addCleanup(self.kill_all)

    def kill_all(self):
        for p in self.procs:            # only PIDs this test spawned
            if p.poll() is None:
                p.kill()
            p.wait(5)
            if p.stdout:
                p.stdout.close()

    def env(self, tag):
        env = dict(os.environ)
        env['WHISPERWRITER_IPC_NAME'] = f'wwtest-{os.getpid()}-{tag}'
        env['XDG_RUNTIME_DIR'] = self.dir.name
        env['QT_QPA_PLATFORM'] = 'offscreen'
        return env

    def spawn(self, tag, mode='serve', timeout=5.0, stay=3.0, start_at=0.0, env=None):
        p = subprocess.Popen(
            [sys.executable, HELPER, '--mode', mode, '--timeout', str(timeout),
             '--stay', str(stay), '--start-at', repr(start_at)],
            env=env or self.env(tag), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True)
        self.procs.append(p)
        return p

    @staticmethod
    def outcome(p, wait=30):
        line = p.stdout.readline().split()
        p.wait(wait)
        return line

    def test_raced_launch_pairs_always_end_with_exactly_one_primary(self):
        pairs, batch = 40, 8
        skews = []
        for first in range(0, pairs, batch):
            start_at = time.time() + 1.2      # after both have imported PySide6
            running = []
            for i in range(first, first + batch):
                env = self.env(f'race{i}')
                running.append((self.spawn('', start_at=start_at, env=env),
                                self.spawn('', start_at=start_at, env=env)))
            for i, (a, b) in enumerate(running, start=first):
                (oa, ta), (ob, tb) = self.outcome(a), self.outcome(b)
                self.assertEqual(sorted([oa, ob]), sorted([PRIMARY, WOKE]), f'pair {i}')
                skews.append(abs(float(ta) - float(tb)))
        print(f'\n  {pairs} pairs, claim start skew: max {max(skews) * 1000:.1f} ms, '
              f'median {sorted(skews)[len(skews) // 2] * 1000:.1f} ms', file=sys.stderr)

    def test_a_sigkilled_holder_does_not_block_the_next_launch(self):
        holder = self.spawn('kill', mode='hold', stay=60)
        self.assertEqual(holder.stdout.readline().split()[0], PRIMARY)
        # control: while it lives, a launch cannot become primary (it holds, never answers)
        self.assertEqual(self.outcome(self.spawn('kill', timeout=1.0))[0], NOT_RESPONDING)
        os.kill(holder.pid, signal.SIGKILL)
        holder.wait(5)
        nxt = self.spawn('kill', timeout=5.0, stay=0.1)
        outcome, started = nxt.stdout.readline().split()
        elapsed = time.time() - float(started)
        nxt.wait(10)
        self.assertEqual(outcome, PRIMARY)
        self.assertLess(elapsed, 1.0)             # at once: the kernel dropped the dead lock

    def test_a_hung_primary_gives_not_responding_within_a_bounded_time(self):
        primary = self.spawn('hang', mode='hang', stay=30)
        self.assertEqual(primary.stdout.readline().split()[0], PRIMARY)
        time.sleep(0.3)                   # it is listening (but never runs its event loop)
        second = self.spawn('hang', timeout=2.0)
        outcome, started = second.stdout.readline().split()
        # measured from the moment the launch started claiming, so interpreter start-up
        # under a loaded machine does not count
        elapsed = time.time() - float(started)
        second.wait(10)
        self.assertEqual(outcome, NOT_RESPONDING)
        self.assertGreaterEqual(elapsed, 2.0)
        self.assertLess(elapsed, 2.0 + 1.5)       # the timeout plus one retry step and slack
        self.assertIsNone(primary.poll())         # never killed by the second launch

    def test_a_launch_during_the_primarys_startup_waits_for_it(self):
        # the primary takes the lock, then "loads the model" for 1.5 s before it listens
        holder = self.spawn('slow', mode='hold', stay=1.5)
        self.assertEqual(holder.stdout.readline().split()[0], PRIMARY)
        second = self.spawn('slow', timeout=6.0, stay=0.1)
        # the holder exits after 1.5 s without serving: the waiting launch takes over
        self.assertEqual(self.outcome(second)[0], PRIMARY)

    def test_a_lock_under_another_users_name_or_directory_is_irrelevant(self):
        other = self.env('other-user')
        other['XDG_RUNTIME_DIR'] = tempfile.mkdtemp(dir=self.dir.name)
        holder = self.spawn('', mode='hold', stay=20, env=other)
        self.assertEqual(holder.stdout.readline().split()[0], PRIMARY)
        self.assertEqual(self.outcome(self.spawn('me', timeout=1.0, stay=0.1))[0], PRIMARY)


if __name__ == '__main__':
    unittest.main()
