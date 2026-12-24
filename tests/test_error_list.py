# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The 診斷 page's 「最近的錯誤」 as Model/View (#110): `recent_errors.ErrorsModel` over the log's
entries, `error_list.ErrorListView` + `ErrorDelegate` painting the Fomantic `ui compact celled
striped selectable table`. Only the rows on screen are painted, and opening or closing one row
re-measures that row alone and creates no widget. The block around them (title, buttons, the
dev menu) is tests/test_recent_errors.py.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_error_list
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())

from PySide6.QtCore import QModelIndex, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import error_log  # noqa: E402
from whisperwriter.ui import error_list, recent_errors  # noqa: E402
from whisperwriter.ui.widgets.widget_lists import all_widgets  # noqa: E402
from test_recent_errors import OOM, ORDINAL, Base  # noqa: E402


class ModelBase(Base):
    def model(self):
        model = recent_errors.ErrorsModel()
        self.addCleanup(model.deleteLater)
        model.set_entries(self.log.entries())
        return model

    def watch(self, model):
        """The signals the model sends from now on, as (name, first, last) tuples."""
        seen = []
        model.rowsInserted.connect(lambda _p, a, b: seen.append(('inserted', a, b)))
        model.rowsRemoved.connect(lambda _p, a, b: seen.append(('removed', a, b)))
        model.modelReset.connect(lambda: seen.append(('reset',)))
        model.dataChanged.connect(lambda a, b, *_: seen.append(('changed', a.row(), b.row())))
        return seen


class Rows(ModelBase):
    def test_a_model_has_a_row_per_entry_newest_first(self):
        self.blow(RuntimeError('first'))
        self.blow(RuntimeError(OOM))
        model = self.model()
        self.assertEqual(model.rowCount(), 2)
        self.assertEqual(model.index(0).data(error_list.CATEGORY_ROLE), 'GPU')
        self.assertEqual(model.index(1).data(error_list.CATEGORY_ROLE), '轉寫')

    def test_a_row_carries_the_time_the_category_and_the_plain_line(self):
        self.blow(RuntimeError(ORDINAL))
        index = self.model().index(0)
        self.assertEqual(index.data(error_list.TIME_ROLE), '2026-12-11 10:00:00')
        self.assertEqual(index.data(error_list.CATEGORY_ROLE), 'GPU')
        self.assertIn('GPU 無法使用', index.data(error_list.SUMMARY_ROLE))
        self.assertEqual(index.data(Qt.DisplayRole), index.data(error_list.SUMMARY_ROLE))

    def test_a_row_outside_the_list_has_no_data(self):
        self.blow(RuntimeError(OOM))
        model = self.model()
        self.assertIsNone(model.index(5).data(error_list.TIME_ROLE))
        self.assertEqual(model.rowCount(QModelIndex()), 1)

    def test_a_new_failure_is_inserted_on_top_and_nothing_else_is_reset(self):
        self.blow(RuntimeError('first'))
        model = self.model()
        seen = self.watch(model)
        self.blow(RuntimeError(OOM))
        model.set_entries(self.log.entries())
        self.assertEqual(seen, [('inserted', 0, 0)])
        self.assertEqual(model.rowCount(), 2)
        self.assertEqual(model.index(0).data(error_list.CATEGORY_ROLE), 'GPU')

    def test_a_full_list_drops_its_oldest_row_as_a_new_one_comes(self):
        for number in range(error_log.LIMIT):
            self.blow(RuntimeError(f'failure {number}'))
        model = self.model()
        seen = self.watch(model)
        self.blow(RuntimeError(OOM))
        model.set_entries(self.log.entries())
        self.assertEqual(seen, [('removed', error_log.LIMIT - 1, error_log.LIMIT - 1),
                                ('inserted', 0, 0)])
        self.assertEqual(model.rowCount(), error_log.LIMIT)

    def test_the_same_list_changes_nothing(self):
        for number in range(3):
            self.blow(RuntimeError(f'failure {number}'))
        model = self.model()
        seen = self.watch(model)
        model.set_entries(self.log.entries())
        model.set_entries(self.log.entries())
        self.assertEqual(seen, [])

    def test_an_emptied_list_resets_the_model(self):
        self.blow(RuntimeError(OOM))
        model = self.model()
        seen = self.watch(model)
        self.log.clear()
        model.set_entries(self.log.entries())
        self.assertEqual(seen, [('reset',)])
        self.assertEqual(model.rowCount(), 0)

    def test_a_list_that_is_not_the_old_one_with_news_on_top_resets_it(self):
        self.blow(RuntimeError('first'))
        model = self.model()
        seen = self.watch(model)
        model.set_entries([dict(entry, message='another') for entry in self.log.entries()])
        self.assertEqual(seen, [('reset',)])

    def test_a_cpu_retry_is_marked_as_one(self):
        self.blow(RuntimeError(OOM), fallback='cpu')
        self.assertIn('已改用 CPU', self.model().index(0).data(error_list.SUMMARY_ROLE))


