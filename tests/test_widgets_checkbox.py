# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`RowCheck` (`ui/widgets/checkbox.py`), the box of a long list: it paints with fomantic-qt's
`paint_checkbox()` and shows what the library's own widget shows, in each state and with no tick too.
Until 2026-12-29 an unticked one had no other border under the pointer, pressed or with the keyboard.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_widgets_checkbox
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QCoreApplication, QEvent, QPoint  # noqa: E402
from PySide6.QtGui import QColor, QImage, QRegion  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from fomantic_qt.checkbox import Checkbox  # noqa: E402

from test_theme import themed  # noqa: E402
from whispernib.ui.widgets.checkbox import RowCheck  # noqa: E402

STATES = ('default', 'hover', 'active', 'focus', 'disabled')


class TheRowBox(unittest.TestCase):
    def setUp(self):
        themed(self)
        self.addCleanup(QCoreApplication.sendPostedEvents, None, QEvent.Type.DeferredDelete)

    def shot(self, cls, ticked, state):
        """The widget's own painting on white, held in `state`."""
        widget = type('Held', (cls,), {'interaction': lambda self: state})()
        self.addCleanup(widget.deleteLater)
        widget.setChecked(not ticked)       # two changes: the library restyles an unticked box too
        widget.setChecked(ticked)
        widget.setEnabled(state != 'disabled')
        if isinstance(widget, Checkbox):
            for track in widget.tracks():
                track.jump(track.end)       # at rest: no fade
            widget.resize(widget.sizeHint())
        ratio = widget.devicePixelRatioF()
        image = QImage(widget.size() * ratio, QImage.Format.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(ratio)
        image.fill(QColor('white'))
        widget.render(image, QPoint(), QRegion(), QWidget.RenderFlag.DrawChildren)
        return image

    def test_it_shows_what_the_librarys_widget_shows(self):
        for ticked in (False, True):
            for state in STATES:
                with self.subTest(ticked=ticked, state=state):
                    self.assertEqual(self.shot(RowCheck, ticked, state), self.shot(Checkbox, ticked, state))

    def test_an_unticked_box_shows_the_pointer_and_the_keyboard(self):
        plain = self.shot(RowCheck, False, 'default')
        for state in ('hover', 'focus'):
            with self.subTest(state=state):
                self.assertNotEqual(self.shot(RowCheck, False, state), plain)

    def test_it_has_the_size_of_the_librarys_widget_without_a_text(self):
        row, library = RowCheck(), Checkbox()
        self.addCleanup(row.deleteLater)
        self.addCleanup(library.deleteLater)
        self.assertEqual(row.size(), library.sizeHint())


if __name__ == '__main__':
    unittest.main()
