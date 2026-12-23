# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#255: the round styles of the floating status label (ui/round_label.py, drawn by RecIndicator).

- the window holds the ripples, stays inside the screen, and the disc never moves between the states;
- a notice stands beside the disc, inside the screen at all four positions; the transcript box keeps
  clear of the ripples;
- only what moved is painted again, and that gives the same picture as painting everything;
- less motion, and a window without a compositor: no ripples, the loudness still shows;
- the playful texts and the seasonal icons belong to the bar.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_round_label
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import math
import random
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())

from PySide6.QtCore import QAbstractAnimation, QPoint, QRect, Qt  # noqa: E402
from PySide6.QtGui import QImage, QPainter, QRegion  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])

from whisperwriter.ui import motion, rec_indicator, round_label  # noqa: E402
from whisperwriter.ui.label_style import (  # noqa: E402
    BAR, SPECTRUM_BANDS, STYLES, LabelStyle, style_named)
from whisperwriter.ui.rec_indicator import RecIndicator  # noqa: E402

ROUND = ('ring', 'round', 'wavy')
LONG = '已刪除 12 個字，但貼上失敗；修正後的文字在剪貼簿，請按 Ctrl+V。' * 3
FAR = QPoint(-5000, -5000)


class Screen:
    def __init__(self, width, height):
        self.full = QRect(0, 0, width, height)

    def geometry(self):
        return self.full

    def availableGeometry(self):    # noqa: N802
        return self.full.adjusted(0, 0, 0, -48)


class Case(unittest.TestCase):
    def setUp(self):
        self.position, self.style, self.pointer, self.now = 'bottom', STYLES['wavy'], FAR, 100.0
        self.screen = Screen(2560, 1440)
        self.spoken = 0             # levels so far: where in a syllable the voice is
        less = mock.patch.object(motion, 'motion_reduced', side_effect=lambda: self.less_motion)
        self.less_motion = False
        less.start()
        self.addCleanup(less.stop)

    def make(self, masked=False, playful=False):
        badge = RecIndicator(platform_name='xcb' if masked else None, compositor_probe=lambda: False,
                             position_source=lambda: self.position, playful_source=lambda: playful,
                             opacity_source=lambda: 80, cursor_source=lambda: self.pointer,
                             clock=lambda: self.now, transcript_typing_source=lambda: 0,
                             style_source=lambda: self.style)
        badge._face._rng = random.Random(7)
        badge._screen_for_label = lambda: self.screen
        self.addCleanup(badge.deleteLater)
        self.addCleanup(badge.transcript_box().hide)
        self.addCleanup(badge.hide)
        return badge

    def speak(self, badge, blocks, height=0.7, after=None):
        """`blocks` levels of loud syllables, a tick of the repaint timer after each."""
        for _ in range(blocks):
            self.now += 0.03
            self.spoken += 1
            level = (0.03 + height * abs(math.sin(math.pi * self.spoken / 8))) ** 2
            badge.push_level(level)
            if self.style.spectrum:     # as the recorder does for a label that shows one
                badge.push_bands((level ** 0.5 if height else 0.0,) * SPECTRUM_BANDS)
            if after:
                after()
            else:
                badge._repaint_levels()

    @staticmethod
    def disc_centre(badge):
        return badge.geometry().topLeft() + badge._disc_centre().toPoint()


def painted(badge, image=None, region=None):
    """The label drawn into an image: all of it, or only `region` over what `image` holds."""
    image = image or QImage(badge.size(), QImage.Format_ARGB32_Premultiplied)
    painter = QPainter(image)
    if region is not None:
        painter.setClipRegion(region)
    painter.setCompositionMode(QPainter.CompositionMode_Source)
    painter.fillRect(image.rect(), Qt.transparent)
    painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
    badge._paint_label(painter)
    painter.end()
    return image


