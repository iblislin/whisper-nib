# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Windows: find, select and check the pasted text through UI Automation.

UI Automation has no call that edits a part of a text, so the caller pastes over the selection.
Facts this module rests on, all measured (docs/research/accessibility-replace.md, section 4):

- The program is asked for its text pattern again for EVERY look. The classic Edit control (Notepad)
  goes on answering from the text it had when the pattern was given out.
- `CUIAutomation8`, not `CUIAutomation`: with the older object that control has no text pattern.
- A caret range kept from before the paste is in the wrong place afterwards; what is kept is how many
  characters the caret was away from the text.
- A browser makes its objects when somebody first asks, and Word takes up to 1.7 s to paste: hence the
  waits.

`System` is all that touches Windows; the tests give `Backend` a fake one.
"""
import functools
import time
from dataclasses import dataclass, field

from whisperwriter.accessibility import programs
from whisperwriter.accessibility.rules import CARET_BEHIND, Refused, core, settled, wanted

# UIAutomationClient.h
START, END, CHARACTER = 0, 1, 0
TEXT_PATTERN, VALUE_PATTERN = 10014, 10002
EDIT, DOCUMENT = 50004, 50030

SEEN_S = 3.0            # until a paste shows in the program's answers
FOCUS_S = 0.7           # until the focus is back in the field after its window came to the front
SELECT_S = 0.7          # until a selection shows
# When the caret has not moved, it is asked for again so long after the first time (#280): later than any
# program was seen to need, so that only one that did nothing is asked twice.
AGAIN_S = (0.2, 0.4)
TIMEOUT_MS = 1000       # what Windows waits for a program that does not answer (its default is 20 s)

# A refusal that may be over in a moment; any other one is final
PASSING = frozenset({'no-focus', 'no-answer', 'not-editable', 'no-text-pattern', 'another-window',
                     'another-field', 'not-in-front-of-caret'})


class System:
    """The calls into Windows. Made and used on one thread."""

    def __init__(self):
        from whisperwriter.accessibility import uia_com
        self._com, self._types = uia_com.load()
        self._automation = self._com.CoCreateInstance(
            self._com.GUID(uia_com.CUIAUTOMATION8), interface=self._types['IUIAutomation2'],
            clsctx=self._com.CLSCTX_INPROC_SERVER)
        self._automation.AutoSetFocus = 0           # asking must never move the focus
        self._automation.ConnectionTimeout = TIMEOUT_MS
        self._automation.TransactionTimeout = TIMEOUT_MS

    def focused(self):
        return self._automation.GetFocusedElement()

    def same(self, one, other):
        return bool(self._automation.CompareElements(one, other))

    def text_pattern(self, element):
        return self._pattern(element, TEXT_PATTERN, 'IUIAutomationTextPattern')

    def value_pattern(self, element):
        return self._pattern(element, VALUE_PATTERN, 'IUIAutomationValuePattern')

    def _pattern(self, element, number, name):
        found = element.GetCurrentPattern(number)
        return found.QueryInterface(self._types[name]) if found else None

    @staticmethod
    def window_process(window):
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.WinDLL('user32')
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
        return pid.value

    @staticmethod
    def program(pid):
        """The file name of a process, or None when Windows does not tell."""
        import ctypes
        import ntpath
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL('kernel32')
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        handle = kernel32.OpenProcess(0x1000, False, pid)       # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return None
        try:
            path, size = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
            if not kernel32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
                return None
            return ntpath.basename(path.value)
        finally:
            kernel32.CloseHandle(handle)


@dataclass(frozen=True)
class Mark:
    """The last paste: in which field, and what. The text is ours, and still not in repr(). `alone`: the same
    text did not stand there already. If it did, the one that is left after an undo is the user's (#353)."""
    element: object
    text: str = field(repr=False)
    alone: bool = True


def _sealed(method):
    """A new Refused is all that leaves the method: a COM error's message, its place in the chain of
    exceptions and the frames below, which hold what was read, stay here."""
    @functools.wraps(method)
    def call(self, *arguments):
        try:
            return method(self, *arguments)
        except Refused as error:
            reason = error.reason
        except Exception:
            reason = 'no-answer'
        raise Refused(reason)
    return call


