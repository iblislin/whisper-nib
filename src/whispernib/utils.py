# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The program's single door to its configuration.

`ConfigManager` is a process-wide singleton that keeps the effective settings as plain nested
dicts. It starts from the defaults the pydantic models in `config_models` define, merges the
user's YAML file over them (upgrading an old file through `config_upgrade` on the way), lays an
optional profile on top, validates the result and reports what is wrong without refusing to
start. Later it writes the configuration back, with the profile taken out again.

Since schema version 5 (0.2.1 #13, docs/model-settings-design.md section 6) a model-scoped setting
resolves as default < global < the override of the model in use (`model_overrides`, keyed by
model_ids) < profile; saving puts each value back in its layer.

Behaviour is specified in docs/rewrite-specs/utils.md and pinned by
tests/rewrite_specs/test_utils_spec.py. Other modules are used through their module objects
(`app_paths.user_config_path()`, `config_models.SCHEMA_VERSION`, ...) so that a patch on them
takes effect at call time. There is no GUI in here and no locking.
"""
import contextlib
import copy
import datetime
import errno
import os
import re
import secrets
import shutil
import stat
import tempfile
import time
import typing

import yaml

from whispernib import app_paths
from whispernib import config_defaults
from whispernib import config_models
from whispernib import config_upgrade
from whispernib import model_ids
from whispernib import restart_state
from whispernib.i18n import QT_TRANSLATE_NOOP, translate

PROFILE_ENV = 'WHISPERWRITER_PROFILE'
PROFILES_DIR = 'profiles'
# The user's own profiles live outside the repository (#43), in app_paths.user_profiles_dir()
# ($WHISPERWRITER_PROFILES_DIR, else the platform's per-user folder), searched BEFORE PROFILES_DIR.
PROFILES_DIR_ENV = app_paths.PROFILES_DIR_ENV


def profile_dirs():
    """The directories a profile name is looked up in, first match wins: the user's profiles
    folder (app_paths.user_profiles_dir(); a missing one finds nothing), then PROFILES_DIR
    (relative to the cwd)."""
    return [app_paths.user_profiles_dir(), PROFILES_DIR]


def profile_path(name):
    """The file of profile `name` (`<dir>/<name>.yaml` in the first directory of profile_dirs()
    that has it), or None."""
    for directory in profile_dirs():
        path = os.path.join(directory, name + '.yaml')
        if os.path.isfile(path):
            return path
    return None

# The file's top-level keys of the per-model layer (#13, schema version 5). They are never
# settings: the loader takes them out of the file's dict and the saver puts them back.
OVERRIDES_KEY = 'model_overrides'
REVIEWS_KEY = 'model_reviews'

# The lists people and tools also change in the file while the program runs (#224): a save takes
# such a change over instead of putting the list it knows back.
OUTSIDE_LISTS = (('model_options', 'common', 'hotwords'), ('post_processing', 'replacements'))

# Where a model-scoped value comes from (ConfigManager.value_source).
SOURCE_DEFAULT, SOURCE_GLOBAL, SOURCE_MODEL, SOURCE_PROFILE = 'default', 'global', 'model', 'profile'

# Both texts are keys of the Qt catalogue (context 'config_upgrade'): keep them byte-identical,
# and keep them as literals inside the marker call, which is what lupdate scans for.
NEWER_FILE_TEXT = QT_TRANSLATE_NOOP(
    'config_upgrade',
    'The configuration file was written by a newer WhisperNib (schema version {file}; this '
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


class ConfigUnreadableError(RuntimeError):
    """The configuration file is there but cannot be read (someone may be editing it): it is not
    overwritten for the sake of one word."""


# What save_config raises when the settings cannot be saved
SAVE_ERRORS = (ConfigReadOnlyError, OSError, ValueError)


class ProfileListError(RuntimeError):
    """The active profile (its name is the argument) sets this list."""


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


def _parent_of(config, keys):
    """The dict that holds the last key of `keys`, or None when a level on the way is missing
    or not a dict (a file may have `common:` empty, or `model_options: 5`)."""
    node = config
    for key in keys[:-1]:
        node = node.get(key) if isinstance(node, dict) else None
    return node if isinstance(node, dict) else None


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


def _bytes_of(path):
    """The content of the file at `path`, or None when it cannot be read."""
    try:
        with open(path, 'rb') as handle:
            return handle.read()
    except OSError:
        return None


def backup_for(config_path, version):
    """(path, there): the backup of schema version `version` that keeps the file at `config_path`
    as it is now, and whether it exists already.

    One that holds the same bytes serves; else the first free name of `<file>.v<N>.bak`,
    `<file>.v<N>.<date>.bak`, `<file>.v<N>.<date>-2.bak`, ... An existing backup is never
    overwritten, and a user who goes back takes the newest one (#235)."""
    stem = f'{config_path}.v{version}'
    current = _bytes_of(config_path)
    if current is not None:
        folder = os.path.dirname(config_path) or '.'
        pattern = re.compile(re.escape(os.path.basename(stem)) +
                             r'(\.\d{4}-\d{2}-\d{2}(-\d+)?)?\.bak')
        with contextlib.suppress(OSError):
            for name in sorted(os.listdir(folder)):
                path = os.path.join(folder, name)
                if pattern.fullmatch(name) and _bytes_of(path) == current:
                    return path, True
    path = f'{stem}.bak'
    if os.path.lexists(path):
        dated = f'{stem}.{datetime.date.today().isoformat()}'
        path, number = f'{dated}.bak', 2
        while os.path.lexists(path):
            path, number = f'{dated}-{number}.bak', number + 1
    return path, False


def _copy_whole(source, target):
    """shutil.copy2 (bytes and timestamps) that leaves all of `target` or nothing of it."""
    handle, partial = tempfile.mkstemp(prefix=os.path.basename(target) + '.', suffix='.tmp',
                                       dir=os.path.dirname(target) or '.')
    os.close(handle)
    try:
        shutil.copy2(source, partial)
        os.replace(partial, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.remove(partial)
        raise


# -- the settings file is always a whole one (#400) ------------------------------------------------
WINDOWS = os.name == 'nt'
# On Windows a rename is refused while another program has the file open (a virus scanner, a backup, an
# editor): waited for, 0.75 s in all, because the window stands still meanwhile.
RENAME_WAITS_S = (0.05, 0.1, 0.2, 0.4)
# No new file may be made or put here, but the file itself may take the text: a folder without the
# right to write, another's file in a folder like /tmp, a file mounted by itself (a container).
IN_PLACE_ERRORS = (errno.EACCES, errno.EPERM, errno.EROFS, errno.EBUSY)
LEFT_OVER_AGE_S = 3600


def write_settings_file(path, data):
    """Write the settings `data` (without the version line) to `path`. The one way in which this program
    writes that file. The old file stays as it was until the new one is whole and on the disk, so a full
    disk or a kill costs the change and never the settings. A link stays a link; rights and owner stay.
    Raises OSError when it cannot be saved."""
    text = (f'{config_upgrade.VERSION_KEY}: {config_models.SCHEMA_VERSION}\n'
            + yaml.dump(data, default_flow_style=False))
    path = os.path.realpath(path)
    try:
        old = os.stat(path)
    except FileNotFoundError:
        old = None
    if old is not None and not os.access(path, os.W_OK):    # a rename would not ask
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), path)
    if (old is None or stat.S_ISREG(old.st_mode)) and _replaced_whole(path, text, old):
        return
    if old is not None:
        print('Configuration note: no new file can be put in the folder of the settings file, so it is '
              'written in place. That is not safe when the disk is full.')
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())


