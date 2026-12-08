# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A helper for the tests of #52 (Qt objects touched from non-GUI threads).

`GuiThreadGuard` watches the Qt entry points a test names (notify, the tray's show_message /
set_status, the REC label's show_notice / updateStatus, the recorder's start) and writes down on
which thread each was called. A call off the GUI thread is a `violation` the test can assert on
afterwards, which an exception raised in a key listener's thread could not be: that thread
swallows it. The production check (gui_thread.assert_gui_thread) is switched on at the same
time, so the entry points that carry it also record into gui_thread.violations.
"""
import threading
from unittest import mock

from whisperwriter import gui_thread


class GuiThreadGuard:
    def __init__(self, testcase):
        self.calls = []                 # (name, thread name, on the GUI thread)
        self.violations = []            # the calls that were not on the GUI thread
        was_strict = gui_thread.strict
        gui_thread.strict = True
        del gui_thread.violations[:]
        testcase.addCleanup(setattr, gui_thread, 'strict', was_strict)
        testcase.addCleanup(lambda: gui_thread.violations.clear())
        self._testcase = testcase

    def _record(self, name):
        on_gui = gui_thread.is_gui_thread()
        entry = (name, threading.current_thread().name, on_gui)
        self.calls.append(entry)
        if not on_gui:
            self.violations.append(entry)

    def watch(self, owner, name, label=None):
        """Wrap `owner.name` (a class or an instance attribute) so that every call is recorded
        and then runs the original. Returns the label the calls are recorded under."""
        label = label or f'{getattr(owner, "__name__", type(owner).__name__)}.{name}'
        original = getattr(owner, name)

        def wrapper(*args, **kwargs):
            self._record(label)
            return original(*args, **kwargs)

        patcher = mock.patch.object(owner, name, wrapper)
        patcher.start()
        self._testcase.addCleanup(patcher.stop)
        return label

    def called(self, label):
        return [c for c in self.calls if c[0] == label]

    def assert_clean(self, testcase):
        testcase.assertEqual(self.violations, [])
        testcase.assertEqual(gui_thread.violations, [])
