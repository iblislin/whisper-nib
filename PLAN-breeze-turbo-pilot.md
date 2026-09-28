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
| P1 | running (dispatched 03:28, implementer, background) | report → scratchpad `pilot/p1-tts-report.md` |
| P2 | **done 04:22, audited** | baselines below; parent recomputed turbo/NTUML2021 with an independent implementation (local opencc + own edit distance): **12.50%**, identical. Image `breeze-train:cu124` uses transformers 4.57.6 / peft 0.21.0 (ctranslate2 4.8.2 needs `dtype=`); DataLoader `num_workers=0` (default docker shm too small → Bus error). This host's `nvidia-smi` is a shim that ignores `--query-*`; use the agent's `train/pick_gpu.sh`. Finished containers can stay `Up` — judge completion by the job log's terminal marker, then `docker stop` your own. Batch 16 peaks at 6.06 GB. |

Baselines (fp16, beam 5, no VAD, no prompt/hotwords; CER after s2twp + punctuation/space strip):

| model | formosaspeech (clean) | NTUML2021 test |
|---|---|---|
| large-v3-turbo | 24.60% | 12.50% |
| Breeze-ASR-25 | 22.07% | 10.10% (contaminated: trained on it) |

**The number the pilot has to beat is formosaspeech: turbo 24.60%, Breeze 22.07%.**
| P3 | pending | |
| P4 | pending | |
| P5 | pending | |

## Morning report

(written at P5)
