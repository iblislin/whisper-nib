#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#85 spike, Windows: can text pasted into a program be found again and replaced over UI Automation?

Its rules are tested with fakes (tests/test_a11y_probe.py) and were run on Windows by uia_matrix.py;
this file's own run, with the clipboard and Ctrl+V, has NOT been run yet. To run it, with the
program's own environment and `pip install comtypes`, where the clipboard is not shared with another
computer:

  python tools/a11y-probe/uia_probe.py --name notepad

then, within five seconds, click into an EMPTY, throwaway text field of the program to try. The
probe types there and uses the clipboard (what was on it is lost). `--name password` on a password
field must answer `password` and nothing else. One JSON line per run: verdicts, class and framework
names, times; never a text of the program.

UI Automation has no call that edits a part of a text: TextPattern reads, searches and selects,
TextEditPattern reports autocorrection and input method compositions, ValuePattern.SetValue replaces
the WHOLE field. So the only way is to select the span and paste over it.
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from span import Refused, settled  # noqa: E402

# UIAutomationClient.h
START, END, CHARACTER = 0, 1, 0
TEXT_PATTERN, VALUE_PATTERN = 10014, 10002
EDIT, DOCUMENT = 50004, 50030
TERMINALS = ('TermControl', 'ConsoleWindowClass', 'PseudoConsoleWindow')

BEFORE = '前文abc '
PASTED = '今天天氣很好,我們去散步。'
FIXED = '今天天氣很好,我們一起去公園散步吧。'


def check_readable(element, read_only):
    """Refused unless `element` is a text field we may read. Asks for no text.

    read_only: its ValuePattern's IsReadOnly, None without that pattern."""
    try:
        password = element.CurrentIsPassword
        kind, name = element.CurrentControlType, element.CurrentClassName
    except Exception:           # a COM error: it does not say what it is
        raise Refused('unknown-role') from None
    if password:
        raise Refused('password')
    if name in TERMINALS:
        raise Refused('terminal')
    if kind not in (EDIT, DOCUMENT) or read_only:
        raise Refused('not-editable')


def find_only(document, text):
    """The range of `text` in the document range, if it is there exactly once; else Refused.

    The search runs in the other program: nothing but our own text comes back."""
    first = document.FindText(text, False, False)
    if not first:
        raise Refused('changed')
    last = document.FindText(text, True, False)
    if not last or first.CompareEndpoints(START, last, START) != 0:
        raise Refused('more-than-one')
    if first.GetText(-1) != text:       # the program's idea of "equal" may be wider than ours
        raise Refused('changed')
    return first


def in_front_of_caret(pattern, text):
    """Is `text` right in front of the caret? Reads only as many characters as it has."""
    ranges = pattern.GetSelection()
    if not ranges or ranges.Length != 1:
        return False
    span = ranges.GetElement(0).Clone()
    if span.CompareEndpoints(START, span, END) != 0:
        return False                    # something is selected
    span.MoveEndpointByUnit(START, CHARACTER, -len(text))
    return span.GetText(len(text) + 1) == text


def select_only(ask, text):
    """Select the only `text` of the field; Refused unless exactly it is selected afterwards.

    ask() asks the program for its focused field's text pattern. It is called for every look: the
    classic Edit control (Notepad) goes on answering from the text it had when the pattern was
    given out, so an old one finds text that has been changed since (measured)."""
    find_only(ask().DocumentRange, text).Select()

    def selected():
        ranges = ask().GetSelection()       # the text is there once, so the same text is the span
        return bool(ranges) and ranges.Length == 1 and ranges.GetElement(0).GetText(-1) == text

    if not settled(selected):
        raise Refused('selection-failed')


def caret_beside(pattern, text):
    """Where the caret is, seen from the only `text`: (START or END of it, characters away)."""
    span, caret = find_only(pattern.DocumentRange, text), pattern.GetSelection().GetElement(0)
    side = END if caret.CompareEndpoints(START, span, END) >= 0 else START
    between = span.Clone()
    if side == END:
        between.MoveEndpointByRange(START, span, END)
        between.MoveEndpointByRange(END, caret, START)
    else:
        between.MoveEndpointByRange(END, span, START)
        between.MoveEndpointByRange(START, caret, START)
    return side, len(between.GetText(-1))


def put_caret_beside(pattern, text, side, away):
    """The caret back to where caret_beside() saw it, now beside the new `text`. A range kept from
    before does not do: Notepad's stays at its old number of characters from the start."""
    place = find_only(pattern.DocumentRange, text)
    place.MoveEndpointByRange(START if side == END else END, place, side)
    if away:
        place.Move(CHARACTER, away if side == END else -away)
        place.MoveEndpointByRange(END, place, START)    # Move may leave a character selected
    place.Select()


