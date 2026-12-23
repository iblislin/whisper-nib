# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Eval-set store and blind sampler.

The eval set lives in ``<recordings>/evalset/`` (mode 700): audio files (mode 600) plus
``evalset.jsonl``, one JSON object per line. A line is either a saved clip
``{id, kind, wav, source_wav, duration, ref, script_line, created}`` or a skip marker
``{"skipped": <source wav>}``. A read clip also carries ``input_device`` and ``host_api``: the
name of the microphone its take was recorded from and the name of that device's host API, null
when the device could not be named. A row written before those keys existed has neither and
loads unchanged.

The file is append-only. A saved clip can be edited or withdrawn later; that appends a new
version of its row (same ``id``, ``rev`` one higher, ``edited_from`` the ``<id>#<rev>`` of the
version it replaces, a new ``created``, and ``withdrawn: true`` for a withdrawal) and never
touches the old one. Every reader sees only the LATEST version of each clip, and a row written
before versions existed (no ``rev``) is revision 1.

The sampler is *blind*: it uses only column 1 of ``index.tsv`` (the wav name); durations come
from the wav headers. Column 2 of index.tsv is transcription latency and column 3 is the
recognised text, which is split off and discarded unread, so the person labelling a clip
cannot be anchored by what the model heard. Candidates exclude clips already labelled in
``corrections.jsonl`` or shown with a draft in ``corrections-weak.jsonl``, so the eval set
stays disjoint from the training data.
"""
import hashlib
import json
import os
import time

import numpy as np
import soundfile as sf

from whisperwriter import audio_clip, training_exclusion

EVAL_SUBDIR = 'evalset'
QUOTA = {'short': 15, 'mid': 12, 'long': 8}

DRAFTS_FILE = 'drafts.jsonl'
DRAFT_SPARES = 6

_JSONL = 'evalset.jsonl'
_MIN_SECONDS = 3.0
_SHORT_MAX = 10.0
_MID_MAX = 30.0
_BUCKETS = ('short', 'mid', 'long')


def _bucket(duration):
    """short [3, 10), mid [10, 30], long > 30; None for clips under 3 s."""
    if duration < _MIN_SECONDS:
        return None
    if duration < _SHORT_MAX:
        return 'short'
    if duration <= _MID_MAX:
        return 'mid'
    return 'long'


def _jsonl_path(rec_dir):
    return os.path.join(rec_dir, EVAL_SUBDIR, _JSONL)


def _read_jsonl(path):
    """Yield dicts from a JSONL file; a missing file or malformed line is skipped."""
    try:
        # errors='replace': a record cut off mid multi-byte character (a crash while the
        # service was appending) must not make every reader raise UnicodeDecodeError.
        f = open(path, encoding='utf-8', errors='replace')
    except OSError:
        return
    with f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict):
                yield obj


def _eval_rows(rec_dir):
    return list(_read_jsonl(_jsonl_path(rec_dir)))


def _rev(row):
    rev = row.get('rev')
    return rev if isinstance(rev, int) and not isinstance(rev, bool) else 1


def row_key(row):
    """Names one version of a clip: ``<id>#<rev>``. A row written before versions existed has
    no ``rev`` and is revision 1."""
    return f"{row.get('id')}#{_rev(row)}"


def is_withdrawn(row):
    """True for a clip version that took the clip back out of the eval set. Only a literal
    ``true`` counts, as for ``is_assisted``."""
    return row.get('withdrawn') is True


def _latest_rows(rec_dir):
    """The latest version of every clip, withdrawn ones included.

    evalset.jsonl is append-only: editing or withdrawing a clip appends a new row with the
    same ``id`` and never touches the old one, so for each id the LAST row in the file is the
    current version. Clips come out in the order their id first appeared. A row with no id
    (never written by this tool, but older hand-made files have them) is its own clip; skip
    markers are not clips.
    """
    latest, order, loose = {}, [], []
    for obj in _eval_rows(rec_dir):
        cid = obj.get('id')
        if isinstance(cid, str) and cid:
            if cid not in latest:
                order.append(cid)
            latest[cid] = obj
        elif 'skipped' not in obj:
            loose.append(obj)
    return [latest[cid] for cid in order] + loose


def saved_clips(rec_dir, kind=None):
    """Latest version of every clip that is in the eval set (withdrawn clips left out), in
    the order they were first saved; ``kind`` ('free' or 'read') narrows it.

    A clip cut from a recording the user excluded from training (#186,
    ``training_exclusion``) is left out too, so no eval tool scores, lists or exports its text.
    ``eval_wavs`` still counts it: it must stay out of the training set all the same."""
    excluded = training_exclusion.excluded_wavs(rec_dir)
    return [r for r in _latest_rows(rec_dir)
            if not is_withdrawn(r) and (kind is None or r.get('kind') == kind)
            and r.get('source_wav') not in excluded]


def get_clip(rec_dir, clip_id):
    """The latest version of ``clip_id``, or None if it is unknown or withdrawn."""
    for row in saved_clips(rec_dir):
        if row.get('id') == clip_id:
            return row
    return None


def labelled_wavs(rec_dir):
    """Wav names that appear in corrections.jsonl (any action) or corrections-weak.jsonl.

    The weak file holds clips whose draft the user was shown, so they are biased as eval
    material just like labelled ones. A missing file contributes nothing.
    """
    out = set()
    for name in ('corrections.jsonl', 'corrections-weak.jsonl'):
        for obj in _read_jsonl(os.path.join(rec_dir, name)):
            wav = obj.get('wav')
            if isinstance(wav, str) and wav:
                out.add(wav)
    return out


def eval_wavs(rec_dir, strict=False, active_only=False):
    """Every ``wav`` and ``source_wav`` of the saved clips (skip markers excluded).

    With ``strict=False`` a missing or empty evalset.jsonl gives an empty set, which suits
    the sampler. Any caller that uses the result to *prove disjointness* (the r4 training-set
    builder) must pass ``strict=True``: an empty set would make its assertion pass
    vacuously, so it raises ``FileNotFoundError`` when evalset.jsonl is missing and
    ``ValueError`` when it holds no saved clips.

    A withdrawn clip is still counted unless ``active_only``: a recording that has ever been
    in the eval set must stay out of training, even while it waits to be labelled again. Only
    the sampler asks for ``active_only=True``, to offer a withdrawn clip once more.
    """
    if strict and not os.path.isfile(_jsonl_path(rec_dir)):
        raise FileNotFoundError(_jsonl_path(rec_dir))
    out = set()
    for obj in (saved_clips(rec_dir) if active_only else _latest_rows(rec_dir)):
        for key in ('wav', 'source_wav'):
            val = obj.get(key)
            if isinstance(val, str) and val:
                out.add(val)
    if strict and not out:
        raise ValueError(f'{_jsonl_path(rec_dir)} holds no saved clips')
    return out


def _skipped_wavs(rec_dir):
    out = set()
    for obj in _eval_rows(rec_dir):
        val = obj.get('skipped')
        if isinstance(val, str) and val:
            out.add(val)
    return out


def _index_wavs(rec_dir):
    """Yield wav names from index.tsv.

    Column 2 of index.tsv is transcription latency, not audio length, so it is ignored
    here; durations come from the wav header. Column 3 (the text) is split off and
    discarded without being returned or inspected.
    """
    try:
        f = open(os.path.join(rec_dir, 'index.tsv'), encoding='utf-8', errors='replace')
    except OSError:
        return
    with f:
        for line in f:
            parts = line.rstrip('\n').split('\t', 2)[:2]
            if len(parts) == 2 and parts[0]:
                yield parts[0]


def _wav_duration(path):
    """Duration in seconds from the wav header, or None if it cannot be read."""
    try:
        return audio_clip.info(path).duration
    except audio_clip.ClipError:
        return None


def saved_script_lines(rec_dir):
    """Script line numbers already recorded in read-aloud mode."""
    out = set()
    for obj in saved_clips(rec_dir):
        line = obj.get('script_line')
        if isinstance(line, int) and not isinstance(line, bool):
            out.add(line)
    return out


def progress(rec_dir):
    """Counts of saved clips: per kind, and per duration bucket for free clips."""
    out = {'free': 0, 'read': 0, 'short': 0, 'mid': 0, 'long': 0}
    for obj in saved_clips(rec_dir):
        kind = obj.get('kind')
        if kind not in ('free', 'read'):
            continue
        out[kind] += 1
        if kind == 'free':
            bucket = _bucket(float(obj.get('duration') or 0.0))
            if bucket:
                out[bucket] += 1
    return out


def bucket_of(duration):
    """Public name of the duration bucket ('short', 'mid', 'long') or None under 3 s."""
    return _bucket(duration)


def listen_queue(rec_dir, seed=20261126):
    """(wav, duration) pairs in presentation order.

    Per bucket: candidates are index rows whose wav exists with a readable header, is not
    labelled and is not already in the eval set (saved or skipped). Each clip gets a
    stable key ``sha256(f'{seed}:{wav}')`` that depends on that clip alone, so the order
    survives the candidate set changing between calls (the live service adds and prunes
    recordings constantly). Candidates are sorted by key and the buckets are interleaved
    round-robin. The lists are NOT cut to the quota: a skipped clip does not count towards
    it, so the caller keeps going past skips and stops a bucket itself once
    ``progress()[bucket] >= QUOTA[bucket]``.
    """
    excluded = (labelled_wavs(rec_dir) | eval_wavs(rec_dir, active_only=True)
                | _skipped_wavs(rec_dir)
                | training_exclusion.excluded_wavs(rec_dir))     # #186: never offered
    cands = {b: [] for b in _BUCKETS}
    seen = set()
    for wav in _index_wavs(rec_dir):
        if wav in excluded or wav in seen:
            continue
        seen.add(wav)
        path = os.path.join(rec_dir, wav)
        if not os.path.isfile(path):
            continue
        duration = _wav_duration(path)
        if duration is None:
            continue
        bucket = _bucket(duration)
        if bucket is None:
            continue
        cands[bucket].append((wav, duration))

    picked = []
    for b in _BUCKETS:
        picked.append(sorted(cands[b], key=lambda it: hashlib.sha256(
            f'{seed}:{it[0]}'.encode()).digest()))

    out = []
    for i in range(max((len(p) for p in picked), default=0)):
        for p in picked:
            if i < len(p):
                out.append(p[i])
    return out


def is_assisted(row):
    """True for a saved clip typed over a third-party model's draft.

    A row written before drafts existed has no ``assisted`` key and is blind. Only a literal
    ``true`` counts, so a malformed value can never move a clip into the assisted subset.
    """
    return row.get('assisted') is True


def load_drafts(rec_dir):
    """``{wav: {'draft', 'draft_model'}}`` from ``<rec>/evalset/drafts.jsonl``.

    One JSON object per line ``{wav, draft, draft_model, ...}`` (tools/evalset_drafts.py
    writes it; the extra fields record model revision and post-processing). A line is
    ignored unless ``wav`` is a bare file name and ``draft`` and ``draft_model`` are
    non-blank text, so a clip without a usable draft is simply blind. The last line for
    a wav wins. A missing file gives ``{}``.
    """
    out = {}
    for obj in _read_jsonl(os.path.join(rec_dir, EVAL_SUBDIR, DRAFTS_FILE)):
        wav, draft, model = obj.get('wav'), obj.get('draft'), obj.get('draft_model')
        if not (isinstance(wav, str) and wav and os.path.basename(wav) == wav):
            continue
        if not (isinstance(draft, str) and draft.strip()
                and isinstance(model, str) and model.strip()):
            continue
        out[wav] = {'draft': draft, 'draft_model': model}
    return out


def draft_plan(rec_dir, spares=DRAFT_SPARES, queue=None):
    """The ``(wav, duration)`` pairs worth drafting, in queue order.

    The listen window walks ``listen_queue`` and offers a clip while its bucket's saved count
    is under ``QUOTA``, so with no skips it shows the first ``QUOTA - saved`` clips of each
    bucket. This returns exactly those plus ``spares`` more per bucket, to cover skips: a
    clip past the plan simply has no draft and is shown blank.
    """
    done = progress(rec_dir)
    need = {b: max(0, QUOTA[b] - done[b]) + spares for b in _BUCKETS}
    taken = {b: 0 for b in _BUCKETS}
    out = []
    for wav, duration in (listen_queue(rec_dir) if queue is None else queue):
        bucket = _bucket(duration)
        if bucket is not None and taken[bucket] < need[bucket]:
            taken[bucket] += 1
            out.append((wav, duration))
    return out


def ensure_dir(rec_dir):
    """Create ``<rec_dir>/evalset`` with mode 700 and return its path."""
    path = os.path.join(rec_dir, EVAL_SUBDIR)
    os.makedirs(path, mode=0o700, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def _append(rec_dir, obj):
    path = _jsonl_path(rec_dir)
    prefix = ''
    try:
        with open(path, 'rb') as f:
            f.seek(0, os.SEEK_END)
            if f.tell():
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b'\n':
                    # A torn tail from an interrupted write: end that line first so this
                    # record does not get glued onto it and lost with it.
                    prefix = '\n'
    except OSError:
        pass
    with open(path, 'a', encoding='utf-8') as f:
        f.write(prefix + json.dumps(obj, ensure_ascii=False) + '\n')
        f.flush()
        os.fsync(f.fileno())
    os.chmod(path, 0o600)


def _next_number(rec_dir, kind):
    prefix = kind + '-'
    top = 0
    for obj in _eval_rows(rec_dir):
        rid = obj.get('id')
        if isinstance(rid, str) and rid.startswith(prefix):
            try:
                top = max(top, int(rid[len(prefix):]))
            except ValueError:
                pass
    return top + 1


def save_clip(rec_dir, *, kind, ref, source_wav, audio=None, sample_rate=16000,
              script_line=None, draft=None, draft_model=None,
              input_device=None, host_api=None):
    """Save one labelled clip into the eval set and append its record.

    kind ``free``: hard-link ``source_wav`` (a name in ``rec_dir``) into evalset/. The
    original recording is never copied and never opened for writing: a hard link shares
    the inode, so a failing link raises instead of falling back to a copy.
    kind ``read``: write ``audio`` (int16 ndarray) as a new wav.
    ``script_line`` (read-aloud mode) is stored as-is; null for free clips.
    ``input_device`` / ``host_api`` (read clips only): the microphone the take was recorded
    from and its host API (MME, WASAPI, ALSA ...), named as sound_devices names them. A read
    clip always carries both keys, null when the device could not be named; a row without
    the keys was written before the field existed.
    ``draft`` / ``draft_model`` (free clips only, both or neither): the third-party model's
    draft the person was shown and the model that made it. The record then carries
    ``assisted: true``, ``draft`` and ``draft_model``; without them it has none of the three
    keys, which is how every row written before drafts existed reads (blind).

    The id is allocated by exclusive create, so an existing file in evalset/ is never
    overwritten; if anything fails after the file appears, it is removed again.
    """
    if kind not in ('free', 'read'):
        raise ValueError(f'unknown kind: {kind!r}')
    if not isinstance(ref, str) or not ref.strip():
        raise ValueError('ref must be non-empty text')
    if kind != 'read' and (input_device is not None or host_api is not None):
        raise ValueError('only a read clip records an input device')
    for name, value in (('input_device', input_device), ('host_api', host_api)):
        if value is not None and not (isinstance(value, str) and value.strip()):
            raise ValueError(f'{name} must be non-blank text or None')
    assisted = draft is not None or draft_model is not None
    if assisted:
        if kind != 'free':
            raise ValueError('only a free clip can carry a draft')
        if not (isinstance(draft, str) and draft.strip()
                and isinstance(draft_model, str) and draft_model.strip()):
            raise ValueError('draft and draft_model must both be non-empty text')

    if kind == 'free':
        if not source_wav or os.path.basename(source_wav) != source_wav:
            raise ValueError('source_wav must be a bare file name')
        src = os.path.join(rec_dir, source_wav)
        # Read the duration from the original BEFORE linking, so a corrupt or missing
        # source raises with nothing created.
        duration = audio_clip.info(src).duration
    else:
        if audio is None:
            raise ValueError('audio is required for kind "read"')
        audio = np.asarray(audio)
        if audio.dtype != np.int16:
            raise ValueError('audio must be an int16 array')
        duration = len(audio) / float(sample_rate)
        source_wav = None

    d = ensure_dir(rec_dir)
    n = _next_number(rec_dir, kind)
    for _ in range(10000):
        clip_id = f'{kind}-{n:03d}'
        # a hard link holds what its source holds: a FLAC stays a FLAC (#247)
        suffix = os.path.splitext(source_wav)[1].lower() if kind == 'free' else '.wav'
        dst_name = f'{clip_id}{suffix}'
        dst = os.path.join(d, dst_name)
        if any(os.path.exists(os.path.join(d, clip_id + s)) for s in audio_clip.SUFFIXES):
            n += 1                  # the id is taken, whatever the format of its clip
            continue
        try:
            if kind == 'free':
                os.link(src, dst)
            else:
                fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                try:
                    with os.fdopen(fd, 'wb') as f:
                        sf.write(f, audio, sample_rate, format='WAV', subtype='PCM_16')
                except BaseException:
                    os.unlink(dst)
                    raise
        except FileExistsError:
            n += 1
            continue
        break
    else:
        raise OSError('could not allocate a free id in evalset/')

    try:
        os.chmod(dst, 0o600)
        record = {
            'id': clip_id,
            'kind': kind,
            'wav': dst_name,
            'source_wav': source_wav,
            'duration': round(float(duration), 3),
            'ref': ref,
            'script_line': script_line,
            'created': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
        }
        if kind == 'read':
            record.update(input_device=input_device, host_api=host_api)
        if assisted:
            record.update(assisted=True, draft_model=draft_model, draft=draft)
        _append(rec_dir, record)
    except BaseException:
        os.unlink(dst)
        raise
    return record


def _next_version(row, **changes):
    """``row`` with ``changes`` as the version that replaces it: same id, ``rev`` one higher,
    ``edited_from`` naming the version it replaces and ``created`` set to now."""
    new = dict(row)
    new.update(changes)
    new.update(rev=_rev(row) + 1, edited_from=row_key(row),
               created=time.strftime('%Y-%m-%dT%H:%M:%S%z'))
    return new


def update_clip(rec_dir, clip_id, ref):
    """Give a saved clip a new reference text and return its (new) latest row.

    Nothing is rewritten: a new version of the row is appended (see ``_latest_rows``) and
    the old one stays in the file. The audio and the assisted/draft fields carry over. The
    same text again appends nothing. ValueError for an unknown or withdrawn clip or a blank
    text.
    """
    if not isinstance(ref, str) or not ref.strip():
        raise ValueError('ref must be non-empty text')
    row = get_clip(rec_dir, clip_id)
    if row is None:
        raise ValueError(f'no saved clip {clip_id!r}')
    if row.get('ref') == ref:
        return row
    new = _next_version(row, ref=ref)
    # tools/normalize_labels.py's text belongs to the old ref: carried over, every reader
    # (label_rules.label_text) would keep preferring it over the edit
    new.pop('ref_normalized', None)
    new.pop('normalized_rules', None)
    _append(rec_dir, new)
    return new


def withdraw_clip(rec_dir, clip_id):
    """Take a saved clip back out of the eval set and return the row that says so.

    Appends a new version marked ``withdrawn: true``; the clip, its text and its audio file
    stay on disk. It no longer counts anywhere, its recording is offered for labelling again
    (a new label is a new clip with a new id) and it stays out of the training set
    (``eval_wavs``). ValueError for an unknown or already withdrawn clip.
    """
    row = get_clip(rec_dir, clip_id)
    if row is None:
        raise ValueError(f'no saved clip {clip_id!r}')
    new = _next_version(row, withdrawn=True)
    _append(rec_dir, new)
    return new


def skip_clip(rec_dir, source_wav):
    """Record that ``source_wav`` was skipped so it is not offered again."""
    ensure_dir(rec_dir)
    _append(rec_dir, {'skipped': source_wav})