def _replaced_whole(path, text, old):
    """Put a new file with `text` in the place of `path` (`old`: its stat, None when there is none). False
    when the folder does not take one (IN_PLACE_ERRORS); nothing is left then, nor after an error."""
    beside = f'{path}.{secrets.token_hex(4)}.tmp'       # sweep_settings_temp knows this name
    try:
        fd = os.open(beside, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_BINARY', 0),
                     0o666 if old is None else 0o600)
    except OSError as error:
        if error.errno in IN_PLACE_ERRORS:
            return False
        raise
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            handle.write(text)
            handle.flush()
            if old is not None:
                _take_after(handle.fileno(), path, old)
            os.fsync(handle.fileno())
        _rename(beside, path)
    except BaseException as error:
        with contextlib.suppress(OSError):
            os.remove(beside)
        if not WINDOWS and isinstance(error, OSError) and error.errno in IN_PLACE_ERRORS:
            return False
        raise
    return True


def _take_after(fd, path, old):
    """Give the new file, open as `fd`, the owner, the rights and the further attributes (an access list)
    of `path` (`old`: its stat). Never by the new file's name: whoever may write in the folder could put a
    link in its place meanwhile. Windows has no such calls; there the file takes the folder's rights."""
    if hasattr(os, 'fchown'):
        mine = os.fstat(fd)
        if (mine.st_uid, mine.st_gid) != (old.st_uid, old.st_gid):
            os.fchown(fd, old.st_uid, old.st_gid)
    if not WINDOWS:
        os.fchmod(fd, stat.S_IMODE(old.st_mode))
    if hasattr(os, 'listxattr'):
        with contextlib.suppress(OSError):
            for name in os.listxattr(path):
                with contextlib.suppress(OSError):
                    os.setxattr(fd, name, os.getxattr(path, name))


