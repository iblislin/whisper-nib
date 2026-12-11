# Streaming partials, milestone M0 (feasibility) — implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Show that a small streaming Zipformer transducer with OUR OWN weights, trained from random initialisation on the data round 4 already has, runs through sherpa-onnx's Python `OnlineRecognizer` on a desktop CPU with RTF below 0.2 and produces partial text while the user speaks; and show the partial text, grey, in the floating label behind a setting that is off by default (issue #66, option B, milestone M0).

**Architecture:** Two independent halves. (1) Training, off-repo, on the GPU machine: icefall's `egs/librispeech/ASR/zipformer/train.py` run unmodified through a thin wrapper that swaps in a `cjkchar+bpe` tokenizer and our lhotse manifests; export with icefall's `export-onnx-streaming.py`. (2) The app: an optional `streaming_partials` module that receives the same 30 ms frames the recorder already collects, feeds them to an `OnlineRecognizer` on its own worker thread, and emits the partial text through a Qt signal to `RecIndicator`, which draws it after the waveform. The recorder's final path (frames → `transcribe()` → `resultSignal`) is not touched.

**Tech stack:** icefall (code only, Apache-2.0), k2, lhotse, PyTorch 2.5.1 + CUDA 12.4 in the existing `breeze-train:cu124` image; sherpa-onnx 2.0.4 (PyPI, Apache-2.0, cp314 wheels for linux x86_64 and win_amd64); PySide6, unittest.

**Spec:** `docs/superpowers/specs/2026-12-11-streaming-partials-design.md` (approved 2026-12-11; binding).

## Global constraints

- **No weights made by PRC companies or institutions, nor fine-tunes of them.** icefall, k2, lhotse and sherpa-onnx code is used; none of their published pretrained models is downloaded, not even for a test. Every checkpoint starts from random initialisation.
- Training data for M0 is what round 4 already has on the GPU machine: the BreezyVoice synthetic set (`synth4` manifest, the union of every synthetic round), NTUML2021 train (MIT) and Common Voice zh-TW train (CC0), the last two exactly as round 4 used them. The user's own clips (round 4's user set) are NOT used. Labels go through round 4's passes: `clean_cjk_spacing`, then `normalise_label`.
- The Windows-B eval set is never trained on; Task 2 checks the training text against its references.
- The GPU machine: GPU 1 only, containers run as the calling user (`--user uid:gid`), and GPU work starts only when GPU 1 is free and the go is given.
- The final text is unchanged: with the setting off nothing new is imported or started; with it on, the take's frames, `transcribe()` and `resultSignal` are exactly what they are today. A failure in the partials worker never reaches the recorder.
- App rules: `.claude/rules/repo-layout.md`, `.claude/rules/ui-design.md` (theme tokens only), `.claude/rules/startup-fast-paths.md` (sherpa_onnx is imported lazily, only when the setting is on). Every new source file starts with the two-line Apache-2.0 header.
- Commits: `<area>: <imperative description>` as in `git log`.

## Tasks

### Task 1: data manifests (GPU machine, no GPU)

