# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
#278: our own windows use the clipboard with the GIL free (ui/widgets/clipboard_calls.py). On Windows the
owner of the clipboard can be a Python thread of ours, which Qt's call waits for. Here, on any system, Qt is
held inside the same calls for a moment, by C++ alone, and another Python thread counts its turns.

Run:  QT_QPA_PLATFORM=offscreen python -m unittest tests.test_clipboard_calls -v
"""
import importlib
import inspect
import os
import pkgutil
import re
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sandboxed  # noqa: E402,F401
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import fomantic_qt  # noqa: E402
from PySide6.QtCore import SIGNAL, SLOT, QEvent, QObject, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QKeyEvent, QTextCursor  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QAbstractItemView, QAbstractSpinBox, QApplication, QComboBox, QDialog, QLabel, QLineEdit,
    QPlainTextEdit, QTextEdit,
)

from whisperwriter import input_simulation, ui  # noqa: E402
from whisperwriter.evalset import ui as evalset_ui  # noqa: E402
from whisperwriter.ui import correction_panel  # noqa: E402
from whisperwriter.ui.widgets import clipboard_calls  # noqa: E402

APP = QApplication.instance() or QApplication([])
CHANGED = (APP.clipboard(), 'dataChanged()')
INSIDE_MS = 300        # how long Qt is held inside the call
TURN_S = 0.005
FREE = 6                # turns: of some 60 when the GIL is free, and 1 at most when it is not

COPY, CUT, PASTE = (Qt.Key_C, Qt.ControlModifier), (Qt.Key_X, Qt.ControlModifier), (Qt.Key_V, Qt.ControlModifier)
# The other keys for the same on Windows and Linux
OTHERS = {(Qt.Key_Insert, Qt.ControlModifier): COPY, (Qt.Key_Delete, Qt.ShiftModifier): CUT,
          (Qt.Key_Insert, Qt.ShiftModifier): PASTE}


def press(edit, key):
    """As the event loop delivers it: from C++."""
    APP.postEvent(edit, QKeyEvent(QEvent.KeyPress, *key))
    APP.processEvents()


class Raw(QPlainTextEdit):
    def keyPressEvent(self, event):
        super().keyPressEvent(event)


class AnotherThreadGetsItsTurn(unittest.TestCase):
    def setUp(self):
        # Qt's own exec(): the guard of the tests (modal_guard.py) is a Python function, which frees the GIL
        guard = mock.patch.object(QDialog, 'exec', getattr(QDialog.exec, '__wrapped__', QDialog.exec))
        guard.start()
        self.addCleanup(guard.stop)

    def turns_during(self, sender, signal, call):
        """`sender` emits `signal` inside `call`; from there a dialog's loop runs until a timer ends it.
        Connected by name, so that no Python is in it."""
        turns, over = [0], threading.Event()

        def count():
            while not over.wait(TURN_S):
                turns[0] += 1
        dialog = QDialog()
        timer = QTimer(singleShot=True, interval=INSIDE_MS)
        for source, emitted, target, slot in ((timer, 'timeout()', dialog, 'reject()'),
                                              (sender, signal, timer, 'start()'),
                                              (sender, signal, dialog, 'exec()')):
            self.assertTrue(QObject.connect(source, SIGNAL(emitted), target, SLOT(slot)))
        thread = threading.Thread(target=count)
        thread.start()
        try:
            before, began = turns[0], time.monotonic()
            call()
            took, counted = time.monotonic() - began, turns[0] - before
        finally:
            over.set()
            thread.join()
            for target, slot in ((timer, 'start()'), (dialog, 'exec()')):
                QObject.disconnect(sender, SIGNAL(signal), target, SLOT(slot))
        self.assertGreater(took, INSIDE_MS / 1000 * 0.9, 'Qt was not held inside the call')
        return counted

    def edit(self, make):
        edit = make()
        self.addCleanup(edit.deleteLater)
        edit.setPlainText('synthetic text')
        edit.selectAll()
        return edit

    def test_the_raw_calls_keep_the_gil(self):
        # the control: without it a pass below would prove nothing
        edit = self.edit(Raw)
        for name, sender, signal, call in (
                ('setText', *CHANGED, lambda: APP.clipboard().setText('synthetic')),
                ('Ctrl+C', *CHANGED, lambda: press(edit, COPY)),
                ('Ctrl+V', edit, 'textChanged()', lambda: press(edit, PASTE))):
            with self.subTest(name):
                self.assertLess(self.turns_during(sender, signal, call), FREE)

    def test_a_copy_button(self):
        self.assertGreater(self.turns_during(
            *CHANGED, lambda: clipboard_calls.copy_text('synthetic')), FREE)
        self.assertEqual(APP.clipboard().text(), 'synthetic')

    def test_the_keys_in_our_text_boxes(self):
        for make in (correction_panel._TextEdit, evalset_ui._RefEdit):
            for name, key in (('copy', COPY), ('cut', CUT), ('paste', PASTE)):
                with self.subTest(make.__name__, key=name):
                    edit = self.edit(make)
                    sender, signal = (edit, 'textChanged()') if key == PASTE else CHANGED
                    self.assertGreater(self.turns_during(sender, signal, lambda: press(edit, key)), FREE)


class ACopyButton(unittest.TestCase):
    def test_puts_there_what_setText_puts(self):
        for text in ('synthetic', 'two\nlines\r\n\ta tab', 'x' * 100_000, '中文 \u2028\u200b\U0001f600'):
            with self.subTest(text[:20]):
                APP.clipboard().setText(text)
                there = APP.clipboard().mimeData().formats()
                APP.clipboard().setText('before')
                clipboard_calls.copy_text(text)
                self.assertEqual((APP.clipboard().text(), APP.clipboard().mimeData().formats()), (text, there))

    def test_the_program_can_end_with_it_on_the_clipboard(self):
        done = subprocess.run([sys.executable, '-c', (
            'from PySide6.QtWidgets import QApplication\n'
            'app = QApplication([])\n'
            'from whisperwriter.ui.widgets.clipboard_calls import copy_text\n'
            'copy_text("synthetic")\n'
            'print(app.clipboard().text())')], cwd=os.path.join(ROOT, 'src'), capture_output=True, text=True,
            timeout=120)
        self.assertEqual((done.returncode, done.stdout), (0, 'synthetic\n'), done.stderr)


class TheKeysDoWhatQtsOwnDo(unittest.TestCase):
    def after(self, make, key, there='on the clipboard', select=(2, 6), read_only=False):
        edit = make()
        self.addCleanup(edit.deleteLater)
        edit.setPlainText('0123456789')
        edit.setReadOnly(read_only)
        cursor = edit.textCursor()
        cursor.setPosition(select[0])
        cursor.setPosition(select[1], QTextCursor.KeepAnchor)
        edit.setTextCursor(cursor)
        APP.clipboard().setText(there)
        press(edit, key)
        return edit.toPlainText(), edit.textCursor().position(), APP.clipboard().text()

    def test_each_key_with_and_without_a_selection(self):
        for key in (COPY, CUT, PASTE, *OTHERS):
            for case in ({}, {'select': (4, 4)}, {'read_only': True}, {'there': 'two\nlines'}, {'there': ''}):
                with self.subTest(key=key, **case):
                    expected = self.after(QPlainTextEdit, key, **case)
                    for make in (correction_panel._TextEdit, evalset_ui._RefEdit):
                        self.assertEqual(self.after(make, key, **case), expected)

    def test_they_did_something(self):          # the control
        self.assertEqual(self.after(QPlainTextEdit, COPY)[2], '2345')
        self.assertEqual(self.after(QPlainTextEdit, CUT)[::2], ('016789', '2345'))
        self.assertEqual(self.after(QPlainTextEdit, PASTE, there='-')[0], '01-6789')
        for key, same in OTHERS.items():
            self.assertEqual(self.after(QPlainTextEdit, key), self.after(QPlainTextEdit, same))

    def test_only_a_copy_waits_for_the_paste_under_way(self):
        for key, waits in ((COPY, 1), (CUT, 1), (PASTE, 0)):
            with self.subTest(key=key), mock.patch.object(input_simulation, 'let_the_paste_arrive') as wait:
                edit = correction_panel._TextEdit()
                self.addCleanup(edit.deleteLater)
                edit.setPlainText('synthetic')
                edit.selectAll()
                press(edit, key)
                self.assertEqual(wait.call_count, waits)
        with mock.patch.object(input_simulation, 'let_the_paste_arrive') as wait:
            clipboard_calls.copy_text('synthetic')
        wait.assert_called_once_with()


class NoRawCall(unittest.TestCase):
    # file -> why it may
    CLIPBOARD = {
        'input_simulation.py': 'X11 and Wayland only (test_the_reads_of_input_simulation_are_not_for_windows)',
        'personal_dictionary.py': 'no clipboard: Cutter.cut() cuts a text into words; the module has no widget',
        'ui/correction_panel.py': 'the selection of X11 (supportsSelection() is False on Windows)',
    }
    RAW = re.compile(r'\.clipboard\(\)|\.(?:cut|paste|canPaste|createStandardContextMenu)\('
                     r'|\b\w*(?:edit|field|line|box|label)\.copy\(\)')
    WIDGETS = (QLineEdit, QPlainTextEdit, QTextEdit, QLabel, QAbstractItemView, QComboBox, QAbstractSpinBox)
    # What Qt calls and can reach the clipboard from. Not the mouse: a drag does not use the clipboard, and
    # marking a text sets the selection of X11 only.
    HANDLERS = ('keyPressEvent', 'contextMenuEvent', 'event', 'viewportEvent', 'insertFromMimeData',
                'canInsertFromMimeData')
    ALLOWED = {
        'ErrorListView.keyPressEvent': 'takes Copy itself; without a current row Qt copies nothing',
        'TypingPreview.event': 'a label whose text cannot be marked',
    }

    def test_in_the_source(self):
        found, top = {}, os.path.join(ROOT, 'src', 'whisperwriter')
        for folder, _, files in os.walk(top):
            for name in files:
                if name.endswith('.py'):
                    path = os.path.join(folder, name)
                    with open(path, encoding='utf-8') as file:
                        if hits := self.RAW.findall(file.read()):
                            found[os.path.relpath(path, top).replace(os.sep, '/')] = hits
        self.assertEqual(sorted(found), sorted(self.CLIPBOARD),
                         'use copy_text() or clipboard_key() of ui/widgets/clipboard_calls.py')

    def test_the_reads_of_input_simulation_are_not_for_windows(self):
        readers = {'_qt_owned_clipboard_text', '_qt_owned_primary_text', 'read_clipboard_for_restore'}

        def called(code):
            return set(code.co_names).union(*(called(c) for c in code.co_consts if inspect.iscode(c)))
        for route, reads in ((input_simulation.X11Route, True), (input_simulation.WaylandRoute, True),
                             (input_simulation.WindowsRoute, False)):
            names = set().union(*(called(method.__code__) for name in dir(route)
                                  if inspect.isfunction(method := getattr(route, name))))
            self.assertEqual(bool(names & readers), reads, route.__name__)

    def test_the_search_finds_them(self):
        for text in ('QApplication.clipboard().setText(x)', 'self.edit.paste()', 'self.edit.copy()'):
            self.assertRegex(text, self.RAW)

    def handlers(self):
        """'class.handler' -> source, of every text or list widget that calls the base class from it."""
        for package in (ui, fomantic_qt):
            for module in pkgutil.walk_packages(package.__path__, package.__name__ + '.'):
                if not module.name.endswith('__main__'):
                    importlib.import_module(module.name)
        found, todo = {}, list(self.WIDGETS)
        while todo:
            widget = todo.pop()
            todo += widget.__subclasses__()
            for base in widget.__mro__:
                if base.__module__.split('.')[0] not in ('whisperwriter', 'fomantic_qt'):
                    continue
                for name in self.HANDLERS:
                    if name in vars(base):
                        source = inspect.getsource(vars(base)[name])
                        if re.search(rf'super\(\)\.{name}\(|\.{name}\(self', source):
                            found[f'{base.__name__}.{name}'] = source
        return found

    def test_no_widget_reaches_the_clipboard_through_an_override(self):
        found = self.handlers()
        self.assertIn('_TextEdit.keyPressEvent', found, 'control: the search finds the correction box')
        raw = {name for name, source in found.items() if 'clipboard_key(' not in source}
        self.assertEqual(raw, set(self.ALLOWED))


if __name__ == '__main__':
    unittest.main()
