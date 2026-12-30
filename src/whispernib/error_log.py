# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What went wrong, in words a user can act on (0.3.0 #69).

Before this a failed transcription showed the bare word "error" on the floating label and a
traceback on stderr nobody reads. The incident that started it (2026-12-11): a system upgrade put
a newer NVIDIA user-space library next to an older kernel module, the running service raised
`CUDA failed with error out of memory` and then, on every take, `parallel_for failed:
cudaErrorInvalidDevice: invalid device ordinal`; the label said "error" until a reboot.

This module is the one place that decides what a failure is called and remembers it:

- `classify(exc, stage)` -> (category, code). The category is what the floating label, the toast
  title and the diagnostics table say (GPU, model load, transcription, paste, network); the code
  picks the plain-language sentences. The stage says what was being done ('recording',
  'transcribe', 'model_load', 'paste'). A CUDA runtime failure is recognised by its message.
- `ErrorLog` keeps the last 50 failures in one small JSON file in the per-user data dir
  (`app_paths.error_log_path`), so they are still there after a restart: time, category, code,
  the exception's type and message, its traceback, and `fallback` ('cpu' when the take was
  retried there and succeeded, which the faster-whisper engine did up to 0.4). Only the
  language-neutral facts are stored; the sentences are made when they are shown, in the interface
  language (`code_title`, `entry_hint` ...).
- `report()` records one failure and tells the listeners (main.py's: the toast and the label's
  reason). It never raises: a log that cannot be written must not turn one failure into two.
- `ToastMerger` is the 60 s rule: the same category within a minute is one toast with a count.

