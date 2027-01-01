# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The Job Object that kills whisper-server.exe with the app (src/whispernib/win_job.py), and its use in
WhisperCppServer.start.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_win_job

kernel32 is a fake; the real behaviour (kill the app, the server dies) is checked by the
Windows MSI workflow's smoke test.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ctypes
import os
import sys
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whispernib import own_server  # noqa: E402
from whispernib import win_job  # noqa: E402
from whispernib import whispercpp_backend as wcpp  # noqa: E402


class Structures(unittest.TestCase):
    @unittest.skipUnless(ctypes.sizeof(ctypes.c_void_p) == 8, '64-bit layout')
    def test_extended_limit_information_has_the_x64_size(self):
        # sizeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION) on x64 Windows is 144; a wrong layout
        # makes SetInformationJobObject fail with ERROR_BAD_LENGTH.
        self.assertEqual(ctypes.sizeof(win_job.JOBOBJECT_BASIC_LIMIT_INFORMATION), 64)
        self.assertEqual(ctypes.sizeof(win_job.JOBOBJECT_EXTENDED_LIMIT_INFORMATION), 144)

    def test_kill_on_close_flag(self):
        info = win_job.kill_on_close_limits()
        self.assertEqual(info.BasicLimitInformation.LimitFlags, 0x2000)


