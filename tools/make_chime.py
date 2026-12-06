#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Write assets/chime.wav, the completion chime ("3b hall", rc.6 item 14), deterministically.

Ported from the approved prototype docs/rc6/chime-reference.py (`hall(two)`), which the user
listened to on Windows on 2026-12-06 and chose over the stronger echo (2b):

* two notes, G5 784 Hz and then C6 1047 Hz 110 ms later; each a sine with its 2nd (0.25) and
  3rd (0.08) harmonics, a 4 ms attack and an exponential decay of 120 ms / 180 ms;
* a hall tail: six feedback comb filters (29.7, 37.1, 41.1, 43.7, 50.3, 57.1 ms; gains
  0.88 ... 0.83) over 1.8 s, wet 0.6, the dry signal 0.4;
* normalised to -6 dBFS, 44.1 kHz, 16-bit, mono.

The output must be byte-identical to the prototype's (sha256 starts 04a72c8640380d9a;
tests/test_chime.py checks the committed file and a fresh render). Only numpy and the standard
library are used: the prototype wrote the file with soundfile, whose 16-bit conversion is
reproduced by `to_int16`, and a plain 44-byte RIFF header, which `wave` writes the same way.

Usage:
    tools/make_chime.py [OUT.wav]        (default: assets/chime.wav)
"""
import os
import sys
import wave

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OUT = os.path.join(REPO, 'assets', 'chime.wav')

SR = 44100
HARMONICS = ((1, 1.0), (2, 0.25), (3, 0.08))
ATTACK_S = 0.004
NOTES = (            # (frequency Hz, length s, decay s, start s)
    (784, 0.5, 0.12, 0.0),
    (1047, 0.6, 0.18, 0.11),
)
TOTAL_S = 0.7
COMBS = ((0.0297, .88), (0.0371, .87), (0.0411, .86), (0.0437, .85), (0.0503, .84), (0.0571, .83))
TAIL_S = 1.8
WET = 0.6
LEVEL_DBFS = -6


def tone(freq, length, decay, harmonics=HARMONICS):
    """One note: harmonics of `freq` under a 4 ms attack and an exponential decay."""
    t = np.arange(int(SR * length)) / SR
    env = np.exp(-t / decay) * np.minimum(1, t / ATTACK_S)
    return sum(amp * np.sin(2 * np.pi * freq * k * t) for k, amp in harmonics) * env


def place(buf, sig, at):
    i = int(SR * at)
    buf[i:i + len(sig)] += sig[:len(buf) - i]


def normalise(x, dbfs=LEVEL_DBFS):
    return x / np.abs(x).max() * 10 ** (dbfs / 20)


def hall(x, seconds=TAIL_S, wet=WET):
    """The dry notes plus a long tail of six feedback comb filters, wet by `wet`."""
    out = np.concatenate([x, np.zeros(int(SR * seconds))])
    acc = np.zeros_like(out)
    for delay, gain in COMBS:
        n = int(SR * delay)
        y = np.zeros_like(out)
        for i in range(n, len(out)):
            y[i] = out[i] + gain * y[i - n]
        y[:n] = out[:n]
        acc += y
    acc = acc / np.abs(acc).max() * np.abs(out).max()
    return (1 - wet) * out + wet * acc


def two_notes():
    buf = np.zeros(int(SR * TOTAL_S))
    for freq, length, decay, at in NOTES:
        place(buf, tone(freq, length, decay), at)
    return buf


def to_int16(samples):
    """What soundfile (libsndfile) wrote for this float array in the prototype: the value times
    32768, floored. (Measured against soundfile 0.14 on the very array below: rounding to
    nearest, or times 32767, differs in half the samples. The 1e-9 keeps the exact zero
    crossings, which sin() leaves at about -1e-10, at 0 as soundfile does instead of -1.)"""
    return np.clip(np.floor(samples * 32768 + 1e-9), -32768, 32767).astype('<i2')


def render():
    """The chime as int16 samples."""
    return to_int16(normalise(hall(two_notes())))


def write_wav(path, samples):
    with wave.open(path, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(samples.tobytes())


def main(argv):
    out = argv[0] if argv else DEFAULT_OUT
    write_wav(out, render())
    print(f'wrote {out}')


if __name__ == '__main__':
    main(sys.argv[1:])
