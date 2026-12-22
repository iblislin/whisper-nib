# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#14: the energy-based sentence cutter of the offline transcriber.

Every signal is synthetic: a 440 Hz tone at -20 dBFS stands for speech, Gaussian noise at
-70 dBFS for silence. No recording is read.

Run: QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_transcript_segmenter
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import sys
import tempfile
import unittest

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter.transcripts import segmenter  # noqa: E402

RATE = 16000
_RNG = np.random.default_rng(14)


def tone(seconds, dbfs=-20.0):
    t = np.arange(int(round(seconds * RATE))) / RATE
    peak = 10 ** (dbfs / 20) * np.sqrt(2) * 32768
    return (peak * np.sin(2 * np.pi * 440 * t)).astype(np.int16)


def silence(seconds, dbfs=-70.0):
    rms = 10 ** (dbfs / 20) * 32768
    return (_RNG.standard_normal(int(round(seconds * RATE))) * rms).astype(np.int16)


def concat(*parts):
    return np.concatenate(parts)


class FrameLevels(unittest.TestCase):
    def test_tone_level_and_frame_count(self):
        levels = segmenter.frame_levels(tone(1.0))
        self.assertEqual(len(levels), 34)   # ceil(16000 / 480): the last frame is partial
        self.assertAlmostEqual(float(levels[5]), -20.0, delta=0.5)

    def test_silent_frame_is_far_below_a_tone(self):
        self.assertLess(float(segmenter.frame_levels(silence(1.0))[3]), -60.0)

    def test_digital_silence_is_finite(self):
        levels = segmenter.frame_levels(np.zeros(RATE, dtype=np.int16))
        self.assertTrue(np.all(np.isfinite(levels)))


class SplitSentences(unittest.TestCase):
    def test_two_tones_split_at_the_pause(self):
        sig = concat(tone(2.0), silence(1.0), tone(3.0))
        spans = segmenter.split_sentences(sig)
        self.assertEqual(len(spans), 2)
        self.assertAlmostEqual(spans[1].start / 16000, 3.0 - 0.2, delta=0.04)

    def test_no_silence_hard_cut_at_ten_seconds(self):
        spans = segmenter.split_sentences(tone(25.0))
        self.assertTrue(all((s.end - s.start) / 16000 <= 10.0 + 1e-9 for s in spans))
        self.assertEqual(spans[0].start, 0)
        self.assertEqual(spans[-1].end, 25 * 16000)

    def test_long_sentence_cut_at_longest_internal_pause(self):
        sig = concat(tone(6.0), silence(0.3), tone(6.0))   # 0.3 s < SILENCE_MS: one island of 12.3 s
        spans = segmenter.split_sentences(sig)
        self.assertEqual(len(spans), 2)
        self.assertAlmostEqual(spans[0].end / 16000, 6.15, delta=0.25)

    def test_all_silence_gives_no_spans(self):
        self.assertEqual(segmenter.split_sentences(silence(5.0)), [])

    def test_exact_zero_input_gives_no_spans(self):
        self.assertEqual(segmenter.split_sentences(np.zeros(5 * RATE, dtype=np.int16)), [])

    def test_exact_zero_gaps_do_not_hide_the_pauses_of_the_speech(self):
        # more than 10 % of the file is digital silence (a muted stretch, a silent gap): the
        # noise floor must still come from the audible frames, so the -45 dBFS room tone between
        # the phrases counts as a pause and the file is cut there, not at the 10 s cap
        gap = np.zeros(3 * RATE, dtype=np.int16)
        room = silence(1.0, dbfs=-45.0)
        sig = concat(tone(3.0), room, tone(3.0), gap, tone(3.0), room, tone(3.0), gap)
        self.assertGreater(2 * len(gap) / len(sig), 0.10)
        spans = segmenter.split_sentences(sig)
        self.assertEqual(len(spans), 4)
        self.assertTrue(all((s.end - s.start) / RATE < 4.0 for s in spans))

    def test_digital_silence_is_never_speech_whatever_the_rest(self):
        # a file that is mostly zeros with one quiet sentence: the sentence is found, the zeros are not
        sig = concat(np.zeros(8 * RATE, dtype=np.int16), tone(2.0, dbfs=-50.0),
                     np.zeros(8 * RATE, dtype=np.int16))
        spans = segmenter.split_sentences(sig)
        self.assertEqual(len(spans), 1)
        self.assertAlmostEqual(spans[0].start / RATE, 8.0 - 0.2, delta=0.04)

    def test_very_short_file(self):
        self.assertEqual(len(segmenter.split_sentences(tone(0.4))), 1)

    def test_short_click_is_dropped(self):
        self.assertEqual(segmenter.split_sentences(concat(silence(2), tone(0.06), silence(2))), [])

    def test_padding_never_overlaps_neighbour(self):
        spans = segmenter.split_sentences(concat(tone(1), silence(0.6), tone(1)))
        self.assertLessEqual(spans[0].end, spans[1].start)

    def test_start_at_skips_finished_spans(self):
        sig = concat(tone(2.0), silence(1.0), tone(3.0))
        first = segmenter.split_sentences(sig)[0]
        self.assertEqual(len(segmenter.split_sentences(sig, start_at=first.end)), 1)

    def test_memmap_input(self):
        sig = concat(tone(2.0), silence(1.0), tone(3.0), silence(1.0), tone(0.8))
        expected = segmenter.split_sentences(sig)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'x.pcm')
            sig.tofile(path)
            mm = np.memmap(path, dtype=np.int16, mode='r')
            self.assertEqual(segmenter.split_sentences(mm), expected)
            del mm
        self.assertEqual(len(expected), 3)

    def test_gap_just_under_silence_ms_is_bridged(self):
        spans = segmenter.split_sentences(concat(tone(1), silence(0.4), tone(1)))
        self.assertEqual(len(spans), 1)

    def test_gap_over_silence_ms_splits(self):
        spans = segmenter.split_sentences(concat(tone(1), silence(0.6), tone(1)))
        self.assertEqual(len(spans), 2)

    def test_pause_straddling_the_sixty_second_block_boundary(self):
        # frame_levels works in 60 s blocks; a block edge must not hide or invent a pause
        sig = concat(tone(59.5), silence(1.2), tone(5.0))
        spans = segmenter.split_sentences(sig)
        self.assertEqual(len(spans), 7)   # 59.5 s -> 6 hard-cut pieces, then the 5 s sentence
        self.assertAlmostEqual(spans[-1].start / 16000, 60.7 - 0.2, delta=0.04)

    def test_empty_input(self):
        self.assertEqual(segmenter.split_sentences(np.zeros(0, dtype=np.int16)), [])

    def test_padded_span_never_exceeds_ten_seconds(self):
        # 9.9 s of speech after a pause: raw span fits, raw span + 2 x 200 ms padding would not
        sig = concat(tone(1.0), silence(1.0), tone(9.9), silence(1.0), tone(1.0))
        for s in segmenter.split_sentences(sig):
            self.assertLessEqual((s.end - s.start) / 16000, 10.0 + 1e-9)

    def test_spans_are_in_order_and_inside_the_stream(self):
        sig = concat(tone(1), silence(2), tone(1), silence(2), tone(1))
        spans = segmenter.split_sentences(sig)
        self.assertEqual(len(spans), 3)
        for a, b in zip(spans, spans[1:]):
            self.assertLessEqual(a.end, b.start)
        self.assertGreaterEqual(spans[0].start, 0)
        self.assertLessEqual(spans[-1].end, len(sig))


if __name__ == '__main__':
    unittest.main()
