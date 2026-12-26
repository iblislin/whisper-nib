#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
How fast is whisper-server on this computer's graphics and on its processor (#307)?

    python tools/device_speed.py <whisper-server> <model.bin>

It starts the server twice, on the GPU and then on the processor, and sends the request that the program
measures with (device_check.py): one second of silence. It prints numbers and the names of the devices.
No microphone, no recording, no settings file; nothing is written or sent.

For the day on a computer with integrated graphics. It answers what device_check.py assumes: a pass takes
WORTH_S or more there, the first pass waits for the shaders, the ratio stays the same over the passes
(NEAR, FASTER), and how much memory a second model needs (ROOM). Close other programs, plug the computer in.
"""
import argparse
import os
import statistics
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

import psutil  # noqa: E402

from whisperwriter import device_check  # noqa: E402
from whisperwriter import whispercpp_backend as backend  # noqa: E402

PASSES = 6


def peak_mb(pid):
    """The most memory the process has had, in MB; what it has now where the system does not say."""
    process = psutil.Process(pid)
    info = process.memory_info()
    peak = getattr(info, 'peak_wset', None)
    if peak is None and os.path.exists(f'/proc/{pid}/status'):
        with open(f'/proc/{pid}/status', encoding='ascii', errors='replace') as f:
            peak = next((int(line.split()[1]) * 1024 for line in f if line.startswith('VmHWM')), None)
    return (peak or info.rss) / 1e6


def measure(engine, use_gpu, passes):
    """One device: prints its lines and returns the median of the passes after the first."""
    opts = device_check.options(engine, use_gpu)
    if use_gpu:         # as the program: flash attention goes by the maker, which the log names
        opts['flash_attn'] = 'auto'
    fields, silence = device_check.request(opts)
    server = backend.WhisperCppServer(opts, log=lambda _message: None)
    try:
        begun = time.monotonic()
        server.start()
        log = server.device_log
        name, vendor = log.resolve(use_gpu)
        if use_gpu and backend.resolve_flash_attn('auto', vendor) == 'off':
            server.stop()
            opts['flash_attn'] = 'off'
            server = backend.WhisperCppServer(opts, log=lambda _message: None)
            begun = time.monotonic()
            server.start()
            log = server.device_log
        loaded = time.monotonic() - begun
        times = []
        for _ in range(passes):
            begun = time.monotonic()
            server.infer(fields, silence)
            times.append(time.monotonic() - begun)
        print(f"{'GPU' if use_gpu else 'CPU'}: {name}; computes on {log.used}; uma {log.uma or '-'}; "
              f"flash attention {opts['flash_attn']}")
        print(f'  load {loaded:.1f} s, first pass {times[0]:.2f} s, later '
              + ' '.join(f'{t:.2f}' for t in times[1:]) + f' s, peak memory {peak_mb(server.proc.pid):.0f} MB')
        return statistics.median(times[1:])
    finally:
        server.stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0].strip())
    parser.add_argument('server')
    parser.add_argument('model')
    parser.add_argument('--threads', type=int, help="of the processor; without it the program's own number")
    parser.add_argument('--passes', type=int, default=PASSES)
    args = parser.parse_args()
    if args.passes < 2:
        parser.error('--passes: at least 2, the first one does not count')
    opts = backend.parse_options({'whispercpp': {
        'server_path': args.server, 'model_path': args.model, 'threads': args.threads}})
    engine = device_check.Engine(opts, args.model, 'auto')
    battery = psutil.sensors_battery()
    print(f"model {os.path.basename(args.model)}, {os.path.getsize(args.model) / 1e6:.0f} MB; "
          f"{os.cpu_count()} logical cores, {opts['threads']} threads; "
          f"free memory {psutil.virtual_memory().available / 1e9:.1f} GB; "
          f"{'no battery' if battery is None else 'plugged in' if battery.power_plugged else 'ON BATTERY'}")
    gpu, cpu = measure(engine, True, args.passes), measure(engine, False, args.passes)
    print(f'the processor has {gpu / cpu:.2f} times the speed of the GPU (the program asks from '
          f'{device_check.FASTER})')


if __name__ == '__main__':
    main()
