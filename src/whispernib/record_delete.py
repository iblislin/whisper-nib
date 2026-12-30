# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Delete one dictation's audio and every stored copy of its text (#186: the correction window's
right-click item 「刪除這筆的聲音與文字」). Not undoable: nothing is moved to a bin.

A record is named by its wav name, the key of every file below. What `delete_record` removes,
all inside the recordings folder:

- the audio: `<wav>`, its hard link `labeled/<wav>` (correction_panel.protect_labeled_wav) and the
  one of a clip cut from it in `evalset/`;
- `index.tsv`: the record's line (its recognised text);
- `sessions.tsv`: the record's line, and the previous-segment context of any later line that may
  hold the record's text (see `_CarriedText`);
- `corrections.jsonl`, `corrections-weak.jsonl`, `drafts.jsonl` (the review tools' machine
  drafts) and every backup `tools/normalize_labels.py` made of them (`<file>.bak-*`): the
  record's rows;
- `decode.jsonl`: the record's row, and a prompt in `prompts.jsonl` no row uses any more
  (decode_log.prune);
- `evalset/`: every version of a clip cut from the record (its row in `evalset.jsonl` and the
  backups of it), a skip marker naming it, its row in `evalset/drafts.jsonl`, and what a scored
  profile wrote for the clip (`evalset/runs/*.jsonl`).

