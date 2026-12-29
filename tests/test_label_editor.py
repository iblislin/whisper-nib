# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#254: the view that places the status label (ui/label_editor.py), driven with synthetic mouse and key
events on fake screens.

- dragging the label: the corners, the middle, past an edge, snapping, another screen, the hole
  between two scaled screens; the box changes sides at the middle and touches the label;
- the keys, from each of the three windows;
- the card never covers the samples and does not swing (its sliders: test_label_card.py);
- every end leaves no window and no timer; a drag builds nothing.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_label_editor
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
from i18n_support import use_language, zh_tw_module  # noqa: E402
zh_tw_module(globals())

import shiboken6  # noqa: E402
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QSize, Qt, Signal  # noqa: E402
from PySide6.QtGui import QKeyEvent, QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication([])

from test_label_sample import running  # noqa: E402
from test_label_scale import SCREENS, TASKBAR  # noqa: E402
from test_theme import themed  # noqa: E402
from whispernib import icons  # noqa: E402
from whispernib.ui import label_editor, label_place, transcript_box  # noqa: E402
from whispernib.ui.label_editor import Card, LabelEditor, Start  # noqa: E402
from whispernib.ui.label_place import DEFAULT_PLACE, Place  # noqa: E402
from whispernib.ui.label_sample import SampleBox, SampleLabel  # noqa: E402
from whispernib.ui.label_style import STYLES  # noqa: E402
from whispernib.ui.tokens import SNAP_PX  # noqa: E402
from whispernib.ui.widgets.widget_lists import (  # noqa: E402
    set_style_sheet, top_level_widgets,
)

SMALLEST = min(SCREENS, key=lambda size: size[0] * size[1])


class FakeScreen(QObject):
    geometryChanged = Signal(QRect)
    availableGeometryChanged = Signal(QRect)

    def __init__(self, width, height, x=0, y=0):
        super().__init__()
        self.full = QRect(x, y, width, height)

    def geometry(self):
        return self.full

    def availableGeometry(self):    # noqa: N802
        return self.full.adjusted(0, 0, 0, -TASKBAR)

    def refreshRate(self):          # noqa: N802
        return 60.0


class FakeApplication(QObject):
    """What the editor asks QGuiApplication: the screens, the first one the primary."""
    screenRemoved = Signal(object)

    def __init__(self, *screens):
        super().__init__()
        self.screens = list(screens)

    def instance(self):
        return self

    def screenAt(self, point):      # noqa: N802
        return next((s for s in self.screens if s.full.contains(point)), None)

    def primaryScreen(self):        # noqa: N802
        return self.screens[0] if self.screens else None

    def remove(self, screen):
        self.screens.remove(screen)
        self.screenRemoved.emit(screen)


def flush():
    APP.sendPostedEvents(None, QEvent.DeferredDelete)


def ours():
    return [w for w in top_level_widgets(APP) if isinstance(w, (SampleLabel, SampleBox, Card))]


class Case(unittest.TestCase):
    SIZE = (1920, 1080)

    def setUp(self):
        self.screen = FakeScreen(*self.SIZE)
        self.app = FakeApplication(self.screen)
        patcher = mock.patch.object(label_editor, 'QGuiApplication', self.app)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.editor = LabelEditor()
        self.heard = []
        self.editor.done.connect(lambda place, percent: self.heard.append(('done', place, percent)))
        self.editor.ended.connect(lambda: self.heard.append('ended'))
        self.addCleanup(flush)
        self.addCleanup(self.finish)

    def finish(self):
        if shiboken6.isValid(self.editor):
            self.editor.end(False)

    def open(self, place=(.31, .2), percent=60, style='bar', screen=None):
        self.editor.open(Start(Place(*place), percent, STYLES[style], 80, screen or self.screen))
        self.label, self.box, self.bar = self.editor.windows()

    # -- the mouse and the keyboard

    def mouse(self, kind, point, buttons=Qt.LeftButton, keys=Qt.NoModifier, widget=None):
        widget = widget or self.label
        button = Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton
        APP.sendEvent(widget, QMouseEvent(kind, QPointF(point - widget.asked().topLeft()), QPointF(point),
                                          button, buttons, keys))

    def press(self, off=(7, 5)):
        self.hold = QPoint(*off)
        self.mouse(QEvent.MouseButtonPress, self.label.asked().topLeft() + self.hold)

    def drag(self, corner, keys=Qt.NoModifier):
        """Move the pointer so that the label's corner should come to `corner`."""
        self.mouse(QEvent.MouseMove, corner + self.hold, keys=keys)

    def release(self):
        self.mouse(QEvent.MouseButtonRelease, self.label.asked().topLeft() + self.hold, Qt.NoButton)

    def key(self, key, keys=Qt.NoModifier, widget=None, repeated=False):
        APP.sendEvent(widget or self.label, QKeyEvent(QEvent.KeyPress, key, keys, '', repeated))

    def corner_at(self, place):
        """Where the label's corner belongs at `place` on the screen it is on."""
        area, margin, size, corner = self.label.room()
        return label_place.spot(area, margin, Place(*place), size) + corner