**Files (off-repo, `stream-m0/` beside round 4's training directory):** `prep_data.py`.

- [ ] Build `data/cuts_train.jsonl.gz` (lhotse recordings + supervisions, no features) from the three sources and `data/cuts_dev.jsonl.gz` (300 Common Voice zh-TW dev clips, seed 0, as round 4's dev).
- [ ] Verify: `summary.json` lists kept / bad / too long / missing per source; bad, too long and missing are 0, and the hours match the source manifests' durations.

### Task 2: units and eval disjointness

**Files:** `prep_lang.py`, `charbpe.py`.

- [ ] `tokens.txt`: `<blk>`, `<sos/eos>`, `<unk>`, every CJK character of the training labels plus the most frequent ones of the FineWeb2 sentence pool up to 6,000 characters, then a 500-piece English SentencePiece BPE trained on the non-CJK runs.
- [ ] Verify: 0 % `<unk>` over the training labels; `icefall.utils.num_tokens` agrees with the line count (a `#` piece must not be taken for a disambiguation symbol).
- [ ] Verify: no eval reference (filler-stripped, punctuation removed) equals a training label or shares a 15-character span with one, with a control showing that a training line matches itself.

### Task 3: recipe and smoke runs (CPU)

**Files:** `train_zhtw.py` (wrapper), `run_train.sh`, `model_flags.txt`, `make_random_ckpt.py`, `export_onnx.sh`.

- [ ] Small causal Zipformer: 6 stacks of 2 layers, encoder dims 192/256, chunk sizes 16/32/64/full, left context 64/128/256/full, pruned RNN-T plus CTC (scale 0.2). Speed perturbation 0.9/1.0/1.1; on-the-fly 80-bin fbank (the GPU machine's disk is nearly full).
- [ ] Verify on CPU: the wrapper reaches `Epoch 1, batch 0, loss[...]` and a validation loss.
- [ ] Verify the export path with RANDOM weights: `export-onnx-streaming.py` writes encoder / decoder / joiner (fp32 and int8) with chunk 16 (320 ms) and left context 128, and sherpa-onnx loads them on this desktop.
- [ ] Measure the CPU RTF of that graph over 10 eval clips at 1 and 2 threads, fp32 and int8 (the encoder cost does not depend on the weights).

### Task 4: app prototype (worktree branch `stream-m0`)

**Files:** `src/whisperwriter/streaming_partials.py` (new), `src/whisperwriter/config_models.py`, `src/whisperwriter/result_thread.py`, `src/whisperwriter/ui/rec_indicator.py`, `src/whisperwriter/main.py`, `tests/test_streaming_partials.py` (new).

- [ ] `misc.streaming_partials: bool = False`, `apply='live'`, portable; shown only when the `streaming_partials` capability is present (sherpa_onnx importable AND a complete model folder `<models dir>/streaming-partials/` holding `tokens.txt` and one `encoder-*.onnx`, `decoder-*.onnx`, `joiner-*.onnx`); hidden otherwise.
- [ ] `PartialsWorker`: a daemon thread fed int16 frames through a queue; converts to float, `accept_waveform`, decodes what is ready, emits the text only when it changed; drops the stream when the take ends. Exceptions are logged once and switch the worker off for the rest of the take.
- [ ] `ResultThread` and `ContinuousRecorder`: when the setting is on and a worker could be built, every frame the take keeps is also put on the worker's queue (one `put_nowait`, nothing else on the recording loop); `partialSignal(str)` added beside `levelSignal`.
- [ ] `RecIndicator.set_partial(take, text)` (a partial of an older take's id is ignored): while recording, the last characters of the partial are drawn after the waveform in a muted colour (the label's text colour at reduced opacity, a theme token); the label widens, never grows taller; any other state clears it.
- [ ] Unit tests with a fake recognizer (no sherpa_onnx needed): frames reach the recognizer in order; unchanged text is not re-emitted; the take's audio passed to `transcribe()` is identical with the setting on and off; a recognizer that raises does not end the take; the setting is hidden without the capability; the label draws and clears the partial.
- [ ] Verify: the whole suite through `tools/run_tests_parallel.py`, summary line pasted.

### Task 5: GPU training (after the go)

- [ ] Launch (container on GPU 1, as the calling user) `run_train.sh` for 30 epochs at max-duration 800 with fp16; record peak memory from the log's `Maximum memory allocated`.
- [ ] Export the averaged model (epoch 30, avg 10) with `export_onnx.sh`.

### Task 6: evaluation on this desktop's CPU

**Files:** `stream_eval.py` (scratch).

- [ ] Over the 50 Windows-B clips: feed 30 ms pieces, decode what is ready after each; report partial CER at end of utterance (scored like `r4n-score.py`: fillers stripped from both sides), decode-only RTF, first-partial lag after speech onset, and the number of partial updates.
- [ ] Load the model into the app prototype and watch the grey text while dictating.

## Done when

Grey partial text appears in the floating label on this desktop with the setting on, from a model we trained ourselves, and the measured CPU RTF is below 0.2 (spec, M0 row).
