# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
token_rate (#27): the ring of output token rates behind the status page's chart, kept in the
compact binary file `token-rate.bin` (struct, little endian, a version header, at most 500
records).

Temp dirs only: never the user's real token-rate.bin.

Run:  ~/venv/whisper-writer/bin/python -m unittest tests.test_token_rate
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import shutil
import struct
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import app_paths  # noqa: E402
from whisperwriter import token_rate  # noqa: E402


class StoreCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.mkdtemp(prefix='wwtokenrate')
        self.addCleanup(shutil.rmtree, folder, True)
        self.path = os.path.join(folder, 'token-rate.bin')

    def store(self):
        return token_rate.TokenRateStore(self.path)


class RoundTrip(StoreCase):
    def test_records_come_back_in_order_from_a_new_store(self):
        first = self.store()
        for rate in (12.5, 30.0, 7.25):
            first.record(rate)
        self.assertEqual(self.store().rates(), [12.5, 30.0, 7.25])

    def test_a_missing_file_is_an_empty_ring(self):
        self.assertEqual(self.store().rates(), [])

    def test_the_file_is_little_endian_with_a_versioned_header(self):
        self.store().record(2.0)
        with open(self.path, 'rb') as f:
            data = f.read()
        magic, version, count = struct.unpack_from('<4sBH', data, 0)
        self.assertEqual((magic, version, count), (b'WNTR', 1, 1))
        self.assertEqual(len(data), struct.calcsize('<4sBH') + struct.calcsize('<f'))
        self.assertEqual(struct.unpack_from('<f', data, struct.calcsize('<4sBH'))[0], 2.0)

    def test_recent_returns_only_the_last_n(self):
        store = self.store()
        for rate in range(1, 11):
            store.record(float(rate))
        self.assertEqual(store.rates(3), [8.0, 9.0, 10.0])
        self.assertEqual(store.rates(50), [float(n) for n in range(1, 11)])


class RingCap(StoreCase):
    def test_the_ring_keeps_at_most_500_records_and_drops_the_oldest(self):
        store = self.store()
        for n in range(token_rate.MAX_RECORDS + 25):
            store.record(float(n))
        self.assertEqual(len(store.rates()), token_rate.MAX_RECORDS)     # in memory too
        rates = self.store().rates()
        self.assertEqual(len(rates), token_rate.MAX_RECORDS)
        self.assertEqual(rates[0], 25.0)
        self.assertEqual(rates[-1], float(token_rate.MAX_RECORDS + 24))
        self.assertEqual(os.path.getsize(self.path),
                         struct.calcsize('<4sBH') + token_rate.MAX_RECORDS * struct.calcsize('<f'))

    def test_the_cap_is_500(self):
        self.assertEqual(token_rate.MAX_RECORDS, 500)
        self.assertEqual(token_rate.LENGTHS[-1], token_rate.MAX_RECORDS)


class Corrupt(StoreCase):
    def write(self, data):
        with open(self.path, 'wb') as f:
            f.write(data)

    def test_garbage_starts_empty_and_never_raises(self):
        for data in (b'', b'x', b'WNTR', b'not a token rate file at all', b'WNTR\x01',
                     b'\x00' * 300):
            self.write(data)
            self.assertEqual(self.store().rates(), [], data)

    def test_a_short_file_starts_empty(self):
        self.store().record(1.0)
        self.store().record(2.0)
        with open(self.path, 'rb') as f:
            data = f.read()
        self.write(data[:-2])
        self.assertEqual(self.store().rates(), [])

    def test_an_unknown_version_starts_empty(self):
        self.write(struct.pack('<4sBH', b'WNTR', 2, 1) + struct.pack('<f', 1.0))
        self.assertEqual(self.store().rates(), [])

    def test_a_count_above_the_cap_starts_empty(self):
        count = token_rate.MAX_RECORDS + 1
        self.write(struct.pack('<4sBH', b'WNTR', 1, count) + struct.pack(f'<{count}f', *[1.0] * count))
        self.assertEqual(self.store().rates(), [])

    def test_a_nan_or_negative_record_is_dropped_by_the_reader_not_a_crash(self):
        self.write(struct.pack('<4sBH', b'WNTR', 1, 3)
                   + struct.pack('<3f', float('nan'), -4.0, 9.0))
        self.assertEqual(self.store().rates(), [9.0])

    def test_recording_after_garbage_starts_a_fresh_file(self):
        self.write(b'garbage garbage')
        store = self.store()
        store.record(5.0)
        self.assertEqual(self.store().rates(), [5.0])

    def test_an_unwritable_folder_never_breaks_recording(self):
        blocked = os.path.join(os.path.dirname(self.path), 'file')
        with open(blocked, 'w', encoding='utf-8') as f:
            f.write('x')
        store = token_rate.TokenRateStore(os.path.join(blocked, 'token-rate.bin'))
        store.record(3.0)                       # the write fails quietly
        self.assertEqual(store.rates(), [3.0])  # and the session still has it


class FromTiming(StoreCase):
    """Only a take with a token count is a data point (API mode has none)."""

    def test_a_take_with_tokens_records_tokens_per_second(self):
        store = self.store()
        self.assertTrue(store.record_timing({'seconds': 2.0, 'audio_s': 7.5, 'tokens': 42}))
        self.assertEqual(store.rates(), [21.0])

    def test_a_take_without_a_token_count_is_not_recorded(self):
        store = self.store()
        for timing in ({'seconds': 1.0, 'audio_s': 5.0, 'tokens': None},
                       {'seconds': 1.0, 'audio_s': 5.0},
                       {'seconds': None, 'audio_s': 5.0, 'tokens': 10},
                       {'seconds': 0.0, 'audio_s': 5.0, 'tokens': 10},
                       {}):
            self.assertFalse(store.record_timing(timing), timing)
        self.assertEqual(store.rates(), [])
        self.assertFalse(os.path.exists(self.path))

    def test_a_take_of_zero_tokens_is_a_real_rate_of_zero(self):
        store = self.store()
        self.assertTrue(store.record_timing({'seconds': 1.0, 'audio_s': 1.0, 'tokens': 0}))
        self.assertEqual(store.rates(), [0.0])


class Median(unittest.TestCase):
    """The reference line of the chart (#95): the usual speed, not pulled by one slow take."""

    def test_nothing_has_no_median(self):
        self.assertIsNone(token_rate.median([]))

    def test_one_value_is_its_own_median(self):
        self.assertEqual(token_rate.median([37.5]), 37.5)

    def test_an_odd_count_takes_the_middle_value_whatever_the_order(self):
        self.assertEqual(token_rate.median([30.0, 10.0, 20.0]), 20.0)
        self.assertEqual(token_rate.median([5.0, 1.0, 9.0, 3.0, 7.0]), 5.0)

    def test_an_even_count_takes_the_mean_of_the_two_middle_values(self):
        self.assertEqual(token_rate.median([40.0, 10.0, 20.0, 30.0]), 25.0)
        self.assertEqual(token_rate.median([10.0, 11.0]), 10.5)

    def test_all_values_equal(self):
        self.assertEqual(token_rate.median([42.0] * 7), 42.0)
        self.assertEqual(token_rate.median([42.0] * 8), 42.0)

    def test_an_extreme_value_does_not_pull_the_median_but_does_pull_the_mean(self):
        rates = [40.0, 41.0, 39.0, 40.0, 42.0, 38.0, 40.0, 2.0]     # one CPU-retry crawl
        self.assertEqual(token_rate.median(rates), 40.0)
        self.assertLess(token_rate.mean(rates), token_rate.median(rates) - 4)

    def test_the_input_is_not_reordered(self):
        rates = [3.0, 1.0, 2.0]
        token_rate.median(rates)
        self.assertEqual(rates, [3.0, 1.0, 2.0])


class Mean(unittest.TestCase):
    def test_nothing_has_no_mean(self):
        self.assertIsNone(token_rate.mean([]))

    def test_the_arithmetic_mean(self):
        self.assertEqual(token_rate.mean([10.0, 20.0, 60.0]), 30.0)


class RollingMedian(unittest.TestCase):
    """The trend curve (#95): the median of the last `window` records at each record."""

    def test_nothing_gives_nothing(self):
        self.assertEqual(token_rate.rolling_median([]), [])

    def test_the_default_window_is_about_ten(self):
        self.assertEqual(token_rate.ROLLING_WINDOW, 10)

    def test_one_value_per_record_so_the_curve_lines_up_with_the_points(self):
        for count in (1, 2, 9, 10, 11, 60):
            self.assertEqual(len(token_rate.rolling_median([float(i) for i in range(count)])),
                             count)

    def test_fewer_records_than_the_window_use_what_there_is(self):
        # the window is only 3 records wide at the third record; it never waits to be full
        self.assertEqual(token_rate.rolling_median([10.0, 30.0, 20.0], window=10),
                         [10.0, 20.0, 20.0])

    def test_a_full_window_slides_one_record_at_a_time(self):
        rates = [1.0, 9.0, 5.0, 3.0, 7.0]
        # windows: [1] [1 9] [1 9 5] [9 5 3] [5 3 7]
        self.assertEqual(token_rate.rolling_median(rates, window=3), [1.0, 5.0, 5.0, 5.0, 5.0])

    def test_all_values_equal(self):
        self.assertEqual(token_rate.rolling_median([42.0] * 25), [42.0] * 25)

    def test_an_extreme_value_is_not_followed(self):
        rates = [40.0] * 5 + [1.0] + [40.0] * 5
        self.assertEqual(token_rate.rolling_median(rates, window=5), [40.0] * 11)

    def test_a_step_change_is_followed_after_half_a_window(self):
        rates = [20.0] * 10 + [40.0] * 10
        curve = token_rate.rolling_median(rates, window=5)
        self.assertEqual(curve[9], 20.0)            # the last record before the step
        self.assertEqual(curve[11], 20.0)           # 2 of 5 new: still the old level
        self.assertEqual(curve[12], 40.0)           # 3 of 5 new: the jump, not a slope
        self.assertEqual(curve[-1], 40.0)

    def test_an_even_window_of_records_averages_the_middle_pair(self):
        self.assertEqual(token_rate.rolling_median([10.0, 20.0, 30.0, 50.0], window=4)[-1], 25.0)

    def test_a_window_below_one_is_one_record_so_the_curve_is_the_data(self):
        self.assertEqual(token_rate.rolling_median([3.0, 1.0, 2.0], window=0), [3.0, 1.0, 2.0])


class Location(unittest.TestCase):
    def test_the_file_lives_in_the_user_data_dir_next_to_the_other_state(self):
        path = app_paths.token_rate_path({'APPDATA': '/appdata'})
        self.assertEqual(os.path.basename(path), 'token-rate.bin')
        self.assertEqual(os.path.dirname(path), app_paths.user_data_dir({'APPDATA': '/appdata'}))


if __name__ == '__main__':
    unittest.main()
