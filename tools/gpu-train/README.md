# tools/gpu-train

Scripts that were run on a remote multi-GPU machine to train the r3.2 model (see
`docs/models/breeze-turbo-r32.md`) and its round-4 successor. They need GPU libraries (torch,
transformers, peft, ...) and are not exercised by the application's test suite; `python -m
py_compile` plus the CPU tests of the resume machinery (see "Checks") are the checks done in this
repository.

| File | Role |
|---|---|
| `Dockerfile` | the training container `breeze-train:cu124` in which every pipeline here runs; its head says which driver libraries have to be beside it |
| `build_train_mix_r31.py` | builds the training mix (round 3.2 used it unchanged); imports the two label helpers below |
| `build_train_mix_r4.py` | round-4 copy of the above plus an opt-in extra manifest |
| `train_lora_r32.py` | LoRA training (single GPU or `torchrun` DDP); any Whisper base via `--base-model` (turbo, large-v3, Breeze: nothing assumes a layer count or mel size) |
| `resumable_train.py` | the step loop, full-state checkpoints, `--resume`, `progress.json` (imported by `train_lora_r32.py`; see "Checkpoints and resuming") |
| `ctc_aux.py` | the CTC auxiliary loss of #91 (`--ctc-weight`): the character set, `tolerant_ctc_loss`, the loss combination, and the export guard; needs only torch. Imported by `train_lora_r32.py` and `merge_adapter.py`; see "CTC auxiliary loss" |
| `best_dev.py` | `--keep-best-dev`: the keeper of the lowest-dev-loss adapter (`<checkpoint-dir>/best-dev/`); standard library only. See "Regularisation and the best-dev checkpoint" |
| `spec_augment.py` | `--spec-augment`: SpecAugment on the log-mel input of the training batches; needs only torch |
| `distill.py` | `--distill-teacher` / `--distill-weight`: online logit distillation from a frozen teacher (#111). See "Online distillation and r6" |
| `build_train_mix_r6.py` | the r6 mix: the teacher's public rows, the Common Voice 25 clips two teachers agree on, and the user's clips, without any row that touches an evaluation set by clip, sentence, speaker or decoded audio |
| `pipeline_r6.sh`, `launch_r6.sh` | r6 (#111): the mix and its gates, arm A (recipe and data), arm B (A + distillation), smoke runs; GPU 1 only |
| `test_distill.py`, `test_build_train_mix_r6.py` | CPU tests of the two above (the trainer wiring is in `test_train_main_cpu.py`) |
| `noise_mix.py` | `--noise-pool`: background noise mixed into training rows at a seeded SNR, and the empty-label non-speech rows (#177 r7) |
| `build_train_mix_r7.py`, `verify_nonspeech_r7.py` | the r7 mixes from r6's (minus the NTUML rows that share a text with NTUML300; r7 adds non-speech rows) and the gate on their empty rows |
| `pipeline_r7.sh`, `launch_r7.sh` | r7 (#177): the mixes and their gates, arm r7-noaug (r6's recipe), arm r7 (+ noise) and r7.1 (r7 with the licence-clean pool), smoke runs; GPU 1 only |
| `test_noise_mix.py`, `test_build_train_mix_r7.py` | CPU tests of the above (the trainer wiring is in `test_train_main_cpu.py`) |
| `short_window.py` | `--short-window-share`: a share of the micro-batches is computed on encoder windows cut to each clip's length plus a margin instead of 30 s (#145). Imported by `train_lora_r32.py`; see "Short encoder windows" |
| `short_window_eval.py` | decodes evaluation sets with the encoder window really cut (`audio_ctx`) at several margins and floors, times the encoder, and counts the non-speech clips with output |
| `wcpp_window_decode.cpp` | decodes clips with whisper.cpp and the program's settings, each with its own `audio_ctx`; what decides about a model (#145) |
| `build_joined_rows.py`, `test_build_joined_rows.py` | rows of 15 to 29 s joined from the short clips of a finished mix, one speaker per row, checked by audio hash against the held-out sets (#145); its CPU tests |
| `splice_rows.py` | a re-spoken correction in the original recording in place of the wrong span, as an extra row that is marked and can be left out again; refuses doubtful cases with a reason (#243). No model is trained with it yet. Method and plan: `docs/research/splice-redictation.md`; tests: `tests/test_splice_rows.py` |
| `check_eval_against_mix.py` | before a measurement: counts the clips of an evaluation list that a training mix already holds, by clip id and by sentence, also inside a longer row (the name of a public split proves nothing) (#261); `text_overlap.py` has the rule; tests: `tests/test_check_eval_against_mix.py` |
| `pipeline_r8.sh`, `launch_r8.sh` | the short-window runs (#145) on r7.1's data and recipe: `probe` and `control` from r7.1's weights, `full` from the base model, `mix-joined` and `probe2` with the joined rows; GPU 1 only, under the shared `gpu1.lock` |
| `test_short_window.py` | CPU tests of the above: a clip in a mixed batch gets the states and logits it gets when it is cut alone (the trainer wiring is in `test_train_main_cpu.py`) |
| `lecture_case.py`, `row_prompts.py`, `build_dev_r81.py`, `verify_items_r81.py`, `pipeline_r81.sh`, `launch_r81.sh` | r8.1 (#293): true capitals in the lecture labels, the prompt of every use of every row in a side file, the dev set with English and long rows, the gate on the decoder examples, and the round itself; see "Prompts that can help" |
| `list_weight.py`, `list_weight_round.py`, `test_list_weight.py` | research (#293), no training: a decoder that trusts the word list of its prompt a little less, by a bias on the self-attention or by guidance, with whisper.cpp's beam search copied step by step; whole sets through it, for `score_round.py`; its CPU tests |
| `list_words.py`, `one_form.py`, `more_rows.py`, `leave_out.py` | r8.1 (#293), called by `pipeline_r81.sh`: which words a person would put into a word list; one spelling in labels, lists and texts (臺, BERT) and the labels that were written wrong; the clips with a said term more often; the rows with a judged sentence out |
| `probe_prompts.py`, `pipeline_probes.sh`, `launch_probes.sh`, `run_probes.sh`, `night_probes.sh`, `probe_watch.py` | two probes from r7.1 (#292) that differ from an older run in the prompts only, and the night that runs them with nobody awake: it first asks that the older run's own steps come out again |
| `data_sense.py`, `data_sense_r81.json` | the gate of `.claude/rules/training-data-sense.md`: counts from the finished list in what share of the uses a prompt helps, and fails when a number is outside the limits, which are written before the list is built |
| `test_r81.py` | CPU tests of the four lines above, with a dry run of the trainer on a tiny model |
| `merge_adapter.py` | the merge step of `merge_and_convert.sh`: LoRA into the base model, saved as plain Hugging Face weights, never with a CTC head; `--best-dev` merges the best-dev adapter |
| `lora_rank_use.py` | run by `merge_and_convert.sh` after every merge (#293): how many of the LoRA's directions hold 90 % of the change, and a WARNING at 80 % of the rank or more in any part of the model; never stops a merge; `--json` for the record of the round |
| `score_round.py`, `to_ggml.sh` | every number of a round from finished texts, in one JSON file (see "Scoring a round"); merged weights to a ggml file with the two programs that made r7.1's and r8's. Tests: `tests/test_score_round.py` |
| `decode_round.py`, `launch_decode.sh` | the texts that `score_round.py` reads: every set and every model from one job file, under `gpu1.lock` (see "Decoding a round"). Tests: `tests/test_decode_round.py` |
| `private_file.py` | both write texts through it: mode 600 also when the file was there before, and a symbolic link is never followed. Tests: `tests/test_private_file.py` |
| `test_resumable_train.py`, `test_train_main_cpu.py` | CPU tests of the above, including the "resumed run equals uninterrupted run" proof (see "Checks") |
| `test_ctc_aux.py`, `test_ctc_export.py` | CPU tests of the CTC loss (against stock `ctc_loss` and brute-force path enumeration), the gradients, and the export |
| `test_best_dev.py`, `test_spec_augment.py`, `test_merge_best_dev.py` | CPU tests of the best-dev keeper, SpecAugment, and merging from best-dev (including `merge_and_convert.sh` with stubbed tools) |
| `merge_and_convert.sh` | merges the LoRA into the base model (`merge_adapter.py`) and converts it to CTranslate2; `--best-dev` takes the adapter from a run's best-dev |
| `pipeline_r4.sh`, `launch_r4.sh` | the round-4 pipeline and its container launcher; the training directory on the GPU machine is `$GPU_TRAIN_DIR`, else `~/gpu-train` |
| `clean_labels.py` | removes whitespace between two CJK characters in a label; `--selftest`, `--check-jsonl` |
| `label_norm_r31.py` | label normalisation (`！` to `。`, U+FFFD removal, collapsing runs of marks) plus its gate; `--selftest`, `--check-jsonl` |
| `deadline_util.py` | `parse_deadline()`: ISO-8601 deadline that must carry a UTC offset (a naive string is refused) |
| `build_colab_notebook.py` | generates `notebooks/train_lora_colab.ipynb` (#74); the cell texts live in this file, `--check` fails when the committed notebook is stale. Guide: `docs/colab-training.md` |
| `colab_helpers.py` | everything the notebook decides without a GPU: paths on Colab / Kaggle / local, GPU check, the base (the newest recommended round, looked up and digest-checked by the training skill's `newest_round.py`, pinned per run), the mix, trainer and merge command lines (the training skill's local route), the comparison with the base round, resume status, progress, install text. It calls the skill's scripts and has no copy of their logic. Standard library only; tested by `tests/test_colab_helpers.py` |
| `fetch_ntuml_subset.py` | downloads the 3,000 NTUML2021 clips of the r3.2 mix from their original location, one parquet shard at a time (the project does not redistribute NTUML2021) |
| `pcm16.py` | the 16-bit samples of any sound file: a float or double file is scaled and clipped as the app does it (read as int16 by soundfile alone it is silence), integer files are read as they are. Used by `fetch_ntuml_subset.py`, `package_dataset.py` and `build_train_mix_r6.py`; copy it with them. `tools/decontam_check.py` has its own copy of the lines; tests: `tests/test_float_clips.py` |
| `build_train_mix_real.py` | the REAL-speech mix for models trained from 2026-12-12 on: the real rows of round 3.2 / round 4 (NTUML2021 sample, Common Voice train, optional user clips), same sampling and order, no synthetic speech (BreezyVoice speech is excluded: its generator contains CosyVoice weights, see `docs/train-data-licences.md`). `build_train_mix_r31.py` / `build_train_mix_r4.py` stay as the record of how r3.2, r4 and r5t were made |
| `skill/whisper-personal-training/` | the agent skill the app ships on its 修正 page (#68): a user's own coding agent checks the user's labels and GPU, asks where to train, and runs these scripts from the release's source with the user's clips (`SKILL.md`, standard-library `scripts/`, `references/`). Packaged whole like the server setup skill; its tests are `tests/test_training_*.py` and `tests/test_correction_training_skill.py` |
| `package_dataset.py` | writes the PUBLIC data (Common Voice zh-TW only, CC0) as a Hugging Face dataset folder with card, checksums and counts; never uploads. Licences and hosting plan: `docs/train-data-licences.md` |
| `example_hotwords.txt`, `example_terms.txt` | neutral placeholder vocabulary for the notebook (the vocabulary files section below) |
| `cv_extra.py` | the extra Common Voice zh-TW data of the real-speech recipe: the dev clips beyond the 300 loss-logging ones, and the unvalidated "other" clips kept after a CPU/GPU read-back check with a stock Whisper model (clips of CV-test speakers and test sentences are excluded from both). Steps `select`, `decode`, `score`, `report`, `finalize`, `manifests`; numbers and method in `docs/train-data-licences.md`; tested by `tests/test_cv_extra.py` |
| `test_data_scripts.py`, `test_notebook_rehearsal.py` | tests of the data scripts above (including that the real mix equals the real rows of `build_train_mix_r4.py`), and a rehearsal that EXECUTES the notebook's cells against fakes (see "Checks") |

The helpers are imported by file location (`sys.path` is set to the script's own directory), so
keep them next to the scripts that use them.

## Vocabulary files (not in the repository)

`train_lora_r32.py` builds the `<|startofprev|>` prompts from two plain-text files that hold the
maintainer's personal vocabulary. They are deliberately not committed. Supply your own:

| Option / environment variable | Format |
|---|---|
| `--hotwords-file` / `WW_HOTWORDS_FILE` | UTF-8, the hotwords string exactly as you pass it to the program's `hotwords` setting: terms separated by commas, normally one line (newlines are read as spaces; surrounding whitespace is stripped). 25 % of the prompted rows use this string verbatim, in file order. |
| `--terms-file` / `WW_TERMS_FILE` | UTF-8, one term per line. Blank lines and lines starting with `#` are ignored. Together with the terms from the hotwords file this is the vocabulary that the other prompted rows sample 5 to 60 terms from. Duplicates are dropped. |

