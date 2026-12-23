# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The job of a recording that is still running (#218, design 8.2 and 9): follow the growing sound
file, send every finished sentence to the engine, report timed cues.

`run_live_job` is the body of the worker thread. As in `job.run_job` it only reports, through
`LiveEvents`: the owner on the GUI thread is the only writer of the transcript.

The sound file is the queue. The job reads on to the end of the recorded sound to find the
sentences and to know how far it is behind, but it keeps only their start and end; the sound of
the one request that it sends comes from the file (`read_span`). So an engine that is slower than
the sound costs time, never sound or memory.

What goes to the engine next:

1. the oldest sentence of the first pass. When more speech waits than one context window holds,
   the oldest sentences go together as one window (catch-up), with the engine's own pieces as lines;
2. a window of the second pass, only while no sentence of the first pass waits. It gives up its
   place in front of the gate when a sentence arrives.

Both go through `EngineGate.recording`: after a dictation, before a file.
"""
import collections
import itertools
import os
import time
import traceback

from PySide6.QtCore import QObject, Signal

from whisperwriter import engine_gate
from whisperwriter.transcripts import failure, job, store
from whisperwriter.transcripts.segmenter import Span

SAMPLE_RATE = job.SAMPLE_RATE
READ_POLL_S = 0.2           # how long the job sleeps when the file holds nothing new
READ_SAMPLES = 10 * SAMPLE_RATE     # one read
READS_PER_TURN = 6          # then a sentence goes out first: a resumed job reads hours again
LAG_EVERY_S = 1.0           # `lag` is reported at most this often, but 0 always at once
CATCH_UP_MARGIN_S = 0.5     # kept free in a catch-up window, as second_pass.WINDOW_MARGIN_S


class LiveEvents(QObject):
    """What a live job reports, from the worker thread (see job.JobEvents). Give it no parent and
    delete it nowhere: the thread emits on it (pyside-pitfalls rule 3)."""

    waiting = Signal(str)                   # a reason from the docstring of job; '' = engine is back
    engineChanged = Signal()                # the engine in use is not the one of the last sentence
    sentence = Signal(object, float, object)    # list[TranscriptCue], processed_s, (start_s, end_s)
    reviewed = Signal(object, float)        # {cue index: text}, reviewed_s
    lag = Signal(float)                     # seconds of speech recorded but not transcribed
    finished = Signal(str, object)          # store.DONE / FAILED / CANCELLED, error text or None


def run_live_job(reader, *, recording_ended, engine, unavailable, events, cancelled,
                 transcribe=None, gate=None, segmenter=None, read_span=None, resume_after_s=0.0,
                 context_window_s=None, second_pass=None, pending=(), cue_count=0,
                 clock=time.monotonic, wait=None, catch_up=True, texts=None, log=None):
    """Transcribe a recording while it grows; always ends with one `finished`.

    Args:
        reader: a session_audio.GrowingReader at sample 0, also when the job resumes. The job
            closes it before `finished`, so that the owner may replace the file.
        recording_ended: true once the writer has closed the file.
        engine, unavailable, transcribe, gate: as in job.run_job.
        cancelled: polled wherever the job waits.
        segmenter: a live_segmenter.LiveSegmenter; the default starts at `resume_after_s`.
        read_span: `read_span(start, end)` returns the int16 sound of the 16 kHz samples
            start..end, counted as `reader` counts them. Required. It is only asked for sound
            that `reader` has returned.
        resume_after_s: `processed_s` of the last sentence of an earlier run; sentences that end
            at or before it are not sent again.
        context_window_s: the time window of the model; None: no catch-up.
        second_pass: a second_pass.SecondPass WITHOUT the pending sentences, or None: off.
        pending: the sentences of an earlier run that were not reviewed,
            [start_s, end_s, first_cue, end_cue]; the job adds them to `second_pass`.
        cue_count: the number of lines that the transcript has already.
        clock: monotonic seconds. wait: `wait(seconds, cancelled)`, a sleep that may end early.
        catch_up: whether a job far behind sends whole windows in the first pass.
        texts: {cue index: recognized text} of the lines of `pending`. A window with a line that
            is not in it keeps its first pass.
        log: gets one line for each error; never recognised text.
    """
    if log is None:
        from whisperwriter.utils import ConfigManager
        log = ConfigManager.console_print
    status, error = store.DONE, None
    try:
        if read_span is None:
            raise ValueError('run_live_job needs read_span')
        if transcribe is None:
            from whisperwriter import transcription
            transcribe = transcription.transcribe_timed
        start_at = round(resume_after_s * SAMPLE_RATE)      # int() can lose a sample: 1001 / 16000
        if segmenter is None:
            from whisperwriter.transcripts import live_segmenter
            segmenter = live_segmenter.LiveSegmenter(start_at=start_at)
        _LiveJob(reader, recording_ended=recording_ended, events=events, cancelled=cancelled,
                 segmenter=segmenter, read_span=read_span, start_at=start_at,
                 window_s=context_window_s if catch_up else None, second_pass=second_pass,
                 pending=pending, texts=texts or {}, cue_count=cue_count, clock=clock,
                 wait=wait or job._wait, log=log, gate=gate or engine_gate.GATE,
                 engine=engine, unavailable=unavailable, transcribe=transcribe).run()
    except job._Cancelled:
        status = store.CANCELLED
    except Exception as e:
        _log_error(log, 'job failed', e)
        status, error = store.FAILED, failure.error_of(e)
    finally:
        try:
            reader.close()
        except OSError:
            pass
        events.finished.emit(status, error)


def _log_error(log, what, error):
    """The kind and the place of an error, not its message: that could hold recognised text."""
    frames = traceback.extract_tb(error.__traceback__)
    place = f' at {os.path.basename(frames[-1].filename)}:{frames[-1].lineno}' if frames else ''
    log(f'transcripts: live {what}: {type(error).__name__}{place}')


class _LiveJob:
    def __init__(self, reader, *, recording_ended, events, cancelled, segmenter, read_span,
                 start_at, window_s, second_pass, pending, texts, cue_count, clock, wait, log,
                 gate, engine, unavailable, transcribe):
        self._reader = reader
        self._recording_ended = recording_ended
        self._events = events
        self._cancelled = cancelled
        self._segmenter = segmenter
        self._read_span = read_span
        self._start_at = start_at
        self._window = None if window_s is None else int(window_s * SAMPLE_RATE)
        self._clock = clock
        self._wait = wait
        self._log = log
        self._sender = job.SentenceSender(enter=gate.recording, engine=engine,
                                          unavailable=unavailable, transcribe=transcribe,
                                          events=events, now=clock, wait=wait)
        self._queue = collections.deque()   # the spans not transcribed yet, the one in work first
        self._queued = 0                    # their length in samples: the lag
        self._lag_shown = None
        self._lag_at = 0.0
        self._input_done = False
        self._read_error = None
        self._context = ''
        self._last_end = 0.0
        self._cue_count = cue_count
        self._second = second_pass
        self._texts = {}                    # {cue index: text} of the lines not reviewed yet
        if second_pass is not None:
            from whisperwriter.transcripts import second_pass as rules
            self._rules = rules
            self._texts.update(texts)
            for sentence in pending:
                second_pass.add(rules.Sentence(*sentence))

    def run(self):
        while True:
            if self._cancelled():
                raise job._Cancelled()
            more = self._read()
            if self._queue:
                self._first_pass()
            elif more or self._second_pass():
                continue
            elif self._input_done:
                return
            else:
                self._wait(READ_POLL_S, self._cancelled)

    # -- the sound ------------------------------------------------------------------------

    def _read(self):
        """Take what the file holds, at most READS_PER_TURN reads; True when there may be more."""
        more = False
        if not self._input_done:
            try:
                more = self._read_file()
            except Exception as e:
                self._read_error = e
                raise
        self._report_lag()
        return more

    def _read_file(self):
        # Asked BEFORE the reads: sound written between an empty read and the end would be lost.
        ended = self._recording_ended()
        for _ in range(READS_PER_TURN):
            samples = self._reader.read(READ_SAMPLES)
            if not len(samples):
                break
            self._take(self._segmenter.push(samples))
        else:
            return True
        if ended:
            tail = self._reader.finish()
            if len(tail):
                self._take(self._segmenter.push(tail))
            self._take(self._segmenter.finish())
            self._input_done = True
        return False

    def _take(self, spans):
        for span in spans:
            if span.end > self._start_at:
                self._queue.append(span)
                self._queued += span.end - span.start

    def _report_lag(self):
        lag = self._queued / SAMPLE_RATE
        if lag == self._lag_shown:
            return
        now = self._clock()
        if lag and self._lag_shown and now - self._lag_at < LAG_EVERY_S:
            return
        self._lag_shown, self._lag_at = lag, now
        self._events.lag.emit(lag)

    # -- the first pass -------------------------------------------------------------------

    def _look(self):
        """`cancelled` for a wait of the first pass: the lag goes on while a dictation runs."""
        if self._cancelled():
            return True
        self._read()
        return False

    def _next_spans(self):
        """The oldest sentence, or as many as fit into one window when the job is far behind."""
        spans = [self._queue[0]]
        if self._window is not None and self._queued > self._window:
            limit = self._window - int(CATCH_UP_MARGIN_S * SAMPLE_RATE)
            for span in itertools.islice(self._queue, 1, None):
                if span.end - spans[0].start > limit:
                    break
                spans.append(span)
        return spans

    def _first_pass(self):
        spans = self._next_spans()
        span = Span(spans[0].start, spans[-1].end)
        pieces = self._sender.send(self._read_span(span.start, span.end), self._context,
                                   self._look)[0]
        cues, self._last_end = job.shape_pieces(pieces, span, self._last_end)
        if cues:
            self._context = cues[-1].text
        first = self._cue_count
        self._cue_count += len(cues)
        start_s, end_s = span.start / SAMPLE_RATE, span.end / SAMPLE_RATE
        if self._second is not None:
            self._texts.update((first + i, cue.text) for i, cue in enumerate(cues))
            # A catch-up window is ONE sentence here: the second pass would send the same sound.
            self._second.add(self._rules.Sentence(start_s, end_s, first, self._cue_count))
        for done in spans:
            self._queue.popleft()
            self._queued -= done.end - done.start
        self._events.sentence.emit(cues, end_s, (start_s, end_s))
        self._report_lag()

    # -- the second pass ------------------------------------------------------------------

    def _give_way(self):
        """`cancelled` for a wait of the second pass: a sentence of the first pass goes first."""
        return self._look() or bool(self._queue)

    def _second_pass(self):
        """Review the next window, if one is ready; True when there was one."""
        if self._second is None:
            return False
        # `settled`, not the end of the sound: a sentence may be in progress there.
        window = self._second.next_window(self._segmenter.settled / SAMPLE_RATE, self._input_done)
        if window is None:
            return False
        try:
            changed = self._review(window)
        except job._Cancelled:
            if self._cancelled():
                raise
            return True                         # a sentence came: the window stays the next one
        except Exception as e:
            if e is self._read_error:
                raise
            _log_error(self._log, 'second pass failed', e)      # the first pass stays
            changed = {}
        reviewed_s = self._second.done(window)
        self._texts.update(changed)
        # The last line stays: it is the context of the next window.
        self._texts = {i: text for i, text in self._texts.items() if i >= window[-1].end_cue - 1}
        self._events.reviewed.emit(changed, reviewed_s)
        return True

    def _review(self, window):
        """{cue index: new text} of a window; empty when its first pass stays."""
        indexes = [i for s in window for i in range(s.first_cue, s.end_cue)]
        if len(window) < 2 or not indexes or any(i not in self._texts for i in indexes):
            return {}
        audio = self._read_span(round(window[0].start * SAMPLE_RATE),
                                round(window[-1].end * SAMPLE_RATE))
        pieces = self._sender.send(audio, self._texts.get(indexes[0] - 1, ''), self._give_way)[0]
        first_texts = [self._texts[i] for i in indexes]
        aligned = self._rules.align(first_texts, _joined(pieces))
        return {indexes[at]: text
                for at, text in self._rules.accept(first_texts, aligned).items()}


def _joined(pieces):
    """The text of the pieces as one, with a space only between two Latin words or numbers."""
    out = ''
    for piece in pieces:
        text = piece.text.strip()
        if out and text and out[-1].isascii() and text[0].isascii() and text[0].isalnum():
            out += ' '
        out += text
    return out
