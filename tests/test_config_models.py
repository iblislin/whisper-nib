# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The pydantic config models (src/config_models.py) against the rc.3 YAML schema, plus loading,
validation, applicability, conflicts and persistence. One test class per entry of
docs/config-pydantic-test-list.md; expected values come from the rc.3 YAML or are written by
hand, never from the models themselves.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_config_models
"""
import os
import sys
import unittest

import yaml

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

# The rc.3 schema: the reference the models must reproduce (cycle K).
RC3_SCHEMA = os.path.join(REPO, 'src', 'config_schema.yaml')


def entries(schema):
    """{dotted path: entry} for every setting of a schema in the rc.3 YAML's shape."""
    out = {}

    def walk(node, trail):
        for key, value in node.items():
            if isinstance(value, dict) and 'value' in value:
                out['.'.join(trail + (key,))] = value
            elif isinstance(value, dict):
                walk(value, trail + (key,))
    walk(schema, ())
    return out


def rc3_entries():
    """{dotted path: YAML entry} for every setting of the rc.3 schema."""
    with open(RC3_SCHEMA, encoding='utf-8') as f:
        return entries(yaml.safe_load(f))


def flatten(tree, trail=()):
    out = {}
    for key, value in tree.items():
        if isinstance(value, dict):
            out.update(flatten(value, trail + (key,)))
        else:
            out['.'.join(trail + (key,))] = value
    return out


class K1KeysAndDefaults(unittest.TestCase):
    def test_every_yaml_key_exists_in_the_models_with_the_same_default(self):
        from config_models import Config
        expected = {path: (e['value'], type(e['value'])) for path, e in rc3_entries().items()}
        # Control: the reference really was read (hand count: 24 + 7 + 11 + 5 + 1 + 2).
        self.assertEqual(len(expected), 50)
        got = {path: (v, type(v)) for path, v in flatten(Config().model_dump()).items()}
        self.assertEqual(got, expected)


def generated_entries():
    """{dotted path: entry} of the schema the models generate, in the YAML's shape."""
    from config_models import ui_schema
    return entries(ui_schema())


# Every entry key of the YAML except value (K1), description (K4) and enabled_when (K3).
K2_KEYS = ('type', 'min', 'max', 'step', 'decimals', 'suffix', 'options', 'options_from',
           'suggestions', 'rows', 'list', 'hotkey', 'path', 'secret', 'format', 'display_after')


class K2TypesAndMetadata(unittest.TestCase):
    def test_every_key_has_the_same_type_range_options_and_ui_metadata(self):
        reference = rc3_entries()
        known = {k for e in reference.values() for k in e} - {'value', 'description', 'enabled_when'}
        self.assertEqual(known, set(K2_KEYS))   # control: no YAML metadata key goes unchecked
        expected = {p: {k: e[k] for k in K2_KEYS if k in e} for p, e in reference.items()}
        got = {p: {k: e[k] for k in K2_KEYS if k in e} for p, e in generated_entries().items()}
        self.assertEqual(got, expected)


class K3EnabledWhenBecomesAppliesWhen(unittest.TestCase):
    def test_every_enabled_when_is_an_applies_when_condition(self):
        reference = {p: e['enabled_when'] for p, e in rc3_entries().items() if 'enabled_when' in e}
        # Control (hand count): cjk_latin_spacing, opencc_keep, opencc_config.
        self.assertEqual(len(reference), 3)
        generated = generated_entries()
        for path, condition in reference.items():
            self.assertIn(condition, generated[path].get('applies_when', []), path)


class K4Descriptions(unittest.TestCase):
    def test_every_description_is_carried_over_verbatim(self):
        expected = {p: e['description'] for p, e in rc3_entries().items()}
        self.assertTrue(all(expected.values()))   # control: every rc.3 entry has one
        got = {p: e.get('description') for p, e in generated_entries().items()}
        self.assertEqual(got, expected)


if __name__ == '__main__':
    unittest.main()
