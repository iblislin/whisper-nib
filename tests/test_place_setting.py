# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#254 step 2: the settings of the status window's free place.

- `misc.status_position` has a fifth option, `custom`; `misc.status_place` is where that is, {x, y},
  each a share of the free room (ui/label_place.py). Neither needs a schema step;
- the window shows the place as the button 「調整位置」 in the position's row (`ui(beside=...)`), greyed
  unless custom is chosen and the desktop lets the program place windows; the button opens nothing
  yet (T7);
- export, import and the review carry it.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_place_setting
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import ast
import tempfile
import unittest
from unittest import mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
from i18n_support import use_language, zh_tw_module  # noqa: E402
zh_tw_module(globals())

import yaml  # noqa: E402
from PySide6.QtCore import QPoint, QRect, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication([])

from whispernib import config_models, config_upgrade, i18n  # noqa: E402
from whispernib.ui import setting_actions, theme  # noqa: E402
from whispernib.ui.place_button import PlaceButton  # noqa: E402
from whispernib.ui.widgets.buttons import ButtonGroup  # noqa: E402
from whispernib.utils import ConfigManager  # noqa: E402
from whispernib.wayland import session as wayland_session  # noqa: E402
from test_settings_conformance import env_window, themed  # noqa: E402
from test_settings_widgets import patched_config  # noqa: E402

PATH = 'misc.status_position'
PLACE = 'misc.status_place'
KEYS = ('misc', 'status_place')
TOP = {'x': 0.5, 'y': 0.0}
BAD = ('top', 3, None, [0.1, 0.2], {}, {'x': 0.1}, {'x': '0.1', 'y': 0.2}, {'x': True, 'y': 0.2},
       {'x': -0.1, 'y': 0.2}, {'x': 0.1, 'y': 1.1}, {'x': float('nan'), 'y': 0.2})


class TheKeys(unittest.TestCase):
    def test_custom_is_the_fifth_option(self):
        schema = config_models.ui_schema()['misc']
        self.assertEqual(schema['status_position']['options'],
                         ['top', 'bottom', 'left', 'right', 'custom'])
        self.assertEqual(schema['status_position']['value'], 'top')
        self.assertEqual(schema['status_place']['type'], 'place')
        self.assertEqual(schema['status_place']['value'], TOP)
        self.assertEqual((schema['status_place']['apply'], schema['status_place']['portability']),
                         ('live', 'portable'))

    def test_a_file_without_the_keys_has_the_defaults_and_needs_no_schema_step(self):
        config = {'schema_version': config_models.SCHEMA_VERSION, 'misc': {}}
        config_upgrade.upgrade(config)
        self.assertNotIn('status_place', config.get('misc', {}))
        self.assertEqual(config_models.Config().misc.status_position, 'top')
        self.assertEqual(config_models.Config().misc.status_place, TOP)

    def test_the_models_refuse_what_read_place_refuses(self):
        for value in BAD:
            with self.subTest(value=value):
                self.assertIsNotNone(config_models.field_error(KEYS, value))
        for value in (TOP, {'x': 0, 'y': 1}, {'x': 0.31, 'y': 0.77}):
            with self.subTest(value=value):
                self.assertIsNone(config_models.field_error(KEYS, value))


