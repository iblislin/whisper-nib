# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Routing of the application's log records to stdout, which is the application log (#88).

Until #88 nothing configured the `logging` module, so an INFO record was dropped: Python's
last-resort handler prints only WARNING and above. The installed build's stdout is
`whispernib.log` (app_paths.prepare_frozen_environment), so configure() sends the app's own
INFO records there, and leaves the root logger at WARNING so that libraries such as httpx do
not flood the log.
"""
import logging
import sys

# Every logger the application creates, by the name it is given to logging.getLogger. A
# module that uses __name__ is listed by its dotted name. tests/test_app_logging.py scans
# src/whispernib for those calls and fails when one is missing here. 'whispernib.audio'
# is not listed: audio_stats gives it its own file handler and propagate = False.
APP_LOGGERS = (
    'app_window',
    'rec_indicator',
    'icons',
    'streaming_partials',
    'whisper_stream',
    'result_thread',               # #208: how long a take's text took, never the text
    'capture',                     # #247: the microphone refused its own rate
    'label_stats',
    'correction_panel',            # #373: how long a label took to write, never its text
    'pause_watch',                 # #332: a page's name, a length and a time
    'pace_watch',                  # #407: a movement's name (from the source) and numbers
    'dictionary_page',             # #224: the type of an error, never a word of the user
    'personal_dictionary',         # #507: that the file cannot be read, never a word of it
    'whispernib.ui.transcript_box',
    # #48: these log only exception type names and states, never a key, code or token.
    'whispernib.app_sign_in',
    'whispernib.credentials',
    'whispernib.key_health',
    'whispernib.mic_noise',     # #150: one traceback, once
    'whispernib.server_details',    # #383: only the type of an error
    'whispernib.elevated_window',   # #159: a file name or a window class, never a title
    'whispernib.run_as_admin',      # #159: the setting turned on or off, how a restart started
    'whispernib.tray',              # #191: each tray activation and its reason
    'whispernib.win_tray_select',   # #191: the click guard installed, each double click kept
    'whispernib.exit_sign',         # #528: the type of an error, never the text that is on its way
)

# The one handler configure() attaches; calling configure() again reuses it.
_handler = None


def configure(stream=None):
    """Send the application's INFO records, and any WARNING of any library, to `stream`.

    `stream` defaults to sys.stdout as it is at the time of the call, so the installed build's
    redirected stdout is used. Returns the handler, or None when there is no stream at all (a
    windowed build without stdout). Idempotent: a second call adds no handler, it points the
    existing one at the stream it was given."""
    global _handler
    root = logging.getLogger()
    root.setLevel(logging.WARNING)
    for name in APP_LOGGERS:
        logging.getLogger(name).setLevel(logging.INFO)
    if stream is None:
        stream = sys.stdout
    if stream is None:
        return None
    if _handler is None:
        _handler = logging.StreamHandler(stream)
        _handler.setFormatter(logging.Formatter('%(message)s'))
    else:
        _handler.setStream(stream)
    if _handler not in root.handlers:
        root.addHandler(_handler)
    return _handler
