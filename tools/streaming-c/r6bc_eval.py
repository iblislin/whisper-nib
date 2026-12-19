#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""#71: r6 against the block-causal fine-tunes, on the same clips, the same decoding and the same rows.

A system is a transformers model folder (--base) with, optionally, trained encoder weights merged in
(--encoder, round 1's encoder.pt) or a LoRA adapter kept apart (--lora, from export_adapter below), on or
off (--lora-off). r6-blockcausal1 is r6 + its LoRA switched on; r6 is the same weights with it off.

Modes (--modes, comma list), each over every --set:
  stream   the app's live decoding: whisper_stream_engine.Piece.step with the app's rule (pad1-e, local
           agreement), steps as in tools/streaming-d/eval_ctc.py; a clip over ~26 s is cut into pieces as the
           live stream cuts it (whisper_stream.closes / quiet_cut, no later sound used)
  twopass  per piece the block encoder is fed step by step as in `stream`, and at the end the decoder decodes
           the whole piece once from the block encoder states, from no prefix (streaming-d-ctc.md section 8)
  offline  per piece Whisper as usual: Whisper's own log-mel, the full-attention encoder over the 30 s window,
           one greedy decode. The same pieces as the other modes, so only the model differs

All three use the app's greedy decoder (its suppressed tokens and loop cut). Rows are eval_ctc.py's, so
tools/streaming-d/score_ctc.py scores every mode the same way (final text = the last row's final + prov).

  r6bc_eval.py --base HF [--encoder PT | --lora ADAPTER [--lora-off]] --tag NAME --modes stream,twopass \\
      --set own=MANIFEST:AUDIO_ROOT[:LIMIT[:MAX_SECONDS]] ... --out-dir DIR
  r6bc_eval.py --export-adapter last.pt --out adapter.pt         LoRA of part2_train.py's last.pt, fp16
  r6bc_eval.py --same A.jsonl B.jsonl                              identical final texts per clip?
Rows hold transcripts: files are 0600, the console gets counts only.
"""
import argparse
import json
import os
import sys
import time

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', '..', 'src'))

SR = 16000
# part2_train.py's LoRA (round 1's recipe): rank 32, alpha 64, these modules of the encoder.
LORA_CONFIG = dict(r=32, lora_alpha=64, lora_dropout=0.0, bias='none',
                   target_modules=['q_proj', 'k_proj', 'v_proj', 'out_proj', 'fc1', 'fc2'])


# -- pure parts --------------------------------------------------------------------------------

def parse_set(spec):
    """'name=manifest:root[:limit[:max_seconds]]' -> dict."""
    name, rest = spec.split('=', 1)
    parts = rest.split(':')
    return dict(name=name, manifest=parts[0], root=parts[1],
                limit=int(parts[2]) if len(parts) > 2 and parts[2] else 0,
                max_seconds=float(parts[3]) if len(parts) > 3 and parts[3] else 0.0)


def select_rows(rows, limit=0, max_seconds=0.0):
    """As chunk_whisper.load_set: drop clips over max_seconds first, then keep the first `limit`."""
    if max_seconds:
        rows = [r for r in rows if r['duration'] <= max_seconds]
    return rows[:limit] if limit else rows


def clip_id(row):
    return row.get('id') or os.path.splitext(os.path.basename(row['audio']))[0]


def schedule(n):
    """eval_ctc.schedule: live steps while the piece holds need(k) s (and need(k) <= 29.5), then the last."""
    from whisperwriter.whisper_stream import need
    k, out = 1, []
    while need(k) * SR <= n and need(k) <= 29.5:
        out.append((k, int(round(need(k) * SR)), False))
        k += 1
    out.append((k, n, True))
    return out


def causal_pieces(x, cut_after=None):
    """The pieces the live stream cuts x into (live_eval.causal_split): step k closes a piece at the quietest
    100 ms it has read once need(k) reaches cut_after + 2 s or 30 s; no cut looks past the step deciding it."""
    from whisperwriter.whisper_stream import CUT_AFTER, closes, need, quiet_cut
    cut_after = CUT_AFTER if cut_after is None else cut_after
    out, k = [], 1
    while len(x) >= need(k) * SR:
        if closes(k, cut_after):
            cut = quiet_cut(x, k, cut_after)
            out.append(x[:cut])
            x, k = x[cut:], 1
        else:
            k += 1
    out.append(x)
    return out


def decode_cap(seconds):
    """eval_ctc.u2_cap: 15 + 10 tokens per second, inside the decoder's 448 positions less the prompt."""
    return min(444, int(15 + 10 * seconds))


def clip_rows(clip, ref, duration, piece_steps):
    """Rows of one clip from its pieces' steps. piece_steps: per piece [(sound s read in the piece, final,
    provisional, seconds)], the last entry of a piece being its final text. The text of earlier pieces stays
    in front; only the clip's very last row is `last`."""
    rows, done, offset, k = [], '', 0.0, 0
    for i, (length, steps) in enumerate(piece_steps):
        for j, (t, final, prov, sec) in enumerate(steps):
            k += 1
            last_of_piece = j == len(steps) - 1
            rows.append(dict(clip=clip, k=k, last=last_of_piece and i == len(piece_steps) - 1,
                             t_audio=round(offset + t, 3), final=done + final, prov='' if last_of_piece else prov,
                             sec=round(sec, 4), parts={}, ref=ref, spans=[[0.0, duration, ref]] if k == 1 else None))
        done += steps[-1][1]
        offset += length
    return rows


def lora_only(state):
    """The LoRA weights of a part2_train.py checkpoint's 'lora' dict, checked: every key a lora_A / lora_B
    weight of one of LORA_CONFIG's modules, A and B in pairs."""
    keys = sorted(state)
    if not keys:
        raise ValueError('no LoRA weights')
    bad = [k for k in keys if not (k.endswith('.lora_A.default.weight') or k.endswith('.lora_B.default.weight'))
           or k.split('.lora_')[0].rsplit('.', 1)[-1] not in LORA_CONFIG['target_modules']]
    if bad:
        raise ValueError(f'not LoRA weights: {bad[:3]}')
    a = {k.replace('.lora_A.', '.') for k in keys if '.lora_A.' in k}
    b = {k.replace('.lora_B.', '.') for k in keys if '.lora_B.' in k}
    if a != b:
        raise ValueError(f'unpaired LoRA weights: {sorted(a ^ b)[:3]}')
    return {k: state[k] for k in keys}


def final_texts(rows):
    """{clip: final text} (the last row's final + provisional)."""
    last = {}
    for r in rows:
        if r['clip'] not in last or r['k'] > last[r['clip']]['k']:
            last[r['clip']] = r
    return {c: r['final'] + r['prov'] for c, r in last.items()}


def same_texts(a, b):
    """(clips in both, clips with identical final text, clips only in one)."""
    ta, tb = final_texts(a), final_texts(b)
    both = set(ta) & set(tb)
    return len(both), sum(ta[c] == tb[c] for c in both), len(set(ta) ^ set(tb))


# -- the model ---------------------------------------------------------------------------------

def read_wav(path):
    import soundfile as sf
    x, sr = sf.read(path, dtype='float32', always_2d=True)
    x = x[:, 0]
    if sr != SR:
        import librosa
        x = librosa.resample(x, orig_sr=sr, target_sr=SR)
    return x


def export_adapter(src, dst):
    import torch
    lora = lora_only(torch.load(src, map_location='cpu', weights_only=True)['lora'])
    blob = dict(config=LORA_CONFIG, lora={k: v.half().contiguous() for k, v in lora.items()})
    torch.save(blob, dst + '.tmp')
    os.replace(dst + '.tmp', dst)
    n = sum(v.numel() for v in lora.values())
    print(f'{len(lora)} tensors, {n / 1e6:.1f} M parameters, {os.path.getsize(dst) / 2 ** 20:.1f} MiB')


def attach_lora(m, path, on):
    """LoRA on m's encoder, not merged: the base weights stay r6's; off = r6 exactly."""
    import torch
    from peft import LoraConfig, inject_adapter_in_model
    from peft.tuners.tuners_utils import BaseTunerLayer
    blob = torch.load(path, map_location='cpu', weights_only=True)
    inject_adapter_in_model(LoraConfig(**blob['config']), m.encoder)
    lora = lora_only(blob['lora'])
    got = m.encoder.load_state_dict(lora, strict=False)
    missing = [k for k in got.missing_keys if '.lora_' in k]
    if got.unexpected_keys or missing:
        raise ValueError(f'adapter does not fit: {got.unexpected_keys[:3]} {missing[:3]}')
    m.model.to(m.device, m.dtype).eval()
    for mod in m.encoder.modules():
        if isinstance(mod, BaseTunerLayer):
            mod.enable_adapters(on)
    return sum(v.numel() for v in lora.values())


def run_piece(m, wse, mode, piece, rule):
    """[(sound s read, final, provisional, seconds)] of one piece."""
    import torch
    out = []
    sync = torch.cuda.synchronize if m.device.startswith('cuda') else (lambda: None)

    def timed(fn):
        sync()
        t0 = time.perf_counter()
        res = fn()
        sync()
        return res, time.perf_counter() - t0

    def once(memory, seconds, empty):
        usual = m.begin_suppress
        m.begin_suppress = usual[usual != m.eot] if empty else usual
        try:
            toks, _ = m.greedy(memory, [], decode_cap(seconds), True, lambda: False)
        finally:
            m.begin_suppress = usual
        return m.text(toks)

    with torch.inference_mode():
        if mode == 'stream':
            p = wse.Piece(m, rule)
            for k, upto, last in schedule(len(piece)):
                (final, prov), sec = timed(lambda: p.step(piece if last else piece[:upto], k, last, lambda: False))
                out.append((upto / SR, final, prov, sec))
        elif mode == 'twopass':
            blocks = wse.Blocks(m.encoder)
            for k, upto, last in schedule(len(piece)):
                if not last:
                    _, sec = timed(lambda: blocks.add(blocks.front(m.log_mel(piece[:upto])), k * wse.CHUNK))
                    out.append((upto / SR, '', '', sec))
                else:
                    def final_pass():
                        conv = blocks.front(m.log_mel(piece))
                        return once(torch.cat(blocks.states + blocks.ahead(conv), 1), len(piece) / SR, True)
                    text, sec = timed(final_pass)
                    out.append((len(piece) / SR, text, '', sec))
        elif mode == 'offline':
            def whole():
                feats = m.fe(piece, sampling_rate=SR, return_tensors='pt').input_features.to(m.device, m.dtype)
                return once(m.encoder(feats).last_hidden_state, len(piece) / SR, False)
            text, sec = timed(whole)
            out.append((len(piece) / SR, text, '', sec))
        else:
            raise ValueError(mode)
    return out


def evaluate(a):
    import torch
    from whisperwriter import whisper_stream_engine as wse
    from whisperwriter.whisper_stream import RULE_DEFAULTS
    m = wse.Model(a.base, a.device, torch.float16 if a.device.startswith('cuda') else torch.float32)
    if a.encoder:
        m.load_encoder(a.encoder)
    if a.lora:
        n = attach_lora(m, a.lora, not a.lora_off)
        print(f'LoRA {n / 1e6:.1f} M parameters, {"off" if a.lora_off else "on"}', flush=True)
    rule = dict(RULE_DEFAULTS)
    os.makedirs(a.out_dir, exist_ok=True)
    warm = np.zeros(int(6 * SR), np.float32)
    for mode in a.modes.split(','):
        run_piece(m, wse, mode, warm, rule)            # the first pass on a fresh GPU context is slow
    for spec in map(parse_set, a.set):
        rows = select_rows([json.loads(line) for line in open(spec['manifest'], encoding='utf-8') if line.strip()],
                           spec['limit'], spec['max_seconds'])
        rows = rows[:a.limit] if a.limit else rows
        clips = [(clip_id(r), r['text'], read_wav(os.path.join(spec['root'], r['audio']))) for r in rows]
        for mode in a.modes.split(','):
            path = os.path.join(a.out_dir, f'{a.tag}-{mode}-{spec["name"]}.jsonl')
            if os.path.exists(path):
                print(f'{path}: there already, skipped', flush=True)
                continue
            t0, n_pieces = time.time(), 0
            with os.fdopen(os.open(path + '.tmp', os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w',
                           encoding='utf-8') as f:
                for cid, ref, x in clips:
                    pieces = causal_pieces(x)
                    n_pieces += len(pieces)
                    steps = [(len(p) / SR, run_piece(m, wse, mode, p, rule)) for p in pieces]
                    for row in clip_rows(cid, ref, len(x) / SR, steps):
                        f.write(json.dumps(row, ensure_ascii=False) + '\n')
            os.replace(path + '.tmp', path)
            print(f'{a.tag} {mode} {spec["name"]}: {len(clips)} clips, {n_pieces} pieces, {time.time() - t0:.0f} s, '
                  f'peak GPU {torch.cuda.max_memory_allocated() / 2 ** 30 if torch.cuda.is_available() else 0:.2f} GB',
                  flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--base')
    ap.add_argument('--encoder', default='')
    ap.add_argument('--lora', default='')
    ap.add_argument('--lora-off', action='store_true')
    ap.add_argument('--tag', default='')
    ap.add_argument('--device', default='cuda', help='cpu only to check the plumbing (fp32)')
    ap.add_argument('--modes', default='stream')
    ap.add_argument('--set', action='append', default=[])
    ap.add_argument('--limit', type=int, default=0, help='at most this many clips per set (a check run)')
    ap.add_argument('--out-dir', default='')
    ap.add_argument('--export-adapter', default='')
    ap.add_argument('--out', default='')
    ap.add_argument('--same', nargs=2, default=None)
    a = ap.parse_args()
    if a.export_adapter:
        return export_adapter(a.export_adapter, a.out)
    if a.same:
        rows = [[json.loads(line) for line in open(p, encoding='utf-8') if line.strip()] for p in a.same]
        both, same, apart = same_texts(*rows)
        print(f'{both} clips in both, {same} identical, {apart} in one only')
        return
    if a.encoder and a.lora:
        raise SystemExit('--encoder or --lora, not both')
    evaluate(a)


if __name__ == '__main__':
    main()
