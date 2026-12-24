#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#71 part 1 a-c: decode the evaluation sets with a block-wise encoder, one row per clip and condition.

A condition is written  c<chunk s>[-l<look-ahead s>][-left<s>][-naive][-pad][-causalfloor], or `full`:
  c2-l2-left8   blocks of 2 s, 2 s look-ahead, 8 s left context
  -pad          the decoder sees all 30 s (Whisper's own padding); without it the encoder output ends
                --tail seconds after the audio, and after a short clip the decoder then repeats itself
  -naive        look-ahead as a plain mask (leaks through the layers)
Greedy decoding, no timestamps. Rows: {set, audio, cond, text, tokens, capped, seconds}. Resumable, and
--shard I/N splits the clips between processes. Prints counts and times only, never a text.
"""
import argparse
import json
import os
import re
import sys
import time

import torch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import chunk_whisper as cw  # noqa: E402

COND = re.compile(r"^(?:full|c(?P<c>[\d.]+)(?:-l(?P<l>[\d.]+))?(?:-left(?P<left>[\d.]+))?(?P<naive>-naive)?)"
                  r"(?P<pad>-pad)?(?P<floor>-causalfloor)?$")


def parse(cond):
    m = COND.match(cond)
    if not m:
        raise SystemExit(f"bad condition {cond}")
    f = lambda v: int(round(float(v) * cw.FPS)) if v else 0
    return dict(chunk=f(m["c"]), look=f(m["l"]), left=f(m["left"]) if m["left"] else None,
                naive=bool(m["naive"]), pad=bool(m["pad"]), floor=bool(m["floor"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--processor", required=True)
    ap.add_argument("--root", required=True, help="directory holding eval/ and data/")
    ap.add_argument("--sets", default="own,formosa,cv")
    ap.add_argument("--conds", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--limit", type=int, default=0, help="first N clips of the public sets; own is always whole")
    ap.add_argument("--shard", default="0/1")
    ap.add_argument("--tail", type=float, default=1.0)
    ap.add_argument("--device", default="cpu")
    ap.add_argument("--adapter", default="", help="a state dict of changed encoder weights, see part2")
    a = ap.parse_args()
    conds = {c: parse(c) for c in a.conds.split(",")}
    i, n = map(int, a.shard.split("/"))
    dtype = torch.float16 if a.device.startswith("cuda") else torch.float32
    model = cw.ChunkWhisper(a.model, a.processor, a.device, dtype)
    if a.adapter:
        cw.load_weights(model, a.adapter)
    out = f"{a.out}.{i}" if n > 1 else a.out
    done = {(r["set"], r["audio"], r["cond"]) for r in cw.read_jsonl(out)} if os.path.exists(out) else set()
    import leak_check
    blocks = [(c, p["chunk"], p["look"], p["left"]) for c, p in conds.items() if p["chunk"] and not p["naive"]]
    if blocks:
        test = cw.load_audio(max(cw.load_set(a.root, "formosa"), key=lambda r: r["duration"])["path"])
        with torch.inference_mode():
            print(leak_check.forward(lambda m, f, layout: model.encode(m, f, [layout]), model.log_mel(test), 1400, blocks), flush=True)
    t0, clips, audio = time.time(), 0, 0.0
    with open(os.open(out, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a", encoding="utf-8") as f:
        for name in a.sets.split(","):
            rows = cw.load_set(a.root, name)
            rows = (rows[:a.limit] if a.limit and name != "own" else rows)[i::n]
            for r in rows:
                if cw.stop_asked():
                    return print("STOPPED by the stop file", flush=True)
                todo = [c for c in conds if (name, r["audio"], c) not in done]
                if not todo:
                    continue
                pieces = cw.split_long(cw.load_audio(r["path"]))
                got = {c: dict(text="", tokens=0, capped=0, seconds=0.0) for c in todo}
                for x in pieces:
                    dur = len(x) / cw.SR
                    cut = min(cw.MAX_FRAMES, int((dur + a.tail) * cw.FPS))
                    cap = int(20 + 10 * dur)
                    for c in todo:
                        p, t = conds[c], time.time()
                        frames = cw.MAX_FRAMES if p["pad"] else cut
                        mel = model.log_mel(x, causal_floor=2 * (p["chunk"] or cw.FPS) if p["floor"] else 0)
                        layout = cw.block_layout(frames, p["chunk"], p["look"], p["left"], p["naive"])
                        memory = model.encode(mel, frames, [layout])
                        toks, _, capped = model.greedy(memory, max_new=cap)
                        g = got[c]
                        g["text"] += model.text(toks)
                        g["tokens"] += len(toks)
                        g["capped"] += int(capped)
                        g["seconds"] += time.time() - t
                for c in todo:
                    f.write(json.dumps(dict(set=name, audio=r["audio"], cond=c, **got[c]), ensure_ascii=False) + "\n")
                f.flush()
                clips += 1
                audio += r["duration"]
                if clips % 10 == 0:
                    print(f"shard {i}: {clips} clips, {audio:.0f} s audio, {time.time() - t0:.0f} s wall", flush=True)
    print(f"shard {i}: DONE {clips} clips, {audio:.0f} s audio, {time.time() - t0:.0f} s wall", flush=True)


if __name__ == "__main__":
    main()
