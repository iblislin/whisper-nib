# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The automatic number of whisper-server's threads (#272): the rule on recorded facts, and each
way of reading the system on recorded files and records.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_cpu_threads
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import struct
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))
from whispernib import cpu_threads
from whispernib.cpu_threads import Facts
from whispernib.ui import thread_help


class TheRule(unittest.TestCase):
    def test_recorded_computers(self):
        for name, facts, threads in (
                ('8 fast + 4 slow with hyper-threads (i7-12700)', Facts(12, 8, 20), 8),
                ('16 fast + 8 slow: no more than 8', Facts(24, 16, 32), 8),
                ('6 fast + 8 slow', Facts(14, 6, 20), 6),
                ('4 fast + 8 slow', Facts(12, 4, 16), 4),
                ('8 equal (Xeon E5-2660)', Facts(8, None, 16), 8),
                ('16 equal: no more than 8', Facts(16, None, 32), 8),
                ('6 equal', Facts(6, None, 12), 6),
                ('4 equal', Facts(4, None, 8), 4),
                ('2 cores, 4 hyper-threads', Facts(2, None, 4), 4),
                ('2 cores, 2 processors', Facts(2, None, 2), 2),
                ('2 fast + 8 slow: never less than 4', Facts(10, 2, 12), 4),
                ('a container with a quota of 3', Facts(8, None, 16, 3.0), 3),
                ('a quota of one and a half', Facts(8, None, 16, 1.5), 1),
                ('a quota under one processor', Facts(8, None, 16, 0.5), 1),
                ('an affinity mask of 5', Facts(8, None, 5), 5),
                ('psutil says None', Facts(None, None, 16), 4),
                ('nothing else known', Facts(8), 8),
        ):
            with self.subTest(name):
                self.assertEqual(cpu_threads.count(facts), threads)

    def test_a_reading_that_raises_gives_4(self):
        def broken():
            raise OSError('no')
        self.assertEqual(cpu_threads.resolve(broken), 4)

    def test_each_way_of_reading_failing_gives_4(self):
        for name in ('fast_cores', 'usable_processors', 'cgroup_quota'):
            with self.subTest(name), \
                    mock.patch.object(cpu_threads, name, side_effect=OSError('no')), \
                    mock.patch('psutil.cpu_count', return_value=16):
                self.assertEqual(cpu_threads.resolve(cpu_threads.read_facts), 4)
        with mock.patch('psutil.cpu_count', side_effect=RuntimeError('no')):
            self.assertEqual(cpu_threads.resolve(cpu_threads.read_facts), 4)

    def test_the_facts_go_into_the_rule(self):
        with mock.patch('psutil.cpu_count', return_value=16), \
                mock.patch.object(cpu_threads, 'fast_cores', return_value=8), \
                mock.patch.object(cpu_threads, 'usable_processors', return_value=24), \
                mock.patch.object(cpu_threads, 'cgroup_quota', return_value=5.0):
            self.assertEqual(cpu_threads.read_facts(), Facts(16, 8, 24, 5.0))


class TheMost(unittest.TestCase):
    """#435: never more than the processors this program may use."""

    def setUp(self):
        for cache in (cpu_threads.known_limit, cpu_threads.system_facts):
            cache.cache_clear()
            self.addCleanup(cache.cache_clear)

    def test_the_processors_this_program_may_use(self):
        with mock.patch.object(cpu_threads, 'usable_processors', return_value=20):
            self.assertEqual((cpu_threads.known_limit(), cpu_threads.limit()), (20, 20))
            self.assertEqual([cpu_threads.limited(n) for n in (4, 20, 32)], [4, 20, 20])

    def test_never_above_what_the_setting_takes(self):
        self.assertEqual(cpu_threads.limit_of(128), 64)

    def test_unread_is_64_and_cuts_nothing(self):
        for failure in (mock.patch.object(cpu_threads, 'usable_processors',
                                          side_effect=OSError('no')),
                        mock.patch.object(cpu_threads, 'usable_processors', return_value=None)):
            cpu_threads.known_limit.cache_clear()
            with failure, mock.patch('sys.stdout'):
                self.assertEqual((cpu_threads.known_limit(), cpu_threads.limit()), (None, 64))
                self.assertEqual(cpu_threads.limited(100), 100)

    def test_facts_that_cannot_be_read_are_none(self):
        with mock.patch.object(cpu_threads, 'read_facts', side_effect=OSError('no')), \
                mock.patch('sys.stdout'):
            self.assertIsNone(cpu_threads.system_facts())


