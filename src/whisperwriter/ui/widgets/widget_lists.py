# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The application's widget lists, taken with Python's cycle collector held off (#115, #116).

`QApplication.allWidgets()` and `topLevelWidgets()` copy Qt's widget set into a C++ list, then
PySide builds a Python wrapper for each entry. Building the first wrapper of a class PySide has
not used yet runs Python code (measured: `enum.py` on the stack, PySide 6.12), and a GC pass due
then runs right there: if it frees a widget held only by a dead reference cycle, the copied list
still holds the pointer and the next wrapper reads freed memory (SIGSEGV in QObject::property
under PySide::getWrapperForQObject). With the collector off for the call, every widget in the
list is still alive when it is wrapped; once returned, the list's wrappers keep them alive. The
collector is put back only if it was on.

This is the one module that calls the two Qt functions; tests/test_widget_lists_scan.py fails
on a call anywhere else in src/, tests/ or tools/. It imports nothing of the app, so tests and
tools can use it without pulling in the theme.
"""
import gc

from PySide6.QtWidgets import QApplication


def _collector_held(take):
    enabled = gc.isenabled()
    gc.disable()
    try:
        return take()
    finally:
        if enabled:
            gc.enable()


def all_widgets(app=None):
    """`app.allWidgets()` with the collector off; `app` defaults to `QApplication` (the
    function is static in Qt)."""
    source = QApplication if app is None else app
    return _collector_held(source.allWidgets)


def top_level_widgets(app=None):
    """`app.topLevelWidgets()` with the collector off; `app` defaults to `QApplication`."""
    source = QApplication if app is None else app
    return _collector_held(source.topLevelWidgets)
