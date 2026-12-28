# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#199 (#16, Task F2): the buttons, the button groups and the loading button are fomantic-qt's
`Button` behind the adapters of `ui/widgets/buttons.py`. fomantic-qt owns the values (colours,
paddings, radii, the transitions, the loading ring) and verifies them against Fomantic-UI 2.9.4;
these tests pin what the APP relies on: the one box size of every variant and state, the red
button, the call shapes (`Button(text, variant, icon=...)`, `ButtonGroup(options, value)`,
`LabeledButtonGroup`), the keys (a group is ONE tab stop, Left / Right / Home / End), Enter on a
focused button, the accessible name of an icon-only button, the loading state, and the three
review checks of the adoption plan (the app font, zh-TW text, a window that resizes).

The checks that need a root em of the app's font run in their own interpreter (`run_probe`): the
fomantic-qt configuration is process-wide and frozen by the first widget.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_widgets_buttons
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import re
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QAbstractAnimation, QEvent, Qt  # noqa: E402
from PySide6.QtGui import QKeyEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLineEdit, QVBoxLayout, QWidget  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from fomantic_qt.button import Button as FomanticButton  # noqa: E402
from test_fomantic_theme import run_probe  # noqa: E402
from fomantic_qt.button import EXTRA_TOKENS  # noqa: E402
from whispernib.ui import tokens  # noqa: E402
from whispernib.ui.widgets.buttons import (  # noqa: E402
    AnyButton, Button, ButtonGroup, Buttons, LabeledButton, LabeledButtonGroup, is_loading, set_loading,
)

VARIANTS = ('default', 'primary', 'basic', 'red')
ACTIVE_PRIMARY = EXTRA_TOKENS['primaryColorActive']      # `.ui.primary.active.button`
OPTIONS = [('a', '1,234', 'words'), ('b', '56', 'dictations'), ('c', '7,890,123', 'tokens')]


def shown(testcase, widget, width=None):
    testcase.addCleanup(widget.deleteLater)
    if width:
        widget.resize(width, widget.sizeHint().height())
    widget.show()
    APP.processEvents()
    return widget


def key(widget, code, modifiers=Qt.NoModifier):
    event = QKeyEvent(QKeyEvent.KeyPress, code, modifiers)
    event.setAccepted(True)
    APP.sendEvent(widget, event)
    return event


class TheBox(unittest.TestCase):
    """`Every variant and state has one box size` (ui-design.md)."""

    def test_it_is_a_fomantic_button(self):
        self.assertIsInstance(Button('OK'), FomanticButton)

    def test_every_variant_in_every_state_has_the_same_height(self):
        heights = set()
        for variant in VARIANTS:
            button = shown(self, Button('確定', variant))
            heights.add(button.height())
            button.setEnabled(False)
            heights.add(button.sizeHint().height())
            button.setEnabled(True)
            button.setDown(True)
            heights.add(button.sizeHint().height())
            button.setDown(False)
            set_loading(button, True)
            heights.add(button.sizeHint().height())
            set_loading(button, False)
        self.assertEqual(len(heights), 1, heights)

    def test_one_variant_keeps_its_width_in_every_state(self):
        for variant in VARIANTS:
            button = shown(self, Button('瀏覽', variant))
            width = button.sizeHint().width()
            button.setEnabled(False)
            self.assertEqual(button.sizeHint().width(), width, variant)
            button.setEnabled(True)
            set_loading(button, True)
            self.assertEqual(button.sizeHint().width(), width, variant)

    def test_a_button_is_never_taller_than_its_box(self):
        # a QPushButton did not grow in a tall row; neither does this one
        host = QWidget()
        layout = QVBoxLayout(host)
        layout.addWidget(Button('OK'))
        shown(self, host)
        host.resize(300, 400)
        APP.processEvents()
        self.assertEqual(host.findChild(Button).height(), Button('OK').sizeHint().height())

    def test_an_icon_only_button_is_narrower_than_a_text_one_and_as_tall(self):
        icon = shown(self, Button('', icon='trash'))
        text = shown(self, Button('刪除選取'))
        self.assertEqual(icon.sizeHint().height(), text.sizeHint().height())
        self.assertLess(icon.sizeHint().width(), text.sizeHint().width())
        self.assertIsNotNone(icon.icon_rect(), 'control: the icon is laid out')

    def test_an_icon_button_in_each_variant_has_one_box(self):
        sizes = {Button('', variant, icon='plus').sizeHint() for variant in VARIANTS}
        self.assertEqual(len(sizes), 1, sizes)


