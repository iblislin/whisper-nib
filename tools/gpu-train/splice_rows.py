#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#243: put a re-spoken span into the original recording in place of the wrong one, as an extra training row.

The user corrects a wrong span by saying it again. The new sound replaces the old one, and the row's text is the
original text with that span corrected. Method, measurements and plan: docs/research/splice-redictation.md.

splice() works on samples and text only (numpy):

  1. a border is known only as "between these two times" (borders_from_tokens). The cut goes to the longest pause
     there (find_cut). Without a pause it goes to the quietest place there, at a zero crossing, but only with
     allow_dip; such rows are marked;
  2. the re-spoken sound loses its silence at both ends and gets the loudness of the original's speech;
  3. the original is cut in the MIDDLE of each pause. The half on the side of the old span is thrown away, because
     it can hold the rest of a weak consonant, and the kept half is played backwards in its place: the pause keeps
     its length and its room tone, and there is no jump where the direction turns;
  4. where the re-spoken sound is quieter than the original's room tone, that room tone fills the difference;
  5. each seam is a crossfade, and a sum above PEAK scales the whole clip down: nothing is ever clipped.

It refuses with a reason (Refused.reason, one of REASONS) instead of making a doubtful row.

The command line reads jobs, one JSON object per line, and appends the rows to a finished mix:

    audio, text            the original recording and the text the recogniser gave it
    span                   [i, j]: text[i:j] is the wrong span
    start, end             its borders, each [earliest, latest] in seconds (borders_from_tokens)
    respoken, new_text     the re-spoken recording and what was said in it
    src                    where the original comes from (as in the mix)

