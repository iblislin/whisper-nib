#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Put text into the focused window through the RemoteDesktop portal (issue #49, question 2).

    remote_desktop.py [--delay S] [--keep S] [--token FILE | --no-token] MODE [TEXT]

MODE:
  info     print the portal versions and leave
  start    ask for the permission only
  paste    the portal's clipboard takes the text, then the paste chord (--chord)
  xpaste   the text goes on the X11 clipboard (xsel or xclip, through XWayland), then the chord
  chord    the paste chord only, --times times over one session, --keep seconds apart
  keys     type the text as key symbols (Unicode keysyms); no clipboard
  restore  like paste, but read the old clipboard first and offer it again afterwards
  loop     hold one session open; read lines from stdin, `paste` each (\\n is a line break)

--delay waits before acting, --keep keeps the session open after it. --token is where the restore
token lives; the portal hands out a new one at every start. Every step is printed with its time.
"""
import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

from portal import Portal, Refused

SAY_FROM = time.monotonic()
KEYBOARD = 1
PERSIST_UNTIL_REVOKED = 2
KEYSYMS = {'ctrl': 0xffe3, 'shift': 0xffe1, 'alt': 0xffe9, 'insert': 0xff63, 'return': 0xff0d,
           'v': 0x76}
KEYCODES = {'ctrl': 29, 'shift': 42, 'alt': 56, 'insert': 110, 'return': 28, 'v': 47}
TEXT_TYPES = ['text/plain;charset=utf-8', 'text/plain', 'UTF8_STRING', 'STRING', 'TEXT']


def say(*words):
    print(f'{time.monotonic() - SAY_FROM:7.3f}', *words, flush=True)


class Typist:
    def __init__(self, token_file, clipboard):
        self.portal = Portal()
        self.token_file = token_file
        self.offer = None
        self.text_on_clipboard = None
        self.served = 0
        portal = self.portal
        self.session = portal.create_session('RemoteDesktop')
        options = {'types': ('u', KEYBOARD), 'persist_mode': ('u', PERSIST_UNTIL_REVOKED)}
        if token_file and token_file.exists():
            options['restore_token'] = ('s', token_file.read_text().strip())
            say('restore token given')
        portal.request('RemoteDesktop', 'SelectDevices', 'oa{sv}', self.session, options=options)
        if clipboard:
            portal.call('Clipboard', 'RequestClipboard', 'oa{sv}', self.session, {})
        say('asking')
        results = portal.request('RemoteDesktop', 'Start', 'osa{sv}', self.session, '')
        say('allowed:', {k: v if k != 'restore_token' else '...' for k, v in results.items()})
        if token_file and results.get('restore_token'):
            token_file.parent.mkdir(parents=True, exist_ok=True)
            token_file.write_text(results['restore_token'])

    # --- keys -------------------------------------------------------------------------------

    def key(self, value, down, code=False):
        self.portal.call('RemoteDesktop',
                         'NotifyKeyboardKeycode' if code else 'NotifyKeyboardKeysym', 'oa{sv}iu',
                         self.session, {}, value, int(down))

    def chord(self, chord, code=True):
        names = chord.split('+')
        table = KEYCODES if code else KEYSYMS
        for name in names:
            self.key(table[name], True, code)
        for name in reversed(names):
            self.key(table[name], False, code)
        say('sent', chord)

    def type(self, text, pause=0.0):
        for char in text:
            symbol = KEYSYMS['return'] if char == '\n' else \
                ord(char) if ord(char) < 0x100 else 0x01000000 | ord(char)
            self.key(symbol, True)
            self.key(symbol, False)
            time.sleep(pause)
        say(f'typed {len(text)} characters')

    # --- clipboard --------------------------------------------------------------------------

    def set_clipboard(self, text):
        self.text_on_clipboard = text
        self.portal.call('Clipboard', 'SetSelection', 'oa{sv}', self.session,
                         {'mime_types': ('as', TEXT_TYPES)})
        say('clipboard offered')

    def read_clipboard(self):
        """What another program holds, or None. The portal says what is there when it changes and
        once after Start."""
        self.serve(0.3)
        if not self.offer:
            return None
        wanted = next((t for t in TEXT_TYPES if t in self.offer), None)
        if wanted is None:
            return None
        fd = self.portal.call('Clipboard', 'SelectionRead', 'os', self.session, wanted)
        with fd.to_file('rb') as f:
            os.set_blocking(f.fileno(), True)
            return f.read().decode('utf-8', 'replace')

    def serve(self, seconds):
        """Answer the programs that ask for our text."""
        deadline = time.monotonic() + seconds
        while (left := deadline - time.monotonic()) > 0:
            signal = self.portal.next_signal(left)
            if signal is None:
                return
            member, body = signal[:2]
            if member == 'SelectionTransfer':
                mime, serial = body[1:]
                fd = self.portal.call('Clipboard', 'SelectionWrite', 'ou', self.session, serial)
                with fd.to_file('wb') as f:
                    os.set_blocking(f.fileno(), True)
                    f.write(self.text_on_clipboard.encode())
                self.portal.call('Clipboard', 'SelectionWriteDone', 'oub', self.session, serial,
                                 True)
                self.served += 1
                say('handed the text over as', mime)
            elif member == 'SelectionOwnerChanged':
                options = {k: v[1] for k, v in body[1].items()}
                mine = options.get('session_is_owner')
                say('clipboard owner changed; ours:', mine, options.get('mime_types'))
                if not mine:
                    self.offer = options.get('mime_types')
                    if isinstance(self.offer, tuple):       # some portals wrap it once more
                        self.offer = self.offer[0]
            elif member == 'Closed':
                say('the session was closed')
                return


def x11_copy(text, selection='clipboard'):
    """Put the text on an X11 selection; `primary` is what Shift+Insert pastes in terminals."""
    for tool in (['xsel', f'--{selection}', '--input'], ['xclip', '-selection', selection]):
        try:
            subprocess.run(tool, input=text.encode(), check=True)
            return
        except FileNotFoundError:
            continue
    sys.exit('neither xsel nor xclip')


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--delay', type=float, default=0)
    parser.add_argument('--keep', type=float, default=1)
    parser.add_argument('--times', type=int, default=1)
    parser.add_argument('--chord', default='ctrl+v')
    parser.add_argument('--symbols', action='store_true',
                        help='send the chord as key symbols, not evdev key codes')
    parser.add_argument('--pause', type=float, default=0.0, help='between two typed characters')
    parser.add_argument('--token', type=Path,
                        default=Path.home() / '.cache/wn49-restore-token')
    parser.add_argument('--no-token', action='store_true')
    parser.add_argument('mode')
    parser.add_argument('text', nargs='?', default='')
    args = parser.parse_args()
    text = args.text.replace('\\n', '\n')

    if args.mode == 'info':
        portal = Portal()
        for name in ('RemoteDesktop', 'GlobalShortcuts', 'Clipboard', 'InputCapture'):
            try:
                print(name, portal.version(name))
            except RuntimeError as error:
                print(name, 'absent:', error)
        return
    clipboard = args.mode in ('paste', 'restore', 'loop')
    try:
        typist = Typist(None if args.no_token else args.token, clipboard)
    except Refused as error:
        say('refused:', error)
        sys.exit(1)
    time.sleep(args.delay)
    if args.mode == 'paste':
        typist.set_clipboard(text)
        typist.chord(args.chord, not args.symbols)
    elif args.mode == 'restore':
        old = typist.read_clipboard()
        say('the old clipboard:', repr(old))
        typist.set_clipboard(text)
        typist.chord(args.chord, not args.symbols)
        typist.serve(0.4)
        if old is not None:
            typist.set_clipboard(old)
    elif args.mode == 'xpaste':
        x11_copy(text)
        if 'insert' in args.chord:
            x11_copy(text, 'primary')
        time.sleep(0.15)
        typist.chord(args.chord, not args.symbols)
    elif args.mode == 'chord':
        for _ in range(args.times):
            typist.chord(args.chord, not args.symbols)
            typist.serve(args.keep)
    elif args.mode == 'keys':
        typist.type(text, args.pause)
    elif args.mode == 'loop':
        for line in sys.stdin:
            typist.set_clipboard(line.rstrip('\n').replace('\\n', '\n'))
            typist.chord(args.chord, not args.symbols)
            typist.serve(0.5)
    typist.serve(args.keep)
    say('done; text handed over', typist.served, 'times')


if __name__ == '__main__':
    main()
