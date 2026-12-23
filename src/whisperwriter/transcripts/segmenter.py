# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Energy-based sentence cutter for the offline transcriber (#14, spec 5.3).

Takes the decoded 16 kHz mono int16 stream (an in-memory array or a ``numpy.memmap`` of the
temp PCM file) and returns the sample ranges to send to the engine, one request each. Numpy
only: neither faster-whisper nor Silero is available in the Windows build.

All constants are provisional starting points; the real-recording measurements in Task 12
tune them.
"""
from collections import namedtuple

import numpy as np

SAMPLE_RATE = 16000
FRAME_MS = 30
SILENCE_MS = 500             # a pause at least this long ends a sentence
MAX_SENTENCE_S = 10.0
PAD_MS = 200                 # context kept on each side of a sentence
MIN_SPEECH_MS = 250          # shorter islands (clicks, coughs) are dropped
FLOOR_PERCENTILE = 10
ABOVE_FLOOR_DB = 10.0        # speech is this far above the noise floor ...
ABSOLUTE_FLOOR_DBFS = -55.0  # ... but never below this level
# Frames quieter than this are digital silence (exact zeros, a muted stretch, a gap a recorder
# left empty, at most dither noise of about -96 dBFS RMS): no room or microphone is that quiet
# (the room tone in docs/transcriber-report.md is about -41 dBFS). They carry no information
# about the noise floor, so the floor and the peak are estimated from the frames above this level only; without
# that, more than FLOOR_PERCENTILE percent of zeros pull the floor to -120 dBFS, the threshold
# drops to ABSOLUTE_FLOOR_DBFS and every pause of the real recording counts as speech.
DIGITAL_SILENCE_DBFS = -80.0
PEAK_PERCENTILE = 95

Span = namedtuple('Span', 'start end')   # sample indices, end exclusive

_FRAME = SAMPLE_RATE * FRAME_MS // 1000
_BLOCK_FRAMES = 60 * SAMPLE_RATE // _FRAME      # 60 s of frames per block: bounded memory
_MIN_DB = -120.0


def frame_levels(samples):
    """dBFS (RMS) of every 30 ms frame; the last frame may be partial.

    Reads ``samples`` in blocks of at most 60 s, so a memmap is never pulled into memory whole.
    """
    n = len(samples)
    n_frames = -(-n // _FRAME)
    out = np.empty(n_frames, dtype=np.float32)
    block = _BLOCK_FRAMES * _FRAME
    for b0 in range(0, n, block):
        chunk = np.asarray(samples[b0:b0 + block], dtype=np.float32)
        full = len(chunk) // _FRAME
        f0 = b0 // _FRAME
        if full:
            sq = chunk[:full * _FRAME].reshape(full, _FRAME)
            out[f0:f0 + full] = np.mean(sq * sq, axis=1)
        if len(chunk) % _FRAME:
            tail = chunk[full * _FRAME:]
            out[f0 + full] = np.mean(tail * tail)
    with np.errstate(divide='ignore'):
        db = 10.0 * np.log10(out / (32768.0 * 32768.0))
    return np.maximum(db, _MIN_DB).astype(np.float32)


def _runs(flags):
    """[start, end) frame index pairs of the True runs of a boolean array."""
    if not len(flags):
        return []
    edges = np.flatnonzero(np.diff(np.concatenate(([0], flags.astype(np.int8), [0]))))
    return [(int(a), int(b)) for a, b in zip(edges[0::2], edges[1::2])]


def _speech_threshold(levels):
    """dBFS above which a frame is speech; +inf when the stream is all digital silence."""
    audible = levels[levels > DIGITAL_SILENCE_DBFS]
    if not len(audible):
        return float('inf')
    floor = float(np.percentile(audible, FLOOR_PERCENTILE))
    peak = float(np.percentile(audible, PEAK_PERCENTILE))
    # Capping at "peak - ABOVE_FLOOR_DB" keeps a stream with no silence at all (floor == peak)
    # from being judged entirely non-speech.
    return max(min(floor + ABOVE_FLOOR_DB, peak - ABOVE_FLOOR_DB), ABSOLUTE_FLOOR_DBFS)


def _split_island(speech, a, b, max_frames):
    """Cut the speech island [a, b) (frames) into pieces of at most max_frames.

    A piece that is too long is cut at its longest internal pause, recursively; a piece with no
    pause at all is cut every max_frames. Returns [start, end) frame pairs in order.
    """
    pieces = []
    stack = [(a, b)]
    while stack:
        lo, hi = stack.pop()
        if hi - lo <= max_frames:
            pieces.append((lo, hi))
            continue
        pauses = _runs(~speech[lo:hi])
        if pauses:
            p0, p1 = max(pauses, key=lambda r: r[1] - r[0])
            # push the right half first so the left half is popped (and emitted) first
            stack.append((lo + p1, hi))
            stack.append((lo, lo + p0))
        else:
            # no pause to cut at: every piece is final, emit them straight away
            pieces.extend((c, min(c + max_frames, hi)) for c in range(lo, hi, max_frames))
    return pieces


def padded(s, e, prev_end, next_start, n):
    """The sentence [s, e) (samples) with PAD_MS on each side, as (start, end).

    The padding never passes the middle of the gap to the sentence before (``prev_end``) or after
    (``next_start``), either None when there is none, nor the ends of the ``n`` samples, and gives
    way when it would make the sentence longer than MAX_SENTENCE_S.
    """
    pad = PAD_MS * SAMPLE_RATE // 1000
    lo = max(s - pad, (prev_end + s) // 2) if prev_end is not None else max(s - pad, 0)
    hi = min(e + pad, (e + next_start) // 2) if next_start is not None else min(e + pad, n)
    lo, hi = min(lo, s), max(hi, e)
    excess = (hi - lo) - int(MAX_SENTENCE_S * SAMPLE_RATE)
    if excess > 0:
        # the raw span fits; only the padding may be what pushes it over the cap
        left, right = s - lo, hi - e
        cut_l = min(left, (excess + 1) // 2)
        cut_r = min(right, excess - cut_l)
        cut_l += excess - cut_l - cut_r
        lo, hi = lo + cut_l, hi - cut_r
    return lo, hi


def split_sentences(samples, start_at=0):
    """Sentence spans of a 16 kHz int16 stream, in order; see the module docstring.

    ``start_at`` (a sample index) drops every span that ends at or before it. The spans are
    computed over the whole stream first, so a resumed job sees exactly the spans of the
    original run.
    """
    n = len(samples)
    levels = frame_levels(samples)
    if not len(levels):
        return []
    speech = levels > _speech_threshold(levels)

    bridge = SILENCE_MS * SAMPLE_RATE // 1000
    islands = []
    for a, b in _runs(speech):
        if islands and (a - islands[-1][1]) * _FRAME < bridge:
            islands[-1][1] = b
        else:
            islands.append([a, b])

    max_frames = int(MAX_SENTENCE_S * SAMPLE_RATE) // _FRAME
    min_frames = -(-MIN_SPEECH_MS * SAMPLE_RATE // 1000 // _FRAME)
    raw = []
    for a, b in islands:
        if b - a < min_frames:
            continue
        for p0, p1 in _split_island(speech, a, b, max_frames):
            raw.append((p0 * _FRAME, min(p1 * _FRAME, n)))

    spans = []
    for i, (s, e) in enumerate(raw):
        prev_end = raw[i - 1][1] if i else None
        next_start = raw[i + 1][0] if i + 1 < len(raw) else None
        lo, hi = padded(s, e, prev_end, next_start, n)
        if hi > lo and hi > start_at:
            spans.append(Span(lo, hi))
    return spans
