# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The styles of the floating status label (#255): what each one is made of. No Qt here.

`bar` is the label as it always was. The three round ones are a disc with the logo in the middle, put
together from the same parts: a waveform that runs around the logo, ripples that leave the disc, and
how irregular those ripples are. The user picks one of the four, or takes a round one apart and
combines the parts (`misc.status_style_custom`).
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class LabelStyle:
    round: bool = False
    wave: bool = True               # the waveform (the bar always has it)
    ripples: bool = False           # ripples leaving the disc
    irregularity: float = 0.0       # 0: plain circles .. 1
    follows_voice: bool = False     # quiet: a circle, loud: `irregularity`


BAR = LabelStyle()
STYLES = {
    'bar': BAR,
    'ring': LabelStyle(round=True, wave=True, ripples=True),
    'round': LabelStyle(round=True, wave=False, ripples=True),
    'wavy': LabelStyle(round=True, wave=False, ripples=True, irregularity=0.7, follows_voice=True),
}
DEFAULT_STYLE = 'bar'


def style_named(name):
    """The style called `name`; the bar for anything unknown."""
    return STYLES.get(name, BAR)