Nothing here imports Qt but QtCore's translator (through i18n), so it is cheap to import.
Behaviour is pinned by tests/test_error_log.py.
"""
import datetime
import json
import os
import re
import socket
import ssl
import threading
import time
import traceback

from whispernib.i18n import QT_TRANSLATE_NOOP, translate
from whispernib.notice import PART_TYPED, PRESS_CTRL_V, TEXT_IN_THE_WINDOW

LIMIT = 50                     # failures kept
MERGE_WINDOW_S = 60            # the same category within this is one toast (x N)
MESSAGE_LIMIT = 600            # characters of an exception message kept
TRACEBACK_LIMIT = 12000        # characters of a traceback kept (its end, where the cause is)
VERSION = 1

GPU = 'gpu'
MODEL_LOAD = 'model_load'
TRANSCRIBE = 'transcribe'
PASTE = 'paste'
NETWORK = 'network'
MICROPHONE = 'microphone'       # the input stream could not be opened or broke (stage 'recording')
FONT = 'font'                   # the UI font could not be loaded at start-up (stage 'font', ui/theme.py)
EXPORT = 'export'               # a file the user asked to save could not be written (stage 'export', #67)
# A stage, not a category (#126): the server setup skill inside this installation could not be
# read or prepared. Its failure is reported in the 'export' category (nothing was saved) but with
# its own code, because the words of 'export' (another folder, free disk space) are for an
# OSError only. The caller picks it for any exception that is not an OSError.
SKILL = 'skill'
# Another stage (#128): the skill's folder in Claude Code could not be removed or moved away (a
# program holds a file in it open, or the folder is protected). Also reported in the 'export'
# category, with its own code: 「The file was not saved」 would say the wrong thing.
SKILL_REMOVE = 'skill-remove'
# Another stage (#232): a downloaded model could not be deleted (on Windows a program holds the
# file open). Also reported in the 'export' category, with its own code.
MODEL_DELETE = 'model-delete'
# Another stage (#321, #373): a label of a dictation could not be written. Likewise.
LABEL = 'label'
# Another stage (#373): "No speech" or "Exclude from training" could not be written, or taken back. Likewise.
MARK = 'mark'
# Another stage (#354): the folder of a transcript could not be deleted. Likewise.
TRANSCRIPT_DELETE = 'transcript-delete'
RECORD_DELETE = 'record-delete'         # the same for a dictation
COPY_DELETE = 'copy-delete'             # and for a copy of a transcript that was kept (#369)
# Another stage (#351): a transcript could not be saved, twice in a row. Likewise. The exception's
# `transcript_name` is the name that the list shows.
TRANSCRIPT_SAVE = 'transcript-save'
CATEGORIES = (GPU, MODEL_LOAD, TRANSCRIBE, PASTE, NETWORK, MICROPHONE, FONT, EXPORT)
# Stages whose failure is not followed by the recorder's own 'error' status: main.py shows the
# label's error itself for them.
STANDALONE_STAGES = ('model_load', 'paste')

CUDA_OOM = 'cuda-oom'
CUDA_DEVICE = 'cuda-device'
CUDA_OTHER = 'cuda-other'
NO_AUDIO = 'no-audio'           # the stream opened and delivered nothing (result_thread.NoAudioError, #76)
CPU_FAILED = 'cpu-failed'       # up to 0.4: the CPU retry of a take failed too; the list may still have one
TARGET_GONE = 'target-gone'     # a continuous session's window was closed before its paste (#75)
SCREEN_LOCKED = 'screen-locked'     # no key is sent to a lock screen (#142)
OWN_WINDOW = 'own-window'       # nor, in a Wayland session, into a window of this program (#141)
NO_PASTE_KEY = 'no-paste-key'   # Linux: no way to press the paste key worked (#49, #300)
PASTE_KEY_LATE = 'paste-key-late'   # X11: no answer for 10 s; the key, and the text, may come yet (#405)
NOT_TYPED = 'not-typed'         # ydotool did not type the text, or not all of it (#300)
PASTE_NOT_SET_UP = 'paste-not-set-up'   # GNOME on Wayland before "Set up": no key is tried (#180)
PASTE_NOT_READ = 'paste-not-read'   # X11, Windows: no program read the text after the key (#263, #256)
PASTE_OVERTAKEN = 'paste-overtaken'     # X11: something else came onto the clipboard before that (#301)
ANOTHER_WINDOW = 'another-window'   # another window than the one meant is in front (#343, #353)
TYPING_STOPPED = 'typing-stopped'   # that, a locked screen or our own window in the middle of typing (#448)
WINDOW_UNKNOWN = 'window-unknown'   # nobody knows which window a correction is for (#399, #289)
INTERRUPTED = 'interrupted'     # a click or a key of the user while old text was being deleted (#353)
PROGRAM_BUSY = 'program-busy'   # X11: the program in front has not taken the text before yet (#353)
CLIPBOARD_NOT_KEPT = 'clipboard-not-kept'  # pasted, but the old clipboard is gone (#257)
REPLACE_REFUSED = 'replace-refused'  # Shift+Enter could not replace, so it pasted new text (#84)
SKILL_UNREADABLE = 'skill-unreadable'   # the program's own skill could not be read or prepared (#126)
NO_KEY = 'no-key'               # the OpenAI API was asked for with no key set (#129)
SERVER_NEEDS_KEY = 'server-needs-key'   # a server answered 401 to a request that carried no key (#129)
# #132: the same, and OPENAI_API_KEY is set in the environment: it is only sent to api.openai.com
SERVER_NEEDS_KEY_ENV = 'server-needs-key-env'
SKILL_NOT_REMOVED = 'skill-not-removed'     # the skill's folder in Claude Code stayed (#128)
MODEL_NOT_DELETED = 'model-not-deleted'     # a downloaded model's file stayed (#232)
LABELS_NOT_SAVED = 'labels-not-saved'       # of dictations; their rows are marked (#321, #373)
MARK_NOT_SAVED = 'mark-not-saved'           # nothing changed (#373)
TRANSCRIPT_NOT_DELETED = 'transcript-not-deleted'  # its text, and a recording's sound, stayed (#354)
RECORD_NOT_DELETED = 'record-not-deleted'           # nor all of a dictation (#354)
COPY_NOT_DELETED = 'copy-not-deleted'               # nor a kept copy of a transcript (#369)
TRANSCRIPT_NOT_SAVED = 'transcript-not-saved'       # it is in memory, and is tried again (#351)
# #357: the server answers its health checks, but no text came
SERVER_TOO_SLOW = 'server-too-slow'     # within api_watch.FAR_S
SERVER_CUT_OFF = 'server-cut-off'       # something in between ended the request first (a proxy's limit)
RECORDING_TOO_LONG = 'recording-too-long'   # the server says so, before the upload or after it (#383)
ENGINE_STOOD_STILL = 'engine-stood-still'   # our whisper-server at its start, twice (#340)
SERVER_NOT_OURS = 'server-not-ours'     # a script's: it was started by somebody else (#425)
PORTS_HELD = 'ports-held'               # other programs have every port that was tried for our server (#517)
CODES = (SERVER_NOT_OURS, PORTS_HELD, ENGINE_STOOD_STILL, RECORDING_TOO_LONG, SERVER_TOO_SLOW, SERVER_CUT_OFF, TRANSCRIPT_NOT_SAVED, LABELS_NOT_SAVED, MARK_NOT_SAVED, MODEL_NOT_DELETED, TRANSCRIPT_NOT_DELETED, RECORD_NOT_DELETED, COPY_NOT_DELETED, CUDA_OOM, CUDA_DEVICE, CUDA_OTHER, 'model-load', 'transcribe', CPU_FAILED, 'paste',
         'network', MICROPHONE, NO_AUDIO, TARGET_GONE, SCREEN_LOCKED, OWN_WINDOW, FONT,
         NO_PASTE_KEY, PASTE_KEY_LATE, NOT_TYPED, PASTE_NOT_SET_UP, PASTE_NOT_READ, PASTE_OVERTAKEN, ANOTHER_WINDOW, TYPING_STOPPED, WINDOW_UNKNOWN, INTERRUPTED, PROGRAM_BUSY,
         CLIPBOARD_NOT_KEPT, REPLACE_REFUSED, EXPORT, SKILL_UNREADABLE, SKILL_NOT_REMOVED, NO_KEY, SERVER_NEEDS_KEY, SERVER_NEEDS_KEY_ENV)
# A transcript that failed (#271, `report_transcript`). Not in CODES: it has no sentences in the
# tables below, its words are those of ui.failure_words for the text that the entry keeps.
TRANSCRIPT = 'transcript'
# Codes that are only listed on the diagnostics page: the user was already told at the time
# (the correction paste's own notice, the notification of a finished transcript), so no second
# toast and no error label.
QUIET_CODES = (REPLACE_REFUSED, TRANSCRIPT)
# Codes of a dictation that went well apart from this: the toast is a warning, and the label does not
# say that the paste failed.
WARNING_CODES = (CLIPBOARD_NOT_KEPT,)

_CUDA = re.compile(r'cuda|cudnn|cublas|cufft|curand|cusparse|cusolver|nvrtc', re.I)
_OUT_OF_MEMORY = re.compile(r'out of memory|alloc_failed|memory allocation', re.I)
_NO_DEVICE = re.compile(r'invalid device|device ordinal|no cuda-capable|driver version|'
                        r'insufficient driver|driver/library|system ?driver ?mismatch|'
                        r'no device|forward compatibility', re.I)
_NETWORK_NAMES = {'APIConnectionError', 'APITimeoutError', 'ConnectError', 'ConnectTimeout',
                  'ReadTimeout', 'WriteTimeout', 'PoolTimeout', 'RemoteProtocolError',
                  'ReadError', 'WriteError', 'Timeout', 'ConnectionError'}

# -- the sentences (English sources; zh-TW is in translations/) -----------------------------

# the floating label and the toast's title row: a few words
_LABELS = {
    GPU: QT_TRANSLATE_NOOP('error_log', 'GPU error'),
    MODEL_LOAD: QT_TRANSLATE_NOOP('error_log', 'Model load failed'),
    TRANSCRIBE: QT_TRANSLATE_NOOP('error_log', 'Transcription failed'),
    PASTE: QT_TRANSLATE_NOOP('error_log', 'Paste failed'),
    NETWORK: QT_TRANSLATE_NOOP('error_log', 'Network error'),
    MICROPHONE: QT_TRANSLATE_NOOP('error_log', 'Microphone error'),
    FONT: QT_TRANSLATE_NOOP('error_log', 'Font error'),
    EXPORT: QT_TRANSLATE_NOOP('error_log', 'Save failed'),
}
# the diagnostics table's category column
_NAMES = {
    GPU: QT_TRANSLATE_NOOP('error_log', 'GPU'),
    MODEL_LOAD: QT_TRANSLATE_NOOP('error_log', 'Model load'),
    TRANSCRIBE: QT_TRANSLATE_NOOP('error_log', 'Transcription'),
    PASTE: QT_TRANSLATE_NOOP('error_log', 'Paste'),
    NETWORK: QT_TRANSLATE_NOOP('error_log', 'Network'),
    MICROPHONE: QT_TRANSLATE_NOOP('error_log', 'Microphone'),
    FONT: QT_TRANSLATE_NOOP('error_log', 'Font'),
    EXPORT: QT_TRANSLATE_NOOP('error_log', 'Save'),
}
# the toast's title
_TITLES = {
    CUDA_OOM: QT_TRANSLATE_NOOP('error_log', 'GPU memory is full'),
    CUDA_DEVICE: QT_TRANSLATE_NOOP('error_log', 'GPU unavailable'),
    CUDA_OTHER: QT_TRANSLATE_NOOP('error_log', 'The GPU failed'),
    'model-load': QT_TRANSLATE_NOOP('error_log', 'The model did not load'),
    ENGINE_STOOD_STILL: QT_TRANSLATE_NOOP('error_log', 'The engine did not start'),
    SERVER_NOT_OURS: QT_TRANSLATE_NOOP('error_log', 'The engine did not start'),
    PORTS_HELD: QT_TRANSLATE_NOOP('error_log', 'The engine did not start'),
    'transcribe': QT_TRANSLATE_NOOP('error_log', 'Transcription failed'),
    CPU_FAILED: QT_TRANSLATE_NOOP('error_log', 'The CPU failed too'),
    'paste': QT_TRANSLATE_NOOP('error_log', 'The text was not pasted'),
    'network': QT_TRANSLATE_NOOP('error_log', 'Server unreachable'),
    MICROPHONE: QT_TRANSLATE_NOOP('error_log', 'Microphone unavailable'),
    NO_AUDIO: QT_TRANSLATE_NOOP('error_log', 'No sound from the microphone'),
    TARGET_GONE: QT_TRANSLATE_NOOP('error_log', 'The window was closed'),
    SCREEN_LOCKED: QT_TRANSLATE_NOOP('error_log', 'The screen was locked'),
    OWN_WINDOW: QT_TRANSLATE_NOOP('error_log', 'WhisperNib was in front'),
    NO_PASTE_KEY: QT_TRANSLATE_NOOP('error_log', 'The text was not pasted'),
    PASTE_KEY_LATE: QT_TRANSLATE_NOOP('error_log', 'The text is not pasted yet'),
    NOT_TYPED: QT_TRANSLATE_NOOP('error_log', 'The text was not pasted'),
    PASTE_NOT_SET_UP: QT_TRANSLATE_NOOP('error_log', 'Pasting is not set up'),
    PASTE_NOT_READ: QT_TRANSLATE_NOOP('error_log', 'The text was not pasted'),
    PASTE_OVERTAKEN: QT_TRANSLATE_NOOP('error_log', 'The text was not pasted'),
    ANOTHER_WINDOW: QT_TRANSLATE_NOOP('error_log', 'Another window was in front'),
    TYPING_STOPPED: QT_TRANSLATE_NOOP('error_log', 'The typing was stopped'),
    WINDOW_UNKNOWN: QT_TRANSLATE_NOOP('error_log', 'The text was not pasted'),
    INTERRUPTED: QT_TRANSLATE_NOOP('error_log', 'The replacement was interrupted'),
    PROGRAM_BUSY: QT_TRANSLATE_NOOP('error_log', 'The program was still busy'),
    CLIPBOARD_NOT_KEPT: QT_TRANSLATE_NOOP('error_log', 'The clipboard was not restored'),
    FONT: QT_TRANSLATE_NOOP('error_log', 'The font did not load'),
    EXPORT: QT_TRANSLATE_NOOP('error_log', 'The file was not saved'),
    SKILL_UNREADABLE: QT_TRANSLATE_NOOP('error_log', 'The skill could not be prepared'),
    SKILL_NOT_REMOVED: QT_TRANSLATE_NOOP('error_log', 'The skill was not removed'),
    MODEL_NOT_DELETED: QT_TRANSLATE_NOOP('error_log', 'The model was not deleted'),
    TRANSCRIPT_NOT_DELETED: QT_TRANSLATE_NOOP('error_log', 'The transcript was not deleted'),
    RECORD_NOT_DELETED: QT_TRANSLATE_NOOP('error_log', 'The dictation was not fully deleted'),
    COPY_NOT_DELETED: QT_TRANSLATE_NOOP('error_log', 'The copy of a transcript was not deleted'),
    TRANSCRIPT_NOT_SAVED: QT_TRANSLATE_NOOP('error_log', 'The transcript is not saved yet'),
    LABELS_NOT_SAVED: QT_TRANSLATE_NOOP('error_log', 'The corrections were not saved'),
    MARK_NOT_SAVED: QT_TRANSLATE_NOOP('error_log', 'The mark was not saved'),
    REPLACE_REFUSED: QT_TRANSLATE_NOOP('error_log', 'The old text was not replaced'),
    NO_KEY: QT_TRANSLATE_NOOP('error_log', 'No API key'),
    SERVER_NEEDS_KEY: QT_TRANSLATE_NOOP('error_log', 'This server needs an API key'),
    SERVER_NEEDS_KEY_ENV: QT_TRANSLATE_NOOP('error_log', 'This server needs an API key'),
    SERVER_TOO_SLOW: QT_TRANSLATE_NOOP('error_log', 'The server is too slow'),
    SERVER_CUT_OFF: QT_TRANSLATE_NOOP('error_log', 'The connection to the server was cut'),
    RECORDING_TOO_LONG: QT_TRANSLATE_NOOP('error_log', 'The recording is too long for the server'),
}
# one line for the table: what happened
_SUMMARIES = {
    CUDA_OOM: QT_TRANSLATE_NOOP('error_log', 'The GPU ran out of memory'),
    CUDA_DEVICE: QT_TRANSLATE_NOOP(
        'error_log', 'The GPU cannot be used: the driver does not match, or the card is gone'),
    CUDA_OTHER: QT_TRANSLATE_NOOP('error_log', 'The GPU reported an error'),
    'model-load': QT_TRANSLATE_NOOP('error_log', 'The model could not be loaded'),
    ENGINE_STOOD_STILL: QT_TRANSLATE_NOOP(
        'error_log', 'The transcription engine stood still while it started, twice, and was stopped'),
    SERVER_NOT_OURS: QT_TRANSLATE_NOOP('error_log', 'The engine did not start'),    # (the advice says why)
    PORTS_HELD: QT_TRANSLATE_NOOP('error_log', 'The engine did not start'),
    'transcribe': QT_TRANSLATE_NOOP('error_log', 'The recording could not be transcribed'),
    CPU_FAILED: QT_TRANSLATE_NOOP(
        'error_log', 'The recording failed on the GPU and again on the CPU'),
    'paste': QT_TRANSLATE_NOOP('error_log', 'The text could not be typed or pasted'),
    'network': QT_TRANSLATE_NOOP('error_log', 'The server could not be reached'),
    MICROPHONE: QT_TRANSLATE_NOOP('error_log', 'The microphone could not be opened'),
    NO_AUDIO: QT_TRANSLATE_NOOP(
        'error_log', 'The microphone opened but sent no sound: {device}'),
    TARGET_GONE: QT_TRANSLATE_NOOP(
        'error_log', 'The window the dictation started in was closed, so the text was not pasted'),
    SCREEN_LOCKED: QT_TRANSLATE_NOOP(
        'error_log', 'The screen was locked, so the text was not pasted'),
    OWN_WINDOW: QT_TRANSLATE_NOOP(
        'error_log', 'A window of WhisperNib was in front, so the text was not pasted'),
    NO_PASTE_KEY: QT_TRANSLATE_NOOP(
        'error_log', 'The desktop did not let WhisperNib press the paste key, so the text was not '
        'pasted'),
    PASTE_KEY_LATE: QT_TRANSLATE_NOOP(
        'error_log', 'The desktop does not answer, so the text is not pasted yet. It may still be pasted'),
    NOT_TYPED: QT_TRANSLATE_NOOP('error_log', 'The text could not be typed or pasted'),
    PASTE_NOT_SET_UP: QT_TRANSLATE_NOOP(
        'error_log', 'GNOME lets WhisperNib press the paste key only after you allow it once, so '
        'the text was not pasted'),
    PASTE_NOT_READ: QT_TRANSLATE_NOOP(
        'error_log', 'WhisperNib pressed Ctrl+V, but the program in front did not take the text'),
    PASTE_OVERTAKEN: QT_TRANSLATE_NOOP(
        'error_log', 'Something else was copied before the program in front took the text, so the text '
        'was not pasted'),
    ANOTHER_WINDOW: QT_TRANSLATE_NOOP(
        'error_log', 'Another window came to the front just before the paste, so the text was not pasted'),
    TYPING_STOPPED: QT_TRANSLATE_NOOP(
        'error_log', 'The typing was stopped, so only a part of the text was typed'),
    WINDOW_UNKNOWN: QT_TRANSLATE_NOOP(
        'error_log', 'WhisperNib does not know which window this recording was for, so the text was not pasted'),
    INTERRUPTED: QT_TRANSLATE_NOOP(
        'error_log', 'You clicked or pressed a key while the old text was being deleted, so the corrected '
        'text was not pasted'),
    PROGRAM_BUSY: QT_TRANSLATE_NOOP(
        'error_log', 'The program in front was still busy with the text before, so the corrected text was '
        'not pasted'),
    CLIPBOARD_NOT_KEPT: QT_TRANSLATE_NOOP(
        'error_log', 'The text was pasted, but what you had copied before was too large, or too slow '
        'to read, or can only be read by its own program, so it is no longer on the clipboard'),
    FONT: QT_TRANSLATE_NOOP(
        'error_log', 'The program\'s font could not be loaded, so the system font is used'),
    REPLACE_REFUSED: QT_TRANSLATE_NOOP(
        'error_log', 'Shift+Enter could not replace the last paste, so the corrected text was '
        'pasted as new text'),
    EXPORT: QT_TRANSLATE_NOOP('error_log', 'The file could not be written'),
    SKILL_UNREADABLE: QT_TRANSLATE_NOOP(
        'error_log', 'The server setup skill inside this installation could not be read or prepared'),
    SKILL_NOT_REMOVED: QT_TRANSLATE_NOOP(
        'error_log', "The server setup skill's folder in Claude Code could not be removed"),
    MODEL_NOT_DELETED: QT_TRANSLATE_NOOP('error_log', 'A model file could not be deleted'),
    TRANSCRIPT_NOT_DELETED: QT_TRANSLATE_NOOP(
        'error_log', 'A transcript could not be deleted, and is still in the list'),
    RECORD_NOT_DELETED: QT_TRANSLATE_NOOP(
        'error_log', 'A part of a dictation could not be deleted, and it is still in the list'),
    COPY_NOT_DELETED: QT_TRANSLATE_NOOP(
        'error_log', 'A kept copy of a transcript could not be deleted'),
    TRANSCRIPT_NOT_SAVED: QT_TRANSLATE_NOOP(
        'error_log', 'The transcript "{name}" could not be saved'),
    LABELS_NOT_SAVED: QT_TRANSLATE_NOOP(
        'error_log', 'A correction could not be saved. Its row in the list is marked'),
    MARK_NOT_SAVED: QT_TRANSLATE_NOOP(
        'error_log', '"No speech" or "Exclude from training" could not be saved. The dictation is as it was'),
    NO_KEY: QT_TRANSLATE_NOOP(
        'error_log', 'The OpenAI API needs an API key, and none is set'),
    SERVER_NEEDS_KEY: QT_TRANSLATE_NOOP(
        'error_log', 'The server refused the request: it needs an API key, and none is set'),
    SERVER_NEEDS_KEY_ENV: QT_TRANSLATE_NOOP(
        'error_log', 'The server refused the request: it needs an API key, and none is set for '
        'it. OPENAI_API_KEY from the environment is only sent to api.openai.com'),
    SERVER_TOO_SLOW: QT_TRANSLATE_NOOP(
        'error_log', 'The server is running, but it sent no text for several minutes'),
    SERVER_CUT_OFF: QT_TRANSLATE_NOOP(
        'error_log', 'The server was still working, but the connection was ended before the text came'),
    RECORDING_TOO_LONG: QT_TRANSLATE_NOOP(
        'error_log', 'The server says that it takes no recording of this length'),
}
# what to do, in full (the table)
_ADVICE = {
    CUDA_OOM: QT_TRANSLATE_NOOP(
        'error_log', 'Close other programs that use the GPU, or reload the model'),
    CUDA_DEVICE: QT_TRANSLATE_NOOP('error_log', 'Restart the computer'),
    CUDA_OTHER: QT_TRANSLATE_NOOP('error_log', 'Reload the model, or restart the computer'),
    'model-load': QT_TRANSLATE_NOOP(
        'error_log', 'Check the model in the settings, or download it again'),
    ENGINE_STOOD_STILL: QT_TRANSLATE_NOOP(
        'error_log', 'Restart WhisperNib. If it happens again, restart the computer'),
    # also the exception's own words (whispercpp_backend.ServerNotOurs), so it says what happened too
    SERVER_NOT_OURS: QT_TRANSLATE_NOOP(
        'error_log', 'WhisperNib did not start the server that answered. A script must run whisper-server '
        'itself: with exec in a shell script, without start in a .bat. For a server in a container, use '
        'Settings › Model options (Recognition: API)'),
    PORTS_HELD: QT_TRANSLATE_NOOP(      # also the exception's own words (whispercpp_backend.PortsHeld)
        'error_log', 'Other programs hold every port that WhisperNib tried for its server. Restart WhisperNib. '
        'If it happens again, restart the computer'),
    'transcribe': QT_TRANSLATE_NOOP('error_log', 'Try again; the details are below'),
    CPU_FAILED: QT_TRANSLATE_NOOP('error_log', 'Restart the computer, then try again'),
    'paste': QT_TRANSLATE_NOOP('error_log', 'Check the input method in the settings'),
    'network': QT_TRANSLATE_NOOP(
        'error_log', 'Check the network and the server address in the settings'),
    MICROPHONE: QT_TRANSLATE_NOOP(
        'error_log', 'Check the input device in the settings, and that no other program has it'),
    NO_AUDIO: QT_TRANSLATE_NOOP(
        'error_log', 'Check that "{device}" is the microphone you mean, or choose another one '
        'in the settings'),
    TARGET_GONE: QT_TRANSLATE_NOOP(
        'error_log', 'The text is on the clipboard and in the correction window: paste it where '
        'you want it'),
    SCREEN_LOCKED: QT_TRANSLATE_NOOP(
        'error_log', 'The text is on the clipboard and in the correction window: paste it where '
        'you want it'),
    OWN_WINDOW: QT_TRANSLATE_NOOP(
        'error_log', 'The text is on the clipboard and in the correction window: paste it where '
        'you want it'),
    NO_PASTE_KEY: QT_TRANSLATE_NOOP(
        'error_log', 'The text is on the clipboard and in the correction window: paste it where '
        'you want it'),
    PASTE_KEY_LATE: QT_TRANSLATE_NOOP(
        'error_log', 'The text is on the clipboard and in the correction window. Wait a moment before you '
        'paste it yourself'),
    NOT_TYPED: QT_TRANSLATE_NOOP(
        'error_log', 'The text is on the clipboard and in the correction window: paste it where '
        'you want it'),
    PASTE_NOT_SET_UP: QT_TRANSLATE_NOOP(
        'error_log', 'The text is on the clipboard and in the correction window: paste it where '
        'you want it. To have WhisperNib paste from now on, press "Set up" in Settings › '
        'Recording options › Wayland and allow it in the window GNOME opens'),
    PASTE_NOT_READ: QT_TRANSLATE_NOOP(
        'error_log', 'The text is on the clipboard and in the correction window. Click where you '
        'want it, check that it is not there already, and press Ctrl+V'),
    PASTE_OVERTAKEN: QT_TRANSLATE_NOOP(
        'error_log', 'The text is in the correction window: paste it from there. The clipboard keeps what '
        'was copied'),
    ANOTHER_WINDOW: QT_TRANSLATE_NOOP(
        'error_log', 'The text is on the clipboard and in the correction window: paste it where '
        'you want it'),
    TYPING_STOPPED: QT_TRANSLATE_NOOP(
        'error_log', 'Delete the part that was typed, then paste: the whole text is on the clipboard and in '
        'the correction window'),
    WINDOW_UNKNOWN: QT_TRANSLATE_NOOP(
        'error_log', 'The text is on the clipboard and in the correction window: paste it where '
        'you want it'),
    INTERRUPTED: QT_TRANSLATE_NOOP(
        'error_log', 'Look how much of the old text is left, then press Ctrl+V: the corrected text is on '
        'the clipboard'),
    PROGRAM_BUSY: QT_TRANSLATE_NOOP(
        'error_log', 'Look at the text in the program first: it may have taken the corrected one by now. '
        'It is on the clipboard too'),
    CLIPBOARD_NOT_KEPT: QT_TRANSLATE_NOOP('error_log', 'Copy it again when you need it'),
    FONT: QT_TRANSLATE_NOOP(
        'error_log', 'Nothing needs doing: dictation works. Restart the program; if the font '
        'fails again, reinstall it'),
    REPLACE_REFUSED: QT_TRANSLATE_NOOP(
        'error_log', 'Delete the old text by hand; the details say why the replace was refused'),
    EXPORT: QT_TRANSLATE_NOOP(
        'error_log', 'Choose another folder or file name, and check that the disk has room'),
    SKILL_UNREADABLE: QT_TRANSLATE_NOOP(
        'error_log', 'The fault is in the program, not in where you saved it. Please report it, '
        'with the details of this entry'),
    SKILL_NOT_REMOVED: QT_TRANSLATE_NOOP(
        'error_log', 'The folder is still there as it was. Close Claude Code and any terminal or '
        'editor that has a file of it open, then try again; the details say which file'),
    MODEL_NOT_DELETED: QT_TRANSLATE_NOOP(
        'error_log', 'Another program may have the file open: close it and try again; the details '
        'say which file'),
    TRANSCRIPT_NOT_DELETED: QT_TRANSLATE_NOOP(
        'error_log', 'Another program may have a file of it open: close it and delete the transcript '
        'again; the details say where the files are'),
    RECORD_NOT_DELETED: QT_TRANSLATE_NOOP(
        'error_log', 'Another program may have its sound open: close it and delete the dictation '
        'again; the details say which file'),
    COPY_NOT_DELETED: QT_TRANSLATE_NOOP(
        'error_log', 'Another program may have the file open: close it and try again; the details '
        'say which file'),
    TRANSCRIPT_NOT_SAVED: QT_TRANSLATE_NOOP(
        'error_log', 'Its text is still there while WhisperNib runs, and saving is tried again by '
        'itself. Check that the disk has room and that you may write to the folder; the details say '
        'which one'),
    LABELS_NOT_SAVED: QT_TRANSLATE_NOOP(
        'error_log', 'Your text is still there while WhisperNib runs. Check the space on the disk, or '
        'close the program that has the file open. Then label the marked rows again; the details say '
        'which file'),
    MARK_NOT_SAVED: QT_TRANSLATE_NOOP(
        'error_log', 'The disk may be slow or full, or another program has the file open. Wait a moment, '
        'then try again'),
    NO_KEY: QT_TRANSLATE_NOOP(
        'error_log', 'Enter your API key in Settings › Model options (Recognition: API), or point the '
        'Base URL at a server of your own'),
    SERVER_NEEDS_KEY: QT_TRANSLATE_NOOP(
        'error_log', 'Enter the key this server gave you in Settings › Model options (Recognition: '
        'API), or sign in if the server has sign-in, then try again'),
    SERVER_NEEDS_KEY_ENV: QT_TRANSLATE_NOOP(
        'error_log', 'OPENAI_API_KEY from the environment is only sent to api.openai.com, never '
        'to another server. Enter the key this server gave you in Settings › Model options '
        '(Recognition: API), or sign in if the server has sign-in, then try again'),
    SERVER_TOO_SLOW: QT_TRANSLATE_NOOP(
        'error_log', 'Try again later. If it happens again, tell the person who runs the server'),
    SERVER_CUT_OFF: QT_TRANSLATE_NOOP(
        'error_log', 'Try a shorter recording. If it happens again, tell the person who runs the '
        'server: a proxy in front of it probably has a time limit that is too short'),
    RECORDING_TOO_LONG: QT_TRANSLATE_NOOP(
        'error_log', 'Make shorter recordings, or use the continuous mode. If the program keeps your '
        'recordings, this one is on the Correction page, where you can send it all the same'),
}
# what to do, short enough for one line of a toast
_HINTS = {
    CUDA_OOM: QT_TRANSLATE_NOOP('error_log', 'Close other GPU programs'),
    CUDA_DEVICE: QT_TRANSLATE_NOOP('error_log', 'Please restart the computer'),
    CUDA_OTHER: QT_TRANSLATE_NOOP('error_log', 'Reload the model'),
    'model-load': QT_TRANSLATE_NOOP('error_log', 'Check the model in the settings'),
    ENGINE_STOOD_STILL: QT_TRANSLATE_NOOP('error_log', 'Restart WhisperNib'),
    SERVER_NOT_OURS: QT_TRANSLATE_NOOP('error_log', 'Check the server path in the settings'),
    PORTS_HELD: QT_TRANSLATE_NOOP('error_log', 'Restart WhisperNib'),
    'transcribe': QT_TRANSLATE_NOOP('error_log', 'Please try again'),
    CPU_FAILED: QT_TRANSLATE_NOOP('error_log', 'Please restart the computer'),
    'paste': QT_TRANSLATE_NOOP('error_log', 'Check the input method'),
    'network': QT_TRANSLATE_NOOP('error_log', 'Check the network'),
    MICROPHONE: QT_TRANSLATE_NOOP('error_log', 'Check the input device'),
    NO_AUDIO: QT_TRANSLATE_NOOP(
        'error_log', '"{device}": check it, or choose another microphone in the settings'),
    TARGET_GONE: QT_TRANSLATE_NOOP('error_log', 'The text is on the clipboard'),
    SCREEN_LOCKED: QT_TRANSLATE_NOOP('error_log', 'The text is on the clipboard'),
    OWN_WINDOW: QT_TRANSLATE_NOOP('error_log', 'The text is on the clipboard'),
    NO_PASTE_KEY: QT_TRANSLATE_NOOP('error_log', 'The text is on the clipboard'),
    PASTE_KEY_LATE: QT_TRANSLATE_NOOP('error_log', 'The text is on the clipboard and may still be pasted'),
    NOT_TYPED: QT_TRANSLATE_NOOP('error_log', 'The text is on the clipboard'),
    PASTE_NOT_SET_UP: QT_TRANSLATE_NOOP(
        'error_log', 'The text is on the clipboard; press "Set up" in Settings › Recording '
        'options › Wayland'),
    PASTE_NOT_READ: QT_TRANSLATE_NOOP('error_log', 'The text is on the clipboard'),
    PASTE_OVERTAKEN: QT_TRANSLATE_NOOP('error_log', 'The text is in the correction window'),
    ANOTHER_WINDOW: QT_TRANSLATE_NOOP('error_log', 'The text is on the clipboard'),
    TYPING_STOPPED: QT_TRANSLATE_NOOP('error_log', 'The text is on the clipboard'),
    WINDOW_UNKNOWN: QT_TRANSLATE_NOOP('error_log', 'The text is on the clipboard'),
    INTERRUPTED: QT_TRANSLATE_NOOP('error_log', 'The text is on the clipboard'),
    PROGRAM_BUSY: QT_TRANSLATE_NOOP('error_log', 'Check the text; it is on the clipboard'),
    CLIPBOARD_NOT_KEPT: QT_TRANSLATE_NOOP('error_log', 'Copy it again when you need it'),
    FONT: QT_TRANSLATE_NOOP('error_log', 'The system font is used'),
    REPLACE_REFUSED: QT_TRANSLATE_NOOP('error_log', 'Delete the old text by hand'),
    EXPORT: QT_TRANSLATE_NOOP('error_log', 'Choose another folder'),
    SKILL_UNREADABLE: QT_TRANSLATE_NOOP('error_log', 'Please report this'),
    SKILL_NOT_REMOVED: QT_TRANSLATE_NOOP('error_log', 'Close the programs that use the folder'),
    MODEL_NOT_DELETED: QT_TRANSLATE_NOOP('error_log', 'Close the programs that use the file'),
    TRANSCRIPT_NOT_DELETED: QT_TRANSLATE_NOOP('error_log', 'Close the programs that use its files'),
    RECORD_NOT_DELETED: QT_TRANSLATE_NOOP('error_log', 'Close the programs that use its files'),
    COPY_NOT_DELETED: QT_TRANSLATE_NOOP('error_log', 'Close the programs that use the file'),
    LABELS_NOT_SAVED: QT_TRANSLATE_NOOP('error_log', 'Check the space on the disk'),
    MARK_NOT_SAVED: QT_TRANSLATE_NOOP('error_log', 'Wait a moment, then try again'),
    TRANSCRIPT_NOT_SAVED: QT_TRANSLATE_NOOP(
        'error_log', '{name}: the text is still there; check the disk'),
    NO_KEY: QT_TRANSLATE_NOOP('error_log', 'Enter an API key in the settings'),
    SERVER_NEEDS_KEY: QT_TRANSLATE_NOOP('error_log', 'Enter its key in the settings'),
    SERVER_NEEDS_KEY_ENV: QT_TRANSLATE_NOOP(
        'error_log', 'Enter its key in Settings › Model options (Recognition: API); OPENAI_API_KEY '
        'is only sent to OpenAI'),
    SERVER_TOO_SLOW: QT_TRANSLATE_NOOP('error_log', 'Try again later'),
    SERVER_CUT_OFF: QT_TRANSLATE_NOOP('error_log', 'Try a shorter recording'),
    RECORDING_TOO_LONG: QT_TRANSLATE_NOOP('error_log', 'Make shorter recordings'),
}
# stands for the device's name when PortAudio would not say (the sentences above carry {device})
UNKNOWN_DEVICE = QT_TRANSLATE_NOOP('error_log', 'unknown device')
# the same, when the take was retried on the CPU and went through
_FALLBACK_HINTS = {
    CUDA_OOM: QT_TRANSLATE_NOOP('error_log', 'Switched to the CPU'),
    CUDA_DEVICE: QT_TRANSLATE_NOOP('error_log', 'Switched to the CPU, restart soon'),
    CUDA_OTHER: QT_TRANSLATE_NOOP('error_log', 'Switched to the CPU'),
}
FALLBACK_CPU = 'cpu'
_FALLBACK_NOTE = QT_TRANSLATE_NOOP('error_log', 'This take was retried on the CPU and went through')
DETAILS_LINK = QT_TRANSLATE_NOOP('error_log', '[Details]')


def tr(text):
    return translate('error_log', text)


def category_label(category):
    """The short reason the floating label shows ('GPU error'), in the interface language."""
    return tr(_LABELS[category])


# What the label says of each failed paste: (context, sentence). "Press Ctrl+V" is only for a text that is on
# the clipboard and of which nothing can stand there yet, or it would be there twice. A new code needs a
# decision here (tests/test_failed_paste_label.py asks for it).
_PRESS_CTRL_V, _IN_THE_WINDOW = ('correction_paste', PRESS_CTRL_V), ('correction_paste', TEXT_IN_THE_WINDOW)
_PASTE_LABELS = {
    TARGET_GONE: _PRESS_CTRL_V,
    SCREEN_LOCKED: _PRESS_CTRL_V,
    OWN_WINDOW: _PRESS_CTRL_V,
    NO_PASTE_KEY: _PRESS_CTRL_V,
    PASTE_NOT_SET_UP: _PRESS_CTRL_V,
    PASTE_NOT_READ: _PRESS_CTRL_V,
    ANOTHER_WINDOW: _PRESS_CTRL_V,
    WINDOW_UNKNOWN: _PRESS_CTRL_V,
    INTERRUPTED: _PRESS_CTRL_V,
    TYPING_STOPPED: ('correction_paste', PART_TYPED),
    NOT_TYPED: ('error_log', _HINTS[PROGRAM_BUSY]),         # ("or not all of it": the user has to look)
    PROGRAM_BUSY: ('error_log', _HINTS[PROGRAM_BUSY]),
    PASTE_KEY_LATE: ('error_log', _HINTS[PASTE_KEY_LATE]),
    PASTE_OVERTAKEN: _IN_THE_WINDOW,                        # something else is on the clipboard
    'paste': _IN_THE_WINDOW,                                # nobody knows what is there
}


def entry_label(entry):
    """What the floating label says of a failure: the short reason, and of a failed paste what to do (#434)."""
    if entry['category'] != PASTE:
        return category_label(entry['category'])
    return translate(*_PASTE_LABELS.get(entry['code'], _IN_THE_WINDOW))     # (that is true of every text)


def category_name(category):
    """The diagnostics table's category column ('GPU')."""
    return tr(_NAMES[category])


def _say(table, code, device=None, name=None):
    """The sentence of `code` from `table`, with `{device}` (only the no-audio code has one)
    filled in: the device's name, or UNKNOWN_DEVICE; and `{name}` (a transcript's, #351)."""
    text = tr(table[code])
    if '{device}' in text:
        text = text.replace('{device}', device or tr(UNKNOWN_DEVICE))
    if '{name}' in text:
        text = text.replace('{name}', name or '?')
    return text


def code_title(code, device=None):
    return _say(_TITLES, code, device)


def code_summary(code, device=None, name=None):
    return _say(_SUMMARIES, code, device, name)


def code_advice(code, device=None):
    return _say(_ADVICE, code, device)


def code_hint(code, device=None, name=None):
    return _say(_HINTS, code, device, name)


def entry_title(entry):
    return code_title(entry['code'], entry.get('device'))


def entry_summary(entry):
    if entry['code'] == TRANSCRIPT:
        from whispernib.ui.failure_words import failure_text    # it imports this module
        return failure_text(entry.get('message'))
    return code_summary(entry['code'], entry.get('device'), entry.get('name'))


def entry_advice(entry):
    """'' when the summary says all there is to say."""
    if entry['code'] == TRANSCRIPT:
        return ''       # its sentence has the advice, where there is one
    return code_advice(entry['code'], entry.get('device'))


def entry_hint(entry):
    """The toast's one line: the retry on the CPU when there was one, else what to do."""
    if entry.get('fallback') == FALLBACK_CPU and entry['code'] in _FALLBACK_HINTS:
        return tr(_FALLBACK_HINTS[entry['code']])
    return code_hint(entry['code'], entry.get('device'), entry.get('name'))


def entry_fallback_note(entry):
    """'' unless the take was retried on the CPU."""
    return tr(_FALLBACK_NOTE) if entry.get('fallback') == FALLBACK_CPU else ''


def details_link():
    """The word at the end of a toast that leads to the diagnostics page."""
    return tr(DETAILS_LINK)


# -- classifying ------------------------------------------------------------------------------

def _chain(exc):
    """`exc` and everything it was raised from or while handling, without looping."""
    seen, stack = [], [exc]
    while stack:
        error = stack.pop()
        if error is None or any(error is other for other in seen):
            continue
        seen.append(error)
        stack += [error.__cause__, error.__context__]
    return seen


def _is_network(error):
    return (isinstance(error, (ConnectionError, TimeoutError, socket.gaierror, socket.timeout,
                               ssl.SSLError))
            or any(cls.__name__ in _NETWORK_NAMES for cls in type(error).__mro__))


def classify(exc, stage=None):
    """(category, code) of a failure. `stage` ('model_load', 'paste', 'transcribe' or None) is what
    the caller was doing; a CUDA runtime failure and a connection failure are recognised by the
    exception itself and win over it."""
    chain = _chain(exc)
    if any(getattr(error, 'no_audio', False) for error in chain):
        return MICROPHONE, NO_AUDIO         # #76: the stream opened and never delivered; its
        # message holds a device name, which no pattern below may read as a CUDA or network error
    if any(getattr(error, 'target_gone', False) for error in chain):
        return PASTE, TARGET_GONE           # #75: its message names a window, not a cause to read
    for error in chain:
        if getattr(error, 'paste_blocked', None) in (SCREEN_LOCKED, OWN_WINDOW, NO_PASTE_KEY, PASTE_KEY_LATE,
                                                     NOT_TYPED, PASTE_NOT_SET_UP, PASTE_NOT_READ, PASTE_OVERTAKEN,
                                                     ANOTHER_WINDOW, TYPING_STOPPED, WINDOW_UNKNOWN, INTERRUPTED, PROGRAM_BUSY):
            return PASTE, error.paste_blocked   # #141, #142, #256: likewise
    if any(getattr(error, 'clipboard_not_kept', False) for error in chain):
        return PASTE, CLIPBOARD_NOT_KEPT    # #257
    if any(getattr(error, 'replace_refused', False) for error in chain):
        return PASTE, REPLACE_REFUSED       # #84: its message is the guard's reason, not an OS error
    if any(getattr(error, 'api_key_missing', False) for error in chain):
        return TRANSCRIBE, NO_KEY           # #129: OpenAI asked for with no key
    if any(getattr(error, 'server_needs_key', False) for error in chain):
        if any(getattr(error, 'env_key_withheld', False) for error in chain):
            return TRANSCRIBE, SERVER_NEEDS_KEY_ENV     # #132
        return TRANSCRIBE, SERVER_NEEDS_KEY     # #129: a 401 to a request that carried no key
    if any(getattr(error, 'server_too_slow', False) for error in chain):
        return TRANSCRIBE, SERVER_TOO_SLOW      # #357: not "unreachable": it answers its checks
    if any(getattr(error, 'server_cut_off', False) for error in chain):
        return TRANSCRIBE, SERVER_CUT_OFF
    if any(getattr(error, 'recording_too_long', False) for error in chain):
        return TRANSCRIBE, RECORDING_TOO_LONG   # #383
    if any(getattr(error, 'stood_still', False) for error in chain):
        return MODEL_LOAD, ENGINE_STOOD_STILL   # #340: the model is not to blame
    if any(getattr(error, 'server_not_ours', False) for error in chain):
        return MODEL_LOAD, SERVER_NOT_OURS      # #425: nor is it here, nor the network
    if any(getattr(error, 'ports_held', False) for error in chain):
        return MODEL_LOAD, PORTS_HELD           # #517: likewise
    text =' | '.join(str(error) for error in chain)
    if _CUDA.search(text):
        if _NO_DEVICE.search(text):
            return GPU, CUDA_DEVICE
        if _OUT_OF_MEMORY.search(text):
            return GPU, CUDA_OOM
        return GPU, CUDA_OTHER
    if any(_is_network(error) for error in chain):
        return NETWORK, 'network'
    if stage == 'model_load':
        return MODEL_LOAD, 'model-load'
    if stage == 'paste':
        return PASTE, 'paste'
    if stage == FONT:
        return FONT, FONT
    if stage == EXPORT:
        return EXPORT, EXPORT
    if stage == SKILL:
        return EXPORT, SKILL_UNREADABLE
    if stage == SKILL_REMOVE:
        return EXPORT, SKILL_NOT_REMOVED
    if stage == MODEL_DELETE:
        return EXPORT, MODEL_NOT_DELETED
    if stage == LABEL:
        return EXPORT, LABELS_NOT_SAVED
    if stage == MARK:
        return EXPORT, MARK_NOT_SAVED
    if stage == TRANSCRIPT_DELETE:
        return EXPORT, TRANSCRIPT_NOT_DELETED
    if stage == RECORD_DELETE:
        return EXPORT, RECORD_NOT_DELETED
    if stage == COPY_DELETE:
        return EXPORT, COPY_NOT_DELETED
    if stage == TRANSCRIPT_SAVE:
        return EXPORT, TRANSCRIPT_NOT_SAVED
    if stage == 'recording':
        return MICROPHONE, MICROPHONE
    return TRANSCRIBE, 'transcribe'


# -- the persisted list -------------------------------------------------------------------------

def _now():
    return datetime.datetime.now().isoformat(timespec='seconds')


def _cut(text, limit, keep_end=False):
    text = str(text)
    if len(text) <= limit:
        return text
    return text[-limit:] if keep_end else text[:limit]


class ErrorLog:
    """The last LIMIT failures, newest last in memory and in the file, newest first from
    `entries()`. Thread-safe: reports come from the recorder's threads, the page reads on the
    GUI thread."""

    def __init__(self, path, limit=LIMIT, wall=_now):
        self.path = path
        self.limit = limit
        self._wall = wall
        self._lock = threading.RLock()
        self._entries = None            # loaded on first use
        self._listeners = []

    # -- file ----------------------------------------------------------------------------------
    def _load(self):
        if self._entries is not None:
            return
        self._entries = []
        try:
            with open(self.path, encoding='utf-8') as f:
                data = json.load(f)
            entries = data['entries']
            if not isinstance(entries, list):
                raise ValueError('entries is not a list')
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError):
            try:        # keep what might be recoverable, start again
                os.replace(self.path, self.path + '.unreadable')
            except OSError:
                pass
            return
        self._entries = [e for e in entries if isinstance(e, dict) and 'code' in e][-self.limit:]

    def _save(self):
        try:
            os.makedirs(os.path.dirname(self.path) or '.', exist_ok=True)
            tmp = f'{self.path}.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump({'version': VERSION, 'entries': self._entries}, f, indent=1,
                          ensure_ascii=False)
            os.replace(tmp, self.path)
        except OSError:
            pass            # the entry is still in memory and reaches the listeners

    # -- reading ---------------------------------------------------------------------------------
    def entries(self):
        """A copy of the kept entries, newest first."""
        with self._lock:
            self._load()
            return [dict(entry) for entry in reversed(self._entries)]

    def clear(self):
        with self._lock:
            self._entries = []
            self._save()

    # -- listeners -------------------------------------------------------------------------------
    def add_listener(self, listener):
        """Call `listener(entry)` after every report, on the thread that reported."""
        with self._lock:
            self._listeners.append(listener)

    def remove_listener(self, listener):
        with self._lock:
            if listener in self._listeners:
                self._listeners.remove(listener)

    # -- reporting -------------------------------------------------------------------------------
    def make_entry(self, exc, stage=None, fallback=None):
        category, code = classify(exc, stage)
        formatted = ''.join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        entry = {
            'time': self._wall(), 'category': category, 'code': code, 'stage': stage,
            'error_type': type(exc).__name__, 'message': _cut(exc, MESSAGE_LIMIT),
            'traceback': _cut(formatted, TRACEBACK_LIMIT, keep_end=True),
            'fallback': fallback,
        }
        device = getattr(exc, 'device', None)       # the no-audio code names its microphone (#76)
        if code == NO_AUDIO and device:
            entry['device'] = _cut(device, MESSAGE_LIMIT)
        if code == TRANSCRIPT_NOT_SAVED:
            entry['name'] = _cut(getattr(exc, 'transcript_name', ''), MESSAGE_LIMIT)
        return entry

    def report(self, exc, stage=None, fallback=None):
        """Record one failure and tell the listeners; returns the entry. Never raises.

        The listeners' copy has `told` when whoever raised `exc` has already said on the label what
        happened and what to do (correction_paste, #434). It is not kept."""
        try:
            entry = self.make_entry(exc, stage, fallback)
        except Exception:
            entry = {'time': self._wall(), 'category': TRANSCRIBE, 'code': 'transcribe',
                     'stage': stage, 'error_type': type(exc).__name__, 'message': '', 'traceback': '',
                     'fallback': fallback}
        return self._keep(entry, told=getattr(exc, 'told', False) is True)

    def report_transcript(self, error):
        """Record a transcript that failed, from the text that the store keeps of it
        (transcripts.failure); returns the entry. A `failure.Stored` brings its traceback. It is
        only listed: the notification of the finished job says it. Never raises."""
        return self._keep({
            'time': self._wall(), 'category': TRANSCRIBE, 'code': TRANSCRIPT, 'stage': TRANSCRIPT,
            'error_type': '', 'message': _cut(error or '', MESSAGE_LIMIT),
            'traceback': _cut(getattr(error, 'trace', ''), TRACEBACK_LIMIT, keep_end=True),
            'fallback': None})

    def _keep(self, entry, told=False):
        with self._lock:
            self._load()
            self._entries.append(entry)
            del self._entries[:-self.limit]
            self._save()
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener({**entry, 'told': True} if told else dict(entry))
            except Exception:
                traceback.print_exc()
        return entry


