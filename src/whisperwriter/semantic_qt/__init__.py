# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
semantic_qt: what is left of the in-repo Semantic UI widgets (#16, Task Z, #207).

Every module that was only an alias of a moved one is gone, the app-specific widgets live in
`whisperwriter.ui.widgets`, and the number inputs are fomantic-qt's (`ui/widgets/number_input.py`).
Two modules stay, each waiting for something fomantic-qt 0.13.0 does not have:

- `labeled_input` (LabeledInput, IconLabel): the 修正 page's statistics, a `ui labeled right
  labeled input` whose left label shows a coloured Phosphor icon drawn by the app. fomantic-qt's
  `Input` takes one label, on one side, and an icon label only by a Fomantic icon name.
- `segment` (AttachedSegment): `fomantic_qt.segment.Segment(attached='bottom')` paints inside
  a 17 px / 18 px transparent outset (PAINT_OUTSET), so in a layout its box sits inset from the
  buttons above it instead of flush under them.

Import them from their modules; this package exports nothing itself.
"""
