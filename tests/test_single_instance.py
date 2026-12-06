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

import correction_ipc  # noqa: E402
import single_instance  # noqa: E402
from single_instance import NOT_RESPONDING, PRIMARY, WOKE  # noqa: E402

HELPER = os.path.join(REPO, 'tests', 'single_instance_helper.py')
POSIX = os.name == 'posix'


# --------------------------------------------------------------------------------------------
# where the lock lives
# --------------------------------------------------------------------------------------------

@unittest.skipUnless(POSIX, 'the POSIX path rule')
class InstancePathSpec(unittest.TestCase):
    """Round 2, B1/m1: the lock and the socket are a function of the uid alone."""

    def passwd_dir(self):
        import pwd
        return os.path.join(pwd.getpwuid(os.getuid()).pw_dir, '.config', 'WhisperWriter')

    def test_lock_and_socket_sit_together_under_the_passwd_home_whatever_the_environment(self):
        want_dir = self.passwd_dir()
        uid = os.getuid()
        results = set()
        for env in ({}, {'XDG_RUNTIME_DIR': '/run/user/%d' % uid},
                    {'HOME': '/elsewhere', 'TMPDIR': '/var/tmp', 'APPDATA': '/x',
                     'XDG_RUNTIME_DIR': '/tmp'}):
            results.add((correction_ipc.ipc_name(environ=env, platform='linux'),
                         single_instance.lock_path(environ=env)))
        self.assertEqual(len(results), 1, results)
        (sock, lock), = results
        self.assertEqual(sock, os.path.join(want_dir, f'whisperwriter-{uid}.sock'))
        self.assertEqual(lock, os.path.join(want_dir, f'whisperwriter-{uid}.lock'))

    def test_another_uid_has_its_own_lock_and_socket(self):
        mine = correction_ipc.posix_paths(1000, '/home/a')
        theirs = correction_ipc.posix_paths(1001, '/home/b')
        self.assertTrue(set(mine).isdisjoint(theirs))
        # even with a shared home directory the uid keeps them apart
        self.assertTrue(set(mine).isdisjoint(correction_ipc.posix_paths(1001, '/home/a')))

    def test_the_socket_is_an_absolute_path_so_tmpdir_cannot_move_it(self):
        self.assertTrue(os.path.isabs(correction_ipc.ipc_name(environ={}, platform='linux')))

    def test_a_home_too_long_for_a_unix_socket_falls_back_to_the_users_run_dir(self):
        home = '/h/' + 'x' * 120
        run = '/run/user/1000'
        sock, lock = correction_ipc.posix_paths(1000, home, run_dir_ok=lambda d: d == run)
        self.assertEqual(sock, run + '/whisperwriter-1000.sock')
        self.assertEqual(lock, home + '/.config/WhisperWriter/whisperwriter-1000.lock')
        # nothing usable: a bare name (Qt's temp dir), the documented last resort
        sock, _ = correction_ipc.posix_paths(1000, home, run_dir_ok=lambda d: False)
        self.assertEqual(sock, 'whisperwriter-1000')

    def test_the_longest_socket_path_qt_accepts_is_used_as_the_bound(self):
        # measured with PySide6 6.12.1: 106 bytes listen, 107 "Name error"
        self.assertEqual(correction_ipc.MAX_SOCKET_PATH, 106)
        home = '/h/' + 'y' * (106 - len('/h/') - len('/.config/WhisperWriter/whisperwriter-7.sock'))
        sock, _ = correction_ipc.posix_paths(7, home, run_dir_ok=lambda d: False)
        self.assertEqual(len(sock.encode()), 106)
        self.assertTrue(os.path.isabs(sock))

    def test_the_test_override_is_a_socket_path_with_its_lock_beside_it(self):
        env = {'WHISPERWRITER_IPC_NAME': '/tmp/t/ww'}
        self.assertEqual(correction_ipc.ipc_name(environ=env), '/tmp/t/ww')
        self.assertEqual(single_instance.lock_path(environ=env), '/tmp/t/ww.lock')

    def test_run_dir_is_usable_only_when_ours_and_private(self):
        with tempfile.TemporaryDirectory() as d:
            os.chmod(d, 0o700)
            self.assertTrue(correction_ipc.run_dir_usable(d))
            os.chmod(d, 0o755)
            self.assertFalse(correction_ipc.run_dir_usable(d))
        self.assertFalse(correction_ipc.run_dir_usable('/nonexistent/run/user/1'))


