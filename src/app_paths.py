# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Where the app's files live: the development checkout, or a frozen (PyInstaller) install.

The development layout is unchanged: the user config is the relative path src/config.yaml
and the process runs from the repository root, as bin/whisperwriter and the Windows
launchers arrange. In the frozen Windows build (docs/windows-msi.md):

    <install dir>\\WhisperWriter.exe        sys.executable; read-only by convention
    <install dir>\\_internal\\              sys._MEIPASS: Python, Qt, assets, schema,
                                            default-config.yaml
    <install dir>\\whisper.cpp\\            whisper-server.exe and its DLLs
    <install dir>\\models\\                 ggml model, Silero VAD model, variant.txt
    %APPDATA%\\WhisperWriter\\              per-user and writable: config.yaml (seeded
                                            from default-config.yaml on first run),
                                            whisperwriter.log, recordings\\,
                                            logs\\whisper-server.log

Relative paths in model_options.whispercpp are resolved against the install dir, so the
shipped default config does not depend on where the MSI put the app.

Everything here is a pure function of its arguments or of sys/os.environ, so the
resolution rules are testable on Linux by passing `frozen`, `executable`, `meipass` and
`environ` explicitly.
"""
import os
import shutil
import sys

APP_DIR_NAME = 'WhisperWriter'
CONFIG_FILE = 'config.yaml'
DEFAULT_CONFIG_FILE = 'default-config.yaml'
LOG_FILE = 'whisperwriter.log'
LOG_DIR_NAME = 'logs'
RECORDINGS_ENV = 'WHISPER_RECORDINGS_DIR'   # read by transcription and ui.correction_popup
DEV_CONFIG_PATH = os.path.join('src', 'config.yaml')

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def is_frozen(frozen=None):
    """True inside a PyInstaller bundle."""
    return bool(getattr(sys, 'frozen', False)) if frozen is None else bool(frozen)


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


def user_data_dir(environ=None):
    """%APPDATA%\\WhisperWriter; ~/.config/WhisperWriter where APPDATA is unset."""
    environ = os.environ if environ is None else environ
    base = environ.get('APPDATA') or os.path.join(os.path.expanduser('~'), '.config')
    return os.path.join(base, APP_DIR_NAME)


def log_dir(environ=None):
    """
    %APPDATA%\\WhisperWriter\\logs (whisper-server.log and its rotated copies);
    ~/.config/WhisperWriter/logs where APPDATA is unset, i.e. on Linux, where the app has
    no other log directory (its console output goes to the systemd journal).
    """
    return os.path.join(user_data_dir(environ), LOG_DIR_NAME)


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

    - stdout/stderr go to %APPDATA%\\WhisperWriter\\whisperwriter.log when the windowed
      executable has none (print() would otherwise vanish, and a traceback with it);
    - the working directory becomes the bundle dir, so the relative 'assets/...' paths
      used throughout the UI resolve;
    - recordings go to %APPDATA%\\WhisperWriter\\recordings unless WHISPER_RECORDINGS_DIR
      is already set;
    - the user config is seeded from the bundled default-config.yaml on first run.

    Returns:
        dict | None: the paths in use (frozen), or None (development).
    """
    if not is_frozen():
        return None
    data = user_data_dir()
    os.makedirs(data, exist_ok=True)
    if sys.stdout is None or sys.stderr is None:
        log = open(os.path.join(data, LOG_FILE), 'a', encoding='utf-8', buffering=1)
        if sys.stdout is None:
            sys.stdout = log
        if sys.stderr is None:
            sys.stderr = log
    os.chdir(bundle_dir())
    os.environ.setdefault(RECORDINGS_ENV, os.path.join(data, 'recordings'))
    config = user_config_path()
    seeded = seed_user_config(config, os.path.join(bundle_dir(), DEFAULT_CONFIG_FILE))
    if seeded:
        print(f'First run: wrote the default configuration to {config}')
    return {'config': config, 'data': data, 'seeded': seeded}
