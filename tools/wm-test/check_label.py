#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""The checks of `tools/wm-test/run.sh --label`, inside its container: the small label of a window's
recording (#376, ui/capture_label.py) while ANOTHER PROGRAM has the keyboard. Appearing, gliding aside
and back under the pointer, and the pointer that crosses it must not cost that program its focus; a
click on the label then opens our window. Then the same on a second screen, where a dictation brings it.

    python check_label.py awesome|i3|i3-click|openbox|openbox-follow [--shots DIR]

The labels are the real ones, the recording stands still (tab_switch_probe.still_recording), the
dictation is only the status label's: nothing listens.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import types

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path[:0] = [os.path.join(REPO, 'src'), os.path.join(REPO, 'tools')]

from check import I3_CONFIG, Checks, x  # noqa: E402

FOLLOW = {'awesome': True, 'i3': True, 'i3-click': False, 'openbox': False, 'openbox-follow': True}
WIDTH = 1600            # of each of the two screens the labels are told of (told_two_screens)
OPENBOX_RC ='/etc/xdg/openbox/rc.xml'

# The other program: it writes down each change of its focus and all that is typed into it.
OTHER = '''
import json, sys, time
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QLineEdit
class Box(QLineEdit):
    said = []
    def note(self):
        with open(sys.argv[1], 'w') as f:
            json.dump({'focus': self.said, 'text': self.text()}, f)
    def focusInEvent(self, event):
        super().focusInEvent(event); self.said.append('in'); self.note()
    def focusOutEvent(self, event):
        super().focusOutEvent(event); self.said.append('out'); self.note()
app = QApplication([])
box = Box()
box.setWindowTitle('another program')
box.textChanged.connect(lambda _text: box.note())
box.setGeometry(300, 30, 1000, 500)
box.show()
app.exec()
'''


def command(manager):
    """What starts `manager` with the way of giving the focus that its name says."""
    if manager == 'awesome':
        return ['awesome', '-c', '/etc/xdg/awesome/rc.lua']     # its own: the focus follows the mouse
    if manager.startswith('i3'):
        with open('/tmp/i3-config', 'w') as f:
            f.write(I3_CONFIG + f"focus_follows_mouse {'yes' if FOLLOW[manager] else 'no'}\n")
        return ['i3', '-c', '/tmp/i3-config']
    with open(OPENBOX_RC) as f:
        rules = f.read()
    no, yes = '<followMouse>no</followMouse>', '<followMouse>yes</followMouse>'
    assert no in rules
    with open('/tmp/openbox.xml', 'w') as f:
        f.write(rules.replace(no, yes) if FOLLOW[manager] else rules)
    return ['openbox', '--config-file', '/tmp/openbox.xml']


def told_two_screens(status, capture_label):
    """Tell both labels that the one wide screen is two, side by side; returns them. Qt sees no second
    screen in Xvfb: neither the monitors of `xrandr --setmonitor` nor Xinerama (tried 2026-12-25). So the
    window manager has one screen here, and what is real is how it takes the window that appears far away."""
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QCursor
    from PySide6.QtWidgets import QApplication

    class Screen:
        def __init__(self, left):
            self.rect = QRect(left, 0, WIDTH, 1200)

        def geometry(self):
            return self.rect
        availableGeometry = geometry

        def refreshRate(self):  # noqa: N802
            return 60.0
    screens = [Screen(0), Screen(WIDTH)]

    def under(at):
        return next(screen for screen in screens if screen.rect.contains(at))

    def choose():
        if status._screen is None:
            status._screen = under(QCursor.pos())
        return status._screen
    status._screen_for_label = choose
    capture_label.QGuiApplication = types.SimpleNamespace(
        screens=lambda: screens, platformName=QApplication.platformName)
    capture_label.QApplication = types.SimpleNamespace(font=QApplication.font, screenAt=under)
    return screens


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('manager', choices=sorted(FOLLOW))
    parser.add_argument('--shots')
    a = parser.parse_args()
    checks = Checks(a.manager, a.shots)
    data = tempfile.mkdtemp()
    os.environ.update(WHISPER_RECORDINGS_DIR=data, APPDATA=os.path.join(data, 'appdata'),
                      XDG_CONFIG_HOME=os.path.join(data, 'config'), QT_QPA_PLATFORM='xcb')
    manager = subprocess.Popen(command(a.manager), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    sys.modules['soundfile'] = types.ModuleType('soundfile')    # not in the image, and no sound here
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QWidget
    app = QApplication([])
    import tab_switch_probe as probe

    from whisperwriter import i18n
    from whisperwriter.ui import capture_label
    from whisperwriter.ui.rec_indicator import RecIndicator
    from whisperwriter.ui.theme import apply_theme
    apply_theme(app)
    i18n.install('zh_TW', app, [os.path.join(REPO, 'translations')])

    def wait(condition, seconds=5):
        end = time.monotonic() + seconds
        while not condition() and time.monotonic() < end:
            QTest.qWait(10)
        return bool(condition())

    if not wait(lambda: '_NET_SUPPORTING_WM_CHECK(WINDOW)' in x(
            'xprop', '-root', '_NET_SUPPORTING_WM_CHECK'), 15):
        checks.check('the window manager runs', False)
        return 1
    QTest.qWait(1000)

    note = os.path.join(data, 'other.json')
    other = subprocess.Popen([sys.executable, '-c', OTHER, note])

    def heard():
        try:
            with open(note) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {'focus': [], 'text': ''}

    def point(at):
        x('xdotool', 'mousemove', at.x(), at.y())
        QTest.qWait(250)

    def keeps(what, letter):
        """The other program has the keyboard and has not lost it since the last look."""
        before = heard()
        x('xdotool', 'type', letter)
        arrived = wait(lambda: heard()['text'] == before['text'] + letter, 3)
        now = heard()
        checks.check(f'{what}: the other program still has the keyboard',
                     arrived and now['focus'] == keeps.focus, f"typed {now['text']!r}, focus {now['focus']}")

    wait(lambda: 'another program' in x('wmctrl', '-l'), 15)
    QTest.qWait(700)
    x('xdotool', 'mousemove', 800, 300)
    x('xdotool', 'click', 1)
    checks.check('control: the other program gets the keyboard', wait(lambda: heard()['focus'][-1:] == ['in']))
    keeps.focus = heard()['focus']

    recording = probe.still_recording()
    status = RecIndicator(position_source=lambda: 'top')
    first, second = told_two_screens(status, capture_label)
    label = capture_label.CaptureLabel(recording, status, position_source=lambda: 'top')
    page = QWidget()                # ours, in the place of the main window
    page.setWindowTitle('our window')
    page.setGeometry(900, 700, 500, 400)
    clicks = []

    def bring_to_front():           # SettingsWindow.bring_to_front (the image cannot import that module)
        clicks.append(1)
        page.show()
        page.raise_()
        page.activateWindow()
    label.clicked.connect(bring_to_front)

    # -- it appears under the pointer
    recording.live = True
    recording.changed.emit()
    alone = label.geometry()
    recording.live = False
    recording.changed.emit()
    QTest.qWait(300)
    keeps.focus = heard()['focus']
    point(alone.center())
    keeps('the pointer where the label will come', 'a')
    recording.live = True
    recording.changed.emit()
    QTest.qWait(500)
    checks.check('the label shows where it belongs', label.isVisible() and label.geometry() == alone
                 and first.rect.contains(alone), label.geometry().getRect())
    checks.shot('1-alone')
    keeps('the label has appeared under the pointer', 'b')

    # -- it glides aside, to where the pointer waits
    status.updateStatus('recording')
    aside = label._goal
    status.updateStatus('idle')
    label._return.stop()
    label._go_back()
    wait(lambda: label.geometry() == alone)
    point(aside.center())
    seen = []
    label.glide.valueChanged.connect(lambda _part: seen.append(label.x()))
    status.updateStatus('recording')
    arrived = wait(lambda: label.geometry() == aside)
    between = [at for at in seen if alone.x() < at < aside.x()]
    checks.check('it glides aside', arrived and len(between) > 3, f'{len(between)} places on the way')
    checks.check('it does not cover the status label', not aside.intersects(status.geometry()))
    QTest.qWait(300)
    checks.shot('2-aside')
    keeps('the label has glided under the pointer', 'c')

    # -- and back
    point(alone.center())
    status.updateStatus('idle')
    checks.check('it glides back', wait(lambda: label.geometry() == alone))
    QTest.qWait(300)
    keeps('the label has glided back under the pointer', 'd')
    for corner in (alone.bottomLeft(), alone.center(), alone.bottomRight(), alone.center()):
        point(corner)
    keeps('the pointer has crossed the label', 'e')
    checks.check('nothing was clicked so far', not clicks and not page.isVisible())

    # -- the click
    x('xdotool', 'click', 1)
    checks.check('a click on the label arrives', wait(lambda: clicks == [1]))
    checks.check('it opens our window, which gets the keyboard', wait(lambda: page.isActiveWindow()))
    checks.check('only now the other program has lost it',
                 wait(lambda: heard()['focus'] == [*keeps.focus, 'out']), heard()['focus'])
    QTest.qWait(300)
    checks.shot('3-clicked')
    checks.check('the label stays, and records', label.isVisible() and recording.recording())

    # -- control: how this manager gives the focus
    x('wmctrl', '-a', 'another program')
    wait(lambda: heard()['focus'][-1:] == ['in'])
    page_at = page.frameGeometry().center()
    x('xdotool', 'mousemove', page_at.x() - 60, page_at.y() + 40)
    x('xdotool', 'mousemove', page_at.x(), page_at.y())
    QTest.qWait(700)
    checks.check(f"control: the focus {'follows' if FOLLOW[a.manager] else 'does not follow'} the pointer",
                 page.isActiveWindow() == FOLLOW[a.manager])

    # -- a dictation on the other screen: the label appears there, under the pointer
    page.hide()                     # (a tiling manager gives the other program its room, too)
    x('wmctrl', '-r', 'another program', '-e', f'0,{WIDTH + 300},30,1000,500')
    QTest.qWait(700)
    x('xdotool', 'mousemove', WIDTH + 800, 300)
    x('xdotool', 'click', 1)
    wait(lambda: heard()['focus'][-1:] == ['in'])
    beside = aside.translated(WIDTH, 0)
    point(beside.center())
    keeps.focus = heard()['focus']
    checks.check('control: the label is on the first screen, the pointer and the other program on the second',
                 label.geometry() == alone and keeps.focus[-1:] == ['in'])
    seen.clear()
    status.updateStatus('recording')
    checks.check('it is beside the dictation on the other screen at once',
                 label.geometry() == beside and not seen and second.rect.contains(status.geometry()),
                 label.geometry().getRect())
    QTest.qWait(500)
    checks.shot('4-other-screen')
    keeps('the label has appeared on the other screen under the pointer', 'f')
    point(alone.translated(WIDTH, 0).center())
    status.updateStatus('idle')
    checks.check('it stays there and glides to the place of the status label',
                 wait(lambda: label.geometry() == alone.translated(WIDTH, 0)) and len(seen) > 3)
    QTest.qWait(300)
    keeps('the label has glided under the pointer there', 'g')
    other.terminate()
    manager.terminate()
    return 1 if checks.failed else 0


if __name__ == '__main__':
    code = main()
    sys.stdout.flush()
    os._exit(code)
