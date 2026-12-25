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

A deletion that is cut short is finished (#354). Before anything goes, `.deleting-<wav>.json` says
what belongs to the record: names and numbers, never text. The audio goes first and the line in
index.tsv last, so a record of which something is left is still in the list. A step that fails does
not stop the others; the note then stays, and the next deletion and the next start of the program
(`finish_open_deletions`) try again.

Not reachable from here, and so not removed: the application log (`whisperwriter.log` and its
old copies `.1` and `.2`, the systemd journal), which carries the recognised text while
misc.print_to_terminal is on; a copy the user made outside the recordings folder (an exported
training set, another machine).

Writers inside this process take `WRITE_LOCK` around an append to index.tsv, sessions.tsv and
the correction files, so a rewrite here never loses a line appended meanwhile. A rewrite also
compares the file's size and time before replacing it and starts again when another process
changed it.
"""
import json
import os
import threading

from whisperwriter import audio_clip, decode_log, training_exclusion

WRITE_LOCK = threading.RLock()

INDEX_FILE = 'index.tsv'
SESSIONS_FILE = 'sessions.tsv'
LABELED_DIR = 'labeled'
EVAL_SUBDIR = 'evalset'
RUNS_SUBDIR = 'runs'
# Files of one JSON object per line keyed by `wav`, relative to the recordings folder.
WAV_KEYED_JSONL = ('corrections.jsonl', 'corrections-weak.jsonl', 'drafts.jsonl')
REWRITE_ATTEMPTS = 5
TMP_SUFFIX = '.tmp-delete'
NOTE_PREFIX, NOTE_SUFFIX = '.deleting-', '.json'

# (recordings folder, session id) -> the numbers of the segments deleted in this run: a segment that
# was being transcribed meanwhile writes its context afterwards (context_to_log).
_deleted_segments = {}


class FileChanged(OSError):
    """Another process kept changing a file while it was being rewritten."""


def _is_bare_wav(name):
    return isinstance(name, str) and bool(name) and os.path.basename(name) == name \
        and name not in ('.', '..') and audio_clip.is_clip_name(name)


def _read_stat(path):
    st = os.stat(path)
    return st.st_size, st.st_mtime_ns


def _rewrite(path, transform):
    """Replace `path` with `transform(lines)` (lines as bytes without their b'\\n'), through a
    sibling temporary file with the same mode. Returns what `transform` returned second (its
    count of removed or changed lines); nothing is written when that is 0. A missing file is 0."""
    for _attempt in range(REWRITE_ATTEMPTS):
        try:
            before = _read_stat(path)
            with open(path, 'rb') as f:
                data = f.read()
        except FileNotFoundError:
            return 0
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
            if _read_stat(path) != before:
                os.unlink(tmp)
                continue        # someone appended: read again
            os.replace(tmp, path)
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


def _flat(text):
    return text.replace('\t', ' ').replace('\n', ' ')


def _rows(path, columns):
    """The lines of a tab-separated file with all its `columns`, as lists of text. A file that cannot
    be read has none: more contexts are blanked then, and the rewrite of the file says the error."""
    try:
        with open(path, 'rb') as f:
            lines = f.read().split(b'\n')
    except OSError:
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


class _CarriedText:
    """Which contexts in sessions.tsv may hold the text of a deleted segment.

    The context of a segment is the END of the last text before it in its session, cut to what the
    prompt had room for. So comparing texts is not what finds it: every later segment up to and
    including the next one that has a text got the deleted one's. A context blanked without need
    costs nothing, one that stays is the text of a deleted record.

    `segment` is (session id, number) of the deleted record, None when it was no segment or its line
    is not there. Then only the text is left to compare: a context that is its end."""

    def __init__(self, rec_dir, wav, segment):
        indexed = _indexed(rec_dir)
        self.segment = segment
        self._text = _flat(indexed.get(wav, '')).strip()
        # nothing was recognised: the text before it went on to the next segment
        self.silent = wav in indexed and not self._text
        self._said = set()
        if segment is not None:
            self._said = {number for other, session_id, number, _context
                          in _segments(rec_dir) if session_id == segment[0] and other != wav
                          and indexed.get(other, '').strip()}

    def in_context(self, session_id, number, context):
        context = context.strip()
        if not context:
            return False
        if self.segment is None:
            return self._text.endswith(context)
        if session_id != self.segment[0] or number <= self.segment[1]:
            return False
        if self._text and (self._text.endswith(context) or self._text in context):
            return True
        return not self.silent and not any(self.segment[1] < said < number for said in self._said)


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


def context_to_log(rec_dir, session_id, number, context):
    """`context`, or '' when it may be the text of a segment that was deleted while segment `number`
    was being transcribed. Called under WRITE_LOCK, before the line is written."""
    deleted = _deleted_segments.get((os.path.abspath(rec_dir), session_id))
    if not context or not deleted:
        return context
    indexed = _indexed(rec_dir)
    said = {n for wav, sid, n, _context in _segments(rec_dir)
            if sid == session_id and indexed.get(wav, '').strip()}
    for gone in deleted:
        if gone < number and not any(gone < n < number for n in said):
            return ''
    return context


def _listed(folder, wanted):
    """The paths in `folder` whose name is `wanted(name)`; [] for a folder that is not there. One
    look at the folder, which can hold ten thousand recordings."""
    try:
        return sorted(os.path.join(folder, name) for name in os.listdir(folder) if wanted(name))
    except OSError:
        return []


def _with_backups(path):
    """`path`, every backup tools/normalize_labels.py made of it, and what a killed run of that
    tool or of tools/refresh_drafts.py left."""
    folder, name = os.path.split(path)
    draft = f'.{os.path.splitext(name)[0]}-'
    return [path] + _listed(folder, lambda other: (
        other.startswith((name + '.bak-', name + '.tmp-normalize'))
        or other.startswith(draft) and other.endswith('.tmp')))


def _remove_file(path):
    try:
        os.remove(path)
        return 1
    except FileNotFoundError:
        return 0


# -- the evaluation set -------------------------------------------------------------------------

def _eval_rows(rec_dir):
    """The JSON objects of evalset.jsonl and its backups."""
    for path in _with_backups(os.path.join(rec_dir, EVAL_SUBDIR, 'evalset.jsonl')):
        try:
            with open(path, encoding='utf-8', errors='replace') as f:
                lines = f.readlines()
        except OSError:
            continue
        for line in lines:
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                yield obj


def _eval_clips(rec_dir, wav):
    """(ids, file names) of the clips cut from `wav`, without those that a clip of another
    recording has too: an id can be given again after a deletion."""
    mine, others = (set(), set()), (set(), set())
    for obj in _eval_rows(rec_dir):
        if obj.get('source_wav') == wav:
            found = mine
        elif 'skipped' not in obj:
            found = others
        else:
            continue
        for names, value in zip(found, (obj.get('id'), obj.get('wav'))):
            if isinstance(value, str) and value and os.path.basename(value) == value:
                names.add(value)
    return mine[0] - others[0], mine[1] - others[1]


def _runs(rec_dir):
    return _listed(os.path.join(rec_dir, EVAL_SUBDIR, RUNS_SUBDIR), lambda name: name.endswith('.jsonl'))


def _scrub_runs(rec_dir, ids):
    """Drop what the scored profiles wrote for the clips `ids`."""
    if not ids:
        return 0
    transform = _without_jsonl_rows(lambda obj: isinstance(obj.get('id'), str) and obj['id'] in ids,
                                    *(json.dumps(i, ensure_ascii=False) for i in ids))
    return sum(_rewrite(path, transform) for path in _runs(rec_dir))


def _scrub_eval_rows(rec_dir, wav, ids):
    """Every version of a clip cut from `wav`, a skip marker naming it and its draft."""
    folder = os.path.join(rec_dir, EVAL_SUBDIR)

    def match(obj):
        return (obj.get('source_wav') == wav or obj.get('skipped') == wav
                or (isinstance(obj.get('id'), str) and obj['id'] in ids))
    removed = 0
    for path in _with_backups(os.path.join(folder, 'evalset.jsonl')):
        removed += _rewrite(path, _without_jsonl_rows(match, wav))
    for path in _with_backups(os.path.join(folder, 'drafts.jsonl')):
        removed += _rewrite(path, _without_jsonl_rows(lambda obj: obj.get('wav') == wav, wav))
    return removed


# -- the note of an open deletion ---------------------------------------------------------------

def _note_path(rec_dir, wav):
    return os.path.join(rec_dir, NOTE_PREFIX + wav + NOTE_SUFFIX)


def _read_note(path):
    try:
        with open(path, encoding='utf-8') as f:
            note = json.load(f)
    except (OSError, ValueError):
        return {}
    return note if isinstance(note, dict) else {}


def _names(note, key):
    values = note.get(key)
    return {v for v in values if isinstance(v, str) and v and v not in ('.', '..')
            and os.path.basename(v) == v} if isinstance(values, list) else set()


def _segment_of(rec_dir, wav, note):
    found = [(sid, number) for name, sid, number, _context in _segments(rec_dir) if name == wav]
    if found:
        return found[-1]
    segment = note.get('segment')
    if isinstance(segment, list) and len(segment) == 2 and isinstance(segment[0], str) \
            and isinstance(segment[1], int):
        return segment[0], segment[1]
    return None


def _write_note(path, segment, ids, clips):
    """Whole or not at all. On a full disk the deletion goes on without it: it frees space."""
    tmp = path + TMP_SUFFIX
    try:
        with open(tmp, 'w', encoding='utf-8', newline='\n') as f:
            json.dump({'segment': segment, 'ids': sorted(ids), 'clips': sorted(clips)}, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError:
        pass


# -- deleting -----------------------------------------------------------------------------------

def _delete(rec_dir, wav):
    """`delete_record` for one record, without looking at the others."""
    note_path = _note_path(rec_dir, wav)
    done, errors = {}, []

    def step(name, work, *args):
        """A step that fails does not keep the text and the sound in the other places."""
        try:
            done[name] = done.get(name, 0) + work(*args)
        except OSError as error:
            errors.append(error)

    def exclude():
        if not training_exclusion.is_excluded(rec_dir, wav):
            training_exclusion.set_excluded(rec_dir, wav, True)
        return 0

    with WRITE_LOCK:
        note = _read_note(note_path)
        segment = _segment_of(rec_dir, wav, note)
        ids, clips = _eval_clips(rec_dir, wav)
        ids, clips = ids | _names(note, 'ids'), clips | _names(note, 'clips')
        carried = _CarriedText(rec_dir, wav, segment)
        _write_note(note_path, segment, ids, clips)
        if segment is not None and not carried.silent:
            _deleted_segments.setdefault((os.path.abspath(rec_dir), segment[0]), set()).add(segment[1])
        step('excluded', exclude)
        for folder, name in ([('', wav), (LABELED_DIR, wav)]
                             + [(EVAL_SUBDIR, clip) for clip in sorted(clips)]):
            step('evalset' if folder == EVAL_SUBDIR else 'audio', _remove_file,
                 os.path.join(rec_dir, folder, name))
        step('runs', _scrub_runs, rec_dir, ids)
        step('evalset', _scrub_eval_rows, rec_dir, wav, ids)
        for name in WAV_KEYED_JSONL:
            done[name] = 0
            for path in _with_backups(os.path.join(rec_dir, name)):
                step(name, _rewrite, path,
                     _without_jsonl_rows(lambda obj: obj.get('wav') == wav, wav))
        step('decode', decode_log.prune, rec_dir, [wav])
        step('sessions', _scrub_sessions, rec_dir, wav, carried)
        if errors:
            raise errors[0]
        done['index'] = _scrub_index(rec_dir, wav)
        try:
            _remove_file(note_path)
        except OSError:             # nothing is left but the note; the next one takes it
            pass
    return done


def delete_record(rec_dir, wav):
    """Delete the record `wav` of the recordings folder `rec_dir` as the module docstring says.
    Returns {what: count} of what was removed (files, lines). Raises ValueError for a name that
    is not a bare wav name and OSError when a file cannot be removed or rewritten; what was
    removed before stays removed, and the next deletion or the next start finishes the job.
    Deletions left open by an earlier run are finished as well; those that fail again only wait."""
    if not _is_bare_wav(wav):
        raise ValueError(f'not a record name: {wav!r}')
    try:
        return _delete(rec_dir, wav)
    finally:
        finish_open_deletions(rec_dir, but=wav)


def finish_open_deletions(rec_dir, but=None):
    """Finish what a killed run or a step that failed left open; returns how many still are."""
    waiting = 0
    with WRITE_LOCK:
        ours = _listed(rec_dir, lambda name: name.startswith(NOTE_PREFIX) or name.endswith(TMP_SUFFIX))
        evalset = os.path.join(rec_dir, EVAL_SUBDIR)
        for folder in (evalset, os.path.join(evalset, RUNS_SUBDIR)):
            ours += _listed(folder, lambda name: name.endswith(TMP_SUFFIX))
        for path in ours:
            if path.endswith(TMP_SUFFIX):
                try:        # half of a rewrite, with the text of other records
                    _remove_file(path)
                except OSError:
                    pass
        decode_log.drop_leftovers(rec_dir)
        for path in ours:
            wav = os.path.basename(path)[len(NOTE_PREFIX):-len(NOTE_SUFFIX)]
            if path.endswith(TMP_SUFFIX) or wav == but or not _is_bare_wav(wav) \
                    or path != _note_path(rec_dir, wav):
                continue
            try:
                _delete(rec_dir, wav)
            except OSError:
                waiting += 1
    return waiting


# -- what earlier versions left -----------------------------------------------------------------

def clear_left_behind(rec_dir):
    """Remove the text that a deletion before #354 left in sessions.tsv and in evalset/runs/.
    Returns how many contexts and lines went.

    Only what no existing record can own. A record that is gone is excluded from training and has no
    line in index.tsv and no audio. A context goes when it is not the end of any earlier text of its
    session and such a record was spoken at the place where the context came from. A line of a run
    goes when its clip has no file and evalset.jsonl and its backups do not name it anywhere."""
    with WRITE_LOCK:
        indexed = _indexed(rec_dir)
        gone = sorted(wav for wav in training_exclusion.excluded_wavs(rec_dir)
                      if _is_bare_wav(wav) and wav not in indexed
                      and not os.path.exists(os.path.join(rec_dir, wav))
                      and not os.path.exists(os.path.join(rec_dir, LABELED_DIR, wav)))
        if not gone or not indexed:
            return 0
        return _clear_contexts(rec_dir, indexed, gone) + _clear_runs(rec_dir)


def _clear_contexts(rec_dir, indexed, gone):
    texts = {}                  # session id -> [(number, wav, text)] of the segments with a text
    for wav, session_id, number, _context in _segments(rec_dir):
        text = indexed.get(wav, '').strip()
        if text:
            texts.setdefault(session_id, []).append((number, wav, text))
    left = set()
    for wav, session_id, number, context in _segments(rec_dir):
        context = context.strip()
        earlier = [said for said in texts.get(session_id, ()) if said[0] < number]
        if not context or any(text.endswith(context) for _n, _wav, text in earlier):
            continue
        # the names are times: the session's start, or the last segment before that has a text
        since = max(earlier)[1] if earlier else session_id
        if any(since < one < wav for one in gone):
            left.add((wav, session_id, number))
    if not left:
        return 0

    def transform(lines):
        kept, changed = [], 0
        for raw in lines:
            parts = raw.split(b'\t', 3)
            if len(parts) == 4 and parts[3].strip() and parts[2].isdigit() and (
                    parts[0].decode('utf-8', errors='replace'),
                    parts[1].decode('utf-8', errors='replace'), int(parts[2])) in left:
                raw = b'\t'.join(parts[:3] + [b''])
                changed += 1
            kept.append(raw)
        return kept, changed
    return _rewrite(os.path.join(rec_dir, SESSIONS_FILE), transform)


def _clear_runs(rec_dir):
    folder = os.path.join(rec_dir, EVAL_SUBDIR)
    known = b''
    for path in _with_backups(os.path.join(folder, 'evalset.jsonl')):
        try:
            with open(path, 'rb') as f:
                known += f.read()
        except FileNotFoundError:
            pass
    if not any(isinstance(obj.get('id'), str) for obj in _eval_rows(rec_dir)):
        return 0                # no list of clips to compare with

    def orphan(obj):
        clip = obj.get('id')
        return (isinstance(clip, str) and bool(clip) and os.path.basename(clip) == clip
                and clip.encode('utf-8', 'replace') not in known
                and not any(os.path.exists(os.path.join(folder, clip + suffix))
                            for suffix in audio_clip.SUFFIXES))
    return sum(_rewrite(path, _without_jsonl_rows(orphan)) for path in _runs(rec_dir))
