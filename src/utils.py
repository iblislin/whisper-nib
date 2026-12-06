import copy
import shutil
import typing
import yaml
import os

import app_paths
import config_models
import config_upgrade
from i18n import QT_TRANSLATE_NOOP, translate

# A profile is a small YAML file under profiles/ holding only the keys that differ
# from src/config.yaml, deep-merged on top of it at load. Selected by name through
# this environment variable, which ~/bin/whisperwriter sets from
# ~/.config/whisperwriter/profile. Git branches cannot do this job: src/config.yaml
# is gitignored, so switching branch never changes the configuration in use.
PROFILE_ENV = 'WHISPERWRITER_PROFILE'
PROFILES_DIR = 'profiles'
_MISSING = object()

# rc.7 item 1: what the user is told about the configuration file's schema version (English
# source texts, translated where they are shown; context 'config_upgrade').
NEWER_NOTICE = QT_TRANSLATE_NOOP(
    'config_upgrade',
    'The configuration file was written by a newer WhisperWriter (schema version {file}; this '
    'program understands up to {program}). It is read-only here: what is understood is used, '
    'changes are not saved and the file is never overwritten.')
PENDING_NOTICE = QT_TRANSLATE_NOOP(
    'config_upgrade',
    'Updating the configuration file needs a few choices of yours. The recommended answers are '
    'in use for now; open Settings to review them.')


class ConfigReadOnlyError(RuntimeError):
    """The configuration file is newer than this program: it is never written."""


class UpgradeState(typing.NamedTuple):
    file_version: typing.Optional[int]    # None: there is no file
    program_version: int
    read_only: bool                        # the file is newer than the program
    pending: list                          # the Questions of the upgrade nobody has answered

