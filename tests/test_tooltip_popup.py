# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Every tooltip of the program is a Fomantic `ui popup` (#25, #16 task F10): one application-wide
event filter (ui/widgets/tooltip_popup.py, owned by the theme helpers) turns `QEvent.ToolTip`
into a fomantic-qt `Popup` anchored to the widget, so no `setToolTip(...)` call site changes.

Pinned here: the popup (not QToolTip) shows a plain-text tooltip; an empty tooltip shows nothing;
the popup sits above the widget, centred, flips below when there is no room and stays inside the
window and the screen; leave, Esc, a click and a window deactivation dismiss it; it never takes
focus; one popup at a time; Chinese and newlines wrap (fomantic-qt's own wrap breaks at spaces
only); a rich-text tooltip and a tooltip of a pop-up window keep QToolTip.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_tooltip_popup
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF  # noqa: E402
from PySide6.QtGui import QHelpEvent, QKeyEvent, QMouseEvent, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QComboBox, QLineEdit, QPushButton, QToolTip, QTreeWidget, QTreeWidgetItem,
    QWidget)

APP = QApplication.instance() or QApplication(sys.argv)

from fomantic_qt.popup import Popup  # noqa: E402

from test_theme import dispose, themed  # noqa: E402
from wait_support import assert_within, wait_for, wait_out_timers  # noqa: E402
from whisperwriter.ui.widgets.tooltip_popup import controller  # noqa: E402
from whisperwriter.ui.widgets.widget_lists import all_widgets  # noqa: E402

# How long a popup may take to go once it was dismissed: the hide delay (70 ms) and the fade out
# (200 ms) with room for a stall. The limit of a wait for "hidden" must stay far BELOW the popup's
# own lifetime (10 s and more), or a popup that is never dismissed would still "go" by itself
# while the test waits (measured with a deliberate break: the 20 s default let it pass).
HIDDEN_WITHIN_S = 3

LONG = 'word ' * 25
CHINESE = '這是一段很長的中文說明，句子之間沒有任何空白，所以只能在字與字之間換行，而且標點不可以出現在行首。' * 2


