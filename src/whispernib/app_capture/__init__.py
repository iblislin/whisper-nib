# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What captures the sound of one program (#376, umbrella #212): `backend()` gives the
`transcripts.live_session.Capture` of this system, None where there is none. The block on the 「逐字稿」 page,
its setting, the small label and the tray follow it.

Windows has one (`windows.py`, with the helper of tools/app-audio), for as long as SHOWN_ON_WINDOWS says so.
Linux has none yet (PipeWire, #214). In dev mode `--fake-capture` gives an invented one (`fake.py`), on both,
to try the page without any program's sound:

    WhisperNib --dev --fake-capture
"""
import os
import sys

from whispernib import app_paths, simulate

# The one switch: False takes all of it out of the program again. The helper stays in the packages.
SHOWN_ON_WINDOWS = False

FAKE_FLAG = '--fake-capture'
HELPER = ('app-audio', 'app-audio-helper.exe')      # below the install folder (packaging/windows/ci.py stage)


def helper_path():
    """Where the helper lies in an installed program; the file may be missing."""
    return os.path.join(app_paths.install_dir(), *HELPER)


def _fake(argv, environ):
    argv = sys.argv[1:] if argv is None else argv
    return FAKE_FLAG in argv and simulate.dev_mode(argv, environ)


def _on_windows():
    """In an installed program also without the file: the page then says that it is missing. From source only
    when somebody has put it there."""
    return SHOWN_ON_WINDOWS and sys.platform == 'win32' and (
        app_paths.is_frozen() or os.path.isfile(helper_path()))


def available(argv=None, environ=None):
    """Whether `backend` gives one: cheap, for the settings (config_models.detect_capabilities). It does not
    say that this Windows can do it: that takes a process, and is said on the page."""
    return _fake(argv, environ) or _on_windows()


def backend(argv=None, environ=None):
    if _fake(argv, environ):
        from whispernib.app_capture.fake import FakeCapture
        return FakeCapture()
    if _on_windows():
        from whispernib.app_capture.windows import WindowsCapture
        return WindowsCapture()
    return None
