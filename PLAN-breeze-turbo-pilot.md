# PLAN: Breeze-turbo pilot (overnight 2026-09-29)

**Read this first after any context compaction.** It is the single source of truth for
the overnight run; the status table at the bottom is updated after every phase.
Background and the reasoning for aiming at turbo: `IDEA-breeze-on-large-v3.md`.

## Goal

A **pilot**, not a final model: prove the whole pipeline runs end to end and show
whether the direction helps. Fine-tune `openai/whisper-large-v3-turbo` with LoRA on
Breeze-style data, evaluate it against turbo and Breeze-ASR-25 on *real* speech, and
deliver it as a profile the user can try in the morning.

## Decisions the user made (2026-09-29 03:2x, before sleeping) — do not re-litigate

| | decision |
|---|---|
| scope | **pilot**: ~10–30 h synthetic data + LoRA + CER report |
| GPUs | **both** may be used — but see the GPU rule below |
| delivery | CT2 model copied home + `profiles/breeze-turbo.yaml`; **do NOT switch the service** |
| evaluation | **public datasets only**; the user's `recordings/` never leave the workstation |

## Hard rules

1. **gpu-host is a shared machine** (3 logged-in sessions at 03:25). **GPU 1 is ours.**
   GPU 0 may be borrowed only when `nvidia-smi` shows no process from anyone else on it,
   and must be released if one appears. Never kill a process we did not start.
2. Everything lives under **`~/gpu-train/` on gpu-host, mode 700**. Nothing in other
   people's directories; do not touch `~/other-gpu-project` or `~/whisper-server` except to
   *copy* `~/whisper-server/nvlibs/`.
3. **Host Python is 3.6; do not pip-install on the host.** All work runs in Docker.
   Image recipe = `~/whisper-server/Dockerfile`: set `NVIDIA_VISIBLE_DEVICES=all` and
   `NVIDIA_DRIVER_CAPABILITIES=compute,utility` **explicitly**, `COPY nvlibs/` into
   `/usr/lib/x86_64-linux-gnu/` + `ldconfig` (old nvidia-container-cli under-injects).
   Run with the same flags as `~/whisper-server/serve.sh`
   (`--gpus all -e CUDA_VISIBLE_DEVICES=… --device-cgroup-rule=…`). Add a
   `.dockerignore` before the first build.
4. **CUDA 13 does not support V100 (sm_70).** `nvidia-smi` says 13.0 — that is the
   driver ceiling. Use cu118 (TTS image) / cu124 (training image) wheels.
5. **No bf16 on V100** — fp16 + loss scaling. No FlashAttention-2.
6. **Progress is read from files, never stdout** (ssh-piped Python buffers). Every job
   writes a log and a progress counter under `~/gpu-train/logs/`.
7. HF is unauthenticated here and has returned **429** today — every download needs
   retry with backoff.
8. No credentials, no user audio, no dataset text bodies in any report — counts,
   sizes, CER numbers and at most a few sample lines.

## Data

| role | source | notes |
|---|---|---|
| train (bulk) | **synthetic**: FineWeb2 `cmn_Hani` text → `MediaTek-Research/BreezyVoice` TTS | keep only Traditional-script lines (round-trip `opencc s2t` unchanged), 8–60 chars; this is Breeze's own recipe (ODC Synth) |
| train (code-switch, real) | `ky552/ML2021_ASR_ST` (NTUML2021, 11 h, MIT) | real zh/en code-switching; use its train split only |
| train (English guard, optional) | a few hours of CommonVoice-17 EN if obtainable | keeps English from regressing; skip if it costs more than 20 min |
| **eval (real, held out)** | `MediaTek-Research/formosaspeech` | Taiwan Mandarin, real speech; never trained on |
| eval (code-switch) | NTUML2021 **test** split | note: Breeze-ASR-25 trained on NTUML2021, so its score here is contaminated — report it but flag it |

Metric: **CER** after normalisation (opencc s2twp on both sides, strip punctuation and
spaces, lowercase ASCII) — the same normalisation for every model.

## Phases