class Backend:
    """`remember` after a paste; `select`, the caller's paste, `arrived` for a replacement."""

    def __init__(self, system=None):
        self._system = system or System()
        self._mark = None           # the last paste, when it was seen
        self._unseen = None         # (its text, the reason) when it was not
        self._caret = None          # while something is selected: where the caret was

    # -- the field -----------------------------------------------------------------------------

    def _field(self, window):
        """The focused text field of `window`, one we may read. Asks for no text."""
        element = self._system.focused()
        if not element:
            raise Refused('no-focus')
        try:
            password = element.CurrentIsPassword
        except Exception:
            raise Refused('unknown-field') from None
        if password:
            raise Refused('password')
        pid = element.CurrentProcessId
        if pid != self._system.window_process(window):
            raise Refused('another-window')
        program = self._system.program(pid)
        if not programs.known(program):         # at once: not worth waiting for its field
            raise Refused('program-not-listed')
        if element.CurrentControlType not in (EDIT, DOCUMENT):
            raise Refused('not-editable')
        if not programs.listed(program, element.CurrentClassName):
            raise Refused('program-not-listed')
        value = self._system.value_pattern(element)
        if value and value.CurrentIsReadOnly:
            raise Refused('not-editable')
        return element

    def _pattern(self, element):
        pattern = self._system.text_pattern(element)
        if not pattern:
            raise Refused('no-text-pattern')
        return pattern

    def _marked_field(self, window):
        element = self._field(window)
        if self._mark is None:
            raise Refused('not-remembered')
        if not self._system.same(element, self._mark.element):
            raise Refused('another-field')
        return element

    def _alone(self, element, text):
        """Is `text`, just pasted, in the field only once? Yes, too, when the program does not say: then select()
        looks as it always did."""
        try:
            _only(self._pattern(element), text)
        except Refused as error:
            return error.reason != 'more-than-one'
        except Exception:
            pass
        return True

    # -- the interface ---------------------------------------------------------------------------

    def forget(self):
        self._mark = self._caret = self._unseen = None

    @_sealed
    def remember(self, text, window):
        """`text` was pasted into `window` just now: look whether it is there."""
        self.forget()
        part = wanted(text)

        def look():
            element = self._field(window)
            if _span_before_caret(self._pattern(element), part) is None:
                raise Refused('not-in-front-of-caret')
            return element

        try:
            element = _patiently(look, SEEN_S)
            self._mark = Mark(element, part, self._alone(element, part))
        except Refused as error:
            # select() gives this answer: a paste the program made something else of must not end in
            # BackSpaces, and one we could not look at may.
            self._unseen = part, error.reason
            raise

    @_sealed
    def select(self, text, window, go=lambda: True):
        """Select the last paste, if it was `text` and is there once and unchanged.

        go(): asked right before the first call that changes anything; False: do not."""
        part = wanted(text)
        if self._unseen and self._unseen[0] == part:
            raise Refused(self._unseen[1])
        if self._mark is None or self._mark.text != part:
            raise Refused('not-remembered')
        if not self._mark.alone:
            raise Refused('more-than-one')
        element = _patiently(lambda: self._marked_field(window), FOCUS_S)
        pattern = self._pattern(element)
        caret = _caret_beside(pattern, self._mark.text)
        if not go():
            raise Refused('too-slow')
        span = _only(pattern, self._mark.text)
        self._caret = caret
        # From here on something may be selected, so every failure is 'selection-failed': after
        # 'no-answer' the caller would count BackSpaces, and the first would delete the selection.
        try:
            span.Select()
            if settled(self.still_selected, SELECT_S):
                return
        except Exception:
            pass
        try:
            self.cancel()
        except Exception:
            pass
        raise Refused('selection-failed')

    @_sealed
    def still_selected(self):
        """Is exactly the old text selected at this moment?"""
        if self._mark is None or self._caret is None:
            return False
        element = self._system.focused()
        if not element or not self._system.same(element, self._mark.element):
            return False
        selected = _selection(self._pattern(element))
        return selected is not None and core(selected.GetText(-1)) == self._mark.text

    @_sealed
    def arrived(self, new, untouched=lambda: True):
        """`new` was pasted over the selection: is it there? Then the caret goes back to where it
        was and `new` is the last paste. CARET_BEHIND: it is there, but the caret stayed behind it.
        False: we do not know what the field holds now.

        untouched(): no key or click of the user came; asked before the caret is asked for again."""
        if self._mark is None or self._caret is None:
            return False
        part, caret = wanted(new), self._caret
        old, self._mark, self._caret = self._mark, None, None

        def look():
            element = self._system.focused()
            if not element or not self._system.same(element, old.element):
                return None
            return _span_before_caret(self._pattern(element), part)

        def patient():
            try:
                return look()
            except Exception:       # Refused, or a COM error of a program that is busy
                return None

        span = settled(patient, SEEN_S)
        if span is None:
            return False
        self._mark = Mark(old.element, part, self._alone(old.element, part))
        return True if self._caret_back(span, caret, untouched) else CARET_BEHIND

    def _caret_back(self, span, caret, untouched=lambda: True):
        """Put the caret where it was, seen from the new text `span`; False: it is still behind it.

        In more than half of the cases Edge does nothing on Select() right after a paste, without an error, and
        obeys the same call a little later (#280, docs/research/accessibility-replace.md, section 8; why is not
        known). So it is asked again, within the same time, from a range that is looked for anew: while
        untouched(), and only when the new text still stands in front of the caret."""
        side, away, known = caret
        began, times = time.monotonic(), list(AGAIN_S)
        try:
            _put_caret(span, side, away)
        except Exception:
            pass                    # whether it moved is asked below
        if not known:
            return False
        if (side, away) == (END, 0):
            return True             # behind the new text is where it belongs

        def moved():                # a program may ignore Select() without an error
            try:
                now = _selection(self._pattern(self._system.focused()))
                return now is not None and now.CompareEndpoints(START, span, END) != 0
            except Exception:
                return False

        def ask_again():
            nonlocal span
            try:
                element = self._system.focused()
                if not element or not self._system.same(element, self._mark.element):
                    return
                new = _span_before_caret(self._pattern(element), self._mark.text)
                if new is not None and untouched():
                    span = new              # what moved() compares with: the old one may be out of date
                    _put_caret(new, side, away)
            except Exception:
                pass                        # as the first time

        def back():
            if moved():
                return True
            if times and time.monotonic() - began >= times[0]:
                times.pop(0)
                ask_again()
            return False

        return settled(back, SELECT_S)

    @_sealed
    def cancel(self):
        """Nothing was pasted over the selection: the caret goes back beside the old text."""
        if self._mark is not None and self._caret is not None:
            (side, away, _known), self._caret = self._caret, None
            element = self._system.focused()
            if element and self._system.same(element, self._mark.element):
                _put_caret(_only(self._pattern(element), self._mark.text), side, away)


