#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""GPU check of the whisper-personal-training skill (#68). Read-only, standard library only; it
only ASKS the system (nvidia-smi, rocm-smi, lspci, sysctl, PowerShell) and starts no GPU work.

    python3 detect_gpu.py [--json]

For every GPU found: vendor, name, memory (total, used), driver; then whether it can run the
training here, under these rules:

* NVIDIA with CUDA and at least MIN_GB of memory: the tested path (the trainer,
  tools/gpu-train/train_lora_r32.py, is written for CUDA).
* AMD with ROCm (Linux): PyTorch's ROCm build answers the same torch.cuda calls, so the trainer
  may run unchanged; EXPERIMENTAL, never tried by the project, possibly slow.
* Apple Silicon (MPS) and Intel Arc (XPU): PyTorch supports them, but the trainer calls
  torch.cuda directly, so it does NOT run there without changes; untested by the project.
* AMD on Windows, too little memory, or no GPU: train in the Colab / Kaggle notebook or on the
  user's own remote host instead.
* Vulkan / ggml / whisper.cpp is not a way to train: whisper.cpp has no training, and ggml's
  Vulkan backend lacks many of the backward operations training needs.

Where MIN_GB comes from: r6's recipe (whisper-large-v3-turbo, LoRA r32, batch 16 x 2, gradient
checkpointing, fp16) peaked at 6.64 GB on a 16 GB V100 (docs/models/whisper-turbo-zhtw-r6.md,
"訓練設定"). An "8 GB" card (it reports about 7.9 GiB; MIN_GB is 7.5) = that peak plus the CUDA
context and some room: an ESTIMATE, not measured on an 8 GB card. A smaller batch (8 x 4: the same effective batch) needs less and is also unmeasured.
A 4 GB card is not enough. The Colab notebook trains the 32-layer whisper-large-v3 and asks for
about 15 GB (tools/gpu-train/colab_helpers.MIN_GPU_MIB, also an estimate).

