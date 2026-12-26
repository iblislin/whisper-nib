# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#108: while a segment of a continuous session is being recognised, the transcript box beside the REC
label draws a spinner right after the last character, one line high: the logo's glyph engraved
into the box, its pen nib making the status page logo's turn (EASE_IN_OUT over LOGO_SPIN_MS), then
a LOGO_SPIN_PAUSE_MS rest, again and again.

- the box (`TranscriptBox.place(..., recognising=)`): the spinner's rectangle (one line high, after
  the last shown character, on a wrapped last line, centred with a one-line text, alone in an empty
  box), the wrap that keeps it inside the box, a box that does not change size when it comes and
  goes, the one timer that runs only while the spinner is shown;
- the painter (`NibSpinnerPainter`): the cycle's pacing and the engraving's pixels;
- the REC label (`RecIndicator.set_recognising`): an empty box stays closed while a segment is in
  flight (#108), and the session's end clears it.
The counting of segments in flight is tests/test_continuous_recording.py; the nib's turn itself is
tests/test_nib_spinner.py.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_transcript_spinner
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))

from PySide6.QtCore import QEvent, QObject, QRect  # noqa: E402
from PySide6.QtGui import QColor, QFontMetrics, QFontMetricsF  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from easing_support import reference_bezier  # noqa: E402
from whisperwriter.ui import tokens  # noqa: E402
from whisperwriter.ui.rec_indicator import RecIndicator, transcript_font  # noqa: E402
from whisperwriter.ui.transcript_box import TranscriptBox, wrap_lines, wrap_lines_reserving  # noqa: E402
from whisperwriter.ui.widgets.spinner import NibSpinnerPainter, SpinnerPainter, over  # noqa: E402
from whisperwriter.ui.widgets.colour import qcolor  # noqa: E402

HAN = '今天天氣很好我們一起去公園散步順便買一些水果回家做沙拉。' * 12
SHORT = '今天天氣'


class FakeScreen:
    def __init__(self, rect):
        self.rect = rect

    def availableGeometry(self):    # noqa: N802
        return self.rect

    def geometry(self):
        return self.rect

    def refreshRate(self):    # noqa: N802
        return 60.0


def rgb_of(colour):
    """The RGB of a QColor or a QRgb-like colour, without its opacity."""
    colour = QColor(colour)
    return colour.red(), colour.green(), colour.blue()


class ShowCounter(QObject):
    """Counts the Show events of the widget it is installed on: a widget that was visible at any
    moment received one, so a count of 0 says it was never drawn."""

    def __init__(self, widget):
        super().__init__(widget)
        self.shows = 0
        widget.installEventFilter(self)

    def eventFilter(self, watched, event):  # noqa: N802
        if event.type() == QEvent.Show:
            self.shows += 1
        return False


class BoxCase(unittest.TestCase):
    def setUp(self):
        self.box = TranscriptBox(masked=False, opacity_source=lambda: 0.8)
        self.box._reduced_motion = lambda: False    # #234: less motion types at once; not here
        self.addCleanup(self.box.deleteLater)
        self.addCleanup(self.box.hide)
        self.font = transcript_font('interface')        # the size the box really has
        self.screen = QRect(0, 0, 1600, 900)
        self.label = QRect(300, 40, 120, 30)

    def place(self, text, recognising=False, label=None):
        self.box.place(text, self.font, self.label if label is None else label, False, self.screen,
                       typing_ms=0, recognising=recognising)

    def line_height(self):
        return QFontMetrics(self.box.font()).height()


