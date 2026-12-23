# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The settings window against the pydantic config models (src/whisperwriter/config_models.py): saving through
the validating facade, the window generated from the models, and loader/UI consistency.
Entries G4, H* and I* of docs/config-pydantic-test-list.md.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_settings_models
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
from i18n_support import zh_tw_module  # noqa: E402
zh_tw_module(globals())   # rc.4 wave F: these tests pin the zh-TW wording, now the translation
sys.path.insert(0, os.path.join(REPO, 'tests'))   # the shared rc.3 reference helpers
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication  # noqa: E402
from shiboken6 import isValid  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from theme_support import flush_deferred_deletes  # noqa: E402
from whisperwriter.ui.widgets.buttons import Button  # noqa: E402

from whisperwriter.utils import ConfigManager  # noqa: E402
from whisperwriter.ui import settings_window as sw  # noqa: E402


def window(case, environment=None, **overrides):
    """A settings window over a default config with `overrides` ({'a.b.c': value}), in the
    given config_models.Environment (default: this process's)."""
    cm = ConfigManager()
    cm.schema = cm.load_config_schema()
    cm.config = cm.load_default_config()
    for path, value in overrides.items():
        node = cm.config
        *parents, leaf = path.split('.')
        for key in parents:
            node = node[key]
        node[leaf] = value
    patch = mock.patch.object(ConfigManager, '_instance', cm)
    patch.start()
    case.addCleanup(patch.stop)
    w = sw.SettingsWindow(environment=environment)
    case.addCleanup(lambda: isValid(w) and w.deleteLater())
    return w


def windows_environment():
    from whisperwriter.config_models import Environment
    return Environment('win32', frozenset({'updater'}))


def save(w):
    """Press Apply without touching .env, the real config file or a modal box."""
    with mock.patch.object(sw, 'credentials'), \
            mock.patch.object(ConfigManager, 'save_config') as save_config, \
            mock.patch.object(sw.Modal, 'message'):     # rc.4 wave E: themed, was QMessageBox
        w.apply_settings()
    return save_config


class G4SaveWithInvalidNotApplicableValue(unittest.TestCase):
    def test_a_hidden_invalid_value_is_saved_without_raising(self):
        w = window(self)      # use_api off: the api section is hidden
        w.settings['model_options.api.base_url'].widget.setText('not-a-url')   # no scheme
        self.assertTrue(w.findChild(Button, 'settings_ok_button').isEnabled())
        save_config = save(w)
        save_config.assert_called_once()
        self.assertEqual(ConfigManager.get_config_value('model_options', 'api', 'base_url'),
                         'not-a-url')


def rc3_entries():
    """{dotted path: entry} of the rc.3 YAML schema (the reference; see test_config_models)."""
    from test_config_models import rc3_entries as entries
    return entries()


# rc.3 rules table (.claude/rules/ui-design.md): widget kind -> the Qt class it must be.
KIND_CLASS = {
    'toggle': 'Toggle', 'number': 'NumberInput', 'decimal': 'DecimalInput',
    'button_group': 'ButtonGroup', 'dropdown': 'Dropdown', 'editable_dropdown': 'EditableDropdown',
    'textarea': 'TextArea', 'list': 'ListEditor', 'hotkey_list': 'HotkeyListEditor',
    'hotkey': 'WinHotkeyInput', 'sound_device': 'SoundDeviceInput', 'path': 'SettingPathField',
    'line_edit': 'TextInput',
}