class Automation:
    """UI Automation over COM."""

    def __init__(self):
        import comtypes.client
        comtypes.client.GetModule('UIAutomationCore.dll')
        from comtypes.gen import UIAutomationClient as uia
        self.uia = uia
        # Not CUIAutomation: with that one the classic Edit control (Notepad) has no TextPattern.
        self.automation = comtypes.client.CreateObject(uia.CUIAutomation8,
                                                       interface=uia.IUIAutomation2)

    def focused(self):
        return self.automation.GetFocusedElement()

    def pattern(self, element, number, interface):
        found = element.GetCurrentPattern(number)
        return found.QueryInterface(getattr(self.uia, interface)) if found else None


class Desktop(Automation):
    """And the clipboard and the keyboard."""

    def __init__(self):
        import pyperclip
        from pynput.keyboard import Controller, Key
        super().__init__()
        self.clip, self.keys, self.Key = pyperclip, Controller(), Key

    def chord(self, *keys):
        for k in keys:
            self.keys.press(k)
            time.sleep(0.05)
        for k in reversed(keys):
            self.keys.release(k)
        time.sleep(0.15)

    def paste(self, text):
        self.clip.copy(text)
        time.sleep(0.15)
        self.chord(self.Key.ctrl, 'v')

    def shown(self):
        """What the program shows, by its own copy."""
        self.clip.copy('(nothing was copied)')
        self.chord(self.Key.ctrl, 'a')
        self.chord(self.Key.ctrl, 'c')
        time.sleep(0.2)
        return self.clip.paste().rstrip('\r\n')


def probe(desktop, result):
    """Fill `result`; a Refused goes to the caller with the reason."""
    began = time.perf_counter()
    element = desktop.focused()
    result['find_focus_ms'] = round((time.perf_counter() - began) * 1000, 1)
    value = None
    if not element.CurrentIsPassword:       # of a password field not even the patterns are asked
        value = desktop.pattern(element, VALUE_PATTERN, 'IUIAutomationValuePattern')
    check_readable(element, value.CurrentIsReadOnly if value else None)
    result.update({'class': element.CurrentClassName, 'framework': element.CurrentFrameworkId,
                   'control_type': element.CurrentControlType, 'value_pattern': bool(value)})

    def ask():
        return desktop.pattern(desktop.focused(), TEXT_PATTERN, 'IUIAutomationTextPattern')

    pattern = ask()
    result['text_pattern'] = bool(pattern)
    if not pattern:
        raise Refused('no-text-pattern')
    if pattern.DocumentRange.GetText(1).strip('\r\n'):
        raise Refused('the-field-is-not-empty')

    desktop.paste(BEFORE)
    desktop.paste(PASTED)
    result['seen_after_paste'] = bool(settled(lambda: in_front_of_caret(ask(), PASTED)))
    # The user moves on: the caret to the front, two letters.
    desktop.chord(desktop.Key.ctrl, desktop.Key.home)
    desktop.keys.type('xy')
    time.sleep(0.3)
    began = time.perf_counter()
    select_only(ask, PASTED)
    result['select_ms'] = round((time.perf_counter() - began) * 1000, 1)
    desktop.paste(FIXED)
    result['paste_seen'] = bool(settled(lambda: ask().DocumentRange.FindText(FIXED, False, False)))
    result['text_right'] = desktop.shown() == 'xy' + BEFORE + FIXED
    result['undo_steps'] = None
    for step in range(1, 5):
        desktop.chord(desktop.Key.ctrl, 'z')
        if desktop.shown() == 'xy' + BEFORE + PASTED:
            result['undo_steps'] = step
            break
    # Twice the same text: must be refused.
    desktop.chord(desktop.Key.ctrl, desktop.Key.end)
    desktop.paste(PASTED)
    time.sleep(0.3)
    try:
        find_only(ask().DocumentRange, PASTED)
        result['twice_must_refuse'] = 'FOUND'
    except Refused as error:
        result['twice_must_refuse'] = error.reason


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--name', required=True, help='what you are trying, for the result line')
    parser.add_argument('--delay', type=float, default=5.0)
    options = parser.parse_args()
    if sys.platform != 'win32':
        sys.exit('uia_probe.py needs Windows; on Linux see run.sh')
    desktop = Desktop()
    print(f'Click into an EMPTY throwaway text field now ({options.delay:g} s) ...', file=sys.stderr)
    time.sleep(options.delay)
    result = {'program': options.name}
    try:
        probe(desktop, result)
        result['verdict'] = 'ok'
    except Refused as error:
        result['verdict'] = error.reason
    except Exception as error:      # a COM error; its message may carry the program's text
        result['verdict'] = type(error).__name__
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
