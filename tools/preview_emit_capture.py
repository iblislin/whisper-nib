# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Record what the live Whisper preview (#71) sends the transcript box, offline, for #234.

Feeds a wav file to `whisper_stream.PreviewWorker` the way a recorder does (30 ms frames), steps it
on this thread instead of the worker's (so every emit gets the audio time it was made at), and
writes the timeline as JSON: the test fixtures under tests/fixtures/preview_emits/ come from here.
Never a microphone: only files.

Two modes, the app's two recorders:

* `take` (one take, ResultThread): the frames only. A take longer than 24 s shows the piece cut.
* `continuous` (ContinuousResultThread): the frames go through the app's own `_SegmentCutter`
  (webrtcvad, the default 900 ms pause); at each cut the worker is reset, as the recorder does, and
  the segment's own text arrives `--latency` s later as the session text (`session` events) with the
  spinner (`recognising`) on meanwhile. The segment's text is this engine's last-step decode of the
  whole segment, standing in for the transcription model.

Both end the take the way the app does (#234 round 3): a `status` event ('transcribing', then
'idle'), then in one take the `result` (the engine's last step over what the preview had not
closed, standing in for the full pass) and in a session `session_end` (the paste).

The model runs on the GPU when one has `--gpu-gb` free, else on the CPU in fp32 (slow but exact
enough: the sequence's SHAPE is what the fixtures are for, not the last token).

    python tools/preview_emit_capture.py --mode take clip.wav --out take.json [--label NAME]
"""
import argparse
import json
import os
import sys
import wave

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src'))

from whisperwriter import whisper_stream  # noqa: E402

FRAME = whisper_stream.SAMPLE_RATE * 30 // 1000


def read_wav(path):
    with wave.open(path, 'rb') as w:
        if w.getframerate() != whisper_stream.SAMPLE_RATE or w.getsampwidth() != 2 or w.getnchannels() != 1:
            raise SystemExit(f'{path}: 16 kHz mono 16-bit wav expected')
        return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).copy()


def load_engine(device):
    import torch
    from whisperwriter import whisper_stream_engine as e
    paths = whisper_stream.find_model(whisper_stream.model_dir())
    if paths is None:
        raise SystemExit('no whisper-stream model folder')
    if device == 'cuda':
        return e.load(paths, gpu_gb=float(os.environ.get('GPU_GB', '3')))
    torch.set_num_threads(int(os.environ.get('THREADS', '8')))
    model = e.Model(paths['base'], device='cpu', dtype=torch.float32)
    model.load_encoder(paths['encoder'])
    return e.Engine(model, paths['rule'])


class SyncWorker(whisper_stream.PreviewWorker):
    """The worker, stepped on the caller's thread: `push(frame)` does what the worker thread does
    with one queue item. The thread the base class starts finds no engine and ends at once."""

    def __init__(self, engine, emit, cut_after):
        whisper_stream.log.disabled = True      # the thread's 'could not be loaded' is expected
        super().__init__(lambda: (_ for _ in ()).throw(RuntimeError('stepped by the caller')),
                         emit, cut_after=cut_after, budget_s=1e9)
        self._thread.join()
        whisper_stream.log.disabled = False
        self.failed = False
        self._engine = engine
        self._start_utterance()

    def push(self, item):
        for kind in self._take_more(item):
            if kind is whisper_stream._RESET:
                self._start_utterance(say=True)
            else:
                self._steps()


def last_text(engine, audio):
    """The engine's own decode of a whole segment (its last step), as the segment's transcription."""
    x = audio.astype(np.float32) / 32768.0
    piece, k = engine.new_piece(), 1
    while not whisper_stream.closes(k) and whisper_stream.need(k) * whisper_stream.SAMPLE_RATE < len(x):
        k += 1
    final, _ = piece.step(x[:30 * whisper_stream.SAMPLE_RATE], k, True, lambda: False)
    return final


def capture(engine, audio, mode, latency, cut_after):
    events, now = [], [0.0]

    def emit(final, provisional):
        events.append({'t': round(now[0], 3), 'kind': 'preview', 'final': final,
                       'provisional': provisional})

    worker = SyncWorker(engine, emit, cut_after)
    cutter, pending, session, outstanding = None, [], '', 0
    if mode == 'continuous':
        import webrtcvad
        from whisperwriter import result_thread as rt
        cutter = rt._SegmentCutter(
            webrtcvad.Vad(rt.VAD_AGGRESSIVENESS), whisper_stream.SAMPLE_RATE,
            silence_frames=900 // rt.FRAME_MS,
            hidden_frames=rt.IGNORED_START_MS * whisper_stream.SAMPLE_RATE // 1000 // FRAME)
    for i in range(0, len(audio) - FRAME + 1, FRAME):
        now[0] = (i + FRAME) / whisper_stream.SAMPLE_RATE
        while pending and pending[0][0] <= now[0]:
            t, text = pending.pop(0)
            session = ' '.join((session + text).split()) if text else session
            outstanding -= 1
            events.append({'t': round(t, 3), 'kind': 'session', 'text': session})
            events.append({'t': round(t, 3), 'kind': 'recognising', 'on': outstanding > 0})
        frame = audio[i:i + FRAME]
        worker.push(frame)
        if cutter is not None:
            segment = cutter.feed(frame)
            if segment is not None:
                worker.push(whisper_stream._RESET)
                outstanding += 1
                events.append({'t': round(now[0], 3), 'kind': 'recognising', 'on': True})
                pending.append((now[0] + latency, last_text(engine, segment)))
    # The take ends (the hotkey): the recorder closes the worker (no more preview) and the
    # whole take is transcribed (#234 round 3: the box must not empty meanwhile).
    end = len(audio) / whisper_stream.SAMPLE_RATE
    if cutter is not None:
        tail = cutter.finish(np.zeros(0, np.int16))
        if tail is not None:
            pending.append((end + latency, last_text(engine, tail)))
            outstanding += 1
            events.append({'t': round(end, 3), 'kind': 'recognising', 'on': True})
        if outstanding:
            events.append({'t': round(end, 3), 'kind': 'status', 'status': 'transcribing'})
        last = end
        for t, text in pending:
            session = ' '.join((session + text).split()) if text else session
            outstanding -= 1
            last = max(t, end)
            events.append({'t': round(last, 3), 'kind': 'session', 'text': session})
            events.append({'t': round(last, 3), 'kind': 'recognising', 'on': outstanding > 0})
        # ContinuousResultThread: sessionEndedSignal (the paste, then end_session_text), 'idle'
        events.append({'t': round(last, 3), 'kind': 'session_end'})
        events.append({'t': round(last, 3), 'kind': 'status', 'status': 'idle'})
    else:
        # ResultThread: 'transcribing', the full pass, then 'idle' and the result. The full pass
        # here is the engine's own last step over what the preview had not closed yet.
        events.append({'t': round(end, 3), 'kind': 'status', 'status': 'transcribing'})
        x = worker._sound().astype(np.float32) / 32768.0
        k = worker._k
        while whisper_stream.need(k) * whisper_stream.SAMPLE_RATE < len(x):
            k += 1          # the last step reads all of it
        rest = worker._piece.step(x, k, True, lambda: False)[0] if len(x) else ''
        result = ' '.join((worker._done + rest).split())
        events.append({'t': round(end + latency, 3), 'kind': 'status', 'status': 'idle'})
        events.append({'t': round(end + latency, 3), 'kind': 'result', 'text': result})
    return events


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('wav')
    parser.add_argument('--mode', choices=('take', 'continuous'), default='take')
    parser.add_argument('--out', required=True)
    parser.add_argument('--label', default='')
    parser.add_argument('--latency', type=float, default=0.8,
                        help='seconds from a segment cut to its text (continuous mode)')
    parser.add_argument('--device', choices=('cpu', 'cuda'), default='cpu')
    args = parser.parse_args()
    engine = load_engine(args.device)
    audio = read_wav(args.wav)
    cut_after = float(engine.rule.get('cut_after', whisper_stream.CUT_AFTER))
    events = capture(engine, audio, args.mode, args.latency, cut_after)
    with open(args.out, 'w', encoding='utf-8') as f:
        json.dump({'label': args.label or os.path.basename(args.wav), 'mode': args.mode,
                   'seconds': round(len(audio) / whisper_stream.SAMPLE_RATE, 3),
                   'device': args.device, 'events': events}, f, ensure_ascii=False, indent=1)
    print(f'{args.out}: {len(events)} events', file=sys.stderr)


if __name__ == '__main__':
    main()
