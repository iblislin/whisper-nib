# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What the 「診斷」 section shows and 「複製診斷資訊」 copies (rc.4 wave E): where each setting
with a precedence rule got its value, the environment variables the app reads, the resolved
paths, and the detected environment.

Privacy rules, enforced here so the page and the copied text cannot differ:

- only the variables in ENV_ALLOW (plus LC_* by prefix) are ever read for display; the
  environment is never dumped;
- a secret-like variable (is_secret) and any API key are shown as 「已設定（長度 N）」 or
  「未設定」, never the value.

Everything is collected by collect(); the UI renders its sections and as_text() is the copy.
"""
import os
import re
import sys

from whisperwriter import app_paths
from whisperwriter import audio_stats
from whisperwriter import credentials
from whisperwriter import mic_noise
from whisperwriter import shipped_files
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate

# Section titles stay English source texts inside the collected sections (they are the keys
# precedence() and the tests look sections up by); section_title() translates them for display.
PRECEDENCE_SECTION = QT_TRANSLATE_NOOP('diagnostics', 'Where settings come from')
ENV_SECTION = QT_TRANSLATE_NOOP('diagnostics', 'Environment variables')
PATHS_SECTION = QT_TRANSLATE_NOOP('diagnostics', 'Paths')
ENVIRONMENT_SECTION = QT_TRANSLATE_NOOP('diagnostics', 'Runtime environment')
# rc.7 item 1: the configuration file's schema version; only collected when the caller passes
# the ConfigManager's UpgradeState.
SCHEMA_SECTION = QT_TRANSLATE_NOOP('diagnostics', 'Configuration schema')

UNSET = QT_TRANSLATE_NOOP('diagnostics', 'Not set')
UNKNOWN = QT_TRANSLATE_NOOP('diagnostics', 'Unknown')
DEFAULT_SOURCE = QT_TRANSLATE_NOOP('diagnostics', 'Default')
NO_SOURCE = '—'
# #132: OPENAI_API_KEY is set, but this server is not api.openai.com and has no key of its own
ENV_KEY_NOT_SENT = QT_TRANSLATE_NOOP(
    'diagnostics', 'OPENAI_API_KEY is only sent to api.openai.com; enter the key of this server '
    'in Settings › Model options (Recognition: API)')


def tr(text):
    return translate('diagnostics', text)


def section_title(title):
    """A section's title in the interface language."""
    return tr(title)


def _env_source(name):
    return translate('diagnostics', 'Environment variable {name}').format(name=name)


def _config_source(key):
    return translate('diagnostics', 'Config file {key}').format(key=key)

# The variables the app (or a library it runs: Qt, whisper.cpp, CUDA) reads, in display order.
ENV_ALLOW = (
    'WHISPER_RECORDINGS_DIR',     # app_paths: recordings folder, beats misc.recordings_dir
    'OPENAI_API_KEY',             # transcription: API key, beats the credential store's (#48)
    'WHISPER_ARG_DEVICE',         # whispercpp_backend: GPU index unless extra_args has -dev
    'WHISPERWRITER_PROFILE',      # utils: config profile
    'WHISPERWRITER_IPC_NAME',     # correction_ipc: the popup's local socket name (test override)
    'WHISPERWRITER_TEST_PASSWD_HOME',  # correction_ipc: test seam for the passwd home
    'WHISPERWRITER_TEST_HOST_ID',  # correction_ipc: test seam for the host identity
    'APPDATA',                    # app_paths: per-user data (config, logs, recordings)
    'LOCALAPPDATA',               # updater: downloaded updates
    'LANG', 'LANGUAGE', 'LC_ALL',  # locale (LC_* below by prefix)
    'QT_SCALE_FACTOR', 'QT_SCREEN_SCALE_FACTORS', 'QT_ENABLE_HIGHDPI_SCALING',
    'QT_SCALE_FACTOR_ROUNDING_POLICY', 'QT_FONT_DPI', 'QT_QPA_PLATFORM',
    'CUDA_VISIBLE_DEVICES',       # GPU selection of a whisper.cpp built with CUDA
    'GGML_VK_VISIBLE_DEVICES',    # whisper.cpp Vulkan device selection
)
ENV_PREFIXES = ('LC_',)

_SECRET = re.compile(r'(KEY|TOKEN|SECRET|PASSW|CREDENTIAL|AUTH)', re.I)


