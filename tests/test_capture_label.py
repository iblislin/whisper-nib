# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The small label that stays on top while a window's sound is recorded (#376, ui/capture_label.py): what it
says, where it stands beside the status label in each place and style, and the transcript box that makes
room for it. The status label is the real one; the screens are invented.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_capture_label -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import itertools
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt, Signal  # noqa: E402
from PySide6.QtGui import QFontInfo  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from test_transcript_box import FakeScreen  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whisperwriter.transcripts import live_session as ls  # noqa: E402
from whisperwriter.ui import capture_label, motion, tokens  # noqa: E402
from whisperwriter.ui.label_place import PLACES, Place, spot  # noqa: E402
from whisperwriter.ui.label_style import STYLES  # noqa: E402
from whisperwriter.ui.rec_indicator import LABEL_FONT_FAMILY, RecIndicator, plain_label_font  # noqa: E402
from whisperwriter.ui.widgets.colour import qcolor  # noqa: E402

SCREEN = QRect(0, 0, 1920, 1080)
RIGHT_SCREEN = QRect(1920, 0, 1920, 1080)
NAME = 'Islet Meeting'


class Recording(QObject):
    """What the label asks of program_recording.ProgramRecording."""
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.name, self.elapsed, self.silent_since = None, 0.0, None

    def recording(self):
        return self.name is not None

    def source(self):
        return ls.AudioSource('m', self.name, True) if self.name else None

    def state(self):
        return ls.SessionState(phase=ls.RECORDING, elapsed_s=self.elapsed,
                               silent_since_s=self.silent_since) if self.name else None

    def begin(self, name=NAME, elapsed=0.0):
        self.name, self.silent_since = name, None
        self.at(elapsed)

    def at(self, elapsed):
        self.elapsed = elapsed
        self.changed.emit()

    def end(self):
        self.name = None
        self.changed.emit()


class Case(unittest.TestCase):
    position, style, playful, masked = 'top', 'bar', True, False
    custom = None                       # the place of the position 'custom' (#254)

    def setUp(self):
        self.opacity = 80
        self.screen = FakeScreen(SCREEN)
        self.status_screen = self.screen
        patch = mock.patch.object(motion, 'motion_reduced', side_effect=lambda: self.still)
        patch.start()
        self.addCleanup(patch.stop)
        self.still = True               # the places first; the way there has tests of its own
        self.recording = Recording()
        self.plugged_in = []
        self.invent_screens()
        self.status = self.make_status()
        self.label = self.make(self.status)

    def make_status(self):
        status = RecIndicator(position_source=lambda: self.position, playful_source=lambda: self.playful,
                              opacity_source=lambda: 80, style_source=lambda: STYLES[self.style],
                              cursor_source=lambda: QPoint(5, 900), transcript_typing_source=lambda: 0,
                              transcript_font_source=lambda: 'interface', place_source=lambda: self.custom)
        patch = mock.patch.object(status, '_screen_for_label', side_effect=lambda: self.on_screen(status))
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.away, status)
        return status

    def on_screen(self, status):
        status._screen = self.status_screen
        return self.status_screen

    def make(self, status, **over):
        label = capture_label.CaptureLabel(
            self.recording, status, position_source=lambda: self.position,
            playful_source=lambda: self.playful, opacity_source=lambda: self.opacity,
            place_source=lambda: self.custom, **{'platform_name': 'xcb', 'compositor_probe': lambda: not self.masked, **over})
        self.addCleanup(self.away, label)
        return label

    def invent_screens(self):
        """`screen` is the one under the pointer, `status_screen` the one of the next dictation."""
        for name, stand_in in (
                ('QGuiApplication', SimpleNamespace(
                    screens=lambda: [self.screen, self.status_screen, *self.plugged_in])),
                ('QApplication', SimpleNamespace(font=QApplication.font, screenAt=lambda _at: self.screen))):
            patch = mock.patch.object(capture_label, name, stand_in)
            patch.start()
            self.addCleanup(patch.stop)

    @staticmethod
    def away(widget):
        widget.hide()
        widget.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)

    def back(self):
        """The dictation is over, and so is the wait after it."""
        self.status.updateStatus('idle')
        self.assertTrue(self.label._return.isActive())
        self.label._return.stop()
        self.label._go_back()

    def margin(self, scale=0.75):
        return round(tokens.BADGE_MARGIN_EM * QFontInfo(APP.font()).pixelSize() * scale)