class AFile(unittest.TestCase):
    """A whole configuration file read by the program's own loader."""

    def load(self, misc):
        from whispernib.utils import ConfigManager
        folder = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__('shutil').rmtree(folder, ignore_errors=True))
        path = os.path.join(folder, 'config.yaml')
        with open(path, 'w', encoding='utf-8') as f:
            yaml.safe_dump({'schema_version': config_models.SCHEMA_VERSION, 'misc': misc}, f)
        manager = ConfigManager()
        manager.schema = manager.load_config_schema()
        manager.config = manager.load_default_config()
        manager.load_user_config(path)
        return manager

    def test_bad_places_are_reported_and_become_the_default(self):
        for value in ('top', {'x': 0.1, 'y': 7}, {'x': 'left', 'y': 0.2}):
            with self.subTest(value=value):
                manager = self.load({'status_place': value, 'status_position': 'custom',
                                     'status_opacity': 42})
                self.assertEqual(manager.config['misc']['status_place'], TOP)
                self.assertEqual(manager.config['misc']['status_position'], 'custom')
                self.assertEqual(manager.config['misc']['status_opacity'], 42)      # the rest stays
                self.assertIn('misc.status_place', [path for path, _ in manager.problems])

    def test_one_axis_in_a_file_is_completed_by_the_default(self):
        # a file is laid over the defaults key by key, a mapping inside it too
        manager = self.load({'status_place': {'x': 0.31}})
        self.assertEqual(manager.config['misc']['status_place'], {'x': 0.31, 'y': 0.0})
        self.assertEqual(manager.problems, [])


LINUX = config_models.Environment('linux', frozenset({'ctranslate2', 'placed_windows'}))
NO_PLACING = config_models.Environment('linux', frozenset({'ctranslate2'}))


