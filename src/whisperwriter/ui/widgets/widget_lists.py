# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The application's widget lists, taken with Python's cycle collector held off (#115, #116).

`QApplication.allWidgets()` and `topLevelWidgets()` copy Qt's widget set into a C++ list, then
PySide builds a Python wrapper for each entry. Building the first wrapper of a class PySide has
not used yet runs Python code (measured: `enum.py` on the stack, PySide 6.12), and a GC pass due
then runs right there: if it frees a widget held only by a dead reference cycle, the copied list
still holds the pointer and the next wrapper reads freed memory (SIGSEGV in QObject::property
under PySide::getWrapperForQObject). With the collector off for the call, no pass can free a
widget in the list before it is wrapped; once returned, the list's wrappers keep them alive. The
collector is put back only if it was on.

`QApplication.setStyle()` and `setStyleSheet()` take the same kind of copy inside Qt and then
call Python code while walking it (#119; see `set_style`), so they are made here too.

**The collector is not the only way a widget dies inside these calls, and holding it off does not
cover the other one** (#131): a widget whose last reference a worker thread drops is destroyed by
a pending call on the main thread, which runs at the next Python code, inside the walk or not.
Nothing here can prevent that; the rule that does is that a worker never holds a widget
(ui/widgets/worker_relay.py).

This is the one module that calls these Qt functions on the application;
tests/test_widget_lists_scan.py fails on a call anywhere else in src/, tests/ or tools/. It
imports nothing of the app but gc_hold (no imports of its own), so tests and tools can use it without pulling in the theme.
"""
from PySide6.QtWidgets import QApplication

from whisperwriter.gc_hold import collector_held


def _collector_held(take):
    """`take()` with the collector off; shared with the model load (whisperwriter/gc_hold.py)."""
    with collector_held():
        return take()


def all_widgets(app=None):
    """`app.allWidgets()` with the collector off; `app` defaults to `QApplication` (the
    function is static in Qt)."""
    source = QApplication if app is None else app
    return _collector_held(source.allWidgets)


def top_level_widgets(app=None):
    """`app.topLevelWidgets()` with the collector off; `app` defaults to `QApplication`."""
    source = QApplication if app is None else app
    return _collector_held(source.topLevelWidgets)


def set_style(app, style):
    """`app.setStyle(style)` with the collector off (#119).

    QApplication::setStyle copies Qt's widget list first, then unpolishes, repolishes and
    sends every widget in the copy a StyleChange event. Those calls reach Python overrides
    (`event`, `changeEvent`, ...), and a GC pass due then runs inside them: a widget freed by
    it leaves Qt's own set but not setStyle's copy, so the next StyleChange goes to freed memory
    (SIGSEGV in QCoreApplication::notifyInternal2 under QApplication::setStyle). The probe
    tests/fixtures/set_style_gc_probe.py shows that; the two suite crashes with this stack were
    another way for a widget to die here, which this does not cover (#131, module docstring).
    `style` is a style name or a QStyle, as Qt takes either."""
    _collector_held(lambda: app.setStyle(style))


def set_style_sheet(app, sheet):
    """`app.setStyleSheet(sheet)` with the collector off (#119).

    Setting the first sheet or removing the last one ends in QApplication::setStyle (it
    tail-calls it); see `set_style`. Replacing a sheet repolishes
    the widgets it styled instead, from a copied list as well; that path was not seen to crash
    (tests/fixtures/set_style_gc_probe.py), and holding the collector costs it nothing."""
    _collector_held(lambda: app.setStyleSheet(sheet))
