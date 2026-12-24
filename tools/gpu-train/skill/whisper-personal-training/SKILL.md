---
name: whisper-personal-training
description: Train a personal WhisperNib speech model from the user's own corrections (the labels made on WhisperNib's Correction page) as a LoRA fine-tune on top of the newest recommended model round's published weights (looked up at run time, never fixed in this skill), then compare it with that round and install it without switching to it. Checks first whether there is enough labelled speech and a held-out evaluation set, measures the GPU, and asks the user where to train (this computer, their own remote host over ssh and Docker, or the Colab / Kaggle notebook). Use when the user asks to fine-tune, personalise, adapt or train WhisperNib / WhisperWriter on their own voice, recordings, corrections or labels, asks whether they have enough labels to train, or asks how to make dictation better for their own words.
license: Apache-2.0
metadata:
  whispernib-version: "0.3.5"
---

# Train a personal WhisperNib model from the user's corrections

This skill belongs to the WhisperNib release its front matter names (`metadata.whispernib-version`):
it uses that release's training scripts, fetched as source from the release tag (step 4). Use that
version unless the user names another; spell it as the tag does (`0.3.5`, or `0.3.5-rc.2`).

Paths such as `scripts/...` and `references/...` are relative to this skill's folder. The scripts
are Python 3 with the standard library only, so they run before anything is installed.

The steps, in order. Each one ends with what the user is told; none starts before the one before it
is settled:

1. Find the user's data (ask).
2. Data check: is there enough, and a held-out evaluation set? (`scripts/check_data.py`)
3. GPU check, then **the user chooses where to train** (`scripts/detect_gpu.py`, then ask).
4. Fetch the release's training scripts and find the newest recommended model round (no choice to ask).
5. Fetch that round's Hugging Face weights, build the mix from the user's clips, train a LoRA on top,
   merge, convert.
6. Compare with the newest round on the user's evaluation set, a public set and a noisy copy of the user's set.
7. Install as a model the user can switch to, not switched on; say how to switch back.
8. Clean up.

## Rules that hold for the whole task

1. **The user's data stays where it is.** Recordings and labels stay on this computer or on the
   user's own host. Never upload them, never send them to a service, never paste a label into the
   conversation, a log or a file outside the private work folder. The scripts print counts only;
   keep it that way in anything you write. The one exception is the notebook path (step 3), and
   only after the user chose it knowing that the recordings go to Google or Kaggle.
2. **Excluded records are never used.** A record the user excluded from training in the app (a
   correction whose last action is `exclude`, or excluded in the correction window's right-click
   menu, issue #186) is left out by both the data check and the build step
   (`tools/build_r4_user_set.py`); the data check reports how many were excluded. Never read the
   label files any other way to "recover" more data.
3. **Ask, never decide silently**, where to train (step 3), installing packages or a driver, using
   a GPU that another program uses (WhisperNib itself holds one while it runs), and deleting
   anything. The model round is not a question: it is always the newest recommended one (step 4).
   Use your question tool (for example `AskUserQuestion`) with the options written out; write
   questions in the user's language.
4. **No weights or data made in the PRC.** Do not use a pre-trained model, a fine-tune of one, a
   speech synthesiser or a dataset from a PRC developer (for example Qwen, CosyVoice, FunASR /
   Paraformer, SenseVoice), not even as a teacher or a labeller. The base model is OpenAI's
   Whisper, through the project's own newest round (its public data is Common Voice and NTUML2021,
   `docs/train-data-licences.md` of the release); add nothing else.
5. **A private work folder.** Everything with the user's text or voice goes under one folder of
   mode 700 (default `~/whispernib-train`), files 600. Do not put it inside a cloud-synced folder.
6. **Each block is a new shell.** Variables do not survive between blocks: start each block with
   the `W=`, `REC=` and `SRC=` it needs.
7. **Plain, neutral wording.** Describe results as numbers with their intervals; say when
   something was not measured.

