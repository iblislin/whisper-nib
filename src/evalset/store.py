"""
Eval-set store and blind sampler.

The eval set lives in ``<recordings>/evalset/`` (mode 700): audio files (mode 600) plus
``evalset.jsonl``, one JSON object per line. A line is either a saved clip
``{id, kind, wav, source_wav, duration, ref, script_line, created}`` or a skip marker
``{"skipped": <source wav>}``.

The sampler is *blind*: it reads only the first two columns of ``index.tsv`` (wav name and
duration), never the recognised text, so the person labelling a clip cannot be anchored by
what the model heard. Candidates exclude clips already labelled in ``corrections.jsonl`` so
the eval set stays disjoint from the training data.
"""
import json
import os
import random
import shutil
import time

import numpy as np
import soundfile as sf

EVAL_SUBDIR = 'evalset'
QUOTA = {'short': 15, 'mid': 12, 'long': 8}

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
        f = open(path, encoding='utf-8')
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
    """Wav names that appear in corrections.jsonl (any action)."""
    out = set()
    for obj in _read_jsonl(os.path.join(rec_dir, 'corrections.jsonl')):
        wav = obj.get('wav')
        if isinstance(wav, str) and wav:
            out.add(wav)
    return out


def eval_wavs(rec_dir):
    """Every ``wav`` and ``source_wav`` in the eval set, plus skipped sources."""
    out = set()
    for obj in _eval_rows(rec_dir):
        for key in ('wav', 'source_wav', 'skipped'):
            val = obj.get(key)
            if isinstance(val, str) and val:
                out.add(val)
    return out


def _index_rows(rec_dir):
    """Yield (wav, duration) from index.tsv without ever holding the text column."""
    try:
        f = open(os.path.join(rec_dir, 'index.tsv'), encoding='utf-8', errors='replace')
    except OSError:
        return
    with f:
        for line in f:
            parts = line.rstrip('\n').split('\t', 2)[:2]
            if len(parts) != 2:
                continue
            wav, dur = parts
            try:
                duration = float(dur)
            except ValueError:
                continue
            if wav:
                yield wav, duration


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


def listen_queue(rec_dir, seed=20261126):
    """(wav, duration) pairs in presentation order.

    Per bucket: candidates are index rows whose wav exists, is not labelled and is not
    already in the eval set (saved or skipped). Sorted before shuffling so the order does
    not depend on index.tsv ordering quirks, shuffled with ``random.Random(seed)``, cut to
    the bucket's remaining quota, then buckets are interleaved round-robin.
    """
    excluded = labelled_wavs(rec_dir) | eval_wavs(rec_dir)
    cands = {b: [] for b in _BUCKETS}
    seen = set()
    for wav, duration in _index_rows(rec_dir):
        if wav in excluded or wav in seen:
            continue
        bucket = _bucket(duration)
        if bucket is None:
            continue
        if not os.path.isfile(os.path.join(rec_dir, wav)):
            continue
        seen.add(wav)
        cands[bucket].append((wav, duration))

    done = progress(rec_dir)
    rng = random.Random(seed)
    picked = []
    for b in _BUCKETS:
        items = sorted(cands[b])
        rng.shuffle(items)
        picked.append(items[:max(0, QUOTA[b] - done[b])])

    out = []
    for i in range(max((len(p) for p in picked), default=0)):
        for p in picked:
            if i < len(p):
                out.append(p[i])
    return out


def ensure_dir(rec_dir):
    """Create ``<rec_dir>/evalset`` with mode 700 and return its path."""
    path = os.path.join(rec_dir, EVAL_SUBDIR)
    os.makedirs(path, mode=0o700, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def _append(rec_dir, obj):
    path = _jsonl_path(rec_dir)
    with open(path, 'a', encoding='utf-8') as f:
        f.write(json.dumps(obj, ensure_ascii=False) + '\n')
        f.flush()
        os.fsync(f.fileno())
    os.chmod(path, 0o600)


def _next_id(rec_dir, kind):
    prefix = kind + '-'
    top = 0
    for obj in _eval_rows(rec_dir):
        rid = obj.get('id')
        if isinstance(rid, str) and rid.startswith(prefix):
            try:
                top = max(top, int(rid[len(prefix):]))
            except ValueError:
                pass
    return f'{kind}-{top + 1:03d}'


def save_clip(rec_dir, *, kind, ref, source_wav, audio=None, sample_rate=16000,
              script_line=None):
    """Save one labelled clip into the eval set and append its record.

    kind ``free``: hard-link ``source_wav`` (a name in ``rec_dir``) into evalset/.
    kind ``read``: write ``audio`` (int16 ndarray) as a new wav.
    ``script_line`` (read-aloud mode) is stored as-is; null for free clips.
    """
    if kind not in ('free', 'read'):
        raise ValueError(f'unknown kind: {kind!r}')
    if not isinstance(ref, str) or not ref.strip():
        raise ValueError('ref must be non-empty text')

    d = ensure_dir(rec_dir)
    clip_id = _next_id(rec_dir, kind)
    dst_name = f'{clip_id}.wav'
    dst = os.path.join(d, dst_name)

    if kind == 'free':
        if not source_wav or os.path.basename(source_wav) != source_wav:
            raise ValueError('source_wav must be a bare file name')
        src = os.path.join(rec_dir, source_wav)
        try:
            os.link(src, dst)
        except OSError:
            shutil.copy2(src, dst)
        duration = sf.info(dst).duration
    else:
        if audio is None:
            raise ValueError('audio is required for kind "read"')
        audio = np.asarray(audio)
        if audio.dtype != np.int16:
            raise ValueError('audio must be an int16 array')
        sf.write(dst, audio, sample_rate, subtype='PCM_16')
        duration = len(audio) / float(sample_rate)
        source_wav = None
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
    _append(rec_dir, record)
    return record


def skip_clip(rec_dir, source_wav):
    """Record that ``source_wav`` was skipped so it is not offered again."""
    ensure_dir(rec_dir)
    _append(rec_dir, {'skipped': source_wav})
