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

from PySide6.QtCore import QPoint, QSize, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QStyle, QStyleOptionFrame  # noqa: E402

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


class StatsCase(Recordings):
    def make(self, **kwargs):
        kwargs.setdefault('debounce_ms', 0)
        stats = ls.LabelStats(self.state, **kwargs)
        self.addCleanup(stats.close)
        return stats


class StatsWidget(StatsCase):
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


def apply_real_theme(case):
    """The real stylesheet and base font for a test case: sizes depend on them. The process is
    shared with other test modules (a leftover base font moved test_rec_indicator_session's wrap by
    a pixel), so what was there before is put back afterwards."""
    saved = (APP.font(), APP.styleSheet(), APP.style().name())

    def restore():
        font, sheet, style = saved
        APP.setStyleSheet(sheet)
        APP.setFont(font)
        APP.setStyle(style)

    case.addCleanup(restore)
    # fomantic-qt's em size is frozen once any of its widgets exists, and an earlier module in
    # the same process may have built one: configure it only when that has not happened, so
    # this module passes alone and in any shard order.
    with mock.patch.object(theme, 'configure_fomantic', side_effect=_configure_if_open):
        theme.apply_theme(APP)


class ToolbarRow(Recordings):
    def setUp(self):
        super().setUp()
        apply_real_theme(self)
        self.page = CorrectionPage(self.state)
        self.addCleanup(self.page.close)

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

    def test_beside_the_button_the_stats_take_all_the_spare_width_and_stay_on_one_line(self):
        # The row's trailing stretch once took half the spare width, so the four statistics wrapped
        # onto two lines on a 1600 px page although they fitted on one (maintainer, 2026-12-14).
        button, stats = self.page.popup_button, self.page.label_stats
        wide = button.sizeHint().width() + stats.sizeHint().width() + theme.px(4, 16)
        self.show_at(wide)
        one_line = max(child.height() for child in stats.findChildren(QLineEdit))
        self.assertGreater(self.origin(stats).x(), self.origin(button).x() + button.width())
        self.assertLess(stats.height(), 2 * one_line,
                        'the statistics wrapped although the row had room for them on one line')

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


class Lengths:
    """Stands in for DurationCache: every labelled clip lasts `seconds`."""

    def __init__(self, seconds):
        self._seconds = seconds

    def seconds(self, wav):
        return self._seconds


def long_statuses():
    """12,345 labelled clips: 1,234 edit (corrected) and 11,111 accept (exactly right)."""
    statuses = {f'e{i}.wav': 'edit' for i in range(1234)}
    statuses.update({f'a{i}.wav': 'accept' for i in range(11111)})
    return statuses


def scaled_font(widget, factor):
    """The widget's font with its point size multiplied by `factor`."""
    font = QFont(widget.font())
    font.setPointSizeF(font.pointSizeF() * factor)
    return font


KEYS = ('labelled', 'corrected', 'exact', 'total')
# (key, Phosphor icon name, colour token, zh-TW title): the two coloured icons are the history
# list's, the two others neutral grey.
ICON_CASES = (
    ('labelled', 'tag', theme.GREY, '已標註'),
    ('corrected', 'pencil-simple', theme.BLUE, '修正過'),
    ('exact', 'check-circle', theme.GREEN, '完全正確'),
    ('total', 'clock', theme.GREY, '錄音總長'),
)