def is_secret(name):
    return bool(_SECRET.search(name))


def redacted(value):
    """「已設定（長度 N）」 or 「未設定」: a secret's presence, never its value."""
    return (translate('diagnostics', 'Set (length {length})').format(length=len(value))
            if value else tr(UNSET))


def env_rows(environ):
    """[(name, shown value)] of the allow-listed variables; secrets redacted."""
    names = list(ENV_ALLOW)
    names += sorted(n for n in environ if n.startswith(ENV_PREFIXES) and n not in names
                    and re.fullmatch(r'[A-Z0-9_]+', n))
    out = []
    for name in names:
        value = environ.get(name)
        if is_secret(name):
            out.append((name, redacted(value)))
        else:
            out.append((name, value if value else tr(UNSET)))
    return out


def _section(config, *keys):
    node = config or {}
    for key in keys:
        node = node.get(key) if isinstance(node, dict) else None
    return node if node is not None else None


def precedence_rows(config, environ, frozen=None):
    """[(label, value, source)] for the settings resolved env > config > default."""
    rows = []
    default_source = tr(DEFAULT_SOURCE)
    recordings_label = translate('diagnostics', 'Recordings folder')
    log_label = translate('diagnostics', 'Log folder')
    configured_rec = _section(config, 'misc', 'recordings_dir')
    source = app_paths.recordings_dir_source(configured_rec, environ)
    rows.append((recordings_label, app_paths.recordings_dir(configured_rec, environ, frozen),
                 {'env': _env_source(app_paths.RECORDINGS_ENV),
                  'config': _config_source('misc.recordings_dir'),
                  'default': default_source}[source]))

    configured_log = _section(config, 'misc', 'log_dir')
    rows.append((log_label, app_paths.log_dir(environ, configured_log),
                 _config_source('misc.log_dir') if configured_log else default_source))

    env_key = environ.get('OPENAI_API_KEY')
    config_key = _section(config, 'model_options', 'api', 'api_key')
    # #48: the credential store's key, from the cache only (this page never waits for the store;
    # the start-up prefetch fills the cache). Never the value, only that there is one and where.
    base_url = _section(config, 'model_options', 'api', 'base_url') or ''
    cached = credentials.peek(base_url)
    # #132: the environment's key is the key of the OpenAI API only, so for any other server it
    # is not "the source": the same rule as credentials.effective_key (asked of the same function)
    if credentials.env_key_applies(base_url, environ):
        rows.append(('API key', redacted(env_key), _env_source('OPENAI_API_KEY')))
    elif cached and cached[0]:
        rows.append(('API key', redacted(cached[0]), credentials.backend_label(cached[1].name)))
    elif config_key:
        rows.append(('API key', redacted(config_key),
                     _config_source('model_options.api.api_key')))
    elif env_key:
        rows.append(('API key', tr(UNSET), tr(ENV_KEY_NOT_SENT)))
    else:
        rows.append(('API key', tr(UNSET), NO_SOURCE))

    from whisperwriter.whispercpp_backend import (DEVICE_FLAGS, extra_flag_value,
                                                  gpu_device_index, threads_in_use)
    opts = _section(config, 'model_options', 'whispercpp') or {}
    if extra_flag_value(opts.get('extra_args'), DEVICE_FLAGS) is not None:
        gpu_source = _config_source('model_options.whispercpp.extra_args')
    elif environ.get('WHISPER_ARG_DEVICE') is not None:
        gpu_source = _env_source('WHISPER_ARG_DEVICE')
    else:
        gpu_source = default_source
    rows.append((translate('diagnostics', 'whisper.cpp GPU index'),
                 str(gpu_device_index(opts, environ)), gpu_source))
    threads, origin = threads_in_use(opts)
    rows.append((translate('diagnostics', 'whisper.cpp threads'), str(threads),
                 {'extra_args': _config_source('model_options.whispercpp.extra_args'),
                  'setting': _config_source('model_options.whispercpp.threads'),
                  'automatic': translate('diagnostics', 'automatic')}[origin]))
    return rows