class Dragging(Case):
    def test_the_samples_show_what_the_view_was_opened_with(self):
        self.open((.31, .77), 40)
        self.assertTrue(all(w.isVisible() for w in (self.label, self.box, self.bar)))
        self.assertEqual(self.label.geometry().topLeft(), self.corner_at((.31, .77)))
        self.assertEqual(self.box.width(), label_place.box_limit(1920, 40, self.box.screen_margin()))
        self.assertEqual((self.editor.place(), self.editor.percent()), ((.31, .77), 40))

    def test_drag_to_each_corner_past_the_edge_and_into_the_middle(self):
        for style in ('bar', 'ring'):
            self.open(style=style)
            self.press()
            for point, place in (((-500, -500), (0, 0)), ((5000, -500), (1, 0)), ((5000, 5000), (1, 1)),
                                 ((-500, 5000), (0, 1))):
                self.app.screenAt = lambda _point: self.screen      # past the edge, on the same screen
                self.drag(QPoint(*point))
                self.assertEqual(self.editor.place(), place)
                self.assertEqual(self.label.geometry().topLeft(), self.corner_at(place))
                self.assertTrue(self.screen.availableGeometry().contains(self.label.geometry()))
            self.drag(self.corner_at((.5, .5)))
            self.assertEqual(self.editor.place(), (.5, .5))
            self.release()
            self.drag(QPoint(100, 100))                 # let go: it stays
            self.assertEqual(self.editor.place(), (.5, .5))
            self.editor.end(False)

    def test_the_label_is_where_the_pointer_holds_it(self):
        for style in ('bar', 'ring'):
            self.open(style=style)
            self.press((21, 9))
            for point in ((400, 300), (401, 300), (703, 611), (333, 420)):
                self.drag(QPoint(*point), Qt.AltModifier)       # (it would snap at some of them)
                off = self.label.geometry().topLeft() - QPoint(*point)
                self.assertLessEqual(max(abs(off.x()), abs(off.y())), 1, (style, point))
            self.editor.end(False)

    def test_the_box_changes_sides_at_the_middle_and_touches_the_label(self):
        self.open()
        self.press()
        middle = self.corner_at((.5, .5)).y()
        for y, above in ((middle - 200, False), (middle, False), (middle + SNAP_PX + 1, True),
                         (middle + 200, True), (middle - 200, False)):
            self.drag(QPoint(300, y))
            label, box = self.label.geometry(), self.box.geometry()
            self.assertEqual(box.bottom() + 1 == label.top(), above, y)
            self.assertEqual(box.top() == label.bottom() + 1, not above, y)

    def test_it_snaps_within_eight_pixels_and_not_with_alt(self):
        self.open()
        self.press()
        for share in (0., .5, 1.):
            exact = self.corner_at((share, share))
            for off in (-SNAP_PX, -3, 0, 3, SNAP_PX):
                self.drag(exact + QPoint(off, off))
                self.assertEqual(self.editor.place(), (share, share), off)
            inward = -1 if share == 1. else 1
            for off, keys in ((SNAP_PX + 1, Qt.NoModifier), (3, Qt.AltModifier)):
                point = exact + QPoint(off, off) * inward
                self.drag(point, keys)
                self.assertEqual(self.label.geometry().topLeft(), point, (share, off))
        # each axis alone
        self.drag(QPoint(self.corner_at((.5, 0)).x() + 4, 321))
        self.assertEqual(self.editor.place().x, .5)
        self.assertEqual(self.label.geometry().top(), 321)

    def test_the_edges_of_the_box_change_the_width(self):
        self.open((.5, .2), 40)
        y = self.box.geometry().center().y()
        self.mouse(QEvent.MouseButtonPress, QPoint(self.box.asked().right() - 1, y), widget=self.box)
        edge = self.box.asked().right()
        self.mouse(QEvent.MouseMove, QPoint(edge + 200, y), widget=self.box)
        self.assertGreater(self.editor.percent(), 55)
        self.assertLessEqual(abs(self.box.geometry().right() - (edge + 201)), 1920 / 100)
        self.mouse(QEvent.MouseMove, QPoint(edge - 3000, y), widget=self.box)
        self.assertEqual(self.editor.percent(), 20)
        self.mouse(QEvent.MouseMove, QPoint(edge + 3000, y), widget=self.box)
        self.assertEqual(self.editor.percent(), 100)


