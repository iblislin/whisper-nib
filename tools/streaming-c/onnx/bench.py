#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#71 ONNX experiment: time the ONNX models on one execution provider. Needs only numpy,
onnxruntime (any build) and tokenizers, so it runs unchanged on Windows (see windows_bench.md).

  bench.py --model DIR --clips MANIFEST --audio DIR --ep cpu|cuda|dml|webgpu [--limit N]
           [--threads N] [--out OUT.jsonl] [--plugin-ep LIB:NAME]

blockcausal model folder: every clip goes through the app's step schedule; reported per step
(all steps; the live steps, which have the 2 s budget; the last step, which runs when the take
ends) as median, p90, max seconds, and the time to the first token of each step.
full (r6) model folder: one greedy pass per clip; the real-time factor (compute seconds per
second of sound), the time to the first token and the text (for identity checks against other
engines).

Memory: the peak resident set of this process, and on NVIDIA its GPU memory (nvidia-smi).
A warm-up step on silence comes first, as the app does after loading.
Rows hold transcripts: OUT is written 0600; the summary on stdout holds numbers only.
"""
import argparse
import json
import os
import platform
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import ortstream as osr  # noqa: E402


def peak_rss_mib():
    try:
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024      # Linux: KiB
    except ImportError:
        pass
    try:
        import psutil
        info = psutil.Process().memory_info()
        return getattr(info, 'peak_wset', info.rss) / 2 ** 20                    # Windows
    except ImportError:
        return None


def gpu_mib():
    import subprocess
    try:
        out = subprocess.run(['nvidia-smi', '--query-compute-apps=pid,used_memory', '--format=csv,noheader,nounits'],
                             capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    mine = [int(line.split(',')[1]) for line in out.splitlines() if line.split(',')[0].strip() == str(os.getpid())]
    return mine[0] if mine else None


def stats(xs):
    if not xs:
        return None
    a = np.asarray(xs)
    return {'n': len(xs), 'median': round(float(np.median(a)), 4), 'p90': round(float(np.percentile(a, 90)), 4),
            'max': round(float(a.max()), 4)}


def clips(manifest, audio, limit):
    rows = [json.loads(line) for line in open(manifest, encoding='utf-8') if line.strip()]
    rows = rows[:limit] if limit else rows
    return [(r['audio'], os.path.join(audio, os.path.basename(r['audio']))) for r in rows]


def register_plugin(spec):
    """An execution provider shipped as a plugin library, registered before the sessions are made:
    --plugin-ep LIB:NAME, or for --ep webgpu the onnxruntime-ep-webgpu package. Returns the EP
    name its devices report."""
    import onnxruntime as ort
    if spec == 'webgpu':
        import onnxruntime_ep_webgpu as webgpu_ep
        ort.register_execution_provider_library('webgpu', webgpu_ep.get_library_path())
        return webgpu_ep.get_ep_name()
    lib, name = spec.rsplit(':', 1)
    ort.register_execution_provider_library(name, lib)
    return name


def make_runner(a):
    import onnxruntime as ort
    opts = osr.cuda_options(a.gpu_gb) if a.ep == 'cuda' else None
    so = ort.SessionOptions()
    if a.threads:
        so.intra_op_num_threads = a.threads
    if a.profile:
        so.enable_profiling = True
        so.profile_file_prefix = a.profile
    if a.ep == 'dml' or 'Dml' in a.ep:
        # DirectML wants no memory pattern and sequential execution (its documented requirements)
        so.enable_mem_pattern = False
        so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    if a.winml:
        import winml_eps
        print('Windows ML catalog:', winml_eps.register_all(), file=sys.stderr)
    if a.ep == 'webgpu' and 'WebGpuExecutionProvider' not in ort.get_available_providers():
        a.plugin_ep = a.plugin_ep or 'webgpu'
    name = None
    if a.plugin_ep:
        name = register_plugin(a.plugin_ep)
    elif a.ep.startswith('device:'):            # any EP device, e.g. one Windows ML registered
        name = a.ep.split(':', 1)[1]
    if name:
        devs = [d for d in ort.get_ep_devices() if d.ep_name == name]
        if not devs:
            sys.exit(f'EP {name}: no device; devices: {[d.ep_name for d in ort.get_ep_devices()]}')
        devs = devs[a.device_index:a.device_index + 1]
        so.add_provider_for_devices(devs, {})
        print('EP device:', devs[0].ep_name, devs[0].device.type, devs[0].device.vendor,
              dict(devs[0].device.metadata), file=sys.stderr)
        dev = {'WebGpuExecutionProvider': 'webgpu', 'DmlExecutionProvider': 'dml'}.get(name, 'cpu')
        on_device = dev != 'cpu' and not a.host_cache and device_values_work(dev)
        return osr.Runner(a.model, dev if on_device else 'cpu', session_options=so, keep_on_device=on_device,
                          provider_override=[name])
    on_device = not a.host_cache and (a.ep in ('cpu', 'cuda') or device_values_work(osr.DEVICE.get(a.ep, 'cpu')))
    return osr.Runner(a.model, a.ep, session_options=so, provider_options=opts, keep_on_device=on_device)


def device_values_work(dev):
    """Whether this onnxruntime build can hold an OrtValue on `dev`; else the caches go through host
    memory (one copy each way per call, reported as such)."""
    import onnxruntime as ort
    try:
        ort.OrtValue.ortvalue_from_numpy(np.zeros(4, np.float16), dev, 0)
        return True
    except Exception as e:      # noqa: BLE001 -- any failure means: not on this build
        print(f'OrtValue on {dev} not available ({str(e)[:120]}); caches through host memory', file=sys.stderr)
        return False


def placement(r):
    """Per session: time and node count by (operator, provider) from ONNX Runtime's profile; shows
    which operators run outside the chosen EP (on the CPU EP) and what they cost."""
    report = {}
    for name, s in r.s.items():
        with open(s.end_profiling(), encoding='utf-8') as f:
            events = json.load(f)
        agg = {}
        for e in events:
            args = e.get('args', {})
            if e.get('cat') != 'Node' or 'provider' not in args or not e.get('name', '').endswith('_kernel_time'):
                continue
            key = f"{args.get('op_name')}@{args['provider'].replace('ExecutionProvider', '')}"
            n, us = agg.get(key, (0, 0))
            agg[key] = (n + 1, us + int(e.get('dur', 0)))
        total = sum(us for _, us in agg.values()) or 1
        report[name] = {k: {'runs': n, 'share': round(us / total, 4)}
                        for k, (n, us) in sorted(agg.items(), key=lambda kv: -kv[1][1])}
    return report


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--model', required=True)
    ap.add_argument('--clips', required=True)
    ap.add_argument('--audio', required=True)
    ap.add_argument('--ep', default='cpu')
    ap.add_argument('--plugin-ep', default='', help='LIB:NAME of a plugin execution provider library')
    ap.add_argument('--threads', type=int, default=0)
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--gpu-gb', type=float, default=4.0)
    ap.add_argument('--host-cache', action='store_true', help='keep the caches in host memory (copies each call)')
    ap.add_argument('--winml', action='store_true', help='Windows: register the Windows ML catalog EPs first '
                                                         '(then pick one with --ep device:NAME)')
    ap.add_argument('--device-index', type=int, default=0, help='which device of the EP (--ep device:NAME)')
    ap.add_argument('--out', default='')
    ap.add_argument('--profile', default='', help='file prefix: profile every node and print the operator placement '
                                                  '(slows the run; do not use its step times)')
    a = ap.parse_args()
    t = time.perf_counter()
    r = make_runner(a)
    load_s = time.perf_counter() - t
    kind = r.meta['kind']
    out = None
    if a.out:
        out = os.fdopen(os.open(a.out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w', encoding='utf-8')
    silence = np.zeros(int(osr.need(2) * osr.SAMPLE_RATE), np.float32)
    t = time.perf_counter()
    if kind == 'blockcausal':
        warm = osr.Piece(r)
        warm.step(silence[:int(osr.need(1) * osr.SAMPLE_RATE)], 1, False)
        warm.step(silence, 2, True)
    else:
        osr.transcribe_full(r, silence)
    warm_s = time.perf_counter() - t
    live, last, first_live, first_last, sound, compute, first = [], [], [], [], 0.0, 0.0, []
    for name, path in clips(a.clips, a.audio, a.limit):
        x = osr.read_wav(path)
        sound += len(x) / osr.SAMPLE_RATE
        if kind == 'blockcausal':
            piece = osr.Piece(r)
            for k, upto, is_last in osr.schedule(len(x)):
                timer = []
                t = time.perf_counter()
                final, prov = piece.step(x[:upto] if not is_last else x, k, is_last, timer=timer)
                sec = time.perf_counter() - t
                (last if is_last else live).append(sec)
                (first_last if is_last else first_live).extend(timer)
                if out:
                    out.write(json.dumps({'clip': name, 'k': k, 'last': is_last, 'final': final, 'prov': prov,
                                          'sec': sec}, ensure_ascii=False) + '\n')
        else:
            timer = []
            t = time.perf_counter()
            text = osr.transcribe_full(r, x, timer=timer)
            sec = time.perf_counter() - t
            compute += sec
            first.extend(timer)
            if out:
                out.write(json.dumps({'clip': name, 'text': text, 'sec': sec, 'dur': len(x) / osr.SAMPLE_RATE},
                                     ensure_ascii=False) + '\n')
    summary = {'model': os.path.basename(os.path.normpath(a.model)), 'kind': kind, 'dtype': r.meta['dtype'],
               'ep': a.plugin_ep.rsplit(':', 1)[-1] if a.plugin_ep else a.ep, 'providers': r.active,
               'machine': platform.platform(), 'cpu': platform.processor() or platform.machine(),
               'threads': a.threads, 'sound_s': round(sound, 1), 'load_s': round(load_s, 2), 'warmup_s': round(warm_s, 2),
               'peak_rss_mib': peak_rss_mib(), 'gpu_mib': gpu_mib()}
    if kind == 'blockcausal':
        summary.update({'steps_all': stats(live + last), 'steps_live': stats(live), 'steps_last': stats(last),
                        'first_token_live': stats(first_live), 'first_token_last': stats(first_last)})
    else:
        summary.update({'rtf': round(compute / sound, 4) if sound else None, 'first_token': stats(first)})
    if a.profile:
        summary['placement'] = placement(r)
    print(json.dumps(summary))


if __name__ == '__main__':
    main()