class WindowsNameSpec(unittest.TestCase):
    def test_the_user_comes_from_the_token_not_the_environment(self):
        with mock.patch.object(correction_ipc, 'windows_user', return_value='alice'):
            name = correction_ipc.ipc_name(environ={'USERNAME': 'mallory'}, platform='win32')
        self.assertEqual(name, 'whisperwriter-alice')
        self.assertEqual(single_instance.mutex_name(name), 'Local\\whisperwriter-alice')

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
        env = {'WHISPERWRITER_IPC_NAME': 'ww-n'}
        lock = single_instance.make_lock(platform='win32', environ=env, kernel32=k)
        self.assertIsInstance(lock, single_instance.WindowsMutex)
        self.assertEqual(lock.name, 'Local\\ww-n')
        env = {'WHISPERWRITER_IPC_NAME': '/tmp/somewhere/ww-n'}
        lock = single_instance.make_lock(platform='linux', environ=env)
        self.assertIsInstance(lock, single_instance.PosixLock)
        self.assertEqual(lock.path, '/tmp/somewhere/ww-n.lock')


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
        # The test identity: an absolute socket path, with the lock beside it. The lock and
        # socket never depend on XDG_RUNTIME_DIR, TMPDIR or HOME (InstancePathSpec, and the
        # environment-variation test below).
        env['WHISPERWRITER_IPC_NAME'] = os.path.join(self.dir.name, f'ww-{tag}')
        env['QT_QPA_PLATFORM'] = 'offscreen'
        return env

    def spawn(self, tag, mode='serve', timeout=5.0, stay=3.0, start_at=0.0, env=None,
              delay=0.0):
        p = subprocess.Popen(
            [sys.executable, HELPER, '--mode', mode, '--timeout', str(timeout),
             '--stay', str(stay), '--start-at', repr(start_at), '--delay', str(delay)],
            env=env or self.env(tag), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True)
        self.procs.append(p)
        return p

    @staticmethod
    def outcome(p, wait=30):
        """[outcome, claim start (epoch s), spin entered (epoch s)]"""
        line = p.stdout.readline().split()
        p.wait(wait)
        return line

    # The race is proven, not assumed: every helper must have been spinning before the start
    # instant, and the two claims of a pair must start within RACE_SKEW_S of each other.
    # Measured on this machine under load from sibling test suites: max 38.9 ms, median 4.9 ms
    # over 40 pairs; unloaded, max 7.3 ms, median 0.3 ms. A batch that misses either bound is
    # run again (up to RACE_RETRIES times); a wrong outcome is never retried.
    RACE_SKEW_S = 0.050
    RACE_RETRIES = 3

    def run_race_batch(self, first, batch):
        start_at = time.time() + 1.5          # after both have imported PySide6
        running = []
        for i in range(first, first + batch):
            env = self.env(f'race{i}-{start_at:.3f}')
            running.append((self.spawn('', start_at=start_at, env=env),
                            self.spawn('', start_at=start_at, env=env)))
        skews, late = [], 0
        for i, (a, b) in enumerate(running, start=first):
            (oa, ta, sa), (ob, tb, sb) = self.outcome(a), self.outcome(b)
            self.assertEqual(sorted([oa, ob]), sorted([PRIMARY, WOKE]), f'pair {i}')
            late += sum(float(s) >= start_at for s in (sa, sb))
            skews.append(abs(float(ta) - float(tb)))
        return skews, late

    def test_raced_launch_pairs_always_end_with_exactly_one_primary(self):
        pairs, batch = 40, 8
        all_skews, reruns = [], 0
        for first in range(0, pairs, batch):
            for attempt in range(self.RACE_RETRIES + 1):
                skews, late = self.run_race_batch(first, batch)
                if late == 0 and max(skews) <= self.RACE_SKEW_S:
                    all_skews += skews
                    break
                reruns += 1
            else:
                self.fail(f'batch {first}: no run raced within {self.RACE_SKEW_S * 1000:.0f} ms '
                          f'with every helper spinning before the start (last: {late} late, '
                          f'max skew {max(skews) * 1000:.1f} ms)')
        all_skews.sort()
        print(f'\n  {pairs} raced pairs, claim start skew: max {all_skews[-1] * 1000:.1f} ms, '
              f'median {all_skews[len(all_skews) // 2] * 1000:.1f} ms; batches rerun: {reruns}',
              file=sys.stderr)

    def test_a_sigkilled_holder_does_not_block_the_next_launch(self):
        holder = self.spawn('kill', mode='hold', stay=60)
        self.assertEqual(holder.stdout.readline().split()[0], PRIMARY)
        # control: while it lives, a launch cannot become primary (it holds, never answers)
        self.assertEqual(self.outcome(self.spawn('kill', timeout=1.0))[0], NOT_RESPONDING)
        os.kill(holder.pid, signal.SIGKILL)
        holder.wait(5)
        nxt = self.spawn('kill', timeout=5.0, stay=0.1)
        outcome, started, _ = nxt.stdout.readline().split()
        elapsed = time.time() - float(started)
        nxt.wait(10)
        self.assertEqual(outcome, PRIMARY)
        self.assertLess(elapsed, 1.0)             # at once: the kernel dropped the dead lock

    def test_a_hung_primary_gives_not_responding_within_a_bounded_time(self):
        primary = self.spawn('hang', mode='hang', stay=30)
        self.assertEqual(primary.stdout.readline().split()[0], PRIMARY)
        time.sleep(0.3)                   # it is listening (but never runs its event loop)
        second = self.spawn('hang', timeout=2.0)
        outcome, started, _ = second.stdout.readline().split()
        # measured from the moment the launch started claiming, so interpreter start-up
        # under a loaded machine does not count
        elapsed = time.time() - float(started)
        second.wait(10)
        self.assertEqual(outcome, NOT_RESPONDING)
        self.assertGreaterEqual(elapsed, 2.0)
        self.assertLess(elapsed, 2.0 + 1.5)       # the timeout plus one retry step and slack
        self.assertIsNone(primary.poll())         # never killed by the second launch

    def test_a_holder_that_exits_without_serving_hands_the_lock_to_the_waiting_launch(self):
        # restart / update hand-over: the holder never listens and exits after 1.5 s
        holder = self.spawn('handover', mode='hold', stay=1.5)
        self.assertEqual(holder.stdout.readline().split()[0], PRIMARY)
        second = self.spawn('handover', timeout=6.0, stay=0.1)
        self.assertEqual(self.outcome(second)[0], PRIMARY)

    def test_a_primary_that_listens_only_after_its_startup_is_woken_not_reported_hung(self):
        # the primary takes the lock, "loads the model" for 1.5 s with no socket, then serves
        primary = self.spawn('late', mode='serve', delay=1.5, stay=4.0)
        self.assertEqual(primary.stdout.readline().split()[0], PRIMARY)
        t0 = time.monotonic()
        second = self.spawn('late', timeout=8.0)
        self.assertEqual(self.outcome(second)[0], WOKE)
        self.assertLess(time.monotonic() - t0, 8.0)
        self.assertIsNone(primary.poll())

    def test_the_environment_does_not_change_the_lock_or_the_socket(self):
        # B1 / m1: one launch with XDG_RUNTIME_DIR and the usual TMPDIR, the other without
        # XDG_RUNTIME_DIR and with another TMPDIR and HOME: one primary, the other woken.
        first = self.env('envvar')
        first['XDG_RUNTIME_DIR'] = tempfile.mkdtemp(dir=self.dir.name)
        second = self.env('envvar')
        second.pop('XDG_RUNTIME_DIR', None)
        second['TMPDIR'] = tempfile.mkdtemp(dir=self.dir.name)
        second['HOME'] = tempfile.mkdtemp(dir=self.dir.name)
        primary = self.spawn('', mode='serve', stay=4.0, env=first)
        self.assertEqual(primary.stdout.readline().split()[0], PRIMARY)
        self.assertEqual(self.outcome(self.spawn('', timeout=5.0, env=second))[0], WOKE)
        # and raced, both ways round
        for envs in ((first, second), (second, first)):
            start_at = time.time() + 1.5
            tags = [dict(e, WHISPERWRITER_IPC_NAME=e['WHISPERWRITER_IPC_NAME'] + f'-{start_at:.3f}')
                    for e in envs]
            a = self.spawn('', start_at=start_at, env=tags[0])
            b = self.spawn('', start_at=start_at, env=tags[1])
            self.assertEqual(sorted([self.outcome(a)[0], self.outcome(b)[0]]),
                             sorted([PRIMARY, WOKE]))


if __name__ == '__main__':
    unittest.main()