def blended(css, over='#FFFFFF'):
    """The colour of the token `css` painted over `over` (what a pixel of a row shows)."""
    from whisperwriter.ui.widgets.colour import qcolor
    top, below = qcolor(css), qcolor(over)
    alpha = top.alphaF()
    return tuple(round(t * alpha + b * (1 - alpha))
                 for t, b in ((top.red(), below.red()), (top.green(), below.green()),
                              (top.blue(), below.blue())))


class ViewBase(Base):
    def shown(self, count=3, width=720):
        """A shown block over `count` failures, laid out at `width`."""
        for number in range(count):
            self.blow(RuntimeError(f'failure {number}'))
        block = recent_errors.RecentErrorsBlock(log=self.log, dev_mode=False)
        self.addCleanup(block.deleteLater)
        self.addCleanup(block.hide)
        block.resize(width, 900)
        block.show()
        block.refresh()
        self.settle()
        return block

    @staticmethod
    def settle():
        for _ in range(5):
            APP.processEvents()

    @staticmethod
    def pixel(block, row, dx, dy):
        """(r, g, b) of the pixel `dx`, `dy` from the top left of `row`."""
        image = block.view.viewport().grab().toImage()
        rect = block.view.row_rect(row)
        colour = image.pixelColor(rect.left() + dx, rect.top() + dy)
        return colour.red(), colour.green(), colour.blue()

    def close(self, got, want, tolerance=2):
        self.assertTrue(all(abs(a - b) <= tolerance for a, b in zip(got, want)), f'{got} != {want}')


class Painting(ViewBase):
    def test_every_second_row_is_striped_and_the_others_are_plain(self):
        from whisperwriter.ui import theme
        block = self.shown(3)
        self.close(self.pixel(block, 0, 3, 4), (255, 255, 255))
        self.close(self.pixel(block, 1, 3, 4), blended(theme.TABLE_STRIPE))
        self.close(self.pixel(block, 2, 3, 4), (255, 255, 255))

    def test_the_pointer_over_a_row_highlights_all_of_it_and_only_it(self):
        from PySide6.QtTest import QTest
        from whisperwriter.ui import theme
        block = self.shown(3)
        view = block.view
        rect = view.row_rect(0)
        QTest.mouseMove(view.viewport(), rect.center())
        self.settle()
        hover = blended(theme.ROW_HOVER)
        columns = view.delegate().columns(rect.width())
        for edge in columns[:4]:        # every column of the row, the buttons' too
            self.close(self.pixel(block, 0, edge + 3, 4), hover)
        self.close(self.pixel(block, 1, 3, 4), blended(theme.TABLE_STRIPE))
        QTest.mouseMove(view.viewport(), view.row_rect(1).center())
        self.settle()
        self.close(self.pixel(block, 0, 3, 4), (255, 255, 255))
        self.close(self.pixel(block, 1, 3, 4), hover)

    def test_the_rows_are_divided_and_the_header_has_its_own_grey(self):
        from whisperwriter.ui import theme
        block = self.shown(2)
        self.close(self.pixel(block, 1, 3, 0), blended(theme.TABLE_ROW_BORDER, blended_stripe()), 3)
        header = block.table.header.grab().toImage().pixelColor(5, 3)
        self.close((header.red(), header.green(), header.blue()),
                   blended(theme.TABLE_HEADER_BACKGROUND))
        self.assertEqual(block.header_titles(), ['時間', '類別', '發生了什麼', ''])

    def test_the_header_is_at_the_columns_of_the_list(self):
        block = self.shown(2)
        self.assertEqual(block.table.header._edges,
                         block.view.delegate().columns(block.view.viewport().width()))

    def test_the_list_holds_no_widget_per_row(self):
        empty = self.shown(0)
        base = len(all_widgets())
        self.assertEqual(empty.row_count(), 0)
        self.log = error_log.ErrorLog(os.path.join(self.dir.name, 'full.json'),
                                      wall=lambda: '2026-12-11T10:00:00')
        for number in range(error_log.LIMIT):
            self.blow(RuntimeError(f'failure {number}'))
        before = len(all_widgets())
        full = self.shown(0)
        full.refresh()
        self.assertEqual(full.row_count(), error_log.LIMIT)
        grown = len(all_widgets()) - before - base
        self.assertLess(grown, 40, 'a block of 50 rows made as many widgets as a row of widgets would')

    def test_only_the_rows_on_screen_are_painted(self):
        from PySide6.QtWidgets import QApplication, QScrollArea
        for number in range(error_log.LIMIT):
            self.blow(RuntimeError(f'failure {number}'))
        block = recent_errors.RecentErrorsBlock(log=self.log, dev_mode=False)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(block)
        self.addCleanup(area.deleteLater)
        self.addCleanup(area.hide)
        area.resize(720, 400)
        area.show()
        block.refresh()
        for _ in range(5):
            APP.processEvents()
        delegate = block.view.delegate()
        delegate.painted = 0
        area.viewport().grab()
        self.assertGreater(delegate.painted, 0, 'control: the rows on screen were painted')
        self.assertLess(delegate.painted, 15)
        self.assertEqual(block.row_count(), error_log.LIMIT)
        del QApplication


