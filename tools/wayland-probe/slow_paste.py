#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#267: what a program that is busy when the paste key comes gets in a Wayland session, the dictated text or the
old clipboard. Inside a headless session of a container (nested/session.sh, gnome-test/session.sh), never on
a desktop somebody uses.

    slow_paste.py sway|kde|gnome [--src DIR] [--manager] [--backend wayland,x11]

The program's own InputSimulator pastes into target.py (GTK 4). The key: on sway the program's own virtual
keyboard; on KDE org_kde_kwin_fake_input and on GNOME a virtual device of the shell, in place of a permission
that nobody can give in a container. --src: the src/ directory to use, to compare two versions. --manager: a
clipboard manager that reads every new text runs too (wl-paste --watch; not on GNOME, which has one inside).
"""
import argparse
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PICTURE = b'\x89PNG\r\n\x1a\n' + bytes(range(256)) * 400
LIMIT_S = 20


def kde_key():
    from whisperwriter.wayland.wire import Client, string, uint
    client = Client()
    fake = client.bind('org_kde_kwin_fake_input', 4)
    client.send(fake, 0, string('probe') + string('test'))
    for code, state in ((42, 1), (110, 1), (110, 0), (42, 0)):
        client.send(fake, 10, uint(code, state))
        client.sync()
        time.sleep(0.02)
    client.close()


SHIFT_INSERT = ('[[Clutter.KEY_Shift_L, 1], [Clutter.KEY_Insert, 1], [Clutter.KEY_Insert, 0], '
                '[Clutter.KEY_Shift_L, 0]]')


def gnome_key(keys=SHIFT_INSERT):
    script = '''const Clutter = imports.gi.Clutter;
const seat = global.stage.context.get_backend().get_default_seat();
global._probeKeyboard ??= seat.create_virtual_device(Clutter.InputDeviceType.KEYBOARD_DEVICE);
const d = global._probeKeyboard, t = () => Math.floor(GLib.get_monotonic_time());
for (const [key, state] of ''' + keys + ''')
    d.notify_keyval(t(), key, state ? Clutter.KeyState.PRESSED : Clutter.KeyState.RELEASED);
'typed\''''
    subprocess.run(['gdbus', 'call', '--session', '-d', 'org.gnome.Shell', '-o', '/org/gnome/Shell', '-m',
                    'org.gnome.Shell.Eval', script], check=True, stdout=subprocess.DEVNULL, timeout=10)


def plug_a_keyboard_in():
    """A headless sway has no keyboard, so no window gets the focus. The client whose keyboard it is."""
    sys.path.insert(0, str(HERE / 'nested'))
    from fake_input import KEYBOARDS, KEYMAP
    from whisperwriter.wayland.wire import Client, uint
    client = Client()
    seat, manager = client.bind('wl_seat', 1), client.bind(KEYBOARDS, 1)
    keyboard = client.new_id()
    client.send(manager, 0, uint(seat, keyboard))
    with tempfile.TemporaryFile() as keymap:
        data = KEYMAP.encode() + b'\0'
        keymap.write(data)
        keymap.flush()
        client.send(keyboard, 0, uint(1, len(data)), fd=keymap.fileno())
        client.sync()
    return client


class Desktop:
    def __init__(self, name):
        self.name = name
        self.keyboard = plug_a_keyboard_in() if name == 'sway' else None
        if name == 'gnome':         # the same: its virtual keyboard has to exist before the window
            gnome_key('[[Clutter.KEY_Shift_L, 1], [Clutter.KEY_Shift_L, 0]]')

    def copy(self, data, kind=None):
        command = (['xclip', '-selection', 'clipboard', '-i'] if self.name == 'gnome' else ['wl-copy'])
        subprocess.run(command + (['-t', kind] if kind else []), input=data, check=True, timeout=10,
                       stdout=subprocess.DEVNULL)
        time.sleep(0.3)

    def there(self, kind=None):
        command = (['xclip', '-selection', 'clipboard', '-o'] if self.name == 'gnome' else ['wl-paste', '-n'])
        return subprocess.run(command + (['-t', kind] if kind else []), capture_output=True, timeout=10).stdout

    def focus(self):
        if self.name == 'gnome':
            subprocess.run([HERE.parent / 'gnome-test' / 'shell.sh', 'focus', 'target'], check=True,
                           stdout=subprocess.DEVNULL, timeout=10)


class Target:
    def __init__(self, desktop, backend, holds):
        self.out = Path(tempfile.mkdtemp()) / 't.txt'
        self.process = subprocess.Popen([os.environ.get('PROBE_GTK_PYTHON', '/usr/bin/python3'), HERE / 'target.py',
                                         self.out, holds], env={**os.environ, 'GDK_BACKEND': backend},
                                        stderr=subprocess.DEVNULL)
        self.wait(lambda: 'active True' in self.keys() or time.sleep(0.2) or desktop.focus(), 'the focus')

    def keys(self):
        path = Path(f'{self.out}.keys')
        return path.read_text() if path.exists() else ''

    def text(self):
        return self.out.read_text()

    @staticmethod
    def wait(condition, what=None):
        end = time.monotonic() + LIMIT_S
        while not condition():
            if time.monotonic() > end:
                if what:
                    raise SystemExit(f'waited {LIMIT_S} s for {what}')
                return
            time.sleep(0.05)

    def end(self):
        self.process.kill()
        self.process.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('desktop', choices=('sway', 'kde', 'gnome'))
    parser.add_argument('--src', default=str(HERE.parents[1] / 'src'))
    parser.add_argument('--backend', default='wayland,x11')
    parser.add_argument('--manager', action='store_true')
    options = parser.parse_args()
    sys.path.insert(0, options.src)
    from whisperwriter import input_simulation
    from whisperwriter.utils import ConfigManager
    lines, reported = [], []
    ConfigManager.get_config_value = classmethod(
        lambda cls, *keys: {'input_method': 'clipboard'}.get(keys[-1], 0))
    ConfigManager.console_print = classmethod(lambda cls, line: lines.append(line))
    input_simulation.blocked_reason = lambda: None
    input_simulation.InputSimulator._report_paste = lambda self, error: reported.append(type(error).__name__)
    route = input_simulation.WaylandRoute
    press = {'kde': kde_key, 'gnome': gnome_key}.get(options.desktop)
    if press:
        prepare = route.prepare

        def prepared(self):
            prepare(self)
            self._press = lambda _chord: press() or True
        route.prepare = prepared

    desktop, typist = Desktop(options.desktop), input_simulation.InputSimulator()

    def dictate(text):
        """On a thread that is not the main one, as in the program."""
        thread = threading.Thread(target=typist.typewrite, args=(text,))
        thread.start()
        thread.join()

    def settle():
        for thread in threading.enumerate():
            if thread.name == 'clipboard-later':
                thread.join()

    manager = None
    if options.manager:
        log = open('/tmp/manager.log', 'wb')
        manager = subprocess.Popen(['wl-paste', '--watch', 'cat'], stdout=log)
        time.sleep(1)
    try:
        for backend in options.backend.split(','):
            for holds, texts, old in (('0', ['one'], 'text'), ('0.6', ['two'], 'text'), ('2', ['three'], 'text'),
                                      ('never', ['four'], 'text'), ('0,0,0.6', ['A', 'B', 'C'], 'picture'),
                                      ('1.5,0', ['D', 'E'], 'text'), ('0', ['F'], 'nothing')):
                lines.clear()
                reported.clear()
                target = Target(desktop, backend, holds)
                if old == 'nothing':
                    if options.desktop == 'gnome':
                        target.end()
                        continue
                    subprocess.run(['wl-copy', '--clear'], check=True, timeout=10)
                else:
                    desktop.copy(*((PICTURE, 'image/png') if old == 'picture' else (b'old',)))
                    desktop.focus()
                for text in texts:
                    dictate(f'{text} ')
                wanted = ''.join(f'{text} ' for text in texts)
                if holds != 'never':
                    target.wait(lambda: len(target.text()) >= len(wanted) or target.text().endswith('old'))
                settle()
                time.sleep(0.6)         # (who reads sooner after the old text went back is taken for a manager)
                now = desktop.there('image/png') if old == 'picture' else desktop.there()
                right = now == {'text': b'old', 'picture': PICTURE, 'nothing': b''}[old]
                got = target.text()
                good = got == ('' if holds == 'never' else wanted)
                what = 'back' if right else repr(now[:20])
                print(f'{options.desktop} {backend:7} busy {holds:8} old {old:8} pasted {"right" if good else repr(got):10} '
                      f'old content {what:6} {",".join(reported)}', flush=True)
                for line in lines:
                    if line.startswith('Clipboard:') or 'compositor' in line and holds == '0':
                        print('     ', line[:150])
                target.end()
    finally:
        if manager:
            manager.kill()
            print('the manager read', Path('/tmp/manager.log').read_bytes()[-60:])


if __name__ == '__main__':
    main()
