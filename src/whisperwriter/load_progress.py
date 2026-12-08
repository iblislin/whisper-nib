# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Where the first model load is, for the tray tooltip and the status page (#51).

The load has four stages. Only the one that really is a read of a file has a true percentage:

    read    reading the model file (pre-read into the OS cache, see `preread_model`)  0..100 %
    start   starting the engine: whisper-server's process start and GPU detection
    gpu     initialising the GPU and allocating buffers (whisper-server's own log)
    warmup  the prompt probe: a whisper-server request, only when the model file's vocabulary
            cannot be read (#49); the prompt token count is otherwise computed locally and
            this stage never appears. About 1.5 s on a GPU, ~46 s on a CPU.

In time the pre-read comes first: it has to finish before the engine opens the file, so that the
engine reads from the OS cache. No total percentage is invented across the stages.

Nothing here touches Qt. A `LoadProgress` is handed the function that delivers a change (main.py
queues it onto the GUI thread through `guiJob`), and the code that builds the engine reaches it
through a thread-local "current reporter" that only the loader thread sets, so a build that is not
a first load (a rebuild, a test, the evalset) reports nothing and pre-reads nothing.
"""
import contextlib
import os
import re
import threading

from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate

STAGE_READ = 'read'
STAGE_START = 'start'
STAGE_GPU = 'gpu'
STAGE_WARMUP = 'warmup'
# A stage only ever moves forward in this order (a restart of the server for another flag must
# not send the tooltip back).
_ORDER = {STAGE_READ: 0, STAGE_START: 1, STAGE_GPU: 2, STAGE_WARMUP: 3}

CHUNK_BYTES = 8 * 1024 * 1024

# English source texts, context 'main' like the tray's tooltip words.
STAGE_TEXTS = {
    STAGE_READ: QT_TRANSLATE_NOOP('main', 'Loading the model: reading the file {percent}%'),
    STAGE_START: QT_TRANSLATE_NOOP('main', 'Loading the model: starting the engine'),
    STAGE_GPU: QT_TRANSLATE_NOOP('main', 'Loading the model: initializing the GPU'),
    STAGE_WARMUP: QT_TRANSLATE_NOOP(
        'main', 'Loading the model: getting ready (the first time takes longer)'),
}

# whisper-server's own log line that says the model is in memory and the GPU is being set up
# ("using Vulkan0 backend"; printed after the weights are read, whispercpp_backend.py).
_GPU_LINE = re.compile(r'whisper_backend_init_gpu: using .* backend')


def stage_text(stage, percent=None):
    """The words for a stage in the interface language; the read stage carries its percent."""
    source = STAGE_TEXTS.get(stage)
    if source is None:
        return ''
    return translate('main', source).format(percent=int(percent or 0))


def stage_for_line(line):
    """The stage a whisper-server log line announces, or None when it says nothing about one."""
    return STAGE_GPU if _GPU_LINE.search(line) else None


def _files_of(path):
    """[(file, size)] a model at `path` consists of: the file itself, or (a CTranslate2 model
    directory) the files directly inside it. Raises OSError when there is nothing to read."""
    if os.path.isdir(path):
        names = sorted(os.listdir(path))
        files = [os.path.join(path, name) for name in names]
        files = [f for f in files if os.path.isfile(f)]
    else:
        files = [path]
    return [(f, os.path.getsize(f)) for f in files]


def preread_model(path, on_percent, chunk=CHUNK_BYTES, cancelled=None):
    """
    Read `path` in `chunk`-byte pieces and drop them, so the OS file cache holds the model when
    the engine opens it. `on_percent(p)` is called with whole percents that never go down and
    end at 100; a file already in the cache simply goes through quickly.

    Returns True when the whole model was read. Any OSError (missing file, permission, a
    directory with nothing in it) ends the pre-read quietly with False: it is an optimisation
    that must never stop the engine from being built. `cancelled()` true stops it early (False).
    """
    try:
        files = _files_of(path)
        total = sum(size for _file, size in files)
        done, last = 0, -1
        if total <= 0:
            on_percent(100)
            return True
        for file, _size in files:
            with open(file, 'rb', buffering=0) as handle:
                if last < 0:
                    last = 0
                    on_percent(0)
                while True:
                    if cancelled is not None and cancelled():
                        return False
                    data = handle.read(chunk)
                    if not data:
                        break
                    done += len(data)
                    percent = min(100, done * 100 // total)
                    if percent > last:
                        last = percent
                        on_percent(percent)
        if last < 100:
            on_percent(100)
        return True
    except OSError:
        return False


class LoadProgress:
    """
    The state of one load: the stage and, in the read stage, the percent.

    `deliver(stage, percent)` is called, in order, whenever what is shown changes (percent is
    None outside the read stage); it may be called from any thread and must be quick. A stage
    never moves back, a percent never goes down.
    """

    def __init__(self, deliver, cancelled=None):
        self._deliver = deliver
        self.cancelled = cancelled
        self._lock = threading.Lock()
        self.stage = None
        self.percent = None

    def stage_is(self, stage, percent=None):
        """Move to `stage` (a later one, or the same with a larger percent); anything else is
        ignored."""
        percent = int(percent) if percent is not None and stage == STAGE_READ else None
        with self._lock:
            if self.stage is not None:
                if _ORDER[stage] < _ORDER[self.stage]:
                    return
                if stage == self.stage and (percent is None or self.percent is None
                                            or percent <= self.percent):
                    return
            self.stage, self.percent = stage, percent
            try:
                self._deliver(stage, percent)
            except Exception:  # noqa: BLE001 -- a display problem must not stop the load
                pass

    def line(self, text):
        """A line of whisper-server's log: moves to the stage it announces, if any."""
        stage = stage_for_line(text)
        if stage is not None:
            self.stage_is(stage)


_local = threading.local()


def current():
    """The reporter of the load running on THIS thread, or None."""
    return getattr(_local, 'reporter', None)


@contextlib.contextmanager
def reporting(reporter):
    """Make `reporter` the current one on this thread for the length of the block."""
    previous = current()
    _local.reporter = reporter
    try:
        yield reporter
    finally:
        _local.reporter = previous


def report(stage):
    """Tell the current reporter, if there is one, that `stage` has begun."""
    reporter = current()
    if reporter is not None:
        reporter.stage_is(stage)


def preread(path):
    """Pre-read the model at `path` for the current reporter, showing the percentage; nothing
    at all when no load is being reported or there is no path. True when it read the model."""
    reporter = current()
    if reporter is None or not path:
        return False
    return preread_model(path, lambda p: reporter.stage_is(STAGE_READ, p),
                         cancelled=reporter.cancelled)
