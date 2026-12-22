# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A CUDA runtime failure while decoding a take retries that take on the CPU (0.3.0 #69).

The incident (2026-12-11): the resident engine, on the card, raised `CUDA failed with error out
of memory` and then `cudaErrorInvalidDevice: invalid device ordinal` on every take after it, and
dictation stayed dead until a reboot. Now the same take is decoded again on a CPU engine, the
following takes keep using it until the engine is reloaded (`create_local_model`) or the card
answers again (a take tried on it every GPU_RETRY_S), and only a failure on the CPU too is given
up on, as `CpuRetryFailed`.

No real GPU is touched: faster-whisper is a fake whose "card" model raises what the CUDA runtime
raised, and the same errors are made by `simulate.fire` (the dev switch) at the same place.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_cpu_fallback
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import tempfile
import types
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter import error_log, simulate  # noqa: E402
from whisperwriter import transcription as tr  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

AUDIO = (np.arange(3200, dtype=np.int16) - 1600) * 7
OOM = 'CUDA failed with error out of memory'
ORDINAL = 'parallel_for failed: cudaErrorInvalidDevice: invalid device ordinal'


class FakeSegment:
    def __init__(self, text, end=1.0):
        self.text = text
        self.end = end


def fake_faster_whisper(record):
    """A faster_whisper module whose models remember how they were built and how often they
    decoded; a model's `fail` says what its decode raises (None: nothing), `lazy` whether it
    raises while the segments are consumed (as the real encoder does) or at the call."""
    module = types.ModuleType('faster_whisper')

    class WhisperModel:
        def __init__(self, *args, **kwargs):
            record.setdefault('init', []).append((args, kwargs))
            self.device = kwargs.get('device')
            self.model = SimpleNamespace(device=self.device)
            self.fail = None
            self.lazy = True
            self.calls = 0
            self.text = f' {self.device} text'
            record.setdefault('models', []).append(self)

        def transcribe(self, **kwargs):
            self.calls += 1
            if self.fail is not None and not self.lazy:
                raise self.fail
            return self._segments(), SimpleNamespace(language='zh')

        def _segments(self):
            if self.fail is not None:
                raise self.fail
            yield FakeSegment(self.text)

    module.WhisperModel = WhisperModel
    return module


