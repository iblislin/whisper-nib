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
- Where the base turbo model is used (API mode against the gpu-host server running
  large-v3-turbo), the base prompt is already active; adding digits there is low risk but still
  measured on the same clips.
- Open question found while planning: `config.zh-TW.windows.yaml` keeps the base prompt ON while
  the MSI bundles r3.2, whose Linux profile turns it OFF — decide which is intended.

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
