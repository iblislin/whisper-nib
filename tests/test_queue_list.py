# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The queue of 「逐字稿」 with many files (#456): each file that is added or ends made the widgets of all files
anew, so 50 files added at once stopped the window for seconds. Now a file keeps its widgets, and only those
in view have any (ui/queue_list.py).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_queue_list
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QPoint, QRect, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QScrollArea, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

import test_transcripts_view as page  # noqa: E402
from wait_support import assert_within  # noqa: E402
from whispernib.transcripts import store as tstore  # noqa: E402
from whispernib.transcripts.queue import TranscriptQueue  # noqa: E402
from whispernib.ui import transcripts_view as tw  # noqa: E402

# (the height of a row follows the letters of its name)
NAMES = ('talk {}.mp4', '會議 {}.mp4', 'عربي {}.mp4', 'a long name that is cut in the middle ' * 5 + '{}.mp4')


def setUpModule():
    page.setUpModule()          # the page speaks zh-TW there


def tearDownModule():
    page.tearDownModule()


class Case(page.Case):
    def setUp(self):
        super().setUp()
        self.areas = []
        self.at_end = []        # (page.Case has made `addCleanup` one of the whole class)

    def tearDown(self):
        for undo in reversed(self.at_end):
            undo()
        for area in self.areas:
            area.hide()
            area.takeWidget()
            area.deleteLater()
        super().tearDown()

    def files(self, count):
        return [self.media_file(NAMES[n % len(NAMES)].format(n)) for n in range(count)]

    def queued(self, count):
        """`count` files in the fake queue, the first one running."""
        made = [self.store.create(path, 10.0, 'model.bin', 'whisper.cpp').id for path in self.files(count)]
        self.queue.current, self.queue.queued = made[0], made[1:]
        self.queue.phase_name = 'transcribing'
        return made

    def on_a_page(self, size=(700, 600)):
        """(the view, the scroll area that it is in), as in the main window."""
        view = self.window(None, show=False)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(view)
        area.resize(*size)
        self.areas.append(area)
        area.show()
        self.settle()
        return view, area

    def settle(self):
        for _ in range(4):
            APP.processEvents()
            APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def items(self, view):
        """The rows that have widgets, from the top."""
        found = [item for item in view.queue_box.findChildren(tw.QueueItem) if not item.isHidden()]
        return sorted(found, key=lambda item: item.y())

    def in_view(self, view, area):
        """The ids of the rows of which the page shows something, from the rows' own places."""
        seen = QRect(view.queue_box.mapFrom(area.viewport(), QPoint(0, 0)), area.viewport().size())
        return [item.tid for item in self.items(view) if item.geometry().intersects(seen)]


class ManyFilesAtOnce(Case):
    def setUp(self):
        super().setUp()
        self.held = held = threading.Event()
        self.queue = TranscriptQueue(self.store, ffmpeg=lambda: self.ffmpeg, engine=lambda: None,
                                     unavailable=lambda: None, runner=lambda *_a, **_k: held.wait(60),
                                     low_priority=lambda: False)
        self.at_end.append(self.let_go)

    def let_go(self):
        self.held.set()
        for thread in threading.enumerate():
            if thread.name == 'transcript-job':
                thread.join(20)
                self.assertFalse(thread.is_alive(), 'the job of the test ends with it')

    def counted(self):
        """What is made from now on: ('item', id) and ('list', number of its rows)."""
        made, item, rows = [], tw.QueueItem.__init__, tw.LongTable.set_rows

        def make(this, tid, *args, **kwargs):
            made.append(('item', tid))
            item(this, tid, *args, **kwargs)

        def fill(this, wanted):
            made.append(('list', len(wanted)))
            rows(this, wanted)
        for patch in (mock.patch.object(tw.QueueItem, '__init__', make),
                      mock.patch.object(tw.LongTable, 'set_rows', fill)):
            patch.start()
            self.at_end.append(patch.stop)
        return made

    def test_files_added_together_are_looked_at_once(self):
        self.transcript(name='before.mp4')
        view, _area = self.on_a_page()
        made = self.counted()
        ids = view.add_files(self.files(40))
        self.settle()
        self.assertEqual(view.queue_ids(), ids)
        self.assertEqual(len(ids), 40, 'control')
        items = [what for kind, what in made if kind == 'item']
        self.assertGreater(len(items), 2, 'control')
        self.assertLess(len(items), 20)
        self.assertEqual(len(items), len(set(items)), 'none is made twice')
        self.assertEqual([what for kind, what in made if kind == 'list'], [],
                         'no file is in the list of the past ones on its way to the queue')

    def test_the_page_follows_again_after_files_that_could_not_be_added(self):
        view, _area = self.on_a_page()
        with mock.patch.object(self.queue, 'add', side_effect=ValueError('made up')):
            with self.assertRaises(ValueError):
                view.add_files(self.files(1))
        ids = self.queue.add(self.files(2))
        self.assertEqual(view.queue_ids(), ids)

    def test_the_files_that_stay_keep_their_widgets_when_one_ends(self):
        view, _area = self.on_a_page()
        ids = view.add_files(self.files(6))
        self.settle()
        before = {item.tid: item for item in self.items(view)}
        self.assertIn(ids[1], before, 'control')
        made = self.counted()
        self.queue._on_finished(tstore.DONE, None)
        self.assertEqual(view.queue_ids(), ids[1:])
        self.assertEqual(view.queue_item(ids[1]).progress.line(), '', 'it runs now, and waits no longer')
        # (the one that begins is for a moment neither waiting nor running, so its row goes and comes)
        for tid in ids[2:]:
            self.assertIs(view.queue_item(tid), before[tid])
            self.assertEqual(before[tid].progress.line(), '排隊中')
        self.assertEqual({what for kind, what in made if kind == 'item'} - {ids[1]}, set())
        self.assertEqual(view._past_ids, [ids[0]])


