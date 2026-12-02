import copy
import yaml
import os

import app_paths

# A profile is a small YAML file under profiles/ holding only the keys that differ
# from src/config.yaml, deep-merged on top of it at load. Selected by name through
# this environment variable, which ~/bin/whisperwriter sets from
# ~/.config/whisperwriter/profile. Git branches cannot do this job: src/config.yaml
# is gitignored, so switching branch never changes the configuration in use.
PROFILE_ENV = 'WHISPERWRITER_PROFILE'
PROFILES_DIR = 'profiles'
_MISSING = object()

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

    @classmethod
    def initialize(cls, schema_path=None):
        """Initialize the ConfigManager with the given schema path."""
        if cls._instance is None:
            cls._instance = cls()
            cls._instance.schema = cls._instance.load_config_schema(schema_path)
            cls._instance.config = cls._instance.load_default_config()
            cls._instance.load_user_config()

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
        """Set a specific configuration value using nested keys."""
        if cls._instance is None:
            raise RuntimeError("ConfigManager not initialized")

        config = cls._instance.config
        for key in keys[:-1]:
            if key not in config:
                config[key] = {}
            elif not isinstance(config[key], dict):
                config[key] = {}
            config = config[key]
        config[keys[-1]] = value

    @staticmethod
    def load_config_schema(schema_path=None):
        """Load the configuration schema from a YAML file."""
        if schema_path is None:
            base_dir = os.path.dirname(os.path.abspath(__file__))
            schema_path = os.path.join(base_dir, 'config_schema.yaml')
            if not os.path.isfile(schema_path):
                # Frozen build: the schema is a data file at the bundle root.
                schema_path = os.path.join(app_paths.bundle_dir(), 'config_schema.yaml')

        # Explicit UTF-8: on zh-TW Windows the default is cp950, which cannot decode
        # the Chinese text these files carry. 'utf-8-sig' also drops a leading BOM,
        # which Windows Notepad adds on save (upstream PR #155). PyYAML happens to
        # strip one too, but that is its implementation detail; this is the intent.
        with open(schema_path, 'r', encoding='utf-8-sig') as file:
            schema = yaml.safe_load(file)
        return schema

    def load_default_config(self):
        """Load default configuration values from the schema."""
        def extract_value(item):
            if isinstance(item, dict):
                if 'value' in item:
                    return item['value']
                else:
                    return {k: extract_value(v) for k, v in item.items()}
            return item

        config = {}
        for category, settings in self.schema.items():
            config[category] = extract_value(settings)
        return config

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

        if config_path and os.path.isfile(config_path):
            try:
                # 'utf-8-sig': tolerate a BOM from a Windows editor — see load_config_schema.
                with open(config_path, 'r', encoding='utf-8-sig') as file:
                    user_config = yaml.safe_load(file)
                    deep_update(self.config, user_config)
            except yaml.YAMLError:
                print("Error in configuration file. Using default configuration.")

        self.apply_profile(os.environ.get(PROFILE_ENV, '').strip())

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
        base = copy.deepcopy(cls._instance.config)
        for trail, original in cls._instance.profile_shadow.items():
            node = base
            for key in trail[:-1]:
                node = node[key]
            if original is _MISSING:
                node.pop(trail[-1], None)
            else:
                node[trail[-1]] = original
        with open(config_path, 'w', encoding='utf-8') as file:
            yaml.dump(base, file, default_flow_style=False)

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