class Variants(unittest.TestCase):
    def fresh(self, text, variant='default'):
        """A button nobody has pointed at: the shown ones may sit under the offscreen cursor."""
        button = Button(text, variant)
        self.addCleanup(button.deleteLater)
        return button

    def test_the_default_variant_is_the_grey_button_and_primary_the_blue_one(self):
        grey, primary = self.fresh('a'), self.fresh('b', 'primary')
        self.assertEqual(grey.kind, 'default')
        self.assertEqual(primary.kind, 'primary')
        self.assertNotEqual(grey.style_now().background.name(), primary.style_now().background.name())
        self.assertEqual(primary.style_now().background.name(), tokens.PRIMARY.lower())

    def test_an_unknown_variant_is_refused(self):
        with self.assertRaises(ValueError):
            Button('a', 'pink')

    def test_red_is_the_apps_red_in_every_state_with_white_text(self):
        button = self.fresh('刪除', 'red')
        self.assertEqual(button.style_now().background.name(), tokens.RED.lower())
        self.assertEqual(button.style_now().color.name(), tokens.BUTTON_TEXT_INVERTED.lower())
        button.setDown(True)
        self.assertEqual(button.style_now().background.name(), tokens.RED_ACTIVE.lower())
        button.setDown(False)

    def test_a_disabled_red_button_is_the_red_faded_to_the_old_disabled_colour(self):
        button = self.fresh('刪除', 'red')
        button.setEnabled(False)
        style = button.style_now()
        self.assertEqual(style.background.name(), tokens.RED.lower())
        red = [int(tokens.RED[i:i + 2], 16) for i in (1, 3, 5)]
        faded = ''.join(f'{round(c * style.opacity + 255 * (1 - style.opacity)):02X}' for c in red)
        self.assertEqual('#' + faded, tokens.RED_DISABLED.upper())

    def test_red_is_a_primary_cascade_so_it_has_no_ring(self):
        self.assertEqual(Button('x', 'red').style_now().shadows, [])

    def test_set_variant_restyles_a_button_that_exists(self):
        button = self.fresh('下載')
        button.set_variant('primary')
        self.assertEqual(button.kind, 'primary')
        self.assertEqual(button.style_now().background.name(), tokens.PRIMARY.lower())
        button.set_variant('red')
        self.assertEqual(button.style_now().background.name(), tokens.RED.lower())
        button.set_variant('default')
        self.assertNotEqual(button.style_now().background.name(), tokens.RED.lower())
        self.assertNotEqual(button.style_now().background.name(), tokens.PRIMARY.lower())

    def test_a_restyled_button_that_is_not_shown_has_the_new_colour_at_once(self):
        button = Button('下載')
        button.set_variant('primary')
        for track in button.tracks():
            self.assertEqual(track.anim.state(), QAbstractAnimation.Stopped,
                             'nothing is fading on a hidden button')
        self.assertEqual(button.tracks()[0].value.name(), tokens.PRIMARY.lower())


class Keys(unittest.TestCase):
    def make(self, **kw):
        button = shown(self, Button('OK', **kw))
        self.clicks = []
        button.clicked.connect(lambda *_: self.clicks.append(1))
        button.setFocus()
        self.assertTrue(button.hasFocus(), 'control: the button can take the focus')
        return button

    def test_enter_and_space_press_a_focused_button(self):
        button = self.make()
        QTest.keyClick(button, Qt.Key_Return)
        QTest.keyClick(button, Qt.Key_Enter)
        QTest.keyClick(button, Qt.Key_Space)
        self.assertEqual(len(self.clicks), 3)

    def test_a_disabled_button_takes_no_key(self):
        button = self.make()
        button.setEnabled(False)
        QTest.keyClick(button, Qt.Key_Return)
        self.assertEqual(self.clicks, [])

    def test_the_default_button_flags_are_kept_for_the_windows_that_read_them(self):
        button = Button('OK')
        self.assertFalse(button.autoDefault() or button.isDefault())
        button.setAutoDefault(True)
        button.setDefault(True)
        self.assertTrue(button.autoDefault() and button.isDefault())

    def test_a_button_keeps_its_tooltip_and_whats_this(self):
        button = Button('OK')
        button.setToolTip('Apply the changes')
        button.setWhatsThis('Writes the settings')
        self.assertEqual((button.toolTip(), button.whatsThis()),
                         ('Apply the changes', 'Writes the settings'))

    def test_an_icon_only_button_is_named_by_its_tooltip(self):
        button = Button('', icon='arrows-clockwise')
        self.assertEqual(button.accessibleName(), '')
        button.setToolTip('Refresh')
        self.assertEqual(button.accessibleName(), 'Refresh')
        button.setAccessibleName('Reload')          # an explicit name wins over a later tooltip
        button.setToolTip('Something else')
        self.assertEqual(button.accessibleName(), 'Reload')

    def test_a_button_with_text_is_named_by_its_text(self):
        button = Button('Apply', icon='check')
        button.setToolTip('Apply the changes')
        self.assertEqual(button.accessibleName(), '', 'the text is its name (Qt reads text())')