The decision is the user's: the skill shows this report and asks where to train.
"""
import argparse
import json
import platform
import re
import shutil
import subprocess
import sys

MEASURED_PEAK_GB = 6.64     # r6 recipe on turbo, V100, batch 16 x 2 (measured)
MIN_GB = 7.5                # estimate: an "8 GB" card (it reports about 7.9 GiB): the measured
                            # peak plus the CUDA context and some headroom
COMFORT_GB = 12.0           # room for the batch 16 x 2 of the recipe as it ran, plus a desktop
TOO_SMALL_GB = 4.0          # certainly not enough

TESTED, EXPERIMENTAL, NOT_RUNNABLE, TOO_SMALL, NONE = (
    'local-tested', 'local-experimental', 'not-runnable-here', 'too-little-memory', 'no-gpu')

_PCI_VENDORS = {'10de': 'NVIDIA', '1002': 'AMD', '1022': 'AMD', '8086': 'Intel', '106b': 'Apple'}


def run(cmd, timeout=20):
    """stdout of `cmd`, or None when it is missing, fails or hangs."""
    if shutil.which(cmd[0]) is None:
        return None
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout if out.returncode == 0 else None


def parse_nvidia(csv_text):
    """`nvidia-smi --query-gpu=name,memory.total,memory.used,driver_version --format=csv,noheader,
    nounits` -> [gpu dicts]."""
    gpus = []
    for line in (csv_text or '').splitlines():
        parts = [p.strip() for p in line.split(',')]
        if len(parts) < 4 or not parts[1].isdigit():
            continue
        gpus.append({'vendor': 'NVIDIA', 'name': parts[0], 'backend': 'cuda',
                     'memory_gb': round(int(parts[1]) / 1024, 1),
                     'used_gb': round(int(parts[2]) / 1024, 1) if parts[2].isdigit() else None,
                     'driver': parts[3]})
    return gpus


def parse_rocm(json_text):
    """`rocm-smi --showproductname --showmeminfo vram --json` -> [gpu dicts]."""
    try:
        data = json.loads(json_text or '')
    except ValueError:
        return []
    gpus = []
    for key, card in sorted(data.items()) if isinstance(data, dict) else []:
        if not (isinstance(card, dict) and key.startswith('card')):
            continue
        total = card.get('VRAM Total Memory (B)')
        used = card.get('VRAM Total Used Memory (B)')
        name = card.get('Card series') or card.get('Card SKU') or card.get('Card model') or 'AMD GPU'
        gpus.append({'vendor': 'AMD', 'name': str(name), 'backend': 'rocm',
                     'memory_gb': round(int(total) / 2**30, 1) if str(total).isdigit() else None,
                     'used_gb': round(int(used) / 2**30, 1) if str(used).isdigit() else None,
                     'driver': None})
    return gpus


def parse_lspci(text):
    """`lspci -nn` display controllers -> [gpu dicts] with the vendor only (no memory)."""
    gpus = []
    for line in (text or '').splitlines():
        if not re.search(r'VGA compatible controller|3D controller|Display controller', line):
            continue
        ids = re.findall(r'\[([0-9a-f]{4}):[0-9a-f]{4}\]', line)
        vendor = _PCI_VENDORS.get(ids[-1] if ids else '', 'other')
        name = line.split(': ', 1)[-1]
        gpus.append({'vendor': vendor, 'name': name.strip(), 'backend': None, 'memory_gb': None,
                     'used_gb': None, 'driver': None})
    return gpus


def parse_windows(text):
    """PowerShell `Get-CimInstance Win32_VideoController | Select Name,DriverVersion | ConvertTo-Json`
    -> [gpu dicts]. AdapterRAM is not used: it is a 32-bit field and stops at 4 GB."""
    try:
        data = json.loads(text or '')
    except ValueError:
        return []
    gpus = []
    for item in data if isinstance(data, list) else [data]:
        if not isinstance(item, dict):
            continue
        name = str(item.get('Name') or '')
        vendor = next((v for v in ('NVIDIA', 'AMD', 'Intel') if v.lower() in name.lower()),
                      'AMD' if 'radeon' in name.lower() else 'other')
        gpus.append({'vendor': vendor, 'name': name, 'backend': None, 'memory_gb': None,
                     'used_gb': None, 'driver': item.get('DriverVersion')})
    return gpus


def apple_silicon(system, machine, memsize_text):
    if system != 'Darwin' or machine != 'arm64':
        return []
    total = memsize_text.strip() if memsize_text else ''
    return [{'vendor': 'Apple', 'name': 'Apple Silicon (unified memory)', 'backend': 'mps',
             'memory_gb': round(int(total) / 2**30, 1) if total.isdigit() else None,
             'used_gb': None, 'driver': None}]


def judge(gpu, system):
    """(verdict, sentence) for one GPU."""
    mem = gpu.get('memory_gb')
    vendor = gpu['vendor']
    if vendor == 'NVIDIA' and gpu.get('backend') == 'cuda':
        if mem is not None and mem < MIN_GB:
            return TOO_SMALL, (f'{mem} GB is under the {MIN_GB} GB the recipe needs (estimate; '
                               f'measured peak {MEASURED_PEAK_GB} GB on a 16 GB card)'
                               + ('; 4 GB is certainly not enough' if mem <= TOO_SMALL_GB else ''))
        free = None if gpu.get('used_gb') is None else round(mem - gpu['used_gb'], 1)
        note = '' if free is None or free >= MIN_GB else (
            f'; only {free} GB is free now: another program (e.g. WhisperNib itself) holds the rest, '
            'and must be stopped for the training')
        room = 'comfortable' if mem >= COMFORT_GB else 'enough by the estimate, with little room'
        return TESTED, f'NVIDIA with CUDA, {mem} GB: {room}{note}. This is the tested path'
    if vendor == 'NVIDIA':
        return NOT_RUNNABLE, ('an NVIDIA GPU, but nvidia-smi does not answer: the NVIDIA driver is '
                              'missing or not loaded')
    if vendor == 'AMD':
        if system == 'Linux' and gpu.get('backend') == 'rocm':
            if mem is not None and mem < MIN_GB:
                return TOO_SMALL, f'{mem} GB is under the {MIN_GB} GB estimate'
            return EXPERIMENTAL, ('AMD with ROCm: PyTorch\'s ROCm build may run the CUDA trainer '
                                  'unchanged. EXPERIMENTAL: never tried by the project, possibly slow. '
                                  'Install PyTorch from the ROCm index (pytorch.org, "ROCm")')
        if system == 'Linux':
            return NOT_RUNNABLE, 'AMD without ROCm (rocm-smi does not answer): install ROCm first, or train elsewhere'
        return NOT_RUNNABLE, 'AMD on Windows: PyTorch has no ROCm build for it; train elsewhere'
    if vendor == 'Apple':
        return NOT_RUNNABLE, ('Apple Silicon (MPS): PyTorch supports it, but the trainer calls '
                              'torch.cuda directly and does not run on MPS without changes; untested '
                              'by the project')
    if vendor == 'Intel':
        return NOT_RUNNABLE, ('Intel (XPU, for Arc): PyTorch supports it, but the trainer calls '
                              'torch.cuda directly and does not run on XPU without changes; untested '
                              'by the project')
    return NOT_RUNNABLE, 'not a GPU the trainer can use'


def detect():
    system = platform.system()
    gpus = parse_nvidia(run(['nvidia-smi', '--query-gpu=name,memory.total,memory.used,driver_version',
                             '--format=csv,noheader,nounits']))
    if system == 'Linux':
        rocm = parse_rocm(run(['rocm-smi', '--showproductname', '--showmeminfo', 'vram', '--json']))
        gpus += rocm
        seen = {g['vendor'] for g in gpus}
        gpus += [g for g in parse_lspci(run(['lspci', '-nn'])) if g['vendor'] not in seen]
    elif system == 'Windows':
        seen = {g['vendor'] for g in gpus}
        found = parse_windows(run(['powershell', '-NoProfile', '-Command',
                                   'Get-CimInstance Win32_VideoController | Select-Object Name,'
                                   'DriverVersion | ConvertTo-Json']))
        gpus += [g for g in found if g['vendor'] not in seen]
    elif system == 'Darwin':
        gpus += apple_silicon(system, platform.machine(), run(['sysctl', '-n', 'hw.memsize']))
    for gpu in gpus:
        gpu['verdict'], gpu['why'] = judge(gpu, system)
    return {'system': system, 'gpus': gpus, 'recommendation': recommend(gpus)}


def recommend(gpus):
    verdicts = [g['verdict'] for g in gpus]
    if TESTED in verdicts:
        return TESTED, 'This computer can train (NVIDIA, CUDA, enough memory).'
    if EXPERIMENTAL in verdicts:
        return EXPERIMENTAL, ('This computer might train, experimentally (AMD ROCm); the notebook or '
                              'a remote NVIDIA host is the tested way.')
    if not gpus:
        return NONE, 'No GPU found: use the Colab / Kaggle notebook or your own remote NVIDIA host.'
    return NOT_RUNNABLE, ('This computer cannot run the trainer as it is: use the Colab / Kaggle '
                          'notebook or your own remote NVIDIA host.')


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--json', action='store_true')
    args = ap.parse_args(argv)
    report = detect()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
        return 0
    print(f'== WhisperNib personal training: GPU check ({report["system"]}) ==')
    if not report['gpus']:
        print('no GPU found')
    for g in report['gpus']:
        mem = f'{g["memory_gb"]} GB' if g['memory_gb'] is not None else 'memory unknown'
        used = f', {g["used_gb"]} GB in use' if g.get('used_gb') is not None else ''
        drv = f', driver {g["driver"]}' if g.get('driver') else ''
        print(f'- {g["vendor"]}: {g["name"]} ({mem}{used}{drv})')
        print(f'  [{g["verdict"]}] {g["why"]}')
    print(f'recommendation: [{report["recommendation"][0]}] {report["recommendation"][1]}')
    print('Not an option: Vulkan / ggml / whisper.cpp (whisper.cpp has no training; ggml\'s Vulkan '
          'backend lacks many backward operations).')
    print('The choice of where to train is the user\'s: ask them.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
