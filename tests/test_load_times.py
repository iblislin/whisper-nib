# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
load_times: how long the engine took to load, per model path (rc.5 item 23: the overlay's
「上次約 N 秒」). A small JSON in the app's data dir, never in config.yaml.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_load_times
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import json
import os
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import app_paths  # noqa: E402
from whisperwriter import load_times  # noqa: E402


class Store(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, 'sub', 'load-times.json')
        self.store = load_times.LoadTimes(self.path)

    def test_nothing_is_known_at_first(self):
        self.assertIsNone(self.store.get('/m/a.bin'))
        self.assertIsNone(self.store.get(None))

    def test_a_recorded_duration_is_remembered_per_model_path(self):
        self.store.record('/m/a.bin', 12.4)
        self.store.record('/m/b.bin', 3.0)
        self.assertEqual(self.store.get('/m/a.bin'), 12.4)
        self.assertEqual(self.store.get('/m/b.bin'), 3.0)
        self.assertIsNone(self.store.get('/m/c.bin'))

    def test_it_survives_a_restart(self):
        self.store.record('/m/a.bin', 12.4)
        again = load_times.LoadTimes(self.path)
        self.assertEqual(again.get('/m/a.bin'), 12.4)

    def test_the_last_load_replaces_the_one_before(self):
        self.store.record('/m/a.bin', 12.0)
        self.store.record('/m/a.bin', 8.0)
        self.assertEqual(self.store.get('/m/a.bin'), 8.0)

    def test_no_key_records_nothing(self):
        self.store.record(None, 5.0)         # API mode has no model path
        self.assertFalse(os.path.exists(self.path))

    def test_a_missing_or_broken_file_is_an_empty_store(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, 'w') as f:
            f.write('{ not json')
        self.assertIsNone(self.store.get('/m/a.bin'))
        self.store.record('/m/a.bin', 2.0)      # and the next write repairs it
        self.assertEqual(load_times.LoadTimes(self.path).get('/m/a.bin'), 2.0)

    def test_values_that_are_not_durations_are_ignored(self):
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, 'w') as f:
            json.dump({'/m/a.bin': 'soon', '/m/b.bin': -3, '/m/c.bin': True, '/m/d.bin': 7}, f)
        for key in ('/m/a.bin', '/m/b.bin', '/m/c.bin'):
            self.assertIsNone(self.store.get(key), key)
        self.assertEqual(self.store.get('/m/d.bin'), 7)

    def test_an_unwritable_folder_never_raises(self):
        blocked = load_times.LoadTimes(os.path.join(self.path, 'x', 'y.json'))
        os.makedirs(os.path.dirname(self.path))
        with open(self.path, 'w') as f:       # a FILE where the store wants a folder
            f.write('')
        blocked.record('/m/a.bin', 1.0)       # no exception
        self.assertIsNone(blocked.get('/m/a.bin'))

    def test_it_stays_small(self):
        for n in range(load_times.MAX_ENTRIES + 20):
            self.store.record(f'/m/{n}.bin', float(n))
        with open(self.path) as f:
            self.assertEqual(len(json.load(f)), load_times.MAX_ENTRIES)
        self.assertEqual(self.store.get(f'/m/{load_times.MAX_ENTRIES + 19}.bin'),
                         float(load_times.MAX_ENTRIES + 19))


class Location(unittest.TestCase):
    def test_the_file_is_in_the_apps_data_dir_not_the_config(self):
        path = app_paths.load_times_path({'APPDATA': '/appdata'})
        self.assertEqual(path, os.path.join('/appdata', 'WhisperNib', 'load-times.json'))   # fresh machine (#44)
        self.assertNotIn('config.yaml', path)


class Key(unittest.TestCase):
    def test_api_mode_has_no_key(self):
        self.assertIsNone(load_times.model_key({'use_api': True}))

    def test_whispercpp_is_keyed_by_the_resolved_model_file(self):
        with tempfile.TemporaryDirectory() as t:
            model = os.path.join(t, 'ggml-x.bin')
            with open(model, 'wb') as f:
                f.write(b'm')
            options = {'use_api': False, 'local': {'backend': 'whispercpp'},
                       'whispercpp': {'model_path': model}}
            self.assertEqual(load_times.model_key(options), model)

    def test_whispercpp_without_any_model_has_no_key(self):
        with tempfile.TemporaryDirectory() as t:
            options = {'use_api': False, 'local': {'backend': 'whispercpp'},
                       'whispercpp': {'model_path': os.path.join(t, 'missing.bin')}}
            from unittest import mock
            from whisperwriter import models
            with mock.patch.object(models, 'resolve_model', return_value=models.NO_MODEL):
                self.assertIsNone(load_times.model_key(options))

    def test_faster_whisper_is_keyed_by_its_path_or_model_name(self):
        options = {'use_api': False, 'local': {'backend': 'ctranslate2', 'model': 'base',
                                               'model_path': None}}
        self.assertEqual(load_times.model_key(options), 'base')
        options['local']['model_path'] = '/m/ct2'
        self.assertEqual(load_times.model_key(options), '/m/ct2')


if __name__ == '__main__':
    unittest.main()
