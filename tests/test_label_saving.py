# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#373: a label is written on a worker thread, so that the window does not stand still at each save, and none is
lost by it: they are written in the order of the clicks, the program's end waits for them, and one that could
not be written is marked in its row, where its text stays.

A slow disk is a stand-in: each file that is opened (or linked) takes DELAY_S longer. All texts are made up.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_label_saving
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import builtins
import contextlib
import errno
import io
import threading
import time
import unittest
from concurrent.futures import Future
from unittest import mock

# test_a_save_on_a_slow_disk measures how long the window stands still. (So it, and no other test here, fails
# under tests/stall_helper.py, which stops the whole process.)
PARALLEL_SAFE = False

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from test_correction_history import APP, cpn, wav_name  # noqa: E402
from test_correction_popup import FakeStream, read_jsonl, write_wav  # noqa: E402
from test_correction_unlabelled import Filtered  # noqa: E402

from PySide6.QtCore import Qt, QTimer  # noqa: E402

from label_writes import workers_done  # noqa: E402
from wait_support import assert_within  # noqa: E402
from widget_support import close_and_delete  # noqa: E402
from whisperwriter import audio_clip, error_log, main, record_delete, training_exclusion  # noqa: E402
from whisperwriter.ui.app_window import CorrectionPage  # noqa: E402

DELAY_S = 0.05
LIMIT_MS = 50
FULL = OSError(errno.ENOSPC, 'No space left on device')
HELD = PermissionError(errno.EACCES, 'in use by another program')


class Saving(Filtered):
    COUNT = 10

    def setUp(self):
        super().setUp()
        for i in range(40):
            write_wav(os.path.join(self.tmp, wav_name(i)))
        self.reported = []
        patch = mock.patch.object(error_log, 'report',
                                  lambda error, stage=None: self.reported.append((error, stage)))
        patch.start()
        self.addCleanup(patch.stop)
        self.gate = threading.Event()
        self.gate.set()
        self.addCleanup(self.gate.set)      # before workers_done of Env

    def rows(self, name='corrections.jsonl'):
        return [(row['wav'], row['action'], row['corrected'])
                for row in read_jsonl(os.path.join(self.tmp, name))]

    def hold_the_disk(self):
        """Nothing is written until self.gate is set."""
        self.gate.clear()
        real = cpn.append_rows

        def held(*args):
            self.gate.wait(20)
            return real(*args)
        patch = mock.patch.object(cpn, 'append_rows', held)
        patch.start()
        self.addCleanup(patch.stop)

    @contextlib.contextmanager
    def slow_disk(self):
        """Yields the threads in which files of the recordings folder were opened."""
        opened = []

        def slow(real):
            def call(path, *args, **kwargs):
                if isinstance(path, str) and path.startswith(self.tmp):
                    opened.append(threading.current_thread())
                    time.sleep(DELAY_S)
                return real(path, *args, **kwargs)
            return call
        with mock.patch.object(builtins, 'open', slow(open)), mock.patch.object(os, 'link', slow(os.link)), \
                mock.patch.object(audio_clip, '_open', slow(audio_clip._open)):
            yield opened

    def say(self, panel, i, text):
        """Correct entry `i` to `text` and press the label button."""
        self.choose(panel, i)
        panel.edit.setPlainText(text)
        panel.label_only()

    def save_that_fails(self, panel, i, text, error=FULL, what='append_rows'):
        with mock.patch.object(cpn, what, side_effect=error), contextlib.redirect_stdout(io.StringIO()):
            self.say(panel, i, text)
            workers_done()


