# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The control of tools/static_check.py (#269): faults on purpose, one for each mark. Every run of the check has
to report each marked line under the rule its mark names, or it fails as broken. Read by ruff and
pyright only; importing it raises.

`Sheen` and `Hides` are the two crashes of 2026-12-23: an exception in an override that Qt calls ends the
process (.claude/rules/pyside-pitfalls.md, rule 8).
"""
import asyncio
import time

from fomantic_qt.progress import Progress
from PySide6.QtWidgets import QWidget

from whisperwriter.transcription import NO_SUCH_NAME  # PLANTED F401 # PLANTED reportAttributeAccessIssue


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
        return self.no_such_method()  # PLANTED reportAttributeAccessIssue


def undefined():
    return a_name_nobody_defines  # PLANTED F821 # PLANTED reportUndefinedVariable


def late(buttons):
    for button in buttons:
        button.clicked.connect(lambda: button.hide())  # PLANTED B023


def shared(seen=[]):  # PLANTED B006
    return seen


async def blocks():
    time.sleep(1)  # PLANTED ASYNC251
    await asyncio.sleep(0)


raise ImportError('a control file for tools/static_check.py, not a module')
