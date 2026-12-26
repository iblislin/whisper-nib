# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The whisper.cpp files the program ships with, for a configured path that points nowhere (#252).

`model_options.whispercpp.server_path` and `vad_model_path` are hidden settings. A hand-written
absolute path goes stale when the install folder changes its name, and VAD was then off with
nothing to see. So, for a path that is set and is not there while the shipped file is:

- the shipped file is used for this run (`used`, read by the backend and the Diagnostics page);
- `repair`, once at start-up, writes the shipped default back ONLY for a path that names a
  shipped file in an install folder of this program (`in_our_folder`). Any other path may be the
  user's own on a drive or share that is late, so the configuration keeps it.

A path that exists is not changed, with one exception: the VAD file that an earlier version shipped,
still lying beside the present one (a portable zip unpacked over an older one), gives way to it
(`left_over`, #306). To keep an older VAD model, put it in another folder. Without the shipped file
(a development checkout, a system whisper-server) nothing is written. Where neither file exists,
`notice_due` names the setting once per missing path (ui-state.json, like model_notice.py).

A source install on Linux ships nothing. There, what `tools/build-whispercpp-fork.sh` left in its
default place stands in (`built`, #272), for a server_path that is not set as well; the
configuration is never changed for it.

A configured path may be on a share that does not answer, so `is_there` never waits long.
"""
import fnmatch
import ntpath
import os
import sys
import threading

from whisperwriter import app_paths
from whisperwriter import model_notice
from whisperwriter import models

# setting key under model_options.whispercpp -> the shipped defaults, relative to the install
# folder (the Windows MSI's server, then the AppImage's)
SHIPPED = {
    'server_path': ('whisper.cpp/whisper-server.exe', 'whisper.cpp/whisper-server'),
    'vad_model_path': ('models/' + models.VAD_FILE,),
}
# the same as folder and file name patterns, an older round of the VAD model included
SHIPPED_PATTERNS = {
    'server_path': ('whisper.cpp', ('whisper-server.exe', 'whisper-server')),
    'vad_model_path': ('models', ('ggml-silero-*.bin',)),
}
# every name an install folder of this program has had: the MSI's (WhisperWriter-zhTW, then
# WhisperNib), the source install's and the product's earlier names, the AppImage's
INSTALL_FOLDER_NAMES = ('whispernib', 'whisperwriter', 'whisperwriter zh-tw', 'whisperwriter-zhtw')
STATE_KEY = 'missing_file_notice_shown'
PROBE_WAIT_S = 0.5

# the keys `repair` wrote back in this run (the Diagnostics page says so)
repaired = set()

_probe_lock = threading.Lock()
_probes = {}        # key -> the thread looking
_answers = {}       # key -> its last answer
_silent = set()     # keys that once did not answer in time: nobody waits for them again


def _below_install_folder(path):
    install = os.path.normcase(os.path.abspath(app_paths.install_dir()))
    return os.path.normcase(os.path.abspath(path)).startswith(os.path.join(install, ''))


def is_there(path, check=None):
    """check(path) (os.path.exists), or None while there is no answer. Only False means the
    file is not there: a sleeping disk or a busy computer answers late, so never read None as
    missing. A file of this install is looked at directly. Any other look runs on a thread of
    its own and is waited for PROBE_WAIT_S, once: a share that does not answer can take a
    minute."""
    check = check or os.path.exists
    if _below_install_folder(path):
        return check(path)
    key = (check.__name__, path)

    def look():
        answer = check(path)
        with _probe_lock:
            _answers[key] = answer

    with _probe_lock:
        thread = _probes.get(key)
        if thread is None or not thread.is_alive():
            thread = _probes[key] = threading.Thread(target=look, daemon=True)
            thread.start()
        wait = 0 if key in _silent else PROBE_WAIT_S
    thread.join(wait)
    with _probe_lock:
        if thread.is_alive():
            _silent.add(key)
        return _answers.get(key)


def shipped(key, frozen=None, executable=None):
    """The shipped default of `key` as the configuration writes it (relative), or None when
    this install has no such file."""
    for relative in SHIPPED[key]:
        if os.path.isfile(app_paths.resolve_install_path(relative, frozen, executable)):
            return relative
    return None


def built(key, environ=None):
    """The file of `key` in the default place of tools/build-whispercpp-fork.sh (the same line is
    in that script), or None. That script is for Linux only."""
    if not sys.platform.startswith('linux'):
        return None
    environ = os.environ if environ is None else environ
    data = environ.get('XDG_DATA_HOME') or os.path.join(os.path.expanduser('~'), '.local', 'share')
    path = os.path.join(data, 'whispernib', 'whisper.cpp-fork', SHIPPED[key][-1])
    needs = os.X_OK if key == 'server_path' else os.R_OK
    return path if os.path.isfile(path) and os.access(path, needs) else None


def fallback(key, configured, frozen=None, executable=None):
    """The shipped or built file (resolved) that stands in for `configured`, or None: only for a
    path that is not there (or does not answer). A path that is not set gets one for the server,
    without which nothing runs; no VAD model set means no VAD."""
    if configured:
        if is_there(app_paths.resolve_install_path(configured, frozen, executable)):
            return None
    elif key != 'server_path':
        return None
    relative = shipped(key, frozen, executable)
    if relative:
        return app_paths.resolve_install_path(relative, frozen, executable)
    return built(key)


def used(key, configured, frozen=None, executable=None):
    """The path the program uses for the setting `key` (resolved); None or '' stays."""
    return (fallback(key, configured, frozen, executable)
            or app_paths.resolve_install_path(configured, frozen, executable))


def in_our_folder(key, configured):
    """Whether `configured` names a shipped file of `key` below an install folder of this
    program, an old one (by its name) or the present one. Never for a network (UNC) path, nor
    on a drive that is not there."""
    path = os.path.expanduser(os.path.expandvars(configured))
    if not (ntpath.isabs(path) or os.path.isabs(path)):
        path = app_paths.resolve_install_path(path)
    if path.startswith(('\\\\', '//')):
        return False
    drive = ntpath.splitdrive(path)[0]
    if drive and not is_there(drive + '\\'):
        return False

    def parts(text):
        return [part.casefold() for part in text.replace('\\', '/').split('/') if part]

    folder, names = SHIPPED_PATTERNS[key]
    found = parts(path)
    if len(found) < 3 or found[-2] != folder \
            or not any(fnmatch.fnmatchcase(found[-1], name) for name in names):
        return False
    return found[-3] in INSTALL_FOLDER_NAMES or found[:-2] == parts(app_paths.install_dir())


def left_over(key, configured):
    """Whether `configured` names the VAD file of an earlier version in the present install folder,
    beside the shipped one. In any other folder it is a file that somebody chose."""
    relative = shipped(key)
    if key != 'vad_model_path' or relative is None:
        return False
    present = app_paths.resolve_install_path(relative)

    def real(path):
        return os.path.normcase(os.path.abspath(path))
    return real(app_paths.resolve_install_path(configured)) in {
        real(os.path.join(os.path.dirname(present), name)) for name in models.EARLIER_VAD_FILES}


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
    """Once, at start-up: a path into an install folder of this program that is certainly gone
    gets the shipped default, and so does the VAD file an earlier version left here (`left_over`).
    Every other missing path is only stood in for (`used`)."""
    from whisperwriter.utils import ConfigManager
    section = ConfigManager.get_config_section('model_options', 'whispercpp') or {}
    for key in SHIPPED:
        configured = section.get(key)
        if not configured or shipped(key) is None:
            continue
        # the log names the file, not the folder
        name = os.path.basename(configured.replace('\\', '/'))
        # no answer (None) is not "gone"
        if is_there(app_paths.resolve_install_path(configured)) is not False:
            if left_over(key, configured):
                print(f'whisper.cpp: {key}: {name} is of an earlier version; using the shipped file.')
                use(key, automatic=True)
            continue
        print(f'whisper.cpp: {key}: {name} not found; using the shipped file.')
        if in_our_folder(key, configured):
            repaired.add(key)
            use(key, automatic=True)


def missing(model_options):
    """The setting keys whose file the engine needs and cannot have: the configured one is not
    there (or, for the server, not set) and nothing stands in."""
    options = model_options or {}
    local = options.get('local') or {}
    if options.get('use_api') or local.get('backend') != 'whispercpp':
        return []
    section = options.get('whispercpp') or {}
    out = []
    for key in SHIPPED:
        configured = section.get(key)
        if key == 'vad_model_path' and not (configured and local.get('vad_filter')):
            continue
        there = is_there(app_paths.resolve_install_path(configured)) if configured else False
        if there is False and fallback(key, configured) is None:
            out.append(key)
    return out


def notice_due(model_options, environ=None):
    """The setting keys to tell the user about now: `missing` ones whose path was not reported
    before; they are recorded as reported. None at all while the server is missing: the engine
    cannot load then, and its failure notice says it (main._notify_engine_failure)."""
    keys = missing(model_options)
    if 'server_path' in keys:
        return []
    section = (model_options or {}).get('whispercpp') or {}
    state = model_notice.load_state(environ, STATE_KEY)
    due = []
    for key in keys:
        what = f'{key}={app_paths.resolve_install_path(section[key])}'
        if what not in state:
            model_notice.dismiss(what, environ, STATE_KEY)
            due.append(key)
    return due
