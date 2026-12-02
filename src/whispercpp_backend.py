"""
whisper.cpp backend: a resident whisper-server child process on 127.0.0.1.

Selected by `model_options.local.backend: whispercpp`. The point is GPU portability:
faster-whisper (CTranslate2) only accelerates on NVIDIA CUDA, while whisper.cpp builds
for Vulkan (AMD, Intel), Metal and CUDA from one source tree.

Decoding follows the settings measured on 249 labelled clips
(whisper-dictate-ios docs/STEP1-EVAL.md, "建議的 iOS 解碼設定") and mirrors the iOS app's
WhisperEngine.swift field for field:

    -l <language> -bs 5 -bo 5 --prompt <hotwords> --carry-initial-prompt -mc <N+1>
    --vad -vm <silero> -vt 0.5 -vspd 0 -vsd 2000 -vp 400 [-sns]

All of these are per-request multipart fields of whisper-server v1.9.6
(examples/server/server.cpp, get_req_parameters) except the VAD model path, which only
exists as the server's -vm start flag; that is why the server is started per model and
not shared.

The prompt is the hotwords string only, exactly as the iOS app sends it; initial_prompt is
not used by this backend. N is the number of tokens whisper.cpp itself makes of that string.
The server has no tokenize endpoint, so N is read from the server's own log line
`initial prompt is too long (N tokens)` provoked by one probe request with max_context=2
(see PromptTokenProbe). `-mc N+1` then leaves room for exactly the prompt and zero
previous-window tokens, i.e. condition_on_previous_text: false with the hotwords kept on
every 30 s window. max_context=0 would drop the prompt as well, and max_context=1 makes
v1.9.6 throw (n_take1 becomes -1 in whisper_full_with_state).

The server's stdout is discarded and its stderr is kept only in a bounded in-memory ring:
with print_realtime off (the server default) neither stream carries transcribed text, and
nothing from them is printed except on a start-up failure.
"""
import atexit
import collections
import io
import re
import shlex
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
import wave

import numpy as np

import app_paths
import win_job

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

START_TIMEOUT_S = 180.0        # model load; a cold CPU load of f16 is the slow case
REQUEST_TIMEOUT_S = 900.0      # a long dictation on the CPU can take minutes
PROBE_LOG_WAIT_S = 3.0
LOG_RING_LINES = 200
BIND_ATTEMPTS = 3

_PROMPT_TOO_LONG = re.compile(r'initial prompt is too long \((\d+) tokens\)')
_BIND_FAILED = "couldn't bind"


class WhisperCppError(RuntimeError):
    """Raised for any whisper.cpp backend failure; the message is meant for the user."""


# --- configuration ----------------------------------------------------------------------