New rows have `src` "spliced" (SRC), and carry `spliced_from` (the job's src) and `spliced_original` (the original
recording), so that without_spliced() takes them out again and a split can keep a pair together. The recordings of
the jobs are compared by hash with the held-out sets, as in build_joined_rows.py. Prints counts only, never a text
or a file name.
"""
import argparse
import collections
import json
import os
import sys

import numpy as np

SR = 16000
HOP, WIN = 160, 400      # 10 ms and 25 ms: the frames of Whisper's own log-mel
SRC = "spliced"
REASONS = ("text", "borders", "rate", "no_speech", "no_pause", "loudness", "too_long")

# [M] = measured in docs/research/splice-redictation.md; [D] = a decision, not measured.
MAX_S = 29.0             # [D] as build_joined_rows.MAX_S: below Whisper's 30 s window
PEAK = 0.99              # [D] as noise_mix.PEAK
XFADE = SR // 50         # [D] 20 ms, one encoder frame
FADE = SR // 200         # [D] as build_joined_rows.FADE: 5 ms, where a recording begins or ends inside sound
MARGIN = 3 * SR // 100   # [D] 30 ms kept around the re-spoken speech, for weak first and last sounds
MIN_PAUSE_S = 0.06       # [D] shorter quiet runs may be the closure of a stop consonant
QUIET_ABOVE_FLOOR = 6.0  # [D] dB: a quiet frame is this close to the quietest 100 ms of the clip ...
QUIET_BELOW_SPEECH = 30.0   # [D] ... or this far below its speech
DIP_BELOW_SPEECH = 10.0  # [D] dB: a dip must be this far below the speech
ACTIVE_BELOW_TOP = 20.0  # [D] dB below the 90th percentile: the frames that count as speech for the level
EDGE_BELOW_SPEECH = 25.0    # [D] dB: the speech of the re-spoken clip begins and ends here
MIN_SOUND_S = 0.05       # [D] a shorter sound at the ends is a click, not speech
MAX_GAIN_DB = 12.0      # [M] 85 % of random pairs of public clips are closer
UNIT_S = (0.08, 1.0)     # [M] seconds per character; 99 % of 2,499 public clips are in 0.16 to 1.04


class Refused(ValueError):
    """No row is made; `reason` is one of REASONS."""

    def __init__(self, reason, detail=""):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason


Cut = collections.namedtuple("Cut", "kind at lo hi")       # samples; kind: edge, pause or dip
Splice = collections.namedtuple("Splice", "audio text info")


# --------------------------------------------------------------------------- levels

def frame_levels(x):
    """Level in dB of every WIN-sample frame, one every HOP samples."""
    energy = np.concatenate([[0.0], np.cumsum(np.asarray(x, dtype=np.float64) ** 2)])
    start = np.arange(max(1, (len(x) - WIN) // HOP + 1)) * HOP
    end = np.minimum(start + WIN, len(x))
    return 10 * np.log10((energy[end] - energy[start]) / WIN + 1e-12)


def _power_mean(levels):
    return float(10 * np.log10(np.mean(10 ** (np.asarray(levels) / 10))))


def speech_level(levels):
    """Mean power (dB) of the frames that hold speech."""
    return _power_mean(levels[levels > np.percentile(levels, 90) - ACTIVE_BELOW_TOP])


def floor_level(levels):
    """The quietest 100 ms (dB), the room tone; build_joined_rows.join_audio uses the same measure."""
    n = min(10, len(levels))
    return float(10 * np.log10(np.convolve(10 ** (levels / 10), np.ones(n) / n, "valid").min()))


def _centre(frame):
    return int(frame) * HOP + WIN // 2


def _runs(flags):
    """[(first, end)] of the stretches where flags is true."""
    padded = np.concatenate([[False], flags, [False]])
    edges = np.flatnonzero(padded[1:] != padded[:-1]).tolist()
    return list(zip(edges[::2], edges[1::2]))


def quiet_runs(levels):
    """[(first, last sample)] of the stretches of at least MIN_PAUSE_S without speech."""
    speech = speech_level(levels)
    limit = min(max(floor_level(levels) + QUIET_ABOVE_FLOOR, speech - QUIET_BELOW_SPEECH), speech - DIP_BELOW_SPEECH)
    runs = [(_centre(a), _centre(b - 1)) for a, b in _runs(levels < limit)]
    return [(a, b) for a, b in runs if b - a >= MIN_PAUSE_S * SR]


# --------------------------------------------------------------------------- cuts

def _zero_crossing(x, at, reach):
    """The sample nearest to `at` (at most `reach` away) where the signal changes sign; else the smallest one."""
    lo, hi = max(1, at - reach), min(len(x), at + reach)
    part = np.asarray(x[lo - 1:hi])
    cross = np.flatnonzero(np.signbit(part[1:]) != np.signbit(part[:-1]))
    if len(cross):
        return lo + int(cross[np.argmin(np.abs(lo + cross - at))])
    return lo + int(np.argmin(np.abs(part[1:])))


def find_cut(x, between, allow_dip=False):
    """The Cut for a border somewhere `between` two times (s): the middle of the longest pause, or a dip, or None."""
    levels = frame_levels(x)
    lo, hi = (t * SR for t in between)
    pauses = [(b - a, a, b) for a, b in quiet_runs(levels) if b >= lo and a <= hi]
    if pauses:
        _, a, b = max(pauses)
        return Cut("pause", (a + b) // 2, a, b)
    if not allow_dip:
        return None
    centres = np.arange(len(levels)) * HOP + WIN // 2
    ok = np.flatnonzero((centres >= lo) & (centres <= hi))
    if not len(ok):
        return None
    best = ok[np.argmin(levels[ok])]
    if levels[best] > speech_level(levels) - DIP_BELOW_SPEECH:
        return None
    cut = _zero_crossing(x, _centre(best), HOP)
    return Cut("dip", cut, cut, cut)


def borders_from_tokens(tokens, i, j, end):
    """(start, end) of characters i to j of the text the tokens spell, each as (earliest, latest) in seconds.

    tokens: [(text, time)] with t_dtw of whisper.cpp in seconds. That time is about 0.17 s AFTER the token's
    beginning [M], so it is inside the token, and a border lies between the times of the two tokens next to it.
    Punctuation does not count; at the ends of the text, 0 and `end` (the clip's length) are used. None for a border
    inside a token, or next to one without a time."""
    words, at = [], 0
    for text, t in tokens:
        inside = [at + k for k, c in enumerate(text) if c.isalnum()]
        at += len(text)
        if inside:
            words.append((inside[0], inside[-1] + 1, t))

    def border(p):
        if any(a < p < b for a, b, _ in words):
            return None
        before = [t for a, b, t in words if b <= p][-1:] or [0.0]
        after = [t for a, b, t in words if a >= p][:1] or [end]
        lo, hi = before[0], after[0]
        return (lo, hi) if lo is not None and hi is not None and 0 <= lo <= hi else None
    return border(i), border(j)


# --------------------------------------------------------------------------- the re-spoken sound

def units(text):
    """How long a text should take, in characters: one per CJK character, a third per Latin letter or digit."""
    latin = sum(c.isascii() and c.isalnum() for c in text)
    return sum(c.isalnum() for c in text) - latin + latin / 3


def _check_rate(reason, seconds, text):
    n = units(text)
    if not n or not UNIT_S[0] <= seconds / n <= UNIT_S[1]:
        raise Refused(reason, f"{seconds:.2f} s for {n:.1f} characters")


def trim(x):
    """(first, last sample) of the speech in x."""
    levels = frame_levels(x)
    speech = speech_level(levels)
    if len(x) < WIN or speech < -60.0 or speech - floor_level(levels) < DIP_BELOW_SPEECH:
        raise Refused("no_speech", "the re-spoken sound")
    sounds = [(a, b) for a, b in _runs(levels > speech - EDGE_BELOW_SPEECH) if (b - a) * HOP >= MIN_SOUND_S * SR]
    if not sounds:
        raise Refused("no_speech", "only clicks")
    return sounds[0][0] * HOP, min(len(x), (sounds[-1][1] - 1) * HOP + WIN)


def room_tone(x, n, rng):
    """n samples of the quietest 100 ms of x, forwards and backwards in turn, from a random place on."""
    power = 10 ** (frame_levels(x) / 10)
    k = min(10, len(power))
    first = int(np.argmin(np.convolve(power, np.ones(k), "valid"))) * HOP
    tone = np.asarray(x[first:first + (k - 1) * HOP + WIN], dtype=np.float32)
    at = (np.arange(n) + rng.integers(2 * len(tone))) % (2 * len(tone))
    return tone[np.minimum(at, 2 * len(tone) - 1 - at)]


def _prepare(x, gain_db, original, rng):
    """The re-spoken speech with MARGIN and XFADE around it, at its new loudness, over the original's room tone."""
    a, b = trim(x)
    own, room = floor_level(frame_levels(x)), floor_level(frame_levels(original))
    keep = MARGIN + XFADE
    before, after = min(keep, a), min(keep, len(x) - b)
    y = np.array(x[a - before:b + after])
    ramp = (np.arange(FADE, dtype=np.float32) + 0.5) / FADE
    if before < keep:                       # the recording begins too close to the speech
        y[:FADE] *= ramp
    if after < keep:
        y[-FADE:] *= ramp[::-1]
    y = np.concatenate([room_tone(x, keep - before, rng), y, room_tone(x, keep - after, rng)])
    y = y * np.float32(10 ** (gain_db / 20))
    share = 1 - 10 ** ((own + gain_db - room) / 10)            # of the room tone's power that is missing
    return y + room_tone(original, len(y), rng) * np.float32(np.sqrt(share)) if share > 0 else y


def _crossfade(a, b):
    """a then b, with the last XFADE samples of a under the first of b (equal power: the two are unrelated)."""
    if not len(a) or not len(b):
        return np.concatenate([a, b])
    n = min(XFADE, len(a), len(b))
    ramp = (np.arange(n, dtype=np.float32) + 0.5) / n * np.float32(np.pi / 2)
    return np.concatenate([a[:-n], a[-n:] * np.cos(ramp) + b[:n] * np.sin(ramp), b[n:]])


# --------------------------------------------------------------------------- the splice

def new_label(text, span, new_text):
    """text with text[i:j] replaced; a space is added only where two Latin letters or digits would touch."""
    i, j = span
    if not 0 <= i < j <= len(text) or not units(new_text):
        raise Refused("text", "an empty span or an empty correction")
    out = text[:i]
    for part in (new_text.strip(), text[j:]):
        touch = out and part and all(c.isascii() and c.isalnum() for c in (out[-1], part[0]))
        out += (" " if touch else "") + part
    return out


def splice(original, text, span, start, end, respoken, new_text, seed=0, allow_dip=False):
    """Splice(audio, text, info), or Refused.

    original, respoken: mono samples at SR in [-1, 1]; span: (i, j) in `text`; start, end: the borders of text[i:j],
    each as (earliest, latest) in seconds. A border at the beginning or the end of the text needs no pause."""
    original = np.asarray(original, dtype=np.float32)
    respoken = np.asarray(respoken, dtype=np.float32)
    label = new_label(text, span, new_text)
    first, last = not units(text[:span[0]]), not units(text[span[1]:])
    n = len(original)
    if start is None or end is None or not 0 <= start[0] <= start[1] <= end[1] <= n / SR + 0.05 or end[0] > end[1]:
        raise Refused("borders", "outside the recording, or in the wrong order")
    levels = frame_levels(original)
    try:
        a, b = trim(original)
    except Refused:
        raise Refused("no_speech", "the original") from None
    left = Cut("edge", a // 2, 0, a) if first else find_cut(original, start, allow_dip)
    right = Cut("edge", (b + n) // 2, b, n) if last else find_cut(original, end, allow_dip)
    if left is None or right is None:
        raise Refused("no_pause", "start" if left is None else "end")
    if left.hi >= right.lo:
        raise Refused("borders", "both at the same place")
    if units(text[span[0]:span[1]]):
        _check_rate("rate", (right.lo - left.hi) / SR, text[span[0]:span[1]])
    speech_from, speech_to = trim(respoken)
    _check_rate("rate", (speech_to - speech_from) / SR, new_text)
    gain = speech_level(levels) - speech_level(frame_levels(respoken))
    if abs(gain) > MAX_GAIN_DB:
        raise Refused("loudness", f"{gain:+.1f} dB")
    rng = np.random.default_rng(seed)
    middle = _prepare(respoken, gain, original, rng)
    # the kept half of a pause, backwards, in place of the half next to the old span
    before = np.concatenate([original[:left.at], original[max(left.lo, 2 * left.at - left.hi):left.at][::-1]])
    after = np.concatenate([original[right.at:2 * right.at - right.lo][::-1], original[right.at:]])
    out = _crossfade(before, middle)
    seams = [len(before) - XFADE, len(out) - XFADE]
    out = _crossfade(out, after)
    if len(out) > MAX_S * SR:
        raise Refused("too_long", f"{len(out) / SR:.1f} s")
    top = float(np.max(np.abs(out)))
    if top > PEAK:
        out = out * np.float32(PEAK / top)
    info = {"cuts": [left.kind, right.kind], "gain_db": round(gain, 2), "seams": [max(0, s) for s in seams]}
    return Splice(out.astype(np.float32), label, info)


def without_spliced(rows):
    """The rows of a mix without the ones made here."""
    return [r for r in rows if r.get("src") != SRC]


# --------------------------------------------------------------------------- the command line

def _read(path):
    import soundfile as sf
    x, sr = sf.read(path, dtype="float32", always_2d=True)
    if sr != SR:
        import librosa
        return librosa.resample(x[:, 0], orig_sr=sr, target_sr=SR)
    return x[:, 0]


def build(args):
    import soundfile as sf

    from build_joined_rows import heldout_check
    from build_train_mix_r4 import read_jsonl, write_jsonl
    from build_train_mix_r7 import check_gates, file_sha256
    check_gates(args.mix, args.gates)
    rows, jobs = read_jsonl(args.mix), read_jsonl(args.jobs)
    used = sorted({job[k] for job in jobs for k in ("audio", "respoken")})
    counts = heldout_check(used, args.heldout, args.workers)
    os.makedirs(args.wav_dir, exist_ok=True)
    out, refused, cuts = [], collections.Counter(), collections.Counter()
    for i, job in enumerate(jobs):
        try:
            made = splice(_read(job["audio"]), job["text"], job["span"], job["start"], job["end"],
                          _read(job["respoken"]), job["new_text"], seed=args.seed * 100000 + i,
                          allow_dip=args.allow_dip)
        except Refused as e:
            refused[e.reason] += 1
            continue
        path = os.path.join(args.wav_dir, f"spliced-{i:05d}.flac")
        sf.write(path, made.audio, SR, subtype="PCM_16")
        cuts.update(made.info["cuts"])
        out.append({"audio": path, "text": made.text, "src": SRC, "spliced_from": job["src"],
                    "spliced_original": job["audio"], "cuts": made.info["cuts"],
                    "duration": round(len(made.audio) / SR, 3)})
    write_jsonl(args.out_mix, rows + out)
    summary = {"mix_sha256": file_sha256(args.mix), "rows_before": len(rows), "jobs": len(jobs),
               "spliced_rows": len(out), "refused": dict(refused), "cuts": dict(cuts), "seed": args.seed,
               "allow_dip": args.allow_dip, "spliced_hours": round(sum(r["duration"] for r in out) / 3600, 3),
               "heldout_checked": counts, "heldout_hits": 0}
    with open(args.out_summary, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=1)
    print(json.dumps(summary, indent=1))
    return summary


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mix", required=True, help="train_mix.jsonl whose gates passed")
    ap.add_argument("--gates", required=True, help="its GATES_OK")
    ap.add_argument("--jobs", required=True, help="the corrections, one JSON object per line")
    ap.add_argument("--heldout", action="append", default=[], metavar="NAME=MANIFEST:AUDIO_ROOT", required=True)
    ap.add_argument("--allow-dip", action="store_true", help="also cut where there is no pause (marked in `cuts`)")
    ap.add_argument("--seed", type=int, default=243)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--wav-dir", required=True)
    ap.add_argument("--out-mix", required=True)
    ap.add_argument("--out-summary", required=True)
    build(ap.parse_args(argv))
    return 0


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    sys.exit(main())
