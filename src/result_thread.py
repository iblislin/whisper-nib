# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
One dictation per object: record from the microphone, drop a too-short take, transcribe it.

`ResultThread.run()` executes on a QThread. It opens a 16 kHz mono int16 input stream, gathers
30 ms frames until the take ends (voice-activity detection in the VAD modes, or the user via
`stop_recording()`), discards takes shorter than `recording_options.min_duration`, and hands the
audio to `transcription.transcribe()`. Progress goes out through `statusSignal`
('recording' / 'transcribing' / 'idle' / 'error'), the text through `resultSignal`.

Behaviour is specified in docs/rewrite-specs/result_thread.md and pinned by
tests/rewrite_specs/test_result_thread_spec.py. The module-level names `Event`, `sd`,
`webrtcvad`, `transcribe`, `resolve_input_device` and `time` are the tests' seam and are looked
up at call time, so they stay patchable.
"""
import time
import traceback
from threading import Event, Lock

import numpy as np
import sounddevice as sd
import webrtcvad
from PySide6.QtCore import QMutex, QThread, Signal

from config_models import SAMPLE_RATE
from sound_devices import resolve_input_device
from transcription import transcribe
from utils import ConfigManager

FRAME_MS = 30                 # one frame / one audio block
IGNORED_START_MS = 150        # start of the take hidden from the detector
VAD_AGGRESSIVENESS = 2
VAD_MODES = ('continuous', 'voice_activity_detection')


class ResultThread(QThread):
    """Records one take and emits its transcription; see the module docstring."""

    statusSignal = Signal(str)
    resultSignal = Signal(str)

    def __init__(self, local_model=None):
        super().__init__()
        self.local_model = local_model
        self.is_recording = False
        self.is_running = True
        self.sample_rate = None
        self.mutex = QMutex()

    def _set_flag(self, name, value):
        """Write one of the two control flags while holding the mutex."""
        self.mutex.lock()
        try:
            setattr(self, name, value)
        finally:
            self.mutex.unlock()

    def stop_recording(self):
        """End a manual take; the recording loop notices on its next wake-up. Emits nothing."""
        self._set_flag('is_recording', False)

    def stop(self):
        """Cancel the dictation: announce 'idle', then block until the thread body returns."""
        self._set_flag('is_running', False)
        self.statusSignal.emit('idle')
        self.wait()

    def run(self):
        """Thread body: one take from microphone to `resultSignal`.

        Exit paths and what they emit (after the initial 'recording'):
        - cancelled by `stop()` while recording or transcribing: nothing more ('idle' came from
          `stop()` itself), and a transcription that finished meanwhile is dropped;
        - take too short: 'idle', no result;
        - success: 'idle', then the text exactly as `transcribe()` returned it;
        - any exception: traceback to stderr, 'error', then an empty result.
        A thread whose `is_running` is already False returns without emitting anything.
        """
        try:
            if not self.is_running:
                return
            self._set_flag('is_recording', True)
            self.statusSignal.emit('recording')
            ConfigManager.console_print('Recording...')

            audio = self._record_take()
            if not self.is_running:
                return
            if audio is None:
                self.statusSignal.emit('idle')
                return

            self.statusSignal.emit('transcribing')
            ConfigManager.console_print('Transcribing...')
            started = time.time()
            text = transcribe(audio, self.local_model)
            elapsed = time.time() - started
            ConfigManager.console_print(
                f'Transcription completed in {elapsed:.2f} seconds. Post-processed line: {text}')

            # (spec quirk, kept) a stop() that landed during transcription discards the text.
            if not self.is_running:
                return
            self.statusSignal.emit('idle')
            self.resultSignal.emit(text)
        except Exception:
            traceback.print_exc()
            self.statusSignal.emit('error')
            self.resultSignal.emit('')
        finally:
            self._set_flag('is_recording', False)

    def _record_take(self):
        """Record until the take ends; return it as a 1-D int16 array, or None if too short."""
        options = ConfigManager.get_config_section('recording_options')
        # (spec quirk, kept) `or` fallbacks: a configured 0 means the default, so
        # min_duration 0 still discards anything under 100 ms.
        mode = options.get('recording_mode') or 'continuous'
        silence_ms = options.get('silence_duration') or 900
        min_ms = options.get('min_duration') or 100
        device = resolve_input_device(options.get('sound_device'))

        # The configured sample rate is deliberately ignored: recording is always 16 kHz.
        self.sample_rate = SAMPLE_RATE
        frame_len = int(self.sample_rate * FRAME_MS / 1000)

        # Voice-activity detection runs only in the VAD modes; the manual modes end on
        # stop_recording() alone.
        detector = webrtcvad.Vad(VAD_AGGRESSIVENESS) if mode in VAD_MODES else None
        silence_frames = int(silence_ms / FRAME_MS)
        # The first 150 ms are recorded but hidden from the detector, so the key press that
        # started the take is not mistaken for speech.
        hidden_frames = IGNORED_START_MS * self.sample_rate // 1000 // frame_len
        heard_speech = False
        silent_run = 0

        pending = _FrameBuffer(frame_len)
        wake = Event()

        def on_audio(indata, frame_count, time_info, status):
            # Runs on PortAudio's thread.
            if status:
                ConfigManager.console_print(f'Audio callback status: {status}')
            pending.push(indata[:, 0])
            wake.set()

        frames = []
        with sd.InputStream(samplerate=self.sample_rate, channels=1, dtype='int16',
                            blocksize=frame_len, device=device, callback=on_audio):
            # (spec quirk, kept) no timeout: if the device stops delivering audio, neither
            # stop_recording() nor stop() can end this loop.
            while self.is_running and self.is_recording:
                wake.wait()
                wake.clear()
                frame = pending.take_frame()
                if frame is None:
                    continue
                frames.append(frame)
                if hidden_frames > 0:
                    hidden_frames -= 1
                    continue
                if detector is None:
                    continue
                if detector.is_speech(frame.tobytes(), self.sample_rate):
                    silent_run = 0
                    if not heard_speech:
                        heard_speech = True
                        ConfigManager.console_print('Speech detected.')
                else:
                    # Counted before any speech too; it just cannot end the take until speech
                    # has been heard.
                    silent_run += 1
                if heard_speech and silent_run > silence_frames:
                    break
        # Whatever partial frame is still pending is dropped with `pending`.

        audio = np.concatenate(frames) if frames else np.zeros(0, dtype=np.int16)
        n = audio.size
        ConfigManager.console_print(
            f'Recording finished. Size: {n} samples, '
            f'Duration: {n / self.sample_rate:.2f} seconds')
        if n * 1000 / self.sample_rate < min_ms:
            ConfigManager.console_print('Discarded due to being too short.')
            return None
        return audio


class _FrameBuffer:
    """Samples waiting to become a frame, filled by the audio callback.

    (spec quirk, kept) It holds at most one frame: when more samples arrive than fit, the oldest
    are dropped and only the newest `frame_len` survive.
    """

    def __init__(self, frame_len):
        self.frame_len = frame_len
        self.samples = np.zeros(0, dtype=np.int16)
        self.lock = Lock()

    def push(self, block):
        with self.lock:
            joined = np.concatenate((self.samples, np.asarray(block, dtype=np.int16)))
            self.samples = joined[-self.frame_len:]

    def take_frame(self):
        """Return a full frame and empty the buffer, or None while it is still partial."""
        with self.lock:
            if self.samples.size < self.frame_len:
                return None
            frame = self.samples.copy()
            self.samples = np.zeros(0, dtype=np.int16)
            return frame