class WhatTheTooltipSays(unittest.TestCase):
    """ui.thread_help, in the English of the sources."""

    MORE_FAST = 'More threads than fast cores can be much slower while other programs are busy.'
    MORE = 'More threads than cores are usually not faster.'

    def lines(self, facts, limit, stored=None):
        return thread_help.sentences(facts, limit, stored).split('\n')

    def test_each_kind_of_computer(self):
        most = 'The most on this computer is {}.'
        for name, facts, expected in (
                ('8 fast + 4 slow', Facts(12, 8, 20), [
                    'This computer: 8 fast cores, 4 power-saving cores.',
                    'Automatic uses 8.',
                    self.MORE_FAST, most.format(20)]),
                ('16 alike', Facts(16, None, 16), [
                    'This computer: 16 cores.',
                    'Automatic uses at most 8.',
                    self.MORE, most.format(16)]),
                ('2 cores, 2 processors: nobody limits it', Facts(2, None, 2), [
                    'This computer: 2 cores.', 'Automatic uses 2.', self.MORE, most.format(2)]),
                ('1 core', Facts(1, None, 1), [
                    'This computer: 1 cores.', 'Automatic uses 1.', self.MORE, most.format(1)]),
                ('a quota on 2 cores', Facts(2, None, 2, 1.0), [
                    'This computer: 2 cores.', 'The system limits this program. Automatic uses 1.',
                    self.MORE, most.format(2)]),
                ('a mask of 5 on 8 cores', Facts(8, None, 5), [
                    'This computer: 8 cores.', 'The system limits this program. Automatic uses 5.',
                    self.MORE, most.format(5)]),
                ('a mask that takes nothing away', Facts(8, None, 10), [
                    'This computer: 8 cores.', 'Automatic uses 8.', self.MORE, most.format(10)]),
                ('2 cores', Facts(2, None, 4), [
                    'This computer: 2 cores.', 'Automatic uses 4.', self.MORE, most.format(4)]),
                ('4 fast + 8 slow: the least decides', Facts(12, 4, 16), [
                    'This computer: 4 fast cores, 8 power-saving cores.', 'Automatic uses 4.',
                    self.MORE_FAST, most.format(16)]),
                ('16 fast + 8 slow', Facts(24, 16, 32), [
                    'This computer: 16 fast cores, 8 power-saving cores.',
                    'Automatic uses at most 8.',
                    self.MORE_FAST, most.format(32)]),
                ('a quota of 2', Facts(8, None, 16, 2.0), [
                    'This computer: 8 cores.',
                    'The system limits this program. Automatic uses 2.',
                    self.MORE, most.format(16)])):
            with self.subTest(name):
                self.assertEqual(self.lines(facts, facts.usable), expected)

    def test_nothing_readable(self):
        unread = ['The cores of this computer cannot be read. Automatic uses 4.', self.MORE]
        self.assertEqual(self.lines(None, None), unread)
        self.assertEqual(self.lines(None, None, 32), unread)
        self.assertEqual(self.lines(Facts(None, None, 8), 8),
                         unread + ['The most on this computer is 8.'])

    def test_a_stored_number_over_the_limit(self):
        self.assertEqual(self.lines(Facts(12, 8, 20), 20, 32)[-1],
                         'The settings file says 32. This computer takes at most 20, so 20 is used.')
        self.assertNotIn('settings file', ' '.join(self.lines(Facts(12, 8, 20), 20, 20)))


class Linux(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = folder.name

    def put(self, name, text):
        path = os.path.join(self.root, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='ascii') as f:
            f.write(text + '\n')
        return path

    def hybrid(self):
        """8 fast cores with two threads each (0-15), 4 slow ones (16-19)."""
        self.put('devices/cpu_core/cpus', '0-15')
        self.put('devices/cpu_atom/cpus', '16-19')
        for cpu in range(16):
            first = cpu - cpu % 2
            self.put(f'devices/system/cpu/cpu{cpu}/topology/thread_siblings_list',
                     f'{first}-{first + 1}')

    def test_hyper_threads_count_their_core_once(self):
        self.hybrid()
        self.assertEqual(cpu_threads.linux_fast_cores(self.root), 8)

    def test_without_the_two_devices_the_cores_are_alike(self):
        self.assertIsNone(cpu_threads.linux_fast_cores(self.root))
        self.put('devices/cpu_core/cpus', '0-7')
        self.assertIsNone(cpu_threads.linux_fast_cores(self.root))

    def test_a_cpu_list(self):
        self.assertEqual(cpu_threads.parse_cpu_list('0-2,5,7-8'), [0, 1, 2, 5, 7, 8])

    def quota(self, group, files):
        membership = self.put('membership', f'1:name=systemd:/x\n0::{group}')
        root = os.path.join(self.root, 'cgroup')
        for name, text in files.items():
            self.put(os.path.join('cgroup', name), text)
        return cpu_threads.cgroup_quota(root, membership)

    def test_the_smallest_quota_up_the_tree(self):
        self.assertEqual(self.quota('/a/b', {'a/b/cpu.max': '600000 100000',
                                             'a/cpu.max': '250000 100000',
                                             'cpu.max': 'max 100000'}), 2.5)

    def test_no_limit(self):
        self.assertIsNone(self.quota('/a', {'a/cpu.max': 'max 100000'}))
        self.assertIsNone(self.quota('/nothing/here', {}))
        self.assertIsNone(cpu_threads.cgroup_quota(self.root,
                                                   os.path.join(self.root, 'absent')))

    def test_a_garbled_quota_is_a_failure(self):
        with self.assertRaises(ValueError):
            self.quota('/', {'cpu.max': 'what'})


def record(efficiency_class, size=48):
    """One SYSTEM_LOGICAL_PROCESSOR_INFORMATION_EX of a processor core."""
    return struct.pack('<IIBB', 0, size, 1, efficiency_class).ljust(size, b'\0')


class Windows(unittest.TestCase):
    def test_the_cores_of_the_highest_class_are_the_fast_ones(self):
        data = record(1) * 8 + record(0) * 4
        self.assertEqual(cpu_threads.fast_from_records(data), 8)

    def test_one_class_means_alike(self):
        self.assertIsNone(cpu_threads.fast_from_records(record(0) * 8))
        self.assertIsNone(cpu_threads.fast_from_records(b''))

    def test_a_broken_record_is_a_failure(self):
        for data in (record(1)[:-1], struct.pack('<II', 0, 0)):
            with self.subTest(length=len(data)), self.assertRaises(ValueError):
                cpu_threads.fast_from_records(data)


if __name__ == '__main__':
    unittest.main()
