# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The thread behind the button 「轉寫」 of a recording that has no text yet (#296): one recording at a time,
transcription.transcribe_waiting does the work.

`start` and `running` belong to the GUI thread. The answer comes there through a WorkerRelay. A thread that
still works when the program ends is told to stop waiting; the engine cannot be interrupted, so main.run()
then ends the process as it does for a dictation. The recording keeps its sign, and is listed again.
"""
import threading
import traceback

from whisperwriter import error_log, transcription, unfinished
from whisperwriter.ui.widgets.worker_relay import WorkerRelay

DONE, SILENT, FAILED, GONE, LEFT = 'done', 'silent', 'failed', 'gone', 'left'


class LateTranscriber:
    def __init__(self, engine, unavailable, answer):
        """`engine` and `unavailable`: see transcribe_waiting. `answer(wav, outcome)` is called on the GUI
        thread: DONE, SILENT (no speech in it), FAILED, GONE (deleted, or it has a text already) or LEFT (its
        deletion has begun and could not be finished: it is still in the list)."""
        self._engine, self._unavailable = engine, unavailable
        self._thread = None
        self._ends = threading.Event()
        self._relay = WorkerRelay()
        self._relay.ready.connect(lambda told: answer(*told))

    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self, wav):
        """False when one is being worked on, or the program ends."""
        if self.running() or self._ends.is_set():
            return False
        self._thread = threading.Thread(target=_work, name='late-transcription', daemon=True, args=(
            wav, self._engine, self._unavailable, self._ends.is_set, self._relay))
        self._thread.start()
        return True

    def end(self, wait_s):
        """The program ends: whether the thread has ended within `wait_s` seconds."""
        self._ends.set()
        if self._thread is not None:
            self._thread.join(wait_s)
        return not self.running()


def _work(wav, engine, unavailable, cancelled, relay):
    folder = transcription.recordings_dir()
    try:
        text = transcription.transcribe_waiting(wav, engine, unavailable, cancelled)
        if text is None:
            outcome = LEFT if unfinished.has(folder, wav) else GONE
        else:
            outcome = DONE if text.strip() else SILENT
    except Exception as error:  # noqa: BLE001 -- the engine, the server, the file: the row says so
        if cancelled():
            return              # the engine was closed under it: the program ends
        traceback.print_exc()
        error_log.report(error, stage='transcribe')
        unfinished.mark_failed(folder, wav)
        outcome = FAILED
    if not cancelled():
        relay.deliver((wav, outcome))
