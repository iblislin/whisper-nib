# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The messages beside the recording label while somebody is speaking (#434, ui/message_label.py): each row of
the issue's table, where they stand in every place, style, screen and language, and the short sentences.
The labels and the text box are the real ones; the screens are invented (test_capture_label.py).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_message_label -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import itertools
import subprocess
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import i18n_support  # noqa: E402
i18n_support.zh_tw_module(globals())

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt  # noqa: E402
from PySide6.QtGui import QFontInfo, QRegion  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
import shiboken6  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

import test_capture_label as small  # noqa: E402
from test_transcript_box import FakeScreen  # noqa: E402
from wait_support import assert_within, wait_out_timers  # noqa: E402
from whisperwriter import correction_paste, error_log, main, server_version  # noqa: E402
from whisperwriter.i18n import translate  # noqa: E402
from whisperwriter.ui import rec_indicator, tokens  # noqa: E402
from whisperwriter.ui.label_place import PLACES  # noqa: E402
from whisperwriter.ui.label_style import STYLES  # noqa: E402
from whisperwriter.ui.widgets.colour import qcolor  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAID = '今天天氣很好我們一起去公園散步。'
GREEN_TEXT, LONG_TEXT = '已取代 5 個字元', '沒有取代，請手動刪除原本的文字，' * 8
SCREENS = {'1920x1080': QRect(0, 0, 1920, 1080), 'left of the first': QRect(-1920, 0, 1920, 1080),
           'at 150 %': QRect(1920, 0, 1280, 720), '4K': QRect(0, 0, 3840, 2160),
           'with a panel': QRect(60, 30, 1860, 1050)}


class Case(small.Case):
    def setUp(self):
        super().setUp()
        self.addCleanup(self.away_with_the_message)

    def away_with_the_message(self):
        if shiboken6.isValid(self.status) and self.message is not None:
            self.message.hide()

    @property
    def message(self):
        return self.status.message_label()

    def on(self, area):
        self.screen = self.status_screen = FakeScreen(area)

    def say(self, text=GREEN_TEXT, color=tokens.GREEN, ms=60000, icon='copy'):
        self.status.show_notice(text, color, ms, icon)

    def take(self, words=''):
        self.status.updateStatus('recording')
        if words:
            self.status.set_session_text(words)
            self.assertTrue(self.status.transcript_box().isVisible(), 'control')

    def clean(self):
        self.recording.end()
        self.status.end_session_text()
        self.status.hide()
        self.status.transcript_box().hide()
        if self.message is not None:
            self.message.hide()

    def assert_clear(self, area=small.SCREEN):
        """The message covers nothing, and all of it is on the screen of the label."""
        at, status = self.message.stands(), self.status
        self.assertTrue(self.message.isVisible())
        self.assertEqual(self.message.geometry(), at)
        self.assertTrue(area.contains(at), (at, area))
        self.assertTrue(area.contains(status.geometry().center()), 'control: the same screen')
        self.assertFalse(at.intersects(status.room_taken()), (at, status.room_taken()))
        self.assertFalse(at.intersects(status.geometry()), (at, status.geometry()))
        box = status.transcript_box()
        if box.isVisible():
            self.assertFalse(at.intersects(box.geometry()), (at, box.geometry()))
        if self.label.isVisible():
            self.assertFalse(at.intersects(self.label.stands()), (at, self.label.stands()))
        self.assertEqual(self.message.shape(), self.whole(), 'and none of it is cut out')

    def whole(self):
        from whisperwriter.ui.joined_shape import rounded_region
        return rounded_region(self.message.rect(), self.message.corner_radius())


