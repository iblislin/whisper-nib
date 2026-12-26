# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#346: a deleted entry of the correction list goes visibly. The list has its final state at once; what
moves is a picture over it (ui/widgets/leaving_rows.py), and any input ends it.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_leaving_rows
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import subprocess
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from test_correction_deletion import COUNT, Scrolled  # noqa: E402
from test_correction_history import APP, cpn, wav_name  # noqa: E402

from PySide6.QtCore import QEvent, QPoint, QPointF, QTimer, Qt  # noqa: E402
from PySide6.QtGui import QContextMenuEvent, QCursor, QMouseEvent, QWheelEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QListWidget  # noqa: E402
from shiboken6 import isValid  # noqa: E402

from label_writes import workers_done  # noqa: E402
from subpixel_text import coloured_pixels, environment  # noqa: E402
from wait_support import assert_within  # noqa: E402
from work_counter import FrameClock, WorkCounter  # noqa: E402
from whispernib.ui import motion, tokens  # noqa: E402
from whispernib.ui.widgets.modal import Modal  # noqa: E402

CORNER = 5      # the list's round corners, which the pictures do not have
TEXT_EDGES = 'WW_TEST_TEXT_EDGES'       # set for a child process: 'coloured' or 'grey'


class Leaving(Scrolled):
    """The animations stand still: a test moves them with `self.clock`."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(motion, 'motion_reduced', lambda: False)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.clock = FrameClock(APP)
        self.clock.__enter__()
        self.addCleanup(self.clock.__exit__, None, None, None)

    def stand(self, panel, i, top):
        panel.list.setFocus()       # a selected row looks different without it, ...
        QCursor.setPos(0, 0)        # ... and one under the pointer too
        panel.move(100, 100)
        APP.processEvents()
        return super().stand(panel, i, top)

    def gone(self, panel, i, top):
        """Delete entry `i` with list row `top` first; its row is on its way out."""
        self.stand(panel, i, top)
        APP.processEvents()
        self.delete(panel)
        self.assertTrue(panel.leaving_rows.is_running())
        return panel.leaving_rows

    @staticmethod
    def spot(panel, row):
        """The middle of the `row`th row in view."""
        return QPoint(50, int((row + 0.5) * panel.row_px()))

    @classmethod
    def mouse(cls, panel, row, kind, button=Qt.LeftButton):
        view, spot = panel.list.viewport(), cls.spot(panel, row)
        held = Qt.NoButton if kind == QEvent.MouseButtonRelease else button
        QApplication.sendEvent(view, QMouseEvent(
            kind, QPointF(spot), QPointF(view.mapToGlobal(spot)),
            Qt.NoButton if kind == QEvent.MouseMove else button, held, Qt.NoModifier))

    @classmethod
    def click(cls, panel, row, kind=QEvent.MouseButtonPress):
        cls.mouse(panel, row, kind)
        cls.mouse(panel, row, QEvent.MouseButtonRelease)

    @classmethod
    def menu(cls, panel, row):
        view, spot = panel.list.viewport(), cls.spot(panel, row)
        QApplication.sendEvent(view, QContextMenuEvent(
            QContextMenuEvent.Mouse, spot, view.mapToGlobal(spot)))

    def keys(self, panel):
        return [self.number(panel, row) for row in range(panel.list.count())
                if panel._entries_wav(row) is not None]

    @staticmethod
    def picture(panel):
        APP.processEvents()
        return panel.list.viewport().grab().toImage()

    def assert_same(self, one, other, rows=None):
        """The two pictures are equal in the pixel rows `rows`, but for the corners."""
        self.assertEqual(one.size(), other.size())
        wide, high = one.width(), one.height()
        edge = (*range(CORNER), *range(high - CORNER, high))
        different = [(x, y) for y in (rows if rows is not None else range(high))
                     for x in range(CORNER, wide - CORNER) if y not in edge or 40 < x < wide - 40
                     if one.pixel(x, y) != other.pixel(x, y)]
        self.assertEqual(different[:5], [])


class TheListIsReadyAtOnce(Leaving):
    def test_the_data_and_the_selection_do_not_wait(self):
        panel = self.shown()
        cover = self.gone(panel, 100, 95)
        self.assertEqual(self.clock.now_ms, 0)      # not one frame so far
        self.assertEqual(self.keys(panel), [i for i in range(COUNT - 1, -1, -1) if i != 100])
        self.assertEqual((self.number(panel), self.top(panel)), (101, 95))
        self.assertEqual(panel.edit.toPlainText(), '句子101')
        with open(os.path.join(self.tmp, 'index.tsv'), encoding='utf-8') as index:
            self.assertNotIn(wav_name(100), index.read())
        self.clock.run()
        self.assertFalse(cover.is_running())
        self.assertTrue(cover.isHidden())
        self.assertEqual((self.number(panel), self.top(panel)), (101, 95))

    def test_it_takes_about_200_ms(self):
        panel = self.shown()
        cover = self.gone(panel, 100, 95)
        self.clock.run()
        self.assertEqual(tokens.ROW_LEAVE_MS, 200)
        self.assertTrue(200 <= self.clock.now_ms <= 200 + 2 * self.clock.FRAME_MS, self.clock.now_ms)
        self.assertFalse(cover.is_running())

    def test_a_window_closed_meanwhile_loses_nothing(self):
        panel = self.shown()
        cover = self.gone(panel, 100, 95)
        panel.close()
        self.assertFalse(cover.is_running())
        self.assertNotIn(100, self.keys(panel))

    def test_the_window_is_deleted_meanwhile(self):
        self.write_index(COUNT)
        self.configure(COUNT)
        panel = cpn.CorrectionPanel(candidates=False)       # (Scrolled.shown would clean it up again)
        panel.ask_delete = lambda: True
        panel.state.reload()
        panel.resize(600, 700)
        panel.show()
        self.gone(panel, 100, 95)
        self.clock.frame()
        panel.deleteLater()
        QApplication.sendPostedEvents(panel, QEvent.DeferredDelete)
        self.assertFalse(isValid(panel))
        self.clock.settle()         # no slot and no filter of a dead widget runs
        self.clock.frame()


class WhatIsSeen(Leaving):
    def test_it_begins_with_the_old_picture_and_ends_with_the_new(self):
        panel = self.shown()
        self.stand(panel, 100, 95)
        px = panel.row_px()
        before = self.picture(panel)
        cover = self.gone(panel, 100, 95)
        shown = self.picture(panel)
        row = 99 - 95
        # (the row above has the selection already, #392)
        self.assert_same(shown, before, [*range(0, (row - 1) * px), *range(row * px, 10 * px)])
        cover.animation.setCurrentTime(tokens.ROW_LEAVE_MS - 1)
        last = self.picture(panel)
        self.assertTrue(cover.is_running())
        cover.finish()
        self.assert_same(last, self.picture(panel))
        self.assertNotEqual(before, last)

    def test_the_row_slides_and_fades_then_the_gap_closes(self):
        panel = self.shown()
        px = panel.row_px()
        before = (self.stand(panel, 100, 95), self.picture(panel))[1]
        cover = self.gone(panel, 100, 95)
        cover.animation.setCurrentTime(60)
        moving = self.picture(panel)
        at, middle = 4 * px, 4 * px + px // 2
        self.assertEqual(moving.pixelColor(10, middle).name(), '#ffffff')       # left behind
        blue, faint = before.pixelColor(500, middle), moving.pixelColor(500, middle)
        self.assertLess(blue.red(), faint.red())
        self.assertLess(faint.red(), 255)
        self.assert_same(moving, before, [*range(0, at - px), *range(at + px, 10 * px)])
        cover.animation.setCurrentTime(140)
        closing = self.picture(panel)
        self.assert_same(closing, before, range(0, at - px))
        below = before.copy(CORNER, at + px, 300, px)
        come_up = [by for by in range(px + 1) if closing.copy(CORNER, at + px - by, 300, px) == below]
        self.assertEqual(len(come_up), 1, 'the row below is somewhere')
        self.assertTrue(0 < come_up[0] < px, come_up)

    def test_who_deletes_upwards_sees_each_row_go(self):
        # #392: at the upper edge the list moves to show the next one; the rows above come down then
        panel = self.shown()
        self.stand(panel, 100, 95)
        for i in range(100, 90 + 20):
            self.assertEqual(self.number(panel), i)
            self.delete(panel)
            self.assertTrue(panel.leaving_rows.is_running(), i)
            cover = panel.leaving_rows
            cover.animation.setCurrentTime(tokens.ROW_LEAVE_MS - 1)
            last = self.picture(panel)
            cover.finish()
            self.assert_same(last, self.picture(panel))
        self.assertLess(self.top(panel), 95, 'control: it had to move')

    def test_at_the_end_of_the_list_the_rows_above_come_down(self):
        panel = self.shown()
        panel.list.scrollToBottom()
        bottom = self.top(panel)
        before = (self.stand(panel, 0, bottom), self.picture(panel))[1]
        cover = self.gone(panel, 0, bottom)
        self.assertEqual((self.number(panel), self.top(panel)), (1, bottom - 1))
        self.assert_same(self.picture(panel), before, range(0, 8 * panel.row_px()))
        cover.animation.setCurrentTime(tokens.ROW_LEAVE_MS - 1)
        last = self.picture(panel)
        cover.finish()
        self.assert_same(last, self.picture(panel))

    def test_with_more_history_than_the_list_holds(self):
        panel = self.shown(length=100)
        self.gone(panel, 150, 45)       # another old one comes in at the end
        self.assertEqual((panel.list.count(), self.top(panel)), (100, 45))

    def test_no_layout_in_a_frame_however_long_the_list_is(self):
        panel = self.shown()
        self.stand(panel, 100, 95)
        self.delete(panel)
        # The sound of the next entry is read by a worker. Its answer shows another length or message under the
        # list, which lays the panel out once, whenever it comes: no work of the rows that move.
        workers_done()
        self.clock.settle()
        with WorkCounter(APP, {'list_layouts': [(QListWidget, 'doItemsLayout')],
                               'rows_painted': [(cpn._RowDelegate, 'paint')]}) as work:
            for _ in range(8):
                self.clock.frame()
            self.assertTrue(panel.leaving_rows.is_running())
        self.assertEqual(work.total('list_layouts'), 0)
        self.assertEqual(work.total('layouts'), 0, work.message('layouts'))
        self.assertEqual(work.total('rows_painted'), 0)
        self.assertGreater(work.total('paints'), 5)         # control: it did move


    def test_the_text_keeps_the_kind_of_its_edges(self):
        """Coloured or grey, in the list and in the pictures over it."""
        panel = self.shown()
        self.stand(panel, 100, 95)
        part = (0, 0, 300, 2 * panel.row_px())      # two rows without the selection
        before = coloured_pixels(self.picture(panel).copy(*part))
        self.gone(panel, 100, 95)
        self.assertEqual(coloured_pixels(self.picture(panel).copy(*part)), before)
        asked = os.environ.get(TEXT_EDGES)          # (by WithBothKindsOfText)
        if asked is not None:
            self.assertEqual(before > 100, asked == 'coloured', f'control: {before} coloured pixels')


@unittest.skipUnless(sys.platform.startswith('linux'), 'fontconfig decides this only on Linux')
class WithBothKindsOfText(unittest.TestCase):
    def test_what_is_seen(self):
        """With coloured edges the text of the whole list was grey while the rows moved."""
        for edges in ('coloured', 'grey'):
            with self.subTest(edges), tempfile.TemporaryDirectory() as folder:
                run = subprocess.run(
                    [sys.executable, '-m', 'unittest', 'test_leaving_rows.WhatIsSeen'],
                    cwd=os.path.join(REPO, 'tests'), capture_output=True, text=True, timeout=240,
                    env=environment(folder, edges == 'coloured', **{TEXT_EDGES: edges}))
                self.assertEqual(run.returncode, 0, run.stderr[-6000:])
                self.assertRegex(run.stderr, r'Ran [1-9]\d* tests')


class OneBlock(Leaving):
    def rows_gone(self, panel):
        cover = panel.leaving_rows
        return (cover._bottom - cover._top) // panel.row_px()

    def test_one_segment(self):
        panel = self.shown(sessions=[[100, 101, 102]])      # row 97 the header, 98 to 100
        self.gone(panel, 101, 95)
        self.assertEqual(self.rows_gone(panel), 1)
        self.assertEqual(panel.leaving_rows._top, 4 * panel.row_px())

    def test_the_last_segment_goes_together_with_its_header(self):
        panel = self.shown(sessions=[[100]])                # row 99 the header, 100 the segment
        self.gone(panel, 100, 95)
        self.assertEqual(self.rows_gone(panel), 2)
        self.assertEqual(panel.leaving_rows._top, 4 * panel.row_px())

    def test_a_whole_recording_goes_when_its_last_one_without_a_label_is_deleted(self):
        self.write_index(COUNT)
        self.write_sessions([[100, 101, 102]])
        cpn.record_verified(wav_name(100), '句子100')
        cpn.record_verified(wav_name(102), '句子102')
        panel = self.shown_again()
        panel.set_unlabelled_only(True)
        self.gone(panel, 101, 95)
        self.assertEqual(self.rows_gone(panel), 4)
        self.assertEqual(self.number(panel), 103)

    def shown_again(self):
        panel = self.panel(COUNT)
        panel.ask_delete = lambda: True
        return panel


class NoAnimation(Leaving):
    def nothing_moves(self, panel):
        self.assertFalse(panel.leaving_rows.is_running())
        self.assertTrue(panel.leaving_rows.isHidden())

    def test_a_row_out_of_view(self):
        panel = self.shown()
        self.stand(panel, 100, 20)
        panel.state.delete(wav_name(100))
        self.nothing_moves(panel)
        self.assertNotIn(100, self.keys(panel))

    def test_with_less_motion_asked_for(self):
        panel = self.shown()
        self.stand(panel, 100, 95)
        with mock.patch.object(motion, 'motion_reduced', lambda: True):
            self.delete(panel)
        self.nothing_moves(panel)

    def test_a_label_goes_on_at_once(self):
        panel = self.shown()
        panel.set_unlabelled_only(True)
        self.stand(panel, 100, 95)
        panel.label_only()
        self.nothing_moves(panel)
        self.assertNotIn(100, self.keys(panel))

    def test_the_last_entry_of_all(self):
        self.write_index(1)
        panel = self.panel(10)
        panel.state.delete(wav_name(0))
        self.nothing_moves(panel)
        self.assertTrue(panel.is_empty)

    def test_a_deletion_while_hidden_is_not_shown_later(self):
        panel = self.shown()
        self.stand(panel, 100, 95)
        panel.hide()
        panel.state.delete(wav_name(100))
        panel.show()
        self.nothing_moves(panel)
        self.assertNotIn(100, self.keys(panel))


class AnInputEndsIt(Leaving):
    def setUp(self):
        super().setUp()
        self.shown_panel = self.shown()
        self.cover = self.gone(self.shown_panel, 100, 95)
        self.clock.frame()
        self.assertTrue(self.cover.is_running())

    def ended(self):
        self.assertFalse(self.cover.is_running())
        self.assertTrue(self.cover.isHidden())

    def test_a_key(self):
        panel = self.shown_panel
        QTest.keyClick(panel.list, Qt.Key_Down)
        self.ended()
        self.assertEqual(self.number(panel), 99)

    def test_a_character_in_the_box(self):
        panel = self.shown_panel
        QTest.keyClick(panel.edit, 'x')
        self.ended()
        self.assertEqual(panel.edit.toPlainText(), '句子101x')

    def test_a_click_in_the_list_does_nothing_else(self):
        # the picture still shows entry 97 where the list has 96 already
        panel = self.shown_panel
        self.click(panel, 7)
        self.ended()
        self.assertEqual(self.number(panel), 101)
        self.assertEqual(panel.edit.toPlainText(), '句子101')
        self.click(panel, 7)                # control: the next click is one like any other
        self.assertEqual(self.number(panel), self.number(panel, 95 + 7))

    def test_a_double_click_in_the_list(self):
        panel = self.shown_panel
        double, sent = [], []
        panel.list.doubleClicked.connect(lambda index: double.append(index.row()))
        panel.submitted.connect(lambda *_: sent.append(1))
        self.click(panel, 7)
        self.click(panel, 7, QEvent.MouseButtonDblClick)
        self.assertEqual((self.number(panel), double, sent), (101, [], []))
        self.click(panel, 7)
        self.click(panel, 7, QEvent.MouseButtonDblClick)
        self.assertEqual(double, [95 + 7])      # control

    def test_a_drag_that_begins_with_the_press(self):
        panel = self.shown_panel
        self.mouse(panel, 7, QEvent.MouseButtonPress)
        self.mouse(panel, 5, QEvent.MouseMove)
        self.mouse(panel, 5, QEvent.MouseButtonRelease)
        self.assertEqual(self.number(panel), 101)

    def test_a_right_click_opens_no_menu(self):
        panel = self.shown_panel
        for after in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease):      # Linux; Windows
            with self.subTest(after=after):
                panel.list.setCurrentRow(panel._row_of_entry(100))
                self.cover = self.gone(panel, self.number(panel), 95)
                chosen, opened = self.number(panel), []
                with mock.patch.object(panel, 'open_record_menu',
                                       lambda key, _pos, opened=opened: opened.append(key)):
                    for kind in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease):
                        self.mouse(panel, 7, kind, Qt.RightButton)
                        if kind == after:
                            self.menu(panel, 7)
                    self.assertEqual((self.number(panel), opened), (chosen, []))
                    self.mouse(panel, 7, QEvent.MouseButtonPress, Qt.RightButton)
                    self.menu(panel, 7)
                    self.assertEqual(len(opened), 1)        # control
                    self.mouse(panel, 7, QEvent.MouseButtonRelease, Qt.RightButton)

    def test_a_click_elsewhere_does_its_work(self):
        panel = self.shown_panel
        with mock.patch.object(panel.state, 'set_label') as label:
            QTest.mouseClick(panel.verify_button, Qt.LeftButton)
        label.assert_called_once()
        self.ended()

    def test_the_cover_lets_the_mouse_through(self):
        panel = self.shown_panel
        spot = panel.list.viewport().mapTo(panel, QPoint(50, 60))
        self.assertIs(panel.childAt(spot), panel.list.viewport())

    def test_the_wheel(self):
        panel = self.shown_panel
        view = panel.list.viewport()
        spot = QPointF(50, 50)
        QApplication.sendEvent(view, QWheelEvent(
            spot, QPointF(view.mapToGlobal(QPoint(50, 50))), QPoint(), QPoint(0, -120), Qt.NoButton,
            Qt.NoModifier, Qt.NoScrollPhase, False))
        self.ended()
        self.assertGreater(self.top(panel), 95)

    def test_a_scroll_by_the_program(self):
        self.shown_panel.list.verticalScrollBar().setValue(50)
        self.ended()

    def test_a_resize(self):
        panel = self.shown_panel
        panel.resize(700, 700)
        APP.processEvents()
        self.ended()

    def test_another_page(self):
        self.shown_panel.hide()
        self.ended()

    def test_a_new_dictation(self):
        panel = self.shown_panel
        self.append(COUNT, '新的')
        panel.state.reload()
        self.ended()
        self.assertEqual(self.number(panel), 101)

    def test_a_label_of_another_entry(self):
        panel = self.shown_panel
        panel.state.set_label(wav_name(97), 'accept')
        self.ended()

    def test_a_second_deletion(self):
        panel = self.shown_panel
        self.assertTrue(panel.delete_record(panel._shown_wav))
        self.assertTrue(self.cover.is_running())        # its own row, from the start
        self.assertEqual(self.cover.animation.currentTime(), 0)
        self.assertEqual(self.number(panel), 102)
        self.assertFalse({100, 101} & set(self.keys(panel)))
        self.clock.run()
        self.ended()

    def test_moving_the_mouse_does_not(self):
        QTest.mouseMove(self.shown_panel.list.viewport(), QPoint(50, 50))
        self.assertTrue(self.cover.is_running())

    def test_nothing_is_left_on_the_application(self):
        self.cover.finish()
        with mock.patch.object(cpn.LeavingRows, 'finish') as finish:
            QTest.keyClick(self.shown_panel.list, Qt.Key_Down)
        finish.assert_not_called()


class AfterTheQuestion(Scrolled):
    REAL_MODALS = True          # tests/modal_guard.py

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(motion, 'motion_reduced', lambda: False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def answered(self, seen):
        """Entry 100 is deleted through the real box, which fades out now; `seen` gets its phases."""
        panel = self.shown()
        del panel.ask_delete
        self.stand(panel, 100, 95)

        def answer():
            box = Modal.running()
            if box is None or box.phase() in ('in', 'hidden'):
                QTimer.singleShot(20, answer)
                return
            box.phaseChanged.connect(seen.append)
            box.accept()
        QTimer.singleShot(0, answer)
        self.assertTrue(panel.delete_record(panel._shown_wav))
        return panel

    def test_a_click_while_the_old_rows_stand_does_nothing_else(self):
        seen = []
        panel = self.answered(seen)
        self.assertTrue(panel.leaving_rows.is_running())
        self.assertEqual(seen, ['out'])
        Leaving.click(panel, 7)
        self.assertFalse(panel.leaving_rows.is_running())
        self.assertEqual(self.number(panel), 101)
        # as the mouse does it: whatever lies over the list may take the click, but it selects nothing
        panel = self.answered(seen)
        spot = panel.list.viewport().mapTo(panel, Leaving.spot(panel, 7))
        self.assertTrue(panel.leaving_rows.is_running())
        QTest.mouseClick(panel.windowHandle(), Qt.LeftButton, Qt.NoModifier, spot)
        self.assertEqual(self.number(panel), 101)

    def test_the_row_stands_until_the_box_has_faded_out(self):
        seen = []
        go = cpn.LeavingRows._go
        with mock.patch.object(cpn.LeavingRows, '_go',
                               lambda rows: (seen.append('moves'), go(rows))):
            panel = self.answered(seen)
            self.assertEqual(seen, ['out'])
            self.assertEqual(self.number(panel), 101)       # the data did not wait
            self.assertTrue(panel.leaving_rows.is_running())
            assert_within(self, lambda: not panel.leaving_rows.is_running(), 'the row has gone')
        self.assertEqual(sorted(seen), ['hidden', 'moves', 'out'])


if __name__ == '__main__':
    unittest.main()