class MoreScreens(Case):
    """A screen of 2560x1440 to the right of the first one, after a hole."""

    def setUp(self):
        super().setUp()
        self.second = FakeScreen(2560, 1440, x=3000)
        self.app.screens.append(self.second)

    def test_dragging_to_a_screen_of_another_scale_keeps_the_grab_point(self):
        self.open()
        self.press((60, 30))
        self.drag(QPoint(800, 500))
        small = self.label.geometry()
        pointer = QPoint(4000, 500)
        self.mouse(QEvent.MouseMove, pointer)
        big = self.label.geometry()
        self.assertEqual(self.label.scale(), 1.0)
        self.assertGreater(big.width(), small.width())
        self.assertTrue(self.second.availableGeometry().contains(big))
        hold = pointer - big.topLeft()
        self.assertLessEqual(abs(hold.x() - 80), 2)         # 60 and 30 px at the size of .75
        self.assertLessEqual(abs(hold.y() - 40), 2)
        self.mouse(QEvent.MouseMove, pointer + QPoint(50, 0))   # ... and it goes on from there
        self.assertLessEqual(abs(self.label.geometry().left() - big.left() - 50), 1)
        self.assertTrue(self.second.availableGeometry().contains(self.bar.geometry()))
        self.mouse(QEvent.MouseMove, QPoint(800, 500))          # and back
        self.assertEqual(self.label.scale(), .75)
        self.assertEqual(self.label.size(), small.size())

    def test_the_pointer_in_the_hole_between_two_screens(self):
        self.open()
        self.press()
        self.drag(QPoint(2500, 400))            # on no screen
        self.assertEqual(self.label.scale(), .75)
        self.assertEqual(self.editor.place().x, 1.)
        self.assertTrue(self.screen.availableGeometry().contains(self.label.geometry()))

    def test_the_screen_is_removed_while_open(self):
        self.open((.31, .77), 40, screen=self.second)
        self.assertEqual(self.label.scale(), 1.0)
        self.app.remove(self.second)
        self.assertTrue(self.editor.is_open())
        self.assertEqual((self.editor.place(), self.editor.percent()), ((.31, .77), 40))
        self.assertEqual(self.label.scale(), .75)
        for window in self.editor.windows():
            self.assertTrue(self.screen.availableGeometry().contains(window.geometry()))

    def test_the_screen_is_removed_in_the_middle_of_a_drag(self):
        self.open(screen=self.second)
        self.press((60, 30))
        self.app.remove(self.second)
        self.mouse(QEvent.MouseMove, QPoint(900, 300))
        self.assertLessEqual(abs(self.label.geometry().left() - (900 - 45)), 1)
        self.assertLessEqual(abs(self.label.geometry().top() - (300 - 22)), 1)

    def test_a_dead_screen_that_nobody_told_us_about(self):
        self.open(screen=self.second)
        self.app.screens.remove(self.second)
        shiboken6.delete(self.second)
        self.key(Qt.Key_Right)
        self.assertTrue(self.screen.availableGeometry().contains(self.label.geometry()))

    def test_another_screen_that_goes_away_changes_nothing(self):
        self.open()
        before = [w.geometry() for w in self.editor.windows()]
        self.app.remove(self.second)
        self.assertEqual([w.geometry() for w in self.editor.windows()], before)

    def test_the_last_screen_is_removed(self):
        self.app.screens.remove(self.second)
        self.open((.31, .77), 40)
        self.app.remove(self.screen)
        self.assertEqual(self.heard, [('done', (.31, .77), 40), 'ended'])

    def test_a_changed_resolution_places_it_again(self):
        self.open((1., 1.))
        self.screen.full = QRect(0, 0, 1280, 720)
        self.screen.geometryChanged.emit(self.screen.full)
        self.assertEqual(self.label.scale(), .5)
        self.assertEqual(self.label.geometry().topLeft(), self.corner_at((1., 1.)))
        self.assertTrue(self.screen.availableGeometry().contains(self.bar.geometry()))


