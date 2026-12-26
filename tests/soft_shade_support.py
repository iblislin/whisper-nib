# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""What the rows of a soft engraving look like (#297), worked out here and not by ui/widgets/soft_shade.py:
half the depth whole, then a straight fade over one depth. Shared by the tests of the grooves."""
from PySide6.QtGui import QColor


def strengths(depth):
    """How strong the shade is in each device row below a straight edge, 1.0 for whole: the mean over the
    row of a line that is 1 down to depth / 2 and 0 from 3 / 2 of it on. One pixel deep: one whole row."""
    if depth < 2:
        return [1.0]
    rows, fine = [], 100
    while not rows or rows[-1] > 0.0:
        at = [len(rows) + (i + 0.5) / fine for i in range(fine)]
        rows.append(sum(min(1.0, max(0.0, 1.5 - y / depth)) for y in at) / fine)
    return rows[:-1]


def groove_rows(height, depth, floor, wall, rim, ground):
    """The colours of a column through a groove, from the top: the wall fading into the floor, and below
    it the rim fading into the `ground`."""
    shade = strengths(depth)
    inside = [mixed(wall, floor, shade[y] if y < len(shade) else 0.0) for y in range(height)]
    return inside + [mixed(rim, ground, share) for share in shade]


def mixed(over, under, share):
    a, b = QColor(over), QColor(under)
    return QColor(*(round(p * share + q * (1 - share)) for p, q in zip(a.getRgb()[:3], b.getRgb()[:3])))


def far_apart(got, wanted, within=6):
    """The rows whose colours are not the same, give or take `within` a channel (the program takes five
    steps where this has a hundred)."""
    if len(got) != len(wanted):
        return f'{len(got)} rows, not {len(wanted)}'
    return [(y, QColor(a).name(), QColor(b).name()) for y, (a, b) in enumerate(zip(got, wanted))
            if max(abs(p - q) for p, q in zip(QColor(a).getRgb()[:3], QColor(b).getRgb()[:3])) > within]
