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


# -- from the settings and back --------------------------------------------------------------------

STYLE, CUSTOM = 'misc.status_style', 'misc.status_style_custom'
WAVEFORM, RIPPLES = 'misc.status_waveform', 'misc.status_ripples'
WAVES, FOLLOW = 'misc.status_ripple_waves', 'misc.status_ripples_follow_voice'
PARTS = (WAVEFORM, RIPPLES, WAVES, FOLLOW)
NO_WAVEFORM, TIME = 'none', 'time'


def style_from(value):
    """The LabelStyle of the settings that `value(path)` answers: the chosen style, or with the
    advanced part on the parts the user combined. The bar always has its waveform, and nothing of
    the ripples."""
    preset = style_named(value(STYLE))
    if not value(CUSTOM):
        return preset
    waveform = value(WAVEFORM)
    if not preset.round:
        return preset
    ripples = bool(value(RIPPLES))
    waves = value(WAVES)
    waves = waves if isinstance(waves, (int, float)) and not isinstance(waves, bool) else 0
    return LabelStyle(round=True, wave=waveform != NO_WAVEFORM, ripples=ripples,
                      irregularity=min(100, max(0, waves)) / 100 if ripples else 0.0,
                      follows_voice=bool(value(FOLLOW)) and ripples)


def parts_of(style):
    """{path: value} of the advanced settings that make up `style`."""
    return {WAVEFORM: TIME if style.wave else NO_WAVEFORM, RIPPLES: style.ripples,
            WAVES: round(100 * style.irregularity), FOLLOW: style.follows_voice}


def configured_style():
    """The style the configuration asks for; the bar when none is loaded (a bare widget in a test)."""
    from whisperwriter.utils import ConfigManager       # not at import time: the model layer is heavy
    try:
        return style_from(lambda path: ConfigManager.get_config_value(*path.split('.')))
    except RuntimeError:
        return BAR
