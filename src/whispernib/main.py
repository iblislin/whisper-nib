# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
WhisperWriter's entry point: the Qt application object and the glue between its parts.

Written clean-room in rc.8 from the behavioural specification in docs/rewrite-specs/main.md,
without reading the file it replaces (see docs/rewrite-ledger-main.md).

`WhisperWriterApp` builds every component (key listener, typing worker, REC label, correction
popup, transcription engine, tray, updater, model download), wires them to one another and then
reacts to events: an activation chord starts or stops a recording, a finished recording is typed
out, the settings window reports applied changes, a client on the local socket asks for the
correction popup. Run as a script it also offers two headless modes for CI, `--selftest` and
`--update-check`.

Several methods are borrowed by tests and tools that build a bare object with
`WhisperWriterApp.__new__`, so each one depends on as few attributes as it can and reaches its
sibling methods through `self`.
"""
import copy
import faulthandler
import functools
import os
import re
import signal
import sys
import threading
import time
from collections.abc import Mapping

# The reference point of the start-up timing lines (log_startup_phase): taken before Qt and the
# rest of the program are imported, so the first line shows what importing them cost (#50).
_PROCESS_START = time.monotonic()

# A diagnostic for a hung service: `kill -USR1 <pid>` prints every thread's stack to stderr and
# the process carries on. Windows has no such signal.
if hasattr(signal, 'SIGUSR1'):
    faulthandler.register(signal.SIGUSR1, all_threads=True)

# One WhisperWriter per user (docs/single-instance-design.md), claimed BEFORE the imports below
# (#57): they are almost all of a launch's start-up time (3.9 s on Windows), and a second launch
# that only wakes the running one needs none of them. single_instance imports the standard
# library and correction_ipc, plus QtCore and QtNetwork only while it waits for a primary. The
# claim also comes before prepare_frozen_environment(): seeding config.yaml and opening the log
# are first-run writes that only the primary may make. None when this module is imported, and for
# the headless modes and a --replay guest, which never take the lock (the __main__ block).
from whispernib import single_instance  # noqa: E402

_CLAIM = single_instance.claim_at_entry(sys.argv[1:]) if __name__ == '__main__' else None
if _CLAIM in (single_instance.WOKE, single_instance.WAITING):
    # WOKE: the running copy came to the front. WAITING (#137): the copy is still starting and
    # another second launch already waits for it, and brings it to the front. Either way nothing
    # was loaded or written.
    sys.exit(0)

# The start-up priority guard (#100): a launch below normal priority (Task Scheduler starts a task at
# BelowNormal by default, and a child inherits its parent's class) is lifted to normal here, before
# any heavy import and before whisper-server exists. Its INFO line is printed once the log is open.
from whispernib import process_priority  # noqa: E402
_PRIORITY_NOTE = process_priority.raise_startup_priority() if __name__ == '__main__' else None

from PySide6.QtCore import (  # noqa: E402
    QEventLoop, QObject, QProcess, Qt, QThread, QTimer, QUrl, Signal, Slot)
from PySide6.QtGui import QDesktopServices, QIcon, QWindow  # noqa: E402
from PySide6.QtNetwork import QLocalServer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from whispernib import api_watch  # noqa: E402
from whispernib import app_logging  # noqa: E402
from whispernib import app_paths  # noqa: E402
from whispernib import click_place  # noqa: E402
from whispernib import config_models  # noqa: E402
from whispernib import credentials  # noqa: E402
from whispernib import daily_stats  # noqa: E402
from whispernib import error_log  # noqa: E402
from whispernib import exit_sign  # noqa: E402
from whispernib import simulate  # noqa: E402
from whispernib import token_rate  # noqa: E402
from whispernib import debug_trace  # noqa: E402
from whispernib import gui_thread  # noqa: E402
from whispernib import tls  # noqa: E402
from whispernib import i18n  # noqa: E402
from whispernib import key_health  # noqa: E402
from whispernib import load_progress  # noqa: E402
from whispernib import load_times  # noqa: E402
from whispernib import model_check  # noqa: E402
from whispernib import mic_noise  # noqa: E402
from whispernib import models  # noqa: E402
from whispernib import idle_queue  # noqa: E402
from whispernib import pace_watch  # noqa: E402
from whispernib import pause_watch  # noqa: E402
from whispernib import record_delete  # noqa: E402
from whispernib import restart_state  # noqa: E402
from whispernib import server_details  # noqa: E402
from whispernib import server_version  # noqa: E402
from whispernib import session_lock  # noqa: E402
from whispernib import shipped_files  # noqa: E402
from whispernib import signal_wakeup  # noqa: E402
from whispernib import sigterm  # noqa: E402
from whispernib import unfinished  # noqa: E402
from whispernib import update_blockers  # noqa: E402
from whispernib import win_cursor  # noqa: E402
from whispernib import win_tray_select  # noqa: E402
from whispernib.wayland import session as wayland_session  # noqa: E402
from whispernib.audio_player import Chime  # noqa: E402
from whispernib.correction_ipc import ipc_name  # noqa: E402
from whispernib.correction_paste import paste_correction  # noqa: E402
from whispernib.i18n import QT_TRANSLATE_NOOP, translate  # noqa: E402
from whispernib.continuous_session import OfSession, SessionBuffer  # noqa: E402
from whispernib.input_simulation import (InputSimulator, PasteNotSent, TakeText, TargetWindowGone,  # noqa: E402
                                         TimeIsOver)
from whispernib.late_transcription import LateTranscriber  # noqa: E402
from whispernib.key_listener import InputEvent, KeyCode, KeyListener, parse_key_names  # noqa: E402
from whispernib.result_thread import ContinuousRecorder, ResultThread  # noqa: E402
from whispernib.ui.widgets.modal import REJECT, Modal  # noqa: E402
from whispernib.transcription import (create_local_model, finish_recordings,  # noqa: E402
                                         opencc_uses_package, warm_opencc)
from whispernib.tray import (CORRECT_LABEL, EXIT_LABEL, OPEN_LOGS_LABEL, SETTINGS_LABEL,  # noqa: E402, F401
                  TRAY_STATES, Tray, message_tooltip, tray_tooltip)
from whispernib.typing_worker import OrderedWorker  # noqa: E402
from whispernib.ui import theme  # noqa: E402
from whispernib.ui.app_window import AppWindow  # noqa: E402
from whispernib.ui import candidate_files_message, correction_panel  # noqa: E402
from whispernib.ui.correction_panel import CorrectionState  # noqa: E402
from whispernib.ui.correction_popup import CorrectionPopup  # noqa: E402
from whispernib.ui.error_toast import ErrorToaster  # noqa: E402
from whispernib.ui import label_style  # noqa: E402
from whispernib.ui.rec_indicator import RecIndicator  # noqa: E402
from whispernib.ui.status_page import ResourceSampler  # noqa: E402
from whispernib.ui.theme import apply_theme  # noqa: E402
from whispernib.ui.widgets.widget_lists import top_level_widgets  # noqa: E402
from whispernib.utils import SAVE_ERRORS, ConfigManager  # noqa: E402
from whispernib.utils import sweep_settings_temp  # noqa: E402

# A second activation this soon after an accepted one is a bouncing pedal, not a new request.
ACTIVATION_GRACE_S = 0.5
# How long a client of the correction socket may stay silent before it is dropped.
IPC_CLIENT_DEADLINE_MS = 2000
# The longest unfinished request line tolerated from such a client.
IPC_MAX_PENDING_BYTES = 64
# What `--record toggle|start|stop` sends (packaging/linux/AppRun, record_command.py).
RECORD_TOGGLE, RECORD_START, RECORD_STOP = 'record-toggle', 'record-start', 'record-stop'
RECORD_REQUESTS = (RECORD_TOGGLE, RECORD_START, RECORD_STOP)
# A toggle this soon after the one before is the key repeating: sway repeats a bound command while
# the key is held, first after 600 ms.
RECORD_REPEAT_S = 0.7

# How long Exit waits for a cancelled transcript job to report (the sentence in flight has to
# finish first), so that its transcript is written as interrupted; after this the exit goes on
# and the store reads such a transcript as interrupted at the next start anyway.
TRANSCRIPT_STOP_WAIT_S = 10.0
# How long the end of the program waits for the labels that are being written (#373). Windows ends a program
# that does not answer for 5 s at the end of the session.
LABELS_END_WAIT_S = 3.0
# #247: how long it waits for recordings that are still being written (normally a few ms)
RECORDINGS_EXIT_WAIT_S = 5.0
# #505: how long it waits for a rebuild of the engine. whisper-server has twice 5 s to end
# (whispercpp_backend.STOP_WAIT_S), normally it needs well under one.
ENGINE_EXIT_WAIT_S = 10.0
# #285: how long it waits for a dictation that it has cancelled. A recording ends within a second; a
# transcription ends when it is done, and nobody waits for a text that is dropped. With the wait above
# below sigterm.LIMIT_S as long as the disk is not slow.
DICTATION_EXIT_WAIT_S = 2.0
# #496: how long finished dictations that still wait for the paste of the one before get at the end, all
# together. From outside it is less: at the end of its session Windows may stop the process at any moment, and
# with SIGTERM everything here has to fit into sigterm.LIMIT_S.
WAITING_PASTE_S = 2.0
WAITING_PASTE_OUTSIDE_S = 1.0
# #528: what a correction on X11 gets on top of that, while its old text is being deleted (8.6 ms for each
# character): an end in the middle would leave half of the old text and nothing of the new one.
CORRECTION_EXIT_WAIT_S = 10.0
CORRECTION_EXIT_WAIT_OUTSIDE_S = 2.5
# So much of all that time is for the paste behind the deletion. A deletion that would take longer goes faster.
PASTE_AFTER_DELETION_S = 1.0
# #296: as DICTATION_EXIT_WAIT_S, for an old recording that is being transcribed. It has been told already, and
# is listed again at the next start: only as long as a text that is there needs to be written.
LATE_EXIT_WAIT_S = 0.3
# #48 A6: how often a long-running app looks again at the app key's expiry (the reminder itself is
# once a local day, key_health.remind_expiry)
KEY_REMINDER_CHECK_MS = 6 * 60 * 60 * 1000

NO_UPDATER_REASON = 'not a frozen build'
# #209: the settings the update controller follows while the program runs
UPDATE_SETTINGS = frozenset({'updates.auto_check', 'updates.channel'})

TRAY_HINT_TITLE = 'WhisperNib'

# English source texts; they are the lookup keys of the translation catalogue (context 'main'),
# so the wording must not drift, and each is translated where it is shown.
TRAY_HINT_MESSAGE = QT_TRANSLATE_NOOP(
    'main', 'WhisperNib is still running in the tray; choose Exit in the tray menu to quit')
LAUNCH_HINT_MESSAGE = QT_TRANSLATE_NOOP(
    'main', 'WhisperNib is running in the tray: press the recording hotkey to dictate. '
            'Click the tray icon or choose "Settings" to open the window; choose Exit to quit.')
ENGINE_RELOADED = QT_TRANSLATE_NOOP('main', 'The transcription engine now follows the new settings.')
ENGINE_FAILED = QT_TRANSLATE_NOOP('main', 'The transcription engine could not be loaded: {error}')
ENGINE_RELOADING = QT_TRANSLATE_NOOP(
    'main', 'The transcription engine is reloading; try again in a moment.')
# The activation chord was pressed while the first engine of this run is still being built (#50).
ENGINE_LOADING = QT_TRANSLATE_NOOP('main', 'The model is loading; please wait.')
# A slow server is still transcribing (#357, `tell_long_wait`).
LONG_WAIT = QT_TRANSLATE_NOOP(
    'main', 'The server is slow, but it is still working. WhisperNib goes on waiting for the text. To '
            'give the text up, press the recording hotkey twice within {seconds} seconds.')
# The hotkey in that time: the first press, and the second one soon after (`_pressed_in_long_wait`).
LONG_WAIT_PRESSED = QT_TRANSLATE_NOOP(
    'main', 'The text of the last dictation is still being made. Press again within {seconds} seconds '
            'to give it up.')
LONG_WAIT_GIVEN_UP = QT_TRANSLATE_NOOP('main', 'Given up: the text of the last dictation will not come.')
LONG_WAIT_NOT_KEPT = QT_TRANSLATE_NOOP(
    'main', 'The recording is then gone too, because recordings are not kept.')
# The same two notices when recordings are kept: the list has the recording then, with its button (#296).
LONG_WAIT_KEPT = QT_TRANSLATE_NOOP(
    'main', 'The recording then stays in the list on the page "Correction". You can press "Transcribe" there '
            'later.')
LONG_WAIT_GIVEN_UP_KEPT = QT_TRANSLATE_NOOP(
    'main', 'Given up. The recording is in the list on the page "Correction". Press "Transcribe" there to get '
            'its text.')
NEW_MODEL_NOT_STARTED = QT_TRANSLATE_NOOP(
    'main', 'The new model was not downloaded (this build cannot download models). Use the model '
            'list in Settings.')
# The REC label's icon for that notice (assets/phosphor).
ENGINE_LOADING_ICON = 'dots-three-circle'
# The REC label's icon for the "the server is older than this app" notice (assets/phosphor).
SERVER_OLDER_ICON = 'warning-circle'
CHIME_FAILED = QT_TRANSLATE_NOOP(
    'main', 'The completion sound cannot be played ({reason}); this is shown once')
API_DEVICE = QT_TRANSLATE_NOOP('main', 'API (a remote server)')
# The offline transcriber (#14): the tray's progress line, the notice when a job ends, and the
# question when an exit would stop a job.
TRANSCRIPT_PROGRESS = QT_TRANSLATE_NOOP('main', 'Transcript: {name} {percent}%')
# While FFmpeg decodes: no percentage, or the tray would count to 100 % twice (decode, then transcribe)
TRANSCRIPT_DECODING = QT_TRANSLATE_NOOP('main', 'Transcript: {name} (reading audio)')
TRANSCRIPT_DONE = QT_TRANSLATE_NOOP('main', 'Transcript finished: {name}')
TRANSCRIPT_FAILED = QT_TRANSLATE_NOOP('main', 'Transcript failed: {name} ({reason})')
TRANSCRIPT_EXIT_TITLE = QT_TRANSLATE_NOOP('main', 'Transcript in progress')
TRANSCRIPT_EXIT_TEXT = QT_TRANSLATE_NOOP(
    'main', 'A transcript is still being made. Cancel it and exit?')
TRANSCRIPT_EXIT_CANCEL = QT_TRANSLATE_NOOP('main', 'Cancel transcribing and exit')
TRANSCRIPT_EXIT_KEEP = QT_TRANSLATE_NOOP('main', 'Keep transcribing')
# #376: the same while the sound of a window is recorded
RECORDING_EXIT_TITLE = QT_TRANSLATE_NOOP('main', 'Recording in progress')
RECORDING_EXIT_TEXT = QT_TRANSLATE_NOOP(
    'main', 'The sound of a program is being recorded. Stop and exit?\n\nWhat has been recorded is kept. '
            'After the next start, Resume on the Transcripts page makes its text.')
RECORDING_EXIT_STOP = QT_TRANSLATE_NOOP('main', 'Stop recording and exit')
RECORDING_EXIT_KEEP = QT_TRANSLATE_NOOP('main', 'Keep recording')
# #351: Exit or a restart while a transcript cannot be saved, with a copy of it elsewhere, and without
UNSAVED_TITLE = QT_TRANSLATE_NOOP('main', 'A transcript is not saved')
UNSAVED_COPY_TEXT = QT_TRANSLATE_NOOP(
    'main', '{names} could not be saved in its place. The whole text is kept here:\n{folders}\n\n'
            'WhisperNib puts it back by itself when you next open the Transcripts page.')
UNSAVED_LOST_TEXT = QT_TRANSLATE_NOOP(
    'main', 'The last changes to {names} could not be saved, nor could a copy. They are lost when the '
            'program ends.\n\nFree some space on the disk, then try again. Or cancel, and export the '
            'subtitles to another disk.')
UNSAVED_EXIT = QT_TRANSLATE_NOOP('main', 'Exit')
UNSAVED_RESTART = QT_TRANSLATE_NOOP('main', 'Restart')
UNSAVED_CANCEL = QT_TRANSLATE_NOOP('main', 'Cancel')
UNSAVED_RETRY = QT_TRANSLATE_NOOP('main', 'Try again')
UNSAVED_DISCARD = QT_TRANSLATE_NOOP('main', 'Lose the changes')
# #373: Exit or a restart while labels of the Corrections page are still being written, or could not be
LABELS_EXIT_TITLE = QT_TRANSLATE_NOOP('main', 'Corrections are not saved')
LABELS_EXIT_SLOW = QT_TRANSLATE_NOOP(
    'main', '{count} of your corrections are still being written. The disk is slow, or another program '
            'has the file open.\n\nWait a moment, then try again.')
LABELS_EXIT_FAILED = QT_TRANSLATE_NOOP(
    'main', '{count} of your corrections could not be saved. Their rows on the Correction page are marked. '
            'They are lost when the program ends.\n\nTo keep them, cancel and label those rows again.')
LABELS_EXIT_DISCARD = QT_TRANSLATE_NOOP('main', 'Lose the corrections')
# #159: a click on the elevated-window notice (offer_run_as_admin).
RUN_AS_ADMIN_TITLE = QT_TRANSLATE_NOOP('main', 'Run WhisperNib as administrator?')
RUN_AS_ADMIN_TEXT = QT_TRANSLATE_NOOP(
    'main', 'Then the hotkey works while a program that runs as administrator is in front.<br><br>'
            'Every start of WhisperNib then shows the Windows UAC prompt; a standard account needs '
            'an administrator\'s password there. While WhisperNib runs as administrator, files '
            'cannot be dragged from Explorer into it. You can turn it off in Settings › Misc › '
            'Compatibility.')
RUN_AS_ADMIN_YES = QT_TRANSLATE_NOOP('main', 'Switch to run as administrator')
RUN_AS_ADMIN_NO = QT_TRANSLATE_NOOP('main', 'Not now')
RUN_AS_ADMIN_RESTART_TITLE = QT_TRANSLATE_NOOP('main', 'Takes effect at the next start')
RUN_AS_ADMIN_RESTART_TEXT = QT_TRANSLATE_NOOP(
    'main', 'WhisperNib runs as administrator from the next start; Windows asks UAC. Restart now?')
RUN_AS_ADMIN_RESTART = QT_TRANSLATE_NOOP('main', 'Restart now')
RUN_AS_ADMIN_LATER = QT_TRANSLATE_NOOP('main', 'Later')
RUN_AS_ADMIN_FAILED = QT_TRANSLATE_NOOP('main', 'The setting could not be changed: {reason}')
LOG_DIR_FAILED = QT_TRANSLATE_NOOP('main', 'Cannot create {path}: {error}')
LOG_DIR_NOT_OPENED = QT_TRANSLATE_NOOP('main', 'Cannot open {path}')
HOTKEY_NONE_TITLE = QT_TRANSLATE_NOOP('main', 'The correction popup has no hotkey')
HOTKEY_NONE_MESSAGE = QT_TRANSLATE_NOOP(
    'main', 'No hotkey could be registered; open the correction popup from the tray icon menu.')
HOTKEY_FALLBACK_TITLE = QT_TRANSLATE_NOOP('main', 'Correction popup hotkey: {hotkey}')
HOTKEY_FALLBACK_MESSAGE = QT_TRANSLATE_NOOP(
    'main', '{explanation}. See why, or make it available, in Settings › Correction.')
# A second launch found a WhisperWriter that holds the single-instance lock but did not answer
# (docs/single-instance-design.md §6.1). The other process is never killed.
NOT_RESPONDING_TITLE = QT_TRANSLATE_NOOP(
    'main', 'WhisperNib is already running but not responding')
NOT_RESPONDING_MESSAGE = QT_TRANSLATE_NOOP(
    'main', 'It may still be starting (loading the model): wait a moment and try again. If it '
            'stays like this, end WhisperNib in Task Manager (on Linux with kill), then '
            'start it again.')
# A second launch waited the longest it ever waits (single_instance.STARTING_TIMEOUT_S) for a copy
# that says it is still starting (#137). It is not reported as hung: it never said so.
STILL_STARTING_TITLE = QT_TRANSLATE_NOOP('main', 'WhisperNib is still starting')
STILL_STARTING_MESSAGE = QT_TRANSLATE_NOOP(
    'main', 'The copy that is already running has not finished starting. Right after the computer '
            'restarted it can take a few minutes. Wait a moment, then open WhisperNib again. If it '
            'is still not up after several minutes, end WhisperNib in Task Manager (on Linux with '
            'kill), then start it again.')
# A second launch found a running WhisperWriter it has no way to wake: this user has no local
# socket (its path is too long, and there is no private /run/user directory).
CANNOT_WAKE_TITLE = QT_TRANSLATE_NOOP(
    'main', 'WhisperNib is already running (its window cannot be brought up)')
CANNOT_WAKE_MESSAGE = QT_TRANSLATE_NOOP(
    'main', 'The running WhisperNib cannot be asked to show its window, because there is '
            'no local socket for this user. Open it from its tray icon.')
# #33: the AppImage was started while the WhisperNib of a source install runs.
OTHER_INSTALL_TITLE = QT_TRANSLATE_NOOP('main', 'Another WhisperNib is already running')
OTHER_INSTALL_MESSAGE = QT_TRANSLATE_NOOP(
    'main', 'It is the one installed from source, not this AppImage. Only one can run at a time: '
            'both would listen to the same hotkey, and every dictation would be typed twice.\n\n'
            'To use this one, quit the other first: choose Exit in its tray menu, or stop its '
            'systemd service. Their settings and recordings are kept apart.')


def tr(text):
    """`text` in the interface language, looked up in the 'main' context."""
    return translate('main', text)


def keep_running_without_windows(app):
    """Closing the last window must not end the program; only the tray's Exit does."""
    app.setQuitOnLastWindowClosed(False)


def _model_options():
    return ConfigManager.get_config_section('model_options')


def _chosen_model_path():
    """The model file the saved settings name, or None where the choice is automatic (#545)."""
    path = ConfigManager.get_config_value('model_options', 'whispercpp', 'model_path')
    return None if not path or models.is_default_path(path) else path


def _settle_model(anew=False):
    """Keep the automatic choice of the local engine's model (models.settle_automatic)."""
    options = _model_options() or {}
    if not options.get('use_api'):
        models.settle_automatic(models.configured_model_path(options), anew=anew)


def _transcripts_low_priority():
    return bool(ConfigManager.get_config_value('misc', 'transcripts_low_priority'))


def _longest_capture_s():
    """The longest recording of a window's sound (#376) in seconds, None for no limit."""
    hours = ConfigManager.get_config_value('misc', 'capture_max_hours')
    return hours * 3600.0 if hours else None


def _live_text():
    """Whether the text of a window's sound is made while it is recorded (#218)."""
    return bool(ConfigManager.get_config_value('misc', 'capture_live_text'))