class TheWindowGoesOn(Saving):
    def page(self):
        self.configure(self.COUNT)
        page = CorrectionPage(cpn.CorrectionState())
        self.addCleanup(close_and_delete, page)
        page.panel.player.stream_factory = lambda *args: FakeStream(*args)
        page.resize(900, 900)
        page.show()
        page.panel.set_unlabelled_only(True)
        workers_done()
        return page

    def test_a_save_on_a_slow_disk(self):
        self.write_index(self.COUNT)
        page = self.page()
        self.choose(page.panel, 2)
        beats, timer = [], QTimer()
        timer.setTimerType(Qt.PreciseTimer)
        timer.timeout.connect(lambda: beats.append(time.perf_counter()))
        timer.start(2)
        longest = []
        with self.slow_disk() as opened:
            for i in range(2, 7):
                self.assertEqual(self.chosen(page.panel), i)
                page.panel.edit.setPlainText(f'改{i}')
                assert_within(self, lambda: beats, 'a beat')
                del beats[:-1]
                page.panel.submit(verified=True)
                page.panel._last_submit = 0
                source = os.path.join(self.tmp, wav_name(i + 1))
                assert_within(self, lambda: page.panel.player.source() == source and
                              not page.panel.state.saving() and len(beats) > 1, 'the next clip and the label')
                longest.append(max(b - a for a, b in zip(beats, beats[1:])) * 1000)
        timer.stop()
        self.assertGreaterEqual(len(opened), 5 * 4, 'control: the files of each save were slow')
        self.assertNotIn(threading.main_thread(), opened)
        # the best of five: a machine that stalls is not the program's fault, and the program's own fault is in
        # every one (208 to 240 ms each before #373)
        self.assertLess(min(longest), LIMIT_MS, longest)
        self.assertEqual(self.rows(), [(wav_name(i), 'edit', f'改{i}') for i in range(2, 7)])

    def test_the_list_loses_one_row_and_no_other_is_looked_at(self):
        self.write_index(500)
        panel = self.panel(500)
        panel.set_unlabelled_only(True)
        self.choose(panel, 39)
        names = [panel._entries_wav(row) for row in range(500)]
        with mock.patch.object(panel, '_row_spec', wraps=panel._row_spec) as described, \
                mock.patch.object(panel, '_make_item', wraps=panel._make_item) as made, \
                mock.patch.object(panel.list, 'takeItem', wraps=panel.list.takeItem) as taken:
            panel.label_only()
        self.assertEqual((described.call_count, made.call_count, taken.call_count), (0, 0, 1))
        self.assertEqual([panel._entries_wav(row) for row in range(499)],
                         [name for name in names if name != wav_name(39)])

    def test_the_list_is_the_one_that_is_filled_from_the_start(self):
        """The short way against the long one, with continuous recordings and a labelled row that stays
        because it is being edited."""
        self.write_index(12)
        self.write_sessions([[1, 2, 3], [6, 7]])
        panel = self.panel(12)
        panel.set_unlabelled_only(True)
        for i in (0, 2, 7, 5, 1, 6, 3, 11, 4):
            self.choose(panel, i)
            panel.label_only()
            shown = panel._layout_rows, panel._row_specs, self.rows_of(panel)
            panel._listed_from = None
            panel._rebuild()
            self.assertEqual(shown, (panel._layout_rows, panel._row_specs, self.rows_of(panel)), i)
        self.assertEqual(self.keys(panel), [10, 9, 8])

    @staticmethod
    def rows_of(panel):
        return [(item.text(), item.data(Qt.UserRole)) for item in map(panel.list.item, range(panel.list.count()))]

    def test_the_worker_parses_no_exclusion_that_is_not_asked_about(self):
        """Python code on a worker holds the interpreter's lock, and with it the window."""
        for i in range(20, 40):
            training_exclusion.set_excluded(self.tmp, wav_name(i))
        labels = [cpn.verified_label(wav_name(1), '句子1')]
        with mock.patch.object(training_exclusion.json, 'loads') as loads:
            written = cpn.write_labels(self.tmp, labels)
        self.assertEqual((written.saved, loads.call_count), ({wav_name(1)}, 0))
        self.assertEqual(training_exclusion.excluded_wavs(self.tmp, {wav_name(1), wav_name(30)}), {wav_name(30)})


