#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The program itself dictates into a Wayland and an X11 window, and what the user had copied is there
afterwards (issue #49, steps 3 to 5).

    program_paste.py sway|Hyprland|kde|gnome APPIMAGE SHOTS [--backend wayland,x11]

For each target window: a typed key (the control), two selections of the user's, a dictation started
with the right Ctrl, the recognised text in the window, and both selections as they were.
On sway and Hyprland the right Ctrl is bound to `AppImage --record toggle`; on KDE and GNOME it is the
program's own hotkey (on GNOME only an X11 window sees it). Then a second dictation, because after
the first one the user's text is a selection of the program's own; and the time `--record` takes.
The machine needs setup-app.sh once. It stays running. Exit status 1 when anything failed.
"""
import argparse
import sys
import time
from pathlib import Path

from check import PROBES
from safe_paste import Safe
from vm import HERE, Machine

COMMAND = '~/Apps/safe.AppImage --record toggle'
BIND = {'sway': ('~/.config/sway/config', f'bindsym Control_R exec {COMMAND}'),
        'Hyprland': ('~/.config/hypr/hyprland.lua',
                     f'hl.bind("Control_R", hl.dsp.exec_cmd("{COMMAND}"))')}
COPIED, MARKED = '使用者複製的 old', 'marked'


class ProgramPaste(Safe):
    def __init__(self, machine, shots, desktop):
        super().__init__(machine, shots, 'wayland')
        self.desktop, self.allowed = desktop, False

    def report(self, name, good, detail=''):
        super().report(f'{self.desktop} {name}', good, detail)

    def dictate(self, seconds=0):
        # ALSA's file plugin hands the recording over at once, so it ends by its longest duration; a
        # second press would begin another one, whose text lands in the next window
        self.before = self.dictations()
        self.vm.chord('ctrl_r')
        if self.desktop == 'gnome' and not self.allowed:
            time.sleep(20)          # GNOME asks about xdotool once per login: allow it
            self.vm.shot(self.shots / 'gnome-asks.png')
            self.vm.click(885, 271)
            time.sleep(1)
            self.vm.click(926, 189)
            self.allowed = True

    def in_session(self, command):
        return self.vm.session([command], capture_output=True, text=True).stdout

    def selections(self):
        return [self.in_session(f'timeout 5 wl-paste -n {which}') for which in ('', '--primary')]

    def target(self, backend):
        # in units of their own: wl-copy has to stay to hand the text over
        self.spawn('check-copy', f"wl-copy --foreground -- '{COPIED}'")
        self.spawn('check-mark', f'wl-copy --foreground --primary -- {MARKED}')
        deadline = time.monotonic() + 10
        while (before := self.selections()) != [COPIED, MARKED] and time.monotonic() < deadline:
            time.sleep(0.5)
        self.report(f'control {backend}', self.window(backend) and before == [COPIED, MARKED], str(before))
        for time_ in ('first', 'second'):
            self.dictate()
            self.arrived(f'{time_} dictation {backend}', 60)
            time.sleep(1.5)
            after = self.selections()
            self.report(f'{time_} clipboard back {backend}', after == before, str(after))

    def bind(self):
        """The right Ctrl runs the command instead of what the machine was set up with."""
        path, line = BIND[self.desktop]
        self.out(f"sed -i '/Control_R/d' {path}; echo '{line}' >> {path}; "
                 f'echo {self.desktop} > ~/compositor; rm -f ~/session-up; '
                 'sudo systemctl restart getty@tty1')
        if not self.wait('ls ~/session-up', 'session-up', 60):
            self.report('session', False)
        time.sleep(4)

    def run(self, app, backends):
        self.vm.start()
        self.vm.wait_ssh()
        self.out('mkdir -p ~/probe ~/Apps; systemctl --user stop safe-app 2>/dev/null')
        for probe in PROBES:
            self.vm.put(str(HERE / f'{probe}.py'), 'probe/')
        self.vm.put(app, 'Apps/safe.AppImage')
        self.out('chmod +x ~/Apps/safe.AppImage')
        if self.desktop in BIND:
            self.bind()
        else:
            self.wait('pgrep -x "plasmashell|gnome-shell" > /dev/null && echo up', 'up', 90)
            time.sleep(8)
            self.vm.chord('esc')
        self.program('press_to_toggle')
        for backend in backends:
            self.target(backend)
        self.report('nothing reported', self.errors() == [], str(self.errors()))
        lines = self.out('cd ~; for i in 1 2 3 4 5; do s=$(date +%s%N); Apps/safe.AppImage --record stop '
                         '|| echo failed; e=$(date +%s%N); echo $(((e - s) / 1000000)); done')
        self.report('--record time', 'failed' not in lines, 'ms: ' + ' '.join(lines.split()))
        self.out('systemctl --user stop safe-app check-target')


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('desktop', choices=('sway', 'Hyprland', 'kde', 'gnome'))
    parser.add_argument('app')
    parser.add_argument('shots', type=Path)
    parser.add_argument('--backend', default='wayland,x11')
    args = parser.parse_args()
    args.shots.mkdir(parents=True, exist_ok=True)
    check = ProgramPaste(Machine('wlr' if args.desktop in BIND else args.desktop), args.shots, args.desktop)
    check.run(args.app, args.backend.split(','))
    sys.exit(1 if check.failed else 0)


if __name__ == '__main__':
    main()
