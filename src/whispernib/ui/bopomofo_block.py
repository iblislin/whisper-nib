# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The file with the words that a person taught Microsoft Bopomofo, on the page 「詞庫」 (#439; bopomofo_export.py):
its title, the field for the file, and a line that says what is there. How many words, never which.

The file is read by the source's own thread. The block asks for a look without waiting (`look`), and while that
runs, or while the file is not complete, it asks again by a timer; a hidden block does not.
"""
import os
from urllib.parse import quote

from PySide6.QtCore import QStandardPaths, Qt, QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from whispernib import bopomofo_export, config_models, i18n
from whispernib.i18n import QT_TRANSLATE_NOOP, translate
from whispernib.ui import theme
from whispernib.ui.stylesheet import ROLE
from whispernib.ui.widgets.buttons import Button
from whispernib.ui.widgets.path_field import FILE, PathField

C = 'bopomofo_block'
NO_FILE = QT_TRANSLATE_NOOP('bopomofo_block', 'No file chosen')
NAME = QT_TRANSLATE_NOOP('bopomofo_block', '{title}: {state}')     # for a screen reader
FILES = QT_TRANSLATE_NOOP('bopomofo_block', 'Text files (*.txt);;All files (*)')
NONE = QT_TRANSLATE_NOOP(
    'bopomofo_block', 'Export your words once in the settings of Microsoft Bopomofo, then choose that file.')
HOW = QT_TRANSLATE_NOOP('bopomofo_block', 'How to export')
READ = QT_TRANSLATE_NOOP('bopomofo_block', 'Read from this file: {count} words that can be offered.')
EMPTY = QT_TRANSLATE_NOOP('bopomofo_block', 'This file has no words that can be offered.')
LINES = QT_TRANSLATE_NOOP('bopomofo_block', '{lines} lines were not understood and are not used.')
HELD = QT_TRANSLATE_NOOP('bopomofo_block', 'The {count} words read last are still offered.')
STATES = {
    'reading': QT_TRANSLATE_NOOP('bopomofo_block', 'Reading this file…'),
    'cut': QT_TRANSLATE_NOOP('bopomofo_block', 'This file is not complete yet. It is read again shortly.'),
    'gone': QT_TRANSLATE_NOOP('bopomofo_block', 'This file was not found.'),
    'unreadable': QT_TRANSLATE_NOOP('bopomofo_block', 'This file could not be read just now.'),
    'unknown': QT_TRANSLATE_NOOP(
        'bopomofo_block', 'This does not look like a file exported by Microsoft Bopomofo. It is not used.'),
}
GUIDE = 'https://github.com/iblislin/whisper-nib/blob/main/docs/'
# the page under docs/ and its heading; the translation names the Chinese page
GUIDE_PAGE = QT_TRANSLATE_NOOP('bopomofo_block', 'en/guide-dictation.md#words-from-microsoft-bopomofo')
# While no file is chosen: True, one line (the title, the link and 「瀏覽」); False, the whole block. Most people on
# Windows see it and never use this input method. The maintainer has not chosen yet (#439).
ONE_LINE = True
SOON_MS, LATER_MS = 100, 1000       # until the next question: at first, and when the disk is slow
SOON = 10                           # so many quick ones


def guide_url():
    return GUIDE + quote(translate(C, GUIDE_PAGE), safe='/#')


def line_of(state):
    """What the block says of a bopomofo_export.State, as rich text."""
    if state.kind == 'none':
        return '{text} <a href="{url}">{how}</a>'.format(
            text=translate(C, NONE), url=guide_url(), how=translate(C, HOW))
    if state.kind == 'read':
        said = [translate(C, READ if state.count else EMPTY).format(count=state.count)]
        if state.lines:
            said.append(translate(C, LINES).format(lines=state.lines))
    else:
        said = [translate(C, STATES[state.kind])]
        if state.count:
            said.append(translate(C, HELD).format(count=state.count))
    # no space between two Chinese sentences
    return ('' if i18n.current_language() == 'zh_TW' else ' ').join(said)


class FileField(PathField):
    """A path that has no default: an empty field says so with its placeholder."""

    def _refresh(self):
        empty = self.value() is None
        if empty and self.window().focusWidget() is self.clear_button:
            # `super` disables it, and Qt would send the keyboard on to whatever comes next
            self.browse_button.setFocus(Qt.FocusReason.OtherFocusReason)
        super()._refresh()
        if empty:
            self.display.setText('')
            self.display.field.setToolTip('')
        self.display.setPlaceholderText(translate(C, NO_FILE) if empty else '')


def _documents():
    return QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)


def _link_label(text=''):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.RichText)
    label.setProperty(ROLE, 'count')
    label.setOpenExternalLinks(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse
                                  | Qt.TextInteractionFlag.LinksAccessibleByKeyboard)
    return label


class BopomofoBlock(QWidget):
    """`source`: the bopomofo_export.BopomofoWords. The page stores the choice: `chosen` carries the path, or None
    for 「清除」, and `look` shows what is stored then. With no file chosen it is one line (ONE_LINE)."""
    chosen = Signal(object)

    def __init__(self, source, parent=None):
        super().__init__(parent)
        self.setObjectName('dictionary_bopomofo')
        self._source = source
        self._running = False       # a look had not ended at the last question
        self._asked = 0             # the questions since the last `look`
        self._showing = False
        field = config_models.Misc.model_fields[bopomofo_export.SETTING[1]]
        context = 'config:' + '.'.join(bopomofo_export.SETTING)
        self._title, tip = translate(context, field.title), translate(context, field.description)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.px(theme.LABELS_GAP_EM, max(1, self.fontInfo().pixelSize())))
        self.title = QLabel(self._title)
        self.title.setProperty(ROLE, 'field-label')
        self.title.setWordWrap(True)        # beside the two others, in a narrow window
        self.title.setToolTip(tip)
        self.title.setCursor(Qt.CursorShape.WhatsThisCursor)
        head = QHBoxLayout()
        head.setSpacing(theme.px(theme.ACTION_GAP_EM, max(1, self.fontInfo().pixelSize())))
        head.addWidget(self.title, 1)
        # Only in the form of one line:
        self.how = _link_label(f'<a href="{guide_url()}">{translate(C, HOW)}</a>')
        self.how.setObjectName('dictionary_bopomofo_how')
        head.addWidget(self.how)
        self.choose = Button(translate('widgets', 'Browse'))
        self.choose.setObjectName('dictionary_bopomofo_choose')
        self.choose.setAccessibleName(translate(C, NAME).format(title=self._title, state=translate(C, NO_FILE)))
        for widget in (self.how, self.choose):
            widget.setToolTip(translate(C, NONE))
            widget.setAccessibleDescription(translate(C, NONE))
            widget.hide()
        head.addWidget(self.choose)
        layout.addLayout(head)
        self.field = FileField(mode=FILE, file_filter=translate(C, FILES), start_folder=_documents)
        self.field.setObjectName('dictionary_bopomofo_file')
        self.field.display.field.setAccessibleDescription(tip)
        self.field.changed.connect(self._changed)
        self.choose.clicked.connect(self.field.browse)
        layout.addWidget(self.field)
        self.line = _link_label()
        self.line.setObjectName('dictionary_bopomofo_line')
        self.line.setWordWrap(True)
        layout.addWidget(self.line)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._ask)
        self._show(source.held())

    def look(self):
        """Show what is stored now, and have the file looked at. Never waits for the disk."""
        self._source.state(wait=0)
        self._running, self._asked = True, 0
        self._ask()

    def _ask(self):
        """Has the look that runs ended? When it has and the file was not complete, a new one follows later."""
        if not self._running:
            if self.isVisible():    # the next visit looks again
                self.look()
            return
        self._running = self._source.busy()     # before `held`: what a look found is there when it has ended
        state = self._source.held()
        self._show(state)
        self._asked += 1
        if self._running:
            if self._asked <= SOON or self.isVisible():
                self._timer.start(SOON_MS if self._asked <= SOON else LATER_MS)
        elif state.kind == 'cut':
            self._timer.start(LATER_MS)
        else:
            self._timer.stop()

    def _show(self, state):
        self._showing = True
        try:
            self.field.set_value(bopomofo_export.chosen_file())
        finally:
            self._showing = False
        self.field.display.field.setAccessibleName(
            self._title if state.kind != 'none'
            else translate(C, NAME).format(title=self._title, state=translate(C, NO_FILE)))
        self.line.setText(line_of(state))
        self._lay(ONE_LINE and self.field.value() is None)

    def _lay(self, one_line):
        """Take one of the two forms. The keyboard goes from a button to 「瀏覽」 of the other form."""
        if self.field.isHidden() == one_line:
            return
        now, before = (self.how, self.choose), (self.field, self.line)
        browse = self.choose
        if not one_line:
            now, before, browse = before, now, self.field.browse_button
        for widget in now:
            widget.show()
        focus = self.window().focusWidget()
        if focus is not None and self.isAncestorOf(focus):      # before its widget is hidden
            browse.setFocus(Qt.FocusReason.OtherFocusReason)
        for widget in before:
            widget.hide()

    def _changed(self):
        if not self._showing:
            path = self.field.value()
            self.chosen.emit(os.path.normpath(path) if path else None)
