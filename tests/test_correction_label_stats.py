# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#105: the label statistics on the 修正 page's toolbar. 已標註 (edit + accept), 修正過 (edit),
完全正確 (accept), each with its share of 已標註, and 錄音總長 (the audio of the labelled clips,
minutes). They read the whole corrections data (every labelled clip, last label per clip) on a
worker thread, follow label changes through the shared CorrectionState, and cache each clip's
length by file name.

Run: QT_QPA_PLATFORM=offscreen /home/iblis/venv/whisper-nib-314/bin/python tests/test_correction_label_stats.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import wave
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter.ui import correction_panel as cpn  # noqa: E402
from whisperwriter.ui import label_stats as ls  # noqa: E402
from whisperwriter.ui import theme  # noqa: E402
from whisperwriter.ui.app_window import CorrectionPage  # noqa: E402


def settle(predicate, timeout=5.0):
    """Process Qt events (the worker's result is delivered as a queued signal) until `predicate`
    holds or `timeout` seconds pass. Returns the predicate's last value."""
    end = time.monotonic() + timeout
    while True:
        APP.processEvents()
        if predicate():
            return True
        if time.monotonic() > end:
            return False
        time.sleep(0.005)


def write_clip(directory, wav, seconds):
    """A wav of `seconds` of silence. Framerate 100 keeps the file tiny and the length exact."""
    with wave.open(os.path.join(directory, wav), 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(100)
        w.writeframes(b'\x00\x00' * int(seconds * 100))


def write_rows(directory, name, rows):
    with open(os.path.join(directory, name), 'w', encoding='utf-8') as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + '\n')


