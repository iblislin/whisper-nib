# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#119: changing the application's style or stylesheet never sends an event to a widget the cycle
collector freed half-way through the change. Found while looking for the 0.3.1-rc.1 suite's
SIGSEGV under QApplication::setStyle in test_ratio_bar; that crash itself had another cause, a
widget whose last reference was its worker thread's (#131, tests/test_worker_relay.py).

QApplication::setStyle copies Qt's widget list, then calls Python overrides while walking the
copy; a GC pass there frees a widget the copy still holds (tests/fixtures/set_style_gc_probe.py).
Each attempt is a fresh child process that schedules the pass inside the call, so a SIGSEGV
fails this test instead of killing the shard. Only the GC-safe helpers are run here; the
probe's raw arms are the before measurement and leave a core dump, so they are run by hand.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_set_style_gc
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import gc
import os
import subprocess
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui.widgets.widget_lists import set_style, set_style_sheet  # noqa: E402

PROBE = os.path.join(REPO, 'tests', 'fixtures', 'set_style_gc_probe.py')
# Before the fix (2026-12-14, PySide6 6.12, Python 3.14), the probe's raw arms crashed at every
# margin from 0 to 200 (raw_style 100/100 and raw_sheet 100/100 over margins 0, 25, 100, 200)
# and survived at 2000 (the pass then runs after the call). Through the helper with its
# gc.disable() removed (the mutation proof), margins 25 and 200 crashed and 0 did not (the
# helper's own frame moves the pass before the walk), so the margins are 25 to 200.
RAW_MEASURED = 'raw_style 100/100 and raw_sheet 100/100 crashed at margins 0-200'
MARGINS = (25, 100, 200)


class StyleChangeUnderGarbageCollection(unittest.TestCase):
    def run_probe(self, call):
        env = dict(os.environ, QT_QPA_PLATFORM='offscreen')
        for margin in MARGINS:
            with self.subTest(call=call, margin=margin):
                done = subprocess.run([sys.executable, '-I', '-X', 'faulthandler', PROBE, REPO,
                                       str(margin), call], env=env, capture_output=True,
                                      text=True, timeout=240)
                self.assertEqual(done.returncode, 0, done.stderr[-3000:])
                self.assertIn(f'survived {margin}', done.stdout)

    def test_set_style_survives_a_gc_pass_during_the_change(self):
        self.run_probe('style')

    def test_the_first_style_sheet_survives_a_gc_pass_during_the_change(self):
        # the crash's own path: setStyleSheet on an application without a sheet calls setStyle
        self.run_probe('sheet')


class TheHelpers(unittest.TestCase):
    def setUp(self):
        # A sheet an earlier module left is taken off first: while one is set, Qt's style is a
        # nameless wrapper, so neither its name nor the one to put back could be read.
        sheet = APP.styleSheet()
        set_style_sheet(APP, '')
        style = APP.style().name()

        def restore():
            set_style(APP, style)
            set_style_sheet(APP, sheet)
        self.addCleanup(restore)

    def test_they_change_what_qt_changes(self):
        set_style(APP, 'Fusion')
        self.assertEqual(APP.style().name().lower(), 'fusion')
        set_style_sheet(APP, 'QLabel { color: #010203; }')
        self.assertEqual(APP.styleSheet(), 'QLabel { color: #010203; }')

    def test_gc_is_on_again_afterwards(self):
        set_style(APP, 'Fusion')
        set_style_sheet(APP, '')
        self.assertTrue(gc.isenabled())

    def test_gc_stays_off_when_it_was_off(self):
        gc.disable()
        self.addCleanup(gc.enable)
        set_style(APP, 'Fusion')
        set_style_sheet(APP, '')
        self.assertFalse(gc.isenabled())


if __name__ == '__main__':
    unittest.main()
