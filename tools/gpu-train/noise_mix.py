#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#177 r7: background-noise augmentation of training rows, and the empty-label non-speech rows.

Mixing (NoiseMixer, called from train_lora_r32.WhisperASRDataset.__getitem__ after the resample and
before the log-mel features, so SpecAugment still runs on top):

  * every (row, pass) draws its own coin: with probability --noise-prob the row gets noise, at an SNR
    drawn uniformly IN dB from [--noise-snr-min, --noise-snr-max], from one pool clip chosen uniformly,
    starting at a random offset and looped when it is shorter than the speech;
  * the speech level is the RMS over all of its samples (the trainer has not padded it yet); the noise
    is scaled to RMS_speech / 10^(SNR/20); if the sum peaks above 0.99 the whole clip is scaled down
    (never clipped);
  * every random number is an md5 of (seed, row key, pass, field), not a draw from a global RNG, so a
    resumed run mixes exactly what the uninterrupted run would have (resumable_train's guarantee);
  * a row whose text is empty (a non-speech row) is NEVER mixed: its audio is the noise already, and
    mixing would only be a second noise at an SNR that means nothing.

Non-speech rows (make_nonspeech_rows, called by build_train_mix_r7.py): empty-text rows in the same form
as #186's 「這段沒有說話」 rows. 20 % synthetic (digital silence, +-1 LSB dither, white or pink noise at
-70 ... -20 dBFS), 80 % a pool clip at a gain of -40 ... 0 dB; length 1-10 s, one in ten 25-30 s (a
pool clip shorter than that is used whole).

