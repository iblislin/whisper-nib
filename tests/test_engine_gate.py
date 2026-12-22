# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
engine_gate: the dictation-first lock in front of the local engine (#14, plan Task 5).

Every wait is bounded (TIMEOUT) so a deadlock fails the test instead of hanging the suite.
Ordering is pinned with events and with ``state()`` (a waiter is registered before it blocks),
never with sleeps. The only sleeps are the short NEGATIVE checks ("did NOT enter"), which can
only produce a false pass, never a false failure.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_engine_gate -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import threading
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import engine_gate  # noqa: E402
from whisperwriter.engine_gate import EngineGate  # noqa: E402

TIMEOUT = 5.0
NEGATIVE_S = 0.2
POLL_S = 0.01


def never():
    return False


class GateCase(unittest.TestCase):
    def setUp(self):
        self.gate = EngineGate()
        self.threads = []
        self.order = []
        self._order_lock = threading.Lock()

    def tearDown(self):
        for t in self.threads:
            t.join(TIMEOUT)
            self.assertFalse(t.is_alive(), 'worker thread still alive: deadlock')

    def note(self, what):
        with self._order_lock:
            self.order.append(what)

    def spawn(self, fn):
        t = threading.Thread(target=fn, daemon=True)
        self.threads.append(t)
        t.start()
        return t

    def wait_state(self, pred, what):
        deadline = time.monotonic() + TIMEOUT
        while time.monotonic() < deadline:
            if pred(self.gate.state()):
                return
            time.sleep(0.001)
        self.fail('timed out waiting for: %s (state=%r)' % (what, self.gate.state()))

    # Worker bodies. Each sets `entered` once inside the gate and leaves when `leave` is set.
    def run_dictation(self, name, entered=None, leave=None):
        def body():
            with self.gate.dictation():
                self.note(name)
                if entered:
                    entered.set()
                if leave:
                    self.assertTrue(leave.wait(TIMEOUT))
        return self.spawn(body)

    def run_exclusive(self, name, entered=None, leave=None):
        def body():
            with self.gate.exclusive():
                self.note(name)
                if entered:
                    entered.set()
                if leave:
                    self.assertTrue(leave.wait(TIMEOUT))
        return self.spawn(body)

    def run_transcript(self, name, cancelled=never, entered=None, leave=None, polled=None,
                       result=None):
        def probe():
            if polled is not None:
                polled.set()
            return cancelled()

        def body():
            with self.gate.transcript(probe, poll_s=POLL_S) as ok:
                if result is not None:
                    result.append(ok)
                if ok:
                    self.note(name)
                    if entered:
                        entered.set()
                    if leave:
                        self.assertTrue(leave.wait(TIMEOUT))
        return self.spawn(body)

    def hold_transcript(self):
        """Put a transcript in flight and return the Event that releases it."""
        entered, leave = threading.Event(), threading.Event()
        self.run_transcript('holder', entered=entered, leave=leave)
        self.assertTrue(entered.wait(TIMEOUT))
        self.order.clear()
        return leave


class TestEngineGate(GateCase):
    def test_idle_state(self):
        self.assertEqual(self.gate.state(),
                         {'holder': None, 'waiting_dictation': 0, 'paused_reasons': []})

    def test_process_wide_instance(self):
        self.assertIsInstance(engine_gate.GATE, EngineGate)

    def test_dictation_enters_before_next_transcript(self):
        leave_holder = self.hold_transcript()
        polled = threading.Event()
        done = threading.Event()
        self.run_transcript('next-transcript', polled=polled, entered=done)
        self.assertTrue(polled.wait(TIMEOUT))          # the next sentence is already waiting
        self.run_dictation('dictation')
        self.wait_state(lambda s: s['waiting_dictation'] == 1, 'dictation registered')
        leave_holder.set()
        self.assertTrue(done.wait(TIMEOUT))
        self.assertEqual(self.order, ['dictation', 'next-transcript'])

    def test_transcript_in_flight_is_not_interrupted(self):
        leave_holder = self.hold_transcript()
        entered = threading.Event()
        self.run_dictation('dictation', entered=entered)
        self.wait_state(lambda s: s['waiting_dictation'] == 1, 'dictation registered')
        self.assertEqual(self.gate.state()['holder'], 'transcript')
        self.assertFalse(entered.wait(NEGATIVE_S))     # still waiting while the sentence runs
        self.assertEqual(self.gate.state()['holder'], 'transcript')
        leave_holder.set()
        self.assertTrue(entered.wait(TIMEOUT))
        self.assertEqual(self.order, ['dictation'])

    def test_paused_blocks_transcript_not_dictation(self):
        self.gate.set_paused('dictation', True)
        self.assertEqual(self.gate.state()['paused_reasons'], ['dictation'])
        d_entered = threading.Event()
        self.run_dictation('dictation', entered=d_entered)
        self.assertTrue(d_entered.wait(TIMEOUT))       # the pause never holds dictation back
        t_entered, polled = threading.Event(), threading.Event()
        self.run_transcript('transcript', entered=t_entered, polled=polled)
        self.assertTrue(polled.wait(TIMEOUT))
        self.assertFalse(t_entered.wait(NEGATIVE_S))
        self.gate.set_paused('dictation', False)
        self.assertTrue(t_entered.wait(TIMEOUT))
        self.assertEqual(self.gate.state()['paused_reasons'], [])

    def test_every_pause_reason_must_clear(self):
        self.gate.set_paused('dictation', True)
        self.gate.set_paused('other', True)
        t_entered, polled = threading.Event(), threading.Event()
        self.run_transcript('transcript', entered=t_entered, polled=polled)
        self.assertTrue(polled.wait(TIMEOUT))
        self.gate.set_paused('dictation', False)
        self.assertEqual(self.gate.state()['paused_reasons'], ['other'])
        self.assertFalse(t_entered.wait(NEGATIVE_S))
        self.gate.set_paused('other', False)
        self.assertTrue(t_entered.wait(TIMEOUT))

    def test_pause_does_not_interrupt_a_sentence_in_flight(self):
        leave_holder = self.hold_transcript()
        self.gate.set_paused('dictation', True)
        self.assertEqual(self.gate.state()['holder'], 'transcript')
        leave_holder.set()
        self.wait_state(lambda s: s['holder'] is None, 'holder released')

    def test_cancel_while_waiting_returns_false(self):
        d_entered, d_leave = threading.Event(), threading.Event()
        self.run_dictation('dictation', entered=d_entered, leave=d_leave)
        self.assertTrue(d_entered.wait(TIMEOUT))
        cancel, polled, result = threading.Event(), threading.Event(), []
        t = self.run_transcript('transcript', cancelled=cancel.is_set, polled=polled,
                                result=result)
        self.assertTrue(polled.wait(TIMEOUT))
        self.assertEqual(result, [])                   # still waiting
        cancel.set()
        t.join(TIMEOUT)
        self.assertFalse(t.is_alive())
        self.assertEqual(result, [False])
        self.assertEqual(self.gate.state()['holder'], 'dictation')   # the cancelled waiter took nothing
        d_leave.set()

    def test_cancel_while_paused_returns_false(self):
        self.gate.set_paused('dictation', True)
        cancel, polled, result = threading.Event(), threading.Event(), []
        t = self.run_transcript('transcript', cancelled=cancel.is_set, polled=polled,
                                result=result)
        self.assertTrue(polled.wait(TIMEOUT))
        cancel.set()
        t.join(TIMEOUT)
        self.assertEqual(result, [False])

    def test_exclusive_waits_for_holder(self):
        leave_holder = self.hold_transcript()
        entered = threading.Event()
        self.run_exclusive('rebuild', entered=entered)
        self.wait_state(lambda s: s['waiting_dictation'] == 1, 'rebuild registered')
        self.assertFalse(entered.wait(NEGATIVE_S))
        leave_holder.set()
        self.assertTrue(entered.wait(TIMEOUT))
        self.assertEqual(self.order, ['rebuild'])

    def test_exclusive_waits_for_dictation_holder(self):
        d_entered, d_leave = threading.Event(), threading.Event()
        self.run_dictation('dictation', entered=d_entered, leave=d_leave)
        self.assertTrue(d_entered.wait(TIMEOUT))
        entered = threading.Event()
        self.run_exclusive('rebuild', entered=entered)
        self.wait_state(lambda s: s['waiting_dictation'] == 1, 'rebuild registered')
        self.assertFalse(entered.wait(NEGATIVE_S))
        d_leave.set()
        self.assertTrue(entered.wait(TIMEOUT))
        self.assertEqual(self.order, ['dictation', 'rebuild'])

    def test_exclusive_is_held_exclusively(self):
        entered, leave = threading.Event(), threading.Event()
        self.run_exclusive('rebuild', entered=entered, leave=leave)
        self.assertTrue(entered.wait(TIMEOUT))
        self.assertEqual(self.gate.state()['holder'], 'exclusive')
        t_entered, polled = threading.Event(), threading.Event()
        self.run_transcript('transcript', entered=t_entered, polled=polled)
        self.assertTrue(polled.wait(TIMEOUT))
        self.assertFalse(t_entered.wait(NEGATIVE_S))
        leave.set()
        self.assertTrue(t_entered.wait(TIMEOUT))

    def test_three_way_no_deadlock(self):
        leave_holder = self.hold_transcript()
        polled, done = threading.Event(), threading.Event()
        self.run_transcript('next-transcript', polled=polled, entered=done)
        self.assertTrue(polled.wait(TIMEOUT))
        self.run_dictation('dictation')                # arrives first ...
        self.wait_state(lambda s: s['waiting_dictation'] == 1, 'dictation registered')
        self.run_exclusive('rebuild')                  # ... the rebuild second
        self.wait_state(lambda s: s['waiting_dictation'] == 2, 'rebuild registered')
        self.assertEqual(self.gate.state()['holder'], 'transcript')
        leave_holder.set()
        self.assertTrue(done.wait(TIMEOUT))
        self.assertEqual(self.order, ['dictation', 'rebuild', 'next-transcript'])
        self.wait_state(lambda s: s['holder'] is None and s['waiting_dictation'] == 0,
                        'gate idle')

    def test_rebuild_before_dictation_is_fifo(self):
        leave_holder = self.hold_transcript()
        done = threading.Event()
        self.run_exclusive('rebuild')
        self.wait_state(lambda s: s['waiting_dictation'] == 1, 'rebuild registered')
        self.run_dictation('dictation', entered=done)
        self.wait_state(lambda s: s['waiting_dictation'] == 2, 'dictation registered')
        leave_holder.set()
        self.assertTrue(done.wait(TIMEOUT))
        self.assertEqual(self.order, ['rebuild', 'dictation'])

    def test_exception_in_body_releases_the_gate(self):
        with self.assertRaises(RuntimeError):
            with self.gate.dictation():
                raise RuntimeError('boom')
        self.assertEqual(self.gate.state()['holder'], None)
        with self.assertRaises(RuntimeError):
            with self.gate.transcript(never, poll_s=POLL_S) as ok:
                self.assertTrue(ok)
                raise RuntimeError('boom')
        self.assertEqual(self.gate.state()['holder'], None)
        entered = threading.Event()
        self.run_dictation('dictation', entered=entered)
        self.assertTrue(entered.wait(TIMEOUT))

    def test_transcript_enters_immediately_when_idle(self):
        with self.gate.transcript(never, poll_s=POLL_S) as ok:
            self.assertTrue(ok)
            self.assertEqual(self.gate.state()['holder'], 'transcript')
        self.assertIsNone(self.gate.state()['holder'])


if __name__ == '__main__':
    unittest.main()
