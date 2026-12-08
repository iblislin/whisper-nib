# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""on_activation ignores a second trigger inside the grace window (pedal bounce, 2026-10-23).

Run: DISPLAY=${DISPLAY:-:0} QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_activation_grace
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import main  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402


class Host:
    """Just the state on_activation touches."""
    on_activation = main.WhisperWriterApp.on_activation

    def __init__(self):
        self._last_activation = float('-inf')
        self.local_model = object()     # an engine is loaded (the no-model case: test_no_model.py)
        self.result_thread = None
        self.input_simulator = None
        self.started = 0

    def start_result_thread(self):
        self.started += 1


class GraceTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        for p in (mock.patch.object(main.time, 'monotonic', lambda: self.now),
                  mock.patch.object(ConfigManager, 'console_print', lambda m: None)):
            p.start()
            self.addCleanup(p.stop)
        self.host = Host()

    def test_a_bounce_inside_the_grace_window_is_ignored(self):
        self.host.on_activation()
        self.now += main.ACTIVATION_GRACE_S / 2
        self.host.on_activation()
        self.assertEqual(self.host.started, 1)

    def test_a_trigger_after_the_grace_window_counts(self):
        self.host.on_activation()
        self.now += main.ACTIVATION_GRACE_S + 0.01
        self.host.on_activation()
        self.assertEqual(self.host.started, 2)

    def test_grace_is_half_a_second(self):
        self.assertEqual(main.ACTIVATION_GRACE_S, 0.5)


if __name__ == '__main__':
    unittest.main(verbosity=2)
