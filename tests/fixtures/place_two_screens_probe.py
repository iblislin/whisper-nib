# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Child process of tests/test_place_editor_ways_out.py: the settings window on the second of two of Qt's
own screens (the offscreen platform makes them from a file), as it is and maximised, through
「調整位置」, a drag of the sample to the first screen, 「完成」 or a dictation. Prints one JSON object.

    python place_two_screens_probe.py
"""
import json
import os
import sys
import tempfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import sandboxed  # noqa: E402,F401
sys.path.insert(0, os.path.join(HERE, '..', '..', 'src'))

SCREENS = [{'name': 'one', 'x': 0, 'y': 0, 'width': 1920, 'height': 1080},
           {'name': 'two', 'x': 1920, 'y': 120, 'width': 2560, 'height': 1440}]
with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False) as screens:
    json.dump({'screens': [dict(s, logicalDpi=96, logicalBaseDpi=96, dpr=1) for s in SCREENS]}, screens)
os.environ['QT_QPA_PLATFORM'] = f'offscreen:configfile={screens.name}'

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication([])
os.unlink(screens.name)

from whisperwriter import config_models  # noqa: E402
from whisperwriter.ui import settings_window as sw  # noqa: E402
from whisperwriter.utils import ConfigManager  # noqa: E402

PLACE = 'misc.status_place'


def rect(widget):
    return list(widget.geometry().getRect())


def mouse(widget, kind, point, held=Qt.LeftButton):
    button = Qt.NoButton if kind == QEvent.MouseMove else Qt.LeftButton
    app.sendEvent(widget, QMouseEvent(kind, QPointF(point - widget.geometry().topLeft()), QPointF(point),
                                      button, held, Qt.NoModifier))


def one_way(maximised, end):
    window = sw.SettingsWindow(environment=config_models.Environment(
        'linux', frozenset({'ctranslate2', 'placed_windows'})))
    window.show()
    window.setGeometry(QRect(2300, 400, 900, 700))
    app.processEvents()
    normal = rect(window)
    if maximised:
        window.showMaximized()
        app.processEvents()
    seen = {'before': rect(window), 'screen': window.screen().name()}
    window.settings['misc.status_position'].set_value('custom')
    window.settings[PLACE].widget.click()
    editor = window.place_editor
    label, _box, bar = editor.windows()
    seen['opened on'] = [w.screen().name() for w in editor.windows()]
    small, hold = label.width(), QPoint(30, 10)
    start = label.geometry().topLeft() + hold
    mouse(label, QEvent.MouseButtonPress, start)
    for point in (QPoint(2500, 900), QPoint(1500, 600), QPoint(400, 700)):
        mouse(label, QEvent.MouseMove, point)
    mouse(label, QEvent.MouseButtonRelease, QPoint(400, 700), Qt.NoButton)
    app.processEvents()
    seen['dragged to'] = [w.screen().name() for w in editor.windows()]
    seen['smaller there'] = label.width() < small
    place = editor.place()._asdict()
    if end == 'done':
        bar.done.click()
    else:
        window.end_place_editor()
    app.processEvents()
    seen.update(after=rect(window), screen_after=window.screen().name(), maximised=window.isMaximized(),
                visible=window.isVisible(), taken=window.settings[PLACE].value() == place)
    window.showNormal()
    app.processEvents()
    seen['normal'] = rect(window) == normal
    window.hide()
    return seen


manager = ConfigManager()
manager.schema = manager.load_config_schema()
manager.config = manager.load_default_config()
with mock.patch.object(ConfigManager, '_instance', manager):
    result = {f'{"maximised" if maximised else "as it is"}, {end}': one_way(maximised, end)
              for maximised in (False, True) for end in ('done', 'a dictation')}
print(json.dumps({'screens': [s.name() for s in app.screens()], 'ways': result}))
sys.stdout.flush()
os._exit(0)
