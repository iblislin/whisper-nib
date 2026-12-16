#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Start a test machine and repeat the main checks of issue #49 (docs/research/wayland-input.md).

    check.py gnome|kde|ubuntu|wlr [--shots DIR] [--keep]

For a native Wayland window and for one on XWayland: typed keys arrive (the control: nothing else
may be in the window), the RemoteDesktop portal pastes two lines of Chinese, ibus commits them;
then the right Ctrl through the GlobalShortcuts portal with the Wayland window in front. `wlr` is
sway and then Hyprland: the paste goes through data-control and the virtual keyboard, the hotkey
is a command bound in sway's configuration and the portal on Hyprland. The text is read back from
the window itself. The machine must have been given its permissions once (the
kept disk images have them): a dialog shows as a FAIL and in the screenshot, so look there first.
--keep leaves the machine running. Exit status 1 when anything failed.
"""
import argparse
import sys
import time
from pathlib import Path

from vm import HERE, Machine

TEXT = '第一行，中文。\\n第二行 ABC'
PROBES = ('portal', 'remote_desktop', 'global_shortcut', 'ibus_commit', 'target',
          'wayland_client', 'send_word')


class Check:
    def __init__(self, machine, shots):
        self.vm, self.shots, self.failed = machine, shots, 0

    def report(self, name, good, detail=''):
        self.failed += not good
        print('PASS' if good else 'FAIL', name, detail, flush=True)
        if self.shots:
            self.shots.mkdir(parents=True, exist_ok=True)
            self.vm.shot(self.shots / f'{self.vm.name}-{name.replace(" ", "-")}.png')

    def out(self, command):
        return self.vm.ssh([command], capture_output=True, text=True).stdout

    def spawn(self, unit, command, environment=''):
        """A program of the desktop session, its output in ~/UNIT.out."""
        self.out(f'systemctl --user stop {unit} 2>/dev/null; '
                 f'systemctl --user reset-failed {unit} 2>/dev/null; '
                 f'systemd-run --user --quiet --unit={unit} {environment} '
                 f'-p StandardOutput=truncate:$HOME/{unit}.out '
                 f'-p StandardError=append:$HOME/{unit}.out {command}')

    def wait(self, command, wanted, seconds=12):
        """The command's output once it is `wanted` (or contains it), else the last output."""
        deadline = time.monotonic() + seconds
        while True:
            text = self.out(command)
            if wanted in text or time.monotonic() > deadline:
                return text
            time.sleep(0.3)

    def window(self, backend):
        """A fresh target window in front, proven by a typed key."""
        # the last window's files would answer for this one
        self.out('systemctl --user stop check-target 2>/dev/null; rm -f ~/check.txt*')
        self.spawn('check-target', 'python3 $HOME/probe/target.py $HOME/check.txt',
                   f'--setenv=GDK_BACKEND={backend}')
        self.wait('cat ~/check.txt.keys', 'active True')
        time.sleep(0.5)
        self.vm.type('k')
        return self.wait('cat ~/check.txt', 'k') == 'k'

    def run(self):
        vm = self.vm
        vm.start()
        vm.wait_ssh()
        self.out('mkdir -p ~/probe')
        for probe in PROBES:
            vm.put(str(HERE / f'{probe}.py'), 'probe/')
        if vm.name == 'wlr':
            for compositor in ('sway', 'Hyprland'):
                self.wlroots(compositor)
            return
        session = self.wait('systemctl --user is-active --quiet graphical-session.target '
                            '&& echo up', 'up', 90)
        if not session:
            self.report('desktop session', False, session)
            return
        time.sleep(5)
        vm.chord('esc')         # GNOME opens the overview after the login
        expected = 'k' + TEXT.replace('\\n', '\n')
        for backend in ('wayland', 'x11'):
            self.report(f'control {backend}', self.window(backend), 'typed keys, nothing else')
            self.spawn('check-paste', f'''python3 $HOME/probe/remote_desktop.py --keep 1 \
                       --chord shift+insert xpaste "{TEXT}"''')
            text = self.wait('cat ~/check.txt', expected)
            self.report(f'portal paste {backend}', text == expected, repr(text))
            if vm.name == 'kde':
                continue
            self.report(f'control ibus {backend}', self.window(backend))
            self.spawn('check-ibus', f'python3 $HOME/probe/ibus_commit.py "{TEXT}"')
            text = self.wait('cat ~/check.txt', expected)
            self.report(f'ibus commit {backend}', text == expected, repr(text))
            time.sleep(1)
            # the probe's exit leaves ibus without an engine (see the document)
            self.out('ibus engine xkb:us::eng')
        self.window('wayland')
        self.portal_hotkey('right ctrl portal')

    def portal_hotkey(self, name):
        self.spawn('check-hotkey', 'python3 -u $HOME/probe/global_shortcut.py '
                                   '--trigger Control_R --seconds 30')
        self.wait('cat ~/check-hotkey.out', 'bound:')
        before = self.out('cat ~/check-hotkey.out')
        self.vm.chord('ctrl_r')
        after = self.wait('cat ~/check-hotkey.out', 'Activated')
        self.report(name, 'Activated' in after and 'Activated' not in before)

    def wlroots(self, compositor):
        """No portal for the paste here: data-control and the virtual keyboard."""
        self.out(f'echo {compositor} > ~/compositor; rm -f ~/session-up; '
                 f'sudo systemctl restart getty@tty1')
        if not self.wait('ls ~/session-up', 'session-up', 60):
            self.report(f'{compositor} session', False)
            return
        time.sleep(4)
        expected = 'k' + TEXT.replace('\\n', '\n')
        for backend in ('wayland', 'x11'):
            self.report(f'{compositor} control {backend}', self.window(backend))
            self.spawn('check-paste',
                       f'python3 $HOME/probe/wayland_client.py --keep 1 paste "{TEXT}"')
            text = self.wait('cat ~/check.txt', expected)
            self.report(f'{compositor} paste {backend}', text == expected, repr(text))
        self.window('wayland')
        if compositor == 'Hyprland':
            self.portal_hotkey('Hyprland right ctrl portal')
            return
        self.out('rm -f ~/send_word.log')
        self.vm.chord('ctrl+alt+j')
        self.report('sway bound command', bool(self.wait('cat ~/send_word.log', 'show')))


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('machine')
    parser.add_argument('--shots', type=Path)
    parser.add_argument('--keep', action='store_true')
    args = parser.parse_args()
    machine = Machine(args.machine)
    check = Check(machine, args.shots)
    check.run()
    if not args.keep:
        machine.stop()
    sys.exit(1 if check.failed else 0)


if __name__ == '__main__':
    main()
