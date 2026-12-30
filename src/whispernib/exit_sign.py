# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
"Exit" waits for a long correction to reach its window, up to about 10 s, and says so once it has waited
AFTER_S (#528).

The GUI thread sleeps in that wait (input_simulation.X11Route.wait_at_the_end), so no window of ours can be
painted: the sentence is a notification of the desktop, sent by a program of its own (early_notice's
`gdbus` or `notify-send`). It takes no keyboard focus and nothing here waits for it. Linux only: the long
wait is X11's alone.

close() takes it away when the desktop has told its number (gdbus); it expires with the limit of the wait
in any case, so it does not stay when the process is gone first.
"""
import logging
import sys
import time

from whispernib import early_notice, sigterm

AFTER_S = 2.0

_log = logging.getLogger(__name__)


def _backend():
    return early_notice.LinuxBackend.detect() if sys.platform.startswith('linux') else None


class ExitSign:
    """One wait of the end: `begun` (time.monotonic) and `limit_s`, how long it can take."""

    def __init__(self, text, begun, limit_s):
        self.text, self.begun, self.limit_s = text, begun, limit_s
        self._looked = False
        self._shown = None      # the backend that was asked to show it

    def watch(self, done):
        """`done`, for the wait to ask: the same answer, and the sign when it is "no" for too long."""
        def asked():
            answer = done()
            if not answer:
                self._quietly(self._tick)
            return answer
        return asked

    def close(self):
        if self._shown is not None:
            self._quietly(self._shown.close)
            self._shown = None

    def _tick(self):
        now = time.monotonic()
        if self._shown is not None:
            self._shown.poll(now)       # (reads the number that close() needs)
            return
        # at a SIGTERM the time is short and nobody reads it
        if self._looked or now - self.begun < AFTER_S or sigterm.received():
            return
        self._looked = True
        backend = _backend()
        if backend is not None:
            # no picture: awesome draws the logo at its full 256 px, a box as large as a window
            backend.icon = ''
            backend.expire_ms = max(1000, int((self.begun + self.limit_s - now) * 1000))
            backend.show(early_notice.APP_NAME, self.text)
            backend.poll(now)
            self._shown = backend

    @staticmethod
    def _quietly(call):
        """The end of the program goes on whatever comes of the sign."""
        try:
            call()
        except Exception as error:      # noqa: BLE001
            _log.warning('the sign at Exit could not be shown or removed (%s)', type(error).__name__)