class WhereItStands(Case):
    def each(self, check, positions=('top', 'bottom', 'left', 'right'), recorded=(False, True)):
        for self.position, self.style, records, words in itertools.product(
                positions, STYLES, recorded, ('', SAID * 6)):
            with self.subTest(position=self.position, style=self.style, records=records, box=bool(words)):
                if records:
                    self.recording.begin()
                self.take(words)
                check(records)
                self.clean()

    def test_nobody_is_speaking(self):
        """As it always was: the message is the status label's own."""
        self.say()
        self.assertEqual((self.status.isVisible(), self.status.text()), (True, GREEN_TEXT))
        self.assertIsNone(self.message)

    def test_beside_the_label_in_every_place_and_style(self):
        def check(records):
            before = self.status.geometry(), self.status.transcript_box().geometry()
            self.say()
            self.assert_clear()
            at, middle = self.message.geometry(), self.status.middle()
            if self.position in ('top', 'bottom'):
                self.assertGreater(at.left(), self.status.room_taken().right(), 'right of it')
                self.assertLessEqual(abs(at.center().y() - middle.y()), 1, 'in its row')
            else:
                self.assertEqual(at.center().y() < middle.y(), not records, 'where the box is not')
            self.assertEqual(before, (self.status.geometry(), self.status.transcript_box().geometry()))
            for state in ('transcribing', 'error'):
                self.status.updateStatus(state)
                self.assert_clear()
        self.each(check)

    def test_the_small_label_of_a_recording_keeps_its_place(self):
        def check(_records):
            at = self.label.geometry()
            self.say()
            self.assertEqual(self.label.geometry(), at)
            self.assert_clear()
            mine, middle = self.message.geometry(), self.status.middle()
            far = (lambda r: abs(r.center().x() - middle.x())) if self.position in ('top', 'bottom') else (
                lambda r: abs(r.center().y() - middle.y()))
            self.assertGreater(far(mine), far(at), 'beyond it')
        self.each(check, recorded=(True,))

    def test_every_place_on_every_screen(self):
        self.position = 'custom'
        for (name, area), self.style, records, text in itertools.product(
                SCREENS.items(), ('bar', 'ring'), (False, True), (GREEN_TEXT, LONG_TEXT)):
            self.on(area)
            for x, y in itertools.product((0., .03, .2, .5, .62, .8, .97, 1.), (0., .3, .5, 1.)):
                self.custom = {'x': x, 'y': y}
                with self.subTest(screen=name, style=self.style, records=records, x=x, y=y, text=text[:6]):
                    if records:
                        self.recording.begin('山雀瀏覽器（所有分頁，還有一個很長的名字）')
                    self.take(SAID)
                    self.say(text)
                    self.assert_clear(area)
                self.clean()

    def test_left_where_the_right_has_no_room(self):
        self.position, self.custom = 'custom', {'x': .97, 'y': 0.}
        self.take()
        self.say()
        self.assertLess(self.message.geometry().right(), self.status.geometry().left())
        self.assertEqual(self.message.text(), GREEN_TEXT)

    def test_only_a_text_without_room_is_cut(self):
        self.take()
        self.say(LONG_TEXT)
        self.assertTrue(self.message.text().endswith('…'))
        self.assertEqual(self.message.accessibleName(), LONG_TEXT)
        self.assert_clear()
        self.say()
        self.assertEqual(self.message.text(), GREEN_TEXT)

    def test_a_wider_word_moves_it_on_and_a_shorter_one_does_not(self):
        self.take()
        self.say()
        at = self.message.geometry()
        self.status.updateStatus('transcribing')
        self.assertEqual(self.message.stands(), at)
        with mock.patch.object(self.status, 'sizeHint', return_value=QSize(1000, self.status.height())):
            self.status._present('W' * 30, None, None, tokens.LABEL_TEXT, tokens.LABEL_BACKGROUND)
            self.assertEqual(self.status.width(), 1000, 'control')
            self.assert_clear()
        self.assertNotEqual(self.message.stands(), at)

    def test_it_makes_room_for_the_end_of_a_change_of_width(self):
        """The label grows for 0.3 s; the message goes at the beginning."""
        self.still = False
        self.take()
        self.say()
        hint = QSize(1000, self.status.height())
        with mock.patch.object(self.status, 'sizeHint', return_value=hint):
            self.status.updateStatus('transcribing')
            self.assertLess(self.status.width(), 1000, 'control: it has only begun')
            end = QRect(QPoint(), hint)
            end.moveCenter(self.status.geometry().center())
            self.assertFalse(self.message.stands().intersects(end))

    def test_a_recording_that_begins_during_the_message(self):
        for self.position in ('top', 'left'):
            self.take()
            self.say()
            self.recording.begin()
            self.assert_clear()
            self.clean()

    def test_the_object_of_the_screen_is_gone(self):
        """A QScreen can die during a take (RecIndicator._live_screen); the message was lost then."""
        self.take()
        self.status._screen = None
        self.assertIsNone(self.status.stands_on(), 'control')
        self.say()
        self.assert_clear()

    def test_the_next_take_is_on_another_screen(self):
        self.still = False
        self.plugged_in = [self.screen, FakeScreen(small.RIGHT_SCREEN)]
        self.take()
        self.say()
        self.status.updateStatus('idle')
        self.status_screen = self.plugged_in[1]
        self.take()
        self.assertNotEqual(self.message.glide.state(), self.message.glide.State.Running)
        self.assert_clear(small.RIGHT_SCREEN)


