# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
rc.6 item 6: whisper.cpp's 運算裝置 is an enumeration (`device: gpu | cpu`), replacing the bool
`use_gpu`: the schema, the load-time migration of an old file, the widget, the backend's `-ng`,
and the flash-attention condition that follows it.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest discover -s tests -p test_whispercpp_device.py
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
zh_tw_module(globals())
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import yaml  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

APP = QApplication.instance() or QApplication(sys.argv)

from whisperwriter import config_models  # noqa: E402
from whisperwriter import whispercpp_backend as wcpp  # noqa: E402
from whisperwriter.ui.widgets.buttons import ButtonGroup  # noqa: E402
from test_config_models import FacadeCase  # noqa: E402
from test_settings_widgets import window  # noqa: E402

DEVICE = ('model_options', 'whispercpp', 'device')


class Schema(unittest.TestCase):
    def test_device_replaces_use_gpu(self):
        section = config_models.WhisperCpp.model_fields
        self.assertIn('device', section)
        self.assertNotIn('use_gpu', section)

    def test_it_is_gpu_or_cpu_and_defaults_to_gpu(self):
        entry = config_models.ui_schema()['model_options']['whispercpp']['device']
        self.assertEqual(entry['options'], ['gpu', 'cpu'])
        self.assertEqual(entry['value'], 'gpu')
        self.assertEqual(entry['title'], 'Device')
        self.assertEqual(entry['apply'], 'reload_backend')
        self.assertEqual(config_models.apply_level(DEVICE), 'reload_backend')

    def test_the_options_have_labels_GPU_and_CPU(self):
        labels = config_models.field_meta(DEVICE)['option_labels']
        self.assertEqual(labels, {'gpu': 'GPU', 'cpu': 'CPU'})

    def test_a_third_value_is_rejected(self):
        self.assertTrue(config_models.field_error(DEVICE, 'npu'))
        self.assertIsNone(config_models.field_error(DEVICE, 'cpu'))

    def test_the_faster_whisper_device_is_unchanged(self):
        entry = config_models.ui_schema()['model_options']['local']['device']
        self.assertEqual(entry['options'], ['auto', 'cuda', 'cpu'])

    def test_the_device_belongs_to_the_whispercpp_backend_only(self):
        # the rc.3 parity walk (test_config_models.C4 / C5) cannot see a setting added since
        for local, backend, hidden in ((False, 'whispercpp', False), (False, 'ctranslate2', True),
                                       (True, 'whispercpp', True)):
            config = {'model_options': {'use_api': local, 'local': {'backend': backend}}}
            verdict = config_models.applicability(DEVICE, config)
            self.assertEqual(verdict.hidden, hidden, (local, backend))

    def test_flash_attention_applies_only_on_the_gpu(self):
        keys = ('model_options', 'whispercpp', 'flash_attn')
        base = {'model_options': {'use_api': False, 'local': {'backend': 'whispercpp'}}}
        for device, applies in (('gpu', True), ('cpu', False)):
            config = {'model_options': dict(base['model_options'],
                                            whispercpp={'device': device})}
            verdict = config_models.applicability(keys, config)
            self.assertEqual(verdict.applies, applies, device)
            self.assertFalse(verdict.hidden)
        self.assertIn('Device', verdict.reason)


class Migration(unittest.TestCase):
    def migrated(self, whispercpp):
        config = {'model_options': {'whispercpp': dict(whispercpp)}}
        config_models.migrate_stored(config)
        return config['model_options']['whispercpp']

    def test_an_explicit_true_becomes_gpu(self):
        self.assertEqual(self.migrated({'use_gpu': True}), {'device': 'gpu'})

    def test_an_explicit_false_becomes_cpu(self):
        self.assertEqual(self.migrated({'use_gpu': False}), {'device': 'cpu'})

    def test_other_keys_are_left_alone(self):
        self.assertEqual(self.migrated({'use_gpu': False, 'threads': 8}),
                         {'device': 'cpu', 'threads': 8})

    def test_a_stored_device_is_the_newer_word_and_wins(self):
        self.assertEqual(self.migrated({'use_gpu': False, 'device': 'gpu'}), {'device': 'gpu'})

    def test_nothing_stored_stays_nothing(self):
        self.assertEqual(self.migrated({'threads': 8}), {'threads': 8})

    def test_a_value_that_is_not_a_bool_is_dropped_without_guessing(self):
        self.assertEqual(self.migrated({'use_gpu': 'maybe'}), {})

    def test_a_config_without_the_section_is_untouched(self):
        config = {'misc': {'save_recordings': 3}}
        config_models.migrate_stored(config)
        self.assertEqual(config, {'misc': {'save_recordings': 3}})


