# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
`ui action file input` (Fomantic 2.9.4; the box and the attached buttons are fomantic-qt's
`Input`): a file or folder path is chosen, never typed.

A read-only display shows the chosen path, or 「預設（目前：<resolved default>）」 when the
value is null; 「瀏覽」 opens the platform's NATIVE file / folder picker; 「清除」 goes back to
the default. Browsers never let a user type a file path either, and a typed path is where
typos, relative paths and quoting problems come from.

An optional `validate(path) -> message or None` (e.g. "does not exist", "not writable") puts
the display into the form error state and shows the message under it, while the value itself
is kept -- a hand-edited config value is shown with its problem, not silently replaced.
"""
import os

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication, Qt, Signal
from PySide6.QtWidgets import QFileDialog, QVBoxLayout, QWidget

from whispernib.ui.widgets.form_state import PromptLabel, has_error_state, set_error_state
from whispernib.ui import tokens
from whispernib.ui.widgets.buttons import Button
from whispernib.ui.widgets.inputs import TextInput

DIRECTORY = 'directory'
FILE = 'file'


def native_picker(parent, mode, caption, start, file_filter):
    """The platform's own dialog (QFileDialog's static functions use it by default)."""
    if mode == DIRECTORY:
        return QFileDialog.getExistingDirectory(parent, caption, start or '')
    path, _selected = QFileDialog.getOpenFileName(parent, caption, start or '', file_filter)
    return path


def start_dir(value, mode, fallback):
    """The absolute folder a picker opens in (0.2.1 #63), never the working directory (a relative
    start is resolved against it, and a frozen build's is its `_internal`):
    1. the value is an existing file (a folder, for a folder field) -> its folder (itself);
    2. the value's folder exists -> that folder;
    3. otherwise (no value, a missing folder, a relative path) -> what the callable `fallback`
       gives, when that is an absolute path;
    a start that does not exist becomes its nearest existing parent, and the home folder
    is the last resort."""
    value = os.path.expanduser(value) if value else ''
    if value and os.path.isabs(value):
        if os.path.isdir(value) and mode == DIRECTORY:
            return os.path.normpath(value)
        folder = os.path.dirname(os.path.normpath(value))
        if os.path.isdir(folder):
            return folder
    start = fallback()
    if start:
        start = os.path.expanduser(str(start))
    if start and os.path.isabs(start):
        folder = os.path.normpath(start)
        while not os.path.isdir(folder):
            parent = os.path.dirname(folder)
            if parent == folder:
                break
            folder = parent
        if os.path.isdir(folder):
            return folder
    return os.path.expanduser('~')


# The display can get as narrow as this beside its buttons (rem); a longer path scrolls in it.
MIN_DISPLAY_REM = 8


class PathDisplay(TextInput):
    """The `Input` of a path field. It can get narrower than fomantic-qt's `Input`, which asks for
    the width of 20 characters as an <input> does: with the two buttons that is wider than the
    settings window at its narrowest."""

    def minimumSizeHint(self):  # noqa: N802
        hint = self.sizeHint()
        hint.setWidth(round(self.action_width())
                      + tokens.px(MIN_DISPLAY_REM, max(1, self.fontInfo().pixelSize())))
        return hint


class PathField(QWidget):
    changed = Signal()

    # English source texts, translated where they are shown (context 'widgets').
    DEFAULT_TEXT = QT_TRANSLATE_NOOP('widgets', 'Default (now: {path})')
    DEFAULT_TEXT_UNKNOWN = QT_TRANSLATE_NOOP('widgets', 'Default')

    def __init__(self, mode=DIRECTORY, default_text=None, caption=None, file_filter=None,
                 picker=None, validate=None, browse_text=None, clear_text=None,
                 start_folder=None, parent=None):
        """mode: 'directory' or 'file'. default_text: a callable returning what the default
        resolves to now (shown while the value is null). picker: replaces the native dialog
        (tests). validate: path -> problem message or None. start_folder: a callable giving
        the absolute folder the picker opens in when the value does not say (start_dir);
        asked at every browse, so it may create the folder."""
        super().__init__(parent)
        if file_filter is None:
            file_filter = QCoreApplication.translate('widgets', 'All Files (*)')
        if browse_text is None:
            browse_text = QCoreApplication.translate('widgets', 'Browse')
        if clear_text is None:
            clear_text = QCoreApplication.translate('widgets', 'Clear')
        self.mode = mode
        self._default_text = default_text
        self._caption = caption or (
            QCoreApplication.translate('widgets', 'Choose a folder') if mode == DIRECTORY
            else QCoreApplication.translate('widgets', 'Choose a file'))
        self._filter = file_filter
        self._picker = picker or native_picker
        self._validate = validate
        self._start_folder = start_folder
        self._value = None
        self._problem = ''

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(tokens.px(tokens.FIELD_LABEL_GAP_REM, max(1, self.fontInfo().pixelSize())))
        # `ui action input`: the display and its two buttons are one bar, fomantic-qt places them
        self.display = PathDisplay()
        self.display.setReadOnly(True)
        self.display.field.setAcceptDrops(False)
        self.display.field.setContextMenuPolicy(Qt.NoContextMenu)    # no Paste / Delete entries
        self.browse_button = Button(browse_text)
        self.browse_button.clicked.connect(self.browse)
        self.clear_button = Button(clear_text)
        self.clear_button.clicked.connect(lambda: self.set_value(None, user=True))
        self.display.set_action([self.browse_button, self.clear_button])
        outer.addWidget(self.display)
        self.prompt = PromptLabel()
        self.prompt.hide()
        outer.addWidget(self.prompt)
        self._refresh()

    # The context DEFAULT_TEXT / DEFAULT_TEXT_UNKNOWN are translated in; a subclass that
    # replaces them with its own texts names its own context.
    TRANSLATION_CONTEXT = 'widgets'

    def translate(self, text):
        return QCoreApplication.translate(self.TRANSLATION_CONTEXT, text)

    def value(self):
        """The chosen path, or None for the default."""
        return self._value

    def set_value(self, value, user=False):
        value = None if value in (None, '') else str(value)
        changed = value != self._value
        self._value = value
        self._refresh()
        if changed or user:
            self.changed.emit()

    def start_dir(self):
        """The absolute folder 「瀏覽」 opens in: `start_dir`, with the declared `start_folder`, or else
        the resolved default, for a value that does not say."""
        return start_dir(self._value, self.mode, lambda: (
            (self._start_folder() if self._start_folder else None)
            or (self._default_text() if self._default_text else None)))

    def browse(self):
        start = self.start_dir()
        path = self._picker(self, self.mode, self._caption, start, self._filter)
        if path:
            self.set_value(path, user=True)

    def problem(self):
        return self._problem

    def apply_error_state(self, _error):
        """`set_error_state` on the whole field: the form's own error (`form.Field.set_error`). It has
        no say about the path's problem, which stays red when the form has nothing against it (#286)."""
        self._show_error()

    def _show_error(self):
        set_error_state(self.display, bool(self._problem) or has_error_state(self))

    def refresh_default(self):
        """Re-read what the default resolves to (e.g. after a related setting changed)."""
        self._refresh()

    def _refresh(self):
        if self._value is None:
            resolved = self._default_text() if self._default_text else None
            text = (self.translate(self.DEFAULT_TEXT).format(path=resolved) if resolved
                    else self.translate(self.DEFAULT_TEXT_UNKNOWN))
        else:
            text = self._value
        self.display.setText(text)
        self.display.field.setCursorPosition(0)
        self.display.field.setToolTip(text)         # not the buttons'
        self.clear_button.setEnabled(self._value is not None)
        self._problem = (self._validate(self._value) or '') if (self._validate and self._value) else ''
        self._show_error()
        self.prompt.setText(self._problem)
        self.prompt.setVisible(bool(self._problem))
