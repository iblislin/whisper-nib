# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Tests for the OpenCC converter cache in src/whisperwriter/transcription.py and its warm-up (rc.8 item 2).

One opencc.OpenCC per config name is built on first use under a lock and reused; a failed build
is not stored, so the next call retries; warm_opencc builds what the settings need and never
raises; main.py starts the warm-up on a daemon thread only where the Python package converts.

Faked: the opencc package (a counting module in sys.modules) and the opencc executable lookup
(shutil.which). The timing spec uses the real package and is skipped when it is not importable.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -B -m unittest discover \
          -s tests -p 'test_opencc_cache.py'
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import threading
import time
import types
import unittest
from unittest import mock

# RealPackageTimingSpec asserts a real wall-clock bound (a 1 ms ticker never waits 20 ms):
# tools/run_tests_parallel.py runs this module alone, after the parallel shards (#66).
PARALLEL_SAFE = False

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter import transcription as tr  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402


def fake_package(constructed, failing=(), delay=0.0):
    """A stand-in opencc module that records each successful construction in `constructed`."""
    module = types.ModuleType('opencc')

    class OpenCC:
        def __init__(self, config):
            if delay:
                time.sleep(delay)
            if config in failing:
                raise RuntimeError(f'no dictionary for {config}')
            constructed.append(config)
            self.config = config

        def convert(self, text):
            return text

    module.OpenCC = OpenCC
    return module


def ticker_gaps(work):
    """Wake-up gaps, in seconds, of a thread that sleeps 1 ms in a loop while work() runs."""
    stop = threading.Event()
    gaps = []

    def ticker():
        last = time.monotonic()
        while not stop.is_set():
            time.sleep(0.001)
            now = time.monotonic()
            gaps.append(now - last)
            last = now

    thread = threading.Thread(target=ticker, daemon=True)
    thread.start()
    time.sleep(0.02)            # let the ticker settle before the measured work starts
    try:
        work()
    finally:
        stop.set()
        thread.join()
    return gaps