class InTheOrderOfTheClicks(Saving):
    def test_ten_saves_in_two_seconds(self):
        self.write_index(12)
        panel = self.panel(12)
        order = [3, 9, 1, 4, 0, 8, 2, 7, 5, 6]
        with self.slow_disk():
            start = time.monotonic()
            for i in order:
                self.say(panel, i, f'改{i}')
                APP.processEvents()
            handed_over = time.monotonic() - start
            waiting = panel.state.saving()
            self.assertTrue(panel.state.settle(20))
        self.assertLess(handed_over, 2.0)
        self.assertGreater(waiting, 1, 'control: they had to wait for each other')
        self.assertEqual(self.rows(), [(wav_name(i), 'edit', f'改{i}') for i in order])
        self.assertEqual(sorted(os.listdir(os.path.join(self.tmp, 'labeled'))), sorted(map(wav_name, order)))

    def test_the_audio_is_protected_before_the_row_names_it(self):
        done = []
        with mock.patch.object(cpn, 'protect_labeled_wav', lambda wav, _d: done.append(('link', wav))), \
                mock.patch.object(cpn, 'append_rows', lambda name, rows, _d: done.append((name, len(rows)))):
            cpn.write_labels(self.tmp, [cpn.weak_label('c.wav', 'c'), cpn.verified_label('a.wav', 'a'),
                                        cpn.edit_label('b.wav', 'b', 'x')])
        self.assertEqual(done, [('link', 'a.wav'), ('link', 'b.wav'), ('corrections.jsonl', 2),
                                ('corrections-weak.jsonl', 1)])

    def test_back_to_the_entry_just_saved(self):
        self.write_index(10)
        panel = self.panel(10)
        self.hold_the_disk()
        self.say(panel, 4, '第一次')
        self.choose(panel, 5)
        self.choose(panel, 4)
        self.assertEqual(panel.edit.toPlainText(), '第一次')
        self.assertEqual(panel.state.drafts, {}, 'what was submitted is no draft')
        self.say(panel, 4, '第二次')
        self.assertEqual(panel.state.saving(), 1)
        self.gate.set()
        self.assertTrue(panel.state.settle(20))
        self.assertEqual(self.rows(), [(wav_name(4), 'edit', '第一次'), (wav_name(4), 'edit', '第二次')])
        panel.state.reload()
        self.assertEqual(panel.state.committed[wav_name(4)], '第二次')
        self.assertEqual(panel.edit.toPlainText(), '第二次')

    def looks(self, *answers_after_ms):
        """What the rows of entries 4, 5 ... looked like, one after the other, when the labels given to them at
        once (4 a moment before 5) are answered so late. The clock is a stand-in; its timer is asked by hand."""
        self.write_index(10)
        panel = self.panel(10)
        state, now, looks = panel.state, [0.0], [[] for _ in answers_after_ms]
        state._clock = lambda: now[0]
        gates = [threading.Event() for _ in answers_after_ms]
        real, waiting = cpn.append_rows, iter(gates)

        def held(*args):
            next(waiting).wait(20)
            return real(*args)
        set_status = panel._set_status

        def seen(item, action):
            row = panel.list.row(item)
            if 9 - row - 4 in range(len(looks)):        # the newest entry, 9, is the first row
                looks[9 - row - 4].append((action, round(now[0] * 1000)))
            set_status(item, action)
        with mock.patch.object(cpn, 'append_rows', held), mock.patch.object(panel, '_set_status', seen):
            for n in range(len(gates)):
                now[0] = n * 0.09
                self.say(panel, 4 + n, '改了')
                self.assertEqual(panel.unlabelled_count(), 9 - n)       # it counts at once
            for ms in range(0, 1001, 50):
                now[0] = max(now[0], ms / 1000)
                for n, after in enumerate(answers_after_ms):
                    if ms == after:
                        gates[n].set()
                        assert_within(self, lambda: state.saving() < len(gates) - n, 'the answer')
                state._some_are_late()
        return looks, panel

    def test_a_fast_save_changes_the_row_once(self):
        looks, _panel = self.looks(50)
        self.assertEqual(looks, [[('edit', 50)]])

    def test_a_slow_one_says_so_and_nothing_looks_saved_before_it_is(self):
        looks, _panel = self.looks(500)
        self.assertEqual(looks, [[('saving', 200), ('edit', 500)]])

    def test_two_that_are_slow_have_one_timer(self):
        looks, panel = self.looks(500, 600)
        self.assertEqual(looks, [[('saving', 200), ('edit', 500)], [('saving', 300), ('edit', 600)]])
        self.assertFalse(panel.state._late_timer.isActive())

    def test_the_timer_does_it_by_itself(self):
        self.write_index(10)
        panel = self.panel(10)
        self.hold_the_disk()
        self.say(panel, 4, '改了')
        item = panel.list.item(panel._row_of_entry(5))
        self.assertIsNone(item.data(Qt.UserRole), 'as before the label')
        assert_within(self, lambda: item.data(Qt.UserRole) == 'saving', 'the grey icon')
        self.assertEqual(item.toolTip(), cpn.tr(cpn.SAVING_TIP))
        panel.state.reload()
        self.assertEqual(panel.list.item(panel._row_of_entry(5)).data(Qt.UserRole), 'saving')
        self.gate.set()
        workers_done()
        self.assertEqual((item.data(Qt.UserRole), item.toolTip()), ('edit', ''))

    def test_one_that_failed_before_keeps_that_look(self):
        self.write_index(10)
        panel = self.panel(10)
        self.save_that_fails(panel, 4, '改了')
        self.hold_the_disk()
        self.say(panel, 4, '改了')
        self.assertEqual(panel.state.shown_status(wav_name(4)), cpn.UNSAVED_STATUS)

    def test_a_dictation_that_comes_in_meanwhile_takes_no_label_back(self):
        panel = self.ten()
        self.hold_the_disk()
        self.say(panel, 4, '改了')
        self.append(10, '新的')
        panel.state.reload()
        self.assertEqual(panel.state.statuses[wav_name(4)], 'edit')
        self.assertEqual(self.keys(panel), [10, 9, 8, 7, 6, 5, 3, 2, 1])
        self.gate.set()
        workers_done()
        self.assertEqual(self.keys(panel), [10, 9, 8, 7, 6, 5, 3, 2, 1])

    def test_a_mark_and_an_exclusion_come_after_the_label_before_them(self):
        self.write_index(10)
        panel = self.panel(10)
        real = cpn.append_rows

        def slow(*args):
            time.sleep(DELAY_S)
            real(*args)
        with mock.patch.object(cpn, 'append_rows', slow):
            self.say(panel, 4, '改了')
            panel.state.set_no_speech(wav_name(4), '句子4', True)
            self.say(panel, 5, '改了')
            panel.state.set_excluded(wav_name(5), True)
            workers_done()
        self.assertEqual([action for _wav, action, _text in self.rows()], ['edit', 'silence', 'edit'])
        self.assertEqual(self.rows()[-1], (wav_name(5), 'edit', '改了'))
        self.assertEqual(panel.state.statuses[wav_name(5)], 'exclude')

    def test_a_deletion_waits_for_the_label_and_does_nothing_without_it(self):
        self.write_index(10)
        panel = self.panel(10)
        self.hold_the_disk()
        self.say(panel, 4, '改了')
        with mock.patch.object(cpn.CorrectionState.settle, '__defaults__', (0.05,)), \
                mock.patch.object(record_delete, 'delete_record') as delete:
            with self.assertRaises(OSError) as raised:
                panel.state.delete(wav_name(4))
            delete.assert_not_called()
        self.assertEqual(error_log.classify(raised.exception, error_log.RECORD_DELETE),
                         ('export', error_log.RECORD_NOT_DELETED), 'what the toast says')
        self.assertIn(wav_name(4), dict(panel.state.entries))
        self.gate.set()
        panel.state.delete(wav_name(4))
        self.assertEqual(self.rows(), [], 'and it does not come back')
        self.assertNotIn(wav_name(4), dict(panel.state.entries))


