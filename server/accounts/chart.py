# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The admin page's daily chart (#46): requests per UTC day as stacked bars (succeeded, failed), an
inline SVG built here on the server.

No script and no style attribute: the page's Content Security Policy allows neither. The bars
are `<rect>` elements with a class (colours live in static/app/app.css); every coordinate is a
unitless number in the viewBox, so the figure scales with its width and no length in px appears
anywhere. No `xmlns`: inline SVG in HTML needs none, and the page loads nothing from outside.
Each day is a group with a `<title>` (the browser's tooltip, and what a screen reader reads);
the figure has its own title and `role="img"`. A day with nothing is a bar of no height, never
a gap. Only numbers and UTC days are written: nothing a request carried.
"""
from html import escape

from accounts import i18n
from accounts.i18n import _

WIDTH = 640           # viewBox units
HEIGHT = 190
LEFT = 34             # room for the axis label
TOP = 18
BOTTOM = 22           # room for the day labels
FONT = 10             # label size in viewBox units


def _nice_max(value):
    """The axis maximum: `value` rounded up to 1, 2 or 5 times a power of ten (at least 1)."""
    if value <= 1:
        return 1
    size = 1
    while size * 10 < value:
        size *= 10
    for step in (1, 2, 5, 10):
        if size * step >= value:
            return size * step
    return size * 10


def requests_per_day(days, title):
    """The SVG for `days`, [(day 'YYYY-MM-DD', Totals)] oldest first (any number of days; the
    page passes 30), titled `title`."""
    count = len(days)
    slot = (WIDTH - LEFT) / max(count, 1)
    plot = HEIGHT - TOP - BOTTOM
    top = _nice_max(max([totals.requests for _day, totals in days] or [0]))
    scale = plot / top
    bars = []
    for index, (day, totals) in enumerate(days):
        ok = totals.successes
        failed = totals.failures
        x = LEFT + index * slot + slot * 0.15
        width = slot * 0.7
        ok_h, fail_h = ok * scale, failed * scale
        floor = TOP + plot
        parts = ['<title>%s</title>' % escape(_('{day}: {requests} requests, {failed} failed')
                                              .format(day=day,
                                                      requests=i18n.number(totals.requests),
                                                      failed=i18n.number(failed)))]
        if ok:
            parts.append('<rect class="app-bar-ok" x="%.2f" y="%.2f" width="%.2f" height="%.2f"/>'
                         % (x, floor - ok_h, width, ok_h))
        if failed:
            parts.append('<rect class="app-bar-fail" x="%.2f" y="%.2f" width="%.2f" '
                         'height="%.2f"/>' % (x, floor - ok_h - fail_h, width, fail_h))
        bars.append('<g class="app-day">%s</g>' % ''.join(parts))
    # font-size is a presentation attribute in viewBox units: CSS would need a px length
    text = '<text class="app-chart-label" font-size="%d" x="%%d" y="%%d"%%s>%%s</text>' % FONT
    end = ' text-anchor="end"'
    labels = [text % (LEFT - 4, TOP + 4, end, escape(i18n.number(top))),
              text % (LEFT - 4, TOP + plot + 4, end, 0)]
    if days:
        labels.append(text % (LEFT, HEIGHT - 6, '', escape(days[0][0])))
        labels.append(text % (WIDTH, HEIGHT - 6, end, escape(days[-1][0])))
    axis = '<line class="app-chart-axis" x1="%d" y1="%d" x2="%d" y2="%d"/>' % (
        LEFT, TOP + plot, WIDTH, TOP + plot)
    return ('<svg class="app-chart" viewBox="0 0 %d %d" role="img" aria-labelledby="chart-title">'
            '<title id="chart-title">%s</title>%s%s%s</svg>'
            % (WIDTH, HEIGHT, escape(title), axis, ''.join(bars), ''.join(labels)))
