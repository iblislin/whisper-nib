# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
src/whisperwriter/api_timing.py (#47): the W3C `traceparent` the app sends with each dictation
request to a self-hosted server, the parsing of the reply's `Server-Timing`, and the split of
the app's own total into network / queue / decode.

Run: ~/venv/whisper-nib-314/bin/python -m unittest tests.test_api_timing
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import math
import os
import re
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import api_timing as at  # noqa: E402

# W3C Trace Context, level 1: version "-" trace-id "-" parent-id "-" trace-flags, lower-case hex.
TRACEPARENT = re.compile(r'^[0-9a-f]{2}-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$')


class Traceparent(unittest.TestCase):
    def test_the_header_has_the_w3c_shape(self):
        header, trace_id = at.make_traceparent()
        self.assertRegex(header, TRACEPARENT)
        self.assertEqual(len(header), 55)
        self.assertTrue(header.startswith('00-' + trace_id + '-'))
        self.assertRegex(trace_id, r'^[0-9a-f]{32}$')

    def test_the_trace_is_sampled(self):
        # the app asks the server to record this trace: flags 01 (the sampled bit)
        self.assertTrue(at.make_traceparent()[0].endswith('-01'))

    def test_neither_id_is_all_zero(self):
        # an all-zero trace id or parent id is invalid; a random id is that with probability
        # 2**-64, so force the source to return zeros and require a retry
        calls = iter([b'\x00' * 16, b'\x01' * 16, b'\x00' * 8, b'\x02' * 8])
        header, trace_id = at.make_traceparent(randbytes=lambda n: next(calls))
        self.assertEqual(trace_id, '01' * 16)
        self.assertEqual(header, '00-' + '01' * 16 + '-' + '02' * 8 + '-01')

    def test_every_dictation_gets_its_own_trace_id(self):
        ids = {at.make_traceparent()[1] for _ in range(50)}
        self.assertEqual(len(ids), 50)

    def test_a_given_trace_id_is_kept_with_a_fresh_span_id(self):
        first, trace_id = at.make_traceparent()
        second, same = at.make_traceparent(trace_id=trace_id)
        self.assertEqual(same, trace_id)
        self.assertNotEqual(first.split('-')[2], second.split('-')[2])

    def test_parse_reads_back_what_make_wrote(self):
        header, trace_id = at.make_traceparent()
        parsed = at.parse_traceparent(header)
        self.assertEqual(parsed.trace_id, trace_id)
        self.assertEqual(parsed.span_id, header.split('-')[2])
        self.assertEqual(parsed.flags, 1)

    def test_parse_accepts_the_spec_example(self):
        parsed = at.parse_traceparent('00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01')
        self.assertEqual(parsed.trace_id, '0af7651916cd43dd8448eb211c80319c')
        self.assertEqual(parsed.span_id, 'b7ad6b7169203331')

    def test_parse_refuses_what_is_not_a_traceparent(self):
        good = '00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01'
        for bad in (None, '', 5, good.upper(), good[:-1], good + '0', good + '-extra',
                    '00-' + '0' * 32 + '-b7ad6b7169203331-01',        # trace id all zero
                    '00-0af7651916cd43dd8448eb211c80319c-' + '0' * 16 + '-01',   # span id zero
                    'ff-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01',   # version ff
                    '00-0af7651916cd43dd8448eb211c80319g-b7ad6b7169203331-01',   # not hex
                    '00_0af7651916cd43dd8448eb211c80319c_b7ad6b7169203331_01'):
            self.assertIsNone(at.parse_traceparent(bad), repr(bad))


class ServerTimingParse(unittest.TestCase):
    def test_queue_and_decode_come_back_in_seconds(self):
        # `dur` is in milliseconds (Server-Timing spec)
        self.assertEqual(at.parse_server_timing('queue;dur=12.5, decode;dur=1840'),
                         {'queue': 0.0125, 'decode': 1.84})

    def test_whitespace_and_case_of_the_names_do_not_matter(self):
        self.assertEqual(at.parse_server_timing('  Queue ; dur=1 ,DECODE;dur=2  '),
                         {'queue': 0.001, 'decode': 0.002})

    def test_a_quoted_dur_and_a_desc_with_a_comma_and_semicolon(self):
        header = 'queue;dur="3";desc="a, b; c", decode;desc=x;dur=4'
        self.assertEqual(at.parse_server_timing(header), {'queue': 0.003, 'decode': 0.004})

    def test_a_metric_without_dur_is_present_but_unknown(self):
        self.assertEqual(at.parse_server_timing('cache, decode;dur=5'),
                         {'cache': None, 'decode': 0.005})

    def test_a_dur_that_is_not_a_usable_duration_is_unknown(self):
        for dur in ('abc', '', '-1', 'nan', 'inf', '1e999', '1.2.3'):
            self.assertEqual(at.parse_server_timing('queue;dur=%s' % dur), {'queue': None}, dur)

    def test_the_first_of_a_repeated_metric_wins(self):
        self.assertEqual(at.parse_server_timing('decode;dur=1, decode;dur=2'),
                         {'decode': 0.001})

    def test_nothing_usable_is_an_empty_mapping(self):
        for value in (None, '', '   ', ',,', ';dur=3', 5, b'queue;dur=1'):
            self.assertEqual(at.parse_server_timing(value), {}, repr(value))

    def test_a_malformed_part_does_not_spoil_the_others(self):
        self.assertEqual(at.parse_server_timing('"bad name";dur=1, decode;dur=7'),
                         {'decode': 0.007})


class Split(unittest.TestCase):
    def test_network_is_the_total_minus_the_server_time(self):
        timing = at.split(2.5, {'queue': 0.1, 'decode': 1.9}, trace_id='ab' * 16)
        self.assertEqual(timing.trace_id, 'ab' * 16)
        self.assertEqual(timing.total_s, 2.5)
        self.assertEqual(timing.queue_s, 0.1)
        self.assertEqual(timing.decode_s, 1.9)
        self.assertAlmostEqual(timing.network_s, 0.5)

    def test_a_server_that_reports_more_than_the_total_gives_zero_not_a_negative(self):
        timing = at.split(1.0, {'queue': 0.5, 'decode': 0.9})
        self.assertEqual(timing.network_s, 0.0)

    def test_without_both_metrics_there_is_no_network_time(self):
        # with only `decode` the queue wait would be counted as network: say nothing instead
        for server in ({}, {'decode': 1.0}, {'queue': 1.0}, {'queue': None, 'decode': 1.0},
                       {'queue': 0.1, 'decode': None}):
            timing = at.split(2.0, server)
            self.assertIsNone(timing.network_s, server)
            self.assertEqual(timing.total_s, 2.0)
        only = at.split(2.0, {'decode': 1.0})
        self.assertEqual(only.decode_s, 1.0)
        self.assertIsNone(only.queue_s)

    def test_an_unusable_total_is_no_timing_at_all(self):
        for bad in (None, -1.0, math.nan, math.inf, True, '2'):
            self.assertIsNone(at.split(bad, {'queue': 0.1, 'decode': 0.2}), repr(bad))

    def test_as_dict_is_plain_data_without_a_content_field(self):
        timing = at.split(2.0, {'queue': 0.5, 'decode': 1.0}, trace_id='cd' * 16)
        self.assertEqual(timing.as_dict(), {'trace_id': 'cd' * 16, 'total_s': 2.0,
                                            'queue_s': 0.5, 'decode_s': 1.0, 'network_s': 0.5})


class Note(unittest.TestCase):
    """The hand-over from the thread that called the API to the recorder that reports it: a
    thread-local like decode_log's, so no signature in the pinned modules changes."""

    def test_take_returns_what_was_noted_once(self):
        timing = at.split(1.0, {'queue': 0.1, 'decode': 0.2})
        at.note(timing)
        self.assertIs(at.take(), timing)
        self.assertIsNone(at.take())

    def test_a_note_is_per_thread(self):
        import threading
        at.note(at.split(1.0, {}))
        seen = []
        worker = threading.Thread(target=lambda: seen.append(at.take()))
        worker.start()
        worker.join()
        self.assertEqual(seen, [None])
        self.assertIsNotNone(at.take())


if __name__ == '__main__':
    unittest.main()
