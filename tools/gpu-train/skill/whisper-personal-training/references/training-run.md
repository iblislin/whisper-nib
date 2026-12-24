# The training run, step by step (SKILL.md steps 5, 6 and 8)

Every block is a new shell (rule 6): it sets what it needs. `W` is the private work folder (mode
700), `SRC` the release's source fetched in step 4, `REC` the app's recordings folder, `PY` the
training environment's Python. On the remote host, run the same blocks inside the user's container
with `W=/work` (the work folder mounted there); copy the work folder to the host with `rsync -a`
over ssh first, and the results back the same way.

Nothing below prints a label: the scripts print counts, losses and file names of their own outputs.

## 1. A private copy of the labels

Never run a tool on the app's own recordings folder: work on a copy.

```bash
W="$HOME/whispernib-train"; REC="<the recordings folder>"
mkdir -p "$W/rec" && chmod 700 "$W/rec"
cp -p "$REC/corrections.jsonl" "$W/rec/"
cp -rp "$REC/labeled" "$W/rec/labeled"
[ -d "$REC/evalset" ] && cp -rp "$REC/evalset" "$W/rec/evalset"
[ -f "$REC/sessions.tsv" ] && cp -p "$REC/sessions.tsv" "$W/rec/"
chmod -R go-rwx "$W/rec"
```

An evaluation set recorded on another computer: copy that `evalset/` folder to
`$W/evalset-other/evalset/` and add `--evalset-dir "$W/evalset-other"` wherever it says so below.

## 2. Normalise the labels, build the user's training set

```bash
W="$HOME/whispernib-train"; VER=X.Y.Z; SRC="$W/src-$VER"; PY="$W/venv/bin/python"
"$PY" "$SRC/tools/normalize_labels.py" --recordings "$W/rec" --dry-run    # counts only
"$PY" "$SRC/tools/normalize_labels.py" --recordings "$W/rec"              # adds corrected_normalized to the COPY
"$PY" "$SRC/tools/build_r4_user_set.py" --recordings "$W/rec" --out-dir "$W/user"   # [--evalset-dir ...]
```

`build_r4_user_set.py` keeps the last `accept` / `edit` per clip, leaves out excluded records, the
evaluation clips (by name and by sha256 of the audio), clips over 30 s and empty labels, prints the
counts and writes `$W/user/user_set.jsonl` (mode 600). Its numbers should agree with step 2 of
SKILL.md; if they do not, stop and say which count differs.

## 3. The newest round's weights

The merged Hugging Face weights of the newest round (a release asset: `model.safetensors`, fp16,
about 1.6 GB, and the tokenizer files), downloaded from that round's GitHub release and checked
against its SHA256SUMS.txt:

```bash
W="$HOME/whispernib-train"; VER=X.Y.Z; SRC="$W/src-$VER"
N="<this skill's folder>/scripts/newest_round.py"
python3 "$N" fetch --kind hf --source "$SRC" --out "$W/base"    # prints the round it fetched: report it
```

If it stops with "publishes no hf weights", the newest round has nothing to build on: tell the user
and stop; do not use an older round, the stock model or a retrain from scratch.

## 4. The mix: the user's clips only

No public data is downloaded: the base already holds it. Every tenth clip is held out as the dev
set the trainer keeps the best adapter by; the rest go into the mix four times.

```bash
W="$HOME/whispernib-train"; VER=X.Y.Z; SRC="$W/src-$VER"; PY="$W/venv/bin/python"
B="<this skill's folder>/scripts/build_personal_mix.py"
mkdir -p "$W/mix" && chmod 700 "$W/mix"
"$PY" "$B" --release "$SRC" --user-manifest "$W/user/user_set.jsonl" --audio-root "$W/rec/labeled" \
  --copies 4 --out-mix "$W/mix/train_mix.jsonl" --out-dev "$W/mix/dev.jsonl" | tee "$W/mix/numbers.txt"
"$PY" "$SRC/tools/gpu-train/clean_labels.py" --check-jsonl "$W/mix/train_mix.jsonl" --label train_mix
"$PY" "$SRC/tools/gpu-train/label_norm_r31.py" --check-jsonl "$W/mix/train_mix.jsonl" --label train_mix
```

The two gates must report `"n_spaced": 0` and `"gate_ok": true` (as every round's pipeline script
requires); otherwise stop. The numbers file holds `steps`, `warmup`, `ctc_warmup` and `every`: the
recipe's 1.5 passes at an effective batch of 32, with the warm-ups and the dev interval cut down
when the run is short (below 1,200 steps). **These are starting values; nobody measured them on a
personal run.** Report them to the user as such.

