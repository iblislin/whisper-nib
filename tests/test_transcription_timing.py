# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
src/whisperwriter/transcription_timing.py (0.2.1 #8): the decode time per STARTED 30 s window, not time divided
by the recording's length.

Run: ~/venv/whisper-writer/bin/python -m unittest tests.test_transcription_timing
"""
import math
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import transcription_timing as tt  # noqa: E402


class WindowCount(unittest.TestCase):
    def test_a_short_recording_still_starts_one_window(self):
        for seconds in (0.0, 0.1, 2.0, 5.0, 29.9, 30.0):
            self.assertEqual(tt.window_count(seconds), 1, seconds)

    def test_just_over_30_seconds_starts_a_second_window(self):
        self.assertEqual(tt.window_count(30.01), 2)
        self.assertEqual(tt.window_count(60.0), 2)
        self.assertEqual(tt.window_count(60.5), 3)
        self.assertEqual(tt.window_count(95), 4)

    def test_a_length_that_is_not_a_number_is_unknown_not_a_window(self):
        for bad in (None, '5', -1.0, math.nan, math.inf, True):
            self.assertIsNone(tt.window_count(bad), repr(bad))


class PerWindow(unittest.TestCase):
    def test_a_five_second_clip_is_one_window_so_the_time_is_the_figure(self):
        self.assertEqual(tt.per_window(1.8, 5.0), 1.8)

    def test_a_long_recording_is_divided_by_its_windows_not_by_its_seconds(self):
        self.assertAlmostEqual(tt.per_window(6.0, 61.0), 2.0)         # 3 windows
        self.assertNotAlmostEqual(tt.per_window(6.0, 61.0), 6.0 / 61.0)

    def test_the_figure_does_not_depend_on_the_clip_length_inside_one_window(self):
        self.assertEqual(tt.per_window(1.8, 2.0), tt.per_window(1.8, 28.0))

    def test_unknown_inputs_give_none(self):
        self.assertIsNone(tt.per_window(None, 5.0))
        self.assertIsNone(tt.per_window(1.8, None))
        self.assertIsNone(tt.per_window(-1.0, 5.0))
        self.assertIsNone(tt.per_window(math.nan, 5.0))


if __name__ == '__main__':
    unittest.main()
