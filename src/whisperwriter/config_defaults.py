# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Settings that still hold an OLD DEFAULT follow the new default (0.2.1 #68).

The settings window saves every field it shows, including the ones the user never touched, so a
config.yaml written by an older release pins that release's defaults for good: changing a default
later (`recording_options.max_duration`, 120 s -> 300 s) would never reach anybody who had saved
their settings once.

HISTORICAL_DEFAULTS lists, per setting, every value that setting used to default to. When a file
is loaded, a stored value that equals one of them and differs from the current default is
replaced by the current default, in memory only: the file is rewritten by the next save, which
keeps the old one as a `config.yaml.v<N>...bak` like a schema upgrade does. Every other value is
left alone. The per-model layer (`model_overrides`, #13) follows the same rule. A profile is never
changed: it is hand-written, so its values are deliberate.

Trade-off, stated in CHANGELOG.md: somebody who chose the old default on purpose is moved too.

Adding to the table is how a release that changes a default says so: tests/test_default_history.py
compares today's defaults with the committed snapshots in tests/fixtures/defaults-*.json and
fails for a default that changed without its old value listed here. Nothing here reads or writes
a file: utils.ConfigManager does that.
"""
import copy
import typing

from whisperwriter import config_models
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate

# dotted setting path -> every earlier default of that setting (never the current one), oldest
# first. Append only: a value stays listed after the release that dropped it, because a file
# written by that release can still be on somebody's disk.
HISTORICAL_DEFAULTS = {
    # 0.2.1 #60 first shipped a 120 s limit in development builds; the release default is 300 s
    # (c4c7dca). Files saved by those builds hold 120000.
    'recording_options.max_duration': (120000,),
    # #86: empty (null) now means OpenAI's address, which the window shows as a placeholder; the
    # address every file saved before was written with is the same thing, so it becomes null.
    'model_options.api.base_url': ('https://api.openai.com/v1',),
    # #93 (2026-12-14): rc.10 introduced the typing speed with 50 ms as its default, and the settings
    # window's Apply saved that value into config files. The maintainer then tried 30 ms and chose 20 ms
    # the same day. A file that holds 50 or 30 reads as 20; any other value, 40 or 0 for instance, stays.
    'misc.transcript_typing_ms': (50, 30),
}

# Defaults that an upgrade step changed (setting -> the version it leads to), so they must NOT be in
# the table above: the old default is a choice a user can make, and the table would undo it at every
# load. The guard of tests/test_default_migration.py accepts a changed default from either place.
CHANGED_BY_A_STEP = {
    'misc.whisper_stream_preview': 6,       # #235: off until then, on once, then the user's word
    'model_options.whispercpp.threads': 7,  # #272: 4 until then, automatic once, then the same
    'model_options.local.backend': 9,       # #272: faster-whisper until then, and gone since
    # #272: null until then; it stays null for who had chosen whisper.cpp, where it means no VAD
    'model_options.whispercpp.vad_model_path': 9,
}

# Defaults that changed for NEW configurations only (setting -> why): a stored value is kept on
# purpose, so they are in neither table above and no upgrade step touches them. A file that does
# not hold the setting gets the new default.
STORED_VALUE_KEPT = {
    'misc.print_to_terminal': (
        '#310: on until 0.4.0. Off keeps dictated text out of the log of a new installation; an '
        "existing file's value is the user's setting and is respected."),
}


class Migration(typing.NamedTuple):
    """One value moved from an old default to the current one."""
    path: str          # dotted setting path
    old: typing.Any
    new: typing.Any
    model: str = ''    # the model whose override held it; '' for the file's own (global) value


MIGRATED_TEXT = QT_TRANSLATE_NOOP(
    'config_defaults', '{setting} was updated from the old default {old} to {new}')
MIGRATED_OVERRIDE_TEXT = QT_TRANSLATE_NOOP(
    'config_defaults',
    '{setting} (set for the model {model}) was updated from the old default {old} to {new}')


def setting_title(path):
    """The setting's title in the interface language (the settings window's own catalogue
    context, `config:<path>`); the dotted path for a key the models do not know."""
    model, name = config_models.section_of(tuple(path.split('.')))
    title = model.model_fields[name].title if model is not None else None
    return translate(f'config:{path}', title) if title else path


def _shown(value):
    return repr(value) if isinstance(value, str) else str(value)


def migration_text(migration):
    """「<設定> 已從舊預設 X 更新為 Y」 in the interface language (the log line and the
    Diagnostics page both show it)."""
    text = MIGRATED_OVERRIDE_TEXT if migration.model else MIGRATED_TEXT
    return translate('config_defaults', text).format(
        setting=setting_title(migration.path), model=migration.model,
        old=_shown(migration.old), new=_shown(migration.new))


def same_value(a, b):
    """Whether two stored values are the same value. A bool is never a number (True is not 1),
    an int and a float compare as numbers (a file may say `0` for a default of 0.0), and lists
    and mappings compare element by element."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(same_value(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same_value(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


def is_outdated(path, stored, current):
    """Whether `stored` is an old default of the setting at `path` that is no longer the
    default (`current`)."""
    if same_value(stored, current):
        return False
    return any(same_value(stored, old) for old in HISTORICAL_DEFAULTS.get(path, ()))


def _lookup(config, keys):
    node = config
    for key in keys:
        if not isinstance(node, dict) or key not in node:
            return False, None
        node = node[key]
    return True, node


def migrate_config(config, defaults):
    """Replace, in place, every value of the stored nested dict `config` that is an old default
    by the current one (`defaults`, a nested dict like Config().model_dump()); the Migrations."""
    done = []
    for path in HISTORICAL_DEFAULTS:
        keys = tuple(path.split('.'))
        found, stored = _lookup(config, keys)
        if not found:
            continue
        found, current = _lookup(defaults, keys)
        if not found or not is_outdated(path, stored, current):
            continue
        node = config
        for key in keys[:-1]:
            node = node[key]
        node[keys[-1]] = copy.deepcopy(current)
        done.append(Migration(path, stored, current))
    return done


def migrate_overrides(overrides, defaults):
    """The same for the per-model layer, in place: `overrides` is {model id: {key tuple: value}}
    (utils._clean_overrides). An override that is an old default becomes the current default;
    it stays an override, so the model keeps what it says."""
    done = []
    for model, values in overrides.items():
        for keys, stored in values.items():
            path = '.'.join(keys)
            found, current = _lookup(defaults, keys)
            if found and is_outdated(path, stored, current):
                values[keys] = copy.deepcopy(current)
                done.append(Migration(path, stored, current, model))
    return done
