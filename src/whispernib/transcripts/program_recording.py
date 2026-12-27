# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
「錄製視窗的聲音」 (#376): the one recording of a program's sound that can run, for everybody who asks
about it: the 「逐字稿」 page, the end of the program, an update that waits.

`ProgramRecording` makes a `live_session.LiveSession` for each recording and lets go of it when its text
is there. A recording that has stopped is no longer "the recording": the next one can begin while the
queue still makes the text of the last.

It also knows the programs that play (`sources`), for whoever wants to choose one: `watch(True)`. They are
asked for on a thread of its own, once a second, and not while something is recorded: on Windows a program
is asked, and a sound system that hangs must not hold up the window.

GUI thread. What captures the sound is a `live_session.Capture`; without one nothing can be recorded.
"""
import datetime
import math
import os
import shutil
import threading
from typing import NamedTuple

from PySide6.QtCore import QObject, Signal, Slot

from whispernib import gui_thread
from whispernib.transcripts import live_session, session_audio
from whispernib.ui.widgets.worker_relay import WorkerRelay

LOOK_EVERY_S = 1.0              # how often the programs that play are asked for
RATE, CHANNELS = 48000, 2       # what the captures give


def _nothing():
    pass


class _Watch:
    """The thread that asks for the programs, made when they are first wanted. One, however often
    somebody begins and stops to look: one that hangs is not joined by another."""

    def __init__(self, list_sources, stop_listing, every_s):
        self.relay = WorkerRelay()
        self._list_sources, self._stop_listing, self._every_s = list_sources, stop_listing, every_s
        self._wanted, self._closed = threading.Event(), threading.Event()
        self._thread = None

    def want(self, on):
        if not on:
            self._wanted.clear()
            return
        self._wanted.set()
        if self._thread is None:
            self._thread = threading.Thread(
                target=_look_for_sources, name='programs-that-play', daemon=True,
                args=(self._list_sources, self._stop_listing, self._wanted, self._closed, self._every_s,
                      self.relay))
            self._thread.start()

    def close(self, *_):
        self._closed.set()
        self._wanted.set()


def _look_for_sources(list_sources, stop_listing, wanted, closed, every_s, relay):
    """Delivers (the programs, why they cannot be known); one of the two is None."""
    last = told = None
    while True:
        if not wanted.is_set():
            stop_listing()
            wanted.wait()
        if closed.is_set():
            stop_listing()
            return
        try:
            found = list(list_sources()), None
        except Exception as e:                  # asked again (its text could name a program, so only a code)
            code = getattr(e, 'code', None) if isinstance(e, live_session.CaptureUnavailable) else None
            found, said = (None, code or live_session.STOP_CAPTURE), code or type(e).__name__
            if said != told:
                print(f'recording: the programs that play cannot be listed: {said}')
            told = said
        if found != last:
            last = found
            relay.deliver(found)
        closed.wait(every_s)


class Room(NamedTuple):
    """What the disk has room for. `seconds` of a recording, less than 0 when not even the reserve is free;
    `limit_s` is the longest time that is set, None for no limit."""
    seconds: float
    limit_s: float
    bytes_per_s: float

    def missing_for(self, seconds):
        """The bytes that have to be freed for a recording of `seconds`, 0 when there is room."""
        return max(0, math.ceil((seconds - self.seconds) * self.bytes_per_s))


class ProgramRecording(QObject):
    """`engine_info` returns the (model, backend) labels of a new transcript, `limit` the longest time of
    the next recording in seconds, None for no limit. `now`, `session`, `look_every_s` and `disk_usage` are
    for the tests: the local time, what makes a session, LOOK_EVERY_S, and shutil's."""

    changed = Signal()              # state() has something new, or a recording began or ended
    ended = Signal(str, str)        # transcript id, why (live_session.STOP_*)
    sourcesChanged = Signal()       # sources() has something new

    def __init__(self, store, queue, capture=None, *, engine_info=None,
                 limit=lambda: live_session.MAX_SESSION_S, now=datetime.datetime.now,
                 session=live_session.LiveSession, look_every_s=LOOK_EVERY_S,
                 disk_usage=shutil.disk_usage, parent=None):
        super().__init__(parent)
        self._sources = self._why_unknown = None
        self._wanted = False
        self._watch = None
        if capture is not None:
            self._watch = _Watch(capture.list_sources, getattr(capture, 'stop_listing', _nothing), look_every_s)
            self._watch.relay.ready.connect(self._on_sources)
            self.destroyed.connect(self._watch.close)
        self._store, self._queue, self._capture = store, queue, capture
        self._engine_info, self.limit_s, self._disk_usage = engine_info, limit, disk_usage
        self._now, self._make_session = now, session
        self._session = None            # the one that records
        self._source = None             # and the AudioSource it records

    def available(self):
        """Whether this computer can record a program's sound."""
        return self._capture is not None

    def room(self):
        """The Room on the disk of the transcripts now, None when it does not say. An estimate, for sound
        as the captures give it. Asks the file system: for a click, not for a timer."""
        folder = self._store.root
        while not os.path.isdir(folder) and os.path.dirname(folder) != folder:
            folder = os.path.dirname(folder)
        try:
            free = self._disk_usage(folder).free
        except OSError:
            return None
        per_s = session_audio.bytes_needed(RATE, CHANNELS, 3600) / 3600
        return Room((free - session_audio.MIN_FREE_BYTES) / per_s, self.limit_s(), per_s)

    # -- the programs --------------------------------------------------------------------------

    def sources(self):
        """The live_session.AudioSources that play or have just played; None while nobody knows: not yet, or
        for the reason of `why_unknown`."""
        return self._sources

    def why_unknown(self):
        """The code of a live_session.CaptureUnavailable, None while there is nothing to complain of."""
        return self._why_unknown

    def watch(self, on):
        """Whether somebody looks at the list, so that it has to be fresh."""
        gui_thread.assert_gui_thread('ProgramRecording.watch')
        self._wanted = bool(on)
        self._sync_watch()

    def _sync_watch(self):
        if self._watch is not None:
            self._watch.want(self._wanted and not self.recording())

    @Slot(object)
    def _on_sources(self, found):
        if found != (self._sources, self._why_unknown):
            self._sources, self._why_unknown = found
            self.sourcesChanged.emit()

    def close(self):
        """Nobody asks for the programs any more; the thread ends when its last question is answered."""
        if self._watch is not None:
            self._watch.close()

    # -- the recording -------------------------------------------------------------------------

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
            name=f'{source.name} {self._now():%Y-%m-%d %H:%M}', queue=self._queue, max_s=self.limit_s(),
            engine_info=self._engine_info, parent=self)
        try:
            tid = session.start()
        except OSError:
            session.deleteLater()
            raise
        self._session, self._source = session, source
        session.changed.connect(self._look)
        session.finished.connect(self._finished)
        self._sync_watch()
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
            self._sync_watch()
            self.ended.emit(session.tid, session.state().stop_reason)
        self.changed.emit()

    @Slot(str, str)
    def _finished(self, _tid, _status):
        """The text is there, or there will be none: nobody needs the session any more."""
        self.sender().deleteLater()
