# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""PyTorch fp32 reference for whisper.cpp's streaming encoder (whisper-stream.h, #169 M2).

Feeds the same PCM the C test program `whisper-stream-encode` feeds, in the same 30 ms chunks, and
writes the same records, computed by the app's own code: the step schedule and the causal cut of
PreviewWorker._steps (whisper_stream.need / closes / quiet_cut), and the encoder part of
Piece.step (Model.log_mel with the causal floor, Blocks.add / Blocks.ahead) of
whisper_stream_engine.py, in fp32 on the CPU. The end of the take is u2stream.Piece.step's last
step (the rest of the piece from the sound the next step would read).

  wav2f32  <wav> <out.f32> [<more.wav> ...]        the PCM both sides read: int16 / 32768, back to back
  make     <hf folder> <out.wse> <in.f32> [...]    the reference records
           [--chunk 480] [--pad 50 | -1] [--cut-after 24] [--final-frames 1500] [--finish-frames 0]
  mel      <hf folder> <mel dump> <in.f32> [...]   compare whisper-stream-encode --dump-mel with log_mel

Records ("WSE1", int32 n_state, then per record int32 type, piece, first, n_frames, aux, n_kept and
n_frames x n_state float32): type 1 block, 2 look, 3 ahead, 4 final; aux = step k, or the closed
piece's samples for a final record; n_kept = kept frames of the piece before the record.