class Loading(unittest.TestCase):
    def test_loading_keeps_size_and_stays_enabled(self):
        button = shown(self, Button('檢查更新', 'primary'))
        size, enabled = button.size(), button.isEnabled()
        self.assertFalse(is_loading(button))
        set_loading(button, True)
        APP.processEvents()
        self.assertTrue(is_loading(button))
        self.assertEqual((button.size(), button.isEnabled()), (size, enabled))
        self.assertEqual(button.sizeHint().width(), Button('檢查更新', 'primary').sizeHint().width())
        set_loading(button, False)
        self.assertFalse(is_loading(button))
        self.assertEqual(button.size(), size)

    def test_a_loading_button_still_clicks(self):
        button = shown(self, Button('go'))
        clicks = []
        button.clicked.connect(lambda *_: clicks.append(1))
        set_loading(button, True)
        button.click()
        self.assertEqual(clicks, [1])

    def test_a_loading_button_hides_its_text(self):
        # the text goes transparent and the ring takes its place: two loading buttons of one size
        # look the same whatever they say
        def grabbed(text):
            button = Button(text)
            self.addCleanup(button.deleteLater)
            button.setFixedSize(160, 44)
            button.set_loading(True)
            button.show()
            button.spinner_animation().stop()
            button.spinner_jump(0.25)
            APP.sendEvent(button, QEvent(QEvent.Leave))       # nobody points at it
            for track in button.tracks():                      # and no fade is half way
                track.jump(track.end)
            return button.grab().toImage()
        self.assertEqual(grabbed('Save'), grabbed(''))

    def test_the_ring_is_drawn_in_the_variant_colours(self):
        grey, basic = Button('a'), Button('a', 'basic')
        for button in (grey, basic):
            self.addCleanup(button.deleteLater)
            button.set_loading(True)
        self.assertNotEqual(grey.loading_colours(), basic.loading_colours())

    def test_the_ring_turns_once_in_600_ms(self):
        button = shown(self, Button('go'))
        button.set_loading(True)
        self.assertEqual(button.spinner_duration_ms(), 600)
        self.assertEqual(button.spinner_animation().loopCount(), -1)

    def test_the_ring_turns_only_while_loading(self):
        button = shown(self, Button('go'))
        self.assertEqual(button.animations_running(), 0)
        button.set_loading(True)
        self.assertEqual(button.animations_running(), 1)
        button.set_loading(False)
        self.assertEqual(button.animations_running(), 0)


class ActionGroup(unittest.TestCase):
    def test_corners_follow_the_position_in_the_group(self):
        group = Buttons()
        parts = [group.add_button(Button(t)) for t in 'xyz']
        self.assertEqual([p.corners for p in parts],
                         [(True, False, False, True), (False, False, False, False),
                          (False, True, True, False)])
        only = Buttons()
        self.assertEqual(only.add_button(Button('a')).corners, (True, True, True, True))

    def test_hiding_a_button_gives_the_shown_ones_the_outer_corners(self):
        group = Buttons()
        a, b, c = (group.add_button(Button(t)) for t in 'abc')
        group.set_visible(c, False)
        self.assertEqual(b.corners, (False, True, True, False))
        group.set_visible(c, True)
        self.assertEqual(b.corners, (False, False, False, False))

    def test_the_buttons_touch_and_each_is_its_own_tab_stop(self):
        group = Buttons()
        first, second = group.add_button(Button('a')), group.add_button(Button('b'))
        shown(self, group)
        self.assertEqual(group.layout().spacing(), 0)
        self.assertEqual(first.geometry().right() + 1, second.geometry().left())
        self.assertTrue(first.focusPolicy() & Qt.TabFocus and second.focusPolicy() & Qt.TabFocus)
        self.assertFalse(first.isCheckable() or second.isCheckable())


