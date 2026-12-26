#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Write a pure test tone as a WAV file: the "other app" in the leak test (see TESTING.md).

    python make_tone.py                 # tone_1234.wav: 1234.5 Hz, 40 s, -20 dBFS, 48 kHz mono
    python make_tone.py --hz 2222 --seconds 20 --out other.wav

Standard library only. The frequency is deliberately not a musical note, so speech and music in
the app under test are unlikely to have a strong partial exactly there.
"""
import argparse
import math
import struct
import wave


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--hz', type=float, default=1234.5)
    ap.add_argument('--seconds', type=float, default=40.0)
    ap.add_argument('--dbfs', type=float, default=-20.0, help='peak level, dBFS (default -20)')
    ap.add_argument('--rate', type=int, default=48000)
    ap.add_argument('--out', default='tone_1234.wav')
    args = ap.parse_args()

    amp = 32767 * 10 ** (args.dbfs / 20)
    n = int(args.rate * args.seconds)
    fade = int(args.rate * 0.01)
    frames = bytearray()
    for i in range(n):
        gain = min(1.0, i / fade, (n - 1 - i) / fade)
        frames += struct.pack('<h', round(amp * gain * math.sin(2 * math.pi * args.hz * i / args.rate)))
    with wave.open(args.out, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(args.rate)
        w.writeframes(bytes(frames))
    print(f'wrote {args.out}: {args.hz} Hz, {args.seconds} s, {args.dbfs} dBFS peak, {args.rate} Hz mono')


if __name__ == '__main__':
    main()