Example (any terms will do; these are placeholders):

```
# hotwords file: one comma-separated line
Docker, Kubernetes, GitLab, Kafka

# terms file: one per line
# infrastructure
Harbor
Prometheus
```

If neither the option nor the environment variable is given, or the file does not exist,
`train_lora_r32.py` stops at startup with an error that names the missing option.
`pipeline_r4.sh` passes `/work/train/r32_live_hotwords.txt` and `/work/train/r32_terms.txt`, that is,
the container mount of the training directory; place your two files there under those names when
using the pipeline.

## Checkpoints and resuming

A run that dies (disk full, preemption, a Colab disconnect) is continued by starting **the same
command again**: `train_lora_r32.py` defaults to `--resume auto`, and `pipeline_r5t.sh` passes it
explicitly. A continued run is equivalent to one that was never interrupted: same batches in the
same order, same dropout noise, same loss at every step.

Options of `train_lora_r32.py`:

| Option | Meaning |
|---|---|
| `--checkpoint-dir DIR` | where checkpoints and `progress.json` go; default `<models-dir>/<run-name>/checkpoints`. On Colab point it at a folder on the mounted Google Drive |
| `--resume auto` (default) | continue from the latest complete checkpoint in `--checkpoint-dir`, or start at step 0 when there is none |
| `--resume PATH` | continue from that `ckpt-<step>` directory |
| `--resume none` | start at step 0; **refused** when `--checkpoint-dir` already holds checkpoints (two runs would be mixed). Use a new `--run-name` / `--checkpoint-dir` |
| `--keep-checkpoints N` | keep the newest N periodic checkpoints (default 2); the final one is always kept |
| `--checkpoint-every N` | periodic checkpoint cadence in steps (existing option; `pipeline_r5t.sh` uses 250) |