class ComingAndGoing(Case):
    def test_it_goes_when_its_time_is_over_and_the_label_stays(self):
        self.take()
        self.say(ms=50)
        self.assertTrue(self.message.isVisible())
        assert_within(self, lambda: not self.message.isVisible(), 'the end of the message')
        self.assertEqual((self.status.isVisible(), self.status.text()), (True, 'REC'))

    def test_its_time_is_that_of_every_message(self):
        self.take()
        self.status.show_notice(GREEN_TEXT, tokens.GREEN)
        self.assertEqual(self.message._end.interval(), rec_indicator.NOTICE_HIDE_MS)

    def test_a_newer_one_takes_its_place(self):
        self.take()
        self.say('一', ms=50)
        first = self.message
        self.say('二二二', tokens.ORANGE)
        self.assertIs(self.message, first)
        self.assertEqual(self.message.text(), '二二二')
        wait_out_timers(self, 60, 'the time of the older one')
        self.assertTrue(self.message.isVisible())
        self.assert_clear()

    def test_a_take_begins_while_a_message_shows(self):
        for self.position, self.style in itertools.product(('top', 'left'), ('bar', 'ring')):
            self.still = False
            with self.subTest(position=self.position, style=self.style):
                self.say(ms=60000)
                self.assertEqual(self.status.text(), GREEN_TEXT, 'control')
                self.status.updateStatus('recording')
                self.assertEqual((self.status.isVisible(), self.status.text()), (True, 'REC'), 'at once')
                self.assertFalse(self.status._hide_timer.isActive())
                glide = self.message.glide
                self.assertEqual(glide.state(), glide.State.Running)
                self.assertEqual(glide.duration(), 300)
                self.assertLessEqual((self.message.geometry().center() - self.status.middle()).manhattanLength(), 3)
                glide.pause()
                disc = self.status.label_region().translated(self.status.pos())
                for ms in range(0, 300, 30):
                    glide.setCurrentTime(ms)
                    painted = self.message.shape().translated(self.message.pos())
                    self.assertTrue(painted.intersected(disc).isEmpty(), (ms, 'nothing shines through'))
                glide.resume()
                assert_within(self, lambda: glide.state() != glide.State.Running, 'the end of the way')
                self.assert_clear()
            self.clean()

    def test_the_rest_of_its_time_and_not_a_new_one(self):
        self.say(ms=60000)
        self.status._hide_timer.start(1000)
        self.status.updateStatus('recording')
        self.assertLessEqual(self.message._end.interval(), 1100)       # (Qt may add 5 % to a timer)

    def test_less_motion(self):
        self.say()
        self.status.updateStatus('recording')
        self.assertNotEqual(self.message.glide.state(), self.message.glide.State.Running)
        self.assert_clear()

    def test_the_take_ends_first(self):
        for self.style, records in itertools.product(('bar', 'ring'), (False, True)):
            if records:
                self.recording.begin()
            self.take()
            self.say(ms=300)
            at = self.message.geometry()
            self.status.updateStatus('transcribing')
            self.status.updateStatus('idle')
            self.assertFalse(self.status.isVisible())
            self.assertEqual((self.message.isVisible(), self.message.geometry()), (True, at))
            assert_within(self, lambda: not self.message.isVisible(), 'its own end')
            self.clean()

    def test_the_small_label_goes_back_only_after_the_message(self):
        """A place where it would cover the message on its way home."""
        self.position, self.custom, self.style = 'custom', {'x': .62, 'y': 0.}, 'ring'
        self.recording.begin('山雀瀏覽器（所有分頁，還有一個很長的名字）')
        self.take()
        self.say('沒有取代，請手動刪除原本的文字')
        self.assertLess(self.message.geometry().left(), self.status.geometry().left(), 'control: at the left')
        at = self.label.geometry()
        self.back()
        self.assertEqual(self.label.geometry(), at)
        self.assertTrue(self.label._return.isActive())
        self.message.hide()
        self.label._go_back()
        self.assertNotEqual(self.label.geometry(), at)

    def test_a_recording_that_begins_after_the_take_does_not_cover_it(self):
        self.style = 'ring'
        self.take()
        self.say()
        self.status.updateStatus('idle')
        self.recording.begin()
        self.assertFalse(self.message.stands().intersects(self.label.stands()))
        self.assertTrue(small.SCREEN.contains(self.message.stands()))

    def test_a_message_after_the_take_takes_the_label_and_the_older_one_goes(self):
        for show in (lambda: self.say('二'), lambda: self.status.updateStatus('error')):
            self.take()
            self.say()
            self.status.updateStatus('idle')
            show()
            self.assertTrue(self.status.isVisible())
            self.assertFalse(self.message.isVisible(), 'one message at a time')
            self.clean()

    def test_a_failure_on_the_label_goes_aside_too(self):
        self.status.set_error_reason('貼上失敗')
        self.status.updateStatus('error')
        self.status.updateStatus('recording')
        self.assertEqual(self.status.text(), 'REC')
        self.assertEqual((self.message.text(), self.message._said[1]), ('貼上失敗', tokens.RED))

    def test_the_error_of_a_take_does_not(self):
        self.take()
        self.status.updateStatus('error')
        self.status.updateStatus('recording')
        self.assertIsNone(self.message)


