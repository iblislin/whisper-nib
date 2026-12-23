# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.8 item 4: `misc.status_position`, where the floating status label sits (top, bottom, left or
right of the screen the pointer is on), shown right after 「顯示狀態視窗」.

- the setting: a four-option string, default top, live, portable, greyed with the reason while the
  status window is off, a button group because the labels fit one row in both languages;
- the label: top and bottom centred horizontally, left and right centred vertically, the same
  rem-based margin from the edge, on the available area (never over the taskbar); the REC ->
  Transcribing width animation keeps the anchored side still.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests -p test_status_position.py
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from i18n_support import back_to_source, use_language, zh_tw_module  # noqa: E402
zh_tw_module(globals())

from PySide6.QtCore import QRect, Qt  # noqa: E402
from PySide6.QtGui import QFontInfo  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])

from whisperwriter import config_models  # noqa: E402
from whisperwriter import i18n  # noqa: E402
from whisperwriter.ui.widgets.buttons import ButtonGroup  # noqa: E402
from test_settings_conformance import (  # noqa: E402
    ENVIRONMENTS, env_window, minimum_control_width, option_labels, themed, width_of,
)
from test_settings_layout import tab_order  # noqa: E402
from whisperwriter.ui import label_place, rec_indicator  # noqa: E402
from whisperwriter.ui.label_style import BAR, STYLES  # noqa: E402
from whisperwriter.ui.rec_indicator import RecIndicator  # noqa: E402

PATH = 'misc.status_position'
SCREEN = QRect(0, 0, 1920, 1080)        # a fake 1920 x 1080 screen, nothing reserved


def schema_meta(path):
    node = config_models.ui_schema()
    for key in path.split('.'):
        node = node[key]
    return node


class TheSetting(unittest.TestCase):
    def test_four_options_top_by_default(self):
        meta = schema_meta(PATH)
        self.assertEqual(meta['options'], ['top', 'bottom', 'left', 'right'])
        self.assertEqual(meta['value'], 'top')

    def test_live_and_portable_and_shown_on_the_recording_tab_after_the_switch(self):
        meta = schema_meta(PATH)
        self.assertEqual((meta['apply'], meta['portability']), ('live', 'portable'))
        self.assertEqual((meta['tab'], meta['section']), ('recording_options', 'Feedback'))
        self.assertEqual(meta['display_after'], 'misc.status_indicator')

    def test_it_is_laid_out_right_after_show_status_window(self):
        w = env_window(self, ENVIRONMENTS['linux (all tools)'])
        fields = [path for kind, path in tab_order(w, 'recording_options') if kind == 'field']
        self.assertEqual(fields[fields.index('misc.status_indicator') + 1], PATH)

    def test_a_new_key_with_a_default_needs_no_schema_step(self):
        # rc.8 added the key while version 4 was current, without a step of its own: a
        # version-4 file without it upgrades without gaining it, and the default fills it in
        from whisperwriter import config_upgrade
        config = {'schema_version': 4, 'misc': {}}
        config_upgrade.upgrade(config)
        self.assertEqual(config, {'misc': {}})
        self.assertEqual(config_models.Config().misc.status_position, 'top')

    def test_a_value_that_is_not_an_edge_is_a_problem_not_a_crash(self):
        with self.assertRaises(Exception):
            config_models.Config(misc={'status_position': 'middle'})


