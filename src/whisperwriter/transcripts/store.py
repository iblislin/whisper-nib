# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The transcript store (#14, plan Task 4): one JSON file per transcript under
`<local data dir>/transcripts/<id>/transcript.json`, and the single writer behind it.

Single-writer rule (plan Review Focus 1): only `TranscriptStore`, on the GUI thread, writes
these files. The job pipeline only emits cues and the queue hands them to `append_cues`, so a
user's edit of cue 3 and the arrival of cue 40 are two mutations of ONE in-memory object that
is then saved whole; neither can overwrite the other. No audio is stored, and nothing here
touches corrections.jsonl / corrections-weak.jsonl or recordings/index.tsv.
"""
import dataclasses
import json
import os
import re
import shutil
import time
import uuid
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, QTimer, Signal

from whisperwriter import gui_thread

FORMAT = 1
FILE_NAME = 'transcript.json'
SAVE_INTERVAL_S = 2.0           # at most one write per this while a transcript is RUNNING
SOURCE_MTIME_TOLERANCE_S = 0.001
RELOCATE_DURATION_TOLERANCE_S = 0.5

QUEUED = 'queued'
RUNNING = 'running'
DONE = 'done'
FAILED = 'failed'
CANCELLED = 'cancelled'
INTERRUPTED = 'interrupted'
STATUSES = (QUEUED, RUNNING, DONE, FAILED, CANCELLED, INTERRUPTED)

# A status no worker can own after a restart: reported as INTERRUPTED when read from disk.
_LIVE = (QUEUED, RUNNING)
_ID_PATTERN = re.compile(r'^[0-9a-f-]+$')


def transcripts_dir(environ=None):
    """The transcripts folder: `transcripts/` next to `models/`, under whichever local data
    folder the rename rule picks (WhisperWriter on an upgraded machine, WhisperNib on a new
    one; app_paths.app_dir_candidates, #44). Chosen exactly as the models folder is, so the
    two never end up in different folders. Never created here."""
    from whisperwriter import models
    return os.path.join(os.path.dirname(models.models_dir(environ)), 'transcripts')


def _model_label(model):
    """The model file's basename (whisper.cpp) or the model name (faster-whisper), never a
    full path (plan open question 12). Both path separators: a Windows path may be read on
    Linux in a test, and the label only has to be stable."""
    return re.split(r'[\\/]', str(model or ''))[-1]


@dataclass
class TranscriptCue:
    start: float
    end: float
    recognized: str
    edited: str = None

    @property
    def text(self):
        return self.edited if self.edited is not None else self.recognized

    def as_cue(self):
        from whisperwriter.transcripts.subtitles import Cue
        return Cue(self.start, self.end, self.text)


@dataclass
class Transcript:
    id: str
    created: float
    source_path: str
    source_name: str
    source_size: int
    source_mtime: float
    duration_s: float
    model: str
    backend: str
    status: str = QUEUED
    error: str = None
    processed_s: float = 0.0
    cues: list = field(default_factory=list)
    drafts: dict = field(default_factory=dict)

    def to_json(self):
        data = dataclasses.asdict(self)
        data['format'] = FORMAT
        data['drafts'] = {str(index): text for index, text in self.drafts.items()}
        return data

    @classmethod
    def from_json(cls, data):
        """Raises ValueError for anything that is not a transcript this version can read."""
        try:
            if not isinstance(data, dict) or data['format'] > FORMAT:
                raise ValueError('unsupported transcript format')
            cues = [TranscriptCue(float(c['start']), float(c['end']), str(c['recognized']),
                                  None if c.get('edited') is None else str(c['edited']))
                    for c in data['cues']]
            drafts = {int(index): str(text) for index, text in data.get('drafts', {}).items()}
            status = data['status']
            if status not in STATUSES:
                raise ValueError(f'unknown status {status!r}')
            return cls(id=str(data['id']), created=float(data['created']),
                       source_path=str(data['source_path']), source_name=str(data['source_name']),
                       source_size=int(data['source_size']),
                       source_mtime=float(data['source_mtime']),
                       duration_s=None if data['duration_s'] is None else float(data['duration_s']),
                       model=str(data['model']), backend=str(data['backend']), status=status,
                       error=data.get('error'), processed_s=float(data.get('processed_s', 0.0)),
                       cues=cues, drafts=drafts)
        except (KeyError, TypeError, AttributeError) as e:
            raise ValueError(f'malformed transcript: {e!r}') from e


class TranscriptStore(QObject):
    """Create / list / load / edit / delete transcripts. GUI thread only: the single writer.

    The in-memory object is the truth while this store lives; the disk copy follows it
    (atomically, temp file + os.replace). Appended cues of a RUNNING transcript are written at
    most once per SAVE_INTERVAL_S; a status change, an edit, a draft of a finished transcript
    and a delete are written at once. `flush()` writes whatever is still held back (at exit)."""

    listChanged = Signal()
    transcriptChanged = Signal(str)

    def __init__(self, root=None, parent=None, environ=None, clock=time.time,
                 monotonic=time.monotonic):
        super().__init__(parent)
        self.root = root if root is not None else transcripts_dir(environ)
        self._clock = clock
        self._monotonic = monotonic
        self._cache = {}              # id -> Transcript, everything this store has touched
        self._dirty = set()           # ids whose latest state is not on disk yet
        self._last_write = {}         # id -> monotonic time of the last write
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.flush)

    # -- reading ---------------------------------------------------------------------------

    def list(self):
        """Every readable transcript, newest first. An unreadable file is skipped and logged."""
        found = []
        try:
            names = sorted(os.listdir(self.root))
        except OSError:
            names = []
        for name in names:
            if not os.path.isfile(self._path(name)) and name not in self._cache:
                continue
            try:
                found.append(self.load(name))
            except (KeyError, OSError, ValueError) as e:
                print(f'transcripts: skipped {name!r}: {e}')
        found.sort(key=lambda t: (t.created, t.id), reverse=True)
        return found

    def load(self, tid):
        """The transcript `tid` (KeyError when there is none, ValueError / OSError when its
        file cannot be read). A QUEUED / RUNNING one read from disk is INTERRUPTED: no worker
        can own it at start-up."""
        cached = self._cache.get(tid)
        if cached is not None:
            return cached
        if not _ID_PATTERN.match(str(tid)):
            raise KeyError(tid)
        try:
            with open(self._path(tid), encoding='utf-8') as f:
                data = json.load(f)
        except FileNotFoundError:
            raise KeyError(tid) from None
        transcript = Transcript.from_json(data)
        if transcript.id != tid:
            raise ValueError(f'id {transcript.id!r} does not match its folder {tid!r}')
        if transcript.status in _LIVE:
            transcript.status = INTERRUPTED
        self._cache[tid] = transcript
        return transcript

    def source_state(self, transcript):
        """'ok', or 'missing' when the path is gone or the file is not the one transcribed
        (another size or modification time): never play the wrong audio (plan Review Focus 5)."""
        try:
            info = os.stat(transcript.source_path)
        except OSError:
            return 'missing'
        if info.st_size != transcript.source_size:
            return 'missing'
        if abs(info.st_mtime - transcript.source_mtime) > SOURCE_MTIME_TOLERANCE_S:
            return 'missing'
        return 'ok'

    # -- writing ---------------------------------------------------------------------------

    def create(self, source_path, duration_s, model, backend):
        gui_thread.assert_gui_thread('TranscriptStore.create')
        info = os.stat(source_path)
        created = self._clock()
        transcript = Transcript(
            id=f'{int(created * 1000):x}-{uuid.uuid4().hex[:8]}', created=created,
            source_path=source_path, source_name=os.path.basename(source_path),
            source_size=info.st_size, source_mtime=info.st_mtime, duration_s=duration_s,
            model=_model_label(model), backend=backend)
        self._cache[transcript.id] = transcript
        self._write(transcript)
        self.listChanged.emit()
        return transcript

    def append_cues(self, tid, cues, processed_s):
        gui_thread.assert_gui_thread('TranscriptStore.append_cues')
        transcript = self.load(tid)
        transcript.cues.extend(cues)
        transcript.processed_s = processed_s
        self._save(transcript)
        self.transcriptChanged.emit(tid)

    def set_status(self, tid, status, error=None):
        gui_thread.assert_gui_thread('TranscriptStore.set_status')
        if status not in STATUSES:
            raise ValueError(f'unknown status {status!r}')
        transcript = self.load(tid)
        transcript.status = status
        transcript.error = error
        self._save(transcript, immediate=True)
        self.transcriptChanged.emit(tid)
        self.listChanged.emit()

    def set_edit(self, tid, index, text):
        """The user's text for cue `index`; the recognised text when it is the same (the edit
        is then not an edit)."""
        gui_thread.assert_gui_thread('TranscriptStore.set_edit')
        transcript = self.load(tid)
        cue = transcript.cues[index]
        cue.edited = None if text == cue.recognized else text
        self._save(transcript, immediate=True)
        self.transcriptChanged.emit(tid)

    def set_draft(self, tid, index, text):
        """Unsubmitted text typed for cue `index`; None removes it."""
        gui_thread.assert_gui_thread('TranscriptStore.set_draft')
        transcript = self.load(tid)
        if text is None:
            transcript.drafts.pop(index, None)
        else:
            transcript.drafts[index] = text
        self._save(transcript)
        self.transcriptChanged.emit(tid)

    def delete(self, ids):
        gui_thread.assert_gui_thread('TranscriptStore.delete')
        for tid in ids:
            self._cache.pop(tid, None)
            self._dirty.discard(tid)
            self._last_write.pop(tid, None)
            if not _ID_PATTERN.match(str(tid)):
                continue            # never build a path from something that is not an id
            shutil.rmtree(os.path.join(self.root, tid), ignore_errors=True)
        self.listChanged.emit()

    def relocate(self, tid, new_path, duration_s):
        """Point a transcript at its source file in a new place. Accepted only for a file of
        the same size whose duration is within 0.5 s of the recorded one."""
        gui_thread.assert_gui_thread('TranscriptStore.relocate')
        transcript = self.load(tid)
        try:
            info = os.stat(new_path)
        except OSError:
            return False
        if info.st_size != transcript.source_size:
            return False
        if duration_s is None or transcript.duration_s is None:
            return False
        if abs(duration_s - transcript.duration_s) > RELOCATE_DURATION_TOLERANCE_S:
            return False
        transcript.source_path = new_path
        transcript.source_name = os.path.basename(new_path)
        transcript.source_mtime = info.st_mtime
        self._save(transcript, immediate=True)
        self.transcriptChanged.emit(tid)
        return True

    def flush(self):
        """Write every transcript whose latest state is held back."""
        self._timer.stop()
        for tid in list(self._dirty):
            transcript = self._cache.get(tid)
            if transcript is not None:
                self._write(transcript)
            else:
                self._dirty.discard(tid)

    # -- files -----------------------------------------------------------------------------

    def _path(self, tid):
        return os.path.join(self.root, tid, FILE_NAME)

    def _save(self, transcript, immediate=False):
        """Write now, or hold the write back while the job is still appending (at most one
        write per SAVE_INTERVAL_S)."""
        if immediate or transcript.status != RUNNING:
            self._write(transcript)
            return
        wait = SAVE_INTERVAL_S - (self._monotonic() - self._last_write.get(transcript.id, -1e9))
        if wait <= 0:
            self._write(transcript)
            return
        self._dirty.add(transcript.id)
        if not self._timer.isActive():
            self._timer.start(max(1, int(wait * 1000)))

    def _write(self, transcript):
        """Atomically: temp file next to the target, then os.replace. A failure is printed and
        the transcript stays dirty, so the next write retries; it is never raised into a slot."""
        path = self._path(transcript.id)
        tmp = f'{path}.tmp'
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(transcript.to_json(), f, indent=1, ensure_ascii=False)
            os.replace(tmp, path)
        except OSError as e:
            print(f'transcripts: could not save {transcript.id}: {e}')
            self._dirty.add(transcript.id)
            return
        self._dirty.discard(transcript.id)
        self._last_write[transcript.id] = self._monotonic()