class Keys(Case):
    def test_a_key_leaves_the_middle_by_one_pixel(self):
        self.open((.5, .5))
        for key, step in ((Qt.Key_Right, (1, 0)), (Qt.Key_Down, (0, 1)), (Qt.Key_Left, (-1, 0)),
                          (Qt.Key_Up, (0, -1))):
            before = self.label.geometry().topLeft()
            self.key(key)
            self.assertEqual(self.label.geometry().topLeft() - before, QPoint(*step))
        before = self.label.geometry().topLeft()
        self.key(Qt.Key_Right, Qt.ShiftModifier)
        self.assertEqual(self.label.geometry().topLeft() - before, QPoint(10, 0))

    def test_each_key_from_each_window(self):
        for index in range(3):
            self.open((.31, .2), 60)
            window = self.editor.windows()[index]
            at = self.label.geometry().topLeft()
            self.key(Qt.Key_Right, widget=window)
            self.key(Qt.Key_Down, Qt.ShiftModifier, widget=window)
            # the label moves only while a sample has the keyboard, not the card (#506)
            self.assertEqual(self.label.geometry().topLeft() - at, QPoint(0, 0) if window is self.bar
                             else QPoint(1, 10))
            self.key(Qt.Key_Left, Qt.ControlModifier, widget=window)
            self.key(Qt.Key_Left, Qt.ControlModifier, widget=window)
            self.key(Qt.Key_Right, Qt.ControlModifier, widget=window)
            self.key(Qt.Key_Up, Qt.ControlModifier, widget=window)
            self.assertEqual(self.editor.percent(), 59)
            self.assertEqual(self.box._width_percent, 59)
            place = self.editor.place()
            self.heard.clear()
            self.key(Qt.Key_Return, widget=window)
            self.assertEqual(self.heard, [('done', place, 59), 'ended'])
            self.open()
            self.heard.clear()
            self.key(Qt.Key_Escape, widget=self.editor.windows()[index])
            self.assertEqual(self.heard, ['ended'])

    def test_the_width_stays_between_20_and_100(self):
        for percent, key in ((100, Qt.Key_Right), (20, Qt.Key_Left)):
            self.open(percent=percent)
            self.key(key, Qt.ControlModifier)
            self.assertEqual(self.editor.percent(), percent)
            self.editor.end(False)

    def test_the_enter_that_opened_the_view_does_not_end_it(self):
        self.open()
        self.key(Qt.Key_Return, repeated=True)
        self.assertTrue(self.editor.is_open())

    def test_enter_on_a_button_presses_it_and_an_arrow_does_nothing(self):
        self.open()
        self.key(Qt.Key_Return, widget=self.bar.cancel)
        self.assertEqual(self.heard, ['ended'])
        self.open()
        at = self.label.geometry().topLeft()
        self.bar.take_keyboard(True)
        self.key(Qt.Key_Left, widget=self.bar.done)
        self.assertEqual(self.label.geometry().topLeft(), at)
        self.assertIs(self.bar.focusWidget(), self.bar.done)        # nor does it go to the next button
        self.heard.clear()
        self.key(Qt.Key_Escape, widget=self.bar.done)
        self.assertEqual(self.heard, ['ended'])

    def test_the_buttons_get_the_focus_by_tab_only(self):
        self.open()
        for button in (self.bar.reset, self.bar.cancel, self.bar.done):
            self.assertEqual(button.focusPolicy(), Qt.TabFocus)
        self.assertIs(self.bar.focusWidget(), self.bar)