class TheWidget(unittest.TestCase):
    """ui-design.md: exactly four options is a button group only if the labels fit ONE row at the
    window's minimum width in every language; measured here with the real buttons."""

    def test_the_labels_fit_one_row_in_both_languages_so_it_is_a_button_group(self):
        themed(self)
        w = env_window(self, ENVIRONMENTS['linux (all tools)'])
        budget = minimum_control_width(self, w)
        setting = w.settings[PATH]
        measured = {language: width_of(labels)
                    for language, labels in option_labels(setting, setting.meta['options']).items()}
        self.assertEqual(sorted(measured), sorted(i18n.LANGUAGES))
        print(f'\nstatus_position labels at the minimum width: budget {budget} px, '
              f'needs {measured}')
        for language, width in measured.items():
            self.assertLessEqual(width, budget, language)
        self.assertIsInstance(setting.widget, ButtonGroup)
        self.assertEqual(setting.kind, 'button_group')

    def test_the_labels_in_both_languages(self):
        w = env_window(self, ENVIRONMENTS['linux (all tools)'])
        setting = w.settings[PATH]
        labels = option_labels(setting, setting.meta['options'])
        self.assertEqual(labels['zh_TW'], ['上方', '下方', '左方', '右方'])
        self.assertEqual(labels['en'], ['Top', 'Bottom', 'Left', 'Right'])

    def test_the_title_is_translated(self):
        w = env_window(self, ENVIRONMENTS['linux (all tools)'])
        self.assertEqual(w.settings[PATH].field.label_text(), '狀態視窗位置')

    def test_it_is_greyed_with_the_reason_while_the_status_window_is_off_and_keeps_its_value(self):
        w = env_window(self, ENVIRONMENTS['linux (all tools)'], **{PATH: 'left'})
        position, switch = w.settings[PATH], w.settings['misc.status_indicator']
        self.assertTrue(position.field.control.isEnabled())
        switch.set_value(False)
        self.assertFalse(position.field.control.isEnabled())
        self.assertIn('顯示狀態視窗', position.field.control.toolTip())    # the reason
        self.assertEqual(position.value(), 'left')                          # never cleared
        switch.set_value(True)
        self.assertTrue(position.field.control.isEnabled())
        self.assertEqual(position.value(), 'left')


class TheLabel(unittest.TestCase):
    def setUp(self):
        self.position = 'top'
        self.badge = RecIndicator(position_source=lambda: self.position)
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.hide)
        screen = mock.MagicMock()
        screen.availableGeometry.return_value = SCREEN
        screen.geometry.return_value = SCREEN
        patcher = mock.patch.object(rec_indicator.QApplication, 'screenAt', return_value=screen)
        patcher.start()
        self.addCleanup(patcher.stop)

    @property
    def margin(self):
        # a screen 1080 px high: 0.75 of the reference size (#253)
        return round(12 / 14 * QFontInfo(QApplication.font()).pixelSize() * 0.75)

    def show(self, position, status='recording'):
        self.position = position
        self.badge.updateStatus(status)
        return self.badge.geometry()

    def test_top_is_centred_with_the_margin_below_the_top_edge(self):
        g = self.show('top')
        self.assertEqual(g.top(), SCREEN.top() + self.margin)
        self.assertLessEqual(abs(g.center().x() - SCREEN.center().x()), 1)

    def test_bottom_is_centred_with_the_margin_above_the_bottom_edge(self):
        g = self.show('bottom')
        self.assertEqual(g.y() + g.height(), SCREEN.top() + SCREEN.height() - self.margin)
        self.assertLessEqual(abs(g.center().x() - SCREEN.center().x()), 1)

    def test_left_is_centred_vertically_with_the_margin_from_the_left_edge(self):
        g = self.show('left')
        self.assertEqual(g.left(), SCREEN.left() + self.margin)
        self.assertLessEqual(abs(g.center().y() - SCREEN.center().y()), 1)

    def test_right_is_centred_vertically_with_the_margin_from_the_right_edge(self):
        g = self.show('right')
        self.assertEqual(g.x() + g.width(), SCREEN.left() + SCREEN.width() - self.margin)
        self.assertLessEqual(abs(g.center().y() - SCREEN.center().y()), 1)

    def test_every_placement_is_inside_the_available_area(self):
        for position in rec_indicator.POSITIONS:
            for status in ('recording', 'transcribing', 'error'):
                self.assertTrue(SCREEN.contains(self.show(position, status)), (position, status))

    def test_the_setting_applies_to_the_next_label_shown(self):
        first = self.show('top')
        second = self.show('bottom')
        self.assertLess(first.y(), second.y())

    def test_an_unknown_value_falls_back_to_the_top(self):
        self.assertEqual(self.show('middle'), self.show('top'))

    def test_the_default_reads_the_setting(self):
        from test_settings_widgets import patched_config
        from whisperwriter.utils import ConfigManager
        patched_config(self, **{PATH: 'right'})
        badge = RecIndicator()
        self.addCleanup(badge.deleteLater)
        self.addCleanup(badge.hide)
        self.assertEqual(badge.position(), 'right')
        ConfigManager.set_config_value('bottom', 'misc', 'status_position')
        self.assertEqual(badge.position(), 'bottom')

    def test_without_a_loaded_configuration_it_is_the_top(self):
        from whisperwriter.utils import ConfigManager
        with mock.patch.object(ConfigManager, '_instance', None):
            self.assertEqual(RecIndicator().position(), 'top')

    def test_the_morph_keeps_the_anchored_side_still(self):
        # REC is wider than Transcribing: while the width shrinks, the centre (top, bottom) or
        # the screen-side edge (left, right) must not move
        for position in rec_indicator.POSITIONS:
            self.position = position
            self.badge.updateStatus('recording')
            start = self.badge.geometry()
            self.badge.updateStatus('transcribing')       # starts the morph from the REC width
            seen = []
            for progress in (0.0, 0.5, 1.0):
                self.badge._morph_frame(progress)
                seen.append(self.badge.geometry())
            self.assertLess(seen[-1].width(), start.width(), position)
            for g in seen:
                if position in ('top', 'bottom'):
                    self.assertLessEqual(abs(g.center().x() - start.center().x()), 1, position)
                elif position == 'left':
                    self.assertEqual(g.left(), start.left(), position)
                else:
                    self.assertEqual(g.right(), start.right(), position)
                if position == 'top':
                    self.assertEqual(g.top(), start.top())
                if position == 'bottom':
                    self.assertEqual(g.bottom(), start.bottom())
            self.badge.hide()