def hover(widget, pos=None):
    """What Qt sends a widget when the pointer rests on it: a QEvent.ToolTip."""
    pos = pos or QPoint(widget.width() // 2, widget.height() // 2)
    event = QHelpEvent(QEvent.ToolTip, pos, widget.mapToGlobal(pos))
    QApplication.sendEvent(widget, event)
    APP.processEvents()


def shown(window):
    return [p for p in window.findChildren(Popup) if p.state() == 'visible']


def box(popup):
    """The popup's border box in the coordinates of its window."""
    rect = popup.box_rect()
    return QRectF(popup.geometry().x() + rect.x(), popup.geometry().y() + rect.y(),
                  rect.width(), rect.height())


def arrow_x(popup):
    """Where the popup's arrow sits, in the coordinates of its window."""
    from fomantic_qt import popup as fp
    centre = fp.arrow_centre(popup.style_now(), popup.box_rect(), popup.position())
    return popup.geometry().x() + centre.x()


def target_rect(widget):
    return QRectF(widget.mapTo(widget.window(), QPoint(0, 0)), widget.size())


class Base(unittest.TestCase):
    def setUp(self):
        self.base_px = themed(self)
        self.window = QWidget()
        self.window.resize(600, 400)
        self.window.move(50, 50)
        self.addCleanup(dispose, self.window)
        self.addCleanup(QToolTip.hideText)

    def button(self, text='button', tip='Does the thing', x=250, y=180, w=100, h=30):
        button = QPushButton('b', self.window)
        button.setGeometry(x, y, w, h)
        button.setToolTip(tip)
        return button

    def show_window(self):
        self.window.show()
        self.window.activateWindow()
        APP.processEvents()


class Shown(Base):
    def test_a_widget_tooltip_is_shown_by_a_popup_and_not_by_qtooltip(self):
        button = self.button()
        self.show_window()
        hover(button)
        popups = shown(self.window)
        self.assertEqual(len(popups), 1)
        self.assertFalse(QToolTip.isVisible(), 'QToolTip must stay out of it')

    def test_an_empty_tooltip_shows_nothing(self):
        button = self.button(tip='')
        self.show_window()
        hover(button)
        self.assertEqual(shown(self.window), [])
        self.assertFalse(QToolTip.isVisible())

    def test_every_setToolTip_call_site_works_unchanged_text_is_the_widgets_own(self):
        a, b = self.button(tip='first', x=20), self.button(tip='second', x=400)
        self.show_window()
        hover(a)
        self.assertEqual(shown(self.window)[0]._text, 'first')
        hover(b)
        APP.processEvents()
        self.assertEqual([p._text for p in shown(self.window)], ['second'])


class Placement(Base):
    def test_above_the_widget_and_centred(self):
        button = self.button(y=200)
        self.show_window()
        hover(button)
        popup = shown(self.window)[0]
        self.assertEqual(popup.position(), 'top center')
        target, rect = target_rect(button), box(popup)
        self.assertLessEqual(rect.bottom(), target.top())
        self.assertAlmostEqual(rect.center().x(), target.center().x(), delta=1.5)

    def test_flips_below_when_there_is_no_room_above(self):
        button = self.button(y=3)
        self.show_window()
        hover(button)
        popup = shown(self.window)[0]
        self.assertEqual(popup.position(), 'bottom center')
        self.assertGreaterEqual(box(popup).top(), target_rect(button).bottom())

    def test_stays_inside_the_window_and_the_screen_at_the_left_edge(self):
        button = self.button(tip=LONG, x=0, y=200, w=40)
        self.show_window()
        hover(button)
        popup = shown(self.window)[0]
        rect = box(popup)
        self.assertGreaterEqual(rect.left(), -1.5)
        self.assertLessEqual(rect.right(), self.window.width() + 1.5)
        self.assertTrue(popup.position().endswith(('left', 'center')), popup.position())
        screen = self.window.screen().availableGeometry()
        corner = self.window.mapToGlobal(QPoint(int(rect.left()), int(rect.top())))
        self.assertGreaterEqual(corner.x(), screen.left() - 1)
        self.assertLessEqual(corner.x() + rect.width(), screen.right() + 2)

    def test_stays_on_screen_when_the_window_is_partly_off_it(self):
        button = self.button(tip=LONG, x=10, y=200, w=40)
        self.window.move(-300, 100)
        self.show_window()
        hover(button)
        screen = self.window.screen().availableGeometry()
        popups = shown(self.window)
        if popups:      # a position inside the screen was found
            rect = box(popups[0])
            top_left = self.window.mapToGlobal(QPoint(round(rect.left()), round(rect.top())))
            self.assertGreaterEqual(top_left.x(), screen.left() - 1)
        else:           # no position fits: QToolTip, which Qt itself keeps on screen
            self.assertTrue(QToolTip.isVisible())


class Dismissed(Base):
    def setUp(self):
        super().setUp()
        self.target = self.button()
        self.show_window()
        hover(self.target)
        self.assertEqual(len(shown(self.window)), 1, 'control: the popup is up')

    def gone(self):
        """The popup is no longer visible: `state()` is 'hidden' from the moment the fade out
        begins, which is HIDE_DELAY_MS after the dismissal for a Leave and at once for the rest."""
        return wait_for(lambda: shown(self.window) == [], timeout_s=HIDDEN_WITHIN_S)

    def test_leave_hides_it(self):
        QApplication.sendEvent(self.target, QEvent(QEvent.Leave))
        self.assertTrue(self.gone())

    def test_escape_hides_it(self):
        QApplication.sendEvent(self.target, QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier))
        self.assertTrue(self.gone())

    def test_a_click_hides_it(self):
        pos = QPointF(5, 5)
        QApplication.sendEvent(self.target, QMouseEvent(
            QEvent.MouseButtonPress, pos, self.target.mapToGlobal(pos), Qt.LeftButton,
            Qt.LeftButton, Qt.NoModifier))
        self.assertTrue(self.gone())

    def test_the_window_losing_activation_hides_it(self):
        QApplication.sendEvent(self.window, QEvent(QEvent.WindowDeactivate))
        self.assertTrue(self.gone())

    def test_hiding_the_target_hides_it(self):
        self.target.hide()
        self.assertTrue(self.gone())


