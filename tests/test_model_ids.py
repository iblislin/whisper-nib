# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#13 answer 2: the id of the model in use, the key of `model_overrides` and of the
recommendations (docs/model-settings-design.md section 5). A family id, plus a variant id where
the file names a quantisation; every name the model had before #42 maps to the current one.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_model_ids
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

from whisperwriter import model_ids  # noqa: E402
from whisperwriter import models  # noqa: E402
from whisperwriter.model_ids import ModelId  # noqa: E402

R32 = 'whisper-turbo-zhtw-r3.2'


def whispercpp(path):
    """model_options for the whisper.cpp backend, and a resolver that says `path` is in use."""
    options = {'use_api': False, 'local': {'backend': 'whispercpp'},
               'whispercpp': {'model_path': path}}
    return options, (lambda configured: models.ModelChoice(path, 'configured') if path
                     else models.NO_MODEL)


class FromAGgmlFile(unittest.TestCase):
    def ids(self, path):
        options, resolve = whispercpp(path)
        return model_ids.model_id(options, resolve=resolve)

    def test_the_current_q8_0_file(self):
        self.assertEqual(self.ids('/m/ggml-whisper-turbo-zhtw-r3.2-q8_0.bin'),
                         ModelId(R32 + '-q8_0', R32))

    def test_the_legacy_file_of_the_same_model_is_the_same_model(self):
        # #42: breeze-turbo-r32 -> whisper-turbo-zhtw-r3.2, or one model gets two override sets
        self.assertEqual(self.ids('/m/ggml-breeze-turbo-r32-q8_0.bin'),
                         ModelId(R32 + '-q8_0', R32))
        self.assertEqual(self.ids('C:\\Users\\u\\models\\ggml-breeze-turbo-r32-f16.bin'),
                         ModelId(R32 + '-f16', R32))

    def test_the_bundled_variant_neutral_names_are_the_full_msi_variant(self):
        # #78: the legacy-named file is an rc.5 install's (r3.2); the neutral name is what the
        # full MSI stages now, the newest round's
        for name, family in ((models.BUNDLED_FILE, 'whisper-turbo-zhtw-r7.1'),
                             (models.LEGACY_BUNDLED_FILES[0], R32)):
            with self.subTest(name=name):
                self.assertEqual(self.ids('/install/models/' + name),
                                 ModelId(family + '-' + models.FULL_VARIANT, family))

    def test_the_r4_r6_and_r7_1_rounds_are_their_own_families_and_have_no_alias(self):
        from whisperwriter import model_ids
        for rnd in ('r4', 'r6', 'r7.1'):
            with self.subTest(round=rnd):
                self.assertEqual(self.ids(f'/m/ggml-whisper-turbo-zhtw-{rnd}-q8_0.bin'),
                                 ModelId(f'whisper-turbo-zhtw-{rnd}-q8_0', f'whisper-turbo-zhtw-{rnd}'))
                self.assertNotIn(f'whisper-turbo-zhtw-{rnd}', model_ids.ALIASES)
                self.assertNotIn(f'whisper-turbo-zhtw-{rnd}-q8_0', model_ids.ALIASES)

    def test_known_quantisation_suffixes_are_taken_off(self):
        for suffix in ('q5_0', 'q5_1', 'q4_0', 'f16', 'f32', 'q4_k', 'q6_k', 'q4_k_m'):
            with self.subTest(suffix=suffix):
                self.assertEqual(self.ids(f'/m/ggml-large-v3-{suffix}.bin'),
                                 ModelId(f'large-v3-{suffix}', 'large-v3'))

    def test_a_file_without_a_suffix_is_its_own_family(self):
        self.assertEqual(self.ids('/m/ggml-large-v3.bin'), ModelId('large-v3', 'large-v3'))

    def test_an_unknown_suffix_is_kept_as_part_of_the_name(self):
        self.assertEqual(self.ids('/m/ggml-large-v3-iq2_xs.bin'),
                         ModelId('large-v3-iq2_xs', 'large-v3-iq2_xs'))

    def test_no_model_has_no_id(self):
        self.assertIsNone(self.ids(None))
        self.assertIsNone(self.ids(''))

    def test_the_resolver_is_asked_with_the_configured_path(self):
        seen = []
        options = {'local': {'backend': 'whispercpp'}, 'whispercpp': {'model_path': 'x.bin'}}
        model_ids.model_id(options, resolve=lambda c: seen.append(c) or models.NO_MODEL)
        self.assertEqual(seen, ['x.bin'])


