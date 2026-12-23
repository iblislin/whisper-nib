# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#195, Whisper's encoder with rotary positions (tools/gpu-train/rope_encoder.py), on tiny random weights:
  - the rotation is the one of ggml's NEOX mode, and stays exact at frame 10,000,000;
  - with the old positions kept and no rotation it is transformers' own encoder;
  - shifting all positions changes nothing, in both modes; absolute positions do change under a shift;
  - block after block with the cache equals the whole stream at once, the convolutions included;
  - what a frame can see: nothing after its block but one mel frame, nothing older than the window;
  - a clip in a padded batch, also one that mixes the modes, equals the clip alone;
  - weights keep their names, gradients and LoRA reach the projections.
The whole module is skipped, by name and with the reason, where torch or transformers is missing (CI).
Run:  $PY -m unittest tests.test_rope_encoder -v
"""
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
import dataclasses  # noqa: E402
import importlib.util  # noqa: E402
import math  # noqa: E402
import unittest  # noqa: E402
from unittest import mock  # noqa: E402

for _name in ('torch', 'transformers'):
    if importlib.util.find_spec(_name) is None:
        raise unittest.SkipTest(f'{_name} is not installed')

import torch  # noqa: E402
from transformers import WhisperConfig, WhisperForConditionalGeneration  # noqa: E402

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools', 'gpu-train'))
import rope_encoder as rp  # noqa: E402

FAR = 10_000_000
STOCK = rp.Rope(abs_scale=1.0, rope_scale=0.0)


def tiny(layers=2, dtype=torch.float64, seed=3, **more):
    """init_std: with the usual 0.02 the attention is nearly flat, and no control would see a wrong position."""
    torch.manual_seed(seed)
    cfg = WhisperConfig(vocab_size=50, num_mel_bins=8, d_model=16, encoder_layers=layers, decoder_layers=1,
                        encoder_attention_heads=2, decoder_attention_heads=2, encoder_ffn_dim=32,
                        decoder_ffn_dim=32, max_source_positions=1500, max_target_positions=32,
                        dropout=0.0, init_std=0.3,
                        pad_token_id=0, bos_token_id=1, eos_token_id=2, decoder_start_token_id=1,
                        suppress_tokens=[], begin_suppress_tokens=[], attn_implementation='sdpa', **more)
    return WhisperForConditionalGeneration(cfg).eval().to(dtype)


def sound(frames, batch=1, seed=1, dtype=torch.float64):
    return torch.randn(batch, 8, 2 * frames, dtype=dtype, generator=torch.Generator().manual_seed(seed))


def stream(encoder, mel, block, left=None, rope=rp.Rope()):
    """All of mel through step(): the states and the caches after each step."""
    out, caches, cache = [], [], None
    frames = mel.shape[2] // 2
    for a in range(0, frames, block):
        last = a + block >= frames
        states, cache = rp.step(encoder, mel[:, :, 2 * a:2 * (a + block) + (0 if last else 1)], cache, rope,
                                block, left, last)
        out.append(states)
        caches.append(cache)
    return torch.cat(out, 1), caches


def gap(a, b):
    return float((a - b).abs().max())


class Case(unittest.TestCase):
    def setUp(self):
        self.grad = torch.is_grad_enabled()
        torch.set_grad_enabled(False)
        self.addCleanup(torch.set_grad_enabled, self.grad)

    def same(self, a, b, atol=1e-9):
        self.assertEqual(a.shape, b.shape)
        self.assertLess(gap(a, b), atol)

    def differ(self, a, b, by=1e-4):
        self.assertEqual(a.shape, b.shape)
        self.assertGreater(gap(a, b), by)


def ggml_rope(x, p, mode, base, freq_scale, n_dims=None):
    """ggml_compute_forward_rope_flt for one head at position p, with rotate_pairs and
    ggml_rope_cache_init written out (ggml-cpu/ops.cpp of whisper.cpp v1.9.6), in Python floats."""
    n, y = n_dims or len(x), list(x)
    theta, theta_scale = float(p), base ** (-2.0 / n)
    for i0 in range(0, n, 2):
        c, s = math.cos(theta * freq_scale), math.sin(theta * freq_scale)
        ic, offset = (i0, 1) if mode == 'NORMAL' else (i0 // 2, n // 2)
        y[ic] = x[ic] * c - x[ic + offset] * s
        y[ic + offset] = x[ic] * s + x[ic + offset] * c
        theta *= theta_scale
    return y


class Rotation(Case):
    def test_it_is_ggmls_neox_mode(self):
        x = torch.randn(1, 8, dtype=torch.float64)
        for p, base, scale in ((0, 1e4, 1.0), (1, 1e4, 1.0), (1499, 1e4, 1.0), (77, 500.0, 0.3)):
            got = rp.rotate(x, *rp.rotation(p, 1, 8, rp.Rope(base=base, rope_scale=scale), x))
            want = torch.tensor([ggml_rope(x[0].tolist(), p, 'NEOX', base, scale)], dtype=torch.float64)
            self.same(got, want)
            if p:
                normal = torch.tensor([ggml_rope(x[0].tolist(), p, 'NORMAL', base, scale)], dtype=torch.float64)
                self.differ(got, normal, 1e-3)

    def test_a_part_of_the_head_is_ggmls_n_dims(self):
        x = torch.randn(1, 8, dtype=torch.float64)
        got = rp.rotate(x, *rp.rotation(77, 1, 8, rp.Rope(dims=4), x))
        self.same(got, torch.tensor([ggml_rope(x[0].tolist(), 77, 'NEOX', 1e4, 1.0, 4)], dtype=torch.float64))
        self.assertTrue(torch.equal(got[:, 4:], x[:, 4:]))
        encoder, mel, rope = tiny().model.encoder, sound(230), rp.Rope(dims=4)
        want = rp.forward(encoder, mel, rope, blocks=20, left_blocks=3)
        self.same(stream(encoder, mel, 20, 3, rope)[0], want)
        self.same(rp.forward(encoder, mel, rope, blocks=20, left_blocks=3, first=FAR), want, 1e-7)
        self.differ(rp.forward(encoder, mel, blocks=20, left_blocks=3), want)

    def test_angles_are_exact_at_frame_ten_million(self):
        """cos(a) cos(b) + sin(a) sin(b) of two far frames is the cosine of their distance's angle."""
        for dtype, atol in ((torch.float64, 1e-7), (torch.float32, 1e-6)):
            cos, sin = rp.rotation(FAR, 1500, 64, rp.Rope(), torch.zeros(1, dtype=dtype))
            near, _ = rp.rotation(0, 1500, 64, rp.Rope(), torch.zeros(1, dtype=dtype))
            self.same(cos * cos[:1] + sin * sin[:1], near, atol)
        # the control: the same angles computed in float32 are useless there
        freq = 10000.0 ** (-torch.arange(0, 64, 2, dtype=torch.float32) / 64)
        angle = torch.arange(FAR, FAR + 1500, dtype=torch.float32)[:, None] * freq
        self.differ(angle.cos() * angle.cos()[:1] + angle.sin() * angle.sin()[:1], near, 0.1)

    def test_channels_without_a_partner_are_refused(self):
        for head, dims in ((7, None), (8, 3), (8, 0), (8, 10)):
            with self.subTest(head=head, dims=dims), self.assertRaisesRegex(ValueError, 'in pairs'):
                rp.rotation(0, 4, head, rp.Rope(dims=dims), torch.zeros(1))