class TheToolbar(Case):
    def test_the_words(self):
        for language, words in (('zh_TW', ['恢復預設', '取消', '完成']),
                                ('en', ['Restore default', 'Cancel', 'Done'])):
            use_language(language)
            self.addCleanup(use_language, 'zh_TW')
            self.open()
            buttons = [self.bar.reset, self.bar.cancel, self.bar.done]
            self.assertEqual([b.text() for b in buttons], words)
            self.assertEqual([b.variant for b in buttons], ['default', 'default', 'primary'])
            self.editor.end(False)
        use_language('zh_TW')
        self.open()
        self.assertEqual(self.bar.sentence.text(),'拖曳標籤到想要的位置，拉預覽框的左右邊改寬度')

    def test_restore_default_keeps_the_view_open(self):
        self.open((.9, .9), 30)
        self.bar.reset.click()
        self.assertTrue(self.editor.is_open())
        self.assertEqual((self.editor.place(), self.editor.percent()), (DEFAULT_PLACE, 100))
        self.assertEqual(self.label.geometry().topLeft(), self.corner_at(DEFAULT_PLACE))
        self.bar.done.click()
        self.assertEqual(self.heard, [('done', DEFAULT_PLACE, 100), 'ended'])

    def assert_clear(self, what):
        bar = self.bar.geometry()
        self.assertTrue(self.screen.availableGeometry().contains(bar), (what, bar))
        for sample in (self.label, self.box):
            self.assertFalse(bar.intersects(sample.geometry()), (what, bar, sample.geometry()))

    def test_the_toolbar_never_covers_the_samples(self):
        themed(self)
        self.addCleanup(use_language, 'zh_TW')
        for language in ('zh_TW', 'en'):
            use_language(language)
            for size in (SMALLEST, (1920, 1080), (1080, 1920)):
                self.screen.full = QRect(QPoint(0, 0), QSize(*size))
                for style in ('bar', 'ring'):
                    for percent in (20, 100):
                        self.open((0., 0.), percent, style)
                        for step in range(21 * 5):
                            place = Place(step % 5 / 4, step // 5 / 20)
                            self.editor._move_to(place)
                            self.assert_clear((language, size, style, percent, place))
                        self.editor.end(False)
                        self.open((.5, .5), percent, style)     # opened there, not dragged
                        self.assert_clear((language, size, style, percent, 'opened'))
                        self.editor.end(False)

    def test_its_sentence_is_whole_and_it_is_where_it_was_asked_to_be(self):
        # GNOME, 2026-12-24: the style sheet gives the sentence its font when it is first shown. It was
        # measured before that, and the window could not get smaller when it was measured again
        themed(self)
        for points in (7, 13, 22):
            with self.subTest(points=points):
                sheet = APP.styleSheet()
                set_style_sheet(APP, sheet + f'\nQLabel {{ font-size: {points}pt; }}')
                self.addCleanup(set_style_sheet, APP, sheet)
                self.open((.5, .2), 30)
                for place in ((.5, .2), (.5, .9), (.5, .1)):        # it changes halves twice
                    self.editor._move_to(Place(*place))
                    sentence = self.bar.sentence
                    self.assertEqual(self.bar.geometry(), self.bar.asked())
                    self.assertLessEqual(abs(self.bar.geometry().center().x() - 959), 1)
                    self.assertFalse(self.bar.brief)
                    self.assertEqual(sentence.height(), sentence.heightForWidth(sentence.width()))
                    self.assertTrue(self.bar.rect().contains(sentence.geometry()))
                self.editor.end(False)
                flush()
                set_style_sheet(APP, sheet)

    def test_a_font_that_changes_while_it_is_shown_leaves_it_in_the_middle(self):
        themed(self)
        self.open((.5, .2), 30)
        self.bar.sentence.setStyleSheet('font-size: 7pt')
        self.editor._move_to(Place(.5, .9))
        self.assertEqual(self.bar.geometry(), self.bar.asked())
        self.assertLessEqual(abs(self.bar.geometry().center().x() - 959), 1)

    def test_it_stays_where_it_went(self):
        themed(self)
        self.open((.5, .2), 30)         # five lines: the box reaches the toolbar in the upper half
        first = self.bar.geometry()
        self.press()
        x = self.label.geometry().left()
        for y in range(200, 500, 4):
            self.drag(QPoint(x, y))
            if self.bar.geometry() != first:
                break
        second = self.bar.geometry()
        self.assertGreater(second.top(), first.top())       # pushed down, in the same half
        self.drag(QPoint(x, 210))                           # the label goes back, the toolbar stays
        self.assertEqual(self.bar.geometry(), second)

    def test_it_changes_sides_at_most_once_in_a_slow_drag_from_top_to_bottom(self):
        themed(self)
        for size in ((1920, 1080), (2560, 1440)):
            for percent in (100, 60):
                self.screen.full = QRect(QPoint(0, 0), QSize(*size))
                self.open((.5, 0.), percent)
                self.press()
                x = self.label.geometry().left()
                halves, places = [], set()
                for y in range(0, size[1], 2):
                    self.drag(QPoint(x, y))
                    places.add(self.bar.geometry().getRect())
                    lower = self.bar.geometry().center().y() > self.screen.availableGeometry().center().y()
                    if not halves or halves[-1] != lower:
                        halves.append(lower)
                self.assertEqual(halves, [True, False], (size, percent))
                self.assertLessEqual(len(places), 4)
                self.editor.end(False)


class TheEnd(Case):
    def assert_gone(self, windows):
        self.assertFalse(self.editor.is_open() if shiboken6.isValid(self.editor) else False)
        self.assertEqual([running(w) for w in windows if shiboken6.isValid(w)],
                         [[]] * len([w for w in windows if shiboken6.isValid(w)]))
        self.assertFalse(any(w.isVisible() for w in windows if shiboken6.isValid(w)))
        flush()
        self.assertEqual(ours(), [])
        self.assertFalse(any(shiboken6.isValid(w) for w in windows))

    def windows(self):
        """The three, with the control that they are found while the view is open."""
        self.open()
        self.assertEqual(len(ours()), 3)
        self.assertTrue(running(self.label))
        return self.editor.windows()

    def test_every_end_leaves_no_window_and_no_timer(self):
        for name, end, kept in (('done', lambda: self.bar.done.click(), True),
                                ('cancel', lambda: self.bar.cancel.click(), False),
                                ('twice', lambda: (self.editor.end(True), self.editor.end(True)), True),
                                ('closed by the system', lambda: self.label.close(), False),
                                ('the box closed', lambda: self.box.close(), False),
                                ('the toolbar closed', lambda: self.bar.close(), False),
                                ('while dragging', lambda: (self.press(), self.editor.end(True)), True)):
            with self.subTest(name):
                self.heard.clear()
                windows = self.windows()
                end()
                self.assertEqual(self.heard, ([('done', (.31, .2), 60)] if kept else []) + ['ended'])
                self.assert_gone(windows)

    def test_the_editor_is_deleted_while_a_mouse_button_is_down(self):
        windows = self.windows()
        self.press()
        self.editor.deleteLater()
        flush()
        self.assertFalse(shiboken6.isValid(self.editor))
        self.assert_gone(windows)

    def test_the_last_reference_to_the_editor_goes(self):
        editor = LabelEditor()
        editor.open(Start(DEFAULT_PLACE, 100, STYLES['bar'], 80, self.screen))
        self.assertEqual(len(ours()), 3)
        del editor
        flush()
        self.assertEqual([w for w in ours() if w.isVisible()], [])

    def test_the_screens_are_let_go(self):
        self.windows()
        self.editor.end(False)
        self.screen.geometryChanged.emit(self.screen.full)      # nobody listens, nothing opens
        self.app.screenRemoved.emit(self.screen)
        self.assertEqual(self.heard, ['ended'])
        self.assert_gone([])

    def test_it_opens_again_and_only_once_at_a_time(self):
        first = self.windows()
        self.editor.open(Start(DEFAULT_PLACE, 100, STYLES['bar'], 80, self.screen))
        self.assertEqual(self.editor.windows(), first)
        self.assertEqual(self.editor.place(), (.31, .2))
        self.editor.end(False)
        self.assert_gone(first)
        self.windows()


class ARealScreen(unittest.TestCase):
    def test_it_opens_moves_and_ends_on_qts_own_screen(self):
        editor, heard = LabelEditor(), []
        editor.done.connect(lambda place, percent: heard.append((place, percent)))
        self.addCleanup(flush)
        self.addCleanup(editor.end, False)
        screen = APP.primaryScreen()
        editor.open(Start(Place(.5, .5), 60, STYLES['bar'], 80, screen))
        label = editor.windows()[0]
        at = label.geometry().topLeft()
        screen.availableGeometryChanged.emit(screen.availableGeometry())
        self.assertEqual(label.geometry().topLeft(), at)
        APP.sendEvent(label, QKeyEvent(QEvent.KeyPress, Qt.Key_Right, Qt.NoModifier))
        self.assertEqual(label.geometry().topLeft(), at + QPoint(1, 0))
        editor.end(True)
        self.assertEqual(heard, [(editor.place(), 60)])
        self.assertGreater(editor.place().x, .5)


class TheCost(Case):
    def view_widgets(self):
        """Every widget of the view, by the address of its C++ object: its windows, any window of their
        kinds, and all that is in them. Not all widgets of the process, and not id(): PySide makes a
        new wrapper for a widget that nobody holds each time that somebody asks for it. Hold what this
        returns while you compare: then the address of a deleted widget is not given to a new one."""
        windows = [*self.editor.windows(), *ours()]
        found = windows + [w for window in windows for w in window.findChildren(QWidget)]
        return {shiboken6.getCppPointer(w)[0]: w for w in found}

    def assertNothingRebuilt(self, before):     # noqa: N802
        gone = sum(not shiboken6.isValid(w) for w in before.values())       # (a dead one has no repr)
        self.assertEqual(gone, 0, 'widgets of the view deleted')
        self.assertEqual(self.view_widgets().keys(), before.keys())

    def test_a_rebuilt_widget_is_noticed(self):
        """The control of the next test: one label of the toolbar made again, in its old place."""
        self.open((.31, .1))
        before = self.view_widgets()
        self.assertGreater(len(before), 6)
        self.assertNothingRebuilt(before)
        toolbar = self.editor.windows()[2]
        text = toolbar.sentence.text()
        shiboken6.delete(toolbar.sentence)
        toolbar.sentence = QLabel(text, toolbar)
        with self.assertRaises(AssertionError):
            self.assertNothingRebuilt(before)

    def test_a_drag_does_not_rebuild_anything(self):
        for style in ('bar', 'ring'):
            self.open((.31, .1), style=style)
            for window in self.editor.windows():
                window.grab()                           # everything has been painted once
            before = self.view_widgets()
            count = {}

            def counting(owner, name):
                real = getattr(owner, name)

                def call(*args, **kwargs):
                    count[name] = count.get(name, 0) + 1
                    return real(*args, **kwargs)
                return mock.patch.object(owner, name, call)

            self.press()
            with counting(icons, 'pixmap'), counting(icons, 'round_raised_logo_pixmaps'), \
                    counting(transcript_box, 'wrap_lines'), counting(SampleLabel, '_present'), \
                    counting(SampleLabel, 'put'):
                for i in range(100):
                    self.drag(QPoint(300 + 7 * i, 100 + 8 * i))
                    self.label.grab()
                    self.box.grab()
            self.assertNothingRebuilt(before)
            self.assertEqual(count, {'put': 100}, style)
            self.release()
            self.editor.end(False)
            flush()


if __name__ == '__main__':
    unittest.main()
