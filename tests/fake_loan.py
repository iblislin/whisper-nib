# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""For tests of the order of a paste's steps in a Wayland session (#267): the text that is lent, and a thread
that does its work in its place."""
import threading
from types import SimpleNamespace


class FakeLoan:
    """Read long ago, or with `read` False not at all, and the wait for it is over; `is_ours` False: somebody
    has copied something else."""
    key_at = asked_at = -100
    over, is_ours, read, followed = False, True, True, False

    def key_is_next(self):
        pass

    def was_read(self):
        return self.read

    def first_read(self):
        return self.key_at if self.read else None

    def ours(self):
        return self.is_ours


class AtOnce:
    def __init__(self, target, args=(), **_named):
        self.start = lambda: target(*args)

    def join(self, _timeout=None):
        pass

    def is_alive(self):
        return False


# in place of input_simulation's `threading`
no_threads = SimpleNamespace(Thread=AtOnce, current_thread=threading.current_thread,
                             main_thread=threading.main_thread, Lock=threading.Lock)