class Original(Case):
    def test_old_positions_and_no_rotation_is_transformers_encoder(self):
        model, mel = tiny(), sound(1500, 2)
        want = model.model.encoder(mel).last_hidden_state
        self.same(rp.forward(model.model.encoder, mel, STOCK), want, 1e-12)
        self.differ(rp.forward(model.model.encoder, mel), want)
        self.differ(rp.forward(model.model.encoder, mel, rp.Rope(abs_scale=1.0, rope_scale=0.01)), want)
        self.differ(rp.forward(model.model.encoder, mel, rp.Rope(abs_scale=0.99, rope_scale=0.0)), want)

    def test_training_draws_and_drops_as_the_stock_encoder(self):
        """Dropout after the attention, inside the feed-forward part and layerdrop, from the same seed."""
        model = tiny(layers=4, encoder_layerdrop=0.5, activation_dropout=0.2).train()
        encoder, mel = model.model.encoder, sound(1500)
        encoder.dropout = 0.1
        for layer in encoder.layers:
            layer.dropout = 0.1
        after = []
        for run in (lambda: encoder(mel).last_hidden_state, lambda: rp.forward(encoder, mel, STOCK)):
            torch.manual_seed(5)
            after.append((run(), torch.rand(1)))
        self.same(after[0][0], after[1][0], 1e-12)
        self.assertEqual(after[0][1].item(), after[1][1].item())

    def test_attention_dropout_only_while_training(self):
        model, mel = tiny(attention_dropout=0.5), sound(60)
        encoder = model.model.encoder
        self.same(rp.forward(encoder, mel), rp.forward(encoder, mel), 1e-15)
        encoder.train()
        self.differ(rp.forward(encoder, mel), rp.forward(encoder, mel))

    def test_absolute_positions_past_the_table_are_refused(self):
        encoder = tiny(1).model.encoder
        with self.assertRaisesRegex(ValueError, '1500 rows'):
            rp.forward(encoder, sound(1501), rp.Rope(abs_scale=0.1))
        with self.assertRaisesRegex(ValueError, '1500 rows'):
            rp.forward(encoder, sound(20), rp.Rope(abs_scale=0.1), first=1490)
        with self.assertRaisesRegex(ValueError, '1500 rows'):
            stream(encoder, sound(1600), 100, rope=rp.Rope(abs_scale=0.1))
        self.assertEqual(rp.forward(encoder, sound(1501)).shape[1], 1501)


