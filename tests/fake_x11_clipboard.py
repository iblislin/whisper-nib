# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#263: for tests that press the paste key with everything faked. An X11Route that found a display would
take the clipboard of the screen the tests run on; with this in place of input_simulation._x11_clipboard
it cannot have it, and sets the clipboard with the (faked) pyperclip. The real one is tested on a
display of its own, tests/test_x11_loan.py.
"""
from whisperwriter.x11_loan import Busy


class NoX11Clipboard:
    def last(self):
        return None

    text_to_leave = last

    def leave(self, read=False):
        return None

    def is_empty(self):
        return True

    def wait_for_the_last(self, seconds):
        pass

    def not_read_yet(self):
        return False

    def moment(self):
        return None

    def lend(self, text, saved, why='', since=None):
        raise Busy('not in this test')
