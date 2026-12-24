#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#71 part 2: LoRA fine-tuning of Whisper turbo's ENCODER under block masks of changing size.

Student = stock turbo + LoRA in the encoder; the decoder stays frozen. Teacher = the same encoder with the LoRA
switched off, full context and the padding to 30 s, so it costs one more encoder pass and no memory. Per batch one block
size is drawn:
    loss = CE(labels) + KD(decoder logits, temperature 2) + encoder output distance (MSE / teacher variance)
One batch in five keeps the full context, so the offline result is trained to stay where it is.

Stock turbo and not r4: r4 has heard the evaluated speaker and synthetic speech made with CosyVoice weights.
Training clips are short (3.8 s), so clips are joined to windows of 8 to 28 s; block masks mean little otherwise.

Dev = Common Voice 17 dev clips of the r6 mix (300, joined to windows; none of their sentences is trained on, some of their
speakers are; they are in no report set). Measures: greedy CER offline at full-pad (stock Whisper), full, c2, c2-l2, c1-l1,
and `stream`: 2 s blocks + 2 s look-ahead read as a stream with local agreement.

Two modes:
  --mode probe  (default) the short run. Dev every --dev-every steps. Stops when at --judge-step the mean of the offline block
                conditions has not fallen by --min-gain of its value at step 0, or full-pad rose by more than --max-harm.
  --mode long   goes on from another run's last.pt (--from), or from its own when there is one. Dev every --dev-minutes.
                Stops when two evaluations in a row do not beat the best `stream` by --min-points, or at --max-minutes
                (counted over all starts). Keeps best.pt (by `stream`) beside encoder.pt (the last).

OUT: last.pt (LoRA, optimiser, counters; resume from it), encoder.pt (merged changed weights), dev.jsonl, DONE (why it ended).
--stop-file: when that file exists, checkpoint and end without DONE. Prints numbers only.
"""
import argparse
import json
import math
import os
import random
import sys
import time

import numpy as np
import torch
import torch.nn.functional as F

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import chunk_whisper as cw  # noqa: E402
import part1_stream as ps  # noqa: E402
from part1_offline import parse  # noqa: E402

DEV_CONDS = ("full-pad", "full", "c2", "c2-l2", "c1-l1")
STREAM = "c2-l2"
GAP = np.zeros(int(0.3 * cw.SR), dtype=np.float32)


def edit_distance(a, b):
    from rapidfuzz.distance import Levenshtein
    return Levenshtein.distance(a, b)


def key(text):
    from build_train_mix_r6 import sentence_key
    return sentence_key(text)


def windows(rows, rng, lo=8.0, hi=28.0):
    """Shuffled rows joined to windows of a random target length; a row keeps its place in one window."""
    rows = rows[:]
    rng.shuffle(rows)
    out, cur, length, target = [], [], 0.0, rng.uniform(lo, hi)
    for r in rows:
        if cur and length + r["duration"] + 0.3 > target:
            out.append(cur)
            cur, length, target = [], 0.0, rng.uniform(lo, hi)
        cur.append(r)
        length += r["duration"] + 0.3
    return out + ([cur] if cur else [])


class Joined(torch.utils.data.Dataset):
    def __init__(self, groups, fe, tok, prompt, eot, remap):
        self.groups, self.fe, self.tok, self.prompt, self.eot, self.remap = groups, fe, tok, prompt, eot, remap

    def __len__(self):
        return len(self.groups)

    def audio(self, i):
        parts = []
        for r in self.groups[i]:
            parts += [cw.load_audio(r["audio"].replace(*self.remap)), GAP]
        return np.concatenate(parts[:-1])[:30 * cw.SR]

    def text(self, i):
        return "，".join(r["text"].strip("，。 ") for r in self.groups[i])

    def __getitem__(self, i):
        x = self.audio(i)
        mel = self.fe(x, sampling_rate=cw.SR, return_tensors="np").input_features[0].astype(np.float32)
        return mel, len(x) / cw.SR, self.prompt + self.tok.encode(self.text(i), add_special_tokens=False)[:400] + [self.eot]


def collate(batch, pad):
    ids = [b[2] for b in batch]
    n = max(map(len, ids))
    inputs = torch.tensor([s + [pad] * (n - len(s)) for s in ids])
    labels = torch.tensor([[-100] * 3 + s[4:] + [-100] * (n - len(s)) for s in ids])     # predicts from <|notimestamps|> on
    return torch.from_numpy(np.stack([b[0] for b in batch])), max(b[1] for b in batch), inputs[:, :-1], labels


def draw_layout(rng, frames):
    """Full context one time in five, else blocks of 0.5-8 s, with no look-ahead or one block, left context mixed."""
    if rng.random() < 0.2:
        return "full", cw.block_layout(frames, 0)
    c = rng.choice([25, 50, 50, 100, 100, 200, 400])
    look = rng.choice([0, c]) if c <= 100 else 0
    left = rng.choice([None, None, 400, 800])
    return f"c{c / 50:g}-l{look / 50:g}", cw.block_layout(frames, c, look, left)


def set_lora(encoder, on):
    from peft.tuners.tuners_utils import BaseTunerLayer
    for m in encoder.modules():
        if isinstance(m, BaseTunerLayer):
            m.enable_adapters(on)


def merged_changes(encoder):
    """name -> merged weight of every layer that has a LoRA, under the stock encoder's own names."""
    from peft.tuners.lora import Linear
    out = {}
    for name, m in encoder.named_modules():
        if isinstance(m, Linear):
            w = m.base_layer.weight.float() + m.get_delta_weight("default").float()
            out[f"{name}.weight"] = w.detach().half().cpu()
    return out