class Shift(Case):
    def test_shifting_all_positions_changes_nothing(self):
        encoder, mel = tiny().model.encoder, sound(230)
        for block, left in ((0, None), (20, 3)):
            want = rp.forward(encoder, mel, blocks=block, left_blocks=left)
            for n in (1, 1000, FAR):
                self.same(rp.forward(encoder, mel, blocks=block, left_blocks=left, first=n), want, 1e-7)

    def test_absolute_positions_change_under_the_shift(self):
        encoder, mel = tiny().model.encoder, sound(230)
        for block, left in ((0, None), (20, 3)):
            want = rp.forward(encoder, mel, STOCK, blocks=block, left_blocks=left)
            self.differ(rp.forward(encoder, mel, STOCK, blocks=block, left_blocks=left, first=1000), want)

    def test_a_stream_goes_on_unchanged_after_ten_million_frames(self):
        """float32, as at run time: the numbers are the same bits, whatever the frame index."""
        encoder, mel = tiny(dtype=torch.float32).model.encoder, sound(200, dtype=torch.float32)
        _, caches = stream(encoder, mel, 20, 3)
        cache, mel = caches[5], mel[:, :, 240:281]
        want, _ = rp.step(encoder, mel, cache, block=20, left_blocks=3)
        late = dataclasses.replace(cache, frames=cache.frames + FAR)
        got, after = rp.step(encoder, mel, late, block=20, left_blocks=3)
        self.assertTrue(torch.equal(got, want))
        self.assertEqual(after.frames, FAR + 140)
        # the control: a stream with absolute positions does change
        late = dataclasses.replace(cache, frames=cache.frames + 1000)
        got, want = (rp.step(encoder, mel, c, STOCK, 20, 3)[0] for c in (late, cache))
        self.differ(got, want)