class Window(unittest.TestCase):
    def open(self, environment=LINUX, **values):
        self.window = env_window(self, environment, **values)
        self.position = self.window.settings[PATH]
        self.place = self.window.settings[PLACE]
        self.button = self.place.widget
        return self.window

    def bar(self):
        return self.position.field.bar_colour()

    def test_the_button_stands_in_the_row_of_the_position(self):
        self.open()
        self.assertEqual(self.position.kind, 'button_group')      # #485: five buttons, one row
        self.assertIsInstance(self.position.widget, ButtonGroup)
        self.assertIsInstance(self.button, PlaceButton)
        self.assertIs(self.place.field, self.position.field)
        self.assertEqual(self.button.text(), '調整位置')
        self.assertTrue(self.position.field.isAncestorOf(self.button))
        self.assertEqual([w.objectName() for w in self.position.field.companions],
                         ['preview_status_position_button', 'misc_status_place_input'])
        self.position.set_value('custom')       # (greyed, it says why: its own test below)
        self.assertEqual(self.button.toolTip(), self.position.widget.toolTip())

    def test_the_row_breaks_only_where_the_three_do_not_fit_and_the_page_is_not_wider(self):
        # the widths decide, not the language: at the window's smallest width, and at a wide one
        for language in i18n.LANGUAGES:
            for extra in (0, 600):
                with self.subTest(language=language, extra=extra):
                    use_language(language)
                    self.addCleanup(use_language, 'zh_TW')
                    themed(self)
                    self.open()
                    window = self.window
                    window.resize(window.minimumSize().width() + extra, window.minimumHeight())
                    page = window.tab_pages['recording_options']
                    window.tabs.setCurrentIndex(window.tabs.indexOf(page))
                    window.show()
                    self.addCleanup(window.hide)
                    APP.processEvents()
                    field = self.position.field

                    def place(widget):
                        return QRect(widget.mapTo(field, QPoint(0, 0)), widget.size())

                    control = place(field.control)
                    buttons = [place(button) for button in (*field.action_buttons, self.button)]
                    self.assertEqual(len(buttons), 2)
                    for rect in (control, *buttons):
                        self.assertTrue(field.rect().contains(rect), rect)
                    needed = (field.body.minimumSizeHint().width()
                              + sum(rect.width() for rect in buttons) + 2 * field._gap)
                    broken = [rect.top() > control.bottom() for rect in buttons]
                    self.assertEqual(broken, [needed > field._host.width()] * 2,
                                     (needed, field._host.width()))
                    if extra:
                        self.assertEqual(broken, [False, False])        # the control: room
                    self.assertLessEqual(page.widget().minimumSizeHint().width(),
                                         page.viewport().width())

    def test_the_button_is_greyed_for_a_fixed_position(self):
        self.open()
        self.assertFalse(self.button.isEnabled())
        self.position.set_value('custom')
        self.assertTrue(self.button.isEnabled())
        switch = self.window.settings['misc.status_indicator']
        switch.set_value(False)
        self.assertFalse(self.button.isEnabled())
        switch.set_value(True)
        self.assertTrue(self.button.isEnabled())
        self.position.set_value('left')
        self.assertFalse(self.button.isEnabled())
        self.assertTrue(self.position.field.control.isEnabled())    # the position itself is not

    def test_the_greyed_button_says_why(self):
        texts = {
            'zh_TW': ('只有「狀態視窗位置」是「自訂」時才有作用。', '顯示狀態視窗', 'XWayland'),
            'en': ('Only has an effect while Status window position is Custom.',
                   'Show status window', 'XWayland'),
        }
        for language in i18n.LANGUAGES:
            with self.subTest(language=language):
                use_language(language)
                self.addCleanup(use_language, 'zh_TW')
                fixed, switched_off, no_placing = texts[language]
                self.open()
                self.assertEqual(self.button.toolTip(), fixed)
                self.position.set_value('custom')           # works: the field's own text
                self.assertEqual(self.button.toolTip(), self.position.widget.toolTip())
                self.assertNotIn(fixed, self.button.toolTip())
                self.window.settings['misc.status_indicator'].set_value(False)
                self.assertIn(switched_off, self.button.toolTip())
                self.assertNotIn('\n', self.button.toolTip())   # the reason, not the field's text
                self.open(NO_PLACING, **{PATH: 'custom'})
                self.assertIn(no_placing, self.button.toolTip())
                self.assertNotIn('\n', self.button.toolTip())

    def test_the_click_is_reported(self):
        self.open(**{PATH: 'custom'})
        clicks = []
        self.button.clicked.connect(lambda *_: clicks.append(1))
        self.button.click()
        self.assertEqual(clicks, [1])

    def test_choosing_custom_starts_from_the_position_shown(self):
        for position, place in (('top', TOP), ('bottom', {'x': 0.5, 'y': 1.0}),
                                ('left', {'x': 0.0, 'y': 0.5}), ('right', {'x': 1.0, 'y': 0.5})):
            with self.subTest(position=position):
                self.open(**{PATH: position})
                self.assertEqual(self.button.value(), TOP)
                self.position.set_value('custom')
                self.assertEqual(self.button.value(), place)

    def test_a_place_that_was_chosen_is_not_replaced(self):
        kept = {'x': 0.31, 'y': 0.77}
        self.open(**{PATH: 'bottom', PLACE: kept})
        self.position.set_value('custom')
        self.assertEqual(self.button.value(), kept)

    def apply(self):
        with mock.patch.object(ConfigManager, 'save_config'):
            self.assertEqual(self.window.apply_settings(), 'live')

    def test_custom_and_back_again_leaves_nothing_to_apply(self):
        for position in ('top', 'bottom', 'left', 'right'):
            with self.subTest(position=position):
                self.open(**{PATH: position})
                self.position.set_value('custom')
                self.position.set_value(position)
                self.assertEqual(self.button.value(), TOP)
                self.assertIsNone(self.bar())
                self.assertFalse(self.window.apply_button.isEnabled())

    def test_custom_by_way_of_another_position_starts_from_the_applied_one(self):
        # where the label stands on the screen, not an option that was only looked at
        self.open(**{PATH: 'bottom'})
        self.position.set_value('custom')
        self.position.set_value('left')
        self.position.set_value('custom')
        self.assertEqual(self.button.value(), {'x': 0.5, 'y': 1.0})

    def test_the_down_key_to_custom_starts_from_the_applied_position(self):
        # #485: the position is a button group, so each press chooses the next button (no list to
        # open first); the last one before custom is 右方
        for applied, presses, place in (('top', 4, TOP), ('bottom', 3, {'x': 0.5, 'y': 1.0})):
            with self.subTest(applied=applied):
                self.open(**{PATH: applied})
                self.window.tabs.setCurrentIndex(
                    self.window.tabs.indexOf(self.window.tab_pages['recording_options']))
                self.window.show()
                self.addCleanup(self.window.hide)
                APP.processEvents()
                group = self.position.widget            # what takes the keys
                seen = []
                for _ in range(presses):
                    QTest.keyClick(group, Qt.Key_Down)
                    seen.append(self.position.value())
                self.assertEqual(seen[-2:], ['right', 'custom'])
                self.assertEqual(self.button.value(), place)
                for _ in range(presses):
                    QTest.keyClick(group, Qt.Key_Up)
                self.assertEqual(self.position.value(), applied)
                self.assertEqual(self.button.value(), TOP)
                self.assertIsNone(self.bar())

    def test_an_applied_position_is_the_one_the_next_custom_starts_from(self):
        self.open(**{PATH: 'top'})
        self.position.set_value('left')
        self.apply()
        self.position.set_value('custom')
        self.assertEqual(self.button.value(), {'x': 0.0, 'y': 0.5})
        self.apply()                                    # kept from now on
        self.position.set_value('right')
        self.position.set_value('custom')
        self.assertEqual(self.button.value(), {'x': 0.0, 'y': 0.5})

    def test_from_an_applied_custom_at_the_top_it_stays_at_the_top(self):
        self.open(**{PATH: 'custom', PLACE: TOP})
        self.position.set_value('left')
        self.position.set_value('custom')
        self.assertEqual(self.button.value(), TOP)
        self.assertIsNone(self.bar())

    def test_an_adjusted_place_survives_the_way_back(self):
        # the second one is the place the button had just taken: set by hand, it is the user's
        for adjusted in ({'x': 0.2, 'y': 0.6}, {'x': 0.5, 'y': 1.0}):
            with self.subTest(adjusted=adjusted):
                self.open(**{PATH: 'bottom'})
                self.position.set_value('custom')
                self.button.set_value(adjusted)
                self.position.set_value('bottom')
                self.assertEqual(self.button.value(), adjusted)
                self.position.set_value('custom')
                self.assertEqual(self.button.value(), adjusted)

    def test_an_applied_place_is_the_files_and_stays(self):
        self.open(**{PATH: 'bottom'})
        self.position.set_value('custom')
        self.apply()
        self.position.set_value('bottom')
        self.assertEqual(self.button.value(), {'x': 0.5, 'y': 1.0})

    def test_back_to_top_and_to_custom_keeps_the_place(self):
        self.open(**{PATH: 'custom', PLACE: {'x': 0.31, 'y': 0.77}})
        self.button.set_value({'x': 0.2, 'y': 0.6})
        self.position.set_value('top')
        self.position.set_value('custom')
        self.assertEqual(self.button.value(), {'x': 0.2, 'y': 0.6})

    def test_an_edited_place_marks_the_field_and_the_tab_and_apply_writes_it(self):
        self.open(**{PATH: 'custom'})
        index = self.window.tabs.indexOf(self.window.tab_pages['recording_options'])
        self.assertIsNone(self.bar())
        self.assertFalse(self.window.apply_button.isEnabled())
        self.button.set_value({'x': 0.31, 'y': 0.77})
        self.assertEqual(self.bar(), theme.ORANGE)
        self.assertEqual(self.window.tabs.tab_mark(index), theme.ORANGE)
        self.assertTrue(self.window.apply_button.isEnabled())
        with mock.patch.object(ConfigManager, 'save_config'):
            self.assertEqual(self.window.apply_settings(), 'live')
        self.assertEqual(ConfigManager.get_config_value(*KEYS), {'x': 0.31, 'y': 0.77})
        self.assertIsNone(self.bar())
        self.assertIsNone(self.window.tabs.tab_mark(index))

    def test_an_edited_position_keeps_its_bar_beside_an_unchanged_place(self):
        self.open(**{PATH: 'left'})
        self.position.set_value('right')
        self.assertEqual(self.bar(), theme.ORANGE)

    def test_the_shared_field_shows_the_error_of_either_setting(self):
        self.open(**{PATH: 'custom'})
        field = self.position.field
        for path in (PATH, PLACE):
            with self.subTest(path=path):
                with mock.patch.object(self.window, 'model_errors', return_value={path: 'wrong'}):
                    self.window.refresh_validation()
                    self.assertEqual(field.error(), 'wrong')
                    self.assertFalse(self.window.ok_button.isEnabled())
                self.window.refresh_validation()
                self.assertEqual(field.error(), '')

    def test_reset_puts_it_back(self):
        self.open()             # the defaults, which is what a reload gives back here
        self.position.set_value('custom')
        self.button.set_value({'x': 0.31, 'y': 0.77})
        self.window.reset_settings()
        self.assertEqual((self.position.value(), self.button.value()), ('top', TOP))
        self.assertIsNone(self.bar())
        self.assertFalse(self.button.isEnabled())

    def test_custom_is_greyed_with_the_reason_without_xwayland(self):
        self.open(NO_PLACING, **{PATH: 'custom', PLACE: {'x': 0.31, 'y': 0.77}})
        group = self.position.widget
        custom = group.buttons[group.options().index('custom')]
        self.assertFalse(custom.isEnabled())
        self.assertIn('XWayland', custom.toolTip())
        self.assertEqual(self.position.value(), 'custom')              # stays stored
        self.assertEqual(self.button.value(), {'x': 0.31, 'y': 0.77})
        self.assertFalse(self.button.isEnabled())