## 1. Find the user's data

Ask, in one message, what you cannot see yourself:

- Where WhisperNib runs (Windows installer, Linux AppImage, or a source checkout), and its
  recordings folder. The app's **Diagnostics** page lists it. Defaults:
  `%APPDATA%\WhisperWriter\recordings` (Windows), the checkout's `recordings/` (source), and the
  per-user data folder's `recordings/` (AppImage); the environment variable
  `WHISPER_RECORDINGS_DIR` and the setting `misc.recordings_dir` override them.
- Whether the evaluation set was recorded on another computer (then copy that computer's
  `recordings/evalset/` folder here and pass it as `--evalset-dir`).

What the app keeps there (read by the scripts, never shown): `corrections.jsonl` (one row per
correction: `wav`, `action` `accept` / `edit` / `exclude` / `weak`, `draft`, `corrected`, and
`corrected_normalized` once `tools/normalize_labels.py` ran), `labeled/` (the audio of every
labelled clip, mono 16-bit: 16 kHz WAV, or FLAC at the microphone's own rate), and `evalset/` (the held-out evaluation set the app's
evaluation tool records: `evalset.jsonl` plus its WAV files).

## 2. Data check

```bash
REC="<the recordings folder>"
python3 scripts/check_data.py --recordings "$REC"            # add --evalset-dir DIR when step 1 found one
```

It prints counts and a verdict per measure: the labelled clips and minutes usable for training
(and how many were left out and why: excluded, silence, not a label, in the evaluation set, audio
missing, longer than 30 s, empty), the share of clips with English letters in training and
evaluation, the evaluation set's size, the overlap between training and evaluation **by file name and
by audio content** (sha256 of every WAV), and the audio formats. A clip the user labelled as no speech
is counted as `silence`: an empty-target example, not training text, so it is in neither the minutes
nor the English share. Exit code 2 means a `[block]` line: stop
and tell the user what to do (record an evaluation set in the app, correct more dictations, or
remove the overlapping clips). Do not work around a block.

Tell the user the verdicts in their language, with the reference points, and say plainly that they
come from **one speaker** (the maintainer) and are guidance, not a guarantee:

| Labelled speech | Verdict | Why |
|---|---|---|
| under 10 minutes | too little | Nothing below 39.5 minutes was measured; four copies of a few minutes mostly teach the model those sentences |
| 10 to 39 minutes | borderline | May help; how much was not measured |
| about 40 minutes and more | enough | r4: 312 clips, 39.5 minutes took that speaker's own CER from 5.98 % to 4.07 % (50 held-out clips) |
| about 100 minutes and more | more helps | the r6 round used 846 clips, 106 minutes, and went further; it also changed the recipe, so the gain of the minutes alone was not measured |