class ConfigManager:
    _instance = None

    def __init__(self):
        """Initialize the ConfigManager instance."""
        self.config = None
        self.schema = None
        # Values the active profile overwrote, keyed by key path, so save_config can
        # put them back: without this the settings GUI would bake the profile into
        # src/config.yaml on its first save, and switching back would do nothing.
        self.profile_shadow = {}
        self.problems = []
        self.warnings = []
        # rc.7 item 1: the schema version of the file as loaded, whether it is newer than this
        # program (then it is never written), the questions of its upgrade still unanswered, and
        # the answers given during this run (kept across reloads until they are saved).
        self.file_version = None
        self.read_only = False
        self.pending_questions = []
        self.upgrade_answers = {}

    @classmethod
    def initialize(cls, schema_path=None):
        """Initialize the ConfigManager: defaults from the config models, then the user config.

        `schema_path` is ignored and kept only for callers of the rc.3 signature; the schema
        is config_models, not a YAML file."""
        if cls._instance is None:
            cls._instance = cls()
            cls._instance.schema = cls._instance.load_config_schema(schema_path)
            cls._instance.config = cls._instance.load_default_config()
            cls._instance.load_user_config()
            # The configured folders, for this run (a change applies after the restart that
            # saving the settings does).
            misc = cls._instance.config.get('misc', {})
            app_paths.configure(recordings_dir=misc.get('recordings_dir'),
                                log_dir=misc.get('log_dir'))

    @classmethod
    def get_schema(cls):
        """Get the configuration schema."""
        if cls._instance is None:
            raise RuntimeError("ConfigManager not initialized")
        return cls._instance.schema

    @classmethod
    def get_config_section(cls, *keys):
        """Get a specific section of the configuration."""
        if cls._instance is None:
            raise RuntimeError("ConfigManager not initialized")

        section = cls._instance.config
        for key in keys:
            if isinstance(section, dict) and key in section:
                section = section[key]
            else:
                return {}
        return section

    @classmethod
    def get_config_value(cls, *keys):
        """Get a specific configuration value using nested keys."""
        if cls._instance is None:
            raise RuntimeError("ConfigManager not initialized")

        value = cls._instance.config
        for key in keys:
            if isinstance(value, dict) and key in value:
                value = value[key]
            else:
                return None
        return value

    @classmethod
    def set_config_value(cls, value, *keys):
        """Set a specific configuration value using nested keys.

        Raises ValueError, leaving the configuration unchanged, when the models reject it
        for a setting that applies (see set_config_values).
        """
        cls.set_config_values([(keys, value)])

    @classmethod
    def set_config_values(cls, items):
        """Set several values [(keys, value), ...] at once, then validate the result.

        A value the models reject raises ValueError and nothing is changed, unless its
        setting does not apply in the resulting configuration: then it is stored (a warning),
        as rc.3's settings window let it be saved (decision 2). Validating after all values
        are in place makes the outcome independent of their order (use_api vs the api keys).
        """
        if cls._instance is None:
            raise RuntimeError("ConfigManager not initialized")
        before = copy.deepcopy(cls._instance.config)
        for keys, value in items:
            config = cls._instance.config
            for key in keys[:-1]:
                if key not in config:
                    config[key] = {}
                elif not isinstance(config[key], dict):
                    config[key] = {}
                config = config[key]
            config[keys[-1]] = value
        touched = {'.'.join(keys) for keys, _ in items}
        errors = [(p, m) for p, m in config_models.problems(cls._instance.config) if p in touched]
        if errors:
            cls._instance.config = before
            raise ValueError('; '.join(f'{path}: {message}' for path, message in errors))

    @staticmethod
    def load_config_schema(schema_path=None):
        """The configuration schema, in the rc.3 YAML's shape, generated from the models.

        config_models is the single source of truth; this dict is what the settings window
        reads (value, type, range, options, UI metadata, description per setting).
        """
        return config_models.ui_schema()

    def load_default_config(self):
        """The default configuration: every setting at the models' default."""
        return config_models.Config().model_dump()

    def load_user_config(self, config_path=None):
        """Load user configuration and merge with default config."""
        if config_path is None:
            config_path = app_paths.user_config_path()
        def deep_update(source, overrides):
            for key, value in overrides.items():
                if isinstance(value, dict) and key in source:
                    deep_update(source[key], value)
                else:
                    source[key] = value

        self.file_version = None
        self.read_only = False
        self.pending_questions = []
        if config_path and os.path.isfile(config_path):
            try:
                # Explicit UTF-8: on zh-TW Windows the default is cp950, which cannot decode
                # the Chinese text these files carry. 'utf-8-sig' also drops a leading BOM,
                # which Windows Notepad adds on save (upstream PR #155). PyYAML happens to
                # strip one too, but that is its implementation detail; this is the intent.
                with open(config_path, 'r', encoding='utf-8-sig') as file:
                    user_config = yaml.safe_load(file)
                    if not isinstance(user_config, dict):
                        user_config = {}      # an empty file
                    # Run every upgrade step from the file's schema_version to this program's
                    # (rc.7 item 1); a newer file is left as it is and becomes read-only.
                    outcome = config_upgrade.upgrade(user_config, self.upgrade_answers)
                    self.file_version = outcome.from_version
                    self.read_only = outcome.newer
                    self.pending_questions = config_upgrade.unanswered(
                        outcome, self.upgrade_answers)
                    deep_update(self.config, user_config)
            except yaml.YAMLError:
                print("Error in configuration file. Using default configuration.")

        for notice in self.notices():
            print(f"Configuration note: {notice}")
        self.apply_profile(os.environ.get(PROFILE_ENV, '').strip())
        # A value the models reject is reported with its key path, and the app runs with the
        # default for that key rather than refusing to start.
        # A conflict between settings that are each valid (two hotkeys alike) is not reset:
        # replacing the user's hotkeys with the defaults is worse than the clash, which the
        # settings window shows (and blocks Save on) until one of them is changed (rc.4).
        clashes = {(path, message) for conflict in config_models.conflicts(self.config)
                   for path, message in conflict.items()}
        found = config_models.problems(self.config)
        self.problems = [item for item in found if item not in clashes]
        defaults = config_models.Config().model_dump()
        for path, message in self.problems:
            keys = path.split('.')
            default = config_models.lookup(defaults, keys)
            print(f"Configuration problem at {path}: {message}; using the default {default!r}.")
            config_models.lookup(self.config, keys[:-1])[keys[-1]] = default
        kept_clashes = [item for item in found if item in clashes]
        for path, message in kept_clashes:
            print(f"Configuration warning at {path} (kept as it is): {message}")
        # In a setting that has no effect now, the value is kept (it may apply again later).
        self.warnings = kept_clashes + config_models.warnings(self.config)
        for path, message in self.warnings[len(kept_clashes):]:
            print(f"Configuration warning at {path} (not in use now): {message}")
        # rc.4: the rate is fixed; an old file's other value is kept but not used.
        stored_rate = config_models.lookup(self.config, ('recording_options', 'sample_rate'))
        if stored_rate not in (None, config_models.SAMPLE_RATE):
            print(f"Configuration note: recording_options.sample_rate is {stored_rate!r} in the "
                  f"file; recordings are always made at {config_models.SAMPLE_RATE} Hz.")
        # A hand-edited folder is checked like the settings window checks it: a problem is a
        # warning and the value is kept (the window shows it under the field).
        for keys in config_models.setting_paths():
            if config_models.field_meta(keys).get('path') != 'directory':
                continue
            folder = config_models.lookup(self.config, keys)
            problem = app_paths.folder_problem(folder)
            if problem:
                print(f"Configuration warning at {'.'.join(keys)}: {folder!r}: {problem}")

    @classmethod
    def get_problems(cls):
        """[(dotted key path, message)] the models found in the loaded configuration."""
        if cls._instance is None:
            raise RuntimeError("ConfigManager not initialized")
        return list(cls._instance.problems)

    @classmethod
    def get_warnings(cls):
        """[(dotted key path, message)] for rejected values of settings that do not apply."""
        if cls._instance is None:
            raise RuntimeError("ConfigManager not initialized")
        return list(cls._instance.warnings)

    def apply_profile(self, name):
        """Deep-merge profiles/<name>.yaml over the loaded config, remembering what it hid."""
        self.profile_shadow = {}
        if not name:
            return
        path = os.path.join(PROFILES_DIR, f'{name}.yaml')
        if not os.path.isfile(path):
            # Loud rather than silent: a typo here would otherwise run the base config
            # while the user believes the profile is active.
            print(f"Profile '{name}' requested but {path} does not exist; using the base config.")
            return
        with open(path, 'r', encoding='utf-8-sig') as file:  # BOM-tolerant, as above
            overlay = yaml.safe_load(file) or {}
        config_upgrade.upgrade(overlay, self.upgrade_answers)   # no question is asked for it

        def merge(target, patch, trail):
            for key, value in patch.items():
                here = trail + (key,)
                if isinstance(value, dict) and isinstance(target.get(key), dict):
                    merge(target[key], value, here)
                else:
                    self.profile_shadow[here] = copy.deepcopy(target.get(key, _MISSING))
                    target[key] = value

        merge(self.config, overlay, ())
        print(f"Profile '{name}' applied: " + ', '.join('.'.join(p) for p in self.profile_shadow))

    @classmethod
    def save_config(cls, config_path=None):
        """Save the current configuration to a YAML file, without the active profile."""
        if cls._instance is None:
            raise RuntimeError("ConfigManager not initialized")
        if config_path is None:
            config_path = app_paths.user_config_path()
        # A file newer than this program is never overwritten (rc.7 item 1), whether it was
        # that when loaded or became so since.
        if cls._instance.read_only or cls._newer_on_disk(config_path):
            raise ConfigReadOnlyError(translate('config_upgrade', NEWER_NOTICE).format(
                file=cls._instance.file_version, program=config_models.SCHEMA_VERSION))
        # Only valid values are ever written: refuse before the file is opened.
        problems = config_models.problems(cls._instance.config)
        if problems:
            raise ValueError('; '.join(f'{path}: {message}' for path, message in problems))
        base = copy.deepcopy(cls._instance.config)
        for trail, original in cls._instance.profile_shadow.items():
            node = base
            for key in trail[:-1]:
                node = node[key]
            if original is _MISSING:
                node.pop(trail[-1], None)
            else:
                node[trail[-1]] = original
        base.pop(config_upgrade.VERSION_KEY, None)
        cls._keep_backup(config_path)
        with open(config_path, 'w', encoding='utf-8') as file:
            file.write(f'{config_upgrade.VERSION_KEY}: {config_models.SCHEMA_VERSION}\n')
            yaml.dump(base, file, default_flow_style=False)

    @staticmethod
    def _version_on_disk(config_path):
        """The schema version of the file at `config_path`, or None when there is none."""
        if not os.path.isfile(config_path):
            return None
        try:
            with open(config_path, 'r', encoding='utf-8-sig') as file:
                return config_upgrade.stored_version(yaml.safe_load(file))
        except (yaml.YAMLError, OSError, UnicodeDecodeError):
            return 1

    @classmethod
    def _newer_on_disk(cls, config_path):
        version = cls._version_on_disk(config_path)
        return version is not None and version > config_models.SCHEMA_VERSION

    @classmethod
    def _keep_backup(cls, config_path):
        """Before an upgrade rewrites the file, keep the old one as <file>.v<N>.bak (N = the
        version it had). An existing backup of that version is the older copy: it stays."""
        version = cls._version_on_disk(config_path)
        if version is None or version >= config_models.SCHEMA_VERSION:
            return
        backup = f'{config_path}.v{version}.bak'
        if not os.path.exists(backup):
            shutil.copy2(config_path, backup)

    # rc.7 item 1: the schema version, the questions of an upgrade and the newer-file notice ----
    @classmethod
    def get_upgrade_state(cls):
        """UpgradeState: the file's schema version, this program's, whether the file is
        read-only (newer) and the upgrade's questions still waiting for an answer."""
        if cls._instance is None:
            raise RuntimeError("ConfigManager not initialized")
        return UpgradeState(cls._instance.file_version, config_models.SCHEMA_VERSION,
                            cls._instance.read_only, list(cls._instance.pending_questions))

    @classmethod
    def get_notices(cls):
        """[str] what the user should be told about the file's schema (interface language)."""
        if cls._instance is None:
            raise RuntimeError("ConfigManager not initialized")
        return cls._instance.notices()

    def notices(self):
        out = []
        if self.read_only:
            out.append(translate('config_upgrade', NEWER_NOTICE).format(
                file=self.file_version, program=config_models.SCHEMA_VERSION))
        if self.pending_questions:
            out.append(translate('config_upgrade', PENDING_NOTICE))
        return out

    @classmethod
    def answer_upgrade(cls, answers):
        """Take the user's answers to the pending questions: re-run the upgrade with them and
        save at once, so the file carries the new version and nobody is asked again. Meant for
        the moment the settings window opens, before anything in it is edited (the file is
        reloaded). Raises ConfigReadOnlyError for a file newer than this program."""
        if cls._instance is None:
            raise RuntimeError("ConfigManager not initialized")
        if cls._instance.read_only:
            raise ConfigReadOnlyError('the configuration file is newer than this program')
        cls._instance.upgrade_answers.update(answers)
        cls.reload_config()
        cls.save_config()

    @classmethod
    def reload_config(cls):
        """
        Reload the configuration from the file.
        """
        if cls._instance is None:
            raise RuntimeError("ConfigManager not initialized")
        cls._instance.config = cls._instance.load_default_config()
        cls._instance.load_user_config()

    @classmethod
    def config_file_exists(cls):
        """Check if a valid config file exists."""
        return os.path.isfile(app_paths.user_config_path())

    @classmethod
    def console_print(cls, message):
        """Print a message to the console if enabled in the configuration."""
        if cls._instance and cls._instance.config['misc']['print_to_terminal']:
            print(message)
