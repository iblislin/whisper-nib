# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Count the problems PortAudio reports to the input callback (rc.6 item 17).

Every block the microphone stream delivers carries a `status` (`sounddevice.CallbackFlags`);
`input_overflow` means the callback did not collect the audio in time and the driver dropped
some. Until rc.5 that was one `console_print` line, which a windowed build never shows, so a
dropped block was invisible. Now each one is

- counted, per flag, for the whole run (`snapshot()`, shown on the 「診斷」 page);
- written to `<log folder>/audio-input.log` (the folder 「開啟記錄資料夾」 opens), the first
  `LOG_EVERY_UNTIL` events one line each and then every `LOG_EVERY`-th with the running total,
  so a device that overflows on every block cannot flood the disk;
- still printed to the console when `print_to_terminal` is on (the rc.5 line, same rate limit).

`note_callback()` runs on PortAudio's thread: a clean block costs one lock and an increment;
only a block with a flag builds a log record, and the file is written by a listener thread
(`logging.handlers.QueueListener`), never by the audio thread.
"""
import logging
import logging.handlers
import os
import queue
import threading
import time

from whisperwriter import app_paths
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.utils import ConfigManager

LOG_FILE = 'audio-input.log'
LOG_EVERY_UNTIL = 20           # events 1..20 are logged one by one
LOG_EVERY = 50                 # after that, every 50th
LOG_MAX_BYTES = 512 * 1024
LOG_BACKUPS = 2

# CallbackFlags attribute -> the name shown to the user (translated on the 「診斷」 page)
FLAG_NAMES = {
    'input_overflow': QT_TRANSLATE_NOOP('diagnostics', 'input overflow'),
    'input_underflow': QT_TRANSLATE_NOOP('diagnostics', 'input underflow'),
    'output_overflow': QT_TRANSLATE_NOOP('diagnostics', 'output overflow'),
    'output_underflow': QT_TRANSLATE_NOOP('diagnostics', 'output underflow'),
    'priming_output': QT_TRANSLATE_NOOP('diagnostics', 'priming output'),
    'other': QT_TRANSLATE_NOOP('diagnostics', 'other status'),
}

_lock = threading.Lock()
_callbacks = 0
_counts = {name: 0 for name in FLAG_NAMES}
_events = 0                    # blocks that carried at least one flag
_last_event = None             # time.time() of the latest one

_logger = logging.getLogger('whisperwriter.audio')
_logger.setLevel(logging.INFO)
_logger.propagate = False
_listener = None
_listener_lock = threading.Lock()


class _LogFileHandler(logging.handlers.RotatingFileHandler):
    """The log file in the configured log folder, created on the first event only."""

    def __init__(self):
        super().__init__(os.path.join(app_paths.log_dir(), LOG_FILE), maxBytes=LOG_MAX_BYTES,
                         backupCount=LOG_BACKUPS, encoding='utf-8', delay=True)

    def _open(self):
        os.makedirs(os.path.dirname(self.baseFilename), exist_ok=True)
        return super()._open()


def log_path():
    """Where the audio-input log goes now (follows misc.log_dir)."""
    return os.path.join(app_paths.log_dir(), LOG_FILE)


def _ensure_listener():
    global _listener
    with _listener_lock:
        if _listener is None:
            sink = queue.SimpleQueue()
            for old in list(_logger.handlers):
                _logger.removeHandler(old)
            _logger.addHandler(logging.handlers.QueueHandler(sink))
            file_handler = _LogFileHandler()
            file_handler.setFormatter(logging.Formatter('%(asctime)s %(message)s'))
            _listener = logging.handlers.QueueListener(sink, file_handler)
            _listener.start()


def flush():
    """Write everything queued and close the file (tests, and a clean shutdown). The next
    event starts a new listener, so the file follows a changed log folder."""
    global _listener
    with _listener_lock:
        listener, _listener = _listener, None
    if listener is not None:
        listener.stop()
        for handler in listener.handlers:
            handler.close()


def reset():
    """Zero the counters (tests)."""
    global _callbacks, _events, _last_event
    with _lock:
        _callbacks = 0
        _events = 0
        _last_event = None
        for name in _counts:
            _counts[name] = 0


def note_callback(status):
    """Account for one audio block's `status` (a CallbackFlags, or None / falsy when clean).

    Called on PortAudio's thread for every block: keep it cheap.
    """
    global _callbacks, _events, _last_event
    if not status:
        with _lock:
            _callbacks += 1
        return
    names = [name for name in FLAG_NAMES if name != 'other' and getattr(status, name, False)]
    with _lock:
        _callbacks += 1
        _events += 1
        _last_event = time.time()
        for name in names or ['other']:
            _counts[name] += 1
        events, callbacks = _events, _callbacks
    if events <= LOG_EVERY_UNTIL or events % LOG_EVERY == 0:
        ConfigManager.console_print(f'Audio callback status: {status}')   # the rc.5 line
        _ensure_listener()
        _logger.warning('Audio callback status: %s (event %d, block %d)',
                        status, events, callbacks)


def snapshot():
    """{'callbacks': blocks seen, 'events': blocks with a flag, 'last': time or None,
    <flag name>: count ...} for the 「診斷」 page."""
    with _lock:
        shot = dict(_counts)
        shot.update(callbacks=_callbacks, events=_events, last=_last_event)
    return shot


def describe(shot):
    """The one line the 「診斷」 page shows: the counts, or that nothing went wrong."""
    blocks = shot.get('callbacks', 0)
    problems = [(name, shot.get(name, 0)) for name in FLAG_NAMES if shot.get(name, 0)]
    if not problems:
        return translate('diagnostics', 'No problem reported ({blocks} blocks received)').format(
            blocks=blocks)
    separator = translate('diagnostics', ', ', 'list separator')
    counts = separator.join(f'{translate("diagnostics", FLAG_NAMES[name])} × {count}'
                            for name, count in problems)
    return translate('diagnostics', '{counts} ({blocks} blocks received); log: {path}').format(
        counts=counts, blocks=blocks, path=log_path())