Pool manifest: one JSON object per line with at least `file` (relative to the manifest's directory),
`sha256` and `dur_s`; tools/r7_noise_pool.py writes it (with source, licence and url per clip).
"""
import hashlib
import json
import os

import numpy as np

SR = 16000
PEAK = 0.99
SYNTH_SHARE = 0.2
SYNTH_KINDS = ("silence", "dither", "white", "pink")
SYNTH_DB = (-70.0, -20.0)
GAIN_DB = (-40.0, 0.0)
SHORT_S = (1.0, 10.0)
LONG_S = (25.0, 30.0)
LONG_SHARE = 0.1


def unit(*parts):
    """Deterministic number in [0, 1) from the md5 of the parts joined with '|'."""
    h = hashlib.md5("|".join(str(p) for p in parts).encode("utf-8")).hexdigest()
    return int(h[:13], 16) / float(1 << 52)


def rms(x):
    x = np.asarray(x, dtype=np.float64)
    return float(np.sqrt(np.mean(x * x))) if x.size else 0.0


def snr_db(speech, noise_part):
    """10 log10 of the power ratio; what the tests measure the mixer with."""
    return 20.0 * np.log10(rms(speech) / rms(noise_part))


def decide(seed, key, epoch, prob, snr_min, snr_max, n_noise):
    """None (no noise for this row in this pass), or (snr_db, noise index, offset in [0, 1))."""
    if n_noise <= 0 or unit("r7-noise-coin", seed, key, epoch) >= prob:
        return None
    snr = snr_min + (snr_max - snr_min) * unit("r7-noise-snr", seed, key, epoch)
    idx = int(unit("r7-noise-clip", seed, key, epoch) * n_noise) % n_noise
    return snr, idx, unit("r7-noise-offset", seed, key, epoch)


def looped(noise, n, offset_u):
    """n samples of `noise` from offset_u * len(noise) on, wrapping around as often as needed."""
    noise = np.asarray(noise, dtype=np.float32)
    start = int(offset_u * len(noise)) % len(noise)
    reps = -(-(start + n) // len(noise))
    return np.tile(noise, reps)[start:start + n]


def mix_at_snr(speech, noise, snr, offset_u, peak=PEAK):
    """(mixed float32, the scaled noise that was added). Speech or noise with no energy: unchanged."""
    speech = np.asarray(speech, dtype=np.float32)
    if speech.size == 0 or len(noise) == 0:
        return speech, None
    part = looped(noise, len(speech), offset_u)
    s, n = rms(speech), rms(part)
    if s <= 0.0 or n <= 0.0:
        return speech, None
    added = (part * (s / (n * 10.0 ** (snr / 20.0)))).astype(np.float32)
    out = speech + added
    top = float(np.max(np.abs(out)))
    if top > peak:
        g = peak / top
        out, added = out * g, added * g
    return out.astype(np.float32), added


def read_pool(manifest):
    """(rows, directory) of a pool manifest; every row needs file, sha256 and dur_s."""
    rows = []
    with open(manifest, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                r = json.loads(line)
                for k in ("file", "sha256", "dur_s"):
                    if k not in r:
                        raise ValueError(f"{manifest}: a row has no {k}")
                rows.append(r)
    if not rows:
        raise ValueError(f"{manifest} holds no clip")
    return rows, os.path.dirname(os.path.abspath(manifest))


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


class NoiseMixer:
    """What the dataset calls: mixer(audio, key, epoch, text) -> audio (float32, 16 kHz, same length)."""

    def __init__(self, manifest, seed, prob=0.5, snr_min=0.0, snr_max=30.0, cache_size=512):
        if not 0.0 < prob <= 1.0:
            raise ValueError(f"noise probability must be in (0, 1], got {prob}")
        if not snr_min <= snr_max:
            raise ValueError(f"SNR range is empty: [{snr_min}, {snr_max}]")
        self.rows, self.root = read_pool(manifest)
        self.seed, self.prob, self.snr_min, self.snr_max = seed, prob, snr_min, snr_max
        self.manifest_sha256 = file_sha256(manifest)
        self.cache_size = cache_size
        self._cache = {}
        self.counts = {"mixed": 0, "clean": 0, "empty_text": 0}

    def fingerprint(self):
        return {"pool_sha256": self.manifest_sha256, "clips": len(self.rows), "prob": self.prob,
                "snr_db": [self.snr_min, self.snr_max]}

    def noise(self, idx):
        if idx not in self._cache:
            import soundfile as sf
            data, rate = sf.read(os.path.join(self.root, self.rows[idx]["file"]), dtype="float32",
                                 always_2d=True)
            if rate != SR:
                raise ValueError(f"pool clip {self.rows[idx]['file']} is {rate} Hz, not {SR}")
            if len(self._cache) >= self.cache_size:
                self._cache.pop(next(iter(self._cache)))
            self._cache[idx] = data[:, 0]
        return self._cache[idx]

    def plan(self, key, epoch, text):
        """decide() for a row, or None when the row must stay clean (empty text, coin says no)."""
        if not (text or "").strip():
            return None
        return decide(self.seed, key, epoch, self.prob, self.snr_min, self.snr_max, len(self.rows))

    def __call__(self, audio, key, epoch, text):
        if not (text or "").strip():
            self.counts["empty_text"] += 1
            return audio
        p = self.plan(key, epoch, text)
        if p is None:
            self.counts["clean"] += 1
            return audio
        snr, idx, offset = p
        out, _added = mix_at_snr(audio, self.noise(idx), snr, offset)
        self.counts["mixed"] += 1
        return out


# --------------------------------------------------------------------------- non-speech rows

def synthetic(kind, n, level_db, rng):
    """n samples of a synthetic non-speech signal; level_db is the RMS in dBFS (white, pink)."""
    if kind == "silence":
        return np.zeros(n, dtype=np.float32)
    if kind == "dither":
        return (rng.integers(-1, 2, size=n) / 32768.0).astype(np.float32)
    x = rng.standard_normal(n)
    if kind == "pink":
        spec = np.fft.rfft(x)
        f = np.arange(len(spec), dtype=np.float64)
        f[0] = 1.0
        x = np.fft.irfft(spec / np.sqrt(f), n=n)
    elif kind != "white":
        raise ValueError(f"unknown synthetic kind {kind}")
    x = x * (10.0 ** (level_db / 20.0) / max(rms(x), 1e-12))
    return np.clip(x, -PEAK, PEAK).astype(np.float32)


def nonspeech_length(seed, i):
    lo, hi = LONG_S if unit("r7-ns-long", seed, i) < LONG_SHARE else SHORT_S
    return lo + (hi - lo) * unit("r7-ns-len", seed, i)


def make_nonspeech_rows(pool_manifest, out_dir, count, seed, log=print):
    """Write `count` non-speech clips (16-bit mono 16 kHz) under out_dir/wav and return their rows
    {audio (absolute), text "", duration, src "nonspeech", kind, noise}. Deterministic in seed."""
    import soundfile as sf
    pool, root = read_pool(pool_manifest)
    os.makedirs(os.path.join(out_dir, "wav"), exist_ok=True)
    rows = []
    for i in range(count):
        rng = np.random.default_rng(int(unit("r7-ns-rng", seed, i) * (1 << 52)))
        want = nonspeech_length(seed, i)
        if unit("r7-ns-kind", seed, i) < SYNTH_SHARE:
            kind = SYNTH_KINDS[int(unit("r7-ns-synth", seed, i) * len(SYNTH_KINDS)) % len(SYNTH_KINDS)]
            level = SYNTH_DB[0] + (SYNTH_DB[1] - SYNTH_DB[0]) * unit("r7-ns-level", seed, i)
            audio, noise = synthetic(kind, int(want * SR), level, rng), kind
        else:
            j = int(unit("r7-ns-clip", seed, i) * len(pool)) % len(pool)
            data, rate = sf.read(os.path.join(root, pool[j]["file"]), dtype="float32", always_2d=True)
            if rate != SR:
                raise ValueError(f"pool clip {pool[j]['file']} is {rate} Hz, not {SR}")
            clip = data[:, 0]
            n = min(len(clip), int(want * SR))
            start = int(unit("r7-ns-start", seed, i) * (len(clip) - n + 1))
            gain = GAIN_DB[0] + (GAIN_DB[1] - GAIN_DB[0]) * unit("r7-ns-gain", seed, i)
            audio = clip[start:start + n] * np.float32(10.0 ** (gain / 20.0))
            top = float(np.max(np.abs(audio))) if n else 0.0
            if top > PEAK:
                audio = audio * np.float32(PEAK / top)
            kind, noise = "pool", pool[j]["sha256"]
        path = os.path.abspath(os.path.join(out_dir, "wav", f"ns-{i:05d}.wav"))
        sf.write(path, audio, SR, subtype="PCM_16")
        rows.append({"audio": path, "text": "", "duration": round(len(audio) / SR, 3),
                     "src": "nonspeech", "kind": kind, "noise": noise})
    log(f"non-speech rows: {count} ({sum(r['kind'] != 'pool' for r in rows)} synthetic)")
    return rows