class A_Where_it_is(BoxCase):
    def test_nothing_is_drawn_while_no_segment_is_in_flight(self):
        self.place(SHORT)
        self.assertFalse(self.box.recognising())
        self.assertIsNone(self.box.spinner_rect())

    def test_it_is_one_line_high_and_square(self):
        self.place(SHORT, recognising=True)
        rect = self.box.spinner_rect()
        self.assertIsNotNone(rect)
        self.assertEqual(rect.height(), self.line_height())
        self.assertEqual(rect.width(), rect.height())

    def test_it_follows_the_last_character_on_the_first_line_and_sits_on_that_line(self):
        self.place(SHORT, recognising=True)
        rect = self.box.spinner_rect()
        advance = QFontMetricsF(self.box.font()).horizontalAdvance(SHORT)
        pad_v, _pad_h = self.box._padding()
        self.assertGreaterEqual(rect.left(), self.box.line_x(0) + advance)
        self.assertLess(rect.left(), self.box.line_x(0) + advance + self.line_height())
        self.assertEqual(rect.top(), pad_v)

    def test_a_one_line_text_and_its_spinner_are_centred_together(self):
        self.place(SHORT, recognising=True, label=QRect(300, 40, 500, 30))     # a roomy box
        self.assertEqual(len(self.box.lines()), 1)
        rect = self.box.spinner_rect()
        advance = QFontMetricsF(self.box.font()).horizontalAdvance(SHORT)
        left_room = self.box.line_x(0)
        right_room = self.box.width() - rect.right()
        self.assertAlmostEqual(left_room, right_room, delta=1.5)
        self.assertGreater(left_room, self.box._padding()[1])       # the precondition: room to spare
        self.assertGreater(advance, 0)

    def test_a_wrapped_text_has_it_on_its_last_line(self):
        self.place(HAN, recognising=True)
        lines = self.box.lines()
        self.assertGreater(len(lines), 1)
        rect = self.box.spinner_rect()
        pad_v, pad_h = self.box._padding()
        self.assertEqual(rect.top(), pad_v + (len(lines) - 1) * self.line_height())
        advance = QFontMetricsF(self.box.font()).horizontalAdvance(lines[-1])
        self.assertGreaterEqual(rect.left(), pad_h + advance)       # wrapped text is left-aligned

    def test_an_empty_box_with_a_segment_in_flight_stays_closed(self):
        # (#108) nothing to show: a segment being recognised draws nothing until its text arrives
        counter = ShowCounter(self.box)
        self.place('', recognising=True)
        self.assertTrue(self.box.recognising())
        self.assertFalse(self.box.isVisible())
        self.assertFalse(self.box.spinner_timer_active())
        self.assertEqual(counter.shows, 0)

    def test_text_arriving_while_recognising_shows_the_text_and_the_spinner_after_it(self):
        counter = ShowCounter(self.box)
        self.place('', recognising=True)
        self.assertEqual(counter.shows, 0)      # the control: the box is only counted once it shows
        self.place(SHORT, recognising=True)
        self.assertTrue(self.box.isVisible())
        self.assertEqual(self.box.lines(), [SHORT])
        rect = self.box.spinner_rect()
        advance = QFontMetricsF(self.box.font()).horizontalAdvance(SHORT)
        self.assertGreaterEqual(rect.left(), self.box.line_x(0) + advance)
        self.assertTrue(self.box.spinner_timer_active())
        self.assertGreaterEqual(counter.shows, 1)

    def test_a_first_character_still_waiting_to_be_typed_shows_the_spinner_alone(self):
        # the one case left with no line of text: the text is in the box, its first character is not
        # typed yet, so the spinner stands alone and centred until that character lands
        self.box.place(SHORT, self.font, self.label, False, self.screen, typing_ms=30,
                       recognising=True)
        self.assertTrue(self.box.isVisible())
        self.assertEqual(self.box.lines(), [])
        rect = self.box.spinner_rect()
        self.assertEqual(rect.height(), self.line_height())
        self.assertAlmostEqual(rect.center().x(), self.box.width() / 2, delta=1)

    def test_the_first_characters_still_typing_in_leave_it_after_the_last_shown_one(self):
        self.box.place(SHORT, self.font, self.label, False, self.screen, typing_ms=30, recognising=True)
        self.assertEqual(self.box.shown_text(), '')
        self.assertTrue(self.box.advance_typing())
        rect_one = self.box.spinner_rect()
        advance = QFontMetricsF(self.box.font()).horizontalAdvance(self.box.shown_text())
        self.assertGreaterEqual(rect_one.left(), self.box.line_x(0) + advance)


