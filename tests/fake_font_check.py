# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""What a self-test on Windows says about the fonts and the ticks (#483, font_check.py): `GOOD` passes.
`BAD_0_25_0` has the fault of fomantic-qt 0.25.0 as the issue describes it; it is written by hand, not taken
from a Windows computer."""

GOOD = {'platform': 'windows',
        'fonts': {'Checkbox.ttf': 0, 'FQTLatin-Bold.ttf': 1, 'FQTLatin-Italic.ttf': 2, 'FQTLatin-Regular.ttf': 3,
                  'NotoEmoji-subset.ttf': 4, 'WhisperNibLabel-Light.ttf': 5},
        'boxes': {'ticked': 40, 'dashed': 20, 'disabled': 25}, 'errors': [], 'step': 'done', 'exit': 0}

BAD_0_25_0 = {**GOOD, 'fonts': {'Checkbox.woff': -1, **{k: v for k, v in GOOD['fonts'].items() if k != 'Checkbox.ttf'}},
              'boxes': {}, 'errors': ['RuntimeError: Qt could not load Checkbox.woff'] * 3, 'step': 'box ticked',
              'exit': 0xC0000409}
