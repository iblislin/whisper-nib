# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#345: while a question opens or closes, and while the dimmer of an engine reload fades in, the page behind
it is a picture (ui/widgets/page_picture.py). Counted: the page is not painted for each frame. Compared:
what is shown is what fomantic-qt alone shows, to one step of a colour. At 125 and 150 % the text of
the box is sharper than fomantic-qt's, so only 100 % is compared.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_page_picture
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import numpy  # noqa: E402
from fomantic_qt import dimmer as fomantic_dimmer, modal as fomantic_modal  # noqa: E402
from PySide6.QtCore import QCoreApplication, QEvent, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QScrollArea, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from test_theme import themed  # noqa: E402
from whispernib.ui import motion, tokens  # noqa: E402
from whispernib.ui.widgets.dimmer import Dimmer  # noqa: E402
from whispernib.ui.widgets.modal import ACCEPT, Modal  # noqa: E402
from whispernib.ui.widgets.page_picture import PageBackdrop  # noqa: E402
from work_counter import FrameClock, WorkCounter  # noqa: E402


class PageLabel(QLabel):
    """A part of the page: its paints are counted by this name."""


class Base(unittest.TestCase):
    def setUp(self):
        themed(self)
        clock = FrameClock(APP)
        clock.__enter__()
        self.addCleanup(clock.__exit__)
        self.clock = clock
        patch = mock.patch.object(motion, 'motion_reduced', lambda: False)
        patch.start()
        self.addCleanup(patch.stop)

    def window(self, width=700, height=480):
        window = QWidget()
        window.setAutoFillBackground(True)
        window.resize(width, height)
        window.labels = []
        for n in range(6):
            label = PageLabel(f'Row {n} of the page', window)
            label.setGeometry(20 + 40 * n, 20 + 70 * n, 300, 60)
            label.setAutoFillBackground(n % 2 == 0)
            label.setStyleSheet(f'background: rgba({40 * n}, 90, 160, {0.3 + 0.1 * n});')
            window.labels.append(label)
        hidden = PageLabel('nobody sees this', window)
        hidden.setGeometry(0, 0, 700, 200)
        hidden.hide()
        window.show()
        self.clock.settle()

        def tear_down():
            window.hide()
            window.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.addCleanup(tear_down)
        return window

    def question(self, window, **options):
        modal = Modal('Delete it?', 'It cannot be brought back.', window, **options)
        modal.add_action('Cancel')
        modal.add_action('Delete', ACCEPT, primary=True)
        return modal

    def backdrops(self, window):
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        return window.findChildren(PageBackdrop)

    def picture(self, window):
        image = window.grab().toImage().convertToFormat(QImage.Format.Format_RGB32)
        data = numpy.frombuffer(image.constBits(), numpy.uint8)
        return data.reshape(image.height(), image.width(), 4)[:, :, :3].astype(int).copy()