class WhatItSays(Case):
    def test_it_shows_for_as_long_as_the_recording(self):
        self.assertFalse(self.label.isVisible())
        self.recording.begin()
        self.assertTrue(self.label.isVisible())
        self.assertEqual(self.label.text(), 'Islet Meeting  0:00:00')
        self.recording.at(751.9)
        self.assertEqual(self.label.text(), 'Islet Meeting  0:12:31')
        self.recording.end()
        self.assertFalse(self.label.isVisible())

    def test_a_label_made_while_one_runs_shows_at_once(self):
        self.recording.begin()
        self.assertTrue(self.make(None).isVisible())

    def test_no_sound_for_a_while(self):
        self.recording.begin()
        self.recording.silent_since = 10.0
        self.recording.at(39.0)
        self.assertEqual(self.label.text(), 'Islet Meeting  0:00:39')
        self.recording.at(40.0)
        self.assertEqual(self.label.text(), 'Islet Meeting  沒有聲音')
        self.assertEqual(self.fill(), qcolor(tokens.ORANGE).rgb())
        self.recording.silent_since = None
        self.recording.at(41.0)
        self.assertEqual(self.label.text(), 'Islet Meeting  0:00:41')
        self.assertEqual(self.fill(), qcolor(tokens.LABEL_BACKGROUND).rgb())

    def fill(self):
        self.opacity = 100
        image = self.label.grab().toImage()
        return image.pixelColor(image.width() // 2, 3).rgb()

    def test_the_time_does_not_change_its_size(self):
        for self.playful in (True, False):
            sizes = set()
            for second in range(0, 3600, 37):
                self.recording.begin(elapsed=second)
                sizes.add((self.label.width(), self.label.height()))
            self.assertEqual(len(sizes), 1, f'playful={self.playful}: {sizes}')

    def test_a_long_name_is_cut_and_an_odd_one_is_one_line(self):
        self.recording.begin('A program with a very long name that nobody can read in passing')
        self.assertIn('…  0:00:00', self.label.text())
        self.assertLess(self.label.width(), 420)
        self.recording.end()
        self.recording.begin('one\ntwo\t three')
        self.assertEqual(self.label.text(), 'one two three  0:00:00')

    def test_the_status_label_s_look_at_three_quarters(self):
        self.recording.begin()
        self.status.updateStatus('transcribing')
        self.assertEqual(self.label._line.font.family(), LABEL_FONT_FAMILY)
        self.assertAlmostEqual(self.label._line.font.pointSizeF(), 0.75 * self.status.font().pointSizeF())
        self.playful = False
        self.recording.at(1.0)
        self.assertTrue(self.label._line.font.bold())
        self.assertNotEqual(self.label._line.font.family(), LABEL_FONT_FAMILY)

    def test_on_a_small_screen_it_stays_readable(self):
        self.screen = FakeScreen(QRect(0, 0, 1280, 720))
        self.recording.begin()
        self.assertAlmostEqual(self.label._line.font.pointSizeF(),
                               tokens.LABEL_SCALE_MIN * plain_label_font().pointSizeF())

    def test_it_is_painted_only_when_the_text_changes(self):
        self.recording.begin()
        with mock.patch.object(self.label, 'update') as update, \
                mock.patch.object(self.label, 'setGeometry') as geometry, \
                mock.patch.object(self.label, 'move') as move:
            for quarter in range(8):
                self.recording.at(quarter * 0.25)
            self.assertEqual(update.call_count, 1)
            geometry.assert_not_called()
            move.assert_not_called()

    def test_the_icon_is_read_once(self):
        self.recording.begin()
        self.label.grab()
        with mock.patch.object(capture_label.icons, 'pixmap') as pixmap:
            self.recording.at(5.0)
            self.label.grab()
        pixmap.assert_not_called()


class TheWindow(Case):
    def test_it_never_takes_the_focus_but_a_click(self):
        flags = self.label.windowFlags()
        self.assertTrue(flags & Qt.WindowType.WindowDoesNotAcceptFocus)
        self.assertTrue(flags & Qt.WindowType.WindowStaysOnTopHint)
        self.assertFalse(flags & Qt.WindowType.WindowTransparentForInput)
        self.assertTrue(self.label.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating))
        self.assertEqual(self.label.focusPolicy(), Qt.FocusPolicy.NoFocus)

    def test_a_click_asks_for_the_page_and_stops_nothing(self):
        asked = []
        self.label.clicked.connect(lambda: asked.append(1))
        self.recording.begin()
        QTest.mouseClick(self.label, Qt.MouseButton.RightButton)
        self.assertEqual(asked, [])
        QTest.mousePress(self.label, Qt.MouseButton.LeftButton)
        QTest.mouseRelease(self.label, Qt.MouseButton.LeftButton, pos=QPoint(-20, 5))
        self.assertEqual(asked, [], 'let go beside it')
        QTest.mouseClick(self.label, Qt.MouseButton.LeftButton)
        self.assertEqual(asked, [1])
        self.assertTrue(self.recording.recording())

    def test_without_a_compositor_it_is_cut_to_its_shape(self):
        self.masked = True
        label = self.make(None)
        self.assertFalse(label.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground))
        self.recording.begin()
        self.assertFalse(label.mask().isEmpty())
        self.assertFalse(label.mask().contains(QPoint(0, 0)))
        self.assertEqual(label.mask().boundingRect(), label.rect())


