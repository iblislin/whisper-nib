# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
One recording of a program's sound, from "start" to the finished transcript (#216, #218, design
sections 6, 6.1, 7 and 9).

    Capture         what a platform must provide: PCM blocks and events of one program
    LiveSession     the owner on the GUI thread: one object for one recording
    SessionState    what the recording row and the floating label show

Who runs where:

    the capture's thread    `_Sink.pcm` and `_Sink.event`: write the block, measure its level
    the clock thread        `_Sink.fill`: silence for a source that sends nothing
    the text thread         live_job.run_live_job, only with `live_text=True`
    the GUI thread          LiveSession: the only one that calls the store, the queue, the keeper

The three threads hold no session: they report through a `WorkerRelay`, so a session may be
deleted while they run, and nothing is delivered while the program exits.

At the end, whatever the reason: the capture off, the file closed, sound and length in the store,
the text, and only then the FLAC (the keeper), when every reader of the WAV is closed.

By default the text comes after the end, through `queue.TranscriptQueue`, as that of a file.

A log line carries lengths, times and codes: never the name of the program, a title or text.
"""
import collections
import functools
import os
import re
import threading
import time
from typing import NamedTuple, Protocol

import numpy as np
from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot

from whispernib import error_log, gui_thread
from whispernib.transcripts import failure, live_job, priority, segmenter, session_audio, store
from whispernib.transcripts.context_window import ContextWindowError
from whispernib.ui.widgets.worker_relay import WorkerRelay

MAX_SESSION_S = 4 * 3600.0      # the longest recording, when the settings say nothing; None: no limit

# provisional, all of these: maintainer's choice
GAP_S = 0.5                    # nothing came for this long: the source paused, or its sound is late
HOLD_S = 0.3                    # how long the first sound after a gap waits until we know which
CAUGHT_UP_S = 0.25              # late sound has caught up when no more than this is missing
HOLD_UP_S = 3.0                 # after this long without sound the silence goes into the file
MAX_BEHIND_S = 1.0              # short pauses put the file no further behind the clock than this
SLEEP_S = 30.0                  # no thread ran for this long: the computer slept, write no silence
START_TIMEOUT_S = 10.0          # a capture that has not started by then has failed
RESTART_AGAIN_S = 60.0          # one that ran for this long may fail, and is started again
QUIET_DBFS = segmenter.ABSOLUTE_FLOOR_DBFS      # at or below this level the row says "no sound"

CLOCK_EVERY_S = 0.25            # how often the clock thread looks
TICK_MS = 250                   # how often `changed` tells the time and the level
NO_LEVEL_DBFS = -120.0
AUDIO_NAME = 'audio.wav'

# Why a recording ended. session_audio.STOP_* (`limit`, `disk_full`, `file_full`) are the others.
STOP_USER = 'user'
STOP_QUIT = 'quit'              # the program exits
STOP_TARGET = 'target_exited'   # the recorded program ended
STOP_VIOLATION = 'violation'    # the capture was connected to something else
STOP_CAPTURE = 'capture_failed'
# The same, where the capture knows a reason that the user can do something about. They are codes of
# CaptureEvents.ERROR and of CaptureUnavailable too.
STOP_UNSUPPORTED = 'capture_unsupported'    # this version of the system cannot do it
STOP_SERVICE = 'capture_service'            # the system's sound service does not run
STOP_BLOCKED = 'capture_blocked'            # the capture's program is missing, or was not allowed to start
KNOWN_REASONS = frozenset({STOP_UNSUPPORTED, STOP_SERVICE, STOP_BLOCKED})
ASKED_TO_END = 'asked_to_end'     # a CaptureEvents.ERROR only: the system asked the capture's program to end
STOP_FORMAT = 'format'          # the capture sends sound that cannot go into this file
STOP_FILE = 'io'                # the file system refused the sound file
STOP_DELETED = 'deleted'        # the transcript was deleted meanwhile

STARTING, RECORDING, TEXT, FINISHED = 'starting', 'recording', 'text', 'finished'   # the phases


# -- what a platform provides -------------------------------------------------------------------

class CaptureEvents:
    """The `kind` of an event (design 6.1), and what the session does."""

    STARTED = 'started'                 # detail: AudioFormat. The time starts to count
    SOURCE_GONE = 'source_gone'         # goes on, with silence
    SOURCE_BACK = 'source_back'         # goes on in the same file
    TARGET_EXITED = 'target_exited'     # a normal end
    VIOLATION = 'violation'             # detail: a code. Ends at once, never started again
    # detail: a code. Started again; one that fails again within RESTART_AGAIN_S ends the recording
    ERROR = 'error'


class AudioFormat(NamedTuple):
    rate: int
    channels: int


class AudioSource(NamedTuple):
    """One program in the list of the dialog. `key` belongs to the capture; `name` is shown to the
    user and goes into no log. `all_tabs`: it is a browser, whose windows and tabs come in together."""
    key: object
    name: str
    playing: bool
    all_tabs: bool = False


class CaptureUnavailable(Exception):
    """The programs that play cannot be known, or none can be recorded: one of KNOWN_REASONS, or STOP_CAPTURE."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


