# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The sound files of recordings that are over (#216, docs/superpowers/specs/
2026-12-22-app-audio-design.md section 7).

    recover      at start-up: what a program that died left behind, made readable again
    unkept       at start-up, after recover(): the finished recordings that are still a WAV
    FlacKeeper   audio.wav -> audio.flac in the background, then `store.set_audio`

All of it is for the GUI thread, the store's only writer. The keeper's worker thread gets a path and
reports through a WorkerRelay. File transcripts are not touched.

    ids = recover(store)            # before anything records, resumes or converts
    for tid in unkept(store):
        keeper.keep(tid)

A log line carries a transcript id and an error code, never a path or a name.
"""
import collections
import os
import threading
import time

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from whispernib import audio_clip, gui_thread
from whispernib.transcripts import priority, session_audio
from whispernib.transcripts import store as transcript_store
from whispernib.ui.widgets.worker_relay import WorkerRelay

WAV, FLAC = 'audio.wav', 'audio.flac'
NO_AUDIO = 'no_audio'           # the error of a recording without any sound, as media.MediaError's
BAD_FILE = 'bad_file'           # as session_audio.SessionAudioError's
STOP_WAIT_S = 2.0              # a cancelled conversion ends within one block, unless the disk hangs
# How long after each try that could not remove the WAV (`in_use`, #574) the next one begins; after the
# last, only `reader_done`, `keep` or the next start try again. Each try makes the whole FLAC anew.
RETRY_S = (5.0, 30.0, 120.0)
_TEXT_END_S = 0.001             # text up to this close to the end of the sound is all of it

# No job reads the sound of a recording in one of these. `queue.resume` can start one for a FAILED
# recording (#271), and calls `release` first.
_OVER = (transcript_store.DONE, transcript_store.FAILED, transcript_store.CANCELLED)


# -- at start-up --------------------------------------------------------------------------------

def recover(store):
    """Repair what the last run left behind; returns the ids that `queue.resume` can continue.

    An INTERRUPTED recording gets a true header, the name of the sound that is really there and its
    true length. It becomes DONE when its text already reaches the end and no sentence waits for the
    second pass (the queue knows whether there is one), and FAILED with an error code when it has no
    readable sound (INTERRUPTED with code `io` when the file system refused: the next start tries
    again). A finished one only gets the right name, for a conversion that ended just before the
    program did. Where the user deleted the sound, what is left of it goes, whatever the
    status, which stays. Reads headers only. Nothing may be recording or converting."""
    gui_thread.assert_gui_thread('recording_files.recover')
    resumable = []
    for transcript in _recordings(store):
        try:
            if transcript.audio_removed:
                store.finish_audio_removal(transcript.id)   # one that fails: at the next start
            elif transcript.status == transcript_store.INTERRUPTED:
                if _recover_interrupted(store, transcript):
                    resumable.append(transcript.id)
            elif transcript.status in _OVER:
                _recover_name(store, transcript)
        except Exception as error:              # one recording never stops the others
            _log(transcript.id, 'recover', type(error).__name__)
    return resumable


def unkept(store):
    """The ids of the finished recordings whose sound is still a WAV, for `FlacKeeper.keep`: not
    those whose sound the user deleted, or that failed because it cannot be read."""
    return [t.id for t in _recordings(store)
            if t.status in _OVER and t.audio == WAV and not t.audio_removed and t.duration_s != 0
            and not (t.status == transcript_store.FAILED and t.error in (NO_AUDIO, BAD_FILE))
            and store.find_sound(t) == WAV]


def _recordings(store):
    return [t for t in store.list() if t.kind == transcript_store.KIND_RECORDING]


def _recover_interrupted(store, transcript):
    """Whether there is sound without text, or text that waits for its second pass."""
    tid = transcript.id
    folder = store.folder(tid)
    sounds, error = [], None
    for name in (WAV, FLAC):
        path = os.path.join(folder, name)
        if not os.path.isfile(path):
            continue
        try:
            sounds.append((_length(path), name))
        except (session_audio.SessionAudioError, audio_clip.ClipError) as e:
            error = error or _code(e)
    # Both are there when the program died before the WAV was removed: equal, and max() takes the
    # first, the WAV, which the conversion then replaces.
    duration, name = max(sounds, key=lambda sound: sound[0], default=(0.0, None))
    if not duration:
        error = error or NO_AUDIO
        _log(tid, 'recover', error)
        status = transcript_store.INTERRUPTED if error == 'io' else transcript_store.FAILED
        store.set_status(tid, status, error)
        return False
    session_audio.clean_parts(folder)           # only now: the sound is proven to be elsewhere
    if (transcript.audio, transcript.duration_s) != (name, duration):
        store.set_audio(tid, name, duration)
    if transcript.processed_s + _TEXT_END_S < duration or transcript.pending:
        return True
    store.set_status(tid, transcript_store.DONE)
    return False


def _recover_name(store, transcript):
    if transcript.audio not in (WAV, FLAC):     # None: a file without a name is left alone
        return
    folder = store.folder(transcript.id)
    name = store.find_sound(transcript)
    if name is None:
        return
    if name != transcript.audio:
        try:
            duration = _length(os.path.join(folder, name))
        except (session_audio.SessionAudioError, audio_clip.ClipError) as error:
            _log(transcript.id, 'recover', _code(error))
            return
        store.set_audio(transcript.id, name, duration)
    session_audio.clean_parts(folder)


def _length(path):
    """Seconds of sound, from the header; that of a WAV is repaired first."""
    if os.path.basename(path) == WAV:
        session_audio.repair(path)
    return audio_clip.info(path).duration


def _code(error):
    return getattr(error, 'kind', BAD_FILE)     # a ClipError has none, and its text has the path


def _log(tid, what, code):
    print(f'transcripts: {what} {tid}: {code}')


# -- after a recording --------------------------------------------------------------------------

class _Conversion:
    """One WAV on its way: plain data that the worker may hold."""

    def __init__(self, tid, path):
        self.tid, self.path = tid, path
        self.cancel = threading.Event()
        self.error = None               # a code, once it is over and there is no FLAC
        self.thread = None
        self.reader_left = False        # a reader of the WAV ended while this ran (GUI thread only)


class FlacKeeper(QObject):
    """Replaces the WAV of a finished recording by a FLAC, one at a time, on a thread of low
    priority. Call `stop()` before the keeper goes away.

    Every try is answered by one `kept`, also when there is nothing to do. A failure leaves the WAV
    in use; it is not tried again until somebody calls `keep` again (`unkept` at the next start).
    Except a WAV that a reader holds (`in_use`): that is tried again after each of RETRY_S, and when
    `reader_done` says that a reader has ended. No thread waits meanwhile."""

    kept = Signal(str, bool)            # transcript id, whether it is a FLAC now

    def __init__(self, store, parent=None):
        super().__init__(parent)
        self._store = store
        self._waiting = collections.deque()
        self._current = None
        self._stopped = False
        self._held = set()              # ids whose WAV could not be removed because a reader had it
        self._tries = {}                # id -> how many of RETRY_S it has used
        self._due = {}                  # id -> time.monotonic() of its next try
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._retry)
        self._relay = WorkerRelay()     # no parent: the worker emits on it (pyside-pitfalls rule 3)
        self._relay.ready.connect(self._on_worker)
        store.listChanged.connect(self._drop_deleted)
        store.transcriptChanged.connect(self._drop_deleted)

    def keep(self, tid):
        """Convert the sound of `tid`. Only a recording that is DONE, FAILED or CANCELLED: in every
        other status a job may read the WAV, or start to, and the answer is False."""
        gui_thread.assert_gui_thread('FlacKeeper.keep')
        self._forget(tid)
        self._enqueue(tid)

    def reader_done(self, tid):
        """A reader of the sound of `tid` has ended (an export): what waits for it is tried now."""
        gui_thread.assert_gui_thread('FlacKeeper.reader_done')
        if self._current is not None and self._current.tid == tid:
            self._current.reader_left = True
        elif tid in self._held:
            self.keep(tid)

    def busy(self):
        return self._current is not None or bool(self._waiting)

    def release(self, tid):
        """Give up converting `tid` and close its files. Call it before `store.delete` and
        `store.delete_audio`: Windows removes no file that is open."""
        gui_thread.assert_gui_thread('FlacKeeper.release')
        if tid in self._waiting:
            self._waiting.remove(tid)
            self.kept.emit(tid, False)
        elif self._current is not None and self._current.tid == tid:
            self._end_current()
        self._forget(tid)

    def stop(self):
        """The program is exiting: cancel, and wait at most STOP_WAIT_S. A conversion that got to its
        end is still recorded; if the disk hangs, recover() finds what it left."""
        gui_thread.assert_gui_thread('FlacKeeper.stop')
        self._stopped = True
        self._timer.stop()
        self._held.clear()
        self._due.clear()
        waiting = list(self._waiting)
        self._waiting.clear()
        if self._current is not None:
            self._end_current()
        for tid in waiting:
            self.kept.emit(tid, False)

    def _end_current(self):
        conversion = self._current
        conversion.cancel.set()
        conversion.thread.join(STOP_WAIT_S)
        if not conversion.thread.is_alive():
            self._on_worker(conversion)         # its own report, still queued, is then ignored

    def _enqueue(self, tid):
        if tid not in self._waiting and (self._current is None or self._current.tid != tid):
            self._waiting.append(tid)
            self._pump()

    def _forget(self, tid):
        """What is known of `tid` from the tries that found it held."""
        self._held.discard(tid)
        self._tries.pop(tid, None)
        self._due.pop(tid, None)

    def _try_later(self, conversion):
        tid = conversion.tid
        if self._stopped or conversion.cancel.is_set():
            return
        if conversion.reader_left:      # it ended while this try ran: nothing else may ever say so
            self._forget(tid)
            self._waiting.append(tid)
            return
        self._held.add(tid)
        tried = self._tries.get(tid, 0)
        if tried < len(RETRY_S):
            self._tries[tid] = tried + 1
            self._due[tid] = time.monotonic() + RETRY_S[tried]
            self._arm()

    def _arm(self):
        if self._due:
            self._timer.start(max(0, int((min(self._due.values()) - time.monotonic()) * 1000)))

    @Slot()
    def _retry(self):
        if not self._due:
            return
        # a coarse timer can fire a little early: the earliest is due in any case
        now = max(time.monotonic(), min(self._due.values()))
        for tid in [tid for tid, due in self._due.items() if due <= now]:
            del self._due[tid]
            self._enqueue(tid)
        self._arm()

    def _pump(self):
        while self._current is None and self._waiting:
            tid = self._waiting.popleft()
            transcript = self._head(tid)
            if transcript is None or transcript.audio_removed:
                self.kept.emit(tid, False)
            elif transcript.audio == FLAC:
                self.kept.emit(tid, True)
            elif self._stopped or transcript.audio != WAV or transcript.status not in _OVER:
                self.kept.emit(tid, False)
            else:
                conversion = self._current = _Conversion(tid, transcript.source_path)
                conversion.thread = threading.Thread(
                    target=self._work, args=(conversion, self._relay), name='flac-keeper', daemon=True)
                conversion.thread.start()

    @staticmethod
    def _work(conversion, relay):
        """On the worker thread. It holds neither the keeper nor the store."""
        try:
            priority.lower_current_thread()     # from inside the thread: it is per-thread
            session_audio.to_flac(conversion.path, cancelled=conversion.cancel.is_set)
        except session_audio.SessionAudioError as error:
            conversion.error = error.kind
        except Exception as error:              # a bug net: the WAV is still there
            conversion.error = type(error).__name__
        relay.deliver(conversion)

    @Slot(object)
    def _on_worker(self, conversion):
        if conversion is not self._current:
            return
        self._current = None
        if conversion.error is None:
            try:
                done = self._record(conversion.tid)
            except Exception as error:          # its folder went away: the next one must not wait for it
                done = False
                _log(conversion.tid, 'flac', type(error).__name__)
        else:
            done = False
            if conversion.error != 'cancelled':
                _log(conversion.tid, 'flac', conversion.error)
        if conversion.error == 'in_use':
            self._try_later(conversion)
        else:
            self._forget(conversion.tid)
        self.kept.emit(conversion.tid, done)
        self._pump()

    def _record(self, tid):
        """Name the FLAC in the transcript, if that still wants one."""
        transcript = self._head(tid)
        if transcript is None:
            return False
        if transcript.audio is None:
            self._store.finish_audio_removal(tid)   # deleted by the user just before the rename
            return False
        self._store.set_audio(tid, FLAC, transcript.duration_s)
        return True

    @Slot()
    @Slot(str)
    def _drop_deleted(self, _tid=None):
        """The transcript that is converted, or its sound, was deleted: the work is for nothing."""
        if self._current is not None:
            transcript = self._head(self._current.tid)
            if transcript is None or transcript.audio is None:
                self._current.cancel.set()

    def _head(self, tid):
        try:
            return self._store.head(tid)
        except (KeyError, OSError, ValueError):
            return None
