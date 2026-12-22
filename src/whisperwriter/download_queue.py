# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
One queue of model downloads (#246), shared by the whisper.cpp list, the CT2 list and the preview
files: they come over one line, so one runs at a time and the others wait their turn, in the order
they were asked for. Nothing is kept over a restart.

An item is (owner, key) with a `start` callable; the owner (a model controller) calls `done` when
its download has ended, however it ended, and the next one starts. GUI thread only.
"""


class DownloadQueue:
    def __init__(self):
        self._running = None        # (owner, key)
        self._waiting = []          # [((owner, key), start)], the next one first
        self._closed = False

    def add(self, owner, key, start):
        """Run `start()` now, or when the items before this one are done. False once closed; an
        item that already runs or waits is not added again."""
        if self._closed:
            return False
        item = (owner, key)
        if item == self._running or self.waiting(owner, key):
            return True
        if self._running is None:
            self._run(item, start)
        else:
            self._waiting.append((item, start))
        return True

    def waiting(self, owner, key):
        return any(item == (owner, key) for item, _start in self._waiting)

    def remove(self, owner, key):
        """Take a waiting item out; False when it was not waiting."""
        kept = [(item, start) for item, start in self._waiting if item != (owner, key)]
        removed = len(kept) != len(self._waiting)
        self._waiting = kept
        return removed

    def done(self, owner, key):
        """The running item ended (done, failed or cancelled): start the next."""
        if self._running != (owner, key):
            return
        self._running = None
        if self._waiting and not self._closed:
            self._run(*self._waiting.pop(0))

    def close(self):
        """The program is quitting: nothing more starts."""
        self._closed = True
        self._waiting.clear()

    def _run(self, item, start):
        self._running = item
        try:
            start()
        except Exception as error:      # noqa: BLE001 -- one item never blocks the ones behind it
            print(f'models: could not start the download of {item[1]}: {error!r}')
            self.done(*item)