class HeightsKept(ViewBase):
    def test_a_window_dragged_wide_keeps_a_limited_number_of_heights(self):
        block = self.shown(6)
        view, delegate = block.view, block.view.delegate()
        measured = delegate.measured
        for width in range(400, 400 + error_list.HEIGHT_CACHE_SIZE // 6 + 40):
            delegate.set_width(width)
            view.content_height()
        self.assertGreater(delegate.measured - measured, error_list.HEIGHT_CACHE_SIZE,
                           'control: the widths asked for more heights than are kept')
        self.assertLessEqual(len(delegate._heights), error_list.HEIGHT_CACHE_SIZE)


class OpeningARow(ViewBase):
    def test_opening_a_row_grows_that_row_alone_and_measures_only_it(self):
        block = self.shown(6)
        view, delegate = block.view, block.view.delegate()
        heights = [view.row_rect(row).height() for row in range(6)]
        measured = delegate.measured
        widgets = set(all_widgets())
        block.toggle_details(3)
        self.settle()
        after = [view.row_rect(row).height() for row in range(6)]
        self.assertGreater(after[3], heights[3] * 3, 'the traceback is under the row')
        self.assertEqual([h for n, h in enumerate(after) if n != 3],
                         [h for n, h in enumerate(heights) if n != 3])
        self.assertEqual(delegate.measured - measured, 1)
        self.assertEqual(set(all_widgets()) - widgets, set())
        self.assertEqual(block.view.model().index(3).data(error_list.EXPANDED_ROLE), True)

    def test_closing_it_again_measures_nothing(self):
        block = self.shown(3)
        delegate = block.view.delegate()
        block.toggle_details(1)
        measured = delegate.measured
        block.toggle_details(1)
        self.assertEqual(delegate.measured, measured)

    def test_the_rows_below_move_down_by_the_growth(self):
        block = self.shown(4)
        view = block.view
        top = view.row_rect(3).top()
        block.toggle_details(1)
        self.settle()
        grown = view.row_rect(1).height() - view.row_rect(0).height()
        self.assertEqual(view.row_rect(3).top() - top, grown)

    def test_the_list_is_as_tall_as_its_rows(self):
        block = self.shown(4)
        view = block.view
        block.toggle_details(0)
        self.settle()
        self.assertEqual(view.height(), sum(view.row_rect(row).height() for row in range(4)))

    def test_the_detail_is_painted_in_the_row_and_the_open_row_keeps_its_stripe(self):
        from whisperwriter.ui import theme
        block = self.shown(3)
        block.toggle_details(1)
        self.settle()
        rect = block.view.row_rect(1)
        image = block.view.viewport().grab().toImage()
        low = image.pixelColor(rect.left() + 3, rect.bottom() - 3)
        self.close((low.red(), low.green(), low.blue()), blended(theme.TABLE_STRIPE))

    def test_a_width_change_measures_every_row_again_once(self):
        block = self.shown(4, width=720)
        delegate = block.view.delegate()
        measured = delegate.measured
        block.resize(500, 900)
        self.settle()
        self.assertEqual(delegate.measured - measured, 4)
        measured = delegate.measured
        block.resize(500, 800)          # the height is not the width
        self.settle()
        self.assertEqual(delegate.measured, measured)


def blended_stripe():
    from whisperwriter.ui import theme
    return '#%02x%02x%02x' % blended(theme.TABLE_STRIPE)


class Buttons(ViewBase):
    def click(self, block, row, name):
        from PySide6.QtTest import QTest
        rect = block.view.button_rect(row, name)
        QTest.mouseClick(block.view.viewport(), Qt.LeftButton, Qt.NoModifier, rect.center())

    def test_the_details_button_opens_the_row_and_says_collapse(self):
        block = self.shown(3)
        self.assertEqual(block.view.delegate().labels['details'], '詳細')
        self.click(block, 1, 'details')
        self.assertTrue(block.model.is_expanded(1))
        self.assertFalse(block.model.is_expanded(0))
        self.assertEqual(block.view.delegate().labels['collapse'], '收合')

    def test_it_closes_the_row_again(self):
        block = self.shown(2)
        self.click(block, 0, 'details')
        self.click(block, 0, 'details')
        self.assertFalse(block.model.is_expanded(0))

    def test_the_copy_button_puts_the_whole_entry_on_the_clipboard(self):
        self.blow(RuntimeError(ORDINAL))
        block = self.shown(0)
        QApplication.clipboard().clear()
        self.click(block, 0, 'copy')
        text = QApplication.clipboard().text()
        for expected in ('2026-12-11 10:00:00', 'RuntimeError', ORDINAL, 'Traceback', 'GPU 無法使用'):
            self.assertIn(expected, text)

    def test_a_press_that_leaves_the_button_before_the_release_does_nothing(self):
        from PySide6.QtTest import QTest
        block = self.shown(2)
        view = block.view
        QTest.mousePress(view.viewport(), Qt.LeftButton, Qt.NoModifier,
                         view.button_rect(0, 'details').center())
        QTest.mouseRelease(view.viewport(), Qt.LeftButton, Qt.NoModifier,
                           view.button_rect(0, 'copy').center())
        self.assertFalse(block.model.is_expanded(0))

    def test_the_buttons_are_painted_as_grey_buttons_and_darker_under_the_pointer(self):
        from PySide6.QtTest import QTest
        from whisperwriter.ui import theme
        block = self.shown(2)
        view = block.view
        box = view.button_rect(0, 'details')
        edge = (box.left() + 3, box.top() + 3)      # inside the button, clear of its text
        image = view.viewport().grab().toImage()
        plain = image.pixelColor(*edge)
        self.close((plain.red(), plain.green(), plain.blue()),
                   blended(theme.BUTTON_BACKGROUND), 2)
        QTest.mouseMove(view.viewport(), box.center())
        self.settle()
        hovered = view.viewport().grab().toImage().pixelColor(*edge)
        self.close((hovered.red(), hovered.green(), hovered.blue()),
                   blended(theme.BUTTON_HOVER), 2)


class Keyboard(ViewBase):
    def focused(self, count=4):
        block = self.shown(count)
        block.activateWindow()
        block.view.setFocus(Qt.TabFocusReason)
        self.settle()
        return block

    def test_tab_reaches_the_list_after_the_clear_button(self):
        from PySide6.QtTest import QTest
        block = self.shown(2)
        block.activateWindow()
        block.clear_button.setFocus()
        self.settle()
        QTest.keyClick(block.clear_button, Qt.Key_Tab)
        self.settle()
        self.assertIs(QApplication.focusWidget(), block.view)

    def test_the_first_row_is_current_when_the_list_gets_focus_and_the_arrows_move_it(self):
        from PySide6.QtTest import QTest
        block = self.focused()
        view = block.view
        self.assertEqual(view.currentIndex().row(), 0)
        QTest.keyClick(view, Qt.Key_Down)
        QTest.keyClick(view, Qt.Key_Down)
        self.assertEqual(view.currentIndex().row(), 2)
        QTest.keyClick(view, Qt.Key_Up)
        self.assertEqual(view.currentIndex().row(), 1)

    def test_enter_and_space_open_and_close_the_current_row(self):
        from PySide6.QtTest import QTest
        block = self.focused()
        view = block.view
        QTest.keyClick(view, Qt.Key_Down)
        QTest.keyClick(view, Qt.Key_Return)
        self.assertTrue(block.model.is_expanded(1))
        QTest.keyClick(view, Qt.Key_Space)
        self.assertFalse(block.model.is_expanded(1))
        QTest.keyClick(view, Qt.Key_Enter)
        self.assertTrue(block.model.is_expanded(1))
        self.assertFalse(block.model.is_expanded(0))

    def test_ctrl_c_copies_the_current_row(self):
        from PySide6.QtTest import QTest
        block = self.focused(2)
        QApplication.clipboard().clear()
        QTest.keyClick(block.view, Qt.Key_Down)
        QTest.keyClick(block.view, Qt.Key_C, Qt.ControlModifier)
        self.assertIn('failure 0', QApplication.clipboard().text())

    def test_the_current_row_has_a_focus_outline_only_while_the_list_has_focus(self):
        from whisperwriter.ui import theme
        block = self.focused()
        got = self.pixel(block, 0, 0, 20)
        self.close(got, blended(theme.FOCUS_INPUT), 3)
        block.clear_button.setFocus()
        self.settle()
        self.close(self.pixel(block, 0, 0, 20), (255, 255, 255), 3)


if __name__ == '__main__':
    unittest.main()