class Capture(Protocol):
    """The sound of one program. The session calls every method on the GUI thread, so none may
    wait for sound: `start` returns before the first block, `stop` ends the capture's process and
    thread and returns when both are gone, which must take well under a second.

    `on_pcm(block)` gets 16 bit little-endian PCM, interleaved, as soon as it is there (blocks of
    about 0.1 s, never more than GAP_S). A block may end inside a frame. Only sound whose source is
    confirmed may be handed over; what is not confirmed is thrown away in the capture.

    `on_event(kind, detail=None)` gets a CaptureEvents kind. STARTED comes before the first block.
    A code is a short lower-case word (`a-z0-9_`): anything else is not logged, since it could be a
    title. ERROR also means: a source that should always send has been quiet for too long, as the
    Windows helper after 5 s.

    Both are called on the capture's thread, one call at a time, and return quickly. A capture may
    be started again after `stop`. What an earlier start still sends is ignored.

    `list_sources()` is not for the session. program_recording asks it on a thread of its own, at any
    moment, also while the other two run, and it may take its time: the programs that play sound now or
    did a moment ago, WhisperNib left out, in an order that does not change by itself. CaptureUnavailable
    when they cannot be known: an empty list says that no program plays. A capture that keeps something
    running for the list has `stop_listing()` too: called on that thread when nobody looks any more.
    """

    def list_sources(self) -> list[AudioSource]: ...

    def start(self, source, on_pcm, on_event) -> None: ...

    def stop(self) -> None: ...


class SessionState(NamedTuple):
    phase: str = STARTING
    elapsed_s: float = 0.0              # by the clock while recording, then the length of the sound
    bytes: int = 0
    level_dbfs: float = NO_LEVEL_DBFS   # of the last block
    # Speech recorded but not transcribed (live text only). Not exact: it stands still while a request
    # runs, which can take a minute on a slow engine.
    lag_s: float = 0.0
    silent_since_s: float = None        # the place in the recording where the silence began
    source_gone: bool = False
    engine_notice: str = ''             # as queue.engineNotice (live text only)
    stop_reason: str = None


# -- the threads that make the file ---------------------------------------------------------------

def _level_dbfs(samples):
    if not len(samples):
        return NO_LEVEL_DBFS
    wide = samples.astype(np.float64)
    power = float(np.dot(wide, wide)) / len(wide) / (32768.0 * 32768.0)
    return max(NO_LEVEL_DBFS, 10.0 * np.log10(power)) if power else NO_LEVEL_DBFS