## 5. Vocabulary files

The trainer builds half of its prompts from two files. Use the user's own hotwords (the app's
setting **Hotwords**, `model_options.common.hotwords` in its `config.yaml`): one comma-separated
line in `$W/hotwords.txt`, and the same terms one per line in `$W/terms.txt`. With no hotwords, copy
the release's neutral examples (`tools/gpu-train/example_hotwords.txt`, `example_terms.txt`). They
stay in the work folder (mode 600).

## 6. Train

Time: the recipe ran about 9 s per step on a V100 (the r6 round: 3,566 steps); the personal run has
a few dozen to a few hundred steps, so minutes to an hour on such a card; on other cards it was not
measured. Batch: `16 x 2` as measured (peak 6.64 GB); on an 8 GB card start with `8 x 4`
(same effective batch, less memory, unmeasured). The batch cannot change once a run has started.
Ask before starting: the GPU is busy for hours, and WhisperNib's own model must be unloaded.

**The recipe**: the training flags of the newest round's pipeline script, arm without noise
(`pipeline_r6.sh` arm A and `pipeline_r7.sh` arm `noaug` have the same flags; the r7 and r7.1 rounds
add only noise to them), with local paths. Compare them with the newest `pipeline_r<N>.sh` of the
release before you start (SKILL.md step 4); if they differ, stop. Two things differ on purpose:
`--base-model` is the fetched round's folder, and **no `--noise-pool`** (the base already learnt
noise, SKILL.md step 4). The step count, warm-ups and interval come from the numbers file of step 4.

```bash
W="$HOME/whispernib-train"; VER=X.Y.Z; SRC="$W/src-$VER"; PY="$W/venv/bin/python"
N=$W/mix/numbers.txt; num() { sed -n "s/^$1=//p" "$N"; }
STEPS=$(num steps); WARM=$(num warmup); CTCW=$(num ctc_warmup); EVERY=$(num every)
RUN=personal; BS=16; GA=2      # 8 GB: BS=8; GA=4
mkdir -p "$W/models" "$W/logs"
"$PY" "$SRC/tools/gpu-train/train_lora_r32.py" \
  --manifests "$W/mix/train_mix.jsonl" --dev-manifest "$W/mix/dev.jsonl" \
  --base-model "$W/base" --run-name "$RUN" \
  --models-dir "$W/models" --log-dir "$W/logs" \
  --batch-size "$BS" --grad-accum "$GA" --lr 1e-4 --warmup-steps "$WARM" --lr-decay cosine \
  --dev-loss-every "$EVERY" --checkpoint-every "$EVERY" \
  --checkpoint-dir "$W/models/$RUN/checkpoints" --resume auto --keep-checkpoints 2 --keep-best-dev \
  --max-steps "$STEPS" \
  --lora-r 32 --lora-alpha 64 --lora-dropout 0.1 --weight-decay 0.05 \
  --ctc-weight 0.1 --ctc-targets chars --ctc-norm frames --ctc-warmup-steps "$CTCW" \
  --max-grad-norm 1.0 \
  --spec-augment --freq-mask-param 15 --num-freq-masks 2 --time-mask-param 50 --num-time-masks 2 \
  --gradient-checkpointing --seed 0 --timestamp-fraction 0.5 --prompt-fraction 0.5 \
  --hotwords-file "$W/hotwords.txt" --terms-file "$W/terms.txt" \
  >> "$W/logs/$RUN-stdout.log" 2>&1
```

Run it detached (`nohup ... &`, or `docker run -d` on the remote host) and report progress from
`$W/models/$RUN/checkpoints/progress.json` (step, loss, time left). A stopped run continues with the
same command. `RESUME REFUSED` means a setting changed: put it back, or start a new `RUN`. Out of
memory: a new `RUN` with the smaller batch. Do a 20-step trial first (`--stop-at-step 20` with
`RUN=personal-trial`) to see that everything loads.

## 7. Merge and convert

```bash
W="$HOME/whispernib-train"; VER=X.Y.Z; SRC="$W/src-$VER"; RUN=personal
export PATH="$W/venv/bin:$PATH"                 # merge_and_convert.sh calls python3 and ct2-transformers-converter
# the recipe keeps the best-dev adapter
bash "$SRC/tools/gpu-train/merge_and_convert.sh" --best-dev "$W/models/$RUN/checkpoints" \
  "$W/models/$RUN-merged-hf" "$W/models/$RUN-ct2" "$W/base"
```

