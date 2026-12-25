# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Issue #46: what each saved recording was decoded with, in `recordings/decode.jsonl`.

One JSON object per saved WAV, appended when the recognition has finished, keyed by the WAV
name like index.tsv, corrections.jsonl and sessions.tsv. It exists so that r4 training can
reproduce the conditions a draft was made under, and so a wrong draft can be traced to its
hotwords or prompt.

`hotwords` and `initial_prompt` are long and rarely change, so a row carries only their
sha256 (`hotwords_sha`, `initial_prompt_sha`: the first 16 hex digits, 64 bits, lengthened to
the full 64 when two different texts would share a prefix) and the full text is stored once in
`recordings/prompts.jsonl` as `{"sha": ..., "text": ...}`.

index.tsv is deliberately left alone: its readers (correction panel, evalset store, export
tools) split a row on tabs into a fixed set of columns, so an extra column is not safe, and
a JSON object per row can grow keys without breaking anyone.

Rows are appended open-append-close like the correction files. Removing rows (when
the save_recordings cap deletes a WAV) rewrites the file through a temporary file and an
atomic replace. Every write in this process is serialised by one lock; the files are only ever
written by the recogniser (one dictation at a time), other tools just read them.
"""
import hashlib
import json
import os
import threading

from whisperwriter import line_files

DECODE_FILE = 'decode.jsonl'
PROMPTS_FILE = 'prompts.jsonl'
LABELED_DIR = 'labeled'     # where correction_panel.protect_labeled_wav links labelled WAVs
TMP_SUFFIX = '.tmp'
SHA_SHORT = 16
SCHEMA = 1

_LOCK = threading.Lock()

# The engines tell transcription.transcribe() what they really passed to the decoder through
# this thread-local note, which keeps the engine functions' signatures (pinned by the rewrite
# specs) as they are. transcribe() runs on one thread from start to end, so the note it reads
# is the one its own engine call wrote.
_NOTE = threading.local()


def note_decode(**fields):
    """Called by an engine just before it decodes: the options it is passing."""
    _NOTE.fields = fields


def add_note(**fields):
    """Add fields to the note this thread's engine already made (what it learned after the
    decode: an API reply's timing). Nothing is noted when the engine noted nothing, so an
    engine that notes nothing still leaves no row."""
    current = getattr(_NOTE, 'fields', None)
    if current is not None:
        current.update(fields)


def take_note():
    """The fields the engine last noted on this thread (None if none), and forget them."""
    fields = getattr(_NOTE, 'fields', None)
    _NOTE.fields = None
    return fields


def _sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _read_jsonl(path):
    """[(raw line, parsed object or None)] of a JSONL file; [] when there is none. A line that was
    cut off inside a character stays what it is: _rewrite gives its bytes back."""
    try:
        with open(path, encoding='utf-8', errors='surrogateescape') as f:
            lines = f.read().split('\n')
    except FileNotFoundError:
        return []
    out = []
    for line in lines:
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            obj = None
        out.append((line, obj if isinstance(obj, dict) else None))
    return out


def _append(path, obj):
    line_files.append(path, json.dumps(obj, ensure_ascii=False) + '\n')


def _rewrite(path, lines):
    """Replace `path` with `lines` through a sibling temporary file (same default mode as an
    appended file, atomic replace)."""
    tmp = path + TMP_SUFFIX
    with open(tmp, 'w', encoding='utf-8', errors='surrogateescape', newline='\n') as f:
        for line in lines:
            f.write(line + '\n')
    os.replace(tmp, path)


def _store_text(folder, text, known):
    """The sha under which `text` is stored in prompts.jsonl, appending it when it is new.

    `known` is {sha: text} read from the file; it is updated.
    """
    digest = _sha(text)
    for length in (SHA_SHORT, len(digest)):
        sha = digest[:length]
        if sha not in known:
            _append(os.path.join(folder, PROMPTS_FILE), {'sha': sha, 'text': text})
            known[sha] = text
            return sha
        if known[sha] == text:
            return sha
    return digest       # unreachable: the full digest cannot collide with another text


def record(folder, wav, fields, initial_prompt=None, hotwords=None):
    """Append the decode row of `wav`; the prompt texts go to prompts.jsonl once.

    `fields` is the engine's note (backend, model, language, ...); the row adds the WAV name
    and the two shas. Nothing is written when the WAV is not in `folder` (a small
    save_recordings cap can prune the file just saved). Raises OSError.
    """
    if not os.path.isfile(os.path.join(folder, wav)):
        return False
    with _LOCK:
        known = {obj.get('sha'): obj.get('text')
                 for _line, obj in _read_jsonl(os.path.join(folder, PROMPTS_FILE)) if obj}
        row = {'v': SCHEMA, 'wav': wav}
        row.update(fields)
        row['initial_prompt_sha'] = _store_text(folder, initial_prompt, known) \
            if initial_prompt else None
        row['hotwords_sha'] = _store_text(folder, hotwords, known) if hotwords else None
        _append(os.path.join(folder, DECODE_FILE), row)    # after the texts it refers to
    return True


def prune(folder, deleted):
    """Drop the rows of the WAVs just deleted by the save_recordings cap.

    A WAV that also exists under labeled/ (a labelled clip is hard-linked there so the cap
    cannot delete it) still exists, so its row stays: it is exactly the one r4 training needs.
    Lines that are not JSON objects are kept as they are. Afterwards prompts.jsonl loses the
    texts no remaining row refers to (the prompt text is as private as the recording, so it
    does not outlive the last row that uses it). Raises OSError.
    """
    deleted = set(deleted)
    if not deleted:
        return 0
    decode_path = os.path.join(folder, DECODE_FILE)
    with _LOCK:
        rows = _read_jsonl(decode_path)
        keep, removed = [], 0
        for line, obj in rows:
            wav = obj.get('wav') if obj else None
            if wav in deleted and not os.path.exists(os.path.join(folder, LABELED_DIR, wav)):
                removed += 1
            else:
                keep.append((line, obj))
        if not removed:
            return 0
        # The texts first (#354): cut short in between, the row is still there and brings the next
        # call here again. The other way round a text without a row would stay.
        used = {obj.get(key) for _line, obj in keep if obj
                for key in ('initial_prompt_sha', 'hotwords_sha')}
        prompts_path = os.path.join(folder, PROMPTS_FILE)
        prompts = _read_jsonl(prompts_path)
        kept_prompts = [line for line, obj in prompts if not obj or obj.get('sha') in used]
        if len(kept_prompts) != len(prompts):
            _rewrite(prompts_path, kept_prompts)
        _rewrite(decode_path, [line for line, _obj in keep])
    return removed


def drop_leftovers(folder):
    """Remove what a killed rewrite left (#354): a copy of the prompts nobody would clean."""
    with _LOCK:
        for name in (DECODE_FILE, PROMPTS_FILE):
            try:
                os.remove(os.path.join(folder, name + TMP_SUFFIX))
            except OSError:
                pass