class FromCTranslate2(unittest.TestCase):
    def test_a_model_directory_is_its_basename(self):
        options = {'local': {'backend': 'ctranslate2',
                             'model_path': '/home/u/.local/share/whisper-models/breeze-asr-25-ct2/'}}
        self.assertEqual(model_ids.model_id(options),
                         ModelId('breeze-asr-25-ct2', 'breeze-asr-25-ct2'))

    def test_the_r32_directory_keeps_its_old_name_but_is_the_renamed_model(self):
        # #42 decision 8: the local directory is never renamed
        options = {'local': {'model_path': '/home/u/.local/share/whisper-models/breeze-turbo-r32'}}
        self.assertEqual(model_ids.model_id(options), ModelId(R32, R32))

    def test_a_windows_directory(self):
        options = {'local': {'model_path': 'D:\\models\\breeze-turbo-r3\\'}}
        self.assertEqual(model_ids.model_id(options).family, 'breeze-turbo-r3')

    def test_without_a_path_the_size_is_the_id_with_aliases_resolved(self):
        for size, expected in (('turbo', 'large-v3-turbo'), ('large', 'large-v3'),
                               ('large-v3-turbo', 'large-v3-turbo'), ('base', 'base')):
            with self.subTest(size=size):
                options = {'local': {'model': size, 'model_path': None}}
                self.assertEqual(model_ids.model_id(options), ModelId(expected, expected))

    def test_a_blank_path_counts_as_no_path(self):
        options = {'local': {'model': 'small', 'model_path': '   '}}
        self.assertEqual(model_ids.model_id(options).family, 'small')


class FromTheApi(unittest.TestCase):
    def test_the_model_name_with_a_prefix(self):
        options = {'use_api': True, 'api': {'model': 'whisper-1'},
                   'local': {'model_path': '/m/breeze-turbo-r32'}}
        self.assertEqual(model_ids.model_id(options), ModelId('api:whisper-1', 'api:whisper-1'))

    def test_no_model_name_has_no_id(self):
        self.assertIsNone(model_ids.model_id({'use_api': True, 'api': {'model': None}}))


class NotAMapping(unittest.TestCase):
    def test_model_options_or_a_section_that_is_not_a_mapping_has_no_id(self):
        for options in (None, 5, 'x', {'local': 3}, {'use_api': True, 'api': 7},
                        {'local': {'backend': 'whispercpp'}, 'whispercpp': 4}):
            with self.subTest(options=options):
                self.assertIsNone(model_ids.model_id(options, resolve=lambda c: models.NO_MODEL))


class Canonical(unittest.TestCase):
    def test_legacy_names_map_to_the_current_ones(self):
        self.assertEqual(model_ids.canonical('breeze-turbo-r32'), R32)
        self.assertEqual(model_ids.canonical('breeze-turbo-r32-q8_0'), R32 + '-q8_0')

    def test_other_names_are_themselves(self):
        for name in (R32, 'breeze-turbo-r3', 'api:whisper-1', 'large-v3-turbo'):
            self.assertEqual(model_ids.canonical(name), name)

    def test_the_alias_table_is_derived_from_the_models_module(self):
        # control: every legacy file name of models.LEGACY_FILES has an entry
        for key, legacy in models.LEGACY_FILES.items():
            for name in legacy:
                variant, _ = model_ids.split_ggml(name)
                self.assertNotEqual(model_ids.canonical(variant), variant, name)

    def test_lookup_order_is_variant_then_family(self):
        self.assertEqual(ModelId(R32 + '-q8_0', R32).lookup_order(), [R32 + '-q8_0', R32])
        self.assertEqual(ModelId('base', 'base').lookup_order(), ['base'])


if __name__ == '__main__':
    unittest.main()