def _rename(new, path):
    for wait in RENAME_WAITS_S:
        try:
            os.replace(new, path)
            return
        except PermissionError:
            if not WINDOWS:
                raise
            time.sleep(wait)
    os.replace(new, path)


def sweep_settings_temp(config_path=None):
    """Remove what a kill in the middle of a save left beside the settings file, and beside the file that
    it is a link to: our own names only, older than an hour (another program may be saving now)."""
    path = config_path or app_paths.user_config_path()
    for beside in {os.path.abspath(path), os.path.realpath(path)}:
        folder, name = os.path.split(beside)
        ours = re.compile(re.escape(name) + r'(\.v\d+(\.\d{4}-\d{2}-\d{2}(-\d+)?)?\.bak)?'
                                            r'\.[a-z0-9_]{8}\.tmp')
        for found in os.listdir(folder):
            left = os.path.join(folder, found)
            if (ours.fullmatch(found) and os.path.isfile(left)
                    and time.time() - os.stat(left).st_mtime > LEFT_OVER_AGE_S):
                os.remove(left)


def _joined(findings):
    return '; '.join(f'{path}: {message}' for path, message in findings)


def _stored_form(keys, value):
    """A value of a model-scoped setting as the program holds it (a list setting: its items)."""
    if config_models.field_meta(keys).get('list'):
        return config_models.list_items(value)
    return copy.deepcopy(value)


def _nest(flat):
    """{keys: value} -> the nested dict a file holds."""
    out = {}
    for keys, value in flat.items():
        node = out
        for key in keys[:-1]:
            node = node.setdefault(key, {})
        node[keys[-1]] = copy.deepcopy(value)
    return out


