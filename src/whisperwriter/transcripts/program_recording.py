# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
「錄製視窗的聲音」 (#376): the one recording of a program's sound that can run, for everybody who asks
about it: the 「逐字稿」 page, the end of the program, an update that waits.

`ProgramRecording` makes a `live_session.LiveSession` for each recording and lets go of it when its text
is there. A recording that has stopped is no longer "the recording": the next one can begin while the
queue still makes the text of the last.

GUI thread. What captures the sound is a `live_session.Capture`; without one nothing can be recorded.
"""
import datetime

from PySide6.QtCore import QObject, Signal, Slot

from whisperwriter import gui_thread
from whisperwriter.transcripts import live_session


class ProgramRecording(QObject):
    """`engine_info` returns the (model, backend) labels of a new transcript. `now` and `session` are
    for the tests: the local time, and what makes a session."""

    changed = Signal()              # state() has something new, or a recording began or ended
    ended = Signal(str, str)        # transcript id, why (live_session.STOP_*)

    def __init__(self, store, queue, capture=None, *, engine_info=None,
                 max_s=live_session.MAX_SESSION_S, now=datetime.datetime.now,
                 session=live_session.LiveSession, parent=None):
        super().__init__(parent)
        self._store, self._queue, self._capture = store, queue, capture
        self._engine_info, self._max_s = engine_info, max_s
        self._now, self._make_session = now, session
        self._session = None            # the one that records
        self._source = None             # and the AudioSource it records

    def available(self):
        """Whether this computer can record a program's sound."""
        return self._capture is not None

    def recording(self):
        """Whether sound is being recorded, or is about to be."""
        return self._session is not None and self._session.recording()

    def state(self):
        """The live_session.SessionState of the recording; None when nothing is recorded."""
        return self._session.state() if self.recording() else None

    def tid(self):
        """The transcript that is being recorded, or None."""
        return self._session.tid if self.recording() else None

    def source(self):
        """The live_session.AudioSource that is being recorded, or None."""
        return self._source if self.recording() else None

    def start(self, source):
        """Record `source`, an AudioSource of the capture; returns the id of the new transcript.
        RuntimeError while one is recorded, OSError when its folder cannot be made."""
        gui_thread.assert_gui_thread('ProgramRecording.start')
        if self.recording():
            raise RuntimeError('one recording at a time')
        if self._capture is None:
            raise RuntimeError('there is nothing that captures sound')
        session = self._make_session(
            self._store, self._capture, source=source.key,
            name=f'{source.name} {self._now():%Y-%m-%d %H:%M}', queue=self._queue, max_s=self._max_s,
            engine_info=self._engine_info, parent=self)
        try:
            tid = session.start()
        except OSError:
            session.deleteLater()
            raise
        self._session, self._source = session, source
        session.changed.connect(self._look)
        session.finished.connect(self._finished)
        self.changed.emit()
        return tid

    def stop(self):
        """End the recording; the queue makes its text. No effect when nothing is recorded."""
        gui_thread.assert_gui_thread('ProgramRecording.stop')
        if self._session is not None:
            self._session.stop()

    def interrupt(self):
        """The program ends: close the sound file and begin no text. The transcript is interrupted, and
        「繼續」 makes its text. Does nothing slow."""
        gui_thread.assert_gui_thread('ProgramRecording.interrupt')
        if self._session is not None:
            self._session.interrupt()

    @Slot()
    def _look(self):
        """The session that records has something new, its end perhaps."""
        session = self._session
        if session is not None and not session.recording():
            self._session = self._source = None
            self.ended.emit(session.tid, session.state().stop_reason)
        self.changed.emit()

    @Slot(str, str)
    def _finished(self, _tid, _status):
        """The text is there, or there will be none: nobody needs the session any more."""
        self.sender().deleteLater()