`schedule()` is torch-free (tests/test_wcpp_stream_ref.py checks it against PreviewWorker).
"""
import argparse
import json
import os
import struct
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', '..', 'src'))
from whisperwriter.whisper_stream import CHUNK, LOOK, SAMPLE_RATE, closes, need, quiet_cut  # noqa: E402

MAX_FRAMES = 1500
BLOCK, LOOK_REC, AHEAD, FINAL = 1, 2, 3, 4


def schedule(pcm, engine, chunk=480, cut_after=24.0, finish=True):
    """Feeds pcm (float32) in chunks and runs the steps as PreviewWorker._steps does:
    engine.step(x, k) for a step that encodes a block, engine.last(x, k, False) for the step that
    closes a piece at the causal cut (x = the piece's sound before the cut) and, with finish,
    engine.last(x, k, True) for the end of the take (x = all of the last piece's sound).
    engine.new_piece() starts each piece."""
    sound, k = np.zeros(0, np.float32), 1
    engine.new_piece()
    for at in range(0, len(pcm), chunk):
        sound = np.concatenate([sound, pcm[at:at + chunk]])
        while len(sound) >= need(k) * SAMPLE_RATE:
            x = sound
            if closes(k, cut_after):
                cut = quiet_cut(x, k, cut_after)
                engine.last(x[:cut], k, False)
                sound, k = sound[cut:], 1
                engine.new_piece()
            else:
                upto = int(round(need(k) * SAMPLE_RATE))
                engine.step(x[:upto], k)
                k += 1
    if finish:
        engine.last(sound, k, True)


class Records:
    def __init__(self, path, n_state):
        self.f = open(path, 'wb')
        self.n_state = n_state
        self.f.write(b'WSE1' + struct.pack('<i', n_state))

    def add(self, kind, piece, first, frames, aux, kept):
        frames = np.ascontiguousarray(frames, np.float32).reshape(-1, self.n_state)
        self.f.write(struct.pack('<6i', kind, piece, first, frames.shape[0], aux, kept))
        self.f.write(frames.tobytes())

    def close(self):
        self.f.close()


class Reference:
    """The encoder part of whisper_stream_engine.Piece.step (and u2stream's last step) in fp32."""

    def __init__(self, hf, out, pad=50, final_frames=MAX_FRAMES, finish_frames=0, threads=16):
        import torch
        from transformers import WhisperFeatureExtractor, WhisperForConditionalGeneration
        from whisperwriter import whisper_stream_engine as wse
        torch.set_num_threads(threads)
        self.torch, self.wse = torch, wse
        fe = WhisperFeatureExtractor.from_pretrained(hf)
        model = WhisperForConditionalGeneration.from_pretrained(hf, torch_dtype=torch.float32)
        self.encoder = model.model.encoder.eval()
        del model
        m = wse.Model.__new__(wse.Model)        # only what Model.log_mel reads
        m.device, m.dtype = 'cpu', torch.float32
        m.window = torch.hann_window(wse.N_FFT)
        m.filters = torch.from_numpy(np.asarray(fe.mel_filters, dtype=np.float32)).T
        self.model = m
        self.pad, self.final_frames, self.finish_frames = pad, final_frames, finish_frames
        self.out = Records(out, self.encoder.config.d_model)
        self.piece = -1
        self.captured = []
        # Blocks.run returns the block's frames only; its layer_norm call sees the look-ahead too
        self.encoder.layer_norm.register_forward_hook(lambda mod, inp, outp: self.captured.append(outp))

    def new_piece(self):
        self.piece += 1
        self.blocks = self.wse.Blocks(self.encoder)

    def conv(self, x, k):
        at = min(need(k), len(x) / SAMPLE_RATE)
        return self.blocks.front(self.model.log_mel(x[:int(round(at * SAMPLE_RATE))])), int(round(at * SAMPLE_RATE))

    def step(self, x, k):
        torch, b = self.torch, self.blocks
        with torch.inference_mode():
            conv, _ = self.conv(x, k)
            self.captured.clear()
            b.add(conv, k * CHUNK)
            assert len(self.captured) == 1
            full = self.captured[0][0].numpy()
            self.out.add(BLOCK, self.piece, (k - 1) * CHUNK, full[:CHUNK], k, (k - 1) * CHUNK)
            self.out.add(LOOK_REC, self.piece, k * CHUNK, full[CHUNK:], k, k * CHUNK)
            if self.pad >= 0:
                upto = min(MAX_FRAMES, k * CHUNK + LOOK + self.pad)
                ahead = b.ahead(conv[:, :upto])
                frames = torch.cat(ahead, 1)[0].numpy() if ahead else np.zeros((0, full.shape[1]))
                self.out.add(AHEAD, self.piece, k * CHUNK, frames, k, k * CHUNK)

    def last(self, x, k, end_of_take):
        torch, b = self.torch, self.blocks
        kept = len(b.states) * CHUNK
        if len(x) == 0:
            frames = torch.cat(b.states, 1)[0].numpy() if b.states else np.zeros((0, self.out.n_state))
            self.out.add(FINAL, self.piece, 0, frames, 0, kept)
            return
        # a cut closes to final_frames; the end of the take to finish_frames (0: final_frames)
        n = self.finish_frames if end_of_take and self.finish_frames > 0 else self.final_frames
        with torch.inference_mode():
            conv, read = self.conv(x, k)
            memory = torch.cat(b.states + b.ahead(conv[:, :n]), 1)
            self.out.add(FINAL, self.piece, 0, memory[0].numpy(), read, kept)


def read_f32(paths):
    return np.concatenate([np.fromfile(p, np.float32) for p in paths])


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest='cmd', required=True)
    w = sub.add_parser('wav2f32')
    w.add_argument('wav')
    w.add_argument('out')
    w.add_argument('more', nargs='*')
    m = sub.add_parser('make')
    m.add_argument('hf')
    m.add_argument('out')
    m.add_argument('pcm', nargs='+')
    m.add_argument('--chunk', type=int, default=480)
    m.add_argument('--pad', type=int, default=50)
    m.add_argument('--cut-after', type=float, default=24.0)
    m.add_argument('--final-frames', type=int, default=MAX_FRAMES)
    m.add_argument('--finish-frames', type=int, default=0)
    m.add_argument('--threads', type=int, default=16)
    c = sub.add_parser('mel')
    c.add_argument('hf')
    c.add_argument('dump')
    c.add_argument('pcm', nargs='+')
    a = p.parse_args()

    if a.cmd == 'wav2f32':
        import soundfile as sf
        parts = []
        for path in [a.wav] + a.more:
            # a float file read as int16 is not scaled and comes out as silence (#284)
            floating = sf.info(path).subtype in ('FLOAT', 'DOUBLE')
            x, sr = sf.read(path, dtype='float32' if floating else 'int16')
            assert sr == SAMPLE_RATE and x.ndim == 1, (path, sr, x.shape)
            parts.append(np.clip(x, -1.0, 32767 / 32768.0) if floating else x.astype(np.float32) / 32768.0)
        x = np.concatenate(parts)
        x.tofile(a.out)
        print(json.dumps({'out': a.out, 'seconds': round(len(x) / SAMPLE_RATE, 3)}))
    elif a.cmd == 'make':
        ref = Reference(a.hf, a.out, a.pad, a.final_frames, a.finish_frames, a.threads)
        pcm = read_f32(a.pcm)
        schedule(pcm, ref, a.chunk, a.cut_after, finish=True)
        ref.out.close()
        print(json.dumps({'out': a.out, 'seconds': round(len(pcm) / SAMPLE_RATE, 3), 'pieces': ref.piece + 1}))
    else:
        mel_check(a)


def mel_check(a):
    """Every block step of the dump against Model.log_mel of the same sound."""
    import torch
    from transformers import WhisperFeatureExtractor
    from whisperwriter import whisper_stream_engine as wse
    fe = WhisperFeatureExtractor.from_pretrained(a.hf)
    m = wse.Model.__new__(wse.Model)
    m.device, m.dtype = 'cpu', torch.float32
    m.window = torch.hann_window(wse.N_FFT)
    m.filters = torch.from_numpy(np.asarray(fe.mel_filters, dtype=np.float32)).T
    pcm = read_f32(a.pcm)
    steps = []

    class Rec:
        def new_piece(self):
            pass

        def step(self, x, k):
            steps.append(x.copy())

        def last(self, x, k, end_of_take):
            steps.append(None)
    schedule(pcm, Rec(), finish=False)
    worst, n = 0.0, 0
    with open(a.dump, 'rb') as f:
        for x in steps:
            if x is None:
                continue
            k, n_mel, n_len = struct.unpack('<3i', f.read(12))
            got = np.frombuffer(f.read(4 * n_mel * n_len), np.float32).reshape(n_mel, n_len)
            want = m.log_mel(x)[0].numpy()[:, :n_len]
            worst = max(worst, float(np.abs(got - want).max()))
            n += 1
    print(json.dumps({'steps': n, 'max_abs_diff': worst}))


if __name__ == '__main__':
    main()
