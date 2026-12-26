# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""For tests that start main.WhisperWriterApp: what waits for a quiet moment (#409) comes at once."""
from unittest import mock

from whisperwriter import idle_queue, update_blockers


def no_waiting(case):
    """Until the end of `case`: no quiet time, and no invented window that says it is in the middle of
    something."""
    for patcher in (mock.patch.object(idle_queue, 'QUIET_S', 0.0),
                    mock.patch.object(update_blockers, 'find', lambda _app: [])):
        patcher.start()
        case.addCleanup(patcher.stop)