class WhereItStands(Case):
    """Every place and every style: nothing covers anything, all of it is on the screen."""

    def in_each(self, check):
        for self.position in ('top', 'bottom', 'left', 'right'):
            for self.style in STYLES:
                with self.subTest(position=self.position, style=self.style):
                    check()
                self.recording.end()
                self.status.end_session_text()
                self.status.hide()

    def test_alone_at_the_status_label_s_place(self):
        margin = self.margin()

        def check():
            self.recording.begin()
            at, middle = self.label.geometry(), SCREEN.center()
            if self.position in ('top', 'bottom'):
                self.assertLessEqual(abs(at.center().x() - middle.x()), 1)
                gap = at.top() if self.position == 'top' else SCREEN.bottom() - at.bottom()
            else:
                self.assertLessEqual(abs(at.center().y() - middle.y()), 1)
                gap = at.left() if self.position == 'left' else SCREEN.right() - at.right()
            self.assertEqual(gap, margin)
        self.in_each(check)

    def test_beside_the_status_label_and_its_box(self):
        def check():
            self.recording.begin()
            alone = self.label.geometry()
            self.status.updateStatus('recording')
            self.status.set_session_text('今天天氣很好我們一起去公園散步。' * 12)
            at, room, box = self.label.geometry(), self.status.room_taken(), self.status.transcript_box()
            self.assertTrue(box.isVisible(), 'control')
            self.assertFalse(at.intersects(room), (at, room))
            self.assertFalse(at.intersects(box.geometry()), (at, box.geometry()))
            self.assertFalse(box.geometry().intersects(self.status.geometry()))
            self.assertTrue(SCREEN.contains(at), at)
            if self.position in ('top', 'bottom'):
                self.assertGreater(at.left(), room.right(), 'at its right')
                self.assertLessEqual(abs(at.center().y() - self.status.middle().y()), 1)
            else:
                self.assertGreater(at.top(), room.bottom(), 'below it')
                self.assertLess(box.geometry().bottom(), self.status.middle().y(), 'the box is above')
            for state in ('transcribing', 'error'):
                self.status.updateStatus(state)
                self.assertFalse(self.label.geometry().intersects(self.status.geometry()),
                                 (state, self.label.geometry(), self.status.geometry()))
                self.assertTrue(SCREEN.contains(self.label.geometry()), state)
            self.status.end_session_text()
            self.back()
            self.assertEqual(self.label.geometry(), alone)
        self.in_each(check)

    def test_a_shorter_word_does_not_move_it(self):
        self.recording.begin()
        self.status.updateStatus('recording')
        at, wide = self.label.geometry(), self.status.width()
        self.status.updateStatus('transcribing')
        self.status.morph.setCurrentTime(self.status.morph.duration())
        self.assertLess(self.status.width(), wide, 'control')
        self.assertEqual(self.label.geometry(), at)

    def test_a_wide_notice_moves_it_on(self):
        self.recording.begin()
        self.status.updateStatus('recording')
        self.status.show_notice('已經貼上修正後的文字，' * 2, tokens.GREEN)
        self.assertGreater(self.label.geometry().left(), self.status.geometry().right())

    def test_no_room_at_the_right(self):
        """A status label near the right edge, then one as wide as the screen."""
        self.recording.begin()
        width = self.label.width()
        for room, side in ((QRect(1200, 12, 600, 60), 'left'), (QRect(200, 12, 1450, 60), 'cut'),
                           (QRect(270, 12, 1450, 60), 'cut left')):
            self.label._aside = capture_label.Aside(PLACES['top'], room, room.center(), False)
            self.label._place()
            at = self.label.geometry()
            self.assertTrue(SCREEN.contains(at), at)
            self.assertFalse(at.intersects(room))
            if side == 'left':
                self.assertLess(at.right(), room.left())
                self.assertEqual(at.width(), width)
            else:
                self.assertEqual(at.left() > room.right(), side == 'cut', 'the wider side')
                self.assertLess(at.width(), width)
                self.assertIn('0:00:00', self.label.text(), 'the time stays whole')

    def test_a_custom_place(self):
        """#254: the label can stand anywhere. Alone this one is there; beside it, it covers neither the
        status label nor its box, in the corners, at the edges and in between."""
        self.position = 'custom'
        words = '今天天氣很好我們一起去公園散步。' * 12
        for x, y in itertools.product((0., .2, .5, .8, 1.), repeat=2):
            self.custom = {'x': x, 'y': y}
            for self.style in ('bar', 'round'):
                with self.subTest(x=x, y=y, style=self.style):
                    self.recording.begin()
                    alone = self.label.geometry()
                    self.assertEqual(alone.topLeft(), spot(
                        SCREEN, self.margin(), Place(x, y), alone.size()))
                    self.status.updateStatus('recording')
                    self.status.set_session_text(words)
                    at, box = self.label.geometry(), self.status.transcript_box()
                    self.assertTrue(box.isVisible(), 'control')
                    self.assertTrue(SCREEN.contains(at), at)
                    self.assertFalse(at.intersects(self.status.room_taken()), at)
                    self.assertFalse(at.intersects(box.geometry()), (at, box.geometry()))
                    self.status.end_session_text()
                    self.back()
                    self.assertEqual(self.label.geometry(), alone)
                self.recording.end()
                self.status.end_session_text()
                self.status.hide()

    def test_with_the_status_label_switched_off_and_on(self):
        self.recording.begin()
        alone = self.label.geometry()
        self.status.updateStatus('recording')
        self.assertNotEqual(self.label.geometry(), alone)
        self.label.set_status_label(None)
        self.label._return.stop()
        self.label._go_back()
        self.assertEqual((self.label.isVisible(), self.label.geometry()), (True, alone))
        self.status.updateStatus('error')
        self.assertEqual(self.label.geometry(), alone, 'it is not listened to any more')
        again = self.make_status()
        self.label.set_status_label(again)
        again.updateStatus('recording')
        self.assertNotEqual(self.label.geometry(), alone)


