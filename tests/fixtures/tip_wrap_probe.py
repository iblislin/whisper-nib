# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Child process of tests/test_tooltip_wrap.py: show tooltips as the app's Fomantic popup at the
screen scale of QT_SCALE_FACTOR, in English and in zh-TW, and print one JSON line holding, per
tooltip, what the popup laid out against what it painted.

    QT_SCALE_FACTOR=1.5 python -I tests/fixtures/tip_wrap_probe.py <repo>

Per record (lengths in logical pixels):
  lines                 the lines the popup laid out and paints, each with the advance the popup's
                        own paint font gives it (`painted`)
  content               the popup's content rectangle: the box less its border and padding
  lines_height          the lines' number times the popup's line height
  ink                   the dark pixels of a real render of the popup, relative to the content
                        rectangle's top-left corner (the text's ink, nothing else is dark)
  box_width, max_width  the popup's border box width and Fomantic's `max-width`
Synthetic paths and texts only: nothing here reads the user's configuration or files.
"""
import json
import os
import sys

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
repo = sys.argv[1]
sys.path.insert(0, os.path.join(repo, 'src'))
sys.path.insert(0, os.path.join(repo, 'tests'))

from PySide6.QtCore import QEvent, QPoint  # noqa: E402
from PySide6.QtGui import QFontMetricsF, QHelpEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton, QWidget  # noqa: E402

app = QApplication([])
from i18n_support import back_to_source, use_language  # noqa: E402
from wait_support import wait_for  # noqa: E402
from fomantic_qt import _box  # noqa: E402
from fomantic_qt.popup import Popup  # noqa: E402

from whisperwriter import config_models  # noqa: E402
from whisperwriter.ui import settings_window, theme  # noqa: E402

theme.apply_theme(app)

PATH = '/home/user/.local/share/whisper-models/ggml-whisper-turbo-zhtw-r3.2-q8_0'
UNBROKEN = 'abcdefghij' * 14
MIXED = ('第一行：這是一段同時有 Latin words 和中文字的長說明，需要在適當的地方換行。\n'
         'Second line with C:\\Users\\user\\AppData\\Local\\whisper-models\\ggml-model-q8_0.bin '
         'and more words after it.\n第三行很短。')


def cases():
    """(name, tooltip text) of the two tooltips of the bug report and two generic ones; the
    descriptions are the schema's own, in the interface language installed now."""
    def described(path, field):
        text = getattr(config_models, path[0]).model_fields[field].description
        return settings_window.setting_text(f'model_options.{path[1]}.{field}', text)
    return [
        ('browse_button_whispercpp_model_path', described(('WhisperCpp', 'whispercpp'), 'model_path')),
        ('path_input_ct2_model_path', PATH),
        ('unbroken_string', UNBROKEN),
        ('multi_line_cjk_latin', MIXED),
    ]


def ink_box(image, dpr):
    """The bounding box of the dark pixels (the text's colour is rgba(0,0,0,.87); the border,
    the shadow and the arrow are light), in logical pixels: (left, top, right, bottom)."""
    xs, ys = [], []
    for y in range(image.height()):
        for x in range(image.width()):
            colour = image.pixelColor(x, y)
            if colour.alpha() > 200 and max(colour.red(), colour.green(), colour.blue()) < 110:
                xs.append(x)
                ys.append(y)
    if not xs:
        return None
    return [min(xs) / dpr, min(ys) / dpr, (max(xs) + 1) / dpr, (max(ys) + 1) / dpr]


def measure(window, popup):
    style = popup.style_now()
    lay = popup.layout()
    box = style.box
    top, right, bottom, left = box.padding
    bw = box.border_width
    rect = popup.box_rect()
    content_x, content_y = rect.x() + bw[3] + left, rect.y() + bw[0] + top
    content_w = rect.width() - bw[3] - left - right - bw[1]
    content_h = rect.height() - bw[0] - top - bottom - bw[2]
    metrics = QFontMetricsF(_box.font(box.font_px, box.font_weight))     # the paint font
    image = popup.grab().toImage()
    dpr = image.devicePixelRatio()
    ink = ink_box(image, dpr)
    if ink is not None:
        ink = [ink[0] - content_x, ink[1] - content_y, ink[2] - content_x, ink[3] - content_y]
    return {
        'lines': [{'text': line, 'painted': metrics.horizontalAdvance(line)}
                  for line in lay.content_lines],
        'content': [content_w, content_h],
        'line_height': style.line_height,
        'lines_height': len(lay.content_lines) * style.line_height,
        'ink': ink,
        'box_width': rect.width(),
        'max_width': style.max_width,
        'dpr': dpr,
    }


records = []
for language in ('en', 'zh_TW'):
    back_to_source()
    if language != 'en':
        use_language(language)
    for name, text in cases():
        window = QWidget()
        window.resize(700, 500)
        window.move(40, 40)
        button = QPushButton('b', window)
        button.setGeometry(300, 260, 100, 30)
        button.setToolTip(text)
        window.show()
        window.activateWindow()
        app.processEvents()
        pos = QPoint(button.width() // 2, button.height() // 2)
        QApplication.sendEvent(button, QHelpEvent(QEvent.ToolTip, pos, button.mapToGlobal(pos)))
        app.processEvents()
        # The popup's 200 ms fade-in is over: it is drawn at full strength. Wait for the phase,
        # not for a time: after a stall of the process a fixed 400 ms measured a half faded popup.
        wait_for(lambda: all(p.phase() != 'in' for p in window.findChildren(Popup)), timeout_s=20)
        popups =[p for p in window.findChildren(Popup) if p.state() == 'visible']
        record = {'case': name, 'language': language, 'text': text, 'popups': len(popups)}
        if popups:
            record.update(measure(window, popups[0]))
        records.append(record)
        window.hide()
        window.deleteLater()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
print(json.dumps(records))
