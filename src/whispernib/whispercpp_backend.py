# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
whisper.cpp backend: a resident whisper-server child process on 127.0.0.1.

The program's local engine. The point is GPU portability: whisper.cpp builds for Vulkan (AMD,
Intel, NVIDIA), Metal and CUDA from one source tree.

Decoding follows the settings measured on 249 labelled clips
(whisper-dictate-ios docs/STEP1-EVAL.md, "建議的 iOS 解碼設定") and mirrors the iOS app's
WhisperEngine.swift field for field, except -mc while condition_on_previous_text is on:

    -l <language> -bs 5 -bo 5 --prompt <hotwords> --carry-initial-prompt -mc <N+1 | 224>
    --vad -vm <silero> -vt 0.5 -vspd 0 -vsd 2000 -vp 400 [-sns]

All of these are per-request multipart fields of whisper-server v1.9.6
(examples/server/server.cpp, get_req_parameters) except the VAD model path, which only
exists as the server's -vm start flag; that is why the server is started per model and
not shared.

The prompt is the hotwords string only, exactly as the iOS app sends it. The setting initial_prompt
is a field of its own, `start_prompt`, that only our fork of the server has (patch 0017, #315; a stock
server ignores it): the FIRST window reads it behind the hotwords, in the tokens they leave of the
223, whatever max_context says, and no later window does. The live preview does not read it.
N is the number of tokens whisper.cpp itself makes of that string.
The server has no tokenize endpoint, so N is computed here with whisper.cpp's own tokenizer
and the vocabulary read from the model file (whispercpp_tokens; no request, #49). Only when
that file cannot be read is N read from the server's own log line
`initial prompt is too long (N tokens)` provoked by one probe request with max_context=2
(see PromptTokenProbe; every request costs a full 30 s encoder window, ~46 s on a CPU).
With model_options.local.condition_on_previous_text off, `-mc N+1` leaves room for
exactly the prompt and zero previous-window tokens, the hotwords kept on every 30 s window
(the iOS app's setting). On (the default), `-mc 224`, whisper.cpp's whole prompt budget:
the carried prompt still comes first in every window and the previous window's text only
fills the 223 - N tokens left after it, so it never pushes the hotwords out (see
max_context_for). max_context=0 would drop the prompt as well, and max_context=1 makes
v1.9.6 throw (n_take1 becomes -1 in whisper_full_with_state).
That covers the previous window inside one request. The text of an earlier request (continuous
mode, transcripts) is joined to the prompt by the app, and whisper.cpp keeps only the LAST 223
tokens of the whole string: transcription.context_to_send gives that text no more than the
hotwords leave, so that they are not cut off at the start (#283).

The server's stdout and stderr are merged into one pipe. Each line goes to a bounded
in-memory ring (used for the prompt probe and for start-up error messages) and to
whisper-server.log in app_paths.log_dir(), rotated at LOG_MAX_BYTES x LOG_BACKUPS. At the
verbosity used here neither stream carries transcribed text (v1.9.6 prints segment text
only with --print-realtime, which parse_options refuses); segment-format lines are dropped
anyway, and the backend's own log events carry counts, never text.

Intel integrated GPUs (Iris Xe / Xe-LP; docs/whispercpp-backend.md, "Intel 內建顯示晶片"):
the GPU is identified from the server's own start-up log (DeviceLog), flash attention is
turned off there when whispercpp.flash_attn is 'auto', and a server that dies after it was
up on a GPU is restarted once on the CPU for the rest of the session, because ggml-vulkan
has no CPU fallback of its own after device init.

The live preview (#208, whispercpp_preview): with opts['stream_adapter'] our fork's server is started
with --stream-adapter and makes the preview's stream before it opens its port. It may report a
failure (and serve dictation all the same) or die. Each configuration is started once, in the order
the model with the adapter, a smaller file after f16, no adapter; the first that holds is kept
(`_settled`), so there is no crash loop, and `preview` has the reason. The old process has always ended before the next
one starts: two loaded models at once do not fit on a small card. A server that dies later, in use, is
restarted on the GPU without the adapter first and on the CPU only when it dies again.

A server on the GPU that answers a take with HTTP 500 goes the same way (#208): patch 0014 keeps the
server alive when the beam search's cache does not fit into GPU memory, and every later take would fail
too. The body does not tell that from a take, or a VAD file, that can never work ("failed to process
audio" for all of them), so the CPU's answer to the same take decides: text means that the GPU was at
fault, another error that the request was, and then the GPU gets its server back.
"""
import atexit
import collections
import contextlib
import functools
import http.client
import io
import json
import logging
import logging.handlers
import ntpath
import os
import re
import shlex
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
import wave

import numpy as np

from whispernib import api_watch
from whispernib import app_paths
from whispernib import config_models
from whispernib import cpu_threads
from whispernib import load_progress
from whispernib import model_details
from whispernib import models
from whispernib import own_server
from whispernib import device_check
from whispernib import pdeathsig
from whispernib import pe_resources
from whispernib import shipped_files
from whispernib import transcribe_progress
from whispernib import whispercpp_preview
from whispernib import whispercpp_tokens
from whispernib import win_job
from whispernib.i18n import QT_TRANSLATE_NOOP, translate

# STEP1-EVAL "VAD-C": faster-whisper's VadOptions defaults, threshold as in both engines.
VAD_FIELDS = (
    ('vad_threshold', '0.5'),
    ('vad_min_speech_duration_ms', '0'),
    ('vad_min_silence_duration_ms', '2000'),
    ('vad_speech_pad_ms', '400'),
)
BEAM_SIZE = 5
BEST_OF = 5
TEMPERATURE_INC = 0.2          # same step as transcription.TEMPERATURE_FALLBACK_STEP
WHISPER_MAX_PROMPT_TOKENS = 223  # whisper_n_text_ctx / 2 - 1 for every Whisper model
WHISPER_PROMPT_CONTEXT = WHISPER_MAX_PROMPT_TOKENS + 1  # n_text_ctx / 2: a window's whole prompt budget

START_TIMEOUT_S = 180.0        # model load; a cold CPU load of f16 is the slow case
# With the preview's adapter: from the loaded model to the open port (the allocations, one
# transcription and one preview step on silence; seconds on a GPU).
STREAM_START_TIMEOUT_S = 120.0
STREAM_INFO_TIMEOUT_S = 5.0
DEVICE_LINES_WAIT_S = 5.0      # _wait_device_lines; only a server with another log takes that long
# At the end of a recording the preview is cancelled before the take is sent. A cancel is answered
# within a millisecond or so; a server that does not answer must not hold the take up for longer.
STREAM_CANCEL_WAIT_S = 0.3
REQUEST_TIMEOUT_S = 900.0     # a long dictation on the CPU can take minutes
# A graphics driver can stand still (#340), and nobody waits 15 minutes for that. A card that needs ten
# times the length of the recording is of no use; the first text also waits for its shaders.
GPU_TAKE_LIMIT_S, GPU_TAKE_FACTOR = 180.0, 10
STOP_WAIT_S = 5.0
# The same after a SIGTERM (#532): kill() and the wait after it have to come before sigterm.LIMIT_S. A server
# ends in about 0.1 s.
STOP_WAIT_AFTER_SIGTERM_S = 1.0
PROBE_LOG_WAIT_S = 3.0
LOG_RING_LINES = 200
BIND_ATTEMPTS = 3

_PROMPT_TOO_LONG = re.compile(r'initial prompt is too long \((\d+) tokens\)')
_BIND_FAILED = "couldn't bind"
_USAGE = re.compile(r'usage: ')
_MODEL_BEGUN = 'whisper_init_'  # the first words about the model file, before it is opened
HAND_OVER_WAIT_S = 1.0         # `docker run -d` ends a moment after the port of its container is open

# whisper.cpp model_options.whispercpp.flash_attn; 'auto' = off on Intel, upstream default
# (on, in v1.9.6) elsewhere.
FLASH_ATTN_SETTINGS = ('auto', 'on', 'off')
VENDORS = ('intel', 'amd', 'nvidia', 'other', 'cpu')
GGML_FTYPE_Q8_0 = 7            # ggml.h GGML_FTYPE_MOSTLY_Q8_0 (whisper_model_load: ftype = 7)

# whisper-server.log: about 2 MB per file, the current one plus five rotated ones (#310). A
# computer in daily use adds about 1 MB a day, so two old files reached back only 4 to 7 days;
# five reach about 10 to 14.
SERVER_LOG_FILE = 'whisper-server.log'
LOG_MAX_BYTES = 2 * 1024 * 1024
LOG_BACKUPS = 5

# Start-up log lines of whisper.cpp v1.9.6 (~/src/whisper.cpp at 96ec4d9):
#   ggml-vulkan.cpp ggml_vk_print_gpu_info:
#     "ggml_vulkan: 0 = NVIDIA GeForce RTX 5060 Ti (NVIDIA) | uma: 0 | rebar: 1 | ..."
#     The index is the Vulkan device number (backend name Vulkan<N>). The device name may
#     itself contain parentheses (Mesa: "Intel(R) Iris(R) Xe Graphics (TGL GT2)"), so the
#     driver is the LAST parenthesised group before " | uma:".
#   ggml-cuda.cu: "  Device 0: NVIDIA GeForce RTX 5060 Ti, compute capability 12.0, ..."
#   whisper.cpp whisper_init_with_params_no_state: "...: flash attn = 1"
#   whisper.cpp whisper_model_load: "whisper_model_load: ftype         = 7"
#   whisper.cpp whisper_backend_init_gpu: "...: using Vulkan0 backend" or "...: no GPU found"
# The ggml_vulkan device lines are printed while the backend registry initialises, i.e.
# before whisper_model_load reads a single weight; "using ... backend" only after the load.
_VK_DEVICE = re.compile(r'^ggml_vulkan: (\d+) = (.*) \(([^()]*)\) \| uma: (\d+)')
_CUDA_DEVICE = re.compile(r'^\s+Device (\d+): ([^,]+),')
_USING_GPU = re.compile(r'whisper_backend_init_gpu: using (\D+?)(\d+) backend')
_NO_GPU = re.compile(r'whisper_backend_init_gpu: no GPU found')
# The last line that DeviceLog reads. Also for a device without a number ("GPUOpenCL").
_GPU_CHOSEN = re.compile(r'whisper_backend_init_gpu: (?:using .+ backend|no GPU found)')
_FLASH_LINE = re.compile(r'whisper_init_with_params_no_state: flash attn\s*=\s*(\d+)')
_FTYPE_LINE = re.compile(r'whisper_model_load: ftype\s*=\s*(\d+)')
_BPE_LINE = re.compile(r'whisper_model_load: prompt tokenizer = bpe')      # patch 0016 (#294)
# The --print-realtime segment format (server.cpp whisper_print_segment_callback): the only
# shape in which v1.9.6 would put transcribed text on its stdout. Never written anywhere.
_SEGMENT_LINE = re.compile(r'^\s*\[\d{2}:\d{2}:\d{2}\.\d{3} --> \d{2}:\d{2}:\d{2}\.\d{3}\]')
_TEXT_PRINTING_FLAGS = ('-pr', '--print-realtime')
# `-pp` / --print-progress (server.cpp whisper_print_progress_callback, measured with v1.9.6 on a
# 77 s recording): one line "whisper_print_progress_callback: progress =  28%" per decoding window
# of a request, on stderr, carrying no text. The app turns it on (build_server_command) and reads
# the number for the floating label's bar (0.3.0); the lines are not written to the log.
_PROGRESS_LINE = re.compile(r'whisper_print_progress_callback: progress =\s*(\d+)%')

# Tray notifications (English source, translated when raised; zh_TW for the colleague).
NOTICE_TITLE = 'WhisperNib'
FAILED_TITLE = QT_TRANSLATE_NOOP('whispercpp_backend', 'Transcription failed')


class WhisperCppError(RuntimeError):
    """Raised for any whisper.cpp backend failure; the message is meant for the user."""

    model_not_to_blame = False      # True: certainly not the model file, so nobody checks it (model_check, #517)


class NotStarted(WhisperCppError):
    """No server ran at all: an option that cannot be used, or a program that the system does not start."""

    model_not_to_blame = True


class ServerLost(WhisperCppError):
    """The server ended during a request, and the one restart did not help. The next request starts
    it again, so what was asked can be asked later (#271)."""


class EngineClosed(ServerLost, api_watch.WaitEnded):
    """close() came: the program ends or starts again (#448). Not a failure, and the recorders report
    none, as for a WaitEnded."""

    def __init__(self):
        super().__init__('the engine was closed')


class ServerDied(WhisperCppError):
    """The server ended, or was stopped for taking too long (`timed_out`), before it was ready."""

    def __init__(self, message, timed_out=False):
        super().__init__(message)
        self.timed_out = timed_out


class PortTaken(ServerDied):
    """#425: another program answered on the port that was meant for the server."""


class ServerNotOurs(WhisperCppError):
    """#425: that, on every port that was tried. So the server_path is a script that lets somebody else start
    the server (a container, a service), and no other model file helps: it is no ServerDied. The words are
    for the user."""

    server_not_ours = True      # (error_log has a code for it)
    model_not_to_blame = True

    def __init__(self):
        from whispernib import error_log
        super().__init__(error_log.code_advice(error_log.SERVER_NOT_OURS))


class PortsHeld(WhisperCppError):
    """#517: the same without a script: the server is whisper.cpp's own program, so somebody else has the ports."""

    ports_held = True           # (error_log has a code for it)
    model_not_to_blame = True

    def __init__(self):
        from whispernib import error_log
        super().__init__(error_log.code_advice(error_log.PORTS_HELD))


class PortsLost(PortsHeld, ServerDied):
    """The server itself said at the last try that it cannot open the port, which it does after it has loaded
    the model. A start without the preview may still find a free one, so this is a ServerDied."""


class ServerStoodStill(ServerDied):
    """#340: with a GPU no server became ready, twice. The words are for the user; the log has the rest."""

    stood_still = True          # (error_log has advice of its own for it)

    def __init__(self):
        super().__init__(translate(
            'whispercpp_backend', 'whisper-server stood still while it started, twice, and was stopped. Please '
            'restart WhisperNib. If it happens again, restart the computer'), timed_out=True)


def take_limit_s(seconds, on_gpu):
    """How long a take of `seconds` may stay without an answer."""
    if not on_gpu:
        return REQUEST_TIMEOUT_S
    return min(REQUEST_TIMEOUT_S, max(GPU_TAKE_LIMIT_S, GPU_TAKE_FACTOR * seconds))


class StreamStartFailed(Exception):
    """The server cannot be used with the preview's adapter; `state` has the reason."""

    def __init__(self, state):
        super().__init__(state.reason)
        self.state = state


class EarlyRestart(Exception):
    """WhisperCppServer.start() stopped the server before its model load (abort_if said so)."""


# --- the GPU whisper-server picked -------------------------------------------------------

def vendor_of(name, driver=''):
    """
    'intel' | 'amd' | 'nvidia' | 'other' for a GPU device name (and driver name) as
    ggml prints them, e.g. 'Intel(R) Iris(R) Xe Graphics' / 'Intel Corporation'.
    """
    s = f'{name} {driver}'.lower()
    if 'intel' in s:
        return 'intel'
    if re.search(r'\bamd\b|radeon|\bradv\b', s):
        return 'amd'
    if re.search(r'nvidia|geforce|quadro|tesla|\brtx\b', s):
        return 'nvidia'
    return 'other'


class DeviceLog:
    """
    What the server's start-up log says about devices; fed one line at a time.

    Attributes:
        vulkan (dict[int, tuple[str, str]]): Vulkan device number -> (name, driver).
        cuda (dict[int, str]): CUDA/ROCm device number -> name.
        uma (dict[int, int]): Vulkan device number -> 1 for a GPU that shares the main memory.
        used (tuple[str, int] | str | None): ('Vulkan', 0) from "using Vulkan0 backend",
            'none' from "no GPU found", None before either line.
        flash_attn (int | None): the server's own "flash attn = N".
        ftype (int | None): the model's ggml ftype (7 = q8_0, 1 = f16).
        prompt_bpe (bool): the server cuts a prompt by byte pair encoding (patch 0016).
        settled (threading.Event): set by the reading thread once the server's choice of a GPU has
            been read, which comes after all the other lines, or once the output has ended (#428).
    """

    def __init__(self):
        self.vulkan = {}
        self.cuda = {}
        self.uma = {}
        self.used = None
        self.flash_attn = None
        self.ftype = None
        self.prompt_bpe = False
        self.settled = threading.Event()

    def feed(self, line):
        if _BPE_LINE.search(line):
            self.prompt_bpe = True
            return
        m = _VK_DEVICE.match(line)
        if m:
            self.vulkan[int(m.group(1))] = (m.group(2).strip(), m.group(3).strip())
            self.uma[int(m.group(1))] = int(m.group(4))
            return
        m = _CUDA_DEVICE.match(line)
        if m:
            self.cuda[int(m.group(1))] = m.group(2).strip()
            return
        m = _USING_GPU.search(line)
        if m:
            self.used = (m.group(1), int(m.group(2)))
            return
        if _NO_GPU.search(line):
            self.used = 'none'
            return
        m = _FLASH_LINE.search(line)
        if m:
            self.flash_attn = int(m.group(1))
            return
        m = _FTYPE_LINE.search(line)
        if m:
            self.ftype = int(m.group(1))

    def without_discrete_card(self):
        """Whether the server computes without a discrete graphics card (#272): on the processor,
        or on an integrated GPU (Vulkan `uma: 1`). A CUDA, Metal or unknown log counts as a card."""
        return self.used == 'none' or self.integrated()

    def integrated(self):
        """Whether the server computes on an integrated GPU (Vulkan `uma: 1`)."""
        return (isinstance(self.used, tuple) and self.used[0].lower() == 'vulkan'
                and self.uma.get(self.used[1]) == 1)

    def predicted_vendor(self, gpu_device):
        """
        The vendor of the GPU whisper.cpp WILL pick, known before the model load: the
        gpu_device-th Vulkan device, provided no CUDA/ROCm device was listed (those would
        come first in ggml's device order). None while that cannot be told yet.
        """
        if self.cuda or gpu_device not in self.vulkan:
            return None
        name, driver = self.vulkan[gpu_device]
        return vendor_of(name, driver)

    def resolve(self, use_gpu):
        """
        (device_name, vendor) of the running server.

        CPU when the GPU was switched off or whisper.cpp said "no GPU found"; the named
        device for "using <Backend><N> backend"; (None, 'other') when the log said neither
        (an unknown build or log format: treated as a GPU, the conservative case for the
        crash fallback).
        """
        if not use_gpu or self.used == 'none':
            return 'CPU', 'cpu'
        if isinstance(self.used, tuple):
            kind, n = self.used
            if kind.lower() == 'vulkan' and n in self.vulkan:
                name, driver = self.vulkan[n]
                return name, vendor_of(name, driver)
            if kind.lower() != 'vulkan' and n in self.cuda:
                return self.cuda[n], vendor_of(self.cuda[n])
            return f'{kind}{n}', 'other'
        return None, 'other'


def extra_flag_value(extra_args, flags):
    """The value of the last of `flags` in extra_args, or None. Takes the string the settings
    store as well as parse_options' list; a string that cannot be split counts as none
    (parse_options refuses it: no server runs with it)."""
    if isinstance(extra_args, str):
        try:
            extra_args = shlex.split(extra_args)
        except ValueError:
            return None
    args = list(extra_args or [])
    for flag, value in reversed(list(zip(args, args[1:]))):
        if flag in flags:
            return value
    return None


DEVICE_FLAGS = ('-dev', '--device')


def gpu_device_index(opts, environ=None):
    """whisper-server's gpu_device: -dev/--device in extra_args, else WHISPER_ARG_DEVICE, else 0."""
    value = extra_flag_value(opts.get('extra_args'), DEVICE_FLAGS)
    if value is None:
        value = (os.environ if environ is None else environ).get('WHISPER_ARG_DEVICE')
    try:
        return int(value) if value is not None else 0
    except ValueError:
        return 0


def server_threads(stored):
    """The -t for `model_options.whispercpp.threads` as stored: automatic where it is empty,
    else the number, cut to what this computer has (#435). The setting is not rewritten."""
    if stored is None:
        return cpu_threads.automatic()
    if isinstance(stored, bool) or not isinstance(stored, int) or stored < 1:
        return stored       # parse_options refuses it
    threads = cpu_threads.limited(stored)
    if threads != stored:
        _say_limited(stored, threads)
    return threads


@functools.lru_cache(maxsize=8)
def _say_limited(stored, used):
    """One log line for each pair, not one for each time the options are read."""
    print(f'whisper.cpp: threads is {stored}, this program may use {used} processors; '
          f'using {used}.')


def threads_in_use(section):
    """(number, origin) of the -t the server runs with, from the settings section as stored:
    origin is 'extra_args' (its -t / --threads comes later on the command line and wins),
    'setting' or 'automatic'."""
    value = extra_flag_value(section.get('extra_args'), ('-t', '--threads'))
    if value is not None:
        return value, 'extra_args'
    stored = section.get('threads')
    return server_threads(stored), 'automatic' if stored is None else 'setting'


def resolve_flash_attn(setting, vendor):
    """
    The flash_attn value to start whisper-server with: 'on' | 'off' | 'auto'.

    'auto' turns flash attention off on Intel and leaves the upstream default (on in
    v1.9.6) everywhere else, including while the vendor is still unknown (None). On Intel
    Xe-LP it is the suspect for vk::DeviceLostError aborts (whisper.cpp #3537: -nfa
    stabilised 4 Intel machines) and about 1.8x slower (vid_translate PR #2: 1197 ms on
    vs 658 ms off, i7-1255U).
    """
    if setting in ('on', 'off'):
        return setting
    return 'off' if vendor == 'intel' else 'auto'


def model_is_q8_0(model_path, ftype=None):
    """
    Whether the model is q8_0: the server's "ftype = 7" when known, else a variant.txt
    next to the model (the MSI layout, where the model file name carries no variant),
    else the file name.
    """
    if ftype is not None:
        return ftype == GGML_FTYPE_Q8_0
    try:
        with open(os.path.join(os.path.dirname(model_path), 'variant.txt'), encoding='utf-8') as f:
            return f.read().strip() == 'q8_0'
    except OSError:
        pass
    return 'q8_0' in os.path.basename(model_path or '')


def _shown_log_dir(log_dir=None, platform=None, environ=None):
    """
    The log folder as the user is told to find it: the folder actually in use (`log_dir`, else
    app_paths.log_dir(): WhisperNib on a fresh install, the old WhisperWriter folder on a machine
    that already had one, or wherever misc.log_dir points). On Windows a folder under %APPDATA%
    is shortened to the %APPDATA%\\... form the release notes use, which the user can paste into
    Explorer; any other folder is shown whole.
    """
    shown = log_dir or app_paths.log_dir(environ)
    if (platform or sys.platform) != 'win32':
        return shown
    appdata = (os.environ if environ is None else environ).get('APPDATA')
    if appdata:
        base = appdata.rstrip('\\/')
        if shown.replace('/', '\\').lower().startswith(base.replace('/', '\\').lower() + '\\'):
            return '%APPDATA%' + shown[len(base):]
    return shown


def cpu_fallback_message(log_dir=None):
    """The CPU-fallback notification; names the real log folder (%APPDATA%\\... on Windows)."""
    return translate('whispercpp_backend',
                     'The GPU failed; switched to the CPU (slower). Please send {logs} to the '
                     'developer').format(logs=_shown_log_dir(log_dir))


def failed_title():
    return translate('whispercpp_backend', FAILED_TITLE)


def failed_message(log_dir=None):
    """The notification for a dictation that could not be transcribed even after the restart."""
    return translate('whispercpp_backend',
                     'whisper-server still failed after a restart; this dictation has no '
                     'transcription. Please restart WhisperNib and send {logs} to the '
                     'developer').format(logs=_shown_log_dir(log_dir))


# --- whisper-server.log -----------------------------------------------------------------

class ServerLog:
    """
    whisper-server.log: the server's output lines and the backend's events, timestamped,
    rotated at LOG_MAX_BYTES with LOG_BACKUPS old files. Never given dictation text.

    A RotatingFileHandler used directly (no logging.Logger), so nothing reaches or depends
    on the process-wide logging configuration. A log directory that cannot be created
    disables the file; the app keeps working.
    """

    def __init__(self, log_dir, max_bytes=LOG_MAX_BYTES, backups=LOG_BACKUPS):
        self.path = None
        self.error = None
        self._handler = None
        if log_dir is None:
            return
        try:
            os.makedirs(log_dir, exist_ok=True)
            path = os.path.join(log_dir, SERVER_LOG_FILE)
            handler = logging.handlers.RotatingFileHandler(
                path, maxBytes=max_bytes, backupCount=backups, encoding='utf-8', delay=True)
        except OSError as e:
            self.error = e
            return
        handler.setFormatter(logging.Formatter('%(asctime)s %(message)s'))
        self.path, self._handler = path, handler

    def _write(self, kind, text):
        if self._handler is not None:
            self._handler.handle(logging.LogRecord(
                'whisper-server', logging.INFO, __file__, 0, f'{kind} | {text}', None, None))

    def server(self, line):
        self._write('server', line)

    def event(self, message):
        self._write('app   ', message)

    def close(self):
        handler, self._handler = self._handler, None   # later lines are dropped, not reopened
        if handler is not None:
            handler.close()


# --- configuration ----------------------------------------------------------------------

def parse_options(model_options):
    """
    Validate and normalise the whisper.cpp settings from the model_options section.

    Args:
        model_options (dict): ConfigManager's 'model_options' section.

    Returns:
        dict: server_path, model_path, vad_model_path (None when unset or not an existing
              file: no VAD then, 0.2.1 #59), use_gpu (False when the
              `device` setting is 'cpu'), flash_attn
              ('auto' | 'on' | 'off'), threads,
              suppress_nst, extra_args (list of str), vad (bool), language, temperature,
              hotwords (the hotword items joined with ', ', '' when unset),
              initial_prompt (str, '' when unset),
              condition_on_previous_text (local's, on unless set to false). The three paths have ~ and
              environment variables expanded, and a relative path is resolved against the
              install dir (app_paths.install_dir: the repo root, or the directory of the
              frozen executable), which is what lets the MSI's default config say
              'whisper.cpp/whisper-server.exe'.

    Raises:
        WhisperCppError: when a required path is missing or a value has the wrong type.
    """
    section = model_options.get('whispercpp') or {}
    local = model_options.get('local') or {}
    common = model_options.get('common') or {}

    # #252, #272: a path that points nowhere, or none, gives way to the shipped or the built server
    server_path = shipped_files.used('server_path', section.get('server_path') or None)
    model_path = section.get('model_path')
    if not server_path:
        raise NotStarted('model_options.whispercpp.server_path is not set '
                         '(path to the whisper-server executable).')
    if not model_path:
        raise NotStarted('model_options.whispercpp.model_path is not set '
                         '(path to a ggml model such as ggml-whisper-turbo-zhtw-r3.2-q8_0.bin).')

    threads = server_threads(section.get('threads'))
    if isinstance(threads, bool) or not isinstance(threads, int) or threads < 1:
        raise NotStarted(f'model_options.whispercpp.threads must be a positive integer, got {threads!r}.')

    extra = section.get('extra_args') or ''
    if not isinstance(extra, str):
        raise NotStarted('model_options.whispercpp.extra_args must be a string of flags.')
    try:
        extra_args = shlex.split(extra)
    except ValueError as e:
        raise NotStarted(f'model_options.whispercpp.extra_args cannot be split: {e}') from e
    if any(a in _TEXT_PRINTING_FLAGS for a in extra_args):
        raise NotStarted('model_options.whispercpp.extra_args must not contain --print-realtime '
                         '(-pr): it makes whisper-server print the dictated text to its log.')

    flash_attn = section.get('flash_attn')
    # YAML 1.1 reads a bare on/off as a boolean, so `flash_attn: off` arrives as False.
    if flash_attn is None:
        flash_attn = 'auto'
    elif isinstance(flash_attn, bool):
        flash_attn = 'on' if flash_attn else 'off'
    elif isinstance(flash_attn, str) and flash_attn.strip().lower() in FLASH_ATTN_SETTINGS:
        flash_attn = flash_attn.strip().lower()
    else:
        raise NotStarted(f'model_options.whispercpp.flash_attn must be auto, on or off, got {flash_attn!r}.')

    # #252: a path that points nowhere gives way to the shipped file
    vad_model_path = shipped_files.used('vad_model_path', section.get('vad_model_path') or None)
    # only a definite "no": a look that has no answer yet keeps the configured file (#252)
    if vad_model_path and shipped_files.is_there(vad_model_path, os.path.isfile) is False:
        # 0.2.1 #59: a VAD model that is not there means no VAD (the Status page says so);
        # whisper-server never gets -vm <missing>. The log names the file, not the folder.
        print(f'whisper.cpp: VAD model {os.path.basename(vad_model_path)} not found; VAD is off.')
        vad_model_path = None
    temperature = common.get('temperature')
    return {
        'server_path': server_path,
        'model_path': app_paths.resolve_install_path(model_path),
        'vad_model_path': vad_model_path,
        # what the settings say for the two paths above, which may name shipped stand-ins
        # (transcription.whispercpp_options keeps a running engine's while this is the same)
        'configured_files': {key: section.get(key) for key in shipped_files.SHIPPED},
        # model_options.whispercpp.device (rc.6 item 6): 'cpu' is what use_gpu=false was (-ng);
        # a file that still has use_gpu is migrated at load (config_models.migrate_stored)
        'use_gpu': section.get('device', 'gpu') != 'cpu',
        'flash_attn': flash_attn,
        'threads': threads,
        'suppress_nst': section.get('suppress_nst', True) is not False,
        'extra_args': extra_args,
        'vad': bool(vad_model_path) and bool(local.get('vad_filter')),
        # whisper-server's own default language is 'en', so "unset" must be sent as 'auto'
        'language': common.get('language') or 'auto',
        'temperature': 0.0 if temperature is None else float(temperature),
        'hotwords': config_models.items_text(common.get('hotwords')),
        'initial_prompt': (common.get('initial_prompt') or '').strip(),
        # the schema default is on; off keeps the -mc N + 1 of the iOS app (max_context_for)
        'condition_on_previous_text': local.get('condition_on_previous_text', True) is not False,
    }


def windows_short_path(path):
    """
    The 8.3 short form of an existing file's path (GetShortPathNameW), or None when it cannot
    be had. With 8.3 name creation disabled on the volume the call succeeds and returns the
    long name unchanged, so the caller must check the result for non-ASCII characters.
    """
    import ctypes
    from ctypes import wintypes
    get = ctypes.windll.kernel32.GetShortPathNameW
    get.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
    get.restype = wintypes.DWORD
    size = get(path, None, 0)
    if not size:
        return None
    buf = ctypes.create_unicode_buffer(size)
    n = get(path, buf, size)
    return buf.value if 0 < n < size else None


def _non_ascii_path_error(path):
    return NotStarted(translate(
        'whispercpp_backend',
        'The model file {name} is in a folder whose path has non-ASCII characters, which this '
        'whisper-server cannot open here and which has no short ASCII name either. Move the file to '
        'a folder whose path has only ASCII characters, or turn on 8.3 short names for the drive.'
    ).format(name=ntpath.basename(path)))


# Windows 10 1903: the first build that honours <activeCodePage>UTF-8</activeCodePage>.
UTF8_CODE_PAGE_BUILD = 18362


def windows_build():
    """The real Windows build number (not the compatibility-shimmed one), 0 when unknown."""
    try:
        return int(sys.getwindowsversion().platform_version[2])
    except (AttributeError, IndexError, TypeError, ValueError):
        return 0


def server_reads_utf8(server_path, platform=None, build=None, declares=None):
    """
    Whether whisper-server at `server_path` will read its -m / -vm arguments as UTF-8: Windows
    10 1903 or later AND the executable carries a manifest with activeCodePage UTF-8 (every
    build of ours does, packaging/windows/whisper-server.manifest; a server the user pointed
    the app at may not). Always False off Windows, where the question does not arise.
    """
    if (platform or sys.platform) != 'win32':
        return False
    if (windows_build() if build is None else build) < UTF8_CODE_PAGE_BUILD:
        return False
    return (declares or pe_resources.declares_utf8_code_page)(server_path)


def process_paths(model, vad=None, platform=None, short_path=None, utf8=False):
    """
    How a whisper.cpp process is given the model and VAD files: (model_arg, vad_arg).

    On Windows whisper.cpp reads `-m` / `-vm` through the ANSI code page, so a path with
    characters outside ASCII (a Chinese folder name, a Chinese user name under %LOCALAPPDATA%)
    is mangled and the load aborts with 0xC0000409 (#79). Linux, macOS and a path that is
    pure ASCII on Windows are returned unchanged. For a Windows path that is not ASCII:

    1. `utf8` (server_reads_utf8: the server's manifest makes its ANSI code page UTF-8): the
       full path as it is;
    2. else its 8.3 short path (GetShortPathNameW), accepted only when that is pure ASCII --
       with 8.3 names disabled on the volume (a data drive, a managed PC) Windows hands back the
       long name, which is no help;
    3. else WhisperCppError telling the user to move the file.

    The process's working directory is deliberately NOT part of this: starting whisper-server
    in the model's folder (so that a bare file name would do) would make ggml's backend loader,
    which also looks in the current directory for ggml-*.dll, load a DLL planted in a folder
    the user can write to. See server_cwd.

    Args:
        model (str): the model file (absolute, as parse_options resolves it).
        vad (str | None): the VAD model file, or None.
        platform (str | None): sys.platform by default; injectable for tests.
        short_path (callable | None): path -> 8.3 path or None; windows_short_path by default.
        utf8 (bool): the server reads its arguments as UTF-8.

    Returns:
        tuple: (model_arg, vad_arg); vad_arg is None when `vad` is.

    Raises:
        WhisperCppError: when a file's path is not ASCII and the server cannot take it as it is
            and it has no ASCII short path.
    """
    if (platform or sys.platform) != 'win32' or utf8:
        return model, vad
    short_path = short_path or windows_short_path
    args = []
    for path in (model, vad):
        if not path or path.isascii():
            args.append(path)
            continue
        short = short_path(path)
        if not short or not short.isascii():
            raise _non_ascii_path_error(path)
        args.append(short)
    return args[0], args[1]


def is_script(path):
    """Whether `path` is no program of the system itself (ELF, or MZ on Windows), so a shell script or a .bat.
    A file that cannot be read counts as one."""
    try:
        with open(path, 'rb') as f:
            head = f.read(4)
    except OSError:
        return True
    return head != b'\x7fELF' and head[:2] != b'MZ'


def server_cwd(server_path, platform=None):
    """
    The working directory whisper-server is started in: its own folder on Windows, the app's
    (None) elsewhere.

    ggml's backend loader (GGML_BACKEND_DL, the Windows build) searches the executable's
    folder AND the current directory for ggml-*.dll. The app's own working directory depends
    on how it was launched, and a user-writable model folder must never be the one searched
    (#79), so the folder that holds the bundled DLLs anyway is made explicit. Never derived
    from a model or VAD path.
    """
    if (platform or sys.platform) != 'win32':
        return None
    folder = ntpath.dirname(server_path or '')
    return folder if ntpath.isabs(folder) else None


def build_server_command(opts, port, file_args=None):
    """
    The whisper-server argv: model, loopback address, threads, GPU switch, flash attention,
    VAD model, the live preview's adapter, extras.

    flash_attn 'on' passes -fa, 'off' passes -nfa (server.cpp v1.9.6: --flash-attn /
    --no-flash-attn), 'auto' passes neither, leaving the server's default (on). The
    backend resolves 'auto' per vendor before it gets here (resolve_flash_attn).

    `file_args` is (model_arg, vad_arg) as process_paths gives them; by default the opts' own
    paths are used (what update_options compares to decide on a restart).
    """
    model_arg, vad_arg = file_args or (opts['model_path'], opts['vad_model_path'])
    cmd = [opts['server_path'], '-m', model_arg,
           '--host', '127.0.0.1', '--port', str(port),
           '-t', str(opts['threads']), '-pp']
    if not opts['use_gpu']:
        cmd.append('-ng')
    flash_attn = opts.get('flash_attn', 'auto')
    if flash_attn == 'on':
        cmd.append('-fa')
    elif flash_attn == 'off':
        cmd.append('-nfa')
    if opts['vad_model_path']:
        cmd += ['-vm', vad_arg]
    if opts.get('stream_adapter'):
        cmd += ['--stream-adapter', opts['stream_adapter']]
        if opts.get('stream_language'):
            cmd += ['--stream-language', opts['stream_language']]
    return cmd + list(opts['extra_args'])


def max_context_for(prompt, prompt_tokens, condition_on_previous_text=False):
    """
    The max_context (-mc) of one request: the whole prompt, plus previous-window text when
    condition_on_previous_text is on.

    whisper.cpp v1.9.6 (src/whisper.cpp, whisper_full_with_state) budgets a window's prompt as
    min(-mc, n_text_ctx / 2) = min(-mc, 224) tokens. With carry_initial_prompt the prompt's
    last min(N, budget - 1) tokens are fixed once per request and put into EVERY window first;
    previous-window text only fills what is left after them (the most recent tokens of the
    window before). Previous-window text therefore never pushes the hotwords out, whatever -mc
    is. Two windows get no prompt at all: the last one when 5 s or less are left, and a retry at
    temperature 0.5 or more (#326). This says nothing about text the app joins to `prompt` itself: only the last 223 tokens
    of `prompt` are kept (transcription.context_to_send keeps it within them, #283).

    Args:
        prompt (str): The prompt that will be sent ('' for none).
        prompt_tokens (int | None): whisper.cpp's token count for it.
        condition_on_previous_text (bool): give each 30 s window the text of the one before.

    Returns:
        int: on: 224, the whole budget: the prompt (at most 223 tokens) and 223 - N tokens of
             previous text (none once the prompt fills the budget). Off: 0 without a prompt
             (no prompt, no previous text either), otherwise N + 1, which leaves no room for
             previous text; N is capped at 223 because whisper.cpp keeps only the last 223
             prompt tokens whatever -mc says. Never 1: v1.9.6 throws there with a carried
             prompt (n_take1 = -1), and -mc 0 drops the prompt as well.
    """
    if condition_on_previous_text:
        return WHISPER_PROMPT_CONTEXT
    if not prompt:
        return 0
    if prompt_tokens is None or prompt_tokens < 1:
        raise WhisperCppError('the prompt token count is unknown; refusing to guess -mc.')
    return min(prompt_tokens, WHISPER_MAX_PROMPT_TOKENS) + 1


RESPONSE_TEXT = 'text'
RESPONSE_VERBOSE_JSON = 'verbose_json'


def build_request_fields(opts, prompt_tokens, response_format=RESPONSE_TEXT):
    """
    The multipart fields of one /inference request, as (name, value) string pairs.

    Args:
        opts (dict): parse_options() output.
        prompt_tokens (int | None): whisper.cpp's token count for opts['hotwords'].
        response_format (str): 'text' (dictation) or 'verbose_json' (segments with times).
            verbose_json also sends no_language_probabilities=true: without it server.cpp
            v1.9.6 runs a language auto-detect pass for every request (the field is read per
            request, server.cpp line 627).

    Returns:
        list[tuple[str, str]]: every decoding option the server would otherwise default. A
            fresh list on every call, so a request never shares fields with the next one.
    """
    prompt = opts['hotwords']
    fields = [
        ('response_format', response_format),
        ('language', opts['language']),
        ('temperature', f"{opts['temperature']:.2f}"),
        ('temperature_inc', f'{TEMPERATURE_INC:.2f}'),
        ('beam_size', str(BEAM_SIZE)),
        ('best_of', str(BEST_OF)),
        ('no_timestamps', 'false'),          # timestamp-mode decoding, as evaluated
        ('suppress_nst', 'true' if opts['suppress_nst'] else 'false'),
        ('max_context', str(max_context_for(prompt, prompt_tokens,
                                            opts.get('condition_on_previous_text', False)))),
    ]
    if prompt:
        fields += [('prompt', prompt), ('carry_initial_prompt', 'true')]
    else:
        fields += [('carry_initial_prompt', 'false')]
    start = opts.get('initial_prompt')
    if start:       # with the space that every other engine puts there too (prompt_budget.count_tokens)
        fields.append(('start_prompt', ' ' + start))
    fields.append(('vad', 'true' if opts['vad'] else 'false'))
    if opts['vad']:
        fields += list(VAD_FIELDS)
    if response_format == RESPONSE_VERBOSE_JSON:
        fields.append(('no_language_probabilities', 'true'))
    return fields


# --- wire format ------------------------------------------------------------------------

def wav_bytes(audio, sample_rate):
    """16-bit mono PCM WAV of an int16 (or float in [-1, 1]) numpy array, in memory."""
    audio = np.asarray(audio)
    if audio.dtype != np.int16:
        audio = np.clip(np.asarray(audio, dtype=np.float32) * 32768.0, -32768, 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(sample_rate))
        w.writeframes(audio.tobytes())
    return buf.getvalue()


def encode_multipart(fields, wav):
    """
    multipart/form-data body with the given text fields plus the WAV as field 'file'.

    Returns:
        tuple[bytes, str]: the body and its Content-Type header value.
    """
    boundary = f'wwcpp-{uuid.uuid4().hex}'
    out = io.BytesIO()
    for name, value in fields:
        out.write(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
        out.write(str(value).encode('utf-8'))
        out.write(b'\r\n')
    out.write(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="audio.wav"\r\n'
              'Content-Type: audio/wav\r\n\r\n'.encode())
    out.write(wav)
    out.write(f'\r\n--{boundary}--\r\n'.encode())
    return out.getvalue(), f'multipart/form-data; boundary={boundary}'


def text_from_response(body):
    """
    Join the segment lines of a response_format=text reply.

    The server writes one segment per line; segment texts are concatenated unchanged, as
    faster-whisper's segments are in transcribe_local and as the iOS app does.
    """
    return body.replace('\r\n', '\n').replace('\n', '')


def segments_from_verbose_json(body):
    """
    The timed segments of a response_format=verbose_json reply.

    Args:
        body (str): the reply body (server.cpp v1.9.6 lines 1074-1110: segments[].text, and
            segments[].start / .end in seconds, written as centiseconds * 0.01).

    Returns:
        list[tuple[float, float, str]]: (start, end, text) per segment; the text unchanged
            (it carries its own leading space, as in text_from_response).

    Raises:
        WhisperCppError: the body is not a verbose_json object, or a segment has no times
            (the server leaves them out when the request says no_timestamps).
    """
    try:
        data = json.loads(body)
    except ValueError as e:
        raise WhisperCppError(f'whisper-server did not answer verbose_json: {e}') from e
    rows = data.get('segments') if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise WhisperCppError('whisper-server did not answer verbose_json: no segments list')
    segments = []
    for row in rows:
        try:
            segments.append((float(row['start']), float(row['end']), str(row['text'])))
        except (KeyError, TypeError, ValueError) as e:
            raise WhisperCppError('whisper-server reply has a segment without a timestamp '
                                  f'({type(e).__name__}); timestamps must be on') from e
    return segments


def free_port():
    """An unused loopback TCP port (the server is told to bind it; a lost race is retried)."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


# --- the server process -----------------------------------------------------------------

class _LogRing:
    """Bounded, thread-safe ring of the server's stderr lines with a monotonically increasing id."""

    def __init__(self, size=LOG_RING_LINES):
        self._lines = collections.deque(maxlen=size)
        self._next = 0
        self._cond = threading.Condition()

    def append(self, line):
        with self._cond:
            self._lines.append((self._next, line))
            self._next += 1
            self._cond.notify_all()

    def mark(self):
        """Id the next line will get; lines >= mark arrived after this call."""
        with self._cond:
            return self._next

    def since(self, mark):
        with self._cond:
            return [line for i, line in self._lines if i >= mark]

    def wait_for(self, mark, pattern, timeout):
        """First match of `pattern` in lines >= mark, waiting up to `timeout` seconds."""
        deadline = time.monotonic() + timeout
        with self._cond:
            while True:
                for i, line in self._lines:
                    if i >= mark:
                        m = pattern.search(line)
                        if m:
                            return m
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                self._cond.wait(left)

    def tail(self, n=5):
        with self._cond:
            return [line for _, line in list(self._lines)[-n:]]


def _features_of(reply):
    """The names under `features` in the answer of GET /health: form fields of /inference that this build
    knows and whisper.cpp v1.9.6 does not. A server ignores such a field without a word, so nothing else
    tells. Empty for a stock server and for an answer that cannot be read; the server is ready anyway."""
    try:
        body = json.loads(reply.read(65536))
    except (OSError, http.client.HTTPException, ValueError):
        return frozenset()
    names = body.get('features') if isinstance(body, dict) else None
    return frozenset(name for name in names if isinstance(name, str)) if isinstance(names, list) else frozenset()


class WhisperCppServer:
    """
    One whisper-server child process: start, health-wait, POST, stop.

    `popen` and `urlopen` are injectable so the lifecycle can be tested with a fake server. The usual
    `urlopen` sends nothing to a program that is not this child (own_server, #425).
    """

    def __init__(self, opts, popen=subprocess.Popen, urlopen=None,
                 start_timeout=START_TIMEOUT_S, request_timeout=REQUEST_TIMEOUT_S,
                 log=print, bind=win_job.bind_to_app, server_log=None, spawn=pdeathsig.spawn,
                 stream_start_timeout=STREAM_START_TIMEOUT_S, contain=win_job.server_job,
                 resume=win_job.resume):
        self.opts = opts
        self._popen = popen
        self._spawn = spawn
        self._urlopen = urlopen or own_server.urlopen_for(self._owner)
        self._own = None            # the OwnServer of `proc`
        self._bind = bind
        self.in_job = False
        self._contain = contain
        self._resume = resume
        self._job = None            # the ServerJob of `proc`, on Windows
        # `proc` and `_job` change together: close() calls stop() while another thread starts the server
        self._job_lock = threading.Lock()
        self.start_timeout = start_timeout
        self.stream_start_timeout = stream_start_timeout
        self.request_timeout = request_timeout
        self._log = log
        self._server_log = server_log
        self.proc = None
        self.port = None
        self.logs = _LogRing()
        self.device_log = DeviceLog()
        self.stream_log = whispercpp_preview.StartupLog()
        self._reader = None         # the thread that reads the running server's output
        self.load_s = None
        self.features = frozenset()     # what GET /health says this build adds (patch 0030)
        # Called with every log line (on the log reader thread): the first load's progress (#51).
        self.line_hook = None
        # Called with the server's decoding progress (0..1) while a request runs, on the log
        # reader thread; set by the backend for one request at a time (0.3.0).
        self.progress_hook = None

    # lifecycle

    def alive(self):
        proc = self.proc        # (read once: stop() takes it away on another thread)
        return proc is not None and proc.poll() is None

    def _owner(self):
        own = self._own
        if own is None:
            raise ConnectionError('whisper-server is not running')
        return own

    def _start_event(self, message):
        self._log(f'whisper.cpp: {message}')
        if self._server_log is not None:
            self._server_log.event(message)

    def start(self, abort_if=None):
        """
        Spawn the server and block until /health answers 200; raises WhisperCppError.

        Args:
            abort_if (callable | None): called with this server while it loads; a true
                result stops the server at once and raises EarlyRestart. Used to restart
                with other flags as soon as the device lines show, before the model load.
        """
        last_error = None
        # #79: on Windows a non-ASCII model path goes to the server as UTF-8 when its manifest
        # makes it read UTF-8 (and this Windows honours that), else as its 8.3 short path; the
        # working directory is the server's own folder, never the model's (server_cwd)
        model, vad = self.opts['model_path'], self.opts['vad_model_path']
        opts, adapter = self.opts, self.opts.get('stream_adapter')
        utf8 = False
        if sys.platform == 'win32' and not all(p.isascii() for p in (model, vad, adapter) if p):
            utf8 = server_reads_utf8(self.opts['server_path'])
        model_arg, vad_arg = process_paths(model, vad, utf8=utf8)
        if adapter:
            try:
                opts = dict(opts, stream_adapter=process_paths(adapter, utf8=utf8)[0])
            except WhisperCppError as e:    # a path this server cannot open costs only the preview
                self._log(f'whisper.cpp: the preview file: {e}')
                raise StreamStartFailed(whispercpp_preview.State(
                    False, whispercpp_preview.ADAPTER_REFUSED, step='adapter')) from e
        cwd = server_cwd(self.opts['server_path'])
        if sys.platform == 'win32' and not all(p.isascii() for p in (model, vad) if p):
            how = ('as UTF-8 (the server manifest sets its code page)' if utf8 else
                   f'as the 8.3 short name {ntpath.basename(model_arg)}')
            note = f'the model path has non-ASCII characters; whisper-server is given it {how} (#79)'
            self._start_event(note)
        for tries_left in reversed(range(BIND_ATTEMPTS)):
            self.port = free_port()
            cmd = build_server_command(opts, self.port, (model_arg, vad_arg))
            mark = self.logs.mark()
            self.device_log = DeviceLog()
            self.stream_log = whispercpp_preview.StartupLog()
            t0 = time.monotonic()
            try:
                # Linux: pdeathsig.spawn also has the kernel kill the server when the app
                # dies, even by SIGKILL (pdeathsig.py); elsewhere it is a plain popen call.
                self.proc = self._spawn(
                    self._popen, cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    # no console window flashing up on Windows; 0 elsewhere
                    # (and suspended there, until it is in its jobs)
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0) | win_job.start_flags(),
                    **({'cwd': cwd} if cwd else {}))   # Windows: the server's own folder
            except OSError as e:
                raise NotStarted(f"cannot start whisper-server '{self.opts['server_path']}': {e}") from e
            self._own = own_server.OwnServer(self.proc)
            # Windows: kill the server with the app even on a crash or a forced kill
            # (win_job.py). A failure leaves only the crash case uncovered, so it is
            # reported and the server is used anyway.
            try:
                self.in_job = bool(self._bind(self.proc))
            except OSError as e:
                self.in_job = False
                self._log(f'whisper.cpp: could not tie whisper-server to the app ({e}); '
                          'it may outlive a crash of the app.')
            self._run_contained()
            self._reader = threading.Thread(
                target=self._drain, args=(self.proc, self.device_log, self.stream_log), daemon=True)
            self._reader.start()
            try:
                self._wait_ready(t0, abort_if)
                self.load_s = time.monotonic() - t0
                return
            except WhisperCppError as e:
                last_error = e
                handed_over = self._handed_over(mark)
                if isinstance(e, PortTaken):
                    self._own.end_children()    # what a script of the user's started, `docker run` for example
                self.stop()
                # another process took the port between free_port() and the bind: retry
                lost = any(_BIND_FAILED in line for line in self.logs.since(mark))
                if not lost and not isinstance(e, PortTaken):
                    if getattr(e, 'timed_out', True) or not own_server.answers(self.port):
                        said = self.logs.since(mark)
                        if any(map(_USAGE.match, said)) and not any(_MODEL_BEGUN in line for line in said):
                            e.model_not_to_blame = True     # a flag that it does not know
                        raise
                    # a script that ended, and what it had started goes on
                    last_error = PortTaken(f'another program answers on port {self.port}')
                if handed_over and not lost:    # no second try: each would leave one more server, with its model
                    self._start_event(f'{last_error}; the program that was started has ended with code 0')
                    break
                if abort_if is not None and abort_if(self):     # the program ends: no server after this one
                    raise EarlyRestart() from e
                self._start_event(f'another program answers on port {self.port}; '
                                  f'{"whisper-server gets another port" if tries_left else "that was the last try"}')
        if not isinstance(last_error, PortTaken):
            raise PortsLost() from last_error
        # A server that said itself that it has no port was started by us, also by a script. And what hands the
        # start over is no server, whatever kind of file it is.
        elsewhere = not lost and (handed_over or is_script(self.opts['server_path']))
        raise (ServerNotOurs if elsewhere else PortsHeld)() from last_error

    def _run_contained(self):
        """
        Windows: give the server that was just started a job of its own (#573, win_job.py), then let it
        run. Without the job, stop() can only ask the system for the children that it still knows.
        """
        with self._job_lock:
            proc = self.proc
        if proc is None:        # stopped meanwhile, on another thread
            return
        job = None
        try:
            job = self._contain(proc)
        except OSError as e:
            self._log(f'whisper.cpp: could not give whisper-server a job of its own ({e}); '
                      'what a script started may stay when it is stopped.')
        with self._job_lock:
            stopped = self.proc is not proc
            if not stopped:
                self._job = job
        if stopped:             # that stop() could not know the job, and it must not run without one
            if job is not None:
                job.end(STOP_WAIT_S)
            return
        try:
            self._resume(proc)
        except OSError as e:
            if proc.poll() is None:
                self.stop()
                raise NotStarted(f"cannot start whisper-server '{self.opts['server_path']}': {e}") from e

    def _handed_over(self, mark):
        """Whether what we started has ended with code 0, or does so within HAND_OVER_WAIT_S, and was a
        script: whisper.cpp's own server ends with 0 too, after its usage, for a flag that it does not know."""
        proc = self.proc
        if proc is None:
            return False
        try:
            if proc.wait(timeout=HAND_OVER_WAIT_S) != 0:
                return False
        except subprocess.TimeoutExpired:
            return False
        self._join_log_reader()
        return not any(_USAGE.match(line) for line in self.logs.since(mark))

    def _drain(self, proc, device_log, stream_log):
        stream = proc.stdout
        if stream is None:
            return
        try:
            for raw in iter(stream.readline, b''):
                line = raw.decode('utf-8', errors='replace').rstrip('\r\n')
                if not line.strip() or _SEGMENT_LINE.match(line):
                    continue   # blank, or a transcribed segment: kept nowhere
                progress = _PROGRESS_LINE.search(line)
                if progress:
                    hook = self.progress_hook
                    if hook is not None:
                        try:
                            hook(int(progress.group(1)) / 100.0)
                        except Exception:  # noqa: BLE001 -- a progress display never stops the log
                            pass
                    continue   # a counter, not log material: three or four of them per request
                device_log.feed(line)
                stream_log.feed(line)
                if _GPU_CHOSEN.search(line):
                    device_log.settled.set()
                hook = self.line_hook
                if hook is not None:
                    try:
                        hook(line)
                    except Exception:  # noqa: BLE001 -- a progress display never stops the log
                        pass
                if self._server_log is not None:
                    self._server_log.server(line)
                self.logs.append(line)
        except (ValueError, OSError):
            pass
        finally:
            device_log.settled.set()   # first: a start that waits for these lines does not wait for close() too
            # Here and not in stop(): while this thread waits for a line it has the lock of the pipe, and a server
            # that nothing ends never writes one. Who closed it then waited for ever, also the end of the program.
            with contextlib.suppress(OSError):
                stream.close()

    def _wait_ready(self, t0, abort_if=None):
        url = f'http://127.0.0.1:{self.port}/health'
        limit = t0 + self.start_timeout
        model_loaded = unknown = False
        while True:
            if abort_if is not None and abort_if(self):
                self.stop()
                raise EarlyRestart()
            if self.proc.poll() is not None:
                self._join_log_reader()
                raise ServerDied(
                    f'whisper-server exited with code {self.proc.returncode} while loading the model; '
                    f'last log lines: {self.logs.tail()}')
            try:
                with self._urlopen(url, timeout=2.0) as resp:
                    if resp.status == 200:
                        self.features = _features_of(resp)
                        self._wait_device_lines()
                        return
            except (urllib.error.URLError, ConnectionError, OSError) as e:
                # else: not listening yet, or 503 "loading model"
                if own_server.is_foreign(e):
                    raise PortTaken(f'another program answers on port {self.port}') from e
                if own_server.is_unknown(e) and not unknown:
                    unknown = True      # said once
                    self._start_event(f'whisper-server listens on port {self.port} and does not answer yet')
            now = time.monotonic()
            if not model_loaded and 'model' in self.stream_log.done:
                model_loaded = True     # the port opens only once the preview's stream is warmed up
                limit = now + self.stream_start_timeout
            if now > limit:
                self.stop()
                raise ServerDied(f'whisper-server did not become ready within {now - t0:.0f} s; '
                                 f'last log lines: {self.logs.tail()}', timed_out=True)
            time.sleep(0.1)

    def _wait_device_lines(self):
        """
        #428: wait until the reading thread has read which GPU the server chose, so that `device_log` is
        complete when start() returns. whisper.cpp writes that line while it makes the context, flushed to
        stderr, and answers /health only afterwards: it is in the pipe already, and the wait is for our own
        thread. ("listening at" is no mark: stdout is not flushed, and stays in the server while it runs.)

        A server that never writes the line starts too, DEVICE_LINES_WAIT_S later: the log says so, and
        what was read until then counts. A device that is not known is 'other', so flash attention stays
        as the server has it.
        """
        if self._reader is None or self.device_log.settled.wait(DEVICE_LINES_WAIT_S):
            return
        note = f'whisper-server named no device within {DEVICE_LINES_WAIT_S:g} s after it was ready'
        self._log(f'whisper.cpp: {note}')
        if self._server_log is not None:
            self._server_log.event(note)

    def _join_log_reader(self):
        # The process has ended, so the reader comes to the end of the pipe: its last words say why
        if self._reader is not None:
            self._reader.join(timeout=2.0)

    def stop(self):
        """End the server, and what a script of the user's started (#573)."""
        with self._job_lock:
            proc, self.proc = self.proc, None
            job, self._job = self._job, None
        if proc is None:
            return
        if self._own is not None:
            self._own.give_up()     # a connection that is just looked at: also for a server that nothing ends
        # one end time for all the waits: a polite one, and one more after the kill (#340: in a driver call)
        children, now = [], time.monotonic()
        until, last = now + STOP_WAIT_S, now + 2 * STOP_WAIT_S
        if proc.poll() is None:
            if job is None and self._own is not None:
                children = self._own.end_children()     # asked while the started process leads to them
            proc.terminate()
            try:
                proc.wait(timeout=STOP_WAIT_S)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=STOP_WAIT_S)
                except subprocess.TimeoutExpired:
                    # inside a call of a driver (#340): it goes when that returns; we go on without it
                    self._log(f'whisper.cpp: whisper-server (process {proc.pid}) could not be ended.')
        if job is not None:
            if not job.end(max(0.0, last - time.monotonic())):
                self._log('whisper.cpp: a process of whisper-server could not be ended.')
        elif children:
            now = time.monotonic()
            for process in own_server.end_for_good(children, max(0.0, until - now), max(0.0, last - max(until, now))):
                self._log(f'whisper.cpp: a process of whisper-server ({process.pid}) could not be ended.')

    # requests

    def connection(self, timeout):
        """An http.client connection for the preview's requests. It sends nothing to another program."""
        return own_server.Connection('127.0.0.1', self.port, own=self._owner, timeout=timeout)

    def infer(self, fields, wav):
        """POST one /inference request; returns the body text. Raises on transport or HTTP error."""
        body, ctype = encode_multipart(fields, wav)
        req = urllib.request.Request(f'http://127.0.0.1:{self.port}/inference', data=body,
                                     headers={'Content-Type': ctype}, method='POST')
        with self._urlopen(req, timeout=self.request_timeout) as resp:
            return resp.read().decode('utf-8', errors='replace')

    def stream_info(self):
        """The answer of GET /stream/info: a dict whose 'status' is 'ready', 'failed' (with 'code' and
        'step' when the server said so), 'off', 'none' from a server without that route, or
        whispercpp_preview.NO_ANSWER when none came within STREAM_INFO_TIMEOUT_S. Never raises."""
        url = f'http://127.0.0.1:{self.port}/stream/info'
        try:
            try:
                with self._urlopen(url, timeout=STREAM_INFO_TIMEOUT_S) as resp:
                    info = json.loads(resp.read())
            except urllib.error.HTTPError as e:     # 503: no stream, and why; 404: a stock server
                with e:
                    info = json.loads(e.read()) if e.code == 503 else None
        except (OSError, http.client.HTTPException, ValueError) as e:
            # only a wait that ran out: a connection that broke may be a server that is dying, which
            # its process does not show yet
            late = isinstance(e, TimeoutError) or isinstance(getattr(e, 'reason', None), TimeoutError)
            info = {'status': whispercpp_preview.NO_ANSWER if late else 'failed',
                    'error': f'{type(e).__name__}: {e}'}
        return info if isinstance(info, dict) else {'status': 'none'}


class PromptTokenProbe:
    """
    whisper.cpp's token count for a prompt, read from the server's own warning.

    A request with carry_initial_prompt=true and max_context=2 makes whisper_full log
    `initial prompt is too long (N tokens), will use only the last 1 tokens` for any N > 1.
    Without that line within PROBE_LOG_WAIT_S the prompt is a single token. The probe
    decodes one second of silence greedily without fallback or VAD, and its (discarded)
    output never matters. It is NOT cheap: whisper.cpp encodes a full 30 s window for any
    audio, ~46 s on a CPU (#49), so it is only the fallback for a model file whose vocabulary
    whispercpp_tokens cannot read.
    """

    def __init__(self, server):
        self.server = server
        self._cache = {}

    def cached(self, prompt):
        """Whether count(prompt) would answer without a request."""
        return not prompt or prompt in self._cache

    def count(self, prompt, language):
        if not prompt:
            return 0
        if prompt in self._cache:
            return self._cache[prompt]
        fields = [('response_format', 'text'), ('language', language),
                  ('prompt', prompt), ('carry_initial_prompt', 'true'), ('max_context', '2'),
                  ('beam_size', '1'), ('best_of', '1'), ('temperature', '0.00'),
                  ('temperature_inc', '0.00'), ('vad', 'false')]
        mark = self.server.logs.mark()
        self.server.infer(fields, wav_bytes(np.zeros(16000, dtype=np.int16), 16000))
        m = self.server.logs.wait_for(mark, _PROMPT_TOO_LONG, PROBE_LOG_WAIT_S)
        n = int(m.group(1)) if m else 1
        self._cache[prompt] = n
        return n


_STARTING = []          # the engines whose constructor runs: nobody else has a hand on them yet


def close_starting():
    """At the end of the program, any thread: end the engines that are just being started, and wait for their
    servers. The constructor raises EngineClosed then."""
    for engine in list(_STARTING):
        engine.close()


def after_sigterm():
    """SIGTERM ends the program: from now on no server gets longer than STOP_WAIT_AFTER_SIGTERM_S to end."""
    global STOP_WAIT_S
    STOP_WAIT_S = min(STOP_WAIT_S, STOP_WAIT_AFTER_SIGTERM_S)


class WhisperCppBackend:
    """
    What create_local_model() returns for backend 'whispercpp': owns the server, restarts it
    once per transcription if it died, and stops it at exit.

    Attributes worth reading from outside:
        device_name (str | None): the device the running server computes on ('CPU' on the
            CPU; None when its log did not say).
        vendor (str): 'intel' | 'amd' | 'nvidia' | 'other' | 'cpu' for that device.
        flash_attn (str): the flash_attn the running server was started with
            ('on' | 'off' | 'auto' = server default).
        running_model (str): the model file the running server was started with: the q8_0 one after
            an f16 preview did not fit, where opts['model_path'] is what was asked for.
        details (model_details.ModelDetails | None): what that model can do, in the form in which a
            server says it (#383).
        features (frozenset[str]): what the running server adds to whisper.cpp v1.9.6, such as
            'start_prompt'; empty for a stock one.
        failed_model (tuple[str, WhisperCppError] | None): the preview's model file that did not load
            even without the preview, and the error, while the server runs the selected file.
        preview (whispercpp_preview.State | None): whether the live preview is possible on the
            running server; None when no adapter was asked for.
        serves_preview (bool | None): whether a server started without an adapter is a build that
            could make the preview with one, so that nobody is told to download a file which a
            stock whisper-server cannot use (#235); None when it was not asked or did not say.
        cpu_fallback (bool): the GPU failed once this session; the server now runs on the
            CPU until the app restarts.
    """

    def __init__(self, opts, server_factory=WhisperCppServer, log=print, log_dir=None,
                 notify=None):
        """
        Args:
            opts (dict): parse_options() output.
            server_factory: WhisperCppServer or a stand-in; called as factory(opts, server_log=...).
            log (callable): console log (the app's stdout / whispernib.log).
            log_dir (str | None | False): where whisper-server.log goes; None means
                app_paths.log_dir(), False means no log file.
            notify (callable | None): notify(title, message) for tray notifications; may be
                called from the transcription thread. Until one is set (set_notifier),
                notifications are kept in pending_notices.
        """
        self.opts = opts
        self._factory = server_factory
        self._log = log
        self._lock = threading.Lock()
        self._notice_lock = threading.Lock()
        self.log_dir = app_paths.log_dir() if log_dir is None else (log_dir or None)
        self.server_log = ServerLog(self.log_dir)
        if self.server_log.error is not None:
            self._log(f'whisper.cpp: cannot write {self.log_dir}: {self.server_log.error}')
        self.notify = notify
        self.pending_notices = []
        self.server = None
        self._closed = False        # close() was called, on whichever thread: no server starts any more
        self.probe = None
        self.prompt_tokens = None
        self.prompt_source = None   # 'none' | 'local' | 'server probe', see _count_prompt
        self.restarts = 0
        self.requests = 0
        self.cpu_fallback = False
        self.gpu_vendor = None      # vendor of the GPU seen this session, kept across restarts
        self.device_name = None
        self.vendor = None
        self.flash_attn = None
        self.running_model = None
        self.details = None
        self.features = frozenset()
        self.failed_model = None
        self.preview = None
        self.serves_preview = None
        self._settled = None       # (_stream_key(), model, adapter, State) of the last good start
        self._lost_with_preview = None  # the State after a server died in use with the adapter
        self._request_at_fault = False  # the CPU failed the last take too; until one succeeds
        # #307: how long the last dictations of one window took, in seconds. Not the first one after a
        # start of the server, which waits for the shaders.
        self.takes = collections.deque(maxlen=device_check.TAKES)
        self._first_take = True
        # An Event the preview's worker sets once the server answered its cancel; the next request
        # waits for it, at most STREAM_CANCEL_WAIT_S (whisper_stream_wcpp).
        self.stream_ending = None
        _STARTING.append(self)
        try:
            self._start()
        except BaseException as e:
            self.server_log.event(f'whisper-server could not be started: {e}')
            self.close()
            raise
        finally:
            _STARTING.remove(self)
        atexit.register(self.close)

    # events and notifications

    def _event(self, message):
        """A backend event: console and whisper-server.log. Never pass dictation text."""
        self._log(f'whisper.cpp: {message}')
        self.server_log.event(message)

    def _notice(self, title, message):
        with self._notice_lock:
            notify = self.notify
            if notify is None:
                self.pending_notices.append((title, message))
        self.server_log.event(f'notification: {title}')
        if notify is not None:
            notify(title, message)

    def set_notifier(self, notify):
        """Deliver notifications through notify(title, message) from now on, pending ones first."""
        with self._notice_lock:
            pending, self.pending_notices = self.pending_notices, []
            self.notify = notify
        for title, message in pending:
            notify(title, message)

    # the server

    def _use_gpu(self):
        return bool(self.opts['use_gpu']) and not self.cpu_fallback

    def _on_gpu(self):
        """Whether the server that was started last computes on a GPU."""
        return self._use_gpu() and self.vendor != 'cpu'

    @property
    def integrated(self):
        """Whether it computes on an integrated GPU, and the computer has no other one (#307). With a card in it too,
        the answer to a slow dictation is the card and not the processor."""
        log = self.server.device_log if self._on_gpu() and self.server is not None else None
        return log is not None and log.integrated() and 0 not in log.uma.values()

    def _note_take(self, seconds, took):
        """#307: a dictation of `seconds` has its text after `took` seconds."""
        first, self._first_take = self._first_take, False
        if not first and seconds <= device_check.WINDOW_S:
            self.takes.append(took)

    def _launch(self, model, adapter, use_gpu, flash_attn, abort_if=None):
        """Start one server. The one before it has ended by then: two loaded models at once would
        not fit on a small card."""
        self._first_take = True
        if self.server is not None:
            self.server.stop()
        self._end_if_closed()
        server = self._factory(dict(self.opts, model_path=model, stream_adapter=adapter,
                                    use_gpu=use_gpu, flash_attn=flash_attn),
                               server_log=self.server_log)
        self.server = server
        reporter = load_progress.current()
        if reporter is not None:
            server.line_hook = reporter.line
        try:
            # (a close() that comes before the process is there finds nothing to stop: so it is asked here)
            server.start(abort_if=lambda srv: self._closed or (abort_if is not None and abort_if(srv)))
        except Exception as error:
            self._end_if_closed(error)
            raise
        if self._closed:
            server.stop()
            raise EngineClosed()
        return server

    def _end_if_closed(self, cause=None):
        if self._closed:
            raise EngineClosed() from cause

    def _stream_key(self):
        return tuple(self.opts.get(k) for k in ('model_path', 'stream_adapter', 'stream_fallback'))

    def _start(self):
        """
        Start whisper-server, with the live preview's adapter when the options name one, then probe
        the prompt.

        A server whose stream failed (it said so, or it died while making it) is followed by at
        most two more starts: the q8_0 model with the adapter, when the failed one was f16, then no
        adapter. One that only reported the failure still transcribes and is kept when no other
        model is left to try. A q8_0 that stood in for a q6_k (#308) gives way to the selected file
        when it dies (#464). The outcome is kept for these options, so a later restart (after a
        crash in a request) does not go through the failures again. When the last start, without the
        adapter, fails too, the file the user selected is started if it is another one (#208): the
        preview's q8_0 file may be damaged beside a good f16. Not when these options have run before:
        their file has loaded then. Otherwise an error without an adapter is raised as it always was.

        A server with a GPU that stood still (#340) gets one more start, unless one of the starts here
        stood still before it. Another file would not help against that, so none is tried.
        """
        stood_still = False
        model, adapter, state = self.opts['model_path'], self.opts.get('stream_adapter'), None
        ran_before = self._settled is not None and self._settled[0] == self._stream_key()
        if ran_before:
            _key, model, adapter, state = self._settled
        else:
            self.failed_model = None
        if adapter and self._lost_with_preview is not None:
            adapter, state = None, self._lost_with_preview
        if adapter and not self._use_gpu():
            adapter = None
            state = whispercpp_preview.State(False, whispercpp_preview.NO_GPU)
        while True:
            alive = False
            try:
                server = self._start_server(model, adapter)
                if not adapter:
                    break
                info = server.stream_info()
                alive = server.alive()
                found = whispercpp_preview.state_of_info(info, server.stream_log if alive else None)
                if info.get('status') == whispercpp_preview.NO_ANSWER:
                    self._event(f"no answer about the live preview ({info.get('error')}); the server's "
                                f'log says {"ready" if found.ready else found.reason}')
            except StreamStartFailed as e:
                found = e.state
            except ServerDied as e:
                selected = self.opts.get('selected_model')
                again, stood_still = stood_still, stood_still or e.timed_out
                if not adapter and e.timed_out and self._use_gpu():
                    self.server_log.event(str(e))
                    if again:
                        raise ServerStoodStill() from e
                    self.restarts += 1
                    self._event('whisper-server stood still while it started; starting it once more')
                    continue
                if not adapter:
                    if ran_before or not selected or model == selected:
                        raise
                    self.failed_model = (model, e)
                    self.server_log.event(str(e))
                    self.restarts += 1
                    self._event(f'{os.path.basename(model)} does not load without the live preview '
                                f'either; starting the selected {os.path.basename(selected)}')
                    model = selected
                    continue
                self.server_log.event(str(e))
                found = whispercpp_preview.state_of_death(self.server.stream_log, e.timed_out)
            if state is not None and state.ready:
                state = state.earlier
            state = found._replace(precision=whispercpp_preview.precision_of(model), earlier=state)
            if state.ready:
                self._event(f'live preview ready ({state.precision})')
                break
            self._event(f'no live preview with {os.path.basename(model)}: {state.reason} '
                        f'(step {state.step}, code {state.code})')
            fallback = self.opts.get('stream_fallback')
            if (state.reason in whispercpp_preview.MEMORY_REASONS and fallback and model != fallback
                    and os.path.isfile(fallback)):      # not deleted meanwhile (#464)
                model = fallback
            else:
                adapter = None
                if alive:
                    break       # it goes on without the stream
                # A q8_0 that stood in for the preview (#308) is larger than what was asked (#464).
                if (state.reason in whispercpp_preview.NEVER_POSSIBLE
                        or self.opts.get('stream_earlier') is not None):
                    model = self.opts.get('selected_model') or model
            self.restarts += 1
            self._event(f'restarting whisper-server with {os.path.basename(model)}'
                        f'{"" if adapter else ", without the live preview"}')
        if state is not None and state.ready and state.earlier is None:
            earlier = self.opts.get('stream_earlier')   # q8_0 stands in, as planned (#308)
            if earlier is not None:
                state = state._replace(earlier=earlier)
        self._settled = (self._stream_key(), model, adapter, state)
        self.running_model, self.preview = model, state
        self.details = model_details.of_whisper_file(model)
        self.features = server.features
        from whispernib import model_use
        model_use.note_start((model, adapter))      # the day, for the files nobody uses (#309)
        if state is None and self.vendor != 'cpu':
            self.serves_preview = whispercpp_preview.serves_preview(server.stream_info())
        self._count_prompt_for(server)

    def _start_server(self, model, adapter):
        """
        One server for these files, ready to transcribe. Raises StreamStartFailed when it has an
        adapter but computes on the CPU, where a preview cannot keep up (its warm-up alone would
        hold dictation up for a minute).

        flash_attn 'auto' with the vendor still unknown starts with the server default and
        watches the device lines, which whisper.cpp prints before it loads the model: if the
        GPU it is about to use is Intel, that server is stopped there and a new one started
        with -nfa, so the model is loaded once. The alternative, a separate probe run
        (`whisper-server -m <missing file>` lists the devices and exits with code 3, about
        50 ms here), would cost an extra Vulkan start on every GPU; this way only Intel pays
        it. Should the device only become known after the load (a CUDA device listed
        before the Vulkan ones, say), the server is restarted once more with -nfa.
        """
        use_gpu = self._use_gpu()
        setting = self.opts['flash_attn']
        flash = resolve_flash_attn(setting, self.gpu_vendor if use_gpu else 'cpu')
        gpu_device = gpu_device_index(self.opts)

        def on_cpu(srv):
            return bool(adapter) and srv.device_log.used == 'none'

        def launch(flash_attn, watch_vendor=False):
            def abort_if(srv):
                return on_cpu(srv) or (
                    watch_vendor and srv.device_log.predicted_vendor(gpu_device) == 'intel')
            try:
                srv = self._launch(model, adapter, use_gpu, flash_attn, abort_if)
            except EarlyRestart:
                srv = self.server
                if not on_cpu(srv):
                    raise
            if on_cpu(srv):
                raise StreamStartFailed(whispercpp_preview.State(False, whispercpp_preview.NO_GPU))
            return srv

        load_progress.report(load_progress.STAGE_START)
        self._event(f"starting whisper-server: gpu {'on' if use_gpu else 'off'}, flash_attn {flash} "
                    f"(setting {setting}), model {os.path.basename(model or '')}"
                    f"{', with the live preview' if adapter else ''}")
        try:
            server = launch(flash, watch_vendor=use_gpu and setting == 'auto' and flash == 'auto')
        except EarlyRestart:
            self.gpu_vendor = 'intel'
            flash = 'off'
            self._event('Intel GPU listed before the model load; restarting whisper-server with '
                        'flash attention off (-nfa)')
            self.restarts += 1
            server = launch(flash)
        name, vendor = server.device_log.resolve(use_gpu)
        if use_gpu and setting == 'auto' and vendor == 'intel' and server.device_log.flash_attn == 1:
            self._event('Intel GPU in use with flash attention on; restarting whisper-server with -nfa')
            self.restarts += 1
            flash = 'off'
            server = launch(flash)
            name, vendor = server.device_log.resolve(use_gpu)
        if vendor != 'cpu':
            self.gpu_vendor = vendor
        models.note_server_device(server.device_log.without_discrete_card())
        self.device_name, self.vendor, self.flash_attn = name, vendor, flash
        self._event(f'device {name or "unknown"} (vendor {vendor}), flash attn '
                    f'{server.device_log.flash_attn if server.device_log.flash_attn is not None else "?"}, '
                    f'model ftype {server.device_log.ftype if server.device_log.ftype is not None else "?"}, '
                    f'loaded in {server.load_s:.2f} s')
        return server

    @property
    def prompt_bpe(self):
        """How the running server cuts a prompt: True with patch 0016 (whispercpp_tokens)."""
        return self.server.device_log.prompt_bpe

    def _count_prompt_for(self, server):
        """The prompt's token count, for the server that was just started."""
        self.probe = PromptTokenProbe(server)
        self.prompt_tokens, self.prompt_source = self._count_prompt(self.opts)
        if self.prompt_tokens > WHISPER_MAX_PROMPT_TOKENS:
            self._log(f'whisper.cpp: hotwords are {self.prompt_tokens} tokens > {WHISPER_MAX_PROMPT_TOKENS}; '
                      'whisper.cpp keeps only the LAST tokens.')
        max_context = max_context_for(self.opts['hotwords'], self.prompt_tokens,
                                      self.opts.get('condition_on_previous_text', False))
        self._event(f'server ready on port {server.port}; prompt {self.prompt_tokens} tokens ({self.prompt_source}), '
                    f'max_context {max_context}, '
                    f"vad {self.opts['vad']}")

    def _count_prompt(self, opts):
        """
        whisper.cpp's token count for opts['hotwords'], and where it came from.

        The count is computed from the model file's own vocabulary, which sends nothing to the
        server. If the file cannot be parsed, the running server is asked instead (one request
        of a full 30 s encoder window: the 'warmup' load stage, once per distinct prompt).

        Returns:
            tuple[int, str]: (tokens, 'none' | 'local' | 'server probe')
        """
        prompt = opts['hotwords']
        if not prompt:
            return 0, 'none'
        vocabulary = whispercpp_tokens.vocabulary_for(self.running_model or opts['model_path'])
        if vocabulary is not None:
            return whispercpp_tokens.count_tokens(vocabulary, prompt, self.prompt_bpe), 'local'
        if not self.probe.cached(prompt):
            self._event('the model file vocabulary is unreadable; asking the server for the prompt '
                        'token count (one slow request)')
            load_progress.report(load_progress.STAGE_WARMUP)
        return self.probe.count(prompt, opts['language']), 'server probe'

    def update_options(self, opts):
        """Adopt new per-request options (language, hotwords, ...); server flags need a restart."""
        with self._lock:
            restart = build_server_command(opts, 0) != build_server_command(self.opts, 0)
            self.opts = opts
            if restart:
                self.server.stop()
                self._start()
            else:
                self.prompt_tokens, self.prompt_source = self._count_prompt(opts)

    def transcribe(self, audio, sample_rate=16000):
        """
        Raw transcription of int16 mono audio (before post_process_transcription).

        If the server is gone, or the request fails at the transport level, the server is
        restarted once and the request retried; a second failure raises WhisperCppError.
        When the failed server was running on a GPU, the restart is on the CPU (-ng) and
        stays there for the rest of the session, with a tray notification: ggml-vulkan has
        no CPU fallback of its own, so a device-lost error aborts the whole server.
        A server that had the live preview's adapter is first restarted on the GPU without it
        (#208), once in a session; only the next loss goes to the CPU.
        An HTTP 500 from a server on a GPU counts as such a loss, because the GPU may be what
        failed (its memory is full). When the CPU cannot do the same take either, the request
        was at fault: the error is raised and the GPU gets its server back. At most three starts,
        then: GPU without the preview, CPU, GPU again. The next 500 is raised at once, until a
        take succeeds. Every other HTTP error, and any from a server on the CPU, is raised at
        once, without a restart.
        """
        return self._request(audio, sample_rate, RESPONSE_TEXT)

    def transcribe_segments(self, audio, sample_rate=16000):
        """
        Timed transcription of int16 mono audio: (start, end, text) per segment, in seconds
        from the start of `audio`, raw (before post-processing).

        The same request path as transcribe(): one restart and retry when the server is gone,
        the GPU-to-CPU fallback, the same logging. Only the reply format differs.

        Raises:
            WhisperCppError: as transcribe(), or when the reply is not verbose_json with times.
        """
        return self._request(audio, sample_rate, RESPONSE_VERBOSE_JSON)

    def _request(self, audio, sample_rate, response_format):
        """One transcription request with the restart logic; the reply parsed per format."""
        wav = wav_bytes(audio, sample_rate)
        seconds = len(audio) / float(sample_rate or 16000)
        ending, self.stream_ending = self.stream_ending, None
        if ending is not None:
            ending.wait(STREAM_CANCEL_WAIT_S)
        with self._lock:
            self.requests += 1
            n = self.requests
            last = False        # whether one more loss of the server fails the request
            before = None       # _gpu_state() at an HTTP 500 that nobody has explained yet
            while True:
                self._end_if_closed()
                try:
                    if not self.server.alive():
                        raise ConnectionError(f'whisper-server is not running (exit code '
                                              f'{getattr(self.server.proc, "returncode", None)})')
                    fields = build_request_fields(self.opts, self.prompt_tokens, response_format)
                    t0 = time.monotonic()
                    progress = transcribe_progress.current()
                    reporting = progress is not None and progress.active
                    if reporting:
                        self.server.progress_hook = progress.report     # 0.3.0: the bar's real value
                    self.server.request_timeout = take_limit_s(seconds, self._on_gpu())
                    try:
                        body = self.server.infer(fields, wav)
                    finally:
                        if reporting:
                            self.server.progress_hook = None
                    if before is not None and self.cpu_fallback:    # so it was the GPU
                        self._notice(NOTICE_TITLE, cpu_fallback_message(self.log_dir))
                    before, self._request_at_fault = None, False
                    if response_format == RESPONSE_VERBOSE_JSON:
                        result = segments_from_verbose_json(body)
                        size = (f'{len(result)} segments, '
                                f'{sum(len(text.strip()) for _, _, text in result)} chars')
                    else:
                        result = text_from_response(body)
                        size = f'{len(result.strip())} chars'
                        self._note_take(seconds, time.monotonic() - t0)
                    self.server_log.event(f'request {n}: {seconds:.1f} s audio -> {size} '
                                          f'in {time.monotonic() - t0:.2f} s on {self.vendor}')
                    return result
                except urllib.error.HTTPError as e:
                    self._end_if_closed(e)
                    # the server's own fixed words or an exception's, never text of the take
                    words = ' '.join(e.read()[:200].decode('utf-8', 'replace').split())
                    said = f'HTTP {e.code} ({words})'
                    self.server_log.event(f'request {n}: {said}')
                    if e.code == 500 and self._on_gpu() and not self._request_at_fault:
                        before = before or self._gpu_state()
                        if not self._restarted_without_preview(n, said):
                            last = True
                            try:
                                self._restart_once(n, said, tell=False)
                            except ServerLost:      # no CPU server to ask, or to go on with
                                self._give_gpu_back(n, before)
                                raise
                        continue
                    if before is not None:
                        self._give_gpu_back(n, before)
                    raise WhisperCppError(f'whisper-server answered {said}') from e
                except (OSError, http.client.HTTPException) as e:     # (the second: in the middle of its answer)
                    self._end_if_closed(e)
                    if last:
                        self._event(f'request {n}: failed again after the restart ({e})')
                        if before is not None:      # it stays on the CPU
                            self._notice(NOTICE_TITLE, cpu_fallback_message(self.log_dir))
                        self._notice(failed_title(), failed_message(self.log_dir))
                        where = ' on the CPU' if self.cpu_fallback else ''
                        raise ServerLost(f'whisper-server failed again after a restart{where}: {e}') from e
                    before = None       # a server that is gone speaks against the GPU, not the take
                    last = not self._restarted_without_preview(n, e)
                    if last:
                        self._restart_once(n, e)

    def _restarted_without_preview(self, n, error):
        """
        The first answer to a server lost while it had the live preview's adapter on a GPU: the
        preview may be what it died of (it takes memory of its own, and running out of it can kill
        the process), so the same model starts on the GPU again without it, and the preview stays
        off for the session. True when that server runs; then one more loss is still allowed.
        """
        if self.preview is None or not self.preview.ready or not self._use_gpu():
            return False
        self.server.stop()
        self.restarts += 1
        self._lost_with_preview = whispercpp_preview.State(
            False, whispercpp_preview.DIED_IN_USE, precision=self.preview.precision)
        self._event(f'request {n}: server lost on the GPU with the live preview ({error}); '
                    'restarting it without the preview for this session')
        try:
            self._start()
        except EngineClosed:
            raise
        except WhisperCppError as e:
            self.preview = self._lost_with_preview
            self._event(f'request {n}: restart without the live preview failed: {e}')
            return False
        return True

    def _gpu_state(self):
        """What _give_gpu_back() needs to undo the way to the CPU."""
        return self._settled, self._lost_with_preview, self.preview, self.device_name, self.vendor

    def _give_gpu_back(self, n, before):
        """The CPU could not do the take that the GPU answered with HTTP 500 either: start the
        server that was there before, the preview included. When that fails the next request finds no
        server and goes the usual way."""
        self._end_if_closed()
        self._request_at_fault = True
        self.cpu_fallback = False
        self._settled, self._lost_with_preview, self.preview, self.device_name, self.vendor = before
        self._event(f'request {n}: the CPU could not do it either, so the GPU is not to blame; '
                    'starting whisper-server on the GPU again')
        self.server.stop()
        self.restarts += 1
        try:
            self._start()
        except EngineClosed:
            raise
        except WhisperCppError as e:
            self._event(f'request {n}: the server on the GPU did not start again: {e}')

    def _restart_once(self, n, error, tell=True):
        """The last restart for a request: on the CPU, for the session, when a GPU was in use. With
        `tell` False the caller notifies the user, once it is sure that the GPU was at fault."""
        on_gpu = self._on_gpu()
        self.server.stop()
        self.restarts += 1
        if on_gpu:
            self.cpu_fallback = True
            self._event(f'request {n}: server lost on the GPU ({self.device_name or "unknown"}, '
                        f'vendor {self.vendor}): {error}; restarting it on the CPU for this session')
        else:
            self._event(f'request {n}: server unavailable ({error}); restarting it once')
        try:
            self._start()
        except EngineClosed:
            raise
        except WhisperCppError as e:
            self._event(f'request {n}: restart failed: {e}')
            self._notice(failed_title(), failed_message(self.log_dir))
            raise ServerLost(f'whisper-server died and could not be restarted: {e}') from e
        if on_gpu and tell:
            self._notice(NOTICE_TITLE, cpu_fallback_message(self.log_dir))

    def close(self):
        """For good, on any thread and without waiting for a request: one that runs ends with EngineClosed.
        Who wants an engine again makes a new one (main._build_engine)."""
        self._closed = True         # (first: the request sees its server go)
        if self.server is not None:
            self.server.stop()
            models.note_server_device(False)
        self.server_log.close()
