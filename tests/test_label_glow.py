# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#482: the row whose label was just given lights up once on 「修正」 and in the correction window, with
Fomantic's `glow`, as the row of a word that was added on 「詞庫」 does.

The light is stepped by hand, so nothing here depends on the speed of the machine. All texts are made up.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_label_glow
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

from test_correction_history import APP, cpn, wav_name  # noqa: E402
from test_label_saving import Saving  # noqa: E402

from PySide6.QtCore import QEvent, QObject  # noqa: E402
from PySide6.QtGui import QColor  # noqa: E402

from label_writes import workers_done  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whispernib.ui import motion  # noqa: E402
from whispernib.ui.widgets.live_animation import animations_of  # noqa: E402

PEAK = 0.3          # where `glow` is brightest


class Glow(Saving):
    def setUp(self):
        super().setUp()
        patch = mock.patch.object(motion, 'motion_reduced', return_value=False)
        self.reduced = patch.start()
        self.addCleanup(patch.stop)
        self.write_index(10)
        self.view = self.panel(10)

    def lit(self, view=None):
        """The entries whose rows are lit, by the row that the delegate paints."""
        view = view or self.view
        return [int(view._entries_wav(row)[13:15]) for row in range(view.list.count())
                if view._entries_wav(row) is not None
                and view.row_glow.animation(view.list.model().index(row, 0)) is not None]

    def run_of(self, i, view=None):
        view = view or self.view
        return view.row_glow.animation(view.list.model().index(self.row(i, view), 0))

    def row(self, i, view=None):
        view = view or self.view
        return next(row for row in range(view.list.count()) if view._entries_wav(row) == wav_name(i))

    def ground(self, i):
        """The colour of the row's ground, beside its text."""
        rect = self.view.list.visualItemRect(self.view.list.item(self.row(i)))
        picture = self.view.list.viewport().grab().toImage()
        return QColor(picture.pixel(rect.right() - 4, rect.center().y())).name()


class ALabelLightsItsRow(Glow):
    def test_the_row_and_no_other_when_the_label_is_shown(self):
        self.assertEqual(self.lit(), [], 'the control')
        self.hold_the_disk()
        self.say(self.view, 4, '改了')
        self.assertEqual(self.lit(), [], 'not before it is written')
        self.gate.set()
        workers_done()
        self.assertEqual(self.view.list.item(self.row(4)).data(cpn.Qt.UserRole), 'edit')
        self.assertEqual(self.lit(), [4])

    def test_enter_and_the_label_button_and_the_same_label_again(self):
        for n, press in enumerate((lambda: self.view.submit(verified=True), self.view.submit, self.view.label_only,
                                   self.view.label_only)):
            with self.subTest(n):
                self.choose(self.view, 3)
                self.view._last_submit = 0
                press()
                workers_done()
                # Enter alone is weak evidence: the row still shows the stronger label it has
                self.assertEqual(self.lit(), [] if n == 1 else [3])
                self.view.row_glow.clear()

    def test_the_two_marks_when_they_are_given_and_not_when_taken_back(self):
        for entry in ('no_speech', 'exclude'):
            for given in (True, False):
                with self.subTest(entry, given=given):
                    self.view._menu_key = wav_name(5)
                    getattr(self.view, f'_menu_{entry}')()
                    workers_done()
                    self.assertEqual(self.lit(), [5] if given else [])
                    self.view.row_glow.clear()

    def test_one_that_could_not_be_written_is_not_lit(self):
        self.save_that_fails(self.view, 4, '改了')
        self.assertEqual(self.lit(), [])

    def test_a_refresh_and_a_filter_light_nothing(self):
        self.say(self.view, 4, '改了')
        workers_done()
        self.view.row_glow.clear()
        self.view.state.reload()
        self.view.state.refresh()
        self.view.set_unlabelled_only(True)
        self.view.set_unlabelled_only(False)
        self.assertEqual(self.lit(), [])

    def test_not_with_less_motion(self):
        self.reduced.return_value = True
        self.say(self.view, 4, '改了')
        workers_done()
        self.assertEqual(self.lit(), [])

    def test_both_views_of_the_list_and_none_that_is_hidden(self):
        both = cpn.CorrectionPanel(state=self.view.state)
        self.addCleanup(both.deleteLater)
        self.addCleanup(both.hide)
        self.say(self.view, 4, '改了')
        workers_done()
        self.assertEqual(self.lit(both), [], 'hidden')
        both.show()
        both.show_history()
        APP.processEvents()
        self.say(self.view, 5, '改了')
        workers_done()
        self.assertEqual((self.lit(both), self.lit()), ([5], [4, 5][::-1]))
        both.hide()
        self.assertEqual(self.lit(both), [])

    def test_a_whole_continuous_recording_lights_the_row_that_was_pressed(self):
        self.write_sessions([[2, 3, 4]])
        self.view.state.reload()
        self.choose(self.view, 3)
        self.view.submit()
        workers_done()
        self.assertEqual({self.view.state.statuses.get(wav_name(i)) for i in (2, 3, 4)}, {'weak'}, 'the control')
        self.assertEqual(self.lit(), [3])


