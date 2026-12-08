# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""A reference CSS cubic-bezier for the tests: independent of QEasingCurve, so a test can tell
the real curve from Qt's look-alikes (InOutQuad, InOutCubic)."""


def reference_bezier(x1, y1, x2, y2, x):
    """CSS cubic-bezier(x1, y1, x2, y2) at progress x, solved by bisection on the x polynomial."""
    def point(t, a, b):
        return 3 * (1 - t) ** 2 * t * a + 3 * (1 - t) * t ** 2 * b + t ** 3
    lo, hi = 0.0, 1.0
    for _ in range(80):
        mid = (lo + hi) / 2
        if point(mid, x1, x2) < x:
            lo = mid
        else:
            hi = mid
    return point((lo + hi) / 2, y1, y2)


def curve_error(curve, points, steps=20):
    """The largest gap between a QEasingCurve and the CSS cubic-bezier `points` over `steps`."""
    return max(abs(curve.valueForProgress(i / steps) - reference_bezier(*points, i / steps))
               for i in range(1, steps))