_default = None
_default_lock = threading.Lock()


def default():
    """The app's one ErrorLog (the per-user data dir's file)."""
    global _default
    with _default_lock:
        if _default is None:
            from whispernib import app_paths
            _default = ErrorLog(app_paths.error_log_path())
        return _default


def report(exc, stage=None, fallback=None):
    """`default().report(...)`: the call the recorders, the typing worker and main.py make."""
    return default().report(exc, stage, fallback)


def report_transcript(error):
    """`default().report_transcript(...)`: the call of the transcript queue and of a recording."""
    return default().report_transcript(error)


def add_listener(listener):
    default().add_listener(listener)


def remove_listener(listener):
    default().remove_listener(listener)


# -- the 60 s merge --------------------------------------------------------------------------------

class ToastMerger:
    """How many failures of one category the toast stands for: the same category again within
    MERGE_WINDOW_S of the last one is the next number, anything later starts at 1. The window
    follows the latest failure, so a steady stream stays one toast."""

    def __init__(self, window_s=MERGE_WINDOW_S, clock=time.monotonic):
        self.window_s = window_s
        self._clock = clock
        self._last = {}             # category -> (seconds of the last failure, its count)

    def count(self, category):
        now = self._clock()
        last = self._last.get(category)
        number = last[1] + 1 if last is not None and now - last[0] < self.window_s else 1
        self._last[category] = (now, number)
        return number
