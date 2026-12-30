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
import json
import math
import os
import re
import time
import uuid
import weakref
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, QTimer, Signal, Slot

from whispernib import gui_thread, simulate
from whispernib.transcripts import folders, unsaved_copies
from whispernib.transcripts.folders import FILE_NAME, transcripts_dir
from whispernib.transcripts.folders import ID_PATTERN as _ID_PATTERN

FORMAT = 1                     # a file transcript: written as before format 2 existed
RECORDING_FORMAT = 2
SAVE_INTERVAL_S = 2.0           # at most one write per this while a transcript is RUNNING
RECORDING_SAVE_INTERVAL_S = 10.0
# What could not be saved is tried again (#351): soon, because on Windows a virus scanner or a backup
# holds a file for a moment, and the user is told only when that fails too; then at a slow pace. A
# try with a transcript of an hour takes a few ms, and no timer runs when all is saved.
RETRY_SOON_MS = 1000
RETRY_MS = 30000
SOURCE_MTIME_TOLERANCE_S = 0.001
RELOCATE_DURATION_TOLERANCE_S = 0.5
LAST_DATE_S = 32503680000.0     # the year 3000: Windows makes no date of a later one
LONGEST_S = 1e9                 # 30 years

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


def _model_label(model):
    """The model file's basename (whisper.cpp) or the model name (a server's), never a
    full path (plan open question 12). Both path separators: a Windows path may be read on
    Linux in a test, and the label only has to be stable."""
    return re.split(r'[\\/]', str(model or ''))[-1]


def _finite(value):
    """The number of a file as a float; ValueError for infinity and NaN, which JSON can hold (`1e309`)
    and which break every sum and every text made of them (#359)."""
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f'not a number that can be used: {value!r}')
    return number


def _shown(value, most, otherwise):
    """A number that the list only shows: a damaged one is `otherwise`, and the text is still there."""
    try:
        number = float(value)
    except OverflowError:
        return otherwise
    return number if 0 <= number <= most else otherwise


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
        from whispernib.transcripts.subtitles import Cue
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
    # This waits for an engine that does not come by itself (no model, API mode, a failed engine): the next
    # program takes it up again by itself (queue.go_on_from_before). In the file only when it is true; any
    # new status ends it.
    goes_on: bool = False

    def to_json(self):
        data = dataclasses.asdict(self)
        if not self.goes_on:
            del data['goes_on']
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
                             reviewed_s=_finite(data['reviewed_s']),
                             pending=[[_finite(start), _finite(end), int(first), int(last)]
                                      for start, end, first, last in data['pending']])
            cues = [TranscriptCue(_finite(c['start']), _finite(c['end']), str(c['recognized']),
                                  None if c.get('edited') is None else str(c['edited']))
                    for c in data['cues']]
            drafts = {int(index): str(text) for index, text in data.get('drafts', {}).items()}
            status = data['status']
            if status not in STATUSES:
                raise ValueError(f'unknown status {status!r}')
            length = data['duration_s']
            return cls(id=str(data['id']), created=_shown(data['created'], LAST_DATE_S, 0.0),
                       source_path='' if recording else str(data['source_path']),
                       source_name=str(data['source_name']),
                       source_size=int(data['source_size']),
                       source_mtime=_finite(data['source_mtime']),
                       duration_s=None if length is None else _shown(length, LONGEST_S, None),
                       model=str(data['model']), backend=str(data['backend']), status=status,
                       error=data.get('error'), processed_s=_finite(data.get('processed_s', 0.0)),
                       cues=cues, drafts=drafts, goes_on=data.get('goes_on') is True, **extra)
        except (KeyError, TypeError, AttributeError, OverflowError) as e:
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
    goes_on: bool               # see Transcript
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


def _has_all_text_of(later, older):
    """Whether no line, edit or draft of `older` is only there."""
    if len(older.cues) > len(later.cues):
        return False
    for old, new in zip(older.cues, later.cues):
        if (old.start, old.end, old.recognized) != (new.start, new.end, new.recognized):
            return False
        if old.edited is not None and old.edited != new.edited:
            return False
    return all(text == later.drafts.get(index)
               or (0 <= index < len(later.cues) and text == later.cues[index].text)
               for index, text in older.drafts.items())


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