class B_Wrapping(BoxCase):
    def test_the_last_line_leaves_room_for_it_at_every_length_of_the_text(self):
        # property over lengths: wherever the plain wrap would have filled the last line
        for length in range(1, 120):
            self.place(HAN[:length], recognising=True)
            pad_v, pad_h = self.box._padding()
            rect = self.box.spinner_rect()
            self.assertLessEqual(rect.right(), self.box.width() - pad_h + 0.5, length)
            self.assertGreaterEqual(rect.left(), pad_h, length)

    def test_the_wrap_is_the_plain_wrap_when_there_is_room_and_narrower_on_the_last_line_when_not(self):
        width = 400
        reserve = 40
        plain = wrap_lines(HAN, self.font, width)
        metrics = QFontMetrics(self.font)
        # a text whose plain last line leaves no room: take lengths until one is found
        tight = next(HAN[:n] for n in range(10, 100)
                     if metrics.horizontalAdvance(wrap_lines(HAN[:n], self.font, width)[-1]) + reserve > width)
        reserved = wrap_lines_reserving(tight, self.font, width, reserve)
        self.assertEqual(''.join(reserved), tight)                        # nothing lost
        self.assertLessEqual(metrics.horizontalAdvance(reserved[-1]) + reserve, width)
        self.assertGreater(len(reserved), len(wrap_lines(tight, self.font, width)) - 1)
        roomy = HAN[:3]
        self.assertEqual(wrap_lines_reserving(roomy, self.font, width, reserve),
                         wrap_lines(roomy, self.font, width))
        self.assertGreater(len(plain), 1)       # control: the long text does wrap

    def test_an_empty_text_has_no_lines(self):
        self.assertEqual(wrap_lines_reserving('', self.font, 400, 40), [])


class C_The_box_does_not_jump(BoxCase):
    def test_the_box_has_the_same_geometry_with_the_spinner_on_and_off(self):
        for text in (SHORT, '今天', HAN[:30], HAN[:90], HAN):
            self.place(text, recognising=False)
            off = (self.box.geometry(), self.box.lines())
            self.place(text, recognising=True)
            on = (self.box.geometry(), self.box.lines())
            self.assertEqual(on, off, text[:6])

    def test_the_box_is_never_narrower_than_the_text_and_its_spinner(self):
        self.place(SHORT)
        metrics = QFontMetrics(self.box.font())
        pad_h = self.box._padding()[1]
        needed = metrics.horizontalAdvance(SHORT) + self.box.spinner_reserve() + 2 * pad_h
        label = QRect(300, 40, 20, 30)
        self.place(SHORT, label=label)
        self.assertEqual(self.box.width(), needed)


class D_The_timer(BoxCase):
    def test_it_runs_only_while_the_spinner_is_on_and_the_box_is_shown(self):
        self.place(SHORT)
        self.assertFalse(self.box.spinner_timer_active())              # shown, spinner off
        self.place(SHORT, recognising=True)
        self.assertTrue(self.box.spinner_timer_active())
        self.assertEqual(self.box._spin_timer.rate(), 60)       # of a screen that says nothing (#407)
        self.place(SHORT, recognising=False)
        self.assertFalse(self.box.spinner_timer_active())

    def test_it_stops_when_the_box_hides_and_starts_again_when_it_shows(self):
        self.place(SHORT, recognising=True)
        self.box.hide()
        self.assertFalse(self.box.spinner_timer_active())
        self.box.show()
        self.assertTrue(self.box.spinner_timer_active())

    def test_closing_the_box_stops_it(self):
        self.place(SHORT, recognising=True)
        self.assertTrue(self.box.spinner_timer_active())
        self.place('', recognising=False)
        self.assertFalse(self.box.isVisible())
        self.assertFalse(self.box.spinner_timer_active())

    def test_a_tick_repaints_only_the_spinner(self):
        self.place(SHORT, recognising=True)
        updates = []
        self.box.update = lambda *args: updates.append(args)
        self.box._tick_spinner()
        self.assertEqual(len(updates), 1)
        self.assertEqual(len(updates[0]), 1)        # a region, not the whole box
        rect = self.box.spinner_rect().toAlignedRect()
        self.assertTrue(updates[0][0].contains(rect) and rect.contains(updates[0][0]))


