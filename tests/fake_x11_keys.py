# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#353: for tests that replace a paste on X11 with everything faked. In place of x11_keys.backspaces, which would
press keys on the screen that the tests run on. The real one is tested on a display of its own, tests/test_x11_keys.py.

One deletion stands in the events as one call, `deleted(count)`: the program does not start xdotool for it, but the
tests write a deletion down that way.
"""
from whisperwriter import x11_keys


def deleted(count):
    return ['xdotool', 'key', '--clearmodifiers', '--repeat', str(count), '--delay', '8', 'BackSpace']


def keyboard(press, front):
    """`press(n)`: the n-th BackSpace; False when the X server fails there. `front()`: the window in front."""
    def backspaces(count, window, may_go_on, sent, _pause_s, _answer_s):
        for number in range(1, count + 1):
            if front() != window:
                return x11_keys.OTHER_WINDOW
            if not may_go_on():
                return x11_keys.USER
            if press(number) is False:
                error = x11_keys.Failed('in this test')
                error.sent = number - 1
                raise error
            sent(number)
        return None
    return backspaces