class TwoScreens(Case):
    """The maintainer, 2026-12-25: the label goes with the dictation to its screen, and stays there."""

    def setUp(self):
        super().setUp()
        self.still = False              # it must be there at once although things may move
        self.first, self.other = self.plugged_in = [self.screen, FakeScreen(RIGHT_SCREEN)]

    def dictate_on(self, screen):
        self.status_screen = screen
        self.status.updateStatus('recording')
        self.assertTrue(screen.rect.contains(self.status.geometry()), 'control')

    def assert_beside(self):
        """Next to the status label, where it belongs, without any way there."""
        at, room = self.label.geometry(), self.status.room_taken()
        self.assertNotEqual(self.label.glide.state(), self.label.glide.State.Running)
        self.assertTrue(self.status_screen.rect.contains(at), at)
        self.assertFalse(at.intersects(room))
        if self.position in ('top', 'bottom'):
            self.assertGreater(at.left(), room.right())
            self.assertLessEqual(abs(at.center().y() - self.status.middle().y()), 1)
        else:
            self.assertGreater(at.top(), room.bottom())

    def test_it_appears_beside_a_dictation_on_the_other_screen(self):
        for self.position in ('top', 'bottom', 'left', 'right'):
            for self.style in ('bar', 'round'):
                with self.subTest(position=self.position, style=self.style):
                    self.recording.begin()
                    self.assertTrue(SCREEN.contains(self.label.geometry()), 'control')
                    self.dictate_on(self.other)
                    self.assert_beside()
                self.recording.end()
                self.status.hide()

    def test_the_box_is_above_only_over_the_small_label(self):
        """It was above on the other screen too, where nothing stood below."""
        for self.position in ('left', 'right'):
            with self.subTest(position=self.position):
                self.recording.begin()
                self.dictate_on(self.other)
                self.status.set_session_text('今天天氣很好我們一起去公園散步。')
                box = self.status.transcript_box().geometry()
                self.assertEqual(box.bottom() + 1, self.status.geometry().top())
                self.assert_beside()
            self.recording.end()
            self.status.end_session_text()
            self.status.hide()

    def test_it_stays_there_and_glides_to_the_place_of_the_status_label(self):
        self.recording.begin()
        alone = self.label.geometry()
        self.dictate_on(self.other)
        self.back()
        self.assertEqual(self.label.glide.state(), self.label.glide.State.Running)
        assert_within(self, lambda: self.label.geometry() == alone.translated(1920, 0), 'the way back')
        for second in range(1, 4):          # the pointer is on the first screen all the time
            self.recording.at(second)
        self.assertEqual(self.label.geometry(), alone.translated(1920, 0))

    def test_the_next_dictation_brings_it_back(self):
        self.recording.begin()
        self.dictate_on(self.other)
        self.status.updateStatus('idle')
        self.assertTrue(self.label._return.isActive(), 'control: it still waits on the other screen')
        self.dictate_on(self.first)
        self.assert_beside()
        self.assertFalse(self.label._return.isActive())

    def test_a_glide_on_the_first_screen_ends_with_it(self):
        self.recording.begin()
        self.dictate_on(self.first)
        self.assertEqual(self.label.glide.state(), self.label.glide.State.Running, 'control')
        self.status.updateStatus('idle')
        self.dictate_on(self.other)
        self.assert_beside()

    def test_its_screen_is_unplugged(self):
        self.recording.begin()
        alone = self.label.geometry()
        self.dictate_on(self.other)
        self.back()
        self.status_screen = self.first
        self.plugged_in = [self.first]
        self.recording.at(1.0)              # (it was on its way back over there)
        assert_within(self, lambda: self.label.geometry() == alone, 'its place on the screen that is left')

    def test_the_pointer_alone_does_not_move_it(self):
        self.recording.begin()
        alone = self.label.geometry()
        self.status_screen, self.screen = self.first, self.other     # the pointer has gone over
        for second in range(1, 4):
            self.recording.at(second)
        self.assertEqual(self.label.geometry(), alone)

    def test_a_recording_that_begins_during_a_dictation_elsewhere(self):
        """The user has just clicked on this screen: it stays until the next dictation begins."""
        self.dictate_on(self.other)
        self.recording.begin()
        alone = self.label.geometry()
        self.assertTrue(SCREEN.contains(alone))
        self.status.updateStatus('transcribing')
        self.assertEqual(self.label.geometry(), alone)
        self.status.updateStatus('idle')
        self.dictate_on(self.other)
        self.assert_beside()

    def test_the_size_is_the_new_screen_s_at_once(self):
        large = FakeScreen(QRect(1920, 0, 2560, 1440))
        self.recording.begin()
        before = self.label._line.font.pointSizeF()
        painted = []
        paint = self.label.paintEvent
        with mock.patch.object(self.label, 'paintEvent',
                               lambda event: painted.append(self.label._line.font.pointSizeF()) or paint(event)):
            self.dictate_on(large)
            self.label.repaint()
        self.assertAlmostEqual(self.label._line.font.pointSizeF(), before / 0.75)
        self.assertEqual(set(painted) - {self.label._line.font.pointSizeF()}, set(), 'no old frame there')
        self.assert_beside()

    def test_without_the_status_label(self):
        self.label.set_status_label(None)
        self.recording.begin()
        alone = self.label.geometry()
        self.screen = self.other            # the pointer is there when the dictation begins
        self.status_screen = self.first
        self.assertEqual(self.label.geometry(), alone)
        self.label.dictation('recording')
        self.assertEqual(self.label.geometry(), alone.translated(1920, 0))
        self.screen = self.first
        self.status_screen = self.other
        for status in ('transcribing', 'recording'):        # one dictation
            self.label.dictation(status)
        self.assertEqual(self.label.geometry(), alone.translated(1920, 0))
        self.label.dictation('idle')
        self.label.dictation('recording')
        self.assertEqual(self.label.geometry(), alone)

    def test_with_the_status_label_the_word_of_a_dictation_changes_nothing(self):
        self.recording.begin()
        alone = self.label.geometry()
        self.screen, self.status_screen = self.other, self.first
        self.label.dictation('recording')
        self.assertEqual(self.label.geometry(), alone)