class TheLightStaysWithItsRow(Glow):
    def test_a_row_that_moves_takes_it_along(self):
        self.say(self.view, 4, '改了')
        workers_done()
        self.write_index(12)
        self.view.state.reload()
        self.assertEqual(self.lit(), [4])

    def test_a_row_that_goes_leaves_none_behind(self):
        self.say(self.view, 4, '改了')
        workers_done()
        run = self.run_of(4)
        self.view.set_unlabelled_only(True)
        self.assertNotIn(4, self.keys(self.view), 'the control: the filter took it away')
        self.assertEqual(self.lit(), [])
        run.setCurrentTime(100)         # its next frame
        self.assertEqual(self.view.row_glow.count(), 0)

    def test_with_the_filter_on_the_row_goes_and_its_neighbours_stay_dark(self):
        self.view.set_unlabelled_only(True)
        self.say(self.view, 4, '改了')
        workers_done()
        self.assertNotIn(4, self.keys(self.view))
        self.assertEqual((self.lit(), self.view.row_glow.count()), ([], 0))

    def test_it_ends_and_leaves_nothing(self):
        for i in (4, 5, 6):
            self.say(self.view, i, '改了')
        workers_done()
        self.assertEqual(self.view.row_glow.count(), 3)
        for i in (4, 5, 6):
            run = self.run_of(i)
            run.setCurrentTime(run.duration())
        assert_within(self, lambda: self.view.row_glow.count() == 0, 'the end of the lights')
        self.assertEqual(len(animations_of(self.view.list)), 3)
        for i in (3, 2, 1):
            self.say(self.view, i, '改了')
        workers_done()
        self.assertEqual(self.lit(), [3, 2, 1])
        self.assertEqual(len(animations_of(self.view.list)), 3, 'the same ones again')


class ThePicture(Glow):
    def test_the_ground_lights_up_and_comes_back_also_under_the_selection(self):
        self.choose(self.view, 4)
        before = {i: self.ground(i) for i in (4, 5)}
        self.assertNotEqual(before[4], before[5], 'the control: 4 is selected')
        self.view.label_only()
        workers_done()
        run = self.run_of(4)
        run.pause()
        for at, ground in ((0, before[4]), (PEAK, '#fff6cd'), (0.9999, before[4])):
            run.setCurrentTime(round(at * run.duration()))
            with self.subTest(at):
                got, want = QColor(self.ground(4)), QColor(ground)
                self.assertLessEqual(max(abs(got.red() - want.red()), abs(got.green() - want.green()),
                                         abs(got.blue() - want.blue())), 1, (got.name(), ground))
                self.assertEqual(self.ground(5), before[5])

    def ink(self):
        """How much of the ground each pixel of row 4 hides, 0 to 1. In red only: the light is yellow and leaves
        that nearly as it was, so the soft edges of the letters, which mix with the ground, stay comparable
        whatever the font is. (Until 2026-12-28 the pixels darker than a limit were counted: an edge that was
        near the limit crossed it with the ground, 2 of 228 with one font and 21 with GitHub's.)"""
        rect = self.view.list.visualItemRect(self.view.list.item(self.row(4)))
        picture = self.view.list.viewport().grab(rect).toImage()
        ground = QColor(picture.pixel(picture.width() - 5, picture.height() // 2)).red()
        self.assertGreater(ground, 200, 'control')
        return [1 - QColor(picture.pixel(x, y)).red() / ground
                for y in range(picture.height()) for x in range(picture.width())]

    def in_the_light(self):
        """(the ink of row 4 before the light, the same at its peak)"""
        self.say(self.view, 4, '改了')
        workers_done()
        run = self.run_of(4)
        run.pause()
        run.setCurrentTime(0)
        before = self.ink()
        self.assertGreater(sum(ink > 0.5 for ink in before), 20, 'the control: there is text')
        run.setCurrentTime(round(PEAK * run.duration()))
        return before, self.ink()

    SOFT = 0.1

    def test_the_text_and_the_mark_look_the_same_in_the_light(self):
        """Only the ground changes."""
        before, lit = self.in_the_light()
        self.assertLess(max(abs(a - b) for a, b in zip(before, lit)), self.SOFT)

    def test_a_text_that_is_painted_wrongly_is_seen(self):
        """The control: a pixel beside its place, paler, and not at all."""
        real = cpn._RowDelegate._paint_lit
        for name, wrong in (
                ('moved', lambda painter: painter.translate(1, 0)),
                ('paler', lambda painter: painter.setOpacity(0.7)),
                ('gone', lambda painter: painter.setOpacity(0))):
            def paint(delegate, painter, option, index, light, wrong=wrong):
                if self.at_the_peak:
                    painter.fillRect(option.rect, QColor('#fff6cd'))
                    painter.save()
                    wrong(painter)
                    super(cpn._RowDelegate, delegate).paint(painter, option, index)
                    painter.restore()
                else:
                    real(delegate, painter, option, index, light)
            with self.subTest(name), mock.patch.object(cpn._RowDelegate, '_paint_lit', paint):
                self.view.row_glow.clear()
                self.at_the_peak = False
                self.say(self.view, 4, f'改了 {name}')
                workers_done()
                run = self.run_of(4)
                run.pause()
                run.setCurrentTime(round(PEAK * run.duration()))
                before = self.ink()
                self.at_the_peak = True
                self.assertGreater(max(abs(a - b) for a, b in zip(before, self.ink())), self.SOFT * 2)

    def test_a_frame_paints_its_row_only(self):
        painted = []

        class Watch(QObject):
            def eventFilter(self, _watched, event):
                if event.type() == QEvent.Type.Paint:
                    painted.append(event.rect())
                return False
        self.say(self.view, 4, '改了')
        workers_done()
        run = self.run_of(4)
        run.pause()
        APP.processEvents()
        watch = Watch()
        self.view.list.viewport().installEventFilter(watch)
        self.addCleanup(self.view.list.viewport().removeEventFilter, watch)
        run.setCurrentTime(round(PEAK * run.duration()))
        APP.processEvents()
        rect = self.view.list.visualItemRect(self.view.list.item(self.row(4)))
        self.assertEqual({(r.top(), r.height()) for r in painted}, {(rect.top(), rect.height())})


if __name__ == '__main__':
    unittest.main()