class Base(unittest.TestCase):
    def setUp(self):
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        self.mo = cm.config['model_options']
        self.mo['local'].update(model='small', device='cuda', compute_type='float16',
                                model_path='/models/small')
        cm.config['misc']['save_recordings'] = 0         # nothing is written for these takes
        self.console = []
        self.record = {}
        self.clock = [1000.0]
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.log = error_log.ErrorLog(os.path.join(self.dir.name, 'errors.json'))
        patches = [
            mock.patch.object(ConfigManager, '_instance', cm),
            mock.patch.object(ConfigManager, 'console_print', lambda m: self.console.append(m)),
            mock.patch.dict(sys.modules, {'faster_whisper': fake_faster_whisper(self.record)}),
            mock.patch.object(tr, '_cuda_device_count', return_value=1),
            mock.patch.object(tr, '_fallback_clock', lambda: self.clock[0]),
            mock.patch.object(error_log, '_default', self.log),
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        tr.reset_cpu_fallback()
        self.addCleanup(tr.reset_cpu_fallback)
        self.addCleanup(simulate.disarm)
        self.card = tr.create_local_model()          # the resident engine, on the card
        self.assertEqual(self.card.device, 'cuda')

    def cpu_models(self):
        return [m for m in self.record['models'] if m.device == 'cpu']


class RetryOnTheCpu(Base):
    def test_the_take_that_failed_is_decoded_again_and_its_text_comes_back(self):
        self.card.fail = RuntimeError(OOM)
        self.assertEqual(tr.transcribe_local(AUDIO, self.card), ' cpu text')

    def test_a_failure_at_the_call_is_caught_as_well(self):
        self.card.fail, self.card.lazy = RuntimeError(ORDINAL), False
        self.assertEqual(tr.transcribe_local(AUDIO, self.card), ' cpu text')

    def test_the_cpu_engine_is_the_configured_model_on_the_cpu(self):
        self.card.fail = RuntimeError(OOM)
        tr.transcribe_local(AUDIO, self.card)
        self.assertEqual(self.record['init'][-1],
                         (('/models/small',), {'device': 'cpu', 'compute_type': 'float16',
                                               'download_root': None}))

    def test_int8_float16_is_not_asked_of_the_cpu(self):
        self.mo['local']['compute_type'] = 'int8'
        self.card.fail = RuntimeError(OOM)
        tr.transcribe_local(AUDIO, self.card)
        self.assertEqual(self.record['init'][-1][1]['compute_type'], 'int8')

    def test_the_failure_is_logged_as_retried_on_the_cpu(self):
        self.card.fail = RuntimeError(ORDINAL)
        tr.transcribe_local(AUDIO, self.card)
        entry, = self.log.entries()
        self.assertEqual((entry['category'], entry['code'], entry['fallback']),
                         ('gpu', 'cuda-device', 'cpu'))
        self.assertIn(ORDINAL, entry['traceback'])

    def test_it_is_said_on_the_console_too(self):
        self.card.fail = RuntimeError(OOM)
        tr.transcribe_local(AUDIO, self.card)
        self.assertTrue(any('CPU' in line for line in self.console))

    def test_the_next_takes_stay_on_the_cpu_without_touching_the_card(self):
        self.card.fail = RuntimeError(OOM)
        tr.transcribe_local(AUDIO, self.card)
        calls = self.card.calls
        for _ in range(3):
            self.assertEqual(tr.transcribe_local(AUDIO, self.card), ' cpu text')
        self.assertEqual(self.card.calls, calls)
        self.assertEqual(len(self.cpu_models()), 1)          # built once
        self.assertEqual(len(self.log.entries()), 1)         # and said once

    def test_an_error_that_is_not_cuda_goes_up_untouched(self):
        self.card.fail = ValueError('bad audio')
        with self.assertRaises(ValueError):
            tr.transcribe_local(AUDIO, self.card)
        self.assertEqual(self.cpu_models(), [])
        self.assertEqual(self.log.entries(), [])

    def test_whisper_cpp_is_left_alone(self):
        self.mo['local']['backend'] = 'whispercpp'
        engine = SimpleNamespace(opts={}, transcribe=mock.Mock(side_effect=RuntimeError(OOM)))
        with mock.patch.object(tr, '_adopt_whispercpp_options'):
            with self.assertRaises(RuntimeError):
                tr.transcribe_local(AUDIO, engine)
        self.assertEqual(self.cpu_models(), [])

    def test_an_engine_that_already_runs_on_the_cpu_is_retried_as_it_is(self):
        # the dev switch on a machine with no card: the retry is the same engine, no second build
        self.card.model.device = 'cpu'
        simulate.arm('cuda-oom')
        self.assertEqual(tr.transcribe_local(AUDIO, self.card), ' cuda text')
        self.assertEqual(self.cpu_models(), [])


class GiveUp(Base):
    def test_a_failure_on_the_cpu_too_is_given_up_on_with_both_errors(self):
        self.card.fail = RuntimeError(OOM)
        real_init = tr._build_cpu_whisper_model

        def failing_cpu():
            model = real_init()
            model.fail = RuntimeError('cpu decode broke')
            return model
        with mock.patch.object(tr, '_build_cpu_whisper_model', failing_cpu):
            with self.assertRaises(tr.CpuRetryFailed) as caught:
                tr.transcribe_local(AUDIO, self.card)
        error = caught.exception
        self.assertIn('cpu decode broke', str(error))
        self.assertIn(OOM, str(error))
        self.assertEqual(error_log.classify(error), ('transcribe', 'cpu-failed'))

    def test_a_cpu_engine_that_cannot_be_built_is_given_up_on_the_same_way(self):
        self.card.fail = RuntimeError(OOM)
        with mock.patch.object(tr, '_build_cpu_whisper_model',
                               side_effect=MemoryError('no ram')):
            with self.assertRaises(tr.CpuRetryFailed):
                tr.transcribe_local(AUDIO, self.card)

    def test_nothing_is_logged_as_recovered_when_the_cpu_failed(self):
        self.card.fail = RuntimeError(OOM)
        with mock.patch.object(tr, '_build_cpu_whisper_model',
                               side_effect=MemoryError('no ram')):
            with self.assertRaises(tr.CpuRetryFailed):
                tr.transcribe_local(AUDIO, self.card)
        self.assertEqual([e for e in self.log.entries() if e['fallback']], [])

    def test_the_next_take_tries_the_card_again_after_a_failed_retry(self):
        self.card.fail = RuntimeError(OOM)
        with mock.patch.object(tr, '_build_cpu_whisper_model',
                               side_effect=MemoryError('no ram')):
            with self.assertRaises(tr.CpuRetryFailed):
                tr.transcribe_local(AUDIO, self.card)
        self.card.fail = None
        self.assertEqual(tr.transcribe_local(AUDIO, self.card), ' cuda text')


class Recovery(Base):
    def fall_back(self):
        self.card.fail = RuntimeError(ORDINAL)
        tr.transcribe_local(AUDIO, self.card)

    def test_reloading_the_engine_ends_the_fallback(self):
        self.fall_back()
        fresh = tr.create_local_model()
        # at once, not when the first take finds out: the CPU engine is released with the reload
        self.assertFalse(tr.cpu_fallback_active())
        self.assertEqual(tr.transcribe_local(AUDIO, fresh), ' cuda text')

    def test_a_different_engine_object_is_not_the_one_that_failed(self):
        self.fall_back()
        other = self.record['models'][-1].__class__(
            'x', device='cuda', compute_type='float16')
        self.assertEqual(tr.transcribe_local(AUDIO, other), ' cuda text')

    def test_the_card_is_tried_again_after_the_retry_interval_and_taken_back_when_it_works(self):
        self.fall_back()
        self.clock[0] += tr.GPU_RETRY_S
        self.card.fail = None                                  # the card is back
        self.assertEqual(tr.transcribe_local(AUDIO, self.card), ' cuda text')
        calls = self.card.calls
        self.assertEqual(tr.transcribe_local(AUDIO, self.card), ' cuda text')
        self.assertEqual(self.card.calls, calls + 1)           # and it stays on the card

    def test_a_card_that_is_still_broken_costs_one_quiet_try_per_interval(self):
        self.fall_back()
        self.clock[0] += tr.GPU_RETRY_S
        self.assertEqual(tr.transcribe_local(AUDIO, self.card), ' cpu text')   # card failed again
        self.assertEqual(len(self.log.entries()), 1)           # no second toast for a probe
        calls = self.card.calls
        self.clock[0] += tr.GPU_RETRY_S - 1
        tr.transcribe_local(AUDIO, self.card)
        self.assertEqual(self.card.calls, calls)               # not before the interval is up
        self.clock[0] += 1
        tr.transcribe_local(AUDIO, self.card)
        self.assertEqual(self.card.calls, calls + 1)

    def test_the_interval_is_five_minutes(self):
        self.assertEqual(tr.GPU_RETRY_S, 300)

    def test_the_fallback_is_known_to_the_status_facts(self):
        self.assertFalse(tr.cpu_fallback_active())
        self.fall_back()
        self.assertTrue(tr.cpu_fallback_active())
        tr.reset_cpu_fallback()
        self.assertFalse(tr.cpu_fallback_active())


class Simulated(Base):
    def test_a_simulated_oom_is_retried_on_the_cpu_and_the_text_still_comes_out(self):
        simulate.arm('cuda-oom')
        self.assertEqual(tr.transcribe_local(AUDIO, self.card), ' cpu text')
        entry, = self.log.entries()
        self.assertEqual((entry['code'], entry['fallback'], entry['error_type']),
                         ('cuda-oom', 'cpu', 'SimulatedError'))

    def test_a_simulated_invalid_device_too(self):
        simulate.arm('cuda-device')
        self.assertEqual(tr.transcribe_local(AUDIO, self.card), ' cpu text')
        self.assertEqual(self.log.entries()[0]['code'], 'cuda-device')

    def test_it_fires_once(self):
        simulate.arm('cuda-oom')
        tr.transcribe_local(AUDIO, self.card)
        tr.reset_cpu_fallback()
        self.assertEqual(tr.transcribe_local(AUDIO, self.card), ' cuda text')

    def test_the_cpu_engine_is_not_where_the_card_error_is_simulated(self):
        # armed while the fallback is on: the card is not used, so nothing is raised yet
        self.card.fail = RuntimeError(OOM)
        tr.transcribe_local(AUDIO, self.card)
        simulate.arm('cuda-oom')
        self.assertEqual(tr.transcribe_local(AUDIO, self.card), ' cpu text')
        self.assertEqual(simulate.armed(), ['cuda-oom'])

    def test_the_other_kinds_do_not_fire_here(self):
        simulate.arm('paste')
        self.assertEqual(tr.transcribe_local(AUDIO, self.card), ' cuda text')
        self.assertEqual(simulate.armed(), ['paste'])


class OtherSites(Base):
    """The dev switch's other kinds fire at their own place, once, and only when armed."""

    def test_network_fires_where_the_engine_is_chosen_in_either_mode(self):
        self.mo['use_api'] = False
        simulate.arm('network')
        with self.assertRaises(ConnectionError) as caught:
            tr.transcribe(AUDIO, self.card)
        self.assertTrue(caught.exception.simulated)
        self.assertEqual(self.card.calls, 0)            # before any engine was used
        self.assertEqual(tr.transcribe(AUDIO, self.card).strip(), 'cuda text')    # once

    def test_paste_fires_for_a_text_and_not_for_a_blank_one(self):
        from whisperwriter.input_simulation import InputSimulator
        simulator = InputSimulator.__new__(InputSimulator)
        simulate.arm('paste')
        self.assertFalse(simulator._typewrite('   ', None).pasted)
        self.assertEqual(simulate.armed(), ['paste'])   # a blank text is skipped before the site
        with self.assertRaises(OSError) as caught:
            simulator._typewrite('hello', None)
        self.assertTrue(caught.exception.simulated)
        self.assertEqual(simulate.armed(), [])

    def test_nothing_armed_means_nothing_happens_at_any_site(self):
        self.assertEqual(tr.transcribe(AUDIO, self.card).strip(), 'cuda text')


class ModelLoad(Base):
    def test_a_simulated_model_load_failure_is_the_next_build_failing(self):
        simulate.arm('model-load')
        with self.assertRaises(RuntimeError):
            tr.create_local_model()
        self.assertEqual(simulate.armed(), [])
        self.assertEqual(tr.create_local_model().device, 'cuda')    # once


if __name__ == '__main__':
    unittest.main()
