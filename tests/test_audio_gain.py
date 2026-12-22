# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#83: every take is multiplied by ONE constant gain so its peak is -1 dBFS before it reaches
a backend (whole-clip peak normalisation, not compression, not per-frame AGC). On by default
(recording_options.normalise_audio); a gain ceiling keeps a near-silent take from being blown
up into noise; silence and very short takes are left alone; the saved recording keeps the
original audio.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_audio_gain
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import io
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import numpy as np
import soundfile as sf

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from whisperwriter import audio_gain  # noqa: E402
from whisperwriter import config_models  # noqa: E402
from whisperwriter import transcription as tr  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

TARGET_PEAK = 32767 * 10 ** (-1 / 20)        # -1 dBFS in int16 steps, 29204.5
RATE = 16000


def tone(peak, seconds=1.0):
    """A sine of the given int16 peak."""
    t = np.arange(int(RATE * seconds)) / RATE
    return np.round(peak * np.sin(2 * np.pi * 220 * t)).astype(np.int16)


def peak_of(samples):
    return int(np.abs(samples.astype(np.int32)).max())


class GainMaths(unittest.TestCase):
    def test_a_quiet_take_is_brought_to_minus_one_dbfs(self):
        quiet = tone(3277)                              # -20 dBFS
        loud = audio_gain.peak_normalise(quiet)
        self.assertAlmostEqual(peak_of(loud), TARGET_PEAK, delta=1)
        self.assertEqual(loud.dtype, np.int16)

    def test_one_gain_for_the_whole_take(self):
        quiet = tone(3277)
        loud = audio_gain.peak_normalise(quiet)
        gain = peak_of(loud) / peak_of(quiet)
        np.testing.assert_allclose(loud, quiet * gain, atol=1.0)

    def test_a_take_louder_than_the_target_comes_down_to_it(self):
        loud = audio_gain.peak_normalise(tone(32767))
        self.assertAlmostEqual(peak_of(loud), TARGET_PEAK, delta=1)

    def test_the_input_is_not_changed(self):
        original = tone(3277)
        before = original.copy()
        audio_gain.peak_normalise(original)
        np.testing.assert_array_equal(original, before)

    def test_the_gain_is_capped_at_thirty_db(self):
        near_silent = tone(10)
        out = audio_gain.peak_normalise(near_silent)
        self.assertAlmostEqual(peak_of(out), 10 * 10 ** (30 / 20), delta=1)
        self.assertLess(peak_of(out), 400)

    def test_all_zero_audio_is_untouched(self):
        zeros = np.zeros(RATE, dtype=np.int16)
        out = audio_gain.peak_normalise(zeros)
        np.testing.assert_array_equal(out, zeros)
        self.assertEqual(out.dtype, np.int16)

    def test_a_very_short_take_is_untouched(self):
        short = tone(3277, seconds=0.05)
        np.testing.assert_array_equal(audio_gain.peak_normalise(short), short)

    def test_the_most_negative_sample_does_not_wrap_around(self):
        samples = np.zeros(RATE, dtype=np.int16)
        samples[100], samples[200] = -32768, 32767
        out = audio_gain.peak_normalise(samples)
        self.assertLess(out[100], 0)
        self.assertGreater(out[200], 0)
        self.assertLessEqual(peak_of(out), 32767)

    def test_no_sample_can_leave_the_int16_range(self):
        rng = np.random.default_rng(1)
        for peak in (1, 50, 3000, 20000, 32767):
            samples = rng.integers(-peak, peak + 1, RATE).astype(np.int16)
            out = audio_gain.peak_normalise(samples)
            self.assertEqual(out.dtype, np.int16)
            self.assertLessEqual(int(np.abs(out.astype(np.int32)).max()), 32767)

    def test_the_sign_of_every_sample_is_kept(self):
        quiet = tone(3277)
        out = audio_gain.peak_normalise(quiet)
        np.testing.assert_array_equal(np.sign(out), np.sign(quiet))


class Setting(unittest.TestCase):
    def test_on_by_default(self):
        self.assertIs(config_models.Config().recording_options.normalise_audio, True)

    def test_a_file_without_the_key_loads_as_on(self):
        self.assertIs(config_models.lookup(
            config_models.Config().model_dump(), ('recording_options', 'normalise_audio'), None),
            True)


class FakeFasterWhisper:
    def __init__(self):
        self.audio = []

    def transcribe(self, **kwargs):
        self.audio.append(kwargs['audio'])
        return iter([SimpleNamespace(text=' ok', end=1.0)]), SimpleNamespace(language='zh')


class FakeCpp:
    def __init__(self):
        self.audio = []
        self.opts = {}

    def transcribe(self, audio, rate):
        self.audio.append(audio)
        return ' ok'