class TheBox(Case):
    """At the left and the right the transcript box goes above, for a whole dictation or not at all."""
    position = 'left'

    def said(self):
        self.status.set_session_text('今天天氣很好我們一起去公園散步。')
        return self.status.transcript_box().geometry()

    def assert_above(self, above):
        box, label = self.status.transcript_box().geometry(), self.status.geometry()
        if above:
            self.assertEqual(box.bottom() + 1, label.top())
            self.assertEqual(self.status.shared_edge(), 'top')
        else:
            self.assertEqual(box.top(), label.bottom() + 1)
            self.assertEqual(self.status.shared_edge(), 'bottom')

    def test_without_a_recording_nothing_changes(self):
        self.status.updateStatus('recording')
        self.said()
        self.assert_above(False)

    def test_at_the_top_and_the_bottom_it_is_where_it_was(self):
        for self.position, above in (('top', False), ('bottom', True)):
            for runs in (True, False):
                with self.subTest(position=self.position, runs=runs):
                    self.recording.begin() if runs else self.recording.end()
                    self.status.updateStatus('recording')
                    self.said()
                    self.assert_above(above)
                    self.status.end_session_text()
                    self.status.hide()

    def test_a_recording_that_ends_does_not_move_it(self):
        self.recording.begin()
        self.status.updateStatus('recording')
        at = self.said()
        self.assert_above(True)
        self.recording.end()
        self.status.updateStatus('transcribing')
        self.assertEqual(self.said(), at)
        self.assert_above(True)
        self.status.end_session_text()
        self.status.updateStatus('idle')
        self.status.updateStatus('recording')
        self.said()
        self.assert_above(False)

    def test_a_recording_that_begins_goes_above_a_box_that_stands_below(self):
        self.status.updateStatus('recording')
        at = self.said()
        self.recording.begin()
        self.assertEqual(self.said(), at)
        self.assert_above(False)
        self.assertLess(self.label.geometry().bottom(), self.status.geometry().top())
        self.status.end_session_text()
        self.back()
        self.status.updateStatus('recording')
        self.said()
        self.assert_above(True)
        self.assertGreater(self.label.geometry().top(), self.status.geometry().bottom())


