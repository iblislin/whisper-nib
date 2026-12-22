# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
0.2.1 UI items on the settings window's Recording tab:

- #33 the sound-device dropdown has a `ui labeled input` label before it that holds only the
  Phosphor `microphone` icon (a generic `ui(prefix_icon=...)` option), and the device comes
  BEFORE the recording mode, which then sits next to the silence / minimum durations it governs;
- #35 `ui(row=...)`: consecutive fields of one tab with the same row name share one row.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_settings_recording_tab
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

from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import config_models  # noqa: E402
from whisperwriter.ui.widgets.inputs import Dropdown  # noqa: E402
from test_settings_conformance import ENVIRONMENTS, env_window, themed  # noqa: E402
from test_settings_layout import tab_order  # noqa: E402
from whisperwriter.ui import settings_window as sw  # noqa: E402
from whisperwriter.ui import settings_widgets  # noqa: E402

LINUX = ENVIRONMENTS['linux (all tools)']
WIN = ENVIRONMENTS['win32']
DEVICE = 'recording_options.sound_device'
MODE = 'recording_options.recording_mode'


class DevicePrefixLabel(unittest.TestCase):
    """#33 (a): a left label with only the microphone icon, declared in the model."""

    def test_the_model_declares_the_icon_and_the_window_never_names_the_setting(self):
        meta = config_models.RecordingOptions.model_fields['sound_device'].json_schema_extra
        self.assertEqual(meta['prefix_icon'], 'microphone')
        with open(os.path.join(REPO, 'src', 'whisperwriter', 'ui', 'settings_window.py'), encoding='utf-8') as f:
            source = f.read()
        self.assertEqual(source.count('microphone'), 1, 'only the tab column icon names it')
        self.assertIn("meta.get('prefix_icon')", source)

    def test_the_dropdown_has_a_joined_label_that_holds_only_the_icon(self):
        themed(self)
        for environment in (WIN, LINUX):
            w = env_window(self, environment)
            widget = w.settings[DEVICE].widget
            self.assertIsInstance(widget, settings_widgets.SoundDeviceInput)
            self.assertIsInstance(widget.dropdown, Dropdown)
            self.assertEqual(widget.prefix_icon, 'microphone')
            box = widget.dropdown.box
            self.assertTrue(box.has_label())
            self.assertEqual(box.label_text, None)         # the icon and nothing else
            self.assertIsNotNone(box.label_icon)

    def test_the_label_is_left_of_the_box_and_as_tall_as_it(self):
        themed(self)
        w = env_window(self, LINUX)
        w.show()
        w.tabs.setCurrentIndex(w.tab_categories.index('recording_options'))
        APP.processEvents()
        box = w.settings[DEVICE].widget.dropdown.box
        label, body = box.label_rect(), box.box_rect()
        self.assertLessEqual(label.right(), body.left() + 1)
        self.assertEqual(label.height(), body.height())
        # the refresh button stays after the dropdown, outside the labeled input
        refresh = w.settings[DEVICE].widget.refresh_button
        dropdown = w.settings[DEVICE].widget.dropdown
        self.assertGreater(refresh.mapTo(w, refresh.rect().topLeft()).x(),
                           dropdown.mapTo(w, dropdown.rect().topRight()).x())

    def test_the_row_keeps_the_input_height_in_a_tall_window(self):
        """The refresh button fills the row's height; it must not make the row grow with the
        window (it was 187 px high in a window 2000 px tall)."""
        themed(self)
        w = env_window(self, LINUX)
        w.show()
        w.tabs.setCurrentIndex(w.tab_categories.index('recording_options'))
        for height in (700, 2000):
            w.resize(w.width(), height)
            APP.processEvents()
            device = w.settings[DEVICE].widget
            self.assertEqual(device.height(), device.dropdown.sizeHint().height(), height)
            self.assertEqual(device.refresh_button.height(), device.dropdown.height(), height)
        self.assertLess(device.height(), 60)

    def test_only_the_setting_that_declares_a_prefix_has_one(self):
        w = env_window(self, LINUX)
        with_prefix = [p for p, s in w.settings.items() if s.meta.get('prefix_icon')]
        self.assertEqual(with_prefix, [DEVICE])

    def test_a_widget_without_a_prefix_slot_fails_loudly(self):
        # a typo in the schema must not silently draw nothing
        meta = {'type': 'int', 'value': 3, 'min': 0, 'max': 9, 'prefix_icon': 'microphone',
                'apply': 'live'}
        w = env_window(self, LINUX)
        with self.assertRaises(TypeError):
            sw.Setting(w, 'recording_options', None, 'invented', meta)