def _recording_mode():
    return ConfigManager.get_config_value('recording_options', 'recording_mode')


def _shortcut_state(host):
    """'<state> (<reason>)' of the hotkey's portal for a problem report; None where there is none."""
    keys = getattr(host, 'shortcut_keys', None)
    if keys is None:
        return None
    status = keys.status
    return f'{status.state} ({status.reason})' if status.reason else str(status.state)


def _activation_chords():
    return config_models.list_items(
        ConfigManager.get_config_value('recording_options', 'activation_key'))


def activation_grace_s(min_duration_ms):
    """The window after an accepted activation in which a second press is ignored.

    It is never shorter than ACTIVATION_GRACE_S. min_duration is recording_options.min_duration
    in milliseconds: where a press ends a take, a press sooner than the shortest take that could
    be kept would only cut the take it has just started short."""
    return max(ACTIVATION_GRACE_S, min_duration_ms / 1000)


def _current_grace_s():
    """The grace window for the settings as they are at this activation, so a change applies live.

    Only press-to-toggle and continuous recording stretch the window: there a press ends the take.
    Hold to record ends the take on release, and auto stop ignores a press while it runs, so both
    keep the bare ACTIVATION_GRACE_S."""
    if _recording_mode() not in ('press_to_toggle', 'continuous'):
        return ACTIVATION_GRACE_S
    min_duration = ConfigManager.get_config_value('recording_options', 'min_duration') or 0
    return activation_grace_s(min_duration)


def log_startup_phase(phase, detail=''):
    """Print one start-up timing line, `Startup: <phase> at +S.SS s<detail>`, the time counted
    from when this module was first imported (#50: read the phases of a launch from the log).
    Returns the elapsed seconds."""
    elapsed = time.monotonic() - _PROCESS_START
    print(f'Startup: {phase} at +{elapsed:.2f} s{detail}')
    return elapsed


class StartupSteps:
    """The durations of the steps between two start-up phases (#69: on Windows B the tray came
    3 s after 'Qt ready', and the phases alone could not say which step took them).

    `mark(name)` closes the step that ended now under `name`; `detail()` is the suffix of the
    next `log_startup_phase` line, listing the steps of at least `min_s` seconds, slowest first:
    ` (settings window 1.80 s, key listener 0.40 s)`."""

    def __init__(self, clock=time.monotonic, min_s=0.05):
        self._clock = clock
        self._min_s = min_s
        self._last = clock()
        self.steps = []

    def mark(self, name):
        now = self._clock()
        self.steps.append((name, now - self._last))
        self._last = now

    def detail(self):
        shown = sorted((s for s in self.steps if s[1] >= self._min_s), key=lambda s: -s[1])
        if not shown:
            return ''
        return ' (' + ', '.join(f'{name} {seconds:.2f} s' for name, seconds in shown) + ')'


def _engine_load_detail(model):
    """The model-load share of an engine's build, when the backend measured it (whisper.cpp:
    the server's load time; the rest is the process start)."""
    load_s = getattr(getattr(model, 'server', None), 'load_s', None)
    if isinstance(load_s, (int, float)):
        return f' (model load {load_s:.2f} s)'
    return ''


def _run_on_gui(host, job):
    """Run `job()` on the GUI thread: at once when this already is it, else queued through
    host.guiJob (connected on the GUI thread by initialize_components()). The one way a thread
    other than the GUI's (key listener, updater, engine worker) reaches Qt (#52). A module
    function rather than a method, so the stub hosts that borrow on_activation need nothing new."""
    if gui_thread.is_gui_thread():
        job()
    else:
        host.guiJob.emit(job)


def _end_session_text(host):
    """GUI thread: a continuous session is over (pasted, or it had nothing to paste), so the
    transcript box beside the REC label closes (#89). A module function, like _run_on_gui, so the
    stub hosts that borrow on_session_ended need nothing new."""
    indicator = getattr(host, 'rec_indicator', None)
    if indicator:
        indicator.end_session_text()


def _close_session_box(host):
    """The same, unless the next session has begun meanwhile: the box is that one's now (#287)."""
    if not isinstance(getattr(host, '_session', None), SessionBuffer):
        _end_session_text(host)


def _mic_session(host, what):
    """#150: a continuous session began ('started') or is over ('over': its text was delivered,
    it had none, or it was cancelled), for the warning gate. On the GUI thread or the typing
    worker. A module function, like _end_session_text, so the stub hosts need nothing new."""
    gate = getattr(host, 'mic_gate', None)
    if gate is not None:
        (gate.session_started if what == 'started' else gate.session_over)()


def _adopt_on_gui_thread(qobject):
    """Move a QObject made on another thread (the key listener's) to the GUI thread, from the
    thread it lives in, before anything is connected to or started on it."""
    app = QApplication.instance()
    move = getattr(qobject, 'moveToThread', None)
    if app is not None and callable(move) and not gui_thread.is_gui_thread():
        move(app.thread())


def _arm_simulated_errors(argv=None, environ=None):
    """The dev switches (#69, simulate.py): `--simulate-error KIND` or WHISPERNIB_SIMULATE_ERROR arms
    one simulated failure, and `--simulate-date YYYY-MM-DD` (#82) sets the day the seasonal REC
    icon sees. A kind or a date that does not exist ends the start with the list of those that
    do, instead of a run in which nothing happens and nobody knows why."""
    try:
        simulate.install_from_command_line(argv, environ)
    except ValueError as error:
        print(f'WhisperNib: {error}', file=sys.stderr)
        raise SystemExit(2)


def _start_cursor_trace_if_asked(host, argv=None):
    """`--trace-cursor` (#120, docs/debug-cursor-trace.md): begin the mouse-cursor trace now, as
    if the 診斷 page's switch had been turned on, and end it with the application. Imported here,
    so a start without the flag loads nothing of it. Never raises: a debugging aid must not stop
    the program from starting."""
    argv = sys.argv[1:] if argv is None else argv
    if '--trace-cursor' not in argv:
        return None
    try:
        from whispernib import cursor_trace
        tracer = cursor_trace.default()
        tracer.start()
        about_to_quit = getattr(getattr(host, 'app', None), 'aboutToQuit', None)
        if about_to_quit is not None:
            about_to_quit.connect(lambda: tracer.stop('exit'))
        print(f'cursor trace: on, writing {tracer.path}')
        return tracer
    except Exception as error:  # noqa: BLE001
        print(f'cursor trace: could not start ({type(error).__name__})')
        return None


def _watch_pauses(host):
    """#332: from now on a line in the log when the window stands still. The host keeps the watch."""
    def page():
        window = getattr(host, 'settings_window', None)
        if window is None or not window.isVisible():
            return '-'
        return window.tabs.tabText(window.tabs.currentIndex())
    host.pause_watch = pause_watch.PauseWatch(host.app, page)
    return host.pause_watch


def _watch_pace(host):
    """#407: from now on a line in the log when a movement was not smooth."""
    watch = pace_watch.PaceWatch().start()
    host.app.aboutToQuit.connect(watch.stop)
    return watch


def _start_idle_queue(host):
    """#409: the settings window, the correction popup and the first layout of the window's pages, each piece
    only while the user is not in the middle of anything. The window does not wait for a quiet time: before it
    there is no window of ours that somebody could touch. Last, a worker begins to read what the first list of
    candidates needs (#373). The host keeps the queue."""
    def the_popup():
        host._ensure_correction_popup()
        pages = getattr(host.settings_window, 'quiet_jobs', None)
        if pages is not None:           # the window exists only now
            host.idle_queue.add(pages())
        host.idle_queue.add([('transcripts', host._transcripts_page_in_pieces)])
        host.idle_queue.add([('dictionary of the candidates', correction_panel.prepare_candidates)])
    jobs = [('settings window', host._settings_window_in_pieces), ('correction popup', the_popup)]

    def busy():
        if getattr(host, '_shutting_down', False):
            host.idle_queue.stop()
            return True
        return bool(update_blockers.find(host))
    host.idle_queue = idle_queue.IdleQueue(host.app, busy, jobs, first_at_once=True)
    return host.idle_queue


def _tray_status_if_any(host, status):
    """host.update_tray_status(status) when the host has a tray. A module function rather than
    a method, so the stub hosts that borrow _engine_rebuilt need nothing new."""
    if getattr(host, 'tray', None) is not None:
        host.update_tray_status(status)


def _refresh_transcripts_engine(host):
    """The 「逐字稿」 page's view re-asks what stops it from starting (an engine switch, a model
    download); a view that is not built has nothing to refresh. A module function rather than
    a method, so the stub hosts that borrow on_settings_applied need nothing new."""
    window = getattr(host, 'transcripts_view', None)
    if window is not None:
        _run_logged('the transcripts page', window.refresh_engine)


def _sweep_transcript_temp():
    """Delete the temp PCM files an earlier run left behind (it died mid-job; one a live
    process still uses is kept). Imported here so that start-up pays for `transcripts.media`
    only, and only on this worker. Never raises: housekeeping must not reach the user."""
    try:
        from whispernib.transcripts import media
        media.sweep_stale_temp()
    except Exception as error:  # noqa: BLE001
        print(f'Startup: the transcript temp sweep failed: {error!r}')


def _sweep_settings_temp():
    """What a kill in the middle of a save left beside the settings file (#400). Never raises."""
    try:
        sweep_settings_temp()
    except Exception as error:  # noqa: BLE001
        print(f'Startup: the sweep beside the settings file failed: {type(error).__name__}')


def _finish_deletions(host):
    """What the user deleted in an earlier run and what did not go then, recordings and transcripts
    (#358). On the sweep's worker; never raises."""
    try:
        if record_delete.finish_open_deletions(app_paths.recordings_dir()):
            _run_on_gui(host, lambda: _reload_corrections(host))
    except Exception as error:  # noqa: BLE001
        print(f'Startup: the open deletions of recordings failed: {type(error).__name__}')
    try:        # after them: what the user deleted is not offered again (#296)
        cut_off = unfinished.look(app_paths.recordings_dir())
        if cut_off:
            _run_on_gui(host, lambda: _waiting_changed(host, cut_off))
    except Exception as error:  # noqa: BLE001
        print(f'Startup: the look for cut off dictations failed: {type(error).__name__}')
    try:
        from whispernib.transcripts import folders, unsaved_copies
        root = folders.transcripts_dir()
        folders.finish(root, unsaved_copies.places(root), at_start=True)
    except Exception as error:  # noqa: BLE001
        print(f'Startup: the open deletions of transcripts failed: {type(error).__name__}')


def _reload_corrections(host):
    """The lists of the correction window, when they were built before a deletion was finished."""
    reload_ = getattr(getattr(getattr(host, 'settings_window', None), 'correction_state', None), 'reload', None)
    if callable(reload_):
        reload_()


def _waiting_changed(host, waiting):
    """GUI thread: the recordings without a text (#296) that an earlier run was ended in (unfinished.look), or
    whose recognition has just failed: CorrectionState.update_waiting. For a window that is not built yet,
    _attach_built_window() hands them over."""
    host.waiting = {**(getattr(host, 'waiting', None) or {}), **waiting}
    _show_waiting(host)


def _correction_state(host):
    return getattr(getattr(host, 'settings_window', None), 'correction_state', None)


def _show_waiting(host):
    waiting = getattr(host, 'waiting', None)
    show = getattr(_correction_state(host), 'update_waiting', None)
    if waiting and callable(show):
        host.waiting = None
        show(waiting)


def _attach_late_transcriber(host):
    """The button 「轉寫」 of a recording without a text: what it starts, and why it cannot."""
    state = _correction_state(host)
    if not isinstance(state, CorrectionState):
        return
    host.late_transcriber = LateTranscriber(lambda: host.local_model, lambda: _late_waits(host),
                                            state.transcribed)
    state.transcriber = host.late_transcriber.start
    state.transcriber_refusal = lambda: _why_no_engine(host)
    _show_waiting(host)


def _why_no_engine(host):
    """What an activation says instead of recording, '' when there is an engine."""
    if getattr(host, '_engine_loading', False):
        return tr(ENGINE_LOADING)
    if getattr(host, '_backend_reloading', False):
        return tr(ENGINE_RELOADING)
    failure = getattr(host, '_engine_error', None)
    if failure is not None:
        return tr(ENGINE_FAILED).format(error=failure)
    if host.local_model is None and models.model_missing(_model_options()):
        return models.no_model_notice()
    return ''


def _late_waits(host):
    """transcribe_waiting's `unavailable`, on its thread: whether the engine is on its way, or the user
    dictates. The gate alone does not see the whole dictation: between a segment that failed and the next it
    lets others in, and a text that comes late must not get among those of a running session."""
    if any(getattr(host, flag, False) for flag in ('_engine_loading', '_backend_reloading',
                                                   '_backend_reload_pending')) \
            or _thread_running(getattr(host, 'result_thread', None)):
        return True
    if getattr(host, '_engine_error', None) is not None:
        raise host._engine_error
    if host.local_model is None and not (_model_options() or {}).get('use_api'):
        raise models.NoModel(models.no_model_notice())
    return False


def _end_late_transcription(host, wait_s):
    late = getattr(host, 'late_transcriber', None)
    return late is None or late.end(wait_s)


def _recognitions_are_cut_off():
    """The program ends (#296): what fails from here on was cut off, and did not fail."""
    if unfinished.listener is not None:
        unfinished.program_ends = True


def _waiting_may_differ(host):
    """The engine has come, gone or failed: the button follows."""
    state = _correction_state(host)
    if isinstance(state, CorrectionState):
        state.waitingChanged.emit()


def _start_transcript_sweep(host=None):
    """Once per run, after the first engine is ready: the sweep on a thread of its own (not
    `_run_off_gui`, which has no result to deliver here). `host`: also finish the open deletions, and look
    for the dictations that were cut off."""
    def work():
        _sweep_transcript_temp()
        _sweep_settings_temp()
        if host is not None:
            _finish_deletions(host)
    if host is not None:        # from now on one that fails is listed at once (any thread)
        unfinished.listener = lambda _folder, wav, place: _run_on_gui(
            host, lambda: _waiting_changed(host, {wav: place}))
    threading.Thread(target=work, name='transcript-temp-sweep', daemon=True).start()


def _model_client():
    """The updater's (client or None, reason) for the models release; imported where it is
    used, like the other updater call sites."""
    from whispernib import updater
    return updater.client_from_environment()


def _begin_failure_check(host, error):
    """GUI thread, after an engine build failed (#62), or brought an engine that runs without the
    live preview's model file (#208): when the failing model is a catalogue
    model, hash it on a worker thread and compare it with the release's checksums
    (model_check.diagnose). A module function rather than a method, so the stub hosts that
    borrow _engine_loaded / _engine_rebuilt need nothing new. Changes nothing but what is shown:
    no model is switched and no configuration is written."""
    host._engine_diagnosis = None
    run = getattr(host, '_run_off_gui', None)
    engine = getattr(host, 'local_model', None) if host._engine_error is None else None
    path = model_check.failing_model_path(_model_options(), engine=engine)
    if path is None or not callable(run):
        return
    run(lambda: model_check.diagnose(path, error, _model_client),
        lambda diagnosis, failed: _failure_checked(host, error, diagnosis, failed))


def _check_the_file_beside(host, engine):
    """GUI thread: the engine runs, but not the live preview's model file (#208)."""
    failed = model_check.failed_beside(engine)
    if failed is not None:
        _begin_failure_check(host, failed[1])


def _load_error(host):
    """The error of the model file that did not load: the engine's, or that of the live preview's
    file beside an engine that runs."""
    error = getattr(host, '_engine_error', None)
    beside = model_check.failed_beside(getattr(host, 'local_model', None))
    return error if error is not None or beside is None else beside[1]


def _failure_checked(host, error, diagnosis, failed):
    """GUI thread: the verdict of _begin_failure_check. Dropped when another build has come
    and gone since (the error it was about is no longer the current one)."""
    if _load_error(host) is not error or getattr(host, '_shutting_down', False):
        return
    if failed is not None:
        print(f'models: could not check the model that failed to load: {type(failed).__name__}')
        return
    host._engine_diagnosis = diagnosis
    print(f'models: {model_check.failure_text(diagnosis)}')
    if diagnosis.kind != model_check.OTHER:
        # a model that is not the catalogue's already got its error text from the first notice
        host.notify(TRAY_HINT_TITLE, model_check.failure_text(diagnosis))
    refresh = getattr(getattr(host, 'settings_window', None), 'refresh_status', None)
    if callable(refresh):
        refresh()


def _failure_facts(host):
    """What the 「狀態」 page shows about a failed engine: {'text', 'redownload'}, or None when
    the engine is fine, loading or rebuilding. The text is the checked one once it is known,
    the engine's own error until then. A file that failed beside an engine that runs (#208) is
    shown once it is checked."""
    error = _load_error(host)
    if error is None or getattr(host, '_engine_loading', False) \
            or getattr(host, '_backend_reloading', False):
        return None
    diagnosis = getattr(host, '_engine_diagnosis', None)
    if getattr(host, '_engine_error', None) is None and (
            diagnosis is None or diagnosis.kind == model_check.OTHER):
        return None
    if diagnosis is None:
        return {'text': tr(ENGINE_FAILED).format(error=error), 'redownload': False}
    return {'text': model_check.failure_text(diagnosis),
            'redownload': model_check.can_redownload(diagnosis)}


def _load_progress_for(host):
    """The reporter of the first engine's load (#51). Its changes are queued onto the GUI thread
    through host._on_gui (the guiJob signal): the loader thread and whisper-server's log reader
    never touch Qt themselves. Module functions, like _tray_status_if_any, so the stub hosts that
    borrow _load_first_engine need nothing new."""
    def deliver(stage, percent):
        host._on_gui(lambda: _show_load_stage(host, stage, percent))
    return load_progress.LoadProgress(
        deliver, cancelled=lambda: bool(getattr(host, '_shutting_down', False)))


def _show_load_stage(host, stage, percent):
    """GUI thread: show the load stage on the tray tooltip and the status page's model row. A
    stage that arrives after the engine was adopted is stale and dropped."""
    if not getattr(host, '_engine_loading', False):
        return
    text = load_progress.stage_text(stage, percent)
    host._load_stage_text = text
    host._load_percent = percent if stage == load_progress.STAGE_READ else None
    tray = getattr(host, 'tray', None)
    if tray is not None:
        tray.set_loading_stage(text)
    window = getattr(host, 'settings_window', None)
    if window is not None:
        window.refresh_status()


def _close_engine(model):
    """Call the engine's close() if it has one (None and engines without it are fine)."""
    close = getattr(model, 'close', None)
    if callable(close):
        close()


def _hand_over(host, model):
    """Worker thread: the engine it has made, for the GUI thread to adopt. Under the lock: when Exit or Restart
    came first it is closed here, because the event loop has ended and nobody would adopt it."""
    lock = getattr(host, '_engine_lock', None) or threading.Lock()
    with lock:
        if not getattr(host, '_shutting_down', False):
            host._arriving_engine = model
            return model
    _close_engine(model)
    return None


def _change_engine(host, old, changed):
    """Worker thread: a rebuild from the old engine to the hand-over of the new one; then `changed` is set."""
    try:
        return _hand_over(host, host._build_engine(old))
    finally:
        host._leaving_engine = None
        changed.set()


def _hurry_the_servers():
    """SIGTERM ended the loop: a whisper-server that does not end is killed before sigterm.LIMIT_S (#532)."""
    backend = sys.modules.get('whispernib.whispercpp_backend')      # (not loaded: it has started nothing)
    if backend is not None:
        backend.after_sigterm()


def _end_engine_change(host):
    """At the end of the program, any thread: a rebuild that runs has the graphics card, with the engine that
    goes or the one that comes, and neither is `local_model`. End both and wait, at most ENGINE_EXIT_WAIT_S: the
    program that a restart starts needs the card (#505). For the first engine there is no `changed`: it may
    still be reading its file, which nobody has to wait for."""
    backend = sys.modules.get('whispernib.whispercpp_backend')      # (not loaded: it has started nothing)
    end_starting = backend.close_starting if backend is not None else lambda: None
    end_starting()
    changed = getattr(host, '_engine_changed', None)
    if changed is None or changed.is_set():
        return
    _close_engine(getattr(host, '_leaving_engine', None))       # its worker may wait for a sentence to end
    until = time.monotonic() + ENGINE_EXIT_WAIT_S
    while not changed.wait(0.05):
        end_starting()          # (it may have begun only now)
        if time.monotonic() > until:
            print(f'Exit: the engine was still being changed after {ENGINE_EXIT_WAIT_S:.0f} s')
            return


def _finish_recordings():
    """Wait for the recordings that are still being written (#247), and say so when it was not
    enough: a hard exit loses them then. An update does not get here with one pending
    (update_blockers.find)."""
    if not finish_recordings(RECORDINGS_EXIT_WAIT_S):
        print(f'Exit: a recording was still being written after {RECORDINGS_EXIT_WAIT_S:.0f} s')


def _offer_new_model(host):
    """GUI thread, once the first engine is in place (#78, model_notice.py): a user whose model is
    an older round of the catalogue is told ONCE that a newer one is out. It is recorded as
    shown before the question is asked, so 「稍後」, Esc and 「下載」 alike end it for that round.
    「下載」 opens the model list at its newest round and starts the recommended download through
    the ordinary verified download; nothing is switched or written to the configuration here, the
    user switches with 「使用」 in the list. Not for a guest, a run whose engine failed or one
    that is shutting down."""
    if (getattr(host, 'guest', False) or getattr(host, '_shutting_down', False)
            or getattr(host, '_engine_error', None) is not None):
        return
    from whispernib import model_notice
    from whispernib import update_ui
    # #156: the 「模型」 tab's blue dot, on every start; the notice below stays once per round
    # (kept on the host for a window built later: _ensure_settings_window)
    host.model_news = model_notice.newer_round(_model_options())
    window = getattr(host, 'settings_window', None)
    if window is not None and hasattr(window, 'show_model_news'):
        window.show_model_news(host.model_news)
    rnd = model_notice.pending(_model_options())
    if rnd is None:
        return
    model_notice.dismiss(rnd.key)
    if not update_ui.ask_new_model(rnd):
        return
    show = getattr(host._ensure_settings_window(), 'show_model_settings', None)
    if callable(show):
        show()
    controller = getattr(host, 'model_controller', None)
    offered = model_notice.recommended_asset(_model_options(), getattr(controller, 'listing', None))
    if controller is None or not controller.download(offered.key):
        host.notify(TRAY_HINT_TITLE, tr(NEW_MODEL_NOT_STARTED))


def _announce_update(host):
    """GUI thread, once the tray icon exists (#250): the first start after an update says that the
    update is done and that the model is still loading; `_engine_loaded` says when one can
    dictate, and the update again (#575). The notification that stood there during the
    installation goes."""
    controller = getattr(host, 'update_controller', None)
    if controller is None:
        return
    from whispernib import update_toast
    update_toast.clear_old()
    loading = not ConfigManager.get_config_value('model_options', 'use_api')
    # also with an API server: the notice of a moment ago does not survive the start (#575)
    host._say_ready = controller.announce_outcome(loading=loading)


