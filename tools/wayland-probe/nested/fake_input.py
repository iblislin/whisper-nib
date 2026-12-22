#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Be the keyboard or the mouse of a nested compositor (session.sh, #236).

    fake_input.py key           press and release K
    fake_input.py click X Y     a left click there, on a screen of 1280x800

KWin takes both through org_kde_kwin_fake_input, when it was started without permission checks. sway
takes them through the virtual-keyboard and virtual-pointer protocols, weston not at all.
"""
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'src'))
from whisperwriter.wayland.wire import Client, string, uint  # noqa: E402

KWIN = 'org_kde_kwin_fake_input'
KEYBOARDS = 'zwp_virtual_keyboard_manager_v1'
POINTERS = 'zwlr_virtual_pointer_manager_v1'
SCREEN = (1280, 800)
# a new device is new to the programs too: they ask for the seat's keyboard or pointer first
SETTLE_S = 0.3
KEY_K, BTN_LEFT = 37, 0x110         # linux/input-event-codes.h
KEYMAP = ('xkb_keymap { xkb_keycodes { include "evdev" }; xkb_types { include "complete" }; '
          'xkb_compatibility { include "complete" }; '
          'xkb_symbols { include "pc+us+inet(evdev)" }; };')


def main():
    client = Client()
    if KWIN in client.globals:
        fake = client.bind(KWIN, 4)
        client.send(fake, 0, string('probe') + string('test'))              # authenticate
        if sys.argv[1] == 'key':
            requests = [(10, uint(KEY_K, 1)), (10, uint(KEY_K, 0))]         # keyboard_key
        else:
            x, y = (int(value) * 256 for value in sys.argv[2:4])            # 24.8 fixed point
            requests = [(9, uint(x, y)), (2, uint(BTN_LEFT, 1)), (2, uint(BTN_LEFT, 0))]
        for opcode, body in requests:
            client.send(fake, opcode, body)
            client.sync()
            time.sleep(0.05)
        return
    key = sys.argv[1] == 'key'
    interface = KEYBOARDS if key else POINTERS
    if interface not in client.globals:
        sys.exit('this compositor offers no way to do that')
    seat, manager = client.bind('wl_seat', 1), client.bind(interface, 1)

    def now():
        return int(time.monotonic() * 1000) & 0xffffffff

    if not key:
        pointer = client.new_id()
        client.send(manager, 0, uint(seat, pointer))
        client.sync()
        time.sleep(SETTLE_S)
        x, y = (int(value) for value in sys.argv[2:4])
        for opcode, body in ((1, (x, y, *SCREEN)), (2, (BTN_LEFT, 1)), (2, (BTN_LEFT, 0))):
            client.send(pointer, opcode, uint(now(), *body))
            client.send(pointer, 4)                                         # frame
            client.sync()
            time.sleep(0.05)
        return
    keyboard = client.new_id()
    client.send(manager, 0, uint(seat, keyboard))
    with tempfile.TemporaryFile() as keymap:
        data = KEYMAP.encode() + b'\0'
        keymap.write(data)
        keymap.flush()
        client.send(keyboard, 0, uint(1, len(data)), fd=keymap.fileno())
        client.sync()
    time.sleep(SETTLE_S)
    for state in (1, 0):
        client.send(keyboard, 1, uint(now(), KEY_K, state))
        client.sync()
        time.sleep(0.05)


if __name__ == '__main__':
    main()
