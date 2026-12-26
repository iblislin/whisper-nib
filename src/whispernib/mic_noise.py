# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tells the user when the microphone puts a regular clicking noise into every take (#150).

The detector is `mic_clicks.analyse`; this module decides what its answers mean over several takes
and keeps the state the 「診斷」 page shows:

- a take is CHECKED noisy, CHECKED clean, or NOT CHECKED (shorter than `mic_clicks.MIN_SECONDS`);
- a "take" is one dictation of a one-take recorder or one segment of a continuous session;
- `TAKES_NEEDED` checked noisy takes in a row raise the warning, once; a checked clean take ends
  the episode, and a later episode may warn again; a take that is not checked changes nothing;
- the state is in memory only: nothing is stored, nothing is sent, and a restart starts afresh.

`MicNoiseWatch.submit()` only queues the take: the analysis runs on the watch's own thread, so it
can neither delay a dictation nor reach it. A one-take recorder's call is queued behind its paste
on the typing worker (main.py); a continuous session's segments are queued as they are cut, and
`WarningGate` keeps the warning back until the session's text has been delivered. An error in the
analysis is logged once and then ignored; it is never shown to the user as a failure of their
dictation.

`on_warning(takes_in_a_row)` is called on the watch's thread: it must hand what it shows to the GUI
thread itself (main.py `_run_on_gui`).
"""
import logging
import threading

from whisperwriter import mic_clicks
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.typing_worker import OrderedWorker

LOGGER = logging.getLogger('whisperwriter.mic_noise')

TAKES_NEEDED = 3

# The notification (zh_TW in translations/whisperwriter_zh_TW.ts).
WARNING_TITLE = QT_TRANSLATE_NOOP('mic_noise', 'The microphone has a regular noise')
WARNING_TEXT = QT_TRANSLATE_NOOP(
    'mic_noise',
    'The last few recordings all have a regular clicking noise, which may hurt recognition. '
    'Unplug the microphone and plug it in again.')


class MicNoiseWatch:
    def __init__(self, on_warning=None, analyse=mic_clicks.analyse):
        self._on_warning = on_warning
        self._analyse = analyse
        self._lock = threading.Lock()
        self._checked = False       # has any take been checked since the program started
        self._run = 0               # checked noisy takes in a row
        self._warned = False        # the warning of this episode was raised
        self._logged_error = False
        self._worker = OrderedWorker('mic-noise')

    def submit(self, samples, sample_rate):
        """Queue one take (int16 samples) for checking; returns at once. Never raises."""
        try:
            self._worker.submit(self._check, samples, sample_rate)
        except Exception:
            self._log_error()

    def wait(self):
        """Block until the queued takes are checked (tests, and exit)."""
        self._worker.drain()

    def close(self):
        self._worker.close()

    def snapshot(self):
        """{'checked': whether a take was ever checked, 'run': checked noisy takes in a row,
        'noisy': whether the episode is on (the warning's condition holds)}."""
        with self._lock:
            return {'checked': self._checked, 'run': self._run,
                    'noisy': self._run >= TAKES_NEEDED}

    # -- the worker's side ----------------------------------------------------------------
    def _check(self, samples, sample_rate):
        try:
            report = self._analyse(samples, sample_rate)
            if report is not None:
                self._note(report.noisy)
        except Exception:
            self._log_error()

    def _note(self, noisy):
        """One checked take's verdict."""
        with self._lock:
            self._checked = True
            if not noisy:
                self._run, self._warned = 0, False      # the episode, if any, is over
                return
            self._run += 1
            raise_it = self._run >= TAKES_NEEDED and not self._warned
            if raise_it:
                self._warned = True
            run = self._run
        if raise_it and self._on_warning is not None:
            self._on_warning(run)

    def _log_error(self):
        if self._logged_error:
            return
        self._logged_error = True
        LOGGER.exception('the microphone noise check failed; it is not shown to the user '
                         'and this is logged once')


class WarningGate:
    """Holds the warning back while a continuous session is open (#150).

    A session pastes all its text once, when it ends. The warning may be raised while it is still
    going (the segments are checked as they are cut), but `show()` is only called once every open
    session is over and its text has been delivered (or it was cancelled, or had none), however
    the two came in time. Takes of the one-take recorders open no session, so their warning is
    shown at once: those are checked behind their paste already. Thread-safe; `show()` is called
    on the thread that closed the last session or raised the warning, outside the lock, and
    must hand what it shows to the GUI thread itself."""

    def __init__(self, show):
        self._show = show
        self._lock = threading.Lock()
        self._open = 0              # sessions begun and not yet over
        self._pending = False       # a warning was raised and not yet shown

    def session_started(self):
        with self._lock:
            self._open += 1

    def session_over(self):
        with self._lock:
            self._open = max(0, self._open - 1)
        self._flush()

    def warn(self, takes_in_a_row=None):
        """The watch's `on_warning`."""
        with self._lock:
            self._pending = True
        self._flush()

    def _flush(self):
        with self._lock:
            go = self._pending and not self._open
            if go:
                self._pending = False
        if go:
            self._show()


_current = None


def set_current(watch):
    """The program's one watch, for the 「診斷」 page (`snapshot()`); None when there is none (a
    guest run)."""
    global _current
    _current = watch


def snapshot():
    """`MicNoiseWatch.snapshot()` of the program's watch; nothing checked when there is none."""
    watch = _current
    return watch.snapshot() if watch is not None else {'checked': False, 'run': 0, 'noisy': False}


def describe(shot):
    """The 「診斷」 page's line for the microphone noise."""
    if not shot.get('checked'):
        return translate('diagnostics', 'No recording checked yet')
    run = shot.get('run', 0)
    if not run:
        return translate('diagnostics', 'No regular noise')
    if not shot.get('noisy'):       # one or two takes: not yet a warning, so no advice yet
        return translate('diagnostics', 'Regular clicking noise, recordings in a row: {n}').format(n=run)
    return translate(
        'diagnostics', 'Regular clicking noise, recordings in a row: {n}. Unplug the microphone '
        'and plug it in again.').format(n=shot['run'])
