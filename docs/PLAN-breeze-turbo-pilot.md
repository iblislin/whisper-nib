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

1. **The remote GPU machine is shared** (3 logged-in sessions at 03:25). **GPU 1 is ours.**
   GPU 0 may be borrowed only when `nvidia-smi` shows no process from anyone else on it,
   and must be released if one appears. Never kill a process we did not start.
2. Everything lives under **`~/gpu-train/` on the remote GPU machine, mode 700**. Nothing in other
   people's directories; do not touch `~/other-gpu-project` or `~/whisper-server` except to
   *copy* `~/whisper-server/nvlibs/`.
3. **Host Python is 3.6; do not pip-install on the host.** All work runs in Docker.
   Image recipe = `~/whisper-server/Dockerfile`: set `NVIDIA_VISIBLE_DEVICES=all` and
   `NVIDIA_DRIVER_CAPABILITIES=compute,utility` **explicitly**, `COPY nvlibs/` into
   `/usr/lib/x86_64-linux-gnu/` + `ldconfig` (old nvidia-container-cli under-injects).
   Run with the same flags as `~/whisper-server/serve.sh`
   (`--gpus all -e CUDA_VISIBLE_DEVICES=… --device-cgroup-rule=…`). Add a
   `.dockerignore` before the first build.
4. **CUDA 13 does not support the remote GPU (Volta, sm_70).** `nvidia-smi` says 13.0 — that is the
   driver ceiling. Use cu118 (TTS image) / cu124 (training image) wheels.
5. **No bf16 on this GPU (Volta)** — fp16 + loss scaling. No FlashAttention-2.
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

Read the artefacts, not the agent's summary: check file counts/sizes on the remote GPU machine, open the
logs, re-run one CER number by hand. A reported number without a log line behind it
does not go into the report.

## Resuming after compaction

Reports live in a temporary working folder.
Remote state is authoritative over any report — check it directly:

    ssh gpu-host 'docker ps --filter name=bt- --format "{{.Names}} {{.Status}}"; cat ~/gpu-train/logs/tts/progress.txt; nvidia-smi'

P3/P4 are dispatched as a NEW implementer once both P1 and P2 are audited; they
reuse the `docker run` lines recorded in the P2 report.

## Status (updated by the parent)

| phase | state | evidence |
|---|---|---|
| P0 | done | this file |
| P1 | **done 04:3x, audited — two defects found, one fix DENIED** | see "P1 audit" below |
| P2 | **done 04:22, audited** | baselines below; parent recomputed turbo/NTUML2021 with an independent implementation (local opencc + own edit distance): **12.50%** (†, new 12.28%), identical. Image `breeze-train:cu124` uses transformers 4.57.6 / peft 0.21.0 (ctranslate2 4.8.2 needs `dtype=`); DataLoader `num_workers=0` (default docker shm too small → Bus error). This host's `nvidia-smi` is a shim that ignores `--query-*`; use the agent's `train/pick_gpu.sh`. Finished containers can stay `Up` — judge completion by the job log's terminal marker, then `docker stop` your own. Batch 16 peaks at 6.06 GB. |

Baselines (fp16, beam 5, no VAD, no prompt/hotwords; CER after s2twp + punctuation/space strip):

| model | formosaspeech (clean) | NTUML2021 test |
|---|---|---|
| large-v3-turbo | 24.60% | 12.50% †, new 12.28% |
| Breeze-ASR-25 | 22.07% | 10.10% †, new 9.89% (contaminated: trained on it) |

† **Correction of 2026-12-24, for every NTUML2021 CER in this file.** The references of NTUML2021 have a
space between the characters. OpenCC finds no word there, so `s2twp` exchanged words in the output only, and
right words counted as wrong. "New" is the same rule (`eval/cer.py`) on the same stored outputs with these
spaces taken out first, as `score_ctc.py` does since commit 66310061. No prompt: turbo 12.50 → 12.28, Breeze
10.10 → 9.89, pilot 12.06 → 12.01. Prompted: turbo 12.72 → 12.50, Breeze 9.91 → 9.69, r1 14.19 → 14.03, r2
8.33 → 8.12, r3 9.99 → 9.78. So the pilot's in-domain gain over turbo is 0.27 points and not 0.44; no conclusion
rests on it. The formosaspeech numbers do not change. More: `research/metrics-mer.md` §8.