def _show_wayland_notice(host):
    """GUI thread, once the first engine is in place (#33): what does not work in a Wayland session,
    said ONCE to someone who runs the AppImage in one (wayland_notice.py). Nothing on X11, and
    the source install, whose user set the input up by hand, is never asked."""
    if getattr(host, '_shutting_down', False) or not app_paths.is_appimage_build():
        return
    from whispernib import wayland_notice
    if not wayland_notice.pending():
        return
    wayland_notice.dismiss()
    host.wayland_notice = wayland_notice.modal()
    host.wayland_notice.show_modal()


def _show_missing_files_notice(host):
    """GUI thread, once the first engine is in place or failed (#252): a whisper.cpp file that
    is missing with no shipped one to stand in is said once (shipped_files.notice_due)."""
    if getattr(host, '_shutting_down', False):
        return
    from whispernib import engine_notice
    if engine_notice.pending():         # once (#272); it names what is missing as well
        text = engine_notice.text(_model_options())
        if host.notify(TRAY_HINT_TITLE, text, lambda: host._ensure_settings_window().show_model_settings()):
            engine_notice.dismiss()
        else:
            host.engine_notice = text
            _show_engine_notice_line(host)
    due = shipped_files.notice_due(_model_options())
    if due:
        _notify_missing_files(host, due)


def _show_engine_notice_line(host):
    """The notice about the new engine that no balloon could show, on the 「狀態」 page until it was read
    there (the page records that). Again for a window that is built later."""
    from whispernib import engine_notice
    text, window = getattr(host, 'engine_notice', None), getattr(host, 'settings_window', None)
    if text and window is not None and engine_notice.pending():
        window.set_engine_notice(text)


def _notify_missing_files(host, keys):
    """One notification naming the missing files; a click opens 「診斷」."""
    from whispernib import diagnostics
    texts = {'server_path': diagnostics.server_missing(),
             'vad_model_path': diagnostics.tr(diagnostics.VAD_MISSING)}
    host.notify(TRAY_HINT_TITLE, i18n.join_sentences(texts[key] for key in keys),
                lambda: host._ensure_settings_window().show_diagnostics())


def _notify_engine_failure(host, error):
    """The one notification of a failed engine build. With whisper-server missing (#252) it
    says that, which helps more than the error of trying to start it; nothing when the notice about the
    new engine (#272), which comes next, will say it."""
    from whispernib import engine_notice
    try:
        keys = shipped_files.missing(_model_options())
    except Exception as problem:  # noqa: BLE001 -- the failure must still be said
        print(f'Looking for the whisper.cpp files failed: {problem!r}')
        keys = []
    if 'server_path' in keys:
        if not engine_notice.pending():
            _notify_missing_files(host, keys)
    else:
        host.notify(TRAY_HINT_TITLE, tr(ENGINE_FAILED).format(error=error))


def _run_logged(what, function):
    """Call function(); an exception is logged with `what`, never raised, so the caller's
    next steps still run."""
    try:
        function()
    except Exception as error:  # noqa: BLE001 -- logged; start-up must go on
        print(f'Startup: {what} failed: {error!r}')


def _note_admin_layer():
    """#486: the administrator switch as it was at the start of the program, before anything changes it."""
    if sys.platform != 'win32':
        return
    from whispernib import run_as_admin
    exe = run_as_admin.installed_exe()
    if exe:
        ConfigManager.restart_state().note(restart_state.ADMIN, run_as_admin.layer_set(exe))


def _save_open_text(host):
    """Write the text that is still held back, and what cannot be saved in its place (#351) to another
    one, where the next start finds it. Safe to call again, and to break off (each file is replaced
    whole). Also runs in aboutToQuit (#281): at the end of a session Windows may stop the process as
    soon as that returns, so nothing slow, no question and no event loop. A module function, so the
    stub hosts that borrow begin_cleanup need nothing new. The sound file of a recording is closed
    first (#376), which says in the store how long it is."""
    _end_recording(host)
    _write_open_text(host)
    _run_logged('the labels', lambda: _finish_labels(host))
    transcripts = getattr(host, 'transcripts_store', None)
    if transcripts is not None and transcripts.unsaved():
        _run_logged('the unsaved transcripts', lambda: print(
            'transcripts: not saved in their place; copies: '
            + ', '.join(f'{tid}: {copy or "NONE, the last changes are lost"}'
                        for tid, copy in transcripts.save_copies().items())))


def _finish_labels(host):
    """The program ends: wait for the labels that are being written (#373), once."""
    state = _correction_state(host)
    if not isinstance(state, CorrectionState) or getattr(host, '_labels_given_up', False):
        return
    if not state.settle(LABELS_END_WAIT_S):
        host._labels_given_up = True
        print(f'Exit: {state.saving()} labels were still being written after {LABELS_END_WAIT_S:.0f} s')
    if state.unsaved:
        print(f'Exit: {len(state.unsaved)} labels could not be saved and are lost')


def _confirm_labels_exit(host):
    """True to go on with an exit or restart: every label is on the disk, or the user gives up those that
    are not (#373). Not when a mark given just before could not be written: its toast has only come up now."""
    state = _correction_state(host)
    if not isinstance(state, CorrectionState):
        return True
    failed_marks = state.failed_marks
    while not state.settle(LABELS_END_WAIT_S) or state.unsaved:
        slow = state.saving()
        text = tr(LABELS_EXIT_SLOW if slow else LABELS_EXIT_FAILED)
        window = host.settings_window
        modal = Modal(tr(LABELS_EXIT_TITLE), text.format(count=slow or len(state.unsaved)),
                      window if window.isVisible() else None)
        modal.add_action(tr(LABELS_EXIT_DISCARD), 'discard', variant='red')
        modal.add_action(tr(UNSAVED_CANCEL), REJECT, primary=not slow)
        if slow:
            modal.add_action(tr(UNSAVED_RETRY), 'retry', primary=True)
        try:
            modal.exec()
            answer = modal.clicked_role()
        finally:
            modal.dispose()
        if answer == 'discard':
            host._labels_given_up = True        # so the clean-up does not wait for them again
            return True
        if answer != 'retry':
            return False
    return state.failed_marks == failed_marks


def _end_recording(host):
    """The program ends: so does the recording of a window's sound (#376), if there is one. 「繼續」 makes
    its text after the next start."""
    recording = getattr(host, 'program_recording', None)
    if recording is not None:
        _run_logged('the end of the recording', recording.interrupt)


def _write_open_text(host):
    """The draft that the 「逐字稿」 page has not given to the store yet, then what the store holds back."""
    view = getattr(host, 'transcripts_view', None)
    if view is not None:
        _run_logged('the open draft', view.flush_drafts)
    transcripts = getattr(host, 'transcripts_store', None)
    if transcripts is not None:
        _run_logged('the transcript store', transcripts.flush)


def _window_that_hears_the_end(platform=None):
    """Windows: a window that is never shown, so that the program hears WM_ENDSESSION, with which an
    installer (the Restart Manager) and the end of the session end a program; the caller holds it.
    None elsewhere.

    Qt (6.12.1) answers that message only in the window procedure of a QWindow (qwindowscontext.cpp,
    EndSessionApplicationEvent). Its hidden helper windows ignore it (qwindowsscreen.cpp,
    qwindowstheme.cpp), and the tray's as well (qwindowssystemtrayicon.cpp): until the tray icon
    exists nobody closes the program (#248), and with the tray icon alone it does not hear the end of
    the session (#281). Tool: neither on the taskbar nor in Alt-Tab, and without focus, should
    anybody ever show it. Qt closes it with the other windows when the program quits."""
    if (platform or sys.platform) != 'win32':
        return None
    window = QWindow()
    window.setFlags(Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                    | Qt.WindowType.WindowDoesNotAcceptFocus)
    window.create()
    return window


def _relaunch_windows(args, exe=None, system=None, winreg=None, run=None):
    """The installed Windows program starts itself again (#159): through the shell, so the
    RUNASADMIN layer of 「以系統管理員身分執行」 applies; unelevated when this process is elevated
    and nothing asks for it any more; without elevation when the UAC prompt is refused
    (run_as_admin.relaunch). True when it started, False to fall back to a plain start."""
    from whispernib import run_as_admin
    return run_as_admin.start_again(args, exe=exe, system=system, winreg=winreg, run=run)


def _prepare_api_key():
    """The API key at start-up (#48), before anything reads it and before any dictation.

    Moves the plaintext key of an earlier version (`.env` in the install folder or the repository
    root, or a leftover `model_options.api.api_key`) into the credential store, once; takes in the
    keys a file fallback was holding when the system store has become available; and warms the
    key cache on a daemon thread, so the first dictation does not wait for the store. A `.env` is
    no longer loaded into the environment (settings_window), so a key that cannot be moved yet is
    simply not used until it can. Costs nothing when there is nothing to move (no file, no key).
    Never raises."""
    try:
        base_url = ConfigManager.get_config_value('model_options', 'api', 'base_url')
        config_key = ConfigManager.get_config_value('model_options', 'api', 'api_key')
        result = credentials.migrate_dotenv(credentials.dotenv_candidates(), base_url,
                                            config_key=config_key)
        if result.config_cleared:
            ConfigManager.set_config_value(None, 'model_options', 'api', 'api_key')
            ConfigManager.save_config()
        credentials.adopt_file_entries()
        credentials.prefetch(base_url)
    except Exception as error:  # noqa: BLE001 -- start-up goes on without the key
        print(f'Startup: moving the API key failed: {type(error).__name__}')


def _thread_running(thread):
    return bool(thread) and thread.isRunning()


RELOAD_POSTPONED = 'Engine reload postponed until the current recording or reload has finished.'      # (the log)
# #448: who may take the engine, a recording that starts (the key listener's thread, or the worker of a
# shortcut or of --record) or a rebuild (the GUI thread). Both look and note what they do with this held, for a few
# assignments only. Nothing that takes time is done inside, so neither thread waits for the other's work.
_ENGINE_TURN = threading.Lock()


def _claim_engine(host):
    """A recording is about to start: from now on a rebuild waits for its end. None, or why it may not start:
    'reloading', or 'starting' when another press is as far as this. _recorder_started() ends the claim."""
    with _ENGINE_TURN:
        if getattr(host, '_backend_reloading', False):
            return 'reloading'
        if getattr(host, '_recorder_starting', False):
            return 'starting'
        host._recorder_starting = True
        return None


def _recorder_started(host):
    """The recorder runs, or could not be started. A rebuild that was put off meanwhile is asked for again: it
    waits for the end of the recording, or begins now when there is none."""
    with _ENGINE_TURN:
        host._recorder_starting = False
        waits = getattr(host, '_backend_reload_pending', False)
    if waits:
        _run_on_gui(host, host.reload_backend_if_pending)


def _unless_held(start):
    """A press of the activation key, on its way to a recording (#355). While `_dictations_held`
    (an update is about to end the program) it starts nothing; while it runs `_activating` says so,
    for update_blockers.find: the recorder is not there yet."""
    @functools.wraps(start)
    def press(self):
        self._activating = True     # before the look at the flag: the updater sets it, then looks here
        try:
            if getattr(self, '_dictations_held', False):
                ConfigManager.console_print('Activation ignored: WhisperNib is being updated.')
                return
            start(self)
        finally:
            self._activating = False
    return press


def _say_ending(host, why):
    """One line in the log that says why the program ends and when (#362), before the clean-up, which can
    take seconds or never return. Only the first reason counts: an update that could not start its
    installer ends through exit_app() as well. SIGTERM (sigterm.py) and what comes from outside
    (_about_to_quit) say their own."""
    if getattr(host, '_ending_said', False):
        return
    host._ending_said = True
    try:
        print(f'Ending at {time.strftime("%Y-%m-%d %H:%M:%S")}: {why}', flush=True)
    except (OSError, ValueError):       # a full disk or a closed log does not keep the program from ending
        pass


def _report_paste(error):
    """On the typing worker: a job of it has failed. That the program ended first is no failure to tell; the text
    is with the recording, on 「修正」."""
    if not isinstance(error, TimeIsOver):
        error_log.report(error, stage='paste')


def _end_typing(host, seconds, correction_s=None):
    """The program ends: close the typing worker. The dictations that are finished and still wait for their
    paste get `seconds` first, all together (#496), also the one that the worker has just taken and that is not
    on the clipboard yet (#511); without one there is no wait. So does a correction on X11, and one that is being
    pasted there gets `correction_s` more (CORRECTION_EXIT_WAIT_S), because the end would stop the deletion of its
    old text half way (#528). Elsewhere a correction is dropped, as the end of a take and the like are everywhere.
    After the time no key goes out and no clipboard is taken
    (InputSimulator.until); a paste under way is InputSimulator.cleanup()'s.

    A correction that has not begun when `seconds` are over does not begin at all: its old text is whole then, and
    one that begins later could not be waited for to its end. At SIGTERM this comes twice; the second time no
    correction is waited for again."""
    typist, simulator = getattr(host, 'typist', None), getattr(host, 'input_simulator', None)
    if typist is None:
        return
    if correction_s is None:
        correction_s = CORRECTION_EXIT_WAIT_S
    again = getattr(host, '_typing_ends', False) is True
    host._typing_ends = True

    def is_a_dictation(work, args):
        work = getattr(work, '__wrapped__', work)       # (debug_trace)
        text = (args[0] if work == simulator.typewrite else
                args[1] if work == getattr(host, '_deliver_session', None) else None)
        return bool(text and text.strip())

    def deletes_key_by_key(work, _args):
        return (not again and getattr(work, '__name__', None) == WhisperWriterApp._paste_correction.__name__
                and simulator.route.WAITS_WHILE_DELETING)

    def paste_them():
        corrections = []

        def wanted(*job):
            if deletes_key_by_key(*job):
                corrections.append(job)
            return is_a_dictation(*job) or deletes_key_by_key(*job)
        running, begun = typist.running(), time.monotonic()     # (before: what waits behind it gets its time too)
        deadline = begun + seconds + (correction_s if running and deletes_key_by_key(*running) else 0)

        def in_time(work, *args, **kwargs):
            simulator.until(begun + seconds if deletes_key_by_key(work, args) else deadline, work, *args, **kwargs)
        waits = typist.keep_only(wanted, in_time) > 0
        running = typist.running()          # (after keep_only: none is missed between the two)
        if running is not None and is_a_dictation(*running):
            waits = simulator.limit_what_has_not_begun(deadline) or waits
        elif running is not None and deletes_key_by_key(*running):
            corrections.append(running)
            simulator.limit_what_has_not_begun(begun + seconds)     # (it may wait for the paste before it, for 4 s)
        # (the deadline is for the beginning: a deletion that begins right before it gets its time as well)
        limit = deadline - begun if not corrections else seconds + correction_s
        if waits or corrections:
            route = simulator.route
            if corrections:
                route.delete_by = begun + limit - PASTE_AFTER_DELETION_S
            route.begin_the_end()

            def through():
                return typist.drain(0) and not route.not_read_yet()
            sign = None
            if getattr(host, '_exit_chosen', False):    # (not at a SIGTERM or the end of the session)
                sign = exit_sign.ExitSign(tr('Finishing the last text. WhisperNib closes right after.'),
                                          begun, limit)
                through = sign.watch(through)
            try:
                route.wait_at_the_end(through, limit)
            finally:
                if sign is not None:
                    sign.close()
            if not typist.drain(0):
                print(f'Exit: not every text that waited was pasted within {limit:g} s')
    try:
        if simulator is not None:
            _run_logged('the dictations that wait for their paste', paste_them)
    finally:
        typist.close()


def _end_paste(host):
    """After the event loop, when something else ended the program (an installer, SIGTERM): what
    begin_cleanup() does for a paste under way. Without it the program in front, which has the key
    already, finds neither the dictated text nor the user's own on the clipboard (#285). It takes as long
    as the paste's route says (InputSimulator.cleanup): on Windows up to 4 s, on Linux no time. A dictation that
    waits behind it gets WAITING_PASTE_OUTSIDE_S, which is part of those 4 s."""
    _end_typing(host, WAITING_PASTE_OUTSIDE_S, CORRECTION_EXIT_WAIT_OUTSIDE_S)
    simulator = getattr(host, 'input_simulator', None)
    if simulator is not None:
        _run_logged('the paste', simulator.cleanup)


def _pressed_in_long_wait(host):
    """#357: the hotkey while `host.result_thread` waits for a slow server past the usual limit, in
    every recording mode: the first press only says how to give the text up, a second one soon after
    does it. False when there is no such wait: the key means what it always does. Any thread."""
    press = getattr(host.result_thread, 'press_in_long_wait', None)
    answer = press() if press is not None else None
    if answer == api_watch.ASKED:
        message = tr(LONG_WAIT_PRESSED).format(seconds=int(api_watch.PRESS_AGAIN_S)) + _then_the_recording()
    elif answer == api_watch.GIVEN_UP:
        message = tr(LONG_WAIT_GIVEN_UP_KEPT if _recordings_kept() else LONG_WAIT_GIVEN_UP)
    else:
        return False
    _run_on_gui(host, lambda: host.notify(TRAY_HINT_TITLE, message))
    return True


def _recordings_kept():
    """With 0 nothing of a dictation gets to the disk (transcription.keep_recording), also not one that has
    no text."""
    return bool(ConfigManager.get_config_value('misc', 'save_recordings'))


def _then_the_recording():
    """The sentence of a long wait's notice about the recording of a text that is given up."""
    return '\n' + tr(LONG_WAIT_KEPT if _recordings_kept() else LONG_WAIT_NOT_KEPT)


def _end_dictation(thread):
    """After the event loop (#285): cancel the dictation that still runs, if any, and wait
    DICTATION_EXIT_WAIT_S for its thread. False when it runs on: the wait for a server ends at once
    (#357), but a transcription on this computer cannot be broken off. The process must not end in
    the usual way then, where Qt destroys the thread: that aborts it, and systemd (Restart=on-failure) starts the program again after an Exit."""
    if not _thread_running(thread):
        return True
    thread.cancel()
    return thread.wait(int(DICTATION_EXIT_WAIT_S * 1000))


def _end_after_sigterm(host):
    """After the event loop, when SIGTERM ended it (#318): what cleanup() does, then the end of the
    process itself. Its usual end hung three times out of three, after Python was gone: the exit functions
    and destructors of the C libraries ran with the engine still loaded. Never returns, whatever fails.

    What hard_exit() skips, and who does it here:
    - the interpreter's wait for its thread pools: _finish_pools(). They write the day's counts, the token
      rates, a change of the dictionary and the recordings.
    - our atexit functions: WhisperCppBackend.close() is in cleanup(); worker_relay's only protects
      objects that the interpreter would destroy
    - child processes: cleanup() ends whisper-server; the kernel ends it and FFmpeg with us in any case
      (pdeathsig)
    - lines of the log: hard_exit() flushes them itself"""
    from whispernib import updater
    try:
        finish = lambda: _run_logged('the recordings', _finish_recordings)  # noqa: E731 -- without cleanup()
        try:
            finish = host.begin_cleanup()
        finally:
            # before finish(): the engine may take the rest of sigterm.LIMIT_S
            _run_logged('the files written in the background', _finish_pools)
            _run_logged('the clean-up', finish)
    except Exception as error:  # noqa: BLE001 -- nothing may stop the end
        print(f'Exit: the clean-up failed: {error!r}')
    finally:
        updater.hard_exit(0)


def _finish_pools():
    """What the interpreter does at its end: every ThreadPoolExecutor ends its queue. Python has no public
    name for it, and not every pool has an owner that can be asked."""
    from concurrent.futures import thread
    thread._python_exit()


def _warm_opencc_in_background():
    """Build the OpenCC converter for the current settings on a daemon thread.

    Only when a config is set and the Python package does the conversion (frozen builds, or no
    `opencc` executable on PATH); the command line tool has nothing to build. A build holds the
    GIL for about 90 ms, so it runs on its own thread, never on the GUI thread.
    """
    config = ConfigManager.get_config_value('post_processing', 'opencc_config')
    if not config or config == 'off' or not opencc_uses_package():
        return
    threading.Thread(target=warm_opencc, args=(config,), name='opencc-warm', daemon=True).start()


def _prefetch_server_version():
    """Start the /health probe of the configured API server (#22) on a daemon thread, so that
    the dictation path finds the server's capabilities in the cache and never waits for them; then
    what its models can do (server_details, #383). Nothing for a local engine or for the OpenAI API
    (both skip it). A module function, so the stub hosts that borrow _engine_loaded need nothing new."""
    if ConfigManager.get_config_value('model_options', 'use_api'):
        server_details.prefetch(ConfigManager.get_config_value('model_options', 'api', 'base_url'))


def _may_change_the_preview(changed):
    """Whether one of the settings saved decides if whisper-server gets the preview's adapter: the
    preview's own, and with the preview on the dictation language."""
    return 'misc.whisper_stream_preview' in changed or (
        'model_options.common.language' in changed
        and ConfigManager.get_config_value('misc', 'whisper_stream_preview') is True)


def _preview_changes_engine(host):
    """Whether the live preview setting or the dictation language that was just saved needs
    whisper-server started again (#208): its adapter is a start flag, the preview has a model
    precision of its own, and there is none for a language that is not Chinese. False
    where the setting starts and stops nothing (another engine, a model without an adapter), so
    those engines are not rebuilt for it."""
    options = _model_options() or {}
    if options.get('use_api') or (options.get('local') or {}).get('backend') != 'whispercpp':
        return False
    opts = getattr(getattr(host, 'local_model', None), 'opts', None)
    if not isinstance(opts, Mapping):       # being built, perhaps with the old value; or none at all
        return bool(getattr(host, '_engine_loading', False)
                    or getattr(host, '_backend_reloading', False))
    from whispernib import transcription
    try:
        wanted = transcription.whispercpp_options()
    except models.NoModel:
        return False
    return any(wanted.get(key) != opts.get(key) for key in ('model_path', 'stream_adapter'))


def _preview_problem(options, engine):
    """The Status page's sentence about the live preview (#208): why there is none, or that it runs
    as q8_0 because f16 did not fit; '' when there is nothing to say.

    The preview is on for everybody (#235), so what no click changes and what lasts, such as a
    computer without a GPU or an API, is said under the switch alone. Named here are a reason a click
    can help with (whispercpp_preview.need gives a fix) and a preview that was tried and failed, which
    is an error nobody would look for under the switch. No model at all has its own notice here."""
    from whispernib import whispercpp_preview
    needed = whispercpp_preview.need(
        options, ConfigManager.get_config_value('misc', 'whisper_stream_preview') is True,
        ConfigManager.get_config_value('misc', 'status_indicator') is not False, engine)
    if needed.state.ready:
        return whispercpp_preview.text(needed.state)
    reason = needed.state.reason
    if reason == whispercpp_preview.NO_MODEL or (
            needed.fix is None and reason not in whispercpp_preview.TRIED_AND_FAILED):
        return ''
    return whispercpp_preview.need_text(needed)