class TheFiveButtons(unittest.TestCase):
    """#485: the position is a row of five buttons, in both languages at the smallest width. A
    click chooses a position, the arrow keys move the choice, and a greyed one is skipped."""

    OPTIONS = ['top', 'bottom', 'left', 'right', 'custom']

    def show_window(self, environment=LINUX, **values):
        self.window = env_window(self, environment, **values)
        self.position = self.window.settings[PATH]
        window = self.window
        window.resize(window.minimumSize())
        window.tabs.setCurrentIndex(window.tabs.indexOf(window.tab_pages['recording_options']))
        window.show()
        self.addCleanup(window.hide)
        APP.processEvents()
        return self.position.widget

    def test_a_row_of_five_buttons_in_both_languages_at_the_smallest_width(self):
        for language in i18n.LANGUAGES:
            with self.subTest(language=language):
                use_language(language)
                self.addCleanup(use_language, 'zh_TW')
                themed(self)
                group = self.show_window()
                field = self.position.field
                self.assertEqual(self.position.kind, 'button_group')
                self.assertEqual(group.options(), self.OPTIONS)
                places = [QRect(button.mapTo(field, QPoint(0, 0)), button.size())
                          for button in group.buttons]
                self.assertEqual({place.top() for place in places}, {places[0].top()})   # one row
                for place in places:
                    self.assertTrue(field.rect().contains(place), (language, place))

    def test_a_click_on_each_of_the_five_sets_that_position(self):
        group = self.show_window()
        for option in self.OPTIONS:
            with self.subTest(option=option):
                group.buttons[group.options().index(option)].click()
                self.assertEqual(self.position.value(), option)

    def test_the_arrow_keys_move_the_choice(self):
        group = self.show_window()
        group.set_value('top')
        steps = ((Qt.Key_Right, 'bottom'), (Qt.Key_Right, 'left'), (Qt.Key_Left, 'bottom'))
        for key, expected in steps:
            with self.subTest(key=key, expected=expected):
                QTest.keyClick(group, key)
                self.assertEqual(self.position.value(), expected)

    def test_the_arrow_keys_skip_a_greyed_custom(self):
        group = self.show_window(NO_PLACING, **{PATH: 'right'})     # custom needs XWayland here
        self.assertEqual(self.position.kind, 'button_group')
        QTest.keyClick(group, Qt.Key_Right)
        self.assertEqual(self.position.value(), 'right')            # greyed: not chosen
        group.set_value('left')
        QTest.keyClick(group, Qt.Key_Right)                          # control: a choosable one
        self.assertEqual(self.position.value(), 'right')