**The number the pilot has to beat is formosaspeech: turbo 24.60%, Breeze 22.07%.**
| P3+P4 | **done 08:27 (PIPELINE_DONE), audited**: 2,870 steps, final dev loss 0.1187 (0.2651 at step 250). Parent recomputed pilot/formosaspeech independently: CER **24.66 %** (report 24.75 %; the 0.09 pp gap is normalisation detail), punctuation **10.13 / 100 chars** (identical; 296/300 hypotheses punctuated). No-prompt results: formosaspeech CER turbo 24.60 / Breeze 22.07 / pilot 24.75 — **no recognition gain**; NTUML2021 12.50 → 12.06 (†, new 12.28 → 12.01) is in-domain, not evidence. Punctuation turbo 1.37 / Breeze 0.10 / **pilot 10.13** (reference 14.39) — the pilot learned to punctuate from FineWeb2's punctuated text. | was: dispatched ~04:55 as ONE detached pipeline container `bt-train-pipeline` (GPU 1 only, alongside TTS): waits to 06:30+08:00, snapshots synth manifest, mixes with NTUML2021 train (synth oversampled to ~30 %), LoRA until 08:15+08:00, merge→CT2, eval both sets + punctuation rate. Markers: `logs/train/PIPELINE_DONE` / `PIPELINE_FAILED`; log `logs/train/pipeline.log` | report → scratchpad `pilot/p3-pipeline-report.md`; results `eval/results/pilot-report.md` |
| P4b | **done 09:27, audited** (turbo prompted formosaspeech recomputed: CER 25.03 % vs 25.12 %, punct 12.47 identical) | `gpu-host:~/gpu-train/eval/results/prompted/report.md` |
| P5 | **done** | Morning report below; profile installed, not activated |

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
  The whole command was refused before it ran — including the heredoc that would have
  written the script locally, so it existed nowhere (an earlier version of this line
  wrongly said it was in the scratchpad).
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

**TL;DR — the pipeline works end to end; the pilot model is not worth using.** Under the
conditions dictation actually runs in (with the `initial_prompt`), it is 2.4 pp worse than
plain turbo on held-out real speech, and its one gain — punctuation — is something turbo
already gets from the prompt. Keep the service as it is. What this night bought is a
proven pipeline and a short list of defects to fix before a real run.

### Results (formosaspeech, 300 real held-out utterances; CER after s2twp + punctuation/space strip)

| model | CER no prompt | **CER with prompt** | punct/100 no prompt | **punct/100 with prompt** |
|---|---|---|---|---|
| large-v3-turbo | 24.60 % | 25.12 % | 1.37 | **12.47** |
| Breeze-ASR-25 | 22.07 % | **21.83 %** | 0.10 | 0.29 |
| pilot | 24.75 % | 27.53 % | 10.13 | 11.34 |

Reference punctuation: 14.39 / 100 chars. NTUML2021 results are in
`gpu-host:~/gpu-train/eval/results/prompted/report.md` but are in-domain for the pilot
(trained on its train split) and contaminated for Breeze, so they decide nothing.
Every headline number was re-derived by the parent with an independent implementation
(local OpenCC + own edit distance): CER within 0.09 pp, punctuation identical.

### What went wrong, in order of how much it cost

1. **Training labels were character-spaced.** NTUML2021 transcribes "字 字 字"
   (17,404 / 17,779 rows) and the mix used it verbatim, so the pilot learned to emit
   spaced characters (187/300 on NTUML2021 vs turbo's 3/300). **CER strips whitespace
   and could not see it**; it surfaced only when the model was run on the user's own
   recording.
2. **Too little synthetic data: 1.78 h, not the 5–30 h planned.** One TTS stream fills
   only ~31 % of one of these GPUs, and "GPU 0 busy" was false — this host's `nvidia-smi` is a shim
   that ignores `--query-*`. The 4-worker relaunch that would have roughly quadrupled it
   was **refused by the auto-mode classifier** ("Interfere With Workloads") and was not
   retried. With 866 clips oversampled ×9, each was seen ~17 times.
3. **The TTS cutoff was 8 h late**: the container runs in UTC and a naive ISO time was
   parsed as UTC. **`bt-tts-gpu1` is still running and will stop by itself at 14:30 CST**
   — stop it any time with `ssh gpu-host 'docker stop bt-tts-gpu1'`; it is resumable.
4. **The first evaluation had no prompt**, so it reported a punctuation win that
   disappears in real use. P4b re-ran it with the dictation prompt.

### If there is a next run

Strip spaces between CJK characters in every label; add a spacing metric beside CER and
punctuation; evaluate with the dictation prompt from the start; get ≥ 20 h of synthetic
audio (4 workers, `+08:00` cutoffs) — which needs the user to approve running on GPU 0 /
relaunching the TTS job, the step the classifier refused. And an idea the numbers point
at: **Breeze-ASR-25 already has the best CER; its only defect is punctuation**, which a
punctuation-restoration pass after it might fix more cheaply than any retraining.

### Round 2 data: 4-worker synthesis (12:34, user-approved)

The user approved GPU 0 ("go with GPU 0, no colleague using it now") after confirming no
colleague was on it; the parent re-checked GPU 0 at 0 MiB / 0 % first. `bt-tts-gpu1`
(which had kept running past the UTC-bug cutoff and reached 3,467 clips ≈ 6.5 h) was
replaced by `bt-tts-g1a`/`g1b`/`g0a`/`g0b`, quarter ranges of the 69,196 sentences,
cutoff **`2026-09-29T17:00:00+08:00`**, launched by `gpu-host:~/gpu-train/tts/relaunch-4w.sh`.
Target ≥ 20 h of synthetic audio. Stop any time: `docker stop bt-tts-g1a bt-tts-g1b
bt-tts-g0a bt-tts-g0b` (resumable).

### Content problem found in the corpus (12:42) — synthesis stopped

A worker's log showed the corpus contains **explicit sexual text, some involving minors**
— FineWeb2 is raw web crawl and P1 never content-filtered it. Measured (counts only): a
crude explicit-term probe hits 903 of 69,006 sentences (1.31 %), 310 of them together
with a minor-related term; 248 of the 3,722 synthesised clips; **3 of the 866 clips in
last night's training snapshot** (so the pilot model saw them ×9 — experimental, never
activated). Script was fine: 99.8 % Traditional — the Simplified in the log is
BreezyVoice's internal form.

