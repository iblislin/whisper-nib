# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The transcript store (#14, plan Task 4): one JSON file per transcript under
`<local data dir>/transcripts/<id>/transcript.json`, and the single writer behind it.

Single-writer rule (plan Review Focus 1): only `TranscriptStore`, on the GUI thread, writes
these files. The job pipeline only emits cues and the queue hands them to `append_cues`, so a
user's edit of cue 3 and the arrival of cue 40 are two mutations of ONE in-memory object that
is then saved whole; neither can overwrite the other. Nothing here touches corrections.jsonl /
corrections-weak.jsonl or recordings/index.tsv.

The lines of a transcript are in memory only while somebody needs them (#324): the list gets a
`TranscriptHead`, and `load` a whole `Transcript`, which goes when its last user lets go of it. The
store itself holds on to one that is queued, running or recording, or that is not saved.

A transcript of a FILE stores no audio. A transcript of a RECORDING (#216, format 2) has its
sound in its own folder; `source_path` of one is computed from the folder and `audio`, and is
never stored.
"""
import dataclasses
import errno
import json
import os
import re
import shutil
import time
import uuid
import weakref
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, QTimer, Signal

from whisperwriter import gui_thread, simulate

FORMAT = 1                      # a file transcript: written as before format 2 existed
RECORDING_FORMAT = 2
FILE_NAME = 'transcript.json'
SAVE_INTERVAL_S = 2.0           # at most one write per this while a transcript is RUNNING
RECORDING_SAVE_INTERVAL_S = 10.0
SOURCE_MTIME_TOLERANCE_S = 0.001
RELOCATE_DURATION_TOLERANCE_S = 0.5

QUEUED = 'queued'
RUNNING = 'running'
DONE = 'done'
FAILED = 'failed'
CANCELLED = 'cancelled'
INTERRUPTED = 'interrupted'
RECORDING = 'recording'
STATUSES = (QUEUED, RUNNING, DONE, FAILED, CANCELLED, INTERRUPTED, RECORDING)

KIND_FILE, KIND_RECORDING = 'file', 'recording'

# A status no worker can own after a restart: reported as INTERRUPTED when read from disk.
_LIVE = (QUEUED, RUNNING, RECORDING)
# The keys of a Transcript that a file transcript's JSON does not have.
_RECORDING_FIELDS = ('kind', 'audio', 'audio_removed', 'live_text', 'reviewed_s', 'pending')
# The names that sound of a recording can have in its folder (transcripts.session_audio).
_WHOLE_AUDIO = ('audio.wav', 'audio.flac')
_AUDIO_NAMES = (*_WHOLE_AUDIO, 'audio.flac.part')
_ID_PATTERN = re.compile(r'^[0-9a-f-]+$')
DELETING_PREFIX = '.deleting-'


def transcripts_dir(environ=None):
    """The transcripts folder: `transcripts/` next to `models/`, under whichever local data
    folder the rename rule picks (WhisperWriter on an upgraded machine, WhisperNib on a new
    one; app_paths.app_dir_candidates, #44). Chosen exactly as the models folder is, so the
    two never end up in different folders. Never created here."""
    from whisperwriter import models
    return os.path.join(os.path.dirname(models.models_dir(environ)), 'transcripts')


def finish_deletions(root):
    """Remove the transcripts whose deletion an earlier run began (#354). At start-up, on a worker;
    returns how many are left."""
    left = 0
    try:
        names = os.listdir(root)
    except OSError:
        return 0
    for name in names:
        if name.startswith(DELETING_PREFIX) and _ID_PATTERN.match(name[len(DELETING_PREFIX):]):
            shutil.rmtree(os.path.join(root, name), ignore_errors=True)
            left += os.path.lexists(os.path.join(root, name))
    return left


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
    kind: str = KIND_FILE
    audio: str = None           # a file NAME in the transcript's folder; recordings only
    # The user deleted the sound: written before the first file goes, and it stays, so sound that a
    # crash or a conversion left in the folder is removed at the next start (finish_audio_removal).
    audio_removed: bool = False
    # The text was begun while the recording ran: live_job cut it, and must also continue it.
    live_text: bool = False
    reviewed_s: float = 0.0     # how far the second pass is done
    # [[start_s, end_s, first_cue, end_cue], ...]: sentences not reviewed; end_cue is exclusive
    pending: list = field(default_factory=list)

    def to_json(self):
        data = dataclasses.asdict(self)
        if self.kind == KIND_RECORDING:
            del data['source_path']
            data['format'] = RECORDING_FORMAT
        else:
            for key in _RECORDING_FIELDS:
                del data[key]
            data['format'] = FORMAT
        data['drafts'] = {str(index): text for index, text in self.drafts.items()}
        return data

    @classmethod
    def from_json(cls, data):
        """Raises ValueError for anything that is not a transcript this version can read."""
        try:
            if not isinstance(data, dict) or data['format'] > RECORDING_FORMAT:
                raise ValueError('unsupported transcript format')
            recording = data['format'] > FORMAT
            if recording and data['kind'] != KIND_RECORDING:
                raise ValueError('unsupported transcript format')
            extra = {}
            if recording:
                audio = data['audio']
                if audio is not None and not _is_file_name(audio):
                    raise ValueError('the audio of a recording is not a file name')
                extra = dict(kind=KIND_RECORDING, audio=audio,
                             audio_removed=bool(data.get('audio_removed', False)),
                             live_text=bool(data.get('live_text', False)),
                             reviewed_s=float(data['reviewed_s']),
                             pending=[[float(start), float(end), int(first), int(last)]
                                      for start, end, first, last in data['pending']])
            cues = [TranscriptCue(float(c['start']), float(c['end']), str(c['recognized']),
                                  None if c.get('edited') is None else str(c['edited']))
                    for c in data['cues']]
            drafts = {int(index): str(text) for index, text in data.get('drafts', {}).items()}
            status = data['status']
            if status not in STATUSES:
                raise ValueError(f'unknown status {status!r}')
            return cls(id=str(data['id']), created=float(data['created']),
                       source_path='' if recording else str(data['source_path']),
                       source_name=str(data['source_name']),
                       source_size=int(data['source_size']),
                       source_mtime=float(data['source_mtime']),
                       duration_s=None if data['duration_s'] is None else float(data['duration_s']),
                       model=str(data['model']), backend=str(data['backend']), status=status,
                       error=data.get('error'), processed_s=float(data.get('processed_s', 0.0)),
                       cues=cues, drafts=drafts, **extra)
        except (KeyError, TypeError, AttributeError) as e:
            raise ValueError(f'malformed transcript: {e!r}') from e


@dataclass
class TranscriptHead:
    """What the list shows of a transcript, without its lines. A class of its own: it cannot be
    written, so a transcript never loses its lines through one."""
    id: str
    created: float
    source_path: str
    source_name: str
    source_size: int
    source_mtime: float
    duration_s: float
    status: str
    error: str
    processed_s: float
    kind: str
    audio: str
    audio_removed: bool
    pending: bool               # whether a sentence waits for the second pass
    line_count: int

    @classmethod
    def of(cls, transcript, line_count=None):
        same = {f.name: getattr(transcript, f.name) for f in dataclasses.fields(cls)
                if f.name not in ('pending', 'line_count')}
        return cls(pending=bool(transcript.pending),
                   line_count=len(transcript.cues) if line_count is None else line_count, **same)


def _without_lines(raw):
    """(the JSON of a transcript file with an empty list of cues, how many there were); None for a
    file that is not laid out as `_write` does it. For 1,000 hours it takes 0.25 s, and reading every
    file whole 1.6 s. A line break inside a text is escaped in JSON, so no text looks like the layout."""
    eol = b'\r\n' if raw.startswith(b'{\r\n') else b'\n'         # written on Windows
    mark = eol + b' "cues": ['
    start = raw.find(mark) + len(mark)
    if start < len(mark):
        return None
    end = start if raw[start:start + 1] == b']' else raw.find(eol + b' ]', start)
    if end < 0:
        return None
    return raw[:start] + raw[end:], raw.count(eol + b'  {', start, end)


def _is_file_name(name):
    """A bare file name: a path built from it stays in the folder it is joined to."""
    return (isinstance(name, str) and name not in ('', '.', '..')
            and not re.search(r'[\\/:]', name))


class TranscriptStore(QObject):
    """Create / list / load / edit / delete transcripts. GUI thread only: the single writer.

    The in-memory object is the truth while it lives, and there is never a second one of the same
    transcript; the disk copy follows it (atomically, temp file + os.replace). Appended cues of a
    RUNNING transcript are written at most once per SAVE_INTERVAL_S; cues, drafts and reviews of a
    RECORDING one at most once per RECORDING_SAVE_INTERVAL_S; a status change, an edit, a draft or
    review of a finished transcript and a delete are written at once. `flush()` writes whatever is
    still held back (at exit)."""

    listChanged = Signal()
    transcriptChanged = Signal(str)

    def __init__(self, root=None, parent=None, environ=None, clock=time.time,
                 monotonic=time.monotonic):
        super().__init__(parent)
        self.root = root if root is not None else transcripts_dir(environ)
        self._clock = clock
        self._monotonic = monotonic
        self._cache = weakref.WeakValueDictionary()     # id -> Transcript, all that somebody uses
        self._held = {}               # id -> Transcript that must not go: live, or not on disk yet
        self._heads = {}              # id -> TranscriptHead, as on disk
        self._dirty = set()           # ids whose latest state is not on disk yet
        self._last_write = {}         # id -> monotonic time of the last write
        self.delete_error = None      # why the last delete() left something
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._write_running)
        # A timer of its own: neither interval can shorten or lengthen the other.
        self._recording_timer = QTimer(self)
        self._recording_timer.setSingleShot(True)
        self._recording_timer.timeout.connect(self._write_recording)

    # -- reading ---------------------------------------------------------------------------

    def list(self):
        """The TranscriptHead of every readable transcript, newest first. An unreadable file is
        skipped and logged."""
        found = []
        try:
            names = sorted(os.listdir(self.root))
        except OSError:
            names = []
        for name in names:
            if name.startswith(DELETING_PREFIX):
                continue
            if not os.path.isfile(self._path(name)) and name not in self._held:
                continue
            try:
                found.append(self.head(name))
            except (KeyError, OSError, ValueError) as e:
                print(f'transcripts: skipped {name!r}: {e}')
        found.sort(key=lambda t: (t.created, t.id), reverse=True)
        return found

    def head(self, tid):
        """The TranscriptHead of `tid`, as it is now. Raises what `load` raises; does not load the
        lines."""
        transcript = self._cache.get(tid)
        if transcript is not None:
            return TranscriptHead.of(transcript)
        if tid not in self._heads:
            self._heads[tid] = self._read_head(tid)
        return self._heads[tid]

    def load(self, tid):
        """The transcript `tid` (KeyError when there is none, ValueError / OSError when its
        file cannot be read). A QUEUED / RUNNING one read from disk is INTERRUPTED: no worker
        can own it at start-up. Who wants only what the list shows asks for the `head`."""
        cached = self._cache.get(tid)
        if cached is not None:
            return cached
        transcript = self._from_json(tid, json.loads(self._read(tid)))
        self._cache[tid] = transcript
        self._heads[tid] = TranscriptHead.of(transcript)
        return transcript

    def _read_head(self, tid):
        raw = self._read(tid)
        short = _without_lines(raw)
        if short is not None:
            try:
                return TranscriptHead.of(self._from_json(tid, json.loads(short[0])), short[1])
            except ValueError:
                pass                # the whole file says what is wrong
        return TranscriptHead.of(self._from_json(tid, json.loads(raw)))

    def _read(self, tid):
        if not _ID_PATTERN.match(str(tid)):
            raise KeyError(tid)
        try:
            with open(self._path(tid), 'rb') as f:
                return f.read()
        except FileNotFoundError:
            raise KeyError(tid) from None

    def _from_json(self, tid, data):
        transcript = Transcript.from_json(data)
        if transcript.id != tid:
            raise ValueError(f'id {transcript.id!r} does not match its folder {tid!r}')
        if transcript.kind == KIND_RECORDING:
            transcript.source_path = self._audio_path(transcript)
        if transcript.status in _LIVE:
            transcript.status = INTERRUPTED
        return transcript

    def folder(self, tid):
        """The folder of transcript `tid` (KeyError for something that is not an id)."""
        if not _ID_PATTERN.match(str(tid)):
            raise KeyError(tid)
        return os.path.join(self.root, tid)

    def source_state(self, transcript):
        """'ok', or 'missing' when the path is gone or the file is not the one transcribed
        (another size or modification time): never play the wrong audio (plan Review Focus 5).
        A recording's sound is its own: 'ok' when the file is there."""
        if transcript.kind == KIND_RECORDING:
            return 'ok' if os.path.isfile(transcript.source_path) else 'missing'
        try:
            info = os.stat(transcript.source_path)
        except OSError:
            return 'missing'
        if info.st_size != transcript.source_size:
            return 'missing'
        if abs(info.st_mtime - transcript.source_mtime) > SOURCE_MTIME_TOLERANCE_S:
            return 'missing'
        return 'ok'

    def find_sound(self, transcript):
        """The name of the sound of a recording that is really there, None without one.

        Not always `audio`: a conversion to FLAC removes the WAV on its thread, and the new name
        comes a moment later, on the GUI thread (recording_files.FlacKeeper). Nothing that the user
        deleted is found."""
        if transcript.kind != KIND_RECORDING or transcript.audio is None or transcript.audio_removed:
            return None
        for name in (transcript.audio, *_WHOLE_AUDIO):
            if os.path.isfile(os.path.join(self.folder(transcript.id), name)):
                return name
        return None

    # -- writing ---------------------------------------------------------------------------

    def create(self, source_path, duration_s, model, backend):
        gui_thread.assert_gui_thread('TranscriptStore.create')
        info = os.stat(source_path)
        tid, created = self._new_id()
        transcript = Transcript(
            id=tid, created=created,
            source_path=source_path, source_name=os.path.basename(source_path),
            source_size=info.st_size, source_mtime=info.st_mtime, duration_s=duration_s,
            model=_model_label(model), backend=backend)
        self._cache[transcript.id] = transcript
        self._write(transcript)
        self.listChanged.emit()
        return transcript

    def create_recording(self, name, model, backend):
        """A new transcript of a recording, in status RECORDING, with its folder, which only the
        user can read (POSIX). OSError when the folder cannot be made."""
        gui_thread.assert_gui_thread('TranscriptStore.create_recording')
        tid, created = self._new_id()
        folder = self.folder(tid)
        os.makedirs(self.root, exist_ok=True)
        os.mkdir(folder, 0o700)
        os.chmod(folder, 0o700)         # mkdir's mode is subject to the umask
        transcript = Transcript(
            id=tid, created=created, source_path='', source_name=name, source_size=0,
            source_mtime=0.0, duration_s=None, model=_model_label(model), backend=backend,
            status=RECORDING, kind=KIND_RECORDING)
        self._cache[tid] = transcript
        self._write(transcript)
        self.listChanged.emit()
        return transcript

    def set_audio(self, tid, file_name, duration_s):
        """The sound of a recording: a file name in its folder, or None."""
        gui_thread.assert_gui_thread('TranscriptStore.set_audio')
        transcript = self.load(tid)
        if transcript.kind != KIND_RECORDING:
            raise ValueError('only a recording has its own audio')
        if file_name is not None and not _is_file_name(file_name):
            raise ValueError('the audio of a recording is a file name')
        transcript.audio = file_name
        if file_name is not None:
            transcript.audio_removed = False    # sound that somebody names is not to be removed
        transcript.source_path = self._audio_path(transcript)
        transcript.duration_s = duration_s
        self._save(transcript, immediate=True)
        self.transcriptChanged.emit(tid)
        self.listChanged.emit()         # the length, and whether it can be continued, are in the list

    def mark_live_text(self, tid):
        """The live job begins to make the text of this recording."""
        gui_thread.assert_gui_thread('TranscriptStore.mark_live_text')
        transcript = self.load(tid)
        if transcript.kind != KIND_RECORDING:
            raise ValueError('only a recording has live text')
        transcript.live_text = True
        self._save(transcript, immediate=True)

    def append_cues(self, tid, cues, processed_s, sentence=None):
        """`sentence` (start_s, end_s), for a recording: these cues are a sentence that the
        second pass has not reviewed."""
        gui_thread.assert_gui_thread('TranscriptStore.append_cues')
        transcript = self.load(tid)
        if sentence is not None and transcript.kind != KIND_RECORDING:
            raise ValueError('only a recording has sentences to review')
        first = len(transcript.cues)
        transcript.cues.extend(cues)
        if sentence is not None:
            transcript.pending.append([sentence[0], sentence[1], first, len(transcript.cues)])
        transcript.processed_s = processed_s
        self._save(transcript)
        self.transcriptChanged.emit(tid)

    def review(self, tid, texts, reviewed_s, busy=()):
        """The second pass: `texts` {cue index: text} replaces `recognized` only, and not of a
        line the user edited, has a draft for or is busy with (`busy`: indexes), nor with an empty
        text. The count and the times of the cues never change. In the same write `reviewed_s`
        moves forward and the pending sentences that end at or before it are dropped. Returns the
        indexes changed."""
        gui_thread.assert_gui_thread('TranscriptStore.review')
        transcript = self.load(tid)
        changed = []
        for index, text in sorted(texts.items()):
            if not 0 <= index < len(transcript.cues) or not text.strip():
                continue
            cue = transcript.cues[index]
            if cue.edited is not None or index in transcript.drafts or index in busy:
                continue
            if cue.recognized != text:
                cue.recognized = text
                changed.append(index)
        transcript.reviewed_s = max(transcript.reviewed_s, reviewed_s)
        transcript.pending = [sentence for sentence in transcript.pending
                              if sentence[1] > transcript.reviewed_s]
        self._save(transcript)
        self.transcriptChanged.emit(tid)
        return changed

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
        """Returns the ids whose folder could not be removed: those stay in the list, and
        `delete_error` says why the first of them did (an OSError).

        A folder is renamed before anything in it goes (#354). A program that dies on the way leaves
        one that no list shows, and `finish_deletions` removes it at the next start."""
        gui_thread.assert_gui_thread('TranscriptStore.delete')
        failed = []
        self.delete_error = None
        for tid in ids:
            if not _ID_PATTERN.match(str(tid)):
                continue            # never build a path from something that is not an id
            try:
                transcript = self.load(tid)         # before: a removal in part takes the file
            except (KeyError, OSError, ValueError):
                transcript = None
            error = self._remove_folder(tid)
            if error is not None:
                self.delete_error = self.delete_error or error
                failed.append(tid)
                if transcript is not None:
                    self._write(transcript)
                continue
            for known in (self._cache, self._held, self._heads):
                known.pop(tid, None)
            self._dirty.discard(tid)
            self._last_write.pop(tid, None)
        self.listChanged.emit()
        return failed

    def _remove_folder(self, tid):
        """None, or the OSError that kept the folder of `tid`, which is then under its name again."""
        folder = os.path.join(self.root, tid)
        going = os.path.join(self.root, DELETING_PREFIX + tid)
        try:
            simulate.fire('transcript-delete')
            os.rename(folder, going)
        except FileNotFoundError:
            return None
        except OSError as error:
            return error
        try:
            shutil.rmtree(going)
            if os.path.lexists(going):
                raise OSError(errno.ENOTEMPTY, 'the folder is still there', going)
            return None
        except OSError as error:
            try:
                os.rename(going, folder)
            except OSError:         # finish_deletions tries again
                pass
            return error

    def delete_audio(self, tid):
        """Remove the sound of a recording and keep its text. False when sound is left: a file
        that cannot be removed, a recording still running, or the transcript of a file, whose
        source is the user's and is never touched.

        `audio_removed` is on the disk before the first file goes: a program that dies on the way
        finishes at its next start (transcripts.recording_files.recover)."""
        gui_thread.assert_gui_thread('TranscriptStore.delete_audio')
        transcript = self.load(tid)
        if transcript.kind != KIND_RECORDING or transcript.status == RECORDING:
            return False
        transcript.audio_removed = True
        self._save(transcript, immediate=True)
        removed = self.finish_audio_removal(tid)
        if not removed:                 # the user is told, and has the sound that is left
            transcript.audio_removed = False
            self._save(transcript, immediate=True)
        return removed

    def finish_audio_removal(self, tid):
        """Remove every sound of a recording that is marked `audio_removed`, also what a conversion
        left; False when a file cannot be removed: the mark stays then. Does nothing without it."""
        gui_thread.assert_gui_thread('TranscriptStore.finish_audio_removal')
        transcript = self.load(tid)
        if not transcript.audio_removed:
            return False
        folder = self.folder(tid)
        try:
            parts = {name for name in os.listdir(folder) if name.endswith('.part')}
        except OSError:
            parts = set()
        removed = True
        for name in sorted({*_AUDIO_NAMES, *parts, transcript.audio} - {None}):
            try:
                os.remove(os.path.join(folder, name))
            except FileNotFoundError:
                pass
            except OSError as e:
                print(f'transcripts: could not remove the audio of {tid}: error {e.errno}')
                removed = False
        if removed and transcript.audio is not None:
            self.set_audio(tid, None, transcript.duration_s)
        return removed

    def relocate(self, tid, new_path, duration_s):
        """Point a transcript at its source file in a new place. Accepted only for a file of
        the same size whose duration is within 0.5 s of the recorded one."""
        gui_thread.assert_gui_thread('TranscriptStore.relocate')
        transcript = self.load(tid)
        if transcript.kind == KIND_RECORDING:
            return False            # its sound is in its own folder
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
        self._recording_timer.stop()
        self._write_held_back()

    # -- files -----------------------------------------------------------------------------

    def _new_id(self):
        created = self._clock()
        return f'{int(created * 1000):x}-{uuid.uuid4().hex[:8]}', created

    def _audio_path(self, transcript):
        if transcript.audio is None:
            return ''
        return os.path.join(self.root, transcript.id, transcript.audio)

    def _path(self, tid):
        return os.path.join(self.root, tid, FILE_NAME)

    # Two methods and no lambda over `self`: a connected lambda keeps the store alive for ever.
    def _write_running(self):
        self._write_held_back(recordings=False)

    def _write_recording(self):
        self._write_held_back(recordings=True)

    def _write_held_back(self, recordings=None):
        """Write what is held back: all of it, or only what one of the two timers is for."""
        for tid in list(self._dirty):
            transcript = self._held.get(tid)
            if transcript is None:
                self._dirty.discard(tid)
            elif recordings is None or recordings == (transcript.status == RECORDING):
                self._write(transcript)

    def _save(self, transcript, immediate=False):
        """Write now, or hold the write back while the job is still appending (at most one
        write per SAVE_INTERVAL_S, RECORDING_SAVE_INTERVAL_S while recording)."""
        if immediate or transcript.status not in (RUNNING, RECORDING):
            self._write(transcript)
            return
        recording = transcript.status == RECORDING
        interval = RECORDING_SAVE_INTERVAL_S if recording else SAVE_INTERVAL_S
        wait = interval - (self._monotonic() - self._last_write.get(transcript.id, -1e9))
        if wait <= 0:
            self._write(transcript)
            return
        self._dirty.add(transcript.id)
        self._hold(transcript)
        timer = self._recording_timer if recording else self._timer
        # Started again for a recording: a write in between moves its deadline.
        if recording or not timer.isActive():
            timer.start(max(1, round(wait * 1000)))

    def _hold(self, transcript):
        """Keep a transcript in memory whose lines are still coming or are not on disk; let go of it
        otherwise: it stays only as long as somebody else, such as the open page, has it."""
        if transcript.status in _LIVE or transcript.id in self._dirty:
            self._held[transcript.id] = transcript
        else:
            self._held.pop(transcript.id, None)

    def _write(self, transcript):
        """Atomically: temp file next to the target, then os.replace. A failure is printed and
        the transcript stays dirty, so the next write retries; it is never raised into a slot."""
        path = self._path(transcript.id)
        tmp = f'{path}.tmp'
        self._dirty.add(transcript.id)      # first: whatever goes wrong below, it stays in memory
        self._hold(transcript)
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            # Not json.dump(): it writes piece by piece, which takes longer than all the rest.
            text = json.dumps(transcript.to_json(), indent=1, ensure_ascii=False)
            with open(tmp, 'w', encoding='utf-8') as f:
                f.write(text)
            os.replace(tmp, path)
        except (OSError, ValueError) as e:      # ValueError: a text that UTF-8 cannot hold
            print(f'transcripts: could not save {transcript.id}: {e}')
            return
        self._dirty.discard(transcript.id)
        self._heads[transcript.id] = TranscriptHead.of(transcript)
        self._hold(transcript)
        self._last_write[transcript.id] = self._monotonic()
