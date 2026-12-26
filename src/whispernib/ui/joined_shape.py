# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The outline of a window that can be joined to another one (#93): a rounded rectangle whose
corners are rounded or square one by one. The REC label and the transcript box meet along one
edge; the corners on that edge are square where the two join, the rest keep the label's radius.
"""
from PySide6.QtCore import QRectF
from PySide6.QtGui import QPainterPath, QRegion

TOP_LEFT, TOP_RIGHT, BOTTOM_RIGHT, BOTTOM_LEFT = 'tl', 'tr', 'br', 'bl'
CORNERS = (TOP_LEFT, TOP_RIGHT, BOTTOM_RIGHT, BOTTOM_LEFT)
EDGE_CORNERS = {'top': (TOP_LEFT, TOP_RIGHT), 'bottom': (BOTTOM_LEFT, BOTTOM_RIGHT)}


def rounded_path(rect, radius, square=()):
    """The path of `rect` (a QRectF) with corners of `radius` px, except the corners named in
    `square`, which are right angles."""
    radii = {corner: 0.0 if corner in square else float(radius) for corner in CORNERS}
    left, top, right, bottom = rect.left(), rect.top(), rect.right(), rect.bottom()
    tl, tr = radii[TOP_LEFT], radii[TOP_RIGHT]
    br, bl = radii[BOTTOM_RIGHT], radii[BOTTOM_LEFT]
    path = QPainterPath()
    path.moveTo(left + tl, top)
    path.lineTo(right - tr, top)
    if tr:
        path.arcTo(right - 2 * tr, top, 2 * tr, 2 * tr, 90, -90)
    path.lineTo(right, bottom - br)
    if br:
        path.arcTo(right - 2 * br, bottom - 2 * br, 2 * br, 2 * br, 0, -90)
    path.lineTo(left + bl, bottom)
    if bl:
        path.arcTo(left, bottom - 2 * bl, 2 * bl, 2 * bl, 270, -90)
    path.lineTo(left, top + tl)
    if tl:
        path.arcTo(left, top, 2 * tl, 2 * tl, 180, -90)
    path.closeSubpath()
    return path


def rounded_region(rect, radius, square=()):
    """The same outline as a QRegion, the window mask when there is no compositor."""
    return QRegion(rounded_path(QRectF(rect), radius, square).toFillPolygon().toPolygon())
