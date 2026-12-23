# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The calculations of where the floating label and the preview box beside it stand and how large the
box may get (#254). The only place that has them: no widget and no configuration here.

A place is a share of the free room on each axis: x 0 is against the left edge of the range, 1
against the right one, .5 centred, and y the same from the top. In whole pixels: the pixel at share s
of the range meets the pixel at share s of the label. For 0, .5 and 1 that is the edge, the centre
and the edge the four positions of `misc.status_position` have always had, to the pixel.
"""
import math
from collections.abc import Mapping
from typing import NamedTuple

from PySide6.QtCore import QPoint

CUSTOM = 'custom'       # the value of misc.status_position whose place is misc.status_place
SHARE_DECIMALS = 5      # of a share found from a pixel


class Place(NamedTuple):
    x: float
    y: float


PLACES = {'top': Place(.5, 0.), 'bottom': Place(.5, 1.), 'left': Place(0., .5), 'right': Place(1., .5)}
DEFAULT_PLACE = PLACES['top']
_EXACT = (0., .5, 1.)       # the shares of the fixed positions


def along(first, length, share, size):
    """The first pixel of something `size` px long at `share` of the range of `length` px that
    starts at `first`. Between the fixed positions it stays inside the range; at 0, .5 and 1 it is
    the rule as it is (a clamp would move today's label by 1 px where it fills its range), and
    something longer than the range hangs over by the same shares."""
    # int() goes towards zero, as Qt's QRect.center() does, also on a screen left of zero
    at = int(first + share * (length - 1)) - math.ceil(share * (size - 1))
    if share not in _EXACT and size <= length:
        at = min(max(at, first), first + length - size)
    return at


def spot(area, margin, place, size):
    """The top left corner of something of `size` (QSize) at `place` in `area` (QRect) less
    `margin` on every side."""
    return QPoint(along(area.left() + margin, area.width() - 2 * margin, place.x, size.width()),
                  along(area.top() + margin, area.height() - 2 * margin, place.y, size.height()))


def share_at(first, length, at, size):
    """The way back: the share that puts something `size` px long at the pixel `at` of the range.
    0, 1 and .5 exactly when they give `at`; else the share nearest to the plain proportion that
    gives that pixel, to SHARE_DECIMALS (where none does, the nearest pixel's)."""
    for share in (0., 1., .5):
        if along(first, length, share, size) == at:
            return share
    room = length - size
    guess = .5 if room == 0 else min(1., max(0., (at - first) / room))
    reach = 1. if room == 0 else min(1., 3 / abs(room))     # 3 px to either side of the guess
    low, high = max(0., guess - reach), min(1., guess + reach)
    # along() changes only where share * (length - 1) or share * (size - 1) crosses a whole number:
    # one share between each two of these points is all there is to try
    edges = {low, high}
    for steps in (length - 1, size - 1):
        if steps > 0:
            edges.update(k / steps for k in range(math.ceil(low * steps), math.floor(high * steps) + 1))
    edges = sorted(edges)
    tries = edges + [(a + b) / 2 for a, b in zip(edges, edges[1:])]
    return min((round(share, SHARE_DECIMALS) for share in tries),
               key=lambda share: (abs(along(first, length, share, size) - at), abs(share - guess)))


def place_at(area, margin, top_left, size):
    """The way back of spot(): the Place of something of `size` whose top left corner is at
    `top_left`, limited to the range (share_at only ever answers 0 to 1)."""
    return Place(share_at(area.left() + margin, area.width() - 2 * margin, top_left.x(), size.width()),
                 share_at(area.top() + margin, area.height() - 2 * margin, top_left.y(), size.height()))


def box_above(place):
    """Whether the preview box stands above the label (in the lower half), else below."""
    return place.y > .5


def text_on_left(place):
    """Whether a round label's notice stands left of the disc (in the right half), else right."""
    return place.x > .5


def is_place(value):
    """Whether `value` is a place as the settings hold one: a mapping with x and y, each a number
    0 to 1 (other keys are not looked at)."""
    if not isinstance(value, Mapping):
        return False
    for share in (value.get('x'), value.get('y')):      # nan and inf fail the comparison
        if isinstance(share, bool) or not isinstance(share, (int, float)) or not 0 <= share <= 1:
            return False
    return True


def read_place(value):
    """The Place of the settings' {x, y}; DEFAULT_PLACE for anything is_place() refuses."""
    if not is_place(value):
        return DEFAULT_PLACE
    return Place(float(value['x']), float(value['y']))


def place_for(position, custom):
    """The Place of `position` (`misc.status_position`): one of the four fixed ones, `custom` (a
    Place) for CUSTOM, the top for anything else."""
    if position == CUSTOM:
        return custom
    return PLACES.get(position, DEFAULT_PLACE)


def box_limit(width, percent, margin):
    """How wide the preview box may get, in px: `percent` of `width` (the screen's available area)
    less the margin on both sides."""
    return max(1, round(width * percent / 100) - 2 * margin)
