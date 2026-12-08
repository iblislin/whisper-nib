# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Live resource use of THIS program (rc.5 item 21): the memory of the app process plus its
whisper-server child (and anything that child started), summed, and the GPU memory the same
processes hold.

- RAM: `psutil` (BSD-3), the resident set of each process of the tree.
- GPU, Windows: the PDH counters `\\GPU Process Memory(*)\\Dedicated Usage` and `\\Shared Usage`
  added with `PdhAddEnglishCounterW` (a localized Windows names its counters differently, the
  English path always resolves), summed over every instance named `pid_<n>_...` of a pid of the
  tree. Measured on a real zh-TW Windows 2026-12-06: opening the query and one collect took
  327 ms, so a `PdhGpuMemory` opens its query once and keeps it for every refresh. A process
  that uses no GPU has no instance at all: that is `GPU_UNUSED`, not an error.
- GPU, Linux NVIDIA: NVML (`nvidia-ml-py`, BSD-3, imported only here and only when asked),
  the used memory NVML lists for the processes of the tree. NVML has no notion of shared
  memory, so `shared` is None. Absent library, absent driver, no device: `GPU_UNAVAILABLE`
  with a reason code the window shows in words.

Nothing here touches Qt. The window calls `ResourceMeter.sample()` from one worker thread
(never the GUI thread: a collect can take hundreds of milliseconds), and every external
library is injected, so the tests fake PDH, psutil and NVML.
"""
import os
import re
import sys
from dataclasses import dataclass

GPU_OK = 'ok'
GPU_UNUSED = 'unused'
GPU_UNAVAILABLE = 'unavailable'

# PDH status codes (pdhmsg.h).
PDH_MORE_DATA = 0x800007D2
PDH_NO_DATA = 0x800007D5
PDH_CSTATUS_NO_INSTANCE = 0x800007D1
PDH_CSTATUS_NO_OBJECT = 0xC0000BB8
PDH_CSTATUS_NO_COUNTER = 0xC0000BB9
PDH_FMT_LARGE = 0x00000400

DEDICATED_COUNTER = '\\GPU Process Memory(*)\\Dedicated Usage'
SHARED_COUNTER = '\\GPU Process Memory(*)\\Shared Usage'
NVML_VALUE_NOT_AVAILABLE = 0xFFFFFFFFFFFFFFFF
_INSTANCE = re.compile(r'^pid_(\d+)_')

MB = 2 ** 20
GB = 2 ** 30


class _Missing:
    """Stands for a library that is not installed (a test passes it to say so)."""

    def __repr__(self):
        return 'MISSING'


MISSING = _Missing()


class ResourceError(Exception):
    """A measurement that cannot be taken at all."""


class PdhError(Exception):
    def __init__(self, status, where):
        self.status = None if status is None else status & 0xFFFFFFFF
        self.where = where
        text = 'not available on this platform' if self.status is None else f'0x{self.status:08X}'
        super().__init__(f'{where} failed: {text}')


@dataclass(frozen=True)
class ProcessMemory:
    pid: int
    name: str
    rss: int


@dataclass(frozen=True)
class RamUsage:
    total: int
    processes: tuple
    app_pid: int = None         # which of the processes is WhisperWriter itself (the rest are its children)

    @property
    def pids(self):
        return tuple(p.pid for p in self.processes)


@dataclass(frozen=True)
class GpuUsage:
    state: str
    dedicated: int = None
    shared: int = None
    reason: str = ''            # a code (see the window's GPU_REASONS) when unavailable
    detail: str = ''            # the library's own words / status, for the log and the tooltip
    source: str = ''            # 'pdh' | 'nvml'
    instances: int = 0          # entries that belong to the program's processes
    instances_total: int = 0    # entries on the whole machine (PDH only; CI prints it)
    # 0.2.1 #8: the same figures per process, {pid: bytes}. A pid without an entry holds no GPU
    # memory; a value of None is a pid whose figure the driver hides. None: not measured.
    dedicated_by_pid: dict = None
    shared_by_pid: dict = None


@dataclass(frozen=True)
class Snapshot:
    ram: object                 # RamUsage, or None when it could not be measured
    ram_reason: str
    gpu: GpuUsage


def format_bytes(n):
    """'512 MB' below a gibibyte, '1.50 GB' from there; None is '—'."""
    if n is None:
        return '—'
    if n >= GB:
        return f'{n / GB:.2f} GB'
    return f'{round(n / MB)} MB'


# -- RAM -----------------------------------------------------------------------------------------

def measure_ram(psutil, pid):
    """The resident memory of process `pid` and of all its descendants, summed. A process that
    vanished between listing and reading (psutil.NoSuchProcess) or is off limits
    (AccessDenied) is left out; without the app process itself there is nothing to report."""
    try:
        app = psutil.Process(pid)
        tree = [app] + list(app.children(recursive=True))
    except psutil.NoSuchProcess as error:
        raise ResourceError(f'process {pid} is gone') from error
    processes = []
    for process in tree:
        try:
            processes.append(ProcessMemory(process.pid, process.name(),
                                           int(process.memory_info().rss)))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    if not processes:
        raise ResourceError(f'process {pid} cannot be read')
    return RamUsage(sum(p.rss for p in processes), tuple(processes), pid)


# -- GPU, Windows: PDH ---------------------------------------------------------------------------

class PdhApi:
    """The few PDH calls PdhGpuMemory needs, over ctypes (pdh.dll). Written from the Windows
    API documentation and checked on a real Windows with a throwaway probe (2026-12-06)."""

    def __init__(self):
        self._dll = None

    def _pdh(self):
        if self._dll is None:
            import ctypes
            try:
                self._dll = ctypes.WinDLL('pdh')
            except (AttributeError, OSError) as error:
                raise PdhError(None, 'loading pdh.dll') from error
        return self._dll

    @staticmethod
    def _check(status, where):
        if status & 0xFFFFFFFF != 0:
            raise PdhError(status, where)

    def open_query(self):
        import ctypes
        from ctypes import wintypes
        query = wintypes.HANDLE()
        self._check(self._pdh().PdhOpenQueryW(None, 0, ctypes.byref(query)), 'PdhOpenQuery')
        return query

    def add_english_counter(self, query, path):
        import ctypes
        from ctypes import wintypes
        counter = wintypes.HANDLE()
        self._check(self._pdh().PdhAddEnglishCounterW(query, path, 0, ctypes.byref(counter)),
                    'PdhAddEnglishCounter')
        return counter

    def collect(self, query):
        self._check(self._pdh().PdhCollectQueryData(query), 'PdhCollectQueryData')

    def read_array(self, counter):
        """[(instance name, int)] of a wildcard counter."""
        import ctypes
        from ctypes import wintypes

        class Value(ctypes.Structure):
            class _U(ctypes.Union):
                _fields_ = [('longValue', ctypes.c_long), ('doubleValue', ctypes.c_double),
                            ('largeValue', ctypes.c_longlong), ('AnsiStringValue', ctypes.c_char_p),
                            ('WideStringValue', ctypes.c_wchar_p)]
            _fields_ = [('CStatus', wintypes.DWORD), ('u', _U)]

        class Item(ctypes.Structure):
            _fields_ = [('szName', ctypes.c_wchar_p), ('FmtValue', Value)]

        dll = self._pdh()
        size, count = wintypes.DWORD(0), wintypes.DWORD(0)
        status = dll.PdhGetFormattedCounterArrayW(
            counter, PDH_FMT_LARGE, ctypes.byref(size), ctypes.byref(count), None) & 0xFFFFFFFF
        if status in (PDH_NO_DATA, PDH_CSTATUS_NO_INSTANCE):
            return []
        if status != PDH_MORE_DATA:
            raise PdhError(status, 'PdhGetFormattedCounterArray (size)')
        buffer = (ctypes.c_byte * size.value)()
        self._check(dll.PdhGetFormattedCounterArrayW(
            counter, PDH_FMT_LARGE, ctypes.byref(size), ctypes.byref(count), buffer),
            'PdhGetFormattedCounterArray')
        items = ctypes.cast(buffer, ctypes.POINTER(Item))
        return [(items[i].szName, items[i].FmtValue.u.largeValue) for i in range(count.value)
                if items[i].FmtValue.CStatus in (0, 1)]

    def close_query(self, query):
        self._pdh().PdhCloseQuery(query)


def _sum_by_pid(entries, pids):
    """({pid: total}, instances of those pids) over [(instance name, value)]."""
    totals, count = {}, 0
    for name, value in entries:
        match = _INSTANCE.match(name or '')
        if match and int(match.group(1)) in pids:
            totals[int(match.group(1))] = totals.get(int(match.group(1)), 0) + int(value)
            count += 1
    return totals, count


class PdhGpuMemory:
    """Dedicated and shared GPU memory of a set of pids. The query is opened by the first
    collect() and kept until close()."""

    def __init__(self, api=None):
        self.api = api or PdhApi()
        self._query = None
        self._counters = None
        self._failure = None      # a sticky GpuUsage: the counters cannot be had on this machine

    def _open(self):
        try:
            self._query = self.api.open_query()
            self._counters = [self.api.add_english_counter(self._query, DEDICATED_COUNTER),
                              self.api.add_english_counter(self._query, SHARED_COUNTER)]
        except PdhError as error:
            self.close()
            if error.status in (PDH_CSTATUS_NO_OBJECT, PDH_CSTATUS_NO_COUNTER):
                self._failure = GpuUsage(GPU_UNAVAILABLE, reason='pdh_no_counters',
                                         detail=str(error), source='pdh')
            else:
                self._failure = GpuUsage(GPU_UNAVAILABLE, reason='pdh_failed',
                                         detail=str(error), source='pdh')

    def collect(self, pids):
        pids = set(pids)
        if self._failure is None and self._query is None:
            self._open()
        if self._failure is not None:
            return self._failure
        try:
            self.api.collect(self._query)
            dedicated_entries = self.api.read_array(self._counters[0])
            shared_entries = self.api.read_array(self._counters[1])
        except PdhError as error:
            return GpuUsage(GPU_UNAVAILABLE, reason='pdh_failed', detail=str(error), source='pdh')
        dedicated, count = _sum_by_pid(dedicated_entries, pids)
        shared, shared_count = _sum_by_pid(shared_entries, pids)
        total = len({name for name, _ in dedicated_entries} | {name for name, _ in shared_entries})
        instances = max(count, shared_count)
        if instances == 0:
            return GpuUsage(GPU_UNUSED, 0, 0, source='pdh', instances_total=total)
        return GpuUsage(GPU_OK, sum(dedicated.values()), sum(shared.values()), source='pdh',
                        instances=instances, instances_total=total,
                        dedicated_by_pid=dedicated, shared_by_pid=shared)

    def close(self):
        query, self._query, self._counters = self._query, None, None
        if query is not None:
            try:
                self.api.close_query(query)
            except PdhError:
                pass


# -- GPU, Linux NVIDIA: NVML ---------------------------------------------------------------------

class NvmlGpuMemory:
    """Used memory of a set of pids on the NVIDIA GPUs. NVML is initialised by the first
    collect() and shut down by close()."""

    def __init__(self, nvml=None):
        self._nvml = nvml
        self._ready = False
        self._failure = None

    def _library(self):
        if self._nvml is None:
            try:
                import pynvml
            except ImportError:
                self._nvml = MISSING
            else:
                self._nvml = pynvml
        return self._nvml

    def _start(self):
        nvml = self._library()
        if nvml is MISSING:
            self._failure = GpuUsage(GPU_UNAVAILABLE, reason='nvml_missing', source='nvml')
            return
        try:
            nvml.nvmlInit()
        except Exception as error:      # NVMLError, or a missing libnvidia-ml
            self._failure = GpuUsage(GPU_UNAVAILABLE, reason='nvml_init_failed',
                                     detail=f'{type(error).__name__}: {error}', source='nvml')
            return
        self._ready = True

    def collect(self, pids):
        pids = set(pids)
        if not self._ready and self._failure is None:
            self._start()
        if self._failure is not None:
            return self._failure
        nvml = self._nvml
        try:
            devices = nvml.nvmlDeviceGetCount()
            if devices == 0:
                return GpuUsage(GPU_UNAVAILABLE, reason='nvml_no_device', source='nvml')
            used, hidden = 0, False
            instances = 0
            by_pid, hidden_pids = {}, set()
            for index in range(devices):
                handle = nvml.nvmlDeviceGetHandleByIndex(index)
                per_pid = {}
                for lister in (nvml.nvmlDeviceGetComputeRunningProcesses,
                               nvml.nvmlDeviceGetGraphicsRunningProcesses):
                    try:
                        listed = lister(handle)
                    except Exception:   # one listing may be unsupported; the other still counts
                        continue
                    for process in listed:
                        if process.pid not in pids:
                            continue
                        memory = process.usedGpuMemory
                        if memory is None or memory == NVML_VALUE_NOT_AVAILABLE:
                            hidden = True
                            hidden_pids.add(process.pid)
                            continue
                        per_pid[process.pid] = max(per_pid.get(process.pid, 0), int(memory))
                used += sum(per_pid.values())
                instances += len(per_pid)
                for pid, memory in per_pid.items():
                    by_pid[pid] = by_pid.get(pid, 0) + memory
        except Exception as error:
            return GpuUsage(GPU_UNAVAILABLE, reason='nvml_failed',
                            detail=f'{type(error).__name__}: {error}', source='nvml')
        if hidden and instances == 0:
            return GpuUsage(GPU_UNAVAILABLE, reason='nvml_no_per_process', source='nvml')
        if instances == 0:
            return GpuUsage(GPU_UNUSED, 0, None, source='nvml')
        for pid in hidden_pids - set(by_pid):
            by_pid[pid] = None
        return GpuUsage(GPU_OK, used, None, source='nvml', instances=instances,
                        dedicated_by_pid=by_pid)

    def close(self):
        if self._ready:
            self._ready = False
            try:
                self._nvml.nvmlShutdown()
            except Exception:
                pass


class NoGpuMeter:
    """A platform with no way to read per-process GPU memory."""

    def collect(self, pids):
        return GpuUsage(GPU_UNAVAILABLE, reason='unsupported')

    def close(self):
        pass


def default_gpu_meter(platform=None):
    platform = platform or sys.platform
    if platform == 'win32':
        return PdhGpuMemory()
    if platform.startswith('linux'):
        return NvmlGpuMemory()
    return NoGpuMeter()


# -- the meter -----------------------------------------------------------------------------------

class ResourceMeter:
    """RAM and GPU memory of the program, one `sample()` at a time. Call it from ONE thread:
    the PDH query is opened by the first sample and reused."""

    def __init__(self, pid=None, psutil_module=None, gpu=None):
        self.pid = os.getpid() if pid is None else pid
        self._psutil = psutil_module
        self.gpu = gpu if gpu is not None else default_gpu_meter()

    def _psutil_module(self):
        if self._psutil is None:
            try:
                import psutil
            except ImportError:
                self._psutil = MISSING
            else:
                self._psutil = psutil
        return self._psutil

    def sample(self):
        psutil = self._psutil_module()
        ram, reason = None, ''
        pids = {self.pid}
        if psutil is MISSING:
            reason = 'psutil_missing'
        else:
            try:
                ram = measure_ram(psutil, self.pid)
                pids = set(ram.pids)
            except ResourceError as error:
                reason = f'ram_failed: {error}'
        try:
            gpu = self.gpu.collect(pids)
        except Exception as error:
            gpu = GpuUsage(GPU_UNAVAILABLE, reason='gpu_failed',
                           detail=f'{type(error).__name__}: {error}')
        return Snapshot(ram, reason, gpu)

    def close(self):
        self.gpu.close()
