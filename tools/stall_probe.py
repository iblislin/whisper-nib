#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Reproduce and measure the continuous-mode REC waveform stall (rc.6 item 17).

The user report (Windows, rc.5): in continuous mode the REC label's waveform freezes around the
moment a segment is cut. The probe feeds a synthetic speech-like signal (voiced bursts of
harmonics, separated by pauses longer than `silence_duration`) through

- the REAL `ContinuousRecorder` (the real callback, queue, `_SegmentCutter`, real webrtcvad),
  with `sounddevice.InputStream` replaced by a feeder that calls that callback every 30 ms in
  real time, from its own thread, like PortAudio does;
- the REAL main-window wiring: `WhisperWriterApp.initialize_components()`,
  `start_result_thread()`, `on_transcription_complete()` and the real `RecIndicator`, with the
  recorder's signals connected exactly as the application connects them;
- a fake transcriber that takes `--latency` seconds and returns `--chars` characters;
- a fake input simulator whose `typewrite` costs what the real one costs: one
  `time.sleep(writing_key_press_delay)` per character.

Measured: (a) the GUI event loop's longest stall (a 16 ms QTimer's longest gap, minus the 16 ms),
(b) the longest gap between two repaints of the waveform while it is shown, (c) audio-callback
lateness (actual call time minus scheduled time), (d) blocks lost (the feeder's count against
what the recorder's segment cutter received), (e) PortAudio-style overflow flags, sent and
counted by the recorder (`audio_stats`, once it exists).

The feeder models a device ring buffer of `--ring-ms`: a block the callback did not collect
within that time is overwritten (counted as dropped) and the next callback carries the
`input_overflow` flag, which is what PortAudio's host buffer does when the callback is late.

`--typing inline` runs typing on the GUI thread (the rc.5 behaviour); `--typing worker` (the
default) is the application's order-preserving typing worker.

    QT_QPA_PLATFORM=offscreen ~/venv/whisper-writer/bin/python tools/stall_probe.py \
        --latency 3 --chars 200 --typing inline
"""
import argparse
import json
import os
import sys
import tempfile
import threading
import time
import types
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import numpy as np  # noqa: E402
from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

SAMPLE_RATE = 16000
BLOCK = 480                      # 30 ms, the recorder's frame
PERIOD_S = BLOCK / SAMPLE_RATE
GUI_TICK_MS = 16


# -- the synthetic signal -----------------------------------------------------------------

def voiced(samples, f0=130.0, seed=0):
    """Voiced speech-like audio: a vibrato'd harmonic series under two formant peaks, a
    syllable-rate amplitude envelope and a little noise. webrtcvad (aggressiveness 2) takes
    every full frame of it for speech."""
    rng = np.random.default_rng(seed)
    t = np.arange(samples) / SAMPLE_RATE
    freq = f0 * (1 + 0.03 * np.sin(2 * np.pi * 4 * t))
    phase = 2 * np.pi * np.cumsum(freq) / SAMPLE_RATE
    wave = np.zeros(samples)
    for k in range(1, 30):
        harmonic = k * f0
        gain = (np.exp(-((harmonic - 700) / 400) ** 2)
                + 0.6 * np.exp(-((harmonic - 1800) / 600) ** 2) + 0.05)
        wave += gain / k ** 0.3 * np.sin(k * phase)
    wave *= 0.6 + 0.4 * np.sin(2 * np.pi * 3 * t) ** 2
    wave = wave / np.abs(wave).max() * 9000 + rng.normal(0, 60, samples)
    return wave.astype(np.int16)


def pause(samples, seed=1):
    return np.random.default_rng(seed).normal(0, 3, samples).astype(np.int16)


def speech_signal(bursts, speech_s, pause_s, lead_s=0.3):
    """`lead_s` of quiet, then `bursts` x (speech, pause). Every pause is longer than the
    silence_duration the probe configures, so each burst becomes one segment."""
    def n(seconds):
        return int(seconds * SAMPLE_RATE) // BLOCK * BLOCK
    parts = [pause(n(lead_s))]
    for i in range(bursts):
        parts += [voiced(n(speech_s), seed=i), pause(n(pause_s), seed=100 + i)]
    return np.concatenate(parts)


# -- the fakes ----------------------------------------------------------------------------

class Feed:
    """What the fake input stream did: schedule, lateness, ring-buffer drops, flags sent."""

    def __init__(self, signal, ring_s, inject_overflow_at=()):
        self.signal = signal
        self.inject_overflow_at = set(inject_overflow_at)   # block indices flagged on purpose
        self.total_blocks = len(signal) // BLOCK
        self.ring_s = ring_s
        self.delivered = 0
        self.dropped = 0
        self.flags_sent = 0
        self.lateness_s = []
        self.finished = threading.Event()


def make_input_stream(feed):
    """A `sounddevice.InputStream` stand-in bound to `feed`."""
    import sounddevice as sd

    class FakeInputStream:
        def __init__(self, samplerate=None, channels=1, dtype='int16', blocksize=BLOCK,
                     device=None, callback=None, **_):
            assert blocksize == BLOCK and channels == 1 and dtype == 'int16'
            self.callback = callback
            self._stop = threading.Event()
            self._thread = threading.Thread(target=self._run, daemon=True, name='fake-portaudio')

        def __enter__(self):
            self._thread.start()
            return self

        def __exit__(self, *exc):
            self._stop.set()
            self._thread.join(timeout=5)
            return False

        def _run(self):
            buffer = np.zeros((BLOCK, 1), dtype=np.int16)     # reused, like PortAudio's
            start = time.perf_counter()
            index = 0
            overflow = False
            while index < feed.total_blocks and not self._stop.is_set():
                due = start + (index + 1) * PERIOD_S           # block `index` is complete now
                wait = due - time.perf_counter()
                if wait > 0:
                    time.sleep(wait)
                now = time.perf_counter()
                # the device ring holds ring_s: older blocks were overwritten before we came
                while now - (start + (index + 1) * PERIOD_S) > feed.ring_s \
                        and index < feed.total_blocks - 1:
                    index += 1
                    feed.dropped += 1
                    overflow = True
                due = start + (index + 1) * PERIOD_S
                feed.lateness_s.append(max(0.0, now - due))
                buffer[:, 0] = feed.signal[index * BLOCK:(index + 1) * BLOCK]
                status = sd.CallbackFlags()
                overflow = overflow or index in feed.inject_overflow_at
                if overflow:
                    status.input_overflow = True
                    feed.flags_sent += 1
                    overflow = False
                feed.delivered += 1
                self.callback(buffer, BLOCK, None, status)
                index += 1
            feed.finished.set()

    return FakeInputStream


class FakeSimulator:
    """InputSimulator stand-in: `typewrite` costs one `delay` sleep per character."""

    def __init__(self, delay):
        self.delay = delay
        self.typed = []                    # (thread ident, started, finished, text)
        self.target_window_id = None
        self.last_paste = mock.MagicMock()

    def remember_target_window(self):
        pass

    def typewrite(self, text, replace=None):
        started = time.perf_counter()
        for _ in text:
            time.sleep(self.delay)
        self.typed.append((threading.get_ident(), started, time.perf_counter(), text))
        return types.SimpleNamespace(pasted=True, replaced=0, note=None)

    def cleanup(self):
        pass


class InlineTyping:
    """Typing on the calling (GUI) thread: what rc.5 did."""

    def submit(self, work, *args, **kwargs):
        work(*args, **kwargs)

    def drain(self, timeout=None):
        return True

    def close(self):
        pass


def segment_text(number, chars):
    head = f'[{number}] '
    return (head + 'word ' * chars)[:chars]


# -- the probe ----------------------------------------------------------------------------

def percentile(values, q):
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(q * (len(ordered) - 1))))]


def gaps(stamps):
    return [b - a for a, b in zip(stamps, stamps[1:])]


def run_probe(latency=3.0, chars=200, key_delay=0.005, typing='worker', bursts=2,
              speech_s=1.0, pause_s=0.6, silence_ms=300, ring_ms=100, timeout_s=60.0,
              inject_overflow_at=(), app=None):
    """One real-time run; returns the measured numbers as a dict (times in ms).

    `inject_overflow_at`: block indices on which the fake device reports `input_overflow`,
    as PortAudio would (a test of the overflow counting)."""
    import main
    import result_thread as rt
    from ui.rec_indicator import RecIndicator
    from utils import ConfigManager

    app = app or QApplication.instance() or QApplication(sys.argv)
    if _audio_stats() is not None:
        _audio_stats().reset()        # the counts are this run's own
    signal =speech_signal(bursts, speech_s, pause_s)
    feed = Feed(signal, ring_ms / 1000, inject_overflow_at)
    simulator = FakeSimulator(key_delay)
    gui_ident = threading.get_ident()
    recordings = tempfile.mkdtemp(prefix='stall-probe-')

    manager = ConfigManager()
    manager.schema = manager.load_config_schema()
    manager.config = manager.load_default_config()
    manager.config['recording_options'].update({
        'recording_mode': 'continuous', 'silence_duration': silence_ms, 'min_duration': 100})
    manager.config['post_processing']['writing_key_press_delay'] = key_delay
    manager.config['misc'].update({'print_to_terminal': False, 'recordings_dir': recordings,
                                   'noise_on_completion': False, 'status_indicator': True})

    fed_frames = [0]
    original_feed = rt._SegmentCutter.feed

    def counting_feed(cutter, frame):
        fed_frames[0] += 1
        return original_feed(cutter, frame)

    def fake_transcribe(audio, model, context=None, session=None):
        time.sleep(latency)
        return segment_text(session.number if session else 0, chars)

    paints, recording_paints = [], []
    original_paint = RecIndicator.paintEvent

    def timed_paint(indicator, event):
        now = time.perf_counter()
        paints.append(now)
        if indicator._wave:
            recording_paints.append(now)
        return original_paint(indicator, event)

    with mock.patch.object(ConfigManager, '_instance', manager), \
            mock.patch.object(rt, 'sd', types.SimpleNamespace(
                InputStream=make_input_stream(feed))), \
            mock.patch.object(rt, 'transcribe', fake_transcribe), \
            mock.patch.object(rt, 'resolve_input_device', lambda value: None), \
            mock.patch.object(rt._SegmentCutter, 'feed', counting_feed), \
            mock.patch.object(RecIndicator, 'paintEvent', timed_paint), \
            mock.patch.object(main, 'InputSimulator', lambda: simulator), \
            mock.patch.object(main, 'KeyListener'), \
            mock.patch.object(main, 'create_local_model'), \
            mock.patch.object(main.WhisperWriterApp, 'start_ipc_server'), \
            mock.patch.object(main.WhisperWriterApp, 'create_tray_icon'), \
            mock.patch.object(main.WhisperWriterApp, 'setup_updater'), \
            mock.patch.object(main.WhisperWriterApp, 'notify'):
        host = main.WhisperWriterApp.__new__(main.WhisperWriterApp)
        main.QObject.__init__(host)
        host.app = app
        host.settings_window = mock.MagicMock()
        host.update_controller = None
        host.initialize_components()
        host.tray = mock.MagicMock()
        if typing == 'inline':
            host.typist = InlineTyping()

        ticks = []
        tick = QTimer()
        tick.setInterval(GUI_TICK_MS)
        tick.timeout.connect(lambda: ticks.append(time.perf_counter()))

        loop = QEventLoop()
        state = {'stop_sent': False, 'deadline': time.perf_counter() + timeout_s}

        def settled():
            thread = host.result_thread
            if thread.isRunning():
                return False
            drain = getattr(getattr(host, 'typist', None), 'drain', None)
            return len(simulator.typed) >= bursts and (drain is None or drain(0))

        def poll():
            if feed.finished.is_set() and not state['stop_sent']:
                state['stop_sent'] = True
                host.result_thread.stop_recording()
            if settled() or time.perf_counter() > state['deadline']:
                loop.quit()

        poller = QTimer()
        poller.setInterval(20)
        poller.timeout.connect(poll)

        tick.start()
        started = time.perf_counter()
        host.start_result_thread()
        poller.start()
        loop.exec()
        elapsed = time.perf_counter() - started
        tick.stop()
        poller.stop()
        app.processEvents()
        recorder = host.result_thread
        recorder.wait(5000)
        counted = _counted_events()
        typist = getattr(host, 'typist', None)
        if typist is not None and not isinstance(typist, InlineTyping):
            typist.close()
        host.rec_indicator.hide()
        host.rec_indicator.deleteLater()

    tick_gaps = gaps(ticks)
    wave_gaps = gaps(recording_paints)
    lateness = feed.lateness_s
    typed = simulator.typed
    typed_in_order = [text for _, _, _, text in typed]
    return {
        'settings': {'latency_s': latency, 'chars': chars, 'key_delay_s': key_delay,
                     'typing': typing, 'bursts': bursts, 'ring_ms': ring_ms},
        'elapsed_s': round(elapsed, 2),
        'segments_cut': recorder.segments_cut,
        'results_typed': len(typed),
        'typed_in_order': typed_in_order == [segment_text(i + 1, chars) for i in range(len(typed))],
        'typed_on_gui_thread': sum(1 for ident, *_ in typed if ident == gui_ident),
        'gui_stall_ms': round(max([g * 1000 - GUI_TICK_MS for g in tick_gaps] + [0.0]), 1),
        'gui_gaps_over_50ms': sum(1 for g in tick_gaps if g * 1000 - GUI_TICK_MS > 50),
        'waveform_repaints': len(recording_paints),
        'waveform_max_gap_ms': round(max([g * 1000 for g in wave_gaps] + [0.0]), 1),
        'callback_late_p99_ms': round(percentile(lateness, 0.99) * 1000, 2),
        'callback_late_max_ms': round(max(lateness + [0.0]) * 1000, 2),
        'blocks_scheduled': feed.total_blocks,
        'blocks_delivered': feed.delivered,
        'blocks_dropped_by_ring': feed.dropped,
        'blocks_seen_by_cutter': fed_frames[0],
        'blocks_lost': feed.total_blocks - fed_frames[0],
        'overflow_flags_sent': feed.flags_sent,
        'overflow_flags_counted': counted,
    }


def _audio_stats():
    """The module counting audio callback flags (rc.6 item 17); None where it does not exist,
    so the probe also runs against the rc.5 code."""
    try:
        import audio_stats
    except ImportError:
        return None
    return audio_stats


def _counted_events():
    """Input overflows the recorder counted; None where nothing counts them."""
    stats = _audio_stats()
    return None if stats is None else stats.snapshot().get('input_overflow', 0)


ROWS = (
    ('GUI event-loop stall, longest (ms)', 'gui_stall_ms'),
    ('GUI gaps over 50 ms (count)', 'gui_gaps_over_50ms'),
    ('waveform repaints while shown', 'waveform_repaints'),
    ('waveform repaint gap, longest (ms)', 'waveform_max_gap_ms'),
    ('audio callback lateness p99 (ms)', 'callback_late_p99_ms'),
    ('audio callback lateness max (ms)', 'callback_late_max_ms'),
    ('blocks scheduled by the feed', 'blocks_scheduled'),
    ('blocks dropped by the device ring', 'blocks_dropped_by_ring'),
    ('blocks the segment cutter received', 'blocks_seen_by_cutter'),
    ('blocks lost (scheduled - received)', 'blocks_lost'),
    ('overflow flags sent', 'overflow_flags_sent'),
    ('overflow flags counted by the recorder', 'overflow_flags_counted'),
    ('segments cut', 'segments_cut'),
    ('results typed', 'results_typed'),
    ('typed in order', 'typed_in_order'),
    ('typewrite calls on the GUI thread', 'typed_on_gui_thread'),
    ('run time (s)', 'elapsed_s'),
)


def format_table(result):
    width = max(len(label) for label, _ in ROWS)
    lines = [f'{label:<{width}}  {result[key]}' for label, key in ROWS]
    return '\n'.join([f'settings: {json.dumps(result["settings"])}'] + lines)


def main_cli(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--latency', type=float, default=3.0, help='fake transcriber seconds')
    parser.add_argument('--chars', type=int, default=200, help='characters per result')
    parser.add_argument('--key-delay', type=float, default=0.005,
                        help='seconds per typed character (the setting writing_key_press_delay; '
                             'use 0.0156 to mimic Windows sleep granularity)')
    parser.add_argument('--typing', choices=('worker', 'inline'), default='worker')
    parser.add_argument('--bursts', type=int, default=3, help='speech bursts = segments')
    parser.add_argument('--speech', type=float, default=1.0, help='seconds of speech per burst')
    parser.add_argument('--pause', type=float, default=0.6, help='seconds of pause after a burst')
    parser.add_argument('--silence-ms', type=int, default=300)
    parser.add_argument('--ring-ms', type=int, default=100)
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)
    result = run_probe(latency=args.latency, chars=args.chars, key_delay=args.key_delay,
                       typing=args.typing, bursts=args.bursts, speech_s=args.speech,
                       pause_s=args.pause, silence_ms=args.silence_ms, ring_ms=args.ring_ms)
    print(json.dumps(result) if args.json else format_table(result))
    return 0


if __name__ == '__main__':
    sys.exit(main_cli())
