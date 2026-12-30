# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#506: the card of the view that places the status label (ui/label_editor.py): the size, the opacity and
the width of the preview as three sliders.

- each slider has the name, range, step and unit of its setting, and a name with its value for a screen
  reader; the samples follow it, and a step does no more than it has to;
- the card stays while a slider is held; 「恢復預設」, 「完成」 and 「取消」 hold for all values;
- Tab goes through the sliders and buttons as they stand; an arrow moves the label only from a sample;
- the card covers no sample: every place, style, size and width on three screens, at three scales. Where a
  small screen has no room, it covers what cannot be helped, lies on top and keeps all its controls.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_label_card
"""
import json
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import itertools
import subprocess
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import use_language, zh_tw_module  # noqa: E402
zh_tw_module(globals())

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QSize, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

APP = QApplication.instance() or QApplication([])

from test_label_editor import Case as EditorCase, FakeScreen, flush  # noqa: E402
from test_theme import themed  # noqa: E402
from whispernib import config_models  # noqa: E402
from whispernib.ui.label_editor import CLEAR, OVER, Card, Start  # noqa: E402
from whispernib.ui.label_place import DEFAULT_PLACE, Place  # noqa: E402
from whispernib.ui.label_sample import SampleBox, SampleLabel  # noqa: E402
from whispernib.ui.label_style import STYLES  # noqa: E402
from whispernib.ui.rec_indicator import RecIndicator  # noqa: E402

PATHS = ('misc.status_size', 'misc.status_opacity', 'misc.transcript_box_width')
NINE = [Place(x, y) for y in (0., .5, 1.) for x in (0., .5, 1.)]
SMALL, OTHERS = (853, 480), ((1280, 720), (1920, 1080))


def schema(path):
    section, name = path.split('.')
    return config_models.ui_schema()[section][name]


class Case(EditorCase):
    def open(self, place=(.31, .2), percent=60, style='bar', screen=None, size=100, opacity=80):
        self.editor.open(Start(Place(*place), percent, STYLES[style], opacity, screen or self.screen, size))
        self.label, self.box, self.bar = self.editor.windows()

    def values(self):
        return self.editor.size(), self.editor.opacity(), self.editor.percent()

    def shown(self):
        return tuple(slider.value() for slider in self.bar.sliders())

    def hold(self, slider, kind=QEvent.MouseButtonPress):
        buttons = Qt.NoButton if kind == QEvent.MouseButtonRelease else Qt.LeftButton
        APP.sendEvent(slider.slider, QMouseEvent(kind, QPointF(90, 10), QPointF(90, 10), Qt.LeftButton,
                                                 buttons, Qt.NoModifier))


class TheSliders(Case):
    def test_each_is_the_one_of_its_setting(self):
        self.addCleanup(use_language, 'zh_TW')
        for language, names in (('zh_TW', ['大小', '不透明度', '預覽框寬度']),
                                ('en', ['Size', 'Opacity', 'Preview box width'])):
            use_language(language)
            self.open(size=130, opacity=35, percent=44)
            self.assertEqual(self.shown(), (130, 35, 44))
            labels = [label.text() for label in self.bar.findChildren(QLabel)]
            for path, slider, name in zip(PATHS, self.bar.sliders(), names):
                setting = schema(path)
                self.assertEqual((slider.minimum(), slider.maximum(), slider.slider.step, slider.suffix),
                                 (setting['min'], setting['max'], setting['step'], setting['suffix']))
                self.assertIn(name, labels)
                self.assertEqual(slider.slider.accessibleName(), f'{name} {slider.value()}%')
            self.editor.end(False)

    def test_another_range_in_the_settings_is_another_range_here(self):
        changed = config_models.ui_schema()
        changed['misc']['status_opacity'].update(min=10, max=90, step=5, value=55)
        with mock.patch.object(config_models, 'ui_schema', lambda: changed):
            self.open()
            slider = self.bar.opacity_slider
            self.assertEqual((slider.minimum(), slider.maximum(), slider.slider.step), (10, 90, 5))
            self.bar.reset.click()
            self.assertEqual(self.editor.opacity(), 55)

    def test_a_step_says_its_value_to_a_screen_reader(self):
        self.open()
        self.bar.opacity_slider.setValue(41)
        self.assertEqual(self.bar.opacity_slider.slider.accessibleName(), '不透明度 41%')
        self.key(Qt.Key_Left, Qt.ControlModifier)               # the width, by the keys of the label
        self.assertEqual(self.bar.width_slider.slider.accessibleName(), '預覽框寬度 59%')

    def test_the_samples_follow_each(self):
        self.open()
        scale = self.label.scale()
        self.bar.size_slider.setValue(150)
        self.assertAlmostEqual(self.label.scale(), 1.5 * scale)
        ink = self.label._label_fill().alphaF()
        self.bar.opacity_slider.setValue(20)
        self.assertLess(self.label._label_fill().alphaF(), ink)
        self.assertAlmostEqual(self.box._opacity_source(), .2)
        self.bar.width_slider.setValue(30)
        self.assertEqual(self.box._width_percent, 30)
        self.assertEqual(self.values(), (150, 20, 30))

    def test_the_slider_shows_the_width_that_came_another_way(self):
        self.open((.5, .2), 40)
        self.key(Qt.Key_Right, Qt.ControlModifier)
        self.assertEqual((self.bar.width_slider.value(), self.bar.width_slider.text()), (41, '41%'))
        edge, y = self.box.asked().right(), self.box.asked().center().y()
        self.mouse(QEvent.MouseButtonPress, QPoint(edge - 1, y), widget=self.box)
        self.mouse(QEvent.MouseMove, QPoint(edge + 200, y), widget=self.box)
        self.assertGreater(self.editor.percent(), 55)
        self.assertEqual(self.bar.width_slider.value(), self.editor.percent())

    def test_a_step_changes_only_what_must_change(self):
        for style in ('bar', 'ring'):
            self.open(style=style)
            widgets = [w for window in self.editor.windows() for w in (window, *window.findChildren(object))]
            real = config_models.ui_schema
            with mock.patch.object(config_models, 'ui_schema', side_effect=real) as read, \
                    mock.patch.object(RecIndicator, '_place', autospec=True,
                                      side_effect=RecIndicator._place) as placed, \
                    mock.patch.object(SampleBox, 'place', autospec=True,
                                      side_effect=SampleBox.place) as laid, \
                    mock.patch.object(SampleLabel, '_present', autospec=True,
                                      side_effect=SampleLabel._present) as presented:
                counts = []
                for slider, values in zip(self.bar.sliders(), ((101, 102), (79, 78), (59, 58))):
                    for value in values:
                        slider.setValue(value)
                        slider.setValue(value)              # the value it has: nothing
                    counts.append((placed.call_count, laid.call_count))
                    placed.reset_mock()
                    laid.reset_mock()
            self.assertEqual(counts, [(2, 2), (0, 0), (0, 2)], style)
            self.assertEqual((read.call_count, presented.call_count), (0, 0))
            now = [w for window in self.editor.windows() for w in (window, *window.findChildren(object))]
            self.assertEqual(len(now), len(widgets))
            self.editor.end(False)

    def test_the_card_stays_while_a_slider_is_held(self):
        themed(self)
        self.screen.full = QRect(0, 0, *SMALL)
        for index, values in enumerate((range(70, 201, 10), range(1, 101, 9), range(20, 101, 8))):
            self.open((0., .5), 20, size=70)
            slider = self.bar.sliders()[index]
            first = self.bar.geometry()
            self.hold(slider)
            for value in values:
                slider.setValue(value)
                self.assertEqual(self.bar.geometry(), first, (index, value))
            self.hold(slider, QEvent.MouseButtonRelease)
            self.assertFalse(self.bar.holding)
            self.assertEqual(self.editor._standing(self.bar.asked(), self.bar.brief), self.editor._best()[0])
            self.editor.end(False)


class TheButtons(Case):
    def change_all(self):
        for slider, value in zip(self.bar.sliders(), (130, 35, 44)):
            slider.setValue(value)

    def test_done_says_all_values_and_cancel_none(self):
        kept = []
        self.editor.done.connect(lambda place, percent, size, opacity: kept.append(
            (place, percent, size, opacity)))
        for end in (lambda: self.bar.cancel.click(), lambda: self.key(Qt.Key_Escape)):
            self.open()
            self.change_all()
            end()
        self.assertEqual(kept, [])
        self.open()
        self.change_all()
        self.bar.done.click()
        self.assertEqual(kept, [((.31, .2), 44, 130, 35)])

    def test_restore_default_puts_every_value_back(self):
        self.open((.9, .9), 30, size=170, opacity=15)
        self.bar.reset.click()
        defaults = tuple(schema(path)['value'] for path in PATHS)
        self.assertEqual(defaults, (100, 80, 100))
        self.assertEqual((self.values(), self.shown()), (defaults, defaults))
        self.assertEqual(self.editor.place(), DEFAULT_PLACE)
        self.assertAlmostEqual(self.label.background_opacity(), .8)
        self.assertTrue(self.editor.is_open())


class TheKeyboard(Case):
    def test_tab_goes_through_them_as_they_stand(self):
        self.open()
        order = [slider.slider for slider in self.bar.sliders()] + [self.bar.reset, self.bar.cancel,
                                                                   self.bar.done]
        tops = [w.mapTo(self.bar, QPoint(0, 0)).toTuple()[::-1] for w in order]
        self.assertEqual(tops, sorted(tops))                # the control: that is how they stand
        self.key(Qt.Key_Tab)
        seen = [self.bar.focusWidget()]
        for _ in order[1:]:
            QTest.keyClick(self.bar.focusWidget(), Qt.Key_Tab)
            seen.append(self.bar.focusWidget())
        self.assertEqual([order.index(w) for w in seen], list(range(6)))
        for before in order[-2::-1]:
            QTest.keyClick(self.bar.focusWidget(), Qt.Key_Backtab, Qt.ShiftModifier)
            self.assertIs(self.bar.focusWidget(), before)

    def test_an_arrow_changes_the_slider_that_has_it_and_nothing_else(self):
        self.open()
        place = self.editor.place()
        for index, wanted in enumerate(((101, 80, 60), (101, 81, 60), (101, 81, 61))):
            slider = self.bar.sliders()[index].slider
            slider.setFocus(Qt.TabFocusReason)
            self.key(Qt.Key_Right, widget=slider)
            self.key(Qt.Key_Up, widget=slider)
            self.key(Qt.Key_Down, widget=slider)
            self.assertEqual((self.values(), self.editor.place()), (wanted, place))
        self.key(Qt.Key_Return, widget=slider)
        self.assertEqual(self.heard, [('done', place, 61), 'ended'])


class ItCoversNothing(Case):
    """`tests/fixtures/label_card_probe.py` does the same at 150 and 200 %."""

    def combinations(self, language):
        # English changes only the card's size: one style of each kind is enough
        styles = ('bar', 'ring', 'round', 'wavy') if language == 'zh_TW' else ('bar', 'ring')
        return itertools.product(styles, NINE, (70, 100, 200), (20, 100))

    def stand(self, style, place, size, percent):
        """How the card stands; always: on the screen, whole, on top of what it covers."""
        with mock.patch.object(Card, 'raise_', autospec=True) as raised:
            self.open(place, percent, style, size=size)
        rect, where = self.bar.asked(), (self.screen.full.size().toTuple(), style, place, size, percent)
        self.assertTrue(self.screen.availableGeometry().contains(rect), where)
        self.assertEqual(self.bar.geometry(), rect, where)
        for control in (*self.bar.sliders(), self.bar.reset, self.bar.cancel, self.bar.done):
            inside = QRect(control.mapTo(self.bar, QPoint(0, 0)), control.size()) & self.bar.rect()
            self.assertTrue(control.isVisible() and inside.height() >= 26, where)
        covered = any(rect.intersects(w.geometry()) for w in (self.label, self.box))
        standing = self.editor._standing(rect, self.bar.brief)
        self.assertEqual(standing[0] == OVER, covered, where)
        self.assertEqual(bool(raised.call_count), covered, where)
        self.assertEqual(self.bar.sentence.isVisible(), not self.bar.brief)
        return standing

    def test_every_place_style_size_and_width(self):
        themed(self)
        self.addCleanup(use_language, 'zh_TW')
        for language in ('zh_TW', 'en'):
            use_language(language)
            for screen in OTHERS:
                self.screen.full = QRect(QPoint(0, 0), QSize(*screen))
                for one in self.combinations(language):
                    self.assertEqual(self.stand(*one)[0], CLEAR, (language, screen, one))
                    self.editor.end(False)
                    flush()

    def test_a_small_screen(self):
        themed(self)
        self.addCleanup(use_language, 'zh_TW')
        self.screen.full = QRect(QPoint(0, 0), QSize(*SMALL))
        for language in ('zh_TW', 'en'):
            use_language(language)
            for style, place, size, percent in self.combinations(language):
                where = language, style, place, size, percent
                how, covered = self.stand(style, place, size, percent)
                if how == OVER:
                    # no room: only a label at 200 %, or with the wider English card a round one
                    # exactly in the middle
                    self.assertTrue(size == 200 or (language == 'en' and style != 'bar' and size == 100
                                                    and place == (.5, .5)), where)
                    samples = sum(w.width() * w.height() for w in (self.label, self.box))
                    self.assertLess(covered / samples, .15, where)
                    self.assert_nowhere_better(covered, where)
                self.editor.end(False)
                flush()

    def assert_nowhere_better(self, covered, where):
        """No place on a net over the whole screen covers less than the one that was chosen."""
        area = self.screen.availableGeometry()
        size = self.bar.size()
        for x in range(area.left(), area.right() + 2 - size.width(), 9):
            for y in range(area.top(), area.bottom() + 2 - size.height(), 9):
                self.assertGreaterEqual(self.editor._covered(QRect(QPoint(x, y), size)), covered, where)

    def test_the_least_a_screen_can_have(self):
        themed(self)
        self.screen.full = QRect(0, 0, 400, 180)            # lower than the card: it opens all the same
        self.open()
        self.assertTrue(self.bar.isVisible())
        self.assertGreater(self.bar.height(), self.screen.availableGeometry().height())     # the control
        self.assertEqual(self.bar.asked().top(), 0)
        self.assertGreaterEqual(self.bar.asked().left(), 0)

    def test_its_sentence_comes_back(self):
        themed(self)
        self.screen.full = QRect(0, 0, *SMALL)
        self.open((0., .5), 100, size=200)
        self.assertTrue(self.bar.brief)
        self.bar.size_slider.setValue(70)
        self.editor._move_to(Place(0., 0.))
        self.assertFalse(self.bar.brief)
        self.assertTrue(self.bar.sentence.isVisible())

    def test_dragged_over_a_small_screen(self):
        themed(self)
        self.screen.full = QRect(0, 0, *SMALL)
        self.open((0., 0.), 60)
        over = []
        for step in range(5 * 21):
            place = Place(step % 5 / 4, step // 5 / 20)
            self.editor._move_to(place)
            how, covered = self.editor._standing(self.bar.asked(), self.bar.brief)
            self.assertTrue(self.screen.availableGeometry().contains(self.bar.geometry()))
            if how == OVER:         # between the top and the middle neither side is high enough
                over.append(place)
                samples = sum(w.width() * w.height() for w in (self.label, self.box))
                self.assertLess(covered / samples, .1, place)
        self.assertLess(len(over), 105 / 4, over)

    def test_at_other_scales(self):
        for scale in ('1.5', '2'):
            env = dict(os.environ, QT_SCALE_FACTOR=scale, QT_QPA_PLATFORM='offscreen')
            done = subprocess.run([sys.executable, os.path.join(REPO, 'tests', 'fixtures',
                                                                'label_card_probe.py')],
                                  env=env, capture_output=True, text=True, timeout=240)
            self.assertEqual(done.returncode, 0, done.stderr[-2000:])
            said = json.loads(done.stdout.splitlines()[-1])
            self.assertEqual(said['ratio'], float(scale))       # the control: it did run at that scale
            self.assertEqual((said['tried'], said['large_screens_over']), (3 * 216, []), scale)
            self.assertEqual(said['small_screen_over'], [], scale)


class MoreScreens(Case):
    def test_the_card_goes_along_and_comes_back(self):
        themed(self)
        second = FakeScreen(853, 480, x=3000)
        self.app.screens.append(second)
        self.open((.5, .5), 60, size=130)
        self.bar.opacity_slider.setValue(30)
        self.press()
        self.mouse(QEvent.MouseMove, QPoint(3400, 200))
        self.assertTrue(second.availableGeometry().contains(self.bar.geometry()))
        self.assertEqual((self.values(), self.shown()), ((130, 30, 60), (130, 30, 60)))
        self.assertAlmostEqual(self.label.background_opacity(), .3)
        self.app.remove(second)
        self.assertTrue(self.screen.availableGeometry().contains(self.bar.geometry()))
        self.assertEqual((self.values(), self.shown()), ((130, 30, 60), (130, 30, 60)))

    def test_a_screen_that_goes_away_while_a_slider_is_held(self):
        second = FakeScreen(853, 480, x=3000)
        self.app.screens.append(second)
        self.open(screen=second)
        self.hold(self.bar.size_slider)
        self.app.remove(second)
        self.assertTrue(self.screen.availableGeometry().contains(self.bar.geometry()))
        self.bar.size_slider.setValue(120)
        self.hold(self.bar.size_slider, QEvent.MouseButtonRelease)
        self.assertEqual(self.label._screen, self.screen)


class LessMotion(Case):
    def test_the_values_are_there_at_once_and_nothing_runs(self):
        with mock.patch('whispernib.ui.motion.motion_reduced', lambda *_: True):
            self.open()
            self.bar.opacity_slider.setValue(25)
            self.bar.size_slider.setValue(150)
            self.bar.width_slider.setValue(30)
            self.assertAlmostEqual(self.label.background_opacity(), .25)
            self.assertEqual(self.label._opacity_seen, 25)
            self.assertFalse(self.label._level_timer.isActive())
            self.assertEqual(self.bar.geometry(), self.bar.asked())


if __name__ == '__main__':
    unittest.main()