All four workers were stopped at 12:43. Fix dispatched: rebuild the corpus with
**C4-style document-level filtering** (drop the whole page if it contains any LDNOOBW
`zh` term, plus a parent-supplied explicit list), prove it with a positive control on the
old corpus, move dropped clips to `data/quarantine/` (deletion is the parent's call after
seeing counts), and resume 4 workers on the clean corpus into `data/synth2/`, cutoff
17:00+08:00. **Rule for any future run: web-crawl text is filtered per document before it
is used, never per sentence and never after synthesis.**

### Clean corpus and resumed synthesis (13:04, audited)

C4-style document filter: LDNOOBW `zh` (319 lines) + the explicit list, both scripts →
160,813 FineWeb2 documents seen, **103,335 dropped (64.3 %)**, 69,854 sentences kept in
`sentences.clean.txt`. Parent's independent probe: old corpus 800 explicit hits (252 with
a minor-related term) → clean corpus **0 / 0**. Old synthetic set purged to 775 clips /
1.40 h; 2,947 wavs moved to `data/quarantine/wav/` (**deletion awaits the user**).
Workers `bt-tts-c1a/c1b` (GPU 1) and `c0a/c0b` (GPU 0) write to `data/synth2/`, cutoff
17:00+08:00; all four confirmed producing 8 min in, both GPUs 100 % at ~13 GB. Measured
rate ~2.8 h of audio per hour → **~12 h** expected by 17:00 plus the 1.4 h kept.

**Over-filtering, measured:** LDNOOBW's single-character entries (性, 奶, 乳, 幹 …) drop
any document containing them, so every sentence with 性能 / 屬性 / 特性 / 重要性 / 相容性
went from 0.42 % of the corpus to **0.00 %** — the technical vocabulary this user dictates.
Better next time: apply single-character entries only inside explicit multi-character
matches, keep multi-character entries as document-level drops.

### User decisions 13:1x, and what was done

- **Delete the quarantine** — done: `data/quarantine/` (2,947 wavs + dropped-paths list)
  removed, and the two files carrying the same explicit text (old `data/text/sentences.txt`,
  `data/synth/manifest.jsonl.pre-filter`) removed too; the 775 kept clips were verified
  present before and after.
- **Fix the over-filtering now** — dispatched: stop `bt-tts-c*`, rebuild as
  `sentences.clean2.txt` using LDNOOBW entries of ≥ 2 characters only (single characters
  no longer used alone) + the explicit list, three controls (explicit 0; explicit+minor 0;
  性能/屬性-compounds **> 0**), resume into `data/synth3/` as `bt-tts-d*`, cutoff 17:00.
- **Run round 2 after 17:00, with the fixes.**

### Refilter done (13:31, audited)

`sentences.clean2.txt`: 69,309 sentences; LDNOOBW entries of ≥ 2 characters (293) + the
explicit list; documents dropped 13.3 % (was 64.3 %). Parent's independent controls:
explicit **0**, explicit+minor **0**, 性能/屬性-compounds **0.55 %** (was 0.00 %). Workers
`bt-tts-d1a/d1b/d0a/d0b` producing into `data/synth3/`, cutoff 17:00+08:00.
**Trap for round 2:** `synth3/manifest.jsonl` begins with **913 seed rows** — ordinary-
looking clip rows plus a `source` key, audio resolvable under `synth3/` — that DUPLICATE
clips in `synth/` and `synth2/`. Merging the three manifests naively counts them twice:
drop `synth3` rows that have `source`, then dedupe the whole mix by text.

### Round 2 design (dispatch after synthesis stops at 17:00)

- Data: `synth/` + `synth2/` + `synth3/` manifests as they stand after the cutoff, plus
  NTUML2021 train. **Strip spaces between CJK characters in every label** (keep spaces
  around Latin words) before building the mix. No oversampling unless synthetic < 30 %.
- Train LoRA on turbo as before; use both GPUs only if the existing script can do DDP
  cleanly, otherwise GPU 1. Stop at 19:40+08:00.
