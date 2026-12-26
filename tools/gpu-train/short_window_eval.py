#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#145: decode evaluation sets with the encoder window cut to the clip (whisper.cpp's audio_ctx).

  short_window_eval.py run --base MERGED_HF --tag NAME --out-dir DIR [--windows full,m1f3,m2f5,m4f5,m4f10,m0f20]
        [--set own=MANIFEST:AUDIO_ROOT ...] [--nonspeech MANIFEST:AUDIO_ROOT]
  short_window_eval.py speed --base MERGED_HF [--device cuda|cpu] [--threads N]
  short_window_eval.py nonspeech-summary RUN.jsonl [RUN.jsonl ...]

A window is `full` (30 s) or `m<margin>f<floor>`: the clip's length plus <margin> s, at least <floor> s.
`run` cuts, decodes and writes like tools/streaming-c/r6bc_eval.py's `offline` mode (the same pieces of a
clip over ~26 s, Whisper's log-mel, the app's greedy decoder with its loop cut), so `full` gives that tool's
texts and tools/streaming-d/score_ctc.py scores every file. The encoder really runs on the cut input here,
as in the runtime, not on a mask. Each row also has `ctx` (encoder frames per piece), `loops` (pieces
whose repetition loop was cut: the loop cut hides part of the damage in the error rate) and
`parts` (seconds of the encoder and the decoder).
A non-speech row has two texts: `final` (the decoder may not end at the first step, as in every engine the
app uses) and `free` (it may).
Rows hold transcripts: files are 0600, the console gets counts and times only.
"""
import argparse
import json
import os
import re
import sys
import time
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.join(HERE, "..", "..")
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(REPO, "src"))
sys.path.insert(0, os.path.join(REPO, "tools", "streaming-c"))

import short_window  # noqa: E402
import r6bc_eval as r6  # noqa: E402

WINDOWS = "full,m1f3,m2f5,m4f5,m4f10,m0f20"


def parse_window(name):
    """'full' -> None; 'm2f5' -> (2.0, 5.0): margin and floor in seconds."""
    if name == "full":
        return None
    m = re.fullmatch(r"m(\d+(?:\.\d+)?)f(\d+(?:\.\d+)?)", name)
    if not m:
        raise ValueError(f"window {name!r}: full or m<margin>f<floor>")
    return float(m[1]), float(m[2])


def frames_of(seconds, win):
    return short_window.MAX_CTX if win is None else short_window.window(seconds, *win)


def has_words(text):
    """A letter, a digit or a Chinese character, not only punctuation (the app drops the rest)."""
    return any(unicodedata.category(c)[0] in "LN" for c in text or "")


def decode_clip(m, wse, x, win, free=False):
    """One clip as the app decodes it: {text, ctx, loops, enc, dec} (and `free`)."""
    import torch
    out = dict(text="", ctx=[], loops=0, enc=0.0, dec=0.0)
    if free:
        out["free"] = ""
    sync = torch.cuda.synchronize if m.device.startswith("cuda") else (lambda: None)
    for piece in r6.causal_pieces(x):
        seconds = len(piece) / r6.SR
        ctx = frames_of(seconds, win)
        with torch.inference_mode():
            feats = m.fe(piece, sampling_rate=r6.SR, return_tensors="pt").input_features.to(m.device, m.dtype)
            sync()
            t0 = time.perf_counter()
            states = short_window.encode(m.encoder, feats, torch.tensor([ctx]))
            sync()
            t1 = time.perf_counter()
            found = []
            real = wse.loop_period
            wse.loop_period = lambda tokens: found.append(real(tokens)) or found[-1]
            try:
                toks, _ = m.greedy(states, [], r6.decode_cap(seconds), True, lambda: False)
            finally:
                wse.loop_period = real
            sync()
            out["enc"] += t1 - t0
            out["dec"] += time.perf_counter() - t1
            out["text"] += m.text(toks)
            out["ctx"].append(ctx)
            out["loops"] += any(found)
            if free:
                usual = m.begin_suppress
                m.begin_suppress = usual[usual != m.eot]
                try:
                    toks, _ = m.greedy(states, [], r6.decode_cap(seconds), True, lambda: False)
                finally:
                    m.begin_suppress = usual
                out["free"] += m.text(toks)
    return out


def row_of(cid, ref, seconds, got):
    row = dict(clip=cid, k=1, last=True, t_audio=round(seconds, 3), final=got["text"], prov="",
               sec=round(got["enc"] + got["dec"], 4), parts=dict(enc=round(got["enc"], 5), dec=round(got["dec"], 5)),
               ref=ref, spans=[[0.0, seconds, ref]], ctx=got["ctx"], loops=got["loops"])
    if "free" in got:
        row["free"] = got["free"]
    return row


def load(a):
    import numpy as np
    import torch
    import whisper_stream_engine as wse                       # tools/, which r6bc_eval put on the path
    m = wse.Model(a.base, a.device, torch.float16 if a.device.startswith("cuda") else torch.float32)
    for n in (6, 6, 29):                                      # the first passes on a fresh context are slow
        decode_clip(m, wse, np.zeros(n * r6.SR, np.float32), None)
    return m, wse


def run(a):
    m, wse = load(a)
    os.makedirs(a.out_dir, exist_ok=True)
    sets = [r6.parse_set(s) for s in a.set]
    if a.nonspeech:
        sets.append(dict(r6.parse_set("nonspeech=" + a.nonspeech), nonspeech=True))
    for spec in sets:
        rows = [json.loads(line) for line in open(spec["manifest"], encoding="utf-8") if line.strip()]
        rows = r6.select_rows(rows, a.limit or spec["limit"], spec["max_seconds"])
        silent = spec.get("nonspeech", False)
        clips = [(r.get("id") or r6.clip_id(r), "" if silent else r["text"],
                  r6.read_wav(os.path.join(spec["root"], r["file"] if silent else r["audio"]))) for r in rows]
        for name in a.windows.split(","):
            win = parse_window(name)
            path = os.path.join(a.out_dir, f"{a.tag}-{name}-{spec['name']}.jsonl")
            if os.path.exists(path):
                print(f"{os.path.basename(path)}: there already, skipped", flush=True)
                continue
            t0, enc, loops, words = time.time(), 0.0, 0, 0
            with os.fdopen(os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w",
                           encoding="utf-8") as f:
                for cid, ref, x in clips:
                    got = decode_clip(m, wse, x, win, free=silent)
                    f.write(json.dumps(row_of(cid, ref, len(x) / r6.SR, got), ensure_ascii=False) + "\n")
                    enc, loops, words = enc + got["enc"], loops + got["loops"], words + has_words(got["text"])
            os.replace(path + ".tmp", path)
            print(f"{a.tag} {name} {spec['name']}: {len(clips)} clips, {time.time() - t0:.0f} s, encoder "
                  f"{1000 * enc / len(clips):.1f} ms per clip, {loops} loops cut, {words} clips with words", flush=True)


def speed(a):
    """Encoder seconds against the window, median of --repeat passes, on random input."""
    import torch
    if a.threads:
        torch.set_num_threads(a.threads)
    m, _ = load(a)
    feats = torch.randn(1, 128, 3000, device=m.device).to(m.dtype)
    for ctx in (150, 250, 350, 500, 750, 1000, 1250, 1500):
        times = []
        for _ in range(a.repeat):
            t0 = time.perf_counter()
            with torch.inference_mode():
                short_window.encode(m.encoder, feats, torch.tensor([ctx]))
            if m.device.startswith("cuda"):
                torch.cuda.synchronize()
            times.append(time.perf_counter() - t0)
        print(json.dumps(dict(ctx=ctx, seconds=ctx / short_window.FRAMES_PER_S, device=a.device,
                              threads=a.threads, median_ms=round(1000 * sorted(times)[len(times) // 2], 1))), flush=True)


def nonspeech_summary(paths):
    for path in paths:
        rows = [json.loads(line) for line in open(path, encoding="utf-8") if line.strip()]
        print(json.dumps(dict(run=os.path.basename(path), clips=len(rows),
                              words=sum(has_words(r["final"]) for r in rows),
                              any_output=sum(bool(r["final"].strip()) for r in rows),
                              words_free=sum(has_words(r["free"]) for r in rows),
                              loops=sum(r["loops"] for r in rows))))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("run", "speed"):
        p = sub.add_parser(name)
        p.add_argument("--base", required=True)
        p.add_argument("--device", default="cuda")
        if name == "run":
            p.add_argument("--tag", required=True)
            p.add_argument("--out-dir", required=True)
            p.add_argument("--windows", default=WINDOWS)
            p.add_argument("--set", action="append", default=[])
            p.add_argument("--nonspeech", default="")
            p.add_argument("--limit", type=int, default=0)
        else:
            p.add_argument("--threads", type=int, default=0)
            p.add_argument("--repeat", type=int, default=7)
    p = sub.add_parser("nonspeech-summary")
    p.add_argument("runs", nargs="+")
    a = ap.parse_args()
    {"run": run, "speed": speed, "nonspeech-summary": lambda a: nonspeech_summary(a.runs)}[a.cmd](a)


if __name__ == "__main__":
    main()
