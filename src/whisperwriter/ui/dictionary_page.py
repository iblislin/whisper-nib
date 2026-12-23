# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The 「詞庫」 page (#224): the personal dictionary to see, search and change, and the words worth
adding to the recogniser's vocabulary (the hotwords setting).

- Everything that touches a file or loads the tokenizer runs on one worker thread
  (`DictionaryPage._work`); the page shows the last answer until the next one is in. Showing the
  page asks for a new one.
- The table is one fomantic-qt table of painted text cells, at most ROWS at a time: 「顯示更多」 adds
  the next ones, and the search narrows them.
- A row is chosen with a click or the arrow keys, and the buttons over the table act on it. They
  are never grey: with nothing chosen, or for a word they cannot take away, they say what to do.
- An accepted suggestion edits the hotwords in the settings form like any edit: 套用 stores it.
"""
import logging
import time
from collections import namedtuple
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from whisperwriter import personal_dictionary as pd
from whisperwriter import prompt_budget
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.ui import theme
from whisperwriter.ui.stylesheet import ROLE
from whisperwriter.ui.widgets.buttons import Button, ButtonGroup, Buttons, app_icon
from whisperwriter.ui.widgets.flow_layout import FlowLayout
from whisperwriter.ui.widgets.header import DividingHeader
from whisperwriter.ui.widgets.inputs import TextInput
from whisperwriter.ui.widgets.message import Message
from whisperwriter.ui.widgets.table import Table
from whisperwriter.ui.widgets.worker_relay import WorkerRelay

log = logging.getLogger('dictionary_page')

HOTWORDS = 'model_options.common.hotwords'
ROWS = 20                   # table rows at first, and added by each 「顯示更多」
SUGGESTED = 8               # suggestions shown at a time; the next move up as words are accepted
WORD_EM = 9.0               # a wider word is cut in the table, whole in the tooltip

C = 'dictionary_page'
INTRO = QT_TRANSLATE_NOOP(
    'dictionary_page', 'The words you use, collected from your hotwords, your corrections and the '
                       'transcript lines you edited. They stay on this computer.')
ALL_WORDS = QT_TRANSLATE_NOOP('dictionary_page', 'All words')
SEARCH = QT_TRANSLATE_NOOP('dictionary_page', 'Search')
NEW_WORD = QT_TRANSLATE_NOOP('dictionary_page', 'New word')
ADD = QT_TRANSLATE_NOOP('dictionary_page', 'Add')
WORDS = QT_TRANSLATE_NOOP('dictionary_page', 'In use ({count})')
BLOCKED = QT_TRANSLATE_NOOP('dictionary_page', 'Blocked ({count})')
BLOCK = QT_TRANSLATE_NOOP('dictionary_page', 'Block')
BLOCK_TIP = QT_TRANSLATE_NOOP(
    'dictionary_page', 'Never offer this word again, however often you use it.')
UNBLOCK = QT_TRANSLATE_NOOP('dictionary_page', 'Unblock')
UNBLOCK_TIP = QT_TRANSLATE_NOOP('dictionary_page', 'Let this word be offered again.')
REMOVE = QT_TRANSLATE_NOOP('dictionary_page', 'Remove')
REMOVE_TIP = QT_TRANSLATE_NOOP(
    'dictionary_page', 'Forget this word. It comes back when you use it often again or correct '
                       'something to it.')
UNDO = QT_TRANSLATE_NOOP('dictionary_page', 'Undo')
OPEN_SETTING = QT_TRANSLATE_NOOP('dictionary_page', 'Open the hotwords')
MORE = QT_TRANSLATE_NOOP('dictionary_page', 'Show more ({count} left)')

HEADERS = (QT_TRANSLATE_NOOP('dictionary_page', 'Word'), QT_TRANSLATE_NOOP('dictionary_page', 'From'),
           QT_TRANSLATE_NOOP('dictionary_page', 'Used'),
           QT_TRANSLATE_NOOP('dictionary_page', 'Last used'))
ORIGINS = {pd.USER: QT_TRANSLATE_NOOP('dictionary_page', 'added by you'),
           pd.SETTINGS: QT_TRANSLATE_NOOP('dictionary_page', 'hotwords'),
           pd.CORRECTION: QT_TRANSLATE_NOOP('dictionary_page', 'corrections ({count})'),
           pd.TEXT: QT_TRANSLATE_NOOP('dictionary_page', 'frequent')}
BETWEEN = QT_TRANSLATE_NOOP('dictionary_page', ', ')

EMPTY = QT_TRANSLATE_NOOP(
    'dictionary_page', 'No words yet. They appear here as you correct dictations; you can also '
                       'add one yourself.')
NONE_BLOCKED = QT_TRANSLATE_NOOP('dictionary_page', 'No word is blocked.')
NOT_FOUND = QT_TRANSLATE_NOOP('dictionary_page', 'No word matches “{text}”.')
READING = QT_TRANSLATE_NOOP('dictionary_page', 'Reading the dictionary…')

ADDED = QT_TRANSLATE_NOOP('dictionary_page', '“{word}” was added.')
ALREADY = QT_TRANSLATE_NOOP('dictionary_page', '“{word}” is already in the dictionary.')
IS_BLOCKED = QT_TRANSLATE_NOOP(
    'dictionary_page', '“{word}” is blocked. Unblock it to use it again.')
WAS_REMOVED = QT_TRANSLATE_NOOP('dictionary_page', '“{word}” was removed.')
WAS_BLOCKED = QT_TRANSLATE_NOOP(
    'dictionary_page', '“{word}” is blocked and will not be offered any more.')
WAS_UNBLOCKED = QT_TRANSLATE_NOOP('dictionary_page', '“{word}” is no longer blocked.')
CHOOSE_FIRST = QT_TRANSLATE_NOOP('dictionary_page', 'Choose a word in the table first.')
TYPE_FIRST = QT_TRANSLATE_NOOP('dictionary_page', 'Type the word to add first.')
FROM_SETTING = QT_TRANSLATE_NOOP(
    'dictionary_page', '“{word}” is one of your hotwords, so it stays here as long as it is in that '
                       'setting. Take it out there, or block it here.')
PROBLEMS = {
    'newer': QT_TRANSLATE_NOOP(
        'dictionary_page', 'The words you added, removed or blocked were saved by a newer version of '
                           'WhisperNib. This version can neither read nor change them; update it to '
                           'use them.'),
    'busy': QT_TRANSLATE_NOOP(
        'dictionary_page', 'Another WhisperNib is changing the dictionary. Nothing was saved; try '
                           'again.'),
    'io': QT_TRANSLATE_NOOP(
        'dictionary_page', 'The dictionary file could not be read or written. Nothing was saved.'),
}

SUGGESTIONS = QT_TRANSLATE_NOOP('dictionary_page', 'Suggested hotwords')
SUGGESTIONS_INTRO = QT_TRANSLATE_NOOP(
    'dictionary_page', 'You corrected dictations to these words, and they are not in your hotwords. '
                       'With them there, the model is more likely to get them right. Hotwords take '
                       '{used} of {cap} tokens now; all of these fit.')
NO_SUGGESTIONS = QT_TRANSLATE_NOOP(
    'dictionary_page', 'Nothing to suggest now. Words appear here once you have corrected '
                       'dictations to them more than once.')
NO_ROOM = QT_TRANSLATE_NOOP(
    'dictionary_page', 'Your hotwords take {used} of {cap} tokens, so no more words fit. Take out '
                       'some you no longer need to see suggestions here.')
CANNOT_COUNT = QT_TRANSLATE_NOOP(
    'dictionary_page', 'No suggestions: their length cannot be counted. {reason}')
NOT_SENT = QT_TRANSLATE_NOOP(
    'dictionary_page', 'No suggestions: api.openai.com does not take hotwords.')
ACCEPT_TIP = QT_TRANSLATE_NOOP('dictionary_page', 'Add “{word}” to the hotwords')
ACCEPTED = QT_TRANSLATE_NOOP(
    'dictionary_page', '“{word}” is now in the hotwords. Press Apply to save it.')


def tr(text):
    return translate(C, text)


Answer = namedtuple('Answer', 'number entries problem suggestions reason done failed')
# One pass of the worker. suggestions: pd.Suggestions, or None with a `reason`: UNSENT, or the source
# text of why the tokens cannot be counted. done: the Change it made, with the earlier Hand;
# failed: why it could not make it.
UNSENT = 'unsent'

Change = namedtuple('Change', 'what word before')
# what: 'add', 'block', 'remove', 'restore' or 'undo' (before: the Hand to put back)

DONE_TEXTS = {'add': ADDED, 'remove': WAS_REMOVED, 'block': WAS_BLOCKED, 'restore': WAS_UNBLOCKED}


class Hotwords:
    """The hotwords in the settings form of `window` (a SettingsWindow), as the page needs them."""

    def __init__(self, window):
        self._window = window

    def words(self):
        """The words the form shows now, applied or not."""
        return tuple(self._window.shown_value(HOTWORDS) or ())

    def context(self):
        """{'sent', 'model_dir', 'model_name'}: whether the model gets them, and its tokenizer."""
        snapshot = self._window.token_budget.snapshot()
        return {'sent': HOTWORDS not in snapshot['unsent'], 'model_dir': snapshot['model_dir'],
                'model_name': snapshot['model_name']}

    def accept(self, word):
        self._window.settings[HOTWORDS].widget.add_row((word,))

    def open(self):
        window, field = self._window, self._window.settings[HOTWORDS].field
        for index in range(window.tabs.count()):
            area = window.tabs.widget(index)
            if area.isAncestorOf(field):
                window.tabs.setCurrentIndex(index)
                area.ensureWidgetVisible(field)
                return


def _text(text=''):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    label.setProperty(ROLE, 'count')
    return label


class DictionaryPage(QWidget):
    """`dictionary`: a personal_dictionary.PersonalDictionary, or a callable that gives it (called on
    the first show); `hotwords`: a `Hotwords`."""

    def __init__(self, dictionary, hotwords, parent=None):
        super().__init__(parent)
        self._dictionary, self._hotwords = dictionary, hotwords
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='dictionary')
        executor = self._executor
        self.destroyed.connect(lambda *_: executor.shutdown(wait=False))
        self._relay = WorkerRelay()         # no parent; the worker holds it, never the page
        self._relay.ready.connect(self._apply)
        self._asked = 0             # the number of the newest request
        self.answer = None          # the last Answer
        self._rows = []             # the Entries in the table
        self._cells_shown = None
        self._limit = ROWS
        self._key = None           # the chosen word
        self._undo = None           # the Change behind 「復原」

        base = max(1, self.fontInfo().pixelSize())
        gap = theme.px(theme.ACTION_GAP_EM, base)
        layout = QVBoxLayout(self)
        layout.setSpacing(theme.px(theme.FIELD_MARGIN_EM, base))
        layout.addWidget(_text(tr(INTRO)))
        self._build_suggestions(layout, gap)
        layout.addWidget(DividingHeader(tr(ALL_WORDS)))

        self.search = TextInput(placeholder=tr(SEARCH))
        self.search.setObjectName('dictionary_search')
        self.search.set_label_icon(app_icon('magnifying-glass'))
        self.search.field.setAccessibleName(tr(SEARCH))
        self.search.textChanged.connect(self._filter_changed)
        layout.addWidget(self.search)

        adding = QHBoxLayout()
        adding.setSpacing(gap)
        self.new_word = TextInput(placeholder=tr(NEW_WORD))
        self.new_word.setObjectName('dictionary_new_word')
        self.new_word.field.setMaxLength(100)
        self.new_word.field.setAccessibleName(tr(NEW_WORD))
        self.new_word.returnPressed.connect(self.add)
        self.add_button = Button(tr(ADD), 'primary', icon='plus')
        self.add_button.setObjectName('dictionary_add_button')
        self.add_button.clicked.connect(self.add)
        adding.addWidget(self.new_word, 1)
        adding.addWidget(self.add_button)
        layout.addLayout(adding)

        bar = FlowLayout(spacing=gap)
        self.view = ButtonGroup([('words', tr(WORDS).format(count=0)),
                                 ('blocked', tr(BLOCKED).format(count=0))])
        self.view.setObjectName('dictionary_view')
        self.view.valueChanged.connect(self._filter_changed)
        bar.addWidget(self.view)
        self.actions = Buttons()
        self.block_button = self.actions.add_button(Button(tr(BLOCK), icon='prohibit'))
        self.block_button.setObjectName('dictionary_block_button')
        self.block_button.setToolTip(tr(BLOCK_TIP))
        # Bound methods, no lambda over `self`: that would keep a dropped page alive
        self.block_button.clicked.connect(self._block)
        self.unblock_button = self.actions.add_button(Button(tr(UNBLOCK), icon='check'))
        self.unblock_button.setObjectName('dictionary_unblock_button')
        self.unblock_button.setToolTip(tr(UNBLOCK_TIP))
        self.unblock_button.clicked.connect(self._unblock)
        self.remove_button = self.actions.add_button(Button(tr(REMOVE), 'red', icon='trash'))
        self.remove_button.setObjectName('dictionary_remove_button')
        self.remove_button.setToolTip(tr(REMOVE_TIP))
        self.remove_button.clicked.connect(self._remove)
        bar.addWidget(self.actions)
        layout.addLayout(bar)

        self.message = Message(variant='info')
        self.message.setObjectName('dictionary_message')
        self.undo_button = self.message.add_action(Button(tr(UNDO), icon='arrow-counter-clockwise'))
        self.undo_button.setObjectName('dictionary_undo_button')
        self.undo_button.clicked.connect(self.undo)
        self.open_button = self.message.add_action(Button(tr(OPEN_SETTING)))
        self.open_button.setObjectName('dictionary_open_setting_button')
        self.open_button.clicked.connect(self._hotwords.open)
        self.message.hide()
        layout.addWidget(self.message)

        self.empty = _text(tr(READING))
        self.empty.setObjectName('dictionary_empty')
        layout.addWidget(self.empty)
        # The word on one line (`_cells` cuts a wide one): in a narrow window the origins wrap
        self.table = Table([tr(h) for h in HEADERS], collapsing=(0, 2, 3))
        self.table.setObjectName('dictionary_table')
        self.table.setAccessibleName(tr(HEADERS[0]))
        self.table.enable_row_activation()
        self.table.rowActivated.connect(self._choose)
        self.table.hide()
        layout.addWidget(self.table)
        more = QHBoxLayout()
        self.more_button = Button('')
        self.more_button.setObjectName('dictionary_more_button')
        self.more_button.clicked.connect(self._show_more)
        self.more_button.hide()
        more.addWidget(self.more_button)
        more.addStretch(1)
        layout.addLayout(more)

        layout.addStretch(1)
        self._show_actions()

    def _build_suggestions(self, layout, gap):
        """Over the table: under it they would be out of sight."""
        layout.addWidget(DividingHeader(tr(SUGGESTIONS)))
        self.suggestions_note = _text()
        self.suggestions_note.setObjectName('dictionary_suggestions_note')
        layout.addWidget(self.suggestions_note)
        words = FlowLayout(spacing=gap)
        self.suggestion_buttons = []        # built once, filled by `_show_suggestions`
        for index in range(SUGGESTED):
            button = Button('', icon='plus')
            button.setObjectName(f'dictionary_suggestion_{index}')
            button.clicked.connect(self._accept)
            words.addWidget(button)
            button.hide()
            self.suggestion_buttons.append(button)
        layout.addLayout(words)
        self.accepted = Message(variant='positive')
        self.accepted.setObjectName('dictionary_accepted')
        opener = self.accepted.add_action(Button(tr(OPEN_SETTING)))
        opener.clicked.connect(self._hotwords.open)
        self.accepted.hide()
        layout.addWidget(self.accepted)

    # -- asking the worker ------------------------------------------------------------------------
    def set_dictionary(self, dictionary):
        """Show another dictionary from the next `refresh` on (the page-switch probe and the tests)."""
        self._dictionary = dictionary

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def refresh(self, change=None):
        """Make `change` if one is given, then read the dictionary and the suggestions again."""
        if callable(self._dictionary):
            self._dictionary = self._dictionary()
        self._asked += 1
        try:
            self._executor.submit(self._work, self._asked, self._dictionary, change,
                                  self._hotwords.words(), self._hotwords.context(), self._relay)
        except RuntimeError:        # shut down with the page
            pass

    @staticmethod
    def _work(number, dictionary, change, hotwords, context, relay):
        """On the worker thread; static, so that it holds no widget (#131)."""
        done = failed = None
        try:
            if change is not None:
                try:
                    if change.what == 'undo':
                        dictionary.undo(change.word, change.before)
                    else:
                        done = Change(change.what, change.word,
                                      getattr(dictionary, change.what)(change.word))
                except pd.HandFileError as error:
                    failed = error.reason
            entries = dictionary.entries()
            suggestions, reason = None, ''
            if not context['sent']:
                reason = UNSENT
            else:
                try:
                    tokenizer = prompt_budget.tokenizer_for(context['model_dir'],
                                                            context['model_name'])
                    suggestions = pd.suggest_vocabulary(
                        entries, hotwords, lambda text: prompt_budget.count_tokens(text, tokenizer),
                        prompt_budget.PROMPT_CAP)
                except prompt_budget.TokenizerUnavailable as problem:
                    reason = problem.reason
            relay.deliver(Answer(number, entries, dictionary.problem, suggestions, reason, done,
                                 failed))
        except Exception as error:
            # The type only: the text of an error could hold a word of the user
            log.error('the dictionary could not be read: %s', type(error).__name__)
            relay.deliver(Answer(number, (), 'io', None, '', None, failed))

    def _apply(self, answer):
        # An older answer than the newest request is shown too: its change was made
        self.answer = answer
        if answer.failed:
            self._say(tr(PROBLEMS[answer.failed]), 'warning')
        elif answer.done is not None:
            self._undo = answer.done
            self._say(tr(DONE_TEXTS[answer.done.what]).format(word=answer.done.word), 'positive',
                      undo=True)
        elif answer.problem:
            self._say(tr(PROBLEMS[answer.problem]), 'warning')
        self._show_table()
        self._show_suggestions()

    # -- the message --------------------------------------------------------------------------------
    def _say(self, text, variant='info', undo=False, setting=False):
        self.message.set_variant(variant)
        self.message.setText(text)
        self.undo_button.setVisible(undo)
        self.open_button.setVisible(setting)
        self.message.actions_widget.setVisible(undo or setting)
        self.message.show()

    # -- the table ----------------------------------------------------------------------------------
    def _filter_changed(self, *_):
        self._limit = ROWS
        self._show_actions()
        self._show_table()

    def _show_more(self):
        self._limit += ROWS
        self._show_table()

    def _show_actions(self):
        blocked = self.view.value() == 'blocked'
        self.actions.set_visible(self.block_button, not blocked)
        self.actions.set_visible(self.remove_button, not blocked)
        self.actions.set_visible(self.unblock_button, blocked)

    def _show_table(self):
        if self.answer is None:
            return
        entries = self.answer.entries
        words = [e for e in entries if not e.blocked]
        blocked = [e for e in entries if e.blocked]
        for button, text, count in zip(self.view.buttons, (WORDS, BLOCKED), (words, blocked)):
            button.setText(tr(text).format(count=f'{len(count):,}'))
        in_view = blocked if self.view.value() == 'blocked' else words
        wanted = pd.key_of(self.search.text())
        found = [e for e in in_view if wanted in pd.key_of(e.text)]
        self._rows = found[:self._limit]
        cells = [self._cells(e) for e in self._rows]
        if cells != self._cells_shown:      # a visit that brings nothing new lays out nothing
            self._cells_shown = cells
            self.table.set_rows(cells)
            for row, entry in enumerate(self._rows):
                if entry.text != cells[row][0]:
                    self.table.set_tooltip(row, 0, entry.text)
        chosen = next((i for i, e in enumerate(self._rows) if pd.key_of(e.text) == self._key), None)
        if chosen is None:
            self._key = None
        self.table.set_active_row(chosen)
        self.table.setVisible(bool(self._rows))
        self.empty.setVisible(not self._rows)
        if in_view:
            self.empty.setText(tr(NOT_FOUND).format(text=self.search.text().strip()))
        else:
            self.empty.setText(tr(NONE_BLOCKED if self.view.value() == 'blocked' else EMPTY))
        left = len(found) - len(self._rows)
        self.more_button.setVisible(left > 0)
        self.more_button.setText(tr(MORE).format(count=f'{left:,}'))

    def _cells(self, entry):
        word = self.table.fontMetrics().elidedText(
            entry.text, Qt.ElideRight, theme.px(WORD_EM, max(1, self.fontInfo().pixelSize())))
        when = time.strftime('%Y-%m-%d', time.localtime(entry.last_use)) if entry.last_use else ''
        origins = tr(BETWEEN).join(tr(ORIGINS[o]).format(count=f'{entry.corrections:,}')
                                   for o in entry.origins)
        return word, origins, f'{entry.uses:,}', when

    def _choose(self, row):
        self._key = pd.key_of(self._rows[row].text)
        self.table.set_active_row(row)

    def chosen(self):
        """The Entry of the highlighted row, or None."""
        return next((e for e in self._rows if pd.key_of(e.text) == self._key), None)

    # -- the user's changes ---------------------------------------------------------------------------
    def _block(self):
        self._change_chosen('block')

    def _unblock(self):
        self._change_chosen('restore')

    def _remove(self):
        self._change_chosen('remove')

    def _change_chosen(self, what):
        entry = self.chosen()
        if entry is None:
            self._say(tr(CHOOSE_FIRST))
        elif what == 'remove' and pd.SETTINGS in entry.origins:
            self._say(tr(FROM_SETTING).format(word=entry.text), setting=True)
        else:
            self.refresh(Change(what, entry.text, None))

    def add(self):
        word = ' '.join(self.new_word.text().split())
        if not word:
            self._say(tr(TYPE_FIRST))
            self.new_word.field.setFocus()
            return
        entries = self.answer.entries if self.answer is not None else ()
        known = next((e for e in entries if pd.key_of(e.text) == pd.key_of(word)), None)
        if known is not None and known.blocked:
            self._say(tr(IS_BLOCKED).format(word=known.text))
        elif known is not None and known.text == word:
            self._say(tr(ALREADY).format(word=word))
        else:                       # a new word, or a new spelling of a known one
            self.refresh(Change('add', word, None))
            self.new_word.setText('')

    def undo(self):
        change, self._undo = self._undo, None
        if change is not None:
            self.message.hide()
            self.refresh(Change('undo', change.word, change.before))

    # -- suggestions ------------------------------------------------------------------------------------
    def _show_suggestions(self):
        answer = self.answer
        have = {pd.key_of(w) for w in self._hotwords.words()}   # accepted since the answer was made
        entries = [e for e in answer.suggestions.entries if pd.key_of(e.text) not in have] \
            if answer.suggestions is not None else []
        if answer.suggestions is None:
            note = ''
            if answer.reason == UNSENT:
                note = tr(NOT_SENT)
            elif answer.reason:
                note = tr(CANNOT_COUNT).format(reason=translate('prompt_budget', answer.reason))
        elif entries:
            note = tr(SUGGESTIONS_INTRO)
        elif answer.suggestions.tokens >= answer.suggestions.cap:
            note = tr(NO_ROOM)
        else:
            note = tr(NO_SUGGESTIONS)
        if answer.suggestions is not None:
            note = note.format(used=answer.suggestions.tokens, cap=answer.suggestions.cap)
        self.suggestions_note.setText(note)
        for index, button in enumerate(self.suggestion_buttons):
            word = entries[index].text if index < len(entries) else ''
            button.setText(word)
            if word:
                button.setToolTip(tr(ACCEPT_TIP).format(word=word))
                button.setAccessibleName(tr(ACCEPT_TIP).format(word=word))
            button.setVisible(bool(word))

    def _accept(self):
        word = self.sender().text()
        self._hotwords.accept(word)
        self.accepted.setText(tr(ACCEPTED).format(word=word))
        self.accepted.show()
        self.refresh()
