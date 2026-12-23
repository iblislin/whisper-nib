# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A modal that a test did not expect fails that test at once (#135).

Nobody answers a modal in a test process, and `exec()` runs inside ONE step of a wait, so no limit of
tests/wait_support.py reaches it: an "Update failed" window stopped a shard for 300 s, and the results
of all its modules were lost (2026-12-23).

So `Modal.exec`, `QDialog.exec` and the file dialogs of QFileDialog do not open in a test. The guard
notes title, text and stack, and answers "rejected" (no file). It does not raise there: the call often
comes from a slot, whose exception PySide prints and drops, or from an override, which must not raise.
The test fails at the next look of `wait_for` / `assert_within`, or else in its last cleanup.

A test that wants the real thing says so, for the class or for itself:

    class MyTest(unittest.TestCase):
        REAL_MODALS = True              # or self.REAL_MODALS = True in one test

It has REAL_LIMIT_S to answer a modal; then the guard closes it and the test fails. A test that puts
its own function in the place of `exec` never comes here, and the end of its mock.patch puts the
guard back. Not covered: QMenu.exec, QDrag.exec, a QEventLoop of the test's own, and a Python that a
test starts itself, unless it imports tests/sandboxed.py.

tests/sandboxed.py calls install(). The program knows nothing of it.
"""
import functools
import importlib.machinery
import sys
import traceback
import unittest

REAL_LIMIT_S = 60       # far above what a test needs to answer; the runner ends a shard after 300 s
MODAL_MODULE = 'whisperwriter.ui.widgets.modal'
QT_MODULE = 'PySide6.QtWidgets'
FILE_DIALOGS = {'getOpenFileName': ('', ''), 'getOpenFileNames': ([], ''),
                'getSaveFileName': ('', ''), 'getExistingDirectory': ''}


class State:
    test = None         # the TestCase that runs now
    seen = ()           # what opened and is not reported yet


# This file can be loaded twice (modal_guard, tests.modal_guard): both use the state of the first.
STATE = getattr(unittest.TestCase.run, 'modal_state', None) or State()


def note(what, title, text):
    # without the frames of the test runner: what called it, the newest last
    stack = ''.join(traceback.format_stack(sys._getframe(2))[-8:])
    message = (f'{what}: {title!r}: {text!r}\nThe test that fails is not always the one that caused it: '
               'something that an earlier test left behind can open it late. A test that wants the real '
               f'one sets REAL_MODALS = True (tests/modal_guard.py). It was opened here:\n{stack}')
    STATE.seen = (*STATE.seen, message)
    print(message, file=sys.stderr)         # also when no test comes after it


def fail_on_unexpected():
    """Raise for every modal that opened and is not reported yet."""
    if STATE.seen:
        seen, STATE.seen = STATE.seen, ()
        raise AssertionError('\n'.join(seen))


def _wanted():
    return getattr(STATE.test, 'REAL_MODALS', False)


def _exec_with_a_limit(modal, real, args, title, text):
    from PySide6.QtCore import QTimer
    from shiboken6 import isValid

    def too_late():
        note(f'a modal that nobody answered for {REAL_LIMIT_S} s', title, text)
        if isValid(modal):
            modal.reject()
    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(too_late)
    timer.start(int(REAL_LIMIT_S * 1000))
    try:
        return real(modal, *args)
    finally:
        timer.stop()


def _guard_exec(owner, words):
    real = owner.exec

    @functools.wraps(real)
    def guarded(self, *args):
        title, text = words(self)
        if _wanted():
            return _exec_with_a_limit(self, real, args, title, text)
        note('a modal opened that this test did not expect', title, text)
        return 0                            # Rejected, for both classes
    owner.exec = guarded


def _guard_file_dialog(owner, name, nothing):
    real = getattr(owner, name)

    def guarded(*args, **kwargs):
        if _wanted():
            return real(*args, **kwargs)
        caption = kwargs.get('caption', args[1] if len(args) > 1 else '')
        note('a file dialog opened that this test did not expect', caption, name)
        return nothing
    setattr(owner, name, staticmethod(guarded))


def _guard_modal(module):
    _guard_exec(module.Modal, lambda modal: (modal.title(), modal.text()))


def _dialog_words(dialog):
    text = getattr(dialog, 'text', None)    # a QMessageBox has one
    return dialog.windowTitle(), text() if callable(text) else type(dialog).__name__


def _guard_qt(module):
    _guard_exec(module.QDialog, _dialog_words)          # QMessageBox and the others inherit it
    for name, nothing in FILE_DIALOGS.items():
        _guard_file_dialog(module.QFileDialog, name, nothing)


GUARDS = {MODAL_MODULE: _guard_modal, QT_MODULE: _guard_qt}


class _Finder:
    """Puts the guard in when a module is loaded: sandboxed.py comes before Qt and the program."""

    @staticmethod
    def find_spec(name, path=None, _target=None):
        if name not in GUARDS:
            return None
        spec = importlib.machinery.PathFinder.find_spec(name, path)
        if spec is not None:
            load = spec.loader.exec_module

            def exec_module(module):
                load(module)
                GUARDS[name](module)
            spec.loader.exec_module = exec_module
        return spec


def _guard_tests():
    real = unittest.TestCase.run

    @functools.wraps(real)
    def run(self, result=None):
        before, STATE.test = STATE.test, self
        # The first cleanup runs last: what the test's own cleanups open counts too. A modal from
        # between two tests (setUpClass, an import) is reported by the next one.
        self.addCleanup(fail_on_unexpected)
        try:
            return real(self, result)
        finally:
            STATE.test = before
    run.modal_state = STATE
    unittest.TestCase.run = run


def install():
    if hasattr(unittest.TestCase.run, 'modal_state'):
        return
    _guard_tests()
    sys.meta_path.insert(0, _Finder)
    for name, guard in GUARDS.items():
        if name in sys.modules:
            guard(sys.modules[name])