`--max-steps`, `--deadline-epoch`, `--checkpoint-every`, `--dev-loss-every` and paths may differ
on a resume (extend or shorten a run freely). **Refused with exit code 3, naming each difference
in the log (`RESUME REFUSED: ...`):** a different `--base-model`, model architecture (encoder and
decoder layers, mel bins, width, vocabulary), the training manifests' content (sha256), the two
vocabulary files' content, `--lora-r/--lora-alpha/--lora-dropout`, `--lr`, `--batch-size`,
`--grad-accum`, `--warmup-steps`, `--seed`, `--timestamp-fraction`, `--prompt-fraction`, the CTC
loss (`--ctc-weight`, `--ctc-targets`, the character set), an explicit `--weight-decay`, the
`--lr-decay` kind **and `--max-steps`** (the decay curve depends on it), the `--spec-augment`
settings (each of these only when the option is on; see "Regularisation and the best-dev
checkpoint"), or the world size (number of GPUs). Resuming on a machine with a different GPU
count therefore needs a new run.

Layout of `--checkpoint-dir`:

```
progress.json            current state for a notebook or a person to read (see below)
ckpt-<step>/             one directory per checkpoint; it exists only when complete
  meta.json              format_version, step, reason ("periodic" | "final"), saved_at, epoch,
                         batches_in_epoch, args, fingerprint (what a resume is compared on)
  trainer_state.pt       optimizer, LR scheduler, GradScaler, step, epoch, batches_in_epoch
                         (and `ctc_head`, the CTC head's weights, when `--ctc-weight` > 0)
  rng-rank<R>.pt         python, numpy, torch and CUDA RNG states of rank R
  adapter/               the LoRA adapter + processor; evaluate or merge it like final/
```

* **Atomic.** A checkpoint is written to `ckpt-<step>.tmp`, every file is fsync'ed, then the
  directory is renamed. A crash in the middle (the disk-full case) leaves only a `.tmp` directory,
  which is ignored and removed at the next start. Room is made first: before writing a periodic
  checkpoint the older ones are pruned down to `--keep-checkpoints - 1`. A periodic checkpoint
  that fails to write is logged (`WARNING: checkpoint at step N FAILED`), its partial directory is
  removed and training continues; a failing final checkpoint stops the run.
* **Size.** About the adapter (r32 on large-v3: a few hundred MB in fp32) plus twice that for
  AdamW's two moments: plan for roughly 1 to 1.5 GB per checkpoint, times `--keep-checkpoints + 1`.
  On Google Drive's free 15 GB that is fine; a Drive that is nearly full is the thing to check
  first when a checkpoint warning appears.
* **Data order.** The training sampler is a pure function of (seed, epoch, rank), so
  "epoch + batches consumed" is the whole data position. This replaces the earlier
  `DataLoader(shuffle=True)` on the global torch RNG, so the batch order of a new run differs
  from the order the rounds up to r5t had (the recipe is unchanged; the shuffle is another draw).
* **Single host.** Under `torchrun` every rank writes its own RNG file and rank 0 writes the rest.
  All ranks must be on one machine (they share the directory).
* **Trust.** `trainer_state.pt` and `rng-rank*.pt` are Python pickles (they hold numpy arrays and
  optimizer state): resume only from checkpoints your own runs wrote.

`progress.json` is replaced atomically after every step, so a notebook cell can poll it:

```json
{"state": "running", "step": 640, "max_steps": 1793, "epoch": 1, "loss": 1.2345, "lr": 0.0001,
 "elapsed_s": 5120.4, "eta_s": 9210.0, "resumed_from_step": 500,
 "last_checkpoint": {"step": 500, "path": ".../ckpt-500", "time": "2026-12-12T03:10:00+0800"},
 "updated": "2026-12-12T03:41:12+0800"}
```

`state` is `running` or `finished` (then also `stop_reason`: `max_steps` or `deadline`). `eta_s`
counts from the current process's steps only. The step lines in the training log are unchanged
(`step=N/M loss=... lr=...`, plus `epoch` and `batch_in_epoch`); with the CTC loss on they also carry
the two parts (see "CTC auxiliary loss").

`pipeline_r5t.sh` (the newest pipeline; the older round scripts are untouched and simply get
the trainer's new default): launching it again after a crash resumes automatically, **reuses the
mix** the first launch wrote instead of rebuilding it (the gates still run), and logs
`RESUME: ...` in `r5t-pipeline.log`. To start over, rename the run's `checkpoints` directory. A
`--trial` is never resumed (its previous checkpoints are moved aside). `--checkpoint-dir` is
accepted by the pipeline too.

The three files `train_lora_r32.py`, `resumable_train.py` and `deadline_util.py` must sit in the
same directory on the training machine (copy `resumable_train.py` to `$GPU_TRAIN_DIR/train/` next
to the others). Since #91 the same goes for `ctc_aux.py` (imported by `train_lora_r32.py` even when
the CTC loss is off) and, next to `merge_and_convert.sh`, for `merge_adapter.py`.

## CTC auxiliary loss (`--ctc-weight`, #91)

A character-level CTC loss on the Whisper encoder, next to the usual cross-entropy, so that the encoder
learns features that follow the sound more closely (fewer hallucinations and dropped words). The
decoder and the exported architecture do not change.

| Option | Meaning |
|---|---|
| `--ctc-weight W` | total loss = (1 − W)·CE + W·CTC. Default **0 = off**: the run is bit-for-bit what it was without the option (no head, no extra state, no extra log fields). 0.1 to 0.3 is the range to try |
| `--ctc-targets chars` | what CTC spells; `chars` is the only value in phase 1. The character set is built from the training texts: CJK characters, ASCII letters (folded to lower case), ASCII digits and punctuation; spaces, other symbols and emoji are not spelled. Id 0 is the blank. Characters that occur only in the dev set are skipped there |
| `--ctc-norm {target,frames}` | how the CTC loss is normalised. `target` (default, what every CTC run before 2026-12-14 used) = `F.ctc_loss(reduction="mean")`: each utterance's summed NLL divided by its **text length**, then the batch mean. A fresh head on 1500 frames starts around **1700**, so even at weight 0.1 it is ~100x the CE: the first v3t2 run's CE rose from 0.9 to 4.8 within 7 steps when that term collapsed and never recovered. `frames` = each utterance's summed NLL divided by the number of **input frames**, then the batch mean. The input lengths given to `ctc_loss` are the full padded window (1500 frames; the padding is trained as blank), so the divisor is 1500 for every utterance, not the share that holds speech. A fresh head starts around ln(classes), about 8 |
| `--ctc-warmup-steps N` | the CTC weight ramps linearly from 0 to `--ctc-weight` over the first N optimizer steps: step k uses `weight * min(1, k / N)`, like the LR warmup. Default 0 = the full weight from step 1. A pure function of the step counter in the checkpoint, so a resume continues the ramp. The dev loss always uses the full weight (compare `dev_ce`) |

* **The head** is one Linear layer from the encoder output (`d_model`) to the character set plus blank
  (about 1500 frames for a 30 s window; the padding after the speech is blank). It is kept outside the
  Whisper module, trained by the same optimizer, and saved in `trainer_state.pt` of each checkpoint
  (`ctc_head`), so `--resume` restores it, bit-identically like everything else. It is **not** in
  `adapter/` and not in `final/`.
* **`tolerant_ctc_loss(log_probs, targets_with_sets, input_lengths, ...)`** in `ctc_aux.py` is
  alternative-label CTC: a target position may be a SET of acceptable symbols; each multi-symbol set
  becomes a virtual class whose log probability is the `logsumexp` of its members' at every frame,
  then the stock `torch.nn.functional.ctc_loss` runs. Phase 1 gives every position one symbol (so the
  result is the stock loss); the later phonetic targets use the same function. At a set position
  each frame may pick any member, and two neighbouring positions need a blank between them only when
  their sets are equal.
* **Logging.** Step lines read `step=N/M loss=<total> ce=<CE> ctc=<CTC> lr=...`; `progress.json`
  gets `ce_loss` and `ctc_loss` next to `loss`; the dev lines read `DEV_LOSS dev_loss=<total>
  dev_ce=<CE> dev_ctc=<CTC>` (and the same for `FINAL_DEV_LOSS`). Compare runs with and without CTC
  on `ce` / `dev_ce`, not on the total.
* **Resume.** The weight, the target kind and the character set (a digest) are part of what a resume is
  compared on, so a checkpoint made with CTC cannot be continued without it (or with another weight),
  and the reverse. A run without CTC keeps the fingerprint it always had, so its old checkpoints still
  resume.
* **Export.** `merge_adapter.py` merges the adapter into the base model, drops any `ctc_head.*` tensor,
  and refuses to save unless the key set equals the base model's: the merged model, its CTranslate2
  conversion and the ggml file are the plain Whisper architecture.
* **DDP.** The head is outside `DistributedDataParallel`, so its gradients are averaged across ranks by a
  hook. That path is not exercised by any test here (no multi-GPU run).

## Regularisation and the best-dev checkpoint (the v3t2 recipe)

v3t's dev loss fell to 0.1895 at step 1750 of 5,124 and rose to about 0.20 afterwards while the train
loss kept falling, and only the last checkpoints were kept. These options are the answer (maintainer
decision, #87 / #74 / #91). **Every one of them defaults to off, and a run without them is
bit-for-bit what it was before** (same weights, same log lines, same checkpoints; the tests pin this).

| Option | Meaning |
|---|---|
| `--keep-best-dev` | after every dev-loss evaluation (every `--dev-loss-every` steps, plus the one at the stop point), when it is the lowest so far, save the adapter to `<checkpoint-dir>/best-dev/` together with `best.json` (`step`, `metric`, `value`, `saved_at`, and the other dev numbers). With `--ctc-weight` > 0 it also writes `ctc_head.pt` and compares the dev **CE** (`dev_ce`), not the weighted total, because the CTC term keeps falling after the decoder has started to overfit. Needs `--dev-manifest`. Only a strictly lower value replaces it |
| `--weight-decay W` | AdamW weight decay on the LoRA parameters (and the CTC head). **Absent = torch's AdamW default, 0.01**, which is what every run before the option trained with, so `--weight-decay 0.01` is bit-identical to leaving it out; `0` switches the decay off |
| `--lr-decay {none,linear,cosine}` | the LR after the warmup. `none` (default) holds it constant, as before. `linear` / `cosine` decay it to ~0 at `--max-steps`: the factor of optimizer step k is `min(1, k/warmup) * f(p)`, `p = max(0, k-1-warmup) / (max_steps - warmup)`, so the step after the warmup runs at the full lr and the last step at `1/(max_steps-warmup)` of it (linear). One curve over the whole run, a function of the step counter that is saved in the checkpoint: **a resume continues the curve, it does not restart it**. Because the curve depends on `--max-steps`, a decay run cannot be resumed with another `--max-steps` |
| `--spec-augment` | SpecAugment on the log-mel features of the **training** batches only (never the dev loss): per sample, `--num-freq-masks` bands of up to `--freq-mask-param` mel bins and `--num-time-masks` bands of up to `--time-mask-param` frames are set to 0 (Hugging Face's own Whisper SpecAugment fills with 0 too). Defaults when only the switch is given: 15 / 2 / 50 / 2 (of 128 mel bins and 10 ms frames), a deliberately mild setting. Time bands are drawn inside the clip's real frames, not in the 30 s padding, and the mask options without `--spec-augment` are an error rather than a silent no-op. The masks come from the global torch RNG, seeded by `--seed` and restored by `--resume`, so a resumed run draws the masks the uninterrupted run would |
| `--max-grad-norm G` | clip the global gradient norm to G after the GradScaler has unscaled the gradients (so the limit is on the true gradient; a step with inf/NaN gradients is still skipped by the scaler). The step line then also shows `gnorm=<norm before clipping>`. Default: **no clipping** (the trainer never clipped before this option). Note AdamW is largely scale-invariant, so clipping mostly tames single spikes |
| `--stop-at-step N` | stop with a final checkpoint after N steps WITHOUT changing `--max-steps` (which fixes the LR curve): a pilot sees the real run's first N steps at the real run's learning rates. The same command without it continues. Not part of what a resume is compared on |

* **Best-dev and resume.** `best-dev/` is replaced atomically (written to `best-dev.tmp`, the old one moved to
  `best-dev.old`, then swapped; a crash between the renames is repaired at the next start). A resumed run
  reads `best.json` back, so it neither forgets an earlier best nor overwrites it with a worse one. A fresh
  run (no checkpoint to resume from) ignores an old `best-dev/` and replaces it at its first evaluation. A
  failing write (disk full) is logged as `WARNING: best-dev save at step N FAILED` and training goes on.
* **Merging it.** `bash merge_and_convert.sh --best-dev <checkpoint-dir> <merged_hf_dir> <ct2_dir> [base]`
  or `python3 merge_adapter.py --best-dev <checkpoint-dir> <merged_hf_dir> [base]` merge `best-dev/` of that
  checkpoint directory; without the flag the first argument is an adapter directory as before. `--best-dev`
  on a directory without `best-dev/` is an error, never a silent fallback to another adapter.
* **Which dev loss.** With `--dev-manifest` of 300 clips the dev loss is a noisy, optimistic number (its
  speakers overlap the training speakers). Treat the best-dev adapter as a candidate, not a verdict:
  judge it by CER on the evaluation sets (#87) next to the last-step adapter.
* **What a resume is compared on** (added to the fingerprint only when the option is on, so old checkpoints
  still resume): the explicit `--weight-decay`, `--lr-decay` kind and `--max-steps`, the `--spec-augment`
  settings, `--max-grad-norm`, and (inside the CTC entry) a non-default `--ctc-norm` and `--ctc-warmup-steps`. `--keep-best-dev` is not part of it (it selects, it does not change training).

## Online distillation and r6 (#111)

| Option | Meaning |
|---|---|
| `--distill-teacher DIR` | a merged plain Whisper model (`merge_adapter.py`'s output) with the student's vocabulary, mel bins and window; anything else is refused at start. The decoder depth may differ, that is the point (32 layers teach 4) |
| `--distill-weight W` | total loss = the ordinary loss (CE, or CE and CTC, **unchanged**) + W · KD. Default **0 = off**: the teacher is not even loaded and the run is bit-for-bit the one without these options |
| `--distill-temperature T` | KD = T² · mean of KL(teacher‖student) over the positions with a label, both logits divided by T before the softmax. Positions without a label (padding, and the `<\|startofprev\|>` prompt) count for nothing, exactly as in the CE |
| `--distill-teacher-input {clean,augmented}` | with `--spec-augment`: the teacher hears the batch before masking (default), or the student's own masked features |

* The teacher runs under `no_grad` in eval mode on every training batch, outside the LoRA model, the
  optimizer and every checkpoint; its outputs live for one batch and nothing is cached on disk. It draws
  no random numbers, so both arms see the same batches, masks and dropout.
* Step lines gain `kd=<KD>`. The dev loss has no distillation term: `dev_ce`, and therefore best-dev, means
  the same in both arms.
* The teacher's weights (a digest, not the path), W, T and the teacher's input are part of what a resume is
  compared on.

`launch_r6.sh` runs the two arms. They differ only in the options above:

```
export GPU_TRAIN_DIR=...                 # train/, data/, eval/, models/, logs/, private-r6/
bash train/r6/launch_r6.sh mix           # one mix for both arms, its overlap checks and label gates
bash train/r6/launch_r6.sh a             # arm A, detached; the same command again resumes it
bash train/r6/launch_r6.sh b             # arm B, after arm A (GPU 1 holds one run)
```

`build_train_mix_r6.py` drops every public row that touches the **full** Common Voice test split, another
evaluation set or the dev clips, checks the finished mix again, and refuses to write it unless each check
first finds a row planted from the held-out data. `--extra-user-dir DIR --mix NAME` on the `mix` step makes
another mix with one more user set appended; no other row changes.

## Background noise and r7 (#177)

| Option | Meaning |
|---|---|
| `--noise-pool MANIFEST` | a noise pool (`tools/r7_noise_pool.py`'s output: 16 kHz clips with `file`, `sha256`, `dur_s`). Off by default: nothing is mixed and the fingerprint is the one a run without it always had |
| `--noise-prob P` | share of (row, pass) that gets noise (default 0.5) |
| `--noise-snr-min`, `--noise-snr-max` | the SNR in dB, drawn uniformly in dB (default 0 and 30) |

* Mixed in `WhisperASRDataset.__getitem__` after the resample and before the log-mel, so SpecAugment still
  runs on top. Speech level = RMS of the whole clip; the noise clip is looped from a random offset; a mix
  that would peak above 0.99 is scaled down as a whole (never clipped).
* Every random number is an md5 of (seed, row index and audio path, pass, field): a resume mixes exactly
  what the uninterrupted run would have, and the user's four copies of a clip get four different noises.
* A row whose text is empty (a non-speech row) is never mixed; the dev set is never mixed.
* The previous-text prompt never comes from an empty row (`pick_prev_index`); a mix without empty rows
  picks exactly what it always picked.
* The pool's manifest digest, its size, P and the SNR range are part of what a resume is compared on.

```
bash train/r7/launch_r7.sh mix-noaug     # r6's mix minus the NTUML rows listed in r7-drop-ntuml.sha, r6's gates
bash train/r7/launch_r7.sh mix-r7        # the same + 2,300 empty-text non-speech rows from data/noise-pool-r7
bash train/r7/launch_r7.sh noaug         # arm r7-noaug, detached; the same command again resumes it
bash train/r7/launch_r7.sh r7            # arm r7 (+ noise), after r7-noaug (GPU 1 holds one run)
bash train/r71/launch_r7.sh mix-r71      # r7.1: r7's mix with data/noise-pool-r7.1 (only PD/CC0/CC-BY clips)
bash train/r71/launch_r7.sh r71          # run r7.1: r7 exactly, with that pool for the mixing too
```

r7.1 runs from a copy of this directory (`train/r71`), so r7's own copy is never touched; the pipeline
takes its helper scripts from the directory it was started from.

## Short encoder windows (#145)

`--short-window-share P` computes a share P of the micro-batches on short encoder windows (default 0 = off:
the run and its fingerprint are what they were). In a short micro-batch every clip has its own window, its
length plus a drawn margin (U(0, 5) s for 3 clips in 4, up to the full 30 s for the 4th), and gets exactly
the encoder states it gets when the input is cut to that window (`audio_ctx` in whisper.cpp). The position
table is not changed: a window uses its first rows. The CTC term keeps the weight it has on 30 s. With
`--dev-manifest` the dev loss is also computed on short windows (`dev_ce_short`: clip + 2 s, at least 5 s) and
`--keep-best-dev` compares the mean of both. Not together with `--distill-weight`. Results:
`docs/research/short-window-training.md`.

**Judge a model with the engine that ships.** The first probe (2026-12-23) left out text on long inputs. On the
same 43 clips the greedy PyTorch decode counted 51 missing units, whisper.cpp with beam 5 and timestamps 222:
there an early end timestamp ends the clip. Neither the dev loss nor the short evaluation sets showed it.

```
bash r8-shortwin/repo/tools/gpu-train/launch_r8.sh probe --smoke 4   # below $GPU_TRAIN_DIR
bash r8-shortwin/repo/tools/gpu-train/launch_r8.sh probe             # detached; the same command resumes it
```

## Prompts that can help (r8.1, #292, #293)

Up to r8 the trainer drew the prompt from the row's path: the text before was always another row's, and 48 of
789,791 listed words were spoken. Both taught the model not to look. With `--row-prompts FILE` the trainer draws
nothing: `row_prompts.py` has written, once, what stands in the prompt of every use (row and pass) and whether
that use has time stamps. The file holds the exact token ids; half of the prompts begin with a space, as
faster-whisper's do, half without, as whisper.cpp's. `--dev-row-prompts` is the same for the dev set, whose rows may name a `part`:
the log then shows `dev_ce_<part>`. A row with `segments` (`build_joined_rows.py --seams`) gets a pair of time
stamps for each clip. Without `--row-prompts` all of this is off and r8's list gives r8's tokens
(`verify_items_r81.py --same-as OLD_TRAINER`).

`data_sense.py` then asks whether the list teaches something sensible: is a listed word said, did the text really
come before, has the user's fourth copy a prompt of its own. It finds this out for itself and does not believe
the side file. When a number is outside `data_sense_r81.json`, change the list, not the limit.

```
bash r8.1/repo/tools/gpu-train/launch_r81.sh data     # below $GPU_TRAIN_DIR; CPU only, about 10 minutes
DATA_DIR=data-B PROMPTS=helping bash r8.1/repo/tools/gpu-train/launch_r81.sh data     # another recipe beside it: mixed, helping, idle or none
bash r8.1/repo/tools/gpu-train/launch_r81.sh train    # detached; the same command resumes it
```

The recipe and the limits that a list was counted with lie beside it (`limits.json`). To train on another folder, rename it to `data`.

`r8.1/in/` must hold `cased.tsv`, `by-sentence.tsv` (how the lecture's English is written), `word-counts.tsv` (word, tab,
count), `cedict.txt.gz` (CC-CEDICT; `list_words.py` takes from both the names and nouns that a person would put into a word
list), `leave-out.txt` (digests of the rows that hold a judged sentence), `names-set.json` and `names2-set.json` (`said`, `decoy`: the names that judge the model).
`r8.1/judging/` must hold `near-sound.jsonl` and `names.jsonl`: no text holds one of their sentences.

`train` starts only when `START_OK` lies beside `GATES_OK` and fits the four files (`start_ok.sh`): the gate that writes it asks for
the agreed rule, the start, the limits, and that nothing judged is in the list.

## Decoding a round

```
export GPU_TRAIN_DIR=... SERVER_IMAGE=whisper-nib-suite:TAG SERVER_LIBS=<folder with the CUDA libraries of whisper-server>
bash <copy of the repository below $GPU_TRAIN_DIR>/tools/gpu-train/launch_decode.sh JOB.json [--limit 12]
```

One command for both engines and all models of the job, each model in a process of its own, under one hold of `gpu1.lock`. The same
command goes on after a stop. JOB.json is the file that `score_round.py` reads; its field `decode` says which model files there are and what
each output asks for (`decode_round.py --help` lists it): a word list, a text before (from the row, or what the model wrote
itself), a shorter encoder window, the times of the segments. `sets.NAME` also takes `sound_field` (the field with the path, default `audio`) and `root`.

The engine `server` is the program itself: its default settings, its request, the lift to -1 dBFS, a real `whisper-server`. Texts of
`wcpp_window_decode` were made without that lift, so do not compare the two. Beside each file lies `FILE.meta.json` with
the settings and the SHA-256 of the model; `score_round.py --weights merge.json` refuses texts of other weights, and a file that the models did not all get from the same
engine with the same request. The digests of the engine go into its output (`engines`).

## Scoring a round

`score_round.py JOB.json --out evaluate.json` decodes nothing. The job says which texts belong to which measure; paths are
relative to its folder.

| Field | Meaning |
|---|---|
| `run`, `base`, `models` | the new model, the one it is compared with, and all that are measured |
| `texts` | where a model's file lies, with `{model}` and `{file}` |
| `equal_forms` | a file of lines `cycle gan = CycleGAN`: every error rate comes a second time, `/equal-forms`, with both ways counted as one. Lines with Han characters (`計劃 = 計畫`, or one character) are looked for after the conversion to Traditional characters. Without the file no number changes. Several tables: `{"equal-forms": FILE, "equal-forms-2": FILE}`, each with a rate of that name |
| `numbers_in_one_form` | `true`: every error rate comes a second time, `/numbers`, with digits read out in Chinese characters on both sides (`number_form.py`). For a comparison with the stock model, which mostly writes digits: r7.1 less stock on Common Voice 300 is -4.46 points without it and -3.29 with it |
| `capitals` | the tables `phrase, form, kind, verdict`; only `sure` counts |
| `sets.NAME` | `refs` (JSON lines), `id` (the fields that name a clip), `field` (the reference text, default `text`), `file` |
| `measures[]` | `key`, `kind`, `set`, and what differs from the set: `file`, `where` (`{"arm": "Z"}`), `output_field` (the field with the output, default `text`), `minus` (the file or arm to subtract, inside each model), `at_least` (`["duration", 20]`), `only` (`{"kind": "near"}`: the clips whose reference row says so), `group`, `listed`; `context`, `prompt`, `engine` are only passed on |

The reference row needs `name` for `found`, a list of words for `unsaid`, and `clips` (`start`, `onset`, `end`) for `pauses`.
A clip without a text is an error, never a zero. The output holds numbers only, with the SHA-256 of the two scoring programs.

It gives the published numbers from the stored texts (2026-12-24, greedy, repaired scorer): r7.1 5.08 / 6.95 / 7.34 and r8 4.75 / 5.53 /
7.23 on Common Voice 300, the 43 long inputs and NTUML2021 300; and the four texts that end early in the first short-window probe,
the one written twice in the second.

## Checks

```
python3 clean_labels.py --selftest
python3 label_norm_r31.py --selftest
python3 deadline_util.py
python3 -m py_compile build_train_mix_r31.py train_lora_r32.py resumable_train.py ctc_aux.py best_dev.py spec_augment.py merge_adapter.py clean_labels.py label_norm_r31.py deadline_util.py
```

The resume tests need CPU torch, transformers, peft, safetensors, numpy, soundfile and librosa
and no GPU or network (except the optional tokenizer download below). A throwaway environment:

```
uv venv /tmp/resume-venv --python 3.12
uv pip install --python /tmp/resume-venv/bin/python torch --index-url https://download.pytorch.org/whl/cpu
uv pip install --python /tmp/resume-venv/bin/python transformers peft numpy safetensors soundfile librosa
uv pip install --python /tmp/resume-venv/bin/python ctranslate2 faster-whisper    # only for the CT2 export test
cd tools/gpu-train
/tmp/resume-venv/bin/python -m unittest -v test_resumable_train         # about 1 minute
/tmp/resume-venv/bin/python -m unittest -v test_ctc_aux test_ctc_export  # a few seconds
/tmp/resume-venv/bin/python -m unittest -v test_best_dev test_spec_augment test_merge_best_dev   # seconds
/tmp/resume-venv/bin/python -m unittest -v test_distill test_build_train_mix_r6                  # seconds
/tmp/resume-venv/bin/python -m unittest -v test_noise_mix test_build_train_mix_r7                # seconds
/tmp/resume-venv/bin/python -m unittest -v test_short_window                                     # seconds
RESUME_SMOKE_PROCESSOR=/path/to/dir-with-large-v3-tokenizer \
  /tmp/resume-venv/bin/python -m unittest -v test_train_main_cpu         # some minutes; "skipped" = no tokenizer found
```

* `test_resumable_train.py` trains a tiny real Whisper (128 mel, 3 decoder layers) with a real
  peft LoRA through the same `run_training` loop the GPU script uses, N steps straight versus
  stop-and-resume and crash-and-resume (mid-epoch, inside the LR warmup, across epoch
  boundaries), and asserts identical loss and lr at every step and **bitwise-identical** adapter,
  optimizer, scheduler and GradScaler state at the end (CPU float32 is deterministic for a fixed
  thread count; a control test, two uninterrupted runs, must itself be bitwise equal). Its
  `MutationTests` switch off the RNG, data-position, epoch, optimizer, scheduler, GradScaler and
  adapter restore one at a time and assert the comparison then fails. It also covers the refusal
  rules, atomic writes, retention, a failing write, `progress.json` and a two-process gloo save.
* `test_train_main_cpu.py` runs `train_lora_r32.main()` itself (argument parser, dataset with the
  real large-v3 tokenizer and prompt conditioning, fingerprint, `--resume`) on a tiny random model
  with CPU stand-ins for `.cuda()` / fp16 / autocast. It needs the tokenizer and feature extractor
  of `openai/whisper-large-v3` (the turbo ones are identical): set `RESUME_SMOKE_PROCESSOR` to a
  directory holding them (`huggingface_hub.snapshot_download('openai/whisper-large-v3',
  allow_patterns=['*.json','*.txt'], ignore_patterns=['*.bin','*.safetensors*'])`), or to a model id
  already in the local cache. Without it the module is skipped, not failed. With `--ctc-weight 0.3`
  it also proves the CTC run resumes bitwise (head included), logs CE / CTC apart, and, when
  `ctranslate2` and `faster-whisper` are installed, that the merged model has the original key set,
  converts to CTranslate2 and decodes a test clip.
* `test_ctc_aux.py` checks `tolerant_ctc_loss` against the stock `ctc_loss` (single-symbol sets,
  batches of different lengths) and against a brute-force sum over every alignment path (sets with
  alternatives), and that every member of a set receives gradient and everything outside it the
  opposite. `test_ctc_export.py` checks the merged key set and that a head left on the model is not
  exported. The CTC cases of `test_resumable_train.py` cover λ = 0 (bitwise the loop without any CTC
  code), CE and CTC both falling, and resume with the head.

The Colab notebook (#74) has its own checks, none of which needs torch or a GPU:

```
python3 build_colab_notebook.py --check                      # the committed notebook is current
python -m unittest tests.test_colab_helpers tests.test_colab_notebook      # from the repository root, stdlib only
python -m unittest test_data_scripts test_notebook_rehearsal               # here; needs numpy, soundfile, pyarrow, nbformat
```

`test_data_scripts.py` packages a tiny synthetic data tree, fetches NTUML2021 from local parquet
shards, and runs the real `build_train_mix_real.py` over the result (the notebook no longer uses that data).
`test_notebook_rehearsal.py` executes the notebook's code cells in order, against fakes for the GitHub
release of the newest round, the Hugging Face Hub, the trainer, the merge/convert script, the speech
recognition of the comparison and the whisper.cpp tools, including a simulated disconnect and resume. It cannot show that the packages install on Colab or that a T4 has enough memory.

They are not part of the application's `tests/` suite (which has no torch). DDP training itself
(more than one rank) is only exercised by the save protocol test, not by a training run.
