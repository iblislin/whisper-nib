# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#254: the samples of the view that places the status label (ui/label_sample.py): the program's own
label and preview box, with window flags that let the mouse and the keyboard in.

- the same rectangles as a recording shows, at every place, width, style and screen;
- the edge of the box that is dragged is where the pointer is, also where the screen pushes the box;
- a place that the window manager chose is asked for again, twice and no more;
- less motion: a still picture; hidden: no timer runs.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_label_sample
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

from PySide6.QtCore import (  # noqa: E402
    QAbstractAnimation, QEvent, QPoint, QPointF, QRect, Qt, QTimer,
)
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication([])

from test_label_scale import Screen  # noqa: E402
from wait_support import assert_within, wait_out_timers  # noqa: E402
from whisperwriter.ui import label_place, motion  # noqa: E402
from whisperwriter.ui.label_sample import ASK_AGAIN, SampleLabel  # noqa: E402
from whisperwriter.ui.label_style import STYLES  # noqa: E402
from whisperwriter.ui.rec_indicator import RecIndicator  # noqa: E402
from whisperwriter.ui.setting_actions import SAMPLE_TEXT  # noqa: E402
from whisperwriter.ui.transcript_box import TranscriptBox  # noqa: E402
from whisperwriter.ui.widgets.live_animation import animations_of  # noqa: E402

AREA, MARGIN = QRect(0, 0, 1920, 1032), 11


def dispose(label):
    label.transcript_box().hide()
    label.hide()
    label.deleteLater()
    APP.sendPostedEvents(None, QEvent.DeferredDelete)


def running(widget):
    """The timers and animations of `widget` that run now."""
    return ([t for t in widget.findChildren(QTimer) if t.isActive()]
            + [a for a in animations_of(widget) if a.state() != QAbstractAnimation.Stopped])


class TheEdgeUnderThePointer(unittest.TestCase):
    """label_place.percent_for_edge, against the box laid out by the same functions as the real one."""

    @staticmethod
    def edges(label, percent, least=0):
        width = label_place.widest_box(AREA.width(), percent, MARGIN, least)
        left = label_place.box_left(AREA, MARGIN, label, width)
        return {'left': left, 'right': left + width}

    def test_the_dragged_edge_is_under_the_pointer(self):
        step = AREA.width() / 100
        # a label in the middle of the screen, near its left edge and near its right edge
        for x in (835, 60, 1600):
            label = QRect(x, 10, 250, 40)
            for side in ('left', 'right'):
                reach = [self.edges(label, percent)[side] for percent in range(20, 101)]
                for pointer in range(min(reach), max(reach) + 1, 7):
                    percent = label_place.percent_for_edge(AREA, MARGIN, label, side, pointer, 0, 60)
                    self.assertIn(percent, range(20, 101))
                    self.assertLessEqual(abs(self.edges(label, percent)[side] - pointer), step,
                                         (x, side, pointer, percent))

    def test_the_screen_holds_the_box(self):
        for x, edges in ((60, {'left': 11, 'right': 11 + 938}), (1600, {'left': 1909 - 938, 'right': 1909}),
                         (835, {'left': 491, 'right': 491 + 938})):
            self.assertEqual(self.edges(QRect(x, 10, 250, 40), 50), edges)

    def test_a_pointer_beyond_the_ends_gives_the_ends(self):
        label = QRect(835, 10, 250, 40)
        for side, outward in (('left', -1), ('right', 1)):
            self.assertEqual(label_place.percent_for_edge(
                AREA, MARGIN, label, side, 960 + outward * 5000, 0, 60), 100)
            self.assertEqual(label_place.percent_for_edge(
                AREA, MARGIN, label, side, 960 - outward * 5000, 0, 60), 20)

    def test_an_edge_that_does_not_move_keeps_the_width(self):
        # the screen holds the left edge of a box beside its left side: from some width on that edge
        # is the same for all, and to press it must not change anything
        label = QRect(60, 10, 250, 40)
        for now in (70, 85, 100):
            pointer = self.edges(label, now)['left']
            self.assertEqual(label_place.percent_for_edge(AREA, MARGIN, label, 'left', pointer, 0, now),
                             now)

    def test_a_least_width_counts(self):
        label = QRect(835, 10, 600, 40)
        self.assertEqual(self.edges(label, 20, 600), {'left': 835, 'right': 1435})
        # 20 to 32 % all give the least width: the one there is stays
        self.assertEqual(label_place.percent_for_edge(AREA, MARGIN, label, 'right', 1435, 600, 25), 25)