class Binding(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(win_job, '_job', None)
        p.start()
        self.addCleanup(p.stop)
        self.k = mock.Mock()
        self.k.CreateJobObjectW.return_value = 0xABC
        self.k.SetInformationJobObject.return_value = 1
        self.k.AssignProcessToJobObject.return_value = 1
        self.proc = mock.Mock(_handle=0x123)

    def test_non_windows_is_a_no_op(self):
        with mock.patch.object(win_job.sys, 'platform', 'linux'):
            self.assertFalse(win_job.bind_to_app(self.proc))

    def test_binds_into_one_shared_kill_on_close_job(self):
        self.assertTrue(win_job.bind_to_app(self.proc, kernel32=self.k))
        self.assertTrue(win_job.bind_to_app(mock.Mock(_handle=0x456), kernel32=self.k))
        self.k.CreateJobObjectW.assert_called_once_with(None, None)
        job, cls, info_ref, size = self.k.SetInformationJobObject.call_args.args
        self.assertEqual((job, cls), (0xABC, 9))
        self.assertEqual(info_ref._obj.BasicLimitInformation.LimitFlags, win_job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE)
        self.assertEqual(size, ctypes.sizeof(win_job.JOBOBJECT_EXTENDED_LIMIT_INFORMATION))
        self.assertEqual([c.args for c in self.k.AssignProcessToJobObject.call_args_list],
                         [(0xABC, 0x123), (0xABC, 0x456)])

    def test_api_failures_raise_oserror(self):
        self.k.AssignProcessToJobObject.return_value = 0
        with self.assertRaises(OSError):
            win_job.bind_to_app(self.proc, kernel32=self.k)
        self.k.CreateJobObjectW.return_value = 0
        with mock.patch.object(win_job, '_job', None), self.assertRaises(OSError):
            win_job.bind_to_app(self.proc, kernel32=self.k)


class OwnJob(unittest.TestCase):
    """#573: the job of one server."""

    def setUp(self):
        self.k = mock.Mock()
        self.k.CreateJobObjectW.return_value = 0xDEF
        self.k.SetInformationJobObject.return_value = 1
        self.k.AssignProcessToJobObject.return_value = 1
        self.proc = mock.Mock(_handle=0x123)
        self.active = [2, 1, 0]

        def query(_job, cls, ref, _size, _ret):
            self.assertEqual(cls, 1)
            ref._obj.ActiveProcesses = self.active.pop(0) if self.active else 0
            return 1
        self.k.QueryInformationJobObject.side_effect = query

    def test_accounting_has_the_x64_size(self):
        self.assertEqual(ctypes.sizeof(win_job.JOBOBJECT_BASIC_ACCOUNTING_INFORMATION), 48)

    def test_a_new_kill_on_close_job_for_each_server(self):
        self.k.CreateJobObjectW.side_effect = [0x1, 0x2]
        win_job.server_job(self.proc, kernel32=self.k)
        win_job.server_job(mock.Mock(_handle=0x456), kernel32=self.k)
        self.assertEqual([c.args for c in self.k.AssignProcessToJobObject.call_args_list],
                         [(0x1, 0x123), (0x2, 0x456)])

    def test_end_waits_until_no_process_is_left_and_closes_once(self):
        job = win_job.server_job(self.proc, kernel32=self.k)
        self.assertTrue(job.end(5.0))
        self.assertTrue(job.end(5.0))
        self.k.TerminateJobObject.assert_called_once_with(0xDEF, 1)
        self.assertEqual(self.k.QueryInformationJobObject.call_count, 3)
        self.k.CloseHandle.assert_called_once_with(0xDEF)

    def test_end_gives_up_and_still_closes(self):
        self.active = [1] * 1000
        job = win_job.server_job(self.proc, kernel32=self.k)
        self.assertFalse(job.end(0.05))
        self.k.CloseHandle.assert_called_once_with(0xDEF)

    def test_a_refused_assignment_closes_the_job(self):
        self.k.AssignProcessToJobObject.return_value = 0
        with self.assertRaises(OSError):
            win_job.server_job(self.proc, kernel32=self.k)
        self.k.CloseHandle.assert_called_once_with(0xDEF)

    def test_resume(self):
        ntdll = mock.Mock()
        ntdll.NtResumeProcess.return_value = 0
        win_job.resume(self.proc, ntdll=ntdll)
        ntdll.NtResumeProcess.assert_called_once_with(0x123)
        ntdll.NtResumeProcess.return_value = -1073741790
        with self.assertRaisesRegex(OSError, '0xc0000022'):
            win_job.resume(self.proc, ntdll=ntdll)

    def test_no_op_off_windows(self):
        with mock.patch.object(win_job.sys, 'platform', 'linux'):
            self.assertIsNone(win_job.server_job(self.proc))
            self.assertEqual(win_job.start_flags(), 0)
            win_job.resume(self.proc)
        with mock.patch.object(win_job.sys, 'platform', 'win32'):
            self.assertEqual(win_job.start_flags(), 0x4)


class ServerUsesTheJob(unittest.TestCase):
    """WhisperCppServer.start binds the child; a failure is logged, never fatal."""

    def opts(self):
        return wcpp.parse_options({'whispercpp': {'server_path': '/opt/ws', 'model_path': '/m/q8.bin'},
                                   'local': {}, 'common': {}})

    def start(self, bind, **more):
        logs = []
        server = wcpp.WhisperCppServer(self.opts(), popen=mock.Mock(), bind=bind, log=logs.append, **more)
        with mock.patch.object(server, '_wait_ready'), mock.patch.object(wcpp.threading, 'Thread'):
            server.start()
        return server, logs

    def test_bound(self):
        bind = mock.Mock(return_value=True)
        server, logs = self.start(bind)
        bind.assert_called_once_with(server.proc)
        self.assertTrue(server.in_job)
        self.assertEqual(logs, [])

    def test_bind_failure_is_reported_and_the_server_still_used(self):
        server, logs = self.start(mock.Mock(side_effect=OSError('AssignProcessToJobObject failed (error 5)')))
        self.assertFalse(server.in_job)
        self.assertIsNotNone(server.proc)
        self.assertIn('outlive a crash', logs[0])

    def test_in_both_jobs_before_it_runs_and_its_job_ends_with_it(self):
        order = mock.Mock()
        order.bind.return_value = True
        order.contain.return_value = order.job
        order.job.end.return_value = True
        server, logs = self.start(order.bind, contain=order.contain, resume=order.resume)
        self.assertEqual([c[0] for c in order.mock_calls], ['bind', 'contain', 'resume'])
        server.stop()
        order.job.end.assert_called_once()
        self.assertTrue(0 < order.job.end.call_args.args[0] <= 2 * wcpp.STOP_WAIT_S)
        self.assertEqual(logs, [])

    def test_without_a_job_of_its_own_it_runs_all_the_same(self):
        resume = mock.Mock()
        server, logs = self.start(mock.Mock(return_value=True), resume=resume,
                                  contain=mock.Mock(side_effect=OSError('AssignProcessToJobObject failed')))
        resume.assert_called_once_with(server.proc)
        self.assertIn('job of its own', logs[0])

    def test_a_server_that_cannot_be_resumed_is_ended(self):
        popen = mock.Mock()
        popen.return_value.poll.return_value = None
        server = wcpp.WhisperCppServer(self.opts(), popen=popen, bind=mock.Mock(), contain=mock.Mock(),
                                       resume=mock.Mock(side_effect=OSError('NtResumeProcess failed')),
                                       log=lambda _message: None)
        with mock.patch.object(wcpp.threading, 'Thread'), self.assertRaises(wcpp.NotStarted):
            server.start()
        popen.return_value.terminate.assert_called_once_with()
        self.assertIsNone(server.proc)


RealThread = threading.Thread
A_POINTS = ['spawned', 'bind', 'contain', 'resume', 'thread', 'end']       # the thread that starts
B_POINTS = ['give_up', 'end_children', 'terminate', 'job_end', 'end']      # the thread that closes


class Steps:
    """Holds the threads 'A' and 'B' at a named step each, until they are sent on."""

    def __init__(self):
        self.cond = threading.Condition()
        self.target, self.at = {}, {}

    def hit(self, name):
        who = threading.current_thread().name
        with self.cond:
            if self.target.get(who) != name:
                return
            self.at[who] = name
            self.cond.notify_all()
            self.cond.wait_for(lambda: self.target.get(who) != name, 5)

    def send(self, who, name):
        with self.cond:
            self.target[who] = name
            self.cond.notify_all()

    def run_to(self, thread, name):
        """Whether `thread` came to `name` (not when it ended without: then the order cannot happen)."""
        who = thread.name
        self.send(who, name)
        with self.cond:
            for _ in range(1000):           # a thread that ends notifies nobody: looked at every 5 ms
                if self.cond.wait_for(lambda: self.at.get(who) == name, 0.005) or not thread.is_alive():
                    break
            return self.at.get(who) == name


class World:
    """Stand-ins: a script that starts one server as soon as it runs, its job, and OwnServer."""

    def __init__(self):
        self.steps, self.processes, self.jobs = Steps(), [], []

    def process(self, script=True):
        world = self

        class Process:
            def __init__(self):
                self.state, self.job, self.children, self.stdout = ('suspended' if script else 'running'), None, [], None
                self.pid = self._handle = len(world.processes) + 1
                world.processes.append(self)

            def poll(self):
                return 1 if self.state == 'dead' else None

            def terminate(self):
                world.steps.hit('terminate')
                self.state = 'dead'

            kill = terminate

            def wait(self, timeout=None):
                return 1

        return Process()

    def spawn(self, _popen, _cmd, **_kwargs):
        process = self.process()
        self.steps.hit('spawned')
        return process

    def bind(self, _process):
        self.steps.hit('bind')
        return True

    def contain(self, process):
        self.steps.hit('contain')
        if process.state == 'dead':
            raise OSError('AssignProcessToJobObject failed (error 5)')
        world = self

        class Job:
            def __init__(self):
                self.processes, self.open = [process], True

            def end(self, _wait_s):
                world.steps.hit('job_end')
                for p in self.processes:
                    p.state = 'dead'
                self.open = False
                return True

        process.job = Job()
        self.jobs.append(process.job)
        return process.job

    def resume(self, process):
        self.steps.hit('resume')
        if process.state != 'suspended':
            raise OSError('NtResumeProcess failed')
        process.state = 'running'
        child = self.process(script=False)
        process.children.append(child)
        if process.job is not None:
            process.job.processes.append(child)

    def own_server(self, process):
        steps = self.steps

        class Own:
            def give_up(self):
                steps.hit('give_up')

            def end_children(self):
                steps.hit('end_children')
                found = [c for c in process.children if c.state != 'dead']
                for c in found:
                    c.state = 'dead'
                return found

        return Own()


class StopWhileStarting(unittest.TestCase):
    """#573: close() calls stop() on another thread between each two steps of start()."""

    def order(self, first, b_stop, then):
        """A runs to `first`; B to `b_stop`; A to `then`; B to its end; A to its end. Returns what is left,
        or None when the order cannot happen."""
        world = World()
        server = wcpp.WhisperCppServer(ServerUsesTheJob.opts(None), popen=None, spawn=world.spawn,
                                       bind=world.bind, contain=world.contain, resume=world.resume,
                                       log=lambda _message: None)
        closed = threading.Event()

        def wait_ready(_t0, _abort_if=None):
            if closed.is_set():
                server.stop()
                raise wcpp.EarlyRestart()

        def start():
            try:
                server.start()
            except wcpp.WhisperCppError:
                pass
            except wcpp.EarlyRestart:
                pass
            if closed.is_set():
                server.stop()           # as WhisperCppBackend._launch does

        def close():
            closed.set()
            server.stop()

        def no_thread(*_args, **_kwargs):
            world.steps.hit('thread')
            return mock.Mock()

        a, b = RealThread(target=start, name='A'), RealThread(target=close, name='B')
        with mock.patch.object(own_server, 'OwnServer', world.own_server), \
                mock.patch.object(own_server, 'end_for_good', lambda *_: []), \
                mock.patch.object(wcpp.threading, 'Thread', no_thread), \
                mock.patch.object(server, '_wait_ready', wait_ready), \
                mock.patch.object(wcpp, 'free_port', lambda: 5555):
            world.steps.send('A', first)
            world.steps.send('B', b_stop)
            a.start()
            reached = first == 'end' or world.steps.run_to(a, first)
            b.start()
            reached &= b_stop == 'end' or world.steps.run_to(b, b_stop)
            if b_stop == 'end':
                b.join(5)
            reached &= then == 'end' or world.steps.run_to(a, then)
            world.steps.send('B', None)
            b.join(5)
            world.steps.send('A', None)
            a.join(5)
        self.assertFalse(a.is_alive() or b.is_alive(), 'a thread hangs')
        if not reached:
            return None
        return (sum(p.state != 'dead' for p in world.processes), sum(j.open for j in world.jobs),
                server._job is not None)

    def test_no_order_leaves_a_process_or_an_open_job(self):
        happened, left = 0, []
        for i, first in enumerate(A_POINTS):
            for b_stop in B_POINTS:
                for then in A_POINTS[i:]:
                    if then == first and b_stop == 'end' and then != 'end':
                        continue
                    result = self.order(first, b_stop, then)
                    if result is None:
                        continue
                    happened += 1
                    if result != (0, 0, False):
                        left.append((first, b_stop, then, result))
        self.assertEqual(left, [])
        self.assertGreater(happened, 30, 'the orders were not run')


class StopWaits(unittest.TestCase):
    def test_one_end_time_for_all_the_waits(self):
        # #340: a server in a driver call does not end, also not when killed
        clock = [100.0]
        proc, job = mock.Mock(pid=1), mock.Mock()
        proc.poll.return_value = None

        def never(timeout):
            clock[0] += timeout
            raise wcpp.subprocess.TimeoutExpired('whisper-server', timeout)
        proc.wait.side_effect = never
        server = wcpp.WhisperCppServer(ServerUsesTheJob.opts(None), log=lambda _message: None)
        server.proc, server._job = proc, job
        with mock.patch.object(wcpp.time, 'monotonic', lambda: clock[0]):
            server.stop()
        job.end.assert_called_once_with(0.0)


if __name__ == '__main__':
    unittest.main()