class _Sink:
    """The sound file of a session, its clock and its level. No Qt but the relay.

    The place of a block in the file is its place in time. While a source sends, its own clock
    counts: blocks are joined as they come. After a pause the file is filled with silence up to the
    time at which the block began, counted from the start of the recording, so errors do not add up.

    A gap between two blocks is a pause of the source, or the capture's thread was held up and hands
    over everything late. The first block does not tell which. Late sound comes faster than real time,
    so blocks are held back after a gap: until they have filled it (late: no silence), or for HOLD_S
    (a pause: the silence that is missing goes before them). A held block is lost only when the program
    is killed. After HOLD_UP_S without a block the clock thread writes the silence, HOLD_UP_S behind
    the clock. Sound that is held up for longer is therefore late in the file by what is above
    HOLD_UP_S, until the next pause, which is made shorter by as much.
    """

    def __init__(self, open_writer, relay, clock):
        self._open_writer, self._relay, self._clock = open_writer, relay, clock
        self._lock = threading.Lock()
        self._writer = None
        self._run = 0               # which start of the capture may speak
        self._accepting = False     # this run has started, and nothing has ended the recording
        self._rest = b''            # the start of a frame whose rest has not come yet
        self._origin = 0.0          # the time of the first frame
        self._heard = 0.0           # when the last block came
        self._seen = 0.0            # when any thread was here last
        self._held = []             # blocks after a gap, in order
        self._held_frames = 0
        self._hold_until = 0.0
        # How far the file was behind the clock at the last blocks. The least of them is the normal
        # state: one block may have come late.
        self._behind = collections.deque([0.0], maxlen=10)
        self.level = NO_LEVEL_DBFS
        self.silent_since = None
        self.closed = threading.Event()

    # -- the GUI thread --------------------------------------------------------------------

    def new_run(self):
        """(on_pcm, on_event) for the next start of the capture; those of the last one are dead."""
        with self._lock:
            self._run += 1
            self._accepting = False
            self._rest = b''
            return (functools.partial(self.pcm, self._run),
                    functools.partial(self.event, self._run))

    def close(self):
        """Nothing is written any more; the file has its true length. May be called again."""
        with self._lock:
            now = self._clock()
            self._release()
            if self._accepting and now - self._heard > GAP_S:
                self._silence(self._missing(now))
            self._run += 1
            self._accepting = False
            if self._writer is not None:
                self._writer.close()
            self.closed.set()

    @property
    def seconds(self):
        return self._writer.seconds if self._writer is not None else 0.0

    @property
    def bytes(self):
        writer = self._writer
        return writer.frames * writer.channels * 2 if writer is not None else 0

    @property
    def elapsed(self):
        """By the clock: the file itself is a moment behind it while the source is silent."""
        if self._writer is None or self.closed.is_set():
            return self.seconds
        return max(self.seconds, self._clock() - self._origin)

    # -- the capture's thread --------------------------------------------------------------

    def event(self, run, kind, detail=None):
        with self._lock:
            if run != self._run:
                return
            if kind == CaptureEvents.STARTED:
                reason = self._started(detail)
                if reason:
                    self._accepting = False
                    self._relay.send('ended', reason)
                    return
            elif kind in (CaptureEvents.VIOLATION, CaptureEvents.ERROR,
                          CaptureEvents.TARGET_EXITED):
                if kind == CaptureEvents.VIOLATION:
                    self._drop()
                self._release()
                self._accepting = False         # here and now, not when the GUI thread has time
        self._relay.send('event', run, kind, detail)

    def _started(self, audio_format):
        now = self._clock()
        try:
            rate, channels = audio_format
            if self._writer is None:
                self._writer = self._open_writer(rate, channels)
                self._origin = self._heard = self._seen = now
            elif (rate, channels) != (self._writer.rate, self._writer.channels):
                return STOP_FORMAT
        except (TypeError, ValueError):
            return STOP_FORMAT
        except session_audio.SessionAudioError:
            return STOP_FILE
        self._accepting = True
        return None

    def pcm(self, run, block):
        with self._lock:
            if run != self._run or not self._accepting:
                return
            now = self._clock()
            self._look(now)
            frame = 2 * self._writer.channels
            data = self._rest + block
            whole = len(data) // frame * frame
            # The rest is kept here and not in the writer, which drops it when silence is written.
            self._rest = data[whole:]
            if not whole:
                return
            gap = now - self._heard > GAP_S
            self._heard = now
            self._held.append(data[:whole])
            self._held_frames += whole // frame
            if len(self._held) == 1:
                self._hold_until = now + HOLD_S
                if not gap and self._missing(now) <= MAX_BEHIND_S:
                    self._append_held()         # the normal case: nothing to find out
                    return
            if self._is_late() or now >= self._hold_until:
                self._release()

    # -- the clock thread ------------------------------------------------------------------

    def fill(self):
        """Silence for a source that sends nothing, and the end of a hold that no block ends."""
        with self._lock:
            now = self._clock()
            self._look(now)
            if self._held:
                if now >= self._hold_until:
                    self._release()
            elif self._accepting and now - self._heard > GAP_S:
                self._measure(NO_LEVEL_DBFS)
                if now - self._heard > HOLD_UP_S:
                    self._silence(self._missing(now) - HOLD_UP_S)

    # -- with the lock held ------------------------------------------------------------------

    def _look(self, now):
        if now - self._seen > SLEEP_S:          # nothing was recorded, so there is no time to fill
            self._release()
            self._origin += now - self._seen
            self._heard = now
        self._seen = now

    def _missing(self, now):
        """Seconds between the end of the sound that is here and `now`; less than 0: it is ahead."""
        return (now - self._origin - self._writer.seconds
                - self._held_frames / self._writer.rate)

    def _is_late(self):
        """Whether the held blocks have filled the gap, up to the state before it."""
        missing = self._missing(self._heard)
        return missing <= min(self._behind) + CAUGHT_UP_S and missing <= MAX_BEHIND_S

    def _release(self):
        """End the hold: the silence that is missing, if it was a pause, then the held blocks."""
        if self._held:
            if not self._is_late():
                # Counted at the last block, not now: the source can have paused again since.
                self._silence(self._missing(self._heard))
            self._append_held()

    def _append_held(self):
        for data in self._held:
            if self._accepting:
                self._measure(_level_dbfs(np.frombuffer(data, '<i2')))     # before the file grows
                self._write(self._writer.append, data)
        self._drop()
        self._behind.append(self._missing(self._heard))

    def _drop(self):
        self._held.clear()
        self._held_frames = 0

    def _silence(self, seconds):
        if seconds > 0 and self._accepting:
            self._write(self._writer.append_silence, round(seconds * self._writer.rate))

    def _write(self, write, what):
        try:
            reason = write(what)
        except session_audio.SessionAudioError:
            reason = STOP_FILE
        if reason:
            self._accepting = False
            self._relay.send('ended', reason)

    def _measure(self, level):
        self.level = level
        if level > QUIET_DBFS:
            self.silent_since = None
        elif self.silent_since is None:
            self.silent_since = self._writer.seconds


