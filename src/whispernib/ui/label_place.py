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
MIN_PERCENT = 20        # the least of misc.transcript_box_width; the most is 100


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


def place_near(area, margin, top_left, size, snap):
    """place_at(), except that on each axis alone a corner within `snap` px of where the shares 0, .5
    or 1 put it goes there."""
    def share(first, length, at, size):
        at = min(max(at, along(first, length, 0., size)), along(first, length, 1., size))
        far, exact = min((abs(along(first, length, s, size) - at), s) for s in _EXACT)
        return exact if far <= snap else share_at(first, length, at, size)
    return Place(share(area.left() + margin, area.width() - 2 * margin, top_left.x(), size.width()),
                 share(area.top() + margin, area.height() - 2 * margin, top_left.y(), size.height()))


def stepped(area, margin, place, size, right, down):
    """`place` moved by whole pixels, limited to the range. An axis that does not move keeps its share
    as it is."""
    def share(first, length, old, size, step):
        return share_at(first, length, along(first, length, old, size) + step, size) if step else old
    return Place(share(area.left() + margin, area.width() - 2 * margin, place.x, size.width(), right),
                 share(area.top() + margin, area.height() - 2 * margin, place.y, size.height(), down))


def box_above(place):
    """Whether the preview box stands above the label (in the lower half), else below."""
    return place.y > .5


def small_label_below(place):
    """Whether the small label of a window's recording (#376) stands below or above the status label
    at `place`: at the left and the right position. At every other place it stands beside it, in the
    one row that the preview box never takes."""
    return place in (PLACES['left'], PLACES['right'])


def beside(area, margin, place, room, middle, above, lay_out, taken=None):
    """(what `lay_out` gave, its top left corner): where a small label stands beside the status label at
    `place`. Both have it from here: the one of a window's recording (#376) and the one of the messages (#434).

    `room` (QRect) is what the status label takes and `middle` its middle. `taken` (QRect or None) is the
    small label that stands there already: this one goes beyond it. `lay_out(width)` gives something with
    a `size`, cut to `width` px; None: whole.

    In a row: right of the status label; left of it where the right side has no room; cut, on the wider
    side, where neither has. In a column (small_label_below): `above` the status label or below it."""
    left, right = area.left() + margin, area.right() + 1 - margin
    found = lay_out(None)
    if found.size.width() > right - left:
        found = lay_out(right - left)
    width, height = found.size.width(), found.size.height()
    if small_label_below(place):
        used = room if taken is None else room.united(taken)
        x = min(max(middle.x() - width // 2, left), right - width)
        return found, QPoint(x, used.top() - margin - height if above else used.bottom() + 1 + margin)
    y = middle.y() - height // 2
    # a custom place (#254) can be near a corner: never past the screen's edge
    y = min(max(y, area.top() + margin), area.bottom() + 1 - margin - height)
    x, end = room.right() + 1 + margin, room.left() - margin
    if taken is not None and taken.center().x() > middle.x():
        x = max(x, taken.right() + 1 + margin)
    elif taken is not None:
        end = min(end, taken.left() - margin)
    if x + width > right:
        if end - width >= left:
            x = end - width
        elif right - x >= end - left:       # no side has room for all of it: the wider one
            found = lay_out(right - x)
        else:
            found = lay_out(end - left)
            x = end - found.size.width()
    return found, QPoint(x, y)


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


def widest_box(width, percent, margin, least=0):
    """That limit, but never under `least` (REC's width), as far as the whole screen allows."""
    return max(box_limit(width, percent, margin), min(least, box_limit(width, 100, margin)))


def box_left(area, margin, label, width):
    """The left edge of a preview box `width` px wide beside `label` (QRect): centred on it (#93; the
    floor division puts a box of REC's width exactly on REC's left edge for odd and even widths
    alike), then moved by the edges of the screen."""
    centred = label.left() + (label.width() - width) // 2
    return min(max(centred, area.left() + margin), area.left() + area.width() - margin - width)


def percent_for_edge(area, margin, label, side, pointer_x, least, now):
    """The whole percent, MIN_PERCENT to 100, whose full preview box beside `label` has its `side`
    ('left' or 'right') edge nearest to `pointer_x`. All of them are laid out, which is right also
    where the screen pushes the box to one side. Where several put the edge at the same pixel (the
    screen holds it), the one nearest to `now`, the percent there is."""
    def distance(percent):
        width = widest_box(area.width(), percent, margin, least)
        left = box_left(area, margin, label, width)
        return abs((left if side == 'left' else left + width) - pointer_x), abs(percent - now)
    return min(range(MIN_PERCENT, 101), key=distance)
