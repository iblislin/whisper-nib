#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Did another app's known tone leak into a capture from app-audio-helper?

    python analyze_leak.py check chrome.pcm --tone-hz 1234.5 --expect absent
    python analyze_leak.py check tone_player.pcm --tone-hz 1234.5 --expect present   # positive control
    python analyze_leak.py selftest                                                  # run this first
    python analyze_leak.py wav chrome.pcm chrome.wav                                 # to listen to it

Input is the helper's output: raw 48 kHz stereo signed 16-bit little-endian PCM. Both channels are
looked at as one, their mean, so the tone player has to play the same on both. Standard library
only, so it runs on any machine with Python 3.9+ (a Linux box is fine; copy the .pcm over).

How it decides. The capture is cut into 1 s windows. For each window the power at the tone
frequency is compared with the median power at six frequencies 100 to 300 Hz either side (a
single-bin Goertzel filter per frequency). A window "has the tone" when it stands 15 dB or more
above that neighbourhood and is not below -70 dBFS. Two decoy frequencies the other app never
played are measured the same way: they show how often the detector fires on this particular
content by chance.

A verdict is only given when the test could have caught a leak:
  * the capture must be audible (at least half the windows above -60 dBFS), and
  * the decoys must stay quiet (no more than 20 % of windows), and
  * a synthetic copy of the tone, added to THIS capture at -50 dBFS, must be found.
