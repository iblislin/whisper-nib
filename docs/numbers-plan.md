# Arabic digits in transcripts — three-layer plan

Status: plan, 2026-12-05 (user request). Problem: the model sometimes writes Chinese numerals
(三百二十五) or spelled English numbers (twenty five) where Arabic digits are wanted.

## Layer 1 — prompt (only where a prompt is in use, and only after measuring)

- The fine-tuned profiles run with **`initial_prompt: null`** on purpose (`profiles/
  breeze-turbo-r3*.yaml`): on r3 every measured prompt raised CER and doubled punctuation.
  r3.2 (the live model, also the MSI's `ggml-breeze-turbo-r32`) was trained with ~50 % prompt
  conditioning, but its profile still disables the prompt; no r3.2 measurement with a prompt
  exists.
- So a digit-bearing style demo (e.g. adding 「第 3 輪」「2026 年」「30%」「v0.2.0」 to the base
  prompt) is **not** applied blind. Measure first on the eval set + a number-heavy subset:
  r3.2 with none / base / base+digits; adopt only if CER and the doubling count do not get worse.
- Where the base turbo model is used (API mode against the remote GPU server running
  large-v3-turbo), the base prompt is already active; adding digits there is low risk but still
  measured on the same clips.
- Open question found while planning: `config.zh-TW.windows.yaml` keeps the base prompt ON while
  the MSI bundles r3.2, whose Linux profile turns it OFF — decide which is intended.

### Layer 1 acceptance criteria and rollout (user, 2026-12-06)

**Measurement** (the remote GPU machine, GPU 1 only — GPU 0 belongs to other users; the user allowed it):
r3.2 (`breeze-turbo-r32`) over the whole eval set, each clip decoded three ways — arm N no
prompt, arm B the shipped base prompt, arm D the base prompt plus Arabic-digit examples — same
decoding settings otherwise. Report per arm: CER (with the eval set's own normalisation),
punctuation doubling count, and, on a number-heavy subset, the share of numbers written as
Arabic digits. Paste the raw numbers and the per-clip differences that drive the verdict.

**Verdict, exactly one of:**
1. **Keep the prompt** — B is not worse than N on CER and doubling. Nothing changes.
2. **Remove the prompt** — B is worse than N on CER or doubling (beyond clip-to-clip noise,
   stated with the numbers).
3. **Add the digit examples** — D is not worse than B (or than N, if N wins over B) on CER and
   doubling, and D writes more numbers as Arabic digits on the number-heavy subset.

**Rollout for verdict 2 or 3: a configuration upgrade step, never a blind overwrite.**
- It is a change of a default's CONTENT, not of the file's shape, but it uses the same
  versioned chain (`src/whisperwriter/config_upgrade.py`, a new schema version and one new step): the chain
  is what runs exactly once per file and records that it ran.
- The step changes `model_options.common.initial_prompt` ONLY when the stored value is,
  character for character (leading/trailing whitespace ignored), one of the prompts this fork
  has shipped as a default — the Linux template's and the Windows MSI's, every released version
  of each, listed as data in the step. Then: verdict 2 sets it to null (removed cleanly);
  verdict 3 sets it to the new default with the digit examples.
- Any other value — edited by the user, empty, null, or a profile's own value — is left exactly
  as it is. No question is asked (the user's own prompt is their decision); the step may log
  one line saying a customised prompt was kept.
- The templates change in the same commit to the new default. Tests: a file with each shipped
  default is changed; an edited prompt, null, and an empty string are not; a second run changes
  nothing; a profile overlay with its own prompt is not touched.
- The API path (base large-v3-turbo on the remote GPU server) is a different model: if its numbers
  differ, report them separately; the rollout above is about r3.2, the shipped model.

## Layer 2 — training labels (round 4)

- Unstable output usually means inconsistent labels. Before r4: count numeral styles in the
  label set; normalise to Arabic digits in numeric contexts (counts with measure words, units,
  years, dates, percentages, decimals, versions, digit strings), keeping idioms (一定, 一下,
  一心一意, 三心二意, 一起 …) and ordinals inside fixed words; tool-assisted, human-reviewed diff.
- The eval set's references follow the same convention, so r3.2 vs r4 stays comparable.

## Layer 3 — post-processing ITN (safety net, 0.2.1)

- Conservative inverse text normalisation after decoding, only in clearly numeric contexts
  (same list as layer 2) with an idiom exclusion list; a toggle in Post processing; logged like
  replacements.
- Candidates (no GPL): `cn2an` (MIT; sentence-level `transform()`; Simplified-oriented — verify
  Traditional 兩/萬/億/點 before adopting, or run it on an internal Simplified copy and map spans
  back), `text2num` (MIT; `alpha2digit` with a threshold so "one of them" stays) for English.
  WeTextProcessing / NeMo text processing (Apache-2.0) are higher quality but need pynini —
  too heavy for the MSI.
- Decide the order relative to OpenCC by test; never touch text inside replacements' output or
  `opencc_keep` words.
- Tests: a curated case list (positives and idiom negatives) in both Traditional and mixed
  zh/en, plus the eval set unchanged-or-better check.

### Layer 3 as built (2026-12-18)

- The maintainer decided eight rules on 2026-12-18 (issue #5, last comment) from an inventory of
  13,132 dictated lines, and chose our own whitelist rules over `cn2an`. They are implemented in
  `src/whisperwriter/numerals.py`, run by `postprocess.numerals_to_digits` as the setting
  `post_processing.numerals_to_digits` (default on, Text adjustments); the rules as implemented are
  in `docs/rewrite-specs/transcription.md` §5.5.
- Order, decided by test: after OpenCC (the rules are written in Traditional characters, so
  `五分钟` becomes `5分鐘` only after conversion) and before the replacements (their output is
  never changed); `opencc_keep` words are left alone.
- English spelled numbers (`text2num`) are not handled: the inventory had about a dozen, all
  English phrases (`option one`).
- Tests: `tests/numerals_cases.json` (made-up sentences, one name prefix per rule) and
  `tests/test_numerals.py` (the fixed words of rule 1 in many neighbourhoods, the pipeline order,
  linear time). Run over the private inventory the rules changed 156 of 13,132 lines; the
  misfires found there (四周, 十字路口, 一二三 as a list, 四、五、六頁, 一天兩天三天) became cases.
- Not done: the eval set unchanged-or-better check (the eval set is not in the repository).