class H1WidgetsByRule(unittest.TestCase):
    def test_every_setting_gets_the_widget_the_rc3_rules_pick_for_its_yaml_entry(self):
        w = window(self)
        reference = rc3_entries()
        # every setting has a widget, except sample_rate (fixed at 16 kHz since rc.4 wave D);
        # the two folders were added in rc.4 wave D, the interface language in wave F
        # 0.2.1 #59: server_path and vad_model_path are kept out of the window (Diagnostics)
        # #54: local.model has no widget either (the model list replaces the size dropdown)
        self.assertEqual(set(w.settings), set(reference) - {'recording_options.sample_rate',
                                                            'model_options.local.model',
                                                            'model_options.whispercpp.server_path',
                                                            'model_options.whispercpp.vad_model_path',
                                                            # #224: edited on the 「詞庫」 page
                                                            'model_options.common.hotwords',
                                                            'post_processing.replacements'}
                         | {'misc.recordings_dir', 'misc.log_dir', 'misc.ui_language',
                            'recording_options.use_previous_context', 'misc.status_indicator',
                            'misc.status_position',    # rc.8 item 4
                            'misc.playful_status_text',    # 0.2.2 #70
                            'misc.status_opacity',    # 0.2.2 #10
                            'misc.streaming_partials',    # #66 M0 (hidden without the capability)
                            'misc.whisper_stream_preview',    # #71 (always shown, #235)
                            'model_options.whispercpp.stream_precision',    # #208
                            'misc.transcript_font',    # #89
                            'misc.transcript_typing_ms',    # 2026-12-14
                            'misc.transcript_box_width',    # #254
                            'misc.status_place',    # #254: the button beside the position
                            'misc.status_style', 'misc.status_style_custom',    # #255
                            'misc.status_waveform', 'misc.status_ripples',
                            'misc.status_ripple_waves', 'misc.status_ripples_follow_voice',
                            'post_processing.fullwidth_comma',    # postproc, 2026-12-10
                            'post_processing.numerals_to_digits',    # #5, 2026-12-18
                            'post_processing.paste_key_hold_ms',    # #184, 2026-12-20
                            'post_processing.exact_replace',    # #85, 2026-12-23
                            'recording_options.max_duration',    # 0.2.1 #60
                            'recording_options.normalise_audio',    # #83
                            'misc.transcripts_low_priority',    # #79
                            'misc.recording_quality',    # #247
                            'correction_popup.history_length',
                            'model_options.whispercpp.device'})    # rc.6 item 6: was use_gpu
        for path, entry in reference.items():
            if path not in w.settings:
                continue
            expected = sw.widget_kind(entry)                 # the rc.3 rule on the rc.3 YAML
            setting = w.settings[path]
            if setting.meta.get('mode_switch') and entry['type'] == 'bool':
                expected = 'button_group'     # 0.2.1 #59: a mode switch's two buttons
            if len(entry.get('options', ())) == sw.BUTTON_GROUP_MAX_OPTIONS + 1:
                # rc.5 item 8: exactly four options are a button group when their labels fit
                # one row (tests/test_settings_layout.py, test_settings_conformance.py measure it)
                self.assertEqual(expected, 'dropdown', path)
                self.assertIn(setting.kind, ('button_group', 'dropdown'), path)
                expected = setting.kind
            self.assertEqual(setting.kind, expected, path)
            cls = KIND_CLASS[expected]
            # rc.4 wave D: single-value lists are chip grids
            if expected == 'list':
                cls = 'ChipEditor'
            self.assertEqual(type(setting.widget).__name__, cls, path)
        # spelled out for a few, by hand from the rules table
        self.assertEqual(w.settings['model_options.local.device'].kind, 'button_group')
        # #51: compute_type's options follow Device (4 on CUDA, 3 on the CPU); whether the four
        # fit one row depends on the theme's fonts, measured themed in test_settings_conformance
        self.assertIn(w.settings['model_options.local.compute_type'].kind,
                      ('button_group', 'dropdown'))
        self.assertEqual(w.settings['model_options.api.model'].kind, 'editable_dropdown')
        self.assertEqual(w.settings['recording_options.activation_key'].kind, 'hotkey_list')


class H2TooltipsFromDescriptions(unittest.TestCase):
    def test_label_and_input_tooltips_are_the_model_descriptions(self):
        # every greying condition holds here, so no tooltip carries a disabled-reason
        w = window(self, **{'model_options.local.vad_filter': True})
        generated = {p: e for p, e in rc3_entries().items()}
        self.assertGreater(len(generated), 40)   # control
        for path in generated:
            if path not in w.settings:
                continue    # no longer in the window (sample_rate, rc.4 wave D)
            field = w.settings[path].field
            if field.isHidden():
                continue    # another platform's setting (rc.4 wave D)
            self.assertTrue(field.control.isEnabled(), path)
            # the description in the field's own translation context (rc.4 wave F)
            # (#55: a setting with option_help also has its option list in the tooltip)
            expected = sw.setting_tooltip(path, w.settings[path].meta,
                                          w.settings[path].tip_options())
            self.assertNotEqual(sw.setting_text(path, w.settings[path].meta['description']),
                                w.settings[path].meta['description'], path)   # translated
            self.assertEqual(field.control.toolTip(), expected, path)
            if field.has_label():
                self.assertEqual(field.form.toolTip(), expected, path)     # over the label