If any of these fails the verdict is VOID, which means "not measured", never "clean".
"""
import argparse
import array
import math
import random
import statistics
import sys
import wave

RATE, CHANNELS = 48000, 2
WINDOW = RATE            # 1 s
RATIO_DB = 15.0
MIN_TONE_DBFS = -70.0
AUDIBLE_DBFS = -60.0
NEIGHBOUR_OFFSETS = (-300.0, -200.0, -100.0, 100.0, 200.0, 300.0)
DECOY_FACTORS = (0.7, 1.43)
SYNTH_LEAK_DBFS = -50.0


def read_pcm(path):
    """The mean of the two channels."""
    with open(path, 'rb') as f:
        data = f.read()
    samples = array.array('h')
    samples.frombytes(data[:len(data) - len(data) % (2 * CHANNELS)])
    if sys.byteorder == 'big':
        samples.byteswap()
    return array.array('h', ((left + right) // 2 for left, right in zip(samples[::2], samples[1::2])))


def goertzel_power(samples, start, n, freq):
    """|X(freq)|^2 over samples[start:start+n] (rectangular window)."""
    coeff = 2.0 * math.cos(2.0 * math.pi * freq / RATE)
    s1 = s2 = 0.0
    for i in range(start, start + n):
        s0 = samples[i] + coeff * s1 - s2
        s2 = s1
        s1 = s0
    return s1 * s1 + s2 * s2 - coeff * s1 * s2


def dbfs(x):
    return 20 * math.log10(max(x, 1e-9) / 32768.0)


def window_rms_dbfs(samples, start, n):
    acc = 0
    for i in range(start, start + n):
        acc += samples[i] * samples[i]
    return dbfs(math.sqrt(acc / n))


def detect(samples, freq, windows):
    """Per window: True when the tone at `freq` stands out."""
    out = []
    for w in range(windows):
        start = w * WINDOW
        p = goertzel_power(samples, start, WINDOW, freq)
        ref = statistics.median(goertzel_power(samples, start, WINDOW, freq + d) for d in NEIGHBOUR_OFFSETS)
        ratio = 10 * math.log10((p + 1e-3) / (ref + 1e-3))
        amplitude = 2.0 * math.sqrt(max(p, 0.0)) / WINDOW
        out.append(ratio >= RATIO_DB and dbfs(amplitude) >= MIN_TONE_DBFS)
    return out


def add_tone(samples, freq, level_dbfs):
    amp = 32768.0 * 10 ** (level_dbfs / 20)
    out = array.array('h', samples)
    for i in range(len(out)):
        v = out[i] + amp * math.sin(2 * math.pi * freq * i / RATE)
        out[i] = max(-32768, min(32767, round(v)))
    return out


def analyse(samples, tone_hz):
    windows = len(samples) // WINDOW
    if windows < 3:
        raise SystemExit(f'too short: {len(samples) / RATE:.1f} s, need at least 3 s')
    rms = [window_rms_dbfs(samples, w * WINDOW, WINDOW) for w in range(windows)]
    audible = [r >= AUDIBLE_DBFS for r in rms]
    n_audible = sum(audible)
    det = detect(samples, tone_hz, windows)
    tone_frac = sum(d and a for d, a in zip(det, audible)) / max(n_audible, 1)
    decoys = {}
    for factor in DECOY_FACTORS:
        f = round(tone_hz * factor, 1)
        d = detect(samples, f, windows)
        decoys[f] = sum(x and a for x, a in zip(d, audible)) / max(n_audible, 1)
    synth = detect(add_tone(samples, tone_hz, SYNTH_LEAK_DBFS), tone_hz, windows)
    synth_frac = sum(synth) / windows
    return {
        'seconds': len(samples) / RATE,
        'windows': windows,
        'audible_fraction': n_audible / windows,
        'median_rms_dbfs': statistics.median(rms),
        'tone_fraction': tone_frac,
        'decoy_fractions': decoys,
        'synthetic_leak_found_fraction': synth_frac,
    }


def verdict(r, expect):
    """(label, reason). Label is PASS, FAIL or VOID."""
    if r['audible_fraction'] < 0.5:
        return 'VOID', f"only {r['audible_fraction']:.0%} of windows are above {AUDIBLE_DBFS:.0f} dBFS: the capture is mostly silent, so a missing tone proves nothing"
    if max(r['decoy_fractions'].values()) > 0.2:
        return 'VOID', 'the detector fires on frequencies nobody played (decoys above 20 %): this content defeats the test, pick another tone frequency'
    if r['synthetic_leak_found_fraction'] < 0.8:
        return 'VOID', f"a synthetic {SYNTH_LEAK_DBFS:.0f} dBFS leak is found in only {r['synthetic_leak_found_fraction']:.0%} of windows: the test cannot see a leak this quiet in this capture"
    if expect == 'absent':
        if r['tone_fraction'] <= 0.05:
            return 'PASS', f"tone found in {r['tone_fraction']:.0%} of audible windows (limit 5 %)"
        return 'FAIL', f"tone found in {r['tone_fraction']:.0%} of audible windows: the other app's sound is in the capture"
    if r['tone_fraction'] >= 0.8:
        return 'PASS', f"tone found in {r['tone_fraction']:.0%} of audible windows (need 80 %)"
    return 'FAIL', f"tone found in only {r['tone_fraction']:.0%} of audible windows: the positive control did not show the tone"


def cmd_check(args):
    samples = read_pcm(args.pcm)
    r = analyse(samples, args.tone_hz)
    label, reason = verdict(r, args.expect)
    print(f"file                : {args.pcm}")
    print(f"length              : {r['seconds']:.1f} s ({r['windows']} windows)")
    print(f"audible windows     : {r['audible_fraction']:.0%} (median level {r['median_rms_dbfs']:.1f} dBFS)")
    print(f"tone {args.tone_hz:g} Hz      : in {r['tone_fraction']:.0%} of audible windows")
    for f, frac in r['decoy_fractions'].items():
        print(f"decoy {f:g} Hz     : in {frac:.0%} of audible windows (should be about 0 %)")
    print(f"synthetic {SYNTH_LEAK_DBFS:.0f} dBFS : found in {r['synthetic_leak_found_fraction']:.0%} of windows (control, should be 100 %)")
    print(f"expected            : {args.expect}")
    print(f"{label}: {reason}")
    return {'PASS': 0, 'FAIL': 1, 'VOID': 2}[label]


def cmd_wav(args):
    with open(args.pcm, 'rb') as f:
        data = f.read()
    with wave.open(args.wav, 'wb') as w:
        w.setnchannels(CHANNELS)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(data[:len(data) - len(data) % (2 * CHANNELS)])
    print(f'wrote {args.wav}: {len(data) / (2 * CHANNELS * RATE):.1f} s')
    return 0


def synthetic_content(seconds, seed, tone_hz=None, tone_dbfs=-20.0):
    """Music-like test material: noise plus a few partials, optionally with the tone."""
    rng = random.Random(seed)
    n = seconds * RATE
    out = array.array('h', [0] * n)
    partials = [(220.0, 0.08), (330.0, 0.05), (1100.0, 0.03), (2750.0, 0.02)]
    for i in range(n):
        v = rng.gauss(0, 0.02)
        for f, a in partials:
            v += a * math.sin(2 * math.pi * f * i / RATE)
        if tone_hz:
            v += 10 ** (tone_dbfs / 20) * math.sin(2 * math.pi * tone_hz * i / RATE)
        out[i] = max(-32768, min(32767, round(v * 32768)))
    return out


def cmd_selftest(_args):
    tone = 1234.5
    cases = [
        ('tone at -20 dBFS, expect present', synthetic_content(8, 1, tone, -20.0), 'present', 'PASS'),
        ('tone at -45 dBFS, expect present', synthetic_content(8, 2, tone, -45.0), 'present', 'PASS'),
        ('no tone, expect absent', synthetic_content(8, 3), 'absent', 'PASS'),
        ('no tone, expect present (must FAIL)', synthetic_content(8, 4), 'present', 'FAIL'),
        ('tone present, expect absent (must FAIL)', synthetic_content(8, 5, tone, -20.0), 'absent', 'FAIL'),
        ('digital silence, expect absent (must be VOID, not PASS)', array.array('h', [0] * (8 * RATE)), 'absent', 'VOID'),
        ('very quiet content, expect absent (must be VOID)', array.array('h', [round(3 * math.sin(i / 7)) for i in range(8 * RATE)]), 'absent', 'VOID'),
    ]
    failed = 0
    for name, samples, expect, want in cases:
        got, reason = verdict(analyse(samples, tone), expect)
        ok = got == want
        failed += not ok
        print(f"{'ok  ' if ok else 'BAD '} {name}: {got} (wanted {want}) - {reason}")
    print('SELFTEST PASSED' if not failed else f'SELFTEST FAILED: {failed} case(s)')
    return 1 if failed else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    c = sub.add_parser('check', help='test one capture for the tone')
    c.add_argument('pcm')
    c.add_argument('--tone-hz', type=float, default=1234.5)
    c.add_argument('--expect', choices=('present', 'absent'), required=True)
    c.set_defaults(fn=cmd_check)
    w = sub.add_parser('wav', help='wrap a capture in a WAV header to listen to it')
    w.add_argument('pcm')
    w.add_argument('wav')
    w.set_defaults(fn=cmd_wav)
    s = sub.add_parser('selftest', help="check the detector on synthetic material, no files needed")
    s.set_defaults(fn=cmd_selftest)
    args = ap.parse_args()
    sys.exit(args.fn(args))


if __name__ == '__main__':
    main()