def _clean_overrides(raw):
    """The `model_overrides` of a file, made safe: {canonical id: {keys: value}}.

    A key that is not a model-scoped setting is dropped, and so is a value its setting refuses,
    each with a printed note; an id from before #42 is merged into its current name (the current
    name's own values win)."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        print(f'Configuration note: {OVERRIDES_KEY} is not a mapping; ignored.')
        return {}
    out = {}
    # legacy names first, so the current name's values are laid over them
    for name in sorted(raw, key=lambda n: model_ids.canonical(str(n)) == str(n)):
        section = raw[name]
        model = model_ids.canonical(str(name))
        if not isinstance(section, dict):
            print(f'Configuration note: {OVERRIDES_KEY}.{name} is not a mapping; ignored.')
            continue
        for keys in _leaf_paths(section):
            value = config_models.lookup(section, keys)
            dotted = '.'.join(keys)
            if not config_models.is_model_scoped(keys):
                print(f'Configuration note: {OVERRIDES_KEY}.{name}.{dotted} is not a setting a '
                      'model can override; ignored.')
                continue
            error = config_models.field_error(keys, value)
            if error:
                print(f'Configuration problem at {OVERRIDES_KEY}.{name}.{dotted}: {error}; '
                      'ignored.')
                continue
            out.setdefault(model, {})[keys] = _stored_form(keys, value)
    return out


def _leaf_paths(section, trail=()):
    for key, value in section.items():
        here = trail + (key,)
        if isinstance(value, dict):
            yield from _leaf_paths(value, here)
        else:
            yield here


def _clean_reviews(raw):
    """`model_reviews` as {canonical id: {'accepted': {dotted: value}, 'declined': {...}}}."""
    if not isinstance(raw, dict):
        return {}
    out = {}
    for name, entry in raw.items():
        if not isinstance(entry, dict):
            continue
        model = model_ids.canonical(str(name))
        target = out.setdefault(model, {'accepted': {}, 'declined': {}})
        for kind in ('accepted', 'declined'):
            if isinstance(entry.get(kind), dict):
                target[kind].update(copy.deepcopy(entry[kind]))
    return out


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
        # #13: the per-model layer. model_overrides: {canonical id: {keys: value}};
        # _globals: {keys: value} of every model-scoped setting (default merged with the file);
        # model_reviews: {id: {'accepted': {dotted: value}, 'declined': {dotted: value}}}
        self._overrides = {}
        self._globals = {}
        self.model_reviews = {}
        self._model_id = None
        # (path, message) of a model-scoped global value the file gives and the models refuse:
        # reported by _validate like any other problem (the effective value is already fixed)
        self._scoped_problems = []
        # #68: config_defaults.Migration of every value the load moved from an old default to
        # the current one; they reach the file only with the next save (_migrations_unsaved)
        self.default_migrations = []
        self._migrations_unsaved = False
        # #224: (file, _list_layers()) as last read or written; None before the first load
        self._lists_on_disk = None
        # #272: the file, as it was read, ran the engine that went in 0.5.0 (engine_notice.py)
        self._replaced_engine = False
        # #486: what the program was started with (restart_state.RestartState)
        self._restart_state = None

    # Which whisper.cpp model is in use, given the configured path (models.resolve_model when
    # None). A class attribute so that a test can put a resolver that never reads the disk.
    model_resolver = None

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
        cls.restart_state()         # before anything can change a setting

    @classmethod
    def restart_state(cls):
        """What waits for a restart (#486): one for the run of the program."""
        instance = cls._require()
        if instance._restart_state is None:
            instance._restart_state = restart_state.RestartState(instance.config)
        return instance._restart_state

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
    def set_config_values(cls, items, baseline=None):
        """Store every `(keys, value)` or none: the batch is judged once all of it is in.

        `baseline` ({keys: value}) is what a form showed for its model-scoped settings when it
        was loaded: a value equal to it is unchanged and is skipped, even if the model in use
        changed meanwhile (#13). Without one, unchanged means equal to the value in effect."""
        from whispernib.config_review import same
        instance = cls._require()
        rollback = instance._snapshot()
        displayed_model = instance._model_id    # the layer a form's values were shown from
        touched = set()
        scoped = []
        for keys, value in items:
            keys = tuple(keys)
            if config_models.is_model_scoped(keys):
                shown = (baseline[keys] if baseline and keys in baseline
                         else config_models.lookup(instance.config, keys))
                if same(keys, value, shown):
                    continue    # unchanged: never copied into a layer (a whole form is applied)
            node = instance.config
            for key in keys[:-1]:
                if not isinstance(node.get(key), dict):
                    node[key] = {}
                node = node[key]
            node[keys[-1]] = value
            touched.add('.'.join(keys))
            if config_models.is_model_scoped(keys):
                scoped.append((keys, value))
        refused = [found for found in config_models.problems(instance.config)
                   if found[0] in touched]
        if refused:
            instance._restore(rollback)
            raise ValueError(_joined(refused))
        # a changed model-scoped value goes to the layer it was shown from: the override of the
        # model in use BEFORE the batch where there is one, else the global value; then, if the
        # batch switched the model, the new model's values come into effect (review ruling 5)
        new_id = instance._current_id()
        for keys, value in scoped:
            winner = instance._winning_override(keys, displayed_model)
            if winner is not None:
                instance._overrides[winner][keys] = _stored_form(keys, value)
            else:
                instance._globals[keys] = _stored_form(keys, value)
        if new_id != instance._model_id:
            instance._model_id = new_id
            instance._resolve_scoped()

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
        self._overrides = {}
        self.model_reviews = {}
        self._model_id = None
        self._scoped_problems = []
        self.default_migrations = []
        self._migrations_unsaved = False
        self._lists_on_disk = None
        self._replaced_engine = False

        if config_path and os.path.isfile(config_path):
            try:
                parsed = _read_yaml(config_path)
            except yaml.YAMLError:
                print(f'The configuration file {config_path} has an error; '
                      'using the default configuration.')
            else:
                if not isinstance(parsed, dict):
                    parsed = {}
                replaced = config_upgrade.loses_its_engine(parsed)
                outcome = config_upgrade.upgrade(parsed, self.upgrade_answers)
                self._replaced_engine = replaced
                self.file_version = outcome.from_version
                self.read_only = outcome.newer
                self.pending_questions = config_upgrade.unanswered(outcome, self.upgrade_answers)
                self._overrides = _clean_overrides(parsed.pop(OVERRIDES_KEY, None))
                self.model_reviews = _clean_reviews(parsed.pop(REVIEWS_KEY, None))
                if not outcome.newer:
                    # #68: a value still at an old default follows the new default (in memory;
                    # the file changes with the next save)
                    current = self.load_default_config()
                    self.default_migrations = (
                        config_defaults.migrate_config(parsed, current)
                        + config_defaults.migrate_overrides(self._overrides, current))
                    self._migrations_unsaved = bool(self.default_migrations)
                _merge_into(self.config, parsed)

        for notice in self.notices():
            print(f'Configuration note: {notice}')
        for migration in self.default_migrations:
            print(f'Configuration note: {config_defaults.migration_text(migration)} [{migration.path}]')

        self._take_globals()
        self.apply_profile(os.environ.get(PROFILE_ENV, '').strip())
        self._model_id = self._current_id()
        self._resolve_scoped(announce=True)
        self._validate()
        self._note_lists(config_path)

    def apply_profile(self, name):
        """Lay <name>.yaml (from $WHISPERWRITER_PROFILES_DIR, else profiles/) over the
        configuration, remembering what it replaced."""
        if not name:
            return
        path = profile_path(name)
        if path is None:
            tried = ' or '.join(os.path.join(d, name + '.yaml') for d in profile_dirs())
            print(f"Profile '{name}' requested but {tried} does not exist; using the base config.")
            return
        overlay = _read_yaml(path)
        if overlay is None:
            overlay = {}
        config_upgrade.upgrade(config_upgrade.without_engine(overlay), self.upgrade_answers)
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
        # a refused model-scoped global value: its layer already holds the default, and the
        # effective value (that default, or the model's override) needs no repair
        for path, message in getattr(self, '_scoped_problems', []):
            if any(found_path == path for found_path, _ in self.problems):
                continue
            default = config_models.lookup(defaults, tuple(path.split('.')))
            print(f'Configuration problem at {path}: {message}; using the default {default!r}.')
            self.problems.append((path, message))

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
        """Write the configuration; returns the keys of the lists taken from the file because they
        were changed there meanwhile (OUTSIDE_LISTS)."""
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

        adopted = instance._adopt_outside_lists(config_path) if on_disk == program_version else []
        data = instance.file_data()

        # the old file is kept before an upgrade rewrites it, and (#68) before the first save
        # that writes values moved from an old default
        if on_disk is not None and (on_disk < program_version or instance._migrations_unsaved):
            backup, there = backup_for(config_path, on_disk)
            if not there:
                _copy_whole(config_path, backup)

        write_settings_file(config_path, data)
        instance._migrations_unsaved = False
        instance._note_lists(config_path)
        return adopted

    # -- lists that other programs change too (#224) -------------------------------------------
    def _list_layers(self):
        """{(override id or None for the global value, keys): the list}, of every OUTSIDE_LISTS list
        as the file would hold it (never a profile's)."""
        out = {}
        for keys in OUTSIDE_LISTS:
            if config_models.is_model_scoped(keys):
                value = self._globals.get(keys)
                for name, flat in self._overrides.items():
                    if keys in flat:
                        out[name, keys] = list(flat[keys])
            else:
                value = self._profile_undo.get(keys, config_models.lookup(self.config, keys))
            out[None, keys] = config_models.list_items(None if value is _ABSENT else value)
        return out

    def _note_lists(self, config_path):
        """Remember what the file at `config_path` holds now."""
        self._lists_on_disk = (config_path, self._list_layers())

    def _adopt_outside_lists(self, config_path):
        """Take each OUTSIDE_LISTS list the file got from elsewhere since it was last read or written
        and that was not changed here: saving must not put the old list back. A list changed in both
        places keeps the change made here. Returns the keys of the lists taken."""
        if self._lists_on_disk is None or self._lists_on_disk[0] != config_path:
            return []
        try:
            parsed = _read_yaml(config_path)
        except (OSError, UnicodeDecodeError, yaml.YAMLError):
            return []
        if not isinstance(parsed, dict):
            return []
        there = {(None, keys): config_models.list_items(config_models.lookup(parsed, keys))
                 for keys in OUTSIDE_LISTS}
        sections = parsed.get(OVERRIDES_KEY)
        for name, section in (sections.items() if isinstance(sections, dict) else ()):
            for keys in OUTSIDE_LISTS:
                value = config_models.lookup(section, keys, _ABSENT)
                if config_models.is_model_scoped(keys) and value is not _ABSENT:
                    there[model_ids.canonical(str(name)), keys] = config_models.list_items(value)
        before, here = self._lists_on_disk[1], self._list_layers()
        adopted = []
        for layer in {*before, *there}:
            name, keys = layer
            if there.get(layer) == before.get(layer) or here.get(layer) != before.get(layer):
                continue
            value = there.get(layer)
            if value is not None and config_models.field_error(keys, value):
                continue
            if name is None:
                self._set_file_list(keys, value)
            elif value is None:
                self._overrides[name].pop(keys)
            else:
                self._overrides.setdefault(name, {})[keys] = value
            if value is None:       # what is on disk now is known: only the next change counts
                before.pop(layer)
            else:
                before[layer] = list(value)
            if keys not in adopted:
                adopted.append(keys)
        if adopted:
            self._resolve_scoped()
        return adopted

    @classmethod
    def follow_lists(cls):
        """Take over what someone else changed in the file's OUTSIDE_LISTS lists; nothing is written.
        Returns the keys of the lists taken."""
        instance = cls._require()
        path = app_paths.user_config_path()
        if _version_on_disk(path) != config_models.SCHEMA_VERSION:
            return []
        return instance._adopt_outside_lists(path)

    @classmethod
    def change_list(cls, keys, change):
        """Change one OUTSIDE_LISTS list in the file and in force, at once and nothing else (#224):
        `change(list)` gives the new one. It gets the list as the FILE has it now, in the layer that
        is in force (the model's own or the global one). Unsaved changes of other settings stay
        unsaved. Returns (the list before, the list now).

        Raises ProfileListError when the active profile sets the list, ConfigReadOnlyError for a
        newer file, ConfigUnreadableError for one that cannot be read, ValueError for a list the
        setting refuses, OSError when the file cannot be written; then nothing has changed."""
        keys = tuple(keys)
        if keys not in OUTSIDE_LISTS:
            raise ValueError(f"{'.'.join(keys)} is not one of OUTSIDE_LISTS")
        instance = cls._require()
        if keys in instance._profile_undo:
            raise ProfileListError(instance.active_profile)
        path = app_paths.user_config_path()
        parsed = {}
        if os.path.isfile(path):
            try:
                parsed = _read_yaml(path) or {}
            except (OSError, UnicodeDecodeError, yaml.YAMLError) as error:
                raise ConfigUnreadableError(type(error).__name__) from None
            if not isinstance(parsed, dict):
                raise ConfigUnreadableError('not a mapping')
        version = config_upgrade.stored_version(parsed) if parsed else None
        if instance.read_only or (version or 0) > config_models.SCHEMA_VERSION:
            raise ConfigReadOnlyError(_newer_file_message(instance.file_version))
        current = version == config_models.SCHEMA_VERSION
        if current:
            instance._adopt_outside_lists(path)
        name = instance._winning_override(keys) if config_models.is_model_scoped(keys) else None
        before = instance._list_layers().get((name, keys), [])
        after = config_models.list_items(change(list(before)))
        if after == before:
            return before, after
        error = config_models.field_error(keys, after)
        if error:
            raise ValueError(f"{'.'.join(keys)}: {error}")

        rollback = instance._snapshot()
        if name is None:
            instance._set_file_list(keys, after)
        else:
            instance._overrides[name][keys] = after
        instance._resolve_scoped()
        try:
            if current:
                instance._write_one_list(path, parsed, name, keys, after)
            else:           # no file yet, or one still to be upgraded: the whole of it is written
                cls.save_config()
        except Exception:
            instance._restore(rollback)
            raise
        if current and instance._lists_on_disk is not None:
            instance._lists_on_disk[1][name, keys] = list(after)
        return before, after

    @staticmethod
    def _write_one_list(path, parsed, name, keys, value):
        """Write `parsed` (the file as read) with one list replaced."""
        node = parsed
        if name is not None:
            sections = parsed.setdefault(OVERRIDES_KEY, {})
            # the file may still have the model under a name from before #42
            own = [key for key in sections if model_ids.canonical(str(key)) == name
                   and config_models.lookup(sections[key], keys, _ABSENT) is not _ABSENT]
            node = sections[name if name in own or not own else own[0]]
        for key in keys[:-1]:
            if not isinstance(node.get(key), dict):
                node[key] = {}
            node = node[key]
        node[keys[-1]] = value
        write_settings_file(path, {key: item for key, item in parsed.items()
                                   if key != config_upgrade.VERSION_KEY})

    def _set_file_list(self, keys, value):
        """The global value of a list; a profile's stays in force."""
        if config_models.is_model_scoped(keys):
            self._globals[keys] = value
        elif keys in self._profile_undo:
            self._profile_undo[keys] = value
        else:
            _set_at(self.config, keys, value)

    def file_data(self):
        """What the file holds (without the version line): the configuration with the profile
        taken out and every model-scoped setting at its global value, plus the overrides and
        the reviews under their keys."""
        data = self._without_profile(copy.deepcopy(self.config))
        data.pop(config_upgrade.VERSION_KEY, None)
        for keys, value in self._globals.items():    # a model's value stays in its layer
            parent = _parent_of(data, keys)
            if parent is not None:
                parent[keys[-1]] = copy.deepcopy(value)
        config_models.normalise_lists(data)     # the file always holds lists, never a string
        overrides = self.model_overrides
        if overrides:
            data[OVERRIDES_KEY] = overrides
        reviews = {name: entry for name, entry in self.model_reviews.items()
                   if entry.get('accepted') or entry.get('declined')}
        if reviews:
            data[REVIEWS_KEY] = copy.deepcopy(reviews)
        return data

    @classmethod
    def set_global_values(cls, items):
        """Store `(keys, value)` pairs as GLOBAL values (an import, design section 7.1): a
        model-scoped setting's global value changes even where the model in use overrides it."""
        instance = cls._require()
        rollback = instance._snapshot()
        try:
            cls._set_global_values(instance, items)
        except ValueError:
            instance._restore(rollback)
            raise

    @classmethod
    def _set_global_values(cls, instance, items):
        plain = []
        for keys, value in items:
            keys = tuple(keys)
            if config_models.is_model_scoped(keys):
                error = config_models.field_error(keys, value)
                if error:
                    raise ValueError(f"{'.'.join(keys)}: {error}")
                instance._globals[keys] = _stored_form(keys, value)
            else:
                plain.append((keys, value))
        if plain:
            cls.set_config_values(plain)
        instance._resolve_scoped()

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

    # -- the per-model layer (#13, docs/model-settings-design.md section 6) -----------------
    @property
    def model_overrides(self):
        """{canonical model id: nested dict}: the overrides as the file holds them."""
        return {name: _nest(flat) for name, flat in self._overrides.items() if flat}

    def _snapshot(self):
        return (copy.deepcopy(self.config), copy.deepcopy(self._overrides),
                copy.deepcopy(self._globals), self._model_id)

    def _restore(self, snapshot):
        self.config, self._overrides, self._globals, self._model_id = snapshot

    @classmethod
    @contextlib.contextmanager
    def saved_change(cls):
        """`with ConfigManager.saved_change():` changes the settings and saves them at the end, or
        changes nothing: when the block or the saving raises, everything in memory is as it was and
        the error (SAVE_ERRORS) goes on (#400). Without it the program works with settings that are
        not in the file, after it told the user that nothing was saved."""
        instance = cls._require()
        # Everything but the schema: a save also takes lists over from the file and remembers them
        # (_lists_on_disk), and the answers to an upgrade read the whole file again. _ABSENT is
        # compared by identity, so it is not copied.
        before = copy.deepcopy({name: value for name, value in vars(instance).items()
                                if name != 'schema'}, {id(_ABSENT): _ABSENT})
        try:
            yield
            cls.save_config()
        except Exception:
            vars(instance).update(before)
            raise

    def _take_globals(self):
        """Remember the global value of every model-scoped setting (the default merged with the
        file); a value its setting refuses is remembered as the default."""
        defaults = config_models.Config().model_dump()
        self._globals = {}
        self._scoped_problems = []
        for keys in config_models.model_scoped_paths():
            parent = _parent_of(self.config, keys)
            value = config_models.lookup(self.config, keys)
            error = config_models.field_error(keys, value) if parent is not None else None
            if parent is None or keys[-1] not in parent:
                value = config_models.lookup(defaults, keys)
            elif error:
                self._scoped_problems.append(('.'.join(keys), error))
                value = config_models.lookup(defaults, keys)
            self._globals[keys] = _stored_form(keys, value)

    def _current_id(self):
        return model_ids.model_id(self.config.get('model_options'), resolve=self.model_resolver)

    def _winning_override(self, keys, model=None):
        """The id whose override provides the setting at `keys` for `model` (a ModelId; the
        model in use by default), or None when no override does."""
        model = self._model_id if model is None else model
        if not model:
            return None
        for name in model.lookup_order():
            if keys in self._overrides.get(name, {}):
                return name
        return None

    def _resolve_scoped(self, announce=False):
        """Put the effective value of every model-scoped setting in self.config: the model's
        override, else the global value; a profile's value stays where the profile put it."""
        used = []
        for keys, value in self._globals.items():
            if keys in self._profile_undo:
                continue
            parent = _parent_of(self.config, keys)
            if parent is None:      # a malformed section is left as the file has it
                continue
            winner = self._winning_override(keys)
            if winner is not None:
                value = self._overrides[winner][keys]
                used.append('.'.join(keys))
            parent[keys[-1]] = copy.deepcopy(value)
        if announce and used:
            print(f"Model '{self._model_id.family}' settings applied: {', '.join(used)}")

    def current_model_id(self):
        """The ModelId of the model in use, or None."""
        return self._model_id

    @classmethod
    def refresh_model(cls):
        """Look again at which model is in use (a download may have changed it without any
        setting changing) and switch the model-scoped values if it changed. True if it did."""
        instance = cls._require()
        new_id = instance._current_id()
        if new_id == instance._model_id:
            return False
        instance._model_id = new_id
        instance._resolve_scoped()
        return True

    def global_value(self, keys):
        return copy.deepcopy(self._globals.get(tuple(keys)))

    def override_value(self, model, keys, default=None):
        """The override of `model` (an id) for the setting at `keys`, or `default`."""
        flat = self._overrides.get(model_ids.canonical(model), {})
        return copy.deepcopy(flat.get(tuple(keys), default))

    def value_source(self, keys):
        """Where the effective value of a model-scoped setting comes from: SOURCE_PROFILE,
        SOURCE_MODEL, SOURCE_GLOBAL (the user's global value differs from the default) or
        SOURCE_DEFAULT."""
        keys = tuple(keys)
        if keys in self._profile_undo:
            return SOURCE_PROFILE
        if self._winning_override(keys) is not None:
            return SOURCE_MODEL
        default = _stored_form(keys, config_models.lookup(config_models.Config().model_dump(), keys))
        value = self._globals.get(keys, _stored_form(keys, config_models.lookup(self.config, keys)))
        return SOURCE_DEFAULT if value == default else SOURCE_GLOBAL

    @classmethod
    def get_scope(cls, keys):
        """(source, ModelId or None, profile name) of a model-scoped setting, for the settings
        window's 「值來自」 line."""
        instance = cls._require()
        return instance.value_source(keys), instance._model_id, instance.active_profile

    @classmethod
    def below_profile(cls):
        """(the name of the active profile or '', the settings as they are without it): a copy."""
        instance = cls._require()
        return instance.active_profile, instance._without_profile(copy.deepcopy(instance.config))

    @classmethod
    def profile_setting(cls, keys):
        """The name of the active profile when it sets the value at `keys`, else ''."""
        instance = cls._require()
        return instance.active_profile if tuple(keys) in instance._profile_undo else ''

    @classmethod
    def set_scope(cls, keys, scope):
        """'model': the model in use gets an override holding the value in effect now (its
        family id: design answer 2); 'global': its overrides of the setting are removed."""
        instance = cls._require()
        keys = tuple(keys)
        if not config_models.is_model_scoped(keys):
            raise ValueError(f"{'.'.join(keys)} is not a model-scoped setting")
        if scope == 'global':
            cls.reset_to_global(keys)
            return
        if scope != 'model':
            raise ValueError(f'unknown scope {scope!r}')
        if not instance._model_id or instance._winning_override(keys) is not None:
            return
        value = config_models.lookup(instance.config, keys)
        instance._overrides.setdefault(instance._model_id.family, {})[keys] = \
            _stored_form(keys, value)

    @classmethod
    def reset_to_global(cls, keys):
        """Remove the model in use's overrides (variant and family) of the setting at `keys`."""
        instance = cls._require()
        keys = tuple(keys)
        for name in (instance._model_id.lookup_order() if instance._model_id else []):
            instance._overrides.get(name, {}).pop(keys, None)
        instance._overrides = {n: flat for n, flat in instance._overrides.items() if flat}
        instance._resolve_scoped()

    @classmethod
    def set_model_override(cls, model, keys, value):
        """Store `value` as `model`'s override of the setting at `keys` (the one door through
        which an accepted recommendation becomes a value: design section 6)."""
        instance = cls._require()
        keys = tuple(keys)
        if not config_models.is_model_scoped(keys):
            raise ValueError(f"{'.'.join(keys)} is not a model-scoped setting")
        error = config_models.field_error(keys, value)
        if error:
            raise ValueError(f"{'.'.join(keys)}: {error}")
        instance._overrides.setdefault(model_ids.canonical(model), {})[keys] = \
            _stored_form(keys, value)
        instance._resolve_scoped()

    @classmethod
    def record_review(cls, model, accepted=None, declined=None):
        """Remember what the user did with a model's recommendations ({dotted path: value})."""
        instance = cls._require()
        entry = instance.model_reviews.setdefault(model_ids.canonical(model),
                                                  {'accepted': {}, 'declined': {}})
        for kind, values in (('accepted', accepted), ('declined', declined)):
            for path, value in (values or {}).items():
                entry[kind][path] = copy.deepcopy(value)
                other = entry['declined' if kind == 'accepted' else 'accepted']
                other.pop(path, None)

    # -- the schema versioning -------------------------------------------------------------
    @classmethod
    def get_upgrade_state(cls):
        instance = cls._require()
        return UpgradeState(instance.file_version, config_models.SCHEMA_VERSION,
                            instance.read_only, list(instance.pending_questions))

    @classmethod
    def replaced_engine(cls):
        """Whether the file, as it was read, ran faster-whisper (#272)."""
        return cls._require()._replaced_engine

    @classmethod
    def get_default_migrations(cls):
        """The values this load moved from an old default to the current one (#68), as
        config_defaults.Migration; the Diagnostics page lists them."""
        return list(cls._require().default_migrations)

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
        with cls.saved_change():
            instance.upgrade_answers.update(answers)
            cls.reload_config()

    # -- the terminal log ------------------------------------------------------------------
    @classmethod
    def console_print(cls, message):
        instance = cls._instance
        if instance is not None and instance.config['misc']['print_to_terminal']:
            print(message)