# How long the Status page's sentence about the preview holds while nothing it knows of changed: a
# file put into the models folder by hand shows after this.
PREVIEW_PROBLEM_KEEP_S = 10.0


def _preview_sentence(host, options, engine):
    """`_preview_problem` for the Status page, which asks every second on the GUI thread. The
    preview is on by default (#235), so the answer often needs a look at the disk: a worker looks,
    and the last answer is returned meanwhile ('' before the first)."""
    from whispernib import whispercpp_preview
    off_gui = getattr(host, '_run_off_gui', None)       # a bare host (a test's) has none
    if off_gui is None or ConfigManager.get_config_value('misc', 'whisper_stream_preview') is not True:
        host._preview_kept = None
        return ''
    facts = whispercpp_preview.engine_facts(engine)
    key = (options, ConfigManager.get_config_value('misc', 'status_indicator'), facts)
    kept = getattr(host, '_preview_kept', None)         # (key, when it was asked, text)
    now = _clock_of(host)()
    if kept is None or kept[0] != key or now - kept[1] > PREVIEW_PROBLEM_KEEP_S:
        kept = host._preview_kept = (copy.deepcopy(key), now, kept[2] if kept is not None else '')

        def done(text, error):
            if host._preview_kept is kept:              # else a newer question is on its way
                host._preview_kept = (kept[0], kept[1], text if error is None else '')
                refresh = getattr(getattr(host, 'settings_window', None), 'refresh_status', None)
                if text != kept[2] and callable(refresh):
                    refresh()
        off_gui(lambda: _preview_problem(kept[0][0], facts), done)
    return kept[2]


def _brings_the_preview(host, path):
    """Whether the file at `path`, just downloaded, is what the live preview was waiting for, so
    that the engine has to start again with it (#235)."""
    from whispernib import whispercpp_preview
    if ConfigManager.get_config_value('misc', 'whisper_stream_preview') is not True:
        return False
    name = os.path.basename(path)
    failed = model_check.failed_beside(getattr(host, 'local_model', None))
    if failed is not None and failed[0] == path:
        return True                     # a damaged model file was replaced under the same name
    adapter = next((a for a in models.ADAPTER_ASSETS if a.file == name), None)
    asset = adapter or models.asset_of(path)
    in_use = models.asset_of(models.resolve_model(models.configured_model_path(_model_options())).path)
    if asset is None or in_use is None or asset.round != in_use.round:
        return False
    facts = whispercpp_preview.engine_facts(getattr(host, 'local_model', None))
    if (adapter is not None and facts is not None and facts.opts.get('stream_adapter') == path
            and facts.preview is not None and not facts.preview.ready):
        return True                     # a damaged file was replaced under the same name
    return _preview_changes_engine(host)


def _tell_window_the_engine_changed(host):
    """The settings window says what the live preview needs (#235), and that depends on the engine."""
    changed = getattr(getattr(host, 'settings_window', None), 'engine_changed', None)
    if callable(changed):
        changed()
    unused = getattr(host, 'unused_models', None)
    if unused is not None:
        unused.outdate()            # #309: the model that runs now is in use
    _run_logged('the advice about the device', lambda: _look_at_the_device(host))
    _waiting_may_differ(host)


DEVICE = 'model_options.whispercpp.device'


def _look_at_the_device(host):
    """#307: device_advice exists only where the engine computes on an integrated GPU, or on the
    processor because the user followed that advice."""
    engine, advice = getattr(host, 'local_model', None), getattr(host, 'device_advice', None)
    if advice is None:
        opts = getattr(engine, 'opts', None)
        on_cpu = isinstance(opts, dict) and opts.get('use_gpu') is False
        if getattr(engine, 'integrated', False) is not True and not on_cpu:
            return
        from whispernib import device_advice
        if not device_advice.concerns(engine):
            return
        advice = host.device_advice = device_advice.DeviceAdvice(
            lambda: getattr(host, 'local_model', None), lambda: _nothing_to_do(host),
            lambda: bool(ConfigManager.profile_setting(DEVICE.split('.'))),
            lambda message: host.notify(TRAY_HINT_TITLE, message,
                                        lambda: host._ensure_settings_window().open_status()),
            parent=host if isinstance(host, QObject) else None)
        advice.changed.connect(lambda: _refresh_status_page(host))
    advice.engine_changed()


def _refresh_status_page(host):
    window = getattr(host, 'settings_window', None)
    if window is not None:
        window.refresh_status()


def _nothing_to_do(host):
    """Whether nothing is recorded, transcribed, loaded or waiting."""
    from whispernib import engine_gate
    gate, queue = engine_gate.GATE.state(), getattr(host, 'transcripts_queue', None)
    recording = getattr(host, 'program_recording', None)
    return not (gate['holder'] or gate['waiting_dictation'] or gate['paused_reasons']
                or (queue is not None and queue.active())
                or (recording is not None and recording.recording())
                or _thread_running(getattr(host, 'result_thread', None))
                or getattr(host, '_engine_loading', False) or getattr(host, '_backend_reloading', False))


def _remind_key_expiry():
    """Tell the tray that the app key of the configured API server expires soon (#48 A6), at most
    once a local day (key_health.remind_expiry keeps the day). Nothing for a local engine. Never
    raises: a reminder is not worth a start-up failure."""
    try:
        if ConfigManager.get_config_value('model_options', 'use_api'):
            key_health.remind_expiry(ConfigManager.get_config_value('model_options', 'api', 'base_url'))
    except Exception as error:  # noqa: BLE001 -- start-up goes on without the reminder
        print(f'Startup: the key expiry reminder failed: {type(error).__name__}')


def _backend_reports_activity(listener):
    backend = getattr(listener, 'active_backend', None)
    # `listening` is the backend's own word that its listeners are running now (#84); one that
    # does not say (a test stub) is taken at its `reports_activity`
    return bool(getattr(backend, 'reports_activity', False)
                and getattr(backend, 'listening', True))


def _clock_of(host):
    """The host's own clock when a test installed one, else the monotonic clock."""
    return getattr(host, '_clock', None) or time.monotonic


def _ipc_handler(app, sock):
    """A readyRead slot bound to its own socket."""
    return lambda: app.on_ipc_ready(sock)


def _ipc_deadline(sock):
    """The slot that drops a silent client. Not `sock.abort` itself: that is no Qt slot, so PySide
    tries to add it to the object, cannot for one that Qt made, and prints a line for every client."""
    return lambda: sock.abort()


def _release_unreachable_lock():
    """This primary cannot be reached on its socket, so a later launch could only ever report
    it as not responding: let go of the single-instance lock, and the guard is off for this
    run (round 5, code review; design note §5.3). A second launch then starts normally."""
    single_instance.release()          # harmless when no lock is held (guest, guard off)
    print('Single instance: the local socket is unusable, so the guard is off for this run.')


def _is_replay_run(argv):
    """`--replay` on the command line, bare or as `--replay=<wav>`: such a run is a guest
    (docs/single-instance-design.md §6.3). Read here rather than through debug_trace, which
    main reaches only through install_log_stamps() and attach() (tests/test_debug_trace.py)."""
    flag = debug_trace.REPLAY_FLAG
    return any(item == flag or item.startswith(flag + '=') for item in argv)


def report_not_responding(title=NOT_RESPONDING_TITLE, message=NOT_RESPONDING_MESSAGE):
    """Tell the user that another WhisperWriter holds the lock but was not woken: by default
    because it does not answer; report_cannot_wake() passes the no-socket texts.

    The interface language is the system's: reading the ui_language setting would mean
    ConfigManager.initialize(), which may upgrade and rewrite the configuration file that the
    other, running process owns."""
    print(f'{title}. {message}')
    # Windows brings the first window of a program to the front by itself only for a while after
    # the program was started, and this one was started up to two minutes ago (measured, #137,
    # design note §6.4). So this process passes its right to take the foreground on to itself
    # while it still has it, which is until its first window is shown, and asks for the
    # foreground once the dialog is there. 0 ms: the first turn of the dialog's own loop.
    single_instance.allow_foreground(os.getpid())
    app = QApplication.instance() or QApplication(sys.argv)
    apply_theme(app)
    i18n.apply(None, app)
    asking = QTimer()
    asking.setSingleShot(True)
    asking.timeout.connect(_bring_dialog_to_front)
    if sys.platform == 'win32':
        asking.start(0)
    try:
        Modal.message(None, tr(title), tr(message))
    finally:
        asking.stop()


def _window_handle(window):
    """The native handle of `window` if it has one (0 otherwise); never creates one."""
    try:
        return int(window.internalWinId() or 0)
    except (AttributeError, RuntimeError, TypeError):    # a stand-in, or the C++ object is gone
        return 0


def _bring_dialog_to_front():
    """SetForegroundWindow, through Qt. Windows refuses when the user has gone on to work in
    another window meanwhile, and that is right."""
    dialog = Modal.running() or QApplication.activeModalWidget()
    if dialog is not None:
        window = dialog.window()        # a Modal is in a window of its own or in the program's
        window.raise_()
        window.activateWindow()


def report_still_starting():
    """The running copy was still starting when the longest wait ran out (#137)."""
    report_not_responding(STILL_STARTING_TITLE, STILL_STARTING_MESSAGE)


def report_cannot_wake():
    """Another WhisperWriter runs, and this user has no local socket to wake it with."""
    report_not_responding(CANNOT_WAKE_TITLE, CANNOT_WAKE_MESSAGE)


