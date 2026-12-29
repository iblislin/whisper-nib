# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The two switches for the words that a person taught Microsoft Bopomofo, on the page 「詞庫」 (#439), in the form of
the one for Chewing. The line says how many words, never which.

`BopomofoDirectBlock` reads them where Microsoft Bopomofo keeps them (bopomofo_taught.py). `BopomofoBlock` takes them
from a file that the person exported there or in ASUS Smart Input (bopomofo_export.py, #521), so beside it are how
to make one and 「瀏覽」.

Without a file the switch is off, and switching it on asks for one. Off keeps the file that was chosen; choosing
one switches it on. `browse` is the only way to a file.

The file is read by the source's own thread. The block asks for a look without waiting (`look`), and while that
runs, or while the file is not complete, it asks again by a timer; a hidden block does not.
"""
import os
from urllib.parse import quote

from PySide6.QtCore import QStandardPaths, Qt, QTimer, Signal
from PySide6.QtWidgets import QLabel

from whispernib import bopomofo_export, bopomofo_taught, config_models
from whispernib.i18n import QT_TRANSLATE_NOOP, join_sentences, translate
from whispernib.ui.stylesheet import ROLE
from whispernib.ui.widgets.buttons import Button
from whispernib.ui.widgets.path_field import FILE, native_picker, start_dir
from whispernib.ui.widgets.switch_with_line import SwitchWithLine

C = 'bopomofo_block'
NO_FILE = QT_TRANSLATE_NOOP('bopomofo_block', 'No file chosen')
NAME = QT_TRANSLATE_NOOP('bopomofo_block', '{title}: {state}')     # for a screen reader
FILES = QT_TRANSLATE_NOOP('bopomofo_block', 'Text files (*.txt);;All files (*)')
NONE = QT_TRANSLATE_NOOP(
    'bopomofo_block', 'Export your words once from Microsoft Bopomofo or ASUS Smart Input, then choose that file.')
OFF = QT_TRANSLATE_NOOP('bopomofo_block', 'The file {file} is chosen. It is not read now.')
HOW = QT_TRANSLATE_NOOP('bopomofo_block', 'How to export')
READ = QT_TRANSLATE_NOOP('bopomofo_block', 'Read from {file}: {count} words that can be offered.')
EMPTY = QT_TRANSLATE_NOOP('bopomofo_block', 'There are no words in {file} that can be offered.')
LINES = QT_TRANSLATE_NOOP('bopomofo_block', '{lines} lines were not understood and are not used.')
HELD = QT_TRANSLATE_NOOP('bopomofo_block', 'The {count} words read last are still offered.')
STATES = {
    'reading': QT_TRANSLATE_NOOP('bopomofo_block', 'Reading this file…'),
    'cut': QT_TRANSLATE_NOOP('bopomofo_block', 'This file is not complete yet. It is read again shortly.'),
}
# These are errors: which file, and what to do
FAULTS = {
    'gone': QT_TRANSLATE_NOOP('bopomofo_block', 'The file {file} was not found.'),
    'unreadable': QT_TRANSLATE_NOOP('bopomofo_block', 'The file {file} could not be read just now.'),
    'unknown': QT_TRANSLATE_NOOP(
        'bopomofo_block',
        'The file {file} does not look like an export of Microsoft Bopomofo or ASUS Smart Input. It is not used.'),
}
# the switch that reads without an export
DIRECT_OFF = QT_TRANSLATE_NOOP(
    'bopomofo_block', 'WhisperNib reads the file with these words and never changes it. They stay on this computer.')
DIRECT_READ = QT_TRANSLATE_NOOP('bopomofo_block', 'Read from Microsoft Bopomofo: {count} words that can be offered.')
DIRECT_NONE = QT_TRANSLATE_NOOP('bopomofo_block', 'Microsoft Bopomofo has no taught words that can be offered yet.')
DIRECT_ODD = QT_TRANSLATE_NOOP('bopomofo_block', 'Words with an unknown sound, not used: {count}.')
DIRECT_STATES = {
    'none': DIRECT_NONE,
    'reading': QT_TRANSLATE_NOOP('bopomofo_block', 'Reading the words…'),
    'waiting': QT_TRANSLATE_NOOP(
        'bopomofo_block', 'The words can not be read at the moment. It is tried again shortly.'),
    'other account': QT_TRANSLATE_NOOP(
        'bopomofo_block', 'The words are not read, because WhisperNib runs under another account than the desktop.'),
    # faults
    'unreadable': QT_TRANSLATE_NOOP('bopomofo_block', 'The words of Microsoft Bopomofo could not be read.'),
    'unknown': QT_TRANSLATE_NOOP(
        'bopomofo_block', 'This version of Microsoft Bopomofo keeps its words in a form that WhisperNib does not know.'),
}
DIRECT_ELSE = QT_TRANSLATE_NOOP('bopomofo_block', 'You can export them and choose the file below.')
AGAIN = QT_TRANSLATE_NOOP('bopomofo_block', 'Press "Browse" and choose the file again.')
GUIDE = 'https://github.com/iblislin/whisper-nib/blob/main/docs/'
# the page under docs/ and its heading; the translation names the Chinese page
GUIDE_PAGE = QT_TRANSLATE_NOOP('bopomofo_block', 'en/guide-dictation.md#words-from-microsoft-bopomofo')
SOON_MS, LATER_MS = 100, 1000       # until the next question: at first, and when the disk is slow
SOON = 10                           # so many quick ones
NAME_HEAD, NAME_TAIL = 24, 12       # characters of a long file name; it is whole in the tooltip


def guide_url():
    return GUIDE + quote(translate(C, GUIDE_PAGE), safe='/#')


def short_name(path):
    name = os.path.basename(path)
    return name if len(name) <= NAME_HEAD + NAME_TAIL else f'{name[:NAME_HEAD]}…{name[-NAME_TAIL:]}'


def line_of(state, path=None):
    """(what the line says of a bopomofo_export.State, its level); `path`: the chosen file, also while the switch
    is off."""
    name = short_name(path or '')
    if state.kind == 'none':
        return (translate(C, OFF).format(file=name) if path else translate(C, NONE)), 'normal'
    if state.kind == 'read':
        said = [translate(C, READ if state.count else EMPTY).format(file=name, count=state.count)]
        if state.lines:
            said.append(translate(C, LINES).format(lines=state.lines))
        return join_sentences(said), 'normal'
    fault = state.kind in FAULTS
    said = [translate(C, FAULTS[state.kind]).format(file=name) if fault
            else translate(C, STATES[state.kind])]
    if state.count:
        said.append(translate(C, HELD).format(count=state.count))
    if fault:
        said.append(translate(C, AGAIN))
    return join_sentences(said), 'error' if fault else 'normal'


def _documents():
    return QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)


def _guide_link():
    return f'<a href="{guide_url()}">{translate(C, HOW)}</a>'


def _text_of(setting):
    """(title, description) of a setting of `Misc`, translated."""
    field, context = config_models.Misc.model_fields[setting[1]], 'config:' + '.'.join(setting)
    return translate(context, field.title), translate(context, field.description)


class _AskingBlock(SwitchWithLine):
    """A block over a source that reads on a thread of its own. The page stores what the person does, and calls
    `look`, which shows what is stored then. A class of it has `_show(state)` and `_toggled(on)`."""
    switched = Signal(bool)

    def __init__(self, source, setting, actions=(), parent=None):
        super().__init__(*_text_of(setting), actions=actions, parent=parent)
        self._source = source
        self._running = False       # a look had not ended at the last question
        self._asked = 0             # the questions since the last `look`
        self._showing = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._ask)
        self.switch.toggled.connect(self._toggled)

    def look(self):
        """Show what is stored now, and have the file looked at. Never waits for the disk."""
        self._source.state(wait=0)
        self._running, self._asked = True, 0
        self._ask()

    def _ask(self):
        """Has the look that runs ended? When it has and the file could not be read yet, a new one follows later."""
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
        elif state.kind in ('cut', 'waiting'):
            self._timer.start(LATER_MS)
        else:
            self._timer.stop()

    def _set_switch(self, on):
        self._showing = True        # never with the signals blocked: the knob moves on `toggled`
        try:
            self.switch.setChecked(on)
        finally:
            self._showing = False


def direct_line_of(state, on):
    """(what the line of the direct reading says, its level); `on`: the switch."""
    if not on:
        return translate(C, DIRECT_OFF), 'normal'
    if state.kind == 'read':
        said = [translate(C, DIRECT_READ if state.count else DIRECT_NONE).format(count=state.count)]
        if state.lines:
            said.append(translate(C, DIRECT_ODD).format(count=state.lines))
        return join_sentences(said), 'normal'
    said = [translate(C, DIRECT_STATES[state.kind])]
    if state.count:
        said.append(translate(C, HELD).format(count=state.count))
    fault = state.kind in ('unreadable', 'unknown')
    if fault:
        said.append(translate(C, DIRECT_ELSE))
    return join_sentences(said), 'error' if fault else 'normal'


class BopomofoDirectBlock(_AskingBlock):
    """The switch for reading the file of Microsoft Bopomofo itself. `source`: the bopomofo_taught.TaughtDirectly."""

    def __init__(self, source, parent=None):
        super().__init__(source, bopomofo_taught.SETTING, parent=parent)
        self.setObjectName('dictionary_bopomofo_direct')
        self.switch.setObjectName('dictionary_bopomofo_direct_switch')
        self.line.setObjectName('dictionary_bopomofo_direct_line')
        self._show(source.held())

    def _toggled(self, on):
        if not self._showing:
            self.switched.emit(on)

    def _show(self, state):
        on = bopomofo_taught.switched_on()
        self._set_switch(on)
        self.say(*direct_line_of(state, on))


class BopomofoBlock(_AskingBlock):
    """`source`: the bopomofo_export.BopomofoWords. `switched` comes only with a file chosen."""
    chosen = Signal(str)            # the path

    def __init__(self, source, parent=None):
        actions = QLabel(_guide_link()), Button(translate('widgets', 'Browse'))
        super().__init__(source, bopomofo_export.SWITCH, actions=actions, parent=parent)
        self.how, self.browse_button = actions
        self.setObjectName('dictionary_bopomofo')
        self._picker = native_picker
        self._file_title = _text_of(bopomofo_export.SETTING)[0]
        self.switch.setObjectName('dictionary_bopomofo_switch')
        self.line.setObjectName('dictionary_bopomofo_line')
        self.how.setObjectName('dictionary_bopomofo_how')
        self.how.setProperty(ROLE, 'count')
        self.how.setOpenExternalLinks(True)
        self.how.setTextInteractionFlags(Qt.TextInteractionFlag.LinksAccessibleByMouse
                                         | Qt.TextInteractionFlag.LinksAccessibleByKeyboard)
        self.how.setAccessibleName(translate(C, HOW))
        self.how.setToolTip(translate(C, NONE))
        self.browse_button.setObjectName('dictionary_bopomofo_browse')
        self.browse_button.clicked.connect(self.browse)
        self._show(source.held())

    def browse(self):
        """Ask for the file; whether one was chosen."""
        path = self._picker(self, FILE, self._file_title,
                            start_dir(bopomofo_export.chosen_file(), FILE, _documents), translate(C, FILES))
        if path:
            self.chosen.emit(os.path.normpath(path))
        return bool(path)

    def _toggled(self, on):
        if self._showing:
            return
        if bopomofo_export.chosen_file() is not None:
            self.switched.emit(on)
        elif not (on and self.browse()):
            self._show(self._source.held())         # off again

    def _show(self, state):
        path = bopomofo_export.chosen_file()
        self._set_switch(bopomofo_export.file_in_use() is not None)
        self.say(*line_of(state, path))
        self.line.setToolTip(path or '')
        self.browse_button.setToolTip(path or translate(C, NONE))
        self.browse_button.setAccessibleName(translate(C, NAME).format(
            title=self._file_title, state=os.path.basename(path) if path else translate(C, NO_FILE)))
