# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.4 wave D, the settings window side (docs/rc4-waveD-ledger.md).

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests -p test_settings_rc4d.py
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
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())   # rc.4 wave F: these tests pin the zh-TW wording, now the translation
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from test_settings_widgets import window  # noqa: E402


class T3TitlesInTheWindow(unittest.TestCase):
    def test_labels_are_the_titles(self):
        w = window(self)
        # rc.4 wave F: the models' titles in the interface language (zh_TW in this module)
        self.assertEqual(w.settings['model_options.api.base_url'].field.label_text(), 'API 網址')
        self.assertEqual(w.settings['model_options.local.vad_filter'].widget.text(), 'VAD 過濾')
        self.assertEqual(w.settings['model_options.whispercpp.device'].field.label_text(), '運算裝置')
        from whisperwriter.i18n import uninstall
        from i18n_support import use_language
        uninstall()
        self.addCleanup(use_language, 'zh_TW')
        w = window(self)
        self.assertEqual(w.settings['model_options.api.base_url'].field.label_text(), 'Base URL')
        self.assertEqual(w.settings['model_options.local.vad_filter'].widget.text(), 'VAD filter')
        self.assertEqual(w.settings['model_options.whispercpp.device'].field.label_text(), 'Device')


class S1NoSampleRate(unittest.TestCase):
    def test_sample_rate_is_not_in_the_window(self):
        w = window(self)
        self.assertIn('recording_options.min_duration', w.settings)   # control
        self.assertNotIn('recording_options.sample_rate', w.settings)


from whisperwriter import config_models  # noqa: E402
from whisperwriter.ui.widgets.buttons import ButtonGroup  # noqa: E402
from test_settings_widgets import patched_config  # noqa: E402
from whisperwriter.ui import settings_window as sw  # noqa: E402


def env_window(testcase, environment, **overrides):
    patched_config(testcase, **overrides)
    w = sw.SettingsWindow(environment=environment)
    testcase.addCleanup(w.deleteLater)
    return w


def tab_visible(w, title):
    """`title` is the tab's English source title (shown translated, rc.4 wave F)."""
    from whisperwriter.i18n import translate
    titles = [w.tabs.tabText(i) for i in range(w.tabs.count())]
    return w.tabs.isTabVisible(titles.index(translate('config:tabs', title)))


WIN = config_models.Environment('win32', frozenset({'updater'})) \
    if hasattr(config_models, 'Environment') else None
LIN = config_models.Environment('linux', frozenset({'ctranslate2'})) \
    if hasattr(config_models, 'Environment') else None


class P3FakeWindowsOnLinux(unittest.TestCase):
    def test_input_backend_hidden_popup_hotkey_shown(self):
        w = env_window(self, WIN)
        self.assertTrue(w.settings['recording_options.input_backend'].field.isHidden())
        self.assertFalse(w.settings['correction_popup.hotkey'].field.isHidden())
        self.assertFalse(w.settings['updates.channel'].field.isHidden())
        self.assertTrue(tab_visible(w, 'Correction'))

    def test_linux_typing_tools_are_not_offered(self):
        w = env_window(self, WIN)
        options = w.settings['post_processing.input_method'].widget
        # rc.5 item 1: two offered options are a button group (the schema lists four)
        self.assertIsInstance(options, ButtonGroup)
        self.assertEqual(options.options(), ['pynput', 'clipboard'])


