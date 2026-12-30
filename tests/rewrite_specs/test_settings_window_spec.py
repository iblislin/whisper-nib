# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Characterization tests for src/whispernib/ui/settings_window.py (clean-room rewrite, issue #2).

They pin the behaviour described in docs/rewrite-specs/settings_window.md through the module's
public names: the helper functions and constants, `SettingsWindow` (constructor, signals, the
`settings` mapping and the objects in it, the public methods and attributes callers use) and
`ask_unapplied`.

The window is built over a fake ConfigManager (schema defaults, never the developer's real
configuration) with a fake "disk": `reload_config` restores what the disk holds and `save_config`
writes the current configuration to it. Faked: the credential store (`credentials` in the module's
namespace; #48, it used to be the `.env` writer `set_key`), the sound-device list, `os.environ` (patched through mock.patch.dict; no assertion
formats it, and API keys here are dummy values) and, for sizes, the primary screen.

Many tests build a window from a small synthetic schema (settings under the real category
`misc`, with names the configuration models do not know) so that each widget kind and each
metadata key can be driven without depending on the real schema. Tests that need the real
rules (applicability, apply levels, conflicts) use the real schema and fixed settings of it.

Test seams a rewrite must keep: the module-level names `credentials`, `app_sign_in`, `ask_unapplied`, `Modal`,
`ConfigManager` and `translate` are looked up as module globals at call time, and
`QGuiApplication.primaryScreen()` is where the screen is read.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest \
          discover -s tests -p 'test_settings_window_spec.py'
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sandboxed  # noqa: E402,F401
import copy
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, 'src'))
sys.path.insert(0, os.path.join(REPO, 'tests'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QRect, Qt, Signal  # noqa: E402
from PySide6.QtGui import QGuiApplication, QIcon  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication, QLineEdit, QScrollArea, QSpacerItem, QVBoxLayout,
)

APP = QApplication.instance() or QApplication(sys.argv)

from whispernib.ui.widgets.buttons import Button  # noqa: E402

from whispernib import config_models  # noqa: E402
from whispernib import credentials as credentials_module  # noqa: E402
from whispernib import i18n  # noqa: E402
from whispernib import sound_devices  # noqa: E402
from i18n_support import back_to_source, use_language  # noqa: E402
from whispernib.ui.widgets.buttons import ButtonGroup  # noqa: E402
from whispernib.ui.widgets.number_input import DecimalInput, NumberInput  # noqa: E402
from whispernib.ui.widgets.chip_editor import ChipEditor  # noqa: E402
from whispernib.ui.widgets.field_row import FieldRow  # noqa: E402
from whispernib.ui.widgets.form import Field  # noqa: E402
from whispernib.ui.widgets.form_state import FocusFade, has_error_state  # noqa: E402
from whispernib.ui.widgets.list_editor import ListEditor  # noqa: E402
from whispernib.ui.widgets.text_area import TextArea  # noqa: E402
from whispernib.ui.widgets.message import Message  # noqa: E402
from whispernib.ui.widgets.header import DividingHeader
from whispernib.ui.widgets.inputs import Dropdown, EditableDropdown, TextInput  # noqa: E402
from whispernib.ui.widgets.toggle import Toggle  # noqa: E402
from whispernib.ui.stylesheet import PRIMARY_VARIANT  # noqa: E402
from whispernib.ui import settings_widgets as widgets  # noqa: E402
from whispernib.ui import settings_window as sw  # noqa: E402
from whispernib.ui import theme  # noqa: E402
from whispernib.utils import ConfigManager  # noqa: E402

LINUX = LINUX_NOTHING = config_models.Environment('linux', frozenset())
LINUX_TOOLS = config_models.Environment('linux', frozenset({'ydotool', 'dotool'}))
WIN = config_models.Environment('win32', frozenset({'updater'}))
WIN_NO_UPDATER = config_models.Environment('win32', frozenset())
DEVICES = (['Mic A', 'Mic B'], 'Mic A')

# settings of the real schema the tests drive (all in the real rules)
LIVE = 'misc.print_to_terminal'                  # apply: live, a toggle
RELOAD = 'model_options.use_api'                 # apply: reload_backend, a toggle
RESTART = 'misc.ui_language'                     # apply: restart, a button group
RESTART_2 = 'recording_options.input_backend'    # apply: restart, Linux only
MODE = 'recording_options.recording_mode'
SILENCE = 'recording_options.silence_duration'   # number with a unit, applies in two modes
TEMPERATURE = 'model_options.common.temperature'
BASE_URL = 'model_options.api.base_url'
API_KEY = 'model_options.api.api_key'
ACTIVATION = 'recording_options.activation_key'
POPUP = 'correction_popup.hotkey'
LANGUAGE = 'model_options.common.language'
OPENCC = 'post_processing.opencc_config'
# A list the form edits (the replacements were the example here until #224 moved them to the 「詞庫」 page)
KEPT = 'post_processing.opencc_keep'


def type_into(editable, text):
    """Type `text` into an editable dropdown, as a user does (key by key, in its search box)."""
    editor = editable.box.focusProxy()
    editor.setFocus()
    QTest.keyClicks(editor, text)


def schema_entry(dotted):
    """The schema entry (value, type, title, description, options, ...) of a setting."""
    node = config_models.ui_schema()
    for key in dotted.split('.'):
        node = node[key]
    return node


def set_path(config, dotted, value):
    node = config
    *parents, leaf = dotted.split('.')
    for key in parents:
        node = node.setdefault(key, {})
    node[leaf] = value


def dispose(window):
    """Hide and really delete a window now (a shown 50-field window left for the event loop
    would eat the milliseconds a later timing test waits in)."""
    window.hide()
    window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


class Case(unittest.TestCase):
    """Base: fake configuration + fake disk, a fake credential store, a private environment."""

    def install(self, schema=None, overrides=None, extra_config=None):
        """Make a ConfigManager over `schema` (default: the real one) with the defaults and
        dotted-path `overrides`; returns it. `self.disk` is the saved configuration."""
        cm = ConfigManager()
        cm.schema = copy.deepcopy(schema) if schema is not None else cm.load_config_schema()
        cm.config = cm.load_default_config()
        set_path(cm.config, LIVE, True)     # the tests start with the LIVE toggle on (#310: default off)
        for path, value in {**(extra_config or {}), **(overrides or {})}.items():
            set_path(cm.config, path, value)
        self.cm = cm
        self.disk = {'config': copy.deepcopy(cm.config), 'saves': 0}

        def reload_config():
            cm.config = copy.deepcopy(self.disk['config'])

        def save_config(config_path=None):
            self.disk['config'] = copy.deepcopy(cm.config)
            self.disk['saves'] += 1

        for patch in (mock.patch.object(ConfigManager, '_instance', cm),
                      mock.patch.object(ConfigManager, 'reload_config', reload_config),
                      mock.patch.object(ConfigManager, 'save_config', save_config),
                      mock.patch.object(sound_devices, 'list_input_devices', return_value=DEVICES)):
            patch.start()
            self.addCleanup(patch.stop)
        return cm

    def setUp(self):
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop('OPENAI_API_KEY', None)
        patch = mock.patch.object(sw, 'credentials')
        self.credentials = patch.start()
        self.addCleanup(patch.stop)
        # the real exception class (the window catches it), and "no key cached" by default
        self.credentials.CredentialError = credentials_module.CredentialError
        self.credentials.peek.return_value = None
        # whether the environment's key applies to a server is the real rule (#132)
        self.credentials.env_key_applies.side_effect = credentials_module.env_key_applies
        # what is remembered of the signed-in account is a file under the user's data folder
        patch = mock.patch.object(sw, 'app_sign_in')
        self.app_sign_in = patch.start()
        self.addCleanup(patch.stop)
        self.saves = lambda: self.disk['saves']
        self.unexpected_modals = []

        def no_modal(modal):
            # a real modal would block the whole run: refuse it and say so
            self.unexpected_modals.append(modal.windowTitle())
            return 0

        patch = mock.patch.object(sw.Modal, 'exec', no_modal)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(lambda: self.assertEqual(self.unexpected_modals, []))

    def make(self, environment=LINUX, screen=True, **install):
        """Install the configuration and build a window in `environment`. `screen=True` gives
        it a big screen (so the nominal sizes apply), None the real (small) offscreen one."""
        if not hasattr(self, 'cm') or install:
            self.install(**install)
        if screen:
            fake = mock.MagicMock()
            fake.availableGeometry.return_value = QRect(0, 0, 1920, 1080)
            with mock.patch.object(QGuiApplication, 'primaryScreen', return_value=fake):
                w = sw.SettingsWindow(environment=environment)
        else:
            w = sw.SettingsWindow(environment=environment)
        self.addCleanup(dispose, w)
        self.applied, self.closed, self.restarts = [], [], []
        w.settings_applied.connect(lambda level, paths: self.applied.append((level, paths)))
        w.settings_closed.connect(lambda: self.closed.append(1))
        w.restart_requested.connect(lambda: self.restarts.append(1))
        return w

    def synthetic(self, entries, subs=None, values=None, **kwargs):
        """A window whose only category is `misc`, holding `entries` ({key: meta}) directly and
        `subs` ({sub_category: {key: meta}}) as sub-categories; `values` ({dotted path: stored
        value}) are put into the configuration."""
        schema = {'misc': {**copy.deepcopy(entries), **copy.deepcopy(subs or {})}}
        return self.make(schema=schema, extra_config=values, **kwargs)

    def button(self, w, name):
        found = w.findChild(Button, f'settings_{name}_button')
        self.assertIsNotNone(found, name)
        return found


def toggle_widget(setting):
    # a bool setting: a toggle, or the two buttons of a mode switch (0.2.1 #59)
    setting.set_value(not setting.value())


# ============================================================================================
# 1. Module-level helpers
# ============================================================================================

class WidgetKind(unittest.TestCase):
    kind = staticmethod(sw.widget_kind)

    def test_the_limit_is_three(self):
        self.assertEqual(sw.BUTTON_GROUP_MAX_OPTIONS, 3)

    def test_the_type_decides_first(self):
        self.assertEqual(self.kind({'type': 'bool'}), 'toggle')
        self.assertEqual(self.kind({'type': 'bool', 'options': ['a', 'b']}), 'toggle')
        self.assertEqual(self.kind({'type': 'int'}), 'number')
        self.assertEqual(self.kind({'type': 'float'}), 'decimal')

    def test_an_unknown_type_or_a_missing_type_has_no_widget(self):
        self.assertIsNone(self.kind({'type': 'list'}))
        self.assertIsNone(self.kind({'type': 'dict'}))
        self.assertIsNone(self.kind({}))

    def test_in_window_false_has_no_widget_whatever_the_type(self):
        self.assertIsNone(self.kind({'type': 'bool', 'in_window': False}))
        self.assertIsNone(self.kind({'type': 'int', 'in_window': False}))
        self.assertIsNone(self.kind({'type': 'str', 'in_window': False}))
        self.assertEqual(self.kind({'type': 'str', 'in_window': True}), 'line_edit')

    def test_a_string_is_a_line_edit_unless_its_metadata_says_otherwise(self):
        self.assertEqual(self.kind({'type': 'str'}), 'line_edit')
        self.assertEqual(self.kind({'type': 'str', 'secret': True}), 'line_edit')
        self.assertEqual(self.kind({'type': 'str', 'format': 'url'}), 'line_edit')

    def test_the_string_metadata_in_their_order_of_precedence(self):
        self.assertEqual(self.kind({'type': 'str', 'list': 'hotkeys'}), 'hotkey_list')
        for flavour in ('ordered', 'set', 'replacements'):
            self.assertEqual(self.kind({'type': 'str', 'list': flavour}), 'list')
        self.assertEqual(self.kind({'type': 'str', 'list': 'ordered', 'hotkey': 'windows',
                                    'options': ['a']}), 'list')
        self.assertEqual(self.kind({'type': 'str', 'hotkey': 'windows', 'options': ['a']}), 'hotkey')
        self.assertEqual(self.kind({'type': 'str', 'options_from': 'sound_devices'}), 'sound_device')
        self.assertEqual(self.kind({'type': 'str', 'options_from': 'whisper_languages'}), 'dropdown')
        self.assertEqual(self.kind({'type': 'str', 'options_from': 'sound_devices',
                                    'options': ['a']}), 'sound_device')
        self.assertEqual(self.kind({'type': 'str', 'options': ['a'], 'suggestions': ['x']}),
                         'button_group')
        self.assertEqual(self.kind({'type': 'str', 'suggestions': ['x'], 'rows': 3, 'path': 'file'}),
                         'editable_dropdown')
        self.assertEqual(self.kind({'type': 'str', 'rows': 3, 'path': 'file'}), 'textarea')
        self.assertEqual(self.kind({'type': 'str', 'path': 'file'}), 'path')
        self.assertEqual(self.kind({'type': 'str', 'path': 'directory'}), 'path')
        self.assertEqual(self.kind({'type': 'place', 'place': True}), 'place')     # #254

    def test_fixed_options_up_to_three_are_a_button_group(self):
        for count in (0, 1, 2, 3):
            self.assertEqual(self.kind({'type': 'str', 'options': list('abcdef')[:count]}),
                             'button_group', count)

    def test_five_or_more_fixed_options_are_a_dropdown(self):
        for count in (5, 6, 9):
            self.assertEqual(self.kind({'type': 'str', 'options': list('abcdefghi')[:count]}),
                             'dropdown', count)

    def test_exactly_four_options_are_a_dropdown_unless_the_labels_fit_one_row(self):
        meta = {'type': 'str', 'options': list('abcd')}
        self.assertEqual(self.kind(meta), 'dropdown')                       # nobody asked
        self.assertEqual(self.kind(meta, None, lambda: True), 'button_group')
        self.assertEqual(self.kind(meta, None, lambda: False), 'dropdown')

    def test_the_fit_check_is_only_asked_for_exactly_four_options(self):
        for count in (2, 3, 5, 6):
            fits = mock.Mock(return_value=True)
            self.kind({'type': 'str', 'options': list('abcdef')[:count]}, None, fits)
            fits.assert_not_called()
        fits = mock.Mock(return_value=True)
        self.kind({'type': 'str', 'options': list('abcd')}, None, fits)
        fits.assert_called_once_with()

    def test_the_offered_options_are_what_is_counted(self):
        # five in the schema, two offered on this platform: a button group
        self.assertEqual(self.kind({'type': 'str', 'options': list('abcde')}, ['a', 'b']),
                         'button_group')
        # three in the schema, five offered: a dropdown
        self.assertEqual(self.kind({'type': 'str', 'options': list('abc')}, list('abcde')),
                         'dropdown')
        # four offered of six: the fit check decides
        self.assertEqual(self.kind({'type': 'str', 'options': list('abcdef')}, list('abcd'),
                                   lambda: True), 'button_group')
        self.assertEqual(self.kind({'type': 'str', 'options': list('abcdef')}, []), 'button_group')


class TextHelpers(unittest.TestCase):
    def test_setting_label_makes_a_title_from_the_key(self):
        self.assertEqual(sw.setting_label('use_api'), 'Use api')
        self.assertEqual(sw.setting_label('opencc_keep'), 'Opencc keep')
        self.assertEqual(sw.setting_label('a'), 'A')
        self.assertEqual(sw.setting_label('model_options'), 'Model options')
        self.assertEqual(sw.setting_label('USE_API'), 'Use api')      # capitalize lower-cases the rest

    def test_without_a_translation_texts_are_their_source(self):
        self.assertEqual(sw.setting_text('misc.nothing', 'Some title'), 'Some title')
        self.assertEqual(sw.tab_title('model_options'), 'Model options')
        self.assertEqual(sw.tab_title('misc'), 'Misc')

    def test_empty_text_is_returned_as_it_came(self):
        self.assertEqual(sw.setting_text('misc.x', ''), '')
        self.assertIsNone(sw.setting_text('misc.x', None))
        self.assertEqual(sw.reason_text(''), '')
        self.assertIsNone(sw.reason_text(None))
        self.assertEqual(sw.section_title(''), '')
        self.assertIsNone(sw.section_title(None))

    def test_the_tab_icon_names(self):
        self.assertEqual(sw.TAB_ICONS, {
            'model_options': 'cpu', 'recording_options': 'microphone',
            'post_processing': 'magic-wand', 'correction_popup': 'pencil-simple',
            'misc': 'dots-three-circle', 'updates': 'arrows-clockwise'})

    def test_tab_icon_is_a_real_icon_for_a_category_and_for_a_phosphor_name(self):
        for name in ('model_options', 'misc', 'gauge', 'info'):
            icon = sw.tab_icon(name, 17)
            self.assertIsInstance(icon, QIcon)
            self.assertFalse(icon.isNull(), name)

    def test_tab_icon_follows_the_table_and_passes_other_names_through(self):
        def image(name):
            return sw.tab_icon(name, 20).pixmap(20, 20).toImage()

        self.assertTrue(image('misc') == image('dots-three-circle'))       # a category: the table
        self.assertTrue(image('model_options') == image('cpu'))
        self.assertFalse(image('gauge') == image('info'))                  # a page: its own name
        self.assertFalse(image('gauge') == image('misc'))

    def test_options_from_the_language_provider(self):
        from whispernib.whisper_languages import language_options
        self.assertEqual(sw.options_from('whisper_languages'), language_options())

    def test_options_from_an_unknown_provider_raises(self):
        with self.assertRaises(ValueError):
            sw.options_from('nothing_of_the_kind')

    def test_path_default_follows_default_from(self):
        from whispernib import app_paths
        self.assertEqual(sw.path_default({'default_from': 'recordings_dir'})(),
                         app_paths.default_recordings_dir())
        self.assertEqual(sw.path_default({'default_from': 'log_dir'})(), app_paths.default_log_dir())
        self.assertIsNone(sw.path_default({}))
        self.assertIsNone(sw.path_default({'default_from': 'somewhere_else'}))

    def test_option_label_is_the_stored_value_unless_the_setting_gives_labels(self):
        meta = {'options': ['a', 'b'], 'option_labels': {'a': 'Alpha'}}
        self.assertEqual(sw.option_label('misc.mode', meta, 'a'), 'Alpha')
        self.assertEqual(sw.option_label('misc.mode', meta, 'b'), 'b')
        self.assertEqual(sw.option_label('misc.mode', {'options': [True]}, True), 'True')
        self.assertEqual(sw.option_label('misc.mode', {'options': [1]}, 1), '1')

    def test_option_label_can_be_read_in_a_chosen_language(self):
        meta = schema_entry(MODE)
        modes = meta['options']
        english = [sw.option_label(MODE, meta, m, 'en') for m in modes]
        chinese = [sw.option_label(MODE, meta, m, 'zh_TW') for m in modes]
        self.assertEqual(english, ['Continuous', 'Auto stop', 'Toggle', 'Hold'])
        self.assertEqual(chinese, ['連續', '語音偵測', '按一下切換', '按住錄音'])
        self.assertEqual([sw.option_label(MODE, meta, m) for m in modes], english)

    def test_option_help_is_the_options_sentence_or_empty(self):
        meta = {'option_help': {'a': 'Does A'}}
        self.assertEqual(sw.option_help('misc.mode', meta, 'a'), 'Does A')
        self.assertEqual(sw.option_help('misc.mode', meta, 'b'), '')
        self.assertEqual(sw.option_help('misc.mode', {}, 'a'), '')
        self.assertEqual(sw.option_help('misc.mode', {'option_help': None}, 'a'), '')

    def test_model_option_visible_is_the_mode_part_of_the_rules(self):
        visible = sw.model_option_visible
        # API-only settings
        self.assertTrue(visible('api', 'model', True, 'whispercpp'))
        self.assertFalse(visible('api', 'model', False, 'whispercpp'))
        # local-only settings, in either section
        self.assertFalse(visible('local', 'vad_filter', True, 'whispercpp'))
        self.assertTrue(visible('local', 'vad_filter', False, 'whispercpp'))
        self.assertFalse(visible('whispercpp', 'device', True, 'whispercpp'))
        self.assertTrue(visible('whispercpp', 'device', False, 'whispercpp'))
        # a setting of a section without a sub-category, and one that always shows
        self.assertTrue(visible(None, 'use_api', True, 'whispercpp'))
        self.assertTrue(visible('common', 'language', True, 'whispercpp'))

    def test_the_constants(self):
        self.assertEqual(sw.PREFERRED_SIZE, (700, 820))
        self.assertEqual(sw.MINIMUM_SIZE, (560, 420))
        self.assertEqual(sw.FRAME_ALLOWANCE, (40, 90))
        self.assertFalse(hasattr(sw, 'CONTROL_WIDTH_OVERHEAD_EM'))   # #58: measured, not 4 em
        self.assertEqual(sw.RESTART_BADGE, 'Restart required')


class OrderedSettings(unittest.TestCase):
    @staticmethod
    def entry(name, section=None, after=None):
        meta = {'value': False, 'type': 'bool', 'title': name}
        if section:
            meta['section'] = section
        if after:
            meta['display_after'] = after
        return meta

    def keys(self, schema):
        return [(sub, key) for sub, key, _meta in sw.ordered_settings(schema)]

    def test_the_declared_order_is_kept_without_sections_or_display_after(self):
        schema = {'a': self.entry('a'), 'b': self.entry('b'), 'c': self.entry('c')}
        self.assertEqual(self.keys(schema), [(None, 'a'), (None, 'b'), (None, 'c')])

    def test_a_category_holds_settings_directly_or_in_sub_categories(self):
        schema = {'top': self.entry('top'),
                  'grp': {'x': self.entry('x'), 'y': self.entry('y')},
                  'tail': self.entry('tail')}
        self.assertEqual(self.keys(schema), [(None, 'top'), ('grp', 'x'), ('grp', 'y'),
                                             (None, 'tail')])
        # the meta is the entry itself, by identity of content
        metas = [meta for _s, _k, meta in sw.ordered_settings(schema)]
        self.assertEqual(metas[1], schema['grp']['x'])

    def test_the_settings_of_one_section_are_gathered_at_its_first_setting(self):
        schema = {'a': self.entry('a'), 'b': self.entry('b', 'S1'), 'c': self.entry('c'),
                  'd': self.entry('d', 'S1'), 'e': self.entry('e', 'S2'),
                  'f': self.entry('f', 'S1')}
        self.assertEqual([k for _s, k in self.keys(schema)], ['a', 'b', 'd', 'f', 'c', 'e'])

    def test_sections_also_gather_across_sub_categories(self):
        schema = {'g1': {'a': self.entry('a', 'S'), 'b': self.entry('b')},
                  'g2': {'c': self.entry('c', 'S')}}
        self.assertEqual(self.keys(schema), [('g1', 'a'), ('g2', 'c'), ('g1', 'b')])

    def test_display_after_moves_an_entry_just_behind_its_target(self):
        schema = {'a': self.entry('a', after='c'), 'b': self.entry('b'), 'c': self.entry('c'),
                  'd': self.entry('d')}
        self.assertEqual([k for _s, k in self.keys(schema)], ['b', 'c', 'a', 'd'])

    def test_display_after_names_a_sub_category_setting_as_sub_dot_key(self):
        schema = {'a': self.entry('a', after='grp.y'),
                  'grp': {'x': self.entry('x'), 'y': self.entry('y'), 'z': self.entry('z')}}
        self.assertEqual(self.keys(schema), [('grp', 'x'), ('grp', 'y'), (None, 'a'), ('grp', 'z')])

    def test_display_after_an_unknown_target_leaves_the_entry_where_it_is(self):
        schema = {'a': self.entry('a', after='nope'), 'b': self.entry('b')}
        self.assertEqual([k for _s, k in self.keys(schema)], ['a', 'b'])

    def test_the_real_model_options_put_use_api_first(self):
        # 0.2.1 #59 (user 2026-12-08): the 「本機模型｜API」 switch opens the Model tab; before,
        # display_after put it after the hotwords
        schema = config_models.ui_schema()['model_options']
        order = [(s, k) for s, k, _m in sw.ordered_settings(schema)]
        self.assertEqual(order[0], (None, 'use_api'))
        self.assertNotIn('display_after', schema['use_api'])


# ============================================================================================
# 2. The objects in `window.settings`: one setting's field and widget
# ============================================================================================

KINDS = {
    'flag': {'type': 'bool', 'value': True, 'title': 'A flag', 'description': 'About the flag'},
    'count': {'type': 'int', 'value': 5, 'min': 1, 'max': 9, 'step': 2},
    'count_ms': {'type': 'int', 'value': 500, 'min': 100, 'max': 900, 'step': 100, 'suffix': ' ms'},
    'bare_count': {'type': 'int', 'value': 3},
    'ratio': {'type': 'float', 'value': 0.5, 'min': 0.0, 'max': 2.0, 'step': 0.5, 'decimals': 1},
    'ratio_s': {'type': 'float', 'value': 0.25, 'min': 0.0, 'max': 1.0, 'step': 0.25,
                'decimals': 2, 'suffix': ' s'},
    'bare_ratio': {'type': 'float', 'value': 0.3},
    'mode': {'type': 'str', 'value': 'a', 'options': ['a', 'b', 'c']},
    'size': {'type': 'str', 'value': 's', 'options': ['s', 'm', 'l', 'xl', 'xxl']},
    'free': {'type': 'str', 'value': 'x', 'suggestions': ['x', 'y']},
    'notes': {'type': 'str', 'value': None, 'rows': 3},
    'tags': {'type': 'str', 'value': None, 'list': 'ordered'},
    'name': {'type': 'str', 'value': 'hi'},
    'secret': {'type': 'str', 'value': None, 'secret': True},
    'folder': {'type': 'str', 'value': None, 'path': 'directory', 'default_from': 'log_dir'},
    'device': {'type': 'str', 'value': None, 'options_from': 'sound_devices'},
    'old': {'type': 'str', 'value': 'q', 'in_window': False},
}


class SettingKinds(Case):
    def test_each_kind_gets_its_widget(self):
        w = self.synthetic(KINDS)
        expected = {
            'misc.flag': ('toggle', Toggle), 'misc.count': ('number', NumberInput),
            'misc.count_ms': ('number', NumberInput), 'misc.bare_count': ('number', NumberInput),
            'misc.ratio': ('decimal', DecimalInput), 'misc.ratio_s': ('decimal', DecimalInput),
            'misc.bare_ratio': ('decimal', DecimalInput),
            'misc.mode': ('button_group', ButtonGroup), 'misc.size': ('dropdown', Dropdown),
            'misc.free': ('editable_dropdown', EditableDropdown), 'misc.notes': ('textarea', TextArea),
            'misc.tags': ('list', ChipEditor), 'misc.name': ('line_edit', TextInput),
            'misc.secret': ('line_edit', TextInput),
            'misc.folder': ('path', widgets.SettingPathField),
            'misc.device': ('sound_device', widgets.SoundDeviceInput),
        }
        self.assertEqual(list(w.settings), list(expected))     # display order; `old` is absent
        for path, (kind, cls) in expected.items():
            setting = w.settings[path]
            self.assertEqual(setting.kind, kind, path)
            self.assertIsInstance(setting.widget, cls, path)
            self.assertEqual(setting.path, path)
        self.assertNotIsInstance(w.settings['misc.size'].widget, EditableDropdown)
        self.assertIsInstance(w.settings['misc.free'].widget, EditableDropdown)

    def test_a_setting_records_where_it_came_from(self):
        w = self.synthetic({'flag': KINDS['flag']}, subs={'grp': {'inner': KINDS['count']}})
        flag, inner = w.settings['misc.flag'], w.settings['misc.grp.inner']
        self.assertEqual((flag.category, flag.sub_category, flag.key), ('misc', None, 'flag'))
        self.assertEqual((inner.category, inner.sub_category, inner.key), ('misc', 'grp', 'inner'))
        self.assertEqual(inner.meta, KINDS['count'])

    def test_the_real_schema_gets_a_widget_for_every_setting_but_the_ones_left_out(self):
        w = self.make()
        in_schema = set()
        for category, settings in self.cm.schema.items():
            for sub, key, meta in sw.ordered_settings(settings):
                if meta.get('in_window') is not False and not meta.get('hidden'):   # #59
                    in_schema.add('.'.join(p for p in (category, sub, key) if p))
        self.assertGreater(len(in_schema), 40)             # control: the schema was walked
        # a list the 「詞庫」 page edits has a button instead (#224)
        self.assertEqual({*w.settings, *w.links}, in_schema)
        self.assertEqual(len(w.links), 2)
        self.assertNotIn('recording_options.sample_rate', w.settings)

    def test_number_ranges_come_from_the_metadata_with_defaults(self):
        w = self.synthetic(KINDS)
        count = w.settings['misc.count'].widget
        self.assertEqual((count.minimum(), count.maximum(), count.singleStep()), (1, 9, 2))
        self.assertEqual(count.value(), 5)
        bare = w.settings['misc.bare_count'].widget
        self.assertEqual((bare.minimum(), bare.maximum(), bare.singleStep()), (0, 2 ** 31 - 1, 1))
        ratio = w.settings['misc.ratio'].widget
        self.assertEqual((ratio.minimum(), ratio.maximum(), ratio.singleStep(), ratio.decimals()),
                         (0.0, 2.0, 0.5, 1))
        bare_ratio = w.settings['misc.bare_ratio'].widget
        self.assertEqual((bare_ratio.minimum(), bare_ratio.maximum(),
                          round(bare_ratio.singleStep(), 6), bare_ratio.decimals()),
                         (0.0, 1.0, 0.1, 2))

    def test_a_suffix_makes_a_labeled_input_whose_unit_is_the_stripped_suffix(self):
        w = self.synthetic(KINDS)
        ms, seconds = w.settings['misc.count_ms'].widget, w.settings['misc.ratio_s'].widget
        self.assertEqual(ms.unit(), 'ms')
        self.assertEqual(seconds.unit(), 's')
        self.assertEqual(ms.value(), 500)
        self.assertEqual(seconds.value(), 0.25)
        self.assertEqual(seconds.decimals(), 2)

    def test_the_label_is_the_title_or_made_from_the_key_and_a_toggle_carries_its_own(self):
        w = self.synthetic(KINDS)
        flag = w.settings['misc.flag']
        self.assertEqual(flag.label, 'A flag')
        self.assertIsNone(flag.field.label_text())           # the toggle's text is its label
        self.assertEqual(flag.widget.text(), 'A flag')
        count_ms = w.settings['misc.count_ms']
        self.assertEqual(count_ms.label, 'Count ms')          # no title: made from the key
        self.assertEqual(count_ms.field.label_text(), 'Count ms')

    def test_a_field_wraps_every_setting_and_names_its_parts(self):
        w = self.synthetic(KINDS, subs={'grp': {'inner': KINDS['count']}})
        for path, setting in w.settings.items():
            prefix = path.replace('.', '_')
            self.assertIsInstance(setting.field, Field, path)
            self.assertEqual(setting.prefix, prefix)
            self.assertEqual(setting.widget.objectName(), f'{prefix}_input')
            self.assertEqual(setting.field.objectName(), f'{prefix}_field')
            if setting.kind != 'toggle':
                self.assertEqual(setting.field.form.objectName(), f'{prefix}_label')
            self.assertIs(setting.field.control, setting.widget)
            self.assertEqual(setting.field.min_control_height, theme.row_min_height(), path)
        self.assertEqual(w.settings['misc.grp.inner'].widget.objectName(), 'misc_grp_inner_input')

    def test_the_description_is_the_tooltip_of_the_label_and_the_input(self):
        w = self.synthetic(KINDS)
        flag = w.settings['misc.flag']
        self.assertEqual(flag.field.description(), 'About the flag')
        self.assertIn('About the flag', flag.widget.toolTip())
        w2 = self.synthetic({'text': {'type': 'str', 'value': 'v', 'title': 'Text',
                                      'description': 'About the text'}})
        text = w2.settings['misc.text']
        self.assertIn('About the text', text.widget.toolTip())
        self.assertIn('About the text', text.field.form.toolTip())     # over the label

    def test_a_toggle_and_a_button_group_keep_their_natural_width_the_rest_fill_the_row(self):
        w = self.synthetic(KINDS)
        w.resize(900, 900)
        w.show()
        APP.processEvents()
        # the row the control may fill: fomantic-qt's FormField (the control's own row, `body`,
        # keeps the natural width of a toggle or a button group since #16 F4)
        body = {p: s.field.form.width() for p, s in w.settings.items()}
        self.assertLess(w.settings['misc.flag'].widget.width(), body['misc.flag'] - 50)
        self.assertLess(w.settings['misc.mode'].widget.width(), body['misc.mode'] - 50)
        for path in ('misc.name', 'misc.count', 'misc.size'):
            self.assertAlmostEqual(w.settings[path].widget.width(), body[path], delta=2, msg=path)

    def test_a_plain_line_edit_fades_its_border_on_focus_like_the_other_inputs(self):
        # #200: the text input is fomantic-qt's `Input`, whose border colour transition (100 ms) is
        # its own (the stylesheet inputs get theirs from `FocusFade`); tests/test_easing.py has the
        # curve of both
        from fomantic_qt.input import declared_transitions
        w = self.synthetic(KINDS)
        for path in ('misc.name', 'misc.secret', 'misc.count'):     # #207: the number input too
            fades = {t['property']: t for t in declared_transitions(w.settings[path].widget)}
            self.assertEqual(fades['border-color']['duration_ms'], 100.0, path)
            self.assertEqual(fades['border-color']['easing_type'], 'BezierSpline', path)
        self.assertIsNone(FocusFade.of(w.settings['misc.count'].widget))      # no second fade

    def test_the_activation_key_editor_shows_errors_inside_itself(self):
        w = self.make(WIN)
        for path in (ACTIVATION, POPUP):
            s = w.settings[path]
            self.assertEqual(len(s.field.error_targets), 1, path)
            self.assertTrue(s.widget.isAncestorOf(s.field.error_targets[0]), path)
        self.assertIs(w.settings[POPUP].field.error_targets[0], w.settings[POPUP].widget.display)

    def test_a_path_setting_is_built_with_its_default_unset_text_and_environment_variable(self):
        from whispernib import app_paths, models
        os.environ['WHISPER_RECORDINGS_DIR'] = '/some/override'
        empty = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, empty, True)
        for name, value in (('model_dirs', lambda environ=None: [empty]),
                            ('bundled_model_paths', lambda frozen=None, executable=None: [])):
            patch = mock.patch.object(models, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        w = self.make()
        log, recordings = w.settings['misc.log_dir'], w.settings['misc.recordings_dir']
        self.assertIn(app_paths.default_log_dir(), log.widget.display.text())      # null: its default
        self.assertEqual(recordings.widget.env, 'WHISPER_RECORDINGS_DIR')
        self.assertFalse(recordings.widget.note.isHidden())                       # overridden
        self.assertTrue(log.widget.note.isHidden())
        # (0.2.1 #59: server_path is kept out of the window; model_path has the same text)
        model = w.settings['model_options.whispercpp.model_path']
        # #563: no path is a choice; here there is no model at all
        self.assertEqual(model.widget.display.text(), 'No model. Download one below.')
        del os.environ['WHISPER_RECORDINGS_DIR']
        w2 = self.make()
        self.assertTrue(w2.settings['misc.recordings_dir'].widget.note.isHidden())

    def test_the_restart_badge_marks_exactly_the_settings_that_apply_after_a_restart(self):
        entries = {k: {'type': 'bool', 'value': False, 'apply': level}
                   for k, level in (('live', 'live'), ('reload', 'reload_backend'),
                                    ('restart', 'restart'))}
        entries['none'] = {'type': 'bool', 'value': False}
        w = self.synthetic(entries)
        badges = {k: w.settings[f'misc.{k}'].field.badge_text() for k in entries}
        self.assertEqual(badges, {'live': None, 'reload': None, 'restart': 'Restart required',
                                  'none': None})
        text = {'type': 'str', 'value': 'v', 'apply': 'restart'}
        self.assertEqual(self.synthetic({'t': text}).settings['misc.t'].field.badge_text(),
                         'Restart required')

    def test_every_real_restart_setting_has_the_badge_and_no_other_does(self):
        w = self.make(WIN)
        for path, setting in w.settings.items():
            wants = config_models.apply_level(path.split('.')) == 'restart'
            self.assertEqual(setting.field.badge_text() == 'Restart required', wants, path)
        self.assertTrue(any(config_models.apply_level(p.split('.')) == 'restart'
                            for p in w.settings))               # control

    def test_the_field_shows_the_error_on_the_right_widget(self):
        w = self.synthetic(KINDS)
        line = w.settings['misc.name']
        self.assertEqual(line.field.error_targets, [line.widget])
        path = w.settings['misc.folder']
        self.assertEqual(path.field.error_targets, [path.widget])
        path.field.set_error('wrong')
        self.assertTrue(path.widget.display.error)
        path.field.set_error('')
        self.assertFalse(path.widget.display.error)
        number = w.settings['misc.count']
        self.assertEqual(number.field.error_targets, [number.widget])
        tags = w.settings['misc.tags']
        self.assertEqual(len(tags.field.error_targets), 1)
        self.assertTrue(tags.widget.isAncestorOf(tags.field.error_targets[0]))
        line.field.set_error('wrong')
        self.assertTrue(has_error_state(line.widget))
        line.field.set_error('')
        self.assertFalse(has_error_state(line.widget))

    def test_the_problem_of_a_path_stays_red_when_the_form_finds_nothing_wrong(self):
        """#286: the live validation gives every field its own message, None for a path."""
        w = self.synthetic(KINDS)
        path = w.settings['misc.folder']
        path.widget.set_value(__file__)                 # a file where a folder is wanted
        self.assertTrue(path.widget.problem())
        w.refresh_validation()
        self.assertEqual(path.field.error(), '')        # control: the form has nothing against it
        self.assertTrue(path.widget.display.error)
        path.widget.set_value(None)
        w.refresh_validation()
        self.assertFalse(path.widget.display.error)


class SettingValues(Case):
    def window(self, **values):
        return self.synthetic(KINDS, values={f'misc.{k}': v for k, v in values.items()})

    def test_stored_values_fill_the_widgets_and_the_schema_default_fills_a_missing_one(self):
        w = self.window(flag=False, count=7, name='stored')
        self.assertIs(w.settings['misc.flag'].value(), False)         # a falsy value is kept
        self.assertEqual(w.settings['misc.count'].value(), 7)
        self.assertEqual(w.settings['misc.name'].value(), 'stored')
        self.assertEqual(w.settings['misc.ratio'].value(), 0.5)       # nothing stored: default
        self.assertEqual(w.get_config_value('misc', None, 'flag', KINDS['flag']), False)
        self.assertEqual(w.get_config_value('misc', None, 'absent', {'value': 'DEF'}), 'DEF')

    def test_get_config_value_reads_sub_categories_and_keeps_falsy_values(self):
        self.install(extra_config={'misc.grp.k': 0, 'misc.empty': ''})
        w = self.make()
        self.assertEqual(w.get_config_value('misc', 'grp', 'k', {'value': 9}), 0)
        self.assertEqual(w.get_config_value('misc', None, 'empty', {'value': 'x'}), '')
        self.assertEqual(w.get_config_value('misc', 'grp', 'missing', {'value': 9}), 9)

    def test_get_config_value_does_not_need_a_window(self):
        # callers use it unbound: it reads ConfigManager and the entry's default only
        self.install(extra_config={'misc.stored': 0})
        self.assertEqual(sw.SettingsWindow.get_config_value(None, 'misc', None, 'stored',
                                                            {'value': 5}), 0)
        self.assertEqual(sw.SettingsWindow.get_config_value(None, 'misc', None, 'absent',
                                                            {'value': 'DEF'}), 'DEF')

    def test_get_config_value_asks_config_manager_for_category_sub_category_and_key(self):
        calls = []

        def fake(*keys):
            calls.append(keys)
            return None

        with mock.patch.object(sw.ConfigManager, 'get_config_value', side_effect=fake):
            sw.SettingsWindow.get_config_value(None, 'misc', None, 'k', {'value': 1})
            sw.SettingsWindow.get_config_value(None, 'misc', 'grp', 'k', {'value': 1})
        self.assertEqual(calls, [('misc', 'k'), ('misc', 'grp', 'k')])

    def test_an_editable_dropdown_shows_a_stored_value_that_is_not_a_suggestion(self):
        w = self.window(free='custom-name')
        s = w.settings['misc.free']
        self.assertEqual(s.value(), 'custom-name')
        self.assertIsNone(s.extra_option)
        self.assertIsNone(s.validate())

    def test_toggle(self):
        w = self.window(flag=True)
        s = w.settings['misc.flag']
        s.set_value(False)
        self.assertEqual((s.raw(), s.peek(), s.value()), (False, False, False))
        s.set_value(None)                                             # None: the schema default
        self.assertIs(s.value(), True)
        s.set_value(0)
        self.assertIs(s.value(), False)

    def test_number_and_decimal_raw_is_the_typed_text_and_value_is_typed(self):
        w = self.window()
        n, d = w.settings['misc.count'], w.settings['misc.ratio']
        self.assertEqual((n.raw(), n.value()), ('5', 5))
        n.set_value(7)
        self.assertEqual((n.raw(), n.peek(), n.value()), ('7', 7, 7))
        n.set_value(None)                                             # None: the schema default
        self.assertEqual(n.value(), 5)
        self.assertEqual(d.value(), 0.5)
        self.assertIsInstance(d.value(), float)
        d.set_value(1.5)
        self.assertEqual((d.raw(), d.value()), ('1.5', 1.5))
        d.set_value(None)
        self.assertEqual(d.value(), 0.5)

    def test_half_typed_numbers_never_raise_when_read_raw(self):
        w = self.window()
        s = w.settings['misc.count']
        s.widget.lineEdit().setText('')
        self.assertEqual(s.raw(), '')
        s.widget.lineEdit().setText('1x')
        self.assertEqual(s.raw(), '1x')

    def test_button_group(self):
        w = self.window()
        s = w.settings['misc.mode']
        self.assertEqual((s.raw(), s.value()), ('a', 'a'))
        s.set_value('c')
        self.assertEqual(s.value(), 'c')
        s.set_value(None)                  # not an option: the selection stays where it was
        self.assertEqual(s.value(), 'c')
        s.set_value('nope')
        self.assertEqual(s.value(), 'c')

    def test_dropdown_none_selects_the_first_item(self):
        w = self.window(size='xl')
        s = w.settings['misc.size']
        self.assertEqual(s.value(), 'xl')
        s.set_value('m')
        self.assertEqual(s.value(), 'm')
        s.set_value(None)
        self.assertEqual(s.value(), 's')

    def test_editable_dropdown_empty_text_is_none(self):
        w = self.window()
        s = w.settings['misc.free']
        self.assertEqual(s.value(), 'x')
        s.set_value('y')
        self.assertEqual(s.value(), 'y')
        type_into(s.widget, 'anything typed')
        self.assertEqual((s.raw(), s.value()), ('anything typed', 'anything typed'))
        s.widget.set_value('')              # (a typed text cannot be emptied back to nothing: the
        self.assertIsNone(s.value())        # box shows the chosen item again; the program can)
        s.set_value(None)                  # None: the schema default
        self.assertEqual(s.value(), 'x')

    def test_textarea_empty_is_none(self):
        w = self.window(notes='first\nsecond')
        s = w.settings['misc.notes']
        self.assertEqual((s.raw(), s.value()), ('first\nsecond', 'first\nsecond'))
        s.set_value(None)
        self.assertEqual(s.raw(), '')
        self.assertIsNone(s.value())

    def test_list_round_trips_its_stored_items_and_empty_is_the_empty_list(self):
        w = self.window(tags=['b', 'a', 'c'])
        s = w.settings['misc.tags']
        self.assertEqual(s.value(), ['b', 'a', 'c'])  # untouched: the stored list, unchanged
        s.widget.add_row(('d',))
        self.assertEqual(s.value(), ['b', 'a', 'c', 'd'])
        s.set_value(None)
        self.assertEqual(s.value(), [])
        self.assertEqual(s.peek(), [])
        s.set_value('x, y')                           # a legacy string is read as its items
        self.assertEqual(s.value(), ['x', 'y'])
        s.set_value(['p', 'q'])
        self.assertEqual(s.value(), ['p', 'q'])

    def test_line_edit_empty_is_none(self):
        w = self.window(name='abc')
        s = w.settings['misc.name']
        self.assertEqual((s.raw(), s.value()), ('abc', 'abc'))
        s.set_value('def')
        self.assertEqual(s.widget.text(), 'def')
        s.set_value(None)                  # None: the schema default, here 'hi'
        self.assertEqual(s.value(), 'hi')
        s.widget.setText('')
        self.assertIsNone(s.value())
        self.assertEqual(s.raw(), '')

    def test_a_non_string_stored_in_a_line_edit_is_shown_as_text(self):
        w = self.window(name=42)
        self.assertEqual(w.settings['misc.name'].widget.text(), '42')

    def test_path_and_sound_device(self):
        w = self.window()
        folder, device = w.settings['misc.folder'], w.settings['misc.device']
        self.assertIsNone(folder.value())
        folder.set_value('/some/folder')
        self.assertEqual((folder.raw(), folder.value()), ('/some/folder', '/some/folder'))
        folder.set_value(None)
        self.assertIsNone(folder.value())
        self.assertIsNone(device.value())                 # the system default
        device.set_value('Mic B')
        self.assertEqual(device.value(), 'Mic B')
        device.set_value(None)
        self.assertIsNone(device.value())

    def test_changed_signals_fire_when_the_user_edits(self):
        w = self.window()
        edits = {
            'misc.flag': lambda s: s.widget.setChecked(not s.widget.isChecked()),
            'misc.count': lambda s: s.widget.setValue(9),
            'misc.ratio': lambda s: s.widget.setValue(1.5),
            'misc.mode': lambda s: s.widget.set_value('b'),
            'misc.size': lambda s: s.widget.set_value('l'),
            'misc.free': lambda s: type_into(s.widget, 'zz'),
            'misc.notes': lambda s: s.widget.setPlainText('new'),
            'misc.tags': lambda s: s.widget.add_row(('t',)),
            'misc.name': lambda s: s.widget.setText('changed'),
            'misc.folder': lambda s: s.widget.set_value('/x', user=True),
            'misc.device': lambda s: s.widget.set_value('Mic B'),
        }
        for path, edit in edits.items():
            setting = w.settings[path]
            signals = setting.changed_signals()
            self.assertTrue(signals, path)
            seen = []
            for signal in signals:
                signal.connect(lambda *_a, seen=seen: seen.append(1))
            edit(setting)
            self.assertTrue(seen, path)

    def test_a_typed_number_notifies_before_it_is_committed(self):
        w = self.window()
        setting = w.settings['misc.count']
        seen = []
        for signal in setting.changed_signals():
            signal.connect(lambda *_a: seen.append(1))
        setting.widget.lineEdit().setText('3')
        self.assertTrue(seen)

    def test_reading_a_list_commits_what_is_pending_first(self):
        w = self.synthetic({'rules': {'type': 'str', 'value': None, 'list': 'replacements'}})
        setting = w.settings['misc.rules']
        self.assertIsInstance(setting.widget, ListEditor)
        with mock.patch.object(setting.widget, 'flush', wraps=setting.widget.flush) as flush:
            setting.value()
            self.assertEqual(flush.call_count, 1)
            setting.peek()                 # peek must NOT commit (it runs on every edit)
            setting.raw()
            self.assertEqual(flush.call_count, 1)


class SettingOptions(Case):
    def test_a_stored_value_that_is_not_an_option_is_an_extra_choice_in_error(self):
        w = self.synthetic(KINDS, values={'misc.mode': 'weird', 'misc.size': 'huge'})
        group, drop = w.settings['misc.mode'], w.settings['misc.size']
        self.assertEqual(group.extra_option, 'weird')
        self.assertEqual(group.widget.options(), ['a', 'b', 'c', 'weird'])
        self.assertEqual(group.value(), 'weird')
        self.assertEqual(drop.extra_option, 'huge')
        self.assertEqual(drop.value(), 'huge')
        self.assertEqual(drop.widget.itemText(drop.widget.count() - 1),
                         'huge (not an available option)')
        self.assertEqual(group.validate(), config_models.option_error('weird'))
        self.assertEqual(drop.validate(), config_models.option_error('huge'))
        # choosing a real option clears it, though the extra choice stays in the widget
        group.set_value('b')
        drop.set_value('m')
        self.assertIsNone(group.validate())
        self.assertIsNone(drop.validate())
        self.assertIn('weird', group.widget.options())

    def test_an_option_that_is_present_has_no_extra_option(self):
        w = self.synthetic(KINDS)
        self.assertIsNone(w.settings['misc.mode'].extra_option)
        self.assertIsNone(w.settings['misc.size'].extra_option)

    def test_a_missing_stored_value_is_not_an_extra_option(self):
        # the dropdown of languages stores None for auto-detect: a choice, not an error
        w = self.make()
        self.assertIsNone(w.settings[LANGUAGE].extra_option)
        self.assertIsNone(w.settings[LANGUAGE].value())

    def test_an_unknown_language_is_an_extra_choice_in_error(self):
        w = self.make(overrides={LANGUAGE: 'xx'})
        s = w.settings[LANGUAGE]
        self.assertEqual(s.extra_option, 'xx')
        self.assertEqual(s.validate(), config_models.option_error('xx'))

    def test_on_and_off_read_as_booleans_in_yaml_are_shown_as_the_words(self):
        for stored, shown in ((False, 'off'), (True, 'on'), ('auto', 'auto')):
            w = self.make(overrides={'model_options.whispercpp.flash_attn': stored})
            s = w.settings['model_options.whispercpp.flash_attn']
            self.assertEqual(s.value(), shown, stored)
            self.assertIsNone(s.extra_option)
        s.set_value(False)
        self.assertEqual(s.value(), 'off')
        s.set_value(True)
        self.assertEqual(s.value(), 'on')

    def test_a_boolean_is_not_turned_into_on_off_where_those_are_not_options(self):
        w = self.synthetic({'m': {'type': 'str', 'value': 'a', 'options': ['a', 'b']}},
                           values={'misc.m': True})
        self.assertEqual(w.settings['misc.m'].extra_option, True)

    def test_options_of_another_platform_are_not_offered_and_do_not_count(self):
        w = self.make(WIN)
        method = w.settings['post_processing.input_method']
        self.assertEqual(method.kind, 'button_group')
        self.assertEqual(method.widget.options(), ['pynput', 'clipboard'])
        w = self.make(LINUX_TOOLS)
        offered = w.settings['post_processing.input_method'].widget
        values = offered.options() if hasattr(offered, 'options') else [
            offered.itemData(i) for i in range(offered.count())]
        self.assertEqual(values, ['pynput', 'ydotool', 'dotool', 'clipboard'])

    def test_another_platforms_option_stays_while_it_is_the_stored_value_greyed_out(self):
        w = self.make(WIN, overrides={'post_processing.input_method': 'ydotool'})
        s = w.settings['post_processing.input_method']
        self.assertEqual(s.widget.options(), ['pynput', 'ydotool', 'clipboard'])
        self.assertEqual(s.value(), 'ydotool')
        self.assertIsNone(s.extra_option)
        button = s.widget.buttons[1]
        self.assertFalse(button.isEnabled())
        self.assertEqual(button.toolTip(), config_models.platform_reason(['linux']))

    def test_an_option_whose_requirement_is_missing_is_greyed_with_the_reason_and_still_counts(self):
        w = self.make(LINUX_NOTHING)
        # four options of the input method: ydotool and dotool are greyed, both still there
        method = w.settings['post_processing.input_method']
        self.assertEqual(method.kind, 'button_group' if method.kind == 'button_group' else 'dropdown')
        if method.kind == 'button_group':
            states = [b.isEnabled() for b in method.widget.buttons]
        else:
            states = [method.widget.is_item_enabled(i) for i in range(method.widget.count())]
        self.assertEqual(states, [True, False, False, True])

    def test_a_greyed_dropdown_item_carries_the_reason_as_its_tooltip(self):
        # the input method has four options; when its labels are said not to fit one row it is
        # a dropdown, and the options whose tool is missing are greyed items
        # (depth: a four-option setting inside a mode segment passes it, 0.2.1 #59)
        with mock.patch.object(sw.SettingsWindow, 'row_fits',
                               lambda self_, labels, depth=0: False):
            w = self.make(LINUX_NOTHING)
        s = w.settings['post_processing.input_method']
        self.assertEqual(s.kind, 'dropdown')
        reason = sw.reason_text(config_models.CAPABILITIES['ydotool'])
        self.assertFalse(s.widget.is_item_enabled(1))
        self.assertEqual(s.widget.item_tip(1), reason)
        self.assertTrue(s.widget.is_item_enabled(0))

    def test_four_options_are_measured_in_every_language_and_one_failure_decides(self):
        entries = {'four': {'type': 'str', 'value': 'a', 'options': list('abcd')}}
        calls = []

        def run(answers):
            def fake(self_, labels):
                calls.append(list(labels))
                return answers[len(calls) - 1]
            calls.clear()
            with mock.patch.object(sw.SettingsWindow, 'row_fits', fake):
                w = self.synthetic(entries)
            return w.settings['misc.four'].kind

        self.assertEqual(run([True, True]), 'button_group')
        self.assertEqual(len(calls), len(i18n.LANGUAGES))
        self.assertEqual(calls, [list('abcd')] * len(i18n.LANGUAGES))
        self.assertEqual(run([True, False]), 'dropdown')
        self.assertEqual(run([False, True]), 'dropdown')

    def test_the_fit_check_is_not_made_for_other_counts(self):
        entries = {'three': {'type': 'str', 'value': 'a', 'options': list('abc')},
                   'five': {'type': 'str', 'value': 'a', 'options': list('abcde')}}
        with mock.patch.object(sw.SettingsWindow, 'row_fits') as fits:
            self.synthetic(entries)
        fits.assert_not_called()

    def test_the_fit_check_is_made_with_the_labels_of_each_language(self):
        calls = []
        with mock.patch.object(sw.SettingsWindow, 'row_fits',
                               lambda self_, labels, depth=0:
                               calls.append(list(labels)) or True):
            w = self.make(WIN, overrides={})
        modes = [c for c in calls if c == ['Continuous', 'Auto stop', 'Toggle', 'Hold']]
        modes_zh = [c for c in calls if c == ['連續', '語音偵測', '按一下切換', '按住錄音']]
        self.assertEqual((len(modes), len(modes_zh)), (1, 1))
        self.assertEqual(w.settings[MODE].kind, 'button_group')

    def test_option_labels_are_the_buttons_text_and_the_help_follows_the_selection(self):
        w = self.make()
        s = w.settings[MODE]
        self.assertEqual([b.text() for b in s.widget.buttons],
                         ['Continuous', 'Auto stop', 'Toggle', 'Hold'])
        self.assertEqual(s.widget.options(), ['continuous', 'voice_activity_detection',
                                              'press_to_toggle', 'hold_to_record'])
        for mode in s.widget.options():
            s.widget.set_value(mode)
            self.assertEqual(s.field.hint(), sw.option_help(MODE, s.meta, mode))
            self.assertTrue(s.field.hint(), mode)
            self.assertFalse(s.field.hint_label.isHidden())
        # a setting with no option_help has no hint
        self.assertEqual(w.settings[RESTART].field.hint(), '')
        self.assertTrue(w.settings[RESTART].field.hint_label.isHidden())

    def test_an_option_without_help_hides_the_hint_again(self):
        entries = {'m': {'type': 'str', 'value': 'a', 'options': ['a', 'b', 'c'],
                         'option_help': {'a': 'Does A', 'b': 'Does B'}}}
        w = self.synthetic(entries)
        s = w.settings['misc.m']
        self.assertEqual(s.field.hint(), 'Does A')
        s.set_value('c')
        self.assertEqual(s.field.hint(), '')
        self.assertTrue(s.field.hint_label.isHidden())
        s.set_value('b')
        self.assertEqual(s.field.hint(), 'Does B')
        self.assertFalse(s.field.hint_label.isHidden())

    def test_a_dropdown_shows_language_labels_from_its_provider(self):
        w = self.make()
        s = w.settings[LANGUAGE]
        self.assertEqual(s.widget.count(), len(sw.options_from('whisper_languages')))
        self.assertIsNone(s.widget.itemData(0))                # auto-detect first


class SecretField(Case):
    def key(self, w):
        return w.settings[API_KEY]

    def test_the_key_is_hidden_as_it_is_typed(self):
        w = self.make()
        self.assertEqual(self.key(w).widget.echoMode(), QLineEdit.Password)
        self.assertNotEqual(w.settings[BASE_URL].widget.echoMode(), QLineEdit.Password)

    def test_a_stored_key_is_never_put_back_on_the_screen(self):
        # #48: the field only takes input; a leftover config value (a file of an earlier version)
        # is not shown either -- credentials.migrate_dotenv moves it at start-up
        w = self.make(overrides={API_KEY: 'sk-from-config'})
        self.assertEqual(self.key(w).widget.text(), '')
        self.credentials.peek.return_value = ('sk-stored', credentials_module.Backend('file', '/x'))
        w2 = self.make()
        self.assertEqual(self.key(w2).widget.text(), '')

    def test_the_environment_variable_is_not_copied_into_the_field_but_is_named(self):
        os.environ['OPENAI_API_KEY'] = 'sk-from-env'
        w = self.make(overrides={API_KEY: 'sk-from-config'})
        self.assertEqual(self.key(w).widget.text(), '')
        self.assertIn('OPENAI_API_KEY', self.key(w).widget.placeholderText())
        self.assertNotIn('sk-from-env', self.key(w).widget.placeholderText())

    def test_the_environment_variable_is_not_named_for_a_server_of_ones_own(self):
        # #132: it is the key of api.openai.com only, so it does not override this field
        os.environ['OPENAI_API_KEY'] = 'sk-from-env'
        w = self.make(overrides={BASE_URL: 'http://192.168.0.5:8000/v1'})
        self.assertEqual(self.key(w).widget.placeholderText(), '')
        self.credentials.peek.return_value = ('sk-stored', credentials_module.Backend('file', '/x'))
        w2 = self.make()
        self.assertTrue(self.key(w2).widget.placeholderText())
        self.assertNotIn('OPENAI_API_KEY', self.key(w2).widget.placeholderText())

    def test_a_saved_key_shows_as_a_placeholder_not_as_text(self):
        self.credentials.peek.return_value = ('sk-stored', credentials_module.Backend('file', '/x'))
        w = self.make()
        self.assertTrue(self.key(w).widget.placeholderText())
        self.assertNotIn('sk-stored', self.key(w).widget.placeholderText())
        self.credentials.peek.return_value = None
        self.assertEqual(self.make().settings[API_KEY].widget.placeholderText(), '')

    def test_set_value_never_shows_a_key(self):
        w = self.make()
        self.key(w).set_value('sk-other')
        self.assertEqual(self.key(w).widget.text(), '')
        self.key(w).set_value(None)
        self.assertEqual(self.key(w).widget.text(), '')

    def test_the_form_reads_the_cache_only_never_the_store(self):
        self.make()
        self.credentials.get.assert_not_called()
        self.credentials.effective_key.assert_not_called()

    def test_an_untouched_window_with_the_key_in_the_environment_is_clean(self):
        os.environ['OPENAI_API_KEY'] = 'sk-from-env'
        w = self.make()
        self.assertFalse(w.has_unsaved_changes())
        self.assertEqual(w.changed_paths(), [])


# ============================================================================================
# 3. The window: tabs, sections, bar, sizes
# ============================================================================================

class Structure(Case):
    def test_a_real_frame_a_title_and_the_signals(self):
        w = self.make()
        self.assertFalse(sw.SettingsWindow.FRAMELESS)
        self.assertEqual(w.windowTitle(), 'Settings')
        self.assertFalse(w.windowFlags() & Qt.FramelessWindowHint)
        self.assertGreater(w.maximumWidth(), 10000)                 # resizable
        self.assertIsNotNone(w.main_layout)

    def test_the_environment_defaults_to_this_process(self):
        self.install()
        w = self.make()
        self.assertEqual(w.environment, LINUX)
        w2 = sw.SettingsWindow()
        self.addCleanup(dispose, w2)
        self.assertEqual(w2.environment, config_models.current_environment())

    def test_the_window_reads_the_schema_of_the_config_manager(self):
        w = self.make()
        self.assertIs(w.schema, ConfigManager.get_schema())
        self.assertEqual(w.capture_source, None)

    def test_there_is_one_scrolling_tab_per_category_in_schema_order(self):
        w = self.make()
        self.assertEqual(w.tab_categories, list(self.cm.schema))
        self.assertEqual(w.tabs.count(), len(self.cm.schema))
        for i, category in enumerate(w.tab_categories):
            page = w.tabs.widget(i)
            self.assertIsInstance(page, QScrollArea)
            self.assertTrue(page.widgetResizable())
            self.assertEqual(page.frameShape(), QScrollArea.NoFrame)
            self.assertEqual(page.horizontalScrollBarPolicy(), Qt.ScrollBarAlwaysOff)
            self.assertIs(w.tab_pages[category], page)
            self.assertEqual(w.tabs.tabText(i), sw.tab_title(category))
            self.assertFalse(w.tabs.tab_button(i).icon().isNull(), category)

    def test_each_tab_lays_out_its_fields_top_to_bottom_and_ends_with_a_spacer(self):
        w = self.make(WIN)
        for category in w.tab_categories:
            layout = w.tab_pages[category].widget().layout()
            # rc.6 items 12, 13: a setting that declares `tab` is laid out on that tab
            # #254: a setting with `beside` has no field of its own in the page: its control
            # stands in the named setting's field
            fields = {s.field: path for path, s in w.settings.items()
                      if s.meta.get('tab', s.category) == category and not s.meta.get('beside')}
            for path, s in w.settings.items():
                if s.meta.get('beside'):
                    self.assertIs(s.field, w.settings[s.meta['beside']].field, path)
                    self.assertTrue(s.field.isAncestorOf(s.widget), path)
            seen = []
            placed = {}          # container (a mode switch's path, None: the page) -> paths
            blocks = {block: path for path, block in w.mode_blocks.items()}

            def walk(layout, container):
                here = placed.setdefault(container, [])
                for i in range(layout.count()):
                    item = layout.itemAt(i)
                    if item.widget() in fields:
                        here.append(fields[item.widget()])
                    elif isinstance(item.widget(), FieldRow):   # 0.2.1 #35: several fields
                        here.extend(fields[field] for field in item.widget().fields)
                    elif item.widget() in blocks:     # 0.2.1 #59: a switch, then its segment
                        path = blocks[item.widget()]
                        here.append(path)
                        walk(w.mode_segments[path].content_layout, path)
            walk(layout, None)
            for paths in placed.values():
                seen.extend(paths)
            expected = [p for p, s in w.settings.items()
                        if s.meta.get('tab', s.category) == category and not s.meta.get('beside')]
            # top to bottom in display order within the page and within each mode segment
            # (0.2.1 #59: a mode's settings follow their switch, wherever they are declared)
            for container, paths in placed.items():
                self.assertEqual(paths, [p for p in expected if p in paths],
                                 (category, container))
            self.assertEqual(sorted(seen), sorted(expected), category)
            self.assertIsInstance(layout.itemAt(layout.count() - 1), QSpacerItem, category)
            self.assertIsInstance(layout, QVBoxLayout, category)

    def test_settings_are_in_display_order_per_category(self):
        # per TAB since rc.6 items 12, 13: the category's own settings in ordered_settings
        # order, then those of other categories that declare ui(tab=...) for it
        w = self.make()
        for category in self.cm.schema:
            want = ['.'.join(p for p in (c, sub, key) if p)
                    for c, sub, key, meta in sw.tab_settings(self.cm.schema, category)
                    if meta.get('in_window') is not False and not meta.get('hidden')
                    and not meta.get('edited_in')]
            got = [p for p, s in w.settings.items() if s.meta.get('tab', s.category) == category]
            self.assertEqual(sorted(got), sorted(want), category)
            own = [p for p in want if p.split('.')[0] == category]
            self.assertEqual([p for p in got if p in own], own, category)

    def test_sections_get_a_dividing_header_before_their_first_setting(self):
        w = self.make(WIN)
        # rc.6 items 12, 13 added two sections to other tabs: 'Feedback' (the recording tab,
        # built before post processing) and 'Keeping recordings' (the correction tab, after);
        # #53 put the local model's four sections first (the Model tab is built first, and its
        # headers sit in the backend's attached segment, not on the page)
        self.assertEqual([h.text() for h, _ in w.sections],
                         ['Model', 'Run', 'Decoding', 'Advanced', 'Feedback', 'Text adjustments',
                          'OpenCC conversion', 'Compatibility', 'Keeping recordings'])
        # #184: 'Compatibility' is the end of the Misc page (Windows only, hidden elsewhere)
        tabs = {'Feedback': 'recording_options', 'Keeping recordings': 'correction_popup',
                'Compatibility': 'misc',
                'Text adjustments': 'post_processing', 'OpenCC conversion': 'post_processing',
                'Model': 'model_options', 'Run': 'model_options', 'Decoding': 'model_options',
                'Advanced': 'model_options'}
        for header, members in w.sections:
            self.assertIsInstance(header, DividingHeader)
            self.assertTrue(members)
            tab = tabs[header.text()]
            layout = (w.mode_segments['model_options.use_api'].content_layout
                      if tab == 'model_options' else w.tab_pages[tab].widget().layout())
            index = layout.indexOf(header)
            self.assertGreaterEqual(index, 0)
            self.assertIs(layout.itemAt(index + 1).widget(), members[0].field)
            self.assertEqual(header.objectName(), f'{tab}_{header.text()}_header')
        opencc = next(members for h, members in w.sections if h.text() == 'OpenCC conversion')
        self.assertEqual([s.path for s in opencc],
                         ['post_processing.opencc_keep', 'post_processing.opencc_config'])

    def test_a_section_title_is_translated_in_the_models_context(self):
        use_language('zh_TW')
        self.addCleanup(back_to_source)
        w = self.make(WIN)
        self.assertEqual([h.text() for h, _ in w.sections],
                         ['模型', '運算', '解碼', '進階', '提示', '文字調整', 'OpenCC 繁簡轉換',
                          '相容性', '錄音保存'])

    def test_a_section_header_is_placed_once_even_for_a_setting_in_between(self):
        entries = {'a': {**KINDS['flag'], 'section': 'Group', 'title': 'A'},
                   'b': {**KINDS['flag'], 'title': 'B'},
                   'c': {**KINDS['flag'], 'section': 'Group', 'title': 'C'}}
        w = self.synthetic(entries)
        self.assertEqual([h.text() for h, _ in w.sections], ['Group'])
        self.assertEqual([s.path for s in w.sections[0][1]], ['misc.a', 'misc.c'])
        self.assertEqual(list(w.settings), ['misc.a', 'misc.c', 'misc.b'])

    def test_a_section_whose_first_setting_has_no_widget_gets_no_header_for_it(self):
        entries = {'gone': {'type': 'str', 'value': 'x', 'in_window': False, 'section': 'Only'},
                   'here': {**KINDS['flag'], 'title': 'Here'}}
        w = self.synthetic(entries)
        self.assertEqual(w.sections, [])

    def test_an_entry_with_a_section_but_no_widget_never_touches_the_section_bookkeeping(self):
        # rc.5 item 14: it used to count as "the section being built" and could raise
        entries = {'gone': {'type': 'str', 'value': 'x', 'in_window': False, 'section': 'Only'},
                   'a': {**KINDS['flag'], 'section': 'Only', 'title': 'A'},
                   'b': {**KINDS['flag'], 'section': 'Only', 'title': 'B'}}
        w = self.synthetic(entries)
        self.assertEqual([h.text() for h, _ in w.sections], ['Only'])
        self.assertEqual([s.path for s in w.sections[0][1]], ['misc.a', 'misc.b'])

    def test_the_action_bar_is_below_the_tabs_the_restart_notice_after_revert(self):
        w = self.make()
        layout = w.main_layout
        self.assertIs(layout.itemAt(0).widget(), w.tabs)
        row = layout.itemAt(1).layout()
        self.assertIs(row.itemAt(0).widget(), w.reset_button)     # never moved by the notice
        self.assertIs(row.itemAt(1).widget(), w.restart_pair)
        self.assertIs(w.restart_notice.parentWidget(), w.restart_pair)
        self.assertIs(w.restart_now_button.parentWidget(), w.restart_pair)
        self.assertIsNotNone(row.itemAt(2).spacerItem())
        self.assertEqual(layout.count(), 2)
        group = row.itemAt(3).widget()
        self.assertIs(group, w.apply_button.parentWidget())
        self.assertIs(group, w.ok_button.parentWidget())

    def test_the_bar_buttons_their_texts_names_and_looks(self):
        w = self.make()
        names = [b.objectName() for b in w.findChildren(Button)
                 if b.objectName().startswith('settings_')]
        self.assertEqual(sorted(names), ['settings_apply_button', 'settings_ok_button',
                                         'settings_reset_button'])
        self.assertIs(self.button(w, 'reset'), w.reset_button)
        self.assertIs(self.button(w, 'apply'), w.apply_button)
        self.assertIs(self.button(w, 'ok'), w.ok_button)
        self.assertEqual(w.restart_now_button.objectName(), 'settings_restart_now_button')
        self.assertEqual(w.reset_button.text(), 'Revert')
        self.assertEqual(w.reset_button.toolTip(), 'Reset to saved settings')
        self.assertEqual(w.apply_button.text(), 'Apply')
        self.assertEqual(w.ok_button.text(), 'OK')
        self.assertEqual(w.restart_now_button.text(), 'Restart now')
        self.assertEqual(w.reset_button.kind, 'default')     # plain grey, like Apply (not basic)
        self.assertEqual(w.apply_button.kind, 'default')
        self.assertEqual(w.ok_button.kind, PRIMARY_VARIANT)
        self.assertEqual(w.restart_now_button.variant, 'default')    # one main action in a row: OK
        self.assertEqual(w.apply_button.corners, (True, False, False, True))
        self.assertEqual(w.ok_button.corners, (False, True, True, False))

    def test_ok_is_the_default_button_and_every_bar_button_takes_enter_when_focused(self):
        w = self.make()
        self.assertTrue(w.ok_button.isDefault())
        self.assertFalse(w.apply_button.isDefault())
        self.assertFalse(w.reset_button.isDefault())
        for button in (w.reset_button, w.apply_button, w.ok_button):
            self.assertTrue(button.autoDefault())

    def test_the_restart_notice_and_its_button_start_hidden(self):
        w = self.make()
        self.assertTrue(w.restart_pair.isHidden())
        self.assertEqual(w.pending_restart, [])

    def test_restart_now_asks_the_program_to_restart(self):
        w = self.make()
        w.restart_now_button.click()
        self.assertEqual(self.restarts, [1])

    def test_the_translated_texts(self):
        use_language('zh_TW')
        self.addCleanup(back_to_source)
        w = self.make()
        self.assertEqual(w.windowTitle(), '設定')
        self.assertEqual(w.reset_button.text(), '還原')
        self.assertEqual(w.reset_button.toolTip(), '還原成已儲存的設定')
        self.assertEqual(w.apply_button.text(), '套用')
        self.assertEqual(w.ok_button.text(), '確定')
        self.assertEqual(w.restart_now_button.text(), '立即重新啟動')
        self.assertEqual(w.tabs.tabText(0), '模型')
        self.assertEqual(w.settings[RESTART].field.badge_text(), '需要重新啟動')


class Sizing(Case):
    def screen(self, width, height):
        fake = mock.MagicMock()
        fake.availableGeometry.return_value = QRect(0, 0, width, height)
        return fake

    def build(self, width, height):
        self.install()
        with mock.patch.object(QGuiApplication, 'primaryScreen',
                               return_value=self.screen(width, height)):
            w = sw.SettingsWindow(environment=LINUX)
        self.addCleanup(dispose, w)
        return w

    def test_a_big_screen_gives_the_preferred_size_plus_the_column_of_tabs(self):
        w = self.build(1920, 1080)
        column = w.tabs.column_reserve()
        self.assertEqual(w.width(), sw.PREFERRED_SIZE[0] + column)
        self.assertEqual(w.height(), sw.PREFERRED_SIZE[1])
        self.assertEqual(w.minimumWidth(), sw.MINIMUM_SIZE[0] + column)
        self.assertEqual(w.minimumHeight(), sw.MINIMUM_SIZE[1])

    def test_a_small_screen_caps_the_size_by_the_frame_allowance_and_the_minimum_follows(self):
        w = self.build(800, 600)
        column = w.tabs.column_reserve()
        self.assertEqual(w.width(), min(sw.PREFERRED_SIZE[0] + column, 800 - sw.FRAME_ALLOWANCE[0]))
        self.assertEqual(w.height(), 600 - sw.FRAME_ALLOWANCE[1])
        self.assertLessEqual(w.minimumWidth(), w.width())
        self.assertLessEqual(w.minimumHeight(), w.height())
        self.assertEqual(w.minimumHeight(), min(sw.MINIMUM_SIZE[1], w.height()))

    def test_the_minimum_is_capped_by_a_screen_smaller_than_it(self):
        w = self.build(700, 400)         # 310 high after the allowance: below the 420 minimum
        column = w.tabs.column_reserve()
        self.assertEqual(w.height(), 400 - sw.FRAME_ALLOWANCE[1])
        self.assertEqual(w.minimumHeight(), 400 - sw.FRAME_ALLOWANCE[1])
        self.assertEqual(w.width(), 700 - sw.FRAME_ALLOWANCE[0])
        self.assertEqual(w.minimumWidth(), min(sw.MINIMUM_SIZE[0] + column, 700 - sw.FRAME_ALLOWANCE[0]))

    def test_a_window_that_needs_more_height_opens_with_it_and_not_above_the_screen(self):
        # #518: the hook of the main window, whose page 「修正」 needs more than the preferred height
        with mock.patch.object(sw.SettingsWindow, 'minimum_height', lambda _self, _width: 900):
            w = self.build(1920, 1080)
            self.assertEqual((w.minimumHeight(), w.height()), (900, 900))
            w.resize(w.width(), 500)            # a lower size grows to it
            self.assertEqual(w.height(), 900)
            low = self.build(1366, 728)
        self.assertEqual((low.minimumHeight(), low.height()), (728 - sw.FRAME_ALLOWANCE[1],) * 2)

    def test_a_tiny_screen_never_gives_a_non_positive_size(self):
        w = self.build(10, 10)
        self.assertGreaterEqual(w.width(), 1)
        self.assertGreaterEqual(w.height(), 1)

    def test_fit_to_screen_can_be_run_again_for_another_screen(self):
        w = self.build(1920, 1080)
        with mock.patch.object(QGuiApplication, 'primaryScreen',
                               return_value=self.screen(900, 700)), \
                mock.patch.object(sw.SettingsWindow, 'center_on_screen') as center:
            w.fit_to_screen()
        self.assertEqual(w.height(), 700 - sw.FRAME_ALLOWANCE[1])
        center.assert_called_once_with()

    def test_the_window_is_centred_when_it_is_fitted(self):
        self.install()
        with mock.patch.object(sw.SettingsWindow, 'center_on_screen') as center:
            w = sw.SettingsWindow(environment=LINUX)
        self.addCleanup(dispose, w)
        center.assert_called_once_with()

    def test_control_width_at_minimum_is_the_minimum_less_the_forms_overhead(self):
        w = self.make()
        # #58: the overhead is measured (SettingsWindow.form_overhead), no longer 4 em
        self.assertEqual(w.control_width_at_minimum(),
                         sw.MINIMUM_SIZE[0] - w.form_overhead())
        self.assertGreater(w.control_width_at_minimum(), 0)
        self.assertLess(w.control_width_at_minimum(), sw.MINIMUM_SIZE[0])

    def test_row_fits_measures_a_button_group_against_that_width(self):
        w = self.make()
        self.assertTrue(w.row_fits(['A', 'B', 'C']))
        self.assertFalse(w.row_fits(['x' * 60, 'y' * 60, 'z' * 60]))
        # measuring leaves nothing behind in the window
        before = len(w.findChildren(ButtonGroup))
        w.row_fits(['A', 'B'])
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertEqual(len(w.findChildren(ButtonGroup)), before)

    def test_bring_to_front_restores_a_minimised_window_and_raises_it(self):
        w = self.make()
        for minimised, name in ((True, 'showNormal'), (False, 'show')):
            with mock.patch.object(w, 'isMinimized', return_value=minimised), \
                    mock.patch.object(w, 'showNormal') as show_normal, \
                    mock.patch.object(w, 'show') as show, \
                    mock.patch.object(w, 'raise_') as raise_, \
                    mock.patch.object(w, 'activateWindow') as activate:
                w.bring_to_front()
            called = {'showNormal': show_normal, 'show': show}
            for other, mock_ in called.items():
                self.assertEqual(mock_.call_count, 1 if other == name else 0, (minimised, other))
            raise_.assert_called_once_with()
            activate.assert_called_once_with()


# ============================================================================================
# 4. Applicability: hidden and greyed settings, tabs and headers
# ============================================================================================

class Applicability(Case):
    def test_another_mode_is_hidden_and_the_current_one_shown(self):
        w = self.make()
        shown = lambda path: not w.settings[path].field.isHidden()    # noqa: E731
        self.assertFalse(shown('model_options.api.model'))
        self.assertFalse(shown(BASE_URL))
        self.assertTrue(shown('model_options.whispercpp.threads'))
        self.assertTrue(shown('model_options.local.vad_filter'))
        toggle_widget(w.settings[RELOAD])                              # Use API on
        self.assertTrue(shown('model_options.api.model'))
        self.assertTrue(shown(BASE_URL))
        self.assertFalse(shown('model_options.whispercpp.threads'))
        self.assertFalse(shown('model_options.local.vad_filter'))
        toggle_widget(w.settings[RELOAD])
        self.assertTrue(shown('model_options.whispercpp.threads'))

    def test_hidden_settings_are_not_greyed_out_and_keep_their_value(self):
        w = self.make(overrides={'model_options.api.model': 'gpt-4o-transcribe'})
        s = w.settings['model_options.api.model']
        self.assertTrue(s.field.isHidden())
        self.assertTrue(s.field.control.isEnabled())
        self.assertEqual(s.field.disabled_reason(), '')
        self.assertEqual(s.value(), 'gpt-4o-transcribe')

    def test_a_setting_without_effect_is_greyed_with_the_reason_and_keeps_its_value(self):
        w = self.make()
        s = w.settings[SILENCE]
        self.assertTrue(s.field.control.isEnabled())                   # continuous: it applies
        w.settings[MODE].set_value('press_to_toggle')
        self.assertFalse(s.field.isHidden())
        self.assertFalse(s.field.control.isEnabled())
        reason = sw.reason_text(config_models.conditions_of(SILENCE.split('.'))[0]['reason'])
        self.assertEqual(s.field.disabled_reason(), reason)
        self.assertIn('Only has an effect in the recording modes that detect pauses',
                      s.widget.toolTip())
        self.assertEqual(s.value(), 900)
        w.settings[MODE].set_value('voice_activity_detection')
        self.assertTrue(s.field.control.isEnabled())
        self.assertEqual(s.field.disabled_reason(), '')
        self.assertEqual(s.value(), 900)

    def test_the_reason_is_in_the_interface_language(self):
        use_language('zh_TW')
        self.addCleanup(back_to_source)
        w = self.make(overrides={MODE: 'hold_to_record'})
        reason = w.settings[SILENCE].field.disabled_reason()
        self.assertTrue(reason)
        self.assertNotIn('Only has an effect', reason)
        self.assertEqual(reason, i18n.translate_in('zh_TW', 'config_models',
                                                   config_models.conditions_of(
                                                       SILENCE.split('.'))[0]['reason']))

    def test_auto_detect_language_keeps_the_language_dependent_settings_enabled(self):
        w = self.make()
        s = w.settings[OPENCC]
        self.assertIsNone(w.settings[LANGUAGE].value())
        self.assertTrue(s.field.control.isEnabled())
        w.settings[LANGUAGE].set_value('ja')
        self.assertFalse(s.field.control.isEnabled())
        self.assertTrue(w.settings['post_processing.cjk_latin_spacing'].field.control.isEnabled())
        w.settings[LANGUAGE].set_value('en')
        self.assertFalse(w.settings['post_processing.cjk_latin_spacing'].field.control.isEnabled())
        w.settings[LANGUAGE].set_value('zh')
        self.assertTrue(s.field.control.isEnabled())

    def test_a_setting_that_always_applies_is_left_exactly_as_created(self):
        w = self.make()
        s = w.settings[LIVE]
        with mock.patch.object(s.field, 'set_enabled_with_reason') as grey, \
                mock.patch.object(s.field, 'setVisible') as visible:
            w.refresh_conditions()
        grey.assert_not_called()
        visible.assert_not_called()

    def test_conditions_follow_what_the_widgets_show_not_what_is_stored(self):
        w = self.make()
        self.assertEqual(ConfigManager.get_config_value(*MODE.split('.')), 'continuous')
        w.settings[MODE].set_value('hold_to_record')
        self.assertEqual(ConfigManager.get_config_value(*MODE.split('.')), 'continuous')
        self.assertFalse(w.settings[SILENCE].field.control.isEnabled())

    def test_shown_value_is_the_widgets_value_or_the_stored_one_for_a_setting_not_in_the_window(self):
        w = self.make()
        w.settings[MODE].set_value('hold_to_record')
        self.assertEqual(w.shown_value(MODE), 'hold_to_record')
        w.settings[KEPT].widget.set_text('文件')
        self.assertEqual(w.shown_value(KEPT), ['文件'])
        self.assertEqual(w.shown_value('post_processing.replacements'), [])     # a link (#224)
        self.assertEqual(w.shown_value('recording_options.sample_rate'), 16000)
        self.assertIsNone(w.shown_value('recording_options.nothing_like_it'))

    def test_another_platforms_settings_are_hidden_and_a_tab_with_none_shown_is_hidden(self):
        w = self.make(LINUX)
        for path in (POPUP, 'updates.auto_check', 'updates.channel'):
            self.assertTrue(w.settings[path].field.isHidden(), path)
        self.assertFalse(w.settings[RESTART_2].field.isHidden())
        visible = {c: w.tabs.isTabVisible(w.tabs.indexOf(w.tab_pages[c])) for c in w.tab_categories}
        # rc.5 item 25: the Correction popup tab also holds the list length, which every
        # platform has, so only the Windows-only updates tab is empty here
        self.assertEqual(visible, {'model_options': True, 'recording_options': True,
                                   'post_processing': True, 'misc': True,
                                   'correction_popup': True, 'updates': False})
        w = self.make(WIN)
        self.assertTrue(w.settings[RESTART_2].field.isHidden())
        self.assertFalse(w.settings[POPUP].field.isHidden())
        visible = {c: w.tabs.isTabVisible(w.tabs.indexOf(w.tab_pages[c])) for c in w.tab_categories}
        self.assertTrue(all(visible.values()), visible)

    def test_a_missing_capability_greys_a_setting_instead_of_hiding_it(self):
        w = self.make(WIN_NO_UPDATER)
        for path in ('updates.auto_check', 'updates.channel'):
            s = w.settings[path]
            self.assertFalse(s.field.isHidden(), path)
            self.assertFalse(s.field.control.isEnabled(), path)
            self.assertEqual(s.field.disabled_reason(),
                             sw.reason_text(config_models.CAPABILITIES['updater']), path)
        self.assertTrue(w.tabs.isTabVisible(w.tabs.indexOf(w.tab_pages['updates'])))

    def test_a_subclass_can_keep_a_tab_alive_with_blocks_of_its_own(self):
        class WithExtra(sw.SettingsWindow):
            def tab_has_extra(self, category):
                return category == 'updates'

        self.install()
        w = WithExtra(environment=LINUX)
        self.addCleanup(dispose, w)
        self.assertEqual(sw.SettingsWindow.tab_has_extra(w, 'updates'), False)
        self.assertTrue(w.tabs.isTabVisible(w.tabs.indexOf(w.tab_pages['updates'])))
        # control: a plain window hides that same tab on this platform (rc.5 item 25 gave the
        # Correction popup tab a setting of every platform, so it is no longer the empty one)
        plain = self.make(LINUX)
        self.assertFalse(plain.tabs.isTabVisible(plain.tabs.indexOf(plain.tab_pages['updates'])))

    def test_a_section_header_is_hidden_when_none_of_its_settings_is_shown(self):
        w = self.make(WIN)
        header, members = w.sections[1]
        self.assertFalse(header.isHidden())
        for setting in members:
            setting.field.setVisible(False)
        w.refresh_tabs()
        self.assertTrue(header.isHidden())
        members[0].field.setVisible(True)
        w.refresh_tabs()
        self.assertFalse(header.isHidden())

    def test_every_hidden_or_greyed_state_is_set_without_showing_the_window(self):
        w = self.make()
        self.assertFalse(w.isVisible())
        self.assertTrue(w.settings['model_options.api.model'].field.isHidden())

    def test_the_other_platforms_hotkey_conflict_is_a_warning_not_an_error(self):
        w = self.make(LINUX)
        w.settings[ACTIVATION].widget.editor.set_text('meta+q')       # the popup default is win+q
        self.assertEqual(list(w.model_errors()), [POPUP])
        self.assertEqual(w.invalid_settings(), [])
        self.assertTrue(w.ok_button.isEnabled())
        self.assertFalse(w.settings[ACTIVATION].field.error())

    def test_on_windows_the_same_conflict_names_both_settings_and_blocks_apply(self):
        w = self.make(WIN)
        w.settings[ACTIVATION].widget.editor.set_text('meta+q')
        errors = w.model_errors()
        self.assertEqual(set(errors), {ACTIVATION, POPUP})
        self.assertEqual([s.path for s, _m in w.invalid_settings()], [ACTIVATION, POPUP])
        self.assertFalse(w.ok_button.isEnabled())
        self.assertEqual(w.settings[ACTIVATION].field.error(), errors[ACTIVATION])


# ============================================================================================
# 5. Validation and the enabled state of Apply / OK
# ============================================================================================

class Validation(Case):
    def test_a_number_out_of_range_names_the_range(self):
        w = self.make()
        s = w.settings[SILENCE]
        self.assertIsNone(s.validate())
        s.widget.lineEdit().setText('99999')
        self.assertEqual(s.validate(), 'Enter a whole number from 100 to 10000')
        s.widget.lineEdit().setText('')
        self.assertEqual(s.validate(), 'Enter a whole number from 100 to 10000')

    def test_a_decimal_out_of_range_names_the_range_with_its_decimals(self):
        w = self.make()
        s = w.settings[TEMPERATURE]
        self.assertIsNone(s.validate())
        s.widget.lineEdit().setText('')
        self.assertEqual(s.validate(), 'Enter a number from 0.0 to 1.0')
        d = w.settings['post_processing.writing_key_press_delay']
        d.widget.lineEdit().setText('')
        self.assertEqual(d.validate(), 'Enter a number from 0.000 to 1.000')

    def test_the_url_check_is_the_loaders(self):
        w = self.make()
        s = w.settings[BASE_URL]
        for text in ('ftp://example.com', 'example.com', 'https://', '  '):
            s.widget.setText(text)
            self.assertEqual(s.validate(), config_models.url_error(text), text)
            self.assertTrue(s.validate(), text)
        for text in ('', 'https://example.com/v1'):     # #86: empty is OpenAI's address
            s.widget.setText(text)
            self.assertIsNone(s.validate(), text)

    def test_a_list_reports_its_first_bad_row(self):
        w = self.make()
        s = w.settings[KEPT]
        s.widget.set_rows([('文件',), ('a,b',)])
        self.assertTrue(s.widget.error())
        self.assertEqual(s.validate(), s.widget.error())
        s.widget.set_text('文件')
        self.assertIsNone(s.validate())
        s.widget.set_text(None)
        self.assertIsNone(s.validate())

    def test_the_activation_key_needs_at_least_one_hotkey(self):
        w = self.make()
        s = w.settings[ACTIVATION]
        self.assertIsNone(s.validate())
        s.widget.editor.set_text('')
        self.assertEqual(s.validate(), config_models.no_hotkey_error())
        s.widget.editor.set_text('ctrl+shift+space, f13')
        self.assertIsNone(s.validate())

    def test_the_popup_hotkey_is_checked_like_the_loader(self):
        w = self.make(WIN)
        s = w.settings[POPUP]
        self.assertIsNone(s.validate())
        s.widget.set_text('')
        self.assertEqual(s.validate(), config_models.win_hotkey_error(''))
        s.widget.set_text('q')
        self.assertEqual(s.validate(), config_models.win_hotkey_error('q'))
        self.assertTrue(s.validate())

    def test_a_setting_with_no_check_of_its_own_validates_clean(self):
        w = self.make()
        for path in (LIVE, MODE, 'model_options.common.initial_prompt', API_KEY, OPENCC):
            self.assertIsNone(w.settings[path].validate(), path)

    def test_validation_messages_in_the_interface_language(self):
        use_language('zh_TW')
        self.addCleanup(back_to_source)
        w = self.make()
        w.settings[SILENCE].widget.lineEdit().setText('99999')
        self.assertEqual(w.settings[SILENCE].validate(), '請輸入 100～10000 之間的整數')
        w.settings[TEMPERATURE].widget.lineEdit().setText('')
        self.assertEqual(w.settings[TEMPERATURE].validate(), '請輸入 0.0～1.0 之間的數字')
        w2 = self.make(overrides={RESTART: 'fr'})
        self.assertEqual(w2.settings[RESTART].validate(), config_models.option_error('fr'))
        self.assertEqual(w2.settings[RESTART].widget.options()[-1], 'fr')

    def test_an_invalid_field_shows_its_message_and_disables_apply_and_ok(self):
        w = self.make()
        toggle_widget(w.settings[LIVE])
        self.assertTrue(w.apply_button.isEnabled())
        s = w.settings[TEMPERATURE]
        s.widget.lineEdit().setText('')
        message = 'Enter a number from 0.0 to 1.0'
        self.assertEqual(s.field.error(), message)
        self.assertFalse(w.apply_button.isEnabled())
        self.assertFalse(w.ok_button.isEnabled())
        tip = f'Cannot apply: "{s.label}" {message}'
        self.assertEqual(w.apply_button.toolTip(), tip)
        self.assertEqual(w.ok_button.toolTip(), tip)
        s.widget.setValue(0.5)
        self.assertEqual(s.field.error(), '')
        self.assertTrue(w.apply_button.isEnabled())
        self.assertTrue(w.ok_button.isEnabled())
        self.assertEqual(w.apply_button.toolTip(), '')
        self.assertEqual(w.ok_button.toolTip(), '')

    def test_the_tooltip_names_the_first_invalid_field_in_tab_order(self):
        w = self.make()
        w.settings[SILENCE].widget.lineEdit().setText('')
        w.settings[TEMPERATURE].widget.lineEdit().setText('')
        invalid = w.invalid_settings()
        self.assertEqual([s.path for s, _m in invalid], [TEMPERATURE, SILENCE])
        self.assertIn(w.settings[TEMPERATURE].label, w.ok_button.toolTip())
        self.assertNotIn(w.settings[SILENCE].label, w.ok_button.toolTip())

    def test_the_tooltip_in_the_interface_language(self):
        use_language('zh_TW')
        self.addCleanup(back_to_source)
        w = self.make()
        s = w.settings[TEMPERATURE]
        s.widget.lineEdit().setText('')
        self.assertEqual(w.ok_button.toolTip(), f'無法套用：「{s.label}」請輸入 0.0～1.0 之間的數字')

    def test_a_hidden_invalid_setting_shows_its_error_but_does_not_block(self):
        w = self.make()
        s = w.settings[BASE_URL]
        self.assertTrue(s.field.isHidden())
        s.widget.setText('not-a-url')      # #86: empty is valid now (empty = OpenAI)
        self.assertTrue(s.field.error())
        self.assertEqual(w.invalid_settings(), [])
        self.assertTrue(w.ok_button.isEnabled())
        toggle_widget(w.settings[RELOAD])              # the API section now applies
        self.assertEqual([x.path for x, _m in w.invalid_settings()], [BASE_URL])
        self.assertFalse(w.ok_button.isEnabled())

    def test_a_greyed_invalid_setting_shows_its_error_but_does_not_block(self):
        w = self.make()
        s = w.settings[SILENCE]
        s.widget.lineEdit().setText('')
        w.settings[MODE].set_value('press_to_toggle')
        self.assertFalse(s.field.control.isEnabled())
        self.assertTrue(s.field.error())
        self.assertEqual(w.invalid_settings(), [])
        self.assertTrue(w.ok_button.isEnabled())

    def test_the_widget_check_comes_before_the_models(self):
        w = self.make(overrides={RESTART: 'fr'})
        s = w.settings[RESTART]
        self.assertIn(RESTART, w.model_errors())              # the models say so too
        self.assertEqual(s.field.error(), s.validate())

    def test_a_setting_the_models_reject_shows_the_models_message(self):
        # the activation key's widget check passes for a name the models then clash on
        w = self.make(WIN)
        w.settings[ACTIVATION].widget.editor.set_text('meta+q')
        self.assertIsNone(w.settings[ACTIVATION].validate())          # the widget alone: fine
        message = w.model_errors()[ACTIVATION]
        self.assertTrue(message)
        self.assertEqual(w.settings[ACTIVATION].field.error(), message)
        self.assertEqual(w.settings[POPUP].field.error(), w.model_errors()[POPUP])

    def test_apply_is_only_enabled_when_something_changed_and_ok_when_valid(self):
        w = self.make()
        self.assertFalse(w.apply_button.isEnabled())
        self.assertTrue(w.ok_button.isEnabled())
        toggle_widget(w.settings[LIVE])
        self.assertTrue(w.apply_button.isEnabled())
        toggle_widget(w.settings[LIVE])
        self.assertFalse(w.apply_button.isEnabled())

    def test_widget_config_is_the_configuration_with_the_widgets_values(self):
        w = self.make(extra_config={'unknown_section.key': 5, 'misc.unknown_key': 'kept'})
        toggle_widget(w.settings[LIVE])                        # was True
        w.settings[KEPT].widget.set_text('文件')
        config = w.widget_config()
        self.assertIs(config['misc']['print_to_terminal'], False)
        self.assertEqual(config['post_processing']['opencc_keep'], ['文件'])
        self.assertEqual(config['model_options']['common']['hotwords'], [])  # empty is the empty list
        self.assertEqual(config['unknown_section'], {'key': 5})              # unknown keys kept
        self.assertEqual(config['misc']['unknown_key'], 'kept')
        # ConfigManager's own configuration is not touched
        self.assertIs(ConfigManager.get_config_value('misc', 'print_to_terminal'), True)
        self.assertEqual(ConfigManager.get_config_value('post_processing', 'opencc_keep'), [])
        config['misc']['print_to_terminal'] = 'changed'
        self.assertIs(ConfigManager.get_config_value('misc', 'print_to_terminal'), True)


# ============================================================================================
# 6. What is unapplied, Apply, OK, Reset
# ============================================================================================

class Unapplied(Case):
    def test_a_fresh_window_is_clean(self):
        w = self.make()
        self.assertFalse(w.has_unsaved_changes())
        self.assertEqual(w.changed_paths(), [])

    def test_widget_values_are_keyed_by_category_sub_category_and_key(self):
        w = self.make()
        values = w.widget_values()
        self.assertEqual(set(values), {(s.category, s.sub_category, s.key)
                                       for s in w.settings.values()})
        self.assertIs(values[('misc', None, 'print_to_terminal')], True)
        self.assertEqual(values[('model_options', 'api', 'base_url')], '')    # #86: empty by default
        self.assertEqual(values[('recording_options', None, 'silence_duration')], '900')

    def test_an_edit_is_unapplied_until_edited_back_and_changed_paths_follow_the_order(self):
        w = self.make()
        toggle_widget(w.settings[LIVE])
        toggle_widget(w.settings[RELOAD])
        self.assertTrue(w.has_unsaved_changes())
        self.assertEqual(w.changed_paths(), [RELOAD, LIVE])
        toggle_widget(w.settings[LIVE])
        self.assertEqual(w.changed_paths(), [RELOAD])
        toggle_widget(w.settings[RELOAD])
        self.assertFalse(w.has_unsaved_changes())

    def test_mark_clean_takes_the_widgets_as_the_new_saved_state(self):
        w = self.make()
        toggle_widget(w.settings[LIVE])
        w.mark_clean()
        self.assertFalse(w.has_unsaved_changes())
        self.assertFalse(w.apply_button.isEnabled())
        toggle_widget(w.settings[LIVE])
        self.assertTrue(w.has_unsaved_changes())

    def test_the_lists_are_committed_before_the_snapshot_and_the_comparison(self):
        w = self.make()
        editors = [s.widget for s in w.settings.values()
                   if isinstance(s.widget, (ListEditor, ChipEditor))]
        hotkeys = [s.widget.editor for s in w.settings.values()
                   if isinstance(s.widget, widgets.HotkeyListEditor)]
        self.assertTrue(editors and hotkeys)
        for editor in editors + hotkeys:
            with mock.patch.object(editor, 'flush', wraps=editor.flush) as flush:
                w.mark_clean()
                after_mark_clean = flush.call_count
                w.changed_paths()
                self.assertEqual(after_mark_clean, 1)
                self.assertEqual(flush.call_count, 2)

    def test_a_setting_whose_value_is_edited_to_the_same_text_is_not_a_change(self):
        w = self.make()
        w.settings[LIVE].widget.setChecked(True)
        w.settings[SILENCE].widget.lineEdit().setText('900')
        self.assertFalse(w.has_unsaved_changes())


class Applying(Case):
    def test_apply_saves_what_the_widgets_show_and_stays_open(self):
        w = self.make()
        w.show()
        toggle_widget(w.settings[LIVE])
        level = w.apply_settings()
        self.assertEqual(level, 'live')
        self.assertEqual(self.saves(), 1)
        self.assertIs(ConfigManager.get_config_value('misc', 'print_to_terminal'), False)
        self.assertIs(self.disk['config']['misc']['print_to_terminal'], False)
        self.assertTrue(w.isVisible())
        self.assertFalse(w.has_unsaved_changes())
        self.assertFalse(w.apply_button.isEnabled())

    def test_apply_shows_no_modal_box(self):
        w = self.make()
        toggle_widget(w.settings[LIVE])
        with mock.patch.object(sw.Modal, 'message') as message, \
                mock.patch.object(sw.Modal, 'confirm') as confirm, \
                mock.patch.object(sw.Modal, 'exec') as run:
            w.apply_settings()
        message.assert_not_called()
        confirm.assert_not_called()
        run.assert_not_called()

    def test_apply_announces_the_level_and_the_changed_paths_in_settings_order(self):
        w = self.make()
        toggle_widget(w.settings[LIVE])
        w.apply_settings()
        self.assertEqual(self.applied, [('live', [LIVE])])
        toggle_widget(w.settings[LIVE])
        toggle_widget(w.settings[RELOAD])
        self.assertEqual(w.apply_settings(), 'reload_backend')
        self.assertEqual(self.applied[-1], ('reload_backend', [RELOAD, LIVE]))

    def test_the_strongest_changed_level_wins(self):
        w = self.make()
        toggle_widget(w.settings[LIVE])
        toggle_widget(w.settings[RELOAD])
        w.settings[RESTART].set_value('en')
        self.assertEqual(w.apply_settings(), 'restart')
        self.assertEqual(self.applied, [('restart', [RELOAD, LIVE, RESTART])])

    def test_apply_writes_the_whole_form_not_only_what_changed(self):
        w = self.make()
        # something changes behind the window's back; the window still shows the old value
        ConfigManager.set_config_value(True, 'misc', 'noise_on_completion')
        toggle_widget(w.settings[LIVE])
        w.apply_settings()
        self.assertIs(ConfigManager.get_config_value('misc', 'noise_on_completion'), False)

    def test_apply_with_nothing_changed_returns_empty_and_writes_nothing(self):
        w = self.make()
        self.assertEqual(w.apply_settings(), '')
        self.assertEqual(self.saves(), 0)
        self.assertEqual(self.applied, [])
        self.credentials.store.assert_not_called()

    def test_apply_with_an_invalid_form_returns_none_and_writes_nothing(self):
        w = self.make()
        toggle_widget(w.settings[LIVE])
        w.settings[TEMPERATURE].widget.lineEdit().setText('')
        self.assertIsNone(w.apply_settings())
        self.assertEqual(self.saves(), 0)
        self.assertEqual(self.applied, [])
        self.credentials.store.assert_not_called()
        self.assertIs(ConfigManager.get_config_value('misc', 'print_to_terminal'), True)
        self.assertTrue(w.has_unsaved_changes())

    def test_a_list_edit_is_applied(self):
        w = self.make()
        w.settings[KEPT].widget.set_text('文件')
        self.assertEqual(w.apply_settings(), 'live')
        self.assertEqual(ConfigManager.get_config_value('post_processing', 'opencc_keep'), ['文件'])
        self.assertEqual(self.applied[-1], ('live', [KEPT]))

    def test_an_empty_text_is_stored_as_none(self):
        w = self.make(overrides={'model_options.common.initial_prompt': 'something'})
        w.settings['model_options.common.initial_prompt'].widget.setPlainText('')
        w.apply_settings()
        self.assertIsNone(ConfigManager.get_config_value('model_options', 'common',
                                                         'initial_prompt'))

    def test_the_api_key_goes_to_the_credential_store_not_the_config_nor_the_environment(self):
        w = self.make()
        w.settings[API_KEY].widget.setText('sk-dummy-1')
        self.assertEqual(w.apply_settings(), 'live')
        self.credentials.store.assert_called_once_with(
            ConfigManager.get_config_value('model_options', 'api', 'base_url'), 'sk-dummy-1')
        # os.environ holds only what the user really set (a copy would shadow the store for ever)
        self.assertNotIn('OPENAI_API_KEY', os.environ)
        self.assertIsNone(ConfigManager.get_config_value('model_options', 'api', 'api_key'))
        self.assertIsNone(self.disk['config']['model_options']['api']['api_key'])
        self.assertFalse(w.has_unsaved_changes())
        # the key is no longer on the screen
        self.assertEqual(w.settings[API_KEY].widget.text(), '')

    def test_a_typed_key_replaces_what_was_remembered_of_the_old_one(self):
        # #48 A6: the sign-in details (and an "invalid" marker) described the OLD key
        w = self.make()
        w.settings[API_KEY].widget.setText('sk-dummy-1')
        w.apply_settings()
        self.app_sign_in.forget.assert_called_once_with(
            ConfigManager.get_config_value('model_options', 'api', 'base_url'))

    def test_a_key_that_could_not_be_stored_leaves_the_remembered_account_alone(self):
        self.credentials.store.side_effect = credentials_module.CredentialWriteError('no')
        w = self.make()
        w.settings[API_KEY].widget.setText('sk-dummy-1')
        w.apply_settings()
        self.app_sign_in.forget.assert_not_called()
        self.unexpected_modals.clear()           # the "cannot save" message is the expected one

    def test_the_key_is_stored_under_the_base_url_applied_in_the_same_go(self):
        w = self.make()
        w.settings[BASE_URL].widget.setText('https://whisper.example.com/v1')
        w.settings[API_KEY].widget.setText('sk-dummy-1')
        w.apply_settings()
        self.credentials.store.assert_called_once_with('https://whisper.example.com/v1', 'sk-dummy-1')

    def test_an_apply_that_does_not_touch_the_key_neither_stores_nor_deletes(self):
        os.environ['OPENAI_API_KEY'] = 'sk-from-env'
        w = self.make()
        toggle_widget(w.settings[LIVE])
        w.apply_settings()
        self.credentials.store.assert_not_called()
        self.credentials.delete.assert_not_called()
        self.assertEqual(os.environ.get('OPENAI_API_KEY'), 'sk-from-env')

    def test_with_no_key_at_all_nothing_is_written(self):
        w = self.make()
        toggle_widget(w.settings[LIVE])
        w.apply_settings()
        self.credentials.store.assert_not_called()
        self.credentials.delete.assert_not_called()

    def test_the_key_is_stored_before_it_is_removed_from_the_config_file(self):
        w = self.make()
        w.settings[API_KEY].widget.setText('sk-dummy-2')
        order = []
        self.credentials.store.side_effect = lambda *a: order.append('store')
        with mock.patch.object(ConfigManager, 'save_config',
                               side_effect=lambda *a: order.append(
                                   ('save', ConfigManager.get_config_value(
                                       'model_options', 'api', 'api_key')))):
            w.apply_settings()
        self.assertEqual(order, ['store', ('save', None)])

    def test_a_store_that_fails_saves_nothing_says_so_and_keeps_what_was_typed(self):
        w = self.make()
        w.settings[API_KEY].widget.setText('sk-dummy-3')
        self.credentials.store.side_effect = credentials_module.CredentialWriteError('no room')
        self.assertIsNone(w.apply_settings())
        self.assertEqual(self.saves(), 0)
        self.assertEqual(self.applied, [])
        self.assertEqual(self.unexpected_modals, ['Cannot save the API key'])
        self.unexpected_modals.clear()
        self.assertEqual(w.settings[API_KEY].widget.text(), 'sk-dummy-3')
        self.assertTrue(w.has_unsaved_changes())

    def test_a_restart_setting_shows_the_message_naming_every_pending_setting(self):
        w = self.make()
        self.assertTrue(w.restart_pair.isHidden())
        w.settings[RESTART].set_value('en')
        w.apply_settings()
        label = w.settings[RESTART].label
        self.assertFalse(w.restart_pair.isHidden())
        self.assertEqual(w.restart_notice.text(), '1 setting(s) need a restart')
        self.assertEqual(w.restart_notice.toolTip(), f'• {label}')
        self.assertEqual(w.restart_notice.accessibleDescription(), label)
        self.assertEqual(w.pending_restart, [RESTART])

    def test_the_notice_lists_only_restart_settings_that_differ_from_the_start(self):
        w = self.make()
        w.settings[RESTART].set_value('en')
        toggle_widget(w.settings[LIVE])
        w.apply_settings()
        w.settings[RESTART_2].set_value('pynput')
        w.apply_settings()
        # in the order of the form, not of the changes
        labels = [w.settings[RESTART_2].label, w.settings[RESTART].label]
        self.assertEqual(w.pending_restart, [RESTART_2, RESTART])
        self.assertEqual(w.restart_notice.toolTip(), '\n'.join(f'• {label}' for label in labels))
        # a later apply of a live setting leaves the notice as it was
        toggle_widget(w.settings[LIVE])
        w.apply_settings()
        self.assertEqual(w.pending_restart, [RESTART_2, RESTART])
        self.assertFalse(w.restart_pair.isHidden())
        # put back to what the program was started with, it does not wait any more
        w.settings[RESTART].set_value('auto')
        w.apply_settings()
        self.assertEqual(w.pending_restart, [RESTART_2])

    def test_a_change_with_no_apply_level_counts_as_a_restart(self):
        # only a setting the models do not know has no level; rc.5 item 14 rules that it counts
        # as `restart` (it used to read as "invalid" and keep OK from closing a saved window)
        w = self.synthetic({'flag': KINDS['flag']}, values={'misc.flag': True})
        w.show()
        toggle_widget(w.settings['misc.flag'])
        self.assertEqual(w.apply_settings(), 'restart')
        self.assertEqual(self.applied, [('restart', ['misc.flag'])])
        self.assertEqual(self.saves(), 1)
        self.assertEqual(w.pending_restart, ['misc.flag'])
        self.assertFalse(w.restart_pair.isHidden())
        toggle_widget(w.settings['misc.flag'])
        w.ok_clicked()
        self.assertFalse(w.isVisible())                # put back: nothing waits, OK closes

    def test_a_live_or_reload_apply_does_not_show_the_message(self):
        w = self.make()
        toggle_widget(w.settings[RELOAD])
        w.apply_settings()
        self.assertTrue(w.restart_pair.isHidden())

    def test_the_restart_message_in_the_interface_language(self):
        use_language('zh_TW')
        self.addCleanup(back_to_source)
        w = self.make()
        w.settings[RESTART].set_value('en')
        w.apply_settings()
        self.assertEqual(w.restart_notice.text(), '1 項設定需重新啟動')
        w.settings[RESTART_2].set_value('pynput')
        w.apply_settings()
        self.assertEqual(w.restart_notice.text(), '2 項設定需重新啟動')
        self.assertEqual(w.restart_notice.accessibleDescription(),   # the list separator, 「、」
                         f'{w.settings[RESTART_2].label}、{w.settings[RESTART].label}')

    def test_the_apply_button_applies(self):
        w = self.make()
        toggle_widget(w.settings[LIVE])
        self.button(w, 'apply').click()
        self.assertEqual(self.applied, [('live', [LIVE])])

    def test_the_form_is_validated_as_a_whole_so_a_hidden_invalid_value_is_stored(self):
        w = self.make()
        # hidden: the API is off. #86: an empty address is now valid (empty = OpenAI), so the
        # invalid example is an address without a scheme.
        w.settings[BASE_URL].widget.setText('not-a-url')
        self.assertEqual(w.apply_settings(), 'live')
        self.assertEqual(ConfigManager.get_config_value('model_options', 'api', 'base_url'),
                         'not-a-url')


class OkButton(Case):
    def test_ok_applies_and_closes(self):
        w = self.make()
        w.show()
        toggle_widget(w.settings[LIVE])
        w.ok_button.click()
        self.assertEqual(self.applied, [('live', [LIVE])])
        self.assertFalse(w.isVisible())
        self.assertEqual(self.closed, [1])

    def test_ok_with_nothing_changed_just_closes(self):
        w = self.make()
        w.show()
        w.ok_button.click()
        self.assertEqual(self.saves(), 0)
        self.assertEqual(self.applied, [])
        self.assertFalse(w.isVisible())

    def test_ok_after_a_reload_change_closes(self):
        w = self.make()
        w.show()
        toggle_widget(w.settings[RELOAD])
        w.ok_button.click()
        self.assertEqual(self.applied, [('reload_backend', [RELOAD])])
        self.assertFalse(w.isVisible())

    def test_ok_after_a_restart_change_stays_open_to_show_the_message(self):
        w = self.make()
        w.show()
        w.settings[RESTART].set_value('en')
        w.ok_button.click()
        self.assertTrue(w.isVisible())
        self.assertFalse(w.restart_pair.isHidden())
        self.assertEqual(self.closed, [])
        self.assertEqual(self.applied, [('restart', [RESTART])])

    def test_ok_stays_open_when_the_form_is_invalid(self):
        w = self.make()
        w.show()
        w.settings[TEMPERATURE].widget.lineEdit().setText('')
        w.ok_clicked()
        self.assertTrue(w.isVisible())
        self.assertEqual(self.saves(), 0)

    def test_ok_clicked_is_what_the_ok_button_runs(self):
        w = self.make()
        w.show()
        w.ok_clicked()
        self.assertFalse(w.isVisible())


class Reset(Case):
    def test_reset_goes_back_to_the_saved_values_and_is_clean(self):
        w = self.make()
        toggle_widget(w.settings[LIVE])
        w.settings[MODE].set_value('hold_to_record')
        w.reset_settings()
        self.assertIs(w.settings[LIVE].widget.isChecked(), True)
        self.assertEqual(w.settings[MODE].value(), 'continuous')
        self.assertFalse(w.has_unsaved_changes())
        self.assertFalse(w.apply_button.isEnabled())

    def test_reset_goes_back_to_what_was_last_applied_not_to_the_start(self):
        w = self.make()
        toggle_widget(w.settings[LIVE])
        w.apply_settings()
        toggle_widget(w.settings[LIVE])
        w.reset_settings()
        self.assertIs(w.settings[LIVE].widget.isChecked(), False)

    def test_reset_reads_the_saved_file_again(self):
        w = self.make()
        self.disk['config']['misc']['print_to_terminal'] = False         # edited on disk meanwhile
        self.assertIs(w.settings[LIVE].widget.isChecked(), True)
        w.reset_settings()
        self.assertIs(w.settings[LIVE].widget.isChecked(), False)
        self.assertFalse(w.has_unsaved_changes())                       # and the snapshot follows
        self.assertFalse(w.apply_button.isEnabled())

    def test_reset_runs_the_applicability_rules_again(self):
        w = self.make()
        toggle_widget(w.settings[RELOAD])
        self.assertFalse(w.settings[BASE_URL].field.isHidden())
        w.reset_settings()
        self.assertTrue(w.settings[BASE_URL].field.isHidden())
        self.assertFalse(w.settings['model_options.whispercpp.device'].field.isHidden())

    def test_reset_clears_the_errors_it_fixes(self):
        w = self.make()
        w.settings[TEMPERATURE].widget.lineEdit().setText('')
        self.assertTrue(w.settings[TEMPERATURE].field.error())
        w.reset_settings()
        self.assertEqual(w.settings[TEMPERATURE].field.error(), '')
        self.assertTrue(w.ok_button.isEnabled())

    def test_reset_shows_a_stored_none_as_the_default_and_keeps_lists_in_order(self):
        w = self.make(overrides={'post_processing.opencc_keep': ['b', 'a', 'c']})
        w.settings['post_processing.opencc_keep'].widget.set_text('x')
        w.reset_settings()
        self.assertEqual(w.settings['post_processing.opencc_keep'].value(), ['b', 'a', 'c'])

    def test_reset_empties_the_api_key_field_it_never_refills_it_with_a_key(self):
        w = self.make()
        w.settings[API_KEY].widget.setText('sk-dummy-3')
        w.apply_settings()                           # the key is now in the store, not the form
        w.settings[API_KEY].widget.setText('sk-dummy-4')
        w.reset_settings()
        self.assertEqual(w.settings[API_KEY].widget.text(), '')
        self.assertFalse(w.has_unsaved_changes())

    def test_reset_leaves_the_restart_message_as_it_is(self):
        w = self.make()
        w.settings[RESTART].set_value('en')
        w.apply_settings()
        w.reset_settings()
        self.assertFalse(w.restart_pair.isHidden())
        self.assertEqual(w.pending_restart, [RESTART])

    def test_the_reset_button_resets(self):
        w = self.make()
        toggle_widget(w.settings[LIVE])
        self.button(w, 'reset').click()
        self.assertFalse(w.has_unsaved_changes())

    def test_update_widgets_from_config_reads_the_configuration_not_the_snapshot(self):
        w = self.make()
        ConfigManager.set_config_value(False, 'misc', 'print_to_terminal')
        w.update_widgets_from_config()
        self.assertIs(w.settings[LIVE].widget.isChecked(), False)
        self.assertTrue(w.has_unsaved_changes())            # the snapshot is untouched


# ============================================================================================
# 7. Keys, closing, the question
# ============================================================================================

class Keys(Case):
    def test_escape_closes_the_window(self):
        w = self.make()
        w.show()
        QTest.keyClick(w, Qt.Key_Escape)
        self.assertFalse(w.isVisible())
        self.assertEqual(self.closed, [1])

    def test_escape_with_unapplied_edits_goes_through_the_question(self):
        w = self.make()
        w.show()
        toggle_widget(w.settings[LIVE])
        with mock.patch.object(sw, 'ask_unapplied', return_value='keep') as ask:
            QTest.keyClick(w, Qt.Key_Escape)
        ask.assert_called_once_with(w)
        self.assertTrue(w.isVisible())

    def test_enter_presses_ok_unless_the_focus_keeps_it(self):
        w = self.make()
        w.show()
        toggle_widget(w.settings[LIVE])
        w.settings[LIVE].widget.setFocus()
        QTest.keyClick(w.settings[LIVE].widget, Qt.Key_Return)
        self.assertFalse(w.isVisible())
        self.assertEqual(self.applied, [('live', [LIVE])])

    def test_the_keypad_enter_does_the_same(self):
        w = self.make()
        w.show()
        toggle_widget(w.settings[LIVE])
        w.settings[LIVE].widget.setFocus()
        QTest.keyClick(w.settings[LIVE].widget, Qt.Key_Enter)
        self.assertFalse(w.isVisible())

    def test_enter_belongs_to_a_text_field_a_number_box_a_dropdown_and_a_text_area(self):
        entries = {k: KINDS[k] for k in ('name', 'count', 'size', 'free', 'notes', 'flag')}
        w = self.synthetic(entries)
        w.show()
        for key in ('name', 'count', 'size', 'free', 'notes'):
            widget = w.settings[f'misc.{key}'].widget
            focus = widget.lineEdit() if key in ('count',) else widget
            focus.setFocus()
            QTest.keyClick(focus, Qt.Key_Return)
            self.assertTrue(w.isVisible(), key)

    def test_enter_belongs_to_a_list_view_too(self):
        w = self.make()
        editor = widgets.make_list_editor('replacements')    # on the 「詞庫」 page since #224
        editor.setParent(w.tabs.currentWidget())
        w.show()
        editor.show()
        view = editor.view
        w.activateWindow()
        view.setFocus()
        self.assertIs(w.focusWidget(), view)
        QTest.keyClick(view, Qt.Key_Return)
        self.assertTrue(w.isVisible())

    def test_enter_on_a_focused_button_presses_that_button_not_ok(self):
        w = self.make()
        w.show()
        toggle_widget(w.settings[LIVE])
        w.reset_button.setFocus()
        # the key event as it reaches the window while the button has the focus
        QTest.keyClick(w, Qt.Key_Return)
        self.assertTrue(w.isVisible())
        self.assertEqual(self.applied, [])
        self.assertTrue(w.has_unsaved_changes())              # OK was not pressed
        QTest.keyClick(w.reset_button, Qt.Key_Return)         # the button handles its own Enter
        self.assertFalse(w.has_unsaved_changes())

    def test_enter_does_nothing_while_ok_is_disabled(self):
        w = self.make()
        w.show()
        w.settings[TEMPERATURE].widget.lineEdit().setText('')
        self.assertFalse(w.ok_button.isEnabled())
        w.settings[LIVE].widget.setFocus()
        QTest.keyClick(w.settings[LIVE].widget, Qt.Key_Return)
        self.assertTrue(w.isVisible())

    def test_other_keys_go_to_the_default_handler(self):
        w = self.make()
        w.show()
        QTest.keyClick(w, Qt.Key_A)
        self.assertTrue(w.isVisible())


class Closing(Case):
    def test_a_clean_window_closes_silently_and_says_so(self):
        w = self.make()
        w.show()
        with mock.patch.object(sw, 'ask_unapplied') as ask:
            w.close()
        ask.assert_not_called()
        self.assertFalse(w.isVisible())
        self.assertEqual(self.closed, [1])

    def test_unapplied_edits_ask_and_keep_editing_keeps_the_window_and_the_edits(self):
        w = self.make()
        w.show()
        toggle_widget(w.settings[LIVE])
        with mock.patch.object(sw, 'ask_unapplied', return_value='keep') as ask:
            w.close()
        ask.assert_called_once_with(w)
        self.assertTrue(w.isVisible())
        self.assertIs(w.settings[LIVE].widget.isChecked(), False)
        self.assertEqual(self.closed, [])
        self.assertEqual(self.saves(), 0)

    def test_an_unknown_answer_keeps_editing(self):
        w = self.make()
        w.show()
        toggle_widget(w.settings[LIVE])
        with mock.patch.object(sw, 'ask_unapplied', return_value='whatever'):
            w.close()
        self.assertTrue(w.isVisible())

    def test_discard_goes_back_to_the_last_applied_configuration_and_closes(self):
        w = self.make()
        w.show()
        toggle_widget(w.settings[LIVE])
        w.apply_settings()                                  # applied: False
        toggle_widget(w.settings[LIVE])                     # edited again: True
        toggle_widget(w.settings[RELOAD])
        with mock.patch.object(sw, 'ask_unapplied', return_value='discard'):
            w.close()
        self.assertFalse(w.isVisible())
        self.assertEqual(self.closed, [1])
        self.assertIs(w.settings[LIVE].value(), False)
        self.assertIs(w.settings[RELOAD].value(), False)
        self.assertFalse(w.has_unsaved_changes())
        # reopened it is clean: closing again asks nothing
        w.show()
        with mock.patch.object(sw, 'ask_unapplied') as ask:
            w.close()
        ask.assert_not_called()

    def test_discard_reads_the_saved_file_again(self):
        w = self.make()
        w.show()
        self.cm.config['misc']['print_to_terminal'] = False      # memory drifted from the file
        toggle_widget(w.settings[RELOAD])
        with mock.patch.object(sw, 'ask_unapplied', return_value='discard'):
            w.close()
        self.assertIs(w.settings[LIVE].widget.isChecked(), True)      # the file's value
        self.assertIs(ConfigManager.get_config_value('misc', 'print_to_terminal'), True)

    def test_apply_and_close_applies_then_closes(self):
        w = self.make()
        w.show()
        toggle_widget(w.settings[LIVE])
        with mock.patch.object(sw, 'ask_unapplied', return_value='apply'):
            w.close()
        self.assertFalse(w.isVisible())
        self.assertEqual(self.applied, [('live', [LIVE])])
        self.assertEqual(self.closed, [1])
        self.assertIs(ConfigManager.get_config_value('misc', 'print_to_terminal'), False)

    def test_apply_and_close_with_a_restart_setting_stays_to_show_the_message(self):
        w = self.make()
        w.show()
        w.settings[RESTART].set_value('en')
        with mock.patch.object(sw, 'ask_unapplied', return_value='apply'):
            w.close()
        self.assertTrue(w.isVisible())
        self.assertEqual(self.closed, [])
        self.assertFalse(w.restart_pair.isHidden())
        self.assertEqual(self.applied, [('restart', [RESTART])])

    def test_apply_and_close_with_an_invalid_field_stays_and_writes_nothing(self):
        w = self.make()
        w.show()
        w.settings[TEMPERATURE].widget.lineEdit().setText('')
        with mock.patch.object(sw, 'ask_unapplied', return_value='apply'):
            w.close()
        self.assertTrue(w.isVisible())
        self.assertEqual(self.saves(), 0)
        self.assertEqual(self.closed, [])

    def test_only_edits_after_the_last_apply_count(self):
        w = self.make()
        w.show()
        toggle_widget(w.settings[LIVE])
        w.apply_settings()
        with mock.patch.object(sw, 'ask_unapplied') as ask:
            w.close()
        ask.assert_not_called()
        self.assertFalse(w.isVisible())

    def test_closing_cancels_a_key_recording_in_progress(self):
        w = self.make(WIN)
        source = mock.Mock()
        w.set_capture_source(source)
        w.show()
        for path, owner in ((POPUP, lambda s: s.widget), (ACTIVATION, lambda s: s.widget)):
            capture = owner(w.settings[path]).capture
            capture.start()
            self.assertTrue(capture.is_recording(), path)
        with mock.patch.object(sw, 'ask_unapplied', return_value='keep'):
            w.close()
        for path in (POPUP, ACTIVATION):
            self.assertFalse(w.settings[path].widget.capture.is_recording(), path)
        self.assertEqual(source.end.call_count, 2)

    def test_a_closed_window_can_be_shown_again(self):
        w = self.make()
        w.show()
        w.close()
        w.show()
        self.assertTrue(w.isVisible())


class CaptureSource(Case):
    def test_the_widgets_ask_for_the_source_when_recording_not_when_built(self):
        w = self.make(WIN)
        self.assertIsNone(w.capture_source)
        self.assertIsNone(w.capture_source_for_widgets())
        source = mock.Mock()
        w.set_capture_source(source)
        self.assertIs(w.capture_source, source)
        self.assertIs(w.capture_source_for_widgets(), source)
        capture = w.settings[POPUP].widget.capture
        capture.start()
        source.begin.assert_called_once()
        capture.stop(cancel=True)
        source.end.assert_called_once_with()

    def test_the_activation_key_editor_records_with_the_same_source(self):
        w = self.make()
        source = mock.Mock()
        w.set_capture_source(source)
        capture = w.settings[ACTIVATION].widget.capture
        capture.start()
        source.begin.assert_called_once()
        capture.stop(cancel=True)


class FakeController(QObject):
    """What the window and its panel use of win_hotkey.HotkeyController."""
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.applied = []

    def apply(self, spec):
        self.applied.append(spec)

    def explain(self):
        return ('Registered: Win+Q', 'info')

    def win_letter(self):
        return ''

    def in_use_as_configured(self):
        return True

    def letter_freed(self):
        return False


class HotkeyController(Case):
    def test_the_popup_hotkey_gets_a_panel_right_after_it(self):
        w = self.make(WIN)
        self.assertIsInstance(w.win_hotkey_panel, widgets.WinHotkeyPanel)
        self.assertIs(w.win_hotkey_setting, w.settings[POPUP])
        layout = w.tab_pages['correction_popup'].widget().layout()
        index = layout.indexOf(w.settings[POPUP].field)
        self.assertIs(layout.itemAt(index + 1).widget(), w.win_hotkey_panel)

    def test_the_panel_is_hidden_until_there_is_a_controller(self):
        w = self.make(WIN)
        self.assertTrue(w.win_hotkey_panel.isHidden())
        controller = FakeController()
        w.set_hotkey_controller(controller)
        self.assertFalse(w.win_hotkey_panel.isHidden())
        self.assertIs(w.hotkey_controller, controller)
        self.assertIs(w.win_hotkey_panel.controller, controller)

    def test_the_panel_follows_the_hotkey_setting_on_a_platform_without_it(self):
        w = self.make(LINUX)
        w.set_hotkey_controller(FakeController())
        self.assertTrue(w.win_hotkey_panel.isHidden())

    def test_a_window_without_the_hotkey_setting_just_remembers_the_controller(self):
        w = self.synthetic({'flag': KINDS['flag']})
        controller = FakeController()
        w.set_hotkey_controller(controller)
        self.assertIs(w.hotkey_controller, controller)
        self.assertIsNone(getattr(w, 'win_hotkey_panel', None))

    def test_a_valid_edit_of_the_hotkey_registers_it_at_once(self):
        w = self.make(WIN)
        controller = FakeController()
        w.set_hotkey_controller(controller)
        w.settings[POPUP].widget.set_text('ctrl+alt+w')
        self.assertEqual(controller.applied, ['ctrl+alt+w'])

    def test_an_invalid_edit_or_a_recording_in_progress_registers_nothing(self):
        w = self.make(WIN)
        controller = FakeController()
        w.set_hotkey_controller(controller)
        w.settings[POPUP].widget.set_text('q')              # no modifier: invalid
        self.assertEqual(controller.applied, [])
        w.settings[POPUP].widget.set_text('')
        self.assertEqual(controller.applied, [])
        capture = w.settings[POPUP].widget.capture
        capture.start()
        self.addCleanup(capture.stop, True)
        w.settings[POPUP].widget.set_text('ctrl+alt+w')
        self.assertEqual(controller.applied, [])

    def test_an_edit_before_there_is_a_controller_is_not_registered_later(self):
        w = self.make(WIN)
        w.settings[POPUP].widget.set_text('ctrl+alt+w')
        controller = FakeController()
        w.set_hotkey_controller(controller)
        self.assertEqual(controller.applied, [])

    def test_setting_the_controller_twice_registers_each_edit_once(self):
        # rc.5 item 14: it used to connect the handler once per call
        w = self.make(WIN)
        controller = FakeController()
        w.set_hotkey_controller(controller)
        w.set_hotkey_controller(controller)
        w.settings[POPUP].widget.set_text('ctrl+alt+w')
        self.assertEqual(controller.applied, ['ctrl+alt+w'])

    def test_a_second_controller_replaces_the_first(self):
        w = self.make(WIN)
        first, second = FakeController(), FakeController()
        w.set_hotkey_controller(first)
        w.set_hotkey_controller(second)
        w.settings[POPUP].widget.set_text('ctrl+alt+w')
        self.assertEqual((first.applied, second.applied), ([], ['ctrl+alt+w']))


class AskUnapplied(Case):
    def run_question(self, click=None, on_screen=False):
        shown = []

        def fake_exec(modal):
            shown.append(modal)
            if click is not None:
                modal.actions()[click].click()
            return 0

        w = self.make()
        if on_screen:           # a window that is not on screen has no place for a modal (#203)
            w.show()
            self.addCleanup(w.hide)
        with mock.patch.object(sw.Modal, 'exec', fake_exec):
            answer = sw.ask_unapplied(w)
        return answer, shown[0], w

    def test_the_question_has_three_actions_and_apply_is_the_primary_one(self):
        answer, modal, _w = self.run_question()
        self.assertEqual(answer, 'keep')                      # closing without a choice keeps
        self.assertEqual(modal.title(), 'Unapplied changes')
        self.assertEqual(modal.text(),
                         'Some changes have not been applied yet. What should happen to them?')
        self.assertEqual([b.text() for b in modal.actions()],
                         ['Discard changes', 'Keep editing', 'Apply and close'])
        self.assertEqual(modal.primary_button().text(), 'Apply and close')
        self.assertEqual([b.variant for b in modal.actions()],
                         ['default', 'default', 'primary'])           # only the last is primary
        self.assertEqual(modal.windowTitle(), 'Unapplied changes')

    def test_each_button_gives_its_answer(self):
        for index, expected in ((0, 'discard'), (1, 'keep'), (2, 'apply')):
            answer, _modal, _w = self.run_question(click=index)
            self.assertEqual(answer, expected)

    def test_the_modal_belongs_to_the_window_and_is_cleaned_up(self):
        _answer, modal, w = self.run_question(on_screen=True)
        self.assertIs(modal.parentWidget(), w)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertEqual(w.findChildren(type(modal)), [])

    def test_the_texts_in_the_interface_language(self):
        use_language('zh_TW')
        self.addCleanup(back_to_source)
        _answer, modal, _w = self.run_question()
        self.assertEqual(modal.title(), '有尚未套用的修改')
        self.assertEqual(modal.text(), '有些修改還沒有套用，要怎麼處理？')
        self.assertEqual([b.text() for b in modal.actions()], ['放棄修改', '繼續編輯', '套用並關閉'])


# ============================================================================================
# 8. The translation contexts
# ============================================================================================

class Contexts(Case):
    CATALOGUE = {
        'Settings': '設定', 'Restart now': '立即重新啟動', 'Revert': '還原',
        'Reset to saved settings': '還原成已儲存的設定',
        'Apply': '套用', 'OK': '確定', 'Restart required': '需要重新啟動',
        'Unapplied changes': '有尚未套用的修改', 'Apply and close': '套用並關閉',
        'Discard changes': '放棄修改', 'Keep editing': '繼續編輯',
        '{value} (not an available option)': '{value}（不是可用的選項）',
        'Enter a number from {low} to {high}': '請輸入 {low}～{high} 之間的數字',
        'Enter a whole number from {low} to {high}': '請輸入 {low}～{high} 之間的整數',
        'Cannot apply: "{setting}" {message}': '無法套用：「{setting}」{message}',
        'Some changes have not been applied yet. What should happen to them?':
            '有些修改還沒有套用，要怎麼處理？',
    }

    def test_the_fixed_texts_are_in_the_settings_window_context_of_the_catalogue(self):
        for source, expected in self.CATALOGUE.items():
            self.assertEqual(i18n.translate_in('zh_TW', 'settings_window', source), expected, source)

    def test_titles_and_descriptions_are_in_one_context_per_setting(self):
        use_language('zh_TW')
        self.addCleanup(back_to_source)
        meta = schema_entry(TEMPERATURE)
        translated = sw.setting_text(TEMPERATURE, meta['title'])
        self.assertEqual(translated, i18n.translate_in('zh_TW', f'config:{TEMPERATURE}', meta['title']))
        self.assertNotEqual(translated, meta['title'])
        self.assertEqual(sw.setting_text(TEMPERATURE, meta['description']),
                         i18n.translate_in('zh_TW', f'config:{TEMPERATURE}', meta['description']))
        # another path's context does not translate this text
        self.assertEqual(sw.setting_text('misc.elsewhere', meta['title']), meta['title'])

    def test_tab_titles_are_in_the_tabs_context(self):
        use_language('zh_TW')
        self.addCleanup(back_to_source)
        self.assertEqual(sw.tab_title('model_options'), '模型')
        self.assertEqual(sw.tab_title('recording_options'), '錄音')
        self.assertEqual(sw.tab_title('post_processing'), '後處理')

    def test_reasons_and_section_titles_are_in_the_models_context(self):
        use_language('zh_TW')
        self.addCleanup(back_to_source)
        reason = config_models.conditions_of(SILENCE.split('.'))[0]['reason']
        self.assertEqual(sw.reason_text(reason), i18n.translate_in('zh_TW', 'config_models', reason))
        self.assertNotEqual(sw.reason_text(reason), reason)
        self.assertEqual(sw.section_title(config_models.TEXT_ADJUSTMENTS), '文字調整')

    def test_labels_titles_and_the_window_follow_the_installed_language_at_build_time(self):
        w = self.make()
        self.assertEqual(w.windowTitle(), 'Settings')
        use_language('zh_TW')
        self.addCleanup(back_to_source)
        w2 = self.make()
        self.assertEqual(w2.windowTitle(), '設定')
        self.assertEqual(w.windowTitle(), 'Settings')            # the first one is not retranslated

    def test_no_setting_is_named_in_the_window_code(self):
        # the window is driven by the models' metadata, never by a setting's name
        with open(os.path.join(REPO, 'src', 'whispernib', 'ui', 'settings_window.py'), encoding='utf-8') as f:
            source = f.read()
        for name in ('opencc_keep', 'opencc_config', 'replacements', 'remove_trailing_period',
                     'recording_mode', 'input_method'):
            self.assertNotIn(name, source, name)


if __name__ == '__main__':
    unittest.main()