class CustomPlace(unittest.TestCase):
    """#254: `custom` puts the label where `misc.status_place` says, a share of the free room."""

    def setUp(self):
        self.position = label_place.CUSTOM
        self.place = {'x': .5, 'y': 0.}
        self.style = BAR
        self.screen = SCREEN
        self.badge = RecIndicator(position_source=lambda: self.position,
                                  place_source=lambda: self.place,
                                  style_source=lambda: self.style,
                                  playful_source=lambda: False,
                                  transcript_typing_source=lambda: 0)
        screen = mock.MagicMock()
        screen.availableGeometry.side_effect = lambda: self.screen
        screen.geometry.side_effect = lambda: self.screen
        self.badge._screen_for_label = lambda: screen
        self.addCleanup(self.badge.deleteLater)
        self.addCleanup(self.badge.transcript_box().hide)
        self.addCleanup(self.badge.hide)

    def at(self, x, y, size):
        """Where something of `size` belongs at (x, y) of the screen, by the one formula."""
        margin = self.badge._edge_margin()
        return label_place.spot(self.screen, margin, label_place.Place(x, y), size)

    def show(self, status='recording'):
        self.badge.updateStatus('idle')
        self.badge.hide()
        self.badge.updateStatus(status)
        self.badge.morph.stop()
        return self.badge.geometry()

    def test_custom_uses_the_stored_place(self):
        for x, y in ((0., 0.), (1., 1.), (.31, .77)):
            self.place = {'x': x, 'y': y}
            g = self.show()
            self.assertEqual(self.badge.position(), 'custom')
            self.assertEqual(g.topLeft(), self.at(x, y, g.size()), (x, y))
        margin = self.badge._edge_margin()
        self.place = {'x': 1., 'y': 1.}
        g = self.show()
        self.assertEqual((g.x() + g.width(), g.y() + g.height()),
                         (SCREEN.width() - margin, SCREEN.height() - margin))

    def test_custom_at_the_four_shares_is_the_fixed_position(self):
        for name in ('bar', 'ring', 'round', 'wavy'):
            self.style = STYLES[name]
            for status in ('recording', 'transcribing'):
                for position, place in label_place.PLACES.items():
                    self.position = position
                    fixed = self.show(status)
                    self.position, self.place = label_place.CUSTOM, place._asdict()
                    self.assertEqual(self.show(status), fixed, (name, status, position))

    def test_the_morph_stays_inside_at_any_share(self):
        self.screen = QRect(0, 0, 960, 492)         # the smallest screen of test_label_scale
        for x in (0., .1, .31, .9, 1.):
            for y in (0., .77, 1.):
                self.place = {'x': x, 'y': y}
                self.show()
                self.badge.updateStatus('transcribing')
                self.badge.morph.stop()             # its frames are taken by hand
                widths = set()
                for frame in range(11):
                    self.badge._morph_frame(frame / 10)
                    g = self.badge.geometry()
                    widths.add(g.width())
                    self.assertTrue(self.screen.contains(g), (x, y, frame, g))
                    self.assertEqual(g.topLeft(), self.at(x, y, g.size()), (x, y, frame))
                self.assertGreater(len(widths), 2)

    def test_the_box_is_above_in_the_lower_half_and_the_corners_join_there(self):
        for y, edge in ((.77, 'top'), (.51, 'top'), (.5, 'bottom'), (.2, 'bottom')):
            self.place = {'x': .31, 'y': y}
            label = self.show()
            self.badge.set_session_text('今天天氣很好')
            box = self.badge.transcript_box().geometry()
            self.assertEqual(self.badge.shared_edge(), edge, y)
            if edge == 'top':
                self.assertEqual(box.bottom() + 1, label.top(), y)
            else:
                self.assertEqual(box.top(), label.bottom() + 1, y)
            self.badge.end_session_text()

    def test_a_changed_resolution_gives_the_same_share(self):
        self.place = {'x': .31, 'y': .77}
        first = self.show()
        self.screen = QRect(0, 0, 3840, 2112)
        second = self.show()
        self.assertEqual(second.topLeft(), self.at(.31, .77, second.size()))
        self.assertGreater(second.x(), first.x())
        self.assertGreater(second.y(), first.y())

    def test_the_label_never_takes_the_mouse_or_the_focus(self):
        fixed = RecIndicator(position_source=lambda: 'top')
        self.addCleanup(fixed.deleteLater)
        self.addCleanup(fixed.hide)
        fixed.updateStatus('recording')
        self.place = {'x': .31, 'y': .77}
        self.show()
        for widget in (self.badge, self.badge.transcript_box()):
            self.assertEqual(widget.windowFlags(), fixed.windowFlags())
            self.assertEqual(widget.focusPolicy(), Qt.NoFocus)
            for attribute in (Qt.WA_ShowWithoutActivating, Qt.WA_TransparentForMouseEvents):
                self.assertTrue(widget.testAttribute(attribute), attribute)
        for flag in (Qt.WindowTransparentForInput, Qt.WindowDoesNotAcceptFocus,
                     Qt.X11BypassWindowManagerHint):
            self.assertTrue(self.badge.windowFlags() & flag, flag)

    def test_the_default_reads_the_setting(self):
        # `misc.status_place` is not a setting yet (#254 T4): the source asks for it all the same
        stored = {('misc', 'status_place'): {'x': .31, 'y': .77},
                  ('misc', 'status_position'): 'custom'}
        with mock.patch('whisperwriter.utils.ConfigManager.get_config_value',
                        side_effect=lambda *keys: stored.get(keys)):
            self.assertEqual(RecIndicator._configured_place(), {'x': .31, 'y': .77})
            badge = RecIndicator()
            self.addCleanup(badge.deleteLater)
            self.addCleanup(badge.hide)
            screen = mock.MagicMock()
            screen.availableGeometry.return_value = SCREEN
            screen.geometry.return_value = SCREEN
            badge._screen_for_label = lambda: screen
            badge.updateStatus('recording')
            self.assertEqual(badge.geometry().topLeft(),
                             label_place.spot(SCREEN, badge._edge_margin(),
                                              label_place.Place(.31, .77), badge.size()))

    def test_without_a_stored_place_it_is_the_top_centre(self):
        self.place = None
        g = self.show()
        self.position = 'top'
        self.assertEqual(g, self.show())


if __name__ == '__main__':
    unittest.main()
