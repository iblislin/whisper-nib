# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Does repeating something leave anything behind? The measuring half of tools/soak (#268). It knows
nothing of the program: it repeats a function in rounds, reads the process after each round, and
says which figures grow.

What one reading holds:

- `qobjects`: every living QObject of the process, exactly. Qt calls two hooks when a QObject is made
  and destroyed (`qtHookData`, the interface GammaRay uses; ours are in live_qobjects.c, built with
  the C compiler at the start). No wrapper is made to count them, so counting changes nothing. At
  the end the ones that stayed are named by class.
- `objects`: Python's container objects (`gc.get_objects()`), by type; `blocks`: every block of
  Python's allocator (`sys.getallocatedblocks()`), so strings and numbers too.
- `native`: bytes in use in glibc's malloc (`mallinfo2`): Qt, numpy, everything that is not Python's.
  Bytes in use, not pages, so the allocator's free lists do not count as growth.
- `uss`, `pss`: the memory of the process as the system sees it (`smaps_rollup`).
- `threads`, `files`.
- On Windows `gdi`, `user` and `handles` instead of `qobjects`, `native`, `pss` and `files`.

**Growth is a slope, not two points.** The first rounds warm up (caches, fonts, classes used for the
first time) and do not count. Of the rounds after them the SECOND HALF decides, by the median of the
slopes between every two readings (Theil-Sen), and only when nearly every later reading is higher
than the earlier ones. A cache with a limit is no leak: the known ones are emptied before each
reading (`empty_caches`), and another one that is full stands still. The threads on which Qt paints
have a limit too, and are ended before each reading (`end_pool_threads`).

`python tools/soak ... --action control-leak` and its neighbours are the controls: leaks made on purpose,
which must be found, and churn, which must not be.
"""
import collections
import ctypes
import functools
import gc
import itertools
import json
import os
import statistics
import subprocess
import sys
import tempfile
import threading
import time

# A figure grows when its slope per 100 repeats is at least this much ...
LIMITS = {'qobjects': 2, 'objects': 5, 'blocks': 20, 'native': 4096, 'uss': 200_000, 'threads': 1,
          'files': 1, 'gdi': 1, 'user': 1, 'handles': 2}
# ... and in each round at least this much, which is what the reading itself moves the figure by ...
FLOOR = {'native': 4096, 'blocks': 5}
# ... and this share of the pairs of readings rises (1.0: every later one is higher).
RISING = 0.8
DECIDES = tuple(name for name in LIMITS if name != 'uss')       # (`uss` only informs)


class _Mallinfo2(ctypes.Structure):
    _fields_ = [(name, ctypes.c_size_t) for name in (
        'arena', 'ordblks', 'smblks', 'hblks', 'hblkhd', 'usmblks', 'fsmblks', 'uordblks',
        'fordblks', 'keepcost')]


def _libc():
    try:
        libc = ctypes.CDLL('libc.so.6')
        libc.mallinfo2.restype = _Mallinfo2
        return libc
    except (OSError, AttributeError):       # not glibc 2.33 or later
        return None


class LiveQObjects:
    """The addresses of the living QObjects, from Qt's own hooks. Start it before the QApplication."""

    def __init__(self):
        import PySide6
        from PySide6 import QtCore  # noqa: F401 - loads the library
        source = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'live_qobjects.c')
        with tempfile.TemporaryDirectory(prefix='soak-hooks-') as folder:
            built = os.path.join(folder, 'live_qobjects.so')
            subprocess.run([os.environ.get('CC', 'cc'), '-O2', '-shared', '-fPIC', '-o', built,
                            source, '-lpthread'], check=True)
            self._hooks = ctypes.CDLL(built)
        self._hooks.soak_count.restype = self._hooks.soak_copy.restype = ctypes.c_size_t
        core = ctypes.CDLL(os.path.join(os.path.dirname(PySide6.__file__), 'Qt', 'lib',
                                        'libQt6Core.so.6'))
        table = (ctypes.c_size_t * 7).in_dll(core, 'qtHookData')
        if table[1] < 6:
            raise RuntimeError('this Qt has no object hooks')
        self._hooks.soak_start(table)

    def count(self):
        return self._hooks.soak_count()

    def alive(self):
        """The addresses, now."""
        room = self.count() + 1000
        out = (ctypes.c_size_t * room)()
        return frozenset(out[:self._hooks.soak_copy(out, ctypes.c_size_t(room))])

    def names(self, addresses):
        """{class name: how many} of the living objects at `addresses`."""
        import shiboken6
        from PySide6.QtCore import QObject
        return collections.Counter(
            shiboken6.wrapInstance(address, QObject).metaObject().className()
            for address in addresses & self.alive())