class Choosing(unittest.TestCase):
    def make(self, value='b', **kw):
        group = ButtonGroup([('a', 'Alpha'), ('b', 'Beta'), ('c', 'Gamma')], value, **kw)
        self.changes = []
        group.valueChanged.connect(self.changes.append)
        return shown(self, group)

    def test_the_chosen_member_is_primary_and_the_others_grey(self):
        group = self.make()
        self.assertEqual([b.kind for b in group.buttons], ['default', 'primary', 'default'])
        self.assertEqual([b.active for b in group.buttons], [False, True, False],
                         'the chosen member is `.active`')
        group.set_value('c')
        self.assertEqual([b.kind for b in group.buttons], ['default', 'default', 'primary'])

    def test_group_is_one_tab_stop(self):
        group = self.make()
        self.assertTrue(group.focusPolicy() & Qt.TabFocus)
        self.assertTrue(all(b.focusPolicy() == Qt.NoFocus for b in group.buttons))
        host = QWidget()
        self.addCleanup(host.deleteLater)
        layout = QVBoxLayout(host)
        before, after = QLineEdit(), QLineEdit()
        inside = ButtonGroup([('a', 'A'), ('b', 'B'), ('c', 'C')], 'a')
        for widget in (before, inside, after):
            layout.addWidget(widget)
        host.show()
        APP.processEvents()
        before.setFocus()
        order = []
        for _ in range(2):
            host.focusNextChild()
            order.append(host.focusWidget())
        self.assertEqual(order, [inside, after], 'one stop for the three buttons')

    def test_left_right_home_end_move_the_selection(self):
        group = self.make('a')
        group.setFocus()
        for press, expected in ((Qt.Key_Right, 'b'), (Qt.Key_Right, 'c'), (Qt.Key_Right, 'c'),
                                (Qt.Key_Left, 'b'), (Qt.Key_End, 'c'), (Qt.Key_Home, 'a'),
                                (Qt.Key_Left, 'a'), (Qt.Key_Down, 'b'), (Qt.Key_Up, 'a')):
            QTest.keyClick(group, press)
            self.assertEqual(group.value(), expected, press)

    def test_the_arrows_do_not_wrap_around(self):
        group = self.make('c')
        group.setFocus()
        QTest.keyClick(group, Qt.Key_Right)
        self.assertEqual((group.value(), self.changes), ('c', []))

    def test_enter_and_space_change_nothing(self):
        group = self.make()
        group.setFocus()
        for press in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            QTest.keyClick(group, press)
        self.assertEqual((group.value(), self.changes), ('b', []))

    def test_value_changed_carries_the_option_value(self):
        group = self.make('a')
        QTest.mouseClick(group.buttons[2], Qt.LeftButton)
        group.set_value('b')
        group.set_value('b')                            # no change, no signal
        group.set_value('nope')                         # unknown, ignored
        self.assertEqual(self.changes, ['c', 'b'])
        self.assertEqual(group.value(), 'b')

    def test_plain_values_are_their_own_labels(self):
        group = shown(self, ButtonGroup(['srt', 'ass', 'txt'], 'ass'))
        self.assertEqual([b.text() for b in group.buttons], ['srt', 'ass', 'txt'])
        self.assertEqual((group.value(), group.currentText()), ('ass', 'ass'))

    def test_an_unknown_start_value_chooses_the_first(self):
        self.assertEqual(self.make('zzz').value(), 'a')

    def test_a_click_chooses_and_takes_the_focus_for_the_group(self):
        group = self.make('a')
        QTest.mouseClick(group.buttons[1], Qt.LeftButton)
        self.assertEqual(group.value(), 'b')
        self.assertTrue(group.hasFocus())

    def test_the_chosen_member_looks_the_same_with_and_without_the_focus(self):
        # fomantic-qt's `.ui.primary.active.button` does not change with the focus, as Fomantic's
        # does not: the app draws no focus look of its own on the chosen member
        group = self.make('b')
        chosen = group.buttons[1]
        group.setFocus()
        self.assertTrue(group.hasFocus(), 'control: the group took the focus')
        self.assertEqual(chosen.style_now().background.name(), ACTIVE_PRIMARY.lower())
        group.clearFocus()
        self.assertEqual(chosen.style_now().background.name(), ACTIVE_PRIMARY.lower())
        self.assertEqual(chosen.style_now().color.name(), tokens.BUTTON_TEXT_INVERTED.lower())

    def test_a_greyed_option_is_skipped_and_keeps_its_reason(self):
        group = self.make('a')
        group.set_option_enabled('b', False, 'needs a GPU')
        self.assertFalse(group.buttons[1].isEnabled())
        self.assertEqual(group.buttons[1].toolTip(), 'needs a GPU')
        group.setFocus()
        QTest.keyClick(group, Qt.Key_Right)
        self.assertEqual(group.value(), 'c')
        group.set_value('b')                    # a stored value stays selected while greyed
        self.assertEqual(group.value(), 'b')
        group.set_option_enabled('b', True)
        self.assertTrue(group.buttons[1].isEnabled())

    def test_a_disabled_group_greys_every_member_and_comes_back(self):
        group = self.make('a')
        group.set_option_enabled('c', False)
        group.setEnabled(False)
        self.assertFalse(any(b.isEnabled() for b in group.buttons))
        group.setEnabled(True)
        self.assertEqual([b.isEnabled() for b in group.buttons], [True, True, False])

    def test_a_hidden_option_is_skipped_and_the_shown_ones_keep_the_outer_corners(self):
        group = self.make('a')
        group.set_option_visible('c', False)
        self.assertEqual(group.visible_options(), ['a', 'b'])
        self.assertEqual(group.buttons[1].corners, (False, True, True, False))
        group.set_value('b')
        group.setFocus()
        QTest.keyClick(group, Qt.Key_Right)
        self.assertEqual(group.value(), 'b')

    def test_only_the_outer_corners_are_round(self):
        group = self.make()
        self.assertEqual([b.corners for b in group.buttons],
                         [(True, False, False, True), (False, False, False, False),
                          (False, True, True, False)])

    def test_attached_top_rounds_only_outer_top_corners(self):
        group = self.make(attached='top')
        first, middle, last = group.buttons
        self.assertEqual([first.corner_radius(i) > 0 for i in range(4)], [True, False, False, False])
        self.assertEqual([middle.corner_radius(i) for i in range(4)], [0, 0, 0, 0])
        self.assertEqual([last.corner_radius(i) > 0 for i in range(4)], [False, True, False, False])
        self.assertEqual(first.corner_radius(2), 0)
        self.assertEqual(first.corner_radius(3), 0)

    def test_an_attached_group_takes_the_width_it_is_given_in_equal_shares(self):
        group = self.make(attached='top')
        group.resize(600, group.height())
        APP.processEvents()
        widths = [b.width() for b in group.buttons]
        self.assertLessEqual(max(widths) - min(widths), 1, widths)
        self.assertEqual(sum(widths), 600)

    def test_an_unattached_group_keeps_its_natural_width(self):
        host = QWidget()
        self.addCleanup(host.deleteLater)
        group = ButtonGroup([('a', 'Alpha'), ('b', 'Beta')], 'a')
        QVBoxLayout(host).addWidget(group, 0, Qt.AlignLeft)
        host.resize(900, 100)
        host.show()
        APP.processEvents()
        self.assertEqual(sum(b.width() for b in group.buttons), group.sizeHint().width())

    def test_a_bad_attachment_is_refused(self):
        with self.assertRaises(ValueError):
            ButtonGroup(['a'], attached='left')

    def test_a_group_tooltip_per_member_is_kept(self):
        group = self.make()
        group.buttons[0].setToolTip('first')
        self.assertEqual(group.buttons[0].toolTip(), 'first')


