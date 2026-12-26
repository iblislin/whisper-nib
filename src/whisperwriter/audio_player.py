# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Play a recording (WAV or FLAC) in the background, with a QMediaPlayer-like interface.

Why not QMediaPlayer: Qt Multimedia drags in FFmpeg backends the Windows bundle does not
ship, and pw-play / aplay (the old popup's players) exist only on Linux. The app already
records through sounddevice, so playback uses the same library, and the file is read by
`audio_clip.read_original`: at its own rate and with all its channels, never resampled here
(#247), and nothing new to install or bundle.

Threads: sounddevice calls `_callback` on PortAudio's own thread. The callback only reads
the immutable PCM bytes and moves one integer frame counter forward; everything Qt (signals,
state) happens on the GUI thread, from a timer that polls that counter. So the player never
emits a signal from a foreign thread.

The counter moves by whole blocks (tens of milliseconds), and a playhead that follows it would jump.
While it plays, `positionChanged` gives the place inside the block, by the time since the device
asked for it.

The output stream is made by `stream_factory(samplerate, channels, callback)`, which must
return an object with start(), stop() and close() and later call
`callback(outdata, frames, time, status)` with a writable buffer of frames * channels * 2
bytes. The default opens a sounddevice.RawOutputStream; tests pass a fake.
"""
import os
import time

import numpy as np
from PySide6.QtCore import QObject, Signal

from whisperwriter import audio_clip
from whisperwriter.ui.widgets.screen_beat import ScreenBeat

SAMPLE_WIDTH = 2        # int16, as result_thread.py records


def open_output_stream(samplerate, channels, callback):
    """The real device: a sounddevice RawOutputStream of int16 frames on the default output.

    Imported here, not at module load, so the module (and the popup) stays importable on a
    machine without PortAudio; such a machine gets an error message when playback starts.
    """
    import sounddevice as sd
    return sd.RawOutputStream(samplerate=samplerate, channels=channels, dtype='int16',
                              callback=callback)


class AudioPlayer(QObject):
    """play() / pause() / stop() / setPosition(ms) / position() / duration(), like QMediaPlayer.

    Positions and durations are milliseconds. At the end of the file the player stops and
    rewinds to 0, so the next play() starts over.
    """
    # QMediaPlayer.PlaybackState's values.
    StoppedState = 0
    PlayingState = 1
    PausedState = 2

    positionChanged = Signal(int)
    durationChanged = Signal(int)
    stateChanged = Signal(int)
    errorOccurred = Signal(str)

    def __init__(self, parent=None, stream_factory=None):
        super().__init__(parent)
        self.stream_factory = stream_factory or open_output_stream
        self._source = None
        self._pcm = b''             # interleaved int16 frames, never mutated once loaded
        self._rate = 0
        self._channels = 1
        self._frames = 0            # total frames in _pcm
        self._samples = np.zeros(0, dtype=np.int16)
        self._frame = 0             # next frame to play; written by the audio thread
        self._finished = False      # set by the audio thread at the end of the data
        self._stream = None
        self._state = self.StoppedState
        self._error = ''
        # (the first frame of the newest block, when the device asked for it): one tuple, so that the
        # audio thread changes both at once
        self._block = None
        self._clock = time.perf_counter
        self._timer = ScreenBeat(self)      # the playhead moves at the pace of the screen (#407)
        self._timer.timeout.connect(self._tick)

    # -- source ----------------------------------------------------------------------

    def setSource(self, path):
        """Load a clip (16-bit WAV or FLAC). Returns False, with errorString() set and
        errorOccurred emitted, when the file is missing or not a readable 16-bit clip."""
        self.stop()
        try:
            samples, rate = audio_clip.read_original(path)
        except audio_clip.ClipError as e:
            self._load(None, b'', 0, 1)
            self._fail(str(e))
            return False
        self._error = ''
        self._load(path, samples.astype('<i2', copy=False).tobytes(), rate, samples.shape[1])
        return True

    def setPcm(self, pcm, rate, channels=1, label=None):
        """Load in-memory interleaved 16-bit PCM, like setSource loads a wav. `source()` then
        returns `label` (None when none is given). A trailing partial frame is dropped.

        Raises ValueError for a rate or channel count that cannot play: that is a caller's bug,
        not a file the user can fix, so it is not an errorOccurred message."""
        if rate <= 0 or channels < 1:
            raise ValueError(f'cannot play PCM at {rate} Hz with {channels} channels')
        self.stop()
        self._error = ''
        self._load(label, bytes(pcm), rate, channels)

    def clearSource(self):
        self.stop()
        self._error = ''
        self._load(None, b'', 0, 1)

    def _load(self, path, pcm, rate, channels):
        self._source = path
        frame_bytes = SAMPLE_WIDTH * channels
        self._pcm = pcm[:len(pcm) - len(pcm) % frame_bytes]
        self._rate, self._channels = rate, channels
        self._frames = len(self._pcm) // frame_bytes
        self._samples = np.frombuffer(self._pcm, dtype='<i2')[::channels].copy()
        self._frame = 0
        self.durationChanged.emit(self.duration())
        self.positionChanged.emit(0)

    def source(self):
        return self._source

    def samples(self):
        """The first channel as an int16 array (for drawing a waveform)."""
        return self._samples

    def errorString(self):
        return self._error

    def _fail(self, message):
        self._error = message
        self.errorOccurred.emit(message)

    # -- QMediaPlayer-like interface -------------------------------------------------

    def playbackState(self):
        return self._state

    def duration(self):
        return self._frames * 1000 // self._rate if self._rate else 0

    def position(self):
        return self._frame * 1000 // self._rate if self._rate else 0

    def setPosition(self, ms):
        if not self._rate:
            return
        self._frame = max(0, min(self._frames, round(ms * self._rate / 1000)))
        self._block = None
        self._finished = False
        self.positionChanged.emit(self.position())

    def play(self):
        if self._state == self.PlayingState or not self._frames:
            return
        if self._frame >= self._frames:
            self._frame = 0
        self._block = None
        self._finished = False
        try:
            stream = self.stream_factory(self._rate, self._channels, self._callback)
            stream.start()
        except Exception as e:      # PortAudio raises its own error types, or OSError on import
            self._fail(f'cannot open the audio output: {e}')
            return
        self._stream = stream
        self._timer.start()
        self._set_state(self.PlayingState)

    def pause(self):
        if self._state != self.PlayingState:
            return
        self._close_stream()
        self._set_state(self.PausedState)
        self.positionChanged.emit(self.position())

    def stop(self):
        self._close_stream()
        self._frame = 0
        self._finished = False
        if self._state != self.StoppedState:
            self._set_state(self.StoppedState)
            self.positionChanged.emit(0)

    def animation(self):
        """What moves the playhead: it runs while the clip plays (pace_watch.follow)."""
        return self._timer.animation

    # -- internals -------------------------------------------------------------------

    def _set_state(self, state):
        self._state = state
        self.stateChanged.emit(state)

    def _close_stream(self):
        self._timer.stop()
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception as e:  # a device that vanished mid-play must not take the UI down
                print(f'audio player: closing the output failed: {e}')

    def _callback(self, outdata, frames, time_info, status):
        """PortAudio's thread: copy the next `frames` frames, padding the end with silence."""
        frame_bytes = SAMPLE_WIDTH * self._channels
        start = self._frame
        count = max(0, min(frames, self._frames - start))
        chunk = self._pcm[start * frame_bytes:(start + count) * frame_bytes]
        if count < frames:
            chunk += bytes((frames - count) * frame_bytes)
            self._finished = True
        outdata[:] = chunk
        self._frame = start + count
        self._block = (start, self._clock())

    def _playhead(self):
        """The position in ms to draw now: inside the newest block, never past its end."""
        block, frame = self._block, self._frame
        if block is not None and self._rate:
            frame = min(frame, block[0] + int((self._clock() - block[1]) * self._rate))
        return max(0, frame) * 1000 // self._rate if self._rate else 0

    def _tick(self):
        if self._finished:
            self.stop()     # end of media: rewind, as the next play() starts over
            return
        self.positionChanged.emit(self._playhead())


# -- the completion chime (rc.6 item 14) ---------------------------------------------------------

CHIME_FILE = 'chime.wav'      # made by tools/make_chime.py; bundled into assets/


def chime_path():
    """The chime in the app's assets dir (the bundle when frozen, the repo otherwise) -- an
    absolute path, never one relative to the working directory."""
    from whisperwriter import app_paths
    return os.path.join(app_paths.bundle_dir(), 'assets', CHIME_FILE)


def chime_info(path=None):
    """{'file', 'found', 'seconds'} of the chime, read from its header (the frozen selftest
    reports it; `found` means present AND a readable 16-bit wav)."""
    path = path or chime_path()
    info = {'file': path, 'found': False, 'seconds': None}
    try:
        clip = audio_clip.info(path)
        if clip.subtype == 'PCM_16' and clip.frames > 0:
            info['found'] = True
            info['seconds'] = round(clip.duration, 3)
    except audio_clip.ClipError:
        pass
    return info


class Chime(QObject):
    """The completion chime, played through the same sounddevice player as the correction view.

    `play()` returns as soon as the output is started: the sound runs on PortAudio's thread
    and the player's QTimer ends it, so the GUI thread never waits for it. A second play()
    starts over rather than overlapping. When the file or the output device is unusable the
    reason is kept (`last_error`, '' after a success) and `failed(message)` is emitted ONCE per
    Chime, so the app can show one notice instead of staying silent on every dictation.
    """
    failed = Signal(str)

    def __init__(self, parent=None, path=None, stream_factory=None):
        super().__init__(parent)
        self.path = path
        self.last_error = ''
        self._reported = False
        self.player = AudioPlayer(self, stream_factory=stream_factory)
        self.player.errorOccurred.connect(self._on_error)

    def _on_error(self, message):
        self.last_error = message
        print(f'chime: {message}')
        if not self._reported:
            self._reported = True
            self.failed.emit(message)

    def play(self):
        """Start the chime (from the beginning); True when the output is playing it."""
        self.last_error = ''
        path = self.path or chime_path()
        if self.player.source() != path and not self.player.setSource(path):
            return False
        self.player.stop()
        self.player.play()
        return self.player.playbackState() == AudioPlayer.PlayingState

    def stop(self):
        self.player.stop()