class Stream(Case):
    def test_cached_equals_uncached_over_several_windows(self):
        encoder = tiny().model.encoder
        for block, left, frames in ((1, 7, 40), (8, 3, 150), (20, 0, 100), (20, 4, 500), (33, 2, 400)):
            with self.subTest(block=block, left=left):
                mel = sound(frames, 2)
                want = rp.forward(encoder, mel, blocks=block, left_blocks=left)
                self.same(stream(encoder, mel, block, left)[0], want)
                if left:          # the control: a cache with one block too few
                    self.differ(stream(encoder, mel, block, left - 1)[0], want)

    def test_the_default_window_is_30_s_with_the_present_block(self):
        self.assertEqual([rp.left_blocks_of(b) for b in (100, 50, 40, 1500, 2000)], [14, 29, 36, 0, 0])
        encoder, mel = tiny(1).model.encoder, sound(3300)
        got, caches = stream(encoder, mel, 100)
        self.same(got, rp.forward(encoder, mel, blocks=100))
        self.same(got, rp.forward(encoder, mel, blocks=100, left_blocks=14))
        self.differ(got, rp.forward(encoder, mel, blocks=100, left_blocks=15))
        self.assertEqual(caches[-2].kv[0][0].shape[2], 1400)

    def test_with_the_old_positions_too(self):
        """The mixture of the transition, as long as the table reaches."""
        encoder, mel, rope = tiny().model.encoder, sound(200), rp.Rope(500.0, 0.5, 0.5)
        want = rp.forward(encoder, mel, rope, blocks=20, left_blocks=3)
        self.same(stream(encoder, mel, 20, 3, rope)[0], want)

    def test_the_cache_stops_growing_when_the_window_is_full(self):
        encoder, mel = tiny().model.encoder, sound(400)
        caches = stream(encoder, mel, 20, 4)[1][:-1]
        held = [[t.shape[2] for pair in c.kv for t in pair] for c in caches]
        self.assertEqual(held, [[min(20 * (i + 1), 80)] * 4 for i in range(19)])
        size = [rp.cache_bytes(c) for c in caches]
        self.assertLess(size[0], size[4])
        self.assertEqual(set(size[4:]), {size[4]})
        self.assertEqual([c.frames for c in caches], [20 * (i + 1) for i in range(19)])

    def test_wrong_pieces_are_refused(self):
        encoder, mel = tiny(1).model.encoder, sound(100)
        _, cache = rp.step(encoder, mel[:, :, :41], block=20, left_blocks=3)
        for n, last in ((40, False), (42, False), (41, True), (42, True), (0, True)):
            with self.subTest(n=n, last=last), self.assertRaisesRegex(ValueError, 'mel frames'):
                rp.step(encoder, mel[:, :, :n], cache, block=20, left_blocks=3, last=last)
        for block, left in ((10, 1), (30, 3), (20, 0)):
            with self.subTest(block=block, left=left), self.assertRaisesRegex(ValueError, 'the cache'):
                rp.step(encoder, mel[:, :, :2 * block + 1], cache, block=block, left_blocks=left)


class Sight(Case):
    """Which mel frames reach which encoder frames; block 20, 3 blocks before."""

    def changed(self, encoder, at, upto, **mode):
        """The encoder frames that change when the mel frames at .. upto - 1 do."""
        mel = sound(240)
        other = mel.clone()
        other[:, :, at:upto] += 1.0
        a, b = (rp.forward(encoder, m, **mode) for m in (mel, other))
        moved = (a - b).abs().amax((0, 2)) > 1e-9
        return set(moved.nonzero()[:, 0].tolist())

    def test_the_future_has_no_effect_but_for_one_mel_frame(self):
        encoder, mode = tiny().model.encoder, {'blocks': 20, 'left_blocks': 3}
        # the frames 0 .. 99 are made from the mel frames 0 .. 200
        self.assertEqual(min(self.changed(encoder, 201, 480, **mode)), 100)
        self.assertEqual(min(self.changed(encoder, 200, 201, **mode)), 80)
        self.assertEqual(min(self.changed(encoder, 201, 480)), 0)           # the full mode sees all of it

    def test_the_window_ends_after_the_blocks_before(self):
        # mel frames in the middle of block 2 (frames 40 .. 59) reach blocks 2 to 5, and no later one
        self.assertEqual(self.changed(tiny(1).model.encoder, 90, 110, blocks=20, left_blocks=3), set(range(40, 120)))
        # each further layer hands the past on by one more window
        self.assertEqual(self.changed(tiny(2).model.encoder, 90, 110, blocks=20, left_blocks=3), set(range(40, 180)))


