# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The output token rate of each dictation, kept for the status page's chart (#27).

One record per dictation that has a token count: tokens of the transcribed text per second of
processing (`transcription_timing.token_rate`). A take with no token count (API mode, no
tokenizer for the model) is not a data point and is not recorded.

The file `token-rate.bin` (`app_paths.token_rate_path`) is a ring of at most MAX_RECORDS
records, oldest first, written with `struct` and nothing else:

    header   '<4sBH'  magic b'WNTR', format version (1), number of records
    record   '<f'     tokens per second, little endian float32

A file that is missing, short, longer than its header says, of another version or over the cap
is an empty ring, never an error (it is replaced by the next record). The file is replaced
atomically (temp file + os.replace). Nothing here touches Qt; `record_async` does the write on
one worker thread so the GUI thread only queues the figure.
"""
import math
import os
import struct
import threading
from concurrent.futures import ThreadPoolExecutor

from whisperwriter import transcription_timing

MAGIC = b'WNTR'
VERSION = 1
HEADER = struct.Struct('<4sBH')
RECORD = struct.Struct('<f')
MAX_RECORDS = 500
# the lengths the status page offers; the ring holds the largest
LENGTHS = (50, 100, 200, 500)
DEFAULT_LENGTH = 100
# the window of the chart's rolling-median curve, in records (#95)
ROLLING_WINDOW = 10


def median(values):
    """The middle of `values` (the mean of the two middle ones for an even count); None when
    there are none. One slow take (a CPU retry, a cold start) does not move it, which is why the
    chart's reference line is this and not the mean (#95)."""
    ordered = sorted(values)
    count = len(ordered)
    if not count:
        return None
    middle = count // 2
    if count % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def mean(values):
    """The arithmetic mean of `values`; None when there are none (the chart's tooltip only)."""
    values = list(values)
    if not values:
        return None
    return sum(values) / len(values)


def rolling_median(values, window=ROLLING_WINDOW):
    """One median per record: of that record and the `window` - 1 before it, so a record near the
    start uses the fewer there are and the result is as long as `values` (it lines up with the
    chart's points). A step change shows as a step, an isolated outlier not at all. A window
    below 1 counts as 1."""
    values = list(values)
    window = max(1, int(window))
    return [median(values[max(0, i - window + 1):i + 1]) for i in range(len(values))]


def encode(rates):
    """The bytes of a file holding the last MAX_RECORDS of `rates`."""
    rates = list(rates)[-MAX_RECORDS:]
    return HEADER.pack(MAGIC, VERSION, len(rates)) + b''.join(RECORD.pack(r) for r in rates)


def decode(data):
    """The rates in `data`, oldest first; [] for anything that is not a whole, current file.
    A record that is not a usable rate (NaN, infinite, negative) is skipped."""
    if len(data) < HEADER.size:
        return []
    magic, version, count = HEADER.unpack_from(data, 0)
    if (magic != MAGIC or version != VERSION or count > MAX_RECORDS
            or len(data) != HEADER.size + count * RECORD.size):
        return []
    values = struct.unpack_from(f'<{count}f', data, HEADER.size)
    return [v for v in values if math.isfinite(v) and v >= 0]


class TokenRateStore:
    def __init__(self, path):
        self.path = path
        self._lock = threading.RLock()
        self._rates = None              # loaded on first use
        self._executor = None

    def _load(self):
        if self._rates is not None:
            return
        try:
            with open(self.path, 'rb') as f:
                data = f.read(HEADER.size + MAX_RECORDS * RECORD.size + 1)
        except OSError:
            data = b''
        self._rates = decode(data)

    def _save(self):
        try:
            os.makedirs(os.path.dirname(self.path) or '.', exist_ok=True)
            tmp = f'{self.path}.tmp'
            with open(tmp, 'wb') as f:
                f.write(encode(self._rates))
            os.replace(tmp, self.path)
        except OSError:
            pass            # a chart is a courtesy: never let it break a dictation

    def record(self, rate):
        """Append one rate, dropping the oldest beyond MAX_RECORDS."""
        with self._lock:
            self._load()
            self._rates.append(float(rate))
            del self._rates[:-MAX_RECORDS]
            self._save()

    def record_timing(self, timing):
        """Record the rate of one take's timing ({'seconds', 'audio_s', 'tokens'}, #26). False
        (and nothing written) when the take has no token count or no usable time."""
        rate = transcription_timing.token_rate(timing.get('tokens'), timing.get('seconds'))
        if rate is None:
            return False
        self.record(rate)
        return True

    def record_timing_async(self, timing):
        """`record_timing` on the worker thread (the file write stays off the GUI thread)."""
        if transcription_timing.token_rate(timing.get('tokens'), timing.get('seconds')) is None:
            return False
        with self._lock:
            if self._executor is None:
                self._executor = ThreadPoolExecutor(max_workers=1,
                                                    thread_name_prefix='token-rate')
            executor = self._executor
        executor.submit(self._work, dict(timing))
        return True

    def _work(self, timing):
        try:
            self.record_timing(timing)
        except Exception:
            import traceback
            traceback.print_exc()

    def rates(self, n=None):
        """The last `n` rates (all when None), oldest first: a copy, safe on any thread."""
        with self._lock:
            self._load()
            return list(self._rates if n is None else self._rates[-n:] if n > 0 else [])

    def wait(self):
        """Block until the queued writes are done (tests, and exit)."""
        with self._lock:
            executor = self._executor
        if executor is not None:
            executor.submit(lambda: None).result()

    def close(self):
        with self._lock:
            executor, self._executor = self._executor, None
        if executor is not None:
            executor.shutdown(wait=True)


_default = None
_default_lock = threading.Lock()


def default():
    """The app's one TokenRateStore (the user data dir's token-rate.bin)."""
    global _default
    with _default_lock:
        if _default is None:
            from whisperwriter import app_paths
            _default = TokenRateStore(app_paths.token_rate_path())
        return _default