class NeverTakesFocus(Base):
    def test_the_focused_widget_keeps_focus_and_the_window_stays_active(self):
        edit = QLineEdit(self.window)
        edit.setGeometry(20, 20, 150, 28)
        button = self.button()
        self.show_window()
        edit.setFocus()
        APP.processEvents()
        self.assertIs(APP.focusWidget(), edit, 'control: the line edit has focus')
        self.assertIs(APP.activeWindow(), self.window, 'control: the window is active')
        hover(button)
        self.assertEqual(len(shown(self.window)), 1, 'control: the popup is up')
        popup = shown(self.window)[0]
        assert_within(self, lambda: popup.phase() == 'shown', 'the popup to finish its fade in')
        self.assertIs(APP.focusWidget(), edit)
        self.assertIs(APP.activeWindow(), self.window)
        self.assertFalse(popup.hasFocus())
        self.assertTrue(popup.testAttribute(Qt.WA_TransparentForMouseEvents))


class OneAtATime(Base):
    def test_a_second_tooltip_replaces_the_first(self):
        a, b = self.button(tip='first', x=20), self.button(tip='second', x=400)
        self.show_window()
        hover(a)
        hover(b)
        self.assertEqual([p._text for p in shown(self.window)], ['second'])
        self.assertEqual(len(self.window.findChildren(Popup)), 1, 'the old one is gone, not hidden')

    def test_the_same_tooltip_again_keeps_the_popup(self):
        button = self.button()
        self.show_window()
        hover(button)
        first = shown(self.window)[0]
        hover(button, QPoint(10, 10))
        self.assertEqual(shown(self.window), [first])


class Text(Base):
    def test_chinese_without_spaces_wraps_inside_the_popup_width(self):
        button = self.button(tip=CHINESE, y=250)
        self.show_window()
        hover(button)
        popup = shown(self.window)[0]
        lines = popup.layout().content_lines
        self.assertGreater(len(lines), 2)
        from fomantic_qt._box import text_width
        limit = popup.style_now().max_width
        px = popup.style_now().box.font_px
        for line in lines:
            self.assertLessEqual(text_width(line, px, 400), limit, line)
        self.assertEqual(''.join(lines), CHINESE, 'wrapping never drops or adds a character')
        for line in lines[1:]:
            self.assertNotIn(line[0], '，。、；：？！）」', 'no punctuation at the head of a line')

    def test_newlines_are_kept_as_line_breaks(self):
        button = self.button(tip='first line\nsecond line')
        self.show_window()
        hover(button)
        lines = shown(self.window)[0].layout().content_lines
        self.assertEqual(lines, ['first line', 'second line'])

    def test_a_blank_line_is_a_paragraph_break_not_an_empty_line(self):
        # #55: two paragraphs are two blocks of a body, a gap of 1em apart (tests/
        # test_tooltip_blocks.py); they are no longer one text with an empty line in it
        button = self.button(tip='first paragraph\n\nsecond paragraph')
        self.show_window()
        hover(button)
        popup = shown(self.window)[0]
        self.assertEqual([b.text() for b in popup.widget().blocks()],
                         ['first paragraph', 'second paragraph'])

    def test_latin_text_still_wraps_at_spaces(self):
        button = self.button(tip=LONG)
        self.show_window()
        hover(button)
        lines = shown(self.window)[0].layout().content_lines
        self.assertGreater(len(lines), 2)
        self.assertEqual(' '.join(lines), LONG.strip())