class H3DisplayAfter(unittest.TestCase):
    def test_use_api_opens_the_tab_and_the_modes_sit_in_its_segments(self):
        w = window(self)
        # By hand: rc.3 put use_api after the hotwords (display_after); 0.2.1 #59 (user
        # 2026-12-08) puts the 「本機模型｜API」 switch first, its modes' settings in its
        # attached segment and the backend's in the backend switch's segment inside it.
        # (#224: the hotwords are a link to the 「詞庫」 page, not a setting of the form)
        common = [f'common.{k}' for k in ('language', 'temperature', 'initial_prompt')]
        api = [f'api.{k}' for k in ('model', 'base_url', 'api_key')]
        # #53, #54: the backend segment holds the same four sections for both backends (Model,
        # Run, Decoding, Advanced), a setting one backend lacks skipped; so the fields of both
        # are in this order whatever the backend (the hidden ones are not shown)
        in_segment = ['local.model_path', 'whispercpp.model_path',
                      'local.device', 'local.compute_type',
                      'whispercpp.device', 'whispercpp.flash_attn', 'whispercpp.threads',
                      'whispercpp.stream_precision',    # #208
                      'local.condition_on_previous_text', 'local.vad_filter',
                      'local.without_timestamps', 'whispercpp.suppress_nst',
                      'whispercpp.extra_args']
        mo = 'model_options.'
        page = w.tab_pages['model_options'].widget().layout()

        def order(layout):
            fields = {s.field: p for p, s in w.settings.items()}
            blocks = {b: p for p, b in w.mode_blocks.items()}
            out = []
            for i in range(layout.count()):
                widget = layout.itemAt(i).widget()
                if widget in fields:
                    out.append(fields[widget])
                elif widget in blocks:
                    out.append(blocks[widget])
            return out

        self.assertEqual(order(page), [mo + 'use_api'] + [mo + p for p in common])
        self.assertEqual(order(w.mode_segments[mo + 'use_api'].content_layout),
                         [mo + p for p in api] + [mo + 'local.backend'])
        self.assertEqual(order(w.mode_segments[mo + 'local.backend'].content_layout),
                         [mo + p for p in in_segment])


class H4ModelErrorsInTheWindow(unittest.TestCase):
    def test_a_model_error_shows_under_each_field_involved_and_disables_save(self):
        # D2's conflict: the models report it; no widget-level check knows about it. The
        # popup hotkey is Windows-only (rc.4 wave D), so the window is a Windows one.
        w = window(self, windows_environment(), **{'recording_options.activation_key': 'meta+q',
                            'correction_popup.hotkey': 'win+q'})
        save_button = w.findChild(Button, 'settings_ok_button')
        activation = w.settings['recording_options.activation_key']
        popup = w.settings['correction_popup.hotkey']
        self.assertIn('修正視窗', activation.field.error())
        self.assertIn('開始錄音', popup.field.error())
        self.assertFalse(save_button.isEnabled())
        popup.widget.set_text('ctrl+alt+q')           # what a new recording would store
        self.assertFalse(activation.field.error())
        self.assertFalse(popup.field.error())
        self.assertTrue(save_button.isEnabled())


# The settings applicability depends on, and values to drive each through (C8's review).
CONTROLLERS = {
    'model_options.use_api': (False, True),
    'model_options.local.backend': ('ctranslate2', 'whispercpp'),
    'model_options.common.language': ('zh', 'en'),
    'model_options.whispercpp.device': ('gpu', 'cpu'),
    'model_options.local.vad_filter': (True, False),
    'recording_options.recording_mode': ('continuous', 'press_to_toggle'),
    'post_processing.input_method': ('pynput', 'clipboard'),
    'misc.status_indicator': (True, False),      # rc.8 item 4: greys the status window position
    'model_options.local.model_path': (None, '/models/r3.2'),   # greys the Model size
    'misc.whisper_stream_preview': (False, True),       # #208: hides the preview's model precision
    'misc.save_recordings': (0, 5),                     # #247: greys the recording quality
    'misc.status_style': ('bar', 'ring'),               # #255: which parts a style has
    'misc.status_style_custom': (False, True),          # #255: hides the parts
    'misc.status_ripples': (True, False),               # #255: greys what shapes them
    'misc.status_position': ('top', 'custom'),          # #254: greys 「調整位置」
}


