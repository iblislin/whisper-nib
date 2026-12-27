# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The offline transcriber's file queue (#14, plan Task 8): the GUI-thread owner of the jobs.

Files are transcribed one at a time, first in first out, each by `job.run_job` on its own
thread. This object lives on the GUI thread and is the ONLY caller of the store's writes for a
job: the worker reports through `JobEvents`, whose signals arrive here queued, and every
`append_cues` / `set_status` happens in those slots. A user's edit of cue 3 (GUI thread, through
the store) and the arrival of cue 40 are therefore two mutations of one in-memory transcript,
never two writers.

What a finished job becomes in the store:

    done            the whole file was transcribed
    failed          the decode or the engine failed; `error` says why, the finished cues stay.
                    `resume` continues it when that can pass (failure.can_continue, #271)
    cancelled       the user cancelled this file (`cancel`), or deleted its transcript: then
                    nothing is written, and only `jobFinished` says so
    interrupted     the app is exiting (`cancel_all`), or the app died: `resume` continues it
                    after the last finished sentence (`processed_s`)

A recording (#216) that has ended is a job like a file: `add_recording` queues the transcript that
`live_session.LiveSession` made. When its text has ended (not when it is interrupted: the rest still
reads the sound) `keeper.keep(id)` turns the sound into a FLAC.

A recording whose text began while it ran (`live_text`, #218) is continued by the live job on the
closed file: the same cuts as before, and with a second pass the sentences that still wait for it get
it. What nobody will review any more is not left waiting in a transcript that is done: `pending` is
then emptied, with a line in the log.

`engineNotice(str)` carries what the status line should say, as a code (the window translates):
a `job.JobEvents.waiting` reason (`api`, `no_model`, `reloading`, `error`), `'changed'` when a
later sentence is using another engine than the earlier ones, and `''` to clear.
"""
import collections
import threading
import time

from PySide6.QtCore import QObject, Signal, Slot

from whispernib import error_log
from whispernib.transcripts import failure
from whispernib.transcripts import job as job_module
from whispernib.transcripts import priority
from whispernib.transcripts import store
from whispernib.transcripts.context_window import ContextWindowError
from whispernib.ui.widgets.worker_relay import WorkerRelay

CHANGED = 'changed'
ETA_WINDOW_S = 60.0         # the remaining time is estimated from the last minute of transcribing


class _Entry:
    def __init__(self, tid, resume_after_s=0.0, recording=False):
        self.tid = tid
        self.resume_after_s = resume_after_s
        self.recording = recording

# The reasons of transcripts.job that do not end by themselves: the user has to do something.
AWAY = ('api', 'no_model', 'error')


def _always():
    return True


def _log(line):
    from whispernib.utils import ConfigManager
    ConfigManager.console_print(line)


class _Running:
    """The job on its thread: what the slots need to know about it."""

    def __init__(self, entry, events):
        self.entry = entry
        self.events = events
        self.cancel = threading.Event()
        self.reviewing = False          # a live job with a second pass
        self.stop_kind = None           # store.CANCELLED or store.INTERRUPTED, once asked to stop
        self.phase = ''
        self.waits_for = ''             # why it has no engine (transcripts.job), '' when it has one
        self.processed_s = 0.0
        self.total_s = 0.0
        self.samples = collections.deque()      # (monotonic time, processed_s) while transcribing


class TranscriptQueue(QObject):
    """GUI thread only. `engine()` / `unavailable()` are the callables run_job takes;
    `engine_info()` gives the (model, backend) labels recorded on a new transcript; `ffmpeg` is
    a path or a callable returning one (looked up when a job starts); `low_priority()` says
    whether the job's thread and FFmpeg run at low CPU priority (#79; asked when a job starts,
    default: yes); `transcribe`, `gate` and `runner` default to transcription.transcribe_timed,
    engine_gate.GATE and job.run_job; `keeper` (recording_files.FlacKeeper) keeps the sound of a
    recording, None: the WAV stays.

    `second_pass()` says whether the settings want the second pass for live text that is continued
    here (asked when a job starts; None: no). `context_window()` returns the window of the model in
    seconds or raises ContextWindowError."""

    queueChanged = Signal()
    jobProgress = Signal(str, float, float)     # transcript id, processed_s, total_s
    jobFinished = Signal(str, str)              # transcript id, the store status it ended as
    engineNotice = Signal(str)

    def __init__(self, transcript_store, *, ffmpeg, engine, unavailable, engine_info=None,
                 transcribe=None, gate=None, runner=None, low_priority=None, keeper=None,
                 second_pass=None, context_window=None,
                 monotonic=time.monotonic, parent=None):
        super().__init__(parent)
        self._store = transcript_store
        self._ffmpeg = ffmpeg
        self._engine = engine
        self._unavailable = unavailable
        self._engine_info = engine_info or (lambda: ('', 'whisper.cpp'))
        self._transcribe = transcribe
        self._gate = gate
        self._runner = runner or job_module.run_job
        self._low_priority = low_priority or (lambda: True)
        self._keeper = keeper
        self._second_pass = second_pass
        self._context_window = context_window
        self._monotonic = monotonic
        self._pending = collections.deque()
        self._current = None
        # At once: a job that waits for the engine reports nothing that could tell us.
        transcript_store.listChanged.connect(self._drop_deleted)

    # -- the queue ------------------------------------------------------------------------

    def add(self, paths):
        """Queue each file as a new transcript. Returns the new ids (a path that cannot be
        read is skipped: there is nothing to transcribe)."""
        ids = []
        for path in paths:
            model, backend = self._engine_info()
            try:
                transcript = self._store.create(path, None, model, backend)
            except OSError as e:
                print(f'transcripts: cannot queue {path!r}: {e}')
                continue
            self._pending.append(_Entry(transcript.id))
            ids.append(transcript.id)
        if ids:
            self.queueChanged.emit()
            self._pump()
            self._note_waiting()
        return ids

    def add_recording(self, tid):
        """Queue a recording whose sound file is closed, after the last sentence it has. Returns
        False for anything else, and for a recording without sound."""
        transcript = self._load(tid)
        if (transcript is None or transcript.kind != store.KIND_RECORDING
                or transcript.status not in (store.RECORDING, store.INTERRUPTED)
                or transcript.audio_removed or self._store.source_state(transcript) != 'ok'):
            return False
        return self._queue_again(transcript)

    def resume(self, tid):
        """Queue a transcript again, after the last sentence it finished. Returns False for one that
        cannot go on: failure.can_continue says which, also to the page."""
        transcript = self._load(tid)
        if transcript is None or not failure.can_continue(self._store, transcript):
            return False
        if self._keeper is not None and transcript.status == store.FAILED:
            # Its sound may be on the way to a FLAC: the WAV must not go while the job reads it.
            self._keeper.release(tid)
        if transcript.kind == store.KIND_RECORDING:
            name = self._store.find_sound(transcript)
            if name is None:
                return False
            if name != transcript.audio:        # nobody has told the store yet
                self._store.set_audio(tid, name, transcript.duration_s)
        return self._queue_again(transcript)

    def _load(self, tid):
        try:
            return self._store.load(tid)
        except (KeyError, OSError, ValueError):
            return None

    def _is_gone(self, tid):
        """Whether the transcript was deleted. Asked before a write, and never guessed from a write
        that failed: another fault must show."""
        try:
            self._store.head(tid)
        except KeyError:
            return True
        except (OSError, ValueError):       # it is there, and cannot be read
            pass
        return False

    @Slot()
    def _drop_deleted(self):
        """The list of the store changed: what was deleted leaves the queue. The running job stops
        as in `cancel`; the next one starts when it has reported."""
        gone = [entry for entry in self._pending if self._is_gone(entry.tid)]
        for entry in gone:                  # all of them before anybody hears of one
            self._pending.remove(entry)
        if self._current is not None and self._is_gone(self._current.entry.tid):
            self._current.cancel.set()
        for entry in gone:
            self.jobFinished.emit(entry.tid, store.CANCELLED)
        if gone:
            self.queueChanged.emit()

    def _queue_again(self, transcript):
        tid = transcript.id
        if self._known(tid):
            return False
        self._store.set_status(tid, store.QUEUED)
        self._pending.append(_Entry(tid, resume_after_s=transcript.processed_s,
                                    recording=transcript.kind == store.KIND_RECORDING))
        self.queueChanged.emit()
        self._pump()
        self._note_waiting()
        return True

    def cancel(self, tid):
        """Stop transcribing this file; the cues it has stay. Returns False when it is not
        queued or running."""
        if self._current is not None and self._current.entry.tid == tid:
            self._current.stop_kind = self._current.stop_kind or store.CANCELLED
            self._current.cancel.set()
            return True
        for entry in self._pending:
            if entry.tid == tid:
                self._pending.remove(entry)
                self._store.set_status(tid, store.CANCELLED)
                self._keep_sound(tid)
                self.jobFinished.emit(tid, store.CANCELLED)
                self.queueChanged.emit()
                return True
        return False

    def _keep_sound(self, tid):
        """The text of `tid` has ended, and its status says so: the keeper asks for that order."""
        if self._keeper is not None and self._store.head(tid).kind == store.KIND_RECORDING:
            self._keeper.keep(tid)

    def cancel_all(self):
        """The app is exiting: every queued file and the running one become INTERRUPTED (their
        finished cues stay, `resume` continues them). The running job stops asynchronously:
        `active()` is False once its thread has reported. Files that only waited for an engine
        stay noted as such (`go_on_from_before`)."""
        away = self._engine_is_away()
        waiting = list(self._pending)
        self._pending.clear()
        for entry in waiting:
            self._store.set_status(entry.tid, store.INTERRUPTED)
            if away:
                self._store.let_go_on(entry.tid)
            self.jobFinished.emit(entry.tid, store.INTERRUPTED)
        if self._current is not None:
            self._current.stop_kind = store.INTERRUPTED
            self._current.cancel.set()
        if waiting:
            self.queueChanged.emit()

    def active(self):
        return self._current is not None or bool(self._pending)

    def _engine_is_away(self):
        return self._current is not None and self._current.waits_for in AWAY

    def holds_an_update(self):
        """Whether an end of the program would cost work, so that an update has to wait and an exit
        has to ask: not while the files wait for an engine that does not come by itself, which can
        last for ever."""
        return self.active() and not self._engine_is_away()

    def _note_waiting(self):
        """Keep in each file's transcript whether it only waits for an engine (`goes_on`). Such a file
        goes on in the next program (`go_on_from_before`), however this one ends: an update, an exit,
        the end of a Windows session, a crash (#479, #495). One that is being transcribed when the
        program ends is the user's to continue."""
        if self._current is None:
            return
        away = self._engine_is_away()
        for tid in (self._current.entry.tid, *self.queued_ids()):
            if not self._is_gone(tid):
                self._store.let_go_on(tid, away)

    def go_on_from_before(self):
        """Queue the files that waited for an engine when the program ended, oldest first."""
        for head in reversed(self._store.list()):
            if head.goes_on and not self.resume(head.id):
                self._store.set_status(head.id, head.status, head.error)    # it says why; not again

    def queued_ids(self):
        return [entry.tid for entry in self._pending]

    def current_id(self):
        return self._current.entry.tid if self._current is not None else None

    def phase(self):
        """'decoding', 'transcribing' or '' (nothing is running)."""
        return self._current.phase if self._current is not None else ''

    def remaining_s(self):
        """Seconds left of the running job, from the audio seconds transcribed per wall second
        over the last ETA_WINDOW_S of the transcribing phase; None while there is no estimate."""
        running = self._current
        if running is None or running.phase != job_module.PHASE_TRANSCRIBING:
            return None
        if len(running.samples) < 2 or running.total_s <= 0:
            return None
        (t0, p0), (t1, p1) = running.samples[0], running.samples[-1]
        if t1 <= t0 or p1 <= p0:
            return None
        return max(0.0, (running.total_s - p1) / ((p1 - p0) / (t1 - t0)))

    # -- running a job --------------------------------------------------------------------

    def _known(self, tid):
        return (self._current is not None and self._current.entry.tid == tid
                or any(entry.tid == tid for entry in self._pending))

    def _pump(self):
        if self._current is None and self._pending:
            self._start(self._pending.popleft())

    def _start(self, entry):
        transcript = self._store.load(entry.tid)
        if (entry.resume_after_s > 0 and not entry.recording
                and self._store.source_state(transcript) != 'ok'):      # it can have waited for hours
            self._store.set_status(entry.tid, store.INTERRUPTED, failure.SOURCE_CHANGED)
            self.jobFinished.emit(entry.tid, store.INTERRUPTED)
            self.queueChanged.emit()
            self._pump()
            return
        self._store.set_status(entry.tid, store.RUNNING)
        # The live job cannot read a FLAC.
        if entry.recording and transcript.live_text and transcript.audio == 'audio.wav':
            self._start_live(entry, transcript)
            return
        # No parent, and nobody deletes it: the thread emits on it, so it lives until the thread
        # lets go, whatever happens to this queue (pyside-pitfalls rule 3, #134).
        events = job_module.JobEvents()
        events.phase.connect(self._on_phase)
        events.progress.connect(self._on_progress)
        events.waiting.connect(self._on_waiting)
        events.engineChanged.connect(self._on_engine_changed)
        events.cues.connect(self._on_cues)
        events.finished.connect(self._on_finished)
        running = _Running(entry, events)
        self._current = running
        ffmpeg = self._ffmpeg() if callable(self._ffmpeg) else self._ffmpeg
        low_priority = bool(self._low_priority())
        kwargs = dict(ffmpeg=ffmpeg, engine=self._engine, unavailable=self._unavailable,
                      transcribe=self._transcribe, gate=self._gate, events=events,
                      cancelled=running.cancel.is_set, resume_after_s=entry.resume_after_s,
                      low_priority=low_priority)
        if entry.recording and transcript.audio == 'audio.wav':
            kwargs['recording'] = True          # read where it is; a FLAC goes through FFmpeg
        threading.Thread(target=self._thread_main,
                         args=(self._runner, transcript.source_path, kwargs, events, low_priority),
                         name='transcript-job', daemon=True).start()
        self.queueChanged.emit()

    @staticmethod
    def _thread_main(runner, source_path, kwargs, events, low_priority):
        try:
            if low_priority:
                priority.lower_current_thread()     # from inside the thread: it is per-thread
            runner(source_path, **kwargs)
        except BaseException as e:      # run_job reports its own failures; this is a bug net
            events.finished.emit(store.FAILED, failure.error_of(e))

    # -- a recording whose text began while it ran --------------------------------------------

    def _start_live(self, entry, transcript):
        """Continue both passes where they stopped, on the closed file."""
        from whispernib.transcripts import live_session
        from whispernib.transcripts.second_pass import SecondPass
        second = None
        if (self._second_pass is not None and self._second_pass()
                and self._context_window is not None):
            try:
                second = SecondPass(self._context_window())
            except ContextWindowError:          # its text could carry a path
                _log('transcripts: the window of the model is unknown: no second pass')
        # The recognised text of the lines that wait, and of the line before each as its context.
        lines = {i for _start, _end, first, last in transcript.pending
                 for i in range(max(0, first - 1), last)}
        relay = WorkerRelay()
        relay.ready.connect(self._on_live)
        running = self._current = _Running(entry, relay)
        running.reviewing = second is not None
        running.phase = job_module.PHASE_TRANSCRIBING
        # Without `context_window_s` the job does not catch up in whole windows: nobody waits for the
        # text line by line now, and the lines are those that the recording would have had.
        kwargs = dict(recording_ended=_always, engine=self._engine, unavailable=self._unavailable,
                      cancelled=running.cancel.is_set, transcribe=self._transcribe, gate=self._gate,
                      resume_after_s=entry.resume_after_s, second_pass=second,
                      pending=[tuple(sentence) for sentence in transcript.pending],
                      texts={i: transcript.cues[i].recognized for i in lines},
                      cue_count=len(transcript.cues))
        threading.Thread(target=live_session.run_text,
                         args=(transcript.source_path, relay, bool(self._low_priority()), kwargs),
                         name='transcript-job', daemon=True).start()
        self.queueChanged.emit()

    @Slot(object)
    def _on_live(self, message):
        """A signal of live_job.LiveEvents, by name."""
        name, args = message
        running = self._current
        if running is None:
            return
        tid = running.entry.tid
        if name in ('sentence', 'reviewed') and self._is_gone(tid):
            return
        if name == 'sentence':
            cues, processed_s, span = args
            self._store.append_cues(tid, cues, processed_s,
                                    sentence=span if running.reviewing else None)
            self._on_progress(processed_s, self._store.load(tid).duration_s or 0.0)
        elif name == 'reviewed':
            self._store.review(tid, *args)
        elif name == 'waiting':
            self._on_waiting(*args)
        elif name == 'engineChanged':
            self._on_engine_changed()
        elif name == 'finished':
            self._on_finished(*args)

    def _drop_pending(self, tid):
        """The transcript is done: no job comes that would review what still waits."""
        pending = self._store.load(tid).pending
        if pending:
            _log(f'transcripts: no second pass for {len(pending)} sentence(s)')
            self._store.review(tid, {}, pending[-1][1])

    # -- the job's events, on the GUI thread -----------------------------------------------

    @Slot(str)
    def _on_phase(self, phase):
        if self._current is not None:
            self._current.phase = phase
            self._current.samples.clear()

    @Slot(float, float)
    def _on_progress(self, processed_s, total_s):
        running = self._current
        if running is None or self._is_gone(running.entry.tid):
            return
        running.processed_s, running.total_s = processed_s, total_s
        if running.phase == job_module.PHASE_DECODING:
            self._record_duration(running.entry.tid, total_s)
        if running.phase == job_module.PHASE_TRANSCRIBING:
            now = self._monotonic()
            running.samples.append((now, processed_s))
            while len(running.samples) > 2 and running.samples[0][0] < now - ETA_WINDOW_S:
                running.samples.popleft()
        self.jobProgress.emit(running.entry.tid, processed_s, total_s)

    def _record_duration(self, tid, total_s):
        """The length of the file, known once the job has probed it (a transcript is created
        before that, so the GUI thread never waits for FFmpeg). `relocate` needs it."""
        transcript = self._store.load(tid)
        if transcript.duration_s is None and total_s > 0:
            transcript.duration_s = total_s
            self._store.set_status(tid, store.RUNNING, transcript.error)   # writes it out

    @Slot(str)
    def _on_waiting(self, reason):
        if self._current is not None:
            self._current.waits_for = reason
            self._note_waiting()
        self.engineNotice.emit(reason)

    @Slot()
    def _on_engine_changed(self):
        self.engineNotice.emit(CHANGED)

    @Slot(object, float)
    def _on_cues(self, cues, processed_s):
        if self._current is not None and not self._is_gone(self._current.entry.tid):
            self._store.append_cues(self._current.entry.tid, cues, processed_s)

    @Slot(str, object)
    def _on_finished(self, status, error):
        running = self._current
        if running is None:
            return
        tid = running.entry.tid
        final = status
        if status == store.CANCELLED and running.stop_kind is not None:
            final = running.stop_kind
        gone = self._is_gone(tid)
        if gone:
            final = store.CANCELLED
        else:
            if final == store.DONE and running.entry.recording:
                self._drop_pending(tid)
            # the store gets the text alone: the traceback is for the list
            self._store.set_status(tid, final, None if error is None else str(error))
            if final == store.INTERRUPTED and running.waits_for in AWAY:
                self._store.let_go_on(tid)      # stopped by the program's end while it waited
            if final == store.FAILED:
                error_log.report_transcript(error)     # 診斷's list (#271); main.py notifies
        # This job has nothing more to say: a late emit must not reach the next one. Not
        # deleteLater(): the thread may still be inside the emit that brought us here (#134).
        running.events.blockSignals(True)
        self._current = None
        if final != store.INTERRUPTED and not gone:
            self._keep_sound(tid)
        self.engineNotice.emit('')
        self.jobFinished.emit(tid, final)
        self.queueChanged.emit()
        self._pump()