class RowsInView(Case):
    def test_as_many_widgets_for_many_files_as_for_some(self):
        counts = {}
        for count in (20, 80):
            self.queued(count)
            view, _area = self.on_a_page()
            counts[count] = len(view.queue_box.findChildren(QWidget))
            self.assertEqual(len(view.queue_ids()), count)
        self.assertGreater(counts[20], 10, 'control')
        self.assertEqual(counts[80], counts[20])

    def test_each_place_of_the_page_has_its_rows_and_the_others_go(self):
        ids = self.queued(60)
        view, area = self.on_a_page()
        most = 24       # (the page of 600 px and 600 more above and below: 18 rows of 103 px, and the ends)
        bar, seen = area.verticalScrollBar(), []
        self.assertGreater(bar.maximum(), 4000, 'control')
        for value in range(0, bar.maximum() + 1, 150):
            bar.setValue(value)
            self.settle()
            shown = self.in_view(view, area)
            if shown:
                first = ids.index(shown[0])
                self.assertEqual(shown, ids[first:first + len(shown)], 'no row is missing')
            seen += [tid for tid in shown if tid not in seen]
            self.assertLessEqual(len(self.items(view)), most)
            self.assertEqual([self.items(view)[0].tid, self.items(view)[-1].tid], [ids[0], ids[-1]],
                             'Tab and Shift+Tab come into the queue at its ends')
        self.assertEqual(seen, ids)

    def test_a_jump_and_a_higher_window_show_their_rows_too(self):
        ids = self.queued(60)
        view, area = self.on_a_page(size=(700, 300))
        area.verticalScrollBar().setValue(3000)
        self.settle()
        few = self.in_view(view, area)
        area.resize(700, 900)
        assert_within(self, lambda: (self.settle(), len(self.in_view(view, area)) > len(few))[1], 'more rows')
        shown = self.in_view(view, area)
        first, last = view.queue_item(shown[0]), view.queue_item(shown[-1])
        height = area.viewport().height()
        self.assertLessEqual(first.mapTo(area.viewport(), QPoint(0, 0)).y(), 0)
        self.assertGreaterEqual(last.mapTo(area.viewport(), QPoint(0, last.height())).y(), height)
        self.assertEqual(shown, ids[ids.index(shown[0]):][:len(shown)])

    def test_every_row_stands_where_a_layout_puts_it(self):
        ids = self.queued(12)
        view, _area = self.on_a_page()
        box = QWidget()
        self.at_end.append(box.deleteLater)
        layout = QVBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        plain = []
        for n, tid in enumerate(ids):
            head = self.store.head(tid)
            item = tw.QueueItem(tid, head.source_name, head.source_path)
            if n:
                item.progress.set_percent(0, '排隊中')
            layout.addWidget(item)
            plain.append(item)
        box.resize(view.queue_box.width(), box.sizeHint().height())
        box.show()
        self.settle()
        self.assertGreater(len({item.height() for item in plain}), 1, 'control: the heights differ')
        self.assertGreater(len({item.minimumSizeHint().width() for item in plain}), 1, 'control: the widths, too')
        self.assertEqual([view.queue_item(tid).geometry() for tid in ids], [item.geometry() for item in plain])
        self.assertEqual(view.queue_box.height(), box.height())
        self.assertEqual(view.queue_box.minimumSizeHint().width(), box.minimumSizeHint().width())