class AMark(Saving):
    """「這段沒有說話」 and 「不要用於訓練」 of the right-click menu, given and taken back."""

    def setUp(self):
        super().setUp()
        self.write_index(10)
        self.view = self.panel(10)
        self.state = self.view.state

    def hold_every_line(self):
        """As hold_the_disk; the exclusions have a writer of their own."""
        self.gate.clear()
        real = cpn.line_files.append

        def held(*args):
            self.gate.wait(20)
            return real(*args)
        patch = mock.patch.object(cpn.line_files, 'append', held)
        patch.start()
        self.addCleanup(patch.stop)

    def click(self, i, *entries):
        self.view._menu_key = wav_name(i)
        for entry in entries:
            getattr(self.view, f'_menu_{entry}')()

    def look(self, i):
        """What entry `i` counts as, and what its row shows."""
        return self.state.statuses.get(wav_name(i)), self.state.shown_status(wav_name(i))

    def fails(self, i, *entries):
        with mock.patch.object(cpn.line_files, 'append', side_effect=FULL), \
                contextlib.redirect_stdout(io.StringIO()):
            self.click(i, *entries)
            workers_done()

    def test_the_window_opens_no_file(self):
        self.say(self.view, 4, '改了')
        workers_done()
        with self.slow_disk() as opened:
            for entry in ('no_speech', 'exclude'):
                for _given_and_taken_back in range(2):
                    self.click(4, entry)
                    self.assertTrue(self.state.settle(20))
        self.assertGreater(len(opened), 4, 'the control: files were opened')
        self.assertNotIn(threading.main_thread(), opened)
        self.assertEqual([action for _wav, action, _text in self.rows()], ['edit', 'silence', 'edit'])
        self.assertEqual((self.look(4), self.state.committed[wav_name(4)]), (('edit', 'edit'), '改了'))

    def test_it_counts_at_once_and_looks_so_when_it_is_written(self):
        self.hold_every_line()
        for i, entry, status in ((4, 'no_speech', 'silence'), (5, 'exclude', 'exclude')):
            with self.subTest(entry):
                self.click(i, entry)
                self.assertEqual(self.look(i), (status, None))
        assert_within(self, lambda: [self.look(4)[1], self.look(5)[1]] == ['saving'] * 2, 'the grey icons')
        self.state.reload()
        self.assertEqual([self.look(4), self.look(5)], [('silence', 'saving'), ('exclude', 'saving')])
        self.assertEqual(self.state.saving(), 2)
        self.assertFalse(os.path.exists(os.path.join(self.tmp, 'corrections.jsonl')))
        self.gate.set()
        workers_done()
        self.assertEqual([self.look(4), self.look(5)], [('silence', 'silence'), ('exclude', 'exclude')])
        self.assertEqual(training_exclusion.excluded_wavs(self.tmp), {wav_name(5)})

    def test_one_that_is_taken_back_says_so_when_that_is_written(self):
        self.click(4, 'no_speech')
        self.click(5, 'exclude')
        workers_done()
        self.hold_every_line()
        self.click(4, 'no_speech')
        self.click(5, 'exclude')
        self.assertEqual([self.look(4), self.look(5)], [('silence', 'silence'), ('exclude', 'exclude')])
        self.state.reload()
        self.assertFalse(self.state.is_excluded(wav_name(5)))
        self.gate.set()
        workers_done()
        self.assertEqual([self.look(4), self.look(5)], [(None, None)] * 2)

    def test_one_that_fails_is_said_and_all_is_as_it_was(self):
        self.say(self.view, 4, '改了')
        workers_done()
        for entry, given in (('no_speech', 'silence'), ('exclude', 'exclude')):
            for before in ('edit', given):
                with self.subTest(entry, before=before):
                    self.reported.clear()
                    self.fails(4, entry)
                    self.assertEqual(self.reported, [(FULL, error_log.MARK)])
                    self.assertEqual(error_log.classify(*self.reported[0]), ('export', error_log.MARK_NOT_SAVED))
                    self.assertEqual(self.look(4), (before, before))
                    self.assertEqual(self.state.is_excluded(wav_name(4)), before == 'exclude')
                    self.assertEqual(self.state.committed.get(wav_name(4)),
                                     None if before == 'silence' else '改了')
                    self.state.reload()
                    self.assertEqual(self.look(4), (before, before), 'and so say the files')
                    self.click(4, entry)
                    workers_done()

    def test_a_label_that_fails_under_a_mark_keeps_its_text(self):
        """The mark is given while the label still waits."""
        for i, entry, status in ((4, 'no_speech', 'silence'), (5, 'exclude', 'exclude')):
            for mark_too in (False, True):
                with self.subTest(entry, mark_too=mark_too):
                    self.doCleanups()
                    self.setUp()
                    self.gate.clear()
                    real, calls = cpn.line_files.append, []

                    def append(*args):
                        self.gate.wait(20)
                        calls.append(args)
                        if mark_too or len(calls) == 1:
                            raise FULL
                        return real(*args)
                    with mock.patch.object(cpn.line_files, 'append', append), \
                            contextlib.redirect_stdout(io.StringIO()):
                        self.say(self.view, i, '改了')
                        self.click(i, entry)
                        self.gate.set()
                        workers_done()
                    key = wav_name(i)
                    self.assertEqual([stage for _error, stage in self.reported],
                                     [error_log.LABEL] + [error_log.MARK] * mark_too)
                    self.assertEqual(self.state.drafts, {key: '改了'})
                    self.assertEqual(self.look(i), (cpn.UNSAVED_STATUS,) * 2 if mark_too else (status,) * 2)
                    self.assertEqual(set(self.state.unsaved), {key} if mark_too else set())
                    # older than the mark: it is not sent in its place
                    self.assertEqual(self.state.drafts_before_mark,
                                     {key: '改了'} if entry == 'no_speech' and not mark_too else {})
                    self.assertEqual(self.view.edit.toPlainText(), '改了')
                    self.choose(self.view, 7)
                    self.choose(self.view, i)
                    self.assertEqual(self.view.edit.toPlainText(), '改了', 'also after another row')

    def test_a_label_after_an_exclusion_that_is_taken_back(self):
        self.click(4, 'exclude')
        workers_done()
        self.hold_every_line()
        self.click(4, 'exclude')
        self.say(self.view, 4, '改了')
        self.gate.set()
        workers_done()
        self.assertEqual(self.rows(), [(wav_name(4), 'edit', '改了')])
        self.assertEqual(self.look(4), ('edit', 'edit'))

    def test_the_same_with_a_dictation_that_comes_in_meanwhile(self):
        self.click(4, 'exclude')
        workers_done()
        self.hold_every_line()
        self.click(4, 'exclude')
        self.say(self.view, 4, '改了')
        self.append(10, '新的')
        self.state.reload()             # the file still says that it is excluded
        self.gate.set()
        workers_done()
        self.assertEqual(self.look(4), ('edit', 'edit'))
        self.assertEqual(self.state.committed[wav_name(4)], '改了')
        self.assertFalse(self.state.is_excluded(wav_name(4)))

    def test_what_is_submitted_after_a_mark_is_taken_back_waits_for_it(self):
        """The box still shows the recognition: sent or labelled now, it would replace the correction."""
        for label in ('submit', 'label_only'):
            with self.subTest(label):
                self.doCleanups()
                self.setUp()
                self.view.pastes = True
                sent = []
                self.view.submitted.connect(lambda text, _submission: sent.append(text))
                self.say(self.view, 4, '改了')
                self.click(4, 'no_speech')
                workers_done()
                self.assertEqual(self.view.edit.toPlainText(), '句子4', 'the control')
                with self.slow_disk():
                    self.click(4, 'no_speech')
                    getattr(self.view, label)()
                    self.assertTrue(self.state.settle(20))
                self.assertEqual(sent, ['改了'] if label == 'submit' else [])
                self.assertEqual({text for _wav, action, text in self.rows() if action != 'silence'}, {'改了'})
                self.assertEqual(self.state.committed[wav_name(4)], '改了')


