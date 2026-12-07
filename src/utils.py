# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The program's single door to its configuration.

`ConfigManager` is a process-wide singleton that keeps the effective settings as plain nested
dicts. It starts from the defaults the pydantic models in `config_models` define, merges the
user's YAML file over them (upgrading an old file through `config_upgrade` on the way), lays an
optional profile on top, validates the result and reports what is wrong without refusing to
start. Later it writes the configuration back, with the profile taken out again.

Behaviour is specified in docs/rewrite-specs/utils.md and pinned by
tests/rewrite_specs/test_utils_spec.py. Other modules are used through their module objects
(`app_paths.user_config_path()`, `config_models.SCHEMA_VERSION`, ...) so that a patch on them
takes effect at call time. There is no GUI in here and no locking.
"""
import copy
import os
import shutil
import typing

import yaml

import app_paths
import config_models
import config_upgrade
from i18n import QT_TRANSLATE_NOOP, translate

PROFILE_ENV = 'WHISPERWRITER_PROFILE'
PROFILES_DIR = 'profiles'

# Both texts are keys of the Qt catalogue (context 'config_upgrade'): keep them byte-identical,
# and keep them as literals inside the marker call, which is what lupdate scans for.
NEWER_FILE_TEXT = QT_TRANSLATE_NOOP(
    'config_upgrade',
    'The configuration file was written by a newer WhisperWriter (schema version {file}; this '
    'program understands up to {program}). It is read-only here: what is understood is used, '
    'changes are not saved and the file is never overwritten.')
PENDING_QUESTIONS_TEXT = QT_TRANSLATE_NOOP(
    'config_upgrade',
    'Updating the configuration file needs a few choices of yours. The recommended answers are '
    'in use for now; open Settings to review them.')

# Marks "this key did not exist before the profile added it". It is compared by identity and
# must never be copied.
_ABSENT = object()


class ConfigReadOnlyError(RuntimeError):
    """The configuration file is newer than this program and must not be written."""


class UpgradeState(typing.NamedTuple):
    file_version: typing.Optional[int]    # None: there was no (readable) file
    program_version: int
    read_only: bool
    pending: list                         # config_upgrade.Question not answered yet


def _read_yaml(path):
    """Parse a YAML file as UTF-8 (a leading byte-order mark is fine) with safe_load.

    The text is decoded first, on purpose: a file that is not UTF-8 then fails with
    UnicodeDecodeError rather than with a YAML error."""
    with open(path, encoding='utf-8-sig') as handle:
        text = handle.read()
    return yaml.safe_load(text)


def _merge_into(dest, source):
    """Deep-merge `source` into `dest` in place: dicts meeting dicts recurse, anything else
    (lists, nulls, new keys) is assigned."""
    for key, value in source.items():
        if isinstance(value, dict) and key in dest:
            _merge_into(dest[key], value)
        else:
            dest[key] = value


def _set_at(config, keys, value):
    """config[k1][k2]... = value, where every level on the way already exists."""
    node = config
    for key in keys[:-1]:
        node = node[key]
    node[keys[-1]] = value


def _newer_file_message(file_version):
    return translate('config_upgrade', NEWER_FILE_TEXT).format(
        file=file_version, program=config_models.SCHEMA_VERSION)


def _version_on_disk(path):
    """The schema version the file at `path` declares: None when there is no file; 1 for
    anything that cannot be read as a versioned mapping (it is then treated as the oldest)."""
    if not os.path.isfile(path):
        return None
    try:
        return config_upgrade.stored_version(_read_yaml(path))
    except Exception:
        return 1


def _joined(findings):
    return '; '.join(f'{path}: {message}' for path, message in findings)


class ConfigManager:
    _instance = None

    def __init__(self):
        self.config = None
        self.schema = None
        self.problems = []
        self.warnings = []
        self.file_version = None
        self.read_only = False
        self.pending_questions = []
        self.upgrade_answers = {}
        # key path (tuple) -> what the active profile replaced there (or _ABSENT)
        self._profile_undo = {}
        # the name of the profile laid over the configuration ('' for none), for the decode log
        self.active_profile = ''

    # -- the singleton ---------------------------------------------------------------------
    @classmethod
    def _require(cls):
        if cls._instance is None:
            raise RuntimeError('ConfigManager is not initialised; call ConfigManager.initialize()')
        return cls._instance

    @classmethod
    def initialize(cls, schema_path=None):
        """Build the singleton once. `schema_path` is only kept for old callers."""
        if cls._instance is not None:
            return
        instance = cls()
        cls._instance = instance
        instance.schema = cls.load_config_schema(schema_path)
        instance.config = instance.load_default_config()
        instance.load_user_config()
        folders = config_models.lookup
        app_paths.configure(
            recordings_dir=folders(instance.config, ('misc', 'recordings_dir')),
            log_dir=folders(instance.config, ('misc', 'log_dir')))

    @staticmethod
    def load_config_schema(schema_path=None):
        return config_models.ui_schema()

    def load_default_config(self):
        return config_models.Config().model_dump()

    @classmethod
    def get_schema(cls):
        return cls._require().schema

    # -- reading ---------------------------------------------------------------------------
    @classmethod
    def get_config_section(cls, *keys):
        return config_models.lookup(cls._require().config, keys, {})

    @classmethod
    def get_config_value(cls, *keys):
        return config_models.lookup(cls._require().config, keys, None)

    @classmethod
    def get_problems(cls):
        return list(cls._require().problems)

    @classmethod
    def get_warnings(cls):
        return list(cls._require().warnings)

    # -- writing ---------------------------------------------------------------------------
    @classmethod
    def set_config_value(cls, value, *keys):
        cls.set_config_values([(keys, value)])

    @classmethod
    def set_config_values(cls, items):
        """Store every `(keys, value)` or none: the batch is judged once all of it is in."""
        instance = cls._require()
        rollback = copy.deepcopy(instance.config)
        touched = set()
        for keys, value in items:
            node = instance.config
            for key in keys[:-1]:
                if not isinstance(node.get(key), dict):
                    node[key] = {}
                node = node[key]
            node[keys[-1]] = value
            touched.add('.'.join(keys))
        refused = [found for found in config_models.problems(instance.config)
                   if found[0] in touched]
        if refused:
            instance.config = rollback
            raise ValueError(_joined(refused))

    # -- loading ---------------------------------------------------------------------------
    def load_user_config(self, config_path=None):
        """Merge the user's file and the active profile over the current configuration, then
        validate. Everything reported goes to stdout, whatever misc.print_to_terminal says."""
        if config_path is None:
            config_path = app_paths.user_config_path()
        self.file_version = None
        self.read_only = False
        self.pending_questions = []
        self._profile_undo = {}
        self.active_profile = ''

        if config_path and os.path.isfile(config_path):
            try:
                parsed = _read_yaml(config_path)
            except yaml.YAMLError:
                print(f'The configuration file {config_path} has an error; '
                      'using the default configuration.')
            else:
                if not isinstance(parsed, dict):
                    parsed = {}
                outcome = config_upgrade.upgrade(parsed, self.upgrade_answers)
                self.file_version = outcome.from_version
                self.read_only = outcome.newer
                self.pending_questions = config_upgrade.unanswered(outcome, self.upgrade_answers)
                _merge_into(self.config, parsed)

        for notice in self.notices():
            print(f'Configuration note: {notice}')

        self.apply_profile(os.environ.get(PROFILE_ENV, '').strip())
        self._validate()

    def apply_profile(self, name):
        """Lay profiles/<name>.yaml over the configuration, remembering what it replaced."""
        if not name:
            return
        path = os.path.join(PROFILES_DIR, name + '.yaml')
        if not os.path.isfile(path):
            print(f"Profile '{name}' requested but {path} does not exist; using the base config.")
            return
        overlay = _read_yaml(path)
        if overlay is None:
            overlay = {}
        config_upgrade.upgrade(overlay, self.upgrade_answers)
        replaced = self._overlay(self.config, overlay, ())
        self.active_profile = name
        print(f"Profile '{name}' applied: {', '.join(replaced)}")

    def _overlay(self, dest, overlay, trail):
        """Put `overlay` over `dest`; returns the dotted paths it replaced, in overlay order."""
        replaced = []
        for key, value in overlay.items():
            here = trail + (key,)
            if isinstance(value, dict) and isinstance(dest.get(key), dict):
                replaced += self._overlay(dest[key], value, here)
                continue
            self._profile_undo[here] = (_ABSENT if key not in dest
                                        else copy.deepcopy(dest[key]))
            dest[key] = value
            replaced.append('.'.join(here))
        return replaced

    def _validate(self):
        defaults = config_models.Config().model_dump()
        found = config_models.problems(self.config)
        clashes = {(path, message) for clash in config_models.conflicts(self.config)
                   for path, message in clash.items()}

        self.problems = [item for item in found if item not in clashes]
        for path, message in self.problems:
            keys = tuple(path.split('.'))
            default = config_models.lookup(defaults, keys)
            print(f'Configuration problem at {path}: {message}; using the default {default!r}.')
            _set_at(self.config, keys, default)

        # a list setting is a list of items from here on (a hand-written comma string, or null,
        # is read the way the models read it)
        config_models.normalise_lists(self.config)

        kept =[item for item in found if item in clashes]
        for path, message in kept:
            print(f'Configuration warning at {path} (kept as it is): {message}')

        unused = config_models.warnings(self.config)
        self.warnings = kept + unused
        for path, message in unused:
            print(f'Configuration warning at {path} (not in use now): {message}')

        stored = config_models.lookup(self.config, ('recording_options', 'sample_rate'))
        if stored is not None and stored != config_models.SAMPLE_RATE:
            print(f'Configuration note: recording_options.sample_rate is {stored!r} in the file; '
                  f'recordings are always made at {config_models.SAMPLE_RATE} Hz.')

        for keys in config_models.setting_paths():
            if config_models.field_meta(keys).get('path') != 'directory':
                continue
            value = config_models.lookup(self.config, keys)
            reason = app_paths.folder_problem(value)
            if reason:
                print(f"Configuration warning at {'.'.join(keys)}: {value!r}: {reason}")

    @classmethod
    def reload_config(cls):
        instance = cls._require()
        instance.config = instance.load_default_config()
        instance.load_user_config()

    @classmethod
    def config_file_exists(cls):
        return os.path.isfile(app_paths.user_config_path())

    # -- saving ----------------------------------------------------------------------------
    @classmethod
    def save_config(cls, config_path=None):
        instance = cls._require()
        if config_path is None:
            config_path = app_paths.user_config_path()
        program_version = config_models.SCHEMA_VERSION

        on_disk = _version_on_disk(config_path)
        if instance.read_only or (on_disk is not None and on_disk > program_version):
            raise ConfigReadOnlyError(_newer_file_message(instance.file_version))

        invalid = config_models.problems(instance.config)
        if invalid:
            raise ValueError(_joined(invalid))

        data = instance._without_profile(copy.deepcopy(instance.config))
        data.pop(config_upgrade.VERSION_KEY, None)
        config_models.normalise_lists(data)     # the file always holds lists, never a string

        if on_disk is not None and on_disk < program_version:
            backup = f'{config_path}.v{on_disk}.bak'
            if not os.path.exists(backup):
                shutil.copy2(config_path, backup)

        with open(config_path, 'w', encoding='utf-8') as handle:
            handle.write(f'{config_upgrade.VERSION_KEY}: {program_version}\n')
            yaml.dump(data, handle, default_flow_style=False)

    def _without_profile(self, data):
        """`data` (a copy of the configuration) with every profile replacement undone: the
        base value is put back, and a key only the profile had is removed."""
        for keys, before in self._profile_undo.items():
            parent = data
            for key in keys[:-1]:
                child = parent.get(key)
                if not isinstance(child, dict):
                    if before is _ABSENT:
                        parent = None
                        break
                    child = parent[key] = {}
                parent = child
            if parent is None:
                continue
            if before is _ABSENT:
                parent.pop(keys[-1], None)
            else:
                parent[keys[-1]] = copy.deepcopy(before)
        return data

    # -- the schema versioning -------------------------------------------------------------
    @classmethod
    def get_upgrade_state(cls):
        instance = cls._require()
        return UpgradeState(instance.file_version, config_models.SCHEMA_VERSION,
                            instance.read_only, list(instance.pending_questions))

    def notices(self):
        """What the user should be told about the file, in the interface language now."""
        out = []
        if self.read_only:
            out.append(_newer_file_message(self.file_version))
        if self.pending_questions:
            out.append(translate('config_upgrade', PENDING_QUESTIONS_TEXT))
        return out

    @classmethod
    def get_notices(cls):
        return cls._require().notices()

    @classmethod
    def answer_upgrade(cls, answers):
        """Take the answers to an upgrade's questions, re-read the file with them and save
        it (which writes the new version and keeps a backup of the old file)."""
        instance = cls._require()
        if instance.read_only:
            raise ConfigReadOnlyError('the configuration file is newer than this program; '
                                      'it cannot be upgraded or saved')
        instance.upgrade_answers.update(answers)
        cls.reload_config()
        cls.save_config()

    # -- the terminal log ------------------------------------------------------------------
    @classmethod
    def console_print(cls, message):
        instance = cls._instance
        if instance is not None and instance.config['misc']['print_to_terminal']:
            print(message)