class TheWayThere(Case):
    def setUp(self):
        super().setUp()
        self.still = False
        self.recording.begin()
        self.alone = self.label.geometry()

    def runs(self):
        return self.label.glide.state() == self.label.glide.State.Running

    def end_of_the_glide(self):
        assert_within(self, lambda: not self.runs(), 'the end of the glide')

    def test_it_glides_aside_and_the_status_label_does_not_wait(self):
        self.status.updateStatus('recording')
        self.assertTrue(self.status.isVisible())
        self.assertEqual(self.label.geometry(), self.alone)
        self.assertTrue(self.runs())
        self.label.glide.pause()
        self.label.glide.setCurrentTime(capture_label.GLIDE_MS // 2)
        half = self.label.pos()
        self.assertTrue(self.alone.left() < half.x() < self.label._goal.left())
        self.label.glide.resume()
        self.end_of_the_glide()
        self.assertEqual(self.label.geometry(), self.label._goal)
        self.assertGreater(self.label.geometry().left(), self.status.geometry().right())

    def test_a_new_second_on_the_way_does_not_end_the_glide(self):
        self.status.updateStatus('recording')
        self.recording.at(1.0)
        self.assertTrue(self.runs())
        self.end_of_the_glide()
        self.assertEqual(self.label.geometry(), self.label._goal)

    def test_two_dictations_close_together(self):
        self.status.updateStatus('recording')
        self.end_of_the_glide()
        aside = self.label.geometry()
        for _ in range(3):
            self.status.updateStatus('idle')
            self.assertFalse(self.runs())
            self.assertEqual(self.label.geometry(), aside)
            self.status.updateStatus('recording')
            self.assertFalse(self.runs())
            self.assertFalse(self.label._return.isActive())

    def test_back_after_a_moment(self):
        self.status.updateStatus('recording')
        self.end_of_the_glide()
        self.label._return.setInterval(1)
        self.status.updateStatus('idle')
        assert_within(self, lambda: self.label.geometry() == self.alone, 'the way back')
        self.assertEqual(capture_label.RETURN_MS, 1200)

    def test_it_waits_for_the_last_words_in_the_box(self):
        self.status.updateStatus('recording')
        self.status.set_session_text('今天天氣很好')
        self.status.updateStatus('idle')
        self.assertTrue(self.status.transcript_box().isVisible(), 'control')
        self.label._return.stop()
        self.label._go_back()
        self.assertIsNotNone(self.label._aside)
        self.assertTrue(self.label._return.isActive())

    def test_less_motion(self):
        self.still = True
        self.status.updateStatus('recording')
        self.assertFalse(self.runs())
        self.assertGreater(self.label.geometry().left(), self.status.geometry().right())

    def test_the_end_of_the_recording_on_the_way(self):
        self.status.updateStatus('recording')
        self.recording.end()
        self.assertFalse(self.runs())
        self.assertFalse(self.label._return.isActive())
        self.assertFalse(self.label.isVisible())


if __name__ == '__main__':
    unittest.main()