A line that is not JSON is kept unless it names the record (a torn line of the record's own).
The record is marked excluded from training (training_exclusion), which stores its name only, so
a copy that turns up again from elsewhere is still never a label.

The order counts (#354): the audio goes first, the rows that say which clip is the record's after that
clip, and the exclusion and the line in index.tsv last. So a record of which something is left, because the program was
ended or a file is held open, is still in the list, and deleting it again removes the rest. A step
that fails does not stop the others. A file `.deleting-<wav>.open` says that a deletion has
begun, which labels and sounds there were and what was chosen about training, so that the next start
does that by itself (`finish_open_deletions`, #358).

Not reachable from here, and so not removed: the application log (`whispernib.log`, its older files
`.1`, `.2` and so on, `whisperwriter.log` until its files are renamed (#540), the systemd journal), which carries the recognised text while
misc.print_to_terminal is on; a copy the user made outside the recordings folder (an exported
training set, another machine).

Writers inside this process take `WRITE_LOCK` around an append to index.tsv, sessions.tsv and
the correction files, so a rewrite here never loses a line appended meanwhile. A rewrite also
holds the file against our tools in other processes (line_files.hold, #358), and compares its size and
time before replacing it, for a writer that takes no lock: then it starts again.
"""
import json
import os
import threading
import time
from datetime import datetime, timezone

from whispernib import audio_clip, decode_log, line_files, simulate, training_exclusion, unfinished

WRITE_LOCK = threading.RLock()

INDEX_FILE = 'index.tsv'
SESSIONS_FILE = 'sessions.tsv'
LABELED_DIR = 'labeled'
EVAL_SUBDIR = 'evalset'
RUNS_SUBDIR = 'runs'
# Files of one JSON object per line keyed by `wav`, relative to the recordings folder.
WAV_KEYED_JSONL = ('corrections.jsonl', 'corrections-weak.jsonl', 'drafts.jsonl')
# Where the user's work on a record is: the file, the keys that name the record, the key of the time.
WORK_FILES = (('evalset/evalset.jsonl', ('source_wav', 'skipped'), 'created'),
              ('corrections.jsonl', ('wav',), 'ts'), ('corrections-weak.jsonl', ('wav',), 'ts'))
# Where the user says whether it may be used for training. Only appended to, so a choice that was taken
# back shows too.
CHOICE_FILES = ((training_exclusion.EXCLUSIONS_FILE, ('wav',), 'ts'),)
REWRITE_ATTEMPTS = 5
# Windows does not replace a file that another program has open, a virus scanner for a moment. The waits of
# _rewrite(..., patient=True): short, because WRITE_LOCK is held, for which labels and a deletion wait.
REPLACE_WAITS_S = (0.05, 0.1, 0.2)
TMP_SUFFIX = '.tmp-delete'
NOTE_PREFIX, NOTE_SUFFIX = '.deleting-', '.open'    # not .wav at the end: it would count as a recording
_STARTED = time.time()      # of this run: main.py loads this module with the program

# (recordings folder, session id) -> the numbers of the segments deleted in this run. The recorder may
# still have the text of one for the next segment (was_deleted), or be transcribing with it, and the
# context is written afterwards (context_to_log).
_deleted_segments = {}


class FileChanged(OSError):
    """Another process kept changing a file while it was being rewritten."""


class StillRead(OSError):
    """Windows: the program itself is still reading the files (line_files.replacing). Nothing was deleted."""


def _is_bare_wav(name):
    return isinstance(name, str) and bool(name) and os.path.basename(name) == name \
        and name not in ('.', '..') and audio_clip.is_clip_name(name)


def _read_stat(path):
    st = os.stat(path)
    return st.st_size, st.st_mtime_ns


def _replace(tmp, path, patient):
    for wait in REPLACE_WAITS_S if patient and not line_files.LOCKS else ():
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(wait)
    os.replace(tmp, path)


def _rewrite(path, transform, patient=False):
    """`_rewrite_now`, when no thread of ours reads one of these files any more."""
    with line_files.replacing():
        return _rewrite_now(path, transform, patient)


def _rewrite_now(path, transform, patient):
    """Replace `path` with `transform(lines)` (lines as bytes without their b'\\n'), through a
    sibling temporary file with the same mode. Returns what `transform` returned second (its
    count of removed or changed lines); nothing is written when that is 0. A missing file is 0.
    `patient`: for a text that would be lost. A deletion rewrites many files with the lock held and does not
    wait: the next start finishes it."""
    for _attempt in range(REWRITE_ATTEMPTS):
        try:
            source = open(path, 'rb')
        except FileNotFoundError:
            return 0
        with source:
            if not line_files.hold(source, path):       # until the new file is in its place
                continue
            before = _read_stat(path)
            data = source.read()
            if not line_files.LOCKS:
                source.close()      # Windows does not replace an open file
            lines = data.split(b'\n')
            trailing = lines and lines[-1] == b''
            if trailing:
                lines = lines[:-1]
            new_lines, changed = transform(lines)
            if not changed:
                return 0
            tmp = path + TMP_SUFFIX
            mode = os.stat(path).st_mode & 0o777
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
            try:
                with os.fdopen(fd, 'wb') as f:
                    f.write(b'\n'.join(new_lines) + (b'\n' if new_lines and trailing else b''))
                    f.flush()
                    os.fsync(f.fileno())
                if path.endswith(('.tmp', '.tmp-normalize')):
                    os.utime(tmp, ns=(before[1], before[1]))    # it stays a left-over (_is_left_over)
                if _read_stat(path) != before:
                    os.unlink(tmp)
                    continue        # someone who takes no lock appended: read again
                _replace(tmp, path, patient)
            except BaseException:
                if os.path.exists(tmp):
                    os.unlink(tmp)
                raise
            return changed
    raise FileChanged(path)


def _without_jsonl_rows(match, *needles):
    """A transform dropping the lines whose JSON object `match`es, and torn lines that hold one of
    `needles`."""
    needles = [needle.encode('utf-8') for needle in needles]

    def transform(lines):
        kept, removed = [], 0
        for raw in lines:
            try:
                obj = json.loads(raw.decode('utf-8')) if raw.strip() else None
            except (ValueError, UnicodeDecodeError):
                obj = False
            if obj is False:
                drop = any(needle in raw for needle in needles)
            else:
                drop = isinstance(obj, dict) and match(obj)
            if drop:
                removed += 1
            else:
                kept.append(raw)
        return kept, removed
    return transform


def _rows(path, columns):
    """The lines of a tab-separated file with all its `columns`, as lists of text; none when it is not
    there. OSError when it cannot be read."""
    try:
        with open(path, 'rb') as f:
            lines = f.read().split(b'\n')
    except FileNotFoundError:
        return []
    rows = (raw.decode('utf-8', errors='replace').rstrip('\r').split('\t', columns - 1)
            for raw in lines)
    return [row for row in rows if len(row) == columns]


def _indexed(rec_dir):
    """{wav: its recognised text} of index.tsv, the last line of each."""
    return {wav: text for wav, _seconds, text in _rows(os.path.join(rec_dir, INDEX_FILE), 3)}


def _segments(rec_dir):
    """[(wav, session id, number, context)] of sessions.tsv, without the lines that say no number."""
    return [(wav, session_id, int(number), context) for wav, session_id, number, context
            in _rows(os.path.join(rec_dir, SESSIONS_FILE), 4) if number.isdigit()]


def _scrub_index(rec_dir, wav):
    needle = wav.encode('utf-8')

    def transform(lines):
        kept = [raw for raw in lines if raw.split(b'\t', 1)[0] != needle]
        return kept, len(lines) - len(kept)
    return _rewrite(os.path.join(rec_dir, INDEX_FILE), transform)


def _segment_of(rows, wav):
    """(session id, number) of the record, None for a single take.

    Its line can be gone, from a deletion that was cut short, or never have been written. Then it is the
    missing number before the first later segment of the session that was running (names are times).
    `rows`: _segments()."""
    for name, session_id, number, _context in reversed(rows):
        if name == wav:
            return session_id, number
    later = min(((name, sid, number) for name, sid, number, _context in rows if sid < wav < name),
                default=None)
    if later is None:
        return None
    _name, session_id, number = later
    there = any(sid == session_id and n == number - 1 for _wav, sid, n, _context in rows)
    return None if there or number < 2 else (session_id, number - 1)


class _CarriedText:
    """Which contexts in sessions.tsv may hold the text of a deleted segment.

    The context of a segment is the END of the last text before it in its session, cut to what the
    prompt had room for. So every later segment up to and including the next one that has a text got the
    deleted one's, and no other text can be there: the recorder has only the last one. Texts are not
    compared: the line in index.tsv may be missing or edited, and a short text (「好」) is easily a part of
    what a neighbour said. A deleted segment without a text handed on the one before it, so it takes no
    context with it.

    A segment that got its text only later (#296) handed on nothing. Its line stands behind those of the
    segments that were spoken after it (transcription._insert_line).

    `segment` is (session id, number) of the deleted record, None for a single take, whose text is in
    no context."""

    def __init__(self, indexed, rows, wav, segment):
        self.segment = segment
        # nothing was recognised: the text before it went on to the next segment
        self.silent = wav in indexed and not indexed[wav].strip()
        self._said = set()
        self._line = {}         # number -> where its line stands
        if segment is not None:
            self._line = {number: at for at, (_wav, session_id, number, _context) in enumerate(rows)
                          if session_id == segment[0]}
            self._said = {number for other, session_id, number, _context
                          in rows if session_id == segment[0] and other != wav
                          and indexed.get(other, '').strip()}

    def in_context(self, session_id, number, context):
        context = context.strip()
        if not context or self.segment is None:
            return False
        if session_id != self.segment[0] or number <= self.segment[1]:
            return False
        return not self.silent and not any(
            self.segment[1] < said < number and self._line[said] < self._line.get(number, -1)
            for said in self._said)


def _scrub_sessions(rec_dir, wav, carried):
    """Drop the record's line and blank the contexts that may hold its text."""
    needle = wav.encode('utf-8')

    def transform(lines):
        kept, changed = [], 0
        for raw in lines:
            parts = raw.split(b'\t', 3)
            if parts[0] == needle:
                changed += 1
                continue
            if len(parts) == 4 and parts[2].isdigit() and carried.in_context(
                    parts[1].decode('utf-8', errors='replace'), int(parts[2]),
                    parts[3].decode('utf-8', errors='replace')):
                raw = b'\t'.join(parts[:3] + [b''])
                changed += 1
            kept.append(raw)
        return kept, changed
    return _rewrite(os.path.join(rec_dir, SESSIONS_FILE), transform)


def was_deleted(rec_dir, session_id, number):
    """Whether the segment `number` of the continuous session was deleted in this run."""
    with WRITE_LOCK:
        return number in _deleted_segments.get((os.path.abspath(rec_dir), session_id), ())


def context_to_log(rec_dir, session_id, number, context):
    """`context`, or '' when it may be the text of a segment that was deleted while segment `number`
    was being transcribed. Called under WRITE_LOCK, before the line is written."""
    deleted = _deleted_segments.get((os.path.abspath(rec_dir), session_id))
    if not context or not deleted:
        return context
    try:
        indexed, segments = _indexed(rec_dir), _segments(rec_dir)
    except OSError:
        return ''               # nothing says that somebody else said it
    said = {n for wav, sid, n, _context in segments
            if sid == session_id and indexed.get(wav, '').strip()}
    for gone in deleted:
        if gone < number and not any(gone < n < number for n in said):
            return ''
    return context


def _names(folder):
    """The names in `folder`, [] when it is not there. A deletion looks once at each folder: one can
    hold ten thousand recordings. OSError when it cannot be read: what is in it would stay."""
    try:
        return sorted(os.listdir(folder))
    except FileNotFoundError:
        return []


def _with_backups(folder, names, name):
    """The paths of `name` in `folder`, of every backup tools/normalize_labels.py made of it, and of
    what a killed run of that tool or of tools/refresh_drafts.py left: not the file that one of them
    is writing now. `names`: what is in the folder."""
    draft = f'.{os.path.splitext(name)[0]}-'
    return [os.path.join(folder, other) for other in names if (
        other == name or other.startswith(name + '.bak-')
        or (other == name + '.tmp-normalize' or other.startswith(draft) and other.endswith('.tmp'))
        and _is_left_over(os.path.join(folder, other)))]


def _is_left_over(path):
    """Whether a temporary file is older than this run, so that nobody is writing it. OSError when nobody
    can say: it may hold the text."""
    try:
        return os.stat(path).st_mtime < _STARTED
    except FileNotFoundError:
        return False


def _remove_file(path):
    try:
        os.remove(path)
        return 1
    except FileNotFoundError:
        return 0


# -- the evaluation set -------------------------------------------------------------------------

def _jsonl_rows(path):
    """The JSON objects of the file, none when it is not there."""
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            lines = f.readlines()
    except FileNotFoundError:
        return
    for line in lines:
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict):
            yield obj


def _eval_rows(folder, names):
    """The JSON objects of evalset.jsonl and its backups."""
    for path in _with_backups(folder, names, 'evalset.jsonl'):
        yield from _jsonl_rows(path)


def _eval_clips(folder, names, wav):
    """(ids, file names) of the clips cut from `wav`, without those that a clip of another
    recording has too: an id can be given again after a deletion."""
    mine, others = (set(), set()), (set(), set())
    for obj in _eval_rows(folder, names):
        if obj.get('source_wav') == wav:
            found = mine
        elif 'skipped' not in obj:
            found = others
        else:
            continue
        for values, value in zip(found, (obj.get('id'), obj.get('wav'))):
            # a zero character: no file can have that name, and asking for it is a ValueError
            if isinstance(value, str) and value and os.path.basename(value) == value and '\0' not in value:
                values.add(value)
    return mine[0] - others[0], mine[1] - others[1]


def _scrub_runs(folder, names, ids):
    """Drop what the scored profiles wrote for the clips `ids`."""
    if not ids:
        return 0
    transform = _without_jsonl_rows(lambda obj: isinstance(obj.get('id'), str) and obj['id'] in ids,
                                    *(json.dumps(i, ensure_ascii=False) for i in ids))
    return sum(_rewrite(os.path.join(folder, name), transform) for name in names if name.endswith('.jsonl'))


def _scrub_eval_rows(folder, names, wav, ids):
    """Every version of a clip cut from `wav`, a skip marker naming it and its draft."""

    def match(obj):
        return (obj.get('source_wav') == wav or obj.get('skipped') == wav
                or (isinstance(obj.get('id'), str) and obj['id'] in ids))
    removed = 0
    # evalset.jsonl itself last: as long as the row is in it, the number is not given again
    # (store._next_number). When a backup is held open, the deletion goes on another time (#358).
    paths = _with_backups(folder, names, 'evalset.jsonl')
    for path in sorted(paths, key=lambda path: os.path.basename(path) == 'evalset.jsonl'):
        removed += _rewrite(path, _without_jsonl_rows(match, wav))
    for path in _with_backups(folder, names, 'drafts.jsonl'):
        removed += _rewrite(path, _without_jsonl_rows(lambda obj: obj.get('wav') == wav, wav))
    return removed


# -- the note of an open deletion ---------------------------------------------------------------

def _note_name(wav):
    return NOTE_PREFIX + wav + NOTE_SUFFIX


def _seconds(when):
    """The time that a row says, as a number that does not depend on the clock of this computer; None
    when it says none."""
    try:
        when = datetime.fromisoformat(when)
    except (TypeError, ValueError):
        return None
    return (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).timestamp()


def _work_on(rec_dir, wav, files=WORK_FILES):
    """What the user has made of the record: {file: the times of its rows there}, None for a file that is
    not there. A torn line that names the record counts. OSError when one of them cannot be read.

    Who adds another file in which the user works on a record adds it to WORK_FILES, or to CHOICE_FILES
    when a deletion does not take its rows away.

    One case looks the same as before and is not: the program was killed after the old label had gone,
    the clock was set back, and the new label has the very second of the old one."""
    needles = {wav.encode('utf-8'), json.dumps(wav)[1:-1].encode('ascii')}
    work = {}
    for name, keys, time_key in files:
        try:
            with open(os.path.join(rec_dir, name), 'rb') as f:
                lines = f.read().split(b'\n')
        except FileNotFoundError:
            work[name] = None
            continue
        times = []
        for raw in lines:
            if not any(needle in raw for needle in needles):
                continue
            try:
                row = json.loads(raw)
            except ValueError:
                times.append(None)
                continue
            if isinstance(row, dict) and any(row.get(key) == wav for key in keys):
                times.append(_seconds(row.get(time_key)))
        work[name] = sorted(times, key=lambda when: (when is None, when or 0))
    return work


def _sounds_of(rec_dir, wav, clips):
    """{folder: [size, time] of each sound of the record in it}. OSError when one cannot be looked at."""
    sounds = {}
    for folder, names in (('', [wav]), (LABELED_DIR, [wav]), (EVAL_SUBDIR, sorted(clips))):
        found = sounds[folder] = []
        for name in names:
            try:
                info = os.stat(os.path.join(rec_dir, folder, name))
            except FileNotFoundError:
                continue
            found.append([info.st_size, info.st_mtime_ns])
    return sounds


def _choices_on(rec_dir, wav):
    """{file: the times of the user's choices about the record}, [] also for a file that is not there: the
    first choice about any record makes it."""
    return {name: times or [] for name, times in _work_on(rec_dir, wav, CHOICE_FILES).items()}


def _look(rec_dir, wav, clips):
    return {'work': _work_on(rec_dir, wav), 'choice': _choices_on(rec_dir, wav),
            'sound': _sounds_of(rec_dir, wav, clips)}


def _same_choices(rec_dir, wav, before, now):
    """Whether the user has chosen nothing about training since (#389). One more row can be the deletion's
    own: it leaves the record out as its last step but one, when no label and no sound is left. (So a user
    who leaves out what is only a text by then is not seen; it goes, as it was told to.)"""
    if before['choice'] == now['choice']:
        return True
    name = training_exclusion.EXCLUSIONS_FILE
    return (len(now['choice'][name]) == len(before['choice'][name]) + 1
            and training_exclusion.is_excluded(rec_dir, wav)
            and not any(now['work'].values()) and not any(now['sound'].values()))


def _with_own_choices(rec_dir, wav, there):
    """`there` after a deletion that left the record out of training and took that back: those two rows are
    not the user's."""
    if there is None:
        return None
    try:
        now = _choices_on(rec_dir, wav)
    except OSError:
        return there                    # the next start keeps the record
    name = training_exclusion.EXCLUSIONS_FILE
    own = len(now[name]) == len(there['choice'][name]) + 2
    return {**there, 'choice': now} if own else there


def _begin_note(rec_dir, wav, clips):
    """Look what there is of the record, once for a deletion, and note it. `clips`: the names of its clips
    in the evaluation set. Returns it; None when it cannot be read: then nothing can be compared, and the
    next start keeps the record."""
    try:
        there = _look(rec_dir, wav, clips)
    except OSError:
        there = None
    _write_note(rec_dir, wav, there)
    return there


def _write_note(rec_dir, wav, there):
    """Its name says which record; in it is `there` (_look), numbers only. On a disk that does not take it
    the deletion goes on; the record is then in the list until the end all the same."""
    try:
        fd = os.open(os.path.join(rec_dir, _note_name(wav)), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w', encoding='ascii') as f:
            json.dump(there, f)
    except OSError:
        pass


def _less(there, gone):
    """`there` after a deletion that failed: the rows of the files and the sounds of the folders `gone` are
    taken away. Nobody looks again: a row that came meanwhile, from bin/whisper-review, is not one that the
    user has deleted."""
    if there is None:
        return None
    return {part: {name: [] if name in gone and found is not None else found for name, found in noted.items()}
            for part, noted in there.items()}


def _still_as_noted(rec_dir, wav):
    """What the note says, when there is only that, less what the deletion has taken away since: all rows
    of a file at once, and sounds one by one. None when there is anything else, or when the note was read
    and does not say. OSError when the note, a file with labels or a sound cannot be looked at now."""
    with open(os.path.join(rec_dir, _note_name(wav)), 'rb') as f:
        raw = f.read()
    try:
        before = json.loads(raw)
    except ValueError:
        return None
    evalset = os.path.join(rec_dir, EVAL_SUBDIR)
    now = _look(rec_dir, wav, _eval_clips(evalset, _names(evalset), wav)[1])
    try:
        if (all(before[part].keys() == now[part].keys() for part in now)
                and all(rows in (before['work'][name], []) for name, rows in now['work'].items())
                and _same_choices(rec_dir, wav, before, now)
                and all(sound in before['sound'][folder] for folder, sounds in now['sound'].items()
                        for sound in sounds)):
            return before
    except (AttributeError, KeyError, TypeError):       # a note of another form
        pass
    return None


def _remove_note(path):
    try:
        _remove_file(path)
    except OSError:             # finish_open_deletions finds the record in no list, and takes it
        pass


def _in_list(rec_dir, wav):
    if unfinished.has(rec_dir, wav):    # it is listed without a line there, as it has no text yet (#296)
        return True
    with open(os.path.join(rec_dir, INDEX_FILE), 'rb') as f:
        return any(line.split(b'\t', 1)[0] == wav.encode('utf-8') for line in f.read().split(b'\n'))


def finish_open_deletions(rec_dir):
    """At the start of the program: finish each deletion that an earlier run did not get to the end of
    (#358). Returns how many records went.

    **A start deletes a record only when the user has deleted it and nobody has worked on it since: the
    note tells which labels and sounds it had then, and what was chosen about training; one more, or
    anything that cannot be compared, keeps it.**

    No clock decides. What belongs to the record is found out again by `delete_record`, so nothing that
    was remembered can be wrong by now, such as the number of a clip. The note goes when the record is
    kept. While a file cannot be read, or is still held open, everything waits for the next start."""
    gone = 0
    for name in _names(rec_dir):
        wav = name[len(NOTE_PREFIX):-len(NOTE_SUFFIX)]
        if not _is_bare_wav(wav) or name != _note_name(wav):
            continue
        note = os.path.join(rec_dir, name)
        with WRITE_LOCK:
            try:                    # OSError: nothing says whether it is in the list, or labelled
                noted = _still_as_noted(rec_dir, wav) if _in_list(rec_dir, wav) else None
                if noted is None:
                    _remove_note(note)
                    continue
                delete_record(rec_dir, wav, noted)
                gone += 1
            except Exception as error:  # noqa: BLE001 -- one that breaks does not stop the others
                print(f'recordings: a deletion could not be finished: {type(error).__name__}')
    return gone


# -- deleting -----------------------------------------------------------------------------------

def delete_record(rec_dir, wav, noted=None):
    """Delete the record `wav` of the recordings folder `rec_dir` as the module docstring says. `noted`:
    what the note of an open deletion says, for the start that finishes it.
    Returns {what: count} of what was removed (files, lines). Raises ValueError for a name that
    is not a bare wav name and OSError when a file cannot be removed or rewritten; what was
    removed before stays removed, and running it again finishes the job, as the next start of the
    program does (finish_open_deletions). StillRead before anything is removed: the sound would go and the
    row stay."""
    if not _is_bare_wav(wav):
        raise ValueError(f'not a record name: {wav!r}')
    simulate.fire('record-delete')
    with line_files.replacing() as free:        # for all of it
        if not free:
            raise StillRead('the files of the recordings are still being read')
        return _delete_record(rec_dir, wav, noted)


def _delete_record(rec_dir, wav, noted):
    done, errors, gone = {}, [], set()

    def step(name, work, *args):
        """A step that fails does not keep the text and the sound in the other places. True when it did
        not fail."""
        try:
            done[name] = done.get(name, 0) + work(*args)
            return True
        except OSError as error:
            errors.append(error)
            return False

    note = os.path.join(rec_dir, _note_name(wav))
    with WRITE_LOCK:
        evalset = os.path.join(rec_dir, EVAL_SUBDIR)
        runs = os.path.join(evalset, RUNS_SUBDIR)
        # First every look that says what belongs to the record. When one fails, nothing has happened yet:
        # what cannot be read is not nothing, and its text would stay for ever.
        here, clips_there = _names(rec_dir), _names(evalset)
        runs_there = _names(runs) if RUNS_SUBDIR in clips_there else []
        ids, clips = _eval_clips(evalset, clips_there, wav)
        labels = [(name, path) for name in WAV_KEYED_JSONL for path in _with_backups(rec_dir, here, name)]
        segments, indexed = _segments(rec_dir), _indexed(rec_dir)
        if noted is None:
            noted = _begin_note(rec_dir, wav, clips)
        _drop_leftovers((rec_dir, here), (evalset, clips_there), (runs, runs_there))
        segment = _segment_of(segments, wav)
        carried = _CarriedText(indexed, segments, wav, segment)
        if segment is not None and not carried.silent:
            _deleted_segments.setdefault((os.path.abspath(rec_dir), segment[0]), set()).add(segment[1])
        for folder, sounds in (('', [wav]), (LABELED_DIR, [wav]), (EVAL_SUBDIR, sorted(clips))):
            what = 'evalset' if folder == EVAL_SUBDIR else 'audio'
            if all([step(what, _remove_file, os.path.join(rec_dir, folder, name)) for name in sounds]):
                gone.add(folder)
        step('runs', _scrub_runs, runs, runs_there, ids)
        # only these rows say which clip and which lines are the record's
        if not errors and step('evalset', _scrub_eval_rows, evalset, clips_there, wav, ids):
            gone.add('evalset/evalset.jsonl')
        done.update(dict.fromkeys(WAV_KEYED_JSONL, 0))
        for name, path in labels:
            if step(name, _rewrite, path, _without_jsonl_rows(lambda obj: obj.get('wav') == wav, wav)) \
                    and os.path.basename(path) == name:
                gone.add(name)
        step('decode', decode_log.prune, rec_dir, [wav])
        step('sessions', _scrub_sessions, rec_dir, wav, carried)
        if errors:
            _write_note(rec_dir, wav, _less(noted, gone))   # a label like one that has gone is a new one
            raise errors[0]
        # Only now: 「只看還沒標註的」 does not list what is excluded, and a record of which something is
        # left has to be seen. Without its sound it was no label in the meantime.
        mark = not training_exclusion.is_excluded(rec_dir, wav)
        if mark:
            training_exclusion.set_excluded(rec_dir, wav, True)
        try:
            done['index'] = _scrub_index(rec_dir, wav)
        except OSError:
            if mark:
                training_exclusion.set_excluded(rec_dir, wav, False)
                noted = _with_own_choices(rec_dir, wav, noted)
            _write_note(rec_dir, wav, _less(noted, gone))
            raise
        _remove_note(note)
        unfinished.remove(rec_dir, wav)     # last (#296): as long as the note is there, it is _in_list
    return done


def _drop_leftovers(*folders):
    """Remove the halves of rewrites that an earlier run was killed in: they hold the text of other
    records. Only files older than this run, so none that somebody is writing now. `folders`: each
    with the names in it."""
    for folder, names in folders:
        for name in names:
            if not name.endswith(TMP_SUFFIX) and name not in decode_log.LEFTOVERS:
                continue
            path = os.path.join(folder, name)
            try:
                if _is_left_over(path):
                    _remove_file(path)
            except OSError:
                pass
