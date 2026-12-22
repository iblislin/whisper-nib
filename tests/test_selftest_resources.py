# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The frozen app's `--selftest` resource check (rc.5 item 21, CI paragraph): on the windows-2022
runner the RAM of the app pid plus the bundled whisper-server child is > 0 and the child is
counted, and the PDH query opens and collects without error (a runner with no WDDM GPU may
report no instance at all, which is 「未使用 GPU」, not an error).

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.test_selftest_resources
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import resources  # noqa: E402
from whisperwriter import selftest  # noqa: E402

MB = 2 ** 20


def ram(*pairs):
    return resources.RamUsage(sum(r for _, r in pairs),
                              tuple(resources.ProcessMemory(p, f'p{p}', r) for p, r in pairs))


def snap(ram_usage, gpu, reason=''):
    return resources.Snapshot(ram_usage, reason, gpu)


UNUSED = resources.GpuUsage(resources.GPU_UNUSED, 0, 0, source='pdh', instances_total=0)


class Check(unittest.TestCase):
    def test_a_good_windows_run(self):
        summary, problems = selftest.check_resources(
            snap(ram((10, 200 * MB), (20, 900 * MB)), UNUSED), server_pid=20, platform='win32')
        self.assertEqual(problems, [])
        self.assertEqual(summary['ram_bytes'], 1100 * MB)
        self.assertEqual(summary['ram_pids'], [10, 20])
        self.assertTrue(summary['server_counted'])
        self.assertEqual(summary['gpu_state'], 'unused')
        self.assertEqual(summary['gpu_instances_total'], 0)

    def test_the_server_child_must_be_counted(self):
        _summary, problems = selftest.check_resources(
            snap(ram((10, 200 * MB)), UNUSED), server_pid=20, platform='win32')
        self.assertTrue(any('whisper-server' in p and 'not counted' in p for p in problems), problems)

    def test_no_server_means_nothing_to_count(self):
        summary, problems = selftest.check_resources(
            snap(ram((10, 200 * MB)), UNUSED), server_pid=None, platform='win32')
        self.assertEqual(problems, [])
        self.assertIsNone(summary['server_counted'])

    def test_unreadable_memory_is_a_problem_with_its_reason(self):
        _summary, problems = selftest.check_resources(
            snap(None, UNUSED, reason='psutil_missing'), server_pid=20, platform='win32')
        self.assertTrue(any('psutil_missing' in p for p in problems), problems)

    def test_zero_memory_is_a_problem(self):
        _summary, problems = selftest.check_resources(
            snap(ram((10, 0)), UNUSED), server_pid=None, platform='win32')
        self.assertTrue(problems)

    def test_a_pdh_failure_is_a_problem_on_windows(self):
        gpu = resources.GpuUsage(resources.GPU_UNAVAILABLE, reason='pdh_failed',
                                 detail='PdhOpenQuery failed: 0x800007D0', source='pdh')
        _summary, problems = selftest.check_resources(
            snap(ram((10, 1 * MB)), gpu), server_pid=None, platform='win32')
        self.assertTrue(any('0x800007D0' in p for p in problems), problems)

    def test_a_runner_without_gpu_counters_passes_and_says_so(self):
        gpu = resources.GpuUsage(resources.GPU_UNAVAILABLE, reason='pdh_no_counters',
                                 detail='PdhAddEnglishCounter failed: 0xC0000BB8', source='pdh')
        summary, problems = selftest.check_resources(
            snap(ram((10, 1 * MB)), gpu), server_pid=None, platform='win32')
        self.assertEqual(problems, [])
        self.assertEqual(summary['gpu_reason'], 'pdh_no_counters')

    def test_a_gpu_in_use_passes(self):
        gpu = resources.GpuUsage(resources.GPU_OK, 500 * MB, 10 * MB, source='pdh', instances=2,
                                 instances_total=31)
        summary, problems = selftest.check_resources(
            snap(ram((10, 1 * MB)), gpu), server_pid=None, platform='win32')
        self.assertEqual(problems, [])
        self.assertEqual(summary['gpu_instances'], 2)
        self.assertEqual(summary['gpu_instances_total'], 31)

    def test_the_gpu_reading_is_not_judged_off_windows(self):
        gpu = resources.GpuUsage(resources.GPU_UNAVAILABLE, reason='nvml_missing', source='nvml')
        _summary, problems = selftest.check_resources(
            snap(ram((10, 1 * MB)), gpu), server_pid=None, platform='linux')
        self.assertEqual(problems, [])

    def test_the_summary_line_names_what_was_measured(self):
        summary, _ = selftest.check_resources(
            snap(ram((10, 200 * MB), (20, 900 * MB)), UNUSED), server_pid=20, platform='win32')
        line = selftest.resources_line(summary)
        self.assertIn('1100 MB', line)
        self.assertIn('2 processes', line)
        self.assertIn('server counted', line)
        self.assertIn('GPU unused', line)


if __name__ == '__main__':
    unittest.main()