def _keep_time(sink, every_s):
    """The body of the clock thread."""
    while not sink.closed.wait(every_s):
        sink.fill()


# -- the text thread ----------------------------------------------------------------------------

class _Emitter:
    def __init__(self, relay, name):
        self._relay, self._name = relay, name

    def emit(self, *args):
        self._relay.send(self._name, *args)


class _Reports:
    """The signals of live_job.LiveEvents, sent through the relay: so the job reports nothing while
    the program exits (#183), which a QObject of its own could not promise."""

    def __init__(self, relay):
        for name in ('waiting', 'engineChanged', 'sentence', 'reviewed', 'lag', 'finished'):
            setattr(self, name, _Emitter(relay, name))


def _read_span(path, start, end):
    """The 16 kHz samples start..end of a recording that may still grow. The file is open only
    inside this call: Windows removes no open file."""
    reader = session_audio.GrowingReader(path, start_at=start)
    try:
        sound = reader.read(end - start)
        if len(sound) < end - start:            # the last samples come when the file is closed
            sound = np.concatenate((sound, reader.finish()))[:end - start]
        return sound
    finally:
        reader.close()


def run_text(path, relay, low_priority, kwargs):
    """The body of a thread that runs live_job.run_live_job(**kwargs) on the recording `path`, also
    for the queue, which continues one. Each signal of LiveEvents comes as `relay.send(name, ...)`."""
    reports = _Reports(relay)
    try:
        if low_priority:
            priority.lower_current_thread()     # from inside the thread: it is per-thread
        live_job.run_live_job(session_audio.GrowingReader(path), events=reports,
                              read_span=functools.partial(_read_span, path), **kwargs)
    except BaseException as e:      # run_live_job reports its own failures; this is a bug net
        reports.finished.emit(store.FAILED, failure.Stored(type(e).__name__, e))


# -- the owner ----------------------------------------------------------------------------------

