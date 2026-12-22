# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The correction panel's data source for one transcript (#14, plan Task 10): the second
implementation of `correction_panel.CorrectionSource`, beside the dictation history.

A row is one subtitle cue; its key is the cue's index as a `str`. An edit goes to
`TranscriptStore.set_edit` and nowhere else: this module never calls the `corrections.jsonl` /
`corrections-weak.jsonl` writers of the dictation source, because a meeting is other people's
voice and must not reach the maintainer's training labels (spec 5.4). The audio of a row is the
cue's clip, decoded from the source file on a worker thread, so scrolling never waits for FFmpeg;
a source file that is gone or is not the one transcribed gives no audio, only the reason.
"""
import traceback

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Signal, Slot

from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.transcripts import audio_export, media
from whisperwriter.ui.correction_panel import CorrectionSource

CONTEXT = 'transcripts'
DRAFT_DEBOUNCE_MS = 1000    # a draft is saved this long after the last keystroke
CLIP_THREADS = 2

SOURCE_MISSING = QT_TRANSLATE_NOOP('transcripts', 'Source file not found')
CLIP_FAILED = QT_TRANSLATE_NOOP('transcripts', 'Cannot read this part of the source file')


def clock(seconds):
    """`HH:MM:SS` of a time in seconds (the fraction is dropped)."""
    whole = max(0, int(seconds))
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    return f'{hours:02d}:{minutes:02d}:{secs:02d}'


class _Relay(QObject):
    """Carries a worker thread's answer to the GUI thread (a queued signal)."""
    ready = Signal(object)


class _ClipJob(QRunnable):
    def __init__(self, source, serial, key, path, ffmpeg, start_s, duration_s, done, relay):
        super().__init__()
        self.setAutoDelete(True)
        self._source = source
        self._serial, self._key, self._path, self._ffmpeg = serial, key, path, ffmpeg
        self._start_s, self._duration_s = start_s, duration_s
        self._done, self._relay = done, relay

    def run(self):
        if self._serial != self._source.latest_request():
            return              # the user has moved on: the panel would drop this answer anyway
        message = ''
        try:
            data = self._source.decode_clip(self._path, self._ffmpeg, self._start_s,
                                            self._duration_s)
        except media.MediaError as e:
            data, message = None, translate(CONTEXT, CLIP_FAILED) + f' ({e.kind})'
        except Exception:       # a decode bug must not take the pool thread down silently
            traceback.print_exc()
            data, message = None, translate(CONTEXT, CLIP_FAILED)
        try:
            self._relay.ready.emit((self._done, self._key, data, message))
        except RuntimeError:
            pass                # the source was deleted while the clip was being decoded


