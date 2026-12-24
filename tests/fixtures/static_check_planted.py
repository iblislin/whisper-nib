# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The control of tools/static_check.py (#269): faults on purpose, one for each mark. Every run of the check has
to report each marked line under the rule its mark names, or it fails as broken. Read by ruff and
pyright only; importing it raises.

`Sheen` and `Hides` are the two crashes of 2026-12-23: an exception in an override that Qt calls ends the
process (.claude/rules/pyside-pitfalls.md, rule 8).
"""
from fomantic_qt.progress import Progress
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QListView, QWidget

from whisperwriter import utils
from whisperwriter.transcription import NO_SUCH_NAME  # noqa: F401  # PLANTED reportAttributeAccessIssue


class Sheen(Progress):
    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        self._sync_a_name_that_was_renamed()  # PLANTED reportAttributeAccessIssue


class Overhang:
    def margins(self):
        return 1


class Hides(Overhang, Progress):  # PLANTED reportIncompatibleVariableOverride
    """A mixin's method over a tuple that the library reads (#249)."""


class Holder(QWidget):
    def size_of(self):
        return self.no_such_method_anywhere()  # PLANTED reportAttributeAccessIssue

    def style(self):  # PLANTED reportIncompatibleMethodOverride
        return 'whoever asks this widget for its QStyle gets a text'


class Rows(QListView):
    def __init__(self):
        super().__init__()
        self.pressed = None  # PLANTED reportAttributeAccessIssue


class Relay(QObject):
    event = Signal(object)  # PLANTED reportAssignmentType


def undefined():
    return a_name_nobody_defines  # noqa: F821  # PLANTED reportUndefinedVariable


def moved():
    return utils.a_function_that_went()  # PLANTED reportAttributeAccessIssue


def read(path):
    with open(path) as f:  # PLANTED PLW1514
        return f.read()


raise ImportError('a control file for tools/static_check.py, not a module')
