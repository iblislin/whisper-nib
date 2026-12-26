# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#255: the cards that choose the status label's style by a moving picture (ui/style_cards.py).

- a choice like the button group: mouse, arrow keys, one keyboard stop, one signal per change;
- the pictures move only while the cards are on screen in the active window, from invented speech;
  still with less motion;
- no label ever appears on the screen; a frame paints the pictures and nothing around them.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_style_cards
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
from wait_support import assert_within, wait_out_timers  # noqa: E402

from PySide6.QtCore import QEvent, QObject, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication([])

from whisperwriter.ui import motion, style_cards  # noqa: E402
from whisperwriter.ui.label_style import STYLES, LabelStyle  # noqa: E402
from whisperwriter.ui.preview_wave import InventedBands, stressed_speech_stream  # noqa: E402
from whisperwriter.ui.style_cards import PaintedLabel, StyleCards  # noqa: E402
from whisperwriter.ui.voice_ripples import CALM_START, RippleTrigger  # noqa: E402

OPTIONS = [(name, name.title(), f'What {name} looks like, in one or two lines.') for name in STYLES]


class Paints(QObject):
    def __init__(self):
        super().__init__()
        self.count = 0

    def eventFilter(self, _watched, event):     # noqa: N802
        self.count += event.type() == QEvent.Paint
        return False


class Case(unittest.TestCase):
    def setUp(self):
        self.less_motion = False
        patcher = mock.patch.object(motion, 'motion_reduced', side_effect=lambda: self.less_motion)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.page = QWidget()
        self.addCleanup(self.page.deleteLater)
        self.addCleanup(self.page.close)
        self.cards = StyleCards(OPTIONS, 'bar', self.page)
        QVBoxLayout(self.page).addWidget(self.cards)
        self.page.resize(900, 400)

    def activate(self):
        """Make the page's window the active one, as a shown window is on a desktop."""
        self.page.activateWindow()
        APP.processEvents()

    def pictures(self):
        return [picture.grab().toImage() for picture in self.cards.pictures]


class Choosing(Case):
    def setUp(self):
        super().setUp()
        self.changes = []
        self.cards.valueChanged.connect(self.changes.append)
        self.page.show()

    def test_a_click_on_a_card_chooses_it(self):
        for index, name in enumerate(STYLES):
            QTest.mouseClick(self.cards, Qt.LeftButton, pos=self.cards._cards[index].center())
            self.assertEqual(self.cards.value(), name)
        self.assertEqual(self.changes, ['ring', 'round', 'wavy'])   # (the bar was chosen already)

    def test_the_keys_move_the_choice_and_stop_at_the_ends(self):
        for key, name in ((Qt.Key_Left, 'bar'), (Qt.Key_Right, 'ring'), (Qt.Key_Down, 'round'),
                          (Qt.Key_End, 'wavy'), (Qt.Key_Right, 'wavy'), (Qt.Key_Up, 'round'),
                          (Qt.Key_Home, 'bar')):
            QTest.keyClick(self.cards, key)
            self.assertEqual(self.cards.value(), name, key)
        self.assertEqual(self.cards.focusPolicy(), Qt.StrongFocus)

    def test_the_choice_is_said(self):
        self.cards.set_value('wavy')
        self.assertIn('Wavy', self.cards.accessibleDescription())

    def test_an_unknown_value_changes_nothing(self):
        self.cards.set_value('square')
        self.assertEqual((self.cards.value(), self.changes), ('bar', []))

    def test_the_users_own_parts_show_in_the_chosen_card_only(self):
        own = LabelStyle(round=True, wave=True, ripples=False)
        self.cards.set_value('wavy')
        self.cards.set_custom(own)
        shown = [picture.label.style() for picture in self.cards.pictures]
        self.assertEqual(shown, [STYLES['bar'], STYLES['ring'], STYLES['round'], own])
        self.cards.set_custom(None)
        self.assertEqual(self.cards.pictures[3].label.style(), STYLES['wavy'])


