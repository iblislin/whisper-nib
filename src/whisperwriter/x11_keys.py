# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#353: delete old text with BackSpaces on X11, one key at a time, and stop when the user does anything.

xdotool deletes blindly: from its start to its end nobody can stop it. A Ctrl + A of the user in that time selects
everything, and the next BackSpace deletes all of it (30 of 30 runs with one call for all, 46 of 60 with calls of
ten, 10 of 100 with a call for each key, because xdotool needs some ms to start).

Here the look and the key go over the same connection. The X server sends us each press as a raw event of XInput2.
It answers and sends in order: when the answer to a question is here, so is every press from before it. (The pynput
listener hears the same presses, but some ms later, on another connection.) What is left is the way from the
server's answer to our key, some tenths of a millisecond.

A Ctrl, Alt, AltGr or Super that is down is not lifted, as `xdotool --clearmodifiers` does: there is no BackSpace then.
A Shift that is still down from Shift + Enter does not matter, as on Windows: Shift + BackSpace deletes one character too.

The connection is made for each deletion, so that the keyboard's layout is the one of now, and closed after it.
"""
import struct
import threading
import time

BACKSPACE = 0xFF08          # its keysym
# Why it ended before the last key.
OTHER_WINDOW, USER = 'other-window', 'user'
# The wheel (buttons 4 to 7) moves no caret.
WHEEL = range(4, 8)
_RAW_KEY_PRESS, _RAW_BUTTON_PRESS, _ALL_MASTER_DEVICES = 13, 15, 1


class Failed(Exception):
    """The X server cannot be asked, or does not let us press keys. `sent`: so many went out before that."""

    sent = 0


def backspaces(count, window, may_go_on, sent, pause_s, answer_s):
    """Press BackSpace `count` times while `window` (its number as a text) is in front and the user presses nothing.

    `may_go_on()` is asked before each as well. `sent(n)` is told after each. Between two keys there is `pause_s`.
    An X server that takes longer than `answer_s` for one answer gets no further key: Failed.
    Returns None, or why it ended early: OTHER_WINDOW or USER.
    """
    done = 0
    try:
        keyboard = _Keyboard(answer_s)
        try:
            while done < count:
                why = keyboard.why_not(window)
                if why is None and not may_go_on():
                    why = USER
                if why is not None:
                    return why
                keyboard.press()
                done += 1
                sent(done)
                time.sleep(pause_s)
            return None
        finally:
            keyboard.close()
    except Failed as error:
        error.sent = done
        raise
    except Exception as error:      # python-xlib raises many kinds when the server goes away
        failed = Failed(f'{type(error).__name__}: {error}')
        failed.sent = done
        raise failed from error


class _Keyboard:
    def __init__(self, answer_s):
        self._answer_s = answer_s
        self._asked_at, self._late, self._over = time.monotonic(), False, threading.Event()
        from Xlib import X, Xatom, display
        from Xlib.ext import ge, xinput, xtest
        self._X, self._xtest, self._window_type, self._generic = X, xtest, Xatom.WINDOW, ge.GenericEventCode
        self._display = display.Display()
        try:
            threading.Thread(target=self._watch, name='x11-keys', daemon=True).start()
            self._root = self._display.screen().root
            self._active = self._display.intern_atom('_NET_ACTIVE_WINDOW')
            if not self._display.has_extension('XTEST') or not self._display.has_extension('XInputExtension'):
                raise Failed('no XTEST or no XInput')
            self._key = self._code()
            shift, _caps_lock, *others = self._display.get_modifier_mapping()
            # (0: nothing of its own with Shift, so it stays BackSpace)
            if self._display.keycode_to_keysym(self._key, 1) not in (0, BACKSPACE):
                others.append(shift)
            self._modifiers = {code for group in others for code in group if code}
            # 2.2: with 2.0 the server tells nothing while another client has the keyboard for itself
            self._opcode = self._display.display.get_extension_major(xinput.extname)
            xinput.XIQueryVersion(display=self._display.display, opcode=self._opcode, major_version=2, minor_version=2)
            self._root.xinput_select_events([
                (_ALL_MASTER_DEVICES, 1 << _RAW_KEY_PRESS | 1 << _RAW_BUTTON_PRESS)])
        except BaseException:
            self.close()
            raise

    def _code(self):
        """The key that is BackSpace without Shift or AltGr, wherever the layout has it."""
        codes = [code for code, index in self._display.keysym_to_keycodes(BACKSPACE) if index == 0]
        if not codes:
            raise Failed('no key of this keyboard is BackSpace')
        return min(codes)

    def _watch(self):
        """python-xlib waits for an answer without an end. The connection is cut instead, and the wait raises."""
        while not self._over.wait(self._answer_s / 5):
            asked_at = self._asked_at
            if asked_at is not None and time.monotonic() - asked_at > self._answer_s:
                self._late = True
                self._cut()
                return

    def _cut(self):
        import socket
        try:
            self._display.display.socket.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def close(self):
        self._over.set()
        try:
            self._display.close()
        except Exception:
            pass

    def why_not(self, window):
        """None: `window` is in front, no modifier that makes another command of BackSpace is down, and nothing was pressed since the last look."""
        self._asked_at = time.monotonic()
        front = self._root.get_full_property(self._active, self._window_type)
        down = self._display.query_keymap()         # (the last question: what came before its answer is here)
        self._asked_at = None
        if self._late:
            raise Failed('the X server did not answer in time')
        pressed = self._pressed()
        if front is None or not front.value or str(front.value[0]) != window:
            return OTHER_WINDOW
        if pressed or any(down[code // 8] >> code % 8 & 1 for code in self._modifiers):
            return USER
        return None

    def _pressed(self):
        """Has the user pressed a key or a button of the mouse? (All our own presses are `_key`.)"""
        found = False
        while self._display.pending_events():
            event = self._display.next_event()
            if event.type != self._generic or event.extension != self._opcode:
                continue
            # xXIRawEvent after its type: device, time, detail (the key or the button)
            _device, _when, detail = struct.unpack_from('=HII', event.data)
            if event.evtype == _RAW_KEY_PRESS and detail != self._key:
                found = True
            elif event.evtype == _RAW_BUTTON_PRESS and detail not in WHEEL:
                found = True
        return found

    def press(self):
        for kind in (self._X.KeyPress, self._X.KeyRelease):
            self._xtest.fake_input(self._display, kind, self._key)
        self._display.flush()