class Backends(unittest.TestCase):
    def setUp(self):
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        self.cm = cm
        for patch in (mock.patch.object(ConfigManager, '_instance', cm),
                      mock.patch.object(ConfigManager, 'console_print', lambda message: None)):
            patch.start()
            self.addCleanup(patch.stop)
        self.quiet = tone(3277)

    def test_faster_whisper_gets_the_normalised_take(self):
        model = FakeFasterWhisper()
        tr.transcribe_local(self.quiet, model)
        self.assertAlmostEqual(float(np.abs(model.audio[0]).max()) * 32768, TARGET_PEAK, delta=2)

    def test_whispercpp_gets_the_normalised_take(self):
        self.cm.config['model_options']['local']['backend'] = 'whispercpp'
        model = FakeCpp()
        with mock.patch.object(tr, '_adopt_whispercpp_options'):
            tr.transcribe_local(self.quiet, model)
        self.assertEqual(model.audio[0].dtype, np.int16)
        self.assertAlmostEqual(peak_of(model.audio[0]), TARGET_PEAK, delta=1)

    def test_the_api_gets_the_normalised_take(self):
        sent = {}

        def create(**request):
            sent['wav'] = request['file'][1].read()
            return SimpleNamespace(text='ok')

        client = SimpleNamespace(audio=SimpleNamespace(transcriptions=SimpleNamespace(create=create)))
        with mock.patch.object(tr, 'OpenAI', lambda **kwargs: client), \
                mock.patch.dict(os.environ, {'OPENAI_API_KEY': 'sk-test'}):     # OpenAI needs one (#129)
            tr.transcribe_api(self.quiet)
        samples, _rate = sf.read(io.BytesIO(sent['wav']), dtype='int16')
        self.assertAlmostEqual(peak_of(samples), TARGET_PEAK, delta=1)

    def test_with_the_switch_off_the_audio_is_unchanged(self):
        self.cm.config['recording_options']['normalise_audio'] = False
        model = FakeFasterWhisper()
        tr.transcribe_local(self.quiet, model)
        np.testing.assert_array_equal(model.audio[0], self.quiet.astype(np.float32) / 32768.0)
        self.cm.config['model_options']['local']['backend'] = 'whispercpp'
        cpp = FakeCpp()
        with mock.patch.object(tr, '_adopt_whispercpp_options'):
            tr.transcribe_local(self.quiet, cpp)
        self.assertIs(cpp.audio[0], self.quiet)

    def test_the_setting_is_read_again_for_every_take(self):
        model = FakeFasterWhisper()
        tr.transcribe_local(self.quiet, model)
        self.cm.config['recording_options']['normalise_audio'] = False
        tr.transcribe_local(self.quiet, model)
        self.cm.config['recording_options']['normalise_audio'] = True
        tr.transcribe_local(self.quiet, model)
        peaks = [float(np.abs(a).max()) * 32768 for a in model.audio]
        self.assertAlmostEqual(peaks[0], TARGET_PEAK, delta=2)
        self.assertAlmostEqual(peaks[1], peak_of(self.quiet), delta=1)
        self.assertAlmostEqual(peaks[2], TARGET_PEAK, delta=2)

    def test_each_take_is_normalised_on_its_own(self):
        model = FakeFasterWhisper()
        for peak in (1000, 6000, 20000):
            tr.transcribe_local(tone(peak), model)
        peaks = [float(np.abs(a).max()) * 32768 for a in model.audio]
        for value in peaks:
            self.assertAlmostEqual(value, TARGET_PEAK, delta=2)


class SavedRecording(unittest.TestCase):
    def test_the_saved_wav_keeps_the_original_audio(self):
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        cm.config['misc']['save_recordings'] = 1
        quiet = tone(3277)
        model = FakeFasterWhisper()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        with mock.patch.object(ConfigManager, '_instance', cm), \
                mock.patch.object(ConfigManager, 'console_print', lambda message: None), \
                mock.patch.dict(os.environ, {'WHISPER_RECORDINGS_DIR': folder.name}):
            tr.transcribe(quiet, model)
            self.assertTrue(tr.finish_recordings(20))       # written by its own thread (#247)
        wavs = [name for name in os.listdir(folder.name) if name.endswith('.wav')]
        self.assertEqual(len(wavs), 1)
        saved, _rate = sf.read(os.path.join(folder.name, wavs[0]), dtype='int16')
        np.testing.assert_array_equal(saved, quiet)
        self.assertAlmostEqual(float(np.abs(model.audio[0]).max()) * 32768, TARGET_PEAK, delta=2)


if __name__ == '__main__':
    unittest.main()
