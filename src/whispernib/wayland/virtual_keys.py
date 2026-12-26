# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Press a chord through the virtual-keyboard protocol, which sway and Hyprland offer to every program
(KWin and GNOME do not; docs/research/wayland-input.md).

The keyboard gets the keymap the seat has now, so a key code means the same in X11 and in Wayland
windows, and it stays: on sway, once a virtual keyboard has gone away, the seat has no keymap to
give until somebody presses a real key.
"""
import os
import tempfile
import time

from whisperwriter.wayland.wire import Refused, read_uint, uint

INTERFACE = 'zwp_virtual_keyboard_manager_v1'

# name -> (evdev code, the bit of its modifier in every keymap). Both keys are in the same place on
# every layout.
_KEYS = {'shift': (42, 1), 'Insert': (110, 0)}

# wl_seat / wl_keyboard / the two interfaces of the protocol
_CAPABILITIES, _HAS_KEYBOARD, _GET_KEYBOARD = 0, 2, 1
_KEYMAP_EVENT = 0
_CREATE = 0
_KEYMAP, _KEY, _MODIFIERS = 0, 1, 2


class KeyboardFailed(Exception):
    """The compositor offers virtual keyboards and we did not get one to work."""


class NoKeymap(KeyboardFailed, Refused):
    """The seat has no keyboard at the moment."""


class VirtualKeys:
    """Every method runs on the thread of `client`."""

    def __init__(self, client):
        self.client = client
        self.capabilities = 0
        self.seat = client.bind('wl_seat', 1, self._on_seat)
        self.manager = client.bind(INTERFACE, 1)
        self.seat_keyboard = self.number = None     # wl_keyboard; ours
        self.keymap = self.sent_keymap = None       # (format, bytes): the seat's; ours

    def _on_seat(self, opcode, body):
        if opcode == _CAPABILITIES:
            self.capabilities = read_uint(body)

    def _on_seat_keyboard(self, opcode, body):
        if opcode == _KEYMAP_EVENT:         # (the other events go to the window with the focus)
            fd = self.client.fds.pop(0)
            try:
                self.keymap = (read_uint(body), os.pread(fd, read_uint(body, 4), 0))
            finally:
                os.close(fd)

    def prepare(self):
        """Everything press() needs. Raises KeyboardFailed."""
        try:
            self.client.sync()
            if self.seat_keyboard is None and self.capabilities & _HAS_KEYBOARD:
                self.seat_keyboard = self.client.new_id(self._on_seat_keyboard)
                self.client.send(self.seat, _GET_KEYBOARD, uint(self.seat_keyboard))
                self.client.sync()
            if self.keymap is None:
                raise NoKeymap('the seat has no keyboard, so no keymap')
            if self.number is None:
                self.number = self.client.new_id()
                self.client.send(self.manager, _CREATE, uint(self.seat, self.number))
            if self.keymap != self.sent_keymap:     # the first time, or the user changed the layout
                form, data = self.keymap
                # a copy: the compositor's own file may be sealed or read-only
                with tempfile.TemporaryFile() as copy:
                    copy.write(data)
                    copy.flush()
                    self.client.send(self.number, _KEYMAP, uint(form, len(data)), fd=copy.fileno())
                    self.client.sync()
                self.sent_keymap = self.keymap
        except KeyboardFailed:
            raise
        except Exception as error:
            raise KeyboardFailed(repr(error)) from error

    def press(self, chord):
        """Press and release `chord` ('shift+Insert'). An error may mean that it arrived in part,
        so the caller must not send it again."""
        if self.sent_keymap is None:
            raise NoKeymap('not prepared')
        names, held = chord.split('+'), 0
        for name in names:
            code, modifier = _KEYS[name]
            self._key(code, 1)
            if modifier:
                held |= modifier
                self._modifiers(held)
        for name in reversed(names):
            code, modifier = _KEYS[name]
            self._key(code, 0)
            if modifier:
                held &= ~modifier
                self._modifiers(held)
        self.client.sync()

    def _key(self, code, state):
        now = int(time.monotonic() * 1000) & 0xffffffff
        self.client.send(self.number, _KEY, uint(now, code, state))

    def _modifiers(self, held):
        self.client.send(self.number, _MODIFIERS, uint(held, 0, 0, 0))