class WhisperWriterApp(QObject):
    # A notice raised on an engine thread, delivered to the GUI thread (queued).
    backendNotice = Signal(str, str)
    # A callable produced on a worker thread, to be run on the GUI thread.
    guiJob = Signal(object)

    # Whether the "still in the tray" hint was given; an instance flag shadows this default.
    _tray_hint_shown = False
    # A guest (--replay) runs next to the real app without the single-instance lock, so it
    # neither removes nor takes the correction socket.
    guest = False
    # Whether this is the program itself, which finishes the deletions of an earlier run (#358). Only the
    # __main__ block says so: a test that loads the engine of a stand-in must not get to real recordings.
    finishes_deletions = False

    # ----------------------------------------------------------------------------------
    # construction
    # ----------------------------------------------------------------------------------
    def __init__(self, config_seeded=False, guest=False):
        super().__init__()
        # The time before this line is the imports, the single-instance claim and the log set-up.
        log_startup_phase('app start')
        self.guest = guest
        # Qt allows only one application object per process. single_instance.claim() shuts down
        # the QCoreApplication it makes while it waits for the lock (a restart's hand-over, #57),
        # so normally there is none here; an existing one is reused.
        self.app = QApplication.instance() or QApplication(sys.argv)
        # #281: an installer or the end of the Windows session ends the program through this signal
        # and not through exit_app(). #248: from now on, not only once the tray icon is there.
        self.app.aboutToQuit.connect(self._about_to_quit)
        self._end_window = _window_that_hears_the_end()
        # The theme comes before any widget so that every widget is born with its font.
        apply_theme(self.app)
        keep_running_without_windows(self.app)
        # Relative to the working directory, unlike the tray's icons (bundle-relative).
        self.app.setWindowIcon(QIcon(os.path.join('assets', 'whispernib-logo.png')))

        ConfigManager.initialize()
        _run_logged('the administrator switch', _note_admin_layer)
        if not guest:       # #252: a whisper.cpp path that points nowhere, before the engine
            _run_logged('the shipped files', shipped_files.repair)
        _prepare_api_key()      # #48: before anything reads the key
        # 0.2.1 #63: the folder downloads go to and the model path's picker opens in; a
        # failure is logged and nothing else.
        models.ensure_models_dir()

        self.chime = Chime(self)
        self.chime.failed.connect(
            lambda reason: self.notify(TRAY_HINT_TITLE, tr(CHIME_FAILED).format(reason=reason)))

        language = i18n.apply(ConfigManager.get_config_value('misc', 'ui_language'), self.app)
        print(f'Interface language: {language}')
        # #545: the saved model path as last seen, to know when the user goes back to 「自動」
        self._chosen_model = _chosen_model_path()
        if not guest:       # the automatic choice of today is kept: later downloads do not move it
            _run_logged('the automatic model', _settle_model)
        log_startup_phase('Qt ready')
        self._startup_steps = StartupSteps()

        first_run = config_seeded or not ConfigManager.config_file_exists()

        # #69: the settings window and the correction popup are built after the tray and the
        # first engine, in _build_deferred() (queued by _engine_loaded), or earlier by whoever
        # needs one first (_ensure_settings_window / _ensure_correction_popup).
        self.settings_window = None
        self.correction_popup = None
        self.load_times = load_times.LoadTimes(app_paths.load_times_path())
        self.initialize_components()

        if first_run:
            print('No configuration file was found; using the default settings.')
            self.show_window()
        else:
            self._tray_hint_shown = True
            self.notify(TRAY_HINT_TITLE, tr(LAUNCH_HINT_MESSAGE))

    # ----------------------------------------------------------------------------------
    # the window
    # ----------------------------------------------------------------------------------
    def connect_window(self):
        window = self.settings_window
        window.settings_closed.connect(self.on_window_closed)
        window.settings_applied.connect(self.on_settings_applied)
        window.restart_requested.connect(self.restart_app)
        window.correctionPopupRequested.connect(self.open_correction_popup_from_tray)
        window.transcriptsRequested.connect(self._ensure_transcripts_view)
        window.simulateErrorRequested.connect(self.on_simulate_error)
        shipped_file = getattr(window, 'shippedFileChosen', None)
        if shipped_file is not None:
            shipped_file.connect(self.reload_backend)
        model_review = getattr(window, 'modelReviewRequested', None)
        if model_review is not None:
            model_review.connect(self.open_model_review)
        redownload = getattr(window, 'redownloadModelRequested', None)
        if redownload is not None:
            redownload.connect(self.redownload_failed_model)
        device_answered = getattr(window, 'deviceAnswered', None)
        if device_answered is not None:
            device_answered.connect(self.on_device_answered)
        # #254: the view that places the label does not open during a dictation, and names its
        # windows while it is open
        ask_recording = getattr(window, 'set_recording_provider', None)
        if ask_recording is not None:
            ask_recording(self._dictation_under_way)
        if getattr(window, 'place_windows_changed', None) is not None:
            self.watch_place_windows(window)

    def on_device_answered(self, what):
        """#307: a button of the question on the 「狀態」 page. It writes the setting as the form does."""
        device = self.device_advice.answer(what)
        if device is not None and not self.settings_window.change_one(DEVICE, device):
            self.device_advice.not_changed(what)

    def _ensure_settings_window(self):
        """The settings window, built now when it does not exist yet (#69: it is built after the
        tray, so a tray click, a wake request or the first-run notice that comes first builds it
        on the spot). GUI thread; never returns None."""
        window = getattr(self, 'settings_window', None)
        if window is not None:
            return window
        steps = StartupSteps(min_s=0)
        begun, self._begun_window = getattr(self, '_begun_window', None), None
        if begun is not None:
            begun.finish()              # #409: the idle queue was at it
        window = self.settings_window = begun if begun is not None else AppWindow()
        # #120: Windows only, a no-op elsewhere; the host keeps the filter alive.
        self.client_cursor = win_cursor.install(window, getattr(self, 'app', None))
        steps.mark('settings window')
        self.connect_window()
        if getattr(self, 'model_news', None) is not None:
            window.show_model_news(self.model_news)     # #156
        if getattr(self, '_components_ready', False):
            self._attach_built_window()
        steps.mark('wiring')
        log_startup_phase('settings window ready', steps.detail())
        return window

    def _settings_window_in_pieces(self):
        """For the idle queue (#409): all of the window at once keeps the GUI thread for 1 to 4 s, and the
        label of a dictation and the tray wait (the recording does not, see on_activation). Nobody sees it
        before it is complete: `settings_window` stays None, and `_ensure_settings_window()` ends what was
        begun."""
        if getattr(self, 'settings_window', None) is not None:
            return
        window = self._begun_window = AppWindow(at_once=False)
        try:
            yield
            while self._begun_window is window and window.build_piece():
                yield
        except Exception:
            self._begun_window = None       # half a window is of no use: the next one is built anew
            raise
        self._ensure_settings_window()

    def _ensure_correction_popup(self):
        """The correction popup, built now when it does not exist yet (after the settings
        window, whose correction state it shares). GUI thread; never returns None."""
        popup = getattr(self, 'correction_popup', None)
        if popup is not None:
            return popup
        window = self._ensure_settings_window()
        steps = StartupSteps(min_s=0)
        shared = getattr(window, 'correction_state', None)
        popup = self.correction_popup = CorrectionPopup(
            state=shared if isinstance(shared, CorrectionState) else None)
        popup.paste_requested.connect(self.paste_correction)
        popup.target_for = self.input_simulator.target_for      # #254: noted as a dictation's is
        self.input_simulator.last_paste.popup_active = popup.in_use
        steps.mark('correction popup')
        log_startup_phase('correction popup ready', steps.detail())
        return popup

    def _build_deferred(self):
        """What start-up leaves until after the tray and the first engine (#69), for quiet moments (#409):
        the window, the correction popup and the pages of the window."""
        if getattr(self, '_shutting_down', False):
            return
        # not before: what the start itself needs is not a pause of the window
        _run_logged('the watch for pauses', lambda: _watch_pauses(self))
        _run_logged('the watch for the pace', lambda: _watch_pace(self))
        _run_logged('the work for a quiet moment', lambda: _start_idle_queue(self))

    def _attach_built_window(self):
        """Everything the window is given once it and the components both exist: the providers
        it pulls from, key capture, the hotkey controller, and the state it missed while it was
        not built (an engine load in progress, the model review notice)."""
        window = self.settings_window
        self.attach_key_capture()
        self.attach_window()
        controller = getattr(self, 'hotkey_controller', None)
        if controller is not None:
            window.set_hotkey_controller(controller)
        reloading = getattr(self, '_reloading_state', None)
        if reloading is not None:
            self._show_reloading(*reloading)
        _show_engine_notice_line(self)
        _attach_late_transcriber(self)
        if not getattr(self, '_engine_loading', True):
            _run_logged('the model review notice', self.refresh_model_review)

    def attach_window(self):
        """Give the window the providers it pulls its live facts and actions from."""
        window = self.settings_window
        window.set_runtime_provider(self.runtime_facts)
        window.set_log_folder_opener(self.open_log_folder)
        window.set_status_provider(self.status_facts)
        window.set_resource_sampler(self.resource_sampler)
        if getattr(self, 'daily_stats', None) is not None:
            window.set_activity_source(self.daily_stats.snapshot)
        if getattr(self, 'token_rates', None) is not None:
            window.set_token_rate_source(self.token_rates.rates)
        window.set_model_controller(self.model_controller)
        if hasattr(window, 'set_engine_provider'):
            window.set_engine_provider(lambda: getattr(self, 'local_model', None))      # #235
        if hasattr(window, 'set_unused_models'):
            window.set_unused_models(getattr(self, 'unused_models', None))      # #309
        view = getattr(self, 'transcripts_view', None)
        if view is not None:
            window.set_transcripts_view(view)
        controller = getattr(self, 'update_controller', None)
        if controller is not None:
            window.set_update_controller(controller, '')
        else:
            window.set_update_controller(None, getattr(self, 'update_reason', None)
                                         or NO_UPDATER_REASON)

    def show_window(self):
        # #191: what each opening did, so a click that "did nothing" leaves evidence: whether the
        # window was built for it, how long it took, and (Windows) where the window ended up.
        started = time.monotonic()
        built = getattr(self, 'settings_window', None) is None
        window = self._ensure_settings_window()
        window.bring_to_front()
        ms = (time.monotonic() - started) * 1000
        where = win_tray_select.front_state(_window_handle(window))
        print(f'Window: opened in {round(ms)} ms{" (built now)" if built else ""}'
              f'{f", {where}" if where else ""}')

    def on_window_closed(self):
        if self._tray_hint_shown:
            return
        self._tray_hint_shown = True
        self.notify(TRAY_HINT_TITLE, tr(TRAY_HINT_MESSAGE))

    def open_updates_page(self):
        """#144: the tray's update item and a click on an update notification end here."""
        self._ensure_settings_window().open_updates()

    def notify(self, title, message, on_click=None):
        """Log a notice and, when a tray exists, show it as a balloon (which can be missed), with
        `on_click()` called when it is clicked. False when there was no balloon to show.
        GUI thread only (#52): another thread goes through _on_gui(lambda: self.notify(...))."""
        gui_thread.assert_gui_thread('WhisperWriterApp.notify')
        print(f'{title}: {message}')
        tray = getattr(self, 'tray', None)
        if tray is None:
            return False
        return tray.show_message(title, message, *(() if on_click is None else (on_click,)))

    # ----------------------------------------------------------------------------------
    # failures (0.3.0 #69): the toast, the label's reason, the 診斷 page
    # ----------------------------------------------------------------------------------
    def _error_reported(self, entry):
        """error_log's listener: called on the thread that reported (a recorder, the typing
        worker, an engine worker, the GUI thread). What it shows is Qt's, so it goes to the GUI
        thread, in the order the reports were made."""
        _run_on_gui(self, lambda: self.show_error(entry))

    def _ensure_error_toaster(self):
        toaster = getattr(self, 'error_toaster', None)
        if toaster is None:
            toaster = self.error_toaster = ErrorToaster()
            toaster.detailsRequested.connect(self.show_error_details)
        return toaster

    def show_error(self, entry):
        """GUI thread: one logged failure becomes the toast (counted up when the same category
        failed within a minute), a refreshed list on the open 診斷 page and the label's reason.
        A quiet code (`error_log.QUIET_CODES`: the user was already told, #84) is only listed.

        The label says the reason of a failure the recorder reports itself (the 'error' status
        follows from the recorder: set_error_reason only tells it what to say). A paste or an
        engine load has no such status, so the label is shown here. While a recording is on, the
        REC label is not taken away: the reason stands beside it, in red (#434). A failed paste says
        what to do, not only that it failed (error_log.entry_label). Of a correction that had deleted
        the old text already, paste_correction() has said it (`told`). A take retried on the CPU went
        through: a toast, no error label."""
        gui_thread.assert_gui_thread('WhisperWriterApp.show_error')
        if getattr(self, '_shutting_down', False):
            return          # Exit was chosen: the windows are going, a report now has nobody to show it
        update_blockers.note_failure(self, entry)
        quiet = entry.get('code') in error_log.QUIET_CODES
        if not quiet:
            self._ensure_error_toaster().notify(entry)
        refresh = getattr(getattr(self, 'settings_window', None), 'refresh_recent_errors', None)
        if callable(refresh):
            refresh()
        indicator = getattr(self, 'rec_indicator', None)
        if (quiet or not indicator or entry.get('fallback') or entry.get('category') == error_log.EXPORT
                or entry.get('code') in error_log.WARNING_CODES or entry.get('told')):
            return          # a failed save (#67) says nothing to the recording label
        reason = error_log.entry_label(entry)
        if entry.get('stage') not in error_log.STANDALONE_STAGES:
            indicator.set_error_reason(reason)
        elif not _thread_running(getattr(self, 'result_thread', None)):
            indicator.set_error_reason(reason)
            indicator.updateStatus('error')
        else:
            indicator.show_notice(reason, theme.RED, icon='warning-circle')

    def show_error_details(self):
        """The toast's 「詳細」: the 診斷 page, where the failure is listed."""
        self._ensure_settings_window().show_diagnostics()

    def on_simulate_error(self, kind):
        """The dev menu armed a simulated failure (simulate.py). The `model-load` one happens at
        the next engine build, so the engine is rebuilt now; the others wait for their take."""
        if kind == 'model-load':
            self.reload_backend()

    # ----------------------------------------------------------------------------------
    # components
    # ----------------------------------------------------------------------------------
    def initialize_components(self):
        self._backend_reload_pending = False
        self._backend_reloading = False
        self.last_transcription_s = None
        self._gui_job_connected = False
        # Connected here, on the GUI thread and before the listener exists: _on_gui() is called
        # from the listener's thread and must never make the connection itself (two threads
        # racing the check would connect twice and run every job twice).
        self._connect_gui_jobs()
        # The "server is older" warning comes from the probe's thread; show it on the GUI thread.
        server_version.set_notifier(
            lambda title, message: self._on_gui(lambda: self.announce_server_notice(title, message)))
        self._connect_key_health()
        # True until _engine_loaded(): this run's first engine does not exist yet (#50). Set
        # before the listener exists, which delivers chords from its constructor on: a chord
        # pressed before load_engine() must get the loading notice too, not a recording that
        # builds an engine of its own.
        self._engine_loading = True
        self._engine_ready_callbacks = []
        # #78: after the first engine (never during its load), the one-time "new model" notice;
        # a callback, so _engine_loaded() itself is unchanged. A guest never shows it.
        if not self.guest:
            self._engine_ready_callbacks.append(
                lambda: QTimer.singleShot(0, lambda: _run_logged(
                    'the new-model notice', lambda: _offer_new_model(self))))
            self._engine_ready_callbacks.append(
                lambda: QTimer.singleShot(0, lambda: _run_logged(
                    'the Wayland notice', lambda: _show_wayland_notice(self))))
            self._engine_ready_callbacks.append(
                lambda: QTimer.singleShot(0, lambda: _run_logged(
                    'the missing files notice', lambda: _show_missing_files_notice(self))))
        # The error of the last failed engine build (first load or rebuild), None once one
        # succeeds: while set, an activation shows it instead of recording with no engine.
        self._engine_error = None
        # Hand-over of the first engine between its worker and cleanup() (see load_engine).
        self._engine_lock = threading.Lock()
        self._arriving_engine = None

        # #69: the steps up to the tray are timed; a test double built without __init__ has none
        steps = getattr(self, '_startup_steps', None) or StartupSteps()
        steps.mark('window signals')
        self.resource_sampler = ResourceSampler(parent=self)
        # The per-day dictation counters (#16). A guest (--replay) is not the user dictating.
        self.daily_stats = None if self.guest else daily_stats.default()
        # The ring of output token rates behind the status page's chart (#27); a guest's
        # takes are not the user's.
        self.token_rates = None if self.guest else token_rate.default()
        # #150: the check for a regular clicking noise in the microphone; none for a guest (a
        # replayed file says nothing about the microphone). It warns on its own thread, which hands
        # the notification to the GUI thread.
        # A continuous session's warning waits for the session's text (mic_noise.WarningGate).
        self.mic_gate = mic_noise.WarningGate(self._show_mic_warning)
        self.mic_noise = None if self.guest else mic_noise.MicNoiseWatch(
            on_warning=self.mic_gate.warn)
        mic_noise.set_current(self.mic_noise)
        self.input_simulator = InputSimulator()
        # a job that raises (the paste) is a failure the user is told about (#69)
        self.typist = OrderedWorker('typing', on_error=_report_paste)
        # every failure, from whichever thread, comes out as a toast and the label's reason (#69)
        self._error_listener = self._error_reported
        error_log.add_listener(self._error_listener)
        steps.mark('workers')

        # The listener delivers chords from the moment it exists (an explicitly configured
        # backend is started by KeyListener's own constructor), and on_activation reads all
        # three of these; so they exist first. The engine arrives later, from load_engine().
        self.result_thread = None
        self._last_activation = float('-inf')
        self.local_model = None

        # #426: where evdev must be imported, it listens only after import_evdev() below
        self.key_listener = KeyListener(on_gui=self._on_gui)
        self.key_listener.add_callback('on_activate', self.on_activation)
        self.key_listener.add_callback('on_deactivate', self.on_deactivation)
        last_paste = self.input_simulator.last_paste
        last_paste.monitor_ok = lambda: _backend_reports_activity(self.key_listener)
        last_paste.desktop = click_place.this_desktop()
        self.key_listener.add_callback('on_activity', last_paste.on_activity)
        # (the window's recording buttons get the listener in _attach_built_window, #69)
        # Listening before the engine exists is deliberate: a chord pressed while it loads gets
        # the "model is loading" notice (on_activation) instead of nothing at all.
        self.key_listener.start()
        self.start_shortcut_keys()
        steps.mark('key listener')

        self.rec_indicator = None
        self.apply_status_indicator()
        steps.mark('status indicator')

        self.start_ipc_server()
        steps.mark('IPC server')

        self.setup_updater()
        steps.mark('updater')
        self.setup_model_download()
        steps.mark('model download')
        self.create_tray_icon()
        _tray_status_if_any(self, 'loading')
        steps.mark('tray icon')
        log_startup_phase('tray shown', steps.detail())
        self.key_listener.import_evdev()
        # #250: the first start after an update says so now, not when the model is loaded
        self._say_ready = False
        _run_logged('the outcome of the update', lambda: _announce_update(self))

        if sys.platform == 'win32':
            # After the tray, so that what they find can be announced as a notice.
            self.watch_elevated_windows()
            self.setup_correction_hotkey()
        # #69: the window and the popup come after the tray and the first engine (a window
        # handed in beforehand, as the tests do, is wired at once).
        self._components_ready = True
        if getattr(self, 'settings_window', None) is not None:
            self._attach_built_window()
        # _engine_loaded() queues the build, so that it never overlaps the engine's load.
        self._deferred_build_pending = True
        # Last: the engine is built on a worker thread, and everything that needs it (the
        # engine's notices, the first update check) waits for _engine_loaded().
        self.load_engine()

    # ----------------------------------------------------------------------------------
    # building the first engine, off the GUI thread (#50)
    # ----------------------------------------------------------------------------------
    def load_engine(self):
        """Start building this run's first engine on a worker thread; _engine_loaded() takes
        over on the GUI thread when it is done. The GUI thread never waits for it."""
        self._engine_loading = True
        self._first_load_key = load_times.model_key(_model_options())
        self._first_load_started = _clock_of(self)()
        store = getattr(self, 'load_times', None)
        self._show_reloading(True, store.get(self._first_load_key) if store is not None else None,
                             first=True)
        self._run_off_gui(self._load_first_engine, self._engine_loaded)

    def _load_first_engine(self):
        """Worker thread: build the engine, then hand it over under the lock. When Exit or
        Restart came first, close it here: QApplication.quit() has ended the event loop, so
        _engine_loaded() would never run and the engine's whisper-server would be orphaned."""
        # The reporter is this thread's: the model pre-read and the engine's own start-up lines
        # report through it (#51); a rebuild sets none and shows no stages.
        with load_progress.reporting(_load_progress_for(self)):
            model = self._build_engine(None)
        return _hand_over(self, model)

    def _engine_loaded(self, model, error):
        """GUI thread: the first engine is built (or failed). Adopt it, tell the tray, start
        what waited for it, then honour a rebuild that was asked for meanwhile."""
        lock = getattr(self, '_engine_lock', None) or threading.Lock()
        with lock:
            self._engine_loading = False
            self._arriving_engine = None
            if getattr(self, '_shutting_down', False):
                # Exit was chosen while the engine loaded: cleanup() or the worker has closed
                # the engine, which is never adopted.
                return
            if error is None:
                self.local_model = model
        self._show_reloading(False)
        if error is not None:
            # Like a failed rebuild (§11.6): no engine until the next rebuild, and a notice;
            # activations show the failure instead of recording (on_activation).
            self._engine_error = error
            error_log.report(error, stage='model_load')         # #69: the toast, the page
            log_startup_phase('engine failed')
            _tray_status_if_any(self, 'error')
            _notify_engine_failure(self, error)
            _run_logged('the model check', lambda: _begin_failure_check(self, error))
        else:
            self._engine_error = None
            self._engine_diagnosis = None
            _run_logged('the model check', lambda: _check_the_file_beside(self, model))
            self._record_first_load(model)
            self.attach_backend_notices()
            _run_logged('the server version probe', _prefetch_server_version)
            _run_logged('the key expiry reminder', _remind_key_expiry)
            _tray_status_if_any(self, 'idle')
            log_startup_phase('engine ready', _engine_load_detail(model))
            if getattr(self, '_say_ready', False):
                self._say_ready = False
                _run_logged('the notice that dictation is ready', self.update_controller.tell_ready)
        _tell_window_the_engine_changed(self)
        _run_logged('the model review notice', self.refresh_model_review)
        controller = getattr(self, 'update_controller', None)
        if controller is not None:
            # The first update check wants the tray and the engine in place.
            _run_logged('the update controller', controller.start)
        callbacks, self._engine_ready_callbacks = getattr(self, '_engine_ready_callbacks', []), []
        for callback in callbacks:
            _run_logged('a callback waiting for the engine', callback)
        _refresh_transcripts_engine(self)
        _start_transcript_sweep(self if getattr(self, 'finishes_deletions', False) is True else None)
        self.reload_backend_if_pending()
        self._schedule_deferred_build()

    def _schedule_deferred_build(self):
        """Queue the window and popup build, once, for after the first engine (#69). Never while
        the engine loads: building them then cost Windows B 5 s of model load (2.7 s -> 8.0 s,
        the GUI thread's Python work competing with the loader and the log reader for the GIL),
        and the hand-over waited behind it. A stub host that never ran initialize_components()
        has nothing pending."""
        if getattr(self, '_deferred_build_pending', False):
            self._deferred_build_pending = False
            QTimer.singleShot(0, self._build_deferred)

    def _record_first_load(self, model):
        """Store how long the first load took, as a rebuild does (§11.6), so the overlay of
        the next load can say how long this model takes."""
        store = getattr(self, 'load_times', None)
        started = getattr(self, '_first_load_started', None)
        if model is None or store is None or started is None:
            return
        store.record(getattr(self, '_first_load_key', None), _clock_of(self)() - started)

    def when_engine_ready(self, callback):
        """Call `callback()` on the GUI thread once the first engine is in place (or failed):
        now when that has already happened, else from _engine_loaded()."""
        if getattr(self, '_engine_loading', False):
            self._engine_ready_callbacks.append(callback)
        else:
            callback()

    def announce_engine_loading(self):
        """GUI thread: the chord was pressed while the model loads; say so on the tray and on
        the REC label, and start nothing."""
        message = tr(ENGINE_LOADING)
        self.notify(TRAY_HINT_TITLE, message)
        indicator = getattr(self, 'rec_indicator', None)
        if indicator:
            indicator.show_notice(message, theme.ORANGE, icon=ENGINE_LOADING_ICON)

    def _connect_key_health(self):
        """#48 A6: a key the server refuses, or one that is about to expire, reaches the tray
        (key_health calls from its own thread, so the notice hops to the GUI thread), and the
        expiry reminder is looked at again every KEY_REMINDER_CHECK_MS for a long-running app."""
        key_health.set_notifier(
            lambda title, message: self._on_gui(lambda: self.notify(title, message)))
        self.key_timer = QTimer()
        self.key_timer.timeout.connect(
            lambda: _run_logged('the key expiry reminder', _remind_key_expiry))
        self.key_timer.start(KEY_REMINDER_CHECK_MS)

    def announce_server_notice(self, title, message):
        """GUI thread: the server this app dictates to is older than the app. A tray balloon (it
        can be missed) and a notice on the REC label; dictation goes on."""
        gui_thread.assert_gui_thread('WhisperWriterApp.announce_server_notice')
        self.notify(title, message)
        indicator = getattr(self, 'rec_indicator', None)
        if indicator:
            indicator.show_notice(message, theme.ORANGE, icon=SERVER_OLDER_ICON)

    # ----------------------------------------------------------------------------------
    # settings applied
    # ----------------------------------------------------------------------------------
    def on_settings_applied(self, level, paths):
        changed = set(paths)
        _run_logged('the server version probe', _prefetch_server_version)
        if 'recording_options.activation_key' in changed:
            self.key_listener.update_activation_keys()
            shortcut_keys = getattr(self, 'shortcut_keys', None)
            if shortcut_keys is not None:
                shortcut_keys.chords_changed(_activation_chords())
            self.settings_window.show_activation_keys()
        if 'misc.status_indicator' in changed:
            self.apply_status_indicator()
        if changed & UPDATE_SETTINGS:
            _run_logged('the update settings', self.apply_update_settings)
            self.settings_window.show_update_channel()
        if 'model_options.whispercpp.model_path' in changed and not getattr(self, 'guest', False):
            # #545, before the engine is rebuilt: back to 「自動」 chooses anew
            before, self._chosen_model = getattr(self, '_chosen_model', None), _chosen_model_path()
            anew = before is not None and self._chosen_model is None
            _run_logged('the automatic model', lambda: _settle_model(anew=anew))
        if level == 'reload_backend' or (
                level == 'live' and _may_change_the_preview(changed)
                and _preview_changes_engine(self)):       # #208
            self.reload_backend()
        # API mode or the device may have changed before the engine is rebuilt
        _refresh_transcripts_engine(self)

    def apply_update_settings(self):
        """#209: the Updates settings take effect at once; the controller (the AppImage's too)
        starts or stops its checks and switches the channel."""
        controller = getattr(self, 'update_controller', None)
        if controller is not None:
            controller.apply_settings(
                ConfigManager.get_config_value('updates', 'auto_check'),
                ConfigManager.get_config_value('updates', 'channel'))

    def apply_status_indicator(self):
        gui_thread.assert_gui_thread('WhisperWriterApp.apply_status_indicator')
        wanted = bool(ConfigManager.get_config_value('misc', 'status_indicator'))
        current = getattr(self, 'rec_indicator', None)
        if wanted and current is None:
            self.rec_indicator = RecIndicator()
        elif not wanted and current is not None:
            current.hide()
            current.deleteLater()
            self.rec_indicator = None
        small = getattr(self, 'capture_label', None)
        if small is not None:       # #376: it makes room for this one, and shows without it too
            small.set_status_label(self.rec_indicator)

    # ----------------------------------------------------------------------------------
    # rebuilding the engine in place
    # ----------------------------------------------------------------------------------
    def reload_backend(self):
        """Rebuild now, or note that it is wanted once the recording or rebuild in the way ends."""
        # The first engine still loading counts as a rebuild in progress (#50).
        if (self._backend_reloading or getattr(self, '_engine_loading', False)
                or _thread_running(self.result_thread)):
            self._backend_reload_pending = True
            ConfigManager.console_print(RELOAD_POSTPONED)
            return
        self.rebuild_backend()

    def reload_backend_if_pending(self):
        if getattr(self, '_backend_reload_pending', False):
            self.reload_backend()

    def rebuild_backend(self):
        with _ENGINE_TURN:
            # (again: the hotkey may have been pressed since reload_backend() looked)
            busy = getattr(self, '_recorder_starting', False) or _thread_running(getattr(self, 'result_thread', None))
            self._backend_reload_pending = busy
            if not busy:
                self._backend_reloading = True
                # Until the new engine is ready there is none; activations are refused meanwhile.
                old, self.local_model = self.local_model, None
        if busy:
            ConfigManager.console_print(RELOAD_POSTPONED)
            return
        # a download may have put another model in use without any setting changing (#13):
        # the window then shows that model's values, or its next Apply would carry the old ones
        _run_logged('the model switch', self._follow_model_switch)
        self._reload_key = load_times.model_key(_model_options())
        self._reload_started = _clock_of(self)()
        store = getattr(self, 'load_times', None)
        last_seconds = store.get(self._reload_key) if store is not None else None
        self._show_reloading(True, last_seconds)
        self._leaving_engine, self._engine_changed = old, (changed := threading.Event())
        self._run_off_gui(lambda: _change_engine(self, old, changed), self._engine_rebuilt)

    def _build_engine(self, old):
        """Worker thread: release the old engine's resources, then make the new engine."""
        close = getattr(old, 'close', None)
        if callable(close):
            # Same priority as a dictation, but never in the middle of a sentence: the gate
            # hands this thread the engine only after the holder in flight has let go (#14).
            from whispernib import engine_gate
            with engine_gate.GATE.exclusive():
                close()
        if getattr(self, '_shutting_down', False):
            return None         # #505: the card is for the program that a restart starts
        _warm_opencc_in_background()
        engine = None
        if not ConfigManager.get_config_value('model_options', 'use_api'):
            engine = create_local_model()       # notes the day of its files itself (#309)
        if engine is None:
            from whispernib import model_use
            model_use.note_no_engine()
        return engine

    def _engine_rebuilt(self, model, error):
        with getattr(self, '_engine_lock', None) or threading.Lock():
            self._arriving_engine = None
            if getattr(self, '_shutting_down', False):
                return          # cleanup() or the worker has closed it
            if error is None:
                self.local_model = model
        self._backend_reloading = False
        self._show_reloading(False)
        started = getattr(self, '_reload_started', None)
        store = getattr(self, 'load_times', None)
        if error is None and model is not None and started is not None and store is not None:
            store.record(getattr(self, '_reload_key', None), _clock_of(self)() - started)
        if error is not None:
            # No retry: the program is left without an engine until the next rebuild, and an
            # activation shows this failure instead of recording (#50).
            self._engine_error = error
            error_log.report(error, stage='model_load')         # #69: the toast, the page
            _tray_status_if_any(self, 'error')
            _notify_engine_failure(self, error)
            _run_logged('the model check', lambda: _begin_failure_check(self, error))
        else:
            self._engine_error = None
            self._engine_diagnosis = None
            _run_logged('the model check', lambda: _check_the_file_beside(self, model))
            self.attach_backend_notices()
            _run_logged('the server version probe', _prefetch_server_version)
            # Clears the error state a failed first load or rebuild left on the tray (#50).
            _tray_status_if_any(self, 'idle')
            self.notify(TRAY_HINT_TITLE, tr(ENGINE_RELOADED))
        _tell_window_the_engine_changed(self)
        _run_logged('the model review notice', self.refresh_model_review)
        _refresh_transcripts_engine(self)
        self.reload_backend_if_pending()

    # ----------------------------------------------------------------------------------
    # a model's recommended settings (0.2.1 #13, docs/model-settings-design.md section 7)
    # ----------------------------------------------------------------------------------
    def _follow_model_switch(self):
        if ConfigManager.refresh_model():
            show = getattr(getattr(self, 'settings_window', None), 'show_model_scoped_values',
                           None)
            if callable(show):
                show()

    def model_review_rows(self):
        from whispernib import config_review
        return config_review.rows_for_model(ConfigManager._require())

    def refresh_model_review(self):
        """The 「狀態」 page's notice: N recommended settings for the model in use, or none.
        Never a modal, never applied by itself (design section 7.4)."""
        window = getattr(self, 'settings_window', None)
        if window is None or not hasattr(window, 'set_model_review'):
            return
        model = ConfigManager._require().current_model_id()
        rows = self.model_review_rows() if model is not None else []
        window.set_model_review(model.family if model is not None else None, len(rows))

    def open_model_review(self):
        """「檢視」: the shared review dialog; Apply writes the ticked rows into the model's
        override and saves, Later records nothing."""
        from whispernib import config_review
        from whispernib.ui.review_dialog import MODEL, ReviewDialog
        from whispernib.ui.widgets.modal import Modal
        from whispernib.ui.review_dialog import MODEL_TITLE
        from whispernib.i18n import translate as _translate
        manager = ConfigManager._require()
        model = manager.current_model_id()
        rows = self.model_review_rows()
        if model is None or not rows:
            self.refresh_model_review()
            return
        if manager.read_only:
            # a file newer than this program is never written: say so, change nothing
            Modal.message(self.settings_window,
                          _translate('review_dialog', MODEL_TITLE).format(model=model.family),
                          '\n'.join(ConfigManager.get_notices()))
            return
        dialog = ReviewDialog(rows, MODEL, model.family, self.settings_window)
        failed = None
        if dialog.exec() == ReviewDialog.Accepted:
            try:
                with ConfigManager.saved_change():
                    config_review.apply_model_review(ConfigManager, rows)
            except SAVE_ERRORS as error:
                failed = error
            window = self.settings_window
            if hasattr(window, 'show_model_scoped_values'):
                window.show_model_scoped_values()
        dialog.dispose()
        self.refresh_model_review()
        if failed is not None:
            from whispernib.ui.settings_window import cannot_save
            cannot_save(self.settings_window, failed)

    def _show_reloading(self, reloading, last_seconds=None, first=False):
        """`first`: the run's first load, worded 'Loading the model', not 'Reloading' (#51)."""
        gui_thread.assert_gui_thread('WhisperWriterApp._show_reloading')
        # for a window not built yet (#69): _attach_built_window() replays it
        self._reloading_state = (reloading, last_seconds, first)
        window = getattr(self, 'settings_window', None)
        if window is not None:
            if first:
                window.set_reloading(reloading, last_seconds, first=True)
            else:
                window.set_reloading(reloading, last_seconds)
            _waiting_may_differ(self)

    def _run_off_gui(self, work, done):
        """Run `work()` on a worker thread; `done(result, error)` then runs on the GUI thread."""
        self._connect_gui_jobs()

        def runner():
            result, error = None, None
            try:
                result = work()
            except Exception as exc:
                error = exc
            self.guiJob.emit(lambda: done(result, error))

        threading.Thread(target=runner, name='engine-reload', daemon=True).start()

    def _connect_gui_jobs(self):
        if not getattr(self, '_gui_job_connected', False):
            # Connected once only: a second connection would run every job twice.
            self.guiJob.connect(self._run_gui_job)
            self._gui_job_connected = True

    def _on_gui(self, job):
        """Run `job()` on the GUI thread (see _run_on_gui). It never connects: a check and
        connect from two threads at once could connect twice and run every job twice."""
        _run_on_gui(self, job)

    @Slot(object)
    def _run_gui_job(self, job):
        job()

    # ----------------------------------------------------------------------------------
    # facts for the window
    # ----------------------------------------------------------------------------------
    def status_facts(self):
        from whispernib import app_info
        from whispernib import diagnostics
        options = _model_options() or {}
        engine = getattr(self, 'local_model', None)
        missing = False
        if options.get('use_api'):
            model = (options.get('api') or {}).get('model')
            device = tr(API_DEVICE)
        else:
            engine_opts = getattr(engine, 'opts', None)
            path = engine_opts.get('model_path') if isinstance(engine_opts, Mapping) else None
            running = getattr(engine, 'running_model', None)
            if path and isinstance(running, str):
                path = running      # #208: q8_0 after an f16 preview did not fit
            if not path:
                path = models.resolve_model(models.configured_model_path(options)).path
            missing = path is None
            model = None if missing else re.split(r'[/\\]', path)[-1]
            device = getattr(engine, 'device_name', None)
        advice = None if options.get('use_api') else getattr(self, 'device_advice', None)
        # While the first engine loads: the stage and, in the read stage, its percent (#51).
        loading = bool(getattr(self, '_engine_loading', False))
        return {
            'first_load': loading,
            'load_stage_text': getattr(self, '_load_stage_text', None) if loading else None,
            'load_percent': getattr(self, '_load_percent', None) if loading else None,
            'activation_key': ConfigManager.get_config_value('recording_options', 'activation_key'),
            'mode': app_info.mode_text({'model_options': options}),
            'model': model,
            'model_missing': missing,
            # 0.2.1 #59: whisper-server / VAD model missing -> the Status page's hint line
            'path_problems': diagnostics.whispercpp_problems({'model_options': options}),
            'preview_problem': _preview_sentence(self, options, engine),       # #208
            'device': device if advice is None else advice.row(device),
            'device_question': None if advice is None else advice.question(),       # #307
            'last_transcription_s': getattr(self, 'last_transcription_s', None),
            'last_audio_s': getattr(self, 'last_audio_s', None),
            'last_output_tokens': getattr(self, 'last_output_tokens', None),     # #26
            'last_api_timing': getattr(self, 'last_api_timing', None),           # #47
            # The first load counts as reloading too, so the status page shows it (#50).
            'reloading': bool(getattr(self, '_backend_reloading', False)
                              or getattr(self, '_engine_loading', False)),
            # A failed engine, in words (#62); None while it is fine, loading or rebuilding.
            'engine_failure': _failure_facts(self),
        }

    def runtime_facts(self):
        """What the diagnostics page shows about this process (never a secret)."""
        from whispernib import app_info
        from whispernib import sound_devices
        backend = getattr(getattr(self, 'key_listener', None), 'active_backend', None)
        controller = getattr(self, 'hotkey_controller', None)
        engine = getattr(self, 'local_model', None)
        devices, default_input = sound_devices.list_input_devices()
        name = getattr(engine, 'device_name', None)
        vendor = getattr(engine, 'vendor', None)
        options = _model_options()
        return {
            'key_listener_backend': type(backend).__name__ if backend is not None else None,
            'activation_keys': config_models.items_text(
                ConfigManager.get_config_value('recording_options', 'activation_key')),
            'correction_hotkey': controller.registered if controller is not None else None,
            'input_devices': devices,
            'default_input': default_input,
            'gpu': f'{name or "?"} (vendor {vendor or "?"})' if name or vendor else None,
            # An empty section goes through as it is, not wrapped in a config-shaped dict.
            'mode': app_info.mode_text({'model_options': options} if options else options),
            'windows_on': wayland_session.windows_on(QApplication.platformName()),    # #236
            'shortcut': _shortcut_state(self),      # #49 step 8
        }

    def note_transcription_timing(self, timing):
        """#26: one recorder's timing of one transcription (transcription_timing.report_async),
        for the status page's 「最近一次轉寫」. The recorder measures its own transcribe() call
        and the length of the very audio it timed, so every recording mode and engine carries
        the length; a missing key is unknown."""
        self.last_transcription_s = timing.get('seconds')
        self.last_audio_s = timing.get('audio_s')
        self.last_output_tokens = timing.get('tokens')
        # #47: the network / queue / decode split of an API take; None for any other take, so a
        # local dictation never shows the split of an earlier API one
        self.last_api_timing = timing.get('api')
        # #27: the chart's ring. A take with no token count is not a data point (the store
        # decides); the file is written on its worker, never here.
        rates = getattr(self, 'token_rates', None)
        if rates is not None:
            rates.record_timing_async(timing)
        advice = getattr(self, 'device_advice', None)
        if advice is not None:      # #307
            advice.dictated()

    def note_status(self, status):
        # A transcript sentence starts no new request while a dictation records or transcribes;
        # 'idle' and 'error' (and anything else) release it (#14).
        from whispernib import engine_gate
        engine_gate.GATE.set_paused('dictation', status in ('recording', 'transcribing'))
        if status == 'recording':
            # #254: a dictation has priority over the view that places the label. This runs on the
            # GUI thread before the label's updateStatus, so the sample is gone before REC shows.
            # A window that does not exist is not built for it
            end = getattr(getattr(self, 'settings_window', None), 'end_place_editor', None)
            if end is not None:
                end()

    def watch_place_windows(self, window):
        """`window` names the windows of its editing view. The names go with it if it is deleted:
        the system gives the id of a window that is gone to a new one, perhaps another program's."""
        window.place_windows_changed.connect(self.name_own_targets)
        window.destroyed.connect(self.forget_own_targets)

    def forget_own_targets(self, *_):
        self.name_own_targets(())

    def name_own_targets(self, window_ids):
        """#254: the windows of the editing view while it is open. A take that begins while one of
        them has the keyboard is not pasted: that window is gone by the time its text arrives."""
        simulator = getattr(self, 'input_simulator', None)
        if simulator is not None:
            simulator.own_targets = frozenset(window_ids)
        small = getattr(self, 'capture_label', None)
        if small is not None:       # #376: it keeps out of the sample's way, and shows where it will stand
            small.set_status_label(self.settings_window.place_sample() if window_ids
                                   else getattr(self, 'rec_indicator', None))

    def _dictation_under_way(self):
        return _thread_running(getattr(self, 'result_thread', None))

    # ----------------------------------------------------------------------------------
    # hotkeys
    # ----------------------------------------------------------------------------------
    def attach_key_capture(self):
        """Let the window's recording buttons capture through the app's own key listener."""
        from whispernib.key_capture import ListenerCaptureSource
        if sys.platform == 'win32':
            before, after = [self.suspend_correction_hotkey], [self.resume_correction_hotkey]
        else:
            before, after = [], []
        self.settings_window.set_capture_source(
            ListenerCaptureSource(self.key_listener, before, after))

    def suspend_correction_hotkey(self):
        hotkey = getattr(self, 'win_hotkey', None)
        self._suspended_hotkey = hotkey.registered if hotkey is not None else None
        if hotkey is not None and self._suspended_hotkey:
            hotkey.unregister()

    def resume_correction_hotkey(self):
        spec = getattr(self, '_suspended_hotkey', None)
        self._suspended_hotkey = None
        hotkey = getattr(self, 'win_hotkey', None)
        if hotkey is not None and spec:
            hotkey.register(self.app, spec)

    def watch_elevated_windows(self):
        """Windows only (#159): Windows keeps the keys from the hotkey's hook while a program run
        as administrator is in front and this app is not; say so once per such program
        (elevated_window.Watcher, looked at every POLL_MS on the GUI thread)."""
        from whispernib import elevated_window, run_as_admin
        offer = self.offer_run_as_admin if run_as_admin.installed_exe() else None
        watcher = elevated_window.Watcher(self.notify, system=elevated_window.default_system(),
                                          offer=offer)
        self.elevated_watcher = watcher
        self.elevated_timer = QTimer()
        self.elevated_timer.timeout.connect(
            lambda: _run_logged('the elevated-window check', watcher.poll))
        self.elevated_timer.start(elevated_window.POLL_MS)

    def offer_run_as_admin(self, exe=None, winreg=None, ask=None):
        """A click on the elevated-window notice (#159): ask, then turn 「以系統管理員身分執行」 on
        (the same layer the settings toggle writes) and offer the restart. `exe`, `winreg` and `ask`
        (Modal.confirm's signature) are the tests' stand-ins."""
        from whispernib import run_as_admin
        ask = ask or Modal.confirm
        exe = exe or run_as_admin.installed_exe()
        if not exe:
            return False
        if not ask(None, tr(RUN_AS_ADMIN_TITLE), tr(RUN_AS_ADMIN_TEXT),
                   yes=tr(RUN_AS_ADMIN_YES), no=tr(RUN_AS_ADMIN_NO), rich=True):
            return False
        try:
            run_as_admin.set_layer(exe, True, winreg)
        except OSError as error:
            Modal.message(None, tr(RUN_AS_ADMIN_TITLE), tr(RUN_AS_ADMIN_FAILED).format(reason=error))
            return False
        window = getattr(self, 'settings_window', None)
        _run_logged('the restart notice',       # #486: it waits like a change in the settings
                    lambda: ConfigManager.restart_state().note(restart_state.ADMIN, True))
        _run_logged('the restart notice',
                    lambda: window is not None and window.refresh_restart_notice())
        block = getattr(window, 'run_as_admin_block', None)
        if block is not None:
            block.refresh()
        if ask(None, tr(RUN_AS_ADMIN_RESTART_TITLE), tr(RUN_AS_ADMIN_RESTART_TEXT),
               yes=tr(RUN_AS_ADMIN_RESTART), no=tr(RUN_AS_ADMIN_LATER)):
            self.restart_app()
        return True

    def setup_correction_hotkey(self):
        """Windows only: register the popup's global hotkey and announce a fallback or failure."""
        from whispernib import win_hotkey
        from whispernib.ui import correction_popup as popup_module
        self.win_hotkey = win_hotkey.WinHotkey(self.toggle_correction_popup)
        controller = win_hotkey.HotkeyController(self.win_hotkey, app=self.app, parent=self)
        self.hotkey_controller = controller
        set_active = popup_module.set_active_hotkey
        controller.changed.connect(lambda *_: set_active(controller.registered))
        controller.apply(ConfigManager.get_config_value('correction_popup', 'hotkey'))
        window = getattr(self, 'settings_window', None)
        if window is not None:      # else _attach_built_window() hands it over
            window.set_hotkey_controller(controller)
        for spec, reason in controller.failures:
            print(f'Correction popup hotkey {spec} could not be registered: {reason}')
        if controller.registered is None:
            self.notify(tr(HOTKEY_NONE_TITLE), tr(HOTKEY_NONE_MESSAGE))
        elif not controller.in_use_as_configured():
            header, _ = controller.explain()
            shown = win_hotkey.display_hotkey(controller.registered)
            self.notify(tr(HOTKEY_FALLBACK_TITLE).format(hotkey=shown),
                        tr(HOTKEY_FALLBACK_MESSAGE).format(explanation=header))

    # ----------------------------------------------------------------------------------
    # updater, model download, engine notices
    # ----------------------------------------------------------------------------------
    def setup_updater(self):
        self.update_controller = None
        if not app_paths.is_frozen():
            return
        from whispernib import update_ui
        from whispernib import updater
        upd, reason = updater.from_environment(
            channel=ConfigManager.get_config_value('updates', 'channel'))
        self.update_reason = reason
        common = dict(
            auto_check=ConfigManager.get_config_value('updates', 'auto_check') is not False,
            upd=upd, reason=reason, parent=self, exit_now=updater.hard_exit,
            show_page=self.open_updates_page, notify_click=self.notify,
            find_blockers=lambda: update_blockers.find(self), hold_dictations=self.hold_dictations,
            installed=updater.load_build_info(app_paths.bundle_dir()).get('version'))
        if app_paths.is_appimage_build():
            # #33: one file that replaces itself; the models are never inside it
            from whispernib import appimage_update_ui
            self.update_controller = appimage_update_ui.controller(
                self.notify, self.exit_app, start_args=sys.argv[1:],
                prepare_exit=self.prepare_appimage_exit, **common)
            return
        self.update_controller = update_ui.UpdateController(
            self.notify, self.exit_app, before_install=self.preserve_model,
            prepare_exit=self.prepare_update_exit, install_dir=app_paths.install_dir(), **common)

    def hold_dictations(self, held):
        """The updater, around its last look for something in the way (#355): from here on a press
        of the activation key starts no recording, which the end of the program would cut off."""
        self._dictations_held = held

    def prepare_appimage_exit(self):
        """#33: as prepare_update_exit, and out of sight and quiet: this process lives on for some
        seconds, until the new version has reported that it started."""
        self.stop_result_thread()
        self.prepare_update_exit()()
        for window in top_level_widgets(QApplication.instance()):
            window.hide()

    def prepare_update_exit(self):
        """#77: before msiexec starts, release everything that holds a file of the install dir and
        take the tray icon away; the process then ends with updater.hard_exit, which runs no Qt
        teardown. Returns the rest of the release (begin_cleanup), which stops whisper-server and
        waits for it: the updater runs that on its worker, so the window goes on moving (#250)."""
        _say_ending(self, 'an update is being installed')
        finish = self.begin_cleanup()
        tray_icon = getattr(self, 'tray_icon', None)
        if tray_icon is not None:
            tray_icon.hide()
        return finish

    def preserve_model(self):
        """Copy a bundled model out of the install folder before an update replaces it."""
        copy = models.preserve_bundled_model(models.configured_model_path(_model_options()),
                                             log=ConfigManager.console_print)
        if copy:        # #545: the bundled file goes with the update; its copy is the same model
            models.remember_automatic(copy)

    def setup_model_download(self):
        from whispernib import update_ui
        from whispernib import updater
        # The client factory is handed over uncalled; the controller calls it when needed.
        from whispernib.download_queue import DownloadQueue
        self.download_queue = DownloadQueue()      # #246: one download at a time
        self.model_controller = update_ui.ModelController(
            updater.client_from_environment, self.notify, self.on_model_installed, parent=self,
            queue=self.download_queue)
        # #232: what the program is using, which the list does not delete
        self.model_controller.held = self.held_model_files
        # #545: what is in use is remembered before a new file can arrive
        self.model_controller.before_download = _settle_model
        # #309: what nobody has used for a long time; it looks when a page that says so is shown
        from whispernib import unused_models
        self.unused_models = unused_models.UnusedModels(
            self.model_controller, self.unused_model_facts, parent=self)

    def _models_in_use(self):
        """What model_delete.in_use goes by."""
        return (_model_options(),
                ConfigManager.get_config_value('misc', 'whisper_stream_preview') is True,
                getattr(self, 'local_model', None))

    def held_model_files(self):
        from whispernib import model_delete
        return model_delete.in_use(*self._models_in_use())

    def unused_model_facts(self):
        """None while an engine is being built: what is in use is not settled, and the load needs
        the computer for itself (#309)."""
        if getattr(self, '_engine_loading', False) or getattr(self, '_backend_reloading', False):
            return None
        return self._models_in_use()

    def on_model_installed(self, path):
        """A verified download arrived. The engine is rebuilt only when that file is now the
        model in use (models.resolve_model of the saved path: the newest download when no path
        is set, or the configured file replaced in place, #62); a model downloaded while
        another one is configured just waits for 「使用」 and 套用 (0.2.1 #65). Or when it is the
        file the live preview of the model in use was waiting for (#235)."""
        # the 「逐字稿」 page may have been waiting for a model (「下載模型」)
        _refresh_transcripts_engine(self)
        if ConfigManager.get_config_value('model_options', 'use_api'):
            return
        configured = ConfigManager.get_config_value('model_options', 'whispercpp', 'model_path')
        if not getattr(self, 'guest', False):   # #545: the first model of all is the automatic one
            _run_logged('the automatic model', _settle_model)
        in_use = models.resolve_model(configured).path
        if (in_use is not None and os.path.normcase(os.path.abspath(in_use)) ==
                os.path.normcase(os.path.abspath(path))) or _brings_the_preview(self, path):
            self.reload_backend()

    def redownload_failed_model(self):
        """「重新下載這個模型」 (#62): download the model that failed to load again, over the same
        file. Needs a catalogue model that is not known to be intact (model_check). The
        window opens at the Model tab's list, whose row shows the progress (0.2.1 #65)."""
        diagnosis = getattr(self, '_engine_diagnosis', None)
        if not model_check.can_redownload(diagnosis):
            return
        show = getattr(self._ensure_settings_window(), 'show_model_settings', None)
        if callable(show):
            show()
        self.model_controller.redownload(diagnosis.spec.key, diagnosis.path)

    def attach_backend_notices(self):
        engine = getattr(self, 'local_model', None)
        set_notifier = getattr(engine, 'set_notifier', None)
        if not callable(set_notifier):
            return
        if not getattr(self, '_backend_notice_connected', False):
            # Connected once only (#269): every rebuild of the engine comes here again, and a second
            # connection would show every notice twice.
            self.backendNotice.connect(self.notify)
            self._backend_notice_connected = True
        set_notifier(self.backendNotice.emit)

    # ----------------------------------------------------------------------------------
    # other interface helpers
    # ----------------------------------------------------------------------------------
    def open_log_folder(self):
        path = app_paths.log_dir()
        try:
            os.makedirs(path, exist_ok=True)
        except OSError as exc:
            self.notify(tr(OPEN_LOGS_LABEL), tr(LOG_DIR_FAILED).format(path=path, error=exc))
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
            self.notify(tr(OPEN_LOGS_LABEL), tr(LOG_DIR_NOT_OPENED).format(path=path))

    def open_correction_popup(self, prev=None, **how):
        """`prev` is the window the corrected text will be pasted into; `how`: see open_popup()."""
        self._ensure_correction_popup().open_popup(prev, **how)

    def toggle_correction_popup(self):
        self._ensure_correction_popup().toggle()

    def open_correction_popup_from_tray(self):
        # The tray click has just moved the focus, so the target is the window of the newest entry, which the
        # popup selects. Not target_window_id: that is a recording's that may still be going on (#287).
        # Another entry goes into the window it was dictated in (correction_paste._window_for, #289).
        self.open_correction_popup(getattr(self, '_entry_window', self.input_simulator.target_window_id),
                                   from_tray=True)

    def paste_correction(self, text, target):
        # All the user asked for is read here; the popup forgets its submission after this.
        submission = self.correction_popup.submission
        running = getattr(self, '_session', None)
        if (running is not None and running.session_id is not None and submission is not None
                and submission.session_id == running.session_id):
            # #321: it is still being recorded or recognised, so there is more to come
            submission = submission._replace(missing=True)
        trailing_space = ConfigManager.get_config_value('post_processing', 'add_trailing_space')
        if self.input_simulator.corrects_on_the_worker() is True:
            # Windows: other programs may take seconds to give the clipboard, to read it, or to tell their
            # text (#85), and this waits behind a dictation that is still being pasted. X11: the old text is
            # deleted key by key, seconds for a long one (#528). Our windows would stand still. The typing
            # worker has the time, and the order stays. Which window is meant is a matter of now: a newer text may
            # be pasted before the turn of this one comes.
            if getattr(submission, 'wav', None) is not None:
                submission = submission._replace(
                    on_top=self.input_simulator.entry_windows.is_on_top(submission.wav))
            self.typist.submit(
                self._paste_correction, text, target, submission, trailing_space,
                lambda kind, message: self._on_gui(lambda: self.announce_paste(kind, message)))
        else:
            # (from any thread too: how a replacement ended may be known only after a while, #352)
            self._paste_correction(
                text, target, submission, trailing_space,
                lambda kind, message: _run_on_gui(self, lambda: self.announce_paste(kind, message)))

    def _paste_correction(self, text, target, submission, trailing_space, announce):
        """On the typing worker on Windows and X11: nothing of Qt is touched here."""
        try:
            paste_correction(self.input_simulator, text, target, submission, trailing_space,
                             announce, lambda error: error_log.report(error, stage='replace'))
        except TimeIsOver:          # the program ended before its turn came: no failure to tell (_report_paste)
            ConfigManager.console_print('Exit: a correction that waited was not pasted in time.')
        # #141, #142: told like a dictation that was not pasted
        except (PasteNotSent, TargetWindowGone) as error:
            error_log.report(error, stage='paste')

    def announce_paste(self, kind, message):
        gui_thread.assert_gui_thread('WhisperWriterApp.announce_paste')
        ConfigManager.console_print(message)
        self.tray_icon.setToolTip(message_tooltip(message))
        indicator = getattr(self, 'rec_indicator', None)
        if indicator:
            if kind == 'replaced':
                indicator.show_notice(message, theme.GREEN, icon='arrows-clockwise')
            elif kind == 'failed':
                indicator.show_notice(message, theme.RED, icon='warning-circle')
            else:
                indicator.show_notice(message, theme.ORANGE, icon='copy')

    def create_tray_icon(self):
        controller = getattr(self, 'update_controller', None)
        adder = None if controller is None else (lambda menu: controller.add_actions(menu, self.app))
        self.tray = Tray(self.app, on_open_window=self.show_window,
                         on_correct=self.open_correction_popup_from_tray,
                         on_open_logs=self.open_log_folder, on_exit=self.exit_app,
                         add_update_actions=adder, log_dir_text=app_paths.log_dir(),
                         on_transcripts=self.open_transcripts_page,
                         on_stop_recording=lambda: self.program_recording.stop())
        self.tray_icon, self.tray_icons = self.tray.icon, self.tray.icons
        self.tray.show()

    def update_tray_status(self, status):
        gui_thread.assert_gui_thread('WhisperWriterApp.update_tray_status')
        self.tray.set_status(status)

    # ----------------------------------------------------------------------------------
    # the correction popup's local socket
    # ----------------------------------------------------------------------------------
    def start_ipc_server(self):
        name = ipc_name()
        # getattr: tests and tools borrow this method on objects that are not this class.
        if getattr(self, 'guest', False):
            self.ipc_server = None
            print(f'Running as a guest (--replay): the local socket {name} is left to the '
                  'running WhisperNib, if any.')
            return
        if name is None:
            # No safe place for it (no passwd entry and no home; correction_ipc said why).
            self.ipc_server = None
            print('Running with no local socket: the correction popup cannot be opened by '
                  'bin/whisper-correct, and a second launch cannot reach this one.')
            return
        unusable = False
        if os.path.isabs(name):
            # The per-user socket path (correction_ipc); its directory may not exist yet. A
            # directory that cannot be made (read-only home) is reported like a failed listen,
            # which follows: the program carries on without the socket.
            try:
                os.makedirs(os.path.dirname(name), mode=0o700, exist_ok=True)
            except OSError as error:
                print(f'Cannot create the directory of the local socket {name}: {error}')
                unusable = True
        # A crashed earlier run leaves its socket file behind, and listen() would then fail.
        # Only the holder of the single-instance lock gets here, so such a file is stale.
        QLocalServer.removeServer(name)
        self.ipc_server = QLocalServer(self)
        # Whoever can connect can open a window on the screen: this user only.
        self.ipc_server.setSocketOptions(QLocalServer.UserAccessOption)
        self.ipc_server.newConnection.connect(self.on_ipc_connection)
        if not self.ipc_server.listen(name):
            print(f'Cannot listen on the local socket {name}: {self.ipc_server.errorString()}')
            unusable = True
        if unusable:
            _release_unreachable_lock()

    def on_ipc_connection(self):
        server = self.ipc_server
        while server.hasPendingConnections():
            sock = server.nextPendingConnection()
            sock.readyRead.connect(_ipc_handler(self, sock))
            sock.disconnected.connect(sock.deleteLater)
            # A client that connects and then says nothing must not hold the socket.
            deadline = QTimer(sock)
            deadline.setSingleShot(True)
            deadline.timeout.connect(_ipc_deadline(sock))
            deadline.start(IPC_CLIENT_DEADLINE_MS)
            if sock.canReadLine():
                self.on_ipc_ready(sock)

    def on_ipc_ready(self, sock):
        """One request is one line: `open`, `toggle`, `show`, or a command for the recording
        (RECORD_REQUESTS); anything else is ignored."""
        if not sock.canReadLine():
            if sock.bytesAvailable() > IPC_MAX_PENDING_BYTES:
                sock.abort()
            return
        request = bytes(sock.readLine()).decode('utf-8', errors='replace').strip()
        if request == 'open':
            self.open_correction_popup()
        elif request == 'toggle':
            self.toggle_correction_popup()
        elif request in RECORD_REQUESTS:
            self.request_recording(request)
        elif request == single_instance.SHOW_REQUEST:
            # A second launch. The answer means "this event loop is alive", so it goes first:
            # a window that fails to come up must not make the primary look hung.
            # disconnectFromServer() below waits for the answer to be written.
            sock.write(single_instance.SHOW_ACK)
            try:
                self.show_window()
            except Exception as error:  # noqa: BLE001 -- reported; the request was answered
                print(f'Cannot bring the window to the front: {error}')
        sock.disconnectFromServer()

    # ----------------------------------------------------------------------------------
    # the offline transcriber (#14)
    #
    # Nothing of it is imported or built while the program starts: the imports below are local
    # to the methods that need them (startup-fast-paths.md). The one exception is the sweep of
    # leftover temp files, which needs only `transcripts.media` and runs on a worker after the
    # first engine is ready.
    # ----------------------------------------------------------------------------------
    def _make_transcripts(self):
        """The next piece of what `_ensure_transcripts_view` needs (#409); False when all of it is there. It
        changes no file and reads no transcript, and nobody else gets to see it: for the rest of the program
        the 「逐字稿」 page has not been opened yet."""
        work = getattr(self, '_transcripts_work', None)
        if work is None:
            work = self._transcripts_work = self._transcripts_in_pieces()
        try:
            next(work)
            return True
        except StopIteration:
            return False
        except Exception:
            self._transcripts_work = None       # half of it is of no use: the next one begins anew
            for part in self.__dict__.pop('_transcripts_parts', {}).values():
                part.deleteLater()
            raise

    def _transcripts_in_pieces(self):
        from whispernib import app_capture
        yield
        from whispernib.transcripts import media, recording_files
        yield
        from whispernib.transcripts import store as transcript_store
        yield
        from whispernib.transcripts import queue as transcript_queue
        yield
        from whispernib.transcripts.program_recording import LiveText, ProgramRecording
        yield
        from whispernib.ui.transcripts_view import TranscriptsView
        yield
        parts = self._transcripts_parts = {}
        store = parts['store'] = transcript_store.TranscriptStore(parent=self)
        keeper = parts['keeper'] = recording_files.FlacKeeper(store, parent=self)
        queue = parts['queue'] = transcript_queue.TranscriptQueue(
            store, ffmpeg=media.ffmpeg_path, engine=lambda: self.local_model,
            unavailable=self._transcripts_unavailable, engine_info=self._transcripts_engine_info,
            low_priority=_transcripts_low_priority, keeper=keeper, parent=self)
        queue.jobProgress.connect(self._on_transcript_progress)
        queue.jobFinished.connect(self._on_transcript_finished)
        recording = parts['recording'] = ProgramRecording(
            store, queue, app_capture.backend(), engine_info=self._transcripts_engine_info,
            limit=_longest_capture_s, live_text=_live_text, live=LiveText(
                engine=lambda: self.local_model, unavailable=self._transcripts_unavailable, keeper=keeper,
                context_window=self._transcripts_window_s, low_priority=_transcripts_low_priority),
            parent=self)
        view = parts['view'] = TranscriptsView(
            queue, store, self._transcripts_engine_status,
            self._switch_transcripts_to_local, self._download_transcripts_model,
            ffmpeg=media.ffmpeg_path, keeper=keeper, recording=recording, at_once=False)
        yield
        yield from view.building

    def _transcripts_page_in_pieces(self):
        """For the idle queue (#409): the 「逐字稿」 page without its rows, laid out before anybody opens it."""
        while getattr(self, 'transcripts_view', None) is None and self._make_transcripts():
            yield
        prepare = getattr(self.settings_window, 'prepare_transcripts', None)
        if getattr(self, 'transcripts_view', None) is None and prepare is not None:
            yield
            yield from prepare(self._transcripts_parts['view'])

    def _ensure_transcripts_view(self):
        """The content of the main window's 「逐字稿」 page, with its store and queue, made now as far as
        the idle queue has not made it, and put in the page when the window is there (a window built
        later gets it in `attach_window`). GUI thread; never returns None. Never called while
        the first engine loads (only a user action reaches it).

        What repairs or converts files is done here and not in the preparation: somebody opens the page."""
        view = getattr(self, 'transcripts_view', None)
        if view is not None:
            return view
        steps = StartupSteps(min_s=0)
        while self._make_transcripts():
            pass
        from whispernib.transcripts import recording_files
        parts = self._transcripts_parts
        store = self.transcripts_store = parts['store']
        # #376: what a recording left behind when the program died, before anything resumes or converts
        _run_logged('the recordings of the last run', lambda: recording_files.recover(store))
        keeper = self.transcripts_keeper = parts['keeper']
        self.transcripts_queue, self.program_recording = parts['queue'], parts['recording']
        view = parts['view']
        view.begin()
        self.transcripts_view = view        # only now: after a failure the next visit tries again (#472)
        _run_logged('the sound of finished recordings',
                    lambda: [keeper.keep(tid) for tid in recording_files.unkept(store)])
        if self.program_recording.available():
            from whispernib.ui.capture_label import CaptureLabel
            self.capture_label = CaptureLabel(self.program_recording, getattr(self, 'rec_indicator', None))
            self.capture_label.clicked.connect(self.open_transcripts_page)
            self.program_recording.changed.connect(self._show_recording_in_tray)
            self.program_recording.ended.connect(self._on_recording_ended)
            self.program_recording.textFinished.connect(self._on_transcript_finished)
        window = getattr(self, 'settings_window', None)
        if window is not None:
            window.set_transcripts_view(view)
        _run_logged('the files that waited during an update', self.transcripts_queue.go_on_from_before)
        steps.mark('transcripts view')
        log_startup_phase('transcripts view ready', steps.detail())
        return view

    def open_transcripts_page(self):
        """The tray's 「逐字稿」: bring the main window up on its 「逐字稿」 page (the content is
        built on the first visit)."""
        view = self._ensure_transcripts_view()
        window = self._ensure_settings_window()
        window.set_transcripts_view(view)       # a window built before the components has no view yet
        window.show_transcripts()

    def _transcripts_unavailable(self):
        """Why the queue's job has no engine right now (the codes of transcripts.job), None
        while there is one. API mode comes first: it needs the user to switch, an engine that is
        loading or failed only needs time or a retry."""
        if (_model_options() or {}).get('use_api'):
            return 'api'
        if getattr(self, '_backend_reloading', False) or getattr(self, '_engine_loading', False):
            return 'reloading'
        if getattr(self, '_engine_error', None) is not None:
            return 'error'
        if getattr(self, 'local_model', None) is None:
            return 'no_model'
        return None

    def _transcripts_engine_status(self):
        """What the window needs to know before 「加入檔案」: 'api', 'no_model', 'cpu' (ready,
        but slow: a hint, no block) or None. An engine that is loading or failed is None: the
        job waits for it by itself."""
        options = _model_options() or {}
        if options.get('use_api'):
            return 'api'
        if models.model_missing(options):
            return 'no_model'
        engine = getattr(self, 'local_model', None)
        if engine is not None and getattr(engine, 'vendor', None) == 'cpu':
            return 'cpu'
        return None

    def _transcripts_engine_info(self):
        """(model, backend) labels a new transcript records."""
        return (self.status_facts().get('model') or '', 'whisper.cpp')

    def _transcripts_window_s(self):
        """The time window of the model in use, in seconds, read from its file (#218): the one that the engine
        runs, or will run while none is loaded. context_window.ContextWindowError when nothing says it."""
        from whispernib.transcripts import context_window
        engine = getattr(self, 'local_model', None)
        opts = getattr(engine, 'opts', None)
        path = (getattr(engine, 'running_model', None)
                or (opts.get('model_path') if isinstance(opts, Mapping) else None)
                or models.resolve_model(models.configured_model_path(_model_options())).path)
        return context_window.context_window_s(path, context_window.BACKEND_WHISPERCPP)

    def _switch_transcripts_to_local(self):
        """「切換到本機模式」: the Model tab has the 「本機模型｜API」 switch; applying it there
        rebuilds the engine, after which the window follows (_engine_rebuilt)."""
        self._ensure_settings_window().show_model_settings()

    def _download_transcripts_model(self):
        """「下載模型」: the Model tab's model list, whose rows download."""
        self._ensure_settings_window().show_model_settings()

    def _transcript_name(self, tid):
        """The file name of a transcript, None when it is gone."""
        try:
            return self.transcripts_store.head(tid).source_name
        except (AttributeError, KeyError, OSError, ValueError):
            return None

    @Slot()
    def _show_recording_in_tray(self):
        """#376; some times a second while a window's sound is recorded: the tray compares."""
        source = self.program_recording.source()
        self.tray.set_recording(None if source is None else source.name)

    @Slot(str, str)
    def _on_recording_ended(self, tid, reason):
        """#376: a notice for an end that the user did not ask for; the page may be closed."""
        from whispernib.ui.failure_words import recording_end
        words = recording_end(self.transcripts_store, tid, reason)
        if words is not None:
            self.notify(words.header, words.text, self.open_transcripts_page)

    @Slot(str, float, float)
    def _on_transcript_progress(self, tid, processed_s, total_s):
        percent = 0 if total_s <= 0 else max(0, min(100, int(processed_s / total_s * 100)))
        decoding = self.transcripts_queue.phase() == 'decoding'
        name = self._transcript_name(tid)
        if name is not None:
            text = TRANSCRIPT_DECODING if decoding else TRANSCRIPT_PROGRESS
            self.tray.set_extra_line(tr(text).format(name=name, percent=percent))

    @Slot(str, str)
    def _on_transcript_finished(self, tid, status):
        """Of the queue, and of live text that the session of a recording has finished itself (#218)."""
        if self.transcripts_queue.current_id() is None:
            self.tray.set_extra_line(None)      # a file cancelled while waiting leaves a running one's line
        name = self._transcript_name(tid)
        if name is None:
            return
        if status == 'done':
            self.notify(TRAY_HINT_TITLE, tr(TRANSCRIPT_DONE).format(name=name))
        elif status == 'failed':
            from whispernib.ui.failure_words import failure_text
            reason = failure_text(self.transcripts_store.head(tid).error)
            self.notify(TRAY_HINT_TITLE, tr(TRANSCRIPT_FAILED).format(name=name, reason=reason))

    def _confirm_transcripts_exit(self):
        """True to go on with an exit or restart. While the sound of a window is recorded (#376), and
        with a transcript running or waiting, in the queue or as the text of a recording that has ended (#218),
        it asks first (not for those that only wait for an engine that does not come by itself: they go on in
        the next program, #495). It only asks: _may_end stops the queue, and cleanup() ends the recording and
        that text, when the end is certain. Another question with a way to stay may follow, and nobody can get
        back the sound that was missed."""
        window = getattr(self, 'transcripts_view', None)
        parent = window if window is not None and window.isVisible() else None
        recording = getattr(self, 'program_recording', None)
        # before the first question: a recording that ends under it has been asked about
        text = recording is not None and recording.holds_an_update()
        if recording is not None and recording.recording() and not Modal.confirm(
                parent, tr(RECORDING_EXIT_TITLE), tr(RECORDING_EXIT_TEXT),
                yes=tr(RECORDING_EXIT_STOP), no=tr(RECORDING_EXIT_KEEP)):
            return False
        queue = getattr(self, 'transcripts_queue', None)
        if not (queue is not None and queue.holds_an_update() or text and recording.holds_an_update()):
            return True
        return Modal.confirm(parent, tr(TRANSCRIPT_EXIT_TITLE), tr(TRANSCRIPT_EXIT_TEXT),
                             yes=tr(TRANSCRIPT_EXIT_CANCEL), no=tr(TRANSCRIPT_EXIT_KEEP))

    def _may_end(self, go_on):
        """Ask everything there is to ask before an exit or restart (`go_on`: its word on a button); True
        when the program may end. Nothing ends before the last answer (#400): whoever then chose "keep
        editing" had lost the running transcript, or the changes given up a question earlier. The
        settings come last, because "discard" there is done at once."""
        self._unsaved_given_up = False
        if (not self._confirm_transcripts_exit()
                or not self._confirm_unsaved_exit(go_on)
                or not _confirm_labels_exit(self)
                or not self._confirm_settings_exit()):
            return False
        queue = getattr(self, 'transcripts_queue', None)
        if queue is not None and queue.active():
            # the finished cues stay, the transcript becomes interrupted, before the engine is closed
            self._stop_transcripts(queue)
        if self._unsaved_given_up:
            self.transcripts_store.discard_unsaved()    # or the clean-up would keep a copy of them
        return True

    def _confirm_unsaved_exit(self, go_on):
        """True to go on with an exit or restart (`go_on`: the word on that button). With a transcript
        that cannot be saved (#351) it is written to another place, and the user is told where. Only
        without such a place does it ask whether the changes may be lost (_may_end then drops them):
        never the temporary folder here, for the user can still do something about it."""
        store = getattr(self, 'transcripts_store', None)
        if store is None:
            return True
        from whispernib.ui.transcripts_view import joined        # loaded with the store
        _write_open_text(self)
        while store.unsaved():
            view = getattr(self, 'transcripts_view', None)
            parent = view if view is not None and view.isVisible() else None
            copies = store.save_copies(temporary=False)
            lost = [tid for tid, copy in copies.items() if copy is None]
            if not lost:
                folders = '\n'.join(dict.fromkeys(os.path.dirname(copy) for copy in copies.values()))
                return Modal.confirm(
                    parent, tr(UNSAVED_TITLE),
                    tr(UNSAVED_COPY_TEXT).format(names=joined(store.names(copies)), folders=folders),
                    yes=go_on, no=tr(UNSAVED_CANCEL))
            modal = Modal(tr(UNSAVED_TITLE),
                          tr(UNSAVED_LOST_TEXT).format(names=joined(store.names(lost))), parent)
            modal.add_action(tr(UNSAVED_DISCARD), 'discard', variant='red')
            modal.add_action(tr(UNSAVED_CANCEL), REJECT)
            modal.add_action(tr(UNSAVED_RETRY), 'retry', primary=True)
            try:
                modal.exec()
                answer = modal.clicked_role()
            finally:
                modal.dispose()
            if answer == 'discard':
                self._unsaved_given_up = True
                return True
            if answer != 'retry':           # also when the session ends under the question
                return False
            _write_open_text(self)
        return True

    def _confirm_settings_exit(self):
        """True to go on with an exit or restart: no edit in the settings window waits to be applied, or the
        user has said what becomes of them. Asked here and not by the window's own close (#389), which
        quit() brings only after the clean-up: whoever stayed had a program without hotkey and typing."""
        window = getattr(self, 'settings_window', None)
        return window is None or bool(window.settle_unapplied(program_ends=True))

    def _stop_transcripts(self, queue):
        """Cancel every job and wait (at most TRANSCRIPT_STOP_WAIT_S, the event loop running so
        the job's last events reach the queue) until the running one has reported, then write
        the store out."""
        queue.cancel_all()
        if queue.active():
            loop = QEventLoop()
            timer = QTimer()
            timer.setSingleShot(True)
            timer.timeout.connect(loop.quit)

            def moved():
                if not queue.active():
                    loop.quit()

            queue.queueChanged.connect(moved)
            timer.start(int(TRANSCRIPT_STOP_WAIT_S * 1000))
            try:
                if queue.active():
                    loop.exec()
            finally:
                timer.stop()
                queue.queueChanged.disconnect(moved)
        store = getattr(self, 'transcripts_store', None)
        if store is not None:
            _run_logged('the transcript store', store.flush)

    # ----------------------------------------------------------------------------------
    # shutdown and restart
    # ----------------------------------------------------------------------------------
    def cleanup(self):
        """Release what holds a socket, a hook, a device or a child process (not the recording)."""
        self.begin_cleanup()()

    def begin_cleanup(self):
        """The part of cleanup() that belongs to the GUI thread. Returns the rest as a function for
        any thread: waiting for the recordings that are still being written, closing the engine,
        which can take seconds, and the instance lock."""
        # The first engine may still be loading. Under the hand-over lock: an engine its worker
        # has already handed over but the GUI thread has not adopted is closed here (the event
        # loop ends with quit(), so _engine_loaded may never run); one that arrives later is
        # closed by the worker itself (_load_first_engine).
        lock = getattr(self, '_engine_lock', None) or threading.Lock()
        with lock:
            self._shutting_down = True
            _recognitions_are_cut_off()
            _end_late_transcription(self, 0)
            arriving, self._arriving_engine = getattr(self, '_arriving_engine', None), None
        advice = getattr(self, 'device_advice', None)
        if advice is not None:      # #307: the servers it measures with
            advice.stop()
        # before anything else can fail (an update exits through here too, without the question of
        # exit_app)
        keeper = getattr(self, 'transcripts_keeper', None)
        if keeper is not None:      # (it writes the name of a sound it has finished into the store)
            _end_recording(self)
            _run_logged('the sound of a recording', keeper.stop)
        _save_open_text(self)
        ipc = getattr(self, 'ipc_server', None)
        if ipc:
            ipc.close()
        hotkey = getattr(self, 'win_hotkey', None)
        if hotkey:
            hotkey.unregister()
        if self.key_listener:
            self.key_listener.stop()
        shortcut_keys = getattr(self, 'shortcut_keys', None)
        if shortcut_keys is not None:
            _run_logged('the global shortcuts', shortcut_keys.close)
        sampler = getattr(self, 'resource_sampler', None)
        if sampler:
            sampler.close()
        _end_typing(self, WAITING_PASTE_S)      # (nothing new can come: the hotkeys are gone)
        for worker in (getattr(self, '_record_worker', None),
                       getattr(self, '_shortcut_worker', None),
                       getattr(self, 'mic_noise', None)):
            if worker:
                worker.close()
        listener = getattr(self, '_error_listener', None)
        if listener is not None:
            error_log.remove_listener(listener)
        if self.input_simulator:
            self.input_simulator.cleanup()
        # #246: a queued download never starts while the program is on its way out; the one that
        # runs ends with the process, as before, and its partial file is swept by the next one
        queue = getattr(self, 'download_queue', None)
        if queue is not None:
            queue.close()
        _run_logged('the download of a missing file', candidate_files_message.end_download)     # #534
        engine = getattr(self, 'local_model', None)

        def finish():
            # #247: a recording still being written; an update ends the process without joining
            # threads
            _run_logged('the recordings', _finish_recordings)
            _run_logged('the engine that is being changed', lambda: _end_engine_change(self))
            _close_engine(arriving)
            # The whisper.cpp backend owns a server process that must be gone before a restart.
            close = getattr(engine, 'close', None)
            if callable(close):
                close()
            # Last, once nothing holds the socket, the hotkey or whisper-server any more: a
            # restarted or updated process can become the primary at once.
            single_instance.release()

        return finish

    def exit_app(self, why='Exit was chosen in the tray menu'):
        if not self._may_end(tr(UNSAVED_EXIT)):
            return
        _say_ending(self, why)
        self._exit_chosen = True    # #528: who waits for the end is told why it takes long (exit_sign)
        self.cleanup()
        QApplication.quit()

    def restart_app(self):
        if not self._may_end(tr(UNSAVED_RESTART)):
            return
        _say_ending(self, 'a restart was chosen')
        self.cleanup()
        QApplication.quit()
        # A frozen executable is its own interpreter; from source the package is started again
        # with `-m whispernib` (#18), src/ still on the path through the inherited
        # PYTHONPATH that bin/whispernib sets. sys.argv[0] is main.py's own path there, and
        # running that file as a script would not find the whispernib package.
        if getattr(sys, 'frozen', False):
            args = sys.argv[1:]
        else:
            args = ['-m', 'whispernib', *sys.argv[1:]]
        if getattr(sys, 'frozen', False) and sys.platform == 'linux':
            # #33: an AppImage is restarted through its file; sys.executable is on a mount that
            # goes away with this process
            from whispernib import appimage
            if appimage.current_file(sys.executable, os.environ):
                program, args, folder, extra = appimage.restart_command(
                    sys.executable, args, os.environ)
                os.environ.update(extra)
                QProcess.startDetached(program, args, folder)
                return
        if getattr(sys, 'frozen', False) and sys.platform == 'win32':
            # #159: through the shell, so 「以系統管理員身分執行」 (the RUNASADMIN layer) applies,
            # and unelevated again when it was turned off (run_as_admin.relaunch).
            if _relaunch_windows(args):
                return
        QProcess.startDetached(sys.executable, args)

    def _about_to_quit(self):
        """However the program ends, while the event loop does. When nobody called cleanup(), run() still
        ends a paste and a dictation (#285), and a recording is written and whisper-server ends at the
        interpreter's exit."""
        _save_open_text(self)
        if not getattr(self, '_shutting_down', False):
            print('Ended from outside (an installer, the end of the session): the open text is saved')
        if QThread.currentThread().loopLevel() == 0:
            # #248: asked before the event loop runs, where quit() does nothing (a call of the start
            # that waits for another program lets the message in): end at the loop's first turn.
            # Not here: the start writes files.
            QTimer.singleShot(0, self.app.quit)

    def run(self):
        # From the loop's first turn, not before: "ready" tells a second launch that this
        # process answers a wake request now (single_instance.mark_ready, #137).
        QTimer.singleShot(0, single_instance.mark_ready)
        # #180: a signal's Python handler (the evdev backend's SIGTERM) runs at once, not when the
        # loop next happens to run Python
        signal_wakeup.install(self.app, on_signal=sigterm.limit)
        code = self.app.exec()
        if sigterm.received():
            _hurry_the_servers()
        if not getattr(self, '_shutting_down', False):
            _end_paste(self)        # cleanup() did it otherwise, before the loop ended
            _recognitions_are_cut_off()     # before the next line, which ends the wait for a server (#357)
        dictation_ended = _end_dictation(getattr(self, 'result_thread', None))
        dictation_ended = _end_late_transcription(self, LATE_EXIT_WAIT_S) and dictation_ended
        if not dictation_ended:
            print('Exit: a dictation was still being transcribed; its text is dropped')
        if sigterm.received() and not getattr(self, '_shutting_down', False):
            _end_after_sigterm(self)
        if not dictation_ended:
            from whispernib import updater
            _run_logged('the recordings', _finish_recordings)
            updater.hard_exit(code)
        sys.exit(code)

    # ----------------------------------------------------------------------------------
    # recording
    # ----------------------------------------------------------------------------------
    @_unless_held
    def on_activation(self):
        """The activation chord went down (called on the key listener's own thread).

        The decision and the recorder stay on this thread, so the start of a recording never
        waits for the GUI thread (a stalled one would cost the first syllable, and the
        xdotool call of remember_target_window() must not run there). What touches Qt, the
        tray balloon and the REC label, is posted to the GUI thread (#52)."""
        now = time.monotonic()
        if now - self._last_activation < _current_grace_s():
            ConfigManager.console_print('Activation ignored: it came right after the previous one.')
            return
        # Stored before the checks below, so a refused press still opens a grace window.
        self._last_activation = now

        if getattr(self, '_engine_loading', False):
            # The first engine is not built yet (#50): say so, from the GUI thread, and record
            # nothing.
            _run_on_gui(self, self.announce_engine_loading)
            return
        if getattr(self, '_backend_reloading', False):
            _run_on_gui(self, lambda: self.notify(TRAY_HINT_TITLE, tr(ENGINE_RELOADING)))
            return
        failure = getattr(self, '_engine_error', None)
        if failure is not None:
            # The last engine build failed (first load or rebuild): recording with no engine
            # would make the recorder build engines of its own, so say why instead (#50).
            message = tr(ENGINE_FAILED).format(error=failure)
            _run_on_gui(self, lambda: self.notify(TRAY_HINT_TITLE, message))
            return
        if self.local_model is None and models.model_missing(_model_options()):
            notice = models.no_model_notice()
            _run_on_gui(self, lambda: self.notify(TRAY_HINT_TITLE, notice))
            return

        if _thread_running(self.result_thread):
            # Toggle and continuous modes end the take or segment; others ignore the press.
            # Either way a second recording is never started.
            if _pressed_in_long_wait(self):
                return
            if _recording_mode() in ('press_to_toggle', 'continuous'):
                self.result_thread.stop_recording()
            return

        refused = _claim_engine(self)
        if refused is not None:
            if refused == 'reloading':      # it has begun since the look above
                _run_on_gui(self, lambda: self.notify(TRAY_HINT_TITLE, tr(ENGINE_RELOADING)))
            return
        try:
            self._take = None
            if self.input_simulator:
                # Before recording starts, so the paste target is the window that had the focus.
                # The take's number goes to start_result_thread(), on this same thread (#180).
                self._take = self.input_simulator.remember_target_window()
            self.start_result_thread()
        finally:
            _recorder_started(self)

    def on_deactivation(self):
        if getattr(self, '_engine_loading', False):
            return      # no recording can have started (on_activation refused it)
        if _recording_mode() == 'hold_to_record' and _thread_running(self.result_thread):
            self.result_thread.stop_recording()

    def start_shortcut_keys(self):
        """#49 step 8: the hotkey through the desktop's GlobalShortcuts portal, in a Wayland session
        on Linux. Anywhere else nothing of it is imported or made, and the key listener is alone."""
        self.shortcut_keys = None
        if sys.platform != 'linux' or getattr(self, 'guest', False) or not wayland_session.is_wayland():
            return
        from whispernib.key_listener import EvdevBackend
        from whispernib.wayland import remote_keys, shortcut
        listener = self.key_listener

        def direct():           # on the portal's thread, which can wait for the import of evdev (#426)
            listener.wait_until_settled()
            backend = listener.active_backend
            return isinstance(backend, EvdevBackend) and bool(backend.devices)
        # Presses run on a worker, in their order: starting a recording takes a moment, and the
        # portal's thread must see a repeating key when it repeats.
        worker = self._shortcut_worker = OrderedWorker('global-shortcut')
        self.shortcut_keys = shortcut.start(
            chords=_activation_chords(),
            on_press=lambda chord: worker.submit(self.on_shortcut_pressed, chord),
            on_release=lambda: worker.submit(self.on_deactivation),
            on_held=listener.leave_to_desktop,
            direct=direct,
            description=translate('main', 'Start or stop dictation'),
            on_new_name=lambda: remote_keys.shared().ask_by_name())

    def on_shortcut_pressed(self, chord):
        """The desktop reported the hotkey. As the key listener's press, with one difference: GNOME
        never reports that a modifier alone was let go, so in "hold" a press ends a recording that
        is running."""
        hook = self.key_listener.capture_hook
        if hook is not None:
            # The settings window is recording a key, and the desktop keeps this one from it.
            keys = sorted(((key if isinstance(key, KeyCode) else min(key, key=lambda k: k.value))
                           for key in parse_key_names(chord)[0]), key=lambda k: k.value)
            for event in (InputEvent.KEY_PRESS, InputEvent.KEY_RELEASE):
                for key in keys:
                    hook(key, event)
            return
        if _recording_mode() == 'hold_to_record' and _thread_running(self.result_thread):
            if not _pressed_in_long_wait(self):
                self.result_thread.stop_recording()
        else:
            self.on_activation()

    def request_recording(self, request):
        """One of RECORD_REQUESTS came from `--record` (#49), for desktops on which no program can
        see a hotkey: the user binds the command to a key there. GUI thread; the rest runs on a
        worker, as a hotkey's does, in the order the commands came."""
        now = time.monotonic()
        previous, self._last_record_toggle = getattr(self, '_last_record_toggle', float('-inf')), now
        if request == RECORD_TOGGLE and now - previous < RECORD_REPEAT_S:
            return          # the key is held down and repeats
        worker = getattr(self, '_record_worker', None)
        if worker is None:
            worker = self._record_worker = OrderedWorker('record-command')
        worker.submit(self.carry_out_recording, request)

    def carry_out_recording(self, request):
        """Start, stop, or whichever fits, in every recording mode. Only starting is refused while
        the screen is locked: a recording may always be ended, and its text is not pasted then."""
        running = _thread_running(self.result_thread)
        if (running and request == RECORD_TOGGLE
                and time.monotonic() - self._last_activation < ACTIVATION_GRACE_S):
            return          # the same key is the program's own hotkey too, and that was faster
        if running and request in (RECORD_TOGGLE, RECORD_STOP):
            now = time.monotonic()
            before, self._last_record_stop = getattr(self, '_last_record_stop', float('-inf')), now
            # A held key repeats its "stop" too: harmless for a recording, but one press must not count
            # as two in a long wait (#357). A repeated "toggle" does not come this far.
            if request == RECORD_STOP and now - before < RECORD_REPEAT_S:
                self.result_thread.stop_recording()
            elif not _pressed_in_long_wait(self):
                self.result_thread.stop_recording()
        elif not running and request in (RECORD_TOGGLE, RECORD_START):
            if session_lock.is_locked():
                ConfigManager.console_print(f'{request} ignored: the screen is locked.')
            else:
                self.on_activation()

    def start_result_thread(self):
        """Make and start the recorder. Called on the key listener's thread (on_activation) and
        on the GUI thread (nothing else); it touches no widget itself: the recorder's signals
        reach the tray and the REC label as queued connections, and whatever else the label
        needs is posted with _run_on_gui. On Windows the key listener's thread is the low-level
        keyboard hook: a widget call there (hiding the transcript box) waits for the GUI thread,
        and with a paste in progress that deadlocked the program (#197). Pinned by
        tests/test_gui_thread_routing.py and tests/test_key_listener_scan.py."""
        if _thread_running(self.result_thread):
            return
        if _recording_mode() == 'continuous':
            thread = ContinuousRecorder(self.local_model)
            _mic_session(self, 'started')
            # #75: the session's text piles up here and is pasted once, into the window that has
            # the focus NOW (on_activation remembered it before calling this), when it ends
            simulator = getattr(self, 'input_simulator', None)
            self._session = SessionBuffer(getattr(simulator, 'target_window_id', None))
            # Everything the recorder reports names this buffer: the next session may have begun, in
            # another window, before the report arrives (#287). `_session` is only the newest one.
            thread.mark = functools.partial(OfSession, self._session)
            thread.note_session_id = self._session.set_session_id
            indicator = self.rec_indicator
            if indicator:
                # Queued before thread.start(), so it reaches the label before the session's
                # 'recording' does.
                _run_on_gui(self, lambda: indicator.set_session_text(''))
        else:
            thread = ResultThread(self.local_model)
            self._session = None
        # A QObject belongs to the thread that made it, and here that is the key listener's.
        # Its home is the GUI thread, like every other object the application holds (#52).
        _adopt_on_gui_thread(thread)
        self.result_thread = thread
        # With the REC label off, the tray icon is the only status feedback, so it is always wired.
        thread.statusSignal.connect(self.update_tray_status)
        thread.statusSignal.connect(self.note_status)
        small = getattr(self, 'capture_label', None)
        if small is not None:       # #376: with the status label off it hears of a dictation from here
            thread.statusSignal.connect(small.dictation)
        if self.rec_indicator:
            thread.statusSignal.connect(self.rec_indicator.updateStatus)
            thread.levelSignal.connect(self.rec_indicator.push_level)
            # #255: the bands of the voice, measured only when the label shows them
            thread.wants_bands = label_style.configured_style().spectrum
            thread.bandsSignal.connect(self.rec_indicator.push_bands)
            # #66 option B (M0): grey partial text; emitted only with misc.streaming_partials on
            thread.partialSignal.connect(self.rec_indicator.set_partial)
            # #71: the live Whisper preview in the transcript box; only with
            # misc.whisper_stream_preview on
            thread.previewSignal.connect(self.rec_indicator.set_preview)
            # a long take's progress bar (0.3.0); the continuous recorder transcribes segments
            # side by side and has no single progress to show
            if hasattr(thread, 'progressSignal'):
                thread.progressSignal.connect(self.rec_indicator.set_progress)
        thread.resultSignal.connect(self.on_transcription_complete)
        if hasattr(thread, 'takeSignal'):       # #150: the one-take recorder only
            thread.takeSignal.connect(self.on_take_recorded)
        if self._session is not None:
            thread.sessionEndedSignal.connect(self.on_session_ended)
            if self.rec_indicator and hasattr(thread, 'recognisingSignal'):
                # #108: the spinner in the transcript box while segments are in flight
                thread.recognisingSignal.connect(self.on_recognising)
        # #26: both recorders time each transcription with the length of the audio it was given
        thread.timingSignal.connect(self.note_transcription_timing)
        if hasattr(thread, 'longWaitSignal'):
            thread.longWaitSignal.connect(self.tell_long_wait)
        # A rebuild asked for during the recording happens once it is over.
        thread.finished.connect(self.reload_backend_if_pending)
        # #180: also a take that pasted nothing (cancelled, too short, a session that heard
        # nothing) ends the paste route's part in it; the number is what on_activation() was given
        # by remember_target_window() (None without a simulator)
        take, self._take = getattr(self, '_take', None), None
        if take is not None:
            if self._session is None:
                # The window that was in front NOW travels with the text (a session's is in its buffer):
                # when the text arrives, the next recording may have begun in another window.
                thread.mark = functools.partial(TakeText, target=self.input_simulator.target_window_id)
            # #289: and with the file, for a correction later, also of an older text
            thread.on_saved = functools.partial(self.input_simulator.entry_windows.note,
                                                window=self.input_simulator.window_of_this_take())
            thread.finished.connect(functools.partial(self.end_take, take))
        thread.start()
        late = getattr(self, 'late_transcriber', None)
        if late is not None:
            late.make_way()         # after the start: until then it would only try again (#296, #357)

    def end_take(self, take):
        """The recorder of take number `take` has finished, whatever it delivered (#180). Queued on
        the typing worker, behind any paste of that take: on GNOME this closes the RemoteDesktop
        session its start opened, which only a paste closed before."""
        simulator = getattr(self, 'input_simulator', None)
        typist = getattr(self, 'typist', None)
        if simulator is not None and typist is not None:
            typist.submit(simulator.take_over, take)

    def tell_long_wait(self):
        """#357: the wait for a slow server goes on, for minutes if need be; say so, and how to end it."""
        self.notify(TRAY_HINT_TITLE,
                    tr(LONG_WAIT).format(seconds=int(api_watch.PRESS_AGAIN_S)) + _then_the_recording())

    def stop_result_thread(self):
        if _thread_running(self.result_thread):
            self.result_thread.stop()
            _end_session_text(self)     # a cancelled session pastes nothing: the box has no paste to wait for
            if isinstance(getattr(self, '_session', None), SessionBuffer):
                _mic_session(self, 'over')       # #150: a pending warning no longer has a text to wait for
                self._session = None        # a segment still on its way does not open the box again

    def record_daily_stats(self, text):
        """Count the finished dictation for the heatmap (#16): counts only, on the stats worker
        so the GUI thread only queues the text. Empty text (the result after an error) is not
        a dictation."""
        stats = getattr(self, 'daily_stats', None)
        if stats is None or not text:
            return
        stats.record_async(text, daily_stats.tokenizer_source())

    def on_transcription_complete(self, result):
        # The 「最近一次轉寫」 figures arrive separately, through note_transcription_timing (#26).
        # Typing runs on a worker, in arrival order; an empty string is submitted as well
        # (the thread emits one after an error) and the chime below still plays.
        newest = session = getattr(self, '_session', None)
        if isinstance(result, OfSession):
            session, result = result
        if not isinstance(session, SessionBuffer):
            session = None          # (a stub host that never started one has none)
        if session is not None:
            # #75: a continuous session types nothing while it runs: the segment joins the
            # session's text, which the label shows and on_session_ended() pastes once
            session.add(result)
            if result.strip():
                self._entry_window = session.target
            indicator = getattr(self, 'rec_indicator', None)
            if indicator and session is newest:
                indicator.set_session_text(session.text())
        else:
            if isinstance(result, TakeText):
                if result.strip():
                    self._entry_window = result.target
                target, result = result.target, str(result)
                self.typist.submit(self.input_simulator.typewrite, result, target=target)
            else:                   # the '' after an error; a recording nobody started with the hotkey (--replay)
                self.typist.submit(self.input_simulator.typewrite, result)
            indicator = getattr(self, 'rec_indicator', None)
            if indicator:
                # #234 round 3: the take's preview, held in the box, becomes this text
                indicator.take_result(result)
        if getattr(self, 'daily_stats', None) is not None:      # none for a guest (--replay)
            self.record_daily_stats(result)
        popup = getattr(self, 'correction_popup', None)
        if popup is not None:       # one still to be built reads the history when it is
            popup.refresh()
        if session is None and ConfigManager.get_config_value('misc', 'noise_on_completion'):
            self.chime.play()       # (a session chimes once, for its paste)
        if _recording_mode() != 'continuous':
            # Re-arm the listener; a continuous session delivers many results and ends itself.
            self.key_listener.start()

    def on_take_recorded(self, audio):
        """#150: the audio of one take from the microphone (int16, as recorded): a one-take
        recorder's dictation, emitted right after its text, so this runs after
        `on_transcription_complete`, or one segment of a continuous session, emitted as the
        segment is cut. A dictation's check is queued on the typing worker, behind the paste; a
        segment's goes to the watch at once (nothing is pasted per segment; the warning waits for
        the session's text, `mic_gate`). Either way the check runs on the watch's own thread, so
        it neither comes before the text nor holds up a dictation or the session. Never raises."""
        watch = getattr(self, 'mic_noise', None)
        if watch is None:
            return
        try:
            if isinstance(getattr(self, '_session', None), SessionBuffer):
                watch.submit(audio, config_models.SAMPLE_RATE)
            else:
                self.typist.submit(watch.submit, audio, config_models.SAMPLE_RATE)
        except Exception:
            import traceback
            traceback.print_exc()

    def _show_mic_warning(self):
        """The gate's `show`, on whichever thread let the warning through: the notification, on
        the GUI thread."""
        _run_on_gui(self, lambda: self.notify(
            translate('mic_noise', mic_noise.WARNING_TITLE),
            translate('mic_noise', mic_noise.WARNING_TEXT)))

    def on_recognising(self, in_flight):
        """The continuous recorder's `recognisingSignal` (#108): how many segments are being
        recognised. The spinner beside the transcript box is on while there is one, however many
        there are, and off when the last result (or failure) is in. A cancelled session
        (`stop_result_thread`) has already closed the box; counts it queued before that must not
        open it again."""
        indicator = getattr(self, 'rec_indicator', None)
        thread = getattr(self, 'result_thread', None)
        if indicator is None or not getattr(thread, 'is_running', True):
            return
        indicator.set_recognising(in_flight > 0)

    def on_session_ended(self, failed=False):
        """The continuous recorder's `sessionEndedSignal` (#75): every segment has arrived, so
        paste the whole session's text once, on the typing worker, into the window the session
        started in. A session that heard nothing pastes nothing; one that ended on a failure
        (`failed`, a microphone that broke) still pastes what was heard, and the failure itself
        was reported by the recorder."""
        newest = getattr(self, '_session', None)
        session = failed.session if isinstance(failed, OfSession) else newest
        if session is newest:
            self._session = None        # else the next one has begun already (#287)
        if not isinstance(session, SessionBuffer) or not session:
            _close_session_box(self)    # nothing to paste: the transcript box has nothing to wait for
            _mic_session(self, 'over')
            return
        self.typist.submit(self._deliver_session, session.target, session.text(),
                           session.segment_count, session.session_id)
        self.typist.submit(_mic_session, self, 'over')       # #150: behind the paste, whatever it did

    def _deliver_session(self, target, text, segments=1, session_id=None):
        """The typing worker's job for a session's paste. A start window that has been closed
        since gets nothing: the text is on the clipboard (the simulator put it there), the
        correction window is opened, and the exception goes on to the worker's handler, which
        reports it as a paste failure (the toast, the 診斷 page). `segments` is how many dictations
        the text holds, `session_id` the id they carry in the history: Shift+Enter in the correction
        window replaces a paste of one (#84), or this whole session (#321).
        Whatever the paste did, the transcript box beside the label closes after it (#89)."""
        try:
            self.input_simulator.paste_into(target, text)
        except TargetWindowGone:
            _run_on_gui(self, self.open_correction_popup)
            raise
        finally:
            _run_on_gui(self, lambda: _close_session_box(self))
        self.input_simulator.last_paste.note_session_paste(segments, session_id)

        def completed():
            if ConfigManager.get_config_value('misc', 'noise_on_completion'):
                self.chime.play()
        _run_on_gui(self, completed)        # the chime is Qt's: the GUI thread plays it


