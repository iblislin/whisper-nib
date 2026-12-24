# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Delete one dictation's audio and every stored copy of its text (#186: the correction window's
right-click item 「刪除這筆的聲音與文字」). Not undoable: nothing is moved to a bin.

A record is named by its wav name, the key of every file below. What `delete_record` removes,
all inside the recordings folder:

- the audio: `<wav>` and its hard link `labeled/<wav>` (correction_panel.protect_labeled_wav);
- `index.tsv`: the record's line (its recognised text);
- `sessions.tsv`: the record's line, and the previous-segment context of any later line that
  holds the record's text (the context is the tail of the text before it, transcription.py);
- `corrections.jsonl`, `corrections-weak.jsonl`, `drafts.jsonl` (the review tools' machine
  drafts) and every backup `tools/normalize_labels.py` made of them (`<file>.bak-*`): the
  record's rows;
- `decode.jsonl`: the record's row, and a prompt in `prompts.jsonl` no row uses any more
  (decode_log.prune);
- `evalset/`: every version of a clip cut from the record (its row in `evalset.jsonl` and the
  backups of it, and the clip's own audio file), a skip marker naming it, and its row in
  `evalset/drafts.jsonl`.

A line that is not JSON is kept unless it names the record (a torn line of the record's own).
Then the record is marked excluded from training (training_exclusion), which stores its name
only, so a copy that turns up again from elsewhere is still never a label.

Not reachable from here, and so not removed: the application log (`whisperwriter.log` and its
old copies `.1` and `.2`, the systemd journal), which carries the recognised text while
misc.print_to_terminal is on; a copy the user made outside the recordings folder (an exported
training set, another machine).

Writers inside this process take `WRITE_LOCK` around an append to index.tsv, sessions.tsv and
the correction files, so a rewrite here never loses a line appended meanwhile. A rewrite also
compares the file's size and time before replacing it and starts again when another process
changed it.
"""
import glob
import json
import os
import threading

from whisperwriter import audio_clip, decode_log, training_exclusion

WRITE_LOCK = threading.RLock()

INDEX_FILE = 'index.tsv'
SESSIONS_FILE = 'sessions.tsv'
LABELED_DIR = 'labeled'
EVAL_SUBDIR = 'evalset'
# Files of one JSON object per line keyed by `wav`, relative to the recordings folder.
WAV_KEYED_JSONL = ('corrections.jsonl', 'corrections-weak.jsonl', 'drafts.jsonl')
REWRITE_ATTEMPTS = 5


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
        tmp = path + '.tmp-delete'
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


def _without_jsonl_rows(match, wav):
    """A transform dropping the lines whose JSON object `match`es, and torn lines naming `wav`."""
    needle = wav.encode('utf-8')

    def transform(lines):
        kept, removed = [], 0
        for raw in lines:
            try:
                obj = json.loads(raw.decode('utf-8')) if raw.strip() else None
            except (ValueError, UnicodeDecodeError):
                obj = False
            if obj is False:
                drop = needle in raw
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


def _index_texts(rec_dir, wav):
    """The recognised texts index.tsv holds for `wav` (normally one)."""
    texts = []
    try:
        with open(os.path.join(rec_dir, INDEX_FILE), 'rb') as f:
            for raw in f:
                parts = raw.rstrip(b'\n').decode('utf-8', errors='replace').rstrip('\r').split('\t', 2)
                if parts[0] == wav and len(parts) == 3:
                    texts.append(parts[2])
    except OSError:
        pass
    return texts


def _scrub_index(rec_dir, wav):
    needle = wav.encode('utf-8')

    def transform(lines):
        kept = [raw for raw in lines if raw.split(b'\t', 1)[0] != needle]
        return kept, len(lines) - len(kept)
    return _rewrite(os.path.join(rec_dir, INDEX_FILE), transform)


def _scrub_sessions(rec_dir, wav, texts):
    """Drop the record's line and blank a later line's context that holds one of `texts`."""
    needle = wav.encode('utf-8')
    texts = [t for t in (_flat(t).strip() for t in texts) if t]

    def holds_text(context):
        context = context.strip()
        return bool(context) and any(context in text or text in context for text in texts)

    def transform(lines):
        kept, changed = [], 0
        for raw in lines:
            parts = raw.split(b'\t', 3)
            if parts[0] == needle:
                changed += 1
                continue
            if len(parts) == 4 and holds_text(parts[3].decode('utf-8', errors='replace').rstrip('\r')):
                raw = b'\t'.join(parts[:3] + [b''])
                changed += 1
            kept.append(raw)
        return kept, changed
    return _rewrite(os.path.join(rec_dir, SESSIONS_FILE), transform)


def _with_backups(path):
    """`path` and every backup tools/normalize_labels.py made of it."""
    return [path] + sorted(glob.glob(glob.escape(path) + '.bak-*'))


def _remove_file(path):
    try:
        os.remove(path)
        return 1
    except FileNotFoundError:
        return 0


def _scrub_evalset(rec_dir, wav):
    """Every version of a clip cut from `wav`, its audio, a skip marker naming it and its draft."""
    folder = os.path.join(rec_dir, EVAL_SUBDIR)
    if not os.path.isdir(folder):
        return 0
    jsonl = os.path.join(folder, 'evalset.jsonl')
    ids, clip_wavs = set(), set()
    for path in _with_backups(jsonl):
        try:
            with open(path, encoding='utf-8', errors='replace') as f:
                for line in f:
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(obj, dict) and obj.get('source_wav') == wav:
                        if isinstance(obj.get('id'), str) and obj['id']:
                            ids.add(obj['id'])
                        clip = obj.get('wav')
                        if isinstance(clip, str) and os.path.basename(clip) == clip and clip:
                            clip_wavs.add(clip)
        except OSError:
            continue

    def match(obj):
        return (obj.get('source_wav') == wav or obj.get('skipped') == wav
                or (isinstance(obj.get('id'), str) and obj.get('id') in ids))
    removed = 0
    for path in _with_backups(jsonl):
        removed += _rewrite(path, _without_jsonl_rows(match, wav))
    for clip in clip_wavs:
        removed += _remove_file(os.path.join(folder, clip))
    for path in _with_backups(os.path.join(folder, 'drafts.jsonl')):
        removed += _rewrite(path, _without_jsonl_rows(lambda obj: obj.get('wav') == wav, wav))
    return removed


def delete_record(rec_dir, wav):
    """Delete the record `wav` of the recordings folder `rec_dir` as the module docstring says.
    Returns {what: count} of what was removed (files, lines). Raises ValueError for a name that
    is not a bare wav name and OSError when a file cannot be removed or rewritten; what was
    removed before stays removed, and running it again finishes the job."""
    if not _is_bare_wav(wav):
        raise ValueError(f'not a record name: {wav!r}')
    done = {}
    with WRITE_LOCK:
        texts = _index_texts(rec_dir, wav)
        done['audio'] = (_remove_file(os.path.join(rec_dir, wav))
                         + _remove_file(os.path.join(rec_dir, LABELED_DIR, wav)))
        done['index'] = _scrub_index(rec_dir, wav)
        done['sessions'] = _scrub_sessions(rec_dir, wav, texts)
        for name in WAV_KEYED_JSONL:
            count = 0
            for path in _with_backups(os.path.join(rec_dir, name)):
                count += _rewrite(path, _without_jsonl_rows(lambda obj: obj.get('wav') == wav, wav))
            done[name] = count
        done['decode'] = decode_log.prune(rec_dir, [wav])
        done['evalset'] = _scrub_evalset(rec_dir, wav)
    training_exclusion.set_excluded(rec_dir, wav, True)
    return done
