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

Naming follows the rule at the top of that file:
`whisper-turbo-zhtw-<starting model>-<full architecture name><n>`, no abbreviations.
