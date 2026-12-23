# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The styles of the floating status label (#255): what each one is made of. No Qt here.

`bar` is the label as it always was. The three round ones are a disc with the logo in the middle, put
together from the same parts: a waveform that runs around the logo, ripples that leave the disc, and
how irregular those ripples are. The user picks one of the four, or combines the parts
(`misc.status_style_custom`). The waveform, the bar's too, shows the loudness of the last 3 s or the
spectrum of this moment.
"""
from dataclasses import dataclass

SPECTRUM_BANDS = 26             # the bars of the spectrum (voice_spectrum.py measures them)

# The mean height of each band while a voice speaks, low sounds first: 60 public zh-TW clips of many
# speakers, the frames with a voice. A constant: nothing is learned from the user's own voice.
USUAL_BANDS = (0.527, 0.568, 0.526, 0.513, 0.476, 0.406, 0.357, 0.327, 0.297, 0.273, 0.273, 0.268,
               0.244, 0.218, 0.226, 0.242, 0.237, 0.236, 0.227, 0.203, 0.172, 0.158, 0.158, 0.153,
               0.137, 0.103)
_USUAL_TOP = max(USUAL_BANDS)


# How the labels lay the bands out. Speech is strongest in the low ones, which in their measured
# order makes the bar heavy on the left and fills mostly the upper part of the round label.


def mirrored_bands(heights):
    """The bar's heights, left to right: each two neighbouring bands as one (their mean), the lowest
    in the middle and both sides the same; as many as `heights`, which is even."""
    side = [(low + high) / 2 for low, high in zip(heights[0::2], heights[1::2])]
    return side[::-1] + side


def evened_bands(heights):
    """The round label's heights, in the order of `heights`: each band lifted by what its usual one
    lacks against the strongest usual one, so that ordinary speech fills the ring evenly. The lift
    grows with the height up to the usual one, so a silent band stays silent."""
    return [min(1.0, max(0.0, height + (_USUAL_TOP - usual) * min(1.0, max(0.0, height / usual))))
            for height, usual in zip(heights, USUAL_BANDS)]


@dataclass(frozen=True)
class LabelStyle:
    round: bool = False
    wave: bool = True               # the waveform (the bar always has it)
    ripples: bool = False           # ripples leaving the disc
    irregularity: float = 0.0       # 0: plain circles .. 1
    follows_voice: bool = False     # quiet: a circle, loud: `irregularity`
    spectrum: bool = False          # the waveform shows the bands of this moment, not the last 3 s


BAR = LabelStyle()
STYLES = {
    'bar': BAR,
    'ring': LabelStyle(round=True, wave=True, ripples=True, spectrum=True),     # time is the bar's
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
NO_WAVEFORM, TIME, SPECTRUM = 'none', 'time', 'spectrum'


def style_from(value):
    """The LabelStyle of the settings that `value(path)` answers: the chosen style, or with the
    advanced part on the parts the user combined. The bar always has a waveform, of either kind, and
    nothing of the ripples."""
    preset = style_named(value(STYLE))
    if not value(CUSTOM):
        return preset
    waveform = value(WAVEFORM)
    if not preset.round:
        return LabelStyle(spectrum=waveform == SPECTRUM)
    ripples = bool(value(RIPPLES))
    waves = value(WAVES)
    waves = waves if isinstance(waves, (int, float)) and not isinstance(waves, bool) else 0
    return LabelStyle(round=True, wave=waveform != NO_WAVEFORM, ripples=ripples,
                      irregularity=min(100, max(0, waves)) / 100 if ripples else 0.0,
                      follows_voice=bool(value(FOLLOW)) and ripples, spectrum=waveform == SPECTRUM)


def parts_of(style):
    """{path: value} of the advanced settings that make up `style`: of the bar its waveform alone,
    what is set for the ripples waits for the next round style."""
    waveform = (SPECTRUM if style.spectrum else TIME) if style.wave else NO_WAVEFORM
    if not style.round:
        return {WAVEFORM: waveform}
    return {WAVEFORM: waveform, RIPPLES: style.ripples,
            WAVES: round(100 * style.irregularity), FOLLOW: style.follows_voice}


def configured_style():
    """The style the configuration asks for; the bar when none is loaded (a bare widget in a test)."""
    from whisperwriter.utils import ConfigManager       # not at import time: the model layer is heavy
    try:
        return style_from(lambda path: ConfigManager.get_config_value(*path.split('.')))
    except RuntimeError:
        return BAR