class Question(Base):
    def test_the_page_is_not_painted_for_each_frame(self):
        window = self.window()
        for options in ({}, {'blocking': False}):
            modal = self.question(window, **options)
            for act, end in ((modal.show_modal, 'shown'), (modal.hide_modal, 'hidden')):
                with self.subTest(end, **options), WorkCounter(APP) as work:
                    act()
                    frames = self.clock.run()
                    self.assertEqual(modal.phase(), end)
                    self.assertGreaterEqual(frames, 19, 'control: 300 ms of 16 ms frames')
                    self.assertGreaterEqual(work.counts['paints', 'Modal'], 19)     # a paint for each frame
                    # the picture, the first or last frame, and once more when the picture goes
                    self.assertLessEqual(work.counts['paints', 'PageLabel'], 4 * len(window.labels))
                self.assertEqual(self.backdrops(window), [])

    def test_every_frame_is_what_fomantic_qt_shows(self):
        one, other = self.window(), self.window()
        for options in ({}, {'blocking': False}):
            ours, model = self.question(one, **options), self.question(other, **options)
            # its picture of the box has a scroll bar that ours has not (test_nothing_jumps_when_it_is_open)
            model.findChild(QScrollArea).setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            for act in ('show_modal', 'hide_modal'):
                getattr(ours, act)()
                getattr(fomantic_modal.Modal, act)(model)
                self.assertEqual(ours.phase(), model.phase())
                self.clock.settle()         # (the picture of the page behind a closing one comes now)
                self.assertEqual(len(self.backdrops(one)), 1)
                self.assertEqual(self.backdrops(other), [], 'control: this one has no picture')
                model._box_picture = None
                apart = 0
                while model.phase() in ('in', 'out'):
                    [ours_now, model_now] = [m.animations()[1].currentTime() for m in (ours, model)]
                    self.assertEqual(ours_now, model_now)
                    now, wanted = self.picture(one), self.picture(other)
                    self.assertLessEqual(abs(now - wanted).max(), 2, f'{act} at {ours_now} ms')
                    apart = max(apart, abs(now - self.picture_of_rest(one, act)).max())
                    self.clock.frame()
                self.assertGreater(apart, 20, 'control: the pictures do change')

    def test_nothing_jumps_when_it_is_open(self):
        """fomantic-qt's picture of the box is older than the height of its text: a scroll bar showed
        all the way and went at the end."""
        window = self.window()
        modal = self.question(window)
        modal.show_modal()
        self.clock.frame(tokens.DURATION_FAST_MS - 4)       # nearly the end of the scale-in
        self.assertEqual(modal.phase(), 'in')
        nearly = self.picture(window)
        self.clock.run()
        self.assertEqual(modal.phase(), 'shown')
        self.assertLessEqual(abs(nearly - self.picture(window)).max(), 40)      # (a bar: 80 and more)

    def picture_of_rest(self, window, act, kept={}):  # noqa: B006
        """The first picture of this window in this act, to compare the later ones with."""
        return kept.setdefault((id(window), act), self.picture(window))

    def test_what_the_answer_changed_is_in_the_picture(self):
        window = self.window()
        modal = self.question(window)
        modal.show_modal()
        self.clock.run()
        modal.finish_with(ACCEPT)
        window.labels[0].hide()             # who asked acts on the answer, in the same turn
        self.clock.settle()
        self.clock.frame(tokens.DURATION_FAST_MS - 4)       # nearly the end of the scale-out
        self.assertEqual(modal.phase(), 'out')
        nearly = self.picture(window)
        self.clock.run()
        self.assertLessEqual(abs(nearly - self.picture(window)).max(), 12)

    def test_the_picture_waits_for_who_called_exec(self):
        window = self.window()
        modal = self.question(window)
        self.REAL_MODALS = True             # tests/modal_guard.py
        seen = []
        modal.phaseChanged.connect(lambda name: seen.append(name))

        def answer():
            if modal.phase() == 'in':
                for animation in modal.animations():
                    animation.setCurrentTime(animation.duration())
            modal.finish_with(ACCEPT)
        QTimer.singleShot(0, answer)
        self.assertEqual(modal.exec(), Modal.Accepted)
        self.assertEqual((seen, self.backdrops(window)), (['in', 'shown', 'out'], []))
        window.labels[0].hide()
        self.clock.settle()
        [backdrop] = self.backdrops(window)
        self.assertTrue(backdrop.isVisible())
        self.clock.run()
        self.assertEqual(self.backdrops(window), [])

    def test_another_size_of_the_window_on_the_way(self):
        window = self.window()
        modal = self.question(window)
        modal.show_modal()
        for _ in range(10):
            self.clock.frame()
        window.resize(820, 560)
        self.clock.settle()
        self.assertFalse(any(backdrop.isVisible() for backdrop in self.backdrops(window)))
        self.assertEqual(modal.geometry(), window.rect())
        self.picture(window)
        self.clock.run()
        self.assertEqual((modal.phase(), self.backdrops(window)), ('shown', []))

    def test_an_answer_while_it_still_opens_and_a_question_that_comes_back(self):
        window = self.window()
        modal = self.question(window)
        modal.show_modal()
        self.clock.frame()
        modal.hide_modal()
        self.assertEqual(modal.phase(), 'out')
        for _ in range(5):
            self.clock.frame()
        self.assertEqual(len(self.backdrops(window)), 1)
        modal.show_modal()
        self.assertEqual(modal.phase(), 'in')
        self.assertEqual(len(self.backdrops(window)), 1)
        self.clock.run()
        self.assertEqual((modal.phase(), self.backdrops(window)), ('shown', []))

    def test_a_question_deleted_on_the_way_leaves_no_picture(self):
        window = self.window()
        for closing in (False, True):
            modal = self.question(window)
            modal.show_modal()
            if closing:
                self.clock.run()
                modal.hide_modal()
            self.clock.frame()
            self.assertEqual(len(self.backdrops(window)), 1)
            modal.deleteLater()
            self.clock.settle()
            self.assertEqual(self.backdrops(window), [], f'closing: {closing}')

    def test_a_question_in_a_window_of_its_own_has_no_page(self):
        modal = self.question(None)
        self.addCleanup(modal.deleteLater)
        modal.show_modal()
        self.assertEqual(self.backdrops(modal.window()), [])
        self.clock.run()
        self.assertEqual(modal.phase(), 'shown')


class ReloadDimmer(Base):
    def test_it_fades_over_a_picture_and_looks_as_fomantic_qts(self):
        one, other = self.window(), self.window()
        ours, model = Dimmer(one, inverted=True), fomantic_dimmer.Dimmer(other, '', True)
        model.setGeometry(other.rect())
        ours.fade_in()
        model.show_dimmer()
        self.assertEqual((len(self.backdrops(one)), len(self.backdrops(other))), (1, 0))
        for _ in range(20):
            self.clock.frame()
            self.assertLessEqual(abs(self.picture(one) - self.picture(other)).max(), 1)
        self.assertEqual((ours.phase(), model.phase()), ('in', 'in'))
        self.clock.run()
        self.assertEqual((ours.phase(), self.backdrops(one)), ('shown', []))
        self.assertLessEqual(abs(self.picture(one) - self.picture(other)).max(), 1)

    def test_the_page_is_not_painted_for_each_frame(self):
        window = self.window()
        dimmer = Dimmer(window, inverted=True)
        with WorkCounter(APP) as work:
            dimmer.fade_in()
            self.assertGreaterEqual(self.clock.run(), 30)
        self.assertGreaterEqual(work.counts['paints', 'Dimmer'], 30, 'control')
        self.assertLessEqual(work.counts['paints', 'PageLabel'], 3 * len(window.labels))

    def test_removed_while_it_fades(self):
        window = self.window()
        dimmer = Dimmer(window, inverted=True)
        before = self.picture(window)
        dimmer.fade_in()
        self.clock.frame()
        dimmer.remove()
        self.clock.settle()
        self.assertEqual(self.backdrops(window), [])
        self.assertEqual(abs(self.picture(window) - before).max(), 0)

    def test_the_input_does_not_go_to_the_picture(self):
        window = self.window()
        field = QLineEdit(window)
        field.setGeometry(10, 400, 100, 30)
        field.show()
        modal = self.question(window)
        modal.show_modal()
        [backdrop] = self.backdrops(window)
        self.assertEqual(backdrop.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertIs(window.childAt(5, 5), modal)
        self.clock.run()


if __name__ == '__main__':
    unittest.main()