class WhatARowSays(Case):
    def test_a_row_that_is_made_late_is_complete(self):
        ids = self.queued(40)
        view, area = self.on_a_page()
        view.open_transcript(ids[30])
        self.settle()
        area.verticalScrollBar().setValue(0)
        self.settle()
        item = view.queue_item(ids[30])
        self.assertTrue(item.is_open())
        self.assertEqual((item.progress.line(), item.eta_label.text()), ('排隊中', ''))
        self.assertEqual(item.name_label.toolTip(), self.store.head(ids[30]).source_path)
        item.cancel_button.click()
        self.assertEqual(self.queue.cancelled, [ids[30]])
        other = view.queue_item(ids[25])
        QTest.mouseClick(other.name_label, Qt.LeftButton)
        self.assertEqual((view.source.tid, other.is_open(), item.is_open()), (ids[25], True, False))

    def test_a_report_of_progress_changes_its_own_row_only_also_far_away(self):
        ids = self.queued(40)
        view, area = self.on_a_page()
        area.verticalScrollBar().setValue(2500)
        self.settle()
        said = []
        with mock.patch.object(tw.QueueItem, '__init__', side_effect=AssertionError('a row was made')), \
                mock.patch.object(tw.LabelledProgress, 'set_percent',
                                  lambda this, percent, line=None: said.append((this, percent))):
            self.queue.jobProgress.emit(ids[0], 5.0, 10.0)
        self.assertEqual(said, [(view.queue_item(ids[0]).progress, 50.0)])

    def test_another_source_shows_in_the_row_that_stays(self):
        ids = self.queued(3)
        view, _area = self.on_a_page()
        item = view.queue_item(ids[1])
        self.store.head(ids[1])
        moved = self.media_file('moved elsewhere.mp4')
        real = self.store.head

        def head(tid):
            found = real(tid)
            if tid != ids[1]:
                return found
            return mock.Mock(wraps=found, source_name='moved elsewhere.mp4', source_path=moved)
        with mock.patch.object(self.store, 'head', head):
            self.queue.queueChanged.emit()
        self.assertIs(view.queue_item(ids[1]), item)
        self.assertEqual((item.name_label.text(), item.name_label.toolTip()), ('moved elsewhere.mp4', moved))


class Keyboard(Case):
    def row_with_the_focus(self):
        widget = QApplication.focusWidget()
        while widget is not None and not isinstance(widget, tw.QueueItem):
            widget = widget.parentWidget()
        return None if widget is None else widget.tid

    def test_tab_goes_through_every_row_in_order_and_back(self):
        ids = self.queued(25)
        view, area = self.on_a_page()
        area.activateWindow()
        view.queue_item(ids[0]).setFocus()
        self.assertEqual(self.row_with_the_focus(), ids[0], 'control')
        stops = []
        for _ in range(2 * len(ids)):
            stops.append((self.row_with_the_focus(), type(QApplication.focusWidget()).__name__))
            QTest.keyClick(QApplication.focusWidget(), Qt.Key_Tab)
            self.settle()
        self.assertEqual(stops, [(tid, kind) for tid in ids for kind in ('QueueItem', 'Button')])
        self.assertNotIn(self.row_with_the_focus(), ids, 'the queue is left at its end')
        QTest.keyClick(QApplication.focusWidget(), Qt.Key_Backtab)
        back = []
        for _ in range(2 * len(ids)):
            back.append(self.row_with_the_focus())
            QTest.keyClick(QApplication.focusWidget(), Qt.Key_Backtab)
            self.settle()
        self.assertEqual(back, [tid for tid in reversed(ids) for _ in range(2)])

    def test_tab_goes_on_from_a_row_that_is_out_of_view(self):
        ids = self.queued(60)
        view, area = self.on_a_page()
        area.activateWindow()
        for key, start, then in ((Qt.Key_Tab, 'cancel_button', 31), (Qt.Key_Backtab, None, 29)):
            with self.subTest(then=then):
                area.verticalScrollBar().setValue(3000)
                self.settle()
                item = view.queue_item(ids[30])
                (getattr(item, start) if start else item).setFocus()
                area.verticalScrollBar().setValue(0)
                self.settle()
                self.assertNotIn(ids[then], [other.tid for other in self.items(view)], 'control')
                QTest.keyClick(QApplication.focusWidget(), key)
                self.assertEqual(self.row_with_the_focus(), ids[then])
                self.settle()
                self.assertIn(ids[then], self.in_view(view, area), 'the page goes there')

    def test_the_focus_stays_with_its_row(self):
        ids = self.queued(40)
        view, area = self.on_a_page()
        area.activateWindow()
        view.queue_item(ids[2]).setFocus()
        area.verticalScrollBar().setValue(3000)
        self.settle()
        self.assertNotIn(ids[2], self.in_view(view, area), 'control')
        self.assertEqual(self.row_with_the_focus(), ids[2], 'out of view')
        self.queue.current, self.queue.queued = ids[1], ids[2:]
        self.queue.queueChanged.emit()
        self.settle()
        self.assertEqual(self.row_with_the_focus(), ids[2], 'after a step of the queue')
        QTest.keyClick(QApplication.focusWidget(), Qt.Key_Return)
        self.assertEqual(view.source.tid, ids[2])


if __name__ == '__main__':
    unittest.main()