class Preview(unittest.TestCase):
    def setUp(self):
        setting_actions._status_preview = None
        self.addCleanup(self.dispose)

    @staticmethod
    def dispose():
        preview = setting_actions._status_preview
        if preview is not None:
            preview.hide()
            preview.indicator.deleteLater()
        setting_actions._status_preview = None

    def test_the_preview_uses_the_place_of_the_form_before_apply(self):
        window = env_window(self, LINUX)
        window.settings[PATH].set_value('custom')
        window.settings[PLACE].widget.set_value({'x': 0.31, 'y': 0.77})
        window.settings[PATH].field.action_buttons[0].click()
        badge = setting_actions.status_preview().indicator
        self.assertEqual(badge._place_now, (0.31, 0.77))


class Transfer(unittest.TestCase):
    def test_export_and_import_carry_the_three_values(self):
        from whispernib import config_review, config_transfer
        from whispernib.ui import review_dialog
        manager = patched_config(self, **{PATH: 'custom', PLACE: {'x': 0.31, 'y': 0.77},
                                          'misc.transcript_box_width': 40})
        data = config_transfer.export_data(manager)
        self.assertEqual(data['misc']['status_position'], 'custom')
        self.assertEqual(data['misc']['status_place'], {'x': 0.31, 'y': 0.77})
        self.assertEqual(data['misc']['transcript_box_width'], 40)

        other = patched_config(self)
        prepared = config_review.prepare_import(data)
        rows = {row.path: row for row in config_transfer.import_review_rows(other, prepared)}
        self.assertEqual({PATH, PLACE, 'misc.transcript_box_width'} - set(rows), set())
        row = rows[PLACE]
        self.assertEqual(review_dialog.value_text(row.keys, row.current), '橫向 50%、縱向 0%')
        self.assertEqual(review_dialog.value_text(row.keys, row.proposed), '橫向 31%、縱向 77%')
        self.assertEqual(review_dialog.row_label(row), '狀態視窗的自訂位置')


