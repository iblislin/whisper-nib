# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
An updater's controller reports after its test has ended: forced, with no stall (#135). It stopped a
shard for 300 s in an "Update failed" window that opened in another test (2026-12-23).

    python tests/fixtures/late_controller_probe.py [--no-cleanup]

Three tests in one process:
1. test_updater's failed launch, whose wait gives up while the worker is about to ask for the release;
2. one that turns the event loop until the worker has its answer and calls the start of the installer,
   and then lets the worker end without another turn;
3. test_updater's exit_now test, whose event loop delivers what the worker reported.

`--no-cleanup` takes away what tests/updater_support.py does, as it was then. One line of JSON: the
workers that test 2 found, and the tests that failed, each with its text. A process
that hangs ends after LIMIT_S with status 1 and the stacks.
"""
import faulthandler
import json
import os
import sys
import threading
import time
import unittest
from unittest import mock

TESTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, TESTS)
import sandboxed  # noqa: E402,F401

import test_updater  # noqa: E402
import updater_support  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from whisperwriter import update_ui, updater  # noqa: E402

LIMIT_S = 60
FIRST = 'test_a_failed_launch_after_the_release_says_why_and_quits'
LAST = 'test_the_tray_ends_through_exit_now_when_given'

assert_within, ask = test_updater.assert_within, update_ui.Handover.__call__
begins, goes_on = threading.Event(), threading.Event()
late = []


def asks_when_the_loop_stands(handover):
    begins.set()
    goes_on.wait(LIMIT_S)
    return ask(handover)


def gives_up(test, condition, what, **more):
    if FIRST in test.id():
        assert_within(test, begins.is_set, 'the worker')
        goes_on.set()
        test.fail('FORCED: the wait gave up')
    assert_within(test, condition, what, **more)


class Middle(unittest.TestCase):
    def test_turns_the_loop(self):
        late.extend(t for t in threading.enumerate() if isinstance(t, updater.Worker))
        launched, launch = threading.Event(), updater.launch_installer
        # Without it the worker can end between the look at `launched` and the next turn, which then delivers here.
        loop_stands = threading.Event()

        def starts(*args, **kwargs):
            launched.set()
            loop_stands.wait(LIMIT_S)
            return launch(*args, **kwargs)
        with mock.patch.object(updater, 'launch_installer', starts):
            ends = time.monotonic() + 20
            while late and not launched.is_set() and time.monotonic() < ends:
                QTest.qWait(1)
            loop_stands.set()
            for worker in late:
                worker.join(20)


if __name__ == '__main__':
    faulthandler.dump_traceback_later(LIMIT_S, exit=True)
    update_ui.Handover.__call__ = asks_when_the_loop_stands
    test_updater.assert_within = gives_up
    if '--no-cleanup' in sys.argv:
        updater_support.end_worker = lambda _ctl: None
        test_updater.end_controller = lambda _ctl: None
    suite = unittest.TestSuite([test_updater.Controller(FIRST), Middle('test_turns_the_loop'),
                                test_updater.Controller(LAST)])
    result = unittest.TextTestRunner().run(suite)
    print(json.dumps({'late': len(late), 'failed': {
        test.id().split('.')[-1]: text for test, text in result.failures + result.errors}}))
