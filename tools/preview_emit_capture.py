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

With `--server BIN --model GGML --adapter GGUF [--vad GGML]` it is one take through the program's own way
instead (#408): whisper-server, the worker, the post-processing, in real time, so each event has its real
delay. That is how the timelines of the README's moving picture were made (tools/readme_demo.py).
"""
import argparse
import json
import os
import sys

import numpy as np

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

import whisper_stream  # noqa: E402
from whisperwriter import audio_clip  # noqa: E402

FRAME = whisper_stream.SAMPLE_RATE * 30 // 1000


def load_engine(device):
    import torch
    import whisper_stream_engine as e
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


LEVELS_PER_SECOND = 30


def levels_of(audio):
    """The loudest sample of each 1/30 s of `audio`, 0..1: what moves the label's waveform."""
    step = whisper_stream.SAMPLE_RATE / LEVELS_PER_SECOND
    blocks = [audio[round(i * step):round((i + 1) * step)] for i in range(int(len(audio) / step))]
    return [round(float(np.abs(b.astype(np.int32)).max()) / 32768, 4) for b in blocks]


def capture_app(args, audio):
    """The take as the program makes it, in real time: the frames go to `whisper-server` through the
    app's own worker (whisper_stream_wcpp) and post-processing (preview_text), and at the end the whole
    take is transcribed. The settings are those of config.zh-TW.yaml, none of this computer's; every
    event has the time at which it really came. Returns (events, the server's times)."""
    import time
    import yaml
    from whisperwriter import transcription, whisper_stream_wcpp, whispercpp_backend
    from whisperwriter.preview_text import PreviewText
    from whisperwriter.utils import ConfigManager
    ConfigManager._instance = manager = ConfigManager()
    manager.schema = manager.load_config_schema()
    manager.config = manager.load_default_config()
    model_options = manager.config['model_options']
    with open(os.path.join(REPO, 'config.zh-TW.yaml'), encoding='utf-8') as f:
        shipped = yaml.safe_load(f)
    for section in ('common', 'local'):
        model_options[section].update(shipped['model_options'][section])
    manager.config['post_processing'].update(shipped['post_processing'])
    model_options['whispercpp'].update(server_path=args.server, model_path=args.model,
                                       vad_model_path=args.vad)
    if args.language:
        model_options['common']['language'] = args.language
        manager.config['post_processing']['opencc_config'] = 'off'
    options = whispercpp_backend.parse_options(model_options)
    backend = whispercpp_backend.WhisperCppBackend(dict(
        options, stream_adapter=args.adapter, selected_model=options['model_path'],
        stream_fallback=None, stream_language=options['language']), log_dir=False)
    try:
        if backend.preview is None or not backend.preview.ready:
            raise SystemExit(f'no live preview: {backend.preview}')

        def take():
            events, shown = [], PreviewText(lambda: ConfigManager.get_config_section('post_processing'))
            start = time.monotonic()

            def note(kind, **more):
                events.append({'t': round(time.monotonic() - start, 3), 'kind': kind, **more})

            def emit(committed, provisional):
                texts = shown.update(committed, provisional)
                if texts is not None:
                    note('preview', final=texts[0], provisional=texts[1])

            worker = whisper_stream_wcpp.ServerPreviewWorker(backend, emit)
            for i in range(0, len(audio) - FRAME + 1, FRAME):
                wait = start + (i + FRAME) / whisper_stream.SAMPLE_RATE - time.monotonic()
                if wait > 0:
                    time.sleep(wait)
                worker.feed(audio[i:i + FRAME])
            note('status', status='transcribing')
            worker.close()
            text = transcription.post_process_transcription(
                backend.transcribe(transcription.levelled(audio), whisper_stream.SAMPLE_RATE))
            note('status', status='idle')
            note('result', text=' '.join(text.split()))
            return events, {'step_s': [round(s, 3) for s in worker.step_seconds],
                            'final_s': round(events[-1]['t'] - events[-3]['t'], 3),
                            'device': backend.device_name}

        take()      # the first take after a start is slower: the card compiles its shaders
        return take()
    finally:
        backend.close()


def main():
    parser =argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('wav')
    parser.add_argument('--mode', choices=('take', 'continuous'), default='take')
    parser.add_argument('--out', required=True)
    parser.add_argument('--label', default='')
    parser.add_argument('--latency', type=float, default=0.8,
                        help='seconds from a segment cut to its text (continuous mode)')
    parser.add_argument('--device', choices=('cpu', 'cuda'), default='cpu')
    parser.add_argument('--server', help='a whisper-server of our fork: capture one take in real time, as the '
                                         'program makes it, with --model, --adapter and --vad')
    parser.add_argument('--model')
    parser.add_argument('--adapter')
    parser.add_argument('--vad')
    parser.add_argument('--language', help='with --server: instead of the default (zh); no OpenCC then')
    args = parser.parse_args()
    audio = audio_clip.read_model(args.wav)
    if args.server:
        events, times = capture_app(args, audio)
        with open(args.out, 'w', encoding='utf-8') as f:
            json.dump({'label': args.label or os.path.basename(args.wav), 'mode': 'take',
                       'seconds': round(len(audio) / whisper_stream.SAMPLE_RATE, 3), 'times': times,
                       'levels': levels_of(audio), 'events': events}, f, ensure_ascii=False, indent=1)
        print(f'{args.out}: {len(events)} events, {times}', file=sys.stderr)
        return
    engine = load_engine(args.device)
    cut_after = float(engine.rule.get('cut_after', whisper_stream.CUT_AFTER))
    events = capture(engine, audio, args.mode, args.latency, cut_after)
    with open(args.out, 'w', encoding='utf-8') as f:
        json.dump({'label': args.label or os.path.basename(args.wav), 'mode': args.mode,
                   'seconds': round(len(audio) / whisper_stream.SAMPLE_RATE, 3),
                   'device': args.device, 'events': events}, f, ensure_ascii=False, indent=1)
    print(f'{args.out}: {len(events)} events', file=sys.stderr)


if __name__ == '__main__':
    main()