class OneLabeledButton(unittest.TestCase):
    def test_a_coloured_label_joined_to_a_button(self):
        pair, plain = LabeledButton('Go', '1 waits', colour='orange'), LabeledButton('Go', '1 waits')
        for one in (pair, plain):
            self.addCleanup(one.deleteLater)
            self.assertEqual((one.text(), one.label()), ('Go', '1 waits'))
            self.assertIsInstance(one.button, AnyButton)
        self.assertIsInstance(Button('Go'), AnyButton)
        self.assertEqual(pair.sizeHint(), plain.sizeHint())
        self.assertNotEqual(pair.grab().toImage(), plain.grab().toImage(), 'the colour is drawn')


class Labeled(unittest.TestCase):
    def setUp(self):
        self.group = LabeledButtonGroup(OPTIONS, 'a', gap=10)
        self.changes = []
        self.group.valueChanged.connect(self.changes.append)
        # the least width at which the columns are equal (RowOrStackLayout), whatever the size of the text is
        widest = max(pair.minimumSizeHint().width() for pair in self.group.pairs)
        shown(self, self.group, 3 * widest + 2 * 10)

    def test_it_is_a_button_group(self):
        self.assertIsInstance(self.group, ButtonGroup)
        self.assertEqual((self.group.options(), self.group.value()), (['a', 'b', 'c'], 'a'))

    def test_each_option_is_a_button_with_text_and_a_label_with_its_unit(self):
        self.assertEqual([(self.group.text(k), self.group.unit(k)) for k in 'abc'],
                         [('1,234', 'words'), ('56', 'dictations'), ('7,890,123', 'tokens')])
        self.assertEqual([b.text() for b in self.group.buttons], ['1,234', '56', '7,890,123'])
        self.group.set_text('b', '99')
        self.group.set_unit('b', 'x')
        self.assertEqual((self.group.button('b').text(), self.group.unit('b')), ('99', 'x'))

    def test_the_chosen_button_is_primary_and_the_others_grey(self):
        self.assertEqual([self.group.button(k).variant for k in 'abc'], ['primary', 'default', 'default'])
        self.group.set_value('c')
        self.assertEqual([self.group.button(k).variant for k in 'abc'], ['default', 'default', 'primary'])

    def test_labeled_pair_click_on_label_chooses(self):
        QTest.mouseClick(self.group.button('b'), Qt.LeftButton)
        self.assertEqual(self.group.value(), 'b')
        pair = self.group.pairs[2]
        QTest.mouseClick(pair.label_widget, Qt.LeftButton)
        self.assertEqual(self.group.value(), 'c')
        self.assertEqual(self.changes, ['b', 'c'])

    def test_other_mouse_buttons_on_a_label_do_nothing(self):
        label = self.group.pairs[1].label_widget
        QTest.mouseClick(label, Qt.RightButton)
        QTest.mouseClick(label, Qt.MiddleButton)
        self.assertEqual((self.group.value(), self.changes), ('a', []))

    def test_one_tab_stop_left_right_home_end_move_the_choice(self):
        self.assertTrue(self.group.focusPolicy() & Qt.TabFocus)
        self.assertTrue(all(b.focusPolicy() == Qt.NoFocus for b in self.group.buttons))
        self.assertTrue(all(p.focusPolicy() == Qt.NoFocus for p in self.group.pairs))
        self.group.setFocus()
        for press, expected in ((Qt.Key_Right, 'b'), (Qt.Key_Right, 'c'), (Qt.Key_Right, 'c'),
                                (Qt.Key_Left, 'b'), (Qt.Key_End, 'c'), (Qt.Key_Home, 'a')):
            QTest.keyClick(self.group, press)
            self.assertEqual(self.group.value(), expected, press)

    def test_enter_return_and_space_choose_the_current_option(self):
        self.group.setFocus()
        QTest.keyClick(self.group, Qt.Key_Right)
        for press in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            QTest.keyClick(self.group, press)
            self.assertEqual(self.group.value(), 'b')
        self.assertEqual(self.changes, ['b'])

    def test_the_pairs_are_equal_columns_with_the_given_gap(self):
        pairs = self.group.pairs
        widths = [p.width() for p in pairs]
        self.assertLessEqual(max(widths) - min(widths), 1, widths)
        self.assertEqual(pairs[1].x() - (pairs[0].x() + pairs[0].width()), 10)

    def test_the_label_is_joined_to_the_button_and_as_tall_as_it(self):
        for pair in self.group.pairs:
            button, label = pair.button, pair.label_widget
            self.assertEqual(label.height(), button.height())
            self.assertEqual(label.x() + label.width(), pair.width())
            self.assertEqual(label.x(), button.x() + button.width() - 1)   # overlaps one column

    def test_the_chosen_button_is_the_active_primary_with_or_without_the_focus(self):
        self.group.setFocus()
        self.assertEqual(self.group.button('a').style_now().background.name(), ACTIVE_PRIMARY.lower())
        self.group.clearFocus()
        self.assertEqual(self.group.button('a').style_now().background.name(), ACTIVE_PRIMARY.lower())

    def test_tooltip_reaches_every_part(self):
        self.group.setToolTip('3 days')
        for pair in self.group.pairs:
            for part in (pair, pair.button, pair.label_widget):
                self.assertEqual(part.toolTip(), '3 days')

    def test_parts_show_a_pointing_hand(self):
        for pair in self.group.pairs:
            self.assertEqual(pair.cursor().shape(), Qt.PointingHandCursor)


