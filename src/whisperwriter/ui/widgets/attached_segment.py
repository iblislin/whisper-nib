# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`AttachedSegment`: `ui bottom attached segment` over fomantic-qt's `Segment` (#16, Task Z, #207).

A container whose top edge joins the `top attached` element above it (a `ButtonGroup(attached=
'top')`), so a choice and the settings that belong to it read as one block (0.2.1 #59). The box,
its border, its bottom corners and its padding are fomantic-qt's; `flush=True` makes the
widget the box (but for the 2 px its shadow needs), so it sits as wide as the group above it.
The contents go into `content_layout`.
"""
from fomantic_qt.segment import Segment


class AttachedSegment(Segment):
    """A bottom attached segment that takes the width its layout gives; put its contents into
    `content_layout`."""

    def __init__(self, parent=None, spacing=None):
        super().__init__(width=None, attached='bottom', follows_attached=True, flush=True,
                         parent=parent)
        if spacing is not None:
            self.content_layout.setSpacing(spacing)