class D2_The_rest_repaints_nothing(BoxCase):
    def test_a_tick_during_the_pause_between_two_turns_repaints_nothing(self):
        now = [10.0]
        self.box._clock = lambda: now[0]
        self.place(SHORT, recognising=True)
        updates = []
        self.box.update = lambda *args: updates.append(args)
        now[0] = 10.0 + 0.3
        self.box._tick_spinner()                    # mid-turn: a frame
        now[0] = 10.0 + 1.3
        self.box._tick_spinner()                    # the rest begins: the nib is back, a frame
        now[0] = 10.0 + 1.4
        self.box._tick_spinner()                    # still resting: nothing
        now[0] = 10.0 + 1.45
        self.box._tick_spinner()
        self.assertEqual(len(updates), 2)


class E_The_cycle(unittest.TestCase):
    def test_the_tokens(self):
        self.assertEqual(tokens.LOGO_SPIN_PAUSE_MS, tokens.DURATION_FAST_MS)
        self.assertEqual(tokens.LOGO_SPIN_PAUSE_MS, 300)
        self.assertEqual(NibSpinnerPainter().period_ms, tokens.LOGO_SPIN_MS + 300)

    def test_a_turn_eases_in_out_like_the_logo_then_rests_for_the_pause(self):
        painter = NibSpinnerPainter()
        period = painter.period_ms
        for ms in (0, 100, 300, 600, 900, 1100, 1199):
            expected = reference_bezier(*tokens.EASE_IN_OUT, ms / tokens.LOGO_SPIN_MS)
            self.assertAlmostEqual(painter.ease(ms / period), expected, delta=1e-3, msg=ms)
        for ms in (1200, 1300, 1499):
            self.assertEqual(painter.ease(ms / period), 0.0, ms)         # resting
        self.assertAlmostEqual(painter.ease(600 / period), 0.5, delta=1e-3)

    def test_the_box_reads_the_phase_from_its_clock_and_repeats(self):
        box = TranscriptBox(masked=False, opacity_source=lambda: 0.8)
        self.addCleanup(box.deleteLater)
        now = [100.0]
        box._clock = lambda: now[0]
        box.place(SHORT, QApplication.font(), QRect(300, 40, 120, 30), False, QRect(0, 0, 1600, 900),
                  typing_ms=0, recognising=True)
        self.addCleanup(box.hide)
        painter = box._spinner
        for after_s, fraction in ((0.0, 0.0), (0.6, 0.5), (1.1, None), (1.35, 0.0), (1.5, 0.0),
                                  (2.1, 0.5), (3.0, 0.0)):
            now[0] = 100.0 + after_s
            phase = box.spinner_phase()
            if fraction is not None:
                self.assertAlmostEqual(phase, fraction, delta=1e-3, msg=after_s)
            else:
                self.assertGreater(phase, 0.9)      # nearly the whole turn
        self.assertIsInstance(painter, SpinnerPainter)

    def test_a_turn_starts_when_the_spinner_comes_on(self):
        box = TranscriptBox(masked=False, opacity_source=lambda: 0.8)
        self.addCleanup(box.deleteLater)
        self.addCleanup(box.hide)
        now = [50.0]
        box._clock = lambda: now[0]
        args = (QApplication.font(), QRect(300, 40, 120, 30), False, QRect(0, 0, 1600, 900))
        box.place(SHORT, *args, typing_ms=0)
        now[0] = 57.3
        box.place(SHORT, *args, typing_ms=0, recognising=True)
        self.assertEqual(box.spinner_phase(), 0.0)
        now[0] = 57.3 + 0.6
        self.assertAlmostEqual(box.spinner_phase(), 0.5, delta=1e-3)
        now[0] = 60.0
        box.place(SHORT + '好', *args, typing_ms=0, recognising=True)     # more text: the turn goes on
        self.assertAlmostEqual(box.spinner_phase(), box._spinner.ease(((60.0 - 57.3) * 1000 % 1500) / 1500))


