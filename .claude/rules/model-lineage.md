---
paths:
  - "docs/models/**"
  - "docs/research/**"
  - "docs/model-lineage.md"
  - "tools/gpu-train/**"
  - "tools/streaming-c/**"
  - "tools/streaming-d/**"
---

# Keep the model family tree current (maintainer, 2026-12-20)

`docs/model-lineage.md` is the one place that says which model came from which, on what data, with
what architecture, under what name and in what state. Every model-related issue links to it.

When a change you are making alters a model's base, training data, architecture, name or status
(trained, evaluated, shipped, dropped, planned), update `docs/model-lineage.md` in the same commit:
the mermaid graph, the per-model table, and its "last checked" date. A new model gets a node and a
row before its first training run. A result that rejects a model moves it to the grey (`old`) class
or to the "evaluated and not adopted" table with the reason.

**From r7.1 on, every model card says how much Simplified Chinese the model writes** (maintainer,
2026-12-24): a section 「直接輸出繁體中文」 near the top and its English counterpart, with the count measured
for THAT model (Simplified-only characters per 10,000 Han characters and the share of outputs with at least
one; raw output, no prompt, no OpenCC; the set named) and stock large-v3-turbo beside it. Never "none", and never
the figure of another round. The same goes on the Hugging Face pages and in the release notes of the model.

Naming follows the rule at the top of that file:
`whisper-turbo-zhtw-<starting model>-<full architecture name><n>`, no abbreviations.