class Layout(Case):
    def test_four_two_or_one_in_a_row_and_nothing_is_cut_off(self):
        seen = set()
        for width in (1000, 500, 230):
            self.cards.resize(width, self.cards.heightForWidth(width))
            self.cards._lay_out()
            tops = {card.top() for card in self.cards._cards}
            seen.add(len(OPTIONS) // len(tops))
            for card, picture in zip(self.cards._cards, self.cards.pictures):
                self.assertTrue(self.cards.rect().contains(card), width)
                self.assertTrue(card.contains(picture.geometry()), width)
        self.assertEqual(seen, {4, 2, 1})

    def test_every_label_fits_its_picture(self):
        for width in (1000, 500, 230):
            self.page.resize(width, 900)
            self.page.show()
            for picture in self.cards.pictures:
                self.assertLessEqual(picture.label.width(), picture.width())
                self.assertLessEqual(picture.label.height(), picture.height())


class Moving(Case):
    def test_the_pictures_move_only_while_they_are_on_screen(self):
        self.assertFalse(self.cards.moving())
        self.page.show()
        self.activate()
        self.assertTrue(self.cards.moving())
        first = self.pictures()
        then = self.cards._ms
        assert_within(self, lambda: self.cards._ms >= then + 5 * style_cards.LEVEL_MS, 'five levels')
        for before, after, (name, *_rest) in zip(first, self.pictures(), OPTIONS):
            self.assertNotEqual(before, after, name)
        self.page.hide()
        self.assertFalse(self.cards.moving())

    def test_the_pictures_stand_while_another_window_is_in_front(self):
        other = QWidget()
        self.addCleanup(other.deleteLater)
        self.addCleanup(other.close)
        other.show()
        self.page.show()
        self.activate()
        self.assertTrue(self.cards.moving())
        other.activateWindow()
        APP.processEvents()
        self.assertFalse(self.cards.isActiveWindow())
        self.assertFalse(self.cards.moving())
        still, then = self.pictures(), self.cards._ms
        wait_out_timers(self, 3 * style_cards.LEVEL_MS, 'the frames that must not come')
        self.assertEqual((self.cards._ms, self.pictures()), (then, still))
        self.activate()
        self.assertTrue(self.cards.moving())
        assert_within(self, lambda: self.cards._ms > then, 'a frame more')
        self.assertLess(self.cards._ms - then, 3 * style_cards.LEVEL_MS + 1, 'they go on where they stood')

    def test_a_ripple_is_painted_in_every_frame_and_the_bars_with_their_levels(self):
        """#407: a ripple's front moves by the clock, so it has the pace of the screen. The others show
        the levels, and those come each LEVEL_MS."""
        self.page.show()
        self.activate()             # (it starts the timer: not in the middle of the frames below)
        self.cards._timer.stop()
        APP.processEvents()
        counts = []
        for picture in self.cards.pictures:
            counts.append(Paints())
            picture.installEventFilter(counts[-1])
            self.addCleanup(picture.removeEventFilter, counts[-1])
        rippling = [0] * len(counts)
        frames, levels = 144, 0
        for _ in range(frames):                 # two seconds on a screen of 144 Hz
            before = self.cards._level_due
            self.cards.step(1000 / 72)
            levels += self.cards._level_due > before
            for i, picture in enumerate(self.cards.pictures):
                rippling[i] += picture.label.face().rippling() or self.cards._level_due > before
            APP.processEvents()
        self.assertTrue(59 <= levels <= 62, levels)
        self.assertEqual([paints.count for paints in counts], rippling)
        self.assertGreater(max(rippling), 1.8 * levels, 'control: a card with ripples')
        self.assertIn(levels, rippling, 'control: a card without')

    def test_hidden_cards_stay_still_when_their_window_becomes_active(self):
        other = QWidget()
        self.addCleanup(other.deleteLater)
        self.addCleanup(other.close)
        self.page.show()
        other.show()
        other.activateWindow()
        self.cards.hide()                           # as on another page of the settings window
        APP.processEvents()
        self.activate()
        self.assertTrue(self.page.isActiveWindow())
        self.assertFalse(self.cards.moving())
        APP.sendEvent(self.cards, QEvent(QEvent.WindowActivate))     # even when it is told
        self.assertFalse(self.cards.moving())

    def test_less_motion_gives_one_still_picture_that_is_not_empty(self):
        self.less_motion = True
        self.page.show()
        self.assertFalse(self.cards.moving())
        ring = self.cards.pictures[1].label
        self.assertGreater(ring.face()._level, 0.3)

    def heard(self, act):
        """How many levels the labels hear, and how many spectra are invented, while `act` runs."""
        levels, spectra = [], []
        push, bands = PaintedLabel.push_level, InventedBands.next

        def push_level(label, level):
            levels.append(label)
            return push(label, level)

        def next_bands(voice, level):
            spectra.append(voice)
            return bands(voice, level)
        with mock.patch.object(PaintedLabel, 'push_level', push_level), \
                mock.patch.object(InventedBands, 'next', next_bands):
            act()
            APP.processEvents()
        return len(levels), len(spectra)

    def test_the_voice_of_before_is_heard_once_and_not_at_every_opening(self):
        """#409: 45 ms each time the page was opened, and at each step while the window was made larger."""
        self.less_motion = True         # no frames of the timer among them
        levels, spectra = self.heard(self.page.show)
        self.assertEqual(levels, len(OPTIONS) * (style_cards.WAVE_PEAKS + style_cards.STILL_AFTER))
        # a spectrum forgets in a few levels, so the old ones are not invented
        self.assertLessEqual(spectra, len(OPTIONS) * style_cards.STILL_AFTER)
        shown = self.pictures()
        self.page.hide()
        self.assertEqual(self.heard(self.page.show), (0, 0))
        self.assertEqual(self.pictures(), shown)

    def test_a_wider_window_starts_only_the_label_that_gets_larger(self):
        self.less_motion = True
        self.page.show()
        APP.processEvents()
        levels, _spectra = self.heard(lambda: self.page.resize(940, 400))
        self.assertEqual(levels, style_cards.WAVE_PEAKS + style_cards.STILL_AFTER)      # the bar's

    def test_a_frame_paints_the_pictures_and_not_the_page(self):
        self.page.show()
        self.cards._timer.stop()
        APP.processEvents()
        page, cards, picture = Paints(), Paints(), Paints()
        for paints, widget in ((page, self.page), (cards, self.cards), (picture, self.cards.pictures[2])):
            widget.installEventFilter(paints)
            self.addCleanup(widget.removeEventFilter, paints)
        for _ in range(5):
            self.cards.step()
            APP.processEvents()
        self.assertEqual((page.count, cards.count, picture.count), (0, 0, 5))

    def test_no_label_appears_on_the_screen_or_runs_a_timer(self):
        self.page.show()
        self.cards.step()
        for picture in self.cards.pictures:
            label = picture.label
            self.assertFalse(label.isVisible())
            self.assertFalse(label._level_timer.isActive())
            self.assertFalse(label.transcript_box().isVisible())

    def test_the_voice_is_invented_and_has_stresses(self):
        with open(style_cards.__file__, encoding='utf-8') as f:
            self.assertNotIn('sounddevice', f.read())
        trigger, stream = RippleTrigger(), stressed_speech_stream(5)
        blocks = 4000
        found = [trigger.push(next(stream) ** 0.5) for _ in range(blocks)]
        rate = sum(1 for start in found if start not in (None, CALM_START)) / (blocks * 0.03)
        self.assertTrue(0.8 < rate < 1.6, rate)


if __name__ == '__main__':
    unittest.main()