class TheAppFont(unittest.TestCase):
    """The three review checks of the adoption plan, with the app's font (13 pt, zh-TW fallback)
    given to fomantic-qt by `apply_theme`, against fomantic-qt's own 14 px default."""

    PROBE = '''
        {setup}
        from PySide6.QtGui import QFontMetricsF
        from whispernib.ui.widgets.buttons import Button, ButtonGroup, LabeledButtonGroup
        text = {text!r}
        button = Button(text, 'primary')
        group = ButtonGroup([('a', text), ('b', text)], 'a')
        labeled = LabeledButtonGroup([('a', '1,234', text)], 'a')
        advance = QFontMetricsF(button.font()).horizontalAdvance(text)
        left, right = button.padding()[3], button.padding()[1]
        print(button.sizeHint().width(), button.sizeHint().height(), button.font().pixelSize(),
              advance, button.sizeHint().width() - left - right,
              group.sizeHint().width(), group.sizeHint().height(),
              labeled.sizeHint().width(), labeled.sizeHint().height())
    '''

    def probe(self, themed, text):
        setup = 'from whispernib.ui import theme; theme.apply_theme(app)' if themed else ''
        out = run_probe(self.PROBE.format(setup=setup, text=text))
        return [float(v) for v in out[-1].split()]

    def test_button_grows_with_the_app_font(self):
        default = self.probe(False, 'Apply')
        themed = self.probe(True, 'Apply')
        self.assertEqual(default[2], 14, 'control: fomantic-qt alone is at its 14 px')
        self.assertGreater(themed[2], 14)
        self.assertGreater(themed[0], default[0], 'the button is wider')
        self.assertGreater(themed[1], default[1], 'and taller')

    def test_button_group_grows_with_the_app_font(self):
        default = self.probe(False, 'Apply')
        themed = self.probe(True, 'Apply')
        self.assertGreater(themed[5], default[5])
        self.assertGreater(themed[6], default[6])

    def test_labeled_button_group_grows_with_the_app_font(self):
        default = self.probe(False, 'words')
        themed = self.probe(True, 'words')
        self.assertGreater(themed[7], default[7])
        self.assertGreater(themed[8], default[8])

    def test_button_fits_zh_tw_text(self):
        text = '只用於目前的模型，錄音後自動送出文字'
        width, height, pixel, advance, content = self.probe(True, text)[:5]
        self.assertGreater(pixel, 14)
        self.assertGreater(advance, 8 * pixel, 'control: a long Chinese label')
        self.assertGreaterEqual(content + 1, advance)           # the box holds the text
        self.assertGreaterEqual(height, pixel * 1.2)

    def test_button_group_fits_zh_tw_text(self):
        text = '本機模型'
        _w, _h, pixel, advance, _content, group_w, group_h, _lw, _lh = self.probe(True, text)
        self.assertGreaterEqual(group_w, 2 * advance, 'two members, each holds the text')

    @unittest.skip('a plain button has an intrinsic width (its text and padding): it never '
                   'stretches with its layout, so there is no layout width to follow (review '
                   'focus 3); the group that does is tested below')
    def test_button_follows_its_layout_width(self):
        pass

    def test_an_attached_group_follows_its_layout_width(self):
        host = QWidget()
        self.addCleanup(host.deleteLater)
        layout = QVBoxLayout(host)
        group = ButtonGroup([('a', 'Local'), ('b', 'API')], 'a', attached='top')
        layout.addWidget(group)
        host.resize(400, 100)
        host.show()
        APP.processEvents()
        narrow = sum(b.width() for b in group.buttons)
        host.resize(900, 100)
        APP.processEvents()
        wide = sum(b.width() for b in group.buttons)
        self.assertEqual(wide - narrow, 500)

    def test_a_button_keeps_its_size_when_the_layout_grows(self):
        host = QWidget()
        self.addCleanup(host.deleteLater)
        layout = QVBoxLayout(host)
        button = Button('OK')
        layout.addWidget(button, 0, Qt.AlignLeft)
        host.resize(400, 100)
        host.show()
        APP.processEvents()
        narrow = button.width()
        host.resize(900, 100)
        APP.processEvents()
        self.assertEqual(button.width(), narrow)
        self.assertEqual(button.width(), button.sizeHint().width())


