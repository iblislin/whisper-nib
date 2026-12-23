# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The Linux guard that kills whisper-server with the app (src/whisperwriter/pdeathsig.py), and its use in
WhisperCppServer.start.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_pdeathsig

The Linux cases use real processes through tests/pdeathsig_helper.py and kill only the pids
that helper printed or this test started.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import signal
import subprocess
import sys
import time
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import pdeathsig  # noqa: E402
from whisperwriter import whispercpp_backend as wcpp  # noqa: E402

HELPER = os.path.join(REPO, 'tests', 'pdeathsig_helper.py')
LINUX = unittest.skipUnless(sys.platform.startswith('linux'), 'PR_SET_PDEATHSIG is Linux only')


def state_of(pid):
    """The /proc state letter of a pid, or None when it is gone; 'Z' is dead but unreaped."""
    try:
        with open(f'/proc/{pid}/stat') as f:
            return f.read().rsplit(')', 1)[1].split()[0]
    except (FileNotFoundError, ProcessLookupError):
        return None


def is_dead(pid):
    return state_of(pid) in (None, 'Z')


def wait_dead(pid, timeout):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if is_dead(pid):
            return True
        time.sleep(0.05)
    return is_dead(pid)


@LINUX
class RealProcesses(unittest.TestCase):
    def launch(self, mode):
        parent = subprocess.Popen([sys.executable, HELPER, mode], stdout=subprocess.PIPE, text=True)
        self.addCleanup(self.reap, parent)
        child = int(parent.stdout.readline())
        self.addCleanup(self.kill, child)
        return parent, child

    @staticmethod
    def kill(pid):
        if not is_dead(pid):
            os.kill(pid, signal.SIGKILL)

    @staticmethod
    def reap(proc):
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        proc.stdout.close()

    def test_child_dies_when_the_parent_is_sigkilled(self):
        parent, child = self.launch('spawn')
        self.assertFalse(is_dead(child))
        parent.kill()
        parent.wait()
        self.assertTrue(wait_dead(child, 5), 'the child outlived a SIGKILLed parent')

    def test_a_child_that_does_not_react_to_sigterm_dies_too(self):
        # whisper-server in the middle of a request: it looks at SIGTERM only afterwards (#270)
        parent, child = self.launch('busy')
        os.kill(child, signal.SIGTERM)
        self.assertFalse(wait_dead(child, 0.5), 'SIGTERM ended the child; the test cannot tell')
        parent.kill()
        parent.wait()
        self.assertTrue(wait_dead(child, 5), 'a busy child outlived a SIGKILLed parent')

    def test_child_outlives_the_thread_that_started_it(self):
        parent, child = self.launch('spawn')
        time.sleep(0.5)   # the helper's worker thread ended before it printed the pid
        self.assertIsNone(parent.poll())
        self.assertFalse(is_dead(child), 'the child died with the thread that forked it')

    def test_control_without_the_guard_the_child_survives_a_sigkill(self):
        # proves test_child_dies_... can fail: the same helper, no guard
        parent, child = self.launch('plain')
        parent.kill()
        parent.wait()
        self.assertFalse(wait_dead(child, 1.0), 'an unguarded child died; the test cannot tell')

    def test_why_the_spawner_thread_exists_naive_pdeathsig_dies_with_the_thread(self):
        parent, child = self.launch('naive')
        self.assertIsNone(parent.poll())   # the app is still running ...
        self.assertTrue(wait_dead(child, 5), 'PDEATHSIG did not follow the forking thread')

    def test_normal_stop_is_unchanged(self):
        code = 'print("up", flush=True); import time; time.sleep(120)'
        proc = pdeathsig.spawn(subprocess.Popen, [sys.executable, '-c', code],
                               stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.addCleanup(proc.stdout.close)
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        self.assertEqual(proc.stdout.readline().strip(), b'up')
        self.assertIsNone(proc.poll())
        proc.terminate()
        self.assertEqual(proc.wait(timeout=5), -signal.SIGTERM)

    def test_a_missing_binary_raises_oserror_to_the_caller(self):
        with self.assertRaises(FileNotFoundError):
            pdeathsig.spawn(subprocess.Popen, ['/nonexistent/whisper-server'])

    def test_a_failed_spawn_does_not_wedge_the_spawner(self):
        with self.assertRaises(OSError):
            pdeathsig.spawn(subprocess.Popen, ['/nonexistent/whisper-server'])
        proc = pdeathsig.spawn(subprocess.Popen, ['true'])
        self.assertEqual(proc.wait(timeout=5), 0)


class RaceGuard(unittest.TestCase):
    """The parent may be gone before prctl runs; the child then exits instead of lingering."""

    def run_preexec(self, ppid, parent_pid=100, prctl_result=0, **over):
        prctl = mock.Mock(return_value=prctl_result)
        exit_ = mock.Mock()
        pdeathsig.make_preexec(parent_pid, prctl=prctl, getppid=lambda: ppid, exit_=exit_,
                               **over)()
        return prctl, exit_

    def test_nice_is_set_for_the_child_itself_when_asked(self):
        setpriority = mock.Mock()
        self.run_preexec(ppid=100, nice=10, setpriority=setpriority)
        setpriority.assert_called_once_with(0, 0, 10)      # PRIO_PROCESS, this process, nice 10

    def test_nice_is_set_even_when_prctl_fails(self):
        setpriority = mock.Mock()
        self.run_preexec(ppid=100, prctl_result=-1, nice=10, setpriority=setpriority)
        setpriority.assert_called_once_with(0, 0, 10)

    def test_no_nice_is_asked_by_default(self):
        setpriority = mock.Mock()
        self.run_preexec(ppid=100, setpriority=setpriority)
        setpriority.assert_not_called()

    def test_a_refused_nice_does_not_stop_the_child(self):
        prctl, _exit = self.run_preexec(ppid=100, nice=10,
                                        setpriority=mock.Mock(side_effect=PermissionError))
        prctl.assert_called_once()

    @LINUX
    def test_requests_sigkill_on_parent_death(self):
        prctl, exit_ = self.run_preexec(ppid=100)
        prctl.assert_called_once_with(pdeathsig.PR_SET_PDEATHSIG, int(signal.SIGKILL), 0, 0, 0)
        exit_.assert_not_called()

    def test_reparented_before_the_call_exits(self):
        _, exit_ = self.run_preexec(ppid=1)
        exit_.assert_called_once_with(1)

    def test_prctl_failure_is_not_fatal(self):
        _, exit_ = self.run_preexec(ppid=1, prctl_result=-1)
        exit_.assert_not_called()

    def test_constant_matches_linux(self):
        self.assertEqual(pdeathsig.PR_SET_PDEATHSIG, 1)


class OtherPlatforms(unittest.TestCase):
    def test_spawn_is_a_plain_call_off_linux(self):
        for platform in ('win32', 'darwin'):
            popen = mock.Mock(return_value='proc')
            with mock.patch.object(pdeathsig.sys, 'platform', platform):
                self.assertEqual(pdeathsig.spawn(popen, ['x'], stdin=1), 'proc')
            popen.assert_called_once_with(['x'], stdin=1)   # no preexec_fn: Windows rejects it

    def test_child_nice_is_not_a_popen_argument_off_linux(self):
        popen = mock.Mock(return_value='proc')
        with mock.patch.object(pdeathsig.sys, 'platform', 'win32'):
            pdeathsig.spawn(popen, ['x'], child_nice=10)
        popen.assert_called_once_with(['x'])


class NiceThroughSpawn(unittest.TestCase):
    def test_spawn_gives_the_nice_to_the_preexec(self):
        popen = mock.Mock(return_value='proc')
        with mock.patch.object(pdeathsig.sys, 'platform', 'linux'), \
                mock.patch.object(pdeathsig, 'make_preexec', return_value='pre') as make:
            pdeathsig.spawn(popen, ['x'], child_nice=10)
        make.assert_called_once_with(os.getpid(), nice=10)
        popen.assert_called_once_with(['x'], preexec_fn='pre')

    def test_no_nice_asked_is_what_it_was(self):
        popen = mock.Mock(return_value='proc')
        with mock.patch.object(pdeathsig.sys, 'platform', 'linux'), \
                mock.patch.object(pdeathsig, 'make_preexec', return_value='pre') as make:
            pdeathsig.spawn(popen, ['x'])
        make.assert_called_once_with(os.getpid(), nice=None)


class ServerUsesTheGuard(unittest.TestCase):
    def opts(self):
        return wcpp.parse_options({'whispercpp': {'server_path': '/opt/ws', 'model_path': '/m/q8.bin'},
                                   'local': {}, 'common': {}})

    def test_start_goes_through_spawn(self):
        spawn = mock.Mock(return_value=mock.Mock())
        popen = mock.Mock()
        server = wcpp.WhisperCppServer(self.opts(), popen=popen, spawn=spawn, bind=mock.Mock(return_value=False))
        with mock.patch.object(server, '_wait_ready'), mock.patch.object(wcpp.threading, 'Thread'):
            server.start()
        self.assertIs(spawn.call_args.args[0], popen)
        self.assertIs(server.proc, spawn.return_value)

    def test_default_is_the_guard(self):
        server = wcpp.WhisperCppServer(self.opts())
        self.assertIs(server._spawn, pdeathsig.spawn)


if __name__ == '__main__':
    unittest.main()
