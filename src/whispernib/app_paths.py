# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Where the app's files live: the development checkout, or a frozen (PyInstaller) install.

The development layout is unchanged: the user config is the relative path src/config.yaml
and the process runs from the repository root, as bin/whispernib and the Windows
launchers arrange. In the frozen Windows build (docs/windows-msi.md):

    <install dir>\\WhisperWriter.exe        sys.executable; read-only by convention
    <install dir>\\_internal\\              sys._MEIPASS: Python, Qt, assets, schema,
                                            default-config.yaml
    <install dir>\\whisper.cpp\\            whisper-server.exe and its DLLs
    <install dir>\\models\\                 ggml model, Silero VAD model, variant.txt
    %APPDATA%\\WhisperWriter\\              per-user and writable: config.yaml (seeded
                                            from default-config.yaml on first run),
                                            whispernib.log, recordings\\,
                                            logs\\whisper-server.log

Relative paths in model_options.whispercpp are resolved against the install dir, so the
shipped default config does not depend on where the MSI put the app.

The frozen Linux build (the AppImage, #33, docs/linux-appimage.md) has the same layout inside
the mounted image, <mount>/usr/lib/whispernib/, a new place on every start, and ALL its user data
in one folder of its own, ~/.config/WhisperNib-AppImage (APPIMAGE_DIR_NAME): nothing a source
install on the same machine has (src/config.yaml, recordings/, the statistics and models in
~/.config/WhisperNib) is read, written or migrated by it. Decided 2026-12-16.

Everything here is a pure function of its arguments or of sys/os.environ, so the
resolution rules are testable on Linux by passing `frozen`, `executable`, `meipass` and
`environ` explicitly.
"""
import os
import shutil
import sys

APP_DIR_NAME = 'WhisperWriter'
# Folder-name rule of the rename (#44, docs/project-rename-design.md Q4). Every per-user folder
# the app owns is chosen by app_dir_candidates(): the legacy folder when it exists with content,
# else the new name. Step 2 added the rule with both names equal; step 3 (2026-12-08) made the
# new name WhisperNib: a machine that never had the old app gets %APPDATA%\WhisperNib, one that
# did keeps its WhisperWriter folders (nothing is moved or copied).
LEGACY_APP_DIR_NAME = APP_DIR_NAME
NEW_APP_DIR_NAME = 'WhisperNib'
# #33: the AppImage's one data folder. No legacy name and no candidates: it never looks elsewhere.
APPIMAGE_DIR_NAME = 'WhisperNib-AppImage'
CONFIG_FILE = 'config.yaml'
DEFAULT_CONFIG_FILE = 'default-config.yaml'
LOG_FILE = 'whispernib.log'
FORMER_LOG_FILE = 'whisperwriter.log'       # until 0.5.0; taken over when the log is opened (#540)
LOG_DIR_NAME = 'logs'
RECORDINGS_DIR_NAME = 'recordings'
RECORDINGS_ENV = 'WHISPER_RECORDINGS_DIR'   # read by transcription and ui.correction_popup
DEV_CONFIG_PATH = os.path.join('src', 'config.yaml')

# src/whispernib/app_paths.py -> the repository root, three levels up
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def is_frozen(frozen=None):
    """True inside a PyInstaller bundle."""
    return bool(getattr(sys, 'frozen', False)) if frozen is None else bool(frozen)


def is_appimage_build(environ=None, frozen=None, platform=None):
    """True in the frozen Linux build (#33), which keeps its data apart from a source install.

    The tests of the frozen Windows build run on Linux with only `frozen` set, or with %APPDATA%:
    neither is this build, which has PyInstaller's sys._MEIPASS and whose AppRun removes the
    variable (so that a Linux user's environment cannot say otherwise)."""
    environ = os.environ if environ is None else environ
    platform = sys.platform if platform is None else platform
    return (is_frozen(frozen) and platform == 'linux' and hasattr(sys, '_MEIPASS')
            and not environ.get('APPDATA'))


def bundle_dir(frozen=None, meipass=None):
    """Read-only resources (assets, schema, default config): _MEIPASS, or the repo root."""
    if is_frozen(frozen):
        return meipass or getattr(sys, '_MEIPASS', None) or os.path.dirname(sys.executable)
    return _REPO_ROOT


def install_dir(frozen=None, executable=None):
    """The directory holding the executable (frozen), or the repo root (development)."""
    if is_frozen(frozen):
        return os.path.dirname(os.path.abspath(executable or sys.executable))
    return _REPO_ROOT


PORTABLE_VARIANT = 'portable'   # what models/variant.txt says in the portable package (ci.py portable-zip)


def variant_mark(folder):
    """What models/variant.txt under the install folder `folder` says, or None."""
    try:
        with open(os.path.join(folder, 'models', 'variant.txt'), encoding='utf-8-sig') as f:
            return f.read().strip()
    except OSError:
        return None


def is_portable(frozen=None, executable=None):
    """Whether this program is the unzipped portable package (#475): no installer put it where it is, and
    its folder can be moved or deleted. A folder that says nothing is not taken for it."""
    return is_frozen(frozen) and variant_mark(install_dir(frozen, executable)) == PORTABLE_VARIANT


def _has_content(folder, markers):
    """Whether `folder` holds any of `markers` (names of files or sub-folders). Only looks."""
    return any(os.path.exists(os.path.join(folder, name)) for name in markers)


def app_dir_candidates(base, markers):
    """
    The folders the app may use under `base` (%APPDATA%, %LOCALAPPDATA%, ~/.config, ~/.cache),
    the one in use FIRST. The single place that decides (#44, Q4):

    - the legacy folder, when it exists and holds any of `markers` -> it, then the new one;
    - otherwise the new folder, then the legacy one (where the two names differ).

    A pure look at the disk: nothing is created, moved or removed, and the answer is the same
    however often it is asked. When both folders have content the legacy one wins and the other
    is still listed, so a reader (the models search, the update result) can look in both.
    """
    legacy = os.path.join(base, LEGACY_APP_DIR_NAME)
    new = os.path.join(base, NEW_APP_DIR_NAME)
    if legacy == new:
        return [legacy]
    return [legacy, new] if _has_content(legacy, markers) else [new, legacy]


def app_dir(base, markers):
    """The folder in use under `base`: app_dir_candidates()[0]."""
    return app_dir_candidates(base, markers)[0]


# What makes a folder "has content" on each side (Q4): config / recordings / logs under
# %APPDATA%, models / updates under %LOCALAPPDATA%.
USER_DATA_MARKERS = (CONFIG_FILE, RECORDINGS_DIR_NAME, LOG_DIR_NAME)
LOCAL_DATA_MARKERS = ('models', 'updates')


def _user_data_base(environ):
    return environ.get('APPDATA') or os.path.join(os.path.expanduser('~'), '.config')


def user_data_dir_candidates(environ=None):
    """The per-user data folders, the one in use first (see app_dir_candidates())."""
    environ = os.environ if environ is None else environ
    if is_appimage_build(environ):
        base = environ.get('XDG_CONFIG_HOME') or ''
        if not os.path.isabs(base):     # unset, or relative, which the XDG specification ignores
            base = os.path.join(os.path.expanduser('~'), '.config')
        return [os.path.join(base, APPIMAGE_DIR_NAME)]
    return app_dir_candidates(_user_data_base(environ), USER_DATA_MARKERS)


def user_data_dir(environ=None):
    """%APPDATA%\\WhisperWriter; ~/.config/WhisperWriter where APPDATA is unset (the new name
    instead where only that exists, app_dir_candidates())."""
    return user_data_dir_candidates(environ)[0]


def local_data_dir_candidates(base):
    """The folders under the machine-local `base` (%LOCALAPPDATA%; on Linux the user data base
    or ~/.cache), models / updates side, the one in use first. Chosen on its own, apart from
    the %APPDATA% side (A14)."""
    return app_dir_candidates(base, LOCAL_DATA_MARKERS)


PROFILES_DIR_ENV = 'WHISPERWRITER_PROFILES_DIR'
PROFILES_DIR_NAME = 'profiles'


def user_profiles_dir(environ=None, platform=None):
    """The folder of the user's own profiles (#43), searched before the repository's profiles/.

    $WHISPERWRITER_PROFILES_DIR (``~`` expanded) on every platform when set and not blank;
    otherwise %APPDATA%\\WhisperWriter\\profiles on Windows (next to config.yaml there) and
    ${XDG_CONFIG_HOME:-~/.config}/whisperwriter/profiles elsewhere (next to the
    ~/.config/whisperwriter/profile selection file). Never created here: a missing folder is
    simply skipped by the lookup."""
    environ = os.environ if environ is None else environ
    platform = sys.platform if platform is None else platform
    explicit = (environ.get(PROFILES_DIR_ENV) or '').strip()
    if explicit:
        return os.path.expanduser(explicit)
    if platform.startswith('win'):
        base = environ.get('APPDATA') or os.path.join(os.path.expanduser('~'), 'AppData', 'Roaming')
        return os.path.join(app_dir(base, USER_DATA_MARKERS), PROFILES_DIR_NAME)
    if is_appimage_build(environ, platform=platform):
        return os.path.join(user_data_dir(environ), PROFILES_DIR_NAME)
    base = environ.get('XDG_CONFIG_HOME') or os.path.join(os.path.expanduser('~'), '.config')
    return os.path.join(base, 'whisperwriter', PROFILES_DIR_NAME)


LOAD_TIMES_FILE = 'load-times.json'


def load_times_path(environ=None):
    """How long each model took to load last time (load_times.py): a small JSON next to the
    config, in the per-user data dir -- not in config.yaml, which holds settings only."""
    return os.path.join(user_data_dir(environ), LOAD_TIMES_FILE)


DAILY_STATS_FILE = 'daily-stats.json'


def daily_stats_path(environ=None):
    """The per-day dictation counters (daily_stats.py): counts only, kept for good, in the
    per-user data dir -- not in the recordings folder, which is rotated."""
    return os.path.join(user_data_dir(environ), DAILY_STATS_FILE)


TOKEN_RATE_FILE = 'token-rate.bin'


def token_rate_path(environ=None):
    """The ring of output token rates behind the status page's chart (token_rate.py, #27): a
    small binary file in the per-user data dir -- not in config.yaml, not in the rotated
    recordings folder."""
    return os.path.join(user_data_dir(environ), TOKEN_RATE_FILE)


UI_STATE_FILE = 'ui-state.json'


def ui_state_path(environ=None):
    """What the user last chose in the windows (#73: the status page's heatmap metric): a small
    JSON in the per-user data dir, like the correction popup's position -- not in config.yaml,
    which holds settings only (no schema, no export, no upgrade step)."""
    return os.path.join(user_data_dir(environ), UI_STATE_FILE)


MODEL_DIGESTS_FILE = 'model-digests.json'


def model_digests_path(environ=None):
    """The SHA-256 of each model file already hashed or downloaded, by path, size and
    modification time (models.DigestCache, #233): a small JSON in the per-user data dir, so an
    unchanged model is not hashed again after a restart."""
    return os.path.join(user_data_dir(environ), MODEL_DIGESTS_FILE)


MODEL_USE_FILE = 'model-use.json'


def model_use_path(environ=None):
    """The day on which an engine was last started with each model file, and which files the user
    keeps (model_use.py, #309): a small JSON in the per-user data dir. It has the names of our own
    models only, never a path."""
    return os.path.join(user_data_dir(environ), MODEL_USE_FILE)


RELEASE_CACHE_FILE = 'release-cache.json'


def release_cache_path(environ=None):
    """The models releases and their SHA256SUMS.txt as last fetched, with their ETags
    (updater.ResponseCache, #233): the model list asks GitHub only whether they changed, and
    still has them without a network."""
    return os.path.join(user_data_dir(environ), RELEASE_CACHE_FILE)


ERROR_LOG_FILE = 'recent-errors.json'


def error_log_path(environ=None):
    """The last 50 failures behind the diagnostics page's 「最近的錯誤」 (error_log.py, #69): a
    small JSON in the per-user data dir, so it survives a restart -- not in the log folder
    (which is rotated and may be turned off) and not in config.yaml."""
    return os.path.join(user_data_dir(environ), ERROR_LOG_FILE)


PERSONAL_DICTIONARY_FILE = 'personal-dictionary.json'


def personal_dictionary_path(environ=None):
    """The words the user added or excluded by hand (personal_dictionary.py, #224): a small
    JSON in the per-user data dir -- not in config.yaml, so the settings export has none of them."""
    return os.path.join(user_data_dir(environ), PERSONAL_DICTIONARY_FILE)


_UNSET = object()
# Folders the configuration chose (misc.recordings_dir / misc.log_dir), set once at start by
# configure(); None means the default. A change takes effect at the next start (saving the
# settings restarts the app).
_configured = {'recordings_dir': None, 'log_dir': None}


def configure(recordings_dir=None, log_dir=None):
    """Remember the configured folders (None = default). Called once the config is loaded."""
    _configured['recordings_dir'] = recordings_dir or None
    _configured['log_dir'] = log_dir or None


def default_log_dir(environ=None):
    """
    %APPDATA%\\WhisperWriter\\logs (whisper-server.log and its rotated copies);
    ~/.config/WhisperWriter/logs where APPDATA is unset, i.e. on Linux, where the app has
    no other log directory (its console output goes to the systemd journal).
    """
    return os.path.join(user_data_dir(environ), LOG_DIR_NAME)


def log_dir(environ=None, configured=_UNSET):
    """The log folder: misc.log_dir when set, else default_log_dir(). `configured` defaults
    to what configure() was given."""
    if configured is _UNSET:
        configured = _configured['log_dir']
    return configured or default_log_dir(environ)


def app_log_path(environ=None):
    """The log of the installed program, its sys.stdout and sys.stderr: beside config.yaml.

    Never in log_dir() (#540). This file can hold dictated text (misc.print_to_terminal), and
    log_dir() is the folder that the program's notifications and the guides ask people to send;
    tests/test_log_folder.py. It could not follow misc.log_dir either: it is opened before the
    settings are read."""
    return os.path.join(user_data_dir(environ), LOG_FILE)


def former_app_log_path(environ=None):
    """The same log up to 0.5.0. This version writes it only while its files cannot be renamed."""
    return os.path.join(user_data_dir(environ), FORMER_LOG_FILE)


def default_recordings_dir(environ=None, frozen=None):
    """%APPDATA%\\WhisperWriter\\recordings in the frozen build, <repo>/recordings otherwise."""
    if is_frozen(frozen):
        return os.path.join(user_data_dir(environ), RECORDINGS_DIR_NAME)
    return os.path.join(_REPO_ROOT, RECORDINGS_DIR_NAME)


def recordings_dir_source(configured=_UNSET, environ=None):
    """Which rule decides the recordings folder: 'env' (WHISPER_RECORDINGS_DIR), 'config'
    (misc.recordings_dir) or 'default'."""
    environ = os.environ if environ is None else environ
    if configured is _UNSET:
        configured = _configured['recordings_dir']
    if environ.get(RECORDINGS_ENV):
        return 'env'
    return 'config' if configured else 'default'


def recordings_dir(configured=_UNSET, environ=None, frozen=None):
    """The recordings folder: WHISPER_RECORDINGS_DIR > misc.recordings_dir > the default.
    Changing it does not move recordings already saved in the old folder."""
    environ = os.environ if environ is None else environ
    if configured is _UNSET:
        configured = _configured['recordings_dir']
    source = recordings_dir_source(configured, environ)
    if source == 'env':
        return environ[RECORDINGS_ENV]
    if source == 'config':
        return configured
    return default_recordings_dir(environ, frozen)


def user_config_path(frozen=None, environ=None):
    """
    The config file ConfigManager reads and the settings window writes.

    Development: the relative src/config.yaml, exactly as before (the process runs from the
    repo root). Frozen: %APPDATA%\\WhisperWriter\\config.yaml, because the install dir is
    not the place for per-user, writable state.
    """
    if is_frozen(frozen):
        return os.path.join(user_data_dir(environ), CONFIG_FILE)
    return DEV_CONFIG_PATH


def resolve_install_path(path, frozen=None, executable=None):
    """
    Resolve a configured file path: ~ and %VAR%/$VAR are expanded, and a relative result
    is taken relative to install_dir(). None or '' is returned unchanged.
    """
    if not path:
        return path
    path = os.path.expanduser(os.path.expandvars(path))
    if os.path.isabs(path):
        return path
    return os.path.normpath(os.path.join(install_dir(frozen, executable), path))


def folder_problem(path):
    """Why a configured folder cannot be used (interface language), or None. A folder that does
    not exist yet is fine when it can be created (it is created on first use)."""
    if not path:
        return None
    from whispernib.i18n import translate    # lazily: this module runs before anything imports Qt
    path = os.path.expanduser(os.path.expandvars(path))
    if os.path.exists(path):
        if not os.path.isdir(path):
            return translate('app_paths', 'This is not a folder')
        if not os.access(path, os.W_OK):
            return translate('app_paths', 'No permission to write to this folder')
        return None
    parent = os.path.dirname(os.path.abspath(path))
    while parent and not os.path.exists(parent):
        up = os.path.dirname(parent)
        if up == parent:
            break
        parent = up
    if not os.access(parent, os.W_OK):
        return translate('app_paths',
                         'The folder does not exist and cannot be created (no write permission)')
    return None


def file_problem(path):
    """Why a configured file cannot be used (interface language), or None."""
    if not path:
        return None
    from whispernib.i18n import translate
    resolved = resolve_install_path(path)
    if not os.path.isfile(resolved):
        from whispernib import models
        if models.is_default_path(path) and models.resolve_model(path).path is not None:
            return None      # #158: the shipped default is "not set", and a model is in use
        return translate('app_paths', 'File not found')
    return None


def seed_user_config(config_path, default_path):
    """
    Copy the bundled default config to `config_path` if no config exists there yet.

    Never overwrites: an existing file is the user's, edited or not.

    Returns:
        bool: True if the file was created now.
    """
    if os.path.exists(config_path):
        return False
    os.makedirs(os.path.dirname(config_path) or '.', exist_ok=True)
    shutil.copyfile(default_path, config_path)
    return True


def prepare_frozen_environment():
    """
    Set up a frozen run before anything reads config or assets; a no-op in development.

    - stdout/stderr go to %APPDATA%\\WhisperWriter\\whispernib.log when the windowed
      executable has none (print() would otherwise vanish, and a traceback with it); the file is
      rotated at 2 MB with two old ones, and takes in the files of its former name (rotating_log);
    - the working directory becomes the bundle dir, so the relative 'assets/...' paths
      used throughout the UI resolve;
    - recordings go to %APPDATA%\\WhisperWriter\\recordings by default (recordings_dir());
    - the user config is seeded from the bundled default-config.yaml on first run.

    Returns:
        dict | None: the paths in use (frozen), or None (development).
    """
    if not is_frozen():
        return None
    data = user_data_dir()
    os.makedirs(data, exist_ok=True)
    if sys.stdout is None or sys.stderr is None:
        # one stream for both, kept small (#310); imported here: only a windowed build needs it
        from whispernib.rotating_log import RotatingTextLog
        log = RotatingTextLog(app_log_path(), former=former_app_log_path())
        if sys.stdout is None:
            sys.stdout = log
        if sys.stderr is None:
            sys.stderr = log
    os.chdir(bundle_dir())
    if sys.platform == 'linux':
        # #33, the AppImage: xdg-open and the like must not load the bundle's libraries, nor keep
        # the image mounted after this program ended
        from whispernib import appimage
        appimage.clean_child_environment(bundle_dir(), os.environ)
        appimage.close_files_in_children()
        # which file this is, while it still surely is: the updater replaces that one and no other
        appimage.remember_running_file(sys.executable, os.environ)
    # Recordings: no WHISPER_RECORDINGS_DIR is pre-set any more (rc.4), since it would hide
    # misc.recordings_dir; recordings_dir() resolves the same %APPDATA% default itself.
    config = user_config_path()
    seeded = seed_user_config(config, os.path.join(bundle_dir(), DEFAULT_CONFIG_FILE))
    if seeded:
        print(f'First run: wrote the default configuration to {config}')
    return {'config': config, 'data': data, 'seeded': seeded}
