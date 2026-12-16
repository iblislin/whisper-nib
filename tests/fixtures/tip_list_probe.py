# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Child process of tests/test_tooltip_lists_layout.py (#55): show structured tooltips (paragraphs,
a bulleted list, the option list of a real setting) as the app's Fomantic popup at the screen
scale of QT_SCALE_FACTOR, in English and zh-TW, in a wide window and in one of the settings
window's minimum width, and print one JSON line holding, per tooltip, where the popup is and
where its ink is. With a second argument (a folder) it also saves a screenshot of each.

    QT_SCALE_FACTOR=1.5 python -I tests/fixtures/tip_list_probe.py <repo> [<screenshot dir>]

Per record (lengths in logical pixels):
  window        the window's size
  box           the popup's border box in the window's coordinates
  content       the content rectangle of the popup (the body's geometry in the popup's
                coordinates), `body` the body's own size
  ink           the dark pixels of a real render of the popup, in the body's coordinates
  blocks        each block's kind, geometry and, for a paragraph, its lines
Synthetic texts and the schema's own descriptions only: nothing here reads the user's files.
"""
import json
import os
import sys

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
repo = sys.argv[1]
shots = sys.argv[2] if len(sys.argv) > 2 else None
sys.path.insert(0, os.path.join(repo, 'src'))
sys.path.insert(0, os.path.join(repo, 'tests'))

from PySide6.QtCore import QEvent, QPoint  # noqa: E402
from PySide6.QtGui import QHelpEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton, QWidget  # noqa: E402

app = QApplication([])
from i18n_support import back_to_source, use_language  # noqa: E402
from wait_support import wait_for  # noqa: E402
from fomantic_qt.list import List  # noqa: E402
from fomantic_qt.popup import Popup  # noqa: E402

from whisperwriter import config_models  # noqa: E402
from whisperwriter.ui import settings_window, theme  # noqa: E402
from whisperwriter.ui.widgets.tip_body import ParagraphBlock  # noqa: E402

theme.apply_theme(app)

PATH = '/home/user/.local/share/whisper-models/ggml-whisper-turbo-zhtw-r3.2-q8_0'
BREAKS = ('The first paragraph of a tooltip, a sentence or two long.\nA second line of it, '
          'broken by hand.\n\nThe second paragraph, after a blank line, wraps as the text of '
          'a popup does and is a good deal longer than the one above it.\n\n'
          f'A third, with a path in it: {PATH}')
BULLETS = ('What the setting does, in one line.\n\n• First: the sentence that says what the first '
           'option does, long enough to need a second line.\n• Second: short.\n'
           '• Third: another sentence that goes on for a while, to wrap more than once in the '
           'column.\n\nAnd a closing paragraph.')
# the schema's own tooltip, as the settings window builds it, for a setting with option_help
# (recording mode, an option list) and for ones with bullets in the description


def described(path):
    """The description of a setting (a dotted path), in the interface language."""
    node = config_models.ui_schema()
    for key in path.split('.'):
        node = node[key]
    return settings_window.setting_text(path, node['description'])


def option_tooltip(path, options):
    node = config_models.ui_schema()
    for key in path.split('.'):
        node = node[key]
    return settings_window.setting_tooltip(path, node, options)


def cases():
    return [
        ('line_breaks', BREAKS),
        ('bullet_list', BULLETS),
        ('option_list_recording_mode', option_tooltip(
            'recording_options.recording_mode',
            ['continuous', 'voice_activity_detection', 'press_to_toggle', 'hold_to_record'])),
        ('option_list_compute_type', option_tooltip(
            'model_options.local.compute_type', ['default', 'float16', 'int8_float16', 'float32'])),
        ('description_bullets_hotwords', described('model_options.common.hotwords')),
        ('description_bullets_max_duration', described('recording_options.max_duration')),
    ]


def ink_box(image, dpr):
    """The bounding box of the dark pixels (text, bullets), in logical pixels."""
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


def block_record(block):
    record = {'kind': 'ul' if isinstance(block, List) else 'p',
              'geometry': [block.x(), block.y(), block.width(), block.height()]}
    if isinstance(block, ParagraphBlock):
        record['lines'] = [{'text': line, 'advance': block.advance(line)}
                           for line in block.lines(block.width())]
    return record


def measure(window, popup):
    body = popup.widget()
    image = popup.grab().toImage()
    dpr = image.devicePixelRatio()
    ink = ink_box(image, dpr)
    box = popup.box_rect()
    top_left = popup.mapTo(window, popup.rect().topLeft())
    if ink is not None:
        ink = [ink[0] - body.x(), ink[1] - body.y(), ink[2] - body.x(), ink[3] - body.y()]
    return {
        'window': [window.width(), window.height()],
        'box': [top_left.x() + box.x(), top_left.y() + box.y(), box.width(), box.height()],
        'body': [body.width(), body.height()],
        'content': [body.x(), body.y(), body.width(), body.height()],
        'max_width': popup.style_now().max_width,
        'ink': ink,
        'blocks': [block_record(b) for b in body.blocks()],
        'dpr': dpr,
    }


records = []
for language in ('en', 'zh_TW'):
    back_to_source()
    if language != 'en':
        use_language(language)
    # 'narrow': the form's own minimum width (the window's with its column of tabs is a little
    # more); Fomantic's `wide` popup is then its 250 px one (popup.css's media query, 767.98 px)
    for width, label in ((790, 'wide'), (settings_window.MINIMUM_SIZE[0], 'narrow')):
        for name, text in cases():
            window = QWidget()
            window.resize(width, 580)       # the offscreen screen is 800 x 600
            window.move(0, 0)
            button = QPushButton('b', window)
            # near the top, so a tall popup has the room below it; near the left edge in the
            # narrow window, so the popup must be pushed inside it
            button.setGeometry(40 if label == 'narrow' else 330, 20, 100, 30)
            button.setToolTip(text)
            window.show()
            window.activateWindow()
            app.processEvents()
            pos = QPoint(button.width() // 2, button.height() // 2)
            QApplication.sendEvent(button, QHelpEvent(QEvent.ToolTip, pos, button.mapToGlobal(pos)))
            app.processEvents()
            # The 200 ms fade-in is over: it is drawn at full strength. Wait for the phase, not for
            # a time: after a stall of the process a fixed 400 ms measured a half faded popup.
            wait_for(lambda: all(p.phase() != 'in' for p in window.findChildren(Popup)),
                     timeout_s=20)
            popups =[p for p in window.findChildren(Popup) if p.state() == 'visible']
            record = {'case': name, 'language': language, 'window_kind': label, 'text': text,
                      'popups': len(popups)}
            if popups:
                record.update(measure(window, popups[0]))
                if shots:
                    scale = os.environ.get('QT_SCALE_FACTOR', '1')
                    window.grab().save(os.path.join(
                        shots, f'{name}-{language}-{label}-x{scale}.png'))
            records.append(record)
            window.hide()
            window.deleteLater()
            app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
print(json.dumps(records))