class PublicApiOnly(unittest.TestCase):
    """The adapter reads no private name of fomantic-qt (an underscore name of its modules or of a
    button): a release of the library may rename any of them."""

    PATH = os.path.join(REPO, 'src', 'whispernib', 'ui', 'widgets', 'buttons.py')

    @staticmethod
    def private_names(source):
        tree = ast.parse(source)
        found = []
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith('fomantic_qt'):
                found += [(node.lineno, a.name) for a in node.names if a.name.startswith('_')]
                if any(part.startswith('_') for part in node.module.split('.')):
                    found.append((node.lineno, node.module))
            if isinstance(node, ast.Attribute) and node.attr.startswith('_') and not node.attr.startswith('__'):
                # `self._x` is the adapter's own; `joined._x`, `pair._x` or `button._x` is the library's
                if not (isinstance(node.value, ast.Name) and node.value.id in ('self', 'cls')):
                    found.append((node.lineno, node.attr))
        return found

    def test_no_private_name_of_the_library_is_used(self):
        with open(self.PATH, encoding='utf-8') as f:
            self.assertEqual(self.private_names(f.read()), [])

    def test_the_names_of_the_library_it_does_not_own_are_not_set_on_self(self):
        """`self._bg`, `self._icon_name` ... would be reads of the library's own state."""
        with open(self.PATH, encoding='utf-8') as f:
            source = f.read()
        for name in ('_bg', '_fg', '_ring', '_opacity', '_icon_name', '_labeled', '_loading',
                     '_spinner', '_hovered', '_layout', '_fitted', '_restyle', '_refresh', '_place'):
            with self.subTest(name=name):
                self.assertIsNone(re.search(rf'self\.{name}\b', source))

    def test_the_scan_finds_a_private_name_it_is_given(self):
        """Control: the scan reads a name that is there."""
        found = self.private_names('import fomantic_qt.button as b\nx = b.Button._restyle\n'
                                   'from fomantic_qt._box import draw_centred\n')
        self.assertEqual(sorted(name for _line, name in found), ['_restyle', 'fomantic_qt._box'])


