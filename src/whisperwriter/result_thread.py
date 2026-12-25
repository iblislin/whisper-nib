# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
One dictation per object: record from the microphone, drop a too-short take, transcribe it.

`ResultThread.run()` executes on a QThread. It opens a mono int16 input stream (16 kHz, or the
device's own rate when the recording is kept in its original quality: #247, capture.py), gathers
30 ms frames of 16 kHz sound until the take ends (voice-activity detection in the VAD modes, or the user via
`stop_recording()`, or `recording_options.max_duration` reached: 0.2.1 #60), discards takes
shorter than `recording_options.min_duration`, and hands the
audio to `transcription.transcribe()`. Progress goes out through `statusSignal`
('recording' / 'transcribing' / 'idle' / 'error'), the text through `resultSignal`.

Behaviour is specified in docs/rewrite-specs/result_thread.md and pinned by
tests/rewrite_specs/test_result_thread_spec.py. The module-level names `Event`, `sd`,
`webrtcvad`, `transcribe`, `resolve_input_device` and `time` are the tests' seam and are looked
up at call time, so they stay patchable.

`ContinuousRecorder` (rc.5) is the recording_mode `continuous` counterpart: one session with one
open stream, many segments, the next segment recorded while the previous one is transcribed on a
worker thread (tests/test_continuous_recording.py).
"""
import logging
import math
import queue
import threading
import time
import traceback
import weakref
from datetime import datetime
from threading import Event
from time import monotonic

import numpy as np
import webrtcvad
from PySide6.QtCore import QMutex, QThread, Signal

from whisperwriter import api_timing
from whisperwriter import api_watch
from whisperwriter import audio_stats
from whisperwriter import error_log
from whisperwriter import record_delete
from whisperwriter import simulate
from whisperwriter import streaming_partials
from whisperwriter import transcription_timing
from whisperwriter import whisper_stream
from whisperwriter import whisper_stream_wcpp
from whisperwriter import whispercpp_preview
from whisperwriter.capture import FRAME_MS, Microphone, TakeSound
from whisperwriter.config_models import SAMPLE_RATE
from whisperwriter.preview_text import PreviewText
from whisperwriter.sound_devices import original_rate, resolve_input_device
from whisperwriter.transcribe_progress import Progress
from whisperwriter.transcription import SessionSegment, keep_recording, recordings_dir, transcribe
from whisperwriter.utils import ConfigManager

log = logging.getLogger('result_thread')


class _LazySounddevice:
    """Stands in for the `sounddevice` module until the first microphone call (#36).

    Importing sounddevice loads PortAudio and costs part of the start-up time; nothing needs it
    before a recording begins. Every attribute is looked up on the real module at call time, so
    `sd.InputStream` / `sd.query_devices` read as before, and the tests still replace the
    module-level `sd` as a whole. The import is a plain statement so PyInstaller's analysis
    sees it.
    """

    def __getattr__(self, name):
        import sounddevice
        return getattr(sounddevice, name)


sd = _LazySounddevice()


def _waits_of(recorder):
    """The api_watch.Waits of a recorder (#357), which announces a long wait. It does not hold the recorder:
    the two would hold each other, and only the garbage collector would free the QThread, on whichever thread it
    runs (#134). A wait goes on inside the recorder's own run(), which holds it."""
    held = weakref.ref(recorder)

    def on_long():
        recorder = held()           # held until the emit is over
        if recorder is not None:
            recorder.longWaitSignal.emit()
    return api_watch.Waits(on_long)


IGNORED_START_MS = 150        # start of the take hidden from the detector
VAD_AGGRESSIVENESS = 2
VAD_MODES = ('continuous', 'voice_activity_detection')
LISTEN_TIMEOUT_S = 0.25       # how often a silent device is checked for a stop request (both recorders)
NO_AUDIO_TIMEOUT_S = 2.0      # a stream that has delivered no callback at all by then is dead (#76)


class NoAudioError(OSError):
    """The input stream opened and then delivered no audio at all for NO_AUDIO_TIMEOUT_S: a
    device that is present and silent, such as a game controller's headset jack that Windows made
    the default input (#76). error_log classifies it as a microphone error and keeps `device`
    (its name, or None when PortAudio would not say) for the sentences."""

    no_audio = True

    def __init__(self, device=None):
        self.device = device
        super().__init__(f'no audio from the input device {device or "(unnamed)"} in '
                         f'{NO_AUDIO_TIMEOUT_S:g} s')


class _NoAudioWatch:
    """The watchdog of one recording: `heard()` from the audio callback, `idle()` after each wait
    that timed out. Counts the timed-out waits instead of reading a clock, so it needs nothing but
    the wait's own timeout; the take ends when NO_AUDIO_TIMEOUT_S worth of them passed with no
    callback ever having come. A stream that spoke and then went quiet is the user's to stop."""

    def __init__(self, listen_s):
        self.limit = max(1, math.ceil(NO_AUDIO_TIMEOUT_S / listen_s))
        self.idle_waits = 0
        self.audio_came = False

    def heard(self):
        self.audio_came = True

    def idle(self):
        """True when the stream has to be given up."""
        if self.audio_came:
            return False
        self.idle_waits += 1
        return self.idle_waits >= self.limit


def _device_name(device):
    """The name of the input device `device` (an index, or None for the default) for a message;
    None when PortAudio cannot say."""
    try:
        info = sd.query_devices(device) if device is not None else sd.query_devices(kind='input')
        return str(info['name'])
    except Exception:
        return None


def capture_rate(device):
    """The rate to open the microphone at: the device's own when the recording will be kept in its
    original quality (#247), else 16 kHz. Read at the start of every recording."""
    misc = ConfigManager.get_config_section('misc')
    if not misc.get('save_recordings') or misc.get('recording_quality') != 'original':
        return SAMPLE_RATE
    return original_rate(device, sd)


def max_duration_frames(options):
    """recording_options.max_duration (ms) as a number of 30 ms frames, rounded up; 0 when
    there is no limit (0, missing, or not a positive number)."""
    max_ms = options.get('max_duration') or 0
    if not isinstance(max_ms, (int, float)) or isinstance(max_ms, bool) or max_ms <= 0:
        return 0
    return -(-int(max_ms) // FRAME_MS)


def start_preview(recorder):
    """The take's preview, or None; never two. With the live Whisper preview's setting on: the one
    whisper-server makes (#208, whisper_stream_wcpp) when the engine has it ready, else #71's
    PyTorch one (whisper_stream) when its model is in place. Else #66's partials
    (streaming_partials). All take the kept frames through feed(), reset() and close(), and
    close() never waits. The functions they emit through hold the recorder while a worker that
    close() does not wait for emits (#134), and post-process the text on the worker's thread, so that
    it looks like the text that will be pasted (#238, preview_text)."""
    shown = PreviewText(lambda: ConfigManager.get_config_section('post_processing'))

    def emit_preview(take, committed, provisional):
        texts = shown.update(committed, provisional)
        if texts is not None:
            recorder.previewSignal.emit(take, *texts)

    preview = None
    state = whisper_stream_wcpp.state(recorder.local_model)
    if state.ready:
        preview = whisper_stream_wcpp.start_for_take(recorder.local_model, emit_preview)
    elif whispercpp_preview.leaves_it_to_pytorch(state):
        preview = whisper_stream.start_for_take(emit_preview)
    if preview is not None:
        return preview
    return streaming_partials.start_for_take(
        lambda take, text: recorder.partialSignal.emit(take, shown.partial(text)))


def start_spectrum(recorder):
    """The measure of the take's spectrum (#255), or None unless the label shows one. The recorder
    feeds it on its own thread, never in the audio callback. What it measures goes to the label by
    `bandsSignal` and nowhere else: it is never logged or stored."""
    if not recorder.wants_bands:
        return None
    from whisperwriter.voice_spectrum import BandMeter
    return BandMeter()


def peak_level(block):
    """The loudest sample of a block's first channel as 0..1 (int16 full scale = 1.0).

    The only work the live level meter does on PortAudio's thread: two reductions over the
    block, no copy, and no abs() (which would overflow on -32768).
    """
    samples = block[:, 0]
    if samples.size == 0:
        return 0.0
    return max(int(samples.max()), -int(samples.min()), 0) / 32768.0


class ResultThread(QThread):
    """Records one take and emits its transcription; see the module docstring."""

    statusSignal = Signal(str)
    # The text, a str; `object`, so that what `mark` made of it arrives as it is. main.py sets `mark` before
    # the start: when the text arrives, a newer take may have begun, and nothing else tells which take it is of.
    resultSignal = Signal(object)
    mark = staticmethod(lambda text: text)
    # The window that was in front when the recording began, set by main.py before the start when there is one:
    # a recording that fails is listed with it, for the text that it may get later (#296)
    window: object = None
    levelSignal = Signal(float)      # peak of each 30 ms block, 0..1, for the REC label's waveform
    # #255: how loud each band of the voice is in each 30 ms frame (voice_spectrum.BandMeter), only
    # with `wants_bands`, which main.py sets before the start when the label shows the spectrum
    bandsSignal = Signal(object)
    wants_bands = False
    # #66 option B (M0): what the streaming model has heard so far, for the REC label's grey
    # text; only with misc.streaming_partials on (streaming_partials.py), never typed. The int is
    # the take's id (streaming_partials.begin_take): the label drops a partial of an older take
    partialSignal = Signal(int, str)
    # #71, #208: the live Whisper preview (start_preview), only with misc.whisper_stream_preview on,
    # never typed: (take id as above, final text, provisional text after it)
    previewSignal = Signal(int, str, str)
    # How far a long transcription has got, a float 0..1, and None when the bar goes away; only a
    # take longer than one Whisper window emits it (0.3.0, transcribe_progress.py)
    progressSignal = Signal(object)
    # #26: one finished transcription's {'seconds', 'audio_s', 'tokens'}
    # (transcription_timing.report_async), emitted from that module's worker after the result
    timingSignal = Signal(object)
    # #150: the take as recorded (1-D int16, before the peak normalisation the engine gets), emitted
    # right after `resultSignal` of the same take, so a queued slot runs after the text's slot.
    # Only for a take that was transcribed; main.py checks it for a regular clicking noise.
    takeSignal = Signal(object)
    # #357: the server is alive but slow, and the wait goes on past the usual limit. Once a recorder.
    longWaitSignal = Signal()

    LISTEN_TIMEOUT_S = LISTEN_TIMEOUT_S      # the loop's wait, so a stop is seen with a silent device

    def __init__(self, local_model=None):
        super().__init__()
        self.local_model = local_model
        self.is_recording = False
        self.is_running = True
        self.sample_rate = None
        # Length in seconds of the take handed to transcribe(), for the status page's "per 30 s
        # window" figure (0.2.1 #8); None until a take is kept.
        self.audio_seconds = None
        # When the take ended: the user's stop, else the loop's own end (a pause, the longest
        # duration). For the log's time from there to the text.
        self._released = None
        # #247: the take as the microphone gave it (capture.Original), None at 16 kHz
        self._original = None
        self._waits = _waits_of(self)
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
        self._released = self._released or monotonic()
        self._set_flag('is_recording', False)

    def cancel(self):
        """The part of stop() that neither waits nor announces anything (the program ends, #285)."""
        self._set_flag('is_running', False)
        self._waits.end()

    def press_in_long_wait(self):
        """#357: the hotkey during the wait for a slow server (`api_watch.Waits.press`): None when no
        request waits past the usual limit, ASKED for the first press, which ends nothing, GIVEN_UP
        for the second one soon after, which ends the wait. Any thread."""
        return self._waits.press()

    def stop(self):
        """Cancel the dictation: announce 'idle', then block until the thread body returns."""
        self.cancel()
        self.statusSignal.emit('idle')
        self.wait()

    def run(self):
        """Thread body: one take from microphone to `resultSignal`.

        Exit paths and what they emit (after the initial 'recording'):
        - cancelled by `stop()` while recording or transcribing: nothing more ('idle' came from
          `stop()` itself), and a transcription that finished meanwhile is dropped;
        - take too short, or the wait for a slow server was ended (#357): 'idle', no result;
        - success: 'idle', then the text exactly as `transcribe()` returned it;
        - any exception: traceback to stderr, the failure into the error log (error_log, 0.3.0
          #69: its listeners show the toast and tell the label the reason), 'error', then an
          empty result.
        A thread whose `is_running` is already False returns without emitting anything.
        """
        stage = 'recording'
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

            stage = 'transcribe'
            self.statusSignal.emit('transcribing')
            ConfigManager.console_print('Transcribing...')
            started = time.time()
            with Progress(self.audio_seconds, lambda value: self.progressSignal.emit(value)), self._waits:
                kept = {} if self._original is None else {'original': self._original}
                if self.window is not None:
                    kept['window'] = self.window
                text = transcribe(audio, self.local_model, **kept)
            api = api_timing.take()     # what transcribe_api noted on this thread (#47)
            elapsed = time.time() - started
            ConfigManager.console_print(
                f'Transcription completed in {elapsed:.2f} seconds. Post-processed line: {text}')

            # (spec quirk, kept) a stop() that landed during transcription discards the text.
            if not self.is_running:
                return
            self.statusSignal.emit('idle')
            self.resultSignal.emit(self.mark(text))
            if self._released is not None:
                log.info('release to text: %d ms (%.1f s of sound)',
                         (monotonic() - self._released) * 1000, self.audio_seconds)
            self.takeSignal.emit(audio)
            # #26: the time, this take's own length and (counted on a worker, after the text
            # is out) the output tokens, for the status page. A lambda, so that the counting
            # worker holds this recorder: `timingSignal.emit` alone does not, and the app drops
            # a recorder when the next take starts (#134).
            transcription_timing.report_async(
                lambda timing: self.timingSignal.emit(timing), elapsed, self.audio_seconds, text,
                ConfigManager.get_config_section('model_options'), api=api)
        except api_watch.WaitEnded:
            ConfigManager.console_print('The wait for the server was ended.')
            if self.is_running:
                self.statusSignal.emit('idle')
        except Exception as error:
            traceback.print_exc()
            error_log.report(error, stage=stage)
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

        # The configured sample rate is deliberately ignored: everything below works on 16 kHz
        # frames, whatever the microphone is opened at (capture.TakeSound).
        self.sample_rate = SAMPLE_RATE
        frame_len = int(self.sample_rate * FRAME_MS / 1000)
        # 0.2.1 #60: the take ends (and is transcribed) once it is this long; 0 = no limit.
        max_frames = max_duration_frames(options)

        # Voice-activity detection runs only in the VAD modes; the manual modes end on
        # stop_recording() alone.
        detector = webrtcvad.Vad(VAD_AGGRESSIVENESS) if mode in VAD_MODES else None
        silence_frames = int(silence_ms / FRAME_MS)
        # The first 150 ms are recorded but hidden from the detector, so the key press that
        # started the take is not mistaken for speech.
        hidden_frames = IGNORED_START_MS * self.sample_rate // 1000 // frame_len
        heard_speech = False
        silent_run = 0

        sound = TakeSound(frame_len)
        wake = Event()
        watch = _NoAudioWatch(self.LISTEN_TIMEOUT_S)

        def on_audio(indata, frame_count, time_info, status):
            # Runs on PortAudio's thread.
            watch.heard()
            audio_stats.note_callback(status)
            self.levelSignal.emit(peak_level(indata))
            sound.push(indata[:, 0])
            wake.set()

        frames = []
        # #66 option B (M0) / #71: None unless a preview setting is on and its model is in place;
        # it gets each kept frame as well, the take itself is unchanged.
        partials = start_preview(self)
        spectrum = start_spectrum(self)
        try:
            # #76: --simulate-error dead-mic swaps in a stream that never calls back
            open_stream = simulate.DeadInputStream if simulate.take('dead-mic') else sd.InputStream
            with Microphone(open_stream, sound, capture_rate(device), device, on_audio):
                # #76: the wait times out, so a device that delivers nothing cannot hold
                # stop_recording() / stop() up (the flags are re-read after every timeout), and
                # one that never delivers at all is given up on after NO_AUDIO_TIMEOUT_S.
                ended = False
                while not ended and self.is_running and self.is_recording:
                    woke = wake.wait(timeout=self.LISTEN_TIMEOUT_S)
                    wake.clear()
                    if not woke and self.is_running and self.is_recording and watch.idle():
                        raise NoAudioError(_device_name(device))
                    # #71: every whole frame that is waiting, not just one: after a stall the
                    # device delivers several blocks before the loop wakes
                    while True:
                        frame = sound.take_frame()
                        if frame is None:
                            break
                        frames.append(frame)
                        if partials is not None:
                            partials.feed(frame)
                        if spectrum is not None:
                            self.bandsSignal.emit(spectrum.feed(frame))
                        if max_frames and len(frames) >= max_frames:
                            ConfigManager.console_print('Maximum duration reached.')
                            ended = True
                            break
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
                            # Counted before any speech too; it just cannot end the take until
                            # speech has been heard.
                            silent_run += 1
                        if heard_speech and silent_run > silence_frames:
                            ended = True
                            break
                self._released = self._released or monotonic()
        finally:
            # The preview is cancelled first, then the take is transcribed (#208)
            if partials is not None:
                partials.close()
        # Whatever is still pending (a partial frame, or frames after the one that ended the take)
        # is dropped with `sound`.

        audio, self._original = sound.finish_take(frames)
        n = audio.size
        ConfigManager.console_print(
            f'Recording finished. Size: {n} samples, '
            f'Duration: {n / self.sample_rate:.2f} seconds')
        if n * 1000 / self.sample_rate < min_ms:
            ConfigManager.console_print('Discarded due to being too short.')
            return None
        self.audio_seconds = n / self.sample_rate
        return audio


class _SegmentCutter:
    """Cuts a stream of 30 ms frames into segments at pauses in speech (continuous mode).

    The same voice-activity rules as one take of `ResultThread`: the first
    `IGNORED_START_MS` of the session are recorded but hidden from the detector, a pause only
    counts after speech was heard, and the frame that completes the pause belongs to the
    segment it ends. The frame after it opens the next segment, so no frame falls between two.
    """

    def __init__(self, detector, sample_rate, silence_frames, hidden_frames, max_frames=0):
        self.detector = detector
        self.sample_rate = sample_rate
        self.silence_frames = silence_frames
        self.hidden_frames = hidden_frames
        # 0.2.1 #60: a segment that reaches this many frames is cut there (0 = no limit)
        self.max_frames = max_frames
        self._start_over()

    def _start_over(self):
        self.frames = []
        self.heard_speech = False
        self.silent_run = 0

    def feed(self, frame):
        """Add one frame; return the finished segment (1-D int16) when this frame ends one."""
        self.frames.append(frame)
        if self.hidden_frames > 0:
            self.hidden_frames -= 1
            return None
        if self.detector.is_speech(frame.tobytes(), self.sample_rate):
            self.silent_run = 0
            self.heard_speech = True
        else:
            self.silent_run += 1
        if self.heard_speech and self.silent_run > self.silence_frames:
            return self._take()
        if self.max_frames and len(self.frames) >= self.max_frames:
            # the longest a segment may be: cut here and keep recording; a stretch with no
            # speech in it is dropped, as finish() drops one
            if self.heard_speech:
                return self._take()
            self._start_over()
        return None

    def finish(self, leftover):
        """The segment still open when the session ends, with the samples that did not make
        a whole frame; None when no speech was heard in it (nothing worth transcribing)."""
        if not self.heard_speech:
            return None
        if leftover.size:
            self.frames.append(leftover)
        return self._take()

    def _take(self):
        audio = np.concatenate(self.frames)
        self._start_over()
        return audio


def session_id_now():
    """A continuous session's id: its start time as 'YYYYMMDD-HHMMSS-mmm' (sortable, unique
    per machine; the shape of a recording's file name without '.wav', rc.5 item 26)."""
    now = datetime.now()
    return now.strftime('%Y%m%d-%H%M%S-') + f'{now.microsecond // 1000:03d}'


class ContinuousRecorder(QThread):
    """Continuous mode: one session, many segments, no gap between them.

    The microphone stream stays open from `start()` until the session ends. The thread body
    only listens: it cuts the audio into segments at pauses in speech (`_SegmentCutter`) and
    queues each finished segment at once, so the next one is being recorded while the previous
    one is transcribed on a worker thread. Results are emitted in recording order, even when
    several workers finish out of order.

    Same two signals as `ResultThread` (`statusSignal`: 'recording', 'transcribing', 'idle',
    'error'; `resultSignal`: the text of one segment), so `main.py` wires either the same way.
    `resultSignal` fires once per segment; `sessionEndedSignal` once when the session is over
    (#75: main.py collects the segments and pastes them then).

    - `stop_recording()`: the user ends the session. The segment being recorded is closed
      where it is (kept when speech was heard in it and it is long enough), every queued
      segment is transcribed and emitted, then the thread ends with 'idle'.
    - `stop()`: cancel. Nothing queued is transcribed or emitted any more; blocks until the
      thread has returned (a transcription already running finishes first).

    `workers` is how many transcriptions may run at once (the recorder always keeps listening);
    with `recording_options.use_previous_context` on, the segments are transcribed one at a
    time, each with the text of the one before it as context.

    A segment whose transcription raises is reported ('error') and skipped; the session goes
    on. An error that ends the session (the microphone cannot be opened) is reported after the
    queued segments were delivered.
    """

    statusSignal = Signal(str)
    # One segment's text, as `mark` made it; see ResultThread. main.py's mark names the session (#287).
    resultSignal = Signal(object)
    mark = staticmethod(lambda report: report)
    window: object = None            # as ResultThread's
    # Told the session's id once, on this thread, before anything is reported (#321).
    note_session_id = staticmethod(lambda session_id: None)
    levelSignal = Signal(float)      # peak of each 30 ms block, 0..1, for the REC label's waveform
    bandsSignal = Signal(object)     # #255: the spectrum of each frame, as ResultThread.bandsSignal
    wants_bands = False
    timingSignal = Signal(object)    # #26: one segment's timing, as ResultThread.timingSignal
    partialSignal = Signal(int, str)    # #66 (M0): (take id, the segment so far), as ResultThread's
    previewSignal = Signal(int, str, str)   # #71: (take id, final, provisional), as ResultThread's
    # #75: the session is over (True: it ended on a failure, False: the user stopped it). Emitted
    # once, after the last `resultSignal`, so the receiver has every segment when it arrives;
    # never for a cancelled session (`stop()`), which delivers nothing. The bool goes through `mark` too.
    sessionEndedSignal = Signal(object)
    # #108: how many segments are in flight (cut and handed to the workers, no result or failure
    # yet), emitted every time that number changes, always under `_order`, so a receiver sees the
    # counts in the order they happened. The floating label's transcript box shows a spinner
    # while it is above zero and the box has text.
    recognisingSignal = Signal(int)
    # #150: a segment as recorded (1-D int16, before the peak normalisation the engine gets),
    # emitted by the listening thread at the moment the segment is handed to the workers, so in
    # the order the segments were cut and while the session is still going. Like ResultThread's.
    takeSignal = Signal(object)
    longWaitSignal = Signal()        # #357: as ResultThread's

    LISTEN_TIMEOUT_S = LISTEN_TIMEOUT_S      # how often a silent device is checked for a stop request
    ERROR_SHOWN_S = 2.0          # a mid-session segment error is shown this long, then REC again

    def __init__(self, local_model=None, workers=1):
        super().__init__()
        self.local_model = local_model
        self.is_running = True
        self.sample_rate = None
        self.segments_cut = 0            # segments queued for transcription so far
        self.session_id = None           # the session's start time, set when it starts (item 26)
        self.workers = max(1, workers)
        self._blocks = queue.SimpleQueue()   # audio from the callback; None = stop listening
        self._jobs = queue.SimpleQueue()     # (sequence number, audio); None = a worker may end
        self._order = threading.Lock()       # guards the four fields below
        self._finished = {}                  # sequence number -> text (None: nothing to emit)
        self._next_to_emit = 0
        self._queued = 0
        self._outstanding = 0                # queued and not yet emitted
        self._kept = {}                      # sequence number -> what keep_recording gave (#296)
        # True while the stream is open: the label says REC for the whole session and turns
        # to Transcribing only after the user ends it, so a segment error in between hands
        # the label back to 'recording' once the error is shown.
        self._listening = False
        self._waits = _waits_of(self)

    # -- control (GUI thread) ---------------------------------------------------------------

    def stop_recording(self):
        """End the session after finishing the current segment and everything queued."""
        self._blocks.put(None)

    def cancel(self):
        """As ResultThread.cancel()."""
        self.is_running = False
        self._blocks.put(None)
        self._waits.end()

    def press_in_long_wait(self):
        """As ResultThread.press_in_long_wait(), once the recording is over (None before): given up,
        the segments that have no text yet are left out, and the session delivers the others."""
        return None if self._listening else self._waits.press()

    def stop(self):
        """Cancel the session: announce 'idle', then block until the thread has returned."""
        self.cancel()
        self.statusSignal.emit('idle')
        self.wait()

    # -- the thread body --------------------------------------------------------------------

    def run(self):
        if not self.is_running:
            return
        failed = False
        threads = []
        try:
            self.session_id = session_id_now()
            self.note_session_id(self.session_id)
            self.statusSignal.emit('recording')
            ConfigManager.console_print('Recording...')
            options = ConfigManager.get_config_section('recording_options')
            use_context = bool(options.get('use_previous_context'))
            count = 1 if use_context else self.workers
            threads = [threading.Thread(target=self._transcribe_jobs, args=(use_context,),
                                        daemon=True) for _ in range(count)]
            for thread in threads:
                thread.start()
            self._listening = True
            self._listen(options)
        except Exception as error:
            traceback.print_exc()
            failed = True
            error_log.report(error, stage='recording')      # #69
        finally:
            self._listening = False
            for _ in threads:
                self._jobs.put(None)
            with self._order:
                waiting = self._outstanding
            if waiting and self.is_running and not failed:
                self.statusSignal.emit('transcribing')
            for thread in threads:
                thread.join()
        if self.is_running:
            self.sessionEndedSignal.emit(self.mark(failed))       # #75, after every result was emitted
        if failed:
            self.statusSignal.emit('error')
        elif self.is_running:
            self.statusSignal.emit('idle')

    def _listen(self, options):
        """Read the stream until `stop_recording()` / `stop()`, queueing every finished segment."""
        silence_ms = options.get('silence_duration') or 900
        device = resolve_input_device(options.get('sound_device'))
        self.sample_rate = SAMPLE_RATE
        frame_len = int(self.sample_rate * FRAME_MS / 1000)
        cutter = _SegmentCutter(
            webrtcvad.Vad(VAD_AGGRESSIVENESS), self.sample_rate,
            silence_frames=int(silence_ms / FRAME_MS),
            hidden_frames=IGNORED_START_MS * self.sample_rate // 1000 // frame_len,
            max_frames=max_duration_frames(options))
        min_ms = options.get('min_duration') or 100

        watch = _NoAudioWatch(self.LISTEN_TIMEOUT_S)

        def on_audio(indata, frame_count, time_info, status):
            # Runs on PortAudio's thread; the buffer is reused, so keep a copy.
            watch.heard()
            audio_stats.note_callback(status)
            self.levelSignal.emit(peak_level(indata))
            self._blocks.put(np.array(indata[:, 0], dtype=np.int16))

        sound = TakeSound(frame_len)
        # #66 option B (M0) / #71: preview of the segment being recorded; starts over at each cut.
        partials = start_preview(self)
        spectrum = start_spectrum(self)
        try:
            # #76: --simulate-error dead-mic swaps in a stream that never calls back
            open_stream = simulate.DeadInputStream if simulate.take('dead-mic') else sd.InputStream
            with Microphone(open_stream, sound, capture_rate(device), device, on_audio):
                while self.is_running:
                    try:
                        block = self._blocks.get(timeout=self.LISTEN_TIMEOUT_S)
                    except queue.Empty:
                        # #76: a stream that has delivered nothing at all is dead, not quiet
                        if watch.idle():
                            raise NoAudioError(_device_name(device))
                        continue
                    if block is None:
                        break
                    sound.push(block)
                    while True:
                        frame = sound.take_frame()
                        if frame is None:
                            break
                        if partials is not None:
                            partials.feed(frame)
                        if spectrum is not None:
                            self.bandsSignal.emit(spectrum.feed(frame))
                        segment = cutter.feed(frame)
                        if segment is not None:
                            # #208: the preview of the next segment and the transcription of
                            # this one run at the same time, neither waits for the other
                            if partials is not None:
                                partials.reset()
                            self._queue_segment(segment, min_ms, sound.original(segment.size))
                        sound.keep_last(len(cutter.frames) * frame_len)
        finally:
            if partials is not None:
                partials.close()
        if self.is_running:
            tail = cutter.finish(sound.rest())
            if tail is not None:
                self._queue_segment(tail, min_ms, sound.original(tail.size))

    def _queue_segment(self, audio, min_ms, original=None):
        """Hand a finished segment to the workers, unless it is too short to be speech.
        `original`: the same stretch as the microphone gave it, for the kept recording (#247)."""
        n = audio.size
        ConfigManager.console_print(
            f'Segment finished. Size: {n} samples, Duration: {n / self.sample_rate:.2f} seconds')
        if n * 1000 / self.sample_rate < min_ms:
            ConfigManager.console_print('Discarded due to being too short.')
            return
        with self._order:
            sequence = self._queued
            self._queued += 1
            self._outstanding += 1
            self.recognisingSignal.emit(self._outstanding)      # #108: a segment is in flight
        self.segments_cut = self._queued
        # #296: now, not when a worker takes it: the program may end while it waits for its turn
        saved = keep_recording(audio, original, SessionSegment(self.session_id, sequence + 1))
        if saved is not None:
            self._kept[sequence] = saved
        self._jobs.put((sequence, audio))
        self.takeSignal.emit(audio)

    # -- the workers ------------------------------------------------------------------------

    def _transcribe_jobs(self, use_context):
        previous, spoken = None, 0      # the last text, and the number of its segment
        while True:
            job = self._jobs.get()
            if job is None:
                return
            sequence, audio = job
            saved = self._kept.pop(sequence, None)
            if not self.is_running:
                continue                       # cancelled: nothing is emitted any more
            text = None
            try:
                started = time.time()
                if previous and record_delete.was_deleted(recordings_dir(), self.session_id, spoken):
                    previous = None             # #354: a deleted text is not sent any more
                kept = {} if saved is None else {'saved': saved}
                if self.window is not None:
                    kept['window'] = self.window
                with self._waits:
                    text = transcribe(audio, self.local_model,
                                      context=previous if use_context else None,
                                      session=SessionSegment(self.session_id, sequence + 1), **kept)
                api = api_timing.take()     # this worker's own note (#47)
                elapsed = time.time() - started
                ConfigManager.console_print(
                    f'Transcription completed in {elapsed:.2f} seconds. '
                    f'Post-processed line: {text}')
                if text:
                    previous, spoken = text, sequence + 1
                # #26: this segment's own time and length for the status page, in the order
                # the segments finish (the most recent one is the last transcription). A lambda
                # as in ResultThread: the counting worker holds this recorder (#134).
                transcription_timing.report_async(
                    lambda timing: self.timingSignal.emit(timing), elapsed,
                    audio.size / self.sample_rate, text,
                    ConfigManager.get_config_section('model_options'), api=api)
            except api_watch.WaitEnded:
                ConfigManager.console_print('The wait for the server was ended.')
            except Exception as error:
                traceback.print_exc()
                error_log.report(error, stage='transcribe')      # #69
                self.statusSignal.emit('error')
                self._back_to_recording_later()
            self._deliver(sequence, text)

    def _back_to_recording_later(self):
        """After a segment error the session still records: once the error has been on show
        for ERROR_SHOWN_S, say 'recording' again (unless the session ended meanwhile)."""
        def back():
            if self._listening and self.is_running:
                self.statusSignal.emit('recording')
        timer = threading.Timer(self.ERROR_SHOWN_S, back)
        timer.daemon = True
        timer.start()

    def _deliver(self, sequence, text):
        """Emit `text` once every earlier segment has been emitted (or skipped)."""
        with self._order:
            self._finished[sequence] = text
            while self._next_to_emit in self._finished:
                ready = self._finished.pop(self._next_to_emit)
                self._next_to_emit += 1
                self._outstanding -= 1
                if ready is not None and self.is_running:
                    self.resultSignal.emit(self.mark(ready))
                # #108: after its result, so the text is in the box before the spinner leaves; a
                # failed segment (None) leaves the count too
                self.recognisingSignal.emit(self._outstanding)
