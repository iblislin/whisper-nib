# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
How far a long transcription has got, for the floating label's progress bar (0.3.0).

Whisper decodes in 30 s windows, so a recording of up to 30 s has no progress to show: it is one
window and the real value would only jump from 0 to 100 %. A longer one gets a bar. Where the
number comes from, in this order:

- the engine's own report: faster-whisper yields segments as it goes (`segment.end` over the
  recording's length); a whisper.cpp server started with `-pp` prints `progress = NN%` per window
  (whispercpp_backend._PROGRESS_LINE, measured with v1.9.6);
- otherwise an estimate: the time one window took on this engine last time (kept in memory, per
  engine) times the recording's length in windows, walked linearly and held at ESTIMATE_CAP until
  the text arrives. This is what the API engine always shows, and what any engine shows until
  its first real report.

Everything here is Qt-free and runs on the worker side: the GUI only receives the number
(`RecIndicator.set_progress`) and draws it. The caller binds a `Progress` to its thread with
`with progress:`; the engines find it through `current()` so that no engine call signature
changes (a run with no progress bound, or a short take, costs nothing).
"""
import threading
import time

from whisperwriter import transcription_timing

# A take of up to this many seconds shows no bar (one Whisper window).
SHOW_ABOVE_S = transcription_timing.WINDOW_S
# An estimate never claims more than this before the text is there.
ESTIMATE_CAP = 0.95
# How often the estimate is re-emitted (the bar's own fill transition is the label's concern).
TICK_S = 0.1
# What one 30 s window costs before this engine has been measured, in seconds.
DEFAULT_WINDOW_S = 5.0
# The newest measurement's weight in the remembered per-window time.
SPEED_WEIGHT = 0.5


def shows_progress(audio_seconds):
    """Whether a take of `audio_seconds` gets a bar: only a recording longer than one window."""
    if isinstance(audio_seconds, bool) or not isinstance(audio_seconds, (int, float)):
        return False
    return audio_seconds > SHOW_ABOVE_S


def estimate_fraction(elapsed_s, expected_s, cap=ESTIMATE_CAP):
    """The estimated progress after `elapsed_s` of an `expected_s` job: linear from 0 to `cap`,
    held there afterwards. Pure; monotonic in `elapsed_s`."""
    if expected_s <= 0:
        return cap
    return max(0.0, min(cap, cap * elapsed_s / expected_s))


def expected_seconds(window_s, audio_seconds):
    """How long a take is expected to take: the per-window time scaled by its length in windows
    (fractional, so a 45 s take is 1.5 windows, not 2)."""
    return window_s * audio_seconds / transcription_timing.WINDOW_S


class SpeedStore:
    """What one 30 s window cost each engine, in seconds; memory only, thread-safe.

    Keyed by an engine name ('ctranslate2', 'whispercpp', 'api'). A new figure is blended into the
    old one (SPEED_WEIGHT) so one odd run does not rule the next estimate."""

    def __init__(self):
        self._lock = threading.Lock()
        self._window_s = {}

    def window_seconds(self, engine):
        """The remembered per-window time of `engine`, DEFAULT_WINDOW_S before it was measured."""
        with self._lock:
            return self._window_s.get(engine, DEFAULT_WINDOW_S)

    def known(self, engine):
        with self._lock:
            return engine in self._window_s

    def record(self, engine, seconds, audio_seconds):
        """Remember a finished transcription (`seconds` of work for `audio_seconds` of audio)."""
        per_window = transcription_timing.per_window(seconds, audio_seconds)
        if not engine or per_window is None or per_window <= 0:
            return
        with self._lock:
            old = self._window_s.get(engine)
            self._window_s[engine] = per_window if old is None else \
                SPEED_WEIGHT * per_window + (1 - SPEED_WEIGHT) * old

    def clear(self):
        with self._lock:
            self._window_s.clear()


SPEEDS = SpeedStore()
_current = threading.local()


def current():
    """The Progress bound to this thread, or None."""
    return getattr(_current, 'progress', None)


class Progress:
    """The progress of one transcription. `emit(value)` gets a float 0..1 as it grows and None when
    the bar goes away; it is called from the worker thread and from this object's ticker thread.

    Inactive (`active` False) for a take of up to SHOW_ABOVE_S: nothing is emitted and no thread
    is started. Use as `with Progress(seconds, emit):` on the thread that transcribes."""

    def __init__(self, audio_seconds, emit, clock=time.monotonic, speeds=None, tick_s=TICK_S):
        self.audio_seconds = audio_seconds
        self.active = shows_progress(audio_seconds)
        self._emit = emit
        self._clock = clock
        self._speeds = SPEEDS if speeds is None else speeds
        self._tick_s = tick_s
        self._lock = threading.Lock()
        self._engine = None
        self._started = None
        self._real = False          # the engine has reported: the estimate no longer drives the bar
        self._last = 0.0
        self._stop = threading.Event()
        self._ticker = None

    def __enter__(self):
        _current.progress = self
        return self

    def __exit__(self, exc_type, exc, tb):
        _current.progress = None
        self.finish(ok=exc_type is None)
        return False

    def start(self, engine):
        """The engine that will transcribe is known: begin the estimate (and its clock)."""
        if not self.active or self._started is not None:
            return
        self._engine = engine
        self._started = self._clock()
        self._push(0.0)
        self._ticker = threading.Thread(target=self._run_ticker, name='progress-estimate',
                                        daemon=True)
        self._ticker.start()

    def estimate(self):
        """The estimated progress now (a number 0..ESTIMATE_CAP); None before `start`."""
        if self._started is None:
            return None
        expected = expected_seconds(self._speeds.window_seconds(self._engine), self.audio_seconds)
        return estimate_fraction(self._clock() - self._started, expected)

    def report(self, fraction):
        """The engine's own progress, 0..1. From the first one on the estimate stops driving."""
        if not self.active:
            return
        with self._lock:
            self._real = True
        self._push(min(1.0, max(0.0, float(fraction))))

    def report_position(self, seconds):
        """The engine has decoded up to `seconds` of the recording."""
        if self.active and self.audio_seconds > 0:
            self.report(seconds / self.audio_seconds)

    def finish(self, ok):
        """The transcription ended: stop the ticker, remember how long it took when it worked,
        and take the bar away."""
        if not self.active:
            return
        self._stop.set()
        ticker, self._ticker = self._ticker, None
        if ticker is not None:
            ticker.join(timeout=1.0)
        if ok and self._started is not None:
            self._speeds.record(self._engine, self._clock() - self._started, self.audio_seconds)
        self._emit(None)

    def _push(self, value):
        """Emit `value` unless it would move the bar backwards."""
        with self._lock:
            if value < self._last:
                return
            self._last = value
        self._emit(value)

    def _run_ticker(self):
        while not self._stop.wait(self._tick_s):
            with self._lock:
                if self._real:
                    return
            self._push(self.estimate())