class TheWindow(Case):
    def test_neither_the_focus_nor_a_click(self):
        self.take()
        self.say()
        flags = self.message.windowFlags()
        for flag in (Qt.WindowType.WindowDoesNotAcceptFocus, Qt.WindowType.WindowTransparentForInput,
                     Qt.WindowType.WindowStaysOnTopHint):
            self.assertTrue(flags & flag, flag)
        self.assertTrue(self.message.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating))
        self.assertTrue(self.message.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents))
        self.assertEqual(self.message.focusPolicy(), Qt.FocusPolicy.NoFocus)

    def test_it_goes_with_its_owner(self):
        owner = rec_indicator.RecIndicator()
        owner.updateStatus('recording')
        owner.show_notice(GREEN_TEXT, tokens.GREEN, 50)
        message = owner.message_label()
        end = message._end
        self.assertTrue(end.isActive(), 'control')
        self.away(owner)
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        self.assertFalse(shiboken6.isValid(message))
        self.assertFalse(shiboken6.isValid(end))
        wait_out_timers(self, 60, 'its time')

    def test_the_program_ends_while_one_shows(self):
        code = ('import sys\n'
                'from PySide6.QtCore import QTimer\n'
                'from PySide6.QtWidgets import QApplication\n'
                'app = QApplication([])\n'
                'from whisperwriter.ui.rec_indicator import RecIndicator\n'
                'label = RecIndicator()\n'
                'label.show_notice("a", "#21BA45", 40)\n'
                'label.updateStatus("recording")\n'
                'assert label.message_label().isVisible()\n'
                'QTimer.singleShot(5, app.quit)\n'
                'app.exec()\n'
                'import time; time.sleep(.1)\n'
                'print("ended")\n')
        ran = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, timeout=120,
                             env={**os.environ, 'PYTHONPATH': os.pathsep.join(
                                 [os.path.join(REPO, 'src'), os.environ.get('PYTHONPATH', '')])})
        self.assertEqual((ran.returncode, ran.stdout.strip()), (0, 'ended'), ran.stderr)
        self.assertNotIn('Traceback', ran.stderr)

    def test_without_a_compositor_what_lies_behind_the_label_is_cut_off(self):
        self.still = False
        self.status = rec_indicator.RecIndicator(
            platform_name='xcb', compositor_probe=lambda: False, position_source=lambda: 'top',
            style_source=lambda: STYLES['bar'], playful_source=lambda: True)
        self.addCleanup(self.away, self.status)
        self.say('短')
        self.status.updateStatus('recording')
        self.message.glide.pause()
        self.message.glide.setCurrentTime(0)
        self.assertTrue(self.status.geometry().contains(self.message.geometry()), 'control: all of it is behind')
        self.assertFalse(self.message.mask().isEmpty(), 'an empty mask would be none')
        self.assertTrue(self.message.mask().intersected(QRegion(self.message.rect())).isEmpty())
        self.message.glide.resume()
        assert_within(self, lambda: self.message.geometry() == self.message.stands(), 'the way')
        self.assertEqual(self.message.mask().boundingRect(), self.message.rect())


