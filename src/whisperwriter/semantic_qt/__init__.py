# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
semantic_qt: what is left of the in-repo Semantic UI widgets (#16, Task Z, #207).

Every module that was only an alias of a moved one is gone, and the app-specific widgets live in
`whisperwriter.ui.widgets`. Three modules stay until fomantic-qt's counterparts are adopted:
`inputs` (NumberInput, DecimalInput: `fomantic_qt.number_input.NumberInput`), `labeled_input`
(LabeledInput, IconLabel, number_with_unit: its unit label and left icon label) and `segment`
(AttachedSegment: `fomantic_qt.segment.Segment(attached='bottom')`). Import them from their
modules; this package exports nothing itself.
"""