def parse_options(model_options):
    """
    Validate and normalise the whisper.cpp settings from the model_options section.

    Args:
        model_options (dict): ConfigManager's 'model_options' section.

    Returns:
        dict: server_path, model_path, vad_model_path (or None), use_gpu, threads,
              suppress_nst, extra_args (list of str), vad (bool), language, temperature,
              hotwords (stripped str, '' when unset). The three paths have ~ and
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

    server_path = section.get('server_path')
    model_path = section.get('model_path')
    if not server_path:
        raise WhisperCppError('model_options.whispercpp.server_path is not set '
                              '(path to the whisper-server executable).')
    if not model_path:
        raise WhisperCppError('model_options.whispercpp.model_path is not set '
                              '(path to a ggml model such as ggml-breeze-turbo-r32-q8_0.bin).')

    threads = section.get('threads')
    threads = 4 if threads is None else threads
    if isinstance(threads, bool) or not isinstance(threads, int) or threads < 1:
        raise WhisperCppError(f'model_options.whispercpp.threads must be a positive integer, got {threads!r}.')

    extra = section.get('extra_args') or ''
    if not isinstance(extra, str):
        raise WhisperCppError('model_options.whispercpp.extra_args must be a string of flags.')
    try:
        extra_args = shlex.split(extra)
    except ValueError as e:
        raise WhisperCppError(f'model_options.whispercpp.extra_args cannot be split: {e}') from e

    vad_model_path = section.get('vad_model_path') or None
    temperature = common.get('temperature')
    return {
        'server_path': app_paths.resolve_install_path(server_path),
        'model_path': app_paths.resolve_install_path(model_path),
        'vad_model_path': app_paths.resolve_install_path(vad_model_path),
        'use_gpu': section.get('use_gpu', True) is not False,
        'threads': threads,
        'suppress_nst': section.get('suppress_nst', True) is not False,
        'extra_args': extra_args,
        'vad': bool(vad_model_path) and bool(local.get('vad_filter')),
        # whisper-server's own default language is 'en', so "unset" must be sent as 'auto'
        'language': common.get('language') or 'auto',
        'temperature': 0.0 if temperature is None else float(temperature),
        'hotwords': (common.get('hotwords') or '').strip(),
    }


def build_server_command(opts, port):
    """The whisper-server argv: model, loopback address, threads, GPU switch, VAD model, extras."""
    cmd = [opts['server_path'], '-m', opts['model_path'],
           '--host', '127.0.0.1', '--port', str(port),
           '-t', str(opts['threads'])]
    if not opts['use_gpu']:
        cmd.append('-ng')
    if opts['vad_model_path']:
        cmd += ['-vm', opts['vad_model_path']]
    return cmd + list(opts['extra_args'])


def max_context_for(prompt, prompt_tokens):
    """
    The max_context (-mc) that keeps the whole prompt and no previous-window text.

    Args:
        prompt (str): The prompt that will be sent ('' for none).
        prompt_tokens (int | None): whisper.cpp's token count for it.

    Returns:
        int: 0 without a prompt (no prompt, no previous text either), otherwise N + 1.
             whisper.cpp keeps only the last 223 prompt tokens whatever -mc says, so N is
             capped there; -mc 224 still leaves zero room for previous text.
    """
    if not prompt:
        return 0
    if prompt_tokens is None or prompt_tokens < 1:
        raise WhisperCppError('the prompt token count is unknown; refusing to guess -mc.')
    return min(prompt_tokens, WHISPER_MAX_PROMPT_TOKENS) + 1


def build_request_fields(opts, prompt_tokens):
    """
    The multipart fields of one /inference request, as (name, value) string pairs.

    Args:
        opts (dict): parse_options() output.
        prompt_tokens (int | None): whisper.cpp's token count for opts['hotwords'].

    Returns:
        list[tuple[str, str]]: every decoding option the server would otherwise default.
    """
    prompt = opts['hotwords']
    fields = [
        ('response_format', 'text'),
        ('language', opts['language']),
        ('temperature', f"{opts['temperature']:.2f}"),
        ('temperature_inc', f'{TEMPERATURE_INC:.2f}'),
        ('beam_size', str(BEAM_SIZE)),
        ('best_of', str(BEST_OF)),
        ('no_timestamps', 'false'),          # timestamp-mode decoding, as evaluated
        ('suppress_nst', 'true' if opts['suppress_nst'] else 'false'),
        ('max_context', str(max_context_for(prompt, prompt_tokens))),
    ]
    if prompt:
        fields += [('prompt', prompt), ('carry_initial_prompt', 'true')]
    else:
        fields += [('carry_initial_prompt', 'false')]
    fields.append(('vad', 'true' if opts['vad'] else 'false'))
    if opts['vad']:
        fields += list(VAD_FIELDS)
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


class WhisperCppServer:
    """
    One whisper-server child process: start, health-wait, POST, stop.

    `popen` and `urlopen` are injectable so the lifecycle can be tested with a fake server.
    """

    def __init__(self, opts, popen=subprocess.Popen, urlopen=urllib.request.urlopen,
                 start_timeout=START_TIMEOUT_S, request_timeout=REQUEST_TIMEOUT_S,
                 log=print, bind=win_job.bind_to_app):
        self.opts = opts
        self._popen = popen
        self._urlopen = urlopen
        self._bind = bind
        self.in_job = False
        self.start_timeout = start_timeout
        self.request_timeout = request_timeout
        self._log = log
        self.proc = None
        self.port = None
        self.logs = _LogRing()
        self.load_s = None

    # lifecycle

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def start(self):
        """Spawn the server and block until /health answers 200; raises WhisperCppError."""
        last_error = None
        for _ in range(BIND_ATTEMPTS):
            self.port = free_port()
            cmd = build_server_command(self.opts, self.port)
            mark = self.logs.mark()
            t0 = time.monotonic()
            try:
                self.proc = self._popen(
                    cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    # no console window flashing up on Windows; 0 elsewhere
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            except OSError as e:
                raise WhisperCppError(f"cannot start whisper-server '{self.opts['server_path']}': {e}") from e
            # Windows: kill the server with the app even on a crash or a forced kill
            # (win_job.py). A failure leaves only the crash case uncovered, so it is
            # reported and the server is used anyway.
            try:
                self.in_job = bool(self._bind(self.proc))
            except OSError as e:
                self.in_job = False
                self._log(f'whisper.cpp: could not tie whisper-server to the app ({e}); '
                          'it may outlive a crash of the app.')
            threading.Thread(target=self._drain, args=(self.proc,), daemon=True).start()
            try:
                self._wait_ready(t0)
                self.load_s = time.monotonic() - t0
                return
            except WhisperCppError as e:
                last_error = e
                self.stop()
                if not any(_BIND_FAILED in line for line in self.logs.since(mark)):
                    raise
                # another process took the port between free_port() and the bind: retry
        raise last_error

    def _drain(self, proc):
        stream = proc.stderr
        if stream is None:
            return
        try:
            for raw in iter(stream.readline, b''):
                line = raw.decode('utf-8', errors='replace').rstrip('\r\n')
                if line.strip():
                    self.logs.append(line)
        except (ValueError, OSError):
            pass   # stop() closed the pipe

    def _wait_ready(self, t0):
        url = f'http://127.0.0.1:{self.port}/health'
        while True:
            if self.proc.poll() is not None:
                self._join_log_reader()
                raise WhisperCppError(
                    f'whisper-server exited with code {self.proc.returncode} while loading the model; '
                    f'last log lines: {self.logs.tail()}')
            try:
                with self._urlopen(url, timeout=2.0) as resp:
                    if resp.status == 200:
                        return
            except (urllib.error.URLError, ConnectionError, OSError):
                pass   # not listening yet, or 503 "loading model"
            if time.monotonic() - t0 > self.start_timeout:
                self.stop()
                raise WhisperCppError(f'whisper-server did not become ready within {self.start_timeout:.0f} s; '
                                      f'last log lines: {self.logs.tail()}')
            time.sleep(0.1)

    def _join_log_reader(self):
        # give the stderr reader a moment to collect the exit message
        time.sleep(0.2)

    def stop(self):
        proc, self.proc = self.proc, None
        if proc is None:
            return
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        if proc.stderr is not None:
            try:
                proc.stderr.close()
            except OSError:
                pass

    # requests

    def infer(self, fields, wav):
        """POST one /inference request; returns the body text. Raises on transport or HTTP error."""
        body, ctype = encode_multipart(fields, wav)
        req = urllib.request.Request(f'http://127.0.0.1:{self.port}/inference', data=body,
                                     headers={'Content-Type': ctype}, method='POST')
        with self._urlopen(req, timeout=self.request_timeout) as resp:
            return resp.read().decode('utf-8', errors='replace')


class PromptTokenProbe:
    """
    whisper.cpp's token count for a prompt, read from the server's own warning.

    A request with carry_initial_prompt=true and max_context=2 makes whisper_full log
    `initial prompt is too long (N tokens), will use only the last 1 tokens` for any N > 1.
    Without that line within PROBE_LOG_WAIT_S the prompt is a single token. The probe
    decodes one second of silence greedily without fallback or VAD, so it is cheap and
    its (discarded) output never matters.
    """

    def __init__(self, server):
        self.server = server
        self._cache = {}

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


class WhisperCppBackend:
    """
    What create_local_model() returns for backend 'whispercpp': owns the server, restarts it
    once per transcription if it died, and stops it at exit.
    """

    def __init__(self, opts, server_factory=WhisperCppServer, log=print):
        self.opts = opts
        self._factory = server_factory
        self._log = log
        self._lock = threading.Lock()
        self.server = None
        self.probe = None
        self.prompt_tokens = None
        self.restarts = 0
        self._start()
        atexit.register(self.close)

    def _start(self):
        self.server = self._factory(self.opts)
        self.server.start()
        self.probe = PromptTokenProbe(self.server)
        self.prompt_tokens = self.probe.count(self.opts['hotwords'], self.opts['language'])
        if self.prompt_tokens > WHISPER_MAX_PROMPT_TOKENS:
            self._log(f'whisper.cpp: hotwords are {self.prompt_tokens} tokens > {WHISPER_MAX_PROMPT_TOKENS}; '
                      'whisper.cpp keeps only the LAST tokens.')
        self._log(f'whisper.cpp: server ready on port {self.server.port} in {self.server.load_s:.2f} s; '
                  f'prompt {self.prompt_tokens} tokens, max_context '
                  f"{max_context_for(self.opts['hotwords'], self.prompt_tokens)}, vad {self.opts['vad']}")

    def update_options(self, opts):
        """Adopt new per-request options (language, hotwords, ...); server flags need a restart."""
        with self._lock:
            restart = build_server_command(opts, 0) != build_server_command(self.opts, 0)
            self.opts = opts
            if restart:
                self.server.stop()
                self._start()
            else:
                self.prompt_tokens = self.probe.count(opts['hotwords'], opts['language'])

    def transcribe(self, audio, sample_rate=16000):
        """
        Raw transcription of int16 mono audio (before post_process_transcription).

        If the server is gone, or the request fails at the transport level, the server is
        restarted once and the request retried; a second failure raises WhisperCppError.
        An HTTP error reply (the server is alive but refused or failed the request) is
        raised at once, without a restart.
        """
        wav = wav_bytes(audio, sample_rate)
        with self._lock:
            for attempt in (1, 2):
                try:
                    if not self.server.alive():
                        raise ConnectionError(f'whisper-server is not running (exit code '
                                              f'{getattr(self.server.proc, "returncode", None)})')
                    fields = build_request_fields(self.opts, self.prompt_tokens)
                    return text_from_response(self.server.infer(fields, wav))
                except urllib.error.HTTPError as e:
                    raise WhisperCppError(f'whisper-server answered HTTP {e.code} '
                                          f'({e.read()[:200].decode("utf-8", "replace")})') from e
                except (urllib.error.URLError, ConnectionError, OSError) as e:
                    if attempt == 2:
                        raise WhisperCppError(f'whisper-server failed again after a restart: {e}') from e
                    self._log(f'whisper.cpp: server unavailable ({e}); restarting it once.')
                    self.server.stop()
                    self.restarts += 1
                    try:
                        self._start()
                    except WhisperCppError as e2:
                        raise WhisperCppError(f'whisper-server died and could not be restarted: {e2}') from e2

    def close(self):
        if self.server is not None:
            self.server.stop()
