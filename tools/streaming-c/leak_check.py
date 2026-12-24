# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#71: no run may see the future. Called at the start of every streaming, offline-block and training run, on the model,
device, precision and code path of that run; a leak ends the run with "LEAK FOUND", and the queues stop on that word.

Why: on 2026-12-16 the block masks were silently ignored in all streaming runs, and the results looked plausible.

  stream()   end to end from the sound: everything after t + look-ahead + 0.03 s is replaced by loud noise. The encoder
             states up to t must be bit-identical, and so must every text and every token shown or fixed up to t.
  forward()  for any function mel -> encoder states, also the one a training step uses: the mel frames after
             t + look-ahead are changed and the states up to t must be bit-identical; the same change just before that
             point must move them. Random numbers (dropout) are the same in both passes.
Both first prove that they can see a leak: the same test on full context has to find one.
"""
import numpy as np
import torch

import chunk_whisper as cw


class Leak(SystemExit):
    def __init__(self, what):
        super().__init__(f"LEAK FOUND: {what}")


def stream(model, x, enc, policy, run, parse):
    """x: at least 10 s of speech. run = part1_stream.stream. Returns a line for the log."""
    p = parse(enc) if enc[0] == "c" else dict(chunk=100, look=0, left=None)
    step = p["chunk"] / cw.FPS
    k = max(1, int((len(x) / cw.SR - p["look"] / cw.FPS - 1.0) / step / 2))          # about the middle of the clip
    t, until = k * step, k * step + p["look"] / cw.FPS + 0.03
    assert until < len(x) / cw.SR - 0.5, "the clip is too short for the leak test"
    y = x.copy()
    cut = int(until * cw.SR)
    y[cut:] = np.random.default_rng(0).normal(0, 0.3, len(x) - cut).astype(np.float32)
    n = int(t * cw.FPS)
    frames = min(cw.MAX_FRAMES, int(len(x) / cw.SR * cw.FPS))

    def states(audio, layout):
        return model.encode(model.log_mel(audio, causal_floor=1), frames, [layout])[0, :n]
    full = cw.block_layout(frames, 0)
    if torch.equal(states(x, full), states(y, full)):
        raise Leak("the test itself is blind: full context does not react to the changed sound")
    if enc[0] == "c":
        layout = cw.block_layout(frames, p["chunk"], p["look"], p["left"])
        a, b = states(x, layout), states(y, layout)
        if not torch.equal(a, b):
            raise Leak(f"{enc}: encoder states up to {t:g} s move by {float((a - b).abs().max()):.3g}")
    (_, ea, ca), (_, eb, cb) = (run(model, z, enc, policy, step if enc == "re" else 0.0, 30.0, 0.4) for z in (x, y))
    early = lambda rows: [tuple(r) for r in rows if r[0] <= until + 0.01]
    if early(ea) != early(eb) or early(ca) != early(cb):
        raise Leak(f"{enc}:{policy}: text or tokens up to {t:g} s differ")
    if not early(ea):
        raise Leak(f"{enc}:{policy}: the test saw no step up to {t:g} s")
    return f"leak test passed: {enc}:{policy}, {len(early(ea))} steps up to {t:g} s, look-ahead {p['look'] / cw.FPS:g} s"


def forward(function, mel, frames, layouts):
    """function(mel, frames, layout) -> (N, frames, d). layouts: (name, chunk, look, left) in frames."""
    def states(m, layout, n):
        torch.manual_seed(0)
        return function(m, frames, layout)[:, :n].detach()

    def changed(first, last=None):
        m = mel.clone()
        m[..., first:last] = 1.5 - m[..., first:last]
        return m
    passed = []
    for name, chunk, look, left in [("full context", 0, 0, None)] + list(layouts):
        n = chunk or 100
        edge = n + look                                         # frames from `edge` on are unseen by the first block
        if edge + 10 >= frames:
            continue
        layout = cw.block_layout(frames, chunk, look, left)
        a = states(mel, layout, n)
        # state f reads the mel frames up to 2 f + 2 through the two convolutions
        moved = not torch.equal(a, states(changed(2 * edge + 1), layout, n))
        if chunk == 0:
            if not moved:
                raise Leak("the test itself is blind: full context does not react to a changed future")
            continue
        if moved:
            raise Leak(f"{name}: states change with what comes after the look-ahead")
        if torch.equal(a, states(changed(2 * edge - 20, 2 * edge - 4), layout, n)):
            raise Leak(f"{name}: states do not react inside the block, so the test proves nothing")
        passed.append(name)
    if not passed:
        raise Leak("no block setting could be tested")
    return "leak test passed: " + ", ".join(passed)