def windows_figures():
    """The figures of this process on Windows: `gdi` and `user` objects (a process may have 10,000 of
    each; at the limit it can no longer draw), kernel `handles`, `uss` (its private bytes)."""
    from ctypes import wintypes

    class Counters(ctypes.Structure):       # PROCESS_MEMORY_COUNTERS_EX
        _fields_ = [('cb', wintypes.DWORD), ('PageFaultCount', wintypes.DWORD)] + [
            (name, ctypes.c_size_t) for name in (
                'PeakWorkingSetSize', 'WorkingSetSize', 'QuotaPeakPagedPoolUsage',
                'QuotaPagedPoolUsage', 'QuotaPeakNonPagedPoolUsage', 'QuotaNonPagedPoolUsage',
                'PagefileUsage', 'PeakPagefileUsage', 'PrivateUsage')]

    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    user = ctypes.WinDLL('user32', use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    process = wintypes.HANDLE(kernel.GetCurrentProcess())
    held, counters = wintypes.DWORD(), Counters(cb=ctypes.sizeof(Counters))
    user.GetGuiResources.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    if not kernel.GetProcessHandleCount(process, ctypes.byref(held)) \
            or not kernel.K32GetProcessMemoryInfo(process, ctypes.byref(counters), counters.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    return {'gdi': user.GetGuiResources(process, 0), 'user': user.GetGuiResources(process, 1),
            'handles': held.value, 'uss': counters.PrivateUsage}


def memory():
    """(pss, uss) of this process in bytes."""
    values = collections.Counter()
    with open('/proc/self/smaps_rollup', encoding='ascii') as f:
        for line in f:
            name, _, rest = line.partition(':')
            if rest.strip().endswith('kB'):
                values[name] = int(rest.split()[0]) * 1024
    return values['Pss'], values['Private_Clean'] + values['Private_Dirty'] + values['Private_Hugetlb']


class Loop:
    """`loop(ms)` runs a real event loop for that long: its timers, and what waits for deletion. One
    loop and one timer for the whole run: a new QEventLoop ended by `QTimer.singleShot(ms, run.quit)`
    keeps about one block of Python's memory each time, which counted as growth of every action."""

    def __init__(self):
        from PySide6.QtCore import QEventLoop, QTimer
        self._run, self._timer = QEventLoop(), QTimer()
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._run.quit)

    def __call__(self, ms=0):
        self._timer.start(ms)
        self._run.exec()


# The caches of fomantic_qt._box that hold images of shadows, each with a limit.
SHADOW_CACHES = ('_SHADOW_CACHE', '_inset_full_cache', '_inset_boxes')


def empty_caches():
    """Empty the caches that have a limit. One that is still filling looks exactly like a leak: Qt's
    pixmap cache takes 10 MB of small icons first, a memo of fomantic-qt up to 4096 texts. A cache
    WITHOUT a limit is left alone, so it does show up."""
    from PySide6.QtGui import QPixmapCache
    QPixmapCache.clear()
    for obj in gc.get_objects():
        if isinstance(obj, functools._lru_cache_wrapper):
            if obj.cache_parameters()['maxsize'] is not None:
                obj.cache_clear()
        elif type(obj).__name__ == 'Memo' and type(obj).__module__ == 'fomantic_qt._box':
            obj._values.clear()
    bold = sys.modules.get('fomantic_qt._synth_bold')
    if bold is not None:
        bold.clear()
    # The images of the shadows. The size of the box is in the key, so an animation of the size makes
    # a new one at each moment that it is painted: how many there are is a matter of the clock
    # (fomantic-qt #85).
    box = sys.modules.get('fomantic_qt._box')
    for name in SHADOW_CACHES:
        getattr(box, name, {}).clear()      # (tests/test_soak_measure.py fails when a name is wrong)


@functools.lru_cache(maxsize=None)
def gui_pool():
    """The thread pool on which Qt paints large areas. Qt has no public name for it."""
    import PySide6
    import shiboken6
    from PySide6.QtCore import QThreadPool
    gui = ctypes.CDLL(os.path.join(os.path.dirname(PySide6.__file__), 'Qt', 'lib', 'libQt6Gui.so.6'))
    find = gui._ZN22QGuiApplicationPrivate15qtGuiThreadPoolEv
    find.restype = ctypes.c_void_p
    return shiboken6.wrapInstance(find(), QThreadPool)


def end_pool_threads():
    """End the threads of Qt's pool for painting (Linux). It starts one more when none is idle at that
    moment, up to a limit, and each is two QObjects: how many there are is a matter of the clock
    (fomantic-qt #85)."""
    if sys.platform.startswith('linux'):
        gui_pool().waitForDone()


class Reader:
    def __init__(self, qobjects=None):
        self.qobjects = qobjects
        self.libc = _libc()

    def read(self):
        """One reading: ({figure: number}, {type name: number of Python objects})."""
        empty_caches()
        end_pool_threads()
        for _ in range(3):              # a pass can free what keeps the next one's garbage
            gc.collect()
        types = collections.Counter()
        for obj in gc.get_objects():
            types[f'{type(obj).__module__}.{type(obj).__qualname__}'] += 1
        figures = {'objects': sum(types.values()), 'blocks': sys.getallocatedblocks()}
        if sys.platform == 'win32':
            figures.update(windows_figures(), threads=threading.active_count())
            return figures, types
        figures.update(threads=len(os.listdir('/proc/self/task')),
                       files=len(os.listdir('/proc/self/fd')))
        if self.qobjects is not None:
            figures['qobjects'] = self.qobjects.count()
        if self.libc is not None:
            info = self.libc.mallinfo2()
            figures['native'] = info.uordblks + info.hblkhd
            self.libc.malloc_trim(0)
        figures['pss'], figures['uss'] = memory()
        return figures, types


def slope(values):
    """(the median slope for one step, the share of the pairs that rise) of `values`."""
    pairs = [(b - a) / (j - i) for (i, a), (j, b) in itertools.combinations(enumerate(values), 2)]
    if not pairs:
        return 0.0, 0.0
    return statistics.median(pairs), sum(p > 0 for p in pairs) / len(pairs)


def later(readings):
    """The readings that decide: the second half, and never fewer than six. A reading moves `native`
    by about 8 KB up and down by itself; with four of them that was a rise now and then."""
    return readings[-max(6, len(readings) - len(readings) // 2):]


class Result:
    """The readings of one action."""

    def __init__(self, name, repeats, seconds, readings, types, stayed):
        self.name, self.repeats, self.seconds = name, repeats, seconds
        self.readings = readings        # one per round, the warm-up left out
        self.types = types              # the same rounds, objects by type
        self.stayed = stayed            # {class: QObjects made after the warm-up and still there}

    def per_100(self, figure, half=True):
        values = [r[figure] for r in self.readings if figure in r]
        step, rising = slope(later(values) if half else values)
        return step * 100 / self.repeats, rising

    def growing(self):
        """{figure: growth per 100 repeats} of the figures that grow."""
        found = {}
        for figure in DECIDES:
            if figure in self.readings[0]:
                rate, rising = self.per_100(figure)
                least = max(LIMITS[figure], FLOOR.get(figure, 0) * 100 / self.repeats)
                if rate >= least and rising >= RISING:
                    found[figure] = rate
        return found

    def growing_types(self, limit=12):
        """[(type, growth per 100 repeats)], the fastest first."""
        found = []
        half = later(self.types)
        for name in half[-1]:
            step, rising = slope([t[name] for t in half])
            rate = step * 100 / self.repeats
            if rate >= 1 and rising >= RISING:
                found.append((name, rate))
        return sorted(found, key=lambda item: -item[1])[:limit]

    def as_dict(self):
        figures = [f for f in LIMITS if f in self.readings[0]]
        return {'name': self.name, 'repeats': self.repeats, 'rounds': len(self.readings),
                'seconds': round(self.seconds, 1), 'growing': self.growing(),
                'per_100': {f: round(self.per_100(f)[0], 1) for f in figures},
                'per_100_all_rounds': {f: round(self.per_100(f, half=False)[0], 1) for f in figures},
                'types': self.growing_types(), 'qobjects_stayed': dict(self.stayed.most_common(12)),
                'readings': self.readings}


def trace(once, *, settle, repeats, rounds=6, warm_up=6, frames=12, limit=8):
    """Where Python allocated what is still there after the later rounds, as text (`tracemalloc`; slow).
    A place counts only when it holds more blocks after EVERY round than after the one before."""
    import tracemalloc
    number, held = 10_000, []
    tracemalloc.start(frames)
    for turn in range(warm_up + rounds):
        for _ in range(repeats):
            once(number)
            number += 1
        settle()
        empty_caches()
        for _ in range(3):
            gc.collect()
        if turn >= warm_up:
            taken = tracemalloc.take_snapshot().filter_traces(
                (tracemalloc.Filter(False, __file__), tracemalloc.Filter(False, tracemalloc.__file__)))
            held.append({s.traceback: (s.count, s.size) for s in taken.statistics('traceback')})
            del taken
    found = []
    for place, (count, size) in held[-1].items():
        counts = [h.get(place, (0, 0))[0] for h in held]
        if all(b > a for a, b in zip(counts, counts[1:])):
            scale = 100 / (repeats * (rounds - 1))
            found.append(((count - counts[0]) * scale, (size - held[0].get(place, (0, 0))[1]) * scale,
                          place))
    lines = []
    for count, size, place in sorted(found, key=lambda f: -f[0])[:limit]:
        lines.append(f'{count:.0f} blocks, {size:.0f} bytes per 100 repeats, allocated at')
        lines += place.format(limit=frames)
    return '\n'.join(lines) or 'no place grows in every round'


def soak(name, once, *, settle, reader, rounds=12, repeats=25, warm_up=4, log=None):
    """Call `once(i)` `repeats` times in each round and read the process after it."""
    number, at_start = 10_000, frozenset()      # (Python keeps the small numbers for good)
    started = time.monotonic()
    # The readings go to a file: kept in memory they would be a growth of their own.
    with tempfile.TemporaryFile('w+', encoding='utf-8') as file:
        for turn in range(warm_up + rounds):
            for _ in range(repeats):
                once(number)
                number += 1
            settle()
            figures, by_type = reader.read()
            if turn >= warm_up:
                file.write(json.dumps([figures, by_type]) + '\n')
            elif turn == warm_up - 1 and reader.qobjects is not None:
                at_start = reader.qobjects.alive()
            if log is not None:
                log(f'{name} {turn + 1}/{warm_up + rounds}: ' + ' '.join(
                    f'{k}={figures[k]}' for k in LIMITS if k in figures))
            del figures, by_type
        file.seek(0)
        readings, types = zip(*map(json.loads, file))
    types = [collections.Counter(t) for t in types]
    stayed = collections.Counter()
    if reader.qobjects is not None:
        stayed = reader.qobjects.names(reader.qobjects.alive() - at_start)
    return Result(name, repeats, time.monotonic() - started, readings, types, stayed)


# -- controls ----------------------------------------------------------------------------------------

def controls():
    """{name: (what must grow, a function that makes `once`)}: the proof that the figures work."""
    def python_leak():
        kept = []
        return lambda i: kept.append({'number': i, 'text': f'kept {i}'})

    def cycle_leak():
        from PySide6.QtWidgets import QApplication, QWidget

        class Leaky(QWidget):
            pass

        def once(_i):
            widget = Leaky()                # a C++ connection of the application keeps the slot,
            QApplication.instance().aboutToQuit.connect(lambda: widget.hide())    # and so the widget
        return once

    def native_leak():
        libc = ctypes.CDLL(None)            # (not libc.so.6: heaptrack would not see the calls)
        libc.malloc.restype = ctypes.c_void_p
        return lambda _i: libc.malloc(300)

    def thread_leak():
        stop = threading.Event()
        return lambda i: threading.Thread(target=stop.wait, daemon=True).start() if i % 10 == 0 else None

    def file_leak():
        kept = []
        return lambda i: kept.append(open(os.devnull, 'rb')) if i % 10 == 0 else None

    def churn():
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QLabel, QWidget

        def once(i):
            window = QWidget()
            window.me = window              # garbage only the collector frees
            window.labels = [QLabel(f'{i} {n}', window) for n in range(20)]
            window.timer = QTimer(window)
            window.blob = bytearray(200_000 + (i * 7919) % 100_000)
        return once

    def full_cache():
        cache = collections.OrderedDict()

        def once(i):                        # grows in the warm-up, then stands at its limit
            cache[i] = {'value': i}
            if len(cache) > 60:
                cache.popitem(last=False)
        return once

    return {'control-leak': ({'objects', 'blocks'}, python_leak),
            'control-leak-widget': ({'qobjects', 'objects', 'blocks', 'native'}, cycle_leak),
            'control-leak-native': ({'native'}, native_leak),
            'control-leak-thread': ({'threads'}, thread_leak),
            'control-leak-file': ({'files'}, file_leak),
            'control-churn': (set(), churn),
            'control-cache': (set(), full_cache)}
