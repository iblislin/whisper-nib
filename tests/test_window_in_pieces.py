# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#409: the main window is made in short pieces (SettingsWindow.build_piece), because all of it in one call kept
the GUI thread for 1.3 s on a fast computer and for more than 4 s on an old one, right after the start. The
label of a dictation and the tray waited for it (the recording did not: it begins on the listener's thread).

- no piece makes many widgets: a count, because a time says something else on each computer;
- between the pieces the event loop runs, with the half-made window hidden;
- the window is the same one that is made at once, also when somebody needs it in the middle.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_window_in_pieces
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import subprocess
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROBE = os.path.join(REPO, 'tests', 'fixtures', 'half_made_window_probe.py')
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QWidget  # noqa: E402

from test_app_window import APP, dispose  # noqa: E402
from test_settings_widgets import patched_config  # noqa: E402
from test_theme import themed  # noqa: E402
from whisperwriter.ui import app_window as aw  # noqa: E402
from whisperwriter.ui.widgets.widget_lists import all_widgets  # noqa: E402

MOST_WIDGETS = 90       # in one piece; the page of 「修正」 is the largest


def described(window):
    """The widgets of the window from the top down: class, name, whether shown, and the text of a button."""
    found = []

    def walk(widget, depth):
        text = widget.text() if hasattr(widget, 'setText') and hasattr(widget, 'text') else ''
        found.append((depth, type(widget).__name__, widget.objectName(), widget.isHidden(), widget.isEnabled(),
                      text))
        for child in widget.children():
            if isinstance(child, QWidget):
                walk(child, depth + 1)
    walk(window, 0)
    return found


class InPieces(unittest.TestCase):
    def setUp(self):
        themed(self)
        patched_config(self)

    def window(self, **how):
        window = aw.AppWindow(**how)
        self.addCleanup(dispose, window)
        return window

    def test_no_piece_makes_many_widgets(self):
        window = self.window(at_once=False)
        counts, before, more = [], len(all_widgets(APP)), True
        while more:
            more = window.build_piece()
            now = len(all_widgets(APP))
            counts.append(now - before)
            before = now
        self.assertGreater(sum(counts), 1000)               # the control: this is the whole window
        self.assertGreater(len(counts), 80)
        self.assertLessEqual(max(counts), MOST_WIDGETS, counts)

    def test_it_is_the_same_window_with_the_event_loop_running_in_between(self):
        whole = self.window()
        window = self.window(at_once=False)
        while window.build_piece():
            APP.processEvents()
            self.assertFalse(window.isVisible())
        self.assertEqual(described(window), described(whole))
        self.assertEqual(window.widget_values(), whole.widget_values())
        self.assertEqual(window.size(), whole.size())

    @staticmethod
    def probe(*arguments):
        run = subprocess.run([sys.executable, PROBE, REPO, *arguments], capture_output=True, text=True, timeout=280)
        lines = [line for line in run.stdout.splitlines() if line.startswith('{')]
        return run, json.loads(lines[-1]) if lines else None

    def test_what_comes_from_outside_between_two_pieces_does_no_harm(self):
        """Another palette, font, language, screen or size, and the reports of workers, after each piece."""
        run, found = self.probe()
        self.assertIsNotNone(found, f'{run.returncode}\n{run.stderr[-3000:]}')
        self.assertGreater(found['pieces'], 80)
        self.assertGreater(found['widgets'], 1000)
        self.assertGreater(found['relays'], 1)      # the reports of workers reached something
        self.assertEqual(found['errors'], [])
        self.assertEqual(found['different'], [])
        self.assertTrue(found['same'])

    def test_a_window_that_reads_too_early_is_found(self):
        """The control of the test above: found by its error, or by the crash that such an error can be."""
        run, found = self.probe('early')
        self.assertIn('reload_overlay', run.stderr if found is None else ' '.join(found['errors']))

    def test_who_needs_it_in_the_middle_gets_the_rest_at_once(self):
        whole = self.window()
        window = self.window(at_once=False)
        for _ in range(30):
            self.assertTrue(window.build_piece())
        window.finish()
        self.assertFalse(window.build_piece())
        self.assertEqual(described(window), described(whole))


if __name__ == '__main__':
    unittest.main()
