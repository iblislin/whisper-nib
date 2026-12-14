# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#115: walking every widget of the application never reads a widget the cycle collector freed
half-way through the walk (the theme's `install_theme_helpers` crashed the test shards with
SIGSEGV in `QObject::property` under `PySide::getWrapperForQObject`, called from
`QApplication.allWidgets()`).

The crash takes a GC pass at the wrong moment, and the moment exists once per process (see
tests/fixtures/all_widgets_gc_probe.py), so each attempt is a fresh child process that
schedules the pass inside the walk: a SIGSEGV there fails this test instead of killing the shard.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_all_widgets_gc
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

from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui.widgets.theme_helpers import all_widgets  # noqa: E402

PROBE = os.path.join(REPO, 'tests', 'fixtures', 'all_widgets_gc_probe.py')
# Where the GC pass is scheduled, in allocations after the current young-generation count.
# Before the fix (2026-12-14, PySide6 6.12, Python 3.14) every margin from 18 to 2000 crashed
# and 0-17 did not (the pass then runs before the walk); three spread over that range, so a
# shift in PySide's allocation counts still leaves one inside the window.
MARGINS = (25, 200, 2000)


class AllWidgetsUnderGarbageCollection(unittest.TestCase):
    def test_theme_walk_survives_a_gc_pass_during_the_walk(self):
        env = dict(os.environ, QT_QPA_PLATFORM='offscreen')
        for margin in MARGINS:
            with self.subTest(margin=margin):
                done = subprocess.run([sys.executable, '-I', '-X', 'faulthandler', PROBE, REPO,
                                       str(margin)], env=env, capture_output=True, text=True,
                                      timeout=240)
                self.assertEqual(done.returncode, 0, done.stderr[-3000:])
                self.assertIn(f'survived {margin}', done.stdout)

    def test_gc_is_on_again_afterwards(self):
        all_widgets(APP)
        self.assertTrue(gc.isenabled())

    def test_gc_stays_off_when_it_was_off(self):
        gc.disable()
        self.addCleanup(gc.enable)
        all_widgets(APP)
        self.assertFalse(gc.isenabled())

    def test_it_is_the_same_set_as_qt_gives(self):
        widget = QWidget()
        self.addCleanup(widget.deleteLater)
        found = all_widgets(APP)
        self.assertIn(widget, found)
        self.assertEqual(set(found), set(APP.allWidgets()))


if __name__ == '__main__':
    unittest.main()
