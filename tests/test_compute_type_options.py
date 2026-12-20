# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#51 (maintainer, 2026-12-10): faster-whisper's compute types follow its Device.

The settings window offers default / FP16 / INT8+FP16 / FP32 while Device can be CUDA (auto,
cuda) and default / INT8 / FP32 on the CPU, and the options change live with Device
(`option_when`, metadata, never the setting's name). One widget kind holds for every Device
value: the 4-option row of the CUDA set does not fit inside the two mode segments at the
minimum width (measured: 440 px English, 411 px zh-TW against 396 px), so it is a dropdown in
both languages (tests/test_settings_conformance.py). Every type CTranslate2 accepts stays a
valid stored value; an old plain int8 on CUDA is shown as INT8+FP16 (`option_same_as`) and is
returned unchanged until another option is chosen.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_compute_type_options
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

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import config_models  # noqa: E402
from whisperwriter.semantic_qt import Dropdown  # noqa: E402
from whisperwriter.ui.widgets.buttons import ButtonGroup  # noqa: E402
from test_settings_conformance import ENVIRONMENTS, env_window, themed  # noqa: E402

PATH = 'model_options.local.compute_type'
KEYS = tuple(PATH.split('.'))
DEVICE = 'model_options.local.device'
CUDA_SET = ['default', 'float16', 'int8_float16', 'float32']
CPU_SET = ['default', 'int8', 'float32']
EVERY_CT2_TYPE = ['default', 'auto', 'int8', 'int8_float32', 'int8_float16', 'int8_bfloat16',
                  'int16', 'float16', 'bfloat16', 'float32']


class Schema(unittest.TestCase):
    def test_every_type_ctranslate2_accepts_is_a_valid_stored_value(self):
        for value in EVERY_CT2_TYPE:
            with self.subTest(value=value):
                self.assertEqual(config_models.Local(compute_type=value).compute_type, value)

    def test_the_options_follow_the_device(self):
        states = config_models.option_states(KEYS, ENVIRONMENTS['win32'])
        # Device's options in schema order: auto, cuda, cpu
        self.assertEqual(states, [CUDA_SET, CUDA_SET, CPU_SET])
        self.assertEqual(config_models.option_controller(KEYS), DEVICE)

    def test_an_old_int8_runs_as_int8_float16_where_the_device_can_be_cuda(self):
        for device, shown in (('auto', 'int8_float16'), ('cuda', 'int8_float16'),
                              ('cpu', 'int8')):
            with self.subTest(device=device):
                values = {'model_options': {'local': {'device': device}}}
                self.assertEqual(config_models.option_shown_as(KEYS, 'int8', values), shown)
                self.assertEqual(config_models.option_shown_as(KEYS, 'float16', values),
                                 'float16')

    def test_each_offered_option_has_a_label_and_a_help_line(self):
        meta = config_models.field_meta(KEYS)
        for option in sorted(set(CUDA_SET) | set(CPU_SET)):
            self.assertIn(option, meta['option_labels'])
            self.assertIn(option, meta['option_help'])


class Window(unittest.TestCase):
    """The real window: themed, as the app shows it."""

    def window(self, **overrides):
        themed(self)
        w = env_window(self, ENVIRONMENTS['linux (nothing installed)'], **overrides)
        return w, w.settings[PATH], w.settings[DEVICE]

    def test_one_widget_kind_for_every_device(self):
        kinds = set()
        for device in ('auto', 'cuda', 'cpu'):
            _w, setting, _device = self.window(**{DEVICE: device})
            kinds.add(type(setting.widget))
        self.assertEqual(kinds, {Dropdown})     # the measured row does not fit (docstring)

    def test_cuda_offers_four_options_and_the_cpu_three_live(self):
        _w, setting, device = self.window(**{DEVICE: 'cuda'})
        self.assertEqual(setting.shown_options(), CUDA_SET)
        device.set_value('cpu')
        self.assertEqual(setting.shown_options(), CPU_SET)
        device.set_value('auto')
        self.assertEqual(setting.shown_options(), CUDA_SET)

    def test_a_hidden_row_cannot_be_chosen_from_the_keyboard(self):
        _w, setting, _device = self.window(**{DEVICE: 'cpu', PATH: 'default'})
        model = setting.widget.model()
        enabled = [setting.widget.itemData(i) for i in range(setting.widget.count())
                   if model.item(i).isEnabled()]
        self.assertEqual(enabled, CPU_SET)

    def test_an_old_int8_on_cuda_shows_int8_fp16_and_is_returned_unchanged(self):
        _w, setting, device = self.window(**{DEVICE: 'cuda', PATH: 'int8'})
        self.assertEqual(setting.widget.value(), 'int8_float16')     # what runs
        self.assertEqual(setting.value(), 'int8')                     # what is stored
        self.assertEqual(setting.shown_options(), CUDA_SET)
        device.set_value('cpu')
        self.assertEqual(setting.widget.value(), 'int8')
        self.assertEqual(setting.value(), 'int8')
        device.set_value('cuda')
        self.assertEqual(setting.widget.value(), 'int8_float16')
        self.assertIsNone(setting.validate())

    def test_set_value_keeps_an_int8_the_same_way(self):
        _w, setting, _device = self.window(**{DEVICE: 'auto'})
        setting.set_value('int8')
        self.assertEqual(setting.widget.value(), 'int8_float16')
        self.assertEqual(setting.value(), 'int8')

    def test_a_chosen_option_survives_a_device_change_and_stays_in_view(self):
        _w, setting, device = self.window(**{DEVICE: 'cuda', PATH: 'int8'})
        setting.widget.set_value('float16')
        self.assertEqual(setting.value(), 'float16')
        device.set_value('cpu')
        self.assertEqual(setting.value(), 'float16')
        self.assertEqual(setting.shown_options(), ['default', 'float16', 'int8', 'float32'])

    def test_a_stored_type_never_offered_is_shown_and_valid(self):
        _w, setting, _device = self.window(**{DEVICE: 'cuda', PATH: 'bfloat16'})
        self.assertEqual(setting.value(), 'bfloat16')
        self.assertIn('bfloat16', setting.shown_options())
        self.assertIsNone(setting.validate())

    def test_a_type_never_offered_is_not_built_when_not_stored(self):
        _w, setting, _device = self.window(**{DEVICE: 'cuda'})
        self.assertEqual(setting._widget_options(), ['default', 'float16', 'int8_float16',
                                                     'int8', 'float32'])


class ButtonGroupVisibility(unittest.TestCase):
    """The button-group path of options that follow another setting (a group of up to three)."""

    def group(self):
        group = ButtonGroup(['default', 'float16', 'int8', 'float32'], 'default')
        self.addCleanup(group.deleteLater)
        return group

    def test_the_visible_buttons_keep_the_outer_corners(self):
        group = self.group()
        group.set_option_visible('float32', False)
        corners = [b.corners for b in group.buttons if not b.isHidden()]
        self.assertEqual(corners, [(True, False, False, True), (False, False, False, False),
                                   (False, True, True, False)])
        group.set_option_visible('float32', True)
        self.assertEqual(group.buttons[2].corners, (False, False, False, False))
        self.assertEqual(group.buttons[3].corners, (False, True, True, False))

    def test_arrow_keys_skip_a_hidden_option(self):
        group = self.group()
        group.set_option_visible('float16', False)
        self.assertEqual(group.visible_options(), ['default', 'int8', 'float32'])
        QTest.keyClick(group, Qt.Key_Right)
        self.assertEqual(group.value(), 'int8')


if __name__ == '__main__':
    unittest.main()
