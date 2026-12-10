# Unbiased evaluation set — design

## Intent

Compare the live model (r3.2) against round 4 (r4) fairly. The 230 labelled clips
cannot do it: each reference was produced by correcting a model draft, so they favour
whichever model drafted them. This set's references are written **without ever seeing
a model's output**.

## Goals / non-goals / anti-goals

- Goal: ~50 clips with trusted references — ~35 free dictation, ~15 read-aloud.
- Goal: one command scores any profile on the set (CER + key-term hit rate).
- Non-goal: training data. Nothing here is ever fed to a fine-tune.
- Anti-goal: any model transcript of an eval clip shown to the user before the
  reference is saved. That would silently recreate the bias this set exists to remove.
- Anti-goal: touching the running WhisperWriter service.

## Approaches considered

- **A. Standalone Qt recorder** — record fresh clips, type the reference. Clean, but
  free dictation "for the sake of recording" is less natural.
- **B. Blind listening to existing recordings** — every dictation is already saved
  (`recordings/index.tsv`: `wav`, transcription latency in seconds, `text`); play an unlabelled one and
  type what was said, transcript hidden. Most realistic.
- **C. Eval mode inside WhisperWriter** — rejected: modifies the live service and
  blocks real dictation while on.

**Chosen (user, 2026-11-26): A + B in one Qt tool** — B for the free-dictation part,
A's read-aloud mode for the scripted part.

## Design

### Tool: `bin/whisper-evalset` (Qt, local only)

Two modes, chosen at start:

1. **Listen** (free dictation, target 35)
   - Sampler picks from `index.tsv` rows whose wav exists and is **not** in
     `corrections.jsonl` (i.e. never labelled). The `text` column is never read into
     the UI — only `wav`. Clip length comes from the wav header; column 2 is
     transcription latency, not audio length (corrected 2026-11-26, Task 1 review).
   - Length stratification (my call — long audio is a known weak spot): about
     15 clips of 3–10 s, 12 of 10–30 s, 8 over 30 s. Fixed random seed so a resumed
     session continues the same queue.
   - UI: play / replay / ±3 s seek, a text box, Save, **Skip** (silence, noise,
     someone else talking, can't make it out), Quit. Progress `n / 35`.
2. **Read-aloud** (target 15)
   - Sentences from tracked `src/whisperwriter/evalset/read_script.txt` (`eval/read_script.txt` until #18) (I write them; no private
     content; dense in glab, snippet, K8s, MCP, ticket, repo, spec, Avro, etc.).
   - UI: shows the sentence; Space starts/stops recording (16 kHz mono, same device
     as WhisperWriter); replay; Re-record; Save. Reference = the sentence, editable
     in case the user deliberately said it differently.

### Storage

- `recordings/evalset/` mode 700, wav files mode 600; listen-mode wavs are
  **hard links** to the originals, read-aloud wavs are new files.
- `recordings/evalset/evalset.jsonl`, one line per clip:
  `{id, kind: "free"|"read", wav, source_wav, duration, ref, created}`.
- Gitignored like the rest of `recordings/`. Never uploaded anywhere.
- The r4 data builder must exclude every `source_wav` / `wav` listed here (add an
  assertion there, not just a filter).

### Scorer: `bin/whisper-evalset-score <profile>...`

- Loads each profile's model locally (same overlay logic as `whisper-profile`),
  transcribes every eval clip with that profile's full config (hotwords, OpenCC,
  replacements), writes results to `recordings/evalset/runs/<profile>-<ts>.jsonl`.
- Reports per profile and per kind: CER (Han + Latin chars, punctuation and spacing
  normalised), key-term recall (terms from the read script + hotwords), and count of
  U+FFFD / repetition-loop outputs. Prints numbers only, never transcripts.
- Runs with the service stopped or on the second GPU budget — decide at plan time
  after checking VRAM.

## Left to the builder

- Audio playback library (reuse whatever the correction popup / WhisperWriter use).
- Exact CER normalisation, as long as it is identical for every profile.

## Amendments, 2026-12-11

- **Saved clips can be corrected.** Both windows list the clips saved so far (「已完成」);
  opening one plays it and loads its text, and 「更新」 re-saves it. `evalset.jsonl` stays
  append-only: an update or a withdrawal appends a new version of the row (same `id`, `rev`
  one higher, `edited_from` = the `<id>#<rev>` it replaces, a new `created`; a withdrawal adds
  `withdrawn: true`). Every reader sees only the latest version of each clip; a row without
  `rev` is revision 1. A withdrawn clip returns to the listen queue (a new label is a new
  clip with a new id) but its recording stays in `store.eval_wavs()`, so the r4 training set
  stays disjoint from it.
- **Mis-click guard.** Saving a clip longer than 20 s with the draft left within 2 characters
  of itself asks for confirmation first.
- **No filler words.** References are typed without them (a hint under the box says so).
  `metrics.strip_fillers` removes the interjections 嗯 呃 欸 誒 喔 哦 噢 唉 啊 anywhere, and
  the hedge words 那個 這個 就是 然後 only before a pause mark or when repeated; the scorer's
  primary `CER` strips both sides, `CER(kept)` leaves them in.