class Styles(unittest.TestCase):
    def test_the_four_styles(self):
        self.assertEqual(list(STYLES), ['bar', 'ring', 'round', 'wavy'])
        self.assertFalse(BAR.round)
        self.assertEqual([(STYLES[n].wave, STYLES[n].ripples) for n in ROUND],
                         [(True, True), (False, True), (False, True)])
        self.assertEqual([STYLES[n].irregularity for n in ROUND], [0.0, 0.0, 0.7])
        self.assertTrue(STYLES['wavy'].follows_voice)

    def test_an_unknown_name_is_the_bar(self):
        for name in (None, '', 'square'):
            self.assertIs(style_named(name), BAR)

    def test_a_label_nobody_chose_a_style_for_is_the_bar(self):
        badge = RecIndicator()
        self.addCleanup(badge.deleteLater)
        self.addCleanup(badge.hide)
        badge.updateStatus('recording')
        self.assertIs(badge.style(), BAR)
        self.assertEqual(badge.pulse.state(), QAbstractAnimation.Running)


class Place(Case):
    def test_the_window_stays_inside_the_screen_in_every_state_and_position(self):
        for width, height in ((2560, 1440), (1024, 768), (1080, 1920)):
            self.screen = Screen(width, height)
            for name in ROUND:
                for self.position in ('top', 'bottom', 'left', 'right'):
                    self.style = STYLES[name]
                    badge = self.make()
                    where = (width, name, self.position)
                    centres = set()
                    for show in (lambda: badge.updateStatus('recording'),
                                 lambda: badge.updateStatus('transcribing'),
                                 lambda: badge.updateStatus('error'),
                                 lambda: badge.show_notice(LONG, '#21BA45', icon='copy')):
                        show()
                        area = self.screen.availableGeometry()
                        self.assertTrue(area.contains(badge.geometry()), where)
                        centres.add(self.disc_centre(badge).toTuple())
                    self.assertEqual(len(centres), 1, where)            # the disc never moved
                    self.assertGreater(len(badge._notice_lines), 1 if width < 1200 else 0, where)
                    notice = badge._notice_rect()
                    disc = badge._disc_centre().x()
                    self.assertEqual(notice.center().x() < disc, self.position == 'right', where)
                    badge.hide()

    def test_the_disc_follows_the_scale_of_the_screen(self):
        badge = self.make()
        badge.updateStatus('recording')
        large = badge._disc_radius()
        badge.updateStatus('idle')
        self.screen = Screen(1280, 720)
        badge.updateStatus('recording')
        self.assertAlmostEqual(badge._disc_radius(), large / 2)

    def test_the_ripples_have_room_in_the_window(self):
        for name in ROUND:
            self.style = STYLES[name]
            badge = self.make()
            badge.updateStatus('recording')
            half = badge.width() / 2
            for _ in range(20):
                self.speak(badge, 30)
                face = badge.face()
                for ripple in face.ripples:
                    self.assertLessEqual(face._reach_of(ripple, self.now) * badge._disc_radius(), half)

    def test_the_transcript_box_keeps_clear_of_the_ripples_and_does_not_move(self):
        for self.position in ('top', 'bottom', 'left', 'right'):
            badge = self.make()
            badge.updateStatus('recording')
            badge.set_session_text('今天天氣很好')
            box = badge.transcript_box()
            place = box.geometry()
            self.assertFalse(place.intersects(badge.geometry()), self.position)
            self.assertLess(place.width(), 2 * badge.width())       # as narrow as its text
            self.assertEqual(box.square_corners(), set())
            badge.updateStatus('transcribing')
            self.assertEqual(box.geometry(), place, self.position)
            badge.end_session_text()

    def test_a_change_of_style_reaches_the_next_label(self):
        badge = self.make()
        self.style = BAR
        badge.updateStatus('recording')
        bar = badge.size()
        self.style = STYLES['round']
        self.assertEqual(badge.size(), bar)
        badge.updateStatus('transcribing')          # from a bar to a disc: no morph between them
        self.assertTrue(badge.style().round)
        self.assertEqual(badge.width(), badge.height())
        self.style = BAR
        badge.updateStatus('recording')
        self.assertEqual(badge.size(), bar)


