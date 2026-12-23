# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
How our own windows use the clipboard (#278): always with the GIL free.

To take the clipboard or to read it, Qt asks the window that owns it and waits for the answer. While a
dictation is pasted on Windows, that window is one of our own `clipboard` thread (win_clipboard.py), which
needs the GIL to answer. PySide keeps the GIL during most Qt calls, so a call that waits for that thread
stops itself, and with it every other Python thread: also the keyboard and mouse hooks, for which Windows
holds up the input of all programs.

Turns another Python thread got while Qt was held for 0.4 s inside the call (PySide 6.12.1, Linux;
tests/test_clipboard_calls.py measures it again):

    QClipboard.setText()                                     1
    a text box's copy() or paste(), called from Python       1
    Ctrl+C through a Python keyPressEvent that calls super() 1
    a signal connected to the text box's own copy, paste    74, 76
    Ctrl+C on a text box without a Python keyPressEvent     75

The last row is why a menu, and a widget that only Qt's own code runs, need nothing from here.
"""
from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import QLineEdit

MAX_LENGTH = 2 ** 31 - 1        # of a QLineEdit; its own default is 32767


class _Run(QObject):
    go = Signal()


def _with_the_gil_free(slot):
    """Call `slot`, a slot of Qt's own (not a Python method), as a signal does: PySide lets go of the GIL."""
    run = _Run()
    run.go.connect(slot)
    run.go.emit()


def _let_the_paste_arrive():
    from whisperwriter import input_simulation      # not at the top: it is large, and the widgets are not
    input_simulation.let_the_paste_arrive()


def copy_text(text):
    """What a "Copy" button does. In place of QClipboard.setText()."""
    _let_the_paste_arrive()
    # A line edit that nobody sees has the slot; it puts plain text there, line ends and all. Not
    # setMimeData(): the clipboard then holds an object of Python's until the program ends, and freeing it
    # after Python is gone was a segmentation fault (2 of 2 runs, PySide 6.12.1).
    line = QLineEdit()
    line.setMaxLength(MAX_LENGTH)
    line.setText(text)
    line.selectAll()
    _with_the_gil_free(line.copy)


def clipboard_key(edit, event):
    """For the keyPressEvent of a QPlainTextEdit or QTextEdit, before it calls the base class: when `event`
    is Copy, Cut or Paste, do that; whether it was one (then the event is done)."""
    if event.matches(QKeySequence.StandardKey.Copy):
        slot = edit.copy
    elif event.matches(QKeySequence.StandardKey.Cut):
        slot = edit.cut
    elif event.matches(QKeySequence.StandardKey.Paste):
        slot = edit.paste
    else:
        return False
    if slot != edit.paste and edit.textCursor().hasSelection():
        _let_the_paste_arrive()
    _with_the_gil_free(slot)        # (Qt's own cut and paste do nothing in a read-only text)
    event.accept()
    return True
