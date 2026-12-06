# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
import numpy as np, soundfile as sf
SR = 44100
def tone(f, dur, decay, harm=((1, 1.0), (2, 0.25), (3, 0.08))):
    t = np.arange(int(SR * dur)) / SR
    env = np.exp(-t / decay) * np.minimum(1, t / 0.004)      # 4 ms attack, no click
    return sum(a * np.sin(2 * np.pi * f * k * t) for k, a in harm) * env
def place(buf, sig, at):
    i = int(SR * at); buf[i:i + len(sig)] += sig[:len(buf) - i]
def norm(x, dbfs=-6):
    return x / np.abs(x).max() * 10 ** (dbfs / 20)
def echo(x, taps):
    out = np.concatenate([x, np.zeros(int(SR * 1.0))])
    for delay, db in taps:
        i = int(SR * delay); out[i:i + len(x)] += x * 10 ** (db / 20)
    return out
def reverb(x, seconds=0.9):
    out = np.concatenate([x, np.zeros(int(SR * seconds))])
    wet = np.zeros_like(out)
    for d, g in ((0.0297, .80), (0.0371, .78), (0.0411, .76), (0.0437, .74)):   # comb filters
        n = int(SR * d); y = np.zeros_like(out)
        for i in range(len(out)):
            y[i] = out[i] + (g * y[i - n] if i >= n else 0)
        wet += y
    for d, g in ((0.005, .7), (0.0017, .7)):                                     # allpass
        n = int(SR * d); y = np.zeros_like(wet)
        for i in range(len(wet)):
            y[i] = -g * wet[i] + (wet[i - n] if i >= n else 0) + (g * y[i - n] if i >= n else 0)
        wet = y
    return out + 0.25 * wet / np.abs(wet).max() * np.abs(out).max()
one = tone(880, 0.6, 0.15)
two = np.zeros(int(SR * 0.7)); place(two, tone(784, 0.5, 0.12), 0); place(two, tone(1047, 0.6, 0.18), 0.11)
sf.write('1-single.wav', norm(one), SR, subtype='PCM_16')
sf.write('2-two-note-echo.wav', norm(echo(two, ((0.12, -9), (0.24, -18)))), SR, subtype='PCM_16')
sf.write('3-two-note-reverb.wav', norm(reverb(two)), SR, subtype='PCM_16')

# More distinct versions: 2b = clear separate repeats; 3b = long hall tail, no repeats.
sf.write('2b-echo-strong.wav', norm(echo(two, ((0.22, -5), (0.44, -10), (0.66, -16)))), SR, subtype='PCM_16')
def hall(x, seconds=1.8, wet=0.6):
    out = np.concatenate([x, np.zeros(int(SR * seconds))])
    acc = np.zeros_like(out)
    for d, g in ((0.0297, .88), (0.0371, .87), (0.0411, .86), (0.0437, .85), (0.0503, .84), (0.0571, .83)):
        n = int(SR * d); y = np.zeros_like(out)
        for i in range(n, len(out)):
            y[i] = out[i] + g * y[i - n]
        y[:n] = out[:n]
        acc += y
    acc = acc / np.abs(acc).max() * np.abs(out).max()
    return (1 - wet) * out + wet * acc
sf.write('3b-hall-strong.wav', norm(hall(two)), SR, subtype='PCM_16')
