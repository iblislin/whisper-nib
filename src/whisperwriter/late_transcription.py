# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The thread behind the button 「轉寫」 of a recording that has no text yet (#296): one recording at a time,
transcription.transcribe_waiting does the work.

`start` and `running` belong to the GUI thread. The answer comes there through a WorkerRelay. A thread that
still works when the program ends is told to stop waiting: the wait for a server ends at once (#357), but the
engine on this computer cannot be interrupted, so main.run() then ends the process as it does for a dictation.
The recording keeps its sign, and is listed again.

A slow server that is alive is waited for up to 5 minutes (api_watch). An old recording must not keep a
dictation from the server so long: past the usual limit it gives its place up as soon as the user dictates,
and is sent again after that.
"""
import threading
import traceback

from whisperwriter import api_watch, error_log, transcription, unfinished
from whisperwriter.ui.widgets.worker_relay import WorkerRelay

DONE, SILENT, FAILED, GONE, LEFT = 'done', 'silent', 'failed', 'gone', 'left'


class _Turns:
    """The requests of the thread, one Waits for each: one that was ended ends every request after it."""

    def __init__(self, unavailable):
        self.unavailable = unavailable
        self.ends = threading.Event()       # the program ends
        self._waits = None

    def next(self):
        def on_long():
            try:
                wanted = self.unavailable()     # the user dictates already
            except Exception:  # noqa: BLE001 -- no engine: transcribe_waiting says so
                wanted = False
            if wanted:
                waits.end()
        waits = self._waits = api_watch.Waits(on_long)
        if self.ends.is_set():
            waits.end()
        return waits

    def make_way(self):
        waits = self._waits
        if waits is not None and waits.is_long():
            waits.end()

    def end(self):
        self.ends.set()                     # before the look at _waits: `next` sets it, then looks here
        waits = self._waits
        if waits is not None:
            waits.end()


class LateTranscriber:
    def __init__(self, engine, unavailable, answer):
        """`engine` and `unavailable`: see transcribe_waiting. `answer(wav, outcome)` is called on the GUI
        thread: DONE, SILENT (no speech in it), FAILED, GONE (deleted, or it has a text already) or LEFT (its
        deletion has begun and could not be finished: it is still in the list)."""
        self._engine = engine
        self._thread = None
        self._reported = threading.Event()      # the thread has done its work, and at most still ends
        self._turns = _Turns(unavailable)
        self._relay = WorkerRelay()
        self._relay.ready.connect(lambda told: answer(*told))

    def running(self):
        """Not true any more once the answer is on its way: the window offers the next one at the answer, and the
        thread can still be ending then."""
        return self._thread is not None and self._thread.is_alive() and not self._reported.is_set()

    def start(self, wav):
        """False when one is being worked on, or the program ends."""
        if self.running() or self._turns.ends.is_set():
            return False
        self._reported = threading.Event()
        self._thread = threading.Thread(target=_work, name='late-transcription', daemon=True, args=(
            wav, self._engine, self._turns, self._relay, self._reported))
        self._thread.start()
        return True

    def make_way(self):
        """A dictation has begun. Any thread."""
        self._turns.make_way()

    def end(self, wait_s):
        """The program ends: whether the thread has ended within `wait_s` seconds."""
        self._turns.end()
        if self._thread is None:
            return True
        self._thread.join(wait_s)
        return not self._thread.is_alive()


def _text_of(wav, engine, turns):
    while True:
        try:
            with turns.next():
                return transcription.transcribe_waiting(wav, engine, turns.unavailable, turns.ends.is_set)
        except api_watch.WaitEnded:
            if turns.ends.is_set():
                raise
            # it made way for a dictation, and waits for its turn again


def _work(wav, engine, turns, relay, reported):
    folder = transcription.recordings_dir()
    try:
        text = _text_of(wav, engine, turns)
        if text is None:
            outcome = LEFT if unfinished.has(folder, wav) else GONE
        else:
            outcome = DONE if text.strip() else SILENT
    except Exception as error:  # noqa: BLE001 -- the engine, the server, the file: the row says so
        if turns.ends.is_set():
            return              # the engine was closed under it: the program ends
        traceback.print_exc()
        error_log.report(error, stage='transcribe')
        unfinished.mark_failed(folder, wav, reason=unfinished.reason_of(error))
        outcome = FAILED
    if not turns.ends.is_set():
        reported.set()              # before the answer: whoever gets it may start the next one
        relay.deliver((wav, outcome))
