#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""The checks of tools/wm-test/run.sh, inside its container: the real correction window with
synthetic sentences under one window manager, driven with xdotool as a user would.

    python check.py awesome|awesome-free|i3|openbox [--shots DIR] [--view]

--view: the view that places the status label (check_view.py) in place of the correction window.
"""
import argparse
import os
import subprocess
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(REPO, 'src'))

I3_CONFIG = """font pango:monospace 10
floating_modifier Mod4
default_border normal
default_floating_border normal
"""
AWESOME = ['awesome', '-c', '/tmp/rc.lua']
COMMANDS = {'awesome': AWESOME, 'awesome-free': AWESOME, 'openbox': ['openbox'],
            'i3': ['i3', '-c', '/tmp/i3-config']}
# How the mouse sizes and moves a floating window: (modifier, button); None: by the frame itself.
SIZE_WITH = {'awesome': ('super', 3), 'awesome-free': ('super', 3), 'i3': ('super', 3),
             'openbox': None}
MOVE_WITH = {'awesome': ('super', 1), 'awesome-free': ('super', 1), 'i3': ('super', 1),
             'openbox': None}


class Checks:
    def __init__(self, manager, shots):
        self.manager, self.shots, self.failed = manager, shots, 0

    def check(self, what, passed, seen=''):
        self.failed += not passed
        print(f"{self.manager:8} {'ok  ' if passed else 'FAIL'} {what}{f'  ({seen})' if seen != '' else ''}",
              flush=True)

    def note(self, what):
        print(f'{self.manager:8} note {what}', flush=True)

    def shot(self, name):
        if self.shots:
            subprocess.run(['import', '-window', 'root',
                            os.path.join(self.shots, f'{self.manager}-{name}.png')], check=False)


def x(*args):
    return subprocess.run([str(a) for a in args], capture_output=True, text=True).stdout


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('manager', choices=sorted(COMMANDS))
    parser.add_argument('--shots')
    parser.add_argument('--view', action='store_true')
    a = parser.parse_args()
    checks = Checks(a.manager, a.shots)
    data = tempfile.mkdtemp()
    os.environ.update(WHISPER_RECORDINGS_DIR=data, APPDATA=os.path.join(data, 'appdata'),
                      XDG_CONFIG_HOME=os.path.join(data, 'config'), QT_QPA_PLATFORM='xcb')
    with open('/tmp/i3-config', 'w') as f:
        f.write(I3_CONFIG)
    if a.manager.startswith('awesome'):     # its own rc.lua, but tiling from the start
        with open('/etc/xdg/awesome/rc.lua') as f:
            rules = f.read()
        changes = {'awful.layout.suit.floating,': ''}
        if a.manager == 'awesome-free':     # as many users set it: size hints are not obeyed
            changes['raise = true,'] = 'raise = true, size_hints_honor = false,'
        for old, new in changes.items():
            assert old in rules, old
            rules = rules.replace(old, new, 1)
        with open('/tmp/rc.lua', 'w') as f:
            f.write(rules)
    manager = subprocess.Popen(COMMANDS[a.manager], stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)

    from PySide6.QtCore import QPoint, QRect
    from PySide6.QtGui import QCursor
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QWidget
    app = QApplication([])
    from whisperwriter import i18n
    from whisperwriter.ui import correction_popup as cp
    from whisperwriter.ui.theme import apply_theme
    apply_theme(app)
    i18n.install('zh_TW', app, [os.path.join(REPO, 'translations')])
    with open(os.path.join(data, 'index.tsv'), 'w', encoding='utf-8') as f:
        for n in range(14):
            f.write(f'20261223-1015{n:02d}-000.wav\t1.00\t這是第 {n + 1} 句測試的句子 \n')

    def wait(condition, seconds=5):
        end = time.monotonic() + seconds
        while not condition() and time.monotonic() < end:
            QTest.qWait(20)
        return bool(condition())

    def settle():
        QTest.qWait(cp.SETTLE_MS + cp.SAVE_POSITION_DELAY_MS + 300)

    def drag(start, by, how):
        """Press at `start` (global), move by `by` in steps, let go."""
        if how:
            x('xdotool', 'keydown', how[0])
        button = how[1] if how else 1
        x('xdotool', 'mousemove', start.x(), start.y())
        QTest.qWait(100)
        x('xdotool', 'mousedown', button)
        for step in [*range(1, 9), 8.05, 8]:        # the last ones: the manager has caught up
            x('xdotool', 'mousemove', round(start.x() + by.x() * step / 8),
              round(start.y() + by.y() * step / 8))
            QTest.qWait(30 if step < 8 else 300)
        x('xdotool', 'mouseup', button)
        if how:
            x('xdotool', 'keyup', how[0])
        QTest.qWait(200)

    if not wait(lambda: '_NET_SUPPORTING_WM_CHECK(WINDOW)' in x(
            'xprop', '-root', '_NET_SUPPORTING_WM_CHECK'), 15):
        checks.check('the window manager runs', False)
        return 1
    QTest.qWait(1000)

    if a.view:
        import check_view
        check_view.run(checks, app, QTest.qWait, x)
        manager.terminate()
        return 1 if checks.failed else 0

    other = QWidget()       # control: an ordinary window, which a tiling manager does tile
    other.setWindowTitle('another window')
    other.resize(300, 200)
    other.show()
    QTest.qWait(700)
    tiles = other.size().width() > 600
    checks.check('control: an ordinary window is tiled by a tiling manager only',
                 tiles == (a.manager != 'openbox'), f'{other.width()}x{other.height()}')

    popup = cp.CorrectionPopup()
    QCursor.setPos(400, 200)
    popup.open_popup(prev='1')
    settle()

    def popup_id():
        return hex(int(popup.winId()))      # (another one after each close)
    hints = x('xprop', '-id', popup_id())
    checks.shot('default')
    checks.check('it opens at its default size', popup.size() == popup.default_size(),
                 f'{popup.width()}x{popup.height()}')
    checks.check('its type is a dialog', '_NET_WM_WINDOW_TYPE_DIALOG' in hints)
    fixed = f'{popup.width()} by {popup.height()}'
    checks.check('its size hints are fixed', f'minimum size: {fixed}' in hints
                 and f'maximum size: {fixed}' in hints)
    checks.check('its title is the one window rules match',
                 f'WM_NAME(STRING) = "{cp.WINDOW_TITLE}"' in hints
                 or f'WM_NAME(UTF8_STRING) = "{cp.WINDOW_TITLE}"' in hints)
    checks.check('it has the keyboard', popup.isActiveWindow() and popup.edit.hasFocus())
    checks.check('the pointer is inside', popup.geometry().contains(QCursor.pos()))
    title_bar = popup.frame_margins().top()
    checks.check('the window manager drew a title bar', title_bar > 10, f'{title_bar} px')
    checks.check('the pointer is just below the title bar, near the left',
                 (QCursor.pos() - popup.geometry().topLeft()).manhattanLength() < 120,
                 (QCursor.pos() - popup.geometry().topLeft()).toTuple())

    # -- moving
    before = popup.pos()
    bar = QPoint(popup.frameGeometry().left() + 200,
                 popup.frameGeometry().top() + max(4, popup.frame_margins().top() // 2))
    drag(popup.geometry().center() if MOVE_WITH[a.manager] else bar, QPoint(120, 90),
         MOVE_WITH[a.manager])
    settle()
    moved = popup.pos() - before
    checks.check('the mouse moves it', moved.manhattanLength() > 100, moved.toTuple())
    checks.check('and its size stays', popup.size() == popup.default_size())

    # -- a size the window manager gives it (the program itself offers none here, #258)
    def whole():
        """Every part inside the window, whole rows in the list, two equal boxes."""
        parts = (popup.list, popup.committed, popup.edit, popup.timeline, popup.shortcuts)
        return (all(popup.rect().contains(QRect(w.mapTo(popup, QPoint(0, 0)), w.size()))
                    for w in parts)
                and popup.list.viewport().height() == popup.visible_rows() * popup.panel.row_px()
                and abs(popup.committed.height() - popup.edit.height()) <= 1)

    corner = popup.frameGeometry().bottomRight()
    drag(corner - QPoint(40, 40) if SIZE_WITH[a.manager] else corner - QPoint(1, 1),
         QPoint(200, 150), SIZE_WITH[a.manager])
    settle()
    checks.note(f'dragged larger with its own mouse keys: {popup.size().toTuple()}')
    if a.manager == 'awesome-free':
        checks.check('the user can resize the open window', popup.width() > 800)
    checks.check('the content is whole then', whole())
    for name, width, height in (('large', 965, 800), ('small', 760, 460)):
        x('xdotool', 'windowsize', popup_id(), width, height)
        settle()
        checks.note(f'asked for {width}x{height}: {popup.size().toTuple()}, '
                    f'{popup.visible_rows()} rows')
        checks.check('the content is whole then', whole())
        checks.shot(name)
    for n in (1, 2):
        popup.close()
        QTest.qWait(200)
        spot = QPoint(300 + 100 * n, 100 + 50 * n)
        QCursor.setPos(spot)
        popup.open_popup(prev='1')
        settle()
        offset = spot - popup.geometry().topLeft()
        checks.check(f'open again ({n}): at the pointer, at the default size',
                     popup.size() == popup.default_size()
                     and 0 < offset.x() < 60 and 0 < offset.y() < 60,
                     f'{popup.size().toTuple()}, pointer {offset.toTuple()} in it')
        checks.check(f'open again ({n}): it has the keyboard',
                     popup.isActiveWindow() and popup.edit.hasFocus())
    checks.check('nothing was remembered', not os.path.exists(cp.position_path()))

    # -- nothing maximises it
    bar = QPoint(popup.frameGeometry().left() + 200,
                 popup.frameGeometry().top() + max(4, popup.frame_margins().top() // 2))
    x('xdotool', 'mousemove', bar.x(), bar.y())
    x('xdotool', 'click', '--repeat', 2, '--delay', 80, 1)
    settle()
    checks.check('a double click on the title bar does not maximise',
                 popup.size() == popup.default_size(), popup.size().toTuple())

    # -- closing
    popup.edit.setFocus()
    popup.edit.setPlainText('half done')
    x('wmctrl', '-i', '-c', popup_id())
    checks.check('the X closes it', wait(lambda: not popup.isVisible()))
    checks.check('the program goes on', wait(lambda: other.isVisible()))
    popup.open_popup(prev='1')
    checks.check('the edit is there again', popup.edit.toPlainText() == 'half done')
    settle()
    x('xdotool', 'key', 'Escape')
    checks.check('Esc closes it', wait(lambda: not popup.isVisible()))
    manager.terminate()
    return 1 if checks.failed else 0


if __name__ == '__main__':
    code = main()
    sys.stdout.flush()
    os._exit(code)
