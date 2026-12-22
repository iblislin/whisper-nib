# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The whisper.cpp files the program ships with, for a configured path that points nowhere (#252).

`model_options.whispercpp.server_path` and `vad_model_path` are hidden settings. A hand-written
absolute path goes stale when the install folder changes its name, and VAD was then off with
nothing to see. So, for a path that is set and does not exist while the shipped file does:

- the shipped file is used (`used`, read by the backend and the Diagnostics page);
- `repair`, once at start-up, writes the shipped default back through ConfigManager, so it
  happens once. A file that cannot be written changes nothing about which file is used.

A path that exists is never changed, and without the shipped file (a development checkout, a
system whisper-server) nothing is written. Where neither file exists, `notice_due` names the
setting once per missing path (ui-state.json, like model_notice.py).
"""
import os

from whisperwriter import app_paths
from whisperwriter import model_notice
from whisperwriter import models

# setting key under model_options.whispercpp -> the shipped defaults, relative to the install
# folder (the Windows MSI's server, then the AppImage's)
SHIPPED = {
    'server_path': ('whisper.cpp/whisper-server.exe', 'whisper.cpp/whisper-server'),
    'vad_model_path': ('models/' + models.VAD_FILE,),
}
STATE_KEY = 'missing_file_notice_shown'

# the keys `repair` found stale in this run (the Diagnostics page says so)
repaired = set()


def shipped(key, frozen=None, executable=None):
    """The shipped default of `key` as the configuration writes it (relative), or None when
    this install has no such file."""
    for relative in SHIPPED[key]:
        if os.path.isfile(app_paths.resolve_install_path(relative, frozen, executable)):
            return relative
    return None


def fallback(key, configured, frozen=None, executable=None):
    """The shipped file (resolved) that stands in for `configured`, or None: only for a path
    that is set, does not exist, and has a shipped file."""
    if not configured or os.path.exists(
            app_paths.resolve_install_path(configured, frozen, executable)):
        return None
    relative = shipped(key, frozen, executable)
    return relative and app_paths.resolve_install_path(relative, frozen, executable)


def used(key, configured, frozen=None, executable=None):
    """The path the program uses for the setting `key` (resolved); None or '' stays."""
    return (fallback(key, configured, frozen, executable)
            or app_paths.resolve_install_path(configured, frozen, executable))


def offer(key, configured, frozen=None, executable=None):
    """Whether 「use the shipped file」 would change anything: there is one, and the setting
    names another file or none."""
    relative = shipped(key, frozen, executable)
    if relative is None:
        return False
    if not configured:
        return True

    def real(path):
        return os.path.normcase(os.path.abspath(
            app_paths.resolve_install_path(path, frozen, executable)))
    return real(configured) != real(relative)


def use(key, automatic=False):
    """Set `key` to its shipped default and save the configuration. `automatic` (start-up)
    leaves alone a file that does not exist yet or still has upgrade questions to ask: saving
    would answer them. A failed save is printed; the value holds for this run."""
    from whisperwriter.utils import ConfigManager
    relative = shipped(key)
    if relative is None:
        return
    keys = ('model_options', 'whispercpp', key)
    ConfigManager.set_config_value(relative, *keys)
    if automatic:
        instance = ConfigManager._require()
        # a profile's value is not in the file: there is nothing to write there
        if (not ConfigManager.config_file_exists() or instance.pending_questions
                or keys in instance._profile_undo):
            return
    try:
        ConfigManager.save_config()
    except Exception as error:  # noqa: BLE001 -- the shipped file is used all the same
        print(f'whisper.cpp: the configuration could not be saved: {type(error).__name__}')


def repair():
    """Once, at start-up: every whisper.cpp path that points nowhere gets the shipped default."""
    from whisperwriter.utils import ConfigManager
    section = ConfigManager.get_config_section('model_options', 'whispercpp') or {}
    for key in SHIPPED:
        configured = section.get(key)
        if fallback(key, configured) is None:
            continue
        # the log names the file, not the folder
        name = os.path.basename(configured.replace('\\', '/'))
        print(f'whisper.cpp: {key}: {name} not found; using the shipped file.')
        repaired.add(key)
        use(key, automatic=True)


def notice_due(model_options, environ=None):
    """The setting keys to tell the user about now: the engine needs the file, the configured
    one does not exist, there is no shipped one, and this path was not reported before. They
    are recorded as reported."""
    options = model_options or {}
    local = options.get('local') or {}
    if options.get('use_api') or local.get('backend') != 'whispercpp':
        return []
    section = options.get('whispercpp') or {}
    state = model_notice.load_state(environ, STATE_KEY)
    due = []
    for key in SHIPPED:
        configured = section.get(key)
        if not configured or (key == 'vad_model_path' and not local.get('vad_filter')):
            continue
        path = app_paths.resolve_install_path(configured)
        if os.path.exists(path) or shipped(key) is not None:
            continue
        what = f'{key}={path}'
        if what not in state:
            model_notice.dismiss(what, environ, STATE_KEY)
            due.append(key)
    return due