class TranscriptStore(QObject):
    """Create / list / load / edit / delete transcripts. GUI thread only: the single writer.

    The in-memory object is the truth while it lives, and there is never a second one of the same
    transcript; the disk copy follows it (atomically, temp file + os.replace). Appended cues of a
    RUNNING transcript are written at most once per SAVE_INTERVAL_S; cues, drafts and reviews of a
    RECORDING one at most once per RECORDING_SAVE_INTERVAL_S; a status change, an edit, a draft or
    review of a finished transcript and a delete are written at once. `flush()` writes whatever is
    still held back (at exit).

    A write that fails (#351) leaves the text in memory and is tried again by itself (RETRY_MS), and
    whenever the user changes something. `unsaved()` are the transcripts it concerns; `saveFailed` says
    it once for each, `saveWorked` that it is over. Where only the rename failed, the whole new text
    lies in `transcript.json.tmp`: a later write never touches that file before it has a whole newer
    one, and the next start takes it over (`_take_beside`). For the end of the program see
    `save_copies`."""

    listChanged = Signal()
    transcriptChanged = Signal(str)
    saveFailed = Signal(str)
    saveWorked = Signal(str)        # of one that saveFailed named; also when it is deleted or given up

    def __init__(self, root=None, parent=None, environ=None, clock=time.time,
                 monotonic=time.monotonic, copy_places=None):
        super().__init__(parent)
        if copy_places is None:         # a folder of its own (a test) has nothing in the user's folders
            copy_places = (unsaved_copies.places(transcripts_dir(environ), environ) if root is None
                           else [unsaved_copies.beside(root)])
        self.root = root if root is not None else transcripts_dir(environ)
        self._copy_places = copy_places
        self._copies = None           # ids with a copy there; None: nobody has looked yet
        self._failed = {}             # id -> the exception of its last write, which failed
        self._told = set()            # those of them that saveFailed has named
        self._beside = {}             # id -> whether `.tmp`, whole, holds the latest state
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
        self._retry_timer = QTimer(self)
        self._retry_timer.setSingleShot(True)
        self._retry_timer.timeout.connect(self.retry)

    # -- reading ---------------------------------------------------------------------------

    def list(self):
        """The TranscriptHead of every readable transcript, newest first. An unreadable file is
        skipped and logged."""
        self._take_copies()
        found = []
        try:
            names = sorted(os.listdir(self.root))
        except OSError:
            names = []
        for name in names:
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
        self._take_copies()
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
        self._take_copies()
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
        newer = self._take_beside(tid)
        if newer is not None:
            return newer
        try:
            with open(self._path(tid), 'rb') as f:
                return f.read()
        except FileNotFoundError:
            raise KeyError(tid) from None

    def _take_beside(self, tid):
        """The content of a `transcript.json.tmp` that is whole and not older than transcript.json,
        which it then replaces; None without one. It is the last change of a program that could not
        rename it, or that died before it did. Without a transcript.json it is what a deletion that
        was cut short has left, and is not brought back."""
        path = self._path(tid)
        tmp = f'{path}.tmp'
        try:
            if os.stat(tmp).st_mtime_ns < os.stat(path).st_mtime_ns:
                return None
            with open(tmp, 'rb') as f:
                raw = f.read()
            self._from_json(tid, json.loads(raw))
        except (OSError, ValueError):       # none, or half a file
            return None
        try:
            os.replace(tmp, path)
            print(f'transcripts: {tid}: took over a change that had not been put in its place')
        except OSError:
            self._beside[tid] = True        # still held: the next write or start does it
        return raw

    def _take_copies(self):
        """Once, before anything is read: put back what the last end of the program could only save
        elsewhere (`save_copies`). One that cannot be put back now is in memory and unsaved. Before
        that, what the user deleted goes for good, so that no copy of it comes back."""
        if self._copies is not None:
            return
        self._copies = set()
        folders.finish(self.root, self._copy_places)
        for tid, copy in unsaved_copies.found(self._copy_places).items():
            if folders.is_open(self.root, tid):
                continue            # it could not be removed: no work of the user, which would be kept
            try:
                try:
                    with open(copy, 'rb') as f:
                        transcript = self._from_json(tid, json.loads(f.read()))
                    later = self._saved_after(tid, os.stat(copy).st_mtime_ns)
                except ValueError as e:         # damaged: nobody can say what is in it
                    print(f'transcripts: {tid}: a copy or its transcript cannot be read, and the '
                          f'copy is kept: {type(e).__name__}')
                    unsaved_copies.keep(copy)
                    continue
                if later is not None:
                    if _has_all_text_of(later, transcript):
                        unsaved_copies.remove(self._copy_places, tid, kept=False)
                    else:
                        print(f'transcripts: {tid}: a copy older than the transcript has a text of '
                              'its own, and is kept')
                        unsaved_copies.keep(copy)
                    continue
            except OSError as e:                # perhaps at the next start
                print(f'transcripts: {tid}: a copy stays where it is: {type(e).__name__}')
                continue
            self._copies.add(tid)
            self._cache[tid] = transcript
            self._write(transcript)

    def _saved_after(self, tid, written):
        """The transcript in its place, or whole beside it, when it is later than `written`; else None."""
        self._take_beside(tid)
        path = self._path(tid) + ('.tmp' if self._beside.get(tid) else '')
        try:
            if os.stat(path).st_mtime_ns <= written:
                return None
        except FileNotFoundError:
            return None
        with open(path, 'rb') as f:
            return self._from_json(tid, json.loads(f.read()))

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

    def dialog_start(self, transcript):
        """The folder that a file dialog of this transcript may propose: that of its source, '' when the
        source lies in the store. Those folders go with their transcripts, so nothing of the user's
        belongs there."""
        folder = os.path.dirname(transcript.source_path)
        if not os.path.isdir(folder):
            return ''
        real, root = os.path.realpath(folder), os.path.realpath(self.root)
        return '' if os.path.normcase(real + os.sep).startswith(os.path.normcase(root + os.sep)) else folder

    def source_state(self, transcript):
        """'ok', or 'missing' when the path is gone or the file is not the one transcribed
        (another size or modification time): never play the wrong audio (plan Review Focus 5).
        A recording's sound is its own: 'ok' when the file is there, under either name (`find_sound`)."""
        if transcript.kind == KIND_RECORDING:
            return 'missing' if self.find_sound(transcript) is None else 'ok'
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
        deleted is found. On any thread: it looks at `transcript` and at the folder only."""
        named = transcript.audio            # read once: the GUI thread may be changing it
        if transcript.kind != KIND_RECORDING or named is None or transcript.audio_removed:
            return None
        for name in (named, *_WHOLE_AUDIO):
            if os.path.isfile(os.path.join(self.folder(transcript.id), name)):
                return name
        return None

    def sound_path(self, transcript):
        """The path of what `find_sound` finds, None without: the `find` of audio_export.read_source."""
        name = self.find_sound(transcript)
        return None if name is None else os.path.join(self.folder(transcript.id), name)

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

    def review(self, tid, texts, reviewed_s):
        """The second pass: `texts` {cue index: text} replaces `recognized` only, and not of a
        line the user edited or has a draft for, nor with an empty text. A line that is only looked at
        gets its better text: a sentence is reviewed once, so to skip it would be for good. The count and the times of the cues never change. In the same write `reviewed_s`
        moves forward and the pending sentences that end at or before it are dropped. Returns the
        indexes changed."""
        gui_thread.assert_gui_thread('TranscriptStore.review')
        transcript = self.load(tid)
        changed = []
        for index, text in sorted(texts.items()):
            if not 0 <= index < len(transcript.cues) or not text.strip():
                continue
            cue = transcript.cues[index]
            if cue.edited is not None or index in transcript.drafts:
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
        transcript.goes_on = False
        self._save(transcript, immediate=True)
        self.transcriptChanged.emit(tid)
        self.listChanged.emit()

    def let_go_on(self, tid, goes_on=True):
        """Whether this transcript only waits for an engine (see `goes_on`); written when it changes."""
        gui_thread.assert_gui_thread('TranscriptStore.let_go_on')
        transcript = self.load(tid)
        if transcript.goes_on != goes_on:
            transcript.goes_on = goes_on
            self._save(transcript, immediate=True)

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
        """Returns the ids of which something could not be removed: those stay in the list, and
        `delete_error` is the OSError to report (#354). The next start tries those again (folders.finish,
        #358), unless they are written again before."""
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
            try:
                simulate.fire('transcript-delete')
                error = folders.delete(self.root, tid, self._copy_places)
            except OSError as e:
                error = e
            if error is not None:
                failed.append(tid)
                self.delete_error = self.delete_error or error
                if transcript is not None and not os.path.lexists(self._path(tid)):
                    self._write(transcript)     # a new file came in the last moment: it stays in the list
                continue
            for known in (self._cache, self._held, self._heads, self._beside):
                known.pop(tid, None)
            self._dirty.discard(tid)
            self._last_write.pop(tid, None)
            self._no_longer_unsaved(tid)
        self.listChanged.emit()
        return failed

    def copy_places(self):
        """Where copies of transcripts can be (unsaved_copies), for a look on another thread."""
        return list(self._copy_places)

    def delete_copies(self, paths):
        """Delete these of `unsaved_copies.kept` (#369). The OSError of the first one that stayed, or None."""
        gui_thread.assert_gui_thread('TranscriptStore.delete_copies')       # `save_copies` writes there
        try:
            simulate.fire('copy-delete')
        except OSError as error:
            return error
        return unsaved_copies.remove_kept(paths)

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

    # -- what could not be saved (#351) ------------------------------------------------------

    def unsaved(self):
        """The ids whose last write failed: their latest state is only in memory, or beside its place."""
        return list(self._failed)

    def told_unsaved(self):
        """Those of `unsaved()` that the user has been told of (saveFailed)."""
        return [tid for tid in self._failed if tid in self._told]

    def save_error(self, tid):
        """Why the last write of `tid` failed; its `transcript_name` is the name in the list."""
        return self._failed.get(tid)

    def names(self, ids):
        """The names in the list of those of `unsaved()`."""
        return [self._held[tid].source_name for tid in ids if tid in self._failed]

    def save_copies(self, temporary=True):
        """At the end of the program, after `flush()`: {id: where the next start finds the text}, for
        each unsaved transcript; None for one that no place takes. `temporary`: also in the computer's
        temporary folder, which a restart may empty."""
        saved = {}
        self._take_copies()         # those of the last run first, should nobody have read anything yet
        places = [place for place in self._copy_places if place.lasting or temporary]
        for tid in self._failed:
            if self._beside.get(tid):
                saved[tid] = f'{self._path(tid)}.tmp'
                continue
            saved[tid] = unsaved_copies.write(places, tid, self._text(self._held[tid]))
            if saved[tid] is not None:
                self._copies.add(tid)
        return saved

    def discard_unsaved(self):
        """The user gives up the changes that could not be saved."""
        for tid in self.unsaved():
            self._dirty.discard(tid)
            self._hold(self._held[tid])
            self._no_longer_unsaved(tid)

    def _no_longer_unsaved(self, tid):
        self._failed.pop(tid, None)
        if not self._failed:
            self._retry_timer.stop()
        if tid in self._told:
            self._told.discard(tid)
            self.saveWorked.emit(tid)

    def _save_failed(self, transcript, error):
        tid = transcript.id
        print(f'transcripts: could not save {tid}: {error}')
        error.transcript_name = transcript.source_name
        again = tid in self._failed
        self._failed[tid] = error
        if not again:
            if getattr(error, 'simulated', False):
                simulate.arm('transcript-save')     # one failure alone tells nobody
            self._retry_timer.start(RETRY_SOON_MS)
        else:
            if not self._retry_timer.isActive():
                self._retry_timer.start(RETRY_MS)
            if tid not in self._told:
                self._told.add(tid)
                self.saveFailed.emit(tid)           # who reports it, reads the traceback now
        error.__traceback__ = None          # its frames would hold on to other transcripts

    @Slot()
    def retry(self):
        """Try each of `unsaved()` again now."""
        for tid in self.unsaved():
            transcript = self._held.get(tid)
            if transcript is not None:
                self._write(transcript)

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
            if self._write(transcript) and self._failed:
                self.retry()            # the disk takes something again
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

    @staticmethod
    def _text(transcript):
        # Not json.dump(): it writes piece by piece, which takes longer than all the rest.
        return json.dumps(transcript.to_json(), indent=1, ensure_ascii=False)

    def _write(self, transcript):
        """Atomically: temp file next to the target, then os.replace; True when it is in its place. A
        failure is never raised into a slot: the transcript stays in memory and dirty, and is tried
        again (`_save_failed`)."""
        tid = transcript.id
        path = self._path(tid)
        tmp = f'{path}.tmp'
        kept = tid in self._beside          # `tmp` holds a whole text that is not in its place
        new = f'{tmp}2' if kept else tmp
        self._dirty.add(tid)                # first: whatever goes wrong below, it stays in memory
        self._hold(transcript)
        whole = False
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            simulate.fire('transcript-save')
            text = self._text(transcript)
            # half a character (a lone surrogate), which UTF-8 cannot hold, becomes JSON's own \udXXX
            with open(new, 'w', encoding='utf-8', errors='backslashreplace') as f:
                f.write(text)
            whole = True
            os.replace(new, path)
        except (OSError, ValueError) as e:
            self._keep_beside(tid, new, tmp, whole)
            self._save_failed(transcript, e)
            return False
        if kept:
            del self._beside[tid]
            _remove(tmp)
        self._dirty.discard(tid)
        self._heads[tid] = TranscriptHead.of(transcript)
        self._hold(transcript)
        self._last_write[tid] = self._monotonic()
        if self._copies and tid in self._copies:
            self._copies.discard(tid)
            unsaved_copies.remove(self._copy_places, tid, kept=False)
        self._no_longer_unsaved(tid)
        return True

    def _keep_beside(self, tid, new, tmp, whole):
        """After a write that failed: a whole text stays as `tmp`; half a file only takes room."""
        if whole and new != tmp:
            try:
                os.replace(new, tmp)
            except OSError:
                whole = False
        if whole:
            self._beside[tid] = True
            return
        _remove(new)
        if tid in self._beside:
            self._beside[tid] = False       # older than what is in memory, and still worth keeping