- Evaluate **with the dictation prompt and without**, reporting CER, punctuation per
  100 chars, and a **spacing metric** (share of hypotheses containing CJK-space-CJK), on
  formosaspeech and NTUML2021 test, beside the three existing models.
- Deliver as `profiles/breeze-turbo-r2.yaml`, not activated; the parent also runs it on
  the user's test recording locally before calling it usable.

### Round 2 dispatched (17:05)

Synthesis stopped at 17:00 (0 workers running; synth 775 / synth2 1,167 / synth3 7,269
rows incl. 913 seed duplicates). Round-2 agent: mix without seed rows + dedupe by text,
**CJK-space stripping on every label** (unit-tested, post-clean spaced share must be 0),
LoRA to `19:40+08:00` (DDP only if contained), CT2 → `models/r2-final-ct2/`, eval with and
without the prompt + spacing metric, one table vs turbo / Breeze / r1 in
`eval/results/r2/report.md`. Container `bt-train-r2*`; markers `logs/train/R2_DONE` /
`R2_FAILED`; log `logs/train/r2-pipeline.log`. Report → scratchpad
`pilot/r2-train-report.md`.

### Round 2 audit (17:34)

Training since 17:29 on **both GPUs (DDP)**, 8.1 GB each, only our two processes; the
real marker path is `logs/train/r2/R2_DONE` (the dry run's is `logs/train/r2/dry/`).
Mix: 7,410 synthetic clips / **14.26 h** after dedupe (913 seed rows excluded, 888 more
duplicates removed) ×2 oversampled + 17,579 real = 32,399 rows, 45.7 % synthetic.
**Label cleaning verified by the parent with a two-sided control**: the round-1 mix file
reads 17,377 / 25,373 spaced labels with the same checker, the round-2 mix reads
**0 / 32,399** and its dev set 0 / 200. (A first attempt at this check scanned the wrong
paths and printed nothing; that empty result was treated as void, not as "clean".)

### Round 2 results (19:51, audited)

1,669 DDP steps (2 GPUs × batch 16), final dev loss 0.1322. Parent re-derived the
headline cell independently: r2 prompted formosaspeech CER **26.28 %** (report 26.36 %).

| formosaspeech (held-out real) | CER no prompt | **CER prompted** | punct prompted | **spaced prompted** |
|---|---|---|---|---|
| turbo | 24.60 % | 25.12 % | 12.47 | 2.67 % |
| Breeze-ASR-25 | 22.07 % | **21.83 %** | 0.29 | 5.00 % |
| r1 pilot | 24.75 % | 27.53 % | 11.34 | 9.33 % |
| **r2** | 27.05 % | 26.36 % | 10.49 | **1.33 %** (parent's stricter regex: 0 %) |

NTUML2021 test: r2 **8.33 %** (†, new 8.12) prompted vs turbo 12.72 % (†, new 12.50) — but in-domain (same course,
same lecturer as its train split), so it is not evidence of general gain.

**Reading.** Round 2 fixed every formatting defect round 1 had (spacing, repetition,
punctuation) and on the user's own recording with prompt + hotwords it produced the
sentence exactly right — Docker recognised unaided, GitLab via the hotwords. But on
general held-out speech it is still 1.2 pp worse than turbo and 4.5 pp worse than
Breeze-ASR-25. The large in-domain gain with a held-out loss is the shape of a model
that has learned one lecturer and one TTS voice set rather than Taiwan Mandarin. The
honest next measurement is the user's own voice: `recordings/` has been saving since
this morning, but it has no reference transcripts — a fair comparison needs the user to
correct, say, 30 of them by hand.

Delivered: `~/.local/share/whisper-models/breeze-turbo-r2/` (sha256 `cde1fec8…`),
`profiles/breeze-turbo-r2.yaml` — **installed, not active**; service unchanged.

### Why more data did not help: it is one speaker (2026-09-30, measured)

Question from the user: does the data need to be larger? Round 2 had 8× the synthetic
audio of round 1 and did no better on held-out speech, so size was not the evident
bottleneck. Speaker-embedding check (SpeechBrain ECAPA `spkrec-ecapa-voxceleb`, cosine,
average-linkage clusters cut at 0.25), with a multi-speaker control:

| set | mean cos | median | clusters | largest cluster |
|---|---|---|---|---|
| control: formosaspeech (100) | 0.24 | 0.20 | 7 | 50 % |
| TTS speaker prompts (30) | 0.50 | 0.49 | **1** | **100 %** |
| NTUML2021 train (200) | 0.40 | 0.40 | 4 | **98 %** |
| prompts vs NTUML2021 | 0.44 | 0.45 | — | — |

**Both rounds were trained on essentially one voice** — the NTU 2021 ML lecturer: the
real data is his course, and `prepare_prompts.py` took "the first 30 clips" of a shuffled
NTUML2021 stream, so the files named `spk000`–`spk029` are 30 *clips* of him, not 30
speakers. That matches the result shape exactly: a large gain on his voice (NTUML2021
12.72 → 8.33 %; †, new 12.50 → 8.12), a loss on everyone else's. **Next round: more speakers, not more hours**
— prompts chosen one per speaker from a multi-speaker set with speaker ids (Common Voice
zh-TW), multi-speaker real data mixed in to dilute NTUML2021, and never formosaspeech
(it is the held-out eval set). Details: `gpu-host:~/gpu-train/analysis/speakers/`.

### Round 3 (started 2026-09-30 14:0x, user-approved)

**Data source check first:** the official `mozilla-foundation/common_voice_17_0` no longer
carries zh-TW (404; `16_1` answers 401). The mirror **`fsicoli/common_voice_17_0`** still
has zh-TW audio and train/dev/test/other transcripts. Third-party, but Common Voice is CC0,
so redistribution is lawful; integrity is checked on the data itself (row counts, decodable
audio, speaker counts, train∩test speaker overlap = 0) since there is no official copy to
hash against.

Phase A (dispatched): CV zh-TW → 16 kHz manifests with `speaker = client_id`; ≤ 300 prompts,
**one per speaker**, from CV train only; **ECAPA diversity gate** vs the old 30 prompts
before any synthesis; 4 workers `bt-tts-e*` into `data/synth4/`, cutoff 18:30+08:00.
Phase B (after): mix = synth4 + CV zh-TW train + NTUML2021 capped as a minority; the
single-speaker synth/synth2/synth3 are left out; eval adds **CV zh-TW test** (speaker-
disjoint from train) with all baselines. Both GPUs, each checked idle before launch.

### Round 3 phase A audit (14:23)

CV zh-TW (mirror): train 7,113 clips / 175 speakers / 6.48 h, dev 4,982 / 273 / 4.68 h,
test 4,982 / **1,210** / 5.17 h; 0 missing; **train∩test speakers = 0**. Prompts: 156, one
per speaker (3.0–7.5 s). ECAPA gate: new prompts mean cos 0.147, 40 clusters, largest
21.8 % vs old prompts 0.496 / 1 / 100 % — passed. Parent's own check on the *output*:
the first 261 new synth4 clips use **121 distinct speakers**, the most frequent at 1.9 %.
Workers `bt-tts-e*` producing, cutoff 18:30+08:00, ~3.2 h audio/h expected.
**Watch-outs:** GPU 1 at 15.9 / 16.4 GB (a worker may OOM; resumable); `synth4/manifest.jsonl`
starts with **7,176 seed rows** (with `source`) that are the old single-speaker clips —
phase B must drop every row that has `source`.

### Round 3 phase B dispatched (18:3x)

Synthesis ended cleanly at 18:30 (4 workers exit 0, no OOM): **6,005 new clips, 14.12 h,
156 speakers**. Mix: synth4 rows without `source` + CV zh-TW train (7,113 / 175 speakers)
+ NTUML2021 capped at 3,000; dev = 300 CV dev clips; label-clean gate; LoRA fresh from
turbo, DDP, deadline 21:15+08:00. Eval adds **CV zh-TW test (300, speaker-disjoint)** with
all five models, prompt and no prompt. Markers `logs/train/r3/R3_DONE|R3_FAILED`; report
`eval/results/r3/report.md`.

### Round 3 results (21:35, audited)

1,793 DDP steps; final dev loss 0.1783 (CV dev). Mix audited by audio path: synth4 5,818
+ CV train 7,113 + NTUML2021 3,000, **0 rows** from the single-speaker synth/synth2/synth3,
0 seed rows, 0 spaced labels.

| CER, prompted | formosaspeech | NTUML2021 test | **CV zh-TW test** |
|---|---|---|---|
| turbo | 25.12 % | 12.72 % †, new 12.50 | 9.29 % |
| Breeze-ASR-25 | **21.83 %** | 9.91 % †, new 9.69 (contaminated) | 7.87 % |
| r1 | 27.53 % | 14.19 % †, new 14.03 (in-domain) | 11.33 % |
| r2 | 26.36 % | 8.33 % †, new 8.12 (in-domain) | 9.91 % |
| **r3** | 27.54 % | 9.99 % †, new 9.78 (in-domain) | **6.50 %** |

Parent's checks: r3 prompted CV CER recomputed independently — **6.50 %**, identical;
sentence leakage CV test→train **1 / 300**. **Refuted hypothesis:** r3 is not worse only on
long formosaspeech clips — it trails turbo in every length bucket (< 30 s 11.63 vs 9.55 %;
30–60 s 21.32 vs 18.82 %; ≥ 60 s 39.19 vs 36.69 %). The reading that fits: CV test shares
CV train's recording style and sentence type, so r3's win there is partly in-domain;
formosaspeech is a different source, and there it does not win.

**New defect the tables cannot see — doubled punctuation and loops.** Hypotheses with a
doubled mark (`，，`, `：：` …) on formosaspeech: r2 20 → 15 /300 (no prompt → prompt),
**r3 53 → 97 /300**; training labels only 63 / 5,818 synthetic (mostly ellipses), so it is a
decoding degeneration, amplified by the prompt. On the user's Avro recording: prompt +
hotwords → a loop with Avro lost; no prompt + hotwords → correct. Untested hypothesis:
the prompt's ASCII punctuation clashes with the full-width style learned from CV.

Delivered: `~/.local/share/whisper-models/breeze-turbo-r3/` (sha256 `f9dc564c…`),
`profiles/breeze-turbo-r3.yaml` — installed, **not active**, marked not for daily use.
**None of the three rounds is yet a better dictation model than what runs today**; the
missing measurement is the user's own voice with reference transcripts.

### Round 3 in use, and the prompt question (2026-10-01)

The user switched to `breeze-turbo-r3`, weighing its defect against Breeze-ASR-25's
missing punctuation; the profile turns `initial_prompt` off because "none" measured best.
Prompt variants on r3 (no hotwords), CER / doubled-punctuation outputs per 300:

| prompt | formosaspeech | CV zh-TW test |
|---|---|---|
| **none** | **25.67 % / 53** | **6.50 % / 0** |
| base, ASCII punctuation | 27.54 % / 97 | 6.50 % / 7 |
| base, full-width punctuation | 27.60 % / 97 | 8.08 % / 10 |
| 「以下是繁體中文的口述紀錄」 | 26.94 % / 64 | 6.50 % / 0 |

The full-width/ASCII-clash hypothesis is **refuted** (identical 97). The prompt itself
provokes the doubling, more as it gets longer. Results: `gpu-host:~/gpu-train/eval/results/r3-prompts/`.

### Why r3 punctuates so heavily (2026-10-01, measured on the r3 training mix)

Per 100 characters — synthetic (FineWeb2 web prose, 60 % of training characters):
！0.30 ，5.07 。3.07; CV zh-TW (23 %): 0.12 / 0.42 / 0.01; NTUML2021 (16 %): 0.00 / 0.06 /
0.00. So r3 learned its punctuation almost entirely from written web text, read aloud by
TTS that pauses at commas — plausibly "pause → comma" in natural speech, an excess of ！,
and, because every synthetic clip is ONE sentence ending in one mark, "one 。 per clip,
commas inside", hence commas where periods belong in long dictation. (Inference from the
table, not separately tested.) In use it is fixed after decoding by `collapse_punctuation`
and `exclamation_to_period` (commit `831996c`); the user judged r3 + those filters clearly
better than Breeze-ASR-25, whose CER is slightly lower but which emits almost no
punctuation. **For a round 4:** build synthetic clips of several sentences each, and map
！→。 in the synthetic labels at the source.

### Round 3.1 — U+FFFD and doubled punctuation (planned 2026-10-22, run overnight)

**Problem.** In the user's journal, U+FFFD appears in 81 of 3,521 lines decoded by r3
(2.3 %) and in 0 of 506 lines before r3 went live; it sits almost always beside
punctuation (`）�，`, `，�，`, `？�？`), i.e. inside r3's doubled-punctuation runs. Base
turbo and Breeze use the same byte-level tokenizer without this, so it is ours.

**Suspected causes found in `train/train_lora.py`:**
1. **Train/inference mode mismatch.** Labels are tokenised in `<|notimestamps|>` mode
   only, but faster-whisper decodes with `without_timestamps=False` by default, and
   WhisperWriter never sets it. faster-whisper splits output at timestamp tokens and
   decodes each segment separately, so a timestamp placed between the bytes of one
   character yields U+FFFD on both sides. The LoRA never saw a timestamp.
2. Labels keep the leading `<|startoftranscript|>`; HF's reference fine-tune strips it
   (the model then learns SOT→SOT). Probably minor.
3. **Found while implementing r3.1, and likely the bigger one: r3 never trained with
   `<|zh|><|transcribe|>`.** In transformers 4.57.6 `WhisperProcessor.from_pretrained(...,
   language="zh", task="transcribe")` returns a fast tokenizer whose post-processor
   ignores the prefix, so every r3 label was `[SOT, notimestamps, text, EOT]` and the
   decoder context `[SOT, SOT, notimestamps, …]` — while faster-whisper prompts
   `[SOT, zh, transcribe]`, a context r3 never saw. Measured in the training container
   (r3 ids `[50258, 50364, …]`); `set_prefix_tokens(language=, task=)` or explicit ids
   fix it. r3.1 builds labels from explicit ids: `[zh, transcribe, notimestamps, text,
   EOT]` and `[zh, transcribe, <|0.00|>, text, <|T|>, EOT]`.

**Inference-only A/B** (r3, newest 1,000 recordings, local GPU, counts only): see
"Round 3.1 results" below.

**r3.1 changes** (everything else identical to r3: same mix, LoRA r=32, fresh from
`openai/whisper-large-v3-turbo`, 2-GPU DDP):
1. ~50 % of samples get timestamp-format labels: `<|0.00|>text<|T|>`, T = clip duration
   rounded to 0.02 s; the rest keep `<|notimestamps|>`.
2. Strip the leading `<|startoftranscript|>` from labels.
3. Label normalisation + hard gate before training: no U+FFFD, no run of ≥2 marks from
   `，。：；！？、`, ！→。 (the user's rule; synthetic text was 0.30 ！ per 100 chars).
4. ~30 % multi-sentence samples: concatenate 2–3 synthetic clips (≤28 s total, 0.3 s
   silence between) with labels joined, so the model stops learning "one 。 per clip".
5. Eval: formosaspeech + CV zh-TW test, r3 and r3.1, **both decode modes**, adding
   U+FFFD rate and doubled-punctuation rate to CER (CER strips punctuation, so it is
   blind to both defects).

The user's live model is NOT switched; they decide after reading the results.

### Round 3.1 — measured on the user's own recordings (2026-10-22, before r3.1 finished)

r3 on the newest 1,000 of the user's recordings (CPU int8 on the remote GPU machine, standing approval for
recordings there; counts only):

| r3 decode | hotwords | U+FFFD lines / chars | doubled-punct lines | ！ |
|---|---|---|---|---|
| timestamps (live) | yes | 20 / 63 | **180** | 496 |
| no timestamps | yes | 11 / 24 | 77 | 306 |
| timestamps (local fp16) | no | 4 / 4 | 2 | — |

**The hotwords are the main trigger**, not the decode mode: the same prompt-region effect
measured for `initial_prompt` on 2026-10-01. r3 (and r3.1) never trained with anything in
the `<|startofprev|>` region, so any prompt destabilises it. Dropping timestamps halves
the defects but does not remove them. Hence round 3.2.

### Round 3.1 results (finished 2026-10-22 23:28; public sets, no prompt, 300 each)

1,793 steps, final train loss 0.1738. Full table: `gpu-host:~/gpu-train/eval/results/r31/REPORT.md`.

| model, decode | formosaspeech CER | U+FFFD lines/chars | doubled-punct lines | ！ | CV test CER |
|---|---|---|---|---|---|
| r3, timestamps | 25.84 % | 17 / 43 | 72 | 190 | 6.50 % |
| r3, no timestamps | 25.29 % | 21 / 55 | 34 | 94 | 6.33 % |
| r3.1, timestamps | 27.41 % | **2 / 2** | **14** | **0** | 6.79 % |
| r3.1, no timestamps | 26.73 % | 2 / 18 | 15 | 0 | 6.75 % |

The defects drop sharply (U+FFFD lines 17→2, doubled 72→14, ！ gone) at a CER cost of
about +1.5 pt on formosaspeech and +0.3 pt on CV. Note: these numbers are without the
hotwords prompt, which is what triggers the defects in daily use — the user-recording pass
with hotwords is the deciding measurement.

**On the user's 1,000 newest recordings with the live hotwords** (CPU int8 on the remote GPU machine, counts only):

| model, decode | U+FFFD lines | doubled-punct lines | ！ |
|---|---|---|---|
| r3, timestamps (live) | 21 | 183 | 760 |
| r3, no timestamps | 10 | 96 | 333 |
| **r3.1, timestamps** | **1** | **1** | **0** |
| r3.1, no timestamps | 1 | 2 | 0 |

So r3.1 fixes both defects even WITH the hotwords prompt, without prompt-conditioned
training: the decisive fix was the label prefix (`<|zh|><|transcribe|>`), not r3.2's prompt
conditioning. `local.without_timestamps` is not needed for r3.1.

**CER on the 22 labelled user clips (local fp16, hotwords, timestamps) — BIASED, do not use
to rank:** r3 20.88 % (one 5-char clip hallucinated +46 chars under hotwords; without it
~7.5 %), r3.1 16.47 % (no hallucination, but more errors elsewhere: Han 33 vs ~11, Latin
33 vs 16). The references were made by correcting r3's own drafts, so every accepted clip
equals r3's output verbatim and r3's acceptable variants survive in edited ones — the set
structurally favours r3. An unbiased personal eval needs references typed or corrected
from a model-neutral starting point. The public-set CER (+1.5 pt) is the fair number.

### Round 3.2 results (finished 2026-10-23 ~02:00; public sets, 300 each, beam 5, VAD off)

Full table incl. the both-mode rows: `gpu-host:~/gpu-train/eval/results/r32/REPORT.md`.

| model (timestamps) | hotwords | formosaspeech CER | U+FFFD lines | doubled lines | ！ | CV test CER |
|---|---|---|---|---|---|---|
| r3 | no | 25.84 % | 17 | 72 | 190 | 6.50 % |
| r3.1 | no | 27.41 % | 2 | 14 | 0 | 6.79 % |
| **r3.2** | no | **26.71 %** | **0** | **4** | 0 | 6.75 % |
| r3 | yes | 47.22 % | 146 | 172 | 205 | 6.66 % |
| r3.1 | yes | 41.43 % | 53 | 48 | 0 | 6.91 % |
| r3.2 | yes | 42.96 % | 37 | 22 | 0 | 6.62 % |

Without hotwords r3.2 is the best of the three. **With hotwords, formosaspeech CER jumps
13–21 pt for every model** while CV test barely moves (≤0.2 pt). formosaspeech clips are
long (~50 s, so several 30 s windows each re-fed the hotwords); CV clips are short, like
dictation.

**Base turbo shows the same jump — this part is the hotwords mechanism, not our
training** (`mobiuslabsgmbh/faster-whisper-large-v3-turbo`, formosaspeech, timestamps):

| base turbo | CER | U+FFFD lines | clips with a ≥3× repeat loop | Latin words in output |
|---|---|---|---|---|
| no hotwords | 24.56 % | 1 | 7 | 54 |
| live hotwords | **41.14 %** | **24** | **60** | **390** |

Not plain truncation (total output chars 0.93→1.00 of reference; only 6 clips under 60 %):
a long English term list in `<|startofprev|>` pushes the decoder into repetition loops and
into writing English on long audio, and U+FFFD appears as a by-product. The terms
themselves do not appear in the output. Short clips (CV test, and the user's dictation:
r3.1 has 1 U+FFFD line in 1,000) are barely affected. **Open question for the user:** a
much shorter hotwords list (only terms actually mis-heard) for long dictations.

### Night of 2026-10-22 — conclusion

**On the user's 1,000 newest recordings with the live hotwords** (CPU int8 on the remote GPU machine, counts
only; kept in `gpu-host:~/gpu-train/eval/results/user-recordings-counts/`; the recordings
themselves were shredded from the remote GPU machine on 2026-10-23 ~03:00):