class Behaviour(Case):
    def test_it_is_as_inert_as_the_bar(self):
        badge = self.make()
        badge.updateStatus('recording')
        for flag in (Qt.WindowTransparentForInput, Qt.WindowDoesNotAcceptFocus, Qt.WindowStaysOnTopHint):
            self.assertTrue(badge.windowFlags() & flag, flag)

    def test_the_states_have_an_accessible_name_and_no_playful_text(self):
        badge = self.make(playful=True)
        for status, name in (('recording', 'REC'), ('transcribing', '轉寫中'), ('error', '錯誤')):
            badge.updateStatus(status)
            self.assertEqual((badge.text(), badge.accessibleName()), (name, name))

    def test_speech_sends_ripples_out_and_hiding_ends_them(self):
        badge = self.make()
        badge.updateStatus('recording')
        self.speak(badge, 60)
        self.assertGreater(len(badge.face().ripples), 0)
        badge.updateStatus('transcribing')
        self.assertEqual(badge.face().ripples, [])
        self.assertFalse(badge._wave)

    def test_levels_that_arrive_all_at_once_send_one_ripple(self):
        badge = self.make()
        badge.updateStatus('recording')
        for i in range(48):         # the interface was busy for 1.4 s
            badge.push_level((0.03 + 0.7 * abs(math.sin(math.pi * i / 8))) ** 2)
        self.assertEqual(len(badge.face().ripples), 1)

    def test_the_pointer_fades_the_label_over_the_disc_but_not_over_its_ripples(self):
        badge = self.make()
        badge.updateStatus('recording')
        self.pointer = self.disc_centre(badge)
        self.assertTrue(badge._pointer_over_label())
        self.pointer = badge.geometry().topLeft() + QPoint(3, 3)
        self.assertFalse(badge._pointer_over_label())

    def test_the_progress_ring_grows_clockwise_from_the_top(self):
        badge = self.make()
        badge.updateStatus('transcribing')
        badge.morph.stop()
        badge.set_progress(0.5)
        self.now += 1
        badge._tick_progress()
        image = painted(badge)
        centre, r = badge._disc_centre(), round_label.RING_RADIUS * badge._disc_radius()
        right, left = (image.pixelColor(round(centre.x() + side * r), round(centre.y())) for side in (1, -1))
        self.assertGreater(right.blue() - right.red(), 60)
        self.assertLess(abs(left.blue() - left.red()), 10)


class Repaint(Case):
    def test_painting_what_changed_gives_the_same_picture_as_painting_everything(self):
        styles = [STYLES[name] for name in ROUND]
        styles += [LabelStyle(round=True, wave=True, ripples=True, irregularity=1.0),
                   LabelStyle(round=True, wave=False, ripples=False)]
        for self.style in styles:
            badge = self.make()
            badge.updateStatus('recording')
            asked = []
            badge.update = lambda region=None: asked.append(region)
            kept = painted(badge)
            parts = 0
            for frame in range(90):
                asked.clear()
                self.speak(badge, 1 if frame % 40 < 25 else 0, height=0.4 + 0.3 * (frame % 3) / 2)
                if frame % 40 >= 25:            # a frame without a new level
                    self.now += 0.033
                    badge._repaint_levels()
                region = QRegion()
                for part in asked:
                    region += part if part is not None else QRegion(badge.rect())
                if region.isEmpty():
                    self.assertEqual(kept, painted(badge), (self.style, frame, 'nothing asked for'))
                    continue
                parts += 1
                kept = painted(badge, kept, region)
                self.assertEqual(kept, painted(badge), (self.style, frame))
            self.assertGreater(parts, 20, 'control: something moved')
            badge.hide()

    def test_the_ripples_do_not_ask_for_the_middle_of_the_disc(self):
        self.style = STYLES['round']
        badge = self.make()
        badge.updateStatus('recording')
        self.speak(badge, 40)
        self.now += 0.03
        region = badge.face().tick(badge._disc_centre(), badge._disc_radius())
        self.assertFalse(region.isEmpty())
        self.assertFalse(region.contains(badge._disc_centre().toPoint()))

    def test_at_most_one_repaint_a_tick_and_no_other_animation(self):
        for name in ROUND:
            self.style = STYLES[name]
            badge = self.make()
            badge.updateStatus('recording')
            asked = []
            badge.update = lambda *region: asked.append(region)
            self.speak(badge, 30, after=lambda: None)
            self.assertEqual(asked, [], 'a level alone paints nothing')
            badge._repaint_levels()
            self.assertEqual(len(asked), 1)
            self.assertNotEqual(badge.pulse.state(), QAbstractAnimation.Running)
            self.assertLessEqual(1000 / badge._level_timer.interval(), 31)
            badge.hide()
            self.assertFalse(badge._level_timer.isActive())