if __name__ == '__main__':
    # #180: in a Wayland session the windows go through XWayland, as the AppImage's AppRun has them,
    # so that the REC label never takes the focus; before anything makes a QApplication
    wayland_session.prefer_xwayland()
    # Before any HTTPS (update check, model download, API mode): verify with the OS (tls.py).
    # It writes nothing, so it may come before the single-instance claim.
    tls.use_os_trust_store()
    # The lock was claimed at the top of this module (_CLAIM, #57); a WOKE launch ended there.
    # One that found a primary it could not wake says so here, where the dialog's imports are
    # loaded, and still writes nothing. The headless modes never touch the lock, and a --replay
    # run is a guest next to the real app (_CLAIM is None for both).
    guest = _is_replay_run(sys.argv[1:])
    if _CLAIM == single_instance.NOT_RESPONDING:
        report_not_responding()
        sys.exit(single_instance.EXIT_NOT_RESPONDING)
    if _CLAIM == single_instance.STILL_STARTING:
        report_still_starting()
        sys.exit(single_instance.EXIT_NOT_RESPONDING)
    if _CLAIM == single_instance.CANNOT_WAKE:
        report_cannot_wake()
        sys.exit(single_instance.EXIT_NOT_RESPONDING)
    if _CLAIM == single_instance.OTHER_INSTALL:
        report_not_responding(OTHER_INSTALL_TITLE, OTHER_INSTALL_MESSAGE)
        sys.exit(single_instance.EXIT_NOT_RESPONDING)
    frozen_paths = app_paths.prepare_frozen_environment()
    if _PRIORITY_NOTE:
        print(_PRIORITY_NOTE)       # #100: printed now, the log is open (a windowed build has no stdout)
    # #44 Q3: the renamed install keeps the GPU choice Windows had for the old exe paths
    # (registry only, microseconds; before the selftest branch so CI exercises it too).
    if frozen_paths is not None and sys.platform == 'win32' and not guest:
        from whispernib import legacy_install
        legacy_install.carry_over(app_paths.install_dir(), sys.executable)
    # The debug flags (docs/debug-trace.md): without --debug-trace / --replay / the environment
    # variable both calls return at once and the program is exactly what it was.
    debug_trace.install_log_stamps()
    if '--selftest' in sys.argv:
        from whispernib import selftest
        sys.exit(selftest.main(sys.argv[1:]))
    elif '--update-check' in sys.argv:
        from whispernib import updater
        sys.exit(updater.cli_main(sys.argv[1:]))
    elif '--update-from-file' in sys.argv:      # CI only (#77): updater.cli_install_main
        if app_paths.is_appimage_build():       # #33
            from whispernib import appimage_update
            sys.exit(appimage_update.cli_install_main(sys.argv[1:]))
        from whispernib import updater
        sys.exit(updater.cli_install_main(sys.argv[1:]))
    elif '--font-diag' in sys.argv:             # CI only: font_diag.cli_main
        from whispernib import font_diag
        sys.exit(font_diag.cli_main(sys.argv[1:]))
    elif '--font-check' in sys.argv:            # CI only, started by --selftest (#483)
        from whispernib import font_check
        sys.exit(font_check.cli_main(sys.argv[1:]))
    else:
        # the dev switch (#69): one simulated failure for the next take, read before the app starts
        _arm_simulated_errors()
        # #88: the app's own INFO records (page-switch timing, ...) go to stdout, the application
        # log; after install_log_stamps() so they carry its stamps, before the window is built.
        app_logging.configure()
        sigterm.install()       # #282; before the key listener, whose evdev backend hands on to it
        application = WhisperWriterApp(
            config_seeded=bool(frozen_paths and frozen_paths.get('seeded')), guest=guest)
        application.finishes_deletions = not guest
        debug_trace.attach(application)
        _start_cursor_trace_if_asked(application)
        application.run()
