# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The cycle collector is held off by two places on two threads (#71): the widget lists (GUI
thread) and the live preview's model load (preload thread). Both go through
whisperwriter/gc_hold.py, which must never leave the collector off.

Pinned here:
  - the collector is off inside, back on after, and stays off when it was off before;
  - holders nest, and the collector comes back only when the last one leaves;
  - the interleaving that used to leave it off for good, driven through the two real call sites
    (`widget_lists._collector_held` and `whisper_stream._load_out_of_collections`): the second
    holder reads `gc.isenabled()` while the first one has it off, the first one leaves, and only
    then does the second one disable.

Run:  QT_QPA_PLATFORM=offscreen $PY -m unittest tests.test_gc_hold -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import gc  # noqa: E402
import threading  # noqa: E402
import unittest  # noqa: E402
from unittest import mock  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter import gc_hold  # noqa: E402
from whisperwriter import whisper_stream as ws  # noqa: E402
from whisperwriter.ui.widgets import widget_lists  # noqa: E402
from wait_support import assert_within, sleep_pump  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        was_enabled = gc.isenabled()
        frozen = gc.get_freeze_count()
        self.addCleanup(lambda: gc.enable() if was_enabled else gc.disable())
        self.addCleanup(lambda: gc.unfreeze() if gc.get_freeze_count() > frozen else None)
        gc.enable()


class Holding(Base):
    def test_off_inside_and_back_on_after(self):
        with gc_hold.collector_held():
            self.assertFalse(gc.isenabled())
        self.assertTrue(gc.isenabled())

    def test_stays_off_when_it_was_off_before(self):
        gc.disable()
        with gc_hold.collector_held():
            self.assertFalse(gc.isenabled())
        self.assertFalse(gc.isenabled())

    def test_back_on_after_an_exception(self):
        with self.assertRaises(ValueError):
            with gc_hold.collector_held():
                raise ValueError('x')
        self.assertTrue(gc.isenabled())

    def test_nested_holders_restore_only_when_the_last_one_leaves(self):
        with gc_hold.collector_held():
            with gc_hold.collector_held():
                self.assertFalse(gc.isenabled())
            self.assertFalse(gc.isenabled())
        self.assertTrue(gc.isenabled())


class TwoThreads(Base):
    def test_the_collector_is_not_left_off_by_two_overlapping_holders(self):
        """The widget list takes the collector (GUI thread). While it holds it, the model load
        (another thread) reads `gc.isenabled()` and is stopped right after that read, before it
        disables. The widget list leaves and turns the collector on. The load goes on, disables,
        loads, and with its stale reading (off) used to leave it off for good."""
        real_isenabled = gc.isenabled
        load_thread = []
        read_it = threading.Event()
        widget_left = threading.Event()
        widget_in = threading.Event()
        widget_go = threading.Event()
        load_in = threading.Event()

        def isenabled():
            now = real_isenabled()
            if threading.current_thread() in load_thread:
                read_it.set()
                widget_left.wait(5)     # returns at once on the fix: it never gets here
            return now

        def take():
            widget_in.set()
            widget_go.wait(10)
            return 'listed'

        def load():
            load_in.set()
            return 'engine'

        def run_widget():
            widget_lists._collector_held(take)
            widget_left.set()

        widget = threading.Thread(target=run_widget)
        loader = threading.Thread(target=lambda: ws._load_out_of_collections(load))
        load_thread.append(loader)
        self.addCleanup(widget_go.set)
        self.addCleanup(widget_left.set)
        with mock.patch('gc.isenabled', isenabled):
            widget.start()
            assert_within(self, widget_in.is_set, 'the widget list to hold the collector',
                          pump=sleep_pump)
            loader.start()
            # Old code: the load is stopped after reading. New code: it is already inside.
            assert_within(self, lambda: read_it.is_set() or load_in.is_set(),
                          'the load to read the collector or to start', pump=sleep_pump)
            widget_go.set()
            widget.join(20)
            loader.join(20)
        self.assertFalse(widget.is_alive())
        self.assertFalse(loader.is_alive())
        self.assertTrue(gc.isenabled(), 'the collector was left off')


if __name__ == '__main__':
    unittest.main()
