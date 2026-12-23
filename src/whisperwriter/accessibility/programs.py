# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The programs whose text may be read and replaced: a list of what was measured (30 replacements per
kind of field, docs/research/accessibility-replace.md), not of what is forbidden.

VS Code is why: on Linux it says that the text is selected, and a paste then leaves the old and the
new text side by side. A program gets on the list when it has been measured, never on a guess.
"""

# File name of the program -> the window classes of its text fields; None: any. A web page's field
# has the page's own class name, so the browsers have none to compare.
WINDOWS = {
    'notepad.exe': frozenset({'Edit'}),             # not the new one of Windows 11: not measured
    'wordpad.exe': frozenset({'RICHEDIT50W'}),
    'winword.exe': frozenset({'_WwG'}),
    'chrome.exe': None,
    'msedge.exe': None,
}


def known(program, programs=WINDOWS):
    """Is there any field in this program (its file name) that may be asked for text?"""
    return bool(program) and program.lower() in programs


def listed(program, window_class, programs=WINDOWS):
    """May a field of this class in this program be asked for text?"""
    if not known(program, programs):
        return False
    classes = programs[program.lower()]
    return classes is None or window_class in classes