# 0.2.1 #59: the whisper.cpp files the settings window no longer shows (ui(hidden=True)):
# (setting key under model_options.whispercpp, the row's label)
WHISPERCPP_FILES = (
    ('server_path', QT_TRANSLATE_NOOP('diagnostics', 'whisper-server')),
    ('vad_model_path', QT_TRANSLATE_NOOP('diagnostics', 'VAD model')),
)
YES = QT_TRANSLATE_NOOP('diagnostics', 'yes')
NO = QT_TRANSLATE_NOOP('diagnostics', 'no')
BUNDLED_SOURCE = QT_TRANSLATE_NOOP('diagnostics', 'bundled')
CONFIG_FILE_SOURCE = QT_TRANSLATE_NOOP('diagnostics', 'configuration file')
FILE_ROW = QT_TRANSLATE_NOOP('diagnostics', '{path} (exists: {exists}; source: {source})')
SERVER_MISSING = QT_TRANSLATE_NOOP('diagnostics',
                                   'whisper-server was not found; see Diagnostics.')
# a source install on Linux ships none (#272): the two ways to get one
SERVER_MISSING_SOURCE = QT_TRANSLATE_NOOP(
    'diagnostics', 'whisper-server was not found. Use the AppImage, or run '
                   'tools/build-whispercpp-fork.sh once.')
VAD_MISSING = QT_TRANSLATE_NOOP(
    'diagnostics', 'VAD model not found, so VAD filter is off; see Diagnostics.')
# (whispercpp_backend.parse_options turns VAD off for a VAD model that is not a file)
# #252
SHIPPED_USED = QT_TRANSLATE_NOOP(
    'diagnostics', '{path} (the file set in the configuration was not found; the shipped one is '
                   'used: {shipped})')
SHIPPED_WRITTEN = QT_TRANSLATE_NOOP(
    'diagnostics', '{row}. The configured file was not found, so the shipped file is used.')
VAD_OFF_NO_FILE = QT_TRANSLATE_NOOP(
    'diagnostics', '{row}. VAD is off: this file does not exist and there is no shipped one.')
# a look that did not come back: never worded as "not found"
NO_ANSWER = QT_TRANSLATE_NOOP('diagnostics', 'no answer')
SHIPPED_NO_ANSWER = QT_TRANSLATE_NOOP(
    'diagnostics', '{path} (the file set in the configuration did not answer; the shipped one is '
                   'used: {shipped})')


def server_missing(frozen=None):
    """What to say when there is no whisper-server: an installed program was damaged, a source
    install on Linux never had one."""
    source = sys.platform.startswith('linux') and not app_paths.is_frozen(frozen)
    return tr(SERVER_MISSING_SOURCE if source else SERVER_MISSING)


def whispercpp_file(config, key, frozen=None, executable=None):
    """(path, exists, source) of the whisper.cpp file setting `key`: the path as the backend
    resolves it (whispercpp_backend.parse_options: relative to the install dir), whether it is
    a file (None: no answer yet), and 'bundled' when it lies inside the install dir, else 'config'. (None, False,
    None) when the setting is not set."""
    configured = _section(config, 'model_options', 'whispercpp', key)
    if not configured:
        return None, False, None
    path = os.path.abspath(app_paths.resolve_install_path(configured, frozen, executable))
    install = os.path.abspath(app_paths.install_dir(frozen, executable))
    try:
        inside = os.path.commonpath([path, install]) == install
    except ValueError:        # another drive (Windows)
        inside = False
    # #252: never waits long for a share that does not answer (this runs on the GUI thread)
    exists = shipped_files.is_there(path, os.path.isfile)
    return path, exists, 'bundled' if inside else 'config'


def whispercpp_file_rows(config, frozen=None, executable=None):
    """[(label, value)] for the whisper.cpp files: path, exists, source."""
    rows = []
    for key, label in WHISPERCPP_FILES:
        path, exists, source = whispercpp_file(config, key, frozen, executable)
        stand_in = shipped_files.fallback(key, path, frozen, executable)
        if path is None:
            value = stand_in or tr(UNSET)
        elif stand_in:
            value = tr(SHIPPED_NO_ANSWER if exists is None else SHIPPED_USED).format(
                path=path, shipped=stand_in)
        else:
            value = tr(FILE_ROW).format(
                path=path, exists=tr({True: YES, False: NO, None: NO_ANSWER}[exists]),
                source=tr(BUNDLED_SOURCE if source == 'bundled' else CONFIG_FILE_SOURCE))
            if key in shipped_files.repaired and not shipped_files.offer(
                    key, path, frozen, executable):
                value = tr(SHIPPED_WRITTEN).format(row=value)
            elif key == 'vad_model_path' and exists is False:
                value = tr(VAD_OFF_NO_FILE).format(row=value)
        rows.append((tr(label), value))
    return rows


