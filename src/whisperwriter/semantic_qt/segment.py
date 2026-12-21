# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`.ui.bottom.attached.segment` (Fomantic 2.9.4 segment.css), 0.2.1 #59: a container whose top
edge joins the `top attached` element above it (a `ButtonGroup(attached='top')`), so a choice
and the settings that belong to it read as one block.

Ported from fomantic-qt's `Segment` (fomantic_qt/segment.py), which paints one line of text and
has no attached variation, as a container: the box is a QSS rule
(`QFrame[semanticRole="attached-segment"][semanticAttached="bottom"]`, stylesheet.py) and the
padding is the segment's `1em 1em` (tokens.SEGMENT_PADDING_EM). Values from segment.css:

    .ui.attached.segment:not(.basic)     { border: 1px solid #d4d4d5 }
    .ui.attached + .ui.attached.segment  { border-top: none }
    .ui.segment[class*="bottom attached"] { border-radius: 0 0 .28571429rem .28571429rem;
                                            margin-top: 0 }

Not reproduced: `box-shadow: 0 2px 1px -1px rgba(34,36,38,.15)` (QSS draws no shadows), and the
`margin: 0 -1px; width: calc(100% + 2px)` overhang (the element above is laid out at the same
width instead).
"""
from PySide6.QtWidgets import QFrame, QVBoxLayout

from whisperwriter.ui import tokens
from whisperwriter.ui.stylesheet import ATTACHED, ROLE


class AttachedSegment(QFrame):
    """A bottom attached segment; put its contents into `content_layout`."""

    def __init__(self, parent=None, spacing=None):
        super().__init__(parent)
        self.setProperty(ROLE, 'attached-segment')
        self.setProperty(ATTACHED, 'bottom')
        base_px = max(1, self.fontInfo().pixelSize())
        pad = tokens.px(tokens.SEGMENT_PADDING_EM, base_px)
        self.content_layout = QVBoxLayout(self)
        self.content_layout.setContentsMargins(pad, pad, pad, pad)
        if spacing is not None:
            self.content_layout.setSpacing(spacing)
