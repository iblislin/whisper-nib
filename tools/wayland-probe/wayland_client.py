#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A Wayland client of the standard library alone, for the two protocols that paste without a portal
(issue #49, question 2): data-control (read and set the clipboard without the focus; sway,
Hyprland, KWin) and virtual-keyboard (press keys; sway, Hyprland).

    wayland_client.py [--chord shift+insert] [--keep S] MODE [TEXT]

MODE:
  globals  the protocols the compositor offers
  read     print the clipboard and the primary selection
  set      hold TEXT on both selections for --keep seconds
  keys     press the chord only
  paste    read both selections, set TEXT on both, press the chord, put the old text back and go on
           holding it for --keep seconds

The virtual keyboard gets the seat's own keymap, so a key code means the same as on the real
keyboard. (wtype sends a keymap of its own; X11 programs miss the change and get other keys.)
"""
import argparse
import os
import select
import socket
import struct
import sys
import tempfile
import time
from array import array

KEYS = {'ctrl': (29, 4), 'shift': (42, 1), 'insert': (110, 0), 'v': (47, 0), 'f8': (66, 0)}
TEXT_TYPES = ['text/plain;charset=utf-8', 'text/plain', 'UTF8_STRING', 'STRING', 'TEXT']
OURS = 'application/x-whispernib'       # marks a selection as this client's own
START = time.monotonic()


def say(*words):
    print(f'{time.monotonic() - START:7.3f}', *words, flush=True)


def text_arg(text):
    data = text.encode() + b'\0'
    return struct.pack('<I', len(data)) + data + bytes(-len(data) % 4)


def read_text(body, at):
    size = struct.unpack_from('<I', body, at)[0]
    return body[at + 4:at + 3 + size].decode(), at + 4 + size + (-size % 4)


class Client:
    """One connection: requests out, events handed to the object they are for."""

    def __init__(self):
        path = os.path.join(os.environ['XDG_RUNTIME_DIR'],
                            os.environ.get('WAYLAND_DISPLAY', 'wayland-0'))
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.connect(path)
        self.buffer, self.fds, self.last_id = b'', [], 1
        self.handlers = {1: self._on_display}
        self.globals = {}
        self.registry = self.new_id(self._on_registry)
        self.send(1, 1, struct.pack('<I', self.registry))
        self.sync()

    def new_id(self, handler=None):
        self.last_id += 1
        self.handlers[self.last_id] = handler
        return self.last_id

    def send(self, target, opcode, body=b'', fd=None):
        data = struct.pack('<II', target, (8 + len(body)) << 16 | opcode) + body
        extra = [] if fd is None else [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array('i', [fd]))]
        self.sock.sendmsg([data], extra)

    def pump(self, seconds):
        """Read and dispatch what comes within `seconds`; returns whether anything came."""
        if not select.select([self.sock], [], [], max(0, seconds))[0]:
            return False
        data, extra, _flags, _addr = self.sock.recvmsg(65536, socket.CMSG_SPACE(28 * 4))
        if not data:
            raise ConnectionError('the compositor closed the connection')
        for _level, _kind, value in extra:
            got = array('i')
            got.frombytes(value[:len(value) - len(value) % 4])
            self.fds += got
        self.buffer += data
        while len(self.buffer) >= 8:
            target, word = struct.unpack_from('<II', self.buffer)
            if len(self.buffer) < word >> 16:
                break
            body, self.buffer = self.buffer[8:word >> 16], self.buffer[word >> 16:]
            handler = self.handlers.get(target)
            if handler:
                handler(word & 0xffff, body)
        return True

    def sync(self):
        done = []
        callback = self.new_id(lambda _op, _body: done.append(1))
        self.send(1, 0, struct.pack('<I', callback))
        while not done:
            if not self.pump(5):
                raise TimeoutError('no answer from the compositor')

    def bind(self, interface, version, handler=None):
        name, offered = self.globals[interface]
        number = self.new_id(handler)
        self.send(self.registry, 0, struct.pack('<I', name) + text_arg(interface)
                  + struct.pack('<II', min(version, offered), number))
        return number

    def _on_display(self, opcode, body):
        if opcode == 0:
            target, code = struct.unpack_from('<II', body)
            raise RuntimeError(f'protocol error on {target}, code {code}: {read_text(body, 8)[0]}')

    def _on_registry(self, opcode, body):
        if opcode == 0:
            interface, at = read_text(body, 4)
            self.globals[interface] = (struct.unpack_from('<I', body)[0],
                                       struct.unpack_from('<I', body, at)[0])


class Clipboard:
    """Both selections through data-control, the ext protocol or the older wlr one."""

    def __init__(self, client, seat):
        self.client, self.offers = client, {}
        self.current = {'clipboard': None, 'primary': None}
        self.texts, self.sources = {}, {}
        for interface in ('ext_data_control_manager_v1', 'zwlr_data_control_manager_v1'):
            if interface in client.globals:
                self.manager = client.bind(interface, 2)
                break
        else:
            sys.exit('no data-control protocol here')
        self.device = client.new_id(self._on_device)
        client.send(self.manager, 1, struct.pack('<II', self.device, seat))
        client.sync()

    def _on_device(self, opcode, body):
        number = struct.unpack_from('<I', body)[0] if body else 0
        if opcode == 0:
            types = self.offers[number] = []
            self.client.handlers[number] = \
                lambda _op, data: types.append(read_text(data, 0)[0])
        elif opcode in (1, 3):
            self.current['clipboard' if opcode == 1 else 'primary'] = number or None

    def read(self, which):
        number = self.current[which]
        if OURS in self.offers.get(number, []):
            return None         # asking ourselves would wait for our own answer
        wanted =next((t for t in TEXT_TYPES if t in self.offers.get(number, [])), None)
        if wanted is None:
            return None
        here, there = os.pipe()
        self.client.send(number, 0, text_arg(wanted), fd=there)
        os.close(there)
        with open(here, 'rb') as pipe:
            chunks, deadline = [], time.monotonic() + 1
            while select.select([pipe], [], [], max(0, deadline - time.monotonic()))[0]:
                chunk = os.read(here, 65536)
                if not chunk:
                    break
                chunks.append(chunk)
        return b''.join(chunks).decode('utf-8', 'replace')

    def set(self, which, text):
        source = self.client.new_id(lambda op, body: self._on_source(source, which, op, body))
        self.texts[source] = text
        self.sources[which] = source
        self.client.send(self.manager, 0, struct.pack('<I', source))
        for mime in [*TEXT_TYPES, OURS]:
            self.client.send(source, 0, text_arg(mime))
        self.client.send(self.device, 0 if which == 'clipboard' else 2, struct.pack('<I', source))

    def _on_source(self, source, which, opcode, body):
        if opcode == 0:
            fd = self.client.fds.pop(0)
            try:
                with open(fd, 'wb') as pipe:
                    pipe.write(self.texts[source].encode())
            except BrokenPipeError:
                return          # the reader gave up
            say(f'handed the {which} over as {read_text(body, 0)[0]}')
        elif opcode == 1:
            say(f'another program took the {which}')


class Keyboard:
    def __init__(self, client, seat):
        if 'zwp_virtual_keyboard_manager_v1' not in client.globals:
            sys.exit('no virtual-keyboard protocol here')
        self.client, keymap = client, []
        real = client.new_id(lambda op, body: keymap.append(
            struct.unpack('<II', body) + (client.fds.pop(0),)) if op == 0 else None)
        client.send(seat, 1, struct.pack('<I', real))
        client.sync()
        if not keymap:
            # sway: after a virtual keyboard went away, until the next key on a real one. A program
            # that keeps its virtual keyboard open does not meet this.
            sys.exit('the seat has no keyboard, so no keymap, right now')
        form, size, fd = keymap[0]
        manager = client.bind('zwp_virtual_keyboard_manager_v1', 1)
        self.number = client.new_id()
        client.send(manager, 0, struct.pack('<II', seat, self.number))
        # a copy: the compositor's file may be sealed or read-only
        with open(fd, 'rb') as source, tempfile.TemporaryFile() as copy:
            copy.write(os.pread(source.fileno(), size, 0))
            copy.flush()
            client.send(self.number, 0, struct.pack('<II', form, size), fd=copy.fileno())
            client.sync()

    def chord(self, chord):
        names, held = chord.split('+'), 0
        for name in names:
            code, modifier = KEYS[name]
            self._key(code, 1)
            held |= modifier
            if modifier:
                self._modifiers(held)
        for name in reversed(names):
            code, modifier = KEYS[name]
            self._key(code, 0)
            held &= ~modifier
            if modifier:
                self._modifiers(held)
        self.client.sync()
        say('sent', chord)

    def _key(self, code, state):
        self.client.send(self.number, 1, struct.pack(
            '<III', int(time.monotonic() * 1000) & 0xffffffff, code, state))

    def _modifiers(self, held):
        self.client.send(self.number, 2, struct.pack('<IIII', held, 0, 0, 0))


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--chord', default='shift+insert')
    parser.add_argument('--keep', type=float, default=2)
    parser.add_argument('--times', type=int, default=1,
                        help='do it again over the same connection, --keep seconds apart')
    parser.add_argument('mode', choices=['globals', 'read', 'set', 'keys', 'paste'])
    parser.add_argument('text', nargs='?', default='')
    args = parser.parse_args()
    text = args.text.replace('\\n', '\n')
    client = Client()
    if args.mode == 'globals':
        print('\n'.join(f'{name} {value[1]}' for name, value in sorted(client.globals.items())))
        return
    seat = client.bind('wl_seat', 1)
    keyboard = Keyboard(client, seat) if args.mode in ('keys', 'paste') else None
    board = Clipboard(client, seat) if args.mode != 'keys' else None

    def serve(seconds):
        deadline = time.monotonic() + seconds
        while (left := deadline - time.monotonic()) > 0:
            client.pump(left)

    for _ in range(args.times):
        old = {which: board.read(which) for which in ('clipboard', 'primary')} if board else {}
        say('ready; the old selections:', old)
        if args.mode in ('set', 'paste'):
            for which in old:
                board.set(which, text)
            client.sync()
        if keyboard:
            keyboard.chord(args.chord)
        if args.mode == 'paste':
            serve(0.4)
            for which, before in old.items():
                if before is not None:
                    board.set(which, before)
        if args.mode in ('set', 'paste'):
            serve(args.keep)


if __name__ == '__main__':
    main()
