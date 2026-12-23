# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Child process of tests/test_rec_indicator.py (LogoCentring): render the Transcribing label at
the screen scale of QT_SCALE_FACTOR and print, as one JSON line, the painted rows of the logo
and of the text in DEVICE pixels. Coverage comes from the alpha channel: the label fill is 80 %
opaque (204) and logo / text ink is 255.

    QT_SCALE_FACTOR=1.5 python -I tests/fixtures/logo_ink_probe.py <repo>
"""
import json
import os
import sys

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
repo = sys.argv[1]
sys.path.insert(0, os.path.join(repo, 'src'))
sys.path.insert(0, os.path.join(repo, 'tests'))

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication([])
from i18n_support import use_language  # noqa: E402

use_language('zh_TW')
from whisperwriter.ui import theme  # noqa: E402

theme.apply_theme(app)
from whisperwriter.ui import rec_indicator  # noqa: E402
from whisperwriter.ui.rec_indicator import RecIndicator  # noqa: E402

rec_indicator.label_scale = lambda _geometry: 1.0       # the reference size (#253), not this screen's
badge = RecIndicator()
badge.updateStatus('transcribing')
app.processEvents()
image = badge.grab().toImage()
width, height = image.width(), image.height()


def coverage(x, y):
    return max(0.0, (image.pixelColor(x, y).alpha() - 204) / 51)


columns = [max(coverage(x, y) for y in range(height)) for x in range(width)]
runs, start = [], None
for x in range(width):
    if columns[x] > 0.3 and start is None:
        start = x
    if columns[x] <= 0.3 and start is not None:
        runs.append((start, x - 1))
        start = None


def rows(x0, x1):
    ys = [y for y in range(height) if max(coverage(x, y) for x in range(x0, x1 + 1)) >= 0.5]
    return min(ys), max(ys) + 1


logo_top, logo_bottom = rows(*runs[0])
text_top, text_bottom = rows(runs[1][0], runs[-1][1])
print(json.dumps({
    'dpr': badge.devicePixelRatioF(),
    'logo_h': logo_bottom - logo_top, 'text_h': text_bottom - text_top,
    'logo_centre': (logo_top + logo_bottom) / 2, 'text_centre': (text_top + text_bottom) / 2,
}))
