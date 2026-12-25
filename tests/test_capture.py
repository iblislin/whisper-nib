# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#247 part 2: a recording at the microphone's own rate. capture.TakeSound and Microphone, the rate
asked for (sound_devices.original_rate, result_thread.capture_rate), and both recorders end to end
with a fake microphone. No sound device is opened; all sound is synthetic.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_capture
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import tempfile
import threading
import unittest
from unittest import mock

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtWidgets import QApplication

from whisperwriter import audio_clip, capture, config_models, result_thread as rt, sound_devices
from whisperwriter import transcription
from whisperwriter.utils import ConfigManager

APP = QApplication.instance() or QApplication(sys.argv)
FRAME = 480


def noise(count, seed=1):
    return np.random.default_rng(seed).integers(-20000, 20000, count).astype(np.int16)


def blocks_of(samples, rate):
    size = int(rate * 30 / 1000)
    return [samples[at:at + size] for at in range(0, len(samples), size)]


class Sound(unittest.TestCase):
    def test_at_16k_the_frames_are_the_samples_and_there_is_no_original(self):
        samples = noise(FRAME * 5)
        sound = capture.TakeSound(FRAME)
        for block in np.array_split(samples, 7):
            sound.push(block)
        frames = [sound.take_frame() for _ in range(5)]
        self.assertIsNone(sound.take_frame())
        self.assertIsNone(sound.original(FRAME))
        audio, original = sound.finish_take(frames)
        np.testing.assert_array_equal(audio, samples)
        self.assertIsNone(original)

    def test_every_block_gives_its_frame_at_once(self):
        """No block may wait for the next one: a pause would be noticed 30 ms late."""
        for rate in (48000, 44100, 32000, 24000):
            sound = capture.TakeSound(FRAME)
            sound.start(rate)
            for block in blocks_of(noise(rate * 3), rate):
                sound.push(block)
                self.assertIsNotNone(sound.take_frame(), rate)
                self.assertIsNone(sound.take_frame(), rate)

    def test_the_take_is_what_a_reader_makes_of_its_kept_file(self):
        for rate in (48000, 44100, 32000):
            samples = noise(rate * 30 // 1000 * 40, seed=rate)      # whole blocks, as a device gives
            sound = capture.TakeSound(FRAME)
            sound.start(rate)
            frames = []
            for block in blocks_of(samples, rate):
                sound.push(block)
                frames.append(sound.take_frame())
            self.assertGreater(sound.lag, 0)        # control: the frames do run behind
            audio, original = sound.finish_take([f for f in frames if f is not None])
            self.assertEqual(original.rate, rate)
            np.testing.assert_array_equal(original.samples, samples[:len(original.samples)])
            self.assertLess(len(samples) - len(original.samples), rate * 0.031)
            np.testing.assert_array_equal(audio, audio_clip.to_model(original.samples, rate))

    def test_a_segment_from_the_middle_is_the_same_stretch(self):
        rate = 48000
        samples = noise(1440 * 60)
        sound = capture.TakeSound(FRAME)
        sound.start(rate)
        frames, whole = [], audio_clip.to_model(samples, rate)
        for number, block in enumerate(blocks_of(samples, rate)):
            sound.push(block)
            frames.append(sound.take_frame())
            if number == 39:        # frames 20 ... 39 are the segment
                original = sound.original(20 * FRAME)
        segment = np.concatenate(frames[20:40])
        first = 20 * FRAME - sound.lag
        np.testing.assert_array_equal(segment, whole[first:first + 20 * FRAME])
        np.testing.assert_array_equal(original.samples, samples[first * 3:(first + 20 * FRAME) * 3])

    def test_what_no_segment_needs_is_forgotten(self):
        sound = capture.TakeSound(FRAME)
        sound.start(48000)
        for block in blocks_of(noise(1440 * 200), 48000):
            sound.push(block)
            sound.take_frame()
            sound.keep_last(10 * FRAME)
        self.assertLess(len(sound._kept), 14)
        self.assertEqual(len(sound.original(10 * FRAME).samples), 10 * 1440)

    def test_the_callbacks_buffer_may_be_used_again(self):
        sound = capture.TakeSound(FRAME)
        buffer = np.full(FRAME, 7, np.int16)
        sound.push(buffer)
        buffer[:] = 9
        self.assertEqual(set(sound.take_frame().tolist()), {7})


class FakeMic:
    """`sounddevice` with one microphone: a thread plays `samples` in 30 ms blocks as fast as the
    recorder takes them. It gives `rate` only; another rate is refused, when the stream is made or
    when it starts."""

    def __init__(self, samples, rate, refuse_at='make'):
        self.samples, self.rate, self.refuse_at = samples, rate, refuse_at
        self.asked, self.closed = [], 0
        self.played = threading.Event()

    def query_devices(self, device=None, kind=None):
        return {'name': 'mic', 'default_samplerate': 44100.0}

    def InputStream(self, **kwargs):
        self.asked.append((kwargs['samplerate'], kwargs['blocksize']))
        self.kwargs = kwargs
        if self.refuse_at == 'make' and kwargs['samplerate'] != self.rate:
            raise RuntimeError('Invalid sample rate')
        return self

    def __enter__(self):
        if self.kwargs['samplerate'] != self.rate:
            raise RuntimeError('Invalid sample rate')
        threading.Thread(target=self._play, daemon=True).start()
        return self

    def __exit__(self, *exc):
        return False

    def close(self):
        self.closed += 1

    def _play(self):
        for block in blocks_of(self.samples, self.rate):
            self.kwargs['callback'](block[:, None], len(block), None, None)
        self.played.set()


class LoudIsSpeech:
    def Vad(self, mode):
        return self

    def is_speech(self, data, rate):
        return int(np.abs(np.frombuffer(data, np.int16).astype(int)).max()) > 1000


class Recorders(unittest.TestCase):
    def setUp(self):
        cm = ConfigManager()
        cm.schema = cm.load_config_schema()
        cm.config = cm.load_default_config()
        cm.config['misc'].update(save_recordings=5, print_to_terminal=False)
        cm.config['recording_options'].update(recording_mode='press_to_toggle', silence_duration=300)
        self.misc = cm.config['misc']
        self.config = cm.config
        self.calls = []
        for patcher in (mock.patch.object(ConfigManager, '_instance', cm),
                        mock.patch.object(rt, 'transcribe', self.transcribe),
                        # a segment is kept when it is cut (#296): what is kept is its original here
                        mock.patch.object(rt, 'keep_recording', lambda audio, original, session: original),
                        mock.patch.object(rt, 'resolve_input_device', lambda value: None),
                        mock.patch.object(rt, 'webrtcvad', LoudIsSpeech())):
            patcher.start()
            self.addCleanup(patcher.stop)

    def transcribe(self, audio, model, context=None, session=None, original=None, saved=None):
        self.calls.append((audio, saved if session else original))
        return 'text'

    def record(self, mic, recorder=None):
        recorder = recorder or rt.ResultThread('M')
        results = []
        recorder.resultSignal.connect(results.append)

        def stop_when_played():
            mic.played.wait(20)
            # the loop has emptied the buffer once the last frames were taken; a stop before that
            # is the user's early release, which this test is not about
            for _ in range(400):
                if not (sounds and sounds[-1]._blocks):
                    break
                threading.Event().wait(0.01)
            recorder.stop_recording()
        sounds = []
        real = rt.TakeSound

        def make(frame_len):
            sounds.append(real(frame_len))
            return sounds[-1]
        with mock.patch.object(rt, 'sd', mic), mock.patch.object(rt, 'TakeSound', make):
            threading.Thread(target=stop_when_played, daemon=True).start()
            recorder.run()
        APP.processEvents()         # a session's results come from its workers' threads
        self.sound = sounds[-1]
        return results

    def test_one_take_keeps_the_original_and_transcribes_the_same_sound(self):
        samples = noise(1440 * 50)
        mic = FakeMic(samples, 48000)
        self.assertEqual(self.record(mic), ['text'])
        self.assertEqual(mic.asked, [(48000, 1440)])
        audio, original = self.calls[0]
        self.assertEqual(original.rate, 48000)
        self.assertGreater(len(original.samples), 1440 * 40)
        np.testing.assert_array_equal(original.samples, samples[:len(original.samples)])
        np.testing.assert_array_equal(audio, audio_clip.to_model(original.samples, 48000))

    def test_a_microphone_that_refuses_is_recorded_at_16k_as_before(self):
        for refuse_at in ('make', 'start'):
            self.calls.clear()
            samples = noise(FRAME * 50)
            mic = FakeMic(samples, 16000, refuse_at)
            with self.assertLogs('capture', 'WARNING'):
                self.assertEqual(self.record(mic), ['text'])
            self.assertEqual(mic.asked, [(48000, 1440), (16000, 480)])
            self.assertEqual(mic.closed, 1 if refuse_at == 'start' else 0)
            audio, original = self.calls[0]
            self.assertIsNone(original)
            np.testing.assert_array_equal(audio, samples[:len(audio)])

    def test_without_a_kept_original_the_microphone_is_opened_at_16k(self):
        for change in ({'save_recordings': 0}, {'recording_quality': 'small'}):
            with mock.patch.dict(self.misc, change):
                mic = FakeMic(noise(FRAME * 20), 16000)
                self.record(mic)
            self.assertEqual(mic.asked, [(16000, 480)], change)

    def test_the_segments_of_a_session_keep_their_own_stretch(self):
        self.config['recording_options']['recording_mode'] = 'continuous'
        quiet = np.zeros(1440 * 14, np.int16)
        speech = [noise(1440 * 20, seed) for seed in (3, 4, 5)]
        samples = np.concatenate([part for s in speech for part in (quiet, s)] + [quiet])
        mic = FakeMic(samples, 48000)
        self.assertEqual(self.record(mic, rt.ContinuousRecorder('M')), ['text'] * 3)
        self.assertEqual(len(self.calls), 3)
        whole, end = audio_clip.to_model(samples, 48000), 0
        for (audio, original), spoken in zip(self.calls, speech):
            # the kept stretch is in the recording once, holds the words, and overlaps no other
            at = next(i for i in range(end, len(samples), 1)
                      if samples[i] == spoken[0] and np.array_equal(samples[i:i + 1440 * 20], spoken))
            start = next(s for s in range(end, at + 1)
                         if np.array_equal(samples[s:s + len(original.samples)], original.samples))
            self.assertLessEqual(start, at)
            self.assertGreaterEqual(start + len(original.samples), at + len(spoken))
            end = start + len(original.samples)
            self.assertAlmostEqual(len(original.samples) / 48000, len(audio) / 16000, delta=0.006)
        self.assertGreater(len(whole), 0)
        # a session may last for hours: what its finished segments held is not kept in memory
        self.assertLess(sum(len(block) for _at, block in self.sound._kept), len(quiet) + 2 * 1440)


class DeviceList:
    """The four entries Windows has for two microphones: PortAudio's MME and WASAPI views."""
    HOSTS = [{'name': 'MME', 'default_input_device': 0},
             {'name': 'Windows WASAPI', 'default_input_device': 3}]
    LONG = 'Microphone Array (Some Audio Technology)'

    def __init__(self, usb=48000.0, array=16000.0, hosts=None):
        self.hosts = self.HOSTS if hosts is None else hosts
        self.devices = [
            {'name': 'Headset (USB)', 'hostapi': 0, 'max_input_channels': 1, 'default_samplerate': 44100.0},
            {'name': self.LONG[:31], 'hostapi': 0, 'max_input_channels': 1, 'default_samplerate': 44100.0},
            {'name': self.LONG, 'hostapi': 1, 'max_input_channels': 2, 'default_samplerate': array},
            {'name': 'Headset (USB)', 'hostapi': 1, 'max_input_channels': 1, 'default_samplerate': usb},
            {'name': 'Headset (USB)', 'hostapi': 1, 'max_input_channels': 0, 'default_samplerate': 8000.0}]

    def query_hostapis(self):
        return self.hosts

    def query_devices(self, device=None, kind=None):
        if kind == 'input':
            return self.devices[0]
        return self.devices if device is None else self.devices[device]


class Rates(unittest.TestCase):
    def test_windows_asks_the_wasapi_entry_of_the_same_microphone(self):
        rate = lambda device, **kw: sound_devices.original_rate(device, DeviceList(**kw), 'win32')  # noqa: E731
        self.assertEqual(rate(0), 48000)            # not the 44100 MME says
        self.assertEqual(rate(1), 16000)            # its name is cut after 31 characters
        self.assertEqual(rate(2), 16000)            # a WASAPI index
        self.assertEqual(rate(None), 48000)         # the default input
        self.assertEqual(rate(0, usb=44100.0), 44100)
        self.assertEqual(rate(0, usb=192000.0), 48000)      # nobody hears more than 24 kHz
        self.assertEqual(rate(1, array=8000.0), 16000)      # never under what the model takes

    def test_windows_without_an_answer_asks_for_the_full_rate(self):
        only_mme = DeviceList(hosts=[DeviceList.HOSTS[0]])
        self.assertEqual(sound_devices.original_rate(0, only_mme, 'win32'), 48000)
        unknown = DeviceList()
        unknown.devices[0] = dict(unknown.devices[0], name='Something else')
        self.assertEqual(sound_devices.original_rate(0, unknown, 'win32'), 48000)

    def test_linux(self):
        def rate(default):
            sd = mock.Mock(query_devices=lambda *a, **k: {'default_samplerate': default})
            return sound_devices.original_rate(None, sd, 'linux')
        self.assertEqual(rate(44100.0), 48000)      # what ALSA's plugins answer for everything
        self.assertEqual(rate(48000.0), 48000)
        self.assertEqual(rate(16000.0), 16000)      # a card that has nothing higher
        self.assertEqual(rate(32000.0), 32000)

    def test_a_device_list_that_fails_is_not_an_error(self):
        sd = mock.Mock(query_devices=mock.Mock(side_effect=OSError), query_hostapis=mock.Mock(side_effect=OSError))
        for platform in ('linux', 'win32'):
            self.assertEqual(sound_devices.original_rate(3, sd, platform), 48000)


class Setting(unittest.TestCase):
    def test_it_applies_while_recordings_are_kept_with_or_without_a_limit(self):
        for keep, applies in ((0, False), (1, True), (500, True), (-1, True)):
            verdict = config_models.applicability(('misc', 'recording_quality'),
                                                  {'misc': {'save_recordings': keep}})
            self.assertEqual((verdict.applies, verdict.hidden), (applies, False), keep)
            self.assertEqual(bool(verdict.reason), not applies)


class KeptFile(unittest.TestCase):
    """transcribe() with an Original: what is on the disk is what the microphone gave."""

    def test_the_flac_equals_the_recorded_samples_and_holds_a_12_khz_tone(self):
        rate = 48000
        tone = np.rint(8000 * np.sin(2 * np.pi * 12000 * np.arange(rate) / rate + 0.4)).astype(np.int16)
        with tempfile.TemporaryDirectory() as folder:
            name = transcription.save_recording(
                audio_clip.to_model(tone, rate), 5, capture.Original(tone, rate), folder)
            self.assertTrue(name.endswith('.flac'))
            self.assertEqual(os.listdir(folder), [name])
            samples, got_rate = audio_clip.read_original(os.path.join(folder, name))
        self.assertEqual(got_rate, rate)
        np.testing.assert_array_equal(samples[:, 0], tone)
        self.assertEqual(int(np.argmax(np.abs(np.fft.rfft(samples[:, 0])))), 12000)


if __name__ == '__main__':
    unittest.main()