class Base(unittest.TestCase):
    """Default config, captured console, the package path (no opencc executable), clean caches."""

    def setUp(self):
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        self.cm = cm
        self.console = []
        self.constructed = []
        patches = [
            mock.patch.object(ConfigManager, '_instance', cm),
            mock.patch.object(ConfigManager, 'console_print',
                              lambda m: self.console.append(m)),
            mock.patch.object(tr.shutil, 'which', lambda name: None),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        for clear in (tr._clear_opencc_converters, tr._simplified_form.cache_clear):
            clear()
            self.addCleanup(clear)

    def use_package(self, failing=(), delay=0.0):
        patch = mock.patch.dict(sys.modules,
                                {'opencc': fake_package(self.constructed, failing, delay)})
        patch.start()
        self.addCleanup(patch.stop)


class ConverterCacheSpec(Base):
    def test_the_same_config_is_constructed_once(self):
        self.use_package()
        tr.convert_with_opencc('软件', 's2tw')
        tr.convert_with_opencc('软件', 's2tw')
        self.assertEqual(self.constructed, ['s2tw'])

    def test_a_different_config_gets_its_own_converter(self):
        self.use_package()
        tr.convert_with_opencc('软件', 's2tw')
        tr.convert_with_opencc('软件', 's2twp')
        self.assertEqual(self.constructed, ['s2tw', 's2twp'])

    def test_a_failed_construction_is_not_stored_and_the_next_call_retries(self):
        failing = {'s2twp'}
        self.use_package(failing)
        self.assertEqual(tr.convert_with_opencc('软件', 's2twp'), '软件')    # logged, raw text
        self.assertEqual(len(self.console), 1)
        failing.clear()
        self.assertEqual(tr.convert_with_opencc('软件', 's2twp'), '软件')
        self.assertEqual(self.constructed, ['s2twp'])
        self.assertEqual(len(self.console), 1)                  # the retry succeeded silently

    def test_a_missing_package_is_logged_and_a_later_install_is_used(self):
        with mock.patch.dict(sys.modules, {'opencc': None}):
            self.assertEqual(tr.convert_with_opencc('软件', 's2tw'), '软件')
        self.assertEqual(len(self.console), 1)
        self.use_package()
        tr.convert_with_opencc('软件', 's2tw')
        self.assertEqual(self.constructed, ['s2tw'])

    def test_concurrent_first_calls_construct_one_converter(self):
        self.use_package(delay=0.05)     # widen the window in which a second build could race
        results = []
        threads = [threading.Thread(target=lambda: results.append(
            tr.convert_with_opencc('软件', 's2tw'))) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(self.constructed, ['s2tw'])
        self.assertEqual(results, ['软件'] * 8)

    def test_the_kept_word_check_builds_t2s_once_for_all_words(self):
        self.use_package()
        tr.convert_keeping('参数', 's2twp', '參數')
        tr.convert_keeping('数据', 's2twp', '數據')
        self.assertEqual(self.constructed.count('t2s'), 1)
        self.assertEqual(self.constructed.count('s2twp'), 1)

    def test_conversions_after_a_warm_up_reuse_the_built_converter(self):
        self.use_package()
        tr.warm_opencc('s2tw')
        tr.convert_with_opencc('软件', 's2tw')
        self.assertEqual(self.constructed, ['s2tw'])


class WarmOpenccSpec(Base):
    def test_warm_builds_the_configured_converter_and_t2s_when_keep_is_set(self):
        self.use_package()
        self.cm.config['post_processing']['opencc_keep'] = '文件'
        tr.warm_opencc('s2twp')
        self.assertEqual(self.constructed, ['s2twp', 't2s'])

    def test_warm_builds_only_the_configured_converter_without_keep(self):
        self.use_package()
        tr.warm_opencc('s2tw')
        self.assertEqual(self.constructed, ['s2tw'])

    def test_warm_does_nothing_for_off_or_none(self):
        self.use_package()
        tr.warm_opencc('off')
        tr.warm_opencc(None)
        self.assertEqual(self.constructed, [])

    def test_warm_swallows_a_failed_build_silently(self):
        self.use_package(failing={'s2twp'})
        tr.warm_opencc('s2twp')                 # must not raise
        self.assertEqual(self.constructed, [])
        self.assertEqual(self.console, [])      # the first real conversion reports it instead

    def test_warm_swallows_a_missing_package(self):
        with mock.patch.dict(sys.modules, {'opencc': None}):
            tr.warm_opencc('s2twp')             # must not raise
        self.assertEqual(self.console, [])


class RealPackageTimingSpec(unittest.TestCase):
    """Real opencc package: after one conversion, another must not stall a 1 ms ticker thread."""

    def setUp(self):
        try:
            import opencc  # noqa: F401
        except ImportError:
            self.skipTest('the opencc Python package is not importable')
        tr._clear_opencc_converters()
        self.addCleanup(tr._clear_opencc_converters)
        which = mock.patch.object(tr.shutil, 'which', lambda name: None)
        which.start()
        self.addCleanup(which.stop)

    def test_a_second_conversion_blocks_a_ticker_for_less_than_20_ms(self):
        text = '软件与数据' * 20
        tr.convert_with_opencc(text, 's2tw')            # the first one builds the converter
        gaps = ticker_gaps(lambda: [tr.convert_with_opencc(text, 's2tw') for _ in range(20)])
        self.assertGreaterEqual(len(gaps), 5, 'the ticker never ticked; the bound says nothing')
        self.assertLess(max(gaps), 0.020, f'longest ticker gap {max(gaps) * 1000:.1f} ms')


class WarmUpWiringSpec(Base):
    """main.py starts the warm-up on a daemon thread only where the Python package converts."""

    def setUp(self):
        super().setUp()
        from whisperwriter import main
        self.main = main
        self.cm.config['post_processing']['opencc_config'] = 's2tw'
        threads = mock.patch.object(main.threading, 'Thread')
        self.Thread = threads.start()
        self.addCleanup(threads.stop)

    def test_package_path_with_a_config_starts_a_daemon_warm_up(self):
        self.main._warm_opencc_in_background()
        self.Thread.assert_called_once_with(target=tr.warm_opencc, args=('s2tw',),
                                            name='opencc-warm', daemon=True)
        self.Thread.return_value.start.assert_called_once_with()

    def test_the_command_line_path_starts_nothing(self):
        with mock.patch.object(tr.shutil, 'which', lambda name: '/usr/bin/opencc'):
            self.main._warm_opencc_in_background()
        self.Thread.assert_not_called()

    def test_off_or_unset_starts_nothing(self):
        for value in ('off', None):
            self.cm.config['post_processing']['opencc_config'] = value
            self.main._warm_opencc_in_background()
        self.Thread.assert_not_called()


if __name__ == '__main__':
    unittest.main()