class Fallbacks(Base):
    def test_a_rich_text_tooltip_keeps_qtooltip(self):
        button = self.button(tip='<b>bold</b> text')
        self.show_window()
        hover(button)
        self.assertEqual(shown(self.window), [])
        self.assertTrue(QToolTip.isVisible())

    def test_a_tooltip_in_a_pop_up_window_keeps_qtooltip(self):
        combo = QComboBox(self.window)
        combo.addItems(['one', 'two'])
        combo.setItemData(1, 'about two', Qt.ToolTipRole)
        combo.setGeometry(20, 20, 150, 28)
        self.show_window()
        combo.showPopup()
        APP.processEvents()
        view = combo.view()
        index = view.model().index(1, 0)
        pos = view.visualRect(index).center()
        hover(view.viewport(), pos)
        combo.hidePopup()
        self.assertEqual(shown(view.window()), [])

    def test_removing_the_helpers_gives_back_qtooltip(self):
        from whisperwriter.ui import theme
        button = self.button()
        self.show_window()
        theme.remove_theme_helpers(APP)
        hover(button)
        self.assertEqual(shown(self.window), [])


class ItemViews(Base):
    def test_a_tree_item_tooltip_is_a_popup_anchored_at_the_item(self):
        tree = QTreeWidget(self.window)
        tree.setGeometry(20, 100, 300, 200)
        item = QTreeWidgetItem(tree, ['row'])
        item.setToolTip(0, 'about the row')
        self.show_window()
        rect = tree.visualItemRect(item)
        hover(tree.viewport(), rect.center())
        popups = shown(self.window)
        self.assertEqual([p._text for p in popups], ['about the row'])
        anchor = QRectF(tree.viewport().mapTo(self.window, rect.topLeft()), rect.size())
        self.assertAlmostEqual(box(popups[0]).center().x(), anchor.center().x(), delta=1.5)
        self.assertLessEqual(box(popups[0]).bottom(), anchor.top() + 1)

    def test_a_row_without_a_tooltip_shows_nothing(self):
        tree = QTreeWidget(self.window)
        tree.setGeometry(20, 100, 300, 200)
        item = QTreeWidgetItem(tree, ['row'])
        self.show_window()
        hover(tree.viewport(), tree.visualItemRect(item).center())
        self.assertEqual(shown(self.window), [])


class CustomHovers(Base):
    """A widget that answers QEvent.ToolTip itself (heatmap cell, chart point) asks the same
    popup through `show_tip`, anchored at the part under the pointer."""

    def test_show_tip_anchors_at_the_given_rect(self):
        from whisperwriter.ui.widgets.tooltip_popup import hide_tip, show_tip
        host = QWidget(self.window)
        host.setGeometry(100, 150, 300, 100)
        self.show_window()
        from PySide6.QtCore import QRect
        self.assertTrue(show_tip(host, 'a cell', QRect(200, 40, 12, 12)))
        popup = shown(self.window)[0]
        anchor = QRectF(host.mapTo(self.window, QPoint(200, 40)), QRectF(0, 0, 12, 12).size())
        self.assertAlmostEqual(box(popup).center().x(), anchor.center().x(), delta=1.5)
        hide_tip()
        assert_within(self, lambda: shown(self.window) == [], 'the popup to be hidden by hide_tip',
                      timeout_s=HIDDEN_WITHIN_S)
        self.assertEqual(shown(self.window), [])

    def test_show_tip_without_the_theme_falls_back_to_qtooltip(self):
        from whisperwriter.ui import theme
        from whisperwriter.ui.widgets.tooltip_popup import show_tip
        host = QWidget(self.window)
        host.setGeometry(100, 150, 300, 100)
        self.show_window()
        theme.remove_theme_helpers(APP)
        self.assertFalse(show_tip(host, 'a cell'))
        self.assertEqual(shown(self.window), [])


