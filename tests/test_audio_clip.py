# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
audio_clip (#247): reading a recording as it was recorded and as the model takes it, and the
resampler between the two. All sound here is synthetic.

Run:  ~/venv/whisper-nib-314/bin/python -m unittest tests.test_audio_clip
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import tempfile
import unittest
import wave

import numpy as np
import soundfile as sf

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import audio_clip as ac

RATES = (48000, 44100, 96000, 32000, 24000, 22050, 8000)
AMPLITUDE = 30000


def noise(frames, channels=None, seed=1):
    shape = frames if channels is None else (frames, channels)
    return np.random.default_rng(seed).integers(-32768, 32768, shape).astype(np.int16)


def tone(hz, rate, seconds=1.0):
    return np.rint(AMPLITUDE * np.sin(2 * np.pi * hz * np.arange(int(rate * seconds)) / rate)).astype(np.int16)


def level_db(samples):
    """RMS against the test tone, without the edges, where the tone starts and stops."""
    middle = samples[1000:-1000].astype(np.float64)
    return 20 * np.log10(max(1e-9, np.sqrt(np.mean(middle ** 2))) / (AMPLITUDE / np.sqrt(2)))


def gain_db(rate, hz):
    """The exact gain of the filter at `hz`, from its coefficients: what 16-bit output hides."""
    up, _down, half, table = ac._design(rate)
    taps = np.arange(1 - half, half + 1)
    total = sum(np.sum(table[p] / table[p].sum() * np.exp(-2j * np.pi * hz / rate * (taps - p / up)))
                for p in range(up)) / up
    return 20 * np.log10(max(abs(total), 1e-12))


class Folder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def write(self, name, samples, rate, subtype='PCM_16'):
        path = os.path.join(self.dir, name)
        sf.write(path, samples, rate, subtype=subtype)
        return path


class OldRecordings(Folder):
    """A 16 kHz mono 16-bit WAV gives the samples every reader before #247 got."""

    def setUp(self):
        super().setUp()
        self.samples = np.concatenate((noise(40001), np.array([-32768, 32767, 0, -1], np.int16)))
        # written the way transcription.save_recording does, and by the stdlib as other tools do
        self.by_soundfile = os.path.join(self.dir, 'a.wav')
        sf.write(self.by_soundfile, self.samples, 16000)
        self.by_wave = os.path.join(self.dir, 'b.wav')
        with wave.open(self.by_wave, 'wb') as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(16000)
            w.writeframes(self.samples.tobytes())

    def test_the_same_bits_as_the_two_old_ways_to_read(self):
        for path in (self.by_soundfile, self.by_wave):
            with wave.open(path, 'rb') as w:
                old_player = w.readframes(w.getnframes())
            old_model, rate = sf.read(path, dtype='int16')
            self.assertEqual((rate, old_player), (16000, self.samples.tobytes()))
            original = ac.read_original(path)
            self.assertEqual((original.rate, original.samples.shape), (16000, (len(self.samples), 1)))
            self.assertEqual(original.samples.tobytes(), old_player)
            model = ac.read_model(path)
            self.assertEqual((model.dtype, model.shape), (np.int16, old_model.shape))
            self.assertEqual(model.tobytes(), old_model.tobytes())

    def test_a_range_is_the_old_slice(self):
        old, _rate = sf.read(self.by_wave, start=int(0.7313 * 16000), dtype='int16')
        self.assertEqual(ac.read_original(self.by_wave, 0.7313).samples[:, 0].tobytes(), old.tobytes())
        self.assertEqual(ac.read_model(self.by_wave, 0.7313).tobytes(), old.tobytes())

    def test_a_file_cut_off_by_a_crash_gives_what_is_there(self):
        with open(self.by_wave, 'rb') as f:
            data = f.read()
        path = os.path.join(self.dir, 'cut.wav')
        with open(path, 'wb') as f:
            f.write(data[:44 + 2 * 1000])
        with wave.open(path, 'rb') as w:
            old = w.readframes(w.getnframes())
        self.assertEqual(len(old), 2000)
        self.assertEqual(ac.read_model(path).tobytes(), old)
        self.assertEqual(ac.read_original(path).samples.tobytes(), old)

    def test_info_reads_the_header(self):
        info = ac.info(self.by_wave)
        self.assertEqual(info, (16000, 1, len(self.samples), 'PCM_16'))
        self.assertEqual(info.duration, len(self.samples) / 16000)


class Originals(Folder):
    def test_flac_and_wav_give_back_what_was_recorded(self):
        for rate, channels in ((48000, 1), (48000, 2), (44100, 2), (16000, 1), (96000, 1)):
            for suffix in ac.SUFFIXES:
                samples = noise(rate // 2 + 7, channels)
                path = self.write(f'{rate}-{channels}{suffix}', samples, rate)
                got = ac.read_original(path)
                self.assertEqual(got.rate, rate)
                np.testing.assert_array_equal(got.samples, samples)
                part = ac.read_original(path, 0.1, 0.25)
                np.testing.assert_array_equal(
                    part.samples, samples[int(0.1 * rate):int(0.1 * rate) + round(0.25 * rate)])

    def test_a_format_that_int16_cannot_hold_is_refused_not_converted(self):
        for subtype in ('PCM_24', 'FLOAT', 'PCM_U8'):
            path = self.write('x.wav', np.zeros(100), 48000, subtype)
            with self.assertRaises(ac.ClipError):
                ac.read_original(path)

    def test_what_cannot_be_read_is_a_clip_error(self):
        broken = os.path.join(self.dir, 'broken.flac')
        with open(broken, 'wb') as f:
            f.write(b'fLaC, but not really')
        for path in (broken, os.path.join(self.dir, 'missing.wav'), self.dir):
            for read in (ac.info, ac.read_original, ac.read_model):
                with self.assertRaises(ac.ClipError):
                    read(path)

    def test_a_flac_whose_writer_was_killed_is_a_clip_error(self):
        """Its header has no length: libsndfile reports 2**63 - 1 frames, which nobody may allocate."""
        path, left = (os.path.join(self.dir, name) for name in ('open.flac', 'left.flac'))
        with sf.SoundFile(path, 'w', 48000, 1, 'PCM_16') as f:
            f.write(noise(480000))
            f.flush()
            with open(path, 'rb') as half, open(left, 'wb') as out:
                out.write(half.read())
        self.assertGreater(os.path.getsize(left), 100000)
        self.assertEqual(ac.info(path).frames, 480000)
        for read in (ac.info, ac.read_original, ac.read_model):
            with self.assertRaises(ac.ClipError):
                read(left)

    def test_a_range_outside_the_clip(self):
        path = self.write('x.wav', noise(48000), 48000)
        self.assertEqual(len(ac.read_original(path, 5).samples), 0)
        self.assertEqual(len(ac.read_model(path, 5)), 0)
        self.assertEqual(len(ac.read_model(path, 0.9, 5)), 1600)
        with self.assertRaises(ValueError):
            ac.read_model(path, -1)

    def test_names(self):
        self.assertTrue(ac.is_clip_name('20261223-101010-123.wav'))
        self.assertTrue(ac.is_clip_name('20261223-101010-123.FLAC'))
        self.assertFalse(ac.is_clip_name('index.tsv'))


class ForTheModel(Folder):
    def test_every_rate_and_channel_count_becomes_16k_mono(self):
        for rate in RATES + (16000,):
            for channels in (1, 2):
                samples = noise(rate + 5, channels, seed=rate)
                path = self.write('x.flac', samples, rate)
                got = ac.read_model(path)
                self.assertEqual((got.dtype, got.ndim), (np.int16, 1))
                self.assertEqual(len(got), int(np.ceil((rate + 5) * 16000 / rate)))
                np.testing.assert_array_equal(got, ac.to_model(samples, rate))

    def test_a_range_is_a_slice_of_the_whole(self):
        for rate in RATES:
            path = self.write('x.flac', noise(3 * rate, 2), rate)
            whole = ac.read_model(path)
            for start, length in ((0, 0.5), (0.001, 0.2), (1.2345, 0.7), (2.9, None), (0.5, 0.0)):
                first = int(start * 16000)
                last = len(whole) if length is None else first + round(length * 16000)
                np.testing.assert_array_equal(ac.read_model(path, start, length), whole[first:last],
                                              f'{rate} Hz, {start} s, {length} s')

    def test_a_clip_longer_than_one_read(self):
        samples = noise(ac._READ_FRAMES * 2 + 321)
        path = self.write('x.flac', samples, 48000)
        np.testing.assert_array_equal(ac.read_model(path), ac.to_model(samples, 48000))

    def test_two_channels_are_averaged(self):
        left = tone(440, 48000)
        both = np.stack((left, np.zeros_like(left)), axis=1)
        self.assertAlmostEqual(level_db(ac.to_model(both, 48000)), -6.02, delta=0.01)
        both = np.stack((left, -left), axis=1)
        self.assertEqual(np.abs(ac.to_model(both, 48000)).max(), 0)

    def test_float_and_24_bit_files_keep_their_level(self):
        for subtype in ('FLOAT', 'PCM_24'):
            for rate in (16000, 48000):
                path = self.write('x.wav', tone(1000, rate) / 32768, rate, subtype)
                self.assertAlmostEqual(level_db(ac.read_model(path)), 0, delta=0.01)


class TheFilter(unittest.TestCase):
    def test_the_pass_band_is_flat(self):
        for rate in (r for r in RATES if r > 16000):
            for hz in (0, 100, 1000, 4000, 6000, 7000, 7300):
                self.assertAlmostEqual(gain_db(rate, hz), 0, delta=0.01, msg=f'{rate} Hz, {hz} Hz')

    def test_what_would_fold_back_is_95_db_down(self):
        for rate in (r for r in RATES if r > 16000):
            for hz in np.arange(8000, rate / 2, 97):
                self.assertLess(gain_db(rate, hz), -95, f'{rate} Hz, {hz} Hz')

    def test_a_9_to_23_khz_tone_leaves_nothing_in_the_16_bit_result(self):
        for rate in (48000, 44100, 96000):
            for hz in range(9000, min(23001, rate // 2), 500):
                self.assertLessEqual(np.abs(ac.to_model(tone(hz, rate), rate)[1000:-1000]).max(), 1,
                                     f'{rate} Hz, {hz} Hz')

    def test_tones_in_the_pass_band_keep_their_level(self):
        for rate in (48000, 44100):
            for hz in (200, 3000, 7000):
                self.assertAlmostEqual(level_db(ac.to_model(tone(hz, rate), rate)), 0, delta=0.01)

    def test_no_delay(self):
        """The same tone sampled at 16 kHz directly: equal sample by sample, not merely shifted."""
        for rate in RATES:
            for hz in (50, 997, 3000):
                got, want = ac.to_model(tone(hz, rate), rate), tone(hz, 16000)
                self.assertEqual(len(got), len(want))
                error = np.abs(got.astype(int) - want)[1000:-1000].max()
                self.assertLessEqual(error, 3, f'{rate} Hz, {hz} Hz')

    def test_rounded_to_the_nearest_sample_value(self):
        """Rounding error only: evenly spread over one step it is 0.29, cut off it would be 0.58."""
        want = AMPLITUDE * np.sin(2 * np.pi * 997 * np.arange(16000) / 16000)
        error = (ac.to_model(tone(997, 48000), 48000) - want)[1000:-1000]
        self.assertLess(np.sqrt(np.mean(error ** 2)), 0.45)

    def test_the_arithmetic_is_exact(self):
        """Integer coefficients whose sums stay below 2**53: the reason a result does not depend on
        the block sizes, the machine or the BLAS library."""
        for rate in RATES:
            _up, _down, _half, table = ac._design(rate)
            np.testing.assert_array_equal(table, np.rint(table))
            np.testing.assert_array_equal(table.sum(axis=1), ac._SCALE)
            self.assertLess(np.abs(table).sum(axis=1).max() * 32768 * 2, 2 ** 53)

    def test_a_constant_stays_the_same(self):
        for rate in RATES:
            got = ac.to_model(np.full(rate, 12345, np.int16), rate)
            self.assertEqual(set(got[500:-500].tolist()), {12345})

    def test_full_scale_is_clipped_not_wrapped(self):
        square = np.where(np.arange(48000) // 48 % 2, 32767, -32768).astype(np.int16)
        got = ac.to_model(square, 48000)
        self.assertEqual((got.min(), got.max()), (-32768, 32767))
        middle = got[8 + 16 * 100::16]          # the middle of every half period
        self.assertTrue((np.abs(np.diff(np.sign(middle.astype(int)))) == 2).all())


class BlockByBlock(unittest.TestCase):
    def test_any_blocks_give_the_whole_bit_for_bit(self):
        rng = np.random.default_rng(5)
        for rate in RATES + (16000,):
            for channels in (1, 2):
                samples = noise(rate, channels, seed=rate)
                whole = ac.to_model(samples, rate)
                for sizes in ([rate * 30 // 1000] * 40, [1] * 50 + [997] * 200,
                              rng.integers(0, 3000, 200).tolist()):
                    resampler, out, at = ac.Resampler(rate, channels), [], 0
                    for size in sizes:
                        out.append(resampler.push(samples[at:at + size]))
                        at += size
                    out += [resampler.push(samples[at:]), resampler.finish()]
                    np.testing.assert_array_equal(np.concatenate(out), whole, f'{rate} Hz')

    def test_a_block_comes_out_with_at_most_the_stated_delay(self):
        for rate in (48000, 44100, 16000):
            resampler = ac.Resampler(rate)
            self.assertLess(resampler.latency_s, 0.005)
            got = len(resampler.push(noise(rate)))
            self.assertGreaterEqual(got, int((1 - resampler.latency_s) * 16000))

    def test_a_long_recording_keeps_no_old_sound(self):
        resampler = ac.Resampler(48000)
        for _ in range(100):
            resampler.push(noise(1440))
        self.assertLess(len(resampler._buffer), 1000)

    def test_misuse_is_an_error(self):
        resampler = ac.Resampler(48000)
        with self.assertRaises(ValueError):
            resampler.push(np.zeros(10))                        # float samples
        with self.assertRaises(ValueError):
            resampler.push(np.zeros((10, 2), np.int16))         # stereo into a mono resampler
        self.assertEqual(len(resampler.finish()), 0)
        with self.assertRaises(ValueError):
            resampler.push(np.zeros(10, np.int16))
        for rate in (0, 100, 10 ** 6, 44100.5):
            with self.assertRaises(ValueError):
                ac.Resampler(rate)


if __name__ == '__main__':
    unittest.main()
