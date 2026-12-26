# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
ui.activity_heatmap (#16): the dictation calendar of the 「狀態」 page -- 53 Monday-first week
columns, quartile levels, a metric button group, the tooltip, and a data read that happens on a
worker thread and only while the widget is visible.

Synthetic data only. Run:
  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_activity_heatmap
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QPoint, QRect, Qt  # noqa: E402
from PySide6.QtGui import QHelpEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from test_settings_widgets import patched_config  # noqa: E402
from whisperwriter.ui.widgets.buttons import ButtonGroup  # noqa: E402
from whisperwriter.ui.widgets.header import DividingHeader  # noqa: E402
from whisperwriter.ui import activity_heatmap as ah  # noqa: E402
from whisperwriter.ui import theme  # noqa: E402

TODAY = datetime.date(2026, 12, 7)          # a Monday
DAY = datetime.date(2026, 11, 3)            # a Tuesday
# Rounds of build/read/delete in the #116 probe: about 3 s; 1000 crashed 7/10 runs before the fix.
PROBE_ITERATIONS = 1000


def counters(words=0, utterances=0, tokens=0):
    return {'utterances': utterances, 'han_chars': words, 'latin_words': 0,
            'total_chars': words, 'whisper_tokens': tokens}


REAL_UI_STATE_PATH = ah.ui_state.app_paths.ui_state_path


def isolate_state(testcase):
    """Point the remembered metric at a temp file: a test never touches the user's own."""
    folder = tempfile.mkdtemp(prefix='wwheatmap')
    testcase.addCleanup(shutil.rmtree, folder, True)
    path = os.path.join(folder, 'ui-state.json')
    patch = mock.patch.object(ah.ui_state.app_paths, 'ui_state_path', return_value=path)
    patch.start()
    testcase.addCleanup(patch.stop)
    return path


def dispose(widget):
    widget.hide()
    widget.deleteLater()
    APP.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def pump(until, limit=300):
    for _ in range(limit):
        APP.processEvents()
        if until():
            return True
        threading.Event().wait(0.01)
    return until()


def painted_texts(widget):
    """(rectangle, text) of every drawText call a paint of `widget` makes, in paint order."""
    drawn = []

    class Recording(ah.QPainter):
        def drawText(self, *args):
            drawn.append((args[0], args[-1]))
            return super().drawText(*args)

    with mock.patch.object(ah, 'QPainter', Recording):
        widget.grab()
    return [(rect, text) for rect, text in drawn if isinstance(text, str)]


class Grid(unittest.TestCase):
    def test_365_days_fill_53_monday_first_columns(self):
        for offset in range(7):                       # every weekday of "today"
            today = TODAY + datetime.timedelta(days=offset)
            cells = {}
            for n in range(ah.DAYS):
                day = today - datetime.timedelta(days=n)
                cell = ah.cell_of(day, today)
                self.assertIsNotNone(cell, day)
                cells[day] = cell
            self.assertEqual(len(set(cells.values())), ah.DAYS)
            self.assertEqual(max(c for c, _r in cells.values()), ah.WEEKS - 1)
            self.assertEqual(min(c for c, _r in cells.values()), 0)
            self.assertEqual(cells[today][0], ah.WEEKS - 1)

    def test_rows_are_weekdays_with_monday_on_top(self):
        for n in range(ah.DAYS):
            day = TODAY - datetime.timedelta(days=n)
            self.assertEqual(ah.cell_of(day, TODAY)[1], day.weekday())

    def test_a_day_outside_the_year_has_no_cell_and_a_cell_outside_has_no_day(self):
        self.assertIsNone(ah.cell_of(TODAY + datetime.timedelta(days=1), TODAY))
        self.assertIsNone(ah.cell_of(TODAY - datetime.timedelta(days=ah.DAYS), TODAY))
        for today in (TODAY, TODAY + datetime.timedelta(days=3)):
            valid = [(c, r) for c in range(ah.WEEKS) for r in range(ah.ROWS)
                     if ah.day_of(c, r, today) is not None]
            self.assertEqual(len(valid), ah.DAYS)
            for c, r in valid:
                self.assertEqual(ah.cell_of(ah.day_of(c, r, today), today), (c, r))

    def test_the_first_partial_month_is_named_and_a_month_starts_a_label(self):
        labels = ah.month_labels(TODAY)
        self.assertEqual(labels[0], (0, 12))              # 2025-12-08 .. : December, partial
        self.assertEqual([m for _c, m in labels][:4], [12, 1, 2, 3])
        self.assertEqual(len({c for c, _m in labels}), len(labels))

    def test_overlapping_month_labels_are_dropped_older_first(self):
        labels = [(0, 'Dec'), (1, 'Jan'), (5, 'Feb')]
        kept = ah.visible_labels(labels, [20, 20, 20], step=10, gap=4)
        self.assertEqual([t for _c, t in kept], ['Jan', 'Feb'])      # Dec would run into Jan

    def test_a_label_that_would_leave_the_grid_is_dropped(self):
        labels = [(52, 'Dec')]
        self.assertEqual(ah.visible_labels(labels, [30], step=10, gap=4), [])
        self.assertEqual(ah.visible_labels([(50, 'Dec')], [30], step=10, gap=4), [(50, 'Dec')])


class Levels(unittest.TestCase):
    def test_thresholds_are_the_quartiles_of_the_active_days(self):
        values = [0, 0, 0] + list(range(1, 101))
        self.assertEqual(ah.thresholds(values), (26, 51, 76))

    def test_levels_follow_the_thresholds(self):
        bounds = (10, 20, 30)
        self.assertEqual([ah.level_of(v, bounds) for v in (0, -1, 1, 9, 10, 19, 20, 29, 30, 99)],
                         [0, 0, 1, 1, 2, 2, 3, 3, 4, 4])

    def test_a_lone_active_day_is_the_darkest_not_the_palest(self):
        self.assertEqual(ah.level_of(5, ah.thresholds([0, 0, 5])), 4)

    def test_a_little_dictation_still_shows_a_difference(self):
        values = [0] * 300 + [2, 4, 6, 8] * 10
        bounds = ah.thresholds(values)
        self.assertEqual({ah.level_of(v, bounds) for v in (2, 4, 6, 8)}, {1, 2, 3, 4})

    def test_no_active_day_means_every_cell_is_level_zero(self):
        bounds = ah.thresholds([0] * 365)
        self.assertEqual({ah.level_of(0, bounds)}, {0})

    def test_the_metrics(self):
        row = {'utterances': 3, 'han_chars': 10, 'latin_words': 4, 'total_chars': 99,
               'whisper_tokens': 21}
        self.assertEqual(ah.metric_value(row, 'words'), 14)         # Han characters + Latin words
        self.assertEqual(ah.metric_value(row, 'utterances'), 3)
        self.assertEqual(ah.metric_value(row, 'tokens'), 21)
        self.assertEqual(ah.metric_value(None, 'words'), 0)
        with self.assertRaises(ValueError):
            ah.metric_value(row, 'bytes')

    def test_five_colours_from_grey_to_primary(self):
        colours = ah.level_colours()
        self.assertEqual(len(colours), 5)
        self.assertEqual(colours[0].name().upper(), theme.HEATMAP_EMPTY)
        self.assertEqual(colours[4].name().upper(), theme.PRIMARY)
        lightness = [c.lightness() for c in colours[1:]]
        self.assertEqual(lightness, sorted(lightness, reverse=True))     # darker with more


class Widget(unittest.TestCase):
    def setUp(self):
        patched_config(self)
        self.state_path = isolate_state(self)
        self.heatmap = ah.ActivityHeatmap()
        self.addCleanup(dispose, self.heatmap)
        self.heatmap.grid.today = lambda: TODAY
        self.days = {
            DAY.isoformat(): counters(words=4677, utterances=167, tokens=5100),
            (DAY + datetime.timedelta(days=1)).isoformat(): counters(words=100, utterances=4, tokens=130),
            TODAY.isoformat(): counters(words=2000, utterances=60, tokens=2500),
        }
        self.heatmap.set_days(self.days, TODAY)

    def group(self):
        return self.heatmap.metric_group

    def test_there_is_no_title_summary_sentence_or_old_button_group(self):
        for gone in ('header', 'summary_label', 'metric_buttons', 'boxes'):
            self.assertFalse(hasattr(self.heatmap, gone), gone)
        self.assertEqual(self.heatmap.findChildren(DividingHeader), [])
        self.assertEqual(self.heatmap.findChildren(ButtonGroup), [self.group()])    # only the new one
        group = self.group()
        texts = [group.unit(key) for key in group.options()]
        self.assertEqual(sorted(texts), sorted(['字', '段', 'token']))      # the units, no sentence
        self.assertEqual(sorted(b.text() for b in self.group().buttons), ['231', '6,777', '7,730'])

    def test_the_grid_comes_first_then_the_labeled_buttons(self):
        layout = self.heatmap.layout()
        self.assertEqual([layout.itemAt(i).widget() for i in range(layout.count())],
                         [self.heatmap.grid, self.group()])

    def test_there_is_no_legend_any_more(self):
        """The 「少 ▢▢▢▢▢ 多」 legend is gone: its strings, its painting and its room in the height."""
        for gone in ('LESS', 'MORE'):
            self.assertFalse(hasattr(ah, gone), gone)
        self.assertFalse(hasattr(ah.HeatmapGrid, '_paint_legend'))
        self.assertFalse(hasattr(self.heatmap.grid.geometry_for(900), 'legend_top'))

    def test_the_grid_paints_no_legend_text(self):
        self.heatmap.resize(900, 500)
        self.heatmap.show()
        APP.processEvents()
        texts = [text for _rect, text in painted_texts(self.heatmap.grid)]
        self.assertIn('一', texts)                  # control: the recorder sees the weekday labels
        for gone in ('Less', 'More', '少', '多'):
            self.assertNotIn(gone, texts)

    def test_the_widget_ends_with_its_last_row_and_keeps_no_room_for_a_legend(self):
        """It ends with the last cell, or with the last row's label where that is taller
        (the label text box is centred on its row): never more than the two."""
        grid = self.heatmap.grid
        geometry = grid.geometry_for(900)
        last = max(row for row, _text in ah.ROW_LABELS)
        centre = geometry.cell_rect(0, last).center().y()
        ends = (geometry.cell_rect(0, ah.ROWS - 1).bottom(), centre + geometry.text_height / 2)
        height = grid.heightForWidth(900)
        self.assertGreaterEqual(height, max(ends) - 0.5)     # the cell may round down, the label not
        self.assertLess(height, max(ends) + 1)

    def test_every_row_label_is_painted_inside_the_widget_at_any_scale_and_language(self):
        """The 'Sun' label (English) was cut off at the bottom: its text box is taller than a
        cell and is centred on the last labelled row, which is the last row of the grid."""
        from i18n_support import back_to_source, use_language
        grid = self.heatmap.grid
        base_px = grid.fontInfo().pixelSize()
        try:
            for language in ('en', 'zh_TW'):
                if language == 'en':
                    back_to_source()
                else:
                    use_language('zh_TW')
                for scale in (1.0, 1.5):
                    with self.subTest(language=language, scale=scale):
                        font = self.heatmap.font()
                        font.setPixelSize(round(base_px * scale))
                        self.heatmap.setFont(font)          # the grid inherits it
                        self.heatmap.resize(900, 500)
                        self.heatmap.show()
                        APP.processEvents()
                        # the room the grid asks for at its width: a window taller than that
                        # only adds space below it
                        inside = QRect(0, 0, grid.width(), grid.heightForWidth(grid.width()))
                        drawn = painted_texts(grid)
                        for row, text in ah.ROW_LABELS:
                            shown = ah.tr(text)
                            rects = [rect for rect, painted in drawn if painted == shown]
                            self.assertEqual(len(rects), 1, shown)     # control: it was painted
                            self.assertGreaterEqual(rects[0].top(), inside.top(), shown)
                            self.assertLessEqual(rects[0].bottom(), inside.bottom() + 1, shown)
        finally:
            use_language('zh_TW')

    def test_the_row_labels_are_mon_wed_fri_and_sun_on_rows_0_2_4_6(self):
        self.assertEqual([row for row, _text in ah.ROW_LABELS], [0, 2, 4, 6])
        self.assertEqual([text for _row, text in ah.ROW_LABELS], ['Mon', 'Wed', 'Fri', 'Sun'])
        self.assertEqual([ah.tr(text) for _row, text in ah.ROW_LABELS], ['一', '三', '五', '日'])
        self.heatmap.resize(900, 500)
        self.heatmap.show()
        APP.processEvents()
        grid = self.heatmap.grid
        geometry = grid.geometry_for(grid.width())
        drawn = painted_texts(grid)
        for row, text in ((0, '一'), (2, '三'), (4, '五'), (6, '日')):
            rects = [rect for rect, painted in drawn if painted == text]
            self.assertEqual(len(rects), 1, text)
            centre = geometry.cell_rect(0, row).center().y()
            self.assertLess(abs(rects[0].center().y() - centre), 1.0, text)     # level with its row

    def test_the_buttons_show_the_365_day_totals_with_separators_and_a_unit_label(self):
        group = self.group()
        self.assertEqual([group.options()], [['words', 'utterances', 'tokens']])
        self.assertEqual([(group.text(k), group.unit(k)) for k in group.options()],
                         [('6,777', '字'), ('231', '段'), ('7,730', 'token')])

    def test_a_day_older_than_365_days_is_not_counted(self):
        old = (TODAY - datetime.timedelta(days=400)).isoformat()
        self.heatmap.set_days({**self.days, old: counters(words=9000, utterances=9, tokens=9000)}, TODAY)
        self.assertEqual((self.group().text('words'), self.group().text('utterances')), ('6,777', '231'))

    def test_no_data_shows_zeros(self):
        self.heatmap.set_days({}, TODAY)
        self.assertEqual([self.group().text(k) for k in self.group().options()], ['0', '0', '0'])

    def test_the_three_are_equal_columns(self):
        self.heatmap.resize(900, 500)
        self.heatmap.show()
        APP.processEvents()
        group = self.group()
        widths = {group.layout().itemAt(i).widget().width() for i in range(group.layout().count())}
        self.assertEqual(len(widths), 1, widths)
        self.assertGreater(widths.pop(), 100)

    def test_every_part_tooltip_carries_the_number_of_days_with_dictation(self):
        group = self.group()
        for part in (group, *group.buttons, *group.labels):
            self.assertEqual(part.toolTip(), '過去 365 天中有 3 天口述')

    def test_a_day_with_counters_but_no_dictation_is_not_a_day_with_dictation(self):
        self.heatmap.set_days({**self.days, '2026-10-01': counters(words=0, utterances=0)}, TODAY)
        self.assertEqual(self.group().toolTip(), '過去 365 天中有 3 天口述')

    def test_words_is_chosen_at_first_and_its_button_is_primary(self):
        self.assertEqual(self.heatmap.shown_metric(), 'words')
        self.assertEqual([self.group().button(k).variant for k in self.group().options()],
                         ['primary', 'default', 'default'])

    def test_clicking_a_button_colours_the_grid_by_its_metric_and_makes_it_primary(self):
        grid = self.heatmap.grid
        self.assertEqual(grid.value_on(DAY), 4677)
        for key, expected in (('utterances', 167), ('tokens', 5100), ('words', 4677)):
            QTest.mouseClick(self.group().button(key), Qt.LeftButton)
            self.assertEqual(self.heatmap.shown_metric(), key)
            self.assertEqual(grid.shown, key)
            self.assertEqual(grid.value_on(DAY), expected)
            self.assertEqual([k for k in self.group().options()
                              if self.group().button(k).variant == 'primary'], [key])

    def test_clicking_the_unit_label_chooses_too(self):
        self.heatmap.show()
        QTest.mouseClick(self.group().label('tokens'), Qt.LeftButton)
        self.assertEqual(self.heatmap.shown_metric(), 'tokens')

    def test_the_group_is_one_tab_stop_and_left_right_move_the_metric(self):
        self.heatmap.show()
        self.assertTrue(self.group().focusPolicy() & Qt.TabFocus)
        self.assertTrue(all(b.focusPolicy() == Qt.NoFocus for b in self.group().buttons))
        self.group().setFocus()
        QTest.keyClick(self.group(), Qt.Key_Right)
        self.assertEqual(self.heatmap.shown_metric(), 'utterances')
        QTest.keyClick(self.group(), Qt.Key_Right)
        self.assertEqual(self.heatmap.shown_metric(), 'tokens')
        QTest.keyClick(self.group(), Qt.Key_Right)
        self.assertEqual(self.heatmap.shown_metric(), 'tokens')           # the end stays
        QTest.keyClick(self.group(), Qt.Key_Left)
        self.assertEqual(self.heatmap.shown_metric(), 'utterances')
        for press in (Qt.Key_Return, Qt.Key_Space, Qt.Key_Enter):         # select the current one
            QTest.keyClick(self.group(), press)
            self.assertEqual(self.heatmap.shown_metric(), 'utterances')

    def test_choosing_a_metric_recolours_the_grid(self):
        self.heatmap.resize(900, 500)
        self.heatmap.show()
        APP.processEvents()
        # the busiest day by words is not the busiest by tokens: make the two rankings differ
        days = {DAY.isoformat(): counters(words=100, utterances=1, tokens=1),
                (DAY + datetime.timedelta(days=1)).isoformat(): counters(words=1, utterances=1, tokens=100)}
        self.heatmap.set_days(days, TODAY)
        grid = self.heatmap.grid
        geometry = grid.geometry_for(grid.width())

        def colour_of(day):
            centre = geometry.cell_rect(*ah.cell_of(day, TODAY)).center().toPoint()
            return grid.grab().toImage().pixelColor(centre)
        lone = colour_of(DAY + datetime.timedelta(days=1))
        QTest.mouseClick(self.group().button('tokens'), Qt.LeftButton)
        self.assertNotEqual(colour_of(DAY + datetime.timedelta(days=1)), lone)

    def test_select_metric_rejects_an_unknown_metric(self):
        with self.assertRaises(ValueError):
            self.heatmap.select_metric('bytes')

    def test_the_parts_show_a_pointing_hand(self):
        for part in (*self.group().buttons, *self.group().labels):
            self.assertEqual(part.cursor().shape(), Qt.PointingHandCursor)

    def test_the_tooltip_of_a_known_day_names_date_weekday_and_the_numbers(self):
        column, row = ah.cell_of(DAY, TODAY)
        self.assertEqual(self.heatmap.grid.tooltip_for(column, row),
                         '2026-11-03（週二）\n4,677 字・167 段・5,100 token')

    def test_the_tooltip_of_a_quiet_day_and_of_a_cell_outside_the_year(self):
        quiet = ah.cell_of(DAY - datetime.timedelta(days=1), TODAY)
        self.assertEqual(self.heatmap.grid.tooltip_for(*quiet), '2026-11-02（週一）\n沒有口述')
        self.assertIsNone(self.heatmap.grid.tooltip_for(ah.WEEKS - 1, 3))     # after today

    def test_the_tooltip_event_shows_a_popup_for_a_cell_and_none_between_cells(self):
        self.heatmap.resize(800, 400)
        self.heatmap.show()
        APP.processEvents()
        grid = self.heatmap.grid
        geometry = grid.geometry_for(grid.width())
        centre = geometry.cell_rect(*ah.cell_of(DAY, TODAY)).center().toPoint()
        # This pins the QToolTip fallback. Whether the Fomantic popup takes the tip depends on
        # whether an earlier test in the same process installed the app-wide popup controller,
        # so the popup path is switched off here to keep the test independent of test order
        # (it failed in a full-suite shard once that controller existed).
        with mock.patch.object(ah, 'show_tip', return_value=False), \
                mock.patch.object(ah.QToolTip, 'showText') as show, \
                mock.patch.object(ah.QToolTip, 'hideText') as hide:
            grid.event(QHelpEvent(QEvent.ToolTip, centre, grid.mapToGlobal(centre)))
            self.assertEqual(show.call_count, 1)
            self.assertIn('2026-11-03（週二）', show.call_args.args[1])
            self.assertIn('4,677 字', show.call_args.args[1])
            outside = QPoint(1, 1)
            grid.event(QHelpEvent(QEvent.ToolTip, outside, grid.mapToGlobal(outside)))
            self.assertEqual(show.call_count, 1)
            hide.assert_called_once_with()

    def test_a_cell_is_found_at_its_centre_and_not_in_the_gap(self):
        grid = self.heatmap.grid
        geometry = grid.geometry_for(800)
        rect = geometry.cell_rect(10, 3)
        self.assertEqual(geometry.cell_at(rect.center().x(), rect.center().y()), (10, 3))
        self.assertIsNone(geometry.cell_at(rect.right() + geometry.step * 0.1, rect.center().y()))
        self.assertIsNone(geometry.cell_at(0, 0))

    def test_the_grid_fits_the_width_it_is_given_and_grows_in_height_with_it(self):
        grid = self.heatmap.grid
        for width in (500, 700, 900, 1400):
            geometry = grid.geometry_for(width)
            self.assertLessEqual(geometry.left + ah.WEEKS * geometry.step, width + geometry.step)
        self.assertGreater(grid.heightForWidth(900), grid.heightForWidth(500))
        self.assertEqual(grid.heightForWidth(1400), grid.heightForWidth(2000))     # capped step

    def test_it_paints_without_error_and_the_hover_ring_follows_the_pointer(self):
        self.heatmap.resize(800, 400)
        self.heatmap.show()
        APP.processEvents()
        grid = self.heatmap.grid
        before = grid.grab().toImage()
        grid._hover = ah.cell_of(DAY, TODAY)
        grid.update()
        after = grid.grab().toImage()
        self.assertNotEqual(before, after)


class Remembered(unittest.TestCase):
    """#73 (user 2026-12-08): the chosen metric survives a restart. UI state in a small JSON in
    the user data dir (like the correction popup's position), not a setting in config.yaml."""

    def setUp(self):
        patched_config(self)
        self.state_path = isolate_state(self)

    def build(self):
        heatmap = ah.ActivityHeatmap()
        self.addCleanup(dispose, heatmap)
        return heatmap

    def state(self):
        with open(self.state_path, encoding='utf-8') as f:
            return json.load(f)

    def test_without_a_file_it_starts_with_words(self):
        self.assertFalse(os.path.exists(self.state_path))
        heatmap = self.build()
        self.assertEqual((heatmap.shown_metric(), heatmap.metric_group.value()), ('words', 'words'))
        self.assertFalse(os.path.exists(self.state_path))         # building writes nothing

    def test_a_choice_is_saved_when_it_changes_and_restored_on_the_next_build(self):
        heatmap = self.build()
        QTest.mouseClick(heatmap.metric_group.button('tokens'), Qt.LeftButton)
        self.assertEqual(self.state(), {'heatmap_metric': 'tokens'})
        again = self.build()
        self.assertEqual((again.shown_metric(), again.metric_group.value()), ('tokens', 'tokens'))
        self.assertEqual(again.grid.shown, 'tokens')
        self.assertEqual([again.metric_group.button(k).variant for k in again.metric_group.options()],
                         ['default', 'default', 'primary'])

    def test_every_change_is_saved_not_only_the_first(self):
        heatmap = self.build()
        for key in ('utterances', 'tokens', 'words', 'utterances'):
            heatmap.metric_group.set_value(key)
            self.assertEqual(self.state()['heatmap_metric'], key)

    def test_the_keyboard_choice_is_saved_too(self):
        heatmap = self.build()
        heatmap.show()
        heatmap.metric_group.setFocus()
        QTest.keyClick(heatmap.metric_group, Qt.Key_Right)
        self.assertEqual(self.state(), {'heatmap_metric': 'utterances'})

    def test_an_invalid_stored_value_falls_back_to_words(self):
        for stored in ('bytes', '', None, 3, ['tokens'], {'a': 1}):
            with open(self.state_path, 'w', encoding='utf-8') as f:
                json.dump({'heatmap_metric': stored}, f)
            heatmap = self.build()
            self.assertEqual(heatmap.shown_metric(), 'words', stored)
            self.assertEqual(heatmap.metric_group.value(), 'words', stored)

    def test_a_broken_or_foreign_file_falls_back_to_words_and_is_overwritten_by_a_choice(self):
        for text in ('', '{not json', '[1, 2]', '"tokens"', 'null'):
            with open(self.state_path, 'w', encoding='utf-8') as f:
                f.write(text)
            heatmap = self.build()
            self.assertEqual(heatmap.shown_metric(), 'words', text)
            heatmap.metric_group.set_value('utterances')
            self.assertEqual(self.state(), {'heatmap_metric': 'utterances'}, text)

    def test_other_keys_of_the_file_are_kept(self):
        with open(self.state_path, 'w', encoding='utf-8') as f:
            json.dump({'other': 5, 'heatmap_metric': 'words'}, f)
        self.build().metric_group.set_value('tokens')
        self.assertEqual(self.state(), {'other': 5, 'heatmap_metric': 'tokens'})

    def test_a_folder_that_cannot_be_written_never_breaks_the_page(self):
        blocked = os.path.join(os.path.dirname(self.state_path), 'file')
        with open(blocked, 'w', encoding='utf-8') as f:
            f.write('x')
        with mock.patch.object(ah.ui_state.app_paths, 'ui_state_path',
                               return_value=os.path.join(blocked, 'ui-state.json')):
            heatmap = self.build()
            heatmap.metric_group.set_value('tokens')              # the write fails quietly
            self.assertEqual(heatmap.shown_metric(), 'tokens')

    def test_the_file_lives_in_the_user_data_dir_not_in_the_configuration(self):
        real = REAL_UI_STATE_PATH({'APPDATA': '/appdata'})     # the function, not the isolated mock
        self.assertEqual(os.path.basename(real), 'ui-state.json')
        self.assertTrue(real.startswith(os.path.join('/appdata', 'Whisper')), real)
        self.assertNotIn('config.yaml', real)


class Refresh(unittest.TestCase):
    def setUp(self):
        patched_config(self)
        self.state_path = isolate_state(self)
        self.heatmap = ah.ActivityHeatmap()
        self.addCleanup(dispose, self.heatmap)
        self.heatmap.grid.today = lambda: TODAY
        self.calls = []
        self.threads = []

        def source():
            self.calls.append(1)
            self.threads.append(threading.current_thread())
            return {DAY.isoformat(): counters(words=500, utterances=3, tokens=600)}
        self.source = source

    def test_nothing_is_read_while_the_widget_is_not_visible(self):
        self.heatmap.set_source(self.source)
        self.assertFalse(self.heatmap.isVisible())
        self.assertFalse(self.heatmap.refresh())
        APP.processEvents()
        self.assertEqual(self.calls, [])

    def test_showing_it_reads_once_on_a_worker_thread_and_shows_the_result(self):
        self.heatmap.set_source(self.source)
        self.heatmap.show()
        self.assertTrue(pump(lambda: self.calls))
        self.assertNotEqual(self.threads[0], threading.main_thread())
        self.assertTrue(pump(lambda: self.heatmap.grid.days))
        self.assertEqual(self.heatmap.grid.value_on(DAY), 500)

    def test_hiding_it_stops_the_reads_again(self):
        self.heatmap.set_source(self.source)
        self.heatmap.show()
        pump(lambda: self.calls)
        pump(lambda: not self.heatmap._reading.locked())
        self.heatmap.hide()
        count = len(self.calls)
        self.assertFalse(self.heatmap.refresh())
        APP.processEvents()
        self.assertEqual(len(self.calls), count)

    def test_a_request_during_a_read_is_dropped(self):
        release = threading.Event()

        def slow():
            self.calls.append(1)
            release.wait(5)
            return {}
        self.heatmap.set_source(slow)
        self.heatmap.show()
        self.assertTrue(pump(lambda: self.calls))
        self.assertFalse(self.heatmap.refresh())
        release.set()
        self.assertTrue(pump(lambda: not self.heatmap._reading.locked()))
        self.assertEqual(len(self.calls), 1)

    def test_a_failing_source_leaves_the_data_alone(self):
        def broken():
            self.calls.append(1)
            raise OSError('gone')
        self.heatmap.set_days({DAY.isoformat(): counters(words=7, utterances=1)}, TODAY)
        self.heatmap.set_source(broken)
        self.heatmap.show()
        self.assertTrue(pump(lambda: self.calls))
        pump(lambda: not self.heatmap._reading.locked())
        APP.processEvents()
        self.assertEqual(self.heatmap.grid.value_on(DAY), 7)

    def test_the_worker_never_emits_a_signal_of_the_widget(self):
        # #116: the read goes out through the relay, an object the worker keeps alive; a signal
        # of the widget itself was emitted while the GUI thread could delete the widget.
        emitted_by = []

        def spy(days):
            emitted_by.append(threading.current_thread())
        self.heatmap._relay.ready.connect(spy, Qt.DirectConnection)
        self.heatmap.set_source(self.source)
        self.heatmap.show()
        self.assertTrue(pump(lambda: self.heatmap.grid.days))
        self.assertEqual(len(emitted_by), 1)
        self.assertNotEqual(emitted_by[0], threading.main_thread(), 'sent from the worker')
        self.assertIsNone(self.heatmap._relay.parent(), 'not deleted with the widget')
        self.assertFalse(hasattr(ah.ActivityHeatmap, 'loaded'), 'no signal of the widget is left')

    def test_a_read_that_ends_after_the_widget_is_gone_is_dropped(self):
        release = threading.Event()
        finished = threading.Event()

        def slow():
            self.calls.append(1)
            release.wait(5)
            return {DAY.isoformat(): counters(words=9, utterances=1)}
        heatmap = ah.ActivityHeatmap()
        heatmap.grid.today = lambda: TODAY
        heatmap.set_source(slow)
        heatmap.show()
        self.assertTrue(pump(lambda: self.calls))
        heatmap._executor.submit(finished.set)      # queued behind the read
        dispose(heatmap)
        release.set()
        self.assertTrue(finished.wait(5), 'the worker finished the read')
        for _ in range(5):
            APP.processEvents()                     # no delivery to the deleted widget

    def test_deleting_it_while_a_read_is_delivered_never_crashes(self):
        """#116, core 2602666: SIGSEGV in QMetaObject::metacall on the thread `heatmap_0`. A
        child process deletes the widget while its read is delivered, many times on one CPU (see
        tests/fixtures/heatmap_emit_probe.py). Before the fix 7 of 10 such runs crashed
        (2026-12-14, PySide6 6.12, Python 3.14), so this catches a regression most times, not
        every time; after it 0 of 10 (and 0 of 10 at 300 rounds, against 5 of 10 before)."""
        probe = os.path.join(REPO, 'tests', 'fixtures', 'heatmap_emit_probe.py')
        done = subprocess.run([sys.executable, '-I', '-X', 'faulthandler', probe, REPO,
                               str(PROBE_ITERATIONS)],
                              env=dict(os.environ, QT_QPA_PLATFORM='offscreen'),
                              capture_output=True, text=True, timeout=600)
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        self.assertIn(f'survived {PROBE_ITERATIONS}', done.stdout)


class Centring(unittest.TestCase):
    """#121: in a wider container the calendar keeps its own size and sits in the middle; in a
    narrower one it fills the width, as it always did. The totals under it are not moved."""

    def setUp(self):
        patched_config(self)
        self.state_path = isolate_state(self)
        self.heatmap = ah.ActivityHeatmap()
        self.addCleanup(dispose, self.heatmap)
        self.heatmap.grid.today = lambda: TODAY
        self.heatmap.set_days({}, TODAY)

    def shown(self, width):
        self.heatmap.resize(width, 400)
        self.heatmap.show()
        APP.processEvents()
        return self.heatmap.grid.geometry()

    def test_wider_than_the_calendar_it_keeps_its_size_and_is_centred_within_a_pixel(self):
        for width in (700, 1000, 1400):
            with self.subTest(width=width):
                geometry = self.shown(width)
                self.assertLess(geometry.width(), self.heatmap.width())    # control: not full width
                self.assertEqual(geometry.width(), self.heatmap.grid.sizeHint().width())
                left = geometry.left()
                right = self.heatmap.width() - (geometry.left() + geometry.width())
                self.assertGreater(left, 0)           # control: it is inside the container
                self.assertLessEqual(abs(left - right), 1)

    def test_narrower_than_the_calendar_it_still_fills_the_width(self):
        """Measured before #121: at 500 px the grid is at x 0 and 500 px wide, the totals too."""
        self.assertGreater(self.heatmap.grid.sizeHint().width(), 500)   # control: narrower than it
        geometry = self.shown(500)
        self.assertEqual((geometry.left(), geometry.width()), (0, 500))
        self.assertEqual((self.heatmap.metric_group.x(), self.heatmap.metric_group.width()), (0, 500))
        grid = self.heatmap.grid
        self.assertAlmostEqual(grid.geometry_for(500).step,
                               (500 - grid.geometry_for(500).left) / ah.WEEKS)


class OnTheStatusPage(unittest.TestCase):
    def setUp(self):
        patched_config(self)
        self.state_path = isolate_state(self)
        from whisperwriter.ui import status_page as sp
        self.page = sp.StatusPage()
        self.addCleanup(dispose, self.page)

    def order(self):
        layout = self.page.layout()
        return [layout.itemAt(i).widget() or layout.itemAt(i).layout() for i in range(layout.count())]

    def test_it_sits_after_the_notices_and_before_the_tables(self):
        """#73: notices (only shown on problems) -> heatmap -> facts table -> memory section."""
        page, order = self.page, self.order()
        notices = [page.reloading_message, page.failure_message, page.no_model_message,
                   page.review_message, page.path_message]
        for notice in notices:
            self.assertLess(order.index(notice), order.index(page.heatmap), notice)
        self.assertEqual([order.index(w) for w in (page.heatmap, page.table, page.memory_header,
                                                   page.memory_table)],
                         sorted(order.index(w) for w in (page.heatmap, page.table,
                                                         page.memory_header, page.memory_table)))

    def test_nothing_sits_between_the_logo_and_the_heatmap_when_there_is_no_problem(self):
        from whisperwriter.ui import app_window as aw
        aw.add_logo(self.page)
        order = self.order()
        self.assertIsInstance(order[0], aw.LogoBanner)
        self.page.show()
        APP.processEvents()
        shown = [w for w in order[:order.index(self.page.heatmap)]
                 if hasattr(w, 'isVisible') and w.isVisible()]
        self.assertEqual([type(w).__name__ for w in shown], ['LogoBanner'])

    def test_the_page_has_no_dictation_activity_heading_any_more(self):
        from whisperwriter.ui.widgets.header import DividingHeader
        self.assertEqual([h.text() for h in self.page.findChildren(DividingHeader)
                          if '口述' in h.text()], [])

    def test_the_page_timer_refreshes_it_only_while_the_page_is_shown(self):
        calls = []
        self.page.set_activity_source(lambda: calls.append(1) or {})
        self.page.timer.timeout.emit()              # a tick while hidden: the window is not shown
        APP.processEvents()
        self.assertEqual(calls, [])
        self.page.show()
        self.assertTrue(pump(lambda: calls))


if __name__ == '__main__':
    unittest.main()