class WithoutRipples(Case):
    def white(self, badge):
        """How many white pixels the label has outside its logo."""
        image, centre = painted(badge), badge._disc_centre()
        far = 0.7 * badge._disc_radius()
        return sum(1 for x in range(image.width()) for y in range(image.height())
                   if math.hypot(x + 0.5 - centre.x(), y + 0.5 - centre.y()) > far
                   and image.pixelColor(x, y).green() > 200)

    def test_less_motion_stands_still_and_still_shows_the_loudness(self):
        self.less_motion = True
        for name in ROUND:
            self.style = STYLES[name]
            badge = self.make()
            badge.updateStatus('recording')
            self.speak(badge, 40, height=0.0)
            quiet = self.white(badge)
            pictures = []
            asked = []
            badge.update = lambda *region: asked.append(self.now)
            for _ in range(8):
                self.speak(badge, 10)
                pictures.append(self.white(badge))
            self.assertGreater(max(pictures), 2 * quiet, name)
            self.assertEqual(badge.face().ripples, [], name)
            gaps = [b - a for a, b in zip(asked, asked[1:])]
            self.assertTrue(gaps and min(gaps) >= 0.5 - 1e-6, (name, gaps))     # twice a second at most
            badge.hide()

    def test_without_a_compositor_the_window_is_the_disc_and_the_loudness_shows(self):
        for name in ROUND:
            self.style = STYLES[name]
            badge = self.make(masked=True)
            badge.updateStatus('recording')
            self.assertLess(badge.width(), 2.1 * badge._disc_radius() + 4, name)
            self.speak(badge, 60, height=0.0)
            quiet = self.white(badge)
            self.speak(badge, 20)
            self.assertEqual(badge.face().ripples, [])
            self.assertGreater(self.white(badge), quiet, name)
            corner = QPoint(1, 1)
            self.assertFalse(badge.mask().contains(corner))
            self.assertTrue(badge.mask().contains(badge._disc_centre().toPoint()))
            badge.show_notice('已複製', '#21BA45')
            self.assertTrue(badge.mask().contains(badge._notice_rect().center()))
            badge.hide()

    def test_both_parts_switched_off_leave_the_loudness(self):
        self.style = LabelStyle(round=True, wave=False, ripples=False)
        badge = self.make()
        badge.updateStatus('recording')
        quiet = self.white(badge)
        self.speak(badge, 20)
        self.assertGreater(self.white(badge), quiet)


class Unchanged(unittest.TestCase):
    def test_every_status_the_bar_knows_is_drawn_by_the_round_ones(self):
        self.assertEqual(set(rec_indicator.STYLES), {'recording', 'transcribing', 'error'})


if __name__ == '__main__':
    unittest.main()
