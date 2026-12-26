# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
AudioPlayer: wav playback through a sounddevice-style output stream, QMediaPlayer-like API.

Run:  QT_QPA_PLATFORM=offscreen ~/venv/whisper-nib-314/bin/python -m unittest tests.test_audio_player

No real audio device is opened: every player gets a FakeStream factory, and the test drives
the stream's callback by hand (pump), exactly as PortAudio's thread would. Audio is synthetic.
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import os
import struct
import sys
import tempfile
import unittest
import wave

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import numpy as np
import soundfile as sf
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from wait_support import assert_within
from whisperwriter import audio_player
from whisperwriter.audio_player import AudioPlayer

APP = QApplication.instance() or QApplication(sys.argv)

RATE = 16000
TICK_MS = 17            # a frame of a screen that says nothing


def write_wav(path, samples, rate=RATE, channels=1, sampwidth=2):
    with wave.open(path, 'wb') as w:
        w.setnchannels(channels)
        w.setsampwidth(sampwidth)
        w.setframerate(rate)
        if sampwidth == 2:
            w.writeframes(struct.pack(f'<{len(samples)}h', *samples))
        else:
            w.writeframes(bytes(len(samples) * sampwidth))


class FakeStream:
    """Stands in for sounddevice.RawOutputStream(samplerate, channels, dtype='int16', callback)."""
    def __init__(self, samplerate, channels, callback):
        self.samplerate, self.channels, self.callback = samplerate, channels, callback
        self.started = self.stopped = self.closed = False

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def close(self):
        self.closed = True

    def pump(self, frames):
        """One PortAudio callback asking for `frames` frames; returns what was written."""
        buf = bytearray(frames * 2 * self.channels)
        self.callback(buf, frames, None, None)
        return bytes(buf)


class PlayerCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.streams = []

        def factory(samplerate, channels, callback):
            stream = FakeStream(samplerate, channels, callback)
            self.streams.append(stream)
            return stream

        self.player = AudioPlayer(stream_factory=factory)
        self.events = []
        self.player.positionChanged.connect(lambda ms: self.events.append(('position', ms)))
        self.player.durationChanged.connect(lambda ms: self.events.append(('duration', ms)))
        self.player.stateChanged.connect(lambda s: self.events.append(('state', s)))
        self.player.errorOccurred.connect(lambda msg: self.events.append(('error', msg)))
        # 0.5 s of a ramp: every sample distinct, so offsets are checkable from the bytes.
        self.samples = [(i % 30000) - 15000 for i in range(RATE // 2)]
        self.wav = os.path.join(self._tmp.name, 'clip.wav')
        write_wav(self.wav, self.samples)

    def tearDown(self):
        self.player.stop()
        self._tmp.cleanup()

    def pcm(self, start, count):
        return struct.pack(f'<{count}h', *self.samples[start:start + count])

    def tick(self, done):
        """Let the player's poll timer run until `done()`. A fixed six ticks was not enough on a
        loaded machine (#66: a parallel full run once saw the player still playing after the end
        of the data)."""
        QTest.qWait(TICK_MS * 2)
        assert_within(self, done, 'the player\'s poll timer to report', step_ms=TICK_MS)

    # -- loading ---------------------------------------------------------------------

    def test_set_source_reads_duration_and_starts_stopped_at_zero(self):
        self.assertTrue(self.player.setSource(self.wav))
        self.assertEqual(self.player.duration(), 500)
        self.assertEqual(self.player.position(), 0)
        self.assertEqual(self.player.playbackState(), AudioPlayer.StoppedState)
        self.assertIn(('duration', 500), self.events)
        self.assertEqual(self.player.errorString(), '')
        self.assertEqual(self.streams, [])   # loading opens no device

    def test_samples_are_the_first_channel_as_int16(self):
        self.player.setSource(self.wav)
        self.assertEqual(list(self.player.samples()[:5]), self.samples[:5])
        self.assertEqual(len(self.player.samples()), len(self.samples))

    def test_missing_file_is_an_error_and_play_does_nothing(self):
        self.assertFalse(self.player.setSource(os.path.join(self._tmp.name, 'gone.wav')))
        self.assertTrue(self.player.errorString())
        self.assertEqual([e for e in self.events if e[0] == 'error'][0][1], self.player.errorString())
        self.assertEqual(self.player.duration(), 0)
        self.player.play()
        self.assertEqual(self.streams, [])
        self.assertEqual(self.player.playbackState(), AudioPlayer.StoppedState)

    def test_unreadable_file_is_an_error(self):
        bad = os.path.join(self._tmp.name, 'bad.wav')
        with open(bad, 'wb') as f:
            f.write(b'not a wav at all')
        self.assertFalse(self.player.setSource(bad))
        self.assertTrue(self.player.errorString())

    def test_non_int16_wav_is_an_error(self):
        odd = os.path.join(self._tmp.name, 'u8.wav')
        write_wav(odd, [0] * 100, sampwidth=1)
        self.assertFalse(self.player.setSource(odd))
        self.assertTrue(self.player.errorString())

    def test_an_original_quality_clip_reaches_the_device_unchanged(self):
        # #247: 12 kHz is above what a 16 kHz copy can hold, and the two channels stay apart
        rate = 48000
        left = np.rint(9000 * np.sin(2 * np.pi * 12000 * np.arange(rate // 10) / rate + 0.5))
        samples = np.stack((left, np.arange(len(left))), axis=1).astype('<i2')
        path = os.path.join(self._tmp.name, 'original.flac')
        sf.write(path, samples, rate, subtype='PCM_16')
        self.assertTrue(self.player.setSource(path))
        self.assertEqual(self.player.duration(), 100)
        self.player.play()
        stream = self.streams[0]
        self.assertEqual((stream.samplerate, stream.channels), (rate, 2))
        sent = stream.pump(len(samples))
        self.assertEqual(sent, samples.tobytes())
        spectrum = np.abs(np.fft.rfft(np.frombuffer(sent, '<i2')[::2]))
        self.assertEqual(int(np.argmax(spectrum)) * 10, 12000)

    def test_a_good_source_after_a_bad_one_clears_the_error(self):
        self.player.setSource(os.path.join(self._tmp.name, 'gone.wav'))
        self.assertTrue(self.player.setSource(self.wav))
        self.assertEqual(self.player.errorString(), '')

    def test_set_pcm_duration_and_samples(self):
        self.player.setPcm(self.pcm(0, 8000), RATE, label='clip-1')
        self.assertEqual(self.player.duration(), 500)
        self.assertEqual(self.player.position(), 0)
        self.assertEqual(self.player.source(), 'clip-1')
        self.assertEqual(list(self.player.samples()[:5]), self.samples[:5])
        self.assertEqual(len(self.player.samples()), 8000)
        self.assertIn(('duration', 500), self.events)
        self.assertEqual(self.player.errorString(), '')
        self.assertEqual(self.streams, [])   # loading opens no device

    def test_set_pcm_without_a_label_has_no_source_and_plays_the_same_bytes(self):
        self.player.setPcm(self.pcm(0, 8000), RATE)
        self.assertIsNone(self.player.source())
        self.player.play()
        self.assertEqual(self.streams[0].pump(100), self.pcm(0, 100))

    def test_set_pcm_stereo_keeps_the_first_channel_for_the_waveform(self):
        frames = [value for sample in self.samples[:100] for value in (sample, 0)]
        self.player.setPcm(struct.pack(f'<{len(frames)}h', *frames), RATE, channels=2)
        self.assertEqual(self.player.duration(), 100 * 1000 // RATE)
        self.assertEqual(list(self.player.samples()), self.samples[:100])

    def test_set_pcm_drops_a_trailing_partial_frame(self):
        self.player.setPcm(self.pcm(0, 10) + b'\x01', RATE)
        self.assertEqual(len(self.player.samples()), 10)

    def test_set_pcm_replaces_a_loaded_wav_and_stops_playback(self):
        self.player.setSource(self.wav)
        self.player.play()
        self.player.setPcm(self.pcm(0, 160), RATE, label='x')
        self.assertEqual(self.player.playbackState(), AudioPlayer.StoppedState)
        self.assertEqual(self.player.duration(), 10)
        self.assertEqual(self.player.source(), 'x')

    def test_set_pcm_rejects_a_rate_or_channel_count_that_cannot_play(self):
        with self.assertRaises(ValueError):
            self.player.setPcm(b'\x00\x00', 0)
        with self.assertRaises(ValueError):
            self.player.setPcm(b'\x00\x00', RATE, channels=0)

    # -- playing ---------------------------------------------------------------------

    def test_play_opens_an_int16_stream_at_the_file_rate_and_plays_its_frames(self):
        self.player.setSource(self.wav)
        self.player.play()
        self.assertEqual(len(self.streams), 1)
        stream = self.streams[0]
        self.assertEqual((stream.samplerate, stream.channels, stream.started), (RATE, 1, True))
        self.assertEqual(self.player.playbackState(), AudioPlayer.PlayingState)
        self.assertIn(('state', AudioPlayer.PlayingState), self.events)
        self.assertEqual(stream.pump(160), self.pcm(0, 160))
        self.assertEqual(stream.pump(160), self.pcm(160, 160))

    def test_position_follows_the_frames_played(self):
        self.player.setSource(self.wav)
        self.player.play()
        self.streams[0].pump(RATE // 10)    # 100 ms
        self.assertEqual(self.player.position(), 100)
        self.tick(lambda: ('position', 100) in self.events)

    def test_the_playhead_moves_evenly_inside_a_block(self):
        """#407: the device asks for 40 ms at a time, and each frame of the screen moves the playhead on
        by its own time. It never goes back and never past what was handed over."""
        now = [10.0]
        self.player._clock = lambda: now[0]
        self.player.setSource(self.wav)
        self.player.play()
        self.player._timer.stop()               # the frames below are its beats
        shown, asked = [], [10.0 + 0.04 * n for n in range(20)]
        asked[3] += 0.02                        # one block is asked for late
        self.player.positionChanged.connect(shown.append)
        for n in range(1, 25):
            frame = 10.0 + n / 72
            while asked[0] <= frame:
                now[0] = asked.pop(0)
                self.streams[0].pump(RATE // 25)
            now[0] = frame
            self.player._tick()
            self.assertLessEqual(shown[-1], self.player.position())
        steps = [b - a for a, b in zip(shown, shown[1:])]
        self.assertGreaterEqual(min(steps), 0)
        self.assertLessEqual(max(steps), 15 + 20)       # (the late block: it stood, then went on)
        self.assertGreater(sum(1 for step in steps if 13 <= step <= 15), 18, steps)

    def test_pause_keeps_the_position_and_play_resumes_there(self):
        self.player.setSource(self.wav)
        self.player.play()
        self.streams[0].pump(800)
        self.player.pause()
        self.assertTrue(self.streams[0].closed)
        self.assertEqual(self.player.playbackState(), AudioPlayer.PausedState)
        self.assertEqual(self.player.position(), 50)
        self.player.play()
        self.assertEqual(len(self.streams), 2)
        self.assertEqual(self.streams[1].pump(100), self.pcm(800, 100))

    def test_end_of_file_pads_with_silence_then_stops_back_at_zero(self):
        self.player.setSource(self.wav)
        self.player.play()
        stream = self.streams[0]
        stream.pump(len(self.samples) - 10)
        tail = stream.pump(100)
        self.assertEqual(tail, self.pcm(len(self.samples) - 10, 10) + bytes(90 * 2))
        self.tick(lambda: self.player.playbackState() == AudioPlayer.StoppedState)
        self.assertEqual(self.player.playbackState(), AudioPlayer.StoppedState)
        self.assertEqual(self.player.position(), 0)
        self.assertTrue(stream.closed)
        self.player.play()                  # plays again from the start
        self.assertEqual(self.streams[1].pump(10), self.pcm(0, 10))

    def test_stop_closes_the_stream_and_rewinds(self):
        self.player.setSource(self.wav)
        self.player.play()
        self.streams[0].pump(1600)
        self.player.stop()
        self.assertTrue(self.streams[0].closed)
        self.assertEqual(self.player.position(), 0)
        self.assertEqual(self.player.playbackState(), AudioPlayer.StoppedState)
        self.assertIn(('position', 0), self.events)

    def test_set_position_seeks_and_clamps(self):
        self.player.setSource(self.wav)
        self.player.setPosition(250)
        self.assertEqual(self.player.position(), 250)
        self.assertIn(('position', 250), self.events)
        self.player.play()
        self.assertEqual(self.streams[0].pump(4), self.pcm(4000, 4))
        self.player.setPosition(-5)
        self.assertEqual(self.player.position(), 0)
        self.player.setPosition(99999)
        self.assertEqual(self.player.position(), 500)

    def test_seek_while_playing_moves_the_running_stream(self):
        self.player.setSource(self.wav)
        self.player.play()
        self.streams[0].pump(16)
        self.player.setPosition(100)
        self.assertEqual(self.streams[0].pump(4), self.pcm(1600, 4))
        self.assertEqual(len(self.streams), 1)

    def test_new_source_stops_the_old_playback(self):
        self.player.setSource(self.wav)
        self.player.play()
        other = os.path.join(self._tmp.name, 'other.wav')
        write_wav(other, [7] * 1600)
        self.player.setSource(other)
        self.assertTrue(self.streams[0].closed)
        self.assertEqual(self.player.playbackState(), AudioPlayer.StoppedState)
        self.assertEqual(self.player.duration(), 100)

    def test_a_device_that_will_not_open_is_reported(self):
        def broken(samplerate, channels, callback):
            raise OSError('no output device')
        player = AudioPlayer(stream_factory=broken)
        errors = []
        player.errorOccurred.connect(errors.append)
        player.setSource(self.wav)
        player.play()
        self.assertEqual(player.playbackState(), AudioPlayer.StoppedState)
        self.assertEqual(len(errors), 1)
        self.assertIn('no output device', player.errorString())

    def test_clear_source_forgets_the_file(self):
        self.player.setSource(self.wav)
        self.player.clearSource()
        self.assertEqual(self.player.duration(), 0)
        self.assertEqual(len(self.player.samples()), 0)
        self.player.play()
        self.assertEqual(self.streams, [])

    def test_default_factory_uses_sounddevice_raw_output_stream(self):
        # Named, not opened: the module stays importable without PortAudio.
        self.assertIs(AudioPlayer().stream_factory, audio_player.open_output_stream)


if __name__ == '__main__':
    unittest.main()