class DeviceBeforeMode(unittest.TestCase):
    """#33 (b): the device first, then the mode, then the durations the mode governs."""

    def test_the_tab_order(self):
        for environment in (WIN, LINUX):
            w = env_window(self, environment)
            names = [name for kind, name in tab_order(w, 'recording_options') if kind == 'field']
            self.assertLess(names.index(DEVICE), names.index(MODE))
            self.assertEqual(names[names.index(MODE) + 1:names.index(MODE) + 4],
                             ['recording_options.silence_duration', 'recording_options.min_duration',
                              'recording_options.max_duration'])

    def test_the_stored_order_is_not_changed(self):
        # the order is display metadata: the declaration (and so the written file) is as before
        keys = list(config_models.RecordingOptions.model_fields)
        self.assertLess(keys.index('recording_mode'), keys.index('sound_device'))
        meta = config_models.RecordingOptions.model_fields['sound_device'].json_schema_extra
        self.assertEqual(meta['display_after'], 'input_backend')


SILENCE = 'recording_options.silence_duration'
MIN = 'recording_options.min_duration'
MAX = 'recording_options.max_duration'     # 0.2.1 #60: Min and Max share the row now


def y_of(widget, ancestor):
    return widget.mapTo(ancestor, widget.rect().topLeft()).y()


def x_of(widget, ancestor):
    return widget.mapTo(ancestor, widget.rect().topLeft()).x()