class WhenTheEnvironmentIsRead(unittest.TestCase):
    """`current_environment` is read once: XWayland has to be chosen before."""

    def test_a_wayland_session_can_place_windows_only_through_xwayland(self):
        wayland = {'XDG_SESSION_TYPE': 'wayland', 'WAYLAND_DISPLAY': 'w-0', 'DISPLAY': ':0'}
        self.assertFalse(wayland_session.can_place_windows(dict(wayland)))
        self.assertFalse(wayland_session.can_place_windows(
            dict(wayland, QT_QPA_PLATFORM='wayland;xcb')))
        chosen = dict(wayland)
        wayland_session.prefer_xwayland(chosen)
        self.assertTrue(wayland_session.can_place_windows(chosen))
        self.assertTrue(wayland_session.can_place_windows({'XDG_SESSION_TYPE': 'x11'}))
        self.assertTrue(wayland_session.can_place_windows({}))      # Windows

    def test_main_chooses_xwayland_first_and_nothing_reads_the_environment_on_import(self):
        source = os.path.join(REPO, 'src', 'whispernib')
        with open(os.path.join(source, 'main.py'), encoding='utf-8') as f:
            tree = ast.parse(f.read())
        block = next(node for node in tree.body if isinstance(node, ast.If)
                     and ast.unparse(node.test) == "__name__ == '__main__'")
        self.assertEqual(ast.unparse(block.body[0]), 'wayland_session.prefer_xwayland()')
        found = []
        for folder, _dirs, names in os.walk(source):
            for name in (n for n in names if n.endswith('.py')):
                with open(os.path.join(folder, name), encoding='utf-8') as f:
                    module = ast.parse(f.read())
                for node in module.body:        # what runs on import: not the bodies of functions
                    if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef,
                                             ast.If)) and 'current_environment(' in ast.unparse(node):
                        found.append((name, node.lineno))
        self.assertEqual(found, [])


if __name__ == '__main__':
    unittest.main()