class Case(unittest.TestCase):
    def sample(self, place=(.5, 0.), percent=100, style='bar', screen=None):
        sample = SampleLabel(label_place.Place(*place), percent, STYLES[style], 80,
                             screen or Screen(1920, 1080))
        self.addCleanup(dispose, sample)
        sample.record()
        return sample, sample.transcript_box()


class TheWindows(Case):
    def test_the_flags_of_the_sample(self):
        sample, box = self.sample()
        for widget in (sample, box):
            flags = widget.windowFlags()
            for flag in (Qt.FramelessWindowHint, Qt.WindowStaysOnTopHint, Qt.Tool):
                self.assertEqual(flags & flag, flag)
            for flag in (Qt.X11BypassWindowManagerHint, Qt.WindowTransparentForInput,
                         Qt.WindowDoesNotAcceptFocus):
                self.assertFalse(flags & flag, flag)
            for attribute in (Qt.WA_ShowWithoutActivating, Qt.WA_TransparentForMouseEvents):
                self.assertFalse(widget.testAttribute(attribute), attribute)
            self.assertEqual(widget.focusPolicy(), Qt.StrongFocus)
            self.assertTrue(widget.isVisible())

    def test_the_recording_label_still_has_its_own(self):
        label = RecIndicator(position_source=lambda: 'top')
        self.addCleanup(dispose, label)
        for widget in (label, label.transcript_box()):
            for flag in (Qt.X11BypassWindowManagerHint, Qt.WindowTransparentForInput,
                         Qt.WindowDoesNotAcceptFocus):
                self.assertTrue(widget.windowFlags() & flag, flag)
            for attribute in (Qt.WA_ShowWithoutActivating, Qt.WA_TransparentForMouseEvents):
                self.assertTrue(widget.testAttribute(attribute), attribute)
            self.assertEqual(widget.focusPolicy(), Qt.NoFocus)
            self.assertFalse(widget.hasMouseTracking())
        self.assertIs(type(label.transcript_box()), TranscriptBox)

    def test_it_never_fades_under_the_pointer(self):
        sample, _box = self.sample()
        sample._cursor_source = lambda: sample.geometry().center()
        sample._tick_hover()
        self.assertEqual(sample.hover_opacity(), 1.0)
        self.assertIsNone(sample._hover_started)

    def test_the_same_rectangles_as_the_recording_label(self):
        state = {}
        real = RecIndicator(position_source=lambda: 'custom', place_source=lambda: state['place'],
                            style_source=lambda: STYLES[state['style']], opacity_source=lambda: 80,
                            box_width_source=lambda: state['percent'],
                            transcript_typing_source=lambda: 0)
        self.addCleanup(dispose, real)
        real._screen_for_label = lambda: state['screen']
        cases = 0
        for state['screen'] in (Screen(1920, 1080), Screen(2560, 1440, x=-2560)):
            for state['style'] in STYLES:
                sample = None
                for place in ((.5, 0.), (0., 1.), (1., .5), (.31, .77), (.9, .2)):
                    state['place'] = label_place.Place(*place)._asdict()
                    for state['percent'] in (20, 60, 100):
                        real.updateStatus('recording')
                        real.set_session_text(SAMPLE_TEXT)
                        if sample is None:
                            sample, box = self.sample(place, state['percent'], state['style'],
                                                      state['screen'])
                        else:           # the way the editor gets there
                            sample.put(label_place.Place(*place))
                            sample.set_percent(state['percent'])
                        self.assertEqual(sample.geometry(), real.geometry(), (state, place))
                        self.assertEqual(box.geometry(), real.transcript_box().geometry(), (state, place))
                        self.assertEqual(box.lines(), real.transcript_box().lines())
                        self.assertEqual(sample.square_corners(), real.square_corners())
                        area, margin, size, corner = sample.room()
                        self.assertEqual(label_place.spot(area, margin, sample.sample_place, size) + corner,
                                         sample.geometry().topLeft(), (state, place))
                        cases += 1
        self.assertEqual(cases, 2 * len(STYLES) * 5 * 3)

    def test_less_motion_shows_a_still_sample(self):
        for name in STYLES:
            with self.subTest(style=name):
                with mock.patch.object(motion, 'motion_reduced', return_value=True):
                    sample, box = self.sample(style=name)
                    self.assertEqual(running(sample) + running(box), [])
                    self.assertGreater(max(sample.levels()), .2)    # a picture of a voice
                sample, box = self.sample(style=name)               # the control: with motion it moves
                self.assertIn(sample.speech.timer, running(sample))

    def test_hidden_samples_have_no_running_timer(self):
        sample, box = self.sample()
        self.assertGreaterEqual(len(running(sample)), 3)        # the voice, the repaint, the breath
        sample.put_away()
        self.assertFalse(sample.isVisible() or box.isVisible())
        self.assertEqual(running(sample) + running(box), [])