class HeatmapAndChart(Base):
    """The two widgets that answer QEvent.ToolTip themselves point the popup at the cell / the
    point under the pointer, and say nothing between them."""

    def test_the_heatmap_cell_tooltip_is_a_popup_at_the_cell(self):
        import datetime
        from test_activity_heatmap import DAY, TODAY, counters, isolate_state
        from test_settings_widgets import patched_config
        from whisperwriter.ui import activity_heatmap as ah
        patched_config(self)
        isolate_state(self)
        heatmap = ah.ActivityHeatmap(self.window)
        heatmap.grid.today = lambda: TODAY
        heatmap.set_days({DAY.isoformat(): counters(words=4677, utterances=167, tokens=5100)},
                         TODAY)
        heatmap.setGeometry(20, 150, 560, 220)
        self.show_window()
        grid = heatmap.grid
        geometry = grid.geometry_for(grid.width())
        cell = geometry.cell_rect(*ah.cell_of(DAY, TODAY))
        hover(grid, cell.center().toPoint())
        popups = shown(self.window)
        self.assertEqual(len(popups), 1)
        self.assertIn('4,677', popups[0]._text)
        self.assertFalse(QToolTip.isVisible())
        anchor = grid.mapTo(self.window, cell.center().toPoint())
        # beside the window's edge the popup is not centred (a right-hand position), but its
        # arrow is over the cell
        self.assertAlmostEqual(arrow_x(popups[0]), anchor.x(), delta=cell.width() / 2 + 1)
        self.assertLessEqual(box(popups[0]).bottom(),
                             grid.mapTo(self.window, cell.topLeft().toPoint()).y())
        hover(grid, QPoint(1, 1))       # between cells: nothing to say
        assert_within(self, lambda: shown(self.window) == [], 'the popup to be hidden between cells',
                      timeout_s=HIDDEN_WITHIN_S)
        self.assertEqual(shown(self.window), [])
        del datetime

    def test_the_chart_point_tooltip_is_a_popup_at_the_point(self):
        from whisperwriter.ui import token_rate_chart as trc
        canvas = trc.TokenRateCanvas(self.window)
        canvas.setGeometry(20, 150, 400, 200)
        canvas.set_rates([20.0, 30.0, 25.0], 100)
        self.show_window()
        x, y = trc.plot_points(canvas.rates(), canvas.plot_rect(), canvas.axis())[1]
        hover(canvas, QPoint(round(x), round(y)))
        popups = shown(self.window)
        self.assertEqual(len(popups), 1)
        self.assertFalse(QToolTip.isVisible())
        anchor_x = canvas.mapTo(self.window, QPoint(round(x), 0)).x()
        self.assertAlmostEqual(arrow_x(popups[0]), anchor_x, delta=5)