class Batches(Case):
    def test_the_full_mode_at_several_lengths(self):
        encoder = tiny(1).model.encoder
        mel = sound(4000)
        for frames in (500, 1500, 4000):
            got = rp.forward(encoder, mel[:, :, :2 * frames])
            self.assertEqual(got.shape, (1, frames, 16))
            self.assertTrue(bool(got.isfinite().all()))

    def check_alone(self, lengths, blocks, left):
        encoder, mel = tiny().model.encoder, sound(max(lengths), len(lengths))
        got = rp.forward(encoder, mel, lengths=lengths, blocks=blocks, left_blocks=left)
        self.assertTrue(bool(got.isfinite().all()))
        for i, n in enumerate(lengths):
            alone = rp.forward(encoder, mel[i:i + 1, :, :2 * n], blocks=blocks[i], left_blocks=left[i])
            self.same(got[i:i + 1, :n], alone)
        return encoder, mel, got

    def test_a_padded_clip_equals_the_clip_alone(self):
        for blocks, left in (([0] * 3, [0] * 3), ([20] * 3, [2] * 3)):
            with self.subTest(blocks=blocks):
                encoder, mel, got = self.check_alone([31, 230, 107], blocks, left)
                bare = rp.forward(encoder, mel, blocks=blocks, left_blocks=left)      # lengths forgotten
                self.differ(got[2, :107], bare[2, :107])

    def test_both_modes_and_several_blocks_in_one_batch(self):
        *_, got = self.check_alone([230, 31, 107, 230, 200], [0, 20, 33, 7, 0], [0, 2, 1, 5, 0])
        self.assertGreater(gap(got[0], got[3]), 1e-4)

    def test_block_by_block_and_the_mask_agree(self):
        encoder, mel = tiny().model.encoder, sound(230, 2)
        lengths = [230, 107]
        views = rp.forward(encoder, mel, lengths=lengths, blocks=20, left_blocks=2)
        with_full = rp.forward(encoder, torch.cat([mel, mel[:1]]), lengths=lengths + [230], blocks=[20, 20, 0],
                               left_blocks=[2, 2, 0])
        self.same(views[0], with_full[0])
        self.same(views[1, :107], with_full[1, :107])

    def test_no_frame_is_left_without_a_key(self):
        """Padding included: what a softmax over nothing gives is up to the attention backend."""
        encoder, mel = tiny(1).model.encoder, sound(230, 2)
        real, masks = torch.nn.functional.scaled_dot_product_attention, []

        def spy(*args, attn_mask=None, **kwargs):
            masks.append(attn_mask)
            return real(*args, attn_mask=attn_mask, **kwargs)
        with mock.patch.object(rp.F, 'scaled_dot_product_attention', spy):
            for blocks in (20, [20, 0], [20, 30]):
                masks.clear()
                rp.forward(encoder, mel, lengths=[230, 31], blocks=blocks, left_blocks=2)
                given = [m for m in masks if m is not None]
                self.assertTrue(given)
                self.assertTrue(all(bool(m.any(-1).all()) for m in given))

    def test_wrong_arguments_are_refused(self):
        encoder, mel = tiny(1).model.encoder, sound(20, 2)
        for bad in ({'lengths': [20]}, {'lengths': [0, 20]}, {'lengths': [20, 21]}, {'blocks': [1, 2, 3]},
                    {'blocks': -1}, {'blocks': 5, 'left_blocks': -1}):
            with self.subTest(**bad), self.assertRaises(ValueError):
                rp.forward(encoder, mel, **bad)
        with self.assertRaisesRegex(ValueError, 'even number'):
            rp.forward(encoder, mel[:, :, :39])


