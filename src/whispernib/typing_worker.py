# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
An order-preserving worker for the per-result work that must not run on the GUI thread
(rc.6 item 17).

Typing a result costs one key press and `writing_key_press_delay` per character (a second for
200 characters at the default 5 ms, several on Windows, where `time.sleep(0.005)` sleeps about
15 ms), and the clipboard method waits for the target window. In continuous mode that ran in
the `resultSignal` slot on the GUI thread, so the REC label's waveform froze for as long as a
result took to type. `OrderedWorker` runs submitted jobs one at a time, in submission order,
on one daemon thread, so results still reach the application in the order they were spoken.
"""
import collections
import threading
import traceback


class OrderedWorker:
    """Runs `submit()`ted callables one after another on a single background thread."""

    def __init__(self, name='worker', on_error=None):
        """`on_error(exception)`, when given, is called on the worker's thread for every job that
        raised, after the traceback went to stderr (0.3.0 #69: main.py reports a failed paste
        to the error log with it). A handler that raises is reported and ignored."""
        self._name = name
        self._on_error = on_error
        self._jobs = collections.deque()    # those that wait, (work, args, kwargs)
        self._idle = threading.Condition()  # for everything here but the start of the thread
        self._pending = 0                 # submitted and not yet finished
        self._running = None              # the job that the thread has taken, (work, args)
        self._closed = False
        self._no_more = False             # keep_only() was called
        self._thread = None
        self._start_lock = threading.Lock()

    def submit(self, work, *args, **kwargs):
        """Queue `work(*args, **kwargs)`; returns at once. A job that raises is reported to
        stderr and the next one still runs."""
        with self._idle:
            if self._closed or self._no_more:
                return
            self._pending += 1
            self._jobs.append((work, args, kwargs))
            self._idle.notify_all()
        with self._start_lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, daemon=True, name=self._name)
                self._thread.start()

    def drain(self, timeout=None):
        """Wait until every submitted job has finished; True when they have, False on timeout."""
        with self._idle:
            return self._idle.wait_for(lambda: self._pending == 0, timeout)

    def keep_only(self, wanted, run):
        """The program ends (#496): take no new job, and of those that still wait keep the ones for which
        `wanted(work, args)` is true. They run in their order as `run(work, *args, **kwargs)`. How many."""
        with self._idle:        # the lock under which the thread takes a job: each is taken, or looked at here
            self._no_more = True
            kept = [(run, (work, *args), kwargs) for work, args, kwargs in self._jobs if wanted(work, args)]
            self._pending -= len(self._jobs) - len(kept)
            self._jobs.clear()
            self._jobs.extend(kept)
            self._idle.notify_all()
        return len(kept)

    def running(self):
        """The job that the thread has taken and not finished, as `(work, args)`, or None. Asked after
        keep_only(), each job was either among those that waited there, or is this one, or is over."""
        with self._idle:
            return self._running

    def close(self):
        """Drop what is still queued and let the thread end after the job it is running (a
        job in progress cannot be interrupted). Does not wait."""
        with self._idle:
            self._closed = True
            self._pending -= len(self._jobs)
            self._jobs.clear()
            self._idle.notify_all()

    def _report(self, error):
        if self._on_error is None:
            return
        try:
            self._on_error(error)
        except Exception:
            traceback.print_exc()

    def _run(self):
        while True:
            with self._idle:
                self._idle.wait_for(lambda: self._jobs or self._closed)
                if self._closed:
                    return
                work, args, kwargs = self._jobs.popleft()
                self._running = (work, args)
            try:
                work(*args, **kwargs)
            except Exception as error:
                traceback.print_exc()
                self._report(error)
            finally:
                with self._idle:
                    self._running = None
                    self._pending -= 1
                    self._idle.notify_all()
