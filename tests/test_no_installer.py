# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A test process refuses to start the real installer (tests/no_installer.py), and an updater's controller
ends with its test (tests/updater_support.py).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_no_installer
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import contextlib
import importlib
import io
import subprocess
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

import no_installer  # noqa: E402
from updater_support import JOIN_S, end_controller, worker_ends  # noqa: E402
from wait_support import wait_for, wait_out_timers  # noqa: E402
from whisperwriter import run_as_admin, update_ui, updater  # noqa: E402

MSIEXEC = r'C:\Windows\System32\msiexec.exe'
ARGV = [MSIEXEC, '/i', 'a.msi']


class TheRealStart(unittest.TestCase):
    def refused(self, start, *args, **kwargs):
        with self.assertRaises(no_installer.InstallerRefused) as caught:
            start(*args, **kwargs)
        self.assertIn(f'this is a test process (pid {os.getpid()}', str(caught.exception))
        self.assertIn('msiexec', str(caught.exception).lower())

    def shell(self):
        """The real class of the Windows calls, which can be made on Windows only."""
        return object.__new__(run_as_admin._Win32)

    def test_the_updaters_own_start_is_refused(self):
        self.refused(updater.launch_installer, ARGV)

    def test_the_start_with_elevation_is_refused(self):
        self.refused(updater.launch_installer, ARGV, elevate=True, system=self.shell())
        shell = self.shell()
        shell._c = shell._w = None                  # what run_elevated reads first
        self.refused(shell.run_elevated, 'msiexec', '/i a.msi')

    def test_every_way_to_name_it(self):
        for args, more in ((ARGV, {}), (('MSIEXEC', '/i'), {}), ('msiexec /i a.msi', {}),
                           (f'"{MSIEXEC}" /i a.msi', {}), (['x'], {'executable': MSIEXEC})):
            with self.subTest(args=args):
                self.refused(subprocess.Popen, args, **more)
        self.refused(subprocess.run, ARGV)

    def test_other_programs_start(self):
        done = subprocess.run([sys.executable, '-c', 'print("msiexec")'], capture_output=True, text=True)
        self.assertEqual(done.stdout.strip(), 'msiexec')

    def test_stand_ins_go_on_working(self):
        popen = mock.Mock(return_value=SimpleNamespace(pid=7))
        self.assertEqual(updater.launch_installer(ARGV, popen=popen).pid, 7)
        system = SimpleNamespace(shell_execute=mock.Mock())
        updater.launch_installer(ARGV, elevate=True, system=system)
        system.shell_execute.assert_called_once()

    def test_the_end_of_a_patch_takes_nothing_away(self):
        for owner, name in ((subprocess, 'Popen'), (subprocess.Popen, '__init__'),
                            (updater, 'launch_installer'), (run_as_admin, '_Win32'),
                            (run_as_admin._Win32, '_shell_execute')):
            with self.subTest(name), mock.patch.object(owner, name):
                pass
            self.refused(updater.launch_installer, ARGV)
            self.refused(updater.launch_installer, ARGV, elevate=True, system=self.shell())

    def test_a_second_import_of_the_shell_module_is_refused_too(self):
        with mock.patch.dict(sys.modules):
            del sys.modules['whisperwriter.run_as_admin']
            again = importlib.import_module('whisperwriter.run_as_admin')
            self.assertIsNot(again, run_as_admin)
            self.refused(object.__new__(again._Win32).shell_execute, MSIEXEC)
        # import_module also set the attribute of the package
        sys.modules['whisperwriter'].run_as_admin = run_as_admin

    def test_installing_it_twice_wraps_once(self):
        before = subprocess.Popen.__init__, run_as_admin._Win32._shell_execute, list(sys.meta_path)
        no_installer.install()
        self.assertEqual(before, (subprocess.Popen.__init__, run_as_admin._Win32._shell_execute,
                                  list(sys.meta_path)))


class TheControllerEndsWithItsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.did = []
        self.ctl = update_ui.UpdateController(
            lambda _t, m: self.did.append(m), lambda: self.did.append('quit'), auto_check=False,
            upd=SimpleNamespace(installed='1'), updates_dir=tmp.name,
            prepare_exit=lambda: self.did.append('release'))
        self.ctl.pending = SimpleNamespace(version='2')
        self.folder = tmp.name

    def begin(self):
        """Up to the worker's question, which nobody has answered yet."""
        self.ctl._phase = update_ui.INSTALLING
        asked = threading.Event()
        send = self.ctl._relay.send
        self.ctl._relay.send = lambda name, *args: (send(name, *args),
                                                    name == '_releaseAsked' and asked.set())
        for name, value in (('installer_present', lambda *_a: True),
                            ('installer_needs_elevation', lambda: False),
                            ('launch_installer', lambda *_a, **_k: self.did.append('msiexec'))):
            patch = mock.patch.object(updater, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch('whisperwriter.app_paths.log_dir', return_value=self.folder)
        patch.start()
        self.addCleanup(patch.stop)
        with contextlib.redirect_stdout(io.StringIO()):
            self.ctl.install('/x/a.msi')
            self.assertTrue(asked.wait(20))

    def workers(self):
        return [t for t in threading.enumerate() if isinstance(t, updater.Worker)]

    def test_a_worker_that_waits_for_the_release_ends_and_releases_nothing(self):
        self.begin()
        self.assertEqual(len(self.workers()), 1, 'control: it waits')
        with contextlib.redirect_stdout(io.StringIO()):
            end_controller(self.ctl)
            self.assertEqual(self.workers(), [])
            wait_out_timers(self, 50)
        self.assertEqual(self.did, [])

    def test_control_without_the_helper_the_next_event_loop_goes_on_with_it(self):
        self.begin()
        self.addCleanup(end_controller, self.ctl)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertTrue(wait_for(lambda: 'quit' in self.did))
        self.assertEqual(self.did, ['release', 'msiexec', 'quit'])

    def test_it_ends_before_the_stand_ins_when_the_test_fails(self):
        self.addCleanup(end_controller, self.ctl)
        with self.assertRaisesRegex(AssertionError, 'the test failed'):
            with worker_ends(self.ctl):
                self.begin()
                raise AssertionError('the test failed')
        self.assertEqual(self.workers(), [])

    def test_what_the_worker_reported_is_not_delivered_later(self):
        """Else a controller that is still there would begin the installation again."""
        self.addCleanup(end_controller, self.ctl)
        reported = []
        self.ctl._installEnded.connect(lambda *_a: reported.append(1))
        with worker_ends(self.ctl):
            self.begin()
        with contextlib.redirect_stdout(io.StringIO()):
            wait_out_timers(self, 50)
        self.assertEqual((reported, self.did), ([], []))

    def test_a_worker_that_does_not_end_is_a_failure(self):
        gate = threading.Event()
        worker = updater.Worker(gate.wait, lambda *_a: None)
        worker.start()
        self.addCleanup(end_controller, self.ctl)
        self.addCleanup(worker.join, JOIN_S)
        self.addCleanup(gate.set)
        with mock.patch('updater_support.JOIN_S', 0.05), self.assertRaisesRegex(AssertionError, 'still runs'):
            with worker_ends(self.ctl):
                pass


if __name__ == '__main__':
    unittest.main()