class LowRank(torch.nn.Module):
    """What peft puts in the place of a Linear."""

    def __init__(self, base):
        super().__init__()
        self.base = base.requires_grad_(False)
        self.a = torch.nn.Parameter(torch.randn(2, base.in_features, dtype=base.weight.dtype))
        self.b = torch.nn.Parameter(torch.randn(base.out_features, 2, dtype=base.weight.dtype))

    def forward(self, x):
        return self.base(x) + x @ self.a.T @ self.b.T


class Training(Case):
    def test_the_weights_keep_their_names(self):
        model, plain, mel = tiny(), tiny(seed=4), sound(130)
        names = {k: v.shape for k, v in model.state_dict().items()}
        want = rp.forward(model.model.encoder, mel)
        rp.RopeEncoder(model.model)
        rp.RopeEncoder(plain.model)
        self.assertEqual({k: v.shape for k, v in model.state_dict().items()}, names)
        self.differ(plain.model.encoder(mel).last_hidden_state, want)
        plain.load_state_dict(model.state_dict())
        self.same(plain.model.encoder(mel).last_hidden_state, want, 1e-12)

    def test_gradients_reach_every_part_of_the_attention(self):
        torch.set_grad_enabled(True)
        for blocks in (0, 20, [0, 20]):
            model = tiny()
            rp.forward(model.model.encoder, sound(90, 2), lengths=[90, 50], blocks=blocks)[0].square().sum().backward()
            for layer in model.model.encoder.layers:
                for name in ('q_proj', 'k_proj', 'v_proj', 'out_proj'):
                    self.assertGreater(float(getattr(layer.self_attn, name).weight.grad.abs().max()), 0, name)

    def test_lora_on_the_six_linears(self):
        torch.set_grad_enabled(True)
        encoder = tiny().model.encoder
        added = []
        for layer in encoder.layers:
            for name in ('q_proj', 'k_proj', 'v_proj', 'out_proj', 'fc1', 'fc2'):
                owner = layer if name.startswith('fc') else layer.self_attn
                added.append(LowRank(getattr(owner, name)))
                setattr(owner, name, added[-1])
        whole = rp.forward(encoder, sound(90), blocks=20, left_blocks=2)
        whole.square().sum().backward()
        for lora in added:
            self.assertGreater(float(lora.a.grad.abs().max()), 0)
        with torch.no_grad():
            self.same(stream(encoder, sound(90), 20, 2)[0], whole)

    def test_checkpointing_gives_the_same_gradients(self):
        torch.set_grad_enabled(True)
        for blocks in (20, [0, 20]):
            grads, calls = [], []
            for checkpointing in (False, True):
                model = tiny().train()
                if checkpointing:
                    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={'use_reentrant': False})
                    for layer in model.model.encoder.layers:
                        stock = layer._gradient_checkpointing_func
                        layer._gradient_checkpointing_func = lambda *a, f=stock: (calls.append(1), f(*a))[1]
                rp.forward(model.model.encoder, sound(90, 2), blocks=blocks).square().sum().backward()
                grads.append(model.model.encoder.layers[0].self_attn.k_proj.weight.grad)
            self.assertEqual(len(calls), 2)
            self.same(*grads)

    def test_the_whole_model_reads_only_the_clip(self):
        model, mel = tiny(), sound(230, 2)
        ids = torch.tensor([[1, 5, 6, 7], [1, 8, 9, 4]])
        switch = rp.RopeEncoder(model.model)
        switch.set(lengths=[230, 107], blocks=[0, 20])
        got = model(input_features=mel, decoder_input_ids=ids).logits
        switch.set(blocks=20)
        self.same(got[1:], model(input_features=mel[1:, :, :214], decoder_input_ids=ids[1:]).logits)
        switch.set()
        self.differ(got[1:], model(input_features=mel[1:, :, :214], decoder_input_ids=ids[1:]).logits)
        self.same(got[:1], model(input_features=mel[:1], decoder_input_ids=ids[:1]).logits)
        switch.rope = STOCK
        self.differ(got[:1], model(input_features=mel[:1], decoder_input_ids=ids[:1]).logits)


if __name__ == '__main__':
    unittest.main()