class I1EnabledStateIsApplicability(unittest.TestCase):
    def test_every_field_is_shown_and_enabled_exactly_as_applicability_says(self):
        import itertools
        from whisperwriter.config_models import applicability, conditions_of, setting_paths
        targets = {c['setting'] for k in setting_paths() for c in conditions_of(k)}
        self.assertEqual(targets, set(CONTROLLERS))   # control: every controller is driven
        w = window(self)
        # #208: with the preview on, only the settings that share a dependent with it are varied: a
        # whole second product doubled this test to several minutes on the shared runner
        # (#255: the same for the style of the status window and its parts; #247: the number of
        # recordings kept shares its one dependent with no other controller)
        alone = [
            ({'misc.save_recordings'}, set()),
            ({'misc.whisper_stream_preview'},
             {'misc.status_indicator', 'model_options.use_api', 'model_options.local.backend',
              'model_options.whispercpp.device'}),
            ({'misc.status_style', 'misc.status_style_custom', 'misc.status_ripples'},
             {'misc.status_indicator'}),
            ({'misc.status_position'}, {'misc.status_indicator'})]

        def wanted(combo):
            varied = {path for (path, values), value in zip(CONTROLLERS.items(), combo)
                      if value != values[0]}
            return all(not varied & group or varied <= group | shares for group, shares in alone)

        combos = [combo for combo in itertools.product(*CONTROLLERS.values()) if wanted(combo)]
        for combo in combos:
            for path, value in zip(CONTROLLERS, combo):
                w.settings[path].set_value(value)      # live, as the user would
            shown = {p: s.peek() for p, s in w.settings.items()}
            for path, setting in w.settings.items():
                expected = applicability(path.split('.'), shown.get)
                where = (path, dict(zip(CONTROLLERS, combo)))
                self.assertEqual(setting.field.isHidden(), expected.hidden, where)
                if not expected.hidden:
                    # (#254: the control of a setting with `beside` is its own, not the field's)
                    self.assertEqual(setting.control.isEnabled(), expected.applies, where)
        self.assertEqual(len(combos), 512 + 16 + 1 + 14 + 2)


def ui_error(w, path):
    """The message the window shows under a setting (None when it shows none)."""
    w.refresh_validation()
    return w.settings[path].field.error() or None


# Values to try beyond the ones derived from the YAML (range edges, options).
EXTRA_SAMPLES = {
    'model_options.api.base_url': ['https://api.openai.com/v1', 'http://127.0.0.1:9000/v1',
                                   'api.openai.com/v1', 'ftp://example.com', ''],
    'model_options.api.model': ['whisper-1', 'my-endpoint-model', ''],
    'post_processing.opencc_keep': ['文件, 參數', ''],
    'recording_options.activation_key': ['f13, ctrl+shift+space', 'ctrl_right', 'ctrl+banana',
                                         'ctrl+shift+space, shift+ctrl+space'],
    'correction_popup.hotkey': ['win+q', 'ctrl+alt+f13', 'q', 'win+space'],
}


