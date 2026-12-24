#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#71 part 1 d: the decoder run as it would stream, after each piece of audio.

--runs is a comma list of  ENCODER:POLICY[:STEP]
  ENCODER  c2, c1-l1, c2-left8 ... as in part1_offline.py: block-wise, each block encoded once. STEP = block
           re      stock encoder, the whole audio so far encoded again every STEP s (what plan A would do)
           rw12    the same, but only about the last 12 s, cut at a pause; policy aa only (stream_window)
  POLICY   redo    decode everything again, show it all, commit nothing until the end
           la      local agreement: commit what two consecutive hypotheses share, continue after it;
                   the uncommitted rest is shown too
           aa      attention-guided (the idea of Simul-Whisper's AlignAtt): commit a token unless the alignment
                   heads point at the last --margin seconds of the audio so far. Never takes a word back

A row: {set, audio, run, final, events: [[audio s needed, committed chars, shown text], ...], commits: [[audio s
needed, s in the audio the token points at], ...], onset, seconds}. The clip's end is decoded with --tail s of
silence. Texts stay in the output file; only counts are printed.
"""
import argparse
import json
import os
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import chunk_whisper as cw  # noqa: E402
from part1_offline import parse  # noqa: E402

EDGE = 0.03          # the convolutions and the STFT need this much audio after a block


def first_voiced(x, frame=480, thresh=0.02):
    """The same energy gate as the M0/M1 harness."""
    for i in range(0, len(x) - frame, frame):
        if np.sqrt(np.mean(x[i:i + frame] ** 2)) > thresh:
            return i / cw.SR
    return 0.0


def steps_of(model, x, enc, step, tail):
    """Yields (seconds of audio needed, memory of the audio so far, last?)."""
    dur = len(x) / cw.SR
    end = min(cw.MAX_FRAMES, int((dur + tail) * cw.FPS))
    if enc == "re":
        t = step
        while t < dur:
            frames = int(t * cw.FPS)
            mel = model.log_mel(x[:int((t + EDGE) * cw.SR)])
            yield t + EDGE, model.encode(mel, frames, [cw.block_layout(frames, 0)]), False
            t += step
        yield dur, model.encode(model.log_mel(x), end, [cw.block_layout(end, 0)]), True
        return
    p = parse(enc)
    # causal_floor=1: the log-mel floor may not know the loudest sound that is still to come either
    memory = model.encode(model.log_mel(x, causal_floor=1), end, [cw.block_layout(end, p["chunk"], p["look"], p["left"])])
    k = 1
    while (k * p["chunk"] + p["look"]) / cw.FPS + EDGE < dur:
        yield (k * p["chunk"] + p["look"]) / cw.FPS + EDGE, memory[:, :k * p["chunk"]], False
        k += 1
    yield dur, memory, True


def guard(edge, seen=None, back=2 * cw.FPS):
    """True for a token that points at or after `edge`; with `seen`, also for one more than 2 s before the furthest
    word so far (the decoder went back and repeats itself). A tighter limit than 2 s cuts real sentences."""
    state = [-back if seen is None else seen]

    def stop(_token, frame):
        if frame >= edge or frame < state[0] - back:
            return True
        if seen is not None:
            state[0] = max(state[0], frame)
        return False
    return stop


def stream(model, x, enc, policy, step, tail, margin):
    committed, commits, events, previous = [], [], [], []
    for at, memory, last in steps_of(model, x, enc, step, tail):
        edge = memory.shape[1] - int(margin * cw.FPS)
        # With the padding to 30 s the decoder ends by itself, and a guard here would cut good sentences. Only a run
        # with a short --tail needs one at the end.
        over = None if tail >= 30 else guard(int(at * cw.FPS) + 5)
        cap = int(15 + 10 * (at - (commits[-1][1] if commits else 0.0)))
        if policy == "aa":
            stop = over if last else guard(edge, int(commits[-1][1] * cw.FPS) if commits else 0)
            toks, frames, capped = model.greedy(memory, committed, cap, stop, attentions=True, last=last)
            if capped and not last:        # it repeats itself: commit nothing, the next block decides
                toks, frames = [], []
            new, shown = len(toks), []
        elif policy == "la":
            toks, frames, _ = model.greedy(memory, committed, cap, over, attentions=True)
            new = 0
            while new < min(len(toks), len(previous)) and toks[new] == previous[new]:
                new += 1
            new = len(toks) if last else new
            shown = previous = toks[new:]
        else:
            toks, frames, _ = model.greedy(memory, (), int(20 + 10 * at), over, attentions=True)
            new, shown = (len(toks), []) if last else (0, toks)
        committed += toks[:new]
        commits += [(round(at, 2), f / cw.FPS) for f in frames[:new]]
        events.append([round(at, 2), len(model.text(committed)), model.text(committed + list(shown))])
    return model.text(committed), events, commits


def stream_window(model, x, window, step, tail, margin):
    """Policy aa over a bounded buffer: the stock encoder runs again every `step` s, but only on the audio since a cut.
    When the buffer is longer than `window` s it is cut at the widest pause between committed tokens (of those at
    least a quarter of the window old), and the text before the cut leaves the decoder's prefix.
    Returns also the encoder seconds spent, to compare with the audio's length."""
    dur, begin, t, spent = len(x) / cw.SR, 0.0, step, 0.0
    old, kept, commits, events = [], [], [], []              # tokens before the cut; (token, s) after it
    while True:
        last = t >= dur
        at = dur if last else t + EDGE
        piece = x[int(begin * cw.SR):int(at * cw.SR)]
        frames = min(cw.MAX_FRAMES, max(1, int((len(piece) / cw.SR + (tail if last else -EDGE)) * cw.FPS)))
        spent += frames / cw.FPS
        memory = model.encode(model.log_mel(piece), frames, [cw.block_layout(frames, 0)])
        stop = guard(frames - int(margin * cw.FPS), int((kept[-1][1] - begin) * cw.FPS) if kept else 0)
        if last:
            stop = None if tail >= 30 else guard(int(len(piece) / cw.SR * cw.FPS) + 5)
        toks, at_frames, capped = model.greedy(
            memory, [k for k, _ in kept], int(15 + 10 * (at - (kept[-1][1] if kept else begin))),
            stop, attentions=True, last=last)
        if capped and not last:
            toks, at_frames = [], []
        kept += [(k, begin + f / cw.FPS) for k, f in zip(toks, at_frames)]
        commits += [(round(at, 2), begin + f / cw.FPS) for f in at_frames]
        text = model.text(old + [k for k, _ in kept])
        events.append([round(at, 2), len(text), text])
        if last:
            return text, events, commits, spent
        if t - begin > window and len(kept) > 1:
            gaps = [(kept[i + 1][1] - kept[i][1], i) for i in range(len(kept) - 1) if kept[i][1] < t - window / 4]
            if gaps:
                _, i = max(gaps)
                begin = max(begin, (kept[i][1] + kept[i + 1][1]) / 2)
                old += [k for k, _ in kept[:i + 1]]
                kept = kept[i + 1:]
        t += step


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--processor", required=True)
    ap.add_argument("--root", required=True)
    ap.add_argument("--sets", default="own,formosa,cv")
    ap.add_argument("--runs", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--shard", default="0/1")
    ap.add_argument("--tail", type=float, default=30.0,
                    help="silence after the last word; 30 = Whisper's own padding, with which the decoder knows how to stop")
    ap.add_argument("--margin", type=float, default=0.4)
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--adapter", default="")
    a = ap.parse_args()
    import torch
    i, n = map(int, a.shard.split("/"))
    model = cw.ChunkWhisper(a.model, a.processor, a.device,
                            torch.float16 if a.device.startswith("cuda") else torch.float32, attentions=True)
    assert model.heads, "the model names no alignment heads"
    if a.adapter:
        cw.load_weights(model, a.adapter)
    out = f"{a.out}.{i}" if n > 1 else a.out
    done = {(r["set"], r["audio"], r["run"]) for r in cw.read_jsonl(out)} if os.path.exists(out) else set()
    import leak_check
    test = next(y for r in cw.load_set(a.root, "own") for y in [cw.split_long(cw.load_audio(r["path"]))[0]] if len(y) >= 14 * cw.SR)
    for run in a.runs.split(","):
        enc, policy, *_ = run.split(":")
        if not enc.startswith("rw"):           # rw only ever gets the sound it is allowed to use
            print(leak_check.stream(model, test, enc, policy, stream, parse), flush=True)
    t0, clips = time.time(), 0
    with open(os.open(out, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a", encoding="utf-8") as f:
        for name in a.sets.split(","):
            rows = cw.load_set(a.root, name)
            for r in (rows[:a.limit] if a.limit and name != "own" else rows)[i::n]:
                if cw.stop_asked():
                    return print("STOPPED by the stop file", flush=True)
                for run in a.runs.split(","):
                    if (name, r["audio"], run) in done:
                        continue
                    enc, policy, *rest = run.split(":")
                    t, final, events, commits, offset, onset, spent = time.time(), "", [], [], 0.0, None, 0.0
                    for x in cw.split_long(cw.load_audio(r["path"])):
                        if enc.startswith("rw"):
                            text, ev, co, sp = stream_window(model, x, float(enc[2:]), float(rest[0]), a.tail, a.margin)
                            spent += sp
                        else:
                            text, ev, co = stream(model, x, enc, policy, float(rest[0]) if rest else 0.0, a.tail, a.margin)
                        onset = first_voiced(x) if onset is None else onset
                        events += [[round(at + offset, 2), len(final) + c, final + s] for at, c, s in ev]
                        commits += [(at + offset, p + offset) for at, p in co]
                        final += text
                        offset += len(x) / cw.SR
                    f.write(json.dumps(dict(set=name, audio=r["audio"], run=run, final=final, events=events,
                                            commits=commits, onset=onset, duration=r["duration"],
                                            encoder_s=spent, seconds=time.time() - t), ensure_ascii=False) + "\n")
                f.flush()
                clips += 1
                if clips % 10 == 0:
                    print(f"shard {i}: {clips} clips, {time.time() - t0:.0f} s wall", flush=True)
    print(f"shard {i}: DONE {clips} clips, {time.time() - t0:.0f} s wall", flush=True)


if __name__ == "__main__":
    main()