class TheLook(Case):
    """Decided by the maintainer: beside a round label grey, and only the icon has the colour."""

    def colours(self, color):
        self.take()
        with mock.patch.object(self.status, 'opacity_percent', return_value=100):
            self.say(color=color)
            image = self.message.grab().toImage()
        self.assertGreater(image.width(), 0)
        return [image.pixelColor(x, y).rgb() for x in range(image.width()) for y in range(image.height())]

    def test_beside_a_bar_all_of_it_has_the_colour(self):
        for color in (tokens.GREEN, tokens.ORANGE, tokens.RED):
            pixels = self.colours(color)
            self.assertGreater(pixels.count(qcolor(color).rgb()), len(pixels) / 2, color)
            self.clean()

    def test_beside_a_round_one_only_the_icon(self):
        for self.style in [name for name, style in STYLES.items() if style.round]:
            for color in (tokens.GREEN, tokens.ORANGE, tokens.RED):
                pixels = self.colours(color)
                self.assertGreater(pixels.count(qcolor(tokens.LABEL_BACKGROUND).rgb()), len(pixels) / 2, color)
                em = self.message._line.em
                left = self.message.grab(QRect(self.message._line.icon_x, 0, em, self.message.height())).toImage()
                rest = self.message.grab(QRect(self.message._line.icon_x + em + 1, 0, self.message.width(),
                                               self.message.height())).toImage()
                self.assertGreater(self.coloured(left), 0, color)
                self.assertEqual(self.coloured(rest), 0, color)
                self.clean()

    @staticmethod
    def coloured(image):
        return sum(image.pixelColor(x, y).alpha() > 200 and image.pixelColor(x, y).hsvSaturation() > 60
                   for x in range(image.width()) for y in range(image.height()))

    def test_the_size_and_the_font_of_the_small_label(self):
        self.recording.begin()
        for self.style, self.playful in itertools.product(('bar', 'ring'), (True, False)):
            self.take()
            self.recording.at(self.recording.elapsed + 1)
            self.say()
            self.assertEqual(self.message.height(), self.label.height())
            self.assertEqual(self.message._line.font, self.label._line.font)
            self.clean()
            self.recording.begin()

    def test_at_rest_it_is_not_painted(self):
        self.take()
        self.say()
        self.message.grab()
        with mock.patch.object(self.message, 'update') as update:
            for level in (.1, .5, .3):
                self.status.push_level(level)
                self.status._repaint_levels()
            self.status.set_session_text(SAID)
        update.assert_not_called()