class P4Linux(unittest.TestCase):
    def test_windows_settings_and_their_tabs_are_hidden(self):
        w = env_window(self, LIN)
        self.assertFalse(w.settings['recording_options.input_backend'].field.isHidden())
        self.assertTrue(w.settings['correction_popup.hotkey'].field.isHidden())
        # rc.5 item 25: the tab also holds the list length, which every platform has, so it
        # stays; only the hotkey in it is Windows-only
        self.assertTrue(tab_visible(w, 'Correction'))
        self.assertFalse(w.settings['correction_popup.history_length'].field.isHidden())
        self.assertFalse(tab_visible(w, 'Updates'))
        self.assertTrue(tab_visible(w, 'Misc'))      # control

    def test_a_missing_tool_greys_its_option_with_the_reason(self):
        w = env_window(self, LIN)
        # rc.5 item 1: four offered options whose labels fit one row are a button group
        group = w.settings['post_processing.input_method'].widget
        self.assertIsInstance(group, ButtonGroup)
        button = group.buttons[group.options().index('ydotool')]
        self.assertFalse(button.isEnabled())
        self.assertIn('ydotool', button.toolTip())
        self.assertTrue(group.buttons[group.options().index('pynput')].isEnabled())    # control

    def test_a_greyed_button_group_option(self):
        w = env_window(self, config_models.Environment('linux', frozenset()),
                       **{'model_options.local.backend': 'whispercpp'})
        group = w.settings['model_options.local.backend'].widget
        button = group.buttons[group.options().index('ctranslate2')]
        self.assertFalse(button.isEnabled())
        self.assertIn('CTranslate2', button.toolTip())
        self.assertTrue(group.buttons[group.options().index('whispercpp')].isEnabled())