class TimingRow(unittest.TestCase):
    """#35: two timing fields are one row (schema key `row`), stacked when too narrow. Since
    #60 they are Min and Max duration; Silence duration has a row of its own."""

    def shown(self, environment=LINUX, width=None):
        themed(self)
        w = env_window(self, environment)
        if width:
            w.resize(width, w.height())
        w.show()
        w.tabs.setCurrentIndex(w.tab_categories.index('recording_options'))
        APP.processEvents()
        return w

    def test_the_model_declares_the_row_and_the_window_never_names_it(self):
        for path in ('min_duration', 'max_duration'):
            meta = config_models.RecordingOptions.model_fields[path].json_schema_extra
            self.assertEqual(meta['row'], 'recording_length')
        silence = config_models.RecordingOptions.model_fields['silence_duration']
        self.assertNotIn('row', silence.json_schema_extra)
        with open(os.path.join(REPO, 'src', 'whisperwriter', 'ui', 'settings_window.py'), encoding='utf-8') as f:
            self.assertNotIn('recording_length', f.read())

    def test_the_ui_rule_is_two_short_numeric_fields_at_most(self):
        # the rule (.claude/rules/ui-design.md): `row` is for short numeric fields, at most two
        rows = {}
        for category, settings in config_models.ui_schema().items():
            for key, meta in settings.items():
                if isinstance(meta, dict) and meta.get('row'):
                    rows.setdefault((category, meta['row']), []).append((key, meta['type']))
        self.assertEqual(list(rows), [('recording_options', 'recording_length')])   # control
        for name, members in rows.items():
            self.assertLessEqual(len(members), 2, name)
            self.assertTrue(all(kind in ('int', 'float') for _key, kind in members), name)

    def test_both_fields_share_a_row_at_the_default_width(self):
        w = self.shown()
        a, b = w.settings[MIN].field, w.settings[MAX].field
        holder = a.parentWidget()
        self.assertIs(b.parentWidget(), holder)
        self.assertIsNot(w.settings[SILENCE].field.parentWidget(), holder)   # #60: on its own
        self.assertEqual(w.rows, [holder])
        self.assertEqual(y_of(a, w), y_of(b, w))
        self.assertLess(x_of(a, w) + a.width(), x_of(b, w) + 1)
        self.assertTrue(holder.side_by_side())
        self.assertAlmostEqual(a.width(), b.width(), delta=1)       # equal columns
        # each keeps its label above its control, as everywhere else
        for field in (a, b):
            self.assertTrue(field.has_label())
            self.assertLess(y_of(field.form, w), y_of(field.control, w))

    def test_they_stack_as_before_when_they_do_not_fit(self):
        from whisperwriter.ui.widgets.field_row import FieldRow
        from whisperwriter.ui.widgets.number_input import NumberInput
        from whisperwriter.ui.widgets.form import Field
        themed(self)
        row = FieldRow(8)
        self.addCleanup(row.deleteLater)
        a = row.add_field(Field('Silence duration', NumberInput(0, 9, 1, 3)))
        b = row.add_field(Field('Min duration', NumberInput(0, 9, 1, 3)))
        need = row.row_layout.sizeHint().width()
        for width, together in ((need + 40, True), (need - 5, False), (160, False)):
            row.resize(width, 300)
            row.show()
            APP.processEvents()
            self.assertEqual(row.side_by_side(), together, width)
            self.assertEqual(y_of(a, row) == y_of(b, row), together, width)
            if not together:
                self.assertEqual(x_of(a, row), x_of(b, row), width)        # one above the other
                self.assertEqual(a.width(), row.width())
                self.assertLess(y_of(a, row) + a.height(), y_of(b, row) + 1)
                self.assertGreater(row.heightForWidth(width), row.heightForWidth(need + 40))

    def test_a_little_above_the_windows_minimum_width_both_still_fit_side_by_side(self):
        # measured (#67): Max duration's title row carries the 「不限」 toggle, so its column is
        # wider than the input alone and the pair needs ~100 px more than the English minimum
        # (below that the stacking fall-back keeps everything readable); at the minimum plus
        # that, each column is at least the widest field's size hint
        w = self.shown()
        w.resize(w.minimumSize().width() + 120, w.minimumSize().height())
        APP.processEvents()
        a, b = w.settings[MIN].field, w.settings[MAX].field
        holder = a.parentWidget()
        self.assertTrue(holder.side_by_side())
        self.assertEqual(y_of(a, w), y_of(b, w))
        self.assertGreaterEqual(a.width(), a.sizeHint().width())
        self.assertGreaterEqual(b.width(), b.sizeHint().width())
        for field in (a, b):        # nothing is cut off at the row's right edge
            self.assertLessEqual(field.geometry().right(), holder.width())

    def test_at_the_minimum_width_the_pair_stacks_cleanly(self):
        w = self.shown()
        w.resize(w.minimumSize())
        APP.processEvents()
        a, b = w.settings[MIN].field, w.settings[MAX].field
        holder = a.parentWidget()
        print(f'\ntiming row at the minimum width {w.width()}: '
              f'{"side by side" if holder.side_by_side() else "stacked"}, columns {a.width()} px, '
              f'need {holder.row_layout.column_width()} px')
        if not holder.side_by_side():
            self.assertEqual(x_of(a, w), x_of(b, w))
            self.assertLess(y_of(a, w), y_of(b, w))
        for field in (a, b):
            self.assertLessEqual(field.geometry().right(), holder.width())

    def test_silence_duration_still_greys_out_with_the_recording_mode(self):
        w = self.shown()
        mode, silence, minimum = w.settings[MODE], w.settings[SILENCE], w.settings[MIN]
        mode.widget.set_value('voice_activity_detection')
        APP.processEvents()
        self.assertTrue(silence.field.control.isEnabled())
        mode.widget.set_value('hold_to_record')
        APP.processEvents()
        self.assertFalse(silence.field.control.isEnabled())
        self.assertTrue(minimum.field.control.isEnabled())       # its neighbour is not affected
        self.assertLess(y_of(silence.field, w), y_of(minimum.field, w))    # #60: a row of its own
        mode.widget.set_value('continuous')
        APP.processEvents()
        self.assertTrue(silence.field.control.isEnabled())

    def test_values_and_validation_pass_through_the_row(self):
        w = self.shown()
        silence = w.settings[SILENCE]
        silence.spin.setValue(1200)
        self.assertEqual(silence.value(), 1200)
        silence.spin.lineEdit().setText('5')       # below the minimum of 100
        APP.processEvents()
        self.assertIsNotNone(silence.validate())

    def test_the_tab_order_still_lists_both_fields_after_the_mode(self):
        w = self.shown()
        rows = w.rows[0].fields
        self.assertEqual(rows, [w.settings[MIN].field, w.settings[MAX].field])


if __name__ == '__main__':
    unittest.main()
