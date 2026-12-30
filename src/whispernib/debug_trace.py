# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Debug-only instrumentation for the continuous-mode hitch and the input overflows (rc.8 item 7).

Everything here is OFF unless the command line says `--debug-trace` (or `--replay <wav>`, which
implies it) or the environment variable `WHISPERWRITER_DEBUG_TRACE` is `1`. There is no setting
and no window for it, and without the flag nothing in this module runs: `enabled()` is false,
`install_log_stamps()` and `attach()` return at once, no file is created, and no function of the
application is replaced. `main.py` calls those two entry points and nothing else.

    WhisperNib.exe --debug-trace [--debug-stall-ms N]
    WhisperNib.exe --replay <wav> [--replay-ring-ms N] [--replay-exit]

With the flag on:

- every line written to stdout / stderr (in the installed build that is `whispernib.log`)
  starts with a time stamp in the `logging` format of audio-input.log, `YYYY-MM-DD HH:MM:SS,mmm`;
- each dictation prints one `timing:` line: audio length, the request build, the server round
  trip, each post-processing step, the typing / pasting and the completion sound, all in
  milliseconds and NEVER the text (see `TIMING_KEYS`);
- a heartbeat on the GUI thread writes every gap over 100 ms to `<log folder>/stall-traces.log`,
  and a Python watchdog thread writes every thread's Python stack there, once per stall, when
  the GUI thread stays blocked longer than the threshold (200 ms by default), with how late
  the watchdog itself woke: the stacks and the delay show who holds the GIL (#54: no longer
  faulthandler's C watchdog, which crashed the process);
- `--replay <wav>` reads a recording instead of the microphone (module `replay_input`) and
  runs it through the configured recording mode, the way PortAudio would deliver it. Results
  are never typed or pasted in a replay.

The timing is measured by wrapping the application's own functions while the flag is on
(`install_timing`), so the code the application runs without the flag is not touched.
"""
import collections
import functools
import os
import sys
import threading
import time
import traceback
import types

from whispernib import app_paths
from whispernib.rotating_log import RotatingTextLog

TRACE_FLAG = '--debug-trace'
ENV_VAR = 'WHISPERWRITER_DEBUG_TRACE'
STALL_MS_FLAG = '--debug-stall-ms'
REPLAY_FLAG = '--replay'
REPLAY_RING_FLAG = '--replay-ring-ms'
REPLAY_EXIT_FLAG = '--replay-exit'

DEFAULT_STALL_MS = 200
GAP_RECORD_MS = 100
HEARTBEAT_MS = 16
STALL_LOG = 'stall-traces.log'
REPLAY_START_DELAY_MS = 1000       # after the application started; then it waits for the engine
REPLAY_POLL_MS = 20
REPLAY_DRAIN_TIMEOUT_S = 120.0     # the longest wait for the last results after the audio ended


# -- the flags --------------------------------------------------------------------------------

class Options:
    """What the command line and the environment asked for."""

    def __init__(self, trace=False, stall_ms=DEFAULT_STALL_MS, replay=None, replay_ring_ms=None,
                 replay_exit=False):
        self.trace = trace
        self.stall_ms = stall_ms
        self.replay = replay
        self.replay_ring_ms = replay_ring_ms
        self.replay_exit = replay_exit

    def __repr__(self):
        return (f'Options(trace={self.trace}, stall_ms={self.stall_ms}, replay={self.replay!r}, '
                f'replay_ring_ms={self.replay_ring_ms}, replay_exit={self.replay_exit})')


def _value_of(argv, flag):
    """The value given to `flag` as `flag value` or `flag=value`, or None when it is absent."""
    for index, item in enumerate(argv):
        if item == flag:
            return argv[index + 1] if index + 1 < len(argv) else None
        if item.startswith(flag + '='):
            return item[len(flag) + 1:]
    return None


def _has(argv, flag):
    """True when `flag` is on the command line, bare or as `flag=value`."""
    return any(item == flag or item.startswith(flag + '=') for item in argv)


def _number(argv, flag, default):
    raw = _value_of(argv, flag)
    if raw is None:
        return default
    try:
        value = int(raw)
        if value > 0:
            return value
    except ValueError:
        pass
    print(f'debug-trace: {flag} {raw!r} is not a positive whole number; using the default',
          file=sys.stderr)
    return default


def parse_options(argv=None, environ=None):
    """The debug options of this run. `--replay <wav>` turns the trace on by itself, since a
    replay without the timing lines and the stall log would show nothing."""
    argv = list(sys.argv[1:] if argv is None else argv)
    environ = os.environ if environ is None else environ
    replay = _value_of(argv, REPLAY_FLAG)
    trace = _has(argv, TRACE_FLAG) or _has(argv, REPLAY_FLAG) or environ.get(ENV_VAR) == '1'
    ring = _value_of(argv, REPLAY_RING_FLAG)
    return Options(
        trace=trace,
        stall_ms=_number(argv, STALL_MS_FLAG, DEFAULT_STALL_MS),
        replay=replay if replay else None,
        replay_ring_ms=_number(argv, REPLAY_RING_FLAG, None) if ring is not None else None,
        replay_exit=_has(argv, REPLAY_EXIT_FLAG))


def enabled(argv=None, environ=None):
    """True when the debug instrumentation was asked for on this run."""
    argv = sys.argv[1:] if argv is None else argv
    environ = os.environ if environ is None else environ
    return _has(argv, TRACE_FLAG) or _has(argv, REPLAY_FLAG) or environ.get(ENV_VAR) == '1'


# -- time stamps on the log ------------------------------------------------------------------

def format_stamp(when=None):
    """`YYYY-MM-DD HH:MM:SS,mmm`: the shape of the asctime in audio-input.log."""
    when = time.time() if when is None else when
    whole = int(when)
    return time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(whole)) + \
        f',{int((when - whole) * 1000):03d}'


_stamp_lock = threading.Lock()


class StampedStream:
    """A text stream that writes `inner` unchanged except that each line starts with the time."""

    def __init__(self, inner, clock=time.time):
        self._inner = inner
        self._clock = clock
        self._at_line_start = True

    def write(self, text):
        if not text:
            return 0
        with _stamp_lock:
            out = []
            rest = text
            while rest:
                head, newline, rest = rest.partition('\n')
                if self._at_line_start:
                    out.append(format_stamp(self._clock()) + ' ')
                out.append(head + newline)
                self._at_line_start = bool(newline)
            self._inner.write(''.join(out))
        return len(text)

    def writelines(self, lines):
        for line in lines:
            self.write(line)

    def __getattr__(self, name):          # flush, fileno, isatty, encoding, ...
        return getattr(self._inner, name)


def install_log_stamps(argv=None, environ=None):
    """Put the time in front of every line of stdout and stderr. A no-op without the flag.
    Returns True when the streams were wrapped now."""
    if not enabled(argv, environ):
        return False
    changed = False
    for name in ('stdout', 'stderr'):
        stream = getattr(sys, name)
        if stream is not None and not isinstance(stream, StampedStream):
            setattr(sys, name, StampedStream(stream))
            changed = True
    return changed


def remove_log_stamps():
    """Undo `install_log_stamps` (tests)."""
    for name in ('stdout', 'stderr'):
        stream = getattr(sys, name)
        if isinstance(stream, StampedStream):
            setattr(sys, name, stream._inner)


def say(message):
    """One line to stdout (the log), always flushed so a crash does not lose it."""
    print(message, flush=True)


# -- the timing line --------------------------------------------------------------------------

# The keys of a `timing:` line, in order. A key whose step did not run in this dictation is `-`.
#   audio_ms          length of the audio
#   save_ms           handing the recording to the thread that writes it (misc.save_recordings)
#   request_ms         whisper.cpp: WAV encoding, request fields and the multipart body
#   server_ms          whisper.cpp: the HTTP round trip (send, server work, reply)
#   engine_ms          everything the engine did: request_ms + server_ms, or the API call
#   opencc_ms          the OpenCC step incl. the kept-word handling; opencc_convert_ms is the
#                      conversions inside it, opencc_build_ms the time spent obtaining converters
#   replacements_ms, exclamation_ms, collapse_ms, spacing_ms   the other text steps
#   postprocess_ms     the whole post-processing pipeline
#   transcribe_ms      `transcribe()` as a whole, on the worker thread
#   paste_ms           typing / pasting the result (on the typing worker)
#   chime_ms           the completion sound call (on the GUI thread)
TIMING_KEYS = (
    'segment', 'audio_ms', 'save_ms', 'request_ms', 'server_ms', 'engine_ms',
    'opencc_ms', 'opencc_convert_ms', 'opencc_build_ms', 'replacements_ms', 'exclamation_ms',
    'collapse_ms', 'spacing_ms', 'postprocess_ms', 'transcribe_ms', 'paste_ms', 'chime_ms',
    'typing')


class Timing:
    """The durations of one dictation, filled in by the wrappers as the pipeline runs."""

    def __init__(self, audio_ms, segment=None):
        self.audio_ms = audio_ms
        self.segment = segment
        self.ms = {}                      # key -> milliseconds, accumulated
        self.typing = 'real'              # 'suppressed' in a replay
        self._lock = threading.Lock()
        self._waiting = None              # parts still expected before the line is written
        self._written = False

    def add(self, key, seconds):
        with self._lock:
            self.ms[key] = self.ms.get(key, 0.0) + seconds * 1000.0

    def expect(self, *parts):
        with self._lock:
            self._waiting = set(parts)

    def part_done(self, part, seconds):
        """A part that ran after `transcribe()` (typing, chime) finished; the last one writes
        the line."""
        self.add(part, seconds)
        with self._lock:
            self._waiting.discard(part)
            if self._waiting or self._written:
                return
            self._written = True
        _emit(self)

    def fields(self):
        ms = self.ms
        out = {'segment': '-' if self.segment is None else str(self.segment),
               'audio_ms': _fmt(self.audio_ms)}
        for key in ('save', 'engine', 'opencc', 'opencc_convert', 'opencc_build', 'replacements',
                    'exclamation', 'collapse', 'spacing', 'postprocess', 'transcribe',
                    'paste', 'chime'):
            out[key + '_ms'] = _fmt(ms.get(key))
        wire = [ms.get(k) for k in ('wav', 'fields', 'encode')]
        if any(v is not None for v in wire):
            out['request_ms'] = _fmt(sum(v for v in wire if v is not None))
            infer = ms.get('infer')
            out['server_ms'] = _fmt(None if infer is None else infer - (ms.get('encode') or 0.0))
        else:
            out['request_ms'] = out['server_ms'] = '-'
        out['typing'] = self.typing
        return out

    def line(self):
        fields = self.fields()
        return 'timing: ' + ' '.join(f'{key}={fields[key]}' for key in TIMING_KEYS)


def _fmt(value):
    return '-' if value is None else f'{value:.1f}'


_emitted = 0                              # timing lines written (the replay waits for them)
_emitted_lock = threading.Lock()


def _emit(timing):
    global _emitted
    say(timing.line())
    with _emitted_lock:
        _emitted += 1


def emitted_count():
    with _emitted_lock:
        return _emitted


# -- measuring the pipeline by wrapping it ----------------------------------------------------

_local = threading.local()                # .current: the Timing of the dictation this thread runs
_pending = collections.OrderedDict()      # result text -> deque of Timing (an in-memory key only)
_pending_lock = threading.Lock()
_PENDING_MAX = 256
_gui = threading.local()                  # .timing: the dictation the GUI thread is delivering
_originals = []                           # (owner, attribute, original) to put back
_typing_mode = 'real'                     # 'suppressed' while a replay is running


def _timed(key, function):
    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        timing = getattr(_local, 'current', None)
        if timing is None:
            return function(*args, **kwargs)
        started = time.perf_counter()
        try:
            return function(*args, **kwargs)
        finally:
            timing.add(key, time.perf_counter() - started)
    wrapper._debug_trace_original = function
    return wrapper


def _wrap(owner, attribute, key):
    original = getattr(owner, attribute, None)
    if original is None or hasattr(original, '_debug_trace_original'):
        return
    _originals.append((owner, attribute, original))
    setattr(owner, attribute, _timed(key, original))


def _wrap_transcribe(owner):
    original = getattr(owner, 'transcribe', None)
    if original is None or hasattr(original, '_debug_trace_original'):
        return
    _originals.append((owner, 'transcribe', original))

    @functools.wraps(original)
    def transcribe(audio_data, *args, **kwargs):
        if audio_data is None:
            return original(audio_data, *args, **kwargs)
        session = kwargs.get('session', args[2] if len(args) > 2 else None)
        timing = Timing(len(audio_data) * 1000.0 / 16000, getattr(session, 'number', None))
        _local.current = timing
        started = time.perf_counter()
        try:
            result = original(audio_data, *args, **kwargs)
        finally:
            _local.current = None
        timing.add('transcribe', time.perf_counter() - started)
        _register(result, timing)
        return result

    transcribe._debug_trace_original = original
    setattr(owner, 'transcribe', transcribe)


def _register(text, timing):
    """Remember the timing until the result with that text reaches the typing step."""
    with _pending_lock:
        if len(_pending) >= _PENDING_MAX:
            _pending.popitem(last=False)
        _pending.setdefault(text, collections.deque()).append(timing)


def _take(text):
    with _pending_lock:
        waiting = _pending.get(text)
        if not waiting:
            return None
        timing = waiting.popleft()
        if not waiting:
            del _pending[text]
        return timing


def install_timing():
    """Wrap the transcription pipeline so each dictation fills a `Timing`. Idempotent."""
    from whispernib import postprocess
    from whispernib import result_thread
    from whispernib import transcription
    # result_thread keeps its own reference to transcribe() (its test seam), so that is the one
    # the recorders call and the one to wrap
    _wrap_transcribe(result_thread)
    for name, key in (
            ('hand_in_recording', 'save'), ('transcribe_local', 'engine'),
            ('transcribe_api', 'engine'), ('post_process_transcription', 'postprocess')):
        _wrap(transcription, name, key)
    # the content steps live in postprocess, and content_steps() calls them there
    for name, key in (
            ('convert_keeping', 'opencc'), ('convert_with_opencc', 'opencc_convert'),
            ('_opencc_converter', 'opencc_build'), ('apply_replacements', 'replacements'),
            ('exclamation_to_period', 'exclamation'), ('collapse_punctuation', 'collapse'),
            ('cjk_latin_spacing', 'spacing')):
        _wrap(postprocess, name, key)
    try:
        from whispernib import whispercpp_backend
    except ImportError:
        return
    for name, key in (('wav_bytes', 'wav'), ('build_request_fields', 'fields'),
                      ('encode_multipart', 'encode')):
        _wrap(whispercpp_backend, name, key)
    _wrap(whispercpp_backend.WhisperCppServer, 'infer', 'infer')


def uninstall_timing():
    """Put every wrapped function back (tests, and a clean stop)."""
    while _originals:
        owner, attribute, original = _originals.pop()
        setattr(owner, attribute, original)
    with _pending_lock:
        _pending.clear()


def _wrap_typing_and_chime(host):
    """Time the typing job and the completion sound of each result, per dictation."""
    typist = getattr(host, 'typist', None)
    if typist is not None:
        submit = typist.submit

        @functools.wraps(submit)
        def timed_submit(work, *args, **kwargs):
            timing = _take(args[0]) if args and isinstance(args[0], str) else None
            _gui.timing = timing
            if timing is None:
                return submit(work, *args, **kwargs)
            timing.typing = _typing_mode
            from whispernib.utils import ConfigManager
            timing.expect(*(('paste', 'chime') if ConfigManager.get_config_value(
                'misc', 'noise_on_completion') else ('paste',)))

            @functools.wraps(work)      # the end of the program looks what waits (main._end_typing, #496)
            def job(*args, **kwargs):
                started = time.perf_counter()
                try:
                    return work(*args, **kwargs)
                finally:
                    timing.part_done('paste', time.perf_counter() - started)
            return submit(job, *args, **kwargs)

        _originals.append((typist, 'submit', submit))
        typist.submit = timed_submit
    complete = getattr(host, 'on_transcription_complete', None)
    if complete is not None:
        @functools.wraps(complete)
        def timed_complete(result, *args, **kwargs):
            # #75: while a continuous session runs the result is not typed (no job above): it is
            # held for the session's one paste, so its line is written now, without paste/chime
            session, text = result if isinstance(result, tuple) else (getattr(host, '_session', None), result)
            if hasattr(session, 'target') and isinstance(text, str):
                timing = _take(text)
                if timing is not None:
                    timing.typing = 'suppressed' if _typing_mode == 'suppressed' else 'held'
                    timing.expect('held')
                    timing.part_done('held', 0.0)
            return complete(result, *args, **kwargs)

        _originals.append((host, 'on_transcription_complete', complete))
        host.on_transcription_complete = timed_complete
    chime = getattr(host, 'chime', None)
    if chime is not None:
        play = chime.play

        @functools.wraps(play)
        def timed_play(*args, **kwargs):
            timing = getattr(_gui, 'timing', None)
            _gui.timing = None
            if timing is None:
                return play(*args, **kwargs)
            started = time.perf_counter()
            try:
                return play(*args, **kwargs)
            finally:
                timing.part_done('chime', time.perf_counter() - started)

        _originals.append((chime, 'play', play))
        chime.play = timed_play


# -- the stall detector -----------------------------------------------------------------------

WATCHDOG_THREAD = 'stall-watchdog'
WATCHDOG_MAX_POLL_S = 0.025
WATCHDOG_MIN_POLL_S = 0.005


class StallDetector:
    """A heartbeat on the GUI thread that records every gap, and a watchdog thread that writes
    every thread's stack when the heartbeat stops for longer than the threshold.

    Each beat (about every 16 ms) compares the time with the previous beat: a gap over
    `gap_ms` becomes one line in the stall log, written when the GUI thread is back.

    The watchdog is a Python daemon thread that wakes every few milliseconds. When the last
    beat is older than `threshold_s` it takes `sys._current_frames()` and the thread names
    while holding the GIL and writes one `GUI stall:` block with every thread's stack, once per
    stall, while the stall is still going on. #54: this used to be faulthandler's C watchdog
    (`dump_traceback_later`), which walks the other threads' frames WITHOUT the GIL; at a low
    threshold with several Python threads running that crashed python312.dll on Windows
    (0xc0000005, the dump cut at `File `). Reading frames under the GIL is safe, and the
    watchdog's own lateness in waking up (`watchdog_late_ms`) is the evidence the pure-Python
    watchdog adds: it cannot run while another thread keeps the GIL.
    """

    def __init__(self, path=None, threshold_s=DEFAULT_STALL_MS / 1000, gap_ms=GAP_RECORD_MS,
                 heartbeat_ms=HEARTBEAT_MS):
        self.path = path or os.path.join(app_paths.log_dir(), STALL_LOG)
        self.threshold_s = threshold_s
        self.gap_ms = gap_ms
        self.heartbeat_ms = heartbeat_ms
        self.gaps = []                     # (start time, length in ms), in this run
        self.dumps = 0                     # GUI stall blocks written, in this run
        self.beats = 0
        self._file = None
        self._timer = None
        self._last = None                  # perf_counter of the last beat
        self._last_wall = None             # time.time of the last beat
        self._gui_ident = None
        self._dumped_beat = None           # the beat count whose stall was already dumped
        self._lock = threading.Lock()      # one writer at a time: GUI gap lines and dumps
        self._stopping = threading.Event()
        self._watchdog = None
        self.poll_s = min(WATCHDOG_MAX_POLL_S, max(WATCHDOG_MIN_POLL_S, threshold_s / 4))

    def start(self):
        from PySide6.QtCore import QTimer, Qt
        self.open_log(time.perf_counter(), time.time())   # start() runs on the GUI thread
        self._timer = QTimer()
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.setInterval(self.heartbeat_ms)
        self._timer.timeout.connect(self._beat)
        self._stopping.clear()
        self._watchdog = threading.Thread(target=self._watch, name=WATCHDOG_THREAD, daemon=True)
        self._watchdog.start()
        self._timer.start()

    def open_log(self, now, wall):
        """Open the stall log and take the calling thread as the GUI thread, its first beat at
        `now` (perf_counter) / `wall` (time.time). `start` calls it; the tests call it, then
        `_beat` and `check` with times of their own, to drive the detector without a timer
        or a watchdog thread."""
        os.makedirs(os.path.dirname(self.path) or '.', exist_ok=True)
        self._file = RotatingTextLog(self.path)      # 2 MB and two old ones (#310)
        self._write(f'stall detector started: heartbeat {self.heartbeat_ms} ms, gaps over '
                    f'{self.gap_ms} ms recorded, stacks dumped after {self.threshold_s * 1000:.0f} ms '
                    f'(pid {os.getpid()})')
        self._gui_ident = threading.get_ident()
        self._last = now
        self._last_wall = wall

    def _write(self, message):
        self._write_text(f'{format_stamp()} {message}\n')

    def _write_text(self, text):
        with self._lock:
            if self._file is None:
                return
            self._file.write(text)
            self._file.flush()

    def _beat(self, now=None, wall=None):
        """One heartbeat on the GUI thread; the timer passes no times, so the clocks are read."""
        now = time.perf_counter() if now is None else now
        gap = (now - self._last) * 1000.0
        self._last = now
        self._last_wall = time.time() if wall is None else wall
        self.beats += 1
        if gap > self.gap_ms:
            started = self._last_wall - gap / 1000.0
            self.gaps.append((started, gap))
            self._write(f'GUI gap: start={format_stamp(started)} length_ms={gap:.0f}')

    # -- the watchdog thread ----------------------------------------------------------------

    def _watch(self):
        while True:
            asked = time.perf_counter()
            if self._stopping.wait(self.poll_s):
                return
            woke = time.perf_counter()
            self.check(woke, max(0.0, (woke - asked - self.poll_s) * 1000.0))

    def check(self, now, late_ms):
        """One watchdog step at `now` (perf_counter), having woken `late_ms` late: dump the
        stacks if the last beat is older than the threshold and this stall was not dumped
        yet. True when it dumped."""
        # read the heartbeat once: the GUI thread may beat in between
        beats, last, last_wall = self.beats, self._last, self._last_wall
        blocked = now - last
        if blocked > self.threshold_s and self._dumped_beat != beats:
            self._dumped_beat = beats
            self._dump(last_wall, blocked * 1000.0, late_ms)
            return True
        return False

    def _dump(self, started_wall, blocked_ms, late_ms):
        """Write every thread's stack. Everything is read while this thread holds the GIL
        (sys._current_frames returns real frame objects, kept alive by the dict), and the
        stacks are extracted without reading source files, so no other thread runs between
        the snapshot and the walk; the source lines are looked up afterwards."""
        frames = sys._current_frames()
        names = {thread.ident: thread.name for thread in threading.enumerate()}
        stacks = []
        for ident, frame in frames.items():
            summary = traceback.StackSummary.extract(traceback.walk_stack(frame),
                                                     lookup_lines=False)
            summary.reverse()
            stacks.append((ident, summary))
        del frames
        lines = [f'{format_stamp()} GUI stall: start={format_stamp(started_wall)} '
                 f'blocked_ms={blocked_ms:.0f} watchdog_late_ms={late_ms:.0f} '
                 f'threshold_ms={self.threshold_s * 1000:.0f} threads={len(stacks)}\n']
        # the GUI thread first, then the others by name
        stacks.sort(key=lambda item: (item[0] != self._gui_ident, names.get(item[0], '')))
        for ident, summary in stacks:
            name = names.get(ident, '?')
            marker = ' (GUI thread)' if ident == self._gui_ident else ''
            lines.append(f"Thread '{name}' ident={ident:#x}{marker} (most recent call last):\n")
            lines.extend(summary.format())
        lines.append(f'{format_stamp()} end of stall stacks\n')
        self.dumps += 1
        self._write_text(''.join(lines))

    def stop(self):
        if self._timer is not None:
            self._timer.stop()
            self._timer = None
        self._stopping.set()
        if self._watchdog is not None:
            if self._watchdog is not threading.current_thread():
                self._watchdog.join(5)
            self._watchdog = None
        with self._lock:
            if self._file is not None:
                self._file.close()
                self._file = None


# -- replay -----------------------------------------------------------------------------------

_UNTOUCHED = object()
REPLAY_RECORDINGS = 'replay-recordings'     # beside `recordings` in the user's data folder


class Replay:
    """`--replay <wav>`: run a recording through the real recording path.

    The application's recorder (`ContinuousRecorder`, or `ResultThread` in the other modes)
    opens its input stream as always, but the stream is `replay_input`'s: a thread that plays
    the file in real time in 30 ms blocks. Typing is suppressed (counted instead), the
    recordings the replay would save go to a folder of their own (REPLAY_RECORDINGS), and the
    activation hotkey is switched off, so a replay never types into, nor reacts to, the user's
    windows.
    """

    def __init__(self, host, wav_path, ring_ms=None, exit_when_done=False):
        self.host = host
        self.wav_path = wav_path
        self.ring_ms = ring_ms
        self.exit_when_done = exit_when_done
        self.suppressed = 0               # results that were not typed
        self.feed = None
        self.started = False
        self.done = False
        self._timing_base = 0
        self._stop_sent = False
        self._ended_at = None
        self._recorder_ended = False      # an earlier poll saw it, so its signals have arrived
        self._poller = None
        self._patches = []                # (owner, attribute, original)
        self._environ_before = _UNTOUCHED     # the user's WHISPER_RECORDINGS_DIR, or None if unset

    # -- suppression ------------------------------------------------------------------------

    def typewrite(self, text, replace=None, target=None, only_there=None):
        """Stands in for `InputSimulator.typewrite`: counts the result, types nothing."""
        self.suppressed += 1
        say(f'replay: result {self.suppressed} not typed ({len(text or "")} characters)')
        return types.SimpleNamespace(pasted=False, replaced=0, note=None)

    def paste_into(self, target, text):
        """Stands in for `InputSimulator.paste_into` (#75): the one paste a continuous session
        makes when it ends. Counts it, pastes nothing, and never looks at the window."""
        self.suppressed += 1
        say(f'replay: result {self.suppressed} not typed ({len(text or "")} characters, '
            f'the whole session)')
        return types.SimpleNamespace(pasted=False, replaced=0, note=None)

    def _patch(self, owner, attribute, value):
        self._patches.append((owner, attribute, getattr(owner, attribute)))
        setattr(owner, attribute, value)

    def _suppress_side_effects(self):
        host = self.host
        global _typing_mode
        _typing_mode = 'suppressed'
        simulator = getattr(host, 'input_simulator', None)
        if simulator is not None:
            self._patch(simulator, 'typewrite', self.typewrite)
            self._patch(simulator, 'paste_into', self.paste_into)
        listener = getattr(host, 'key_listener', None)
        if listener is not None:
            try:
                listener.stop()
            except Exception as error:
                say(f'replay: could not stop the key listener ({error})')
            self._patch(listener, 'start', lambda *args, **kwargs: None)
        # never into the user's own recordings folder, and not into the log folder, which people are
        # asked to send (#540, tests/test_log_folder.py): there is the text beside the sound
        folder = os.path.join(app_paths.user_data_dir(), REPLAY_RECORDINGS)
        self._environ_before = os.environ.get(app_paths.RECORDINGS_ENV)
        os.environ[app_paths.RECORDINGS_ENV] = folder

    # -- running ----------------------------------------------------------------------------

    def start(self):
        """Load the file, swap the microphone for it and start the recording."""
        from whispernib import audio_clip
        from whispernib import replay_input
        from whispernib import result_thread
        try:
            # The recording's own rate when the recorder is going to ask for exactly that (#247)
            asked = result_thread.capture_rate(None)
            rate = asked if audio_clip.info(self.wav_path).rate == asked else replay_input.SAMPLE_RATE
            signal = replay_input.load_wav(self.wav_path, rate)
        except Exception as error:
            say(f'replay: cannot read {self.wav_path} ({error})')
            self._finish(failed=True)
            return
        ring_ms = self.ring_ms or replay_input.DEFAULT_RING_MS
        self.feed = replay_input.Feed(signal, ring_ms / 1000, rate=rate)
        self._patch(result_thread, 'capture_rate', lambda device: rate)
        self._suppress_side_effects()
        self._patch(result_thread, 'sd', types.SimpleNamespace(
            InputStream=replay_input.make_input_stream(self.feed)))
        self._patch(result_thread, 'resolve_input_device', lambda value: None)
        self._timing_base = emitted_count()
        seconds = len(signal) / rate
        say(f'replay: {self.wav_path} ({seconds:.1f} s at {rate} Hz, {self.feed.total_blocks} blocks of 30 ms, '
            f'ring {ring_ms} ms); typing and pasting are suppressed')
        self.started = True
        self.host.start_result_thread()
        self._poller = _make_timer(REPLAY_POLL_MS, self.poll)

    def poll(self):
        """GUI-thread tick: end the recording with the file, then wait for the last result."""
        if self.done or not self.started:
            return
        if self.feed.finished.is_set() and not self._stop_sent:
            self._stop_sent = True
            self._ended_at = time.monotonic()
            thread = getattr(self.host, 'result_thread', None)
            if thread is not None and thread.isRunning():
                thread.stop_recording()
        if not self._stop_sent:
            return
        timed_out = time.monotonic() - self._ended_at > REPLAY_DRAIN_TIMEOUT_S
        if timed_out or self._settled():
            self._finish(timed_out=timed_out)

    def _settled(self):
        thread = getattr(self.host, 'result_thread', None)
        if thread is not None and thread.isRunning():
            return False
        if not self._recorder_ended:
            # Its last signals (the results, the end of the session) may still be queued for this
            # thread, behind the poll that is running now. Ending here would put the real paste
            # back before the session's paste is made. Qt delivers them before the next poll.
            self._recorder_ended = True
            return False
        typist = getattr(self.host, 'typist', None)
        drain = getattr(typist, 'drain', None)
        if drain is not None and not drain(0):
            return False
        return True

    def _finish(self, failed=False, timed_out=False):
        self.done = True
        if self._poller is not None:
            self._poller.stop()
            self._poller = None
        if self.feed is not None:
            from whispernib import audio_stats
            counted = audio_stats.snapshot().get('input_overflow', 0)
            say(f'replay: finished; {self.suppressed} result(s) not typed; '
                f'{self.feed.delivered} of {self.feed.total_blocks} blocks delivered, '
                f'{self.feed.dropped} dropped by the ring, {self.feed.flags_sent} overflow '
                f'flag(s) sent, {counted} counted by the recorder'
                + ('; gave up waiting for the last result' if timed_out else ''))
        self.restore()
        if self.exit_when_done:
            exit_app = getattr(self.host, 'exit_app', None)
            if exit_app is not None:
                exit_app('the replay has finished')

    def restore(self):
        global _typing_mode
        _typing_mode = 'real'
        while self._patches:
            owner, attribute, original = self._patches.pop()
            setattr(owner, attribute, original)
        before, self._environ_before = self._environ_before, _UNTOUCHED
        if before is _UNTOUCHED:                 # never changed: not ours to touch
            return
        if before is None:
            os.environ.pop(app_paths.RECORDINGS_ENV, None)
        else:
            os.environ[app_paths.RECORDINGS_ENV] = before


def _make_timer(interval_ms, callback):
    from PySide6.QtCore import QTimer
    timer = QTimer()
    timer.setInterval(interval_ms)
    timer.timeout.connect(callback)
    timer.start()
    return timer


# -- the session ------------------------------------------------------------------------------

_active = None                            # the running session; keeps its timers alive


class DebugSession:
    """What `attach` starts: the timing wrappers, the stall detector and, if asked, the replay."""

    def __init__(self, host, options):
        self.host = host
        self.options = options
        self.detector = None
        self.replay = None

    def start(self):
        options = self.options
        say(f'debug-trace: on (stall dump after {options.stall_ms} ms; stall log '
            f'{os.path.join(app_paths.log_dir(), STALL_LOG)})')
        install_timing()
        _wrap_typing_and_chime(self.host)
        self.detector = StallDetector(threshold_s=options.stall_ms / 1000)
        self.detector.start()
        if options.replay:
            from PySide6.QtCore import QTimer
            self.replay = Replay(self.host, options.replay, options.replay_ring_ms,
                                 options.replay_exit)
            QTimer.singleShot(REPLAY_START_DELAY_MS, self._start_replay)

    def _start_replay(self):
        """The engine is built off the GUI thread since #50, so one second after start-up it
        may not exist yet: a host that can tell starts the replay once it does."""
        when_ready = getattr(self.host, 'when_engine_ready', None)
        if callable(when_ready):
            when_ready(self.replay.start)
        else:
            self.replay.start()

    def stop(self):
        if self.replay is not None:
            self.replay.restore()
        if self.detector is not None:
            self.detector.stop()
            self.detector = None
        uninstall_timing()
        global _active
        if _active is self:
            _active = None


def attach(host, options=None):
    """Start the instrumentation on the application object `host`; None (and nothing done)
    unless the debug flag was given."""
    options = options or parse_options()
    if not options.trace:
        return None
    session = DebugSession(host, options)
    session.start()
    # main.py drops the return value: without this reference the session, its heartbeat QTimer
    # and the replay's single-shot timer are garbage collected and nothing ever fires (found by
    # the first live run)
    global _active
    _active = session
    app = getattr(host, 'app', None)
    about_to_quit = getattr(app, 'aboutToQuit', None)
    if about_to_quit is not None:
        about_to_quit.connect(session.stop)
    return session