| model, timestamps | U+FFFD lines | doubled-punct lines | ！ |
|---|---|---|---|
| r3 (live) | 21 | 183 | 760 |
| r3.1 | 1 | 1 | 0 |
| **r3.2** | **0** | **0** | **0** |

**Recommendation: r3.2** (`whisper-profile breeze-turbo-r32`). It removes both defects at
the model level even under the hotwords prompt, and on public sets has the best
no-hotwords CER of the three fine-tunes after r3 (26.71 % vs r3 25.84 % on formosaspeech;
CV test 6.75 % vs 6.50 %) — a small CER cost against r3, not yet measured fairly on the
user's own voice (the labelled set is biased toward r3). The post-processing filters
(`collapse_punctuation`, U+FFFD removal, `exclamation_to_period`) can stay on as a safety
net; they are no-ops when nothing fires. Not switched — the user decides.

Root causes, in order of effect: (1) r3's labels lacked `<|zh|><|transcribe|>` (fast
tokenizer ignored the prefix) — fixed in r3.1, the biggest win; (2) never trained with a
prompt — fixed in r3.2; (3) timestamp-mode mismatch — fixed in r3.1, smaller. Separately,
a long hotwords list degrades ANY turbo on long (>30 s) audio — see the base-turbo table.

### Round 3.2 — prompt-conditioned training (queued behind r3.1, same night)