class I2UiAcceptsWhatTheModelAccepts(unittest.TestCase):
    def samples(self, path, entry):
        """[(value, how)]: how is 'live' (typed into the widget) or 'load' (in the config)."""
        out = [(v, 'live') for v in EXTRA_SAMPLES.get(path, [])]
        if 'min' in entry:
            step = 1 if entry['type'] == 'int' else 10 ** -entry.get('decimals', 2)
            for v in (entry['min'], entry['max'], entry['min'] - step, entry['max'] + step):
                out.append((round(v, 6) if entry['type'] == 'float' else v, 'live'))
        for option in entry.get('options', []):
            out.append((option, 'live'))
        if 'options' in entry or entry.get('options_from') == 'whisper_languages':
            out.append(('not-an-option', 'load'))
            out.append(('zh' if 'options_from' in entry else entry['options'][0], 'load'))
        return out

    def test_ui_and_model_agree_on_every_sample(self):
        from whisperwriter.config_models import field_error
        w = window(self, **{'model_options.use_api': True})   # keep the api section shown
        checked = 0
        for path, entry in rc3_entries().items():
            keys = path.split('.')
            if path not in w.settings:
                continue    # not in the window any more (sample_rate, rc.4 wave D)
            for value, how in self.samples(path, entry):
                if how == 'load':
                    probe = window(self, **{'model_options.use_api': True, path: value})
                else:
                    probe = w
                    setting = w.settings[path]
                    unlimited = setting.unlimited_toggle is not None and value == setting.unlimited
                    if setting.kind in ('number', 'decimal') and not unlimited:
                        if setting.unlimited_toggle is not None:
                            setting.unlimited_toggle.setChecked(False)    # type, not toggle
                        setting.widget.lineEdit().setText(str(value))
                    else:
                        setting.set_value(value)
                model_ok = field_error(keys, None if value == '' else value) is None
                ui_ok = ui_error(probe, path) is None
                self.assertEqual(ui_ok, model_ok, (path, value, ui_error(probe, path)))
                if probe is not w:      # one by one: many windows deleted together take a minute (#135)
                    probe.deleteLater()
                    flush_deferred_deletes()
                checked += 1
            if path in w.settings and entry.get('type') in ('int', 'float'):
                w.settings[path].set_value(entry['value'])   # back to valid for the next
            elif path in EXTRA_SAMPLES:
                w.settings[path].set_value(entry['value'])
        # control: the samples really ran (99 since #54: the size dropdown's samples are gone)
        self.assertGreater(checked, 90)


class I3UiErrorsAreLoaderErrors(unittest.TestCase):
    """What blocks Apply in the window is exactly what the loader calls an error, for the
    configuration the widgets show — across modes, conflicts and settings not in use.
    (Half-typed input, e.g. '5' in a 0–1 box, never reaches a value, so it is the widget's
    own business and not compared here.)"""

    EDITS = [
        ('model_options.api.base_url', 'ftp://example.com'),       # hidden: warning only
        ('model_options.use_api', True),                            # now an error
        ('model_options.use_api', False),
        ('recording_options.activation_key', 'meta+q'),             # conflict on two fields
        ('correction_popup.hotkey', 'win+q'),
        ('correction_popup.hotkey', 'ctrl+alt+q'),
        ('model_options.local.backend', 'whispercpp'),
        ('model_options.whispercpp.device', 'cpu'),
        ('model_options.common.language', 'en'),
        ('post_processing.input_method', 'clipboard'),
        ('recording_options.recording_mode', 'press_to_toggle'),
        ('model_options.use_api', True),
        ('model_options.api.base_url', 'api.example.com'),          # still an error, another one
    ]

    def test_blocking_errors_equal_the_loaders_errors_after_every_edit(self):
        # On both platforms (rc.4 wave D): on Linux the popup hotkey does not apply, so its
        # conflict with an activation key is a warning on both sides.
        from whisperwriter.config_models import Environment, problems
        from test_settings_widgets import patched_config
        for environment in (Environment('win32', frozenset({'updater'})),
                            Environment('linux', frozenset({'ctranslate2'}))):
            patched_config(self)
            w = sw.SettingsWindow(environment=environment)
            self.addCleanup(w.deleteLater)
            seen_nonempty = 0
            for step, (path, value) in enumerate([(None, None)] + self.EDITS):
                if path:
                    w.settings[path].set_value(value)
                w.refresh_validation()
                ui = sorted(s.path for s, _ in w.invalid_settings())
                loader = sorted(p for p, _ in problems(w.widget_config(), environment))
                self.assertEqual(ui, loader, (environment.platform, step, path, value))
                seen_nonempty += bool(ui)
            self.assertGreaterEqual(seen_nonempty, 3)   # control: errors really occurred


if __name__ == '__main__':
    unittest.main()
