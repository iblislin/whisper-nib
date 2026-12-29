# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Child process of tests/test_label_card.py (#506), which sets QT_SCALE_FACTOR: every place, style, size and
width of the view on three screens. Prints one JSON object: how many were tried, and which of them had
the card over a sample although there is room for it.
"""
import itertools
import json
import os
import sys

TESTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [TESTS, os.path.join(os.path.dirname(TESTS), 'src')]
import sandboxed  # noqa: E402,F401
from unittest import mock  # noqa: E402

from PySide6.QtCore import QEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication([])
from i18n_support import use_language  # noqa: E402
from test_label_editor import FakeApplication, FakeScreen  # noqa: E402
from whispernib.ui import label_editor, theme  # noqa: E402
from whispernib.ui.label_editor import OVER, LabelEditor, Start  # noqa: E402
from whispernib.ui.label_place import Place  # noqa: E402
from whispernib.ui.label_style import STYLES  # noqa: E402

theme.apply_theme(app)
use_language('zh_TW')
tried, large, small = 0, [], []
for screen_size in ((853, 480), (1280, 720), (1920, 1080)):
    screen = FakeScreen(*screen_size)
    with mock.patch.object(label_editor, 'QGuiApplication', FakeApplication(screen)):
        editor = LabelEditor()
        for style in ('bar', 'ring', 'round', 'wavy'):
            editor.open(Start(Place(0., 0.), 20, STYLES[style], 80, screen, 70))
            card = editor.windows()[2]
            ratio = card.devicePixelRatio()
            for size, percent, y, x in itertools.product((70, 100, 200), (20, 100), (0., .5, 1.), (0., .5, 1.)):
                card.size_slider.setValue(size)
                card.width_slider.setValue(percent)
                editor._move_to(Place(x, y))
                over = editor._standing(card.asked(), card.brief)[0] == OVER
                off = not screen.availableGeometry().contains(card.asked())
                tried += 1
                if screen_size != (853, 480):
                    if over or off:
                        large.append((screen_size, style, x, y, size, percent))
                elif off or over and size != 200:
                    small.append((style, x, y, size, percent))
            editor.end(False)
            app.sendPostedEvents(None, QEvent.DeferredDelete)
print(json.dumps({'ratio': ratio, 'tried': tried, 'large_screens_over': large, 'small_screen_over': small}))
