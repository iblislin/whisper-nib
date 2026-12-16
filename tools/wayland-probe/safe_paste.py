#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The safety rules of #141 and #142 on a real desktop, with the program itself.

    safe_paste.py kde|gnome APPIMAGE SHOTS [--only correction,own,lock] [--backend wayland|x11]

  correction  a dictation into a target window, then the correction window with Shift+Enter and with
              Enter: each corrected text is in the target window, and nothing was reported
  own         a dictation while the program's own window is in front: nothing is pasted, the text is
              on the clipboard, the failure is reported
  lock        a dictation that ends after the screen was locked: the password alone unlocks, so the
              field was empty; the text is on the clipboard, the failure is reported

--backend is the target window's. On GNOME the hotkey is seen in front of an X11 window only, so a
dictation for a Wayland window starts with the X11 one in front (`correction` says which got what).
The machine needs setup-app.sh once; KDE the permission for xdotool with its box ticked; GNOME, after
each login, the password in the "keyring" dialog that the program's first start opens. The machine
stays running. An older AppImage is the control: there `lock` and `correction` must FAIL on KDE.
Exit status 1 when anything failed.
"""
import argparse
import json
import sys
import time
from pathlib import Path

from check import PROBES, Check
from vm import HERE, PASSWORD, Machine

CONFIG = '~/.config/WhisperNib-AppImage'


class Safe(Check):
    def __init__(self, machine, shots, backend):
        super().__init__(machine, shots)
        self.backend = backend

    def program(self, mode):
        """The program, freshly started, in recording mode `mode`."""
        self.out('systemctl --user stop safe-app 2>/dev/null; rm -f ~/check.txt*')
        self.out(f"sed -i 's/recording_mode: .*/recording_mode: {mode}/; "
                 f"s/silence_duration: .*/silence_duration: 2500/' {CONFIG}/config.yaml; "
                 f'rm -f {CONFIG}/recent-errors.json {CONFIG}/logs/*')
        self.spawn('safe-app', '$HOME/Apps/safe.AppImage')
        if 'up' not in self.wait('pgrep -f [w]hisper-server > /dev/null && echo up', 'up', 60):
            self.report('program', False, self.out('tail -5 ~/safe-app.out'))
        time.sleep(8)           # the window and the correction window are built after the engine

    def errors(self):
        text = self.out(f'cat {CONFIG}/recent-errors.json 2>/dev/null')
        return [e['code'] for e in json.loads(text)['entries']] if text.strip() else []

    def told(self, code):
        self.wait(f'cat {CONFIG}/recent-errors.json', code)
        return self.errors()

    def dictations(self):
        return int(self.out(f'wc -l < {CONFIG}/recordings/index.tsv').strip() or 0)

    def text(self):
        return self.out('cat ~/check.txt')

    def dictate(self, seconds=12):
        self.before = self.dictations()
        self.vm.chord('ctrl_r')
        time.sleep(seconds)
        self.vm.chord('ctrl_r')

    def arrived(self, name, seconds=6):
        """Reports whether what the program recognised last is in the target window."""
        deadline = time.monotonic() + seconds
        while True:
            heard = self.out(f'tail -1 {CONFIG}/recordings/index.tsv | cut -f3').strip()
            text = self.text()
            good = self.dictations() > self.before and len(heard) > 10 and heard in text
            if good or time.monotonic() > deadline:
                self.report(name, good, repr(text[:90]))
                return
            time.sleep(0.5)

    def word(self, word):
        self.out(f'python3 ~/probe/send_word.py {word}')

    def correction(self):
        self.program('press_to_toggle')
        kde = self.vm.name == 'kde'
        self.report('control', self.window(self.backend if kde else 'x11'))
        self.dictate()
        if not kde:         # GNOME may ask about xdotool now: allow it
            time.sleep(6)
            self.vm.shot(self.shots / f'{self.vm.name}-asks.png')
            self.vm.click(885, 271)
            time.sleep(1)
            self.vm.click(926, 189)
        self.arrived('dictation', 60)
        if not kde and self.backend == 'wayland':
            self.report('control wayland', self.window('wayland'))
        for key, mark in (('shift+ret', 'q'), ('ret', 'w')):
            time.sleep(2)
            before = self.text()
            self.word('toggle')
            time.sleep(2)
            self.vm.type(mark * 3)      # the caret is at the end of the correction box
            time.sleep(0.5)
            self.vm.shot(self.shots / f'{self.vm.name}-{key}-open.png')
            self.vm.chord(key, hold=0.1)
            text = self.wait('cat ~/check.txt', mark * 3, 8)
            # the corrected text with our mark at its end, not the typed mark alone
            good = (text.startswith(before) and text.endswith(mark * 3)
                    and len(text) > len(before) + 10)
            self.report(f'correction {key}', good, repr(text[len(before):] or text))
        self.report('nothing else reported', set(self.errors()) <= {'replace-refused'},
                    str(self.errors()))

    def own(self):
        self.program('press_to_toggle')
        self.window('x11')          # something behind it
        self.word('show')
        time.sleep(3)
        self.vm.shot(self.shots / f'{self.vm.name}-own-window.png')
        self.dictate()
        told = self.told('own-window')
        self.report('own window told', told == ['own-window'], str(told))
        self.report('own window target', self.text() == 'k', repr(self.text()))
        self.window(self.backend)
        self.vm.chord('ctrl+v')
        self.arrived('own window clipboard')

    def locked(self):
        return self.out('loginctl show-session $(loginctl show-user nib -p Display --value) '
                        '-p LockedHint --value').strip()

    def lock(self):
        # The recording ends by itself (no hotkey while locked). ALSA's file plugin hands it over at
        # once, so it is made long enough for the recognition to last until the screen is locked.
        speech = 'head -c 352000 ~/in/jfk.raw'
        self.out(f'(for i in 1 2 3 4 5 6 7 8; do {speech}; done; head -c 320000 /dev/zero) '
                 "> ~/in/long.raw; sed -i 's/jfk.raw/long.raw/' ~/.asoundrc")
        self.program('voice_activity_detection')
        self.window('x11' if self.vm.name != 'kde' else self.backend)
        before = self.before = self.dictations()
        self.vm.chord('ctrl_r')
        time.sleep(1)
        self.out('loginctl lock-session $(loginctl show-user nib -p Display --value)')
        time.sleep(1)
        self.report('locked before the recognition ended',
                    self.locked() == 'yes' and self.dictations() == before)
        self.vm.chord('shift')      # wakes the screen: the password field is there
        self.out("sed -i 's/long.raw/jfk.raw/' ~/.asoundrc")
        deadline = time.monotonic() + 120
        while self.dictations() == before and time.monotonic() < deadline:
            time.sleep(0.5)
        time.sleep(4)
        self.report('recognised while locked',
                    self.locked() == 'yes' and self.dictations() > before)
        self.vm.chord('shift')
        time.sleep(2)
        self.vm.shot(self.shots / f'{self.vm.name}-password-field.png')
        self.vm.type(PASSWORD + '\n')
        time.sleep(5)
        state = self.locked()
        self.report('the password alone unlocks', state == 'no', state)
        if state != 'no':
            self.out('loginctl unlock-session $(loginctl show-user nib -p Display --value)')
            time.sleep(2)
        # only now: with wl-clipboard installed the copy, and so the report, waits for the unlock on
        # GNOME (docs/research/wayland-input.md)
        told = self.told('screen-locked')
        self.report('lock told', told == ['screen-locked'], str(told))
        self.report('lock target',self.text() == 'k', repr(self.text()))
        self.vm.chord('ctrl+v')
        self.arrived('lock clipboard')

    def run(self, app, only):
        self.vm.start()
        self.vm.wait_ssh()
        self.out('mkdir -p ~/probe; systemctl --user stop safe-app')
        for probe in PROBES:
            self.vm.put(str(HERE / f'{probe}.py'), 'probe/')
        self.vm.put(app, 'Apps/safe.AppImage')
        self.out('chmod +x ~/Apps/safe.AppImage')
        if 'up' not in self.wait('pgrep -x "plasmashell|gnome-shell" > /dev/null && echo up',
                                 'up', 90):
            self.report('desktop session', False)
            return
        time.sleep(8)
        self.vm.chord('esc')        # GNOME opens the overview after the login
        for name in only:
            print(f'--- {name}', flush=True)
            getattr(self, name)()
        self.out('systemctl --user stop safe-app check-target')


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('machine', choices=('kde', 'gnome', 'ubuntu'))
    parser.add_argument('app')
    parser.add_argument('shots', type=Path)
    parser.add_argument('--only', default='correction,own,lock')
    parser.add_argument('--backend', default='wayland', choices=('wayland', 'x11'))
    args = parser.parse_args()
    safe = Safe(Machine(args.machine), args.shots, args.backend)
    args.shots.mkdir(parents=True, exist_ok=True)
    safe.run(args.app, args.only.split(','))
    sys.exit(1 if safe.failed else 0)


if __name__ == '__main__':
    main()