class F_The_pixels(BoxCase):
    """The engraving: the Transcribing logo's letterpress (ENGRAVE_INK over the box's fill, a white
    highlight one device px below the strokes), in device pixels; the nib turning changes the
    spinner's own rectangle only. Not the progress groove: no navy wall, no groove rim (#108)."""

    def colours_in(self, image, rect):
        found = {}
        for y in range(rect.top(), rect.bottom() + 1):
            for x in range(rect.left(), rect.right() + 1):
                found[image.pixelColor(x, y).rgb()] = found.get(image.pixelColor(x, y).rgb(), 0) + 1
        return found

    def test_the_ink_is_the_transcribing_logos_engrave_ink_with_a_white_highlight_below(self):
        # the spinner's own frame, drawn on nothing: opaque ENGRAVE_INK over the label colour, and white
        # (at any opacity: the thin strokes are antialiased) one device px below the ink
        self.place(SHORT, recognising=True)
        side = self.box.spinner_side()
        image = self.box._spinner.image(side, 1, 0.0)
        ink = rgb_of(over(tokens.ENGRAVE_INK, tokens.LABEL_BACKGROUND))
        white = rgb_of(QColor(tokens.BUTTON_TEXT_INVERTED))

        def close(colour, target):
            return colour.alpha() > 0 and all(abs(a - b) <= 4 for a, b in zip(rgb_of(colour), target))

        opaque = [(x, y) for y in range(side) for x in range(side)
                  if image.pixelColor(x, y).alpha() == 255 and rgb_of(image.pixelColor(x, y)) == ink]
        self.assertGreater(len(opaque), 10, 'control: the ink is drawn')
        # the highlight shows at the ink's lower edge: a white pixel right under an ink pixel
        edges = [(x, y + 1) for y in range(side - 1) for x in range(side)
                 if close(image.pixelColor(x, y), ink) and close(image.pixelColor(x, y + 1), white)]
        self.assertTrue(edges, 'a white highlight lies one device px below an ink edge')

    def test_no_pixel_of_the_progress_groove_wall_is_drawn(self):
        self.place(SHORT, recognising=True)
        image = self.box.grab().toImage()
        rect = self.box.spinner_rect().toAlignedRect()
        wall = QColor(tokens.PROGRESS_GROOVE_WALL)
        self.assertGreater(self.colours_in(image, rect).get(
            over(tokens.ENGRAVE_INK, tokens.LABEL_BACKGROUND).rgb(), 0), 30, 'control: the ink is drawn')
        near_wall = [(x, y) for y in range(rect.top(), rect.bottom() + 1)
                     for x in range(rect.left(), rect.right() + 1)
                     if all(abs(a - b) <= 12 for a, b in zip(
                         (image.pixelColor(x, y).red(), image.pixelColor(x, y).green(),
                          image.pixelColor(x, y).blue()),
                         (wall.red(), wall.green(), wall.blue())))]
        self.assertEqual(near_wall, [])

    def test_off_there_is_none_of_it(self):
        self.place(SHORT, recognising=False)
        image = self.box.grab().toImage()
        rect = self.box.spinner_rect()
        self.assertIsNone(rect)
        rim = qcolor(tokens.PROGRESS_GROOVE_RIM).rgb()
        wall = qcolor(tokens.PROGRESS_GROOVE_WALL).rgb()
        counts = self.colours_in(image, QRect(0, 0, image.width() - 1, image.height() - 1))
        self.assertEqual(counts.get(rim, 0) + counts.get(wall, 0), 0)

    def test_a_turn_changes_the_spinner_and_nothing_else(self):
        now = [10.0]
        self.box._clock = lambda: now[0]
        self.place(SHORT, recognising=True)
        rest = self.box.grab().toImage()
        now[0] = 10.0 + 0.3          # a quarter of the way in time, well into the turn
        turned = self.box.grab().toImage()
        rect = self.box.spinner_rect().toAlignedRect()
        changed = [(x, y) for y in range(rest.height()) for x in range(rest.width())
                   if rest.pixel(x, y) != turned.pixel(x, y)]
        self.assertTrue(changed, 'control: the frames differ')
        for x, y in changed:
            self.assertTrue(rect.contains(x, y), (x, y, rect))

    def test_the_microphone_stays_while_the_nib_turns(self):
        now = [10.0]
        self.box._clock = lambda: now[0]
        self.place(SHORT, recognising=True)
        rest = self.box.grab().toImage()
        now[0] = 10.0 + 0.3
        turned = self.box.grab().toImage()
        rect = self.box.spinner_rect().toAlignedRect()
        # the microphone is the upper half of the glyph: those rows are the same in both frames
        upper = range(rect.top(), rect.top() + rect.height() // 2)
        self.assertTrue(all(rest.pixel(x, y) == turned.pixel(x, y)
                            for y in upper for x in range(rect.left(), rect.right() + 1)))

    def test_the_pause_frame_is_the_resting_frame(self):
        now = [10.0]
        self.box._clock = lambda: now[0]
        self.place(SHORT, recognising=True)
        rest = self.box.grab().toImage()
        now[0] = 10.0 + 1.4          # in the pause
        self.assertEqual(self.box.grab().toImage(), rest)


class G_On_the_label(unittest.TestCase):
    def setUp(self):
        self.screen = QRect(0, 0, 1600, 900)
        self.badge = RecIndicator(platform_name=None, compositor_probe=lambda: False,
                                  position_source=lambda: 'top', playful_source=lambda: True,
                                  transcript_font_source=lambda: 'label',
                                  transcript_typing_source=lambda: 0, opacity_source=lambda: 80)
        self.badge._screen_for_label = lambda: FakeScreen(self.screen)
        self.box = self.badge.transcript_box()
        self.box._reduced_motion = lambda: False    # #234: less motion types at once; not here
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)
        self.addCleanup(self.box.hide)
        self.badge.updateStatus('recording')

    def test_a_segment_in_flight_shows_nothing_while_the_session_has_said_nothing(self):
        counter = ShowCounter(self.box)
        self.badge.set_recognising(True)
        self.assertTrue(self.badge.recognising())
        self.assertFalse(self.box.isVisible())
        self.assertFalse(self.box.spinner_timer_active())
        self.assertEqual(counter.shows, 0)

    def test_text_arriving_during_a_segment_shows_the_text_and_then_the_spinner(self):
        self.badge.set_recognising(True)
        self.badge.set_session_text(SHORT)
        self.assertTrue(self.box.isVisible())
        self.assertEqual(self.box.lines(), [SHORT])
        self.assertIsNotNone(self.box.spinner_rect())
        self.assertTrue(self.box.spinner_timer_active())

    def test_a_segment_that_ends_with_no_text_never_shows_the_box(self):
        counter = ShowCounter(self.box)
        self.badge.set_recognising(True)
        self.badge.set_recognising(False)
        self.assertEqual(counter.shows, 0)
        self.assertFalse(self.box.isVisible())

    def test_text_and_spinner_come_and_go_independently(self):
        self.badge.set_session_text(SHORT)
        self.assertIsNone(self.box.spinner_rect())
        self.badge.set_recognising(True)
        self.assertIsNotNone(self.box.spinner_rect())
        self.badge.set_session_text(SHORT + '好')
        self.assertIsNotNone(self.box.spinner_rect())
        self.badge.set_recognising(False)
        self.assertIsNone(self.box.spinner_rect())
        self.assertTrue(self.box.isVisible())               # the text stays until the paste
        self.assertEqual(self.box.text(), SHORT + '好')

    def test_the_spinner_leaves_with_the_result_not_when_the_typing_is_done(self):
        self.badge._transcript_typing_source = lambda: 30
        self.badge.set_session_text(SHORT)
        self.badge.set_recognising(True)
        self.assertTrue(self.box.typing_pending())
        self.badge.set_recognising(False)
        self.assertTrue(self.box.typing_pending())          # still typing ...
        self.assertIsNone(self.box.spinner_rect())          # ... and the spinner is gone

    def test_the_end_of_the_session_clears_both(self):
        self.badge.set_session_text(SHORT)
        self.badge.set_recognising(True)
        self.badge.end_session_text()
        self.assertFalse(self.badge.recognising())
        self.assertFalse(self.box.isVisible())
        self.assertFalse(self.box.spinner_timer_active())

    def test_before_the_label_was_shown_it_waits_for_it(self):
        badge = RecIndicator(platform_name=None, compositor_probe=lambda: False,
                             position_source=lambda: 'top', playful_source=lambda: True,
                             transcript_font_source=lambda: 'label',
                             transcript_typing_source=lambda: 0, opacity_source=lambda: 80)
        self.addCleanup(badge.deleteLater)
        badge.set_recognising(True)
        self.assertTrue(badge.recognising())
        self.assertFalse(badge.transcript_box().isVisible())


if __name__ == '__main__':
    unittest.main(verbosity=2)