| # | who | what | exit criterion | cut-off |
|---|---|---|---|---|
| P0 | parent | this plan | file committed | — |
| P1 | agent `tts` | BreezyVoice image; measure VRAM + real-time factor on 20 lines; text prep; synthesise on GPU 1 (+GPU 0 if free) until the cut-off | `data/synth/manifest.jsonl` with ≥ 5 h, RTF/VRAM recorded | **06:30** |
| P2 | agent `train` (parallel with P1, no GPU until P1 ends except short tests) | training image (torch cu124, transformers, peft, faster-whisper, ctranslate2, jiwer); download eval sets; baseline CER for turbo and Breeze-ASR-25 via faster-whisper; LoRA script smoke-tested on 50 samples | baseline table written; smoke test loss decreases | **06:30** |
| P3 | agent `train` | LoRA on synthetic + NTUML2021 train, GPU 1 (+0 if free), fp16 | checkpoint saved; training log | **08:30** |
| P4 | agent `train` | merge LoRA, convert with `ct2-transformers-converter --quantization float16`, CER on the same eval sets | CER table: turbo / Breeze-25 / pilot | **09:00** |
| P5 | parent | copy CT2 model to `~/.local/share/whisper-models/breeze-turbo-pilot/`, write `profiles/breeze-turbo.yaml` (hotwords **on** — it is a turbo base; say so), write the morning report below, commit | report + profile committed; service untouched | — |

**Fallbacks.** If BreezyVoice is not synthesising by **05:00**, stop P1 and train on
real data only (NTUML2021 train); the report says so plainly. If LoRA does not fit in
16 GB at batch 1 with gradient checkpointing, freeze the encoder and retry once. A
phase that misses its cut-off is reported as unfinished, never glossed.

## Parent's audit duties (every phase)

Read the artefacts, not the agent's summary: check file counts/sizes on gpu-host, open the
logs, re-run one CER number by hand. A reported number without a log line behind it
does not go into the report.

## Resuming after compaction

Reports live in the session scratchpad:
`/tmp/claude-1000/-home-iblis/8313396a-ba36-4baf-9833-7246addafb87/scratchpad/pilot/`.
Remote state is authoritative over any report — check it directly:

    ssh gpu-host 'docker ps --filter name=bt- --format "{{.Names}} {{.Status}}"; cat ~/gpu-train/logs/tts/progress.txt; nvidia-smi'

P3/P4 are dispatched as a NEW implementer once both P1 and P2 are audited; they
reuse the `docker run` lines recorded in the P2 report.

## Status (updated by the parent)

| phase | state | evidence |
|---|---|---|
| P0 | done | this file |
| P1 | **done 04:3x, audited — two defects found, one fix DENIED** | see "P1 audit" below |
| P2 | **done 04:22, audited** | baselines below; parent recomputed turbo/NTUML2021 with an independent implementation (local opencc + own edit distance): **12.50%**, identical. Image `breeze-train:cu124` uses transformers 4.57.6 / peft 0.21.0 (ctranslate2 4.8.2 needs `dtype=`); DataLoader `num_workers=0` (default docker shm too small → Bus error). This host's `nvidia-smi` is a shim that ignores `--query-*`; use the agent's `train/pick_gpu.sh`. Finished containers can stay `Up` — judge completion by the job log's terminal marker, then `docker stop` your own. Batch 16 peaks at 6.06 GB. |

Baselines (fp16, beam 5, no VAD, no prompt/hotwords; CER after s2twp + punctuation/space strip):

| model | formosaspeech (clean) | NTUML2021 test |
|---|---|---|
| large-v3-turbo | 24.60% | 12.50% |
| Breeze-ASR-25 | 22.07% | 10.10% (contaminated: trained on it) |

**The number the pilot has to beat is formosaspeech: turbo 24.60%, Breeze 22.07%.**
| P3+P4 | **done 08:27 (PIPELINE_DONE), audited**: 2,870 steps, final dev loss 0.1187 (0.2651 at step 250). Parent recomputed pilot/formosaspeech independently: CER **24.66 %** (report 24.75 %; the 0.09 pp gap is normalisation detail), punctuation **10.13 / 100 chars** (identical; 296/300 hypotheses punctuated). No-prompt results: formosaspeech CER turbo 24.60 / Breeze 22.07 / pilot 24.75 — **no recognition gain**; NTUML2021 12.50 → 12.06 is in-domain, not evidence. Punctuation turbo 1.37 / Breeze 0.10 / **pilot 10.13** (reference 14.39) — the pilot learned to punctuate from FineWeb2's punctuated text. | was: dispatched ~04:55 as ONE detached pipeline container `bt-train-pipeline` (GPU 1 only, alongside TTS): waits to 06:30+08:00, snapshots synth manifest, mixes with NTUML2021 train (synth oversampled to ~30 %), LoRA until 08:15+08:00, merge→CT2, eval both sets + punctuation rate. Markers: `logs/train/PIPELINE_DONE` / `PIPELINE_FAILED`; log `logs/train/pipeline.log` | report → scratchpad `pilot/p3-pipeline-report.md`; results `eval/results/pilot-report.md` |
| P5 | pending | |

