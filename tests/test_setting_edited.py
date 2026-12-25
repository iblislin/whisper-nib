# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#337: an edit checks and marks the edited setting only (`SettingsWindow.setting_edited`). What the
window shows after it is what a check of the whole form shows, and the edits that need the whole form
still get it.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_setting_edited
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import unittest
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from fomantic_qt.form import FormField  # noqa: E402
from test_settings_models import EXTRA_SAMPLES, window, windows_environment  # noqa: E402
from whisperwriter import config_models  # noqa: E402
from whisperwriter.ui import theme  # noqa: E402
from whisperwriter.ui.widgets.form_state import has_error_state  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

PROMPT = 'model_options.common.initial_prompt'
TEMPERATURE = 'model_options.common.temperature'
BASE_URL = 'model_options.api.base_url'
USE_API = 'model_options.use_api'
ACTIVATION = 'recording_options.activation_key'
POPUP = 'correction_popup.hotkey'
LOW, HIGH = 'recording_options.min_duration', 'recording_options.max_duration'
LINUX = config_models.Environment('linux', frozenset({'ctranslate2'}))


def shown(w):
    """All that a check of the form decides: errors, red controls, bars, dots, the two buttons."""
    return {
        'errors': {path: s.field.error() for path, s in w.settings.items() if s.field.error()},
        'red': [path for path, s in w.settings.items()
                if any(has_error_state(target) for target in s.field.error_targets)],
        'bars': [path for path, s in w.settings.items() if s.field.bar_colour()],
        'dots': [(w.tabs.tab_mark(i), w.tabs.tab_button(i).toolTip()) for i in range(w.tabs.count())],
        'buttons': [(b.isEnabled(), b.toolTip()) for b in (w.apply_button, w.ok_button)],
    }


def samples(setting):
    """[(how, value)]: values to put into the control, and texts to type into a number."""
    meta, path = setting.meta, setting.path
    values = list(EXTRA_SAMPLES.get(path, [])) + list(meta.get('options', []))
    if setting.kind == 'toggle':
        values += [True, False]
    if setting.kind in ('text', 'textarea') and path not in EXTRA_SAMPLES:
        values += ['some words', '']
    typed = []
    if setting.kind in ('number', 'decimal'):
        typed = ['', str(meta.get('min', 0)), str(meta.get('max', 5)), '99999999', '7']
    return [(setting.set_value, value) for value in values] \
        + [(setting.widget.lineEdit().setText, text) for text in typed]


class WhatAnEditShows(unittest.TestCase):
    maxDiff = None

    def test_every_edit_shows_what_a_check_of_the_whole_form_shows(self):
        for environment in (windows_environment(), LINUX):
            w = window(self, environment)
            edits, with_error, unapplied = 0, 0, 0
            for path, setting in w.settings.items():
                for put, value in samples(setting):
                    put(value)
                    after_edit = shown(w)
                    w.refresh_validation()
                    self.assertEqual(after_edit, shown(w), (environment.platform, path, value))
                    edits += 1
                    with_error += bool(after_edit['errors'])
                    unapplied += bool(after_edit['bars'])
            # control: the edits did something
            self.assertGreater(edits, 150)
            self.assertGreater(with_error, 20)
            self.assertGreater(unapplied, 100)


class WhatAnEditCosts(unittest.TestCase):
    def test_one_setting_is_checked(self):
        w = window(self)
        setting = w.settings[PROMPT]
        with mock.patch.object(type(setting), 'validate', autospec=True, return_value=None) as checks, \
                mock.patch.object(w, 'widget_config') as copies:
            setting.widget.setPlainText('some words')
        self.assertEqual({call.args[0].path for call in checks.call_args_list}, {PROMPT})
        copies.assert_not_called()

    def test_a_field_without_a_new_message_is_not_styled_again(self):
        w = window(self)
        field = w.settings[PROMPT].field
        with mock.patch.object(FormField, 'hide_prompt') as hide, \
                mock.patch.object(FormField, 'show_prompt') as show:
            w.refresh_validation()
            hide.assert_not_called()
            for message in ('wrong', 'wrong', 'wrong in another way', None, ''):
                field.set_error(message)
        self.assertEqual([call.args for call in show.call_args_list],
                         [('wrong',), ('wrong in another way',)])
        self.assertEqual(hide.call_count, 1)


