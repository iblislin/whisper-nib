# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Child process of tests/test_window_in_pieces.py (#409): the main window is made in pieces, and after each piece
it gets what can come from outside at any time: another palette, font, theme, language, screen or size, and
the reports of workers. Prints one JSON line: {'pieces', 'errors': [...], 'same': bool, 'different': [...]}.

    python tests/fixtures/half_made_window_probe.py <repo> [early]

`early` is the known-bad control: the window reads in a changeEvent what only the last piece makes. A process
of its own, because an exception in an override can end it (pyside-pitfalls.md, rule 8).
"""
import json
import os
import sys
import time
import traceback
import unittest

repo = os.path.abspath(sys.argv[1])
early = 'early' in sys.argv[2:]
sys.argv = sys.argv[:1]
sys.path[:0] = [os.path.join(repo, 'src'), os.path.join(repo, 'tests')]
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
import sandboxed  # noqa: E402,F401

from PySide6.QtCore import QEvent, QSize  # noqa: E402
from PySide6.QtGui import QResizeEvent  # noqa: E402
from PySide6.QtWidgets import QWidget  # noqa: E402

import test_window_in_pieces as t  # noqa: E402
from whisperwriter import i18n, server_details  # noqa: E402
from whisperwriter.ui import app_window, theme  # noqa: E402

EVENTS = [getattr(QEvent.Type, name) for name in (
    'PaletteChange', 'ApplicationPaletteChange', 'FontChange', 'ApplicationFontChange', 'StyleChange',
    'ThemeChange', 'LanguageChange', 'LocaleChange', 'DevicePixelRatioChange', 'ScreenChangeInternal',
    'WindowActivate', 'WindowDeactivate', 'ActivationChange', 'EnabledChange', 'LayoutRequest')]
errors, relays = [], set()


def note(kind, value, trace):
    frames = traceback.extract_tb(trace)
    at = f' at {os.path.basename(frames[-1].filename)}:{frames[-1].name}' if frames else ''
    errors.append(f'{kind.__name__}: {value}{at}')
    print(errors[-1], file=sys.stderr, flush=True)      # one from the constructor ends the process here


sys.excepthook = note
sys.unraisablehook = lambda told: note(told.exc_type, told.exc_value, told.exc_traceback)


class Early(app_window.AppWindow):
    def changeEvent(self, event):       # noqa: N802
        self.reload_overlay.is_active()
        super().changeEvent(event)


def outside(window, told, number):
    """What the desktop, Qt and the workers can send now. The widgets that are new since the last piece get
    each event, the window itself every time."""
    widgets = [window] + [w for w in window.findChildren(QWidget) if id(w) not in told]
    for widget in widgets:
        for kind in EVENTS:
            t.APP.sendEvent(widget, QEvent(kind))
        told[id(widget)] = widget
    t.APP.sendEvent(window, QResizeEvent(window.size(), QSize(1, 1)))
    window.resize(window.width() + (1 if number % 2 else -1), window.height())
    if number % 25 == 0:                # the whole theme and the font of the program again: slow
        theme.apply_theme(t.APP)
        font = t.APP.font()
        t.APP.setFont(font)
        t.APP.screenRemoved.emit(t.APP.primaryScreen())
    for relay in list(server_details._told):        # as when a server has answered
        relay.send('serverAnswered')
        relays.add(relay)
    for _ in range(3):
        t.APP.processEvents()


case = unittest.TestCase()
t.themed(case)
t.patched_config(case)
i18n.install('zh_TW', t.APP, [os.path.join(repo, 'translations')])
whole = app_window.AppWindow()
window = (Early if early else app_window.AppWindow)(at_once=False)
told, number = {}, 0
while window.build_piece():
    number += 1
    outside(window, told, number)
# The window made at once gets the same events: they alone make one text box of 「模型」 34 px higher.
outside(whole, {}, 25)


def seen(window):
    """What each page shows while it is in view, with where it stands, then every widget there is. Without the
    window itself, whose class differs in the control."""
    found = []
    window.fit_to_screen()
    window.show()
    window.status_page.timer.stop()
    for index in range(window.tabs.count()):
        window.tabs.setCurrentIndex(index)
        end = time.monotonic() + 0.4        # workers fill the token counts and the history
        while time.monotonic() < end:
            t.APP.processEvents()
        found += [(index, type(w).__name__, w.objectName(), w.geometry().getRect())
                  for w in window.findChildren(QWidget) if w.isVisible()]
    window.hide()
    # (the example that types itself shows as many letters as it has come to)
    return found + [row[:-1] if row[1] == 'TypingPreview' else row for row in t.described(window)[1:]]


one, other = seen(whole), seen(window)
different = [f'{a} | {b}' for a, b in zip(one, other) if a != b][:5]
print(json.dumps({'pieces': number, 'errors': sorted(set(errors))[:20], 'widgets': len(told),
                  'relays': len(relays), 'compared': len(one), 'same': one == other,
                  'different': different}, ensure_ascii=False), flush=True)
os._exit(0)