class TheWindowManager(Case):
    def test_a_window_manager_that_moves_it_is_asked_again_twice_and_no_more(self):
        sample, box = self.sample()
        for widget in (sample, box):
            right = widget.asked()
            for showing in range(2):
                wrong = right.translated(37, 21)
                for turn in range(2):
                    QWidget.setGeometry(widget, wrong)          # what a window manager's answer does
                    self.assertEqual(widget.geometry(), wrong)
                    assert_within(self, lambda: widget.geometry() == right, f'turn {turn}')
                QWidget.setGeometry(widget, wrong)
                wait_out_timers(self, 0)
                self.assertEqual(widget.geometry(), wrong, 'asked a third time')
                widget.hide()
                widget.setGeometry(right)
                widget.show()

    def test_the_place_is_never_read_back(self):
        sample, box = self.sample()
        right = box.asked()
        QWidget.setGeometry(sample, sample.asked().translated(1, 1))    # awesome's border
        sample._sync_box()
        self.assertEqual(box.asked(), right)

    def test_a_late_answer_to_a_drag_is_no_surprise(self):
        sample, _box = self.sample()
        old = sample.asked()
        sample.put(label_place.Place(.31, .77))
        QWidget.setGeometry(sample, old)
        self.assertFalse(sample._again.isActive())
        self.assertEqual(sample._tries, ASK_AGAIN)


class TheEdges(Case):
    def mouse(self, widget, kind, x, y, buttons=Qt.LeftButton):
        local = QPoint(x, y) - widget.asked().topLeft()
        button = Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton
        APP.sendEvent(widget, QMouseEvent(kind, QPointF(local), QPointF(x, y), button, buttons,
                                          Qt.NoModifier))

    def test_an_edge_is_reported_where_the_pointer_takes_it(self):
        _sample, box = self.sample(percent=40)
        seen = []
        box.edgeDragged.connect(lambda side, x: seen.append((side, x)))
        rect = box.asked()
        y = rect.center().y()
        self.mouse(box, QEvent.MouseButtonPress, rect.left() + 3, y)
        self.mouse(box, QEvent.MouseMove, rect.left() + 3 - 50, y)
        self.mouse(box, QEvent.MouseButtonRelease, rect.left() - 47, y, Qt.NoButton)
        self.mouse(box, QEvent.MouseButtonPress, rect.right() - 2, y)
        self.mouse(box, QEvent.MouseMove, rect.right() - 2 + 30, y)
        self.mouse(box, QEvent.MouseButtonRelease, rect.right() + 28, y, Qt.NoButton)
        self.assertEqual(seen, [('left', rect.left() - 50), ('right', rect.left() + rect.width() + 30)])
        self.mouse(box, QEvent.MouseMove, rect.left(), y, Qt.NoButton)      # let go
        self.mouse(box, QEvent.MouseButtonPress, rect.center().x(), y)      # the middle is no edge
        self.mouse(box, QEvent.MouseMove, rect.center().x() + 9, y)
        self.assertEqual(len(seen), 2)

    def test_the_pointer_shows_where_an_edge_can_be_taken(self):
        _sample, box = self.sample(percent=40)
        rect = box.asked()
        shapes = []
        for x in (rect.left() + 1, rect.center().x(), rect.right() - 1):
            self.mouse(box, QEvent.MouseMove, x, rect.center().y(), Qt.NoButton)
            shapes.append(box.cursor().shape())
        self.assertEqual(shapes, [Qt.SizeHorCursor, Qt.ArrowCursor, Qt.SizeHorCursor])


if __name__ == '__main__':
    unittest.main()
