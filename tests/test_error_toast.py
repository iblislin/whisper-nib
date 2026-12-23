# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The failure toast (0.3.0 #69): one fomantic-qt `Toast` per failure, in the corner of the screen,
with a plain-language reason and a 「詳細」 link to the diagnostics page; the same category within
60 s is one toast with a count; it never takes focus (the user's window manager follows the
pointer) and fits the toast's single line at 1.0 and 1.5 device pixels per logical pixel.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_error_toast
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QRect, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QFontMetricsF  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import error_log  # noqa: E402
from whisperwriter.ui import error_toast  # noqa: E402
from whisperwriter.ui import tokens  # noqa: E402
from test_theme import themed  # noqa: E402

SCREEN = QRect(0, 0, 1920, 1080)


def entry(code='cuda-device', category='gpu', fallback=None, stage='transcribe'):
    return {'time': '2026-12-11T10:00:00', 'category': category, 'code': code, 'stage': stage,
            'error_type': 'RuntimeError', 'message': 'x', 'traceback': 'tb', 'fallback': fallback}


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def dispose(toaster):
    """Hide the toaster and really delete it now. A shown toaster left behind (hidden by nobody,
    its deleteLater never run: unittest has no event loop) is repainted by the next module's
    `processEvents`, and that paint is fomantic-qt's first read of its root em, which freezes
    the configuration before the module has applied its own theme."""
    toaster.hide()
    toaster.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


class Base(unittest.TestCase):
    def setUp(self):
        themed(self)        # the application's em first: fomantic-qt freezes it at its first widget
        self.clock = Clock()
        self.toaster = error_toast.ErrorToaster(
            clock=self.clock, screen_source=lambda: SCREEN, compositor_probe=lambda: True)
        self.addCleanup(dispose, self.toaster)


class Showing(Base):
    def test_a_failure_shows_the_reason_and_what_to_do(self):
        self.toaster.notify(entry())
        shown = self.toaster.shown()
        self.assertEqual(shown['title'], 'GPU 無法使用')
        self.assertEqual(shown['message'], '請重新開機 ［詳細］')
        self.assertTrue(self.toaster.isVisible())

    def test_the_message_ends_with_the_details_link(self):
        self.toaster.notify(entry())
        self.assertTrue(self.toaster.shown()['message'].endswith('［詳細］'))
        self.assertEqual(error_log.details_link(), '［詳細］')

    def test_a_cpu_retry_says_so_and_is_a_warning_not_an_error(self):
        self.toaster.notify(entry(code='cuda-oom', fallback='cpu'))
        shown = self.toaster.shown()
        self.assertIn('已改用 CPU', shown['message'])
        self.assertEqual(shown['cls'], 'warning')

    def test_a_clipboard_that_was_not_kept_is_a_warning_the_text_was_pasted(self):
        self.toaster.notify(entry(code='clipboard-not-kept', category='paste', stage='paste'))
        shown = self.toaster.shown()
        self.assertEqual((shown['title'], shown['cls']), ('剪貼簿沒有還原', 'warning'))

    def test_a_failure_is_an_error_toast(self):
        self.toaster.notify(entry(code='paste', category='paste', stage='paste'))
        self.assertEqual(self.toaster.shown()['cls'], 'error')

    def test_it_sits_in_the_top_right_corner_of_the_screen(self):
        self.toaster.notify(entry())
        rect = self.toaster.toast_box_global()
        # Fomantic's own 12 px container distance from the corner, give or take the border
        self.assertTrue(8 <= SCREEN.right() - rect.right() <= 16, rect)
        self.assertTrue(8 <= rect.top() - SCREEN.top() <= 16, rect)
        self.assertLess(rect.left(), SCREEN.right() - 300)

    def test_it_stays_up_long_enough_to_read(self):
        self.toaster.notify(entry())
        self.assertEqual(self.toaster.display_time_ms(), tokens.TOAST_DISPLAY_MS)
        self.assertGreaterEqual(tokens.TOAST_DISPLAY_MS, 6000)


class Merging(Base):
    def test_the_same_category_within_a_minute_is_one_toast_with_a_count(self):
        self.toaster.notify(entry())
        self.assertNotIn('×', self.toaster.shown()['title'])
        self.clock.now += 10
        self.toaster.notify(entry(code='cuda-oom'))
        self.assertTrue(self.toaster.shown()['title'].endswith(' ×2'))
        self.clock.now += 10
        self.toaster.notify(entry())
        self.assertTrue(self.toaster.shown()['title'].endswith(' ×3'))

    def test_a_quiet_minute_starts_over(self):
        self.toaster.notify(entry())
        self.clock.now += 61
        self.toaster.notify(entry())
        self.assertNotIn('×', self.toaster.shown()['title'])

    def test_another_category_is_its_own_toast(self):
        self.toaster.notify(entry())
        self.toaster.notify(entry(code='paste', category='paste', stage='paste'))
        self.assertNotIn('×', self.toaster.shown()['title'])
        self.assertEqual(self.toaster.shown()['title'], '文字沒有貼上')

    def test_a_new_failure_takes_the_place_of_the_one_on_screen(self):
        """fomantic-qt's Toast stacks since 0.4.0; the window has room for one toast, so a second
        one under the first was cut off at its edge."""
        places = []
        for code, category in (('cuda-device', 'gpu'), ('paste', 'paste'), ('cuda-oom', 'gpu')):
            self.toaster.notify(entry(code=code, category=category))
            self.assertEqual(self.toaster.toast.boxes(), 1)
            self.assertEqual(len(self.toaster.findChildren(type(self.toaster.toast))), 1)
            places.append(self.toaster.toast_box_local())
        self.assertEqual(places, [places[0]] * 3)
        self.assertTrue(QRectF(self.toaster.rect()).contains(places[0]))

    def test_the_end_of_a_replaced_toast_does_not_hide_the_new_one(self):
        self.toaster.notify(entry())
        replaced = self.toaster.toast
        self.toaster.notify(entry(code='paste', category='paste'))
        self.assertIsNot(self.toaster.toast, replaced)
        replaced.phaseChanged.emit('gone')
        self.assertTrue(self.toaster.isVisible())


