# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""on_activation ignores a second trigger inside the grace window (pedal bounce, 2026-10-23).

Run: DISPLAY=${DISPLAY:-:0} QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_activation_grace
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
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
        # on_activation reads recording_mode and min_duration from the configuration, so the
        # default configuration is held in memory as tests/rewrite_specs/test_main_spec.py does.
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        self.cm = cm
        for p in (mock.patch.object(main.time, 'monotonic', lambda: self.now),
                  mock.patch.object(ConfigManager, '_instance', cm),
                  mock.patch.object(ConfigManager, 'console_print', lambda m: None)):
            p.start()
            self.addCleanup(p.stop)
        self.host = Host()

    def configure(self, mode, min_duration=None):
        options = self.cm.config['recording_options']
        options['recording_mode'] = mode
        if min_duration is not None:
            options['min_duration'] = min_duration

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

    # -- the window stretched to min_duration (press_to_toggle and continuous) ----------------

    def test_toggle_with_a_one_second_minimum_ignores_a_second_press_at_0_8_s(self):
        self.configure('press_to_toggle', min_duration=1000)
        self.host.on_activation()
        self.now += 0.8
        self.host.on_activation()
        self.assertEqual(self.host.started, 1)

    def test_toggle_with_a_one_second_minimum_counts_a_second_press_at_1_1_s(self):
        self.configure('press_to_toggle', min_duration=1000)
        self.host.on_activation()
        self.now += 1.1
        self.host.on_activation()
        self.assertEqual(self.host.started, 2)

    def test_a_press_exactly_one_stretched_window_later_counts(self):
        self.configure('continuous', min_duration=1000)
        self.host.on_activation()
        self.now += 1.0
        self.host.on_activation()
        self.assertEqual(self.host.started, 2)

    def test_a_changed_minimum_applies_at_the_next_press(self):
        self.configure('press_to_toggle', min_duration=100)
        self.host.on_activation()
        self.now += 0.8
        self.configure('press_to_toggle', min_duration=1000)      # settings changed live
        self.host.on_activation()
        self.assertEqual(self.host.started, 1)

    def test_hold_to_record_keeps_the_half_second_window_whatever_the_minimum(self):
        self.configure('hold_to_record', min_duration=1000)
        self.host.on_activation()
        self.now += 0.8
        self.host.on_activation()
        self.assertEqual(self.host.started, 2)

    def test_auto_stop_keeps_the_half_second_window_whatever_the_minimum(self):
        self.configure('voice_activity_detection', min_duration=1000)
        self.host.on_activation()
        self.now += 0.8
        self.host.on_activation()
        self.assertEqual(self.host.started, 2)


class ActivationGraceSecondsTests(unittest.TestCase):
    def test_a_minimum_under_half_a_second_keeps_the_floor(self):
        self.assertEqual(main.activation_grace_s(0), 0.5)
        self.assertEqual(main.activation_grace_s(300), 0.5)

    def test_the_window_grows_with_the_minimum_in_milliseconds(self):
        self.assertEqual(main.activation_grace_s(1000), 1.0)
        self.assertEqual(main.activation_grace_s(2000), 2.0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
