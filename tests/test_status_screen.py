# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Issue #72: the floating label stays on the screen it appeared on.

With two monitors: start recording on screen 1, move the pointer to screen 2, stop -- the label
used to jump to screen 2 because every state change asked for the screen under the pointer.
Now the screen is chosen once when the label appears and kept until it hides; a screen that
disappears meanwhile falls back to the pointer's screen, else the primary one.

The screens and the pointer are fakes (patched `screenAt`, `QCursor.pos`, `screens`).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests -p test_status_screen.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QPoint, QRect  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])

from whisperwriter.ui import rec_indicator  # noqa: E402
from whisperwriter.ui.rec_indicator import RecIndicator  # noqa: E402

SCREEN_A = QRect(0, 0, 1920, 1080)
SCREEN_B = QRect(1920, 0, 2560, 1440)


def fake_screen(geometry):
    screen = mock.MagicMock()
    screen.availableGeometry.return_value = geometry
    screen.geometry.return_value = geometry
    screen.refreshRate.return_value = 60.0
    return screen


class TheLabelKeepsItsScreen(unittest.TestCase):
    def setUp(self):
        self.a, self.b = fake_screen(SCREEN_A), fake_screen(SCREEN_B)
        self.screens = [self.a, self.b]
        self.pointer = QPoint(100, 100)                 # on screen A

        def screen_at(point):
            for screen in self.screens:
                if screen.availableGeometry().contains(point):
                    return screen
            return None

        cursor = mock.MagicMock()
        cursor.pos.side_effect = lambda: self.pointer
        for patcher in (
                mock.patch.object(rec_indicator, 'QCursor', cursor),
                mock.patch.object(rec_indicator.QApplication, 'screenAt', side_effect=screen_at),
                mock.patch.object(rec_indicator.QApplication, 'primaryScreen',
                                  side_effect=lambda: self.screens[0]),
                mock.patch.object(rec_indicator.QGuiApplication, 'screens',
                                  side_effect=lambda: list(self.screens))):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.badge = RecIndicator(position_source=lambda: 'top')
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)

    def on(self, geometry, status=None):
        """Whether the label's centre is inside `geometry` (after showing `status`, when given)."""
        if status:
            self.badge.updateStatus(status)
        return geometry.contains(self.badge.geometry().center())

    def test_it_appears_on_the_screen_under_the_pointer(self):
        self.assertTrue(self.on(SCREEN_A, 'recording'))
        self.badge.updateStatus('idle')
        self.pointer = QPoint(3000, 100)
        self.assertTrue(self.on(SCREEN_B, 'recording'))

    def test_moving_the_pointer_to_the_other_screen_does_not_move_the_label(self):
        self.assertTrue(self.on(SCREEN_A, 'recording'))
        before = self.badge.geometry()
        self.pointer = QPoint(3000, 100)                       # now on screen B
        self.assertTrue(self.on(SCREEN_A, 'transcribing'))     # stopped: still on A
        self.assertEqual(self.badge.geometry().top(), before.top())
        self.badge.updateStatus('error')
        self.assertTrue(self.on(SCREEN_A))
        self.assertFalse(self.on(SCREEN_B))

    def test_the_morph_stays_on_the_screen_too(self):
        self.badge.updateStatus('recording')
        self.pointer = QPoint(3000, 100)
        self.badge.updateStatus('transcribing')                # starts the REC -> Transcribing morph
        for progress in (0.0, 0.5, 1.0):
            self.badge._morph_frame(progress)
            self.assertTrue(self.on(SCREEN_A), progress)

    def test_a_notice_while_visible_stays_too(self):
        self.badge.updateStatus('recording')
        self.pointer = QPoint(3000, 100)
        self.badge.show_notice('notice', '#21BA45')
        self.assertTrue(self.on(SCREEN_A))

    def test_after_the_label_hides_the_next_dictation_picks_again(self):
        self.assertTrue(self.on(SCREEN_A, 'recording'))
        self.badge.updateStatus('transcribing')
        self.badge.updateStatus('idle')                        # hidden
        self.pointer = QPoint(3000, 100)
        self.assertTrue(self.on(SCREEN_B, 'recording'))
        self.assertTrue(self.on(SCREEN_B, 'transcribing'))

    def test_an_error_that_hides_itself_releases_the_screen(self):
        self.badge.updateStatus('error')
        self.assertTrue(self.on(SCREEN_A))
        self.badge._hide_timer.timeout.emit()                  # the timer's hide()
        self.assertFalse(self.badge.isVisible())
        self.pointer = QPoint(3000, 100)
        self.assertTrue(self.on(SCREEN_B, 'recording'))

    def test_a_screen_removed_mid_dictation_falls_back_to_the_pointers_screen(self):
        self.assertTrue(self.on(SCREEN_A, 'recording'))
        self.screens.remove(self.a)                            # A unplugged
        self.pointer = QPoint(3000, 100)                       # the pointer is on B
        self.assertTrue(self.on(SCREEN_B, 'transcribing'))

    def test_a_removed_screen_with_the_pointer_nowhere_falls_back_to_the_primary_one(self):
        self.assertTrue(self.on(SCREEN_A, 'recording'))
        self.screens.remove(self.a)                            # A unplugged; B is now primary
        self.pointer = QPoint(-500, -500)                      # on no screen
        self.assertTrue(self.on(SCREEN_B, 'transcribing'))


if __name__ == '__main__':
    unittest.main()
