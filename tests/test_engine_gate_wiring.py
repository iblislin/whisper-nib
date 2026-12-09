# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The engine gate wired into dictation and engine rebuilds (#14, plan Task 9).

The gate itself is tested in tests/test_engine_gate.py. Here: a dictation's whole engine call
runs inside GATE.dictation(), the recording / transcribing statuses pause the transcript side,
and an engine rebuild closes the old engine inside GATE.exclusive(), after the sentence in
flight. Every test swaps in a fresh EngineGate so none depends on another and none touches the
process-wide GATE.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python -m unittest tests.test_engine_gate_wiring
"""
import os
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter import engine_gate  # noqa: E402
from whisperwriter import main  # noqa: E402
from whisperwriter import transcription as tr  # noqa: E402

AUDIO = np.zeros(1600, dtype=np.int16)
WAIT_S = 5.0        # every wait is bounded, so a deadlock fails the test instead of hanging it


class CountingCondition(threading.Condition):
    """A Condition that counts how often a caller had to wait on it."""

    def __init__(self):
        super().__init__()
        self.waits = 0

    def wait(self, timeout=None):
        self.waits += 1
        return super().wait(timeout)


class GateTestCase(unittest.TestCase):
    def setUp(self):
        self.gate = engine_gate.EngineGate()
        patch = mock.patch.object(engine_gate, 'GATE', self.gate)
        patch.start()
        self.addCleanup(patch.stop)


class DictationHoldsTheGate(GateTestCase):
    def setUp(self):
        super().setUp()
        self.use_api = False
        self.seen = []
        config = {('misc', 'save_recordings'): 0,
                  ('model_options', 'use_api'): None}
        patches = [
            mock.patch.object(tr.ConfigManager, 'get_config_value',
                              side_effect=lambda *key: self.use_api
                              if key == ('model_options', 'use_api') else config.get(key)),
            mock.patch.object(tr, 'post_process_transcription', side_effect=lambda text: text),
            mock.patch.object(tr, 'transcribe_local', side_effect=self.engine('local')),
            mock.patch.object(tr, 'transcribe_api', side_effect=self.engine('api')),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def engine(self, which):
        def call(*_args, **_kwargs):
            self.seen.append((which, self.gate.state()['holder']))
            return 'text'
        return call

    def test_dictation_transcribe_holds_the_gate(self):
        self.assertEqual(tr.transcribe(AUDIO, 'MODEL'), 'text')
        self.assertEqual(self.seen, [('local', 'dictation')])
        self.assertIsNone(self.gate.state()['holder'])

    def test_api_dictation_holds_the_gate_too(self):
        self.use_api = True
        tr.transcribe(AUDIO)
        self.assertEqual(self.seen, [('api', 'dictation')])
        self.assertIsNone(self.gate.state()['holder'])

    def test_a_failing_engine_releases_the_gate(self):
        with mock.patch.object(tr, 'transcribe_local', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                tr.transcribe(AUDIO, 'MODEL')
        self.assertIsNone(self.gate.state()['holder'])

    def test_dictation_waits_for_the_sentence_in_flight(self):
        inside, release, done = threading.Event(), threading.Event(), threading.Event()

        def sentence():
            with self.gate.transcript(lambda: False) as entered:
                self.assertTrue(entered)
                inside.set()
                release.wait(WAIT_S)

        def dictate():
            tr.transcribe(AUDIO, 'MODEL')
            done.set()

        threading.Thread(target=sentence, daemon=True).start()
        self.assertTrue(inside.wait(WAIT_S))
        threading.Thread(target=dictate, daemon=True).start()
        self.assertFalse(done.wait(0.3))        # never interrupts the sentence, never skips it
        self.assertEqual(self.seen, [])
        release.set()
        self.assertTrue(done.wait(WAIT_S))
        self.assertEqual(self.seen, [('local', 'dictation')])

    def test_an_idle_gate_never_makes_a_dictation_wait(self):
        counting = CountingCondition()
        self.gate._cond = counting
        tr.transcribe(AUDIO, 'MODEL')
        self.assertEqual(counting.waits, 0)

    def test_a_recording_pause_never_makes_a_dictation_wait(self):
        counting = CountingCondition()
        self.gate._cond = counting
        host = SimpleNamespace()
        main.WhisperWriterApp.note_status(host, 'recording')
        self.assertEqual(self.gate.state()['paused_reasons'], ['dictation'])
        tr.transcribe(AUDIO, 'MODEL')
        self.assertEqual(counting.waits, 0)
        self.assertEqual(self.seen, [('local', 'dictation')])


class StatusPausesTranscripts(GateTestCase):
    def note(self, status):
        main.WhisperWriterApp.note_status(SimpleNamespace(), status)

    def test_recording_status_pauses_transcripts(self):
        self.note('recording')
        self.assertEqual(self.gate.state()['paused_reasons'], ['dictation'])
        with self.gate.transcript(lambda: True) as entered:     # cancelled at once
            self.assertFalse(entered)

    def test_transcribing_status_keeps_the_pause(self):
        self.note('recording')
        self.note('transcribing')
        self.assertEqual(self.gate.state()['paused_reasons'], ['dictation'])

    def test_idle_and_error_release_the_pause(self):
        for status in ('idle', 'error'):
            with self.subTest(status=status):
                self.note('recording')
                self.assertEqual(self.gate.state()['paused_reasons'], ['dictation'])
                self.note(status)
                self.assertEqual(self.gate.state()['paused_reasons'], [])
                with self.gate.transcript(lambda: False) as entered:
                    self.assertTrue(entered)

    def test_the_stopwatch_still_starts_on_transcribing(self):
        host = SimpleNamespace()
        main.WhisperWriterApp.note_status(host, 'transcribing')
        self.assertTrue(hasattr(host, '_transcribing_since'))


class RebuildClosesInsideExclusive(GateTestCase):
    def setUp(self):
        super().setUp()
        for p in (mock.patch.object(main, '_warm_opencc_in_background'),
                  mock.patch.object(main.ConfigManager, 'get_config_value', return_value=True)):
            p.start()
            self.addCleanup(p.stop)

    def build(self, old, results):
        def run():
            try:
                results.append(main.WhisperWriterApp._build_engine(SimpleNamespace(), old))
            except BaseException as error:      # noqa: BLE001 - surfaced by the test
                results.append(error)
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return thread

    def test_close_runs_while_the_rebuild_holds_the_gate(self):
        holders = []
        old = mock.Mock()
        old.close.side_effect = lambda: holders.append(self.gate.state()['holder'])
        results = []
        self.build(old, results).join(WAIT_S)
        self.assertEqual(holders, ['exclusive'])
        self.assertEqual(results, [None])
        self.assertIsNone(self.gate.state()['holder'])

    def test_rebuild_waits_for_sentence_in_flight(self):
        inside, release, closed = threading.Event(), threading.Event(), threading.Event()
        old = mock.Mock()
        old.close.side_effect = closed.set
        results = []

        def sentence():
            with self.gate.transcript(lambda: False) as entered:
                self.assertTrue(entered)
                inside.set()
                release.wait(WAIT_S)

        threading.Thread(target=sentence, daemon=True).start()
        self.assertTrue(inside.wait(WAIT_S))
        thread = self.build(old, results)
        self.assertFalse(closed.wait(0.3))      # the sentence in flight is not cut off
        old.close.assert_not_called()
        release.set()
        self.assertTrue(closed.wait(WAIT_S))
        thread.join(WAIT_S)
        self.assertEqual(results, [None])

    def test_a_failing_close_releases_the_gate(self):
        old = mock.Mock()
        old.close.side_effect = RuntimeError('boom')
        results = []
        self.build(old, results).join(WAIT_S)
        self.assertIsInstance(results[0], RuntimeError)
        self.assertIsNone(self.gate.state()['holder'])

    def test_an_old_engine_without_close_never_enters_the_gate(self):
        counting = CountingCondition()
        self.gate._cond = counting
        results = []
        self.build(None, results).join(WAIT_S)
        self.assertEqual(results, [None])
        self.assertEqual(counting.waits, 0)


if __name__ == '__main__':
    unittest.main()