class FomanticFeatures(unittest.TestCase):
    """What fomantic-qt 0.11 gives the buttons, as the app uses it."""

    def test_a_circular_icon_button_is_a_circle(self):
        button = shown(self, Button('', 'primary', icon='play', circular=True))
        self.assertTrue(button.is_circular())
        self.assertEqual(button.width(), button.height())
        self.assertEqual(button.corner_radius(0), button.height() / 2)

    def test_a_button_with_a_menu_opens_it_under_the_button_and_shows_a_caret(self):
        from PySide6.QtWidgets import QMenu
        button = shown(self, Button('Trigger'))
        plain = button.sizeHint().width()
        menu = QMenu(button)
        menu.addAction('one')
        button.set_menu(menu)
        self.assertIs(button.menu(), menu)
        self.assertGreater(button.sizeHint().width(), plain, 'the caret takes room')
        QTest.mousePress(button, Qt.LeftButton)
        self.assertTrue(menu.isVisible())
        menu.hide()
        QTest.mouseRelease(button, Qt.LeftButton)


class AppIcons(unittest.TestCase):
    def test_an_app_icon_name_is_accepted_by_a_fomantic_button(self):
        from whispernib.ui.widgets.buttons import app_icon
        name = app_icon('download-simple')
        self.assertEqual(app_icon('download-simple'), name, 'registering twice is harmless')
        button = Button('下載', icon='download-simple')
        self.assertIsNotNone(button.icon_rect())
        self.assertEqual(button.icon_name(), 'download-simple')

    def test_an_app_icon_reads_its_files_once(self):
        from unittest import mock
        from fomantic_qt import icon as fomantic_icon
        from whispernib.ui.widgets import buttons
        with mock.patch.dict(buttons._registered_from, clear=True), \
                mock.patch.object(fomantic_icon, 'register',
                                  side_effect=fomantic_icon.register) as register:
            for _ in range(3):
                buttons.app_icon('download-simple')
            self.assertEqual(register.call_count, 1)
            buttons.app_icon('trash')
            self.assertEqual(register.call_count, 2)

    def test_set_icon_changes_the_icon_of_a_button_that_exists(self):
        button = shown(self, Button('下載', 'primary', icon='download-simple'))
        plain = shown(self, Button('下載', 'primary'))
        with_icon = button.sizeHint()
        button.set_icon(None)
        self.assertEqual((button.icon_name(), button.icon_rect()), (None, None))
        self.assertEqual(button.sizeHint(), plain.sizeHint(), 'the same button as one made without')
        button.set_icon('trash')
        self.assertEqual(button.icon_name(), 'trash')
        self.assertEqual(button.sizeHint(), with_icon, 'a different icon is as wide as the first')
        self.assertEqual(button.kind, 'primary')

    def test_an_icon_only_button_keeps_its_accessible_name_when_its_icon_changes(self):
        button = Button('', icon='play')
        button.set_icon('pause')
        button.setToolTip('Play / pause')
        self.assertEqual(button.accessibleName(), 'Play / pause')

    def test_a_fomantic_icon_name_is_used_as_it_is(self):
        self.assertIsNotNone(Button('', icon='check').icon_rect())

    def test_an_icon_the_app_does_not_ship_is_refused(self):
        with self.assertRaises(Exception):
            Button('x', icon='no-such-icon')


if __name__ == '__main__':
    unittest.main()
