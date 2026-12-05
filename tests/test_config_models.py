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


def rc3_entries():
    """{dotted path: YAML entry} for every setting of the rc.3 schema."""
    with open(RC3_SCHEMA, encoding='utf-8') as f:
        schema = yaml.safe_load(f)
    out = {}

    def walk(node, trail):
        for key, value in node.items():
            if isinstance(value, dict) and 'value' in value:
                out['.'.join(trail + (key,))] = value
            elif isinstance(value, dict):
                walk(value, trail + (key,))
    walk(schema, ())
    return out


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


if __name__ == '__main__':
    unittest.main()