class ALabelThatCannotBeWritten(Saving):
    def assert_marked(self, panel, i, text):
        row = next(row for row in range(panel.list.count()) if panel._entries_wav(row) == wav_name(i))
        item = panel.list.item(row)
        self.assertEqual(item.data(Qt.UserRole), cpn.UNSAVED_STATUS)
        self.assertEqual(item.toolTip(), cpn.tr(cpn.NOT_SAVED_TIP))
        self.assertFalse(item.icon().isNull())
        self.choose(panel, i)
        self.assertEqual(panel.edit.toPlainText(), text)

    def test_its_row_comes_back_with_its_text_and_can_be_saved_again(self):
        for error, what in ((FULL, 'append_rows'), (HELD, 'protect_labeled_wav')):
            with self.subTest(what):
                panel = self.ten()
                before = panel.unlabelled_count()
                self.save_that_fails(panel, 4, f'改了 {what}', error, what)
                self.assertEqual(self.reported, [(error, error_log.LABEL)])
                self.assertEqual(self.rows(), [])
                self.assertEqual((self.chosen(panel), self.keys(panel)), (5, list(range(9, -1, -1))))
                self.assertEqual(panel.unlabelled_count(), before)
                panel.state.reload()                    # it is not forgotten when the files are read
                self.assert_marked(panel, 4, f'改了 {what}')
                panel.label_only()
                workers_done()
                self.assertEqual(self.rows(), [(wav_name(4), 'edit', f'改了 {what}')])
                self.assertEqual((self.keys(panel), panel.state.unsaved), ([9, 8, 7, 6, 5, 3, 2, 1, 0], {}))
                os.remove(os.path.join(self.tmp, 'corrections.jsonl'))
                self.reported.clear()

    def test_what_was_typed_since_stays(self):
        self.write_index(10)
        panel = self.panel(10)
        self.hold_the_disk()
        self.say(panel, 4, '第一次')
        panel.edit.setPlainText('又打了一些')
        with mock.patch.object(cpn.line_files, 'append', side_effect=FULL), \
                contextlib.redirect_stdout(io.StringIO()):
            self.gate.set()
            workers_done()
        self.assert_marked(panel, 4, '又打了一些')

    def test_a_label_that_was_right_leaves_no_draft(self):
        panel = self.ten()
        self.save_that_fails(panel, 4, '句子4')
        self.assertEqual(panel.state.drafts, {})
        self.assert_marked(panel, 4, '句子4')

    def test_a_failure_that_is_there_at_once(self):
        """The write is over before the view has shown the label."""
        panel = self.ten()
        pool = mock.Mock()

        def at_once(work, *args):
            future = Future()
            future.set_result(work(*args))
            return future
        pool.submit = at_once
        with mock.patch.object(cpn, '_label_pool', lambda: pool), contextlib.redirect_stdout(io.StringIO()), \
                mock.patch.object(cpn, 'append_rows', side_effect=FULL):
            self.say(panel, 4, '句子4')
            APP.processEvents()
        self.assert_marked(panel, 4, '句子4')

    def test_the_one_before_counts_again(self):
        self.write_index(10)
        panel = self.panel(10)
        self.say(panel, 4, '第一次')
        workers_done()
        self.save_that_fails(panel, 4, '第二次')
        self.assertEqual(panel.state.committed[wav_name(4)], '第一次')
        self.assert_marked(panel, 4, '第二次')

    def test_a_later_label_of_the_same_entry_decides(self):
        self.write_index(10)
        panel = self.panel(10)
        self.hold_the_disk()
        real, answers = cpn.line_files.append, iter((FULL, None))

        def append(*args, **kwargs):
            error = next(answers)
            if error is not None:
                raise error
            return real(*args, **kwargs)
        with mock.patch.object(cpn.line_files, 'append', append), contextlib.redirect_stdout(io.StringIO()):
            self.say(panel, 4, '第一次')
            self.say(panel, 4, '第二次')
            self.gate.set()
            workers_done()
        self.assertEqual(self.rows(), [(wav_name(4), 'edit', '第二次')])
        self.assertEqual((panel.state.statuses[wav_name(4)], panel.state.unsaved, self.reported), ('edit', {}, []))

    def test_an_exclusion_made_elsewhere_is_shown_and_no_label_written(self):
        self.write_index(10)
        panel = self.panel(10)
        training_exclusion.set_excluded(self.tmp, wav_name(4))
        self.say(panel, 4, '改了')
        workers_done()
        self.assertEqual((self.rows(), self.reported), ([], []))
        self.assertEqual(panel.state.statuses[wav_name(4)], 'exclude')
        self.assertEqual(panel.edit.toPlainText(), '改了')