| Evaluation set | Verdict |
|---|---|
| none | blocks: without it nobody can tell whether the new model is better |
| under 20 clips | too few to show a difference |
| 20 to 34 clips | only large differences show |
| 35 clips (the app's own target) and more | enough; the project's 50 clips still had 95 % intervals about ±1.5 points wide |

English share: report it; when training and evaluation differ a lot, say that the evaluation may
not reflect what training changes. The app does not record which microphone was used: ask whether
the clips come from the microphone the user dictates with now, and mention that a different
microphone may make the gain smaller (not measured).

If the user wants to go on despite "too little" or "borderline", that is their choice; say what it
means once and continue.

## 3. Where to train: measure, then ask

```bash
python3 scripts/detect_gpu.py
```

It reports every GPU (vendor, name, memory, memory in use, driver) and a verdict:

| Verdict | Meaning |
|---|---|
| `local-tested` | NVIDIA with CUDA and at least 7.5 GB: the tested path |
| `local-experimental` | AMD with ROCm on Linux: PyTorch's ROCm build may run the trainer unchanged; never tried by the project, possibly slow |
| `not-runnable-here` | Apple Silicon (MPS) or Intel Arc (XPU): PyTorch supports them, but the trainer calls `torch.cuda` and does not run there without changes, untested by the project. Also: AMD on Windows, AMD without ROCm, NVIDIA without a working driver |
| `too-little-memory` | under 7.5 GB; a 4 GB card is certainly not enough |

**Where the memory figure comes from**: the r6 round's recipe (whisper-large-v3-turbo, LoRA rank
32, batch 16 × 2, gradient checkpointing, fp16; the newest round's training flags are the same)
peaked at **6.64 GB** on a 16 GB V100 (measured, r6 model card). An "8 GB" card (about 7.9 GiB reported) is that peak plus the CUDA context and a little
room: an **estimate**, not measured on an 8 GB card. 12 GB and more is comfortable. A smaller
batch (8 × 4) needs less and was not measured either. The notebook runs the same training on a 16 GB
T4 or P100; its memory use there was not measured.

**Not an option**: training on Vulkan, ggml or whisper.cpp. whisper.cpp has no training, and
ggml's Vulkan backend lacks many of the backward operations training needs. Say this in one line
if the user asks.

If memory is in use (WhisperNib's own model, a game), say how much is free; training needs the
app's model unloaded (quit WhisperNib, or switch it to API mode) while it runs.

Then **ask the user** with your question tool. Offer the three options, mark the recommended one
from the report, and add a one-line consequence to each:

1. **This computer** — recordings never leave it; needs the `local-tested` (or, knowingly,
   `local-experimental`) verdict; the computer is busy for hours.
2. **My own remote host over ssh and Docker** (NVIDIA) — the recordings and labels are copied to
   that host, which the user controls, and the label text is shredded there afterwards.
3. **The Colab / Kaggle notebook** (free GPU time, `docs/colab-training.md` of the release) —
   **the recordings and labels are uploaded to Google or Kaggle**; otherwise it is the same
   training as options 1 and 2: on top of the newest round's weights, the user's clips only, the
   same recipe and schedule, and the same comparison with that round (it runs this skill's own
   scripts). Nobody has run it on a real T4 or P100 yet: say so. The user runs the notebook in the
   browser, you prepare the data folder and install the result.

Never pick one yourself, also not "because it is the only one that works": then say so and still
let the user choose or stop.

## 4. The newest model round, and the release's training scripts

There is no round to choose: the skill always builds on the **newest recommended round** and never
names one itself, so it does not go stale when the project publishes a new one. The app's model list
(`own` of `src/whisperwriter/ct2_catalogue.json`, newest first) is the one place that says which
round that is; `scripts/newest_round.py` reads it from the release's source (fetched below), so the
skill and the app agree.

**What the training does.** A LoRA fine-tune **on top of the newest round's published Hugging Face
weights** (the merged fp16 model, a release asset next to the CTranslate2 and ggml files), on the
user's own clips only. Nothing is retrained from `openai/whisper-large-v3-turbo`, and no public
speech is downloaded: the round already holds it. Because the base already learnt to cope with
background noise and to write nothing for non-speech, the personal run does not re-add noise: no
noise rows and no noise pool. The result is a new model: the newest round's weights plus the user's adapter, merged.

What is not measured, and the skill says so to the user before training:

- A fine-tune on a few hundred clips with no public speech beside them can forget (the project
  mixed all its public data in for that reason, `docs/r4-prep.md`) and can lose the base's noise
  robustness. Nobody has measured how much on a personal run; step 6 does, on the user's own set,
  a public set and a noisy copy of the user's set. The step count, warm-up and dev set below are
  starting values, not measured ones.
- If the round has no Hugging Face assets, there is nothing to build on: **stop and tell the user**.
  Do not fall back to an older round, to the stock model or to a retrain from scratch.

**What the recipe is.** The training flags of the newest round's own pipeline script (the highest
`tools/gpu-train/pipeline_r<N>.sh`; its arm without noise is the plain recipe), which
`references/training-run.md` step 6 spells out: LoRA r32 / alpha 64, dropout 0.1, weight decay 0.05,
LR 1e-4, cosine decay, 1.5 passes, CTC 0.1 (per frame, 300-step ramp), SpecAugment 15/2/50/2,
clipping 1.0, best-dev checkpoint. The differences for the personal run are only the base
(`--base-model` is the fetched folder) and the data (the user's clips; the warm-up and the dev
interval shrink with the run, see `scripts/build_personal_mix.py`).

Tell the user before training, in plain words: which round you found, that the result is "that
round's weights plus a LoRA trained on your clips", and that forgetting and noise robustness are
checked in step 6, not assumed.

Find the round once the source is fetched (below), and **report to the user which round you used**:

```bash
VER=X.Y.Z; W="$HOME/whispernib-train"; SRC="$W/src-$VER"
python3 scripts/newest_round.py show --source "$SRC"
```

It prints the round (for example `r7.1`), its release tag and the prefixes of its CTranslate2 and
Hugging Face assets. If you must choose between several candidates for any reason, take the newest
recommended one (the first `own` entry) and say so. Before training, open that round's
`pipeline_r<N>.sh` and check that the `train_lora_r32.py` flags of its no-noise arm are the ones of
`references/training-run.md` step 6; if they differ, stop and tell the user what differs, do not
guess a recipe.

Fetch the release's source (the training scripts and the label tools live there, not in the app):

```bash
VER=X.Y.Z                                # metadata.whispernib-version of this file
W="$HOME/whispernib-train"               # the user's choice; on the remote host, its own path
mkdir -p "$W" && chmod 700 "$W"
git clone --depth 1 --branch "v$VER" https://github.com/iblislin/whisper-nib "$W/src-$VER"
```

Then a Python environment for training on the machine chosen in step 3 (on the remote host: inside
the container, below). Pinned as the project trained (`tools/gpu-train/colab_helpers.py`,
`PINNED_PACKAGES`):

```bash
W="$HOME/whispernib-train"
python3 -m venv "$W/venv"
"$W/venv/bin/pip" install torch          # CUDA: the default wheel; ROCm: the ROCm index named on pytorch.org
"$W/venv/bin/pip" install transformers==4.57.6 peft==0.21.0 ctranslate2==4.8.2 faster-whisper==1.2.1 \
    soundfile librosa pyarrow huggingface_hub numpy opencc==1.4.2   # opencc: the app's own pin
```

Installing packages is a change to the user's machine: ask first (rule 3). If `pip` says a
`torchao` older than 0.16 is installed, remove it (`pip uninstall -y torchao`): the pinned peft
refuses it and the trainer does not use it.

For the **remote host**, the commands are the same, run over ssh in the user's own container, as
the newest `tools/gpu-train/launch_r<N>.sh` does on the project's machine: an official `pytorch/pytorch` CUDA
image whose CUDA version the host's driver supports, `docker run --rm --gpus device=<N> --user
"$(id -u):$(id -g)" -e HOME=/tmp/home -v "$W":/work -w /work ...`, the work folder mode 700, and the
GPU checked idle first (`nvidia-smi --query-gpu=index,memory.used --format=csv`). Copy the private
work folder to the host with `rsync -a` over ssh, never through a third service.

`references/training-run.md` has every remaining command (steps 5 to 8) for this computer and for
the remote host, and the notebook route.

## 5. Build, mix, train, convert

Follow `references/training-run.md`. In short:

1. Copy `corrections.jsonl`, `labeled/` and `evalset/` into the private work folder; run the
   release's `tools/normalize_labels.py` on the **copy** (never on the app's folder).
2. `tools/build_r4_user_set.py --recordings <copy> --out-dir <work>/user [--evalset-dir ...]`:
   the user's training clips (last `accept` / `edit` per clip; excluded records, evaluation clips
   by name AND by audio hash, clips over 30 s and empty labels left out). It refuses to write while
   the evaluation set is missing.
3. The newest round's Hugging Face weights (`scripts/newest_round.py fetch --kind hf`), and the mix:
   `scripts/build_personal_mix.py` puts every tenth clip into a dev set and the others into the mix
   × 4 (as every round with the user's clips did). No public data.
4. Train with `tools/gpu-train/train_lora_r32.py`, the recipe of step 4 and `--base-model` the
   fetched folder, with no noise options. A run can be stopped and continued: the same command
   again resumes it (`--resume auto`).
5. Merge and convert: `tools/gpu-train/merge_and_convert.sh` (CTranslate2) and, for the Windows
   app and the AppImage, ggml with whisper.cpp v1.9.6's converter: `q8_0` for a computer with a
   graphics card, `q6_k` for one without.

Report progress as step counts and losses only.

## 6. Compare with the newest round

Use `scripts/compare_models.py` (`references/training-run.md`, "Compare"): decode the user's
evaluation set, a 300-clip sample of the Common Voice 17.0 zh-TW **test** split and a **noisy
copy of the user's evaluation set** with the newest round (its CTranslate2 files from the round's
GitHub release: `python3 scripts/newest_round.py fetch --kind ct2`, checked against the release's
SHA256SUMS.txt) and with the new model, same settings, then score them in pairs.

Tell the user, per set: both CERs, the difference and its 95 % interval, and the verdict
(`B better` / `B WORSE` / `no proven difference`). **If the public set got worse, say so
plainly**, even when the user's own set improved: the model got more personal and less general.
The r4 round showed exactly that (better on its speaker, slightly worse on public sets). If the
user's own set did not improve, recommend keeping the current model.

**The noisy-speech check.** The newest round was trained with background noise; the personal run
adds none (step 4), so a fine-tune on clean clips may lose some of it. The new model must keep the
newest round's result on noisy speech:
mix a recording of background noise into the user's evaluation clips at 0 dB and at 5 dB
(`compare_models.py noisy-manifest`, with the release's own mixer), decode both models on the same
noisy clips and score as above. The noise is a recording without speech that is **not** in the
training data (the user's fan, street or office; ask for one, 16 kHz, at least 30 seconds).
If the new model is worse on noise at either level (verdict `B WORSE`), say so plainly, name the
trade (more personal, less robust in noise), and let the user decide; if the user's own clean set
gained less than the noisy set lost, recommend keeping the newest round. The test set is the
user's 20 to 50 clips, so only a large loss shows: say that a `no proven difference` is not proof
of no loss.

## 7. Install it as a choice, not switched on

`references/install.md`. The new model goes into a folder of its own, **outside** the app's
`models` folder (the app automatically uses the newest `ggml-*.bin` in it, on Windows
`%LOCALAPPDATA%\WhisperNib\models\`, which would switch it on). The user switches to it in
**Settings > Model > Model path** (browse to the file or folder); write down the current model path
first, so switching back is choosing that path again (or 「清除」 for the default). A Linux source
install can use a profile instead (`whisper-profile <name>`, back with `whisper-profile none`).

## 8. Clean up

On a remote host: `shred -u` every file with the user's label text (the copied
`corrections.jsonl` and its `.bak-*`, `evalset.jsonl`, `user/user_set.jsonl`, the mix
`train_mix.jsonl`, the manifests and hypothesis files of step 6), then remove the folders; ask
whether to shred the user's audio there too, which includes the noisy copies made in step 6 (the
project shredded both after r4). Keep the
adapter, the merged weights and the converted model, which hold no text.

On this computer: ask whether to delete the private work folder's copies; never touch the app's own
recordings folder. A trained model may have memorised sentences the user said: tell the user not to
publish or share it.
