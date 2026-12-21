# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The 診斷 page's switch for the mouse-cursor trace (#120, docs/debug-cursor-trace.md).

A Fomantic toggle 「記錄滑鼠游標（除錯用）」 and a button that opens the folder of
`cursor-trace.log`; what the trace records and that it switches itself off is the tooltip of both
(#237). ALWAYS shown, not dev mode only: the person who can reproduce #120 is a user on Windows 11
with no debugger and no command line, and the page is where they are already told to attach their
diagnostics. It costs nothing
while off (`cursor_trace` runs no timer, installs no filter and makes no file), it records no
text, and it switches itself off after 10 minutes.

Built once with the page; the switch follows the tracer (`activeChanged`), so a trace begun by
`--trace-cursor` shows as on, and the 10-minute auto-off turns it off. Showing the page again
creates no widget (#88).
"""
import os

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from whisperwriter.ui.widgets.buttons import Button
from whisperwriter import app_paths, cursor_trace
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.ui import theme
from whisperwriter.ui.widgets.toggle import Toggle

CONTEXT = 'cursor_trace_block'
SWITCH = QT_TRANSLATE_NOOP('cursor_trace_block', 'Record the mouse cursor (for debugging)')
NOTE = QT_TRANSLATE_NOOP(
    'cursor_trace_block',
    'Off by default; it switches itself off after 10 minutes. It writes where the pointer is, '
    'the kind of widget under it and the cursor shape to cursor-trace.log, never any text you '
    'typed, dictated or transcribed. Used to find why a resize cursor can stick in the window.')
OPEN_FOLDER = QT_TRANSLATE_NOOP('cursor_trace_block', 'Open the log folder')


def tr(text):
    return translate(CONTEXT, text)


class CursorTraceBlock(QWidget):
    """The switch and the folder button.

    tracer: the CursorTracer behind the switch (default: the process's, `cursor_trace.default()`);
    open_folder: a callable that opens the log folder (default: the folder of the trace file)."""

    def __init__(self, tracer=None, open_folder=None, parent=None):
        super().__init__(parent)
        self.tracer = tracer if tracer is not None else cursor_trace.default()
        self._open_folder = open_folder
        self._following = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        base = max(1, self.fontInfo().pixelSize())
        layout.setSpacing(theme.px(theme.FIELD_MARGIN_EM, base))
        row = QHBoxLayout()
        self.toggle = Toggle(tr(SWITCH), self.tracer.active)
        self.toggle.setObjectName('cursor_trace_toggle')
        self.toggle.toggled.connect(self._toggled)
        row.addWidget(self.toggle)
        row.addStretch(1)
        layout.addLayout(row)
        buttons = QHBoxLayout()
        self.open_button = Button(tr(OPEN_FOLDER))
        self.open_button.setObjectName('cursor_trace_open_button')
        # #237: what the trace records and that it switches itself off is the tooltip of the
        # switch and of the button, not a paragraph between them
        for widget in (self.toggle, self.open_button):
            widget.setToolTip(tr(NOTE))
        self.open_button.clicked.connect(self.open_log_folder)
        buttons.addWidget(self.open_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.tracer.activeChanged.connect(self._follow)

    def _toggled(self, on):
        if self._following:
            return
        if on:
            self.tracer.start()
        else:
            self.tracer.stop('switched off')

    def _follow(self, active):
        """The tracer started or stopped (the command line, the auto-off): show it, silently."""
        if self.toggle.isChecked() != active:
            self._following = True      # the knob slides (toggled is not blocked), nothing restarts
            try:
                self.toggle.setChecked(active)
            finally:
                self._following = False

    def open_log_folder(self):
        if self._open_folder is not None:
            self._open_folder()
            return
        folder = os.path.dirname(self.tracer.path) if self.tracer.path else app_paths.log_dir()
        os.makedirs(folder, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(folder))
