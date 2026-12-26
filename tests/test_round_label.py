# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#255: the round styles of the floating status label (ui/round_label.py, drawn by RecIndicator).

- the window holds the ripples, stays inside the screen, and the disc never moves between the states;
- a notice stands beside the disc, inside the screen at all four positions; the transcript box keeps
  clear of the ripples;
- only what moved is painted again, and that gives the same picture as painting everything;
- less motion, and a window without a compositor: no ripples, the loudness still shows;
- while transcribing: a turning arc with no progress to show, a ring with one, full before it goes,
  both carved into the disc, as is the logo; an error and a notice have them in their colour;
- while recording the logo stands out of the disc; it goes from
  there to the engraved one with the disc's colour (#297), with no picture drawn anew in a frame;
- what moves is stepped at the pace of the label's screen (#297), everything else 30 times a second;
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

from PySide6.QtCore import QAbstractAnimation, QByteArray, QPoint, QPointF, QRect, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QImage, QPainter, QRegion  # noqa: E402
from PySide6.QtSvg import QSvgRenderer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])

from whisperwriter import icons  # noqa: E402
from whisperwriter.ui import motion, rec_indicator, round_label, tokens, transcript_box  # noqa: E402
from whisperwriter.ui.label_style import (  # noqa: E402
    BAR, SPECTRUM_BANDS, STYLES, LabelStyle, style_named)
from whisperwriter.ui.rec_indicator import RecIndicator  # noqa: E402
from whisperwriter.ui.voice_ripples import LIFE_S  # noqa: E402

ROUND = ('ring', 'round', 'wavy')
LONG = '已刪除 12 個字，但貼上失敗；修正後的文字在剪貼簿，請按 Ctrl+V。' * 3
FAR = QPoint(-5000, -5000)


class Screen:
    def __init__(self, width, height, refreshes=60.0):
        self.full = QRect(0, 0, width, height)
        self.refreshes = refreshes

    def refreshRate(self):    # noqa: N802
        return self.refreshes

    def geometry(self):
        return self.full

    def availableGeometry(self):    # noqa: N802
        return self.full.adjusted(0, 0, 0, -48)