It must end with `CT2 model loaded OK`. For the Windows app and the AppImage (whisper.cpp), make
the ggml file as the notebook does: whisper.cpp v1.9.6's converter, then `q8_0` for a computer with
a graphics card, or `q6_k` for one without (set `QUANT`; run the last command again for a second one):

```bash
W="$HOME/whispernib-train"; RUN=personal; PY="$W/venv/bin/python"; QUANT=q8_0    # or q6_k
git clone --depth 1 --branch v1.9.6 https://github.com/ggml-org/whisper.cpp "$W/whisper.cpp"
git clone --depth 1 https://github.com/openai/whisper "$W/openai-whisper"       # only for its mel filters
mkdir -p "$W/ggml"
"$PY" "$W/whisper.cpp/models/convert-h5-to-ggml.py" "$W/models/$RUN-merged-hf" "$W/openai-whisper" "$W/ggml"
cmake -S "$W/whisper.cpp" -B "$W/whisper.cpp/build" -DCMAKE_BUILD_TYPE=Release
cmake --build "$W/whisper.cpp/build" --target whisper-quantize -j 4
"$(find "$W/whisper.cpp/build" -name whisper-quantize -type f | head -1)" \
  "$W/ggml/ggml-model.bin" "$W/ggml/ggml-$RUN-$QUANT.bin" "$QUANT"
```

## Compare (SKILL.md step 6)

The newest round's CTranslate2 files, downloaded from its GitHub release and checked against that
release's SHA256SUMS.txt (the round is the one `newest_round.py show` printed in step 4; nothing
here names it). WhisperNib's own model must be unloaded while this decodes on the GPU.

```bash
W="$HOME/whispernib-train"; VER=X.Y.Z; SRC="$W/src-$VER"; PY="$W/venv/bin/python"; RUN=personal
C="<this skill's folder>/scripts/compare_models.py"; N="<this skill's folder>/scripts/newest_round.py"
python3 "$N" fetch --kind ct2 --source "$SRC" --out "$W/newest-ct2"      # prints the round it fetched: report it
mkdir -p "$W/compare" && chmod 700 "$W/compare"
# the user's held-out set (from the private copy)
"$PY" "$C" evalset-manifest --recordings "$W/rec" --out "$W/compare/own.jsonl"   # [--evalset-dir ...]
# the public set, to see whether the model forgot: 300 clips of the Common Voice 17.0 zh-TW test
# split (CC0; one 141 MB tar; used for scoring only, never for training)
"$W/venv/bin/hf" download fsicoli/common_voice_17_0 --repo-type dataset \
  --include 'audio/zh-TW/test/*' 'transcript/zh-TW/test.tsv' --local-dir "$W/cv17-test"
"$PY" "$C" cv-test-manifest --tsv "$W/cv17-test/transcript/zh-TW/test.tsv" \
  --tar "$W"/cv17-test/audio/zh-TW/test/*.tar --audio-dir "$W/compare/cv-test" --out "$W/compare/cv.jsonl"
# the noisy copies of the user's set: a speech-free 16 kHz recording of background noise that is in
# no training data (ask the user for one), mixed in at 0 dB and at 5 dB
NOISE="<the noise recording, 16 kHz WAV>"
for DB in 0 5; do
  "$PY" "$C" noisy-manifest --manifest "$W/compare/own.jsonl" --noise "$NOISE" --snr $DB --release "$SRC" \
    --audio-dir "$W/compare/own-noisy$DB" --out "$W/compare/noisy$DB.jsonl"
done
for SET in own cv noisy0 noisy5; do
  "$PY" "$C" decode --model "$W/newest-ct2" --manifest "$W/compare/$SET.jsonl" --out "$W/compare/$SET-a.jsonl"
  "$PY" "$C" decode --model "$W/models/$RUN-ct2" --manifest "$W/compare/$SET.jsonl" --out "$W/compare/$SET-b.jsonl"
done
for SET in own noisy0 noisy5; do      # the user's own clips, clean and noisy: fillers removed
  "$PY" "$C" score --manifest "$W/compare/$SET.jsonl" --hyps-a "$W/compare/$SET-a.jsonl" \
    --hyps-b "$W/compare/$SET-b.jsonl" --src "$SRC/src" --fillers
done
"$PY" "$C" score --manifest "$W/compare/cv.jsonl" --hyps-a "$W/compare/cv-a.jsonl" \
  --hyps-b "$W/compare/cv-b.jsonl" --src "$SRC/src"
```

