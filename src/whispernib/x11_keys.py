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
import queue
import struct
import subprocess
import threading
import time

BACKSPACE, RETURN, KP_ENTER = 0xFF08, 0xFF0D, 0xFF8D        # their keysyms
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

    `may_go_on()` is asked before each as well (on another thread). `sent(n)` is told after each. Between two keys
    there is `pause_s(left)`, with `left` keys still to come. An X server that takes longer than `answer_s` for one
    answer gets no further key: Failed. Returns None, or why it ended early: OTHER_WINDOW or USER.
    """
    done = 0
    try:
        keyboard = _Keyboard(answer_s)
        try:
            while done < count:
                why = keyboard.press_unless(window, may_go_on)
                if why is not None:
                    return why
                done += 1
                sent(done)
                time.sleep(pause_s(count - done))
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


def keys_in_the_way():
    """The codes of the keys that are down and have to go up before a deletion: the modifiers that `backspaces` minds,
    and Enter. Shift is still down after Shift + Enter and changes nothing. Enter does: the X server repeats a key
    that is held, and the repeats go to the window that is in front by then. Never raises; empty when nobody can tell."""
    try:
        from Xlib.display import Display
        display = Display()
    except Exception:
        return set()
    try:
        codes = _modifiers(display, _code_of_backspace(display))
        codes |= {code for keysym in (RETURN, KP_ENTER) for code, _index in display.keysym_to_keycodes(keysym)}
        down = display.query_keymap()
        return {code for code in codes if down[code // 8] >> code % 8 & 1}
    except Exception:
        return set()
    finally:
        try:
            display.close()
        except Exception:
            pass


def _code_of_backspace(display):
    """The key that is BackSpace without Shift or AltGr, wherever the layout has it."""
    codes = [code for code, index in display.keysym_to_keycodes(BACKSPACE) if index == 0]
    if not codes:
        raise Failed('no key of this keyboard is BackSpace')
    return min(codes)


def _modifiers(display, key):
    """The codes of the modifiers that make another command of BackSpace, which is on `key`."""
    shift, _caps_lock, *others = display.get_modifier_mapping()
    # (0: nothing of its own with Shift, so it stays BackSpace)
    if display.keycode_to_keysym(key, 1) not in (0, BACKSPACE):
        others.append(shift)
    return {code for group in others for code in group if code}


_open = set()       # the _Keyboards whose connection is not closed yet


def leave(limit_s):
    """The program ends, and its connections with it: no further key goes out, and those that are out are waited for
    up to `limit_s`. When the server stands still for longer, an xdotool that stays lifts BackSpace as soon as it
    goes on. It has to connect first, so the server has read our own rest by then."""
    keyboards, until = list(_open), time.monotonic() + limit_s
    for keyboard in keyboards:
        keyboard.stop()
    for keyboard in keyboards:
        keyboard.join(max(0, until - time.monotonic()))
    if any(keyboard.is_open() for keyboard in keyboards):
        try:
            subprocess.Popen(['xdotool', 'keyup', 'BackSpace'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError:
            pass


class _Keyboard:
    """The connection belongs to a thread of its own, because python-xlib waits for an answer without an end. Who
    asks stops waiting after `answer_s`; the thread waits on, and closes the connection when the server has read
    everything from it.

    Never close it before (#404): the server tells us of our own press, finds nobody there, and drops the rest of
    what we sent, the release of that key too. BackSpace then stays down, and the server repeats it: it deleted 17 to
    25 characters a second in the user's window (25 of 30 times when the server stood still after a key).
    """

    def __init__(self, answer_s):
        from Xlib import X, Xatom, display
        from Xlib.ext import ge, xinput, xtest
        self._X, self._xtest, self._window_type, self._generic = X, xtest, Xatom.WINDOW, ge.GenericEventCode
        self._answer_s, self._display = answer_s, None
        self._lock, self._late, self._went_out = threading.Lock(), False, False
        self._jobs = queue.SimpleQueue()
        self._thread = threading.Thread(target=self._work, name='x11-keys', daemon=True)
        _open.add(self)
        self._thread.start()
        try:
            self._ask(lambda: self._connect(display.Display, xinput))
        except BaseException:
            self.close()
            raise

    def _work(self):
        while (job := self._jobs.get()) is not None:
            job()
        if self._display is not None:
            for last in (self._display.sync, self._display.close):
                try:
                    last()
                except Exception:       # the server has gone, and its keys with it
                    pass
        _open.discard(self)

    def stop(self):
        """No further key, whoever asks (any thread)."""
        with self._lock:
            self._late = True
        self._jobs.put(None)

    def join(self, limit_s):
        self._thread.join(limit_s)

    def is_open(self):
        return self in _open

    def _ask(self, question):
        """The answer to `question()`, which talks to the server, or what it raises."""
        answered, answers = threading.Event(), []

        def job():
            try:
                answers.append((question(), None))
            except Exception as error:
                answers.append((None, error))
            answered.set()
        self._jobs.put(job)
        if not answered.wait(self._answer_s):
            with self._lock:            # (a key goes out under it: from here on none does)
                self._late = self._late or not answers and not self._went_out
        if self._late:
            raise Failed('the X server did not answer in time')
        answered.wait()                 # (at once: the key has just gone out)
        answer, error = answers[0]
        if error is not None:
            raise error
        return answer

    def close(self):
        """Not waited for longer than for an answer: what is left goes on by itself."""
        self._jobs.put(None)
        if not self._late:
            self._thread.join(self._answer_s)

    def _connect(self, connection, xinput):
        self._display = connection()
        self._root = self._display.screen().root
        self._active = self._display.intern_atom('_NET_ACTIVE_WINDOW')
        if not self._display.has_extension('XTEST') or not self._display.has_extension('XInputExtension'):
            raise Failed('no XTEST or no XInput')
        self._key = _code_of_backspace(self._display)
        self._modifiers = _modifiers(self._display, self._key)
        # 2.2: with 2.0 the server tells nothing while another client has the keyboard for itself
        self._opcode = self._display.display.get_extension_major(xinput.extname)
        xinput.XIQueryVersion(display=self._display.display, opcode=self._opcode, major_version=2, minor_version=2)
        self._root.xinput_select_events([
            (_ALL_MASTER_DEVICES, 1 << _RAW_KEY_PRESS | 1 << _RAW_BUTTON_PRESS)])

    def press_unless(self, window, may_go_on):
        """Press BackSpace once, right after the look; None, or why it was not pressed."""
        self._went_out = False

        def look_and_press():
            why = self._why_not(window)
            if why is None and not may_go_on():
                why = USER
            if why is None:
                with self._lock:
                    if self._late:
                        return USER         # nobody waits for this answer any more
                    self._press()
                    self._went_out = True
            return why
        return self._ask(look_and_press)

    def _why_not(self, window):
        """None: `window` is in front, no modifier that makes another command of BackSpace is down, and nothing was pressed since the last look."""
        front = self._root.get_full_property(self._active, self._window_type)
        down = self._display.query_keymap()         # (the last question: what came before its answer is here)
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

    def _press(self):
        for kind in (self._X.KeyPress, self._X.KeyRelease):
            self._xtest.fake_input(self._display, kind, self._key)
        self._display.flush()