class NumberBoxes(StatsCase):
    """The number box is as wide as its text (#105): five-digit values are not clipped, at scale 1.0
    and at 1.5 (QT_SCALE_FACTOR is read when the application starts, so the base font is scaled).
    The real stylesheet is applied: without it the box's padding is not there to clip the text."""

    def setUp(self):
        super().setUp()
        apply_real_theme(self)

    def long_stats(self, factor=1.0):
        stats = self.make(read=long_statuses, durations=Lengths(599994 / 12345))
        if factor != 1.0:
            # Each number box has its own font (the theme sets it), so the box's text is scaled
            # too, not only the row's: that is the text a 1.5 screen draws at a logical size.
            for control in [stats.control(key) for key in KEYS]:
                control.setFont(scaled_font(control, factor))
            stats.setFont(scaled_font(stats, factor))
        stats.resize(theme.px(100, 16), theme.px(6, 16))
        stats.show()
        self.assertTrue(settle(lambda: stats.control('total').text() == '9,999.9'))
        return stats

    def assert_text_fits(self, stats, key):
        control = stats.control(key)
        text = control.text()
        advance = control.fontMetrics().horizontalAdvance(text)
        # Weak on its own: QLineEdit's contentsRect is the whole box, the style's frame, border and
        # padding are not taken off it, so a clipped text passes this line.
        self.assertLessEqual(advance, control.contentsRect().width(), key)
        # The style's text rect (SE_LineEditContents) is what the text is drawn into.
        option = QStyleOptionFrame()
        option.initFrom(control)
        option.rect = control.rect()
        option.lineWidth = control.style().pixelMetric(QStyle.PM_DefaultFrameWidth, option, control)
        text_rect = control.style().subElementRect(QStyle.SubElement.SE_LineEditContents, option,
                                                   control)
        self.assertLessEqual(advance + 2 * ls.TEXT_MARGIN_PX, text_rect.width(),
                             f'{key}: {text!r} does not fit a box {control.width()} px wide')

    def test_long_values_are_not_clipped_at_scale_1_0(self):
        stats = self.long_stats()
        self.assertEqual([stats.control(key).text() for key in KEYS],
                         ['12,345', '1,234', '11,111', '9,999.9'])
        for key in KEYS:
            self.assert_text_fits(stats, key)

    def test_long_values_are_not_clipped_at_scale_1_5(self):
        stats = self.long_stats(factor=1.5)
        self.assertEqual([stats.control(key).text() for key in KEYS],
                         ['12,345', '1,234', '11,111', '9,999.9'])
        for key in KEYS:
            self.assert_text_fits(stats, key)

    def test_the_row_gives_each_box_and_unit_its_size_hint(self):
        # Measured before the fix: a 197 px item was placed at 172 px and its unit label squeezed.
        stats = self.long_stats()
        for key in KEYS:
            labeled = stats.labeled(key)
            self.assertGreaterEqual(labeled.width(), labeled.sizeHint().width(), key)
            self.assertGreaterEqual(labeled.label.width(), labeled.label.sizeHint().width(), key)


class StatIcons(StatsCase):
    """Each title is an icon (#105): the list's icons in the list's colours, and the full title as
    the tooltip and accessible name of the icon and of the number."""

    def setUp(self):
        super().setUp()
        apply_real_theme(self)

    def test_each_stat_shows_its_icon_name_and_colour(self):
        stats = self.make()
        for key, name, colour, _title in ICON_CASES:
            self.assertEqual(stats.icon_name(key), name, key)
            self.assertEqual(stats.icon_colour(key), colour, key)
            image = stats.icon(key).pixmap().toImage().convertToFormat(QImage.Format.Format_ARGB32)
            target = QColor(colour)
            visible = [image.pixelColor(x, y) for x in range(image.width())
                       for y in range(image.height()) if image.pixelColor(x, y).alpha() > 0]
            self.assertGreater(len(visible), 20, f'{key}: the icon is blank')
            # Edge pixels are premultiplied, so unpremultiplying them amplifies the rounding (a pixel
            # of alpha 10 can be off by 9): the colour is checked where the coverage is at least half,
            # where the error is at most a unit. The strokes are thinner than a pixel at this size, so
            # no pixel need be fully opaque.
            covered = [p for p in visible if p.alpha() >= 128]
            self.assertTrue(covered, f'{key}: no pixel with half coverage')
            for pixel in covered:
                for channel, value in ((pixel.red(), target.red()), (pixel.green(), target.green()),
                                       (pixel.blue(), target.blue())):
                    self.assertLessEqual(abs(channel - value), 2,
                                         f'{key}: {pixel.name()} (alpha {pixel.alpha()}) is not {colour}')

    def test_the_coloured_icons_equal_the_history_lists_icons(self):
        stats = self.make()
        side = stats.fontMetrics().lineSpacing()
        ratio = stats.devicePixelRatioF()
        for key, action in (('corrected', 'edit'), ('exact', 'accept')):
            expected = cpn.status_icon(action, side, ratio).pixmap(QSize(side, side))
            actual = stats.icon(key).pixmap()
            self.assertEqual(actual.toImage().convertToFormat(QImage.Format.Format_ARGB32),
                             expected.toImage().convertToFormat(QImage.Format.Format_ARGB32), key)

    def test_each_icon_is_one_line_of_the_toolbar_text_tall(self):
        stats = self.make()
        for key, _name, _colour, _title in ICON_CASES:
            pixmap = stats.icon(key).pixmap()
            self.assertEqual(pixmap.height() / pixmap.devicePixelRatio(),
                             stats.fontMetrics().lineSpacing(), key)

    def test_the_full_title_is_the_tooltip_and_accessible_name_of_icon_and_number(self):
        stats = self.make()
        for key, _name, _colour, title in ICON_CASES:
            for widget in (stats.icon(key), stats.control(key)):
                self.assertEqual(widget.toolTip(), title, key)
                self.assertEqual(widget.accessibleName(), title, key)

    def test_no_label_shows_a_title_text_any_more(self):
        stats = self.make()
        texts = {label.text() for label in stats.findChildren(QLabel)}
        for old in ('Labelled', 'Corrected', 'Exactly right', 'Total audio',
                    '已標註', '修正過', '完全正確', '錄音總長'):
            self.assertNotIn(old, texts)


if __name__ == '__main__':
    unittest.main()