class NeverStuck(Base):
    """A popup never outlives the pointer (the maintainer's live report: the bubbles of the
    status chart's points sometimes stayed up for good).

    The app's event loop runs deferred deletes between two tooltip events, a test's
    `processEvents` does not, so `settle()` does what the loop does: the replaced popup is really
    destroyed, and `destroyed` reaches the controller."""

    def settle(self):
        APP.processEvents()
        APP.sendPostedEvents(None, QEvent.DeferredDelete)
        APP.processEvents()

    def everything(self):
        """Every popup widget that exists, visible or not."""
        return self.window.findChildren(Popup)

    def leave(self, widget):
        QApplication.sendEvent(widget, QEvent(QEvent.Leave))

    GONE_WITHIN_S = HIDDEN_WITHIN_S

    def assert_none_left(self, why):
        """No popup is left, at the latest GONE_WITHIN_S from now: the hide delay (70 ms), the
        fade out (200 ms) and the deferred delete come one after the other, and a fixed wait for
        their sum (330 ms for 330 ms of work) failed whenever the process stalled. A popup that
        is stuck stays far longer (its lifetime is 10 s and more), so the limit still catches it."""
        wait_for(lambda: not self.everything(), timeout_s=self.GONE_WITHIN_S, step_ms=20)
        self.assertEqual(shown(self.window), [], why)
        self.assertEqual(self.everything(), [], why + ' (an orphan popup is hidden or alive)')

    def rest_on(self, widget, *positions):
        for pos in positions:
            hover(widget, pos)
            self.settle()
            self.assertLessEqual(len(self.everything()), 1, 'at most one popup widget exists')
            self.assertLessEqual(len(shown(self.window)), 1)

    def chart(self):
        from whisperwriter.ui import token_rate_chart as trc
        canvas = trc.TokenRateCanvas(self.window)
        canvas.setGeometry(20, 150, 400, 200)
        canvas.set_rates([20.0, 30.0, 25.0, 10.0], 100)
        self.show_window()
        points = [QPoint(round(x), round(y)) for x, y in
                  trc.plot_points(canvas.rates(), canvas.plot_rect(), canvas.axis())]
        return canvas, points

    def test_the_controller_keeps_hold_of_the_popup_that_replaced_another(self):
        a, b = self.button(tip='first', x=20), self.button(tip='second', x=400)
        self.show_window()
        popups = controller()
        self.rest_on(a, None)
        old = popups.popup()
        self.assertIsNotNone(old, 'control: the first popup is up')
        self.rest_on(b, None)
        new = popups.popup()
        self.assertIsNotNone(new, 'the second popup is still the controller\'s')
        self.assertIsNot(new, old)
        self.assertEqual(new._text, 'second')

    def test_the_two_paths_share_one_popup_across_the_whole_application(self):
        """The status page: a button group's own setToolTip (the event-filter path) and the
        chart's points (show_tip) never put more than one popup up, in any order."""
        from fomantic_qt.popup import Popup as Base_
        other = QWidget()               # a second top-level window with its own tooltip
        other.resize(200, 100)
        self.addCleanup(dispose, other)
        other_button = QPushButton('o', other)
        other_button.setGeometry(20, 20, 100, 30)
        other_button.setToolTip('another window')
        other.show()
        group = self.button(tip='圖表顯示最近幾次口述', x=20, y=20)
        canvas, points = self.chart()

        def everywhere():
            return [w for w in all_widgets(APP) if isinstance(w, Base_)]

        def visible():
            return [w for w in everywhere() if w.isVisible()]

        steps = [(group, None), (canvas, points[0]), (canvas, points[1]), (group, None),
                 (canvas, points[2]), (canvas, points[3]), (other_button, None),
                 (canvas, points[1]), (group, None), (canvas, points[0]), (canvas, points[1])]
        for widget, pos in steps:
            hover(widget, pos)
            self.settle()
            self.assertLessEqual(len(visible()), 1, (widget, pos))
            self.assertLessEqual(len(everywhere()), 1, (widget, pos))
        self.assertEqual(len(visible()), 1, 'control: a popup is up')
        self.leave(canvas)
        assert_within(self, lambda: not everywhere(), 'the popup to be hidden and deleted after the leave',
                      timeout_s=HIDDEN_WITHIN_S)
        self.assertEqual(visible(), [])
        self.assertEqual(everywhere(), [])

    def test_chart_leaving_after_moving_between_points_leaves_no_popup(self):
        canvas, points = self.chart()
        self.rest_on(canvas, points[0], points[1], points[2])
        self.assertEqual(len(shown(self.window)), 1, 'control: a popup is up')
        self.leave(canvas)
        self.assert_none_left('after leaving the chart')

    def test_chart_moving_between_two_points_never_leaves_the_first_visible(self):
        canvas, points = self.chart()
        self.rest_on(canvas, points[0])
        first = shown(self.window)[0]
        self.rest_on(canvas, points[3])
        self.assertNotIn(first, [p for p in shown(self.window)], 'the first is not visible')
        self.assertEqual([p._text for p in shown(self.window)], [canvas.tooltip_for(3)])

    def test_chart_resting_on_the_gap_after_a_point_hides_it(self):
        canvas, points = self.chart()
        self.rest_on(canvas, points[1])
        self.assertEqual(len(shown(self.window)), 1, 'control: a popup is up')
        hover(canvas, QPoint(1, 1))     # outside the plot: nothing to say
        self.settle()
        assert_within(self, lambda: shown(self.window) == [], 'the popup to be hidden off the plot',
                      timeout_s=HIDDEN_WITHIN_S)
        self.assertEqual(shown(self.window), [])

    def test_chart_a_leave_during_the_fade_in_still_hides_it(self):
        canvas, points = self.chart()
        self.rest_on(canvas, points[0], points[2])
        # The time itself: a point in the middle of the 200 ms fade in. A stall can only move it
        # later (the leave then meets a finished fade: the test turns vacuous, it cannot fail).
        QTest.qWait(50)                 # still fading in
        self.leave(canvas)
        self.assert_none_left('after a leave in the middle of the fade in')

    def test_chart_deactivating_the_window_in_the_middle_of_the_fade_hides_it(self):
        canvas, points = self.chart()
        self.rest_on(canvas, points[0], points[2])
        QTest.qWait(50)                 # the time itself, as above: still fading in
        QApplication.sendEvent(self.window, QEvent(QEvent.WindowDeactivate))
        self.assert_none_left('after the window lost activation')

    def test_chart_pointer_back_on_the_chart_within_the_hide_delay_then_away(self):
        canvas, points = self.chart()
        self.rest_on(canvas, points[0])
        QApplication.sendEvent(canvas, QEvent(QEvent.Leave))
        QTest.qWait(30)
        self.rest_on(canvas, points[2])
        # The first Leave armed a 70 ms hide timer that must not hide the NEW popup: look only
        # after a timer of that length has fired behind it (an absence, so not a fixed wait).
        wait_out_timers(self, 70, 'the hide timer the first Leave armed')
        self.assertEqual(len(shown(self.window)), 1, 'control: the new popup is up')
        self.leave(canvas)
        self.assert_none_left('after leaving a second time')

    def test_chart_the_popup_and_its_children_are_transparent_for_the_mouse(self):
        canvas, points = self.chart()
        self.rest_on(canvas, points[2])
        popup = shown(self.window)[0]
        self.assertTrue(popup.testAttribute(Qt.WA_TransparentForMouseEvents))
        for child in popup.findChildren(QWidget):
            self.assertTrue(child.testAttribute(Qt.WA_TransparentForMouseEvents), child)
        self.leave(canvas)
        self.assert_none_left('after leaving')

    def test_heatmap_leaving_after_moving_between_cells_leaves_no_popup(self):
        from test_activity_heatmap import DAY, TODAY, counters, isolate_state
        from test_settings_widgets import patched_config
        from whisperwriter.ui import activity_heatmap as ah
        patched_config(self)
        isolate_state(self)
        heatmap = ah.ActivityHeatmap(self.window)
        heatmap.grid.today = lambda: TODAY
        heatmap.set_days({DAY.isoformat(): counters(words=4677, utterances=167, tokens=5100)},
                         TODAY)
        heatmap.setGeometry(20, 150, 560, 220)
        self.show_window()
        grid = heatmap.grid
        geometry = grid.geometry_for(grid.width())
        cells = [geometry.cell_rect(*ah.cell_of(DAY, TODAY)).center().toPoint(),
                 geometry.cell_rect(*ah.cell_of(DAY, TODAY)).center().toPoint() + QPoint(
                     round(geometry.step), 0),
                 geometry.cell_rect(*ah.cell_of(DAY, TODAY)).center().toPoint() + QPoint(
                     round(geometry.step) * 2, 0)]
        self.rest_on(grid, *cells)
        self.assertEqual(len(shown(self.window)), 1, 'control: a popup is up')
        self.leave(grid)
        self.assert_none_left('after leaving the heatmap')


class Form(Base):
    def test_a_setting_description_is_plain_text_so_the_popup_can_show_it(self):
        from whisperwriter.ui.widgets.form import Field
        edit = QLineEdit(self.window)
        field = Field('Label', edit, 'what it does')
        self.addCleanup(field.deleteLater)
        self.assertEqual(edit.toolTip(), 'what it does')
        self.assertFalse(Qt.mightBeRichText(field.form.toolTip()))     # the label's


if __name__ == '__main__':
    unittest.main()
