# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#254: what the view that places the label shows is what the next recording shows. The whole way:
「調整位置」 in the real settings window, a drag of the label and of the box's side, 「完成」, 「套用」, and
then the program's own RecIndicator, which reads the settings, with the same text on the same screen.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_label_what_you_see
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])

from test_label_editor import FakeApplication, FakeScreen, flush  # noqa: E402
from test_label_sample import dispose  # noqa: E402
from test_place_editor_ways_out import LINUX, PLACE, POSITION, WIDTH  # noqa: E402
from test_settings_conformance import env_window  # noqa: E402
from whisperwriter.i18n import translate  # noqa: E402
from whisperwriter.ui import label_editor  # noqa: E402
from whisperwriter.ui.label_style import STYLES  # noqa: E402
from whisperwriter.ui.rec_indicator import RecIndicator  # noqa: E402
from whisperwriter.ui.setting_actions import SAMPLE_CONTEXT, SAMPLE_TEXT  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

# where the pointer lets go, as shares of the screen; the last one is near the middle and snaps
DROPS = ((0.98, 0.97), (0.22, 0.31), (0.503, 0.498))
SIDES = (-230, 90)              # how far a side of the box is dragged outwards, px


def mouse(widget, kind, point):
    button = Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton
    held = Qt.NoButton if kind == QEvent.MouseButtonRelease else Qt.LeftButton
    APP.sendEvent(widget, QMouseEvent(kind, QPointF(point - widget.geometry().topLeft()),
                                      QPointF(point), button, held, Qt.NoModifier))


def drag(widget, start, end):
    mouse(widget, QEvent.MouseButtonPress, start)
    for step in (1, 2, 3):
        mouse(widget, QEvent.MouseMove, start + (end - start) * (step / 3))
    mouse(widget, QEvent.MouseButtonRelease, end)


class WhatYouSee(unittest.TestCase):
    def setUp(self):
        self.screens = [FakeScreen(1920, 1080), FakeScreen(2560, 1440, x=1920, y=-200)]
        for patch in (mock.patch.object(label_editor, 'QGuiApplication', FakeApplication(*self.screens)),
                      mock.patch.object(ConfigManager, 'save_config')):
            patch.start()
            self.addCleanup(patch.stop)

    def settings(self, style):
        window = env_window(self, LINUX, **{POSITION: 'custom', WIDTH: 60, 'misc.status_style': style,
                                            'misc.transcript_typing_ms': 0})
        window.show()
        self.addCleanup(flush)
        return window

    def adjust(self, window, screen, drop, side):
        """The view opened, used and kept; what it showed at the end: (label, box, the box's lines)."""
        window.screen = lambda: screen
        window.settings[PLACE].widget.click()
        label, box, bar = window.place_editor.windows()
        area = screen.availableGeometry()
        hold = label.geometry().center()
        drag(label, hold, QPoint(area.left() + round(area.width() * drop[0]),
                                 area.top() + round(area.height() * drop[1])))
        # the side with room: in a right corner the screen holds the right one, whatever the width
        rect, left = box.geometry(), drop[0] > .9
        edge = QPoint(rect.left() + 2 if left else rect.right() - 2, rect.center().y())
        drag(box, edge, edge + QPoint(-side if left else side, 0))
        shown = label.geometry(), box.geometry(), box.lines()
        bar.done.click()
        self.assertFalse(window.place_editor.is_open())
        return shown

    def record(self, screen):
        """What a recording shows with the settings as they are stored now."""
        label = RecIndicator()
        self.addCleanup(dispose, label)
        label._screen_for_label = lambda: screen
        label.updateStatus('recording')
        label.set_session_text(translate(SAMPLE_CONTEXT, SAMPLE_TEXT))
        box = label.transcript_box()
        self.assertFalse(box.typing_pending())
        shown = label.geometry(), box.geometry(), box.lines()
        label.end_session_text()
        label.updateStatus('idle')
        return shown

    def test_a_recording_shows_the_label_and_the_box_where_the_view_showed_them(self):
        seen = set()
        for style in STYLES:
            window = self.settings(style)
            for screen in self.screens:
                for drop in DROPS:
                    for side in SIDES:
                        with self.subTest(style=style, screen=screen.full, drop=drop, side=side):
                            window.settings[WIDTH].set_value(60)
                            shown = self.adjust(window, screen, drop, side)
                            self.assertEqual(window.apply_settings(), 'live')
                            stored = ConfigManager.get_config_value('misc', 'status_place')
                            self.assertEqual(stored, window.place_editor.place()._asdict())
                            self.assertEqual(self.record(screen), shown)
                            seen.add((style, shown[0].getRect(), shown[1].getRect()))
        # the control: every case showed something else, so a constant would not pass
        self.assertEqual(len(seen), len(STYLES) * len(self.screens) * len(DROPS) * len(SIDES))

    def test_before_apply_a_recording_shows_the_old_place(self):
        window = self.settings('bar')
        screen = self.screens[0]
        before = self.record(screen)
        shown = self.adjust(window, screen, DROPS[0], SIDES[0])
        self.assertEqual(self.record(screen), before)
        self.assertNotEqual(shown, before)
        window.apply_settings()
        self.assertEqual(self.record(screen), shown)


if __name__ == '__main__':
    unittest.main()