class Case(unittest.TestCase):
    def setUp(self):
        self.position, self.style, self.pointer, self.now = 'bottom', STYLES['wavy'], FAR, 100.0
        self.place = None           # misc.status_place, for the position 'custom' (#254)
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
                             style_source=lambda: self.style, place_source=lambda: self.place)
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
                    for show in (lambda: badge.show_notice(LONG, '#21BA45', icon='copy'),
                                 lambda: badge.updateStatus('recording'),
                                 lambda: badge.updateStatus('transcribing'),
                                 lambda: badge.updateStatus('error'),
                                 badge.hide,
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


# shares of the free room (#254): the corners, the middle and places between
ANYWHERE = ((0., 0.), (1., 0.), (0., 1.), (1., 1.), (.5, .5), (.31, .77), (.9, .1))


class CustomPlace(Case):
    """#254: a round label at any place of `misc.status_place`."""

    def setUp(self):
        super().setUp()
        self.position = 'custom'

    def states(self, badge):
        for show in (lambda: badge.updateStatus('recording'),
                     lambda: badge.updateStatus('transcribing'),
                     lambda: badge.updateStatus('error'),
                     lambda: badge.show_notice(LONG, '#21BA45', icon='copy')):
            show()
            yield

    def test_the_disc_does_not_move_between_the_states_at_any_place(self):
        for name in ROUND:
            for x, y in ANYWHERE:
                self.style, self.place = STYLES[name], {'x': x, 'y': y}
                badge = self.make()
                centres = {self.disc_centre(badge).toTuple() for _ in self.states(badge)}
                self.assertEqual(len(centres), 1, (name, x, y))
                badge.hide()

    def test_the_ripples_are_inside_the_screen_in_every_corner(self):
        for width, height in ((2560, 1440), (1024, 768), (1080, 1920)):
            self.screen = Screen(width, height)
            area = self.screen.availableGeometry()
            for name in ROUND:
                for x, y in ANYWHERE:
                    self.style, self.place = STYLES[name], {'x': x, 'y': y}
                    badge = self.make()
                    for _ in self.states(badge):
                        self.assertTrue(area.contains(badge.geometry()), (width, name, x, y))
                    badge.updateStatus('recording')
                    centre = self.disc_centre(badge)
                    room = badge.face().reach() * badge._disc_radius()     # as far as a ripple goes
                    for side in (centre.x() - area.left(), area.left() + area.width() - centre.x(),
                                 centre.y() - area.top(), area.top() + area.height() - centre.y()):
                        self.assertGreaterEqual(side, room, (width, name, x, y))
                    badge.hide()

    def test_a_notice_opens_to_the_side_with_more_room(self):
        for x, left in ((0., False), (.31, False), (.5, False), (.51, True), (1., True)):
            self.place = {'x': x, 'y': .3}
            badge = self.make()
            badge.updateStatus('error')
            self.assertEqual(badge._notice_rect().center().x() < badge._disc_centre().x(), left, x)
            badge.hide()

    def test_the_box_keeps_clear_of_the_disc_above_it_in_the_lower_half(self):
        for y, above in ((.2, False), (.5, False), (.77, True)):
            self.place = {'x': .31, 'y': y}
            badge = self.make()
            badge.updateStatus('recording')
            badge.set_session_text('今天天氣很好')
            box = badge.transcript_box().geometry()
            self.assertFalse(box.intersects(badge.geometry()), y)
            self.assertEqual(box.center().y() < badge.geometry().center().y(), above, y)
            badge.end_session_text()
            badge.hide()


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
        self.assertFalse(badge._wave)
        self.assertGreater(len(badge.face().ripples), 0, 'they fade with the disc')
        self.now += tokens.DURATION_FAST_MS / 1000
        badge._repaint_levels()
        self.assertEqual(badge.face().ripples, [])
        for end in ('idle', 'error'):
            badge.updateStatus('recording')
            self.speak(badge, 60)
            self.assertGreater(len(badge.face().ripples), 0)
            badge.updateStatus('transcribing')
            badge.updateStatus(end)
            self.assertEqual(badge.face().ripples, [], end)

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

    def test_the_bars_lines_are_made_when_the_bands_change_not_in_each_frame_of_a_ripple(self):
        self.style = STYLES['ring']
        badge = self.make()
        badge.updateStatus('recording')
        self.speak(badge, 40)
        made = []
        bar = round_label.RoundFace._bar
        with mock.patch.object(round_label.RoundFace, '_bar',
                               staticmethod(lambda *a: made.append(a) or bar(*a))):
            painted(badge)
            made.clear()
            for _ in range(5):              # the screen's frames between two levels
                self.now += 1 / 144
                painted(badge)
            self.assertTrue(badge.face().rippling(), 'control: a ripple is on its way')
            self.assertEqual(made, [])
            badge.push_bands((0.9,) * SPECTRUM_BANDS)
            kept = painted(badge)
            self.assertEqual(len(made), 2 * SPECTRUM_BANDS)
        badge.face()._spectrum = None
        self.assertEqual(kept, painted(badge), 'the kept lines give the same picture')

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
            badge.updateStatus('idle')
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


def ring_colours(badge):
    """The pixels on the ring's floor, every degree clockwise from 12 o'clock: its middle line, 2 px down,
    out of the shade that falls from above."""
    image, centre = painted(badge), badge._disc_centre() + QPointF(0, 2)
    r = round_label.RING_RADIUS * badge._disc_radius()
    return [image.pixelColor(int(centre.x() + r * math.sin(math.radians(a))),
                             int(centre.y() - r * math.cos(math.radians(a)))) for a in range(360)]


def filled(badge):
    """The degrees of the ring drawn in the blue of the progress."""
    return {a for a, c in enumerate(ring_colours(badge)) if c.blue() - c.red() > 60}


class Ring(Case):
    """#255: the ring of a round label while transcribing: a turning arc with no progress to show,
    the progress with one, full before a successful take's label goes."""

    TURN_S = tokens.LOGO_SPIN_MS / 1000

    def transcribing(self, style='wavy'):
        self.style = STYLES[style]
        badge = self.make()
        badge.updateStatus('recording')
        badge.updateStatus('transcribing')
        badge.morph.stop()
        return badge

    def tick(self, badge, seconds=0.033):
        self.now += seconds
        badge._repaint_levels()

    def succeed(self, badge):
        """What ResultThread sends at the end of a long take: progress gone, then 'idle'."""
        badge.set_progress(None)
        badge.updateStatus('idle')

    def test_a_short_take_has_an_arc_that_turns_in_the_empty_track(self):
        for name in ROUND:
            badge = self.transcribing(name)
            plain = ring_colours(badge)[200]                  # the track, opposite the arc
            for _ in range(int(self.TURN_S * 30) + 3):
                self.tick(badge)
                arc = filled(badge)
                self.assertTrue(80 <= len(arc) <= 110, (name, len(arc)))
                away = (min(arc, key=lambda a: (a - 1) % 360 not in arc) + 225) % 360
                self.assertEqual(ring_colours(badge)[away], plain, name)
            badge.hide()

    def test_the_track_is_the_grey_the_logo_is_engraved_in(self):
        badge = self.transcribing()
        floor, shadow = icons.round_engraved_tones(QColor(tokens.LABEL_BACKGROUND))
        self.assertEqual(ring_colours(badge)[200], floor)
        badge.set_progress(0.0)
        self.assertEqual({c.name() for c in ring_colours(badge)}, {floor.name()})
        edge = (round_label.RING_RADIUS + round_label.RING_PEN) * badge._disc_radius() - 2
        top = badge._disc_centre() - QPointF(0, edge)
        wall = painted(badge).pixelColor(top.toPoint())
        self.assertLess(wall.red() - shadow.red(), floor.red() - wall.red(), 'its wall is in shade')

    def test_no_shading_is_worked_out_in_a_frame(self):
        with mock.patch.object(round_label.groove, 'ring_groove_image',
                               wraps=round_label.groove.ring_groove_image) as made:
            badge = self.transcribing()
            for take in range(2):
                for _ in range(20):
                    self.tick(badge)
                    painted(badge)
                badge.set_progress(0.4)
                for _ in range(20):
                    self.tick(badge)
                    painted(badge)
                badge.updateStatus('recording')
                painted(badge)
                badge.updateStatus('transcribing')
                badge.morph.stop()
        self.assertEqual(made.call_count, 2, 'the track and the coloured ring')

    def test_the_arc_turns_with_the_clock_not_with_the_frames(self):
        badge = self.transcribing()
        start = self.now
        for share in (0.0, 0.25, 0.5, 0.75, 1.0, 2.25):
            self.now = start + share * self.TURN_S           # no tick in between
            arc = filled(badge)
            middle = rec_indicator.MORPH_EASING.valueForProgress(share % 1) * 360 + 45
            self.assertIn(round(middle) % 360, arc, share)
            self.assertNotIn(round(middle + 180) % 360, arc, share)

    def test_each_turn_of_the_arc_begins_and_ends_slowly(self):
        badge = self.transcribing()
        start, turns = self.now, []
        for tenth in range(10):
            self.now = start + tenth / 10 * self.TURN_S
            turns.append(badge._arc_turn())
        turns.append(1.0)
        steps = [b - a for a, b in zip(turns, turns[1:])]
        self.assertLess(steps[0], 0.03)
        self.assertLess(steps[-1], 0.03)
        self.assertGreater(steps[5], 0.15)
        self.assertEqual(steps[:5], sorted(steps[:5]))

    def test_the_tick_repaints_the_rings_band_and_only_while_the_arc_shows(self):
        badge = self.transcribing()
        asked = []
        badge.update = lambda *region: asked.append(region)
        for _ in range(5):
            self.tick(badge)
        self.assertEqual(len(asked), 5)
        region = asked[-1][0]
        self.assertFalse(region.contains(badge._disc_centre().toPoint()))
        self.assertLess(region.boundingRect().width(), 2 * badge._disc_radius())
        asked.clear()
        badge.updateStatus('idle')
        self.assertEqual((badge.isVisible(), badge._level_timer.isActive()), (False, False))

    def test_painting_the_band_gives_the_same_picture_as_painting_everything(self):
        badge = self.transcribing()
        asked = []
        badge.update = lambda region=None: asked.append(region)
        kept = painted(badge)
        for frame in range(int(self.TURN_S * 30) + 3):
            asked.clear()
            self.tick(badge)
            kept = painted(badge, kept, asked[0])
            self.assertEqual(kept, painted(badge), frame)

    def test_a_value_brings_the_ring_in_place_of_the_arc(self):
        badge = self.transcribing()
        self.tick(badge, self.TURN_S / 2)
        self.assertNotEqual(filled(badge), set(), 'control: the arc')
        badge.set_progress(0.0)
        self.assertEqual(filled(badge), set())
        badge.set_progress(0.5)
        self.tick(badge, 1)
        self.assertTrue(170 <= len(filled(badge)) <= 200, len(filled(badge)))
        self.assertIn(90, filled(badge))
        asked = []
        badge.update = lambda *region: asked.append(region)
        self.tick(badge)
        self.assertEqual(asked, [], 'no arc left to turn')

    def test_a_successful_end_fills_the_ring_before_the_label_goes(self):
        badge = self.transcribing()
        badge.set_progress(0.3)
        self.tick(badge, 1)
        self.succeed(badge)
        self.assertTrue(badge.isVisible())
        self.tick(badge, tokens.DURATION_FAST_MS / 2000)
        self.assertTrue(0.3 < badge.progress_shown() < 1.0, badge.progress_shown())
        self.assertTrue(badge.isVisible())
        self.tick(badge, tokens.DURATION_FAST_MS / 1000)
        self.assertEqual(badge.progress_shown(), 1.0)
        self.assertEqual(len(filled(badge)), 360)
        dwell = transcript_box.CLOSE_DWELL_MS / 1000
        self.tick(badge, dwell - 0.01)
        self.assertTrue(badge.isVisible(), 'the full ring stays for the dwell')
        self.assertEqual((badge.progress_shown(), len(filled(badge))), (1.0, 360))
        self.tick(badge, 0.02)
        self.assertFalse(badge.isVisible())
        self.assertFalse(badge._level_timer.isActive())

    def test_only_a_finished_transcription_fills_the_ring(self):
        badge = self.transcribing()          # a short take: no value ever
        badge.updateStatus('idle')
        self.assertFalse(badge.isVisible())
        badge = self.transcribing()          # a cancel: 'idle' while the transcription runs
        badge.set_progress(0.3)
        badge.updateStatus('idle')
        self.assertFalse(badge.isVisible())

    def test_what_comes_next_ends_the_filling_at_once(self):
        shows = {'recording': lambda b: b.updateStatus('recording'),
                 'error': lambda b: b.updateStatus('error'),
                 'cancel': lambda b: b.updateStatus('idle'),
                 'notice': lambda b: b.show_notice('已複製', '#21BA45')}
        for name, show in shows.items():
            badge = self.transcribing()
            badge.set_progress(0.3)
            self.succeed(badge)
            self.tick(badge, 0.4)            # the ring is full and stays
            self.assertEqual((badge.isVisible(), badge.progress_shown()), (True, 1.0), name)
            show(badge)
            self.assertEqual((badge.isVisible(), badge._closing), (name != 'cancel', False), name)
            self.assertIsNone(badge.progress(), name)
            self.tick(badge, 1)              # nothing of the old take hides the new label
            self.assertEqual(badge.isVisible(), name != 'cancel', name)
            badge.hide()

    def test_a_late_none_does_not_empty_a_filling_ring(self):
        badge = self.transcribing()
        badge.set_progress(0.3)
        self.succeed(badge)
        badge.set_progress(None)
        self.assertEqual(badge.progress(), 1.0)

    def test_less_motion_has_a_plain_track_and_no_filling(self):
        self.less_motion = True
        badge = self.transcribing()
        first = ring_colours(badge)
        self.assertEqual(filled(badge), set())
        self.assertEqual(first[20], first[200])
        with mock.patch.object(badge._face, 'still', False):
            self.assertNotEqual(ring_colours(badge), first, 'control: the arc')
        asked = []
        badge.update = lambda *region: asked.append(region)
        self.tick(badge, self.TURN_S / 3)
        self.assertEqual((asked, ring_colours(badge)), ([], first))
        del badge.update
        badge.set_progress(0.3)
        self.succeed(badge)
        self.assertFalse(badge.isVisible())

    def test_the_bar_goes_at_once(self):
        self.style = BAR
        badge = self.make()
        badge.updateStatus('transcribing')
        badge.set_progress(0.3)
        badge.set_progress(None)
        self.assertIsNone(badge.progress_rect())
        badge.set_progress(0.3)
        badge.updateStatus('idle')
        self.assertFalse(badge.isVisible())


class Pace(Case):
    """#297: what moves on the label is stepped at its screen's pace, evenly; nothing else is."""

    SLOW = 1000 / round(1000 / rec_indicator.WAVE_FPS)

    def pace(self, badge):
        self.assertEqual(badge._level_timer.isActive(), badge.isVisible())
        return badge._level_timer.rate()

    def tick(self, badge, ms):
        self.now += ms / 1000
        badge._repaint_levels()

    def transcribing(self, style='ring'):
        self.style = STYLES[style]
        badge = self.make()
        badge.updateStatus('recording')
        badge.updateStatus('transcribing')
        return badge

    def test_a_ripple_has_the_screens_pace_and_the_bars_alone_that_of_the_levels(self):
        """#407: a ripple's front moves by the clock, not with the levels."""
        self.style = STYLES['wavy']
        badge = self.make()
        badge.updateStatus('recording')
        self.assertEqual(self.pace(badge), self.SLOW, 'silence')
        for _ in range(60):
            if badge.face().ripples:
                break
            self.speak(badge, 1)
        self.assertTrue(badge.face().ripples, 'control: a ripple began')
        self.tick(badge, 1)
        self.assertEqual(self.pace(badge), 60, 'a ripple')
        self.tick(badge, 1000 * LIFE_S + 1)     # the frame that wipes it off
        self.tick(badge, 1)
        self.assertEqual((badge.face().ripples, self.pace(badge)), ([], self.SLOW), 'it is over')

    def test_only_what_moves_takes_the_screens_pace(self):
        fast = 60
        self.style = STYLES['ring']
        badge = self.make()
        badge.updateStatus('recording')
        self.speak(badge, 20)
        self.assertEqual(self.pace(badge), fast, 'the ripples of the voice')
        badge.updateStatus('transcribing')
        self.assertEqual(self.pace(badge), fast, 'the arc')
        self.tick(badge, 1000)
        self.assertEqual(self.pace(badge), fast, 'the arc goes on')
        badge.set_progress(0.3)
        self.tick(badge, tokens.PROGRESS_GLIDE_MS / 2)
        self.assertEqual(self.pace(badge), fast, 'the ring on its way')
        self.tick(badge, tokens.PROGRESS_GLIDE_MS)
        self.assertEqual(self.pace(badge), self.SLOW, 'the ring stands')
        badge.set_progress(0.6)
        self.assertEqual(self.pace(badge), fast, 'the next value')
        self.tick(badge, 1000)
        badge.set_progress(0.6)
        self.assertEqual(self.pace(badge), self.SLOW, 'the same value again')
        badge.set_progress(None)
        badge.updateStatus('idle')
        self.assertEqual(self.pace(badge), fast, 'filling')
        self.tick(badge, 1000)
        self.assertEqual(self.pace(badge), self.SLOW, 'full')
        self.tick(badge, 1000)
        self.assertFalse(badge.isVisible())
        self.assertFalse(badge._level_timer.isActive())
        for show in (lambda: badge.updateStatus('error'), lambda: badge.show_notice('已複製', '#21BA45')):
            show()
            self.assertEqual(self.pace(badge), self.SLOW)

    def test_the_bar_takes_it_for_its_fill(self):
        self.style = BAR
        badge = self.make()
        badge.updateStatus('transcribing')
        self.assertEqual(self.pace(badge), self.SLOW)
        badge.set_progress(0.3)
        self.assertEqual(self.pace(badge), 60)
        self.tick(badge, tokens.PROGRESS_GLIDE_MS)
        self.assertEqual((self.pace(badge), badge.progress_shown()), (self.SLOW, 0.3))

    def test_less_motion_keeps_the_slow_pace(self):
        self.less_motion = True
        for self.style in (BAR, STYLES['ring']):
            badge = self.make()
            badge.updateStatus('recording')
            badge.updateStatus('transcribing')
            badge.morph.stop()
            for value in (0.3, 0.7):
                badge.set_progress(value)
                self.assertEqual((badge.progress_shown(), self.pace(badge)), (value, self.SLOW))

    def test_each_dictation_asks_its_own_screen(self):
        self.style = STYLES['ring']
        badge = self.make()
        badge.screen = lambda: self.screen          # (offscreen, a window moves to no other one)
        for refreshes, rate in ((60.0, 60), (144.0, 72), (0.0, 60), (59.94, 60)):
            self.screen = Screen(2560, 1440, refreshes)
            badge.updateStatus('recording')
            self.assertEqual(self.pace(badge), self.SLOW)
            badge.updateStatus('transcribing')
            self.assertEqual(self.pace(badge), rate, refreshes)
            badge.updateStatus('idle')

    def test_the_change_of_colour_goes_by_the_clock_and_ends(self):
        badge = self.transcribing()
        self.assertEqual(badge.morph.state(), QAbstractAnimation.Paused, "Qt's animation timer leaves it alone")
        seen = [badge._carved()]
        for ms in (17, 17, 100, 17, 17):            # (a frame that comes late moves further)
            self.tick(badge, ms)
            seen.append(badge._carved())
        self.assertEqual(seen, sorted(set(seen)))
        self.assertAlmostEqual(seen[-1], rec_indicator.MORPH_EASING.valueForProgress(168 / 300), places=2)
        self.tick(badge, 200)
        self.assertEqual((badge.morph.state(), badge._carved()), (QAbstractAnimation.Stopped, 1.0))
        self.assertEqual(badge.background_color(), QColor(tokens.LABEL_BACKGROUND))

    def test_the_ring_glides_and_never_shows_more_than_was_reported(self):
        for self.style in (BAR, STYLES['ring']):
            badge = self.make()
            badge.updateStatus('transcribing')
            shown = [0.0]
            for value in (0.28, 0.56, 0.71, 1.0):       # a 77 s take, 0.5 s a window
                badge.set_progress(value)
                for _ in range(30):
                    self.tick(badge, 1000 / 60)
                    shown.append(badge.progress_shown())
                    self.assertLessEqual(shown[-1], value)
            steps = [b - a for a, b in zip(shown, shown[1:])]
            self.assertGreater(min(steps), 0.0, 'it moves in every frame')
            self.assertLess(max(steps), 0.022, 'and never jumps (it was 0.1)')
            self.tick(badge, 200)
            self.assertEqual(badge.progress_shown(), 1.0)

    def test_a_value_alone_paints_nothing(self):
        badge = self.transcribing()
        badge.set_progress(0.1)
        asked = []
        badge.update = lambda *region: asked.append(region)
        badge.set_progress(0.2)
        self.assertEqual(asked, [])
        badge.morph.stop()
        self.tick(badge, 17)
        self.assertEqual(asked, [(badge.face().ring_region(badge._disc_centre(), badge._disc_radius()),)])

    def test_painting_the_bar_alone_gives_the_same_picture_as_painting_everything(self):
        self.style = BAR
        badge = self.make()
        badge.updateStatus('transcribing')
        badge.set_progress(0.4)
        image = painted(badge)
        asked = []
        badge.update = lambda *region: asked.append(region)
        for _ in range(8):
            asked.clear()
            self.tick(badge, 40)
            image = painted(badge, image, *asked[0])
            self.assertEqual(image, painted(badge))


def alpha_of(image):
    return [[image.pixelColor(x, y).alpha() for x in range(image.width())] for y in range(image.height())]


def near(image, colour, within=8):
    """How many opaque pixels of `image` are `colour`, give or take `within` a channel."""
    want = QColor(colour).getRgb()[:3]
    return sum(1 for x in range(image.width()) for y in range(image.height())
               for c in [image.pixelColor(x, y)] if c.alpha() > 240
               and max(abs(a - b) for a, b in zip(c.getRgb()[:3], want)) <= within)


class CarvedLogo(Case):
    """What the tests of the two carved logos share."""

    GLYPH = round_label.LOGO_HEIGHT_IN_RING * 170

    def engraved(self, rim=0.0, dpr=1.0, height=None, disc=tokens.LABEL_BACKGROUND):
        return icons.round_engraved_logo_pixmap(
            height or self.GLYPH, dpr, icons.round_engraved_tones(QColor(disc)), rim).toImage()

    def plain(self, height, stroke):
        """The glyph in one colour with `stroke`, drawn here, 4 times larger and reduced."""
        source = icons._logo_glyph_svg()
        own = QSvgRenderer(QByteArray(source)).boundsOnElement('glyph')
        renderer = QSvgRenderer(QByteArray(source.replace(
            b'stroke-width="8"', ('stroke-width="%s"' % stroke).encode())))
        bounds = renderer.boundsOnElement('glyph')
        renderer.setViewBox(bounds)
        per_unit = height * 4 / own.height()
        w, h = bounds.width() * per_unit, bounds.height() * per_unit
        image = QImage(math.ceil(w / 4) * 4, math.ceil(h / 4) * 4, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        painter = QPainter(image)
        renderer.render(painter, QRectF((image.width() - w) / 2, (image.height() - h) / 2, w, h))
        painter.end()
        return image.scaled(image.width() // 4, image.height() // 4, Qt.IgnoreAspectRatio,
                            Qt.SmoothTransformation)

    def transcribing(self):
        self.style = STYLES['ring']             # (with a waveform: one logo size in every state)
        badge = self.make()
        badge.updateStatus('recording')
        badge.updateStatus('transcribing')
        badge.morph.stop()
        return badge

    def disc_of(self, badge):
        painted(badge)
        return badge.face()._disc[1].toImage()

    def bare_disc(self, badge):
        """The disc with nothing on it, drawn here."""
        radius = badge._disc_radius()
        half = math.ceil(radius) + 1
        image = QImage(2 * half, 2 * half, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(Qt.NoPen)
        painter.setBrush(badge._label_fill())
        painter.drawEllipse(QPointF(half, half), radius, radius)
        painter.end()
        return image


class Engraving(CarvedLogo):
    """#255: while transcribing, the round label's logo is engraved."""

    def test_the_shadow_makes_the_line_no_wider(self):
        for height in (self.GLYPH, 200.0):
            ours, plain = self.engraved(height=height), self.plain(height, icons.ROUND_LOGO_STROKE)
            self.assertEqual(ours.size(), plain.size(), height)
            pairs = [(a, b) for row, other in zip(alpha_of(ours), alpha_of(plain))
                     for a, b in zip(row, other)]
            self.assertLessEqual(max(abs(a - b) for a, b in pairs), 1, height)
        # control: a line of another width is told apart
        wider = alpha_of(self.plain(200.0, 8))
        self.assertNotEqual(sum(map(sum, wider)), sum(map(sum, alpha_of(self.engraved(height=200.0)))))

    def test_three_tones_at_170_px_and_the_rim_is_below(self):
        rim = icons.ROUND_ENGRAVED_RIM * 170
        image = self.engraved(rim=rim)
        # the shadow is about 1 px here, so its pixels are blends: nearer to it than to the floor
        for colour, within in (('#3A3A3A', 40), ('#8B8B8B', 8), ('#FFFFFF', 8)):
            self.assertGreater(near(image, colour, within), 20, colour)
        rows = [y for y, row in enumerate(alpha_of(image)) if any(row)]
        bare = [y for y, row in enumerate(alpha_of(self.engraved())) if any(row)]
        self.assertEqual(rows[0], bare[0] + (image.height() - self.engraved().height()) // 2)
        self.assertGreaterEqual(rows[-1] - rows[0], bare[-1] - bare[0] + 2)

    def test_the_shadow_and_the_rim_fade(self):
        image = self.engraved(height=800.0, rim=12.0)
        floor, shadow = (c.red() for c in icons.round_engraved_tones(QColor(tokens.LABEL_BACKGROUND)))
        width = round(icons.ROUND_LOGO_STROKE * 800 / 206)
        pieces = []
        for x in range(0, image.width(), 5):
            column = [image.pixelColor(x, y) for y in range(image.height())]
            line = [y for y, c in enumerate(column) if c.alpha() == 255 and c.red() <= floor + 2]
            for first in line:                          # where the line lies flat: as thick as it is
                run = [column[y].red() for y in range(first, min(first + width - 2, len(column)))]
                if first - 1 not in line and max(run) <= floor + 2 and first + width + 2 not in line:
                    pieces.append((run, [c.alpha() for c in column[first + width + 2:first + width + 22]]))
        self.assertGreater(len(pieces), 5)
        for run, rim in pieces:
            self.assertLess(run[1], shadow + 12)
            self.assertGreater(run[-1], floor - 12)
        between = [sum(shadow + 12 < tone < floor - 12 for tone in run) for run, _rim in pieces]
        self.assertGreaterEqual(sorted(between)[len(between) // 2], 4, 'rows between the shadow and the floor')
        fades = [sum(20 < alpha < 235 for alpha in rim) for _run, rim in pieces]
        self.assertGreaterEqual(sorted(fades)[len(fades) // 2], 4, 'rows between the rim and the disc')

    def test_the_shadow_comes_from_the_discs_colour(self):
        floor, shadow = icons.round_engraved_tones(QColor(tokens.LABEL_BACKGROUND))
        for channel in shadow.getRgb()[:3]:
            self.assertAlmostEqual(channel, 0x3A, delta=2)
        self.assertEqual(floor, rec_indicator._over(tokens.ENGRAVE_INK, QColor(tokens.LABEL_BACKGROUND)))
        red = icons.round_engraved_tones(QColor(tokens.RED))[1]
        self.assertGreater(red.red(), 3 * red.green(), 'a shadow on red is a dark red')

    def test_an_error_and_a_notice_are_engraved_in_their_colour(self):
        badge = self.transcribing()
        grey = [icons.round_engraved_tones(QColor(tokens.LABEL_BACKGROUND))[0].name()]
        plain = self.disc_of(badge)
        self.assertGreater(near(plain, grey[0]), 500, 'control: the empty track and the logo')
        for show, colour in ((lambda: badge.updateStatus('error'), tokens.RED),
                             (lambda: badge.show_notice('已複製', '#21BA45'), '#21BA45'),
                             (lambda: badge.show_notice('請稍候', tokens.ORANGE), tokens.ORANGE)):
            badge.updateStatus('idle')
            show()
            disc = self.disc_of(badge)
            floor, shadow = icons.groove_tones(QColor(colour))
            middle = disc.width() // 2
            glyph = disc.copy(middle - 40, middle - 45, 80, 90)
            for part, least in ((disc, 1000), (glyph, 40)):         # the ring and the logo
                self.assertGreater(near(part, floor), least, colour)
                self.assertEqual(near(part, grey[0]), 0, colour)
            self.assertGreater(near(disc, shadow, 12), 40, colour)
            self.assertGreater(near(disc, '#FFFFFF', 12), 100, colour)
        badge.updateStatus('recording')
        self.disc_of(badge)
        self.assertEqual(badge.face()._disc[0][-1], 'raised')
        self.assertEqual(near(self.disc_of(badge), grey[0]), 0, 'no ring while recording')

    def test_the_shadow_of_a_colour_is_as_dark_as_the_progress_one(self):
        floor, shadow = icons.groove_tones(QColor(tokens.PROGRESS_GROOVE_FLOOR))
        self.assertEqual(floor, QColor(tokens.PROGRESS_GROOVE_FLOOR))
        self.assertAlmostEqual(shadow.value(), QColor(tokens.PROGRESS_GROOVE_WALL).value(), delta=1)

    def test_it_stays_engraved_while_the_ring_fills(self):
        badge = self.transcribing()
        badge.set_progress(0.3)
        engraved = self.disc_of(badge)
        badge.set_progress(None)
        badge.updateStatus('idle')
        self.assertTrue(badge._closing)
        self.assertEqual(self.disc_of(badge), engraved)

    def test_the_picture_is_made_once_not_in_every_frame(self):
        with mock.patch.object(icons, 'round_engraved_logo_pixmap',
                               wraps=icons.round_engraved_logo_pixmap) as made:
            badge = self.transcribing()
            for _ in range(10):
                self.now += 0.033
                badge._repaint_levels()
                painted(badge)
        self.assertEqual(made.call_count, 1)


def cropped(image):
    """`image` cut to the pixels it has anything in."""
    rows = [y for y, row in enumerate(alpha_of(image)) if any(row)]
    columns = [x for x in range(image.width())
               if any(image.pixelColor(x, y).alpha() for y in range(image.height()))]
    return image.copy(columns[0], rows[0], columns[-1] - columns[0] + 1, rows[-1] - rows[0] + 1)


class Raised(CarvedLogo):
    """#255: while recording, the round label's logo stands out of the disc."""

    def raised(self, height=None, dia=170, dpr=1.0):
        shadow, line = icons.round_raised_logo_pixmaps(height or self.GLYPH, dpr, dia)
        return shadow.toImage(), line.toImage()

    def recording(self, style='ring'):
        self.style = STYLES[style]
        badge = self.make()
        badge.updateStatus('recording')
        return badge

    def test_the_edges_make_the_line_no_wider(self):
        for height, dia in ((self.GLYPH, 170), (200.0, 425)):
            ours = cropped(self.raised(height, dia)[1])
            plain = cropped(self.plain(height, icons.ROUND_LOGO_STROKE))
            self.assertEqual(ours.size(), plain.size(), height)
            self.assertLessEqual(max(abs(a - b) for row, other in zip(alpha_of(ours), alpha_of(plain))
                                     for a, b in zip(row, other)), 2, height)

    def test_a_horizontal_piece_is_lighter_above_than_below(self):
        line = self.raised(400.0, 850)[1]
        width = round(icons.ROUND_LOGO_STROKE * 400 / 200)
        pieces = []
        for x in range(line.width()):
            run = []
            for y in range(line.height()):
                if line.pixelColor(x, y).alpha() > 250:
                    run.append(line.pixelColor(x, y).green())
                    continue
                if width - 3 <= len(run) <= width:          # as thick as the line: it lies flat here
                    pieces.append((run[1], run[-2]))
                run = []
        self.assertGreater(len(pieces), 20)
        self.assertEqual([p for p in pieces if p[0] <= p[1] + 40], [])

    def test_the_shadow_falls_below_the_line_and_not_above(self):
        shadow, line = self.raised(200.0, 425)
        self.assertEqual(shadow.size(), line.size())
        ink = [y for y, row in enumerate(alpha_of(line)) if any(row)]
        cast = alpha_of(shadow)
        blur = int(icons.ROUND_RAISED_BLUR * 425)
        self.assertEqual(max(max(row) for row in cast[:ink[0] - blur]), 0)
        self.assertGreater(max(max(row) for row in cast[ink[-1] + 3:ink[-1] + 8]), 60)
        dark = shadow.pixelColor(*max(((x, y) for y in range(shadow.height()) for x in range(shadow.width())),
                                      key=lambda p: cast[p[1]][p[0]]))
        self.assertLessEqual(max(abs(a - b) for a, b in zip(
            dark.getRgb()[:3], QColor(icons.ROUND_RAISED_SHADOW).getRgb()[:3])), 2)

    def test_the_shadow_stays_on_the_disc_and_leaves_its_opacity(self):
        badge = self.recording('round')                     # the logo alone: the largest one
        disc = self.disc_of(badge)
        bare = self.bare_disc(badge)    # the disc alone: the mark is clear
        line = icons.round_raised_logo_pixmaps(
            round_label.LOGO_HEIGHT * 2 * badge._disc_radius(), 1.0, 2 * badge._disc_radius())[1].toImage()
        left, top = (round((disc.width() - side) / 2) for side in (line.width(), line.height()))
        shaded = 0
        for x in range(disc.width()):
            for y in range(disc.height()):
                ours, theirs = disc.pixelColor(x, y), bare.pixelColor(x, y)
                if (0 <= x - left < line.width() and 0 <= y - top < line.height()
                        and line.pixelColor(x - left, y - top).alpha()):
                    continue
                self.assertEqual(ours.alpha(), theirs.alpha(), (x, y))
                shaded += ours != theirs
        self.assertGreater(shaded, 100, 'control: there is a shadow')

    def test_the_settings_pictures_show_the_same_logo(self):
        from whisperwriter.ui.style_cards import PaintedLabel
        label = PaintedLabel(STYLES['ring'], lambda: 0.0, True)
        self.addCleanup(label.deleteLater)
        label._screen_for_label = lambda: self.screen
        label.record()
        painted(label)
        self.assertEqual(label.face()._disc[0][-1], 'raised')

    def test_the_raised_picture_is_made_once_not_in_every_frame(self):
        with mock.patch.object(icons, 'round_raised_logo_pixmaps',
                               wraps=icons.round_raised_logo_pixmaps) as made:
            badge = self.recording()
            for _take in range(3):
                for _ in range(10):
                    self.speak(badge, 3)
                    painted(badge)
                badge.updateStatus('transcribing')
                badge.morph.stop()
                painted(badge)
                badge.updateStatus('idle')
                badge.updateStatus('recording')
                painted(badge)
        self.assertEqual(made.call_count, 1)



class FromRaisedToEngraved(CarvedLogo):
    """#297: while the disc's colour goes from red to grey, the logo goes from standing out of the disc
    to being carved into it, on the same progress."""

    SAME_SIZE, SMALLER = 'ring', 'wavy'         # the logo's size against the one while recording

    def stopping(self, style):
        """A label whose recording has just ended, its transition held at the start, and the picture
        of the disc the recording showed last."""
        self.style = STYLES[style]
        badge = self.make()
        badge.updateStatus('recording')
        self.speak(badge, 5)
        last = self.disc_of(badge)
        badge.updateStatus('transcribing')
        badge.morph.pause()                     # (its clock must not move it on)
        return badge, last

    def at(self, badge, progress):
        badge._morph_frame(progress)
        return self.disc_of(badge)

    @staticmethod
    def largest_change(one, other):
        return max(abs(a - b) for a, b in zip(bytes(one.constBits()), bytes(other.constBits())))

    def test_it_begins_as_recording_ended_and_ends_as_transcribing_stays(self):
        for style in (self.SAME_SIZE, self.SMALLER):
            badge, last = self.stopping(style)
            self.assertEqual(self.at(badge, 0.0), last, style)
            end = self.at(badge, 1.0)
            badge.morph.stop()
            self.assertEqual(self.disc_of(badge), end, style)
            self.assertEqual(self.disc_of(badge), self.disc_of(self.transcribing()), style)

    def test_no_frame_jumps(self):
        for style, most in ((self.SAME_SIZE, 12), (self.SMALLER, 80)):    # (its lines move)
            badge, last = self.stopping(style)
            before, changes = last, []
            for step in range(1, 50):       # (the disc's picture; TheRest has the last step)
                now = self.at(badge, step / 50)
                changes.append(self.largest_change(before, now))
                before = now
            self.assertLessEqual(max(changes), most, (style, changes))
            self.assertGreater(self.largest_change(last, before), 100, 'control: the pictures differ')

    def test_halfway_is_neither_picture_and_keeps_the_discs_opacity(self):
        for style in (self.SAME_SIZE, self.SMALLER):
            badge, _last = self.stopping(style)
            half = self.at(badge, 0.5)
            bare = self.bare_disc(badge)
            face, radius, fill = badge.face(), badge._disc_radius(), badge._label_fill()
            for name, pictures in (
                    ('raised', icons.round_raised_logo_pixmaps(
                        round_label.LOGO_HEIGHT_IN_RING * 2 * radius, 1.0, 2 * radius)),
                    ('engraved', [icons.round_engraved_logo_pixmap(
                        round_label.LOGO_HEIGHT_IN_RING * 2 * radius, 1.0,
                        icons.round_engraved_tones(QColor(tokens.LABEL_BACKGROUND)), icons.ROUND_ENGRAVED_RIM * 2 * radius)])):
                whole = face._disc_with(pictures, radius, 1.0, fill).toImage()
                self.assertGreater(self.largest_change(half, whole), 40, (style, name))
            middle = half.width() // 2
            for x in range(4, 20):              # beside the logo: the disc alone
                self.assertLessEqual(max(abs(a - b) for a, b in zip(
                    half.pixelColor(x, middle).getRgb(), bare.pixelColor(x, middle).getRgb())), 1, x)

    def test_the_size_goes_with_it(self):
        def top(badge, progress):
            """The first row with something of the logo in it."""
            image = self.at(badge, progress)
            bare = self.bare_disc(badge)
            middle = image.width() // 2
            return next(y for y in range(8, image.height()) for x in range(middle - 30, middle + 30)
                        if abs(image.pixelColor(x, y).green() - bare.pixelColor(x, y).green()) > 12)

        steps = (0.0, 0.25, 0.5, 0.75, 0.999)       # (at 1.0 the ring is in the disc's picture)
        badge, _last = self.stopping(self.SMALLER)
        rows = [top(badge, p) for p in steps]
        self.assertEqual(rows, sorted(rows))
        self.assertEqual(len(set(rows)), len(steps), rows)
        badge, _last = self.stopping(self.SAME_SIZE)
        rows = [top(badge, p) for p in steps]
        self.assertLessEqual(max(rows) - min(rows), 1, rows)

    def test_no_logo_is_drawn_anew_in_a_frame(self):
        self.style = STYLES[self.SMALLER]
        badge = self.make()
        with mock.patch.object(icons, '_round_line', wraps=icons._round_line) as made:
            for take, wanted in ((1, 2), (2, 0)):       # one of each kind, then none
                made.reset_mock()
                badge.updateStatus('recording')
                painted(badge)
                badge.updateStatus('transcribing')
                badge.morph.pause()
                for step in range(19):
                    self.at(badge, step / 18)
                badge.morph.stop()
                painted(badge)
                badge.updateStatus('idle')
                self.assertEqual(made.call_count, wanted, take)

    def test_less_motion_shows_the_engraved_logo_at_once(self):
        settled = self.disc_of(self.transcribing())
        self.less_motion = True
        for style in (self.SAME_SIZE, self.SMALLER):
            self.style = STYLES[style]
            badge = self.make()
            badge.updateStatus('recording')
            painted(badge)
            badge.updateStatus('transcribing')
            self.assertEqual(badge.morph.state(), QAbstractAnimation.Stopped, style)
            self.assertEqual(self.disc_of(badge), settled, style)

    def test_what_comes_in_the_middle_of_it_is_shown_whole(self):
        def notice(label):      # (it comes when the take is over)
            label.updateStatus('idle')
            label.show_notice('已複製', '#21BA45')
        for show, colour in ((lambda b: b.updateStatus('error'), tokens.RED), (notice, '#21BA45')):
            badge, _last = self.stopping(self.SMALLER)
            self.at(badge, 0.4)
            show(badge)
            fresh = self.make()
            show(fresh)
            self.assertEqual(painted(badge), painted(fresh), colour)
            self.assertGreater(near(self.disc_of(badge), colour), 1000)
        badge, last = self.stopping(self.SMALLER)
        self.at(badge, 0.4)
        badge.updateStatus('recording')                     # the next take
        self.assertEqual(self.disc_of(badge), last)
        badge.updateStatus('transcribing')
        self.at(badge, 0.4)
        badge.updateStatus('idle')                          # the end
        self.assertFalse(badge.isVisible())
        self.assertEqual(badge.morph.state(), QAbstractAnimation.Stopped)
        badge.updateStatus('recording')
        self.assertEqual(self.disc_of(badge), last)

    def test_a_take_that_ends_in_the_middle_of_it_goes_on_while_the_ring_fills(self):
        badge, _last = self.stopping(self.SAME_SIZE)
        badge.set_progress(0.5)
        half = self.at(badge, 0.5)
        badge.set_progress(None)
        badge.updateStatus('idle')
        self.assertTrue(badge._closing)
        self.assertEqual(self.disc_of(badge), half)

    def test_after_a_notice_there_is_no_way_from_the_raised_logo(self):
        self.style = STYLES[self.SMALLER]
        badge = self.make()
        badge.updateStatus('recording')
        painted(badge)
        badge.updateStatus('idle')
        badge.show_notice('已複製', '#21BA45')
        badge.updateStatus('transcribing')
        self.assertEqual(badge.morph.state(), QAbstractAnimation.Stopped)
        self.assertEqual(self.disc_of(badge), self.disc_of(self.transcribing()))


class TheRest(CarvedLogo):
    """#297: what the recording shows around its logo fades out, and the ring in, with the disc's colour."""

    def frames(self, name, steps=50):
        """The whole label at each step of the transition, before and after it."""
        self.style = STYLES[name]
        badge = self.make()
        badge.updateStatus('recording')
        self.speak(badge, 45)
        images = [painted(badge)]
        badge.updateStatus('transcribing')
        for step in range(steps + 1):
            badge._morph_frame(step / steps)
            images.append(painted(badge))
        badge.morph.stop()
        images.append(painted(badge))
        return badge, images

    def test_no_part_of_the_label_jumps(self):
        for name in ROUND:
            _badge, images = self.frames(name)
            largest = [FromRaisedToEngraved.largest_change(a, b) for a, b in zip(images, images[1:])]
            self.assertEqual((largest[0], largest[-1]), (0, 0), name)
            self.assertLess(max(largest), 90, (name, largest))
            self.assertGreater(FromRaisedToEngraved.largest_change(images[0], images[-1]), 200, 'control')

    def test_nothing_of_the_voice_is_left(self):
        for name in ROUND:
            badge, images = self.frames(name)
            self.style = STYLES[name]
            fresh = self.make()
            fresh.updateStatus('transcribing')
            self.now = badge._transcribing_since
            fresh._transcribing_since = self.now
            self.assertEqual(painted(badge), painted(fresh), name)

    def test_less_motion_has_none_of_it(self):
        self.less_motion = True
        badge = self.make()
        badge.updateStatus('recording')
        self.speak(badge, 45)
        badge.updateStatus('transcribing')
        fresh = self.make()
        fresh.updateStatus('transcribing')
        self.assertEqual(painted(badge), painted(fresh))


class Unchanged(unittest.TestCase):
    def test_every_status_the_bar_knows_is_drawn_by_the_round_ones(self):
        self.assertEqual(set(rec_indicator.STYLES), {'recording', 'transcribing', 'error'})


class RoundEnds(unittest.TestCase):
    """The bars around the logo end as those of the rectangular label do: round, inside their length."""

    RADIUS = 400

    def tips(self, paint):
        """(first column, last column, thickness at the tip, thickness in the middle) of the bar to the
        right of the centre, which `paint(face, painter, centre)` draws."""
        face = round_label.RoundFace(lambda: 0.0)
        face.configure(LabelStyle(round=True, ripples=False), False, True)
        image = QImage(2 * self.RADIUS, 2 * self.RADIUS, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.Antialiasing)
        paint(face, painter, QPointF(self.RADIUS, self.RADIUS))
        painter.end()
        thick = [sum(image.pixelColor(x, y).alpha() > 127 for y in range(self.RADIUS - 60, self.RADIUS + 60))
                 for x in range(self.RADIUS, 2 * self.RADIUS)]
        lit = [x for x, n in enumerate(thick) if n]
        return lit[0], lit[-1], thick[lit[-1]], thick[(lit[0] + lit[-1]) // 2]

    def check(self, paint, height):
        first, last, tip, middle = self.tips(paint)
        self.assertAlmostEqual(first, round_label.WAVE_BASE * self.RADIUS, delta=2)
        self.assertAlmostEqual(last, (round_label.WAVE_BASE + height) * self.RADIUS, delta=2)
        self.assertLess(tip, 0.7 * middle)

    def test_the_waveform(self):
        # four places: the newest bar stands at the top, the one after it (the oldest) to the right
        self.check(lambda face, painter, centre: face._paint_wave(painter, centre, self.RADIUS, [1.0] * 4),
                   round_label.WAVE_HEIGHT * (1 - round_label.WAVE_QUIET))

    def test_the_spectrum(self):
        with mock.patch.object(round_label, 'evened_bands', list):      # one band: a bar on either side
            self.check(lambda face, painter, centre: face._paint_spectrum(painter, centre, self.RADIUS, [1.0]),
                       round_label.WAVE_HEIGHT)

    def test_a_silent_band_is_a_dot(self):
        with mock.patch.object(round_label, 'evened_bands', list):
            first, last, _tip, middle = self.tips(
                lambda face, painter, centre: face._paint_spectrum(painter, centre, self.RADIUS, [0.0]))
        self.assertAlmostEqual(last - first + 1, middle, delta=2)


if __name__ == '__main__':
    unittest.main()
