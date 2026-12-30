#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""The checks of `tools/wm-test/run.sh --summon`, inside its container (#564): Win+Q while the correction
window is open on another virtual desktop or on the other monitor. It comes to where the user is; it is
closed only when the user can see it there and it has the keyboard.

    python check_summon.py awesome|i3|openbox|kwin [--shots DIR]

Two monitors of 1600 x 1200 side by side (Xorg with its dummy driver: Qt sees no second monitor in Xvfb).
awesome has 50 tags on each and counts them through, i3 has workspaces of its own on each, openbox has four
desktops that change on both monitors together. The key is grabbed by the window manager, as on a real desktop.
A process beside this one notes each change of the window as the X server sees it: that is the time from the
key to the window, and a flash would be in it. (kwin is not in the image: see COMMANDS.)
"""
import argparse
import ast
import collections
import os
import random
import subprocess
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path[:0] = [os.path.join(REPO, 'src')]

from check import Checks, x  # noqa: E402

WIDTH, HEIGHT = 1600, 1200
LEFT, RIGHT = 0, 1
PRESSED = '/tmp/pressed'        # what the manager's key makes, and this program looks for
WATCHED = '/tmp/watched'

XORG = f'''
Section "Device"
    Identifier "card"
    Driver "dummy"
    VideoRam 256000
EndSection
Section "Monitor"
    Identifier "monitor"
    HorizSync 5.0 - 1000.0
    VertRefresh 5.0 - 200.0
    Modeline "{WIDTH}x{HEIGHT}" 162.00 1600 1664 1856 2160 1200 1201 1204 1250 +hsync +vsync
EndSection
Section "Screen"
    Identifier "screen"
    Device "card"
    Monitor "monitor"
    DefaultDepth 24
    SubSection "Display"
        Depth 24
        Modes "{WIDTH}x{HEIGHT}"
        Virtual {2 * WIDTH} {HEIGHT}
    EndSubSection
EndSection
'''

I3_CONFIG = f'''font pango:monospace 10
default_border normal
default_floating_border normal
workspace 1 output DUMMY0
workspace 2 output DUMMY0
workspace 3 output DUMMY0
workspace 11 output DUMMY1
workspace 12 output DUMMY1
bindsym Mod4+q exec --no-startup-id touch {PRESSED}
'''

# Notes each change of the window whose number stands in the file argv[1]: (time, seen by the server, place, front).
WATCHER = '''
import os, sys, time
from Xlib.display import Display
display, last = Display(), None
root = display.screen().root
active = display.intern_atom('_NET_ACTIVE_WINDOW')
with open(sys.argv[2], 'a') as out:
    while True:
        time.sleep(0.001)
        try:
            with open(sys.argv[1]) as f:
                number = int(f.read() or 0)
            window = display.create_resource_object('window', number)
            shown = window.get_attributes().map_state
            place = root.translate_coords(window, 0, 0)
            place = -place.x, -place.y
        except Exception:
            number, shown, place = 0, -1, None
        front = root.get_full_property(active, 0)
        now = shown, place, bool(front and front.value and front.value[0] == number and number)
        if now != last:
            print(time.monotonic(), now, sep='|', file=out, flush=True)
            last = now
'''


def commands(manager):
    """What starts `manager`, with its configuration written."""
    if manager == 'awesome':        # its own rc.lua: the focus follows the mouse
        with open('/etc/xdg/awesome/rc.lua') as f:
            rules = f.read()
        tags = '{ "1", "2", "3", "4", "5", "6", "7", "8", "9" }'
        names = '{' + ', '.join(f'"{n}"' for n in range(1, 51)) + '}'
        keys = 'globalkeys = gears.table.join('
        for old, new in ((tags, names), ('awful.layout.suit.floating,', ''),
                         (keys, keys + f'awful.key({{ "Mod4" }}, "q", function () awful.spawn("touch {PRESSED}") '
                                       'end),')):
            assert old in rules, old
            rules = rules.replace(old, new, 1)
        with open('/tmp/rc.lua', 'w') as f:
            f.write(rules)
        return ['awesome', '-c', '/tmp/rc.lua']
    if manager == 'i3':
        with open('/tmp/i3-config', 'w') as f:
            f.write(I3_CONFIG)
        return ['i3', '-c', '/tmp/i3-config']
    if manager == 'openbox':
        with open('/etc/xdg/openbox/rc.xml') as f:
            rules = f.read()
        animated = '<animateIconify>yes<'       # a window that is restored flies in: not a flash of ours
        assert '<chainQuitKey>' in rules and animated in rules
        with open('/tmp/openbox.xml', 'w') as f:
            f.write(rules.replace(animated, '<animateIconify>no<').replace(
                '<chainQuitKey>', '<keybind key="W-q"><action name="Execute"><command>touch '
                                  f'{PRESSED}</command></action></keybind><chainQuitKey>', 1))
        return ['openbox', '--config-file', '/tmp/openbox.xml']
    # KWin takes its shortcuts from another service, so there the key is only pretended (see press())
    with open('/tmp/kwinrc', 'w') as f:
        f.write('[Desktops]\nNumber=4\nRows=1\n')
    os.environ['XDG_CONFIG_HOME'] = '/tmp'
    return ['kwin_x11', '--no-kactivities']


def start_the_server():
    with open('/tmp/xorg.conf', 'w') as f:
        f.write(XORG)
    os.environ['DISPLAY'] = ':9'
    server = subprocess.Popen(['/usr/lib/xorg/Xorg', ':9', '-config', '/tmp/xorg.conf', '-logfile', '/tmp/xorg.log',
                               '-noreset', '-nolisten', 'tcp', '-novtswitch', '-sharevts'],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    end = time.monotonic() + 20
    while not x('xdpyinfo') and time.monotonic() < end:
        time.sleep(0.1)
    mode = f'{WIDTH}x{HEIGHT}'
    x('xrandr', '--addmode', 'DUMMY1', mode)
    x('xrandr', '--output', 'DUMMY0', '--mode', mode, '--pos', '0x0', '--primary',
      '--output', 'DUMMY1', '--mode', mode, '--pos', f'{WIDTH}x0')
    return server


class Scene:
    """The user with two monitors, their windows and the correction window."""

    def __init__(self, checks, popup_module, app):
        from PySide6.QtTest import QTest
        from Xlib.display import Display
        self.checks, self.manager, self.cp, self.app = checks, checks.manager, popup_module, app
        self.qwait = QTest.qWait
        self.display = Display()
        self.root = self.display.screen().root
        self.others = {}        # name: window number
        self.taken = []         # which way through the popup the key took
        self.popup = None
        self.shared_desktops = self.manager in ('openbox', 'kwin')      # both monitors change together

    # -- what is seen ------------------------------------------------------------------------
    def wait(self, condition, seconds=5):
        end = time.monotonic() + seconds
        while not condition() and time.monotonic() < end:
            self.qwait(10)
        return bool(condition())

    def _property(self, window, name):
        found = window.get_full_property(self.display.intern_atom(name), 0)
        return found.value[0] if found is not None and len(found.value) else None

    def _name(self, number):
        if number == int(self.popup.internalWinId() or 0) and number:
            return 'POPUP'
        return next((name for name, other in self.others.items() if other == number), number)

    def raw(self):
        number = int(self.popup.internalWinId() or 0)
        window = self.display.create_resource_object('window', number)
        focus = self.display.get_input_focus().focus
        found = {'isVisible': self.popup.isVisible(), 'isActiveWindow': self.popup.isActiveWindow(),
                 'isMinimized': self.popup.isMinimized(),
                 '_NET_ACTIVE_WINDOW': self._name(self._property(self.root, '_NET_ACTIVE_WINDOW')),
                 'X focus': self._name(getattr(focus, 'id', focus)),
                 '_NET_CURRENT_DESKTOP': self._property(self.root, '_NET_CURRENT_DESKTOP')}
        try:
            found['_NET_WM_DESKTOP'] = self._property(window, '_NET_WM_DESKTOP')
            found['map_state'] = ('Unmapped', 'Unviewable', 'Viewable')[window.get_attributes().map_state]
        except Exception:
            found['map_state'] = 'no window'
        return found

    def in_sight(self):
        """The topmost window in the middle of the popup is the popup: asked of the server, not of Qt. KWin
        leaves the windows of a hidden desktop there, so its desktop has to be the one that is shown."""
        if not self.popup.isVisible():
            return False
        raw = self.raw()
        if self.shared_desktops and raw.get('_NET_WM_DESKTOP') not in (raw['_NET_CURRENT_DESKTOP'], 0xFFFFFFFF):
            return False
        number = int(self.popup.internalWinId() or 0)
        place = self.popup.geometry().center()
        window = self.root
        for _ in range(12):
            window = window.translate_coords(self.root, place.x(), place.y()).child
            if not window:
                return False
            if window.id == number:
                return True
        return False

    def has_keyboard(self):
        return self.popup.isActiveWindow() and self.raw()['_NET_ACTIVE_WINDOW'] == 'POPUP'

    def monitor(self):
        return int(self.popup.frameGeometry().center().x() >= WIDTH)

    # -- what the user does ------------------------------------------------------------------
    def pointer(self, monitor, at=(500, 850)):
        x('xdotool', 'mousemove', monitor * WIDTH + at[0], at[1])
        self.qwait(150)

    def go(self, monitor, desktop):
        """To `desktop` (from 1) of `monitor`, with the pointer there."""
        self.pointer(monitor)
        if self.manager == 'awesome':
            x('xdotool', 'key', f'super+{desktop}')
        elif self.manager == 'i3':
            x('i3-msg', f'workspace {monitor * 10 + desktop}')
            self.qwait(150)
            self.pointer(monitor)
        else:
            x('xdotool', 'set_desktop', desktop - 1)
        self.qwait(400)
        self.pointer(monitor, (510, 860))       # a hand that rests moves a little

    def another(self, name, monitor):
        """A window of another program, on the desktop that is shown on `monitor`."""
        before = set(self._clients())
        subprocess.Popen(['xev', '-name', name, '-geometry', f'900x700+{monitor * WIDTH + 200}+200'],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.wait(lambda: set(self._clients()) - before)
        self.others[name] = (set(self._clients()) - before).pop()
        self.qwait(400)
        if self.manager in ('openbox', 'kwin'):
            x('xdotool', 'windowmove', self.others[name], monitor * WIDTH + 200, 200)
            self.qwait(200)

    def _clients(self):
        found = self.root.get_full_property(self.display.intern_atom('_NET_CLIENT_LIST'), 0)
        return list(found.value) if found is not None else []

    def click(self, monitor):
        self.pointer(monitor)
        x('xdotool', 'click', 1)
        self.qwait(300)

    def press(self, answer=None):
        """Win+Q (`answer`: what the program does in its place); returns the raw values just before it."""
        self.taken.clear()
        if os.path.exists(PRESSED):
            os.unlink(PRESSED)
        self.pressed_at = time.monotonic()
        if self.manager == 'kwin':
            open(PRESSED, 'w').close()
        else:
            x('xdotool', 'key', 'super+q')
        if not self.wait(lambda: os.path.exists(PRESSED)):
            self.checks.check('the key reached the program', False)
        before = self.raw()
        self.called_at = time.monotonic()
        (answer or self.popup.toggle)()
        self.answered_at = time.monotonic()
        self.note_number()
        self.qwait(900)
        return before

    def note_number(self):
        with open('/tmp/number.new', 'w') as f:
            f.write(str(int(self.popup.internalWinId() or 0)))
        os.rename('/tmp/number.new', '/tmp/number')

    def seen_since(self):
        """What the process beside noted since the program was called: [(ms, shown, place, in front)]."""
        with open(WATCHED) as f:
            lines = [line.rstrip('\n').split('|') for line in f if line.count('|') == 1 and line.endswith('\n')]
        return [(round((float(at) - self.called_at) * 1000), *ast.literal_eval(what))
                for at, what in lines if float(at) >= self.called_at]

    def begin(self, monitor=LEFT, desktop=1):
        """The window open on `desktop` of `monitor`, a text half corrected."""
        from PySide6.QtGui import QTextCursor
        self.go(monitor, desktop)
        self.popup.open_popup()
        self.note_number()
        self.qwait(700)
        self.popup.list.setCurrentRow(3)
        self.qwait(100)
        self.popup.edit.setPlainText('這是一句測試的句子')      # not the draft of the scene before
        cursor = self.popup.edit.textCursor()
        cursor.movePosition(QTextCursor.End)
        cursor.insertText(' half done')
        cursor.setPosition(1)
        cursor.setPosition(4, QTextCursor.KeepAnchor)
        self.popup.edit.setTextCursor(cursor)
        self.qwait(100)
        if not (self.in_sight() and self.has_keyboard()):
            self.checks.check('control: it is open here with the keyboard', False, self.raw())
        return self.work()

    def work(self):
        """What a summon must keep."""
        cursor = self.popup.edit.textCursor()
        return (self.popup.list.currentRow(), self.popup.edit.toPlainText(), cursor.anchor(), cursor.position(),
                self.popup.edit.document().isUndoAvailable())

    def end(self):
        self.popup.close()
        self.qwait(300)

    def show(self, what, raw):
        self.checks.note(f'  {what}: ' + ', '.join(f'{name}={value}' for name, value in raw.items()))

    def summon(self, name, monitor, work, target, answer=None, by_way_of_the_first=False):
        """Press the key: the window must come to `monitor`, whole, with the keyboard, and paste into `target`."""
        check = self.checks.check
        start = self.popup.geometry().topLeft().toTuple()
        before = self.press(answer)
        after = self.raw()
        self.show('before', before)
        self.show('after ', after)
        self.checks.note(f'  way: {" > ".join(self.taken)}; the call took '
                         f'{(self.answered_at - self.called_at) * 1000:.0f} ms; seen by the server: {self.seen_since()}')
        self.checks.shot(name.replace(' ', '-').replace(',', ''))
        check(f'{name}: it is in sight', self.in_sight())
        check(f'{name}: it is on the monitor of the user', self.monitor() == monitor)
        check(f'{name}: it has the keyboard', self.has_keyboard())
        if self.shared_desktops:
            check(f'{name}: the user stays on their desktop',
                  before['_NET_CURRENT_DESKTOP'] == after['_NET_CURRENT_DESKTOP'])
        if self.popup.isVisible():
            check(f'{name}: the work is as it was', self.work() == work, self.work())
            wanted = self.others.get(target)
            check(f'{name}: the next paste goes into {target or "no window of ours"}',
                  self.popup._prev == str(wanted) if wanted else
                  self.popup._prev in (None, '') or int(self.popup._prev) != int(self.popup.winId()),
                  self._name(int(self.popup._prev)) if (self.popup._prev or '').isdigit() else self.popup._prev)
        noted = self.seen_since()
        shown = [each for each in noted if each[1] == 2]
        there = self.popup.geometry().topLeft().toTuple()
        # (it was in sight where it comes from, or KWin says so)
        known = [there, start] if before['map_state'] == 'Viewable' else [there]
        elsewhere = [(each, after[0] - each[0]) for each, after in zip(noted, noted[1:])
                     if each[1] == 2
                     and not any(abs(each[2][0] + x) + abs(each[2][1] + y) <= 1 for x, y in known)]
        # At `by_way_of_the_first` awesome names the first monitor's desktop as the current one: the popup is there
        # for a moment (0 to 57 ms measured), where the user is not looking.
        limit = 200 if by_way_of_the_first else 16      # else not for one picture of the screen
        check(f'{name}: it is not seen on the way for {limit} ms',
              sum(lasted for _each, lasted in elsewhere) < limit, elsewhere or '')
        came = next((each[0] for each in shown if each[3] and each[2] == (-there[0], -there[1])), None)
        self.checks.note(f'  {name}: there with the keyboard {came} ms after the program was called')
        x('xdotool', 'type', 'x')
        self.qwait(200)
        check(f'{name}: what is typed arrives', 'x' in self.popup.edit.toPlainText())
        before = self.press()
        check(f'{name}: the same key again closes it', not self.popup.isVisible(),
              f'{" > ".join(self.taken)}; in front: {before["_NET_ACTIVE_WINDOW"]}, {before["map_state"]}')
        self.end()

    def users_monitor(self, was_open):
        """That of the window in front when the popup is open, else that of the pointer."""
        front = self._property(self.root, '_NET_ACTIVE_WINDOW')
        if was_open and front:
            window = self.display.create_resource_object('window', front)
            middle = self.root.translate_coords(window, 0, 0).x + window.get_geometry().width // 2
        else:
            middle = self.root.query_pointer().root_x
        return int(middle >= WIDTH)

    def walk(self, seed, steps):
        """No press ends in nothing: after each one the window is seen where the user is, with the keyboard, or
        it is closed because it was. Over a random row of presses and changes of desktop and monitor."""
        dice, met, bad = random.Random(seed), collections.Counter(), []
        for step in range(steps):
            did = []
            for _ in range(dice.randint(0, 2)):
                what = dice.choice(('go', 'go', 'click', 'minimise', 'another window', 'another window'))
                monitor, desktop = dice.choice((LEFT, RIGHT)), dice.randint(1, 3)
                if what == 'go':
                    self.go(monitor, desktop)
                elif what == 'click':
                    self.click(monitor)
                elif what == 'another window':      # one that is in sight gets the keyboard, as by Alt+Tab
                    shown = [n for n in self.others.values() if self.display.create_resource_object(
                        'window', n).get_attributes().map_state == 2]
                    if shown:
                        x('xdotool', 'windowactivate', dice.choice(shown))
                        self.qwait(300)
                elif self.popup.isVisible() and self.manager != 'i3':
                    x('xdotool', 'windowminimize', int(self.popup.winId()))
                    self.qwait(400)
                did.append(f'{what} {monitor}/{desktop}')
            was_open, was_seen = self.popup.isVisible(), self.in_sight()
            had_keyboard = was_seen and self.raw()['_NET_ACTIVE_WINDOW'] == 'POPUP'
            monitor = self.users_monitor(was_open)
            before = self.press()
            if had_keyboard:
                kind, good = 'closed', not self.popup.isVisible()
            else:
                kind = ('opened' if not was_open else 'keyboard back' if was_seen and self.taken[0] != '_summon'
                        else 'came from the other monitor' if was_seen else 'came from out of sight')
                good = self.in_sight() and self.has_keyboard() and self.monitor() == monitor
            met[kind] += 1
            if not good:
                bad.append((step, did, kind, before, self.raw()))
        self.checks.check(f'{steps} random presses (seed {seed}): each one closes it where it had the keyboard, or it '
                          'is seen there with it', not bad, bad or dict(met))
        # (the two kinds that are rarer have scenes of their own)
        self.checks.check('control: the walk opened it, closed it and brought it from out of sight',
                          min(met['opened'], met['closed'], met['came from out of sight']) >= 3)
        self.end()


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('manager', choices=['awesome', 'i3', 'openbox', 'kwin'])
    parser.add_argument('--shots')
    parser.add_argument('--seed', type=int, default=int(os.environ.get('WM_TEST_SEED', 564)))
    a =parser.parse_args()
    checks = Checks(a.manager, a.shots)
    data = tempfile.mkdtemp()
    start_the_server()
    os.environ.update(WHISPER_RECORDINGS_DIR=data, APPDATA=os.path.join(data, 'appdata'),
                      XDG_CONFIG_HOME=os.path.join(data, 'config'), QT_QPA_PLATFORM='xcb')
    manager = subprocess.Popen(commands(a.manager), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    app = QApplication([])
    from whispernib import i18n
    from whispernib.ui import correction_popup as cp
    from whispernib.ui.theme import apply_theme
    apply_theme(app)
    i18n.install('zh_TW', app, [os.path.join(REPO, 'translations')])
    with open(os.path.join(data, 'index.tsv'), 'w', encoding='utf-8') as f:
        for n in range(14):
            f.write(f'20261223-1015{n:02d}-000.wav\t1.00\t這是第 {n + 1} 句測試的句子 \n')
    scene = Scene(checks, cp, app)
    if not scene.wait(lambda: '_NET_SUPPORTING_WM_CHECK(WINDOW)' in x(
            'xprop', '-root', '_NET_SUPPORTING_WM_CHECK'), 20):
        checks.check('the window manager runs', False)
        return 1
    QTest.qWait(1000)
    screens = [screen.geometry().getRect() for screen in app.screens()]
    checks.check('control: Qt sees two monitors', len(screens) == 2, screens)
    checks.note('_NET_NUMBER_OF_DESKTOPS: ' + x('xprop', '-root', '_NET_NUMBER_OF_DESKTOPS').strip())

    popup = scene.popup = cp.CorrectionPopup()
    for name in ('open_popup', 'close', '_take_focus', '_summon'):
        real = getattr(popup, name, None)
        if real is not None:
            def noted(*args, _name=name, _real=real, **how):
                scene.taken.append(_name)
                answer = _real(*args, **how)
                scene.note_number()         # another one after a close
                return answer
            setattr(popup, name, noted)
    subprocess.Popen([sys.executable, '-c', WATCHER, '/tmp/number', WATCHED])

    # The user's windows: "one" on desktop 1 left, "three" on desktop 3 left, "right" on desktop 1 right (where
    # each monitor has desktops of its own; else on desktop 1 too). Desktop 2 is empty everywhere.
    own_desktops = not scene.shared_desktops
    scene.go(LEFT, 3)
    scene.another('three', LEFT)
    scene.go(LEFT, 1)
    scene.another('one', LEFT)
    scene.go(RIGHT, 1)
    scene.another('right', RIGHT)

    scene.begin()
    before = scene.press()
    scene.show('before', before)
    checks.check('here with the keyboard: it is closed', not popup.isVisible(), ' > '.join(scene.taken))
    scene.end()

    scene.begin()
    scene.click(RIGHT)
    scene.pointer(LEFT, (20, 1150))
    x('xdotool', 'windowactivate', scene.others['one'])
    scene.qwait(400)
    before = scene.press()
    scene.show('before', before)
    checks.check('here without the keyboard: it gets it and stays',
                 before['_NET_ACTIVE_WINDOW'] == 'one' and scene.has_keyboard() and scene.in_sight(),
                 ' > '.join(scene.taken))
    scene.end()

    work = scene.begin()
    scene.go(LEFT, 2)
    scene.summon('another desktop, empty', LEFT, work, None)

    work = scene.begin()
    scene.go(LEFT, 3)
    scene.click(LEFT)
    scene.summon('another desktop, with a window', LEFT, work, 'three')

    work = scene.begin()
    if own_desktops:
        scene.go(RIGHT, 1)
    scene.click(RIGHT)
    checks.check('control: it is in sight on the other monitor', scene.in_sight())
    scene.summon('another monitor, with a window', RIGHT, work, 'right')

    if own_desktops:
        work = scene.begin()
        scene.go(RIGHT, 2)
        checks.check('control: it is in sight on the other monitor', scene.in_sight())
        scene.summon('another monitor, empty', RIGHT, work, None)

        work = scene.begin()
        scene.go(LEFT, 2)
        scene.go(RIGHT, 1)
        scene.click(RIGHT)
        checks.check('control: it is out of sight', not scene.in_sight())
        scene.summon('a hidden desktop of another monitor', RIGHT, work, 'right')

        work = scene.begin(RIGHT, 1)        # nothing in front: the number that awesome gives is the LEFT one's
        scene.go(RIGHT, 2)
        checks.check('control: it is out of sight', not scene.in_sight())
        scene.summon('another desktop of the right monitor, empty', RIGHT, work, None, by_way_of_the_first=True)

        work = scene.begin()
        scene.go(LEFT, 2)
        scene.go(RIGHT, 2)
        checks.check('control: it is out of sight', not scene.in_sight())
        scene.summon('a hidden desktop of another monitor, empty', RIGHT, work, None, by_way_of_the_first=True)

    if a.manager != 'kwin':     # which takes the user to a window that only asks for the keyboard
        work = scene.begin()
        scene.go(LEFT, 2)
        real = popup.desktops.bring         # as a manager that takes no notice of the request
        popup.desktops.bring = lambda window, front: lambda: True
        scene.summon('a manager that does not listen', LEFT, work, None)
        popup.desktops.bring = real

    work = scene.begin()
    scene.go(LEFT, 3)
    scene.click(LEFT)
    scene.summon("the tray's entry, on another desktop", LEFT, work, 'one',
                 lambda: popup.open_popup(str(scene.others['one']), from_tray=True))

    if a.manager != 'i3':       # which knows no minimised window
        scene.go(LEFT, 1)
        work = scene.begin()
        x('xdotool', 'windowminimize', int(popup.winId()))
        scene.qwait(500)
        checks.check('control: it is out of sight', not scene.in_sight())
        scene.click(LEFT)
        scene.summon('minimised', LEFT, work, 'one')

        work = scene.begin()
        x('xdotool', 'windowminimize', int(popup.winId()))
        scene.go(LEFT, 3)
        scene.click(LEFT)
        scene.summon('minimised on another desktop', LEFT, work, 'three')

    scene.begin()
    x('wmctrl', '-i', '-r', hex(int(popup.winId())), '-b', 'add,sticky')
    scene.qwait(300)
    scene.go(LEFT, 2)
    x('xdotool', 'windowactivate', int(popup.winId()))
    scene.qwait(300)
    if scene.in_sight():
        before = scene.press()
        scene.show('before', before)
        checks.check('on every desktop, with the keyboard: it is closed', not popup.isVisible())
    else:
        checks.note('this manager has no window on every desktop')
    scene.end()

    scene.walk(a.seed, 60)

    # Not asked for yet: the main window, which the tray shows and activates (SettingsWindow.bring_to_front).
    from PySide6.QtWidgets import QWidget
    from whispernib.ui.settings_window import SettingsWindow
    main_window = QWidget()
    main_window.end_place_editor = lambda why: None
    scene.go(LEFT, 1)
    main_window.show()
    scene.qwait(500)
    scene.go(LEFT, 3)
    scene.click(LEFT)
    before = scene._property(scene.root, '_NET_CURRENT_DESKTOP')
    SettingsWindow.bring_to_front(main_window)
    scene.qwait(500)
    number = scene.display.create_resource_object('window', int(main_window.winId()))
    checks.note(f'the main window, from another desktop: map_state {number.get_attributes().map_state} (2: viewable), '
                f'its desktop {scene._property(number, "_NET_WM_DESKTOP")}, the one shown '
                f'{scene._property(scene.root, "_NET_CURRENT_DESKTOP")}, before it was {before}')

    manager.terminate()
    return 1 if checks.failed else 0


if __name__ == '__main__':
    code = main()
    sys.stdout.flush()
    os._exit(code)