class Interaction(Base):
    def test_clicking_the_toast_asks_for_the_diagnostics_page(self):
        asked = []
        self.toaster.detailsRequested.connect(lambda: asked.append(True))
        self.toaster.notify(entry())
        box = self.toaster.toast_box_local()
        QTest.mouseClick(self.toaster.toast, Qt.LeftButton, Qt.NoModifier, box.center().toPoint())
        self.assertEqual(asked, [True])

    def test_it_can_never_take_focus(self):
        flags = self.toaster.windowFlags()
        self.assertTrue(flags & Qt.X11BypassWindowManagerHint)
        self.assertTrue(flags & Qt.WindowDoesNotAcceptFocus)
        self.assertTrue(flags & Qt.WindowStaysOnTopHint)
        self.assertTrue(self.toaster.testAttribute(Qt.WA_ShowWithoutActivating))
        self.assertEqual(self.toaster.focusPolicy(), Qt.NoFocus)

    def test_the_window_goes_when_the_toast_is_gone(self):
        self.toaster.notify(entry())
        self.toaster.toast.phaseChanged.emit('gone')
        self.assertFalse(self.toaster.isVisible())

    def test_the_window_goes_as_soon_as_the_toast_has_faded_out(self):
        self.toaster.notify(entry())
        self.toaster.toast.phaseChanged.emit('collapse')
        self.assertFalse(self.toaster.isVisible())

    def test_it_is_not_hidden_while_the_toast_is_only_fading(self):
        self.toaster.notify(entry())
        self.toaster.toast.phaseChanged.emit('out')
        self.assertTrue(self.toaster.isVisible())


class Fit(unittest.TestCase):
    """The toast has one line for the message: what does not fit is cut in front of the link."""

    CASES = (('cuda-oom', 'gpu'), ('cuda-device', 'gpu'), ('cuda-other', 'gpu'),
             ('model-load', 'model_load'), ('transcribe', 'transcribe'),
             ('cpu-failed', 'transcribe'), ('paste', 'paste'), ('network', 'network'),
             ('microphone', 'microphone'))

    def check_every_message(self):
        # a logical length: the device pixel ratio scales text and box together, so what fits at
        # 1.0 fits at 1.5 (the screenshots of the task show both)
        themed(self)
        toaster = error_toast.ErrorToaster(
            screen_source=lambda: SCREEN, compositor_probe=lambda: True)
        self.addCleanup(dispose, toaster)
        for code, category in self.CASES:
            for fallback in (None, 'cpu'):
                with self.subTest(code=code, fallback=fallback):
                    toaster.notify(entry(code=code, category=category, fallback=fallback))
                    shown = toaster.shown()
                    self.assertLessEqual(toaster.text_width(shown['message']),
                                         toaster.text_room() + 0.01, shown['message'])
                    # the title is bold and larger; with a count it is the longest it gets
                    self.assertLessEqual(
                        toaster.text_width(shown['title'] + ' ×99', title=True),
                        toaster.text_room() + 0.01, shown['title'])
                    self.assertTrue(shown['message'].endswith(error_log.details_link()))

    def test_every_message_fits_in_zh_tw(self):
        self.check_every_message()

    def test_every_message_fits_in_english(self):
        from i18n_support import back_to_source, use_language
        back_to_source()
        self.addCleanup(use_language, 'zh_TW')
        self.check_every_message()

    def test_a_hint_that_is_too_long_is_cut_before_the_link_with_an_ellipsis(self):
        long_hint = '一二三四五六七八九十' * 5
        message = error_toast.fit_message(long_hint, '［詳細］', 200.0, lambda text: len(text) * 17.0)
        self.assertTrue(message.endswith('… ［詳細］'))
        self.assertLessEqual(len(message) * 17.0, 200.0)

    def test_a_hint_that_fits_is_left_alone(self):
        self.assertEqual(error_toast.fit_message('短', '［詳細］', 400.0, lambda t: len(t) * 17.0),
                         '短 ［詳細］')


if __name__ == '__main__':
    unittest.main()