class TheProgramEnds(Saving):
    def host(self):
        self.write_index(10)
        self.shown = self.panel(10)
        host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        main.QObject.__init__(host)
        host.settings_window = mock.Mock(correction_state=self.shown.state, isVisible=lambda: False,
                                         settle_unapplied=lambda program_ends: True)
        return host

    def ends(self, host, *answers):
        """Whether the program may end, and the questions it asked; `answers`: (role, what happens before)."""
        asked, answers = [], iter(answers)

        class Box:
            def __init__(self, _title, text, _parent):
                asked.append(text)

            def add_action(self, _text, role, **_look):
                self.roles = [*getattr(self, 'roles', ()), role]

            def exec(self):
                self.role, before = next(answers)
                before()

            def clicked_role(self):
                return self.role

            def dispose(self):
                pass
        with mock.patch.object(main, 'Modal', Box), mock.patch.object(main, 'LABELS_END_WAIT_S', 0.05):
            return host._may_end('go'), asked

    def test_it_waits_and_asks_nothing(self):
        host = self.host()
        with self.slow_disk():
            self.say(self.shown, 4, '改了')
            with mock.patch.object(main, 'Modal', side_effect=AssertionError('a question')):
                self.assertTrue(host._may_end('go'))
        self.assertEqual(self.rows(), [(wav_name(4), 'edit', '改了')])

    def test_however_it_ends_the_labels_are_waited_for(self):
        host = self.host()
        with self.slow_disk():
            self.say(self.shown, 4, '改了')
            main._save_open_text(host)          # of the clean-up, and of aboutToQuit
            self.assertEqual(self.shown.state.saving(), 0)

    def test_a_disk_that_does_not_answer_is_said_and_the_user_can_wait(self):
        host = self.host()
        self.hold_the_disk()
        self.say(self.shown, 4, '改了')
        may_end, asked = self.ends(host, ('retry', lambda: None), ('retry', lambda: (
            self.gate.set(), workers_done())))
        self.assertTrue(may_end)
        self.assertEqual(asked, [main.tr(main.LABELS_EXIT_SLOW).format(count=1)] * 2)
        self.assertEqual(self.rows(), [(wav_name(4), 'edit', '改了')])

    def test_or_give_it_up_or_stay(self):
        host = self.host()
        self.hold_the_disk()
        self.say(self.shown, 4, '改了')
        self.assertFalse(self.ends(host, ('reject', lambda: None))[0])
        self.assertTrue(self.ends(host, ('discard', lambda: None))[0])
        started = time.monotonic()
        main._save_open_text(host)
        self.assertLess(time.monotonic() - started, main.LABELS_END_WAIT_S, 'not waited for again')

    def test_a_label_that_failed_is_said_too(self):
        host = self.host()
        self.save_that_fails(self.shown, 4, '改了')
        may_end, asked = self.ends(host, ('reject', lambda: None))
        self.assertFalse(may_end)
        self.assertEqual(asked, [main.tr(main.LABELS_EXIT_FAILED).format(count=1)])

    def test_a_mark_that_fails_while_the_program_ends_keeps_it_once(self):
        """Or its toast would go with the program."""
        host = self.host()
        self.shown._menu_key = wav_name(4)
        with mock.patch.object(cpn.line_files, 'append', side_effect=FULL), \
                mock.patch.object(main, 'Modal', side_effect=AssertionError('a question')), \
                contextlib.redirect_stdout(io.StringIO()):
            self.shown._menu_no_speech()
            self.assertFalse(host._may_end('go'))
            self.assertEqual(self.reported, [(FULL, error_log.MARK)])
            self.assertTrue(host._may_end('go'))

    def test_the_end_from_outside_has_a_limit_and_leaves_a_line(self):
        host = self.host()
        self.hold_the_disk()
        self.say(self.shown, 4, '改了')
        with mock.patch.object(main, 'LABELS_END_WAIT_S', 0.05), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            main._save_open_text(host)
        self.assertIn('1 labels were still being written', out.getvalue())

    def test_the_log_says_how_long_a_save_took_and_no_text(self):
        self.host()
        with self.slow_disk(), self.assertLogs('correction_panel', 'INFO') as log:
            self.say(self.shown, 4, '改了')
            workers_done()
        self.assertRegex(log.output[0], r'ui: a label took \d+ ms to write, and held the window for \d+ ms$')


if __name__ == '__main__':
    unittest.main()