class LoadAndSave(FacadeCase):
    def test_an_old_file_loads_as_the_device_and_the_next_save_drops_the_old_key(self):
        cm = self.load({'model_options': {'whispercpp': {'use_gpu': False}}})
        self.assertEqual(cm.get_config_value(*DEVICE), 'cpu')
        self.assertEqual(cm.get_problems(), [])
        out = os.path.join(self.tmp, 'saved.yaml')
        cm.save_config(out)
        with open(out, encoding='utf-8') as f:
            saved = yaml.safe_load(f)
        self.assertEqual(saved['model_options']['whispercpp']['device'], 'cpu')
        self.assertNotIn('use_gpu', saved['model_options']['whispercpp'])

    def test_true_loads_as_gpu(self):
        cm = self.load({'model_options': {'whispercpp': {'use_gpu': True}}})
        self.assertEqual(cm.get_config_value(*DEVICE), 'gpu')

    def test_no_stored_value_is_the_default_gpu(self):
        cm = self.load({'misc': {'save_recordings': 1}})
        self.assertEqual(cm.get_config_value(*DEVICE), 'gpu')


class Widget(unittest.TestCase):
    def test_a_button_group_with_the_short_labels(self):
        w = window(self)
        setting = w.settings['model_options.whispercpp.device']
        self.assertIsInstance(setting.widget, ButtonGroup)
        self.assertEqual(setting.widget.options(), ['gpu', 'cpu'])
        self.assertEqual([b.text() for b in setting.widget.buttons], ['GPU', 'CPU'])
        self.assertEqual(setting.label, '運算裝置')
        self.assertNotIn('model_options.whispercpp.use_gpu', w.settings)

    def test_choosing_cpu_greys_flash_attention_with_the_reason(self):
        w = window(self, **{'model_options.local.backend': 'whispercpp'})
        flash = w.settings['model_options.whispercpp.flash_attn']
        w.settings['model_options.whispercpp.device'].widget.set_value('cpu')
        self.assertFalse(flash.field.control.isEnabled())
        self.assertIn('運算裝置', flash.field.disabled_reason())
        w.settings['model_options.whispercpp.device'].widget.set_value('gpu')
        self.assertTrue(flash.field.control.isEnabled())

    def test_the_description_names_the_choices(self):
        w = window(self)
        text = w.settings['model_options.whispercpp.device'].field.description()
        self.assertIn('-ng', text)


class Backend(unittest.TestCase):
    def options(self, **whispercpp):
        section = {'server_path': '/opt/whisper-server', 'model_path': '/m/ggml.bin'}
        section.update(whispercpp)
        return {'common': {}, 'local': {'vad_filter': False}, 'whispercpp': section}

    def test_cpu_is_what_use_gpu_false_was(self):
        self.assertFalse(wcpp.parse_options(self.options(device='cpu'))['use_gpu'])

    def test_gpu_and_nothing_stored_use_the_gpu(self):
        self.assertTrue(wcpp.parse_options(self.options(device='gpu'))['use_gpu'])
        self.assertTrue(wcpp.parse_options(self.options())['use_gpu'])

    def test_cpu_passes_ng_exactly_as_use_gpu_false_did_and_gpu_does_not(self):
        cpu = wcpp.build_server_command(wcpp.parse_options(self.options(device='cpu')), 9000)
        gpu = wcpp.build_server_command(wcpp.parse_options(self.options(device='gpu')), 9000)
        self.assertIn('-ng', cpu)
        self.assertNotIn('-ng', gpu)


if __name__ == '__main__':
    unittest.main()
