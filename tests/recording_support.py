# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
For tests of what transcribe() leaves in the recordings folder. Since #247 a thread of its own
writes the recording, and the rows that name it may follow a moment after the text; that hand-over
has its own tests (test_kept_recordings.py). A test of the CONTENT of the files calls
`write_before_returning(self)` in setUp: `transcription.transcribe` then returns when all is written.
"""
import functools
from unittest import mock

from whisperwriter import transcription

WRITE_LIMIT_S = 20


def write_before_returning(test):
    real = transcription.transcribe

    @functools.wraps(real)
    def transcribe(*args, **kwargs):
        try:
            return real(*args, **kwargs)
        finally:
            test.assertTrue(transcription.finish_recordings(WRITE_LIMIT_S), 'the recording was not written')
    patcher = mock.patch.object(transcription, 'transcribe', transcribe)
    patcher.start()
    test.addCleanup(patcher.stop)