class Recordings(unittest.TestCase):
    """A temporary recordings folder (the label files and the clips) for each test."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self._orig_env = os.environ.get(cpn.RECORDINGS_DIR_ENV)
        self._orig_appdata = os.environ.get('APPDATA')
        os.environ[cpn.RECORDINGS_DIR_ENV] = self.tmp
        os.environ['APPDATA'] = os.path.join(self.tmp, 'appdata')
        self.state = cpn.CorrectionState()

    def tearDown(self):
        for key, value in ((cpn.RECORDINGS_DIR_ENV, self._orig_env), ('APPDATA', self._orig_appdata)):
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self._tmp.cleanup()
        super().tearDown()


class TallyRules(unittest.TestCase):
    def test_only_edit_and_accept_are_labelled(self):
        statuses = {'a.wav': 'edit', 'b.wav': 'accept', 'c.wav': 'weak', 'd.wav': 'exclude'}
        tally = ls.tally(statuses, seconds_of=lambda wav: 1.0)
        self.assertEqual((tally.labelled, tally.corrected, tally.exact), (2, 1, 1))

    def test_shares_divide_by_the_labelled_clips_not_by_every_clip(self):
        # 4 edits, 2 accepts, 4 weak: 4/6 corrected and 2/6 exact. Dividing by all 10 clips
        # would read 40 % and 20 %.
        statuses = {f'e{i}.wav': 'edit' for i in range(4)}
        statuses.update({f'a{i}.wav': 'accept' for i in range(2)})
        statuses.update({f'w{i}.wav': 'weak' for i in range(4)})
        tally = ls.tally(statuses, seconds_of=lambda wav: 0.0)
        self.assertEqual(ls.share(tally.corrected, tally.labelled), 67)
        self.assertEqual(ls.share(tally.exact, tally.labelled), 33)

    def test_no_labelled_clip_means_no_share_and_no_division(self):
        tally = ls.tally({'w.wav': 'weak'}, seconds_of=lambda wav: 1.0)
        self.assertEqual(tally.labelled, 0)
        self.assertIsNone(ls.share(tally.corrected, tally.labelled))
        self.assertIsNone(ls.share(tally.exact, tally.labelled))
        self.assertEqual(tally.seconds, 0.0)

    def test_only_labelled_clips_add_audio(self):
        asked = []

        def length(wav):
            asked.append(wav)
            return 60.0

        tally = ls.tally({'a.wav': 'edit', 'b.wav': 'accept', 'c.wav': 'weak'}, seconds_of=length)
        self.assertEqual(sorted(asked), ['a.wav', 'b.wav'])
        self.assertEqual(tally.seconds, 120.0)


class LabelReading(Recordings):
    def test_reads_every_labelled_clip_not_only_the_listed_ones(self):
        # index.tsv lists nothing here; the label is still counted
        write_rows(self.tmp, 'corrections.jsonl', [{'wav': 'x.wav', 'action': 'accept'}])
        self.assertEqual(cpn.label_statuses(), {'x.wav': 'accept'})

    def test_last_row_per_clip_wins_and_weak_only_fills_gaps(self):
        write_rows(self.tmp, 'corrections.jsonl', [
            {'wav': 'a.wav', 'action': 'edit'},
            {'wav': 'a.wav', 'action': 'accept'},
            {'wav': 'b.wav', 'action': 'exclude'},
        ])
        write_rows(self.tmp, 'corrections-weak.jsonl', [
            {'wav': 'a.wav', 'action': 'weak'},
            {'wav': 'b.wav', 'action': 'accept'},
            {'wav': 'c.wav', 'action': 'weak'},
        ])
        self.assertEqual(cpn.label_statuses(),
                         {'a.wav': 'accept', 'b.wav': 'exclude', 'c.wav': 'weak'})


class Durations(Recordings):
    def test_wav_seconds_reads_the_header(self):
        write_clip(self.tmp, 'h.wav', 0.5)
        self.assertAlmostEqual(ls.wav_seconds(os.path.join(self.tmp, 'h.wav')), 0.5)

    def test_the_cache_is_per_file_name_so_a_second_ask_reads_nothing(self):
        reads = []
        cache = ls.DurationCache(locate=lambda wav: '/x/' + wav,
                                 read=lambda path: reads.append(path) or 2.0)
        self.assertEqual(cache.seconds('a.wav'), 2.0)
        self.assertEqual(cache.seconds('a.wav'), 2.0)
        self.assertEqual(reads, ['/x/a.wav'])

    def test_missing_audio_counts_zero_and_is_not_cached(self):
        found = {'path': None}
        cache = ls.DurationCache(locate=lambda wav: found['path'], read=lambda path: 3.0)
        self.assertEqual(cache.seconds('a.wav'), 0.0)
        found['path'] = '/x/a.wav'            # the audio turns up later
        self.assertEqual(cache.seconds('a.wav'), 3.0)

    def test_an_unreadable_header_counts_zero(self):
        with open(os.path.join(self.tmp, 'bad.wav'), 'wb') as f:
            f.write(b'not a wav file at all')
        cache = ls.DurationCache(locate=lambda wav: os.path.join(self.tmp, wav))
        self.assertEqual(cache.seconds('bad.wav'), 0.0)


class StatsWidget(Recordings):
    def make(self, **kwargs):
        kwargs.setdefault('debounce_ms', 0)
        stats = ls.LabelStats(self.state, **kwargs)
        self.addCleanup(stats.close)
        return stats

    def test_four_read_only_numbers_each_with_its_unit_and_no_focus(self):
        stats = self.make()
        for key in ('labelled', 'corrected', 'exact', 'total'):
            control = stats.control(key)
            self.assertTrue(control.isReadOnly(), key)
            self.assertEqual(control.focusPolicy(), Qt.NoFocus, key)
            self.assertTrue(stats.unit(key), key)

    def test_the_totals_come_from_the_background_read(self):
        write_clip(self.tmp, 'a.wav', 30)
        write_clip(self.tmp, 'b.wav', 10)
        write_clip(self.tmp, 'c.wav', 60)
        write_clip(self.tmp, 'd.wav', 600)
        write_rows(self.tmp, 'corrections.jsonl', [
            {'wav': 'a.wav', 'action': 'edit'},
            {'wav': 'b.wav', 'action': 'accept'},
            {'wav': 'c.wav', 'action': 'accept'},
        ])
        write_rows(self.tmp, 'corrections-weak.jsonl', [{'wav': 'd.wav', 'action': 'weak'}])
        stats = self.make()
        self.assertTrue(settle(lambda: stats.control('labelled').text() == '3'))
        self.assertEqual(stats.control('corrected').text(), '1')
        self.assertEqual(stats.control('exact').text(), '2')
        self.assertIn('33', stats.share_text('corrected'))   # 1 of 3 labelled
        self.assertIn('67', stats.share_text('exact'))       # 2 of 3 labelled
        self.assertEqual(stats.control('total').text(), '1.7')  # (30 + 10 + 60) s = 1.67 min, not d.wav

    def test_no_label_shows_a_dash_for_each_share(self):
        stats = self.make()
        self.assertTrue(settle(lambda: stats.control('labelled').text() == '0'))
        self.assertIn('—', stats.share_text('corrected'))
        self.assertIn('—', stats.share_text('exact'))
        self.assertEqual(stats.control('total').text(), '0.0')

    def test_a_label_recorded_elsewhere_updates_the_totals(self):
        write_clip(self.tmp, 'a.wav', 60)
        stats = self.make()
        self.assertTrue(settle(lambda: stats.control('labelled').text() == '0'))
        # the floating popup labels a clip: the same two calls the panel makes
        action = self.state.record('a.wav', 'draft', 'corrected text', False, False)
        self.state.set_label('a.wav', action, 'corrected text')
        self.assertTrue(settle(lambda: stats.control('labelled').text() == '1'))
        self.assertEqual(stats.control('corrected').text(), '1')
        self.assertEqual(stats.control('total').text(), '1.0')

    def test_the_reading_runs_on_a_worker_thread_never_the_gui_thread(self):
        where = []

        def read():
            where.append(threading.current_thread() is threading.main_thread())
            return cpn.label_statuses()

        def length(path):
            where.append(threading.current_thread() is threading.main_thread())
            return 1.0

        write_clip(self.tmp, 'a.wav', 1)
        write_rows(self.tmp, 'corrections.jsonl', [{'wav': 'a.wav', 'action': 'accept'}])
        stats = self.make(read=read, durations=ls.DurationCache(locate=lambda wav: os.path.join(self.tmp, wav), read=length))
        self.assertTrue(settle(lambda: stats.control('labelled').text() == '1'))
        self.assertTrue(where)
        self.assertEqual(where, [False, False])

    def test_a_burst_of_label_changes_is_read_once(self):
        reads = []
        self.make(read=lambda: reads.append(1) or {}, debounce_ms=50)
        self.assertTrue(settle(lambda: len(reads) == 1))
        reads.clear()
        for _ in range(5):
            self.state.labelChanged.emit('x.wav')
        settle(lambda: False, timeout=0.3)
        self.assertEqual(len(reads), 1)


def _configure_if_open(app, _real=theme.configure_fomantic):
    try:
        _real(app)
    except RuntimeError:
        pass        # already frozen by an earlier module's widget: keep its configuration


class ToolbarRow(Recordings):
    def setUp(self):
        super().setUp()
        # The real stylesheet and base font: sizes depend on them. The process is shared with other
        # test modules (a leftover base font moved test_rec_indicator_session's wrap by a pixel),
        # so what was there before is put back afterwards.
        self._saved = (APP.font(), APP.styleSheet(), APP.style().name())
        self.addCleanup(self._restore_app)
        # fomantic-qt's em size is frozen once any of its widgets exists, and an earlier module in
        # the same process may have built one: configure it only when that has not happened, so
        # this module passes alone and in any shard order.
        with mock.patch.object(theme, 'configure_fomantic', side_effect=_configure_if_open):
            theme.apply_theme(APP)
        self.page = CorrectionPage(self.state)
        self.addCleanup(self.page.close)

    def _restore_app(self):
        font, sheet, style = self._saved
        APP.setStyleSheet(sheet)
        APP.setFont(font)
        APP.setStyle(style)

    def show_at(self, width):
        self.page.resize(width, theme.px(60, 16))
        self.page.show()
        settle(lambda: False, timeout=0.2)

    def origin(self, widget):
        return widget.mapTo(self.page, QPoint(0, 0))

    def test_the_stats_sit_beside_the_button_while_the_row_is_wide(self):
        self.show_at(theme.px(100, 16))
        button, stats = self.page.popup_button, self.page.label_stats
        self.assertLess(self.origin(stats).y(), self.origin(button).y() + button.height())
        self.assertGreater(self.origin(stats).x(), self.origin(button).x() + button.width())

    def test_the_stats_wrap_to_their_own_row_when_the_row_is_narrow(self):
        button, stats = self.page.popup_button, self.page.label_stats
        self.show_at(button.sizeHint().width() + theme.px(1, 16))
        self.assertGreaterEqual(self.origin(stats).y(), self.origin(button).y() + button.height())
        self.assertEqual(self.origin(stats).x(), self.origin(button).x())
        # on its own row the stats stay inside the page: they wrap within the width they are given
        self.assertLessEqual(self.origin(stats).x() + stats.width(), self.page.width())

    def test_the_stats_never_make_the_page_wider_than_a_small_viewport(self):
        # ActionRowLayout gave the stats their full natural width (about 1,170 px in English), which
        # widened the whole page; the minimum must stay near the page's own minimum. Shown first:
        # the layouts compute their minimum only once the page has been polished.
        self.page.show()
        settle(lambda: False, timeout=0.2)
        self.assertLessEqual(self.page.minimumSizeHint().width(), theme.px(40, 16))


if __name__ == '__main__':
    unittest.main()
