# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The row for the words that a person taught Microsoft Bopomofo, on the page 「詞庫」 (#439), in the form of the one for
Chewing (dictionary_page.py): the switch, and at the right end how many words there are, never which, or in a few
words why there are none. They are read where Microsoft Bopomofo keeps them (bopomofo_taught.py).

The file is read by the source's own thread. The block asks for a look without waiting (`look`), and while that
runs, or while the file cannot be had, it asks again by a timer; a hidden block does not.
"""
from PySide6.QtCore import QTimer, Signal

from whispernib import bopomofo_taught, config_models
from whispernib.i18n import QT_TRANSLATE_NOOP, join_sentences, translate
from whispernib.ui.widgets.switch_row import SwitchRow

C = 'bopomofo_block'
# at the right end of the row, for both input methods; the tooltip explains it
SHORT = {
    'reading': QT_TRANSLATE_NOOP('bopomofo_block', 'Reading'),
    'waiting': QT_TRANSLATE_NOOP('bopomofo_block', 'Not possible now'),
    'other account': QT_TRANSLATE_NOOP('bopomofo_block', 'Another account'),
    # faults
    'unreadable': QT_TRANSLATE_NOOP('bopomofo_block', 'Unreadable'),
    'unknown': QT_TRANSLATE_NOOP('bopomofo_block', 'Other format'),
}
OFFERED = QT_TRANSLATE_NOOP('bopomofo_block', 'The candidate list can offer these words.')
HELD = QT_TRANSLATE_NOOP('bopomofo_block', 'The {count} words read last are still offered.')
DIRECT_NONE = QT_TRANSLATE_NOOP('bopomofo_block', 'Microsoft Bopomofo has no taught words that can be offered yet.')
DIRECT_ODD = QT_TRANSLATE_NOOP('bopomofo_block', 'Words with an unknown sound, not used: {count}.')
DIRECT_WHY = {
    'reading': '',
    'waiting': QT_TRANSLATE_NOOP(
        'bopomofo_block', 'The words can not be read at the moment. It is tried again shortly.'),
    'other account': QT_TRANSLATE_NOOP(
        'bopomofo_block', 'The words are not read, because WhisperNib runs under another account than the desktop.'),
    'unreadable': QT_TRANSLATE_NOOP('bopomofo_block', 'The words of Microsoft Bopomofo could not be read.'),
    'unknown': QT_TRANSLATE_NOOP(
        'bopomofo_block', 'This version of Microsoft Bopomofo keeps its words in a form that WhisperNib does not know.'),
}
SOON_MS, LATER_MS = 100, 1000       # until the next question: at first, and when the disk is slow
SOON = 10                           # so many quick ones


NOTHING = '', '', 'normal'


def words_say(count, *why):
    """What a row says of so many words (`SwitchRow.say`), with the sentences `why` in the tooltip."""
    return translate('bopomofo_block', '%n word(s)', '', count), join_sentences(why), 'normal'


def fault_says(kind, *why):
    """What a row says when there is no number, for a `kind` of SHORT."""
    return translate(C, SHORT[kind]), join_sentences(why), 'error' if kind in ('unreadable', 'unknown') else 'normal'


def direct_says(state, on):
    """What the row says of a bopomofo_taught.State (`SwitchRow.say`); `on`: the switch."""
    if not on:
        return NOTHING
    if state.kind in ('read', 'none'):
        return words_say(state.count, translate(C, OFFERED if state.count else DIRECT_NONE),
                         translate(C, DIRECT_ODD).format(count=state.odd) if state.odd else '')
    return fault_says(state.kind, translate(C, DIRECT_WHY[state.kind]) if DIRECT_WHY[state.kind] else '',
                      translate(C, HELD).format(count=state.count) if state.count else '')


class BopomofoDirectBlock(SwitchRow):
    """`source`: the bopomofo_taught.TaughtDirectly. The page stores what the person does (`switched`), and calls
    `look`, which shows what is stored then."""
    switched = Signal(bool)

    def __init__(self, source, parent=None):
        setting = bopomofo_taught.SETTING
        field, context = config_models.Misc.model_fields[setting[1]], 'config:' + '.'.join(setting)
        super().__init__(translate(context, field.title), translate(context, field.description), parent=parent)
        self._source = source
        self._running = False       # a look had not ended at the last question
        self._asked = 0             # the questions since the last `look`
        self._showing = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._ask)
        self.setObjectName('dictionary_bopomofo_direct')
        self.switch.setObjectName('dictionary_bopomofo_direct_switch')
        self.state.setObjectName('dictionary_bopomofo_direct_state')
        self.switch.toggled.connect(self._toggled)
        self._show(source.held())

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
        elif state.kind == 'waiting':
            self._timer.start(LATER_MS)
        else:
            self._timer.stop()

    def _toggled(self, on):
        if not self._showing:
            self.switched.emit(on)

    def _show(self, state):
        on = bopomofo_taught.switched_on()
        self._showing = True        # never with the signals blocked: the knob moves on `toggled`
        try:
            self.switch.setChecked(on)
        finally:
            self._showing = False
        self.say(*direct_says(state, on))
