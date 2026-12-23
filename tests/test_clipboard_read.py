# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""read_clipboard_for_restore: never block the GUI thread on the clipboard (2026-10-23).

Run: DISPLAY=${DISPLAY:-:0} QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_clipboard_read
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from PySide6.QtWidgets import QApplication  # noqa: E402

from fake_loan import FakeLoan  # noqa: E402
from fake_x11_clipboard import NoX11Clipboard  # noqa: E402
from whisperwriter import input_simulation  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)


class ReadClipboardTests(unittest.TestCase):
    def setUp(self):
        # nothing but text is there (#257), and the clipboard of whoever runs this is not looked at
        patch = mock.patch.object(input_simulation.x11_clipboard, 'read', lambda seconds: None)
        patch.start()
        self.addCleanup(patch.stop)

    def test_own_clipboard_is_read_from_qt_without_running_xclip(self):
        # The deadlock: Qt owned the clipboard and the GUI thread was waiting on xclip.
        fake = mock.Mock()
        fake.ownsClipboard.return_value = True
        fake.text.return_value = 'qt owned text'
        with mock.patch.object(QApplication, 'clipboard', return_value=fake), \
                mock.patch.object(input_simulation.subprocess, 'run') as run:
            self.assertEqual(input_simulation.read_clipboard_for_restore(), 'qt owned text')
            run.assert_not_called()

    def test_a_silent_owner_times_out_instead_of_hanging(self):
        def hang(*a, **k):
            raise subprocess.TimeoutExpired(cmd=a[0], timeout=k.get('timeout'))
        with mock.patch.object(input_simulation.subprocess, 'run', side_effect=hang) as run:
            self.assertIsNone(input_simulation.read_clipboard_for_restore())
            self.assertEqual(run.call_args.kwargs['timeout'], input_simulation.CLIPBOARD_READ_TIMEOUT_S)

    def test_text_is_read_through_xclip(self):
        done = subprocess.CompletedProcess(['xclip'], 0, stdout='剪貼簿 text'.encode(), stderr=b'')
        with mock.patch.object(input_simulation.subprocess, 'run', return_value=done):
            self.assertEqual(input_simulation.read_clipboard_for_restore(), '剪貼簿 text')

    def test_non_text_clipboard_is_not_restored(self):
        png = subprocess.CompletedProcess(['xclip'], 0, stdout=b'\x89PNG\r\n', stderr=b'')
        with mock.patch.object(input_simulation.subprocess, 'run', return_value=png):
            self.assertIsNone(input_simulation.read_clipboard_for_restore())


class WhatAWaylandSessionCannotKeep(unittest.TestCase):
    """#257: told for the clipboard, not for a text that was only marked."""

    def test_it_is_told_and_the_other_selection_goes_back(self):
        lost, marked = input_simulation.LOST, {'text/plain': b'marked'}
        for clipboard, primary, told in ((lost, marked, 1), (marked, lost, 0), (None, marked, 0)):
            with self.subTest(clipboard=clipboard, primary=primary):
                route = input_simulation.WaylandRoute.__new__(input_simulation.WaylandRoute)
                route.compositor, route._last, reported = mock.Mock(), [FakeLoan()], []
                route.compositor.restore.return_value = ['clipboard']
                route.report = reported.append
                route._take_back(route._last, None, {'clipboard': clipboard, 'primary': primary}, route.report)
                self.assertEqual([type(e) for e in reported], [input_simulation.ClipboardNotKept] * told)
                route.compositor.restore.assert_called_once_with(
                    {'clipboard': clipboard, 'primary': primary}, route._last[0])


class ModifierReleaseTests(unittest.TestCase):
    """Wait for Shift etc. to be released before xdotool --clearmodifiers (2026-10-23)."""

    def run_with(self, held_sequence, timeout=1.5):
        seq = iter(held_sequence)
        clock = {'t': 0.0}

        def held():
            return next(seq, set())

        def sleep(s):
            clock['t'] += s
        with mock.patch.object(input_simulation, 'held_modifier_keycodes', held), \
                mock.patch.object(input_simulation.time, 'sleep', sleep), \
                mock.patch.object(input_simulation.time, 'monotonic', lambda: clock['t']), \
                mock.patch.object(input_simulation.sys, 'platform', 'linux'):
            return input_simulation.wait_for_modifiers_released(timeout), clock['t']

    def test_returns_once_shift_is_released(self):
        ok, waited = self.run_with([{50}, {50}, {50}, set()])
        self.assertTrue(ok)
        self.assertAlmostEqual(waited, 3 * input_simulation.MODIFIER_POLL_S)

    def test_no_wait_when_nothing_is_held(self):
        self.assertEqual(self.run_with([set()]), (True, 0.0))

    def test_gives_up_after_the_timeout(self):
        ok, waited = self.run_with([{50}] * 1000, timeout=0.1)
        self.assertFalse(ok)
        self.assertLess(waited, 0.15)

    def test_paste_waits_for_release_before_any_key_is_sent(self):
        order = []
        sim = input_simulation.InputSimulator.__new__(input_simulation.InputSimulator)
        with mock.patch.object(input_simulation, 'wait_for_modifiers_released',
                               lambda: order.append('wait') or True), \
                mock.patch.object(input_simulation, 'read_clipboard_for_restore',
                                  lambda: order.append('read') or None), \
                mock.patch.object(input_simulation, '_xdotool', lambda *a: order.append('xdotool')), \
                mock.patch.object(input_simulation, '_x11_clipboard', NoX11Clipboard()), \
                mock.patch.object(input_simulation.pyperclip, 'copy', lambda t: None), \
                mock.patch.object(input_simulation.subprocess, 'run',
                                  lambda *a, **k: order.append('run') or subprocess.CompletedProcess(a, 0)), \
                mock.patch.object(input_simulation.time, 'sleep', lambda s: None):
            try:
                sim._typewrite_clipboard('x ')
            except Exception:
                pass  # only the ordering of the first steps matters here
        self.assertEqual(order[0], 'wait')


if __name__ == '__main__':
    unittest.main(verbosity=2)