def whispercpp_problems(config, frozen=None, executable=None):
    """The Status page's hint (0.2.1 #59): [message] for each whisper.cpp file that is missing
    while it is needed -- whisper-server with the whispercpp backend, the VAD model while VAD
    filter is on too; [] when nothing is wrong or the backend is not in use."""
    options = _section(config, 'model_options') or {}
    if options.get('use_api') or _section(options, 'local', 'backend') != 'whispercpp':
        return []
    def there(key):
        path, exists, _source = whispercpp_file(config, key, frozen, executable)
        # no answer is not "missing"
        unset = path is None
        return (not unset and exists is not False) \
            or shipped_files.fallback(key, path, frozen, executable) is not None

    out = []
    if not there('server_path'):
        out.append(server_missing(frozen))
    if _section(options, 'local', 'vad_filter') and not there('vad_model_path'):
        out.append(tr(VAD_MISSING))
    return out


def shipped_offers(config, frozen=None, executable=None):
    """The setting keys for which the page offers 「use the shipped file」 (#252)."""
    options = _section(config, 'model_options') or {}
    if options.get('use_api') or _section(options, 'local', 'backend') != 'whispercpp':
        return []
    return [key for key, _label in WHISPERCPP_FILES
            if shipped_files.offer(key, _section(options, 'whispercpp', key), frozen, executable)]


def path_rows(config, environ, frozen=None):
    return [
        (translate('diagnostics', 'Config file'),
         os.path.abspath(app_paths.user_config_path(frozen, environ))),
        (translate('diagnostics', 'Log folder'),
         app_paths.log_dir(environ, _section(config, 'misc', 'log_dir'))),
        (translate('diagnostics', 'Recordings folder'),
         app_paths.recordings_dir(_section(config, 'misc', 'recordings_dir'), environ, frozen)),
        (translate('diagnostics', 'User data'), app_paths.user_data_dir(environ)),
        (translate('diagnostics', 'Program resources (bundle)'), app_paths.bundle_dir(frozen)),
        (translate('diagnostics', 'Install location'), app_paths.install_dir(frozen)),
    ] + whispercpp_file_rows(config, frozen)


# What wayland.session.windows_on() answers, in words (docs/linux-appimage.md has the whole story).
WINDOWS_ON = {
    'xwayland': QT_TRANSLATE_NOOP(
        'diagnostics', 'XWayland: other X11 programs can read what you type into them'),
    'wayland': QT_TRANSLATE_NOOP(
        'diagnostics', 'Wayland: other programs cannot read what you type into them, but the '
                       'status label takes the focus, so a dictation may not be pasted'),
}


def environment_rows(environment, runtime):
    runtime = runtime or {}
    unknown = tr(UNKNOWN)
    separator = translate('diagnostics', ', ', 'list separator')

    def get(key):
        value = runtime.get(key)
        return value if value not in (None, '') else unknown

    devices = runtime.get('input_devices')
    if devices:
        default = runtime.get('default_input')
        marked = translate('diagnostics', '{device} (system default)')
        shown = separator.join(marked.format(device=d) if d == default else d for d in devices)
    else:
        shown = unknown if devices is None else translate('diagnostics',
                                                          'No recording device found')
    capabilities = sorted(environment.capabilities) if environment else []
    windows_on = WINDOWS_ON.get(runtime.get('windows_on'))
    return [
        (translate('diagnostics', 'Platform'), environment.platform if environment else unknown),
        # only in a Wayland session (#236): elsewhere there is no choice to tell about
        *([(translate('diagnostics', 'Windows of this program'), tr(windows_on))]
          if windows_on else []),
        (translate('diagnostics', 'Detected capabilities'),
         separator.join(capabilities) or translate('diagnostics', '(none)')),
        (translate('diagnostics', 'Recognition'), get('mode')),
        ('GPU', get('gpu')),
        (translate('diagnostics', 'Key listener backend'), get('key_listener_backend')),
        (translate('diagnostics', 'Recording hotkeys'), get('activation_keys')),
        # the state's own name (wayland/shortcut.py), for a problem report; a Wayland session only
        *([(translate('diagnostics', 'Hotkey through the desktop'), runtime['shortcut'])]
          if runtime.get('shortcut') else []),
        (translate('diagnostics', 'Correction popup hotkey (registered)'),
         get('correction_hotkey')),
        (translate('diagnostics', 'Recording devices'), shown),
        (translate('diagnostics', 'Audio input problems'),
         audio_stats.describe(runtime.get('audio_input') or {})),
        (translate('diagnostics', 'Microphone noise'), mic_noise.describe(runtime.get('mic_noise') or {})),
    ]