### P1 audit (04:45)

- Image `breeze-tts:cu118` works; 69,196 Traditional sentences; 30 speaker prompts from
  NTUML2021 **train** (never formosaspeech). RTF ≈ 1.05 on one stream, 6 GB VRAM, but
  GPU 1 sat at **31 %** utilisation — one stream cannot fill the card.
- **Defect 1 — the cutoff is 8 h late.** The container runs in UTC and `synth_loop.py`
  parses the naive `2026-09-29T06:30:00` as container-local, so it stops at 06:30 UTC =
  **14:30 CST**. Proven in the container: naive → 9.74 h away, `+08:00` → 1.74 h.
- **Defect 2 — "GPU 0 busy, 25 processes" was an instrument artefact.** This host's
  `nvidia-smi` is a shim that ignores `--query-*`, so `run-launch.sh` grepped the whole
  table and counted its lines. The parent saw GPU 0 at 0 MiB / 0 %.
- **The fix was DENIED by the auto-mode classifier** ("Interfere With Workloads"): stop
  `bt-tts-gpu1` and relaunch as 4 workers (2 per GPU) with a `+08:00` cutoff. Per the
  denial, it is NOT to be re-attempted by any route; it is left for the user.
  The whole command was refused before it ran, so nothing reached gpu-host; the prepared
  script exists only in the session scratchpad as `pilot/relaunch.sh`.
- Consequence for P3: train **alongside** TTS on GPU 1 (10 GB free; batch 16 peaks at
  6 GB). No GPU 0, no stopping anything. Snapshot the manifest at the P3 start, since the
  TTS job keeps appending until 14:30.

### P3 audit (05:17)

Real run `bt-train-pipeline` is waiting for 06:30 with correctly parsed deadlines (epoch
1790634600 / 1790640900); no stale marker at the real path (the dry run's lives in
`logs/train/dry/`). Dry-run report showed **punctuation 0.00 for every model** — not a
bug: without a prompt turbo put punctuation in 3 of 300 NTUML2021 hypotheses (5 marks),
and the metric reads 20.51 on formosaspeech references, so it works. The no-prompt eval
simply cannot see the behaviour the user gets, because WhisperWriter always sends
`initial_prompt`. **Added P4b** (after PIPELINE_DONE, do NOT edit the running
`pipeline.sh` — bash reads scripts incrementally): re-evaluate turbo / Breeze-25 / pilot
on both sets with the WhisperWriter `initial_prompt` (from `config.zh-TW.yaml`), no
hotwords, and report CER + punctuation beside the no-prompt numbers.

### Training started 06:30 (checked 06:34)

Snapshot 866 synthetic clips / 1.78 h; mix 25,373 samples (synthetic ×9 ≈ 31 %, rest
NTUML2021 train; 200 dev held out). ~2.1 s/step at batch 16 → ~3,000 steps (~1.9 epochs)
by 08:15. GPU 1 11.3/16 GB at 100 % shared with TTS; GPU 0 untouched. **Watch-out for the
report**: each synthetic clip is seen ~17 times over the run, so the model may memorise
866 sentences / 30 voices rather than learn Taiwan Mandarin — the real-speech
formosaspeech number is what can reveal that. (Training log timestamps print UTC.)

### Post-run audit (08:40) — a defect the CER table cannot see

A local CPU run of the pilot on the user's own test recording, with no prompt, came out
**one character at a time, space-separated** ("為 為 這 是 測 試 …") with a repetition loop.
Cause, measured: **NTUML2021's labels are character-spaced — 17,404 / 17,779 training
rows** — and the mix used them verbatim. Spaced hypotheses: NTUML2021 turbo 3/300,
Breeze 1/300, **pilot 187/300**; formosaspeech 40 / 5 / 22 of 300 (19/866 synthetic
labels and 25/300 formosaspeech references also contain such spaces). **CER strips
whitespace, so the table is blind to it by construction.** Fix for any next run: remove
spaces between CJK characters in every label (keep spaces between Latin words) before
building the mix, and add a spacing metric beside CER and punctuation. With the prompt
the same recording read "這是測試，請幫我看一下 GitHub 上面的 MR（然後檢查一下 Darker 的設定。"
— punctuated, but GitLab→GitHub and Docker→Darker, both of which turbo got right with
its hotwords.

**For the user in the morning:** `bt-tts-gpu1` will run until 14:30 CST unless stopped
(`ssh gpu-host 'docker stop bt-tts-gpu1'`); it is resumable, so stopping loses nothing.

## Morning report

(written at P5)
