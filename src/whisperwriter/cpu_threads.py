# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
How many processor threads whisper-server gets when the setting is left on automatic (#272).

    the fast physical cores, at most 8
    on a processor with fast and slow cores: two fewer, for the desktop
    never less than 4, never more than the processors this process may use

Slow cores do not count: ggml's threads wait for each other after each step, so a slow core holds
the fast ones up. The rule (`count`) takes facts and returns a number; reading the system
(`read_facts`) is apart from it, so that a test gives recorded facts. Every failure ends in
FALLBACK and never in an error.

Cgroup version 1 quotas are not read.
"""
import functools
import math
import os
import struct
import sys
from typing import NamedTuple, Optional

FALLBACK = 4            # what every computer had until the setting could be automatic
MOST = 8
MOST_STORED = 64        # the most that the setting itself takes (config_models `threads`)
LEFT_FOR_DESKTOP = 2    # only where there are fast and slow cores


class Facts(NamedTuple):
    physical: Optional[int]           # physical cores; None: the system does not say
    fast: Optional[int] = None        # fast physical cores; None: the cores are all alike
    usable: Optional[int] = None      # logical processors this process may run on
    quota: Optional[float] = None     # processors' worth of time a container allows


def count(facts):
    """The number of threads for `facts`."""
    if not facts.physical:
        return FALLBACK
    threads = min(facts.fast or facts.physical, MOST)
    if facts.fast:
        threads -= LEFT_FOR_DESKTOP
    threads = max(threads, FALLBACK)
    if facts.usable:
        threads = min(threads, facts.usable)
    if facts.quota:
        threads = min(threads, max(1, math.floor(facts.quota)))
    return threads


def resolve(read):
    """The number for what `read()` returns; FALLBACK when reading fails in any way."""
    try:
        return count(read())
    except Exception as e:      # a number is a comfort, never a reason not to start
        print(f'whisper.cpp: the processor cores could not be counted ({type(e).__name__}); '
              f'using {FALLBACK} threads.')
        return FALLBACK


@functools.lru_cache(maxsize=None)
def automatic():
    """This computer's automatic number. Read once per process, so that the server is not
    restarted because the answer moved under it."""
    return resolve(read_facts)


# -- the most that makes sense on this computer (#435) ---------------------------------------------

def limit_of(usable):
    """The most threads for `usable` logical processors; None where that number is not known."""
    return min(usable, MOST_STORED) if usable else None


@functools.lru_cache(maxsize=None)
def known_limit():
    """This computer's limit, or None when it cannot be read. Read once per process."""
    try:
        import psutil
        return limit_of(usable_processors(psutil))
    except Exception as e:
        print(f'whisper.cpp: the processors could not be counted ({type(e).__name__}); '
              'the threads are not limited.')
        return None


def limit():
    return known_limit() or MOST_STORED


def limited(threads):
    """A stored number of threads as whisper-server gets it: never above the limit. The stored
    number stays, for the day the settings are on a bigger computer again."""
    most = known_limit()
    return most if most is not None and threads > most else threads


@functools.lru_cache(maxsize=None)
def system_facts():
    """This computer's Facts, read once per process for the settings page; None when they
    cannot be read."""
    try:
        return read_facts()
    except Exception as e:
        print(f'whisper.cpp: the processor cores could not be counted ({type(e).__name__}).')
        return None


# -- reading the system ------------------------------------------------------------------------

def read_facts():
    import psutil
    return Facts(physical=psutil.cpu_count(logical=False), fast=fast_cores(),
                 usable=usable_processors(psutil), quota=cgroup_quota())


def usable_processors(psutil):
    """The affinity mask's size; the logical processors where there is no such mask (macOS)."""
    if hasattr(os, 'sched_getaffinity'):
        return len(os.sched_getaffinity(0))
    process = psutil.Process()
    if hasattr(process, 'cpu_affinity'):
        return len(process.cpu_affinity())
    return psutil.cpu_count(logical=True)


def fast_cores():
    """The number of fast physical cores, or None where all cores are alike."""
    if sys.platform == 'win32':
        return fast_from_records(windows_core_records())
    if sys.platform.startswith('linux'):
        return linux_fast_cores()
    return None


def _read(path):
    """The stripped text of a system file, or None where there is no such file."""
    try:
        with open(path, encoding='ascii') as f:
            return f.read().strip()
    except FileNotFoundError:
        return None


def parse_cpu_list(text):
    """'0-3,8,10-11' -> [0, 1, 2, 3, 8, 10, 11] (the kernel's cpu list format)."""
    cpus = []
    for part in text.split(','):
        first, _, last = part.strip().partition('-')
        cpus.extend(range(int(first), int(last or first) + 1))
    return cpus


def linux_fast_cores(sys_root='/sys'):
    """Intel's hybrid processors list their two kinds of core as two devices. Hyper-threads of
    one core share their sibling list, which counts the core once."""
    fast = _read(os.path.join(sys_root, 'devices/cpu_core/cpus'))
    if not fast or not _read(os.path.join(sys_root, 'devices/cpu_atom/cpus')):
        return None
    cores = set()
    for cpu in parse_cpu_list(fast):
        siblings = _read(os.path.join(sys_root, f'devices/system/cpu/cpu{cpu}/topology/'
                                                'thread_siblings_list'))
        cores.add(cpu if siblings is None else siblings)
    return len(cores)


def cgroup_quota(cgroup_root='/sys/fs/cgroup', membership='/proc/self/cgroup'):
    """The smallest cgroup v2 `cpu.max` quota from this process's group up to the root, in
    processors; None where nothing limits it."""
    text = _read(membership)
    if text is None:
        return None
    group = next((line[3:] for line in text.splitlines() if line.startswith('0::')), None)
    if group is None:
        return None
    parts = [part for part in group.split('/') if part not in ('', '.', '..')]
    quotas = []
    for depth in range(len(parts), -1, -1):
        limit = _read(os.path.join(cgroup_root, *parts[:depth], 'cpu.max'))
        if limit is None:
            continue
        quota, period = limit.split()
        if quota != 'max':
            quotas.append(int(quota) / int(period))
    return min(quotas, default=None)


def fast_from_records(data):
    """Fast cores in what GetLogicalProcessorInformationEx(RelationProcessorCore) returns: one
    record per physical core; the higher its EfficiencyClass, the faster the core. A record is
    DWORD Relationship, DWORD Size, then BYTE Flags, BYTE EfficiencyClass, ..."""
    classes = []
    offset = 0
    while offset < len(data):
        _relationship, size = struct.unpack_from('<II', data, offset)
        if size < 10 or offset + size > len(data):
            raise ValueError('a broken processor record')
        classes.append(data[offset + 9])
        offset += size
    if len(set(classes)) < 2:
        return None
    return classes.count(max(classes))


def windows_core_records():
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    call = kernel32.GetLogicalProcessorInformationEx
    call.argtypes = (ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD))
    call.restype = wintypes.BOOL
    processor_core = 0                          # RelationProcessorCore
    length = wintypes.DWORD(0)
    call(processor_core, None, ctypes.byref(length))        # fails and says how long
    if not length.value:
        raise ctypes.WinError(ctypes.get_last_error())
    buffer = ctypes.create_string_buffer(length.value)
    if not call(processor_core, buffer, ctypes.byref(length)):
        raise ctypes.WinError(ctypes.get_last_error())
    return buffer.raw[:length.value]