class WhatNeedsMoreThanTheSetting(unittest.TestCase):
    def test_a_clash_comes_and_goes_on_both_settings_with_one_edit(self):
        w = window(self, windows_environment())
        self.assertEqual(shown(w)['errors'], {})
        w.settings[ACTIVATION].set_value('meta+q')
        self.assertEqual(set(shown(w)['errors']), {ACTIVATION, POPUP})
        w.settings[POPUP].set_value('ctrl+alt+q')
        self.assertEqual(shown(w)['errors'], {})

    def test_the_shortest_and_the_longest_recording_clash_the_same_way(self):
        w = window(self)
        low, high = w.settings[LOW], w.settings[HIGH]
        high.set_value(5000)
        low.set_value(5000)
        self.assertEqual(set(shown(w)['errors']), {LOW, HIGH})
        low.set_value(100)
        self.assertEqual(shown(w)['errors'], {})

    def test_the_settings_that_can_clash_are_those_that_conflicts_reads(self):
        read, real = set(), config_models.lookup

        def lookup(config, keys, default=None):
            read.add(tuple(keys))
            return real(config, keys, default)
        config = window(self).widget_config()
        with mock.patch.object(config_models, 'lookup', lookup):
            config_models.conflicts(config)
        self.assertEqual(read, set(config_models.CAN_CLASH))

    def test_an_error_blocks_apply_from_the_moment_its_page_applies(self):
        w = window(self)
        w.settings[BASE_URL].widget.setText('not-a-url')
        self.assertTrue(w.ok_button.isEnabled())
        w.settings[USE_API].set_value(True)
        self.assertFalse(w.ok_button.isEnabled())
        w.settings[USE_API].set_value(False)
        self.assertTrue(w.ok_button.isEnabled())

    def test_an_edit_and_back_leaves_no_mark(self):
        w = window(self)
        clean = shown(w)
        edit = w.settings[PROMPT].widget
        before = edit.toPlainText()
        edit.insertPlainText('words')
        w.settings[TEMPERATURE].widget.lineEdit().setText('')
        marked = shown(w)
        self.assertEqual((set(marked['bars']), list(marked['errors'])),
                         ({PROMPT, TEMPERATURE}, [TEMPERATURE]))
        dot, tip = marked['dots'][w.tabs.indexOf(w.tab_pages['model_options'])]
        self.assertEqual(dot, theme.ORANGE)
        self.assertIn('2', tip)
        w.settings[TEMPERATURE].widget.lineEdit().setText('0.0')
        edit.undo()
        self.assertEqual(edit.toPlainText(), before)
        self.assertEqual(shown(w), clean)

    def test_a_value_taken_as_applied_loses_its_mark_with_the_next_edit_of_another(self):
        """As after 「只用於目前的模型」, which puts the model's own value into the field."""
        w = window(self)
        w.settings[PROMPT].widget.setPlainText('the words of this model')
        w._mark_setting_clean(w.settings[PROMPT])
        w.settings[TEMPERATURE].widget.setValue(0.3)
        self.assertEqual(shown(w)['bars'], [TEMPERATURE])

    def test_values_that_come_from_the_file_are_shown_and_checked(self):
        """Revert, an import and another profile put every value in at once."""
        w = window(self)
        w.settings[PROMPT].widget.setPlainText('typed')
        w.settings[TEMPERATURE].widget.lineEdit().setText('')
        section = ConfigManager._instance.config['model_options']
        section['use_api'], section['api']['base_url'] = True, 'ftp://example.com'
        w.update_widgets_from_config()
        w.mark_clean()
        after = shown(w)
        self.assertEqual((after['bars'], list(after['errors'])), ([], [BASE_URL]))
        self.assertFalse(w.ok_button.isEnabled())


if __name__ == '__main__':
    unittest.main()