class TranscriptSource(CorrectionSource):
    """One `Transcript` of a `TranscriptStore`, as rows for `CorrectionPanel`.

    `entries` hold the CURRENT text of each cue (the edit when there is one), so the panel's
    "nothing new typed" test compares against what is saved. `ffmpeg` is a path or a callable
    returning one; `clip_loader(path, start_s, duration_s) -> bytes` replaces the FFmpeg decode
    in tests."""

    can_verify = False
    multi_select = True
    pastes = False

    def __init__(self, transcript_store, tid, *, ffmpeg=None, clip_loader=None, parent=None):
        super().__init__(parent)
        self._store = transcript_store
        self.tid = tid
        self._ffmpeg = ffmpeg
        self._clip_loader = clip_loader
        self._closed = False
        self._writing = False
        self._request = 0
        # The pool MUST be created before the relay (#118): Qt deletes a QObject's children in
        # the order they were created, and `~QThreadPool` waits for the running jobs, so a job
        # has finished emitting on the relay before the relay dies with the source. Swapped, a
        # transcript switch crashes the app (tests/test_transcript_source_clip.py).
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(CLIP_THREADS)
        self._relay = _Relay(self)
        self._relay.ready.connect(self._deliver)
        self._pending_drafts = set()
        self._draft_timer = QTimer(self)
        self._draft_timer.setSingleShot(True)
        self._draft_timer.setInterval(DRAFT_DEBOUNCE_MS)
        self._draft_timer.timeout.connect(self.flush_drafts)
        self.draftTyped.connect(self._on_draft_typed)
        self._snapshot = None
        self._read_store()
        self.drafts = {str(index): text for index, text in self.transcript().drafts.items()}

    # -- the transcript ----------------------------------------------------------------------

    def transcript(self):
        """The store's Transcript (KeyError once it has been deleted)."""
        return self._store.load(self.tid)

    def _read_store(self):
        """Fill entries / statuses / committed from the store; returns True when they changed."""
        try:
            transcript = self.transcript()
        except (KeyError, OSError, ValueError):
            cues = []
        else:
            cues = transcript.cues
        entries = [(str(i), cue.text) for i, cue in enumerate(cues)]
        statuses = {str(i): 'edit' for i, cue in enumerate(cues) if cue.edited is not None}
        committed = {str(i): cue.edited for i, cue in enumerate(cues) if cue.edited is not None}
        snapshot = (entries, statuses, committed)
        changed = snapshot != self._snapshot
        self._snapshot = snapshot
        self.recognised = {str(i): cue.recognized for i, cue in enumerate(cues)}
        self.entries, self.statuses, self.committed = entries, statuses, committed
        return changed

    def reload(self):
        self._read_store()
        self.historyChanged.emit()

    def refresh(self):
        """Re-read the store and tell the panel only when a row or a label really changed (a
        saved draft or a finished-transcript status does not rebuild the list). Returns whether
        it did."""
        if self._writing or not self._read_store():
            return False
        self.historyChanged.emit()
        return True

    def cues(self, keys=None):
        """`subtitles.Cue`s with the current text, all of them or those of `keys`, in cue order."""
        cues = self.transcript().cues
        if keys is None:
            return [cue.as_cue() for cue in cues]
        wanted = sorted({int(key) for key in keys})
        return [cues[index].as_cue() for index in wanted if 0 <= index < len(cues)]

    # -- rows --------------------------------------------------------------------------------

    def display_text(self, key, original):
        return original

    def recognised_text(self, key, original):
        """What the engine said for the cue; `original` is the current text, an edit when there
        is one (#106)."""
        return self.recognised.get(key, original)

    def row_label(self, key, text):
        """`NNNN  HH:MM:SS–HH:MM:SS  <text>`: the line's number is the one its exported audio file
        carries (#226)."""
        try:
            cue = self.transcript().cues[int(key)]
            span = f'{clock(cue.start)}–{clock(cue.end)}'
        except (KeyError, IndexError, ValueError, OSError):
            span = '--:--:--–--:--:--'
        number = audio_export.number_text(int(key) + 1, len(self.entries))
        return f'{number}  {span}  {text}'

    # -- audio -------------------------------------------------------------------------------

    def latest_request(self):
        return self._request

    def ffmpeg(self):
        return self._ffmpeg() if callable(self._ffmpeg) else self._ffmpeg

    def decode_clip(self, path, ffmpeg, start_s, duration_s):
        """The clip's 16 kHz mono int16 bytes (worker thread; `ffmpeg` was looked up on the GUI
        thread)."""
        if self._clip_loader is not None:
            return self._clip_loader(path, start_s, duration_s)
        if not ffmpeg:
            raise media.MediaError('no_ffmpeg')
        return media.decode_clip(path, ffmpeg, start_s, duration_s)

    def load_audio(self, key, done):
        self._request += 1
        try:
            transcript = self.transcript()
            cue = transcript.cues[int(key)]
        except (KeyError, IndexError, ValueError, OSError):
            done(key, None, translate(CONTEXT, SOURCE_MISSING))
            return
        if self._store.source_state(transcript) == 'missing':
            done(key, None, translate(CONTEXT, SOURCE_MISSING))
            return
        job = _ClipJob(self, self._request, key, transcript.source_path, self.ffmpeg(), cue.start,
                       max(0.1, cue.end - cue.start), done, self._relay)
        self._pool.start(job)

    @Slot(object)
    def _deliver(self, payload):
        done, key, data, message = payload
        if not self._closed:
            done(key, data, message)

    def wait_for_clips(self, timeout_ms=30000):
        """Block until every clip decode has finished (tests, shutdown)."""
        return self._pool.waitForDone(timeout_ms)

    # -- edits and drafts --------------------------------------------------------------------

    def record(self, key, original, new, verified, strong, choices=None):
        """Save `new` as the cue's text. Only the store is written: 'edit' when it differs from
        the recognised text, None when it is the recognised text again (the edit is removed).
        `choices` (#242's picked candidates) is not kept for a transcript."""
        index = int(key)
        self._writing = True        # the store tells everyone; our own rows are updated below
        try:
            self._store.set_edit(self.tid, index, new)
        finally:
            self._writing = False
        cue = self.transcript().cues[index]
        self._drop_draft(key)
        self.entries[index] = (key, cue.text)
        if cue.edited is None:
            self.statuses.pop(key, None)
            self.committed.pop(key, None)
            action = None
        else:
            action = 'edit'
            self.statuses[key] = 'edit'
            self.committed[key] = cue.edited
        self._snapshot = (list(self.entries), dict(self.statuses), dict(self.committed))
        if action is None:
            self.labelChanged.emit(key)     # the panel only hears about a recorded label
        return action

    def _on_draft_typed(self, key, text, _panel):
        self._pending_drafts.add(key)
        self._draft_timer.start()

    def _drop_draft(self, key):
        self.drafts.pop(key, None)
        self._pending_drafts.discard(key)
        try:
            self._store.set_draft(self.tid, int(key), None)
        except (KeyError, OSError, ValueError, IndexError):
            pass

    def flush_drafts(self):
        """Write the drafts typed since the last save (the panel keeps them in `drafts`; a row
        whose draft the panel dropped as 'nothing new' loses its stored one)."""
        self._draft_timer.stop()
        pending, self._pending_drafts = self._pending_drafts, set()
        for key in pending:
            try:
                self._store.set_draft(self.tid, int(key), self.drafts.get(key))
            except (KeyError, OSError, ValueError, IndexError):
                pass        # the transcript is gone, there is nothing to keep

    def close(self):
        """Save what is typed and stop answering: the window is about to show another one."""
        self.flush_drafts()
        self._closed = True