The two `noisy` scores are the check that the personal model keeps the newest round's result on
noisy speech (SKILL.md step 6). The noisy manifests reuse the clean set's text, so they hold the
user's text and voice: shred them with the rest (clean-up below).

Add `--hotwords "<the user's hotwords, comma-separated>"` to both `decode` lines of the `own` set
when the user dictates with hotwords (the app passes them), and say that you did. The 300 clips are
the same for both models but not the same 300 as the model cards' sample, so compare the two
models with each other, not with the model card's numbers.

On a Linux source install, `bin/whisper-evalset-score <profile-a> <profile-b>` of the release is
the app's own scorer for its evaluation set (it decodes through the app's own engine); use it
instead of the `own` lines when the user prefers.

## The notebook route (SKILL.md step 3, option 3)

The notebook (`notebooks/train_lora_colab.ipynb` of the release; guide `docs/colab-training.md`)
does steps 3 to 7 and the comparison itself, with this skill's scripts: the newest round's weights
(found when it runs, checked against the release's SHA256SUMS.txt, no fallback), the user's clips
only, the recipe of step 6, the best-dev adapter merged into that round. It takes its code from the
repository's `main`, so its newest round can be newer than the one of the release you fetched; it
prints which one it used. The user runs it; you prepare the user folder and later install the result.

1. Steps 1 and 2 above, then the folder the notebook reads: `user_set.jsonl`, `wav/`, the held-out
   evaluation set `evalset/` (required: the notebook stops without it) and, for the noise check, the
   background-noise recording of "Compare" as `noise.wav` (optional; 16 kHz, no speech).

   ```bash
   W="$HOME/whispernib-train"
   mkdir -p "$W/notebook-user/wav" && chmod -R 700 "$W/notebook-user"
   cp -p "$W/user/user_set.jsonl" "$W/notebook-user/"
   cp -rp "$W/rec/evalset" "$W/notebook-user/evalset"       # recorded elsewhere: "$W/evalset-other/evalset"
   # cp -p "<the noise recording>" "$W/notebook-user/noise.wav"
   python3 - "$W" <<'EOF'
   import json, os, shutil, sys
   w = sys.argv[1]
   with open(os.path.join(w, "user", "user_set.jsonl"), encoding="utf-8") as f:
       names = [json.loads(line)["audio"] for line in f if line.strip()]
   for name in names:
       shutil.copy2(os.path.join(w, "rec", "labeled", name), os.path.join(w, "notebook-user", "wav", name))
   print(len(names), "clips")
   EOF
   ```

2. Tell the user, before they upload anything: this folder holds their voice and their text, and
   it goes to their Google Drive (or Kaggle) and the notebook's machine. With the notebook's Hugging
   Face option the label text also goes to their private Hugging Face repo. Point them to
   `docs/colab-training.md` ("準備你的錄音"): upload the folder and set `USER_RECORDINGS_DIR` in
   step 3; nothing else has to be filled in.
3. The notebook compares the new model with its base round (its step 11) and prints the scores and an
   advice; ask the user for those lines (numbers only) or for `outputs/comparison.json`, and report
   them as SKILL.md step 6 says. Then install as for the other routes (the notebook writes
   `outputs/<name>-ct2/` and the ggml files ticked in its step 3: `ggml-<name>-q8_0.bin` by default, `-q6_k.bin`
   with `MAKE_GGML_Q6K`, `-f16.bin` with `MAKE_GGML_F16`). Ask whether the user's computer has a graphics
   card; without one, have them tick `MAKE_GGML_Q6K`. Remind them to delete the folder from
   Drive or Kaggle afterwards and, for a Hugging Face checkpoint repo, the repo and its token.

## Clean up (SKILL.md step 8)

On the remote host (inside the work folder there; ask before deleting):

```bash
W=/work                                  # the work folder on the host
for f in "$W"/rec/corrections.jsonl "$W"/rec/corrections.jsonl.bak-* "$W"/rec/evalset/evalset.jsonl \
         "$W"/user/user_set.jsonl "$W"/mix/train_mix.jsonl "$W"/mix/dev.jsonl "$W"/hotwords.txt \
         "$W"/terms.txt "$W"/compare/*.jsonl; do
  [ -f "$f" ] && shred -u "$f"
done
```

Then, with the user's yes, the audio (`find "$W/rec" "$W/compare/cv-test" "$W"/compare/own-noisy* -type f -exec shred -u {} +`)
and the folders. Keep `models/` (adapter, merged weights, CTranslate2, ggml): they hold no text,
but they may have learnt sentences the user said, so they are not shared.