def schema_rows(schema, environ=None, frozen=None, migrations=()):
    """[(label, value)] for the configuration file's schema version: the file's, the program's,
    and what that means (a newer file is read-only and never overwritten); then (0.2.1 #68) one
    row for each value the load moved from an old default to the current one."""
    file_version = schema.file_version
    if schema.read_only:
        state = translate('diagnostics', 'Read-only: written by a newer version and never '
                                         'overwritten')
    elif schema.pending:
        state = translate('diagnostics', 'Upgraded with the recommended answers; open Settings '
                                         'to review the choices')
    elif file_version is None:
        state = translate('diagnostics', 'No configuration file yet (defaults in use)')
    elif file_version < schema.program_version:
        from whisperwriter.utils import backup_for
        path, _ = backup_for(app_paths.user_config_path(frozen, environ), file_version)
        backup = os.path.basename(path)
        state = translate('diagnostics', 'Older version; saving upgrades it and keeps the old '
                                         'file as {backup}').format(backup=backup)
    else:
        state = translate('diagnostics', 'Current')
    rows = [
        (translate('diagnostics', 'Version in the file'),
         str(file_version) if file_version is not None else NO_SOURCE),
        (translate('diagnostics', 'Version of this program'), str(schema.program_version)),
        (translate('diagnostics', 'State'), state),
    ]
    from whisperwriter import config_defaults
    label = translate('diagnostics', 'Default updated')
    rows += [(label, config_defaults.migration_text(migration)) for migration in migrations]
    return rows


def collect(config, environ, environment, runtime, frozen=None, schema=None, migrations=()):
    """[(section title, rows)]; precedence rows are (label, value, source), the rest pairs.
    `schema` (utils.UpgradeState) adds the configuration schema section; `migrations`
    (config_defaults.Migration) are listed in it."""
    out = [
        (PRECEDENCE_SECTION, precedence_rows(config, environ, frozen)),
        (ENV_SECTION, env_rows(environ)),
        (PATHS_SECTION, path_rows(config, environ, frozen)),
    ]
    if schema is not None:
        out.append((SCHEMA_SECTION, schema_rows(schema, environ, frozen, migrations)))
    out.append((ENVIRONMENT_SECTION, environment_rows(environment, runtime)))
    return out


def collect_current(config, runtime, environment=None):
    """collect() for this process: os.environ is read here only through the allow-list."""
    from whisperwriter import config_models
    from whisperwriter.utils import ConfigManager
    # The audio callback's overflow counts are this process's own, so they are read here.
    runtime = {'audio_input': audio_stats.snapshot(), 'mic_noise': mic_noise.snapshot(),
               **(runtime or {})}
    try:
        schema = ConfigManager.get_upgrade_state()
    except RuntimeError:       # no configuration loaded
        schema = None
    try:
        migrations = ConfigManager.get_default_migrations()
    except RuntimeError:
        migrations = ()
    return collect(config, os.environ, environment or config_models.current_environment(),
                   runtime, schema=schema, migrations=migrations)


def precedence(sections, label):
    """(value, source) of one precedence row."""
    rows = next(rows for title, rows in sections if title == PRECEDENCE_SECTION)
    for row_label, value, source in rows:
        if row_label == label:
            return value, source
    raise KeyError(label)


def as_text(sections):
    """The sections as plain text (「複製診斷資訊」), the same redacted values as the page."""
    out = [translate('diagnostics', 'WhisperNib diagnostics')]
    with_source = translate('diagnostics', '{label}: {value} (source: {source})')
    plain = translate('diagnostics', '{label}: {value}')
    for title, rows in sections:
        out.append('')
        out.append(f'[{section_title(title)}]')
        for row in rows:
            if len(row) == 3:
                out.append(with_source.format(label=row[0], value=row[1], source=row[2]))
            else:
                out.append(plain.format(label=row[0], value=row[1]))
    return '\n'.join(out) + '\n'