def save(obj, path):
    """Never leaves half a file behind."""
    torch.save(obj, path + ".tmp")
    os.replace(path + ".tmp", path)


def rate(mode, since, steps, spent, limit):
    """Factor on the learning rate. Both modes follow the share of the budget that is used up, in steps or in time."""
    if mode == "long":                        # back from near zero, so warm up again; then down to a tenth
        return min(1.0, (since + 1) / 50) * (1 - 0.9 * min(1.0, spent / limit))
    warm = max(1, min(100, steps // 10))
    return min(1.0, (since + 1) / warm) * 0.5 * (1 + math.cos(math.pi * min(1.0, max(since / steps, spent / limit))))


def no_gain_twice(history, min_points):
    """True when the last two values both failed to beat the best before them by min_points. history[0] is the start."""
    best, misses = history[0], 0
    for v in history[1:]:
        misses = 0 if v <= best - min_points else misses + 1
        best = min(best, v)
    return misses >= 2


def dev_cer(model, dev, limit):
    res = {}
    n = min(limit, len(dev))
    refs = [key(model.s2twp.convert(dev.text(i))) for i in range(n)]

    def score(hyps):
        bad = 0
        for a, h in zip(refs, hyps):
            bad += min(edit_distance(a, key(model.s2twp.convert(h))), len(a))     # a loop counts as everything wrong, once
        return round(100 * bad / sum(map(len, refs)), 2)
    for cond in DEV_CONDS:
        p, hyps = parse(cond), []
        for i in range(n):
            x = dev.audio(i)
            frames = cw.MAX_FRAMES if p["pad"] else min(cw.MAX_FRAMES, int((len(x) / cw.SR + 1.0) * cw.FPS))
            memory = model.encode(model.log_mel(x), frames, [cw.block_layout(frames, p["chunk"], p["look"])])
            hyps.append(model.text(model.greedy(memory.to(model.dtype), max_new=int(20 + 10 * len(x) / cw.SR))[0]))
        res[cond] = score(hyps)
    res["stream"] = score([ps.stream(model, dev.audio(i), STREAM, "la", 0.0, 30.0, 0.4)[0] for i in range(n)])
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--root", required=True)
    ap.add_argument("--mix", required=True, help="r6's checked mix; rows of the user's voice are left out here")
    ap.add_argument("--dev", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--mode", choices=("probe", "long"), default="probe")
    ap.add_argument("--from", dest="source", default="", help="last.pt of the run that --mode long goes on from")
    ap.add_argument("--steps", type=int, default=2400)
    ap.add_argument("--max-minutes", type=float, default=150)
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--accum", type=int, default=2)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--rank", type=int, default=32)
    ap.add_argument("--dev-every", type=int, default=400)
    ap.add_argument("--dev-minutes", type=float, default=150)
    ap.add_argument("--save-minutes", type=float, default=20)
    ap.add_argument("--dev-windows", type=int, default=40)
    ap.add_argument("--judge-step", type=int, default=800)
    ap.add_argument("--min-gain", type=float, default=0.3)
    ap.add_argument("--max-harm", type=float, default=2.0)
    ap.add_argument("--min-points", type=float, default=0.3)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--stop-file", default="")
    ap.add_argument("--device", default="cuda")
    ap.add_argument("--limit-rows", type=int, default=0, help="smoke test: only this many training rows")
    ap.add_argument("--seed", type=int, default=71)
    a = ap.parse_args()
    sys.path.insert(0, os.path.join(a.root, "train/r6"))
    from opencc import OpenCC
    from peft import LoraConfig, inject_adapter_in_model
    os.makedirs(a.out, exist_ok=True)
    path = lambda name: os.path.join(a.out, name)
    if os.path.exists(path("DONE")):
        print("already done:", open(path("DONE"), encoding="utf-8").read().strip())
        return
    torch.manual_seed(a.seed)
    cuda = a.device.startswith("cuda")
    model = cw.ChunkWhisper(a.model, a.model, a.device, torch.float32, attentions=True)
    model.s2twp = OpenCC("s2twp")
    model.model.requires_grad_(False)
    inject_adapter_in_model(LoraConfig(r=a.rank, lora_alpha=2 * a.rank, lora_dropout=0.05, bias="none",
                                       target_modules=["q_proj", "k_proj", "v_proj", "out_proj", "fc1", "fc2"]), model.encoder)
    named = {n: p for n, p in model.encoder.named_parameters() if p.requires_grad}
    params = list(named.values())
    opt = torch.optim.AdamW(params, lr=a.lr, weight_decay=0.01)
    scaler = torch.amp.GradScaler("cuda", enabled=cuda)

    # state: steps and minutes of THIS run; `total` counts the steps of the run it came from too
    state = dict(step=0, minutes=0.0, total=0, history=[], first=None, starts=0, dev_at=0.0)
    own = os.path.exists(path("last.pt"))
    if not own and a.mode == "long" and not os.path.exists(a.source):
        raise SystemExit("--mode long needs --from last.pt")
    if own or a.mode == "long":
        saved = torch.load(path("last.pt") if own else a.source, map_location=a.device, weights_only=True)
        assert saved["lora"].keys() == named.keys(), "the checkpoint is of another model"
        with torch.no_grad():
            for n, p in named.items():
                p.copy_(saved["lora"][n])
        opt.load_state_dict(saved["opt"])
        scaler.load_state_dict(saved["scaler"])
        if own:
            state = saved["state"]
        else:
            state["total"] = saved["state"]["total"]
        print(f"goes on from {'its own checkpoint' if own else 'the run before'}: step {state['step']}, "
              f"{state['minutes']:.1f} min, {state['total']} steps in all", flush=True)
    state["starts"] += 1
    rng = random.Random(a.seed + 1000 * state["total"] + state["starts"])     # other windows after a restart, not the same again
    remap = ("/work/", a.root.rstrip("/") + "/")
    rows = [r for r in cw.read_jsonl(a.mix) if r["src"] != "user"]
    n_all = len(rows)
    rows = rows[:a.limit_rows] if a.limit_rows else rows
    dev = Joined(windows(cw.read_jsonl(a.dev), random.Random(0)), model.fe, model.tok, model.prompt, model.eot, remap)
    print(f"mode {a.mode}, start {state['starts']}, rows {len(rows)} of {n_all}, dev windows {min(a.dev_windows, len(dev))} of "
          f"{len(dev)}, LoRA parameters {sum(p.numel() for p in params) / 1e6:.1f} M", flush=True)
    log = open(path("dev.jsonl"), "a", encoding="utf-8")
    begun, before = time.time(), state["minutes"]
    minutes = lambda: before + (time.time() - begun) / 60

    def checkpoint():
        state["minutes"] = minutes()
        save(dict(lora={n: p.detach().cpu() for n, p in named.items()}, opt=opt.state_dict(), scaler=scaler.state_dict(),
                  state=state), path("last.pt"))

    def evaluate():
        model.encoder.eval()
        with torch.autocast("cuda", torch.float16, enabled=cuda):
            res = dev_cer(model, dev, a.dev_windows)
        model.encoder.train()
        state["first"] = state["first"] or res
        state["dev_at"] = minutes()
        state["history"].append(res["stream"])
        log.write(json.dumps(dict(step=state["step"], total=state["total"], minutes=round(minutes(), 1), **res)) + "\n")
        log.flush()
        print(f"dev step {state['step']}: {res}", flush=True)
        weights = merged_changes(model.encoder)
        save(weights, path("encoder.pt"))
        if a.mode == "long" and res["stream"] <= min(state["history"]):
            save(weights, path("best.pt"))
            with open(path("best.json"), "w", encoding="utf-8") as f:
                json.dump(dict(step=state["step"], total=state["total"], minutes=round(minutes(), 1), **res), f)
        checkpoint()
        return res

    def batches():
        while True:
            data = Joined(windows(rows, rng), model.fe, model.tok, model.prompt, model.eot, remap)
            yield from torch.utils.data.DataLoader(data, a.batch, num_workers=a.workers, drop_last=True,
                                                   collate_fn=lambda b: collate(b, model.eot))

    def student(mel, frames, layout):
        return cw.encoder_forward(model.encoder, mel, frames, [layout], checkpointing=True)

    # The gate: the very function of the training step, with LoRA, dropout, autocast, checkpointing and a real batch; then
    # the dev stream end to end. A leak ends the run before a step is made.
    import leak_check
    model.encoder.train()
    probe = torch.from_numpy(np.stack([dev[i][0] for i in range(2)])).to(a.device)
    tested = [(f"c{c / 50:g}-l{look / 50:g}" + (f"-left{left / 50:g}" if left else ""), c, look, left)
              for c, look, left in ((25, 0, None), (25, 25, 400), (50, 50, None), (100, 0, 800), (100, 100, None), (200, 0, None), (400, 0, 400))]
    with torch.autocast("cuda", torch.float16, enabled=cuda):
        print("training step:", leak_check.forward(student, probe, 900, tested), flush=True)
        model.encoder.eval()
        longest = max((dev.audio(i) for i in range(min(10, len(dev)))), key=len)
        print("dev stream:", leak_check.stream(model, longest, STREAM, "la", ps.stream, parse), flush=True)
    torch.manual_seed(a.seed + state["total"] + state["starts"])
    if state["first"] is None:
        evaluate()
    first = state["first"]
    blocks = [c for c in DEV_CONDS if not c.startswith("full")]
    mean = lambda r: sum(r[c] for c in blocks) / len(blocks)
    stream, reason, acc, since, saved_at, done = batches(), "steps", {}, 0, time.time(), 0
    model.encoder.train()
    while a.mode == "long" or state["step"] < a.steps:
        if a.stop_file and os.path.exists(a.stop_file):
            checkpoint()
            print("STOPPED by the stop file; last.pt is up to date", flush=True)
            return
        for group in opt.param_groups:
            group["lr"] = a.lr * rate(a.mode, since if a.mode == "long" else state["step"], a.steps, minutes(), a.max_minutes)
        for _ in range(a.accum):
            mel, seconds, inputs, labels = next(stream)
            mel, inputs, labels = mel.to(a.device), inputs.to(a.device), labels.to(a.device)
            # The teacher keeps Whisper's 30 s of padding: without it stock turbo does not know where to stop. The
            # student's output ends soon after the audio, as in a streaming run; one batch in ten keeps the padding.
            stock_like = rng.random() < 0.1
            frames = cw.MAX_FRAMES if stock_like else min(cw.MAX_FRAMES, int((seconds + rng.uniform(0.3, 2.0)) * cw.FPS))
            layout = cw.block_layout(frames, 0) if stock_like else draw_layout(rng, frames)[1]
            with torch.autocast("cuda", torch.float16, enabled=cuda):
                with torch.no_grad():
                    set_lora(model.encoder, False)
                    want = cw.encoder_forward(model.encoder, mel, cw.MAX_FRAMES, [cw.block_layout(cw.MAX_FRAMES, 0)])
                    set_lora(model.encoder, True)
                    soft = model.model.proj_out(model.decoder(input_ids=inputs, encoder_hidden_states=want, use_cache=False)
                                                .last_hidden_state)
                got = student(mel, frames, layout)
                logits = model.model.proj_out(model.decoder(input_ids=inputs, encoder_hidden_states=got, use_cache=False)
                                              .last_hidden_state)
            keep = labels != -100
            s, t, y = logits[keep].float(), soft[keep].float(), labels[keep]
            ce = F.cross_entropy(s, y)
            kd = 4 * F.kl_div(F.log_softmax(s / 2, -1), F.log_softmax(t / 2, -1), reduction="batchmean", log_target=True)
            near = want[:, :frames].float()
            enc = F.mse_loss(got.float(), near) / near.var()
            loss = (ce + kd + enc) / a.accum
            if not torch.isfinite(loss):
                raise SystemExit(f"loss is not finite at step {state['step']}")
            scaler.scale(loss).backward()
            for k, v in (("ce", ce), ("kd", kd), ("enc", enc)):
                acc[k] = acc.get(k, 0.0) + v.item()
        scaler.unscale_(opt)
        torch.nn.utils.clip_grad_norm_(params, 1.0)
        scaler.step(opt)
        scaler.update()
        opt.zero_grad(set_to_none=True)
        state["step"] += 1
        state["total"] += 1
        since, done = since + 1, done + 1
        if state["step"] % 20 == 0 or since <= 2:
            print(f"step {state['step']} " + " ".join(f"{k}={v / (done * a.accum):.4f}" for k, v in acc.items())
                  + f" lr={opt.param_groups[0]['lr']:.2e} min={minutes():.1f}", flush=True)
            acc, done = {}, 0
        late = minutes() > a.max_minutes
        if a.mode == "probe":
            due = state["step"] % a.dev_every == 0 or state["step"] == a.steps or late
        else:
            due = minutes() - state["dev_at"] >= a.dev_minutes or late
        if due:
            res = evaluate()
            if a.mode == "long" and no_gain_twice(state["history"], a.min_points):
                reason = "two evaluations in a row without a gain"
                break
            if a.mode == "probe" and state["step"] >= a.judge_step:
                if res["full-pad"] > first["full-pad"] + a.max_harm:
                    reason = "full context harmed"
                    break
                if mean(res) > (1 - a.min_gain) * mean(first):
                    reason = "no gain"
                    break
        elif time.time() - saved_at > 60 * a.save_minutes:
            checkpoint()
            saved_at = time.time()
        if late:
            reason = "time"
            break
    checkpoint()
    with open(path("DONE"), "w", encoding="utf-8") as f:
        f.write(f"{reason}; step {state['step']}, {minutes():.1f} min, {state['starts']} start(s)\n")
    print("DONE", reason, flush=True)


if __name__ == "__main__":
    main()