r3.1's label changes, plus: ~50 % of training samples carry a `<|startofprev|>` prompt in
the decoder input, loss-masked (-100) — half of those a hotword-style term list (random
subset/order of a technical vocabulary that includes the live hotwords), half the text of
another training sample (OpenAI's previous-context conditioning). Prompt ≤ 223 tokens.
Evaluated like r3.1, plus on the user's 1,000 recordings with the live hotwords.

### Round 4 (2026-12-11) — results and decisions

r3.2's recipe plus the maintainer's own 312 labelled clips (39.5 min, 4 copies in the mix); on the
maintainer's 50-clip eval set CER 5.98 % → 4.07 %, on the public sets slightly worse than r3.2
(formosaspeech 27.37 % vs 26.71 %). Full results, the hotwords and prompt-budget findings and the
decisions of the day are in [`r4-results.md`](r4-results.md) (zh-TW); preparation in
[`r4-prep.md`](r4-prep.md).

### State left behind

- Workstation: pilot model at `~/.local/share/whisper-models/breeze-turbo-pilot/`
  (sha256 `2da490a1…`), profile `profiles/breeze-turbo.yaml` — **installed, not active**.
  The service is still on `breeze`, as it was before the user went to sleep.
- The remote GPU machine (`~/gpu-train/`, mode 700, **58 GB** measured, plus images `breeze-tts:cu118`
  13.2 GB and `breeze-train:cu124` 10.5 GB): datasets, 69,196 sentences, the synthetic audio, eval results,
  the adapter checkpoints. GPU 0 was never used. All `bt-train-*` containers have
  exited; only `bt-tts-gpu1` still runs.
