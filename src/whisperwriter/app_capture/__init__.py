# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What captures the sound of one program (#376, umbrella #212): `backend()` gives the
`transcripts.live_session.Capture` of this system, None where there is none.

No system has one yet: Linux (PipeWire, #214) and Windows (the helper, #213) come here. In dev mode
`--fake-capture` gives an invented one (`fake.py`), to try the page without any program's sound:

    WhisperNib --dev --fake-capture
"""
import sys

from whisperwriter import simulate

FAKE_FLAG = '--fake-capture'


def available(argv=None, environ=None):
    """Whether `backend` gives one: cheap, for the settings (config_models.detect_capabilities)."""
    argv = sys.argv[1:] if argv is None else argv
    return FAKE_FLAG in argv and simulate.dev_mode(argv, environ)


def backend(argv=None, environ=None):
    if available(argv, environ):
        from whisperwriter.app_capture.fake import FakeCapture
        return FakeCapture()
    return None