def _patiently(look, seconds):
    """look()'s answer; a passing refusal is waited out for `seconds`."""
    last = []

    def once():
        try:
            return look()
        except Refused as error:
            if error.reason not in PASSING:
                raise
            last[:] = [error.reason]
        except Exception:                   # a COM error: its message is the other program's
            last[:] = ['no-answer']
        return None

    found = settled(once, seconds)
    if found is None:
        raise Refused(last[0])
    return found


def _selection(pattern):
    """The one selected range (empty: the caret), or None."""
    ranges = pattern.GetSelection()
    if not ranges or ranges.Length != 1:
        return None
    return ranges.GetElement(0)


def _only(pattern, text):
    """The range of `text`, if the field has it exactly once; the search runs in the program."""
    document = pattern.DocumentRange
    first = document.FindText(text, False, False)
    if not first:
        raise Refused('changed')
    last = document.FindText(text, True, False)
    if not last or first.CompareEndpoints(START, last, START) != 0:
        raise Refused('more-than-one')
    if core(first.GetText(-1)) != text:     # its idea of "equal" may be wider than ours
        raise Refused('changed')
    return first


def _span_before_caret(pattern, text):
    """The range of `text` right in front of the caret (one space may be between), or None. Reads
    that many characters and no more."""
    caret = _selection(pattern)
    if caret is None or caret.CompareEndpoints(START, caret, END) != 0:
        return None
    units = {len(text), len(text.encode('utf-16-le')) // 2}     # programs count an emoji as 1 or 2
    for behind in (0, 1):
        for length in sorted(units):
            span = caret.Clone()
            if behind:
                span.Move(CHARACTER, -1)
                span.MoveEndpointByRange(END, span, START)
            span.MoveEndpointByUnit(START, CHARACTER, -length)
            read = span.GetText(length + 1)
            if read.replace('\u00a0', ' ') == text:
                return span
    return None


def _caret_beside(pattern, text):
    """Where the caret is, seen from the only `text`: (START or END of it, characters away, True), or
    (END, 0, False) when that cannot be measured."""
    span, caret = _only(pattern, text), _selection(pattern)
    if caret is None:
        return END, 0, False
    between = span.Clone()
    if caret.CompareEndpoints(START, span, END) >= 0:
        between.MoveEndpointByRange(START, span, END)
        between.MoveEndpointByRange(END, caret, START)
        side = END
    elif caret.CompareEndpoints(START, span, START) <= 0:
        between.MoveEndpointByRange(END, span, START)
        between.MoveEndpointByRange(START, caret, START)
        side = START
    else:
        return END, 0, True                 # inside the text that goes away
    read = between.GetText(-1)
    # How far that is, only the program can tell: an emoji is one character to one and two to
    # another (WordPad), a line break one or two. So each length is tried on it, and has to end at
    # the caret.
    for text_of in (read, read.replace('\r\n', '\n')):
        for away in (len(text_of), len(text_of.encode('utf-16-le')) // 2):
            if _beside(span, side, away).CompareEndpoints(START, caret, START) == 0:
                return side, away, True
    return END, 0, False


def _beside(span, side, away):
    """The place `away` characters from this side of `span`, as an empty range."""
    place = span.Clone()
    place.MoveEndpointByRange(START if side == END else END, place, side)
    if away:
        place.Move(CHARACTER, away if side == END else -away)
        place.MoveEndpointByRange(END, place, START)    # Move may leave a character selected
    return place


def _put_caret(span, side, away):
    _beside(span, side, away).Select()