class TheShortSentences(Case):
    """Decided by the maintainer: during a take a long message says a short sentence of its own."""

    ROOM = 755          # one side of the bar label on a screen 1920 px wide

    def said(self):
        """Every message, as (name, Notice), in the language of now."""
        for source in correction_paste.MESSAGES:
            yield source, correction_paste.notice(source, count=1000, reason='not-newest-row (only the newest)')
        for code in (error_log.OWN_WINDOW, error_log.PASTE_OVERTAKEN, error_log.PASTE_KEY_LATE,
                     error_log.PROGRAM_BUSY, error_log.TYPING_STOPPED):
            yield code, error_log.entry_label({'category': error_log.PASTE, 'code': code})
        yield 'loading', translate('main', main.ENGINE_LOADING)
        yield 'older', translate('server_version', server_version.OLDER_SERVER)

    def test_they_fit_beside_the_bar(self):
        for language, self.playful in itertools.product(('zh_TW', 'en'), (True, False)):
            i18n_support.use_language(language)
            try:
                messages = list(self.said())
            finally:
                i18n_support.use_language('zh_TW')
            self.assertEqual(len(messages), 19)
            for source, text in messages:
                with self.subTest(language=language, playful=self.playful, source=source):
                    self.take()
                    self.say(text)
                    self.assertEqual(self.message.text(), getattr(text, 'short', text), 'not cut')
                    self.assertLessEqual(self.message.width(), self.ROOM)
                self.clean()

    def test_one_side_of_the_bar_has_that_much_room(self):
        self.take()
        room = small.SCREEN.right() + 1 - self.margin() - (self.status.geometry().right() + 1 + self.margin())
        self.assertGreaterEqual(room, self.ROOM)

    def test_they_still_say_what_to_do(self):
        for language in ('zh_TW', 'en'):
            i18n_support.use_language(language)
            try:
                for source, text in self.said():
                    if 'Ctrl+V' in text:
                        self.assertIn('Ctrl+V', getattr(text, 'short', text), source)
                    self.assertNotIn('{', getattr(text, 'short', text))
            finally:
                i18n_support.use_language('zh_TW')

    def test_the_whole_sentence_where_nobody_speaks_and_the_short_one_beside(self):
        text = correction_paste.notice(correction_paste.DELETED, count=12)
        self.assertNotEqual(text, text.short, 'control')
        self.say(text)
        self.assertEqual(self.status.text(), text)
        self.status.updateStatus('recording')
        self.assertEqual(self.message.text(), text.short)
        self.assertEqual(self.message.accessibleName(), text.short)


class TheRule(unittest.TestCase):
    """label_place.beside(): the one place of the rule, for both labels."""

    AREA, SIZE = QRect(0, 0, 1000, 600), QSize(200, 30)

    def beside(self, room, place='top', above=False, taken=None, size=None):
        from collections import namedtuple

        from whisperwriter.ui.label_place import beside
        size = size or self.SIZE
        found, corner = beside(
            self.AREA, 10, PLACES[place], room, room.center(), above,
            lambda room=None: namedtuple('L', 'size')(size if room is None else QSize(min(room, size.width()), 30)),
            taken)
        return QRect(corner, found.size)

    def test_the_row(self):
        room = QRect(400, 10, 200, 40)
        self.assertEqual(self.beside(room), QRect(610, 14, 200, 30))
        self.assertEqual(self.beside(room, taken=QRect(610, 14, 100, 30)), QRect(720, 14, 200, 30))
        self.assertEqual(self.beside(room, taken=QRect(610, 14, 250, 30)), QRect(190, 14, 200, 30))
        self.assertEqual(self.beside(room, taken=QRect(290, 14, 100, 30)), QRect(610, 14, 200, 30))
        self.assertEqual(self.beside(QRect(790, 10, 200, 40)), QRect(580, 14, 200, 30))
        self.assertEqual(self.beside(QRect(300, 10, 200, 40), size=QSize(900, 30)), QRect(510, 14, 480, 30))
        self.assertEqual(self.beside(QRect(500, 10, 200, 40), size=QSize(900, 30)), QRect(10, 14, 480, 30))

    def test_the_column(self):
        room = QRect(10, 280, 100, 40)
        self.assertEqual(self.beside(room, 'left'), QRect(10, 330, 200, 30))
        self.assertEqual(self.beside(room, 'left', above=True), QRect(10, 240, 200, 30))
        self.assertEqual(self.beside(room, 'left', taken=QRect(10, 330, 100, 30)), QRect(10, 370, 200, 30))
        self.assertEqual(self.beside(QRect(890, 280, 100, 40), 'right').right(), 989)
        self.assertEqual(self.beside(room, 'left', size=QSize(1500, 30)), QRect(10, 330, 980, 30), 'cut')


class BothUseIt(Case):
    def test_the_same_part(self):
        from whisperwriter.ui import capture_label, message_label
        with mock.patch.object(capture_label, 'beside', wraps=capture_label.beside) as first, \
                mock.patch.object(message_label, 'beside', wraps=message_label.beside) as second:
            self.recording.begin()
            self.take()
            self.say()
        self.assertTrue(first.called)
        self.assertTrue(second.called)
        self.assertGreater(QFontInfo(self.message._line.font).pixelSize(), 0)


if __name__ == '__main__':
    unittest.main()