class F3F4F5Folders(unittest.TestCase):
    def test_every_path_setting_is_a_path_field_that_cannot_be_typed_in(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from whisperwriter.ui.widgets.path_field import PathField
        from whisperwriter.ui import settings_widgets
        self.assertFalse(hasattr(settings_widgets, 'PathInput'))
        w = env_window(self, WIN)
        paths = [p for p, s in w.settings.items() if s.kind == 'path']
        # control: 2 files + 2 folders (0.2.1 #59: server and VAD paths left the window)
        self.assertEqual(len(paths), 4, paths)
        for path in paths:
            widget = w.settings[path].widget
            self.assertIsInstance(widget, PathField, path)
            before = widget.display.text()
            QTest.keyClicks(widget.display, 'C:/typed')
            self.assertEqual(widget.display.text(), before, path)
            self.assertIsNone(widget.value(), path)
        self.assertEqual(w.settings['misc.recordings_dir'].widget.mode, 'directory')
        self.assertEqual(w.settings['model_options.whispercpp.model_path'].widget.mode, 'file')

    def test_null_shows_the_resolved_default(self):
        from whisperwriter import app_paths
        from unittest import mock
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('WHISPER_RECORDINGS_DIR', None)
            w = env_window(self, LIN)
            shown = w.settings['misc.recordings_dir'].widget.display.text()
            self.assertEqual(shown, f'預設（目前：{app_paths.recordings_dir(None)}）')
            logs = w.settings['misc.log_dir'].widget.display.text()
            self.assertEqual(logs, f'預設（目前：{app_paths.default_log_dir()}）')

    def test_a_chosen_folder_is_stored(self):
        w = env_window(self, LIN)
        s = w.settings['misc.recordings_dir']
        s.widget.set_value('/data/rec', user=True)
        self.assertEqual(s.value(), '/data/rec')
        s.widget.clear_button.click()
        self.assertIsNone(s.value())

    def test_the_env_variable_override_is_noted_under_the_field(self):
        from unittest import mock
        with mock.patch.dict(os.environ, {'WHISPER_RECORDINGS_DIR': '/env/rec'}):
            w = env_window(self, LIN, **{'misc.recordings_dir': '/cfg/rec'})
            note = w.settings['misc.recordings_dir'].widget.note
            self.assertFalse(note.isHidden())
            self.assertIn('WHISPER_RECORDINGS_DIR', note.text())
            self.assertIn('/env/rec', note.text())
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('WHISPER_RECORDINGS_DIR', None)
            w = env_window(self, LIN)
            self.assertTrue(w.settings['misc.recordings_dir'].widget.note.isHidden())


class C1C2C5ChipEditors(unittest.TestCase):
    def test_hotwords_and_opencc_keep_are_three_column_chip_editors(self):
        from whisperwriter.ui.widgets.chip_editor import ChipEditor
        from whisperwriter.ui.widgets.list_editor import ListEditor
        w = env_window(self, LIN, **{'model_options.common.hotwords': 'Kafka, GitLab'})
        for path in ('model_options.common.hotwords', 'post_processing.opencc_keep'):
            editor = w.settings[path].widget
            self.assertIsInstance(editor, ChipEditor, path)
            self.assertEqual(editor.columns, 3, path)
            self.assertFalse(editor.keycap, path)
        self.assertEqual(w.settings['model_options.common.hotwords'].value(), ['Kafka', 'GitLab'])
        self.assertIsInstance(w.settings['post_processing.replacements'].widget, ListEditor)

    def test_activation_keys_are_keycap_chips_added_by_recording(self):
        from whisperwriter.ui.widgets.chip_editor import ChipEditor
        w = env_window(self, LIN, **{'recording_options.activation_key': 'f13, ctrl+shift+space'})
        hotkeys = w.settings['recording_options.activation_key'].widget
        self.assertIsInstance(hotkeys.editor, ChipEditor)
        self.assertTrue(hotkeys.editor.keycap)
        self.assertIsNone(hotkeys.editor.add_button)          # the 「錄製」 button adds
        self.assertIs(hotkeys.capture.parentWidget(), hotkeys.editor)
        self.assertEqual(w.settings['recording_options.activation_key'].value(),
                         ['f13', 'ctrl+shift+space'])


class C3KeycapsPerKey(unittest.TestCase):
    def test_friendly_names(self):
        from whisperwriter.key_capture import chord_labels, key_label
        self.assertEqual(chord_labels('ctrl+shift+space', 'linux'), ['Ctrl', 'Shift', 'Space'])
        self.assertEqual(key_label('ctrl_right', 'linux'), '右 Ctrl')
        self.assertEqual(key_label('shift_left', 'linux'), '左 Shift')
        self.assertEqual(key_label('f13', 'linux'), 'F13')
        self.assertEqual(key_label('scroll_lock', 'linux'), 'Scroll Lock')
        self.assertEqual(key_label('seven', 'linux'), '7')
        self.assertEqual(key_label('q', 'linux'), 'Q')
        self.assertEqual(key_label('meta', 'win32'), 'Win')
        self.assertEqual(key_label('meta', 'linux'), 'Super')

    def test_each_key_of_a_chord_is_its_own_keycap(self):
        from test_theme import themed
        themed(self)
        w = env_window(self, LIN, **{'recording_options.activation_key': 'ctrl+shift+space, ctrl_right'})
        editor = w.settings['recording_options.activation_key'].widget.editor
        self.assertEqual([chip.keys() for chip in editor.chips],
                         [['Ctrl', 'Shift', 'Space'], ['右 Ctrl']])
        caps = editor.chips[0].findChildren(type(editor.chips[0].key_labels[0]))
        self.assertGreaterEqual(len(caps), 3)
        self.assertEqual(editor.chips[0].key_labels[0].property('semanticRole'), 'key')
        self.assertNotIn('ctrl + shift', ' '.join(l.text() for l in caps))
        # no key is squeezed below its own width (a 3-key chord was clipped in 3 columns)
        w.tabs.setCurrentIndex(w.tab_categories.index('recording_options'))
        w.show()
        self.addCleanup(w.hide)
        APP.processEvents()
        self.assertEqual(editor.columns, 2)
        for cap in editor.chips[0].key_labels:
            self.assertGreaterEqual(cap.width(), cap.sizeHint().width(), cap.text())


class C4UnitFields(unittest.TestCase):
    def test_unit_fields_are_right_labeled_inputs(self):
        from whisperwriter.ui.widgets.number_input import DecimalInput, NumberInput
        w = env_window(self, LIN)
        units = {p: s.widget.unit() for p, s in w.settings.items()
                 if isinstance(s.widget, (NumberInput, DecimalInput)) and s.widget.unit()}
        self.assertEqual(units, {'recording_options.silence_duration': 'ms',
                                 'recording_options.min_duration': 'ms',
                                 'recording_options.max_duration': 'ms',     # 0.2.1 #60
                                 'misc.transcript_typing_ms': 'ms',    # 2026-12-14
                                 'post_processing.writing_key_press_delay': 's',
                                 'post_processing.paste_key_hold_ms': 'ms'})     # #184
        s = w.settings['recording_options.min_duration']
        s.widget.setValue(250)
        self.assertEqual(s.value(), 250)
        s.widget.lineEdit().setText('99999')
        self.assertIn('之間', s.validate())


if __name__ == '__main__':
    unittest.main()
