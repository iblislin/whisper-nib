# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Eval-set store and blind sampler.

The eval set lives in ``<recordings>/evalset/`` (mode 700): audio files (mode 600) plus
``evalset.jsonl``, one JSON object per line. A line is either a saved clip
``{id, kind, wav, source_wav, duration, ref, script_line, created}`` or a skip marker
``{"skipped": <source wav>}``.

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


def eval_wavs(rec_dir, strict=False):
    """Every ``wav`` and ``source_wav`` of the saved clips (skip markers excluded).

    With ``strict=False`` a missing or empty evalset.jsonl gives an empty set, which suits
    the sampler. Any caller that uses the result to *prove disjointness* (the r4 training-set
    builder) must pass ``strict=True``: an empty set would make its assertion pass
    vacuously, so it raises ``FileNotFoundError`` when evalset.jsonl is missing and
    ``ValueError`` when it holds no saved clips.
    """
    if strict and not os.path.isfile(_jsonl_path(rec_dir)):
        raise FileNotFoundError(_jsonl_path(rec_dir))
    out = set()
    for obj in _eval_rows(rec_dir):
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
        return sf.info(path).duration
    except (RuntimeError, OSError):
        return None


def saved_script_lines(rec_dir):
    """Script line numbers already recorded in read-aloud mode."""
    out = set()
    for obj in _eval_rows(rec_dir):
        line = obj.get('script_line')
        if isinstance(line, int) and not isinstance(line, bool):
            out.add(line)
    return out


def progress(rec_dir):
    """Counts of saved clips: per kind, and per duration bucket for free clips."""
    out = {'free': 0, 'read': 0, 'short': 0, 'mid': 0, 'long': 0}
    for obj in _eval_rows(rec_dir):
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
    excluded = labelled_wavs(rec_dir) | eval_wavs(rec_dir) | _skipped_wavs(rec_dir)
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
              script_line=None, draft=None, draft_model=None):
    """Save one labelled clip into the eval set and append its record.

    kind ``free``: hard-link ``source_wav`` (a name in ``rec_dir``) into evalset/. The
    original recording is never copied and never opened for writing: a hard link shares
    the inode, so a failing link raises instead of falling back to a copy.
    kind ``read``: write ``audio`` (int16 ndarray) as a new wav.
    ``script_line`` (read-aloud mode) is stored as-is; null for free clips.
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
        duration = sf.info(src).duration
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
        dst_name = f'{clip_id}.wav'
        dst = os.path.join(d, dst_name)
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
        if assisted:
            record.update(assisted=True, draft_model=draft_model, draft=draft)
        _append(rec_dir, record)
    except BaseException:
        os.unlink(dst)
        raise
    return record


def skip_clip(rec_dir, source_wav):
    """Record that ``source_wav`` was skipped so it is not offered again."""
    ensure_dir(rec_dir)
    _append(rec_dir, {'skipped': source_wav})
