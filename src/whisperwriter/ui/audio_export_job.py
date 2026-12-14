# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The thread an audio export (#123) runs on, like the transcription job's: the work is a plain
callable (`transcripts.audio_export`), the thread is a daemon one, and what it reports reaches the
GUI thread as queued signals, so the page never waits for FFmpeg and `cancel()` is one flag the
work polls.

    progress(done, total)       after each clip
    finished(outcome)           once, last: an `Outcome`

`kind` of an Outcome is 'done' (`files` are the paths written), 'cancelled' (nothing was left on
disk) or 'failed' (`error` is the exception; nothing was left on disk either).
"""
import threading
from typing import NamedTuple

from PySide6.QtCore import QObject, Signal

from whisperwriter.transcripts import media, priority

DONE = 'done'
CANCELLED = 'cancelled'
FAILED = 'failed'


class Outcome(NamedTuple):
    kind: str
    files: list
    error: Exception = None


class AudioExportJob(QObject):
    """`work(on_progress, cancelled)` returns the list of the paths it wrote; it runs on its own
    thread, at low CPU priority when `low_priority` (so dictation still goes first)."""

    progress = Signal(int, int)
    finished = Signal(object)

    def __init__(self, work, low_priority=True, parent=None):
        super().__init__(parent)
        self._work = work
        self._low_priority = low_priority
        self._cancel = threading.Event()
        self._thread = None

    def start(self):
        self._thread = threading.Thread(target=self._main, name='audio-export', daemon=True)
        self._thread.start()
        return self

    def cancel(self):
        self._cancel.set()

    def cancelled(self):
        return self._cancel.is_set()

    def wait(self, timeout_s=30.0):
        """Block until the thread is gone (tests, shutdown)."""
        if self._thread is not None:
            self._thread.join(timeout_s)
        return self._thread is None or not self._thread.is_alive()

    def _main(self):
        try:
            if self._low_priority:
                priority.lower_current_thread()         # per thread: from inside it
            files = self._work(lambda done, total: self.progress.emit(done, total),
                               self._cancel.is_set)
            outcome = Outcome(DONE, list(files))
        except media.MediaError as e:
            outcome = Outcome(CANCELLED, []) if e.kind == 'cancelled' else Outcome(FAILED, [], e)
        except BaseException as e:      # a bug must still end the busy state, never hang it
            outcome = Outcome(FAILED, [], e)
        try:
            self.finished.emit(outcome)
        except RuntimeError:
            pass                        # the page was deleted while the export ran