class LiveSession(QObject):
    """One recording. GUI thread only. `start()` once, then `stop()`; `interrupt()` when the
    program exits. Call one of the two before the session is deleted.

    Args:
        store, capture: a TranscriptStore and a `Capture`.
        source: what `capture.start` gets, the `key` of an AudioSource.
        name: the name of the transcript.
        queue: the TranscriptQueue that makes the text; without one the transcript stays
            INTERRUPTED, and `resume` continues it.
        live_text: make the text while recording. Then `engine`, `unavailable`, `transcribe` and
            `gate` are those of job.run_job, and `keeper` a recording_files.FlacKeeper (the text
            that the queue makes is followed by the queue's own keeper).
        second_pass: correct the live text in whole windows.
        context_window: returns the window of the model in seconds or raises ContextWindowError;
            then, or without it, there is no second pass and no catching up in whole windows.
        max_s: the longest recording in seconds; None: until something else ends it.
        engine_info: the (model, backend) labels of the transcript.
        low_priority: whether the text thread runs at low CPU priority.
        open_writer: makes the sound file, as session_audio.SessionWriter.
    """

    changed = Signal()                  # state() has something new
    finished = Signal(str, str)         # transcript id, the status it ended with

    def __init__(self, transcript_store, capture, *, source=None, name, queue=None,
                 live_text=False, second_pass=False, max_s=MAX_SESSION_S, engine=None,
                 unavailable=None, engine_info=None, context_window=None, transcribe=None,
                 gate=None, keeper=None, low_priority=None,
                 open_writer=session_audio.SessionWriter, clock=time.monotonic,
                 clock_every_s=CLOCK_EVERY_S, log=None, parent=None):
        super().__init__(parent)
        if live_text and (engine is None or unavailable is None):
            raise ValueError('live text needs an engine')
        self._store, self._capture, self._source = transcript_store, capture, source
        self._name, self._queue, self._keeper = name, queue, keeper
        self._live_text, self._wants_second_pass = live_text, second_pass
        self._max_s = max_s
        self._engine, self._unavailable = engine, unavailable
        self._engine_info = engine_info or (lambda: ('', 'whisper.cpp'))
        self._context_window = context_window
        self._transcribe, self._gate = transcribe, gate
        self._low_priority = low_priority or (lambda: True)
        self._open_writer, self._clock, self._clock_every_s = open_writer, clock, clock_every_s
        self._log = log or _console

        self.tid = None
        self._phase = STARTING
        self._sink = None
        self._run = 0
        self._start_by = None           # until when the capture has to start
        self._started_at = None         # when the one that runs did
        self._restarted = False
        self._source_gone = False
        self._stop_reason = None
        self._has_sound = False
        self._quitting = False
        self._reviewing = False         # the live job has a second pass
        self._text_running = False
        self._text_status = None        # how the live job ended
        self._cancel_text = threading.Event()
        self._lag, self._notice = 0.0, ''
        self._relay = WorkerRelay()
        # Queued also from the GUI thread: a capture may report inside its own start().
        self._relay.ready.connect(self._from_worker, Qt.ConnectionType.QueuedConnection)
        self._timer = QTimer(self)
        self._timer.setInterval(TICK_MS)
        self._timer.timeout.connect(self._tick)

    # -- for the window --------------------------------------------------------------------

    def start(self):
        """Begin; returns the id of the new transcript. OSError when its folder cannot be made. A
        capture that does not start ends the session, with `finished`."""
        gui_thread.assert_gui_thread('LiveSession.start')
        if self.tid is not None:
            raise RuntimeError('a session records once')
        self.tid = self._store.create_recording(self._name, *self._engine_info()).id
        path = os.path.join(self._store.folder(self.tid), AUDIO_NAME)
        self._sink = _Sink(functools.partial(self._open_writer, path, max_s=self._max_s),
                           self._relay, self._clock)
        threading.Thread(target=_keep_time, args=(self._sink, self._clock_every_s),
                         name='recording-clock', daemon=True).start()
        self._timer.start()
        self._start_capture()
        return self.tid

    def stop(self):
        """End the recording; what is recorded gets its text. No effect after the end."""
        gui_thread.assert_gui_thread('LiveSession.stop')
        self._end(STOP_USER)

    def interrupt(self):
        """The program exits: end the recording and start no more text. The transcript becomes
        INTERRUPTED, `queue.resume` continues it. `active()` is False once the live job, if there
        is one, has reported. Text that the queue makes already is `queue.cancel_all`'s."""
        gui_thread.assert_gui_thread('LiveSession.interrupt')
        self._quitting = True
        if self._text_running:
            self._cancel_text.set()
        self._end(STOP_QUIT)

    def recording(self):
        """Whether sound is being recorded, or is about to be."""
        return self.tid is not None and self._phase in (STARTING, RECORDING)

    def active(self):
        """Whether this session still has something to do."""
        return self.tid is not None and self._phase != FINISHED

    def state(self):
        sink = self._sink
        if sink is None:
            return SessionState()
        recording = self._phase == RECORDING
        return SessionState(
            phase=self._phase, elapsed_s=sink.elapsed, bytes=sink.bytes,
            level_dbfs=sink.level if recording else NO_LEVEL_DBFS, lag_s=self._lag,
            silent_since_s=sink.silent_since if recording else None,
            source_gone=recording and self._source_gone, engine_notice=self._notice,
            stop_reason=self._stop_reason)

    # -- the capture -----------------------------------------------------------------------

    def _start_capture(self):
        self._run += 1
        self._start_by, self._started_at = self._clock() + START_TIMEOUT_S, None
        on_pcm, on_event = self._sink.new_run()
        try:
            self._capture.start(self._source, on_pcm, on_event)
        except Exception as e:
            self._log(f'recording: the capture did not start: {type(e).__name__}')
            # queued: start() returns the id before anybody hears of the end
            self._relay.send('event', self._run, CaptureEvents.ERROR, 'start_failed')

    def _stop_capture(self):
        try:
            self._capture.stop()
        except Exception as e:
            self._log(f'recording: the capture did not stop: {type(e).__name__}')

    def _capture_failed(self, code):
        self._log(f'recording: capture error={_code(code)} again={self._restarted}')
        ran_well = (self._started_at is not None
                    and self._clock() - self._started_at >= RESTART_AGAIN_S)
        # (a second try cannot help where the system or a virus scanner says no, and after the system asked for
        # the end it would be in the way again)
        if self._restarted and not ran_well or code in (STOP_UNSUPPORTED, STOP_BLOCKED, ASKED_TO_END):
            self._end(code if code in KNOWN_REASONS else STOP_CAPTURE)
            return
        self._restarted = True
        self._stop_capture()
        self._start_capture()

    @Slot()
    def _tick(self):
        if not self.recording():
            return
        if self._transcript() is None:
            self._end(STOP_DELETED)
        elif self._start_by is not None and self._clock() > self._start_by:
            self._capture_failed('start_timeout')
        self.changed.emit()

    # -- what the threads report --------------------------------------------------------------

    @Slot(object)
    def _from_worker(self, message):
        name, args = message
        getattr(self, f'_on_{name}')(*args)

    def _on_event(self, run, kind, detail):
        if not self.recording():
            return
        if kind == CaptureEvents.VIOLATION:
            self._log(f'recording: violation={_code(detail)}')
            self._end(STOP_VIOLATION)
        elif kind == CaptureEvents.TARGET_EXITED:
            self._end(STOP_TARGET)
        elif run != self._run:
            return                              # of a capture that was stopped since
        elif kind == CaptureEvents.STARTED:
            self._on_started(detail)
        elif kind == CaptureEvents.ERROR:
            self._capture_failed(detail)
        elif kind in (CaptureEvents.SOURCE_GONE, CaptureEvents.SOURCE_BACK):
            self._source_gone = kind == CaptureEvents.SOURCE_GONE
        self.changed.emit()

    def _on_started(self, audio_format):
        self._start_by, self._started_at = None, self._clock()
        self._source_gone = False
        if self._phase == RECORDING or self._transcript() is None:
            return
        self._phase = RECORDING
        rate, channels = audio_format
        self._log(f'recording: started rate={rate} channels={channels} live={self._live_text}')
        # Now and not at the end only: a line can be played while the recording goes on.
        self._store.set_audio(self.tid, AUDIO_NAME, None)
        if self._live_text:
            self._store.mark_live_text(self.tid)
            self._start_text()

    def _on_ended(self, reason):
        self._end(reason)

    # -- the end -----------------------------------------------------------------------------

    def _end(self, reason):
        if not self.recording():
            return
        self._phase = TEXT
        self._stop_reason = reason
        self._timer.stop()
        self._stop_capture()
        self._sink.close()
        seconds = self._sink.seconds
        self._has_sound = seconds > 0
        self._log(f'recording: ended reason={reason} seconds={seconds:.1f}')
        if self._has_sound and self._transcript() is not None:
            self._store.set_audio(self.tid, AUDIO_NAME, seconds)
        if not self._text_running:
            self._settle()
        elif self._quitting or not self._has_sound or self._transcript() is None:
            self._cancel_text.set()             # _settle() when the job has reported
        else:
            self._store.set_status(self.tid, store.RUNNING)
        self.changed.emit()

    def _settle(self):
        """The sound has ended and no live job runs: decide what becomes of the text."""
        if self._transcript() is None:
            self._finish(store.CANCELLED)
        elif not self._has_sound:
            wanted = self._stop_reason in (STOP_USER, STOP_QUIT)
            status = store.CANCELLED if wanted else store.FAILED
            self._store.set_status(self.tid, status, None if wanted else self._stop_reason)
            self._store.delete_audio(self.tid)          # a header without sound
            if status == store.FAILED:
                error_log.report_transcript(self._stop_reason)     # 診斷's list (#271)
            self._finish(status)
        elif self._text_status == store.DONE:
            self._store.set_status(self.tid, store.DONE)
            if self._keeper is not None:
                self._keeper.keep(self.tid)
            self._finish(store.DONE)
        elif self._quitting or self._queue is None:
            self._store.set_status(self.tid, store.INTERRUPTED)
            self._finish(store.INTERRUPTED)
        else:
            # Also after a live job that failed: the queue goes on after its last sentence.
            self._queue.jobFinished.connect(self._on_queue_finished)
            if not self._queue.add_recording(self.tid):
                self._queue.jobFinished.disconnect(self._on_queue_finished)
                self._store.set_status(self.tid, store.INTERRUPTED)
                self._finish(store.INTERRUPTED)

    @Slot(str, str)
    def _on_queue_finished(self, tid, status):
        if tid == self.tid and self._phase != FINISHED:
            self._queue.jobFinished.disconnect(self._on_queue_finished)
            self._finish(status)

    def _finish(self, status):
        self._phase = FINISHED
        self.changed.emit()
        self.finished.emit(self.tid, status)

    def _transcript(self):
        """The transcript, None when it was deleted."""
        try:
            return self._store.load(self.tid)
        except (KeyError, OSError, ValueError):
            return None

    # -- text while recording ------------------------------------------------------------------

    def _start_text(self):
        window_s = None
        if self._context_window is not None:
            try:
                window_s = self._context_window()
            except ContextWindowError:          # its text could carry a path
                self._log('recording: the window of the model is unknown: no second pass')
        second = None
        if self._wants_second_pass and window_s is not None:
            from whispernib.transcripts.second_pass import SecondPass
            second = SecondPass(window_s)
        self._reviewing = second is not None
        self._text_running = True
        path = os.path.join(self._store.folder(self.tid), AUDIO_NAME)
        kwargs = dict(recording_ended=self._sink.closed.is_set, engine=self._engine,
                      unavailable=self._unavailable, cancelled=self._cancel_text.is_set,
                      transcribe=self._transcribe, gate=self._gate, context_window_s=window_s,
                      second_pass=second, log=self._log)
        threading.Thread(target=run_text,
                         args=(path, self._relay, bool(self._low_priority()), kwargs),
                         name='recording-text', daemon=True).start()

    def _on_sentence(self, cues, processed_s, span):
        if self._text_running and self._transcript() is not None:
            self._store.append_cues(self.tid, cues, processed_s,
                                    sentence=span if self._reviewing else None)

    def _on_reviewed(self, texts, reviewed_s):
        if self._text_running and self._transcript() is not None:
            self._store.review(self.tid, texts, reviewed_s)

    def _on_lag(self, seconds):
        self._lag = seconds
        self.changed.emit()

    def _on_waiting(self, reason):
        self._notice = reason
        self.changed.emit()

    def _on_engineChanged(self):
        self._on_waiting('changed')

    def _on_finished(self, status, error):
        if not self._text_running:
            return
        self._text_running = False
        self._text_status = status
        self._lag, self._notice = 0.0, ''
        if self.recording():                    # it failed: the sound goes on, the queue does the rest
            self._log('recording: the live text ended before the recording')
            self.changed.emit()
        else:
            self._settle()


def _console(line):
    from whispernib.utils import ConfigManager
    ConfigManager.console_print(line)


def _code(detail):
    """An error code for the log. Anything that is not one could be a title: it is not logged."""
    return detail if isinstance(detail, str) and re.fullmatch('[a-z0-9_]{1,40}', detail) else 'unknown'
