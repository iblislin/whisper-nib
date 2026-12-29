# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Configuration export and import (0.2.1 #14; docs/rc7-plan.md "Later (0.2.1)",
docs/model-settings-design.md section 7).

- Export writes `schema_version`, every `portable` setting at its GLOBAL value and the
  `model_overrides`; never a `machine` setting (folders, model paths, devices, the API address),
  never a `secret` and never `model_reviews` (this computer's history: answer 11).
- Import parses the file, refuses one newer than the program, runs the same upgrade chain as a
  loaded file (its questions take their recommended answers), keeps only portable settings (a
  secret is dropped before anything reads it) and turns the rest into the shared review's rows
  (config_review.import_rows). Only the rows the user leaves ticked are applied: global rows to
  the global values (ConfigManager.set_global_values), override rows to their model. Saving is
  the caller's.
"""
import yaml

from whispernib import config_models
from whispernib import config_review
from whispernib import config_upgrade


class ImportError_(Exception):
    """The file cannot be imported; the message says why (English, shown translated)."""


def export_data(manager):
    """The exported dict, `schema_version` first."""
    data = manager.file_data()
    out = {config_upgrade.VERSION_KEY: config_models.SCHEMA_VERSION}
    for keys in config_review.portable_paths():
        value = config_models.lookup(data, keys, config_review.MISSING)
        if value is not config_review.MISSING:
            config_review._set_into(out, keys, value)
    overrides = manager.model_overrides
    if overrides:
        out['model_overrides'] = overrides
    return out


def export_text(manager):
    data = export_data(manager)
    version = data.pop(config_upgrade.VERSION_KEY)
    return (f'{config_upgrade.VERSION_KEY}: {version}\n'
            + yaml.safe_dump(data, allow_unicode=True, default_flow_style=False, sort_keys=False))


def export_to(manager, path):
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write(export_text(manager))


MAX_BYTES = 1_000_000       # an export has a few KB
MOST_MERGED = 10_000        # keys that `<<` brings in, all together


class _Loader(yaml.SafeLoader):
    """`<<` that names an object before it twice doubles the work at each level: a few lines would stand for hours."""
    merged = 0

    def flatten_mapping(self, node):
        super().flatten_mapping(node)
        self.merged += len(node.value)
        if self.merged > MOST_MERGED:
            raise yaml.YAMLError('too many keys')


def read_import(path, answers=None):
    """The file at `path` made ready for the review (config_review.Prepared)."""
    try:
        with open(path, 'rb') as handle:
            text = handle.read(MAX_BYTES + 1)
        if len(text) > MAX_BYTES:
            raise ImportError_('The file is not a WhisperNib configuration.')
        data = yaml.load(text.decode('utf-8-sig'), _Loader)
    # (ValueError: a date that is none, a number that is none, and bytes that are no text)
    except (OSError, ValueError, RecursionError, yaml.YAMLError) as e:
        raise ImportError_(f'The file could not be read as a configuration: {e}') from e
    if not isinstance(data, dict):
        raise ImportError_('The file is not a WhisperNib configuration.')
    prepared = config_review.prepare_import(data, answers)
    if prepared.newer:
        raise ImportError_('The file was written by a newer WhisperNib; update this one '
                           'before importing it.')
    return prepared


def import_review_rows(manager, prepared):
    """The review rows of `prepared` against this computer's global values and overrides."""
    local_overrides = {name: dict(flat) for name, flat in manager._overrides.items()}
    return config_review.import_rows(manager.file_data(), prepared.values,
                                     config_models.Config().model_dump(),
                                     local_overrides, prepared.overrides,
                                     config_review.shipped_configs())


def apply_import(manager, rows):
    """Apply the ticked rows: a global row to the global value, an override row to its model."""
    ticked = [row for row in rows if row.checked]
    manager.set_global_values([(row.keys, row.proposed) for row in ticked if row.model is None])
    for row in ticked:
        if row.model is not None:
            manager.set_model_override(row.model, row.keys, row.proposed)
