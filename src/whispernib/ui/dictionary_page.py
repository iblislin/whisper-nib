# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The 「詞庫」 page (#224; docs/personal-dictionary-design.md): everything about words in one place.

- Tab 「我的詞」: the personal dictionary. Every word serves the candidates of the correction box; the ones
  whose switch 「提示模型」 is on are the hotwords, `model_options.common.hotwords`. A bar shows how much
  of the model's limit they use.
- Tab 「固定替換」: `post_processing.replacements`.
- A strip under both, always in view: the chosen word with its actions, or what was just done with
  「復原」, or why something was not done.

Every change is stored at once (word_lists.py for the two settings, personal_dictionary.HandFile for
the rest); this page has no 套用. Unsaved edits on the settings pages are not touched.

Threads: the dictionary's files are read and changed, and the tokenizer is loaded, on one worker
(`DictionaryPage._work`); the configuration is used on the GUI thread, as everywhere. A change of both
does the configuration first and puts it back when the dictionary's file could not be changed
(`_keep_failed` for a word that was only switched off).

No button is grey: with nothing to act on, or for a list a profile sets, it says why. The one exception
is the 「加入」 of the box that searches and adds (#481): off with nothing to add, its tooltip and the strip
say why. The long explanations are tooltips; a switch carries its column's text for the keyboard and a screen reader.

A word that sounds like a very common one (#570, same_sound.py) is told to the model all the same: the strip
says so once, and the word's row keeps a small sign while the model is told it.
"""
import functools
import logging
import os
import time
from collections import Counter, namedtuple
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QEvent, QPoint, QSize, Qt, Signal
from PySide6.QtGui import QAccessible, QAccessibleAnnouncementEvent, QAction, QContextMenuEvent, QPainter
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QMenu, QScrollArea, QStackedWidget, QVBoxLayout, QWidget,
)

from whispernib import app_paths
from whispernib import bopomofo_taught
from whispernib import config_models
from whispernib import icons
from whispernib import input_method_words
from whispernib import personal_dictionary as pd
from whispernib import prompt_budget
from whispernib import same_sound
from whispernib import server_details
from whispernib import word_lists
from whispernib.i18n import QT_TRANSLATE_NOOP, translate
from whispernib.lock_rests import beside_a_window
from whispernib.ui import motion, theme, tokens
from whispernib.ui import bopomofo_block
from whispernib.ui.settings_widgets import make_list_editor, validate_comma_item
from whispernib.ui.stylesheet import ROLE
from whispernib.ui.widgets.buttons import Button, ButtonGroup, app_icon
from whispernib.ui.widgets.colour import qcolor
from whispernib.ui.widgets.field_row import FieldRow
from whispernib.ui.widgets.flow_layout import FlowLayout
from whispernib.ui.widgets.inputs import TextInput
from whispernib.ui.widgets.left_click_menu import left_click_only
from whispernib.ui.widgets.message import Message
from whispernib.ui.widgets.switch_row import SwitchRow
from whispernib.ui.widgets.tab_menu import TabMenu
from whispernib.ui.widgets.table import Table
from whispernib.ui.widgets.toggle import Toggle, toggle_ink_margins
from whispernib.ui.widgets.usage_bar import UsageBar
from whispernib.ui.widgets.worker_relay import WorkerRelay
from whispernib.utils import (
    ConfigManager, ConfigReadOnlyError, ConfigUnreadableError, ProfileListError)

log = logging.getLogger('dictionary_page')

TABS = ('words', 'rules')   # `ui(edited_in=...)` of the two settings
ROWS = 20                   # table rows at first, and added by each 「顯示更多」
SWITCHES_AT_ONCE = 5        # made in one piece of `show_early`
SUGGESTED = 8               # suggestions shown at a time; the next move up as words are accepted
NARROW_EM = 40.0            # a page less wide than this shows one row of them, until 「更多」 there
SWAPS = 2                  # words offered to switch off when one does not fit
WORD_EM = 9.0               # a wider word is cut in the table, whole in the tooltip
MIN_LIST_EM = 10.0          # the least height of the part that scrolls
COUNTS_KEPT = 8192          # lengths of word lists kept; more than the dictionary's candidates (2000)

C = 'dictionary_page'
MY_WORDS = QT_TRANSLATE_NOOP('dictionary_page', 'My words')
RULES = QT_TRANSLATE_NOOP('dictionary_page', 'Replacements')

USAGE = QT_TRANSLATE_NOOP('dictionary_page', 'Told to the model: {used} / {cap} tokens')
USAGE_LITTLE = QT_TRANSLATE_NOOP(
    'dictionary_page', 'Told to the model: {used} / {cap} tokens, nearly full: {left} left')
USAGE_FULL = QT_TRANSLATE_NOOP(
    'dictionary_page', 'Told to the model: {used} / {cap} tokens, full: switch off a few words you '
                       'seldom use')
USAGE_OVER = QT_TRANSLATE_NOOP(
    'dictionary_page', 'Told to the model: {used} / {cap} tokens, {over} too many: the model does not '
                       'get all of them. Switch off a few words')
USAGE_UNKNOWN = QT_TRANSLATE_NOOP(
    'dictionary_page', 'How much room the words take cannot be counted. {reason}')
USAGE_UNSENT = QT_TRANSLATE_NOOP(
    'dictionary_page', 'The model in use takes no such words, so none are told to it now')
USAGE_TIP = QT_TRANSLATE_NOOP(
    'dictionary_page', 'The model takes at most {cap} tokens of words. A Chinese character is about 1 '
                       'or 2 tokens, an English word about 1 to 4.')
# The same for a model that counts characters (#383), in the order of USAGES.
USAGE_CHARACTERS = QT_TRANSLATE_NOOP('dictionary_page', 'Told to the model: {used} / {cap} characters')
USAGE_CHARACTERS_LITTLE = QT_TRANSLATE_NOOP(
    'dictionary_page', 'Told to the model: {used} / {cap} characters, nearly full: {left} left')
USAGE_CHARACTERS_FULL = QT_TRANSLATE_NOOP(
    'dictionary_page', 'Told to the model: {used} / {cap} characters, full: switch off a few words you '
                       'seldom use')
USAGE_CHARACTERS_OVER = QT_TRANSLATE_NOOP(
    'dictionary_page', 'Told to the model: {used} / {cap} characters, {over} too many: the model does '
                       'not get all of them. Switch off a few words')
USAGE_CHARACTERS_TIP = QT_TRANSLATE_NOOP(
    'dictionary_page', 'The model takes at most {cap} characters of words, the marks between them '
                       'included.')
Usages = namedtuple('Usages', 'some little full over tip')
USAGES = {False: Usages(USAGE, USAGE_LITTLE, USAGE_FULL, USAGE_OVER, USAGE_TIP),
          True: Usages(USAGE_CHARACTERS, USAGE_CHARACTERS_LITTLE, USAGE_CHARACTERS_FULL,
                       USAGE_CHARACTERS_OVER, USAGE_CHARACTERS_TIP)}
SCOPE = QT_TRANSLATE_NOOP('dictionary_page', 'Only for the model in use')
SCOPE_TIP = QT_TRANSLATE_NOOP(
    'dictionary_page', 'On: this model has a list of its own of the words it is told, and the other '
                       'models keep theirs. Off: it uses the same list as the others.')
NO_MODEL = QT_TRANSLATE_NOOP(
    'dictionary_page', 'There is no model in use, so there is no list for it alone.')
SCOPE_ON = QT_TRANSLATE_NOOP('dictionary_page', 'This model has its own list now.')
SCOPE_OFF = QT_TRANSLATE_NOOP('dictionary_page', 'This model uses the list of all models again.')

# The words of Chewing (#439): why there are none. The words at the end of the row are bopomofo_block's.
CHEWING = {
    'read': QT_TRANSLATE_NOOP('dictionary_page', "Chewing's dictionary has no words that can be offered yet."),
    'none': QT_TRANSLATE_NOOP('dictionary_page', 'There is no dictionary of Chewing on this computer.'),
    'unknown': QT_TRANSLATE_NOOP(
        'dictionary_page', 'This version of Chewing keeps its words in a form that WhisperNib does not know.'),
    'unreadable': QT_TRANSLATE_NOOP('dictionary_page', "Chewing's dictionary could not be read just now."),
}
PROFILE_SWITCH = QT_TRANSLATE_NOOP(
    'dictionary_page', 'The profile “{profile}” sets this, so it cannot be changed here. Change it in the '
                       'profile’s file, or stop using the profile.')

SUGGESTIONS = QT_TRANSLATE_NOOP('dictionary_page', 'Suggested for the model')
SUGGESTIONS_TIP = QT_TRANSLATE_NOOP(
    'dictionary_page', 'You corrected dictations to these words more than once. One click tells the '
                       'model.')
MORE_WORDS = QT_TRANSLATE_NOOP('dictionary_page', 'More ({count})')

# One box searches and adds (#481).
SEARCH_OR_ADD = QT_TRANSLATE_NOOP('dictionary_page', 'Search or add a word')
ADD = QT_TRANSLATE_NOOP('dictionary_page', 'Add')
ADD_TIP = QT_TRANSLATE_NOOP('dictionary_page', 'Add “{word}” to the dictionary.')
FOUND = QT_TRANSLATE_NOOP('dictionary_page', 'Words found: {count}')
SHOW_ALL = QT_TRANSLATE_NOOP('dictionary_page', 'Show all words')
RESPELL = QT_TRANSLATE_NOOP('dictionary_page', 'Change to “{word}”')
ALL = QT_TRANSLATE_NOOP('dictionary_page', 'All ({count})')
TOLD = QT_TRANSLATE_NOOP('dictionary_page', 'Model ({count})')
EXCLUDED = QT_TRANSLATE_NOOP('dictionary_page', 'Excluded ({count})')
MORE = QT_TRANSLATE_NOOP('dictionary_page', 'Show more ({count} left)')

HEADERS = (QT_TRANSLATE_NOOP('dictionary_page', 'Model'), QT_TRANSLATE_NOOP('dictionary_page', 'Word'),
           QT_TRANSLATE_NOOP('dictionary_page', 'From'), QT_TRANSLATE_NOOP('dictionary_page', 'Used'),
           QT_TRANSLATE_NOOP('dictionary_page', 'Last used'))
COLLAPSING = (0, 1, 3, 4)
MODEL_TIP = QT_TRANSLATE_NOOP(
    'dictionary_page', 'A word that is on is told to the model before it listens, so it gets the word '
                       'right more often. A word that is off only serves the candidates when you '
                       'correct.')
FROM_TIP = QT_TRANSLATE_NOOP(
    'dictionary_page', 'Where the word comes from.\n\n• corrections: you changed something else to it, '
                       'this many times\n• frequent: it is in at least three texts you confirmed\n'
                       '• added by you: here, or in the settings')
USED_TIP = QT_TRANSLATE_NOOP('dictionary_page', 'In how many texts you confirmed the word is.')
ORIGINS = {pd.USER: QT_TRANSLATE_NOOP('dictionary_page', 'added by you'),
           pd.CORRECTION: QT_TRANSLATE_NOOP('dictionary_page', 'corrections ({count})'),
           pd.TEXT: QT_TRANSLATE_NOOP('dictionary_page', 'frequent')}
BETWEEN = QT_TRANSLATE_NOOP('dictionary_page', ', ')

EMPTY = QT_TRANSLATE_NOOP(
    'dictionary_page', 'No words yet. They appear here as you correct dictations; you can also '
                       'add one yourself.')
NONE_TOLD = QT_TRANSLATE_NOOP(
    'dictionary_page', 'The model is told no words. Switch some on in the list of all words.')
NONE_EXCLUDED = QT_TRANSLATE_NOOP('dictionary_page', 'No word is excluded.')
NOT_FOUND = QT_TRANSLATE_NOOP('dictionary_page', 'No word matches “{text}”. Press “Add” to add it.')
READING = QT_TRANSLATE_NOOP('dictionary_page', 'Reading the dictionary…')

TELL = QT_TRANSLATE_NOOP('dictionary_page', 'Tell the model')
TELL_NO_MORE = QT_TRANSLATE_NOOP('dictionary_page', 'Stop telling the model')
EXCLUDE = QT_TRANSLATE_NOOP('dictionary_page', 'Exclude')
EXCLUDE_TIP = QT_TRANSLATE_NOOP(
    'dictionary_page', 'Take it out of the dictionary; it does not come back by itself. The model can '
                       'still write this word.')
INCLUDE = QT_TRANSLATE_NOOP('dictionary_page', 'Include again')
INCLUDE_TIP = QT_TRANSLATE_NOOP('dictionary_page', 'Put it back into the dictionary.')
UNDO = QT_TRANSLATE_NOOP('dictionary_page', 'Undo')

CHOOSE = QT_TRANSLATE_NOOP('dictionary_page', 'Choose a word in the table to exclude it.')
CHOOSE_EXCLUDED = QT_TRANSLATE_NOOP('dictionary_page',
                                    'Choose a word in the table to include it again.')
CHOSEN = QT_TRANSLATE_NOOP('dictionary_page', '“{word}” is chosen')
ADDED = QT_TRANSLATE_NOOP(
    'dictionary_page', '“{word}” was added. Its switch tells the model about it.')
ALREADY = QT_TRANSLATE_NOOP('dictionary_page', '“{word}” is already in the list.')
ALREADY_SPELLED = QT_TRANSLATE_NOOP(
    'dictionary_page', '“{word}” is already in the list, spelled “{known}”.')
ALREADY_ELSEWHERE = QT_TRANSLATE_NOOP(
    'dictionary_page', '“{word}” is already in the list, but not in this view.')
IS_EXCLUDED = QT_TRANSLATE_NOOP('dictionary_page', '“{word}” is excluded.')
WAS_EXCLUDED = QT_TRANSLATE_NOOP('dictionary_page', '“{word}” is no longer in the dictionary.')
WAS_EXCLUDED_TOLD = QT_TRANSLATE_NOOP(
    'dictionary_page', '“{word}” is no longer in the dictionary, and the model is no longer told.')
WAS_INCLUDED = QT_TRANSLATE_NOOP('dictionary_page', '“{word}” is in the dictionary again.')
TOLD_ONLY_MODEL = QT_TRANSLATE_NOOP(
    'dictionary_page', 'The model is told “{word}” now, but the dictionary could not include it '
                       'again.')
SPELLED = QT_TRANSLATE_NOOP(
    'dictionary_page', 'The spelling is now “{word}”, also in what the model is told.')
SPELLED_ONLY_MODEL = QT_TRANSLATE_NOOP(
    'dictionary_page', 'The model is told “{word}” now, but the dictionary could not be changed to '
                       'this spelling.')
NOW_TOLD = QT_TRANSLATE_NOOP('dictionary_page', 'The model is told “{word}” now.')
NOT_TOLD = QT_TRANSLATE_NOOP('dictionary_page', 'The model is no longer told “{word}”.')
SWAPPED = QT_TRANSLATE_NOOP('dictionary_page', 'The model is told “{word}” now, and no longer “{old}”.')
TWIN = QT_TRANSLATE_NOOP(
    'dictionary_page', '“{word}” sounds the same as the common “{twin}”, so the wrong one may be written.')
THEN = QT_TRANSLATE_NOOP('dictionary_page', '{first} {second}')     # two sentences in one line
UNDONE = QT_TRANSLATE_NOOP('dictionary_page', 'Undone.')
TYPE_FIRST = QT_TRANSLATE_NOOP('dictionary_page', 'Type the word to add first.')
NO_ROOM = QT_TRANSLATE_NOOP('dictionary_page', 'No room for “{word}”. Switch off a word you seldom use:')
NO_ROOM_AT_ALL = QT_TRANSLATE_NOOP(
    'dictionary_page', 'No room for “{word}”. Switch off a few other words first.')
NOT_KEPT = QT_TRANSLATE_NOOP(
    'dictionary_page', 'The model is no longer told “{word}”, and it is not in the dictionary. Add it '
                       'again to keep it.')
RULES_IDLE = QT_TRANSLATE_NOOP('dictionary_page', 'Each change is saved at once and can be undone.')
RULE_SAVED =QT_TRANSLATE_NOOP('dictionary_page', 'The rules were saved.')
RULE_BAD = QT_TRANSLATE_NOOP('dictionary_page', 'Not saved. {problem}')

PROFILE_WORDS = QT_TRANSLATE_NOOP(
    'dictionary_page', 'The profile “{profile}” sets the words the model is told, so the switches cannot '
                       'be changed here. Change them in the profile’s file, or stop using the profile.')
PROFILE_RULES = QT_TRANSLATE_NOOP(
    'dictionary_page', 'The profile “{profile}” sets the replacements, so they cannot be changed here. '
                       'Change them in the profile’s file, or stop using the profile.')
PROFILE_WORD = QT_TRANSLATE_NOOP(
    'dictionary_page', 'The profile “{profile}” sets the words the model is told: “{word}” cannot be '
                       'changed here.')
CONFIG_NEWER = QT_TRANSLATE_NOOP(
    'dictionary_page', 'The settings file was written by a newer WhisperNib, so nothing can be saved in '
                       'it. Update this one.')
CONFIG_UNREADABLE = QT_TRANSLATE_NOOP(
    'dictionary_page', 'The settings file cannot be read; someone may be editing it. Nothing was saved.')
CONFIG_IO = QT_TRANSLATE_NOOP('dictionary_page', 'The settings file cannot be written. Nothing was saved.')
PROBLEMS = {
    'newer': QT_TRANSLATE_NOOP(
        'dictionary_page', 'The words you added or excluded were saved by a newer version of '
                           'WhisperNib. This version can neither read nor change them; update it to '
                           'use them.'),
    'busy': QT_TRANSLATE_NOOP(
        'dictionary_page', 'Another WhisperNib is changing the dictionary. Nothing was saved; try '
                           'again.'),
    'io': QT_TRANSLATE_NOOP(
        'dictionary_page', 'The dictionary file could not be read or written. Nothing was saved.'),
}


def tr(text):
    return translate(C, text)


WHISPER_ROOM = prompt_budget.Room(prompt_budget.PROMPT_CAP, 'end')

Answer = namedtuple('Answer', 'number entries problem tokenizer uncounted done failed leading_space room taught twins',
                    defaults=(True, WHISPER_ROOM, None, None))
# One pass of the worker. tokenizer: what counts the hotwords, or None with `uncounted`, the source
# text of the reason. done: the Change it made, with the earlier Hand; failed: (the Change, why).
# leading_space: how the engine counts. room: the prompt_budget.Room of the words, or None when the
# model takes none. taught: the input_method_words.State, or None on a page without that switch.
# twins: {word: the very common word that it sounds like} (same_sound.py), or None.

Change = namedtuple('Change', 'what word before taken stored', defaults=(False,))
# what: 'add', 'keep' (a word that is no longer told stays), 'respell' (add, after the hotword got the new
# spelling), 'tell' (add an excluded word, after the model was told it), 'block', 'restore', 'undo'
# (before: the Hand to put back) or 'untell' (the undo of a 'tell'). taken: what word_lists.take_out or respell
# took from the hotwords for it (for 'tell': the word it was swapped for; for 'undo': what is told again),
# or None. stored: a 'tell' of a word that the list named already (#507), so taking it back leaves the list

Keep = namedtuple('Keep', 'word taken new scope mark new_mark')
# How to take back the switching off behind a 'keep' request that fails. word: no longer told; taken:
# what word_lists.take_out took (a switch, a swap); new: the word told instead (a swap); scope: the
# arguments of `_undo_scope` (the switch of the list for one model); mark, new_mark: `_mark` then

DONE_TEXTS = {'add': (ADDED, ADDED), 'respell': (SPELLED, SPELLED),
              'block': (WAS_EXCLUDED, WAS_EXCLUDED_TOLD), 'restore': (WAS_INCLUDED, WAS_INCLUDED)}


def hotwords():
    """The words the model is told now, as they are stored."""
    return config_models.list_items(ConfigManager.get_config_value(*word_lists.HOTWORDS))


def replacements():
    return config_models.list_items(ConfigManager.get_config_value(*word_lists.REPLACEMENTS))


def chewing_says(state, on):
    """What the row for Chewing says of an input_method_words.State (`SwitchRow.say`); `on`: the switch."""
    if not on:
        return bopomofo_block.NOTHING
    if state.kind == 'found':           # that was before the switch: the worker reads it now
        return bopomofo_block.fault_says('reading')
    if state.count:
        return bopomofo_block.words_say(state.count, translate('bopomofo_block', bopomofo_block.OFFERED))
    if state.kind in bopomofo_block.SHORT:
        return bopomofo_block.fault_says(state.kind, tr(CHEWING[state.kind]))
    return bopomofo_block.words_say(0, tr(CHEWING[state.kind]))


def _text(text=''):
    label = QLabel(text)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    label.setProperty(ROLE, 'count')
    return label


class Strip(QWidget):
    """The line at the bottom of the page: a text and the buttons that go with it."""

    def __init__(self, parent=None):
        super().__init__(parent)
        base = max(1, self.fontInfo().pixelSize())
        self.setProperty(ROLE, 'strip')         # a line over it
        self.setAttribute(Qt.WA_StyledBackground, True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, theme.px(theme.LABELS_GAP_EM, base), 0, 0)
        self.row = FlowLayout(spacing=theme.px(theme.ACTION_GAP_EM, base))
        self.label = QLabel()
        self.label.setObjectName('dictionary_strip')
        self.label.setTextFormat(Qt.PlainText)
        self.label.setMinimumHeight(theme.row_min_height())
        self.row.addWidget(self.label)
        layout.addLayout(self.row)
        self.groups = {}        # name -> widget shown with a text that asks for it

    def add(self, name, widget):
        self.groups[name] = widget
        self.row.addWidget(widget)
        widget.hide()
        return widget

    def say(self, text, *shown):
        """Show `text` with the widgets of these names, and no others. A screen reader gets the text
        as the description of each of their buttons."""
        self.label.setText(text)
        self._wrap()
        for name, widget in self.groups.items():
            widget.setVisible(name in shown)
            for button in [widget, *widget.findChildren(Button)]:
                button.setAccessibleDescription(text)

    def text(self):
        return self.label.text()

    def _wrap(self):
        """A sentence longer than the strip wraps; a short one leaves the line to the buttons."""
        width = max(1, self.width())
        wide = self.label.fontMetrics().horizontalAdvance(self.label.text()) > width
        self.label.setWordWrap(wide)
        self.label.setFixedWidth(width) if wide else self.label.setMinimumWidth(0)
        if not wide:
            self.label.setMaximumWidth(16777215)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._wrap()


class SignedWord(QWidget):
    """The cell of a word with a small quiet sign behind it. The mouse goes through it to the table, which has
    the tooltip and chooses the row; a screen reader gets `says` with the word."""

    def __init__(self, word, says):
        super().__init__()
        self.setObjectName('dictionary_signed_word')
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAccessibleName(word)
        self.setAccessibleDescription(says)
        self.word = word

    def _sizes(self):
        """(the side of the sign, its place from the left)."""
        base = max(1, self.fontInfo().pixelSize())
        return base, self.fontMetrics().horizontalAdvance(self.word) + theme.px(theme.LABELS_GAP_EM, base)

    def sizeHint(self):  # noqa: N802
        side, left = self._sizes()
        return QSize(left + side, max(side, self.fontMetrics().height()))

    def paintEvent(self, event):  # noqa: N802
        side, left = self._sizes()
        metrics = self.fontMetrics()
        painter = QPainter(self)
        painter.setPen(qcolor(tokens.TEXT))
        # The line of the table's own texts. A QLabel puts Chinese 2 px lower: it centres the fallback font
        painter.drawText(0, (self.height() - metrics.height()) // 2 + metrics.ascent(), self.word)
        sign = icons.pixmap('info', side, qcolor(tokens.HINT_TEXT), self.devicePixelRatioF())
        painter.drawPixmap(left, (self.height() - side) // 2, sign)
        painter.end()


class DictionaryPage(QWidget):
    """`dictionary`: a personal_dictionary.PersonalDictionary, or a callable that gives it (called on
    the first show). `context()`: prompt_budget.context() of the settings as they are saved. `taught`: the
    input_method_words.ChewingWords, or None: then there is no switch for them (no candidate list).
    `direct`: the bopomofo_taught.TaughtDirectly, or None: then there is no switch for Microsoft Bopomofo.
    `sounds`: the same_sound.SameSound; None: with the dictionary that comes with the program."""
    listsChanged = Signal()         # the hotwords or the replacements are different now

    def __init__(self, dictionary, context, parent=None, taught=None, direct=None, sounds=None):
        super().__init__(parent)
        self._dictionary, self._context, self._taught = dictionary, context, taught
        self._sounds = same_sound.SameSound() if sounds is None else sounds
        self.bopomofo_direct = None if direct is None else bopomofo_block.BopomofoDirectBlock(direct)
        if self.bopomofo_direct is not None:
            self.bopomofo_direct.switched.connect(self._bopomofo_direct_switched)
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='dictionary')
        executor = self._executor
        self.destroyed.connect(lambda *_: executor.shutdown(wait=False))
        self._relay = WorkerRelay()         # no parent; the worker holds it, never the page
        self._relay.ready.connect(self._apply)
        self._include_relay = WorkerRelay()
        self._include_relay.ready.connect(self._included)
        self._list_relay = WorkerRelay()
        self._list_relay.ready.connect(self._leave_out_excluded)
        self._server_relay = WorkerRelay()
        self._server_relay.ready.connect(self._server_answered)
        server_details.tell(self._server_relay)
        self._asked = 0             # the number of the newest request
        self._early = None          # the number of the one that was made before the first visit (#409)
        self._early_answer = None
        self.answer = None          # the last Answer
        self._order = []            # the words' keys in the order shown, kept while one changes
        self._rows = []             # the Entries in the table
        self._cells_shown = None
        self._laid = None           # (columns, the origins as they are shown) of the table now
        self.switches = []          # the Toggle of each row
        self._showing = False       # a switch is being set, not switched by the user
        self._widths = (0.0, 0.0)   # what the table needs on one line: whole, without the last column
        self._suggested = []        # the words suggested now
        self._all_suggested = False     # 「顯示更多」 was pressed in a narrow window
        self._limit = ROWS
        self._key = None            # the chosen word
        self._typed_key = None      # the word that the text in the box marked (#481)
        self._including = {}        # key -> None, or the request that shows it included (#447)
        self._left_out = []         # the words of the list that the engines do not get (#507)
        self._to_reveal = None      # a typed word that was taken back: it is shown with the answer
        self._undo = None           # what 「復原」 calls
        self._undo_list = None      # the hotword list it changes (`_list_in_use`); None: none
        self._swap = ''             # the word that found no room
        self._keeps = {}            # number of a 'keep' request -> Keep
        self._pending = {}          # number of a 'respell' or 'tell' request -> `_mark` then
        self._changes = {}          # number of a request with a Change -> (what, key, `_mark` then)
        self._touched = Counter()   # key -> how often the user changed what the model is told of it
        self._scoped = 0            # the same for the whole list: the switch for one model
        self._lost = []             # the words named by NOT_KEPT since the user's last change
        self._config_stamp = None
        self._counted_for, self._counted = None, {}     # `_count`: the lengths by text, for one model
        self._rules = []            # the replacements the editor shows

        self._base = max(1, self.fontInfo().pixelSize())
        self._gap = theme.px(theme.ACTION_GAP_EM, self._base)
        layout = QVBoxLayout(self)
        layout.setSpacing(theme.px(theme.LABELS_GAP_EM, self._base))
        self.tabs = TabMenu([tr(MY_WORDS), tr(RULES)])
        self.tabs.setObjectName('dictionary_tabs')
        self.tabs.activeChanged.connect(self._tab_changed)
        layout.addWidget(self.tabs)
        self.stack = QStackedWidget()
        self.area = QScrollArea()
        self.area.setObjectName('dictionary_area')
        self.area.setWidgetResizable(True)
        self.area.setFrameShape(QFrame.NoFrame)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.area.setMinimumHeight(theme.px(MIN_LIST_EM, self._base))
        self.area.setWidget(self._build_words())
        self.area.installEventFilter(self)
        self.stack.addWidget(self.area)
        self.stack.addWidget(self._build_rules())
        layout.addWidget(self.stack, 1)
        self._build_strip(layout)
        self._build_menu()
        self._idle()

    # -- building -----------------------------------------------------------------------------------
    def _build_words(self):
        pane = QWidget()
        layout = QVBoxLayout(pane)
        # at the left the room of a switch's knob, which hangs out of its box (ui/widgets/toggle.py)
        layout.setContentsMargins(toggle_ink_margins()[3], 0, self._gap // 2, 0)
        layout.setSpacing(theme.px(theme.FIELD_MARGIN_EM, self._base))
        self.profile_words = Message(variant='info')
        self.profile_words.hide()
        layout.addWidget(self.profile_words)
        self.bar = UsageBar()
        self.bar.setObjectName('dictionary_usage')
        self._set_bar_tip(tr(USAGE_TIP).format(cap=prompt_budget.PROMPT_CAP))
        layout.addWidget(self.bar)
        self.scope = Toggle(tr(SCOPE))
        self.scope.setObjectName('dictionary_scope')
        self.scope.setToolTip(tr(SCOPE_TIP))
        self.scope.setAccessibleDescription(tr(SCOPE_TIP))
        self.scope.toggled.connect(self._scope_toggled)
        layout.addWidget(self.scope, 0, Qt.AlignLeft)
        self._build_taught(layout)
        if self.bopomofo_direct is not None:
            layout.addWidget(self.bopomofo_direct)
        self._build_suggestions(layout)

        # One box searches and adds (#481): `ui action input`, one bar (#276)
        self.word_box = TextInput(placeholder=tr(SEARCH_OR_ADD))
        self.word_box.setObjectName('dictionary_word')
        self.word_box.set_label_icon(app_icon('magnifying-glass'))
        self.word_box.field.setMaxLength(100)
        self.word_box.field.setAccessibleName(tr(SEARCH_OR_ADD))
        self.word_box.textChanged.connect(self._word_changed)
        self.word_box.returnPressed.connect(self.add)
        self.add_button = Button(tr(ADD), icon='plus')
        self.add_button.setObjectName('dictionary_add_button')
        self.add_button.clicked.connect(self.add)
        self.word_box.set_action(self.add_button)
        layout.addWidget(self.word_box)

        self.view = ButtonGroup([(name, tr(text).format(count=0)) for name, text in (
            ('all', ALL), ('told', TOLD), ('excluded', EXCLUDED))])
        self.view.setObjectName('dictionary_view')
        self.view.valueChanged.connect(self._filter_changed)
        layout.addWidget(self.view, 0, Qt.AlignLeft)

        self.empty = _text(tr(READING))
        self.empty.setObjectName('dictionary_empty')
        layout.addWidget(self.empty)
        # Each row on one line: `_cells` cuts a wide word, `_fit_table` the origins in a narrow window
        self.table = Table([tr(h) for h in HEADERS], collapsing=COLLAPSING)
        self.table.setObjectName('dictionary_table')
        self.table.setAccessibleName(tr(MY_WORDS))
        self.table.setAccessibleDescription(tr(CHOOSE))
        for column, tip in ((0, MODEL_TIP), (2, FROM_TIP), (3, USED_TIP)):
            self.table.set_header_tooltip(column, tr(tip))
        self.table.enable_row_activation(inert_columns=(0,))
        self.table.rowActivated.connect(self._choose)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu_at)
        self.table.hide()
        layout.addWidget(self.table)
        self.more_button = Button('')
        self.more_button.setObjectName('dictionary_more_button')
        self.more_button.clicked.connect(self._show_more)
        self.more_button.hide()
        layout.addWidget(self.more_button, 0, Qt.AlignLeft)
        layout.addStretch(1)
        return pane

    def _build_taught(self, layout):
        """The row for the words of Chewing (#439). It stays away where there is nothing of Chewing and the switch
        is off."""
        field = config_models.Misc.model_fields[input_method_words.SETTING[1]]
        context = 'config:' + '.'.join(input_method_words.SETTING)
        self.taught_block = SwitchRow(translate(context, field.title), translate(context, field.description))
        self.taught_block.setObjectName('dictionary_taught')
        self.taught = self.taught_block.switch
        self.taught.setObjectName('dictionary_taught_switch')
        self.taught.toggled.connect(self._taught_toggled)
        self.taught_block.state.setObjectName('dictionary_taught_state')
        self.taught_block.hide()
        layout.addWidget(self.taught_block)

    def _build_suggestions(self, layout):
        """Words worth telling the model, one click each (maintainer, 2026-12-23: a click is better than
        typing). Nothing is switched on without that click."""
        self.suggestion_buttons = []
        self.suggestions = QWidget()
        self.suggestions.setObjectName('dictionary_suggestions')
        block = QVBoxLayout(self.suggestions)
        block.setContentsMargins(0, 0, 0, 0)
        block.setSpacing(theme.px(theme.LABELS_GAP_EM, self._base))
        # A label, no dividing header: the line under one would take in the table below, which is the page's
        # subject and no part of the suggestions (#460).
        title = QLabel(tr(SUGGESTIONS))
        title.setObjectName('dictionary_suggestions_title')
        title.setProperty(ROLE, 'field-label')
        title.setToolTip(tr(SUGGESTIONS_TIP))
        title.setAccessibleDescription(tr(SUGGESTIONS_TIP))
        title.setCursor(Qt.WhatsThisCursor)
        block.addWidget(title, 0, Qt.AlignLeft)
        words = FlowLayout(spacing=self._gap)
        for index in range(SUGGESTED):      # built once, filled by `_show_suggestions`
            button = Button('', icon='plus')
            button.setObjectName(f'dictionary_suggestion_{index}')
            button.setToolTip(tr(SUGGESTIONS_TIP))
            button.setAccessibleDescription(tr(SUGGESTIONS_TIP))
            button.clicked.connect(self._suggestion_clicked)
            words.addWidget(button)
            button.hide()
            self.suggestion_buttons.append(button)
        self.more_suggestions = Button('')
        self.more_suggestions.setObjectName('dictionary_more_suggestions')
        self.more_suggestions.clicked.connect(self._show_all_suggestions)
        self.more_suggestions.hide()
        words.addWidget(self.more_suggestions)
        block.addLayout(words)
        self.suggestions.hide()
        layout.addWidget(self.suggestions)

    def _build_rules(self):
        pane = QWidget()
        layout = QVBoxLayout(pane)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(theme.px(theme.FIELD_MARGIN_EM, self._base))
        self.profile_rules = Message(variant='info')
        self.profile_rules.hide()
        layout.addWidget(self.profile_rules)
        self.rules = make_list_editor('replacements', fill=True)
        self.rules.setObjectName('dictionary_rules')
        self.rules.changed.connect(self._rules_changed)
        layout.addWidget(self.rules, 1)
        return pane

    def _build_strip(self, layout):
        # Bound methods, no lambda over `self`: that would keep a dropped page alive
        self.strip = Strip()
        self.undo_button = Button(tr(UNDO), icon='arrow-counter-clockwise')
        self.undo_button.setObjectName('dictionary_undo_button')
        self.undo_button.clicked.connect(self.undo)
        self.strip.add('undo', self.undo_button)
        self.exclude_button = Button(tr(EXCLUDE), icon='prohibit')
        self.exclude_button.setObjectName('dictionary_exclude_button')
        self.exclude_button.setToolTip(tr(EXCLUDE_TIP))
        self.exclude_button.clicked.connect(self._exclude)
        self.strip.add('word', self.exclude_button)
        self.include_button = Button(tr(INCLUDE), icon='plus')
        self.include_button.setObjectName('dictionary_include_button')
        self.include_button.setToolTip(tr(INCLUDE_TIP))
        self.include_button.clicked.connect(self._include)
        self.strip.add('excluded', self.include_button)
        self.respell_button = Button('')
        self.respell_button.setObjectName('dictionary_respell_button')
        self.respell_button.clicked.connect(self._respell_typed)
        self.strip.add('respell', self.respell_button)
        self.show_all_button = Button(tr(SHOW_ALL))
        self.show_all_button.setObjectName('dictionary_show_all_button')
        self.show_all_button.clicked.connect(self._show_typed)
        self.strip.add('elsewhere', self.show_all_button)
        self.swap_buttons = []
        for index in range(SWAPS):
            button = Button('')
            button.setObjectName(f'dictionary_swap_{index}')
            button.clicked.connect(self._swap_clicked)
            self.strip.add(f'swap{index}', button)
            self.swap_buttons.append(button)
        layout.addWidget(self.strip)

    def _build_menu(self):
        """The same actions on a right click, or with the keyboard's menu key on the chosen row."""
        self.menu = left_click_only(QMenu(self))
        self.menu.setObjectName('dictionary_word_menu')
        self.menu_actions = {}
        for name, text, icon, slot in (
                ('tell', TELL, 'check', self._menu_tell), ('quiet', TELL_NO_MORE, 'x', self._menu_quiet),
                ('include', INCLUDE, 'plus', self._include),
                ('exclude', EXCLUDE, 'prohibit', self._exclude)):
            action = QAction(icons.menu_icon(icon, self.menu), tr(text), self.menu)
            action.triggered.connect(slot)
            self.menu.addAction(action)
            self.menu_actions[name] = action

    # -- coming and going ----------------------------------------------------------------------------
    def showEvent(self, event):
        super().showEvent(event)
        self._order = []            # the dictionary's own order again
        self._all_suggested = False
        self.visit()

    def event(self, event):
        if event.type() == QEvent.WindowActivate and self.isVisible():
            self.visit()            # someone may have changed the file in another program
        return super().event(event)

    def eventFilter(self, obj, event):
        if obj is self.area and event.type() == QEvent.Resize and self._rows:
            self._fit_table()
            self._lay_suggestions()
        return super().eventFilter(obj, event)

    def visit(self):
        """Show what is stored now: the lists of the configuration file when it changed, and the
        dictionary."""
        stamp = pd.file_stamp(app_paths.user_config_path())
        if stamp != self._config_stamp:
            self._config_stamp = stamp
            try:
                taken = ConfigManager.follow_lists()
            except Exception as error:      # a manager without a file, a file that goes away now
                log.warning('the settings file was not read: %s', type(error).__name__)
                taken = []
            if taken:
                self.listsChanged.emit()
        self._drop_stale_undo()
        self._show_rules()
        if self.bopomofo_direct is not None:
            self.bopomofo_direct.look()
        self.refresh()

    # Before the first visit, in quiet moments (#409): the page then shows these words until the worker has
    # answered the visit, as it does at every later one.
    def ask_early(self):
        """Ask the worker what a visit asks it. The answer waits for `show_early`."""
        self.visit()
        self._early = self._asked

    def show_early(self):
        """Show the answer to `ask_early` on the hidden page, a yield after each piece; nothing when it has
        not come yet. The page has its size already, for the table is laid for it."""
        answer, self._early_answer = self._early_answer, None
        if answer is None or self.answer is not None:
            return
        self.answer = answer
        self._show_usage()
        self._show_scope()
        self._show_taught()
        yield
        for number, entry in enumerate(self._entries_in_view()[:self._limit], 1):
            if self.isVisible():        # the visit shows all of it
                return
            self.switches.append(self._switch(entry))       # `_fill_table` takes them
            if number % SWITCHES_AT_ONCE == 0:
                yield
        self._show_table()
        yield
        if not self.isVisible():
            self._show_suggestions()
            yield

    def show_tab(self, name):
        self.tabs.set_active_index(TABS.index(name))

    def _tab_changed(self, index):
        self.stack.setCurrentIndex(index)
        self._idle()

    def set_dictionary(self, dictionary):
        """Show another dictionary from the next `refresh` on (the page-switch probe and the tests)."""
        self._dictionary = dictionary

    def _server_answered(self, _message):
        """The server has said what its model takes (server_details.tell); a hidden page asks when it is
        shown."""
        if self.isVisible():
            self.refresh()

    # -- asking the worker ------------------------------------------------------------------------
    def refresh(self, change=None):
        """Make `change` if one is given, then read the dictionary again."""
        if callable(self._dictionary):
            self._dictionary = self._dictionary()
        self._asked += 1
        if change is not None:
            self._changes[self._asked] = change.what, pd.key_of(change.word), self._mark(change.word)
        try:
            self._executor.submit(self._work, self._asked, self._dictionary, change,
                                  self._context(), self._relay, self._taught, self._sounds)
        except RuntimeError:        # shut down with the page
            pass

    @staticmethod
    def _work(number, dictionary, change, context, relay, taught=None, sounds=None):
        """On the worker thread; static, so that it holds no widget (#131)."""
        done = failed = None
        try:
            if change is not None:
                try:
                    if change.what in ('undo', 'untell'):
                        dictionary.undo(change.word, change.before, keep=change.what == 'untell')
                    else:
                        what = {'respell': 'add', 'tell': 'add',
                                'restore': 'include'}.get(change.what, change.what)
                        done = change._replace(before=getattr(dictionary, what)(change.word))
                except pd.HandFileError as error:
                    failed = change, error.reason
            with beside_a_window():         # Python on a worker makes the window wait (#373)
                entries = dictionary.entries()
                of_input_method = taught.state() if taught is not None else None
                twins = sounds.twins([e.text for e in entries]) if sounds is not None else None
            room = prompt_budget.room_for('word_list', prompt_budget.details_for(**context['model']),
                                          context['model']['use_api'])
            tokenizer, uncounted = None, ''
            if room is None or not room.characters:
                try:
                    tokenizer = prompt_budget.tokenizer_for(context['model_dir'], context['model_name'])
                except prompt_budget.TokenizerUnavailable as problem:
                    uncounted = problem.reason
            relay.deliver(Answer(number, entries, dictionary.problem, tokenizer, uncounted, done,
                                 failed, context['leading_space'], room, of_input_method, twins))
        except Exception as error:
            # The type only: the text of an error could hold a word of the user
            log.error('the dictionary could not be read: %s', type(error).__name__)
            if change is not None and done is None:
                failed = change, 'io'
            relay.deliver(Answer(number, (), 'io', None, '', done, failed))

    def _apply(self, answer):
        if answer.number == self._early:
            self._early_answer = answer     # `show_early` shows it in pieces; a visit has asked again
            return
        keep = self._keeps.pop(answer.number, None)
        pending = self._pending.pop(answer.number, None)
        _what, _key, mark = self._changes.pop(answer.number, (None, None, None))
        order = list(self._order)
        self.answer = answer
        self._including = {k: n for k, n in self._including.items() if n is None or n > answer.number}
        self._show_words()
        if pending is not None and answer.failed:
            self._hotword_failed(*answer.failed, pending)
            return
        if keep is not None and answer.failed:
            self._keep_failed(keep, answer.failed[1])
            self._order = order         # a word that is told again comes back in its row
            return
        if answer.failed:
            change, reason = answer.failed
            if change.taken is not None and change.taken.items:
                # the configuration goes back to what it was, and the entries follow it
                if change.what != 'undo':
                    self._store(functools.partial(word_lists.put_back, change.taken))
                elif self._mark(change.word) == mark:       # the word stays excluded: it is not told again
                    self._take_out(change.word)
                self.refresh()
            self._show_words()
            self._say(tr(PROBLEMS[reason]))
        elif answer.done is not None and self._mark(answer.done.word) != mark:
            pass            # a later click on this word has its own sentence and 「復原」 (#447)
        elif answer.done is not None and answer.done.what == 'tell':
            done = answer.done
            self._undo = functools.partial(self._undo_change, done)
            swapped = done.taken is not None and done.taken.items
            self._say_told(tr(SWAPPED).format(word=done.word, old=done.taken.items[0][1]) if swapped
                           else tr(NOW_TOLD).format(word=done.word), done.word)
        elif answer.done is not None and answer.done.what in DONE_TEXTS:
            self._reveal(answer.done.word, answer.done.what)
            self._undo = functools.partial(self._undo_change, answer.done)
            quiet, told = DONE_TEXTS[answer.done.what]
            took = answer.done.taken is not None and answer.done.taken.items
            text = tr(told if took else quiet).format(word=answer.done.word)
            if answer.done.what in ('add', 'restore'):
                self._say_told(text, answer.done.word)
            else:
                self._say(text, 'undo')
            if not took:
                self._undo_list = None      # the dictionary's own change: the same for every model
        elif answer.problem:
            self._say(tr(PROBLEMS[answer.problem]))
        elif self._typed() and self._undo is None:
            clicked = self._key if self._key != self._typed_key else None
            self._word_changed()    # what is there is known now, or has changed
            if clicked is not None and any(pd.key_of(e.text) == clicked for e in self._rows):
                self._key = clicked         # a click stays: the user did not type again
                self._mark_chosen()
                self._idle()

    def _reveal(self, word, what):
        """A word that was added, spelled anew or taken back is seen: its row is marked and in view, under
        another kind of words when the one chosen does not show it (#481). An excluded word goes out."""
        key = pd.key_of(word)
        wanted, self._to_reveal = self._to_reveal, None
        if what not in ('add', 'respell') and key != wanted:
            return                  # a row's own action: the user stays where they are
        if all(pd.key_of(e.text) != key for e in self._rows):
            self.view.set_value('all')
        self._key = key
        self._mark_chosen()
        row = self.table.active_row()
        if row is not None:
            self.area.widget().layout().activate()
            rect = self.table.cell_rect(row, 1)
            at = self.table.mapTo(self.area.widget(), rect.center().toPoint())
            self.area.ensureVisible(0, at.y(), 0, round(rect.height()))
            if what == 'add':           # #482: the new row lights up once
                self.table.glow_row(row, animate=not motion.motion_reduced())

    # -- the strip -----------------------------------------------------------------------------------
    def _say(self, text, *shown):
        if 'undo' in shown:
            self._undo_list = self._list_in_use()
        self.strip.say(text, *shown)

    def _twin_says(self, word):
        """The sentence about the very common word that `word` sounds like, '' for none."""
        twin = ((self.answer.twins if self.answer is not None else None) or {}).get(word)
        return tr(TWIN).format(word=word, twin=twin) if twin else ''

    def _say_told(self, text, word):
        """`text` with 「復原」, and behind it what is to be known of `word` (#570). Every word of the last answer
        is looked up already, so this waits for nothing."""
        twin = self._twin_says(word)
        self._say(tr(THEN).format(first=text, second=twin) if twin else text, 'undo')

    @staticmethod
    def _list_in_use():
        """Which list the hotwords are read from and written to: a model's own, or () for the one
        of all models."""
        source, model, _profile = ConfigManager.get_scope(word_lists.HOTWORDS)
        return (model.variant, model.family) if source == 'model' else ()

    def _drop_stale_undo(self):
        """「復原」 of a change of the hotwords is for the list in use then. With another one in use
        it would write there, so it goes; True when it did."""
        if self._undo is None or self._undo_list in (None, self._list_in_use()):
            return False
        self._undo = None
        self._idle()
        return True

    def _idle(self):
        """Nothing was just done: the word in the box when it is there already (#481), else the chosen
        word, or how to choose one. A click on another row is newer than the box, and wins: the sentence,
        the mark and the buttons are about ONE word."""
        entry = self.chosen()
        word = self._typed()
        known = self._known(word)
        if known is not None and entry is not None and pd.key_of(entry.text) != pd.key_of(known.text):
            known = None
        if self.tabs.active_index() != 0:
            self._say(tr(RULES_IDLE))
        elif known is not None and known.blocked:
            self._say(tr(IS_EXCLUDED).format(word=known.text), 'excluded')
        elif known is not None and known.text != word:
            self.respell_button.setText(tr(RESPELL).format(word=word))
            self._say(tr(ALREADY_SPELLED).format(word=word, known=known.text), 'respell')
        elif known is not None and all(e.text != known.text for e in self._rows):
            self._say(tr(ALREADY_ELSEWHERE).format(word=known.text), 'elsewhere')
        elif known is not None:
            self._say(tr(ALREADY).format(word=known.text), 'word')
        elif entry is None:
            self._say(tr(CHOOSE_EXCLUDED if self.view.value() == 'excluded' else CHOOSE))
        else:
            self._say(tr(CHOSEN).format(word=entry.text), 'excluded' if entry.blocked else 'word')

    # -- showing the words --------------------------------------------------------------------------
    def _show_words(self):
        """Everything of the first tab, from the last answer and the configuration; no I/O."""
        self._tell_the_counters()
        self._show_usage()
        self._show_scope()
        self._show_taught()
        self._show_table()
        self._show_suggestions()

    def _limit_of_words(self):
        """The prompt_budget.Room that the list is held to. A model that takes no words has none; the list is there for
        the next model too, so it keeps Whisper's."""
        return (self.answer.room if self.answer is not None else None) or WHISPER_ROOM

    def _can_count(self):
        return self.answer is not None and (
            self._limit_of_words().characters or self.answer.tokenizer is not None)

    def _count(self, text):
        """The length of the words joined as the engines get them, in the unit of `_limit_of_words`; 0
        when they cannot be counted (then no limit is known either)."""
        if not self._can_count():
            return 0
        # #489: a count runs on the GUI thread and `_show_suggestions` needs one for each candidate, at every
        # visit; with a full list and 200 candidates that was 160 ms. What was counted once is kept.
        basis = self._limit_of_words(), self.answer.tokenizer, self.answer.leading_space
        if basis != self._counted_for or len(self._counted) > COUNTS_KEPT:
            self._counted_for, self._counted = basis, {}
        found = self._counted.get(text)
        if found is None:
            found = self._counted[text] = prompt_budget.length_in(basis[0], text, basis[1], basis[2])
        return found

    # The engines leave an excluded word out of the stored list (#507, transcription.without_excluded),
    # so the room is that of the other words. A word that is being told counts.
    def _sent(self, words, telling=None):
        """Those of `words` that the engines get."""
        entries = self.answer.entries if self.answer is not None else ()
        excluded = {pd.key_of(e.text) for e in entries if e.blocked} - set(self._including)
        if telling is not None:
            excluded.discard(pd.key_of(telling))
        return [w for w in words if pd.key_of(w) not in excluded]

    def _told(self, word):
        """Whether the engines get `word` now."""
        return word_lists.told(word) and bool(self._sent([word]))

    def _told_keys(self):
        return {pd.key_of(w) for w in self._sent(hotwords())}

    def _tell_the_counters(self):
        """The other pages count what is sent. An exclusion or its end changes that without a change of
        the list."""
        words = hotwords()
        sent = self._sent(words)
        left_out = [w for w in words if w not in sent]
        if left_out != self._left_out:
            self._left_out = left_out
            self.listsChanged.emit()

    def _counter(self, telling):
        """`_count` for word_lists.tell and respell: of the list as it is sent with `telling` told."""
        def count(text):
            words = config_models.comma_items(text)
            sent = self._sent(words, telling)
            return self._count(text if sent == words else config_models.items_text(sent))
        return count

    def _show_usage(self):
        if self.answer is None:
            return
        cap, texts = self._limit_of_words().cap, USAGES[self._limit_of_words().characters]
        used = self._count(config_models.items_text(self._sent(hotwords())))
        if self.answer.room is None:
            line = tr(USAGE_UNSENT)
        elif not self._can_count():
            line = tr(USAGE_UNKNOWN).format(
                reason=translate('prompt_budget', self.answer.uncounted) if self.answer.uncounted else '')
        else:
            text = texts.some
            if used > cap:
                text = texts.over
            elif used >= cap - 1:       # every word needs a separator and a token at least
                text = texts.full
            elif prompt_budget.level(used, cap) == 'error':
                text = texts.little
            line = tr(text).format(used=used, cap=cap, left=cap - used, over=used - cap)
        self.bar.set_usage(used, cap, line)
        self._set_bar_tip(tr(texts.tip).format(cap=cap))

    def _set_bar_tip(self, tip):
        if tip != self.bar.toolTip():
            self.bar.setToolTip(tip)
            self.bar.setAccessibleDescription(tip)

    def _show_scope(self):
        source, _model, _profile = ConfigManager.get_scope(word_lists.HOTWORDS)
        self._set_switch(self.scope, source == 'model')
        profile = ConfigManager.profile_setting(word_lists.HOTWORDS)
        self.profile_words.setText(tr(PROFILE_WORDS).format(profile=profile) if profile else '')
        self.profile_words.setVisible(bool(profile))

    def _show_taught(self):
        on = bool(ConfigManager.get_config_value(*input_method_words.SETTING))
        self._set_switch(self.taught, on)
        state = self.answer.taught if self.answer is not None else None
        if state is None:
            return
        self.taught_block.say(*chewing_says(state, on))
        self.taught_block.setVisible(on or state.kind != 'none')

    def _taught_toggled(self, on):
        if self._showing:
            return
        profile = ConfigManager.profile_setting(input_method_words.SETTING)
        if profile:
            self._say(tr(PROFILE_SWITCH).format(profile=profile))
        elif self._store(functools.partial(self._set_switch_of, input_method_words.SETTING, on), lists=False):
            self.refresh()          # the row says what is there now
        self._show_taught()

    @staticmethod
    def _set_switch_of(setting, on):
        with ConfigManager.saved_change():
            ConfigManager.set_config_value(on, *setting)

    def _bopomofo_direct_switched(self, on):
        profile = ConfigManager.profile_setting(bopomofo_taught.SETTING)
        if profile:
            self._say(tr(PROFILE_SWITCH).format(profile=profile))
        else:
            self._store(functools.partial(self._set_switch_of, bopomofo_taught.SETTING, on), lists=False)
        self.bopomofo_direct.look()     # what is stored now, also when it could not be

    def _filter_changed(self, *_):
        self._limit = ROWS
        self._show_table()
        if self._typed_key is not None and all(pd.key_of(e.text) != self._key for e in self._rows):
            self._key = self._typed_key     # a clicked row that is not shown: the box's word again
            self._mark_chosen()
        self._idle()

    # -- the word in the box (#481) ------------------------------------------------------------------
    def _typed(self):
        """The word in the box as it would be stored, '' for none."""
        return ' '.join(self.word_box.text().split())

    def _known(self, word):
        """The Entry of `word`, by the dictionary's own comparison; None."""
        if not word or self.answer is None:
            return None
        key = pd.key_of(word)
        return next((e for e in self.answer.entries if pd.key_of(e.text) == key), None)

    def _word_changed(self, *_):
        """The text in the box filters the list, marks the word that is exactly it, and says what the button
        would do."""
        known = self._known(self._typed())
        if self._typed_key is not None and self._key == self._typed_key:
            self._key = None            # the mark that the box set goes with its word
        self._typed_key = None if known is None else pd.key_of(known.text)
        if known is not None:
            self._key = self._typed_key
        self._filter_changed()

    def _show_button(self, found):
        """The box's button: off with nothing to add, the main action when nothing matches; `found`: how
        many words the text matches."""
        word, known = self._typed(), self._known(self._typed())
        self.add_button.setEnabled(bool(word) and known is None)
        self.add_button.set_variant('primary' if word and known is None and not found else 'default')
        if not word:
            tip = tr(TYPE_FIRST)
        else:
            tip = tr(ADD_TIP).format(word=word) if known is None else tr(ALREADY).format(word=known.text)
        self.add_button.setToolTip(tip)
        self.add_button.setAccessibleDescription(tip)
        said = tr(FOUND).format(count=f'{found:,}') if word else ''
        if said != self.word_box.field.accessibleDescription():
            self.word_box.field.setAccessibleDescription(said)
            if said and self.word_box.field.hasFocus():
                QAccessible.updateAccessibility(QAccessibleAnnouncementEvent(self.word_box.field, said))

    def _respell_typed(self):
        self._store_word(self._typed())

    def _show_typed(self):
        self.view.set_value('all')
        self._word_changed()

    def _show_more(self):
        self._limit += ROWS
        self._show_table()

    def _entries(self):
        """The entries in the order shown: the dictionary's own on a visit, then unchanged while the
        user works, so that a switch does not make its row jump; a new word comes first."""
        entries = {pd.key_of(e.text): e for e in self.answer.entries}
        for key in self._including:     # switched on just now: its row does not go away and come back
            if key in entries:
                entries[key] = entries[key]._replace(blocked=False)
        if self._order:
            known = set(self._order)
            self._order = [k for k in entries if k not in known] + [
                k for k in self._order if k in entries]
        else:
            self._order = list(entries)
        return [entries[k] for k in self._order]

    def _views(self, told):
        entries = self._entries()
        return {'all': [e for e in entries if not e.blocked],
                'told': [e for e in entries if pd.key_of(e.text) in told],
                'excluded': [e for e in entries if e.blocked]}

    def _entries_in_view(self):
        return self._views(self._told_keys())[self.view.value()]

    def _show_table(self):
        if self.answer is None:
            return
        told = self._told_keys()
        views = self._views(told)
        for button, name, text in zip(self.view.buttons, views, (ALL, TOLD, EXCLUDED)):
            button.setText(tr(text).format(count=f'{len(views[name]):,}'))
        in_view = views[self.view.value()]
        word = self._typed()
        wanted = pd.key_of(word)
        found = [e for e in in_view if wanted in pd.key_of(e.text)]
        if wanted:
            found.sort(key=lambda e: pd.key_of(e.text) != wanted)      # the word itself first
        self._show_button(len(found))
        self._rows = found[:self._limit]
        self._fill_table(told)
        self._mark_chosen()
        self.table.setVisible(bool(self._rows))
        # A word that is there under another kind is never 「no word」: the strip names it (#481)
        self.empty.setVisible(not self._rows and self._known(word) is None)
        if word:
            self.empty.setText(tr(NOT_FOUND).format(text=word))
        elif not in_view:
            why = {'all': EMPTY, 'told': NONE_TOLD, 'excluded': NONE_EXCLUDED}[self.view.value()]
            self.empty.setText(tr(why))
        left = len(found) - len(self._rows)
        self.more_button.setVisible(left > 0)
        self.more_button.setText(tr(MORE).format(count=f'{left:,}'))

    def _mark_chosen(self):
        self.table.set_active_row(next(
            (i for i, e in enumerate(self._rows) if pd.key_of(e.text) == self._key), None))

    def _fill_table(self, told):
        signs = [self._twin_says(e.text) if pd.key_of(e.text) in told else '' for e in self._rows]
        cells = [(*self._cells(e), sign) for e, sign in zip(self._rows, signs)]
        if cells != self._cells_shown:      # a visit that brings nothing new lays out nothing
            self._cells_shown = cells
            # a word that stays keeps its switch, and with it the keyboard focus
            kept = {switch.property('word'): switch for switch in self.switches}
            self.switches = [kept.get(e.text) or self._switch(e) for e in self._rows]
            self._lay_rows(cells, len(HEADERS), [origins for _word, origins, *_rest in cells])
            whole = self.table.natural_width()
            self._widths = whole, whole - self.table.column_max_content(len(HEADERS) - 1)
            self._fit_table()
        for switch, entry, sign in zip(self.switches, self._rows, signs):
            self._set_switch(switch, pd.key_of(entry.text) in told)
            says = tr(THEN).format(first=sign, second=tr(MODEL_TIP)) if sign else tr(MODEL_TIP)
            if switch.accessibleDescription() != says:
                switch.setAccessibleDescription(says)

    def _fit_table(self):
        """Every row on one line (maintainer, 2026-12-23): in a narrow page the last column goes
        first, then the origins are cut, whole in the tooltip. One layout for all of it."""
        if not self._cells_shown:
            return
        room = self._room()
        whole, less = self._widths
        columns = len(HEADERS) if whole <= room else len(HEADERS) - 1
        metrics = self.table.fontMetrics()
        widest = max(metrics.horizontalAdvance(cells[1]) for cells in self._cells_shown)
        over = less - room if columns < len(HEADERS) else 0
        origins = [cells[1] for cells in self._cells_shown]
        if over > 0:                        # 2 px: the table measures a text a little wider
            origins = [metrics.elidedText(text, Qt.ElideRight, int(widest - over) - 2) for text in origins]
        if (columns, origins) != self._laid:
            self._lay_rows(self._cells_shown, columns, origins)
            self._mark_chosen()

    def _set_switch(self, switch, on):
        """Show `on` without storing anything. Never with the signals blocked: the knob moves on
        `toggled`."""
        self._showing = True
        switch.setChecked(on)
        self._showing = False

    def _switch(self, entry):
        switch = Toggle('', self._told(entry.text))
        switch.setProperty('word', entry.text)
        switch.setAccessibleName(f'{tr(TELL)}: {entry.text}')
        switch.setAccessibleDescription(tr(MODEL_TIP))
        switch.setToolTip(tr(MODEL_TIP))
        switch.toggled.connect(self._switched)
        return switch

    def _cells(self, entry):
        """(word, origins, uses, last use) as the table shows them."""
        word = self.table.fontMetrics().elidedText(
            entry.text, Qt.ElideRight, theme.px(WORD_EM, self._base))
        when = time.strftime('%Y-%m-%d', time.localtime(entry.last_use)) if entry.last_use else ''
        # A word only the hotwords name was put there by the user
        names = [o for o in entry.origins if o != pd.SETTINGS] or [pd.USER] * bool(entry.origins)
        origins = tr(BETWEEN).join(tr(ORIGINS[o]).format(count=f'{entry.corrections:,}')
                                   for o in names)
        return word, origins, f'{entry.uses:,}', when

    def _room(self):
        """How wide the table can be, with the page's scroll bar there or not."""
        bar = self.area.verticalScrollBar().sizeHint().width()
        margins = self.area.widget().layout().contentsMargins()
        return self.area.width() - bar - margins.left() - margins.right()

    def _lay_rows(self, cells, columns, origins):
        """The rows with the first `columns` columns and `origins`, which can be cut, in one layout.
        Another width keeps the switches, and the keyboard focus on one of them."""
        self._laid = columns, origins
        self.table.set_headers([tr(h) for h in HEADERS[:columns]],
                               [c for c in COLLAPSING if c < columns],
                               rows=[(switch, SignedWord(word, sign) if sign else word, shown, *rest)[:columns]
                                     for switch, (word, _whole, *rest, sign), shown
                                     in zip(self.switches, cells, origins)])
        for row, entry in enumerate(self._rows):
            if entry.text != cells[row][0]:
                self.table.set_tooltip(row, 1, entry.text)
            if cells[row][-1]:
                self.table.set_tooltip(row, 1, cells[row][-1])
            if origins[row] != cells[row][1]:
                self.table.set_tooltip(row, 2, cells[row][1])

    def _choose(self, row):
        self._key = pd.key_of(self._rows[row].text)
        self.table.set_active_row(row)
        self._idle()

    def chosen(self):
        """The Entry of the highlighted row, or of the word in the box when the list does not show it (an
        excluded one, #481); None."""
        entry = next((e for e in self._rows if pd.key_of(e.text) == self._key), None)
        if entry is None and self._key is not None and self._key == self._typed_key:
            entry = self._known(self._typed())
        return entry

    def _menu_at(self, pos):
        row = self.table.row_at(pos)
        if row < 0:                     # the keyboard's menu key: the chosen row
            row = self.table.active_row()
            if row is None:
                return
            pos = self.table.cell_rect(row, 1).center().toPoint()
        self._choose(row)
        entry = self.chosen()
        told = self._told(entry.text)
        for name, shown in (('tell', not told), ('quiet', told),
                            ('include', entry.blocked), ('exclude', not entry.blocked)):
            self.menu_actions[name].setVisible(shown)
        self.menu.popup(self.table.mapToGlobal(QPoint(pos)))

    # -- changes of the configuration ------------------------------------------------------------------
    def _store(self, change, lists=True):
        """Run `change`, which changes the configuration, one of its `lists` or a switch; False after
        saying why it could not."""
        try:
            change()
        except word_lists.NoRoomError:
            raise
        except ProfileListError as error:
            self._say(tr(PROFILE_WORDS).format(profile=error.args[0]))
        except ConfigReadOnlyError:
            self._say(tr(CONFIG_NEWER))
        except ConfigUnreadableError:
            self._say(tr(CONFIG_UNREADABLE))
        except OSError:
            self._say(tr(CONFIG_IO))
        else:
            self._config_stamp = pd.file_stamp(app_paths.user_config_path())
            if lists:
                self.listsChanged.emit()
            return True
        return False

    def _switched(self, on):
        if self._showing:
            return
        word = self.sender().property('word')
        self._tell(word) if on else self._quiet(word)

    def _menu_tell(self):
        self._tell(self.chosen().text)

    def _menu_quiet(self):
        self._quiet(self.chosen().text)

    def _locked(self, word):
        """Say that a profile sets the hotwords, and True, when one does."""
        profile = ConfigManager.profile_setting(word_lists.HOTWORDS)
        if profile:
            self._say(tr(PROFILE_WORD).format(profile=profile, word=word))
        return bool(profile)

    def _excluded(self, word):
        return any(e.blocked and pd.key_of(e.text) == pd.key_of(word) for e in self.answer.entries)

    def _tell(self, word):
        if not self._locked(word):
            added = []
            try:
                if self._store(lambda: added.append(word_lists.tell(
                        word, self._counter(word), self._limit_of_words().cap))):
                    self._touch(word)
                    if self._excluded(word):
                        self._include_told(word, stored=not added[0])
                    else:       # the answer may be old: the file is asked (#447)
                        took = self._include_if_excluded(word)
                        self._undo = functools.partial(self._undo_told, word, added[0], took)
                        self._say_told(tr(NOW_TOLD).format(word=word), word)
            except word_lists.NoRoomError:
                self._no_room(word)
        self._show_words()

    def _include_told(self, word, taken=None, stored=False):
        """The model is told an excluded word now, so the dictionary takes it again. The sentence and
        its 「復原」 come with the answer."""
        self._undo = None
        self._say(tr(NOW_TOLD).format(word=word))
        self.refresh(Change('tell', word, None, taken, stored))
        self._pending[self._asked] = self._mark(word)

    # A switch can be clicked before the worker has answered, so what `_excluded` says can be old (#447).
    # The one worker does the jobs in the order of the clicks, so it decides against what is stored then.
    def _include_if_excluded(self, word, taken=None):
        """The model is told `word` now: include it again if the dictionary excludes it. Returns a list
        that the worker fills with the earlier Hand when it did."""
        if callable(self._dictionary):
            self._dictionary = self._dictionary()
        took = []
        self._including[pd.key_of(word)] = None
        try:
            self._executor.submit(self._include_job, self._dictionary, word, took,
                                  (taken, self._mark(word)), self._include_relay)
        except RuntimeError:        # shut down with the page
            pass
        return took

    @staticmethod
    def _include_job(dictionary, word, took, back, relay):
        """On the worker thread. `back`: how a tell that cannot be kept is taken back."""
        try:
            before = dictionary.include_excluded(word)
        except pd.HandFileError as error:
            relay.deliver((word, False, error.reason, back))
            return
        except Exception as error:
            log.error('the dictionary could not be changed: %s', type(error).__name__)
            relay.deliver((word, False, 'io', back))
            return
        if before is not None:
            took.append(before)
        relay.deliver((word, before is not None, None, back))

    @staticmethod
    def _exclude_again_job(dictionary, word, took, relay):
        """On the worker thread, after the `_include_job` that filled `took`."""
        if not took:
            return
        try:
            dictionary.undo(word, took[0])
        except pd.HandFileError as error:
            relay.deliver((word, False, error.reason, None))
            return
        except Exception as error:
            log.error('the dictionary could not be changed: %s', type(error).__name__)
            relay.deliver((word, False, 'io', None))
            return
        relay.deliver((word, True, None, None))

    def _included(self, result):
        word, changed, reason, back = result
        key = pd.key_of(word)
        if changed:
            self.refresh()
        if changed and back is not None and key in self._including:
            self._including[key] = self._asked
        else:
            self._including.pop(key, None)
        if reason is None:
            return
        if back is None:
            self._say(tr(PROBLEMS[reason]))
        else:
            taken, mark = back
            self._hotword_failed(Change('tell', word, None, taken), reason, mark)

    def _undo_told(self, word, added, took):
        """Take back one switching on: the hotword if the click added it, and the inclusion if it
        needed one."""
        if added and not self._undo_tell(word):
            return False
        self._including.pop(pd.key_of(word), None)
        try:
            self._executor.submit(self._exclude_again_job, self._dictionary, word, took,
                                  self._include_relay)
        except RuntimeError:
            pass
        return True

    def _quiet(self, word):
        if not self._locked(word):
            taken = self._take_out(word)
            if taken is not None:
                self._touch(word)
                self._undo = functools.partial(self._undo_switched_off, taken)
                self._say(tr(NOT_TOLD).format(word=word), 'undo')
                if taken.items:     # else nothing was told: an exclusion made meanwhile stays (#447)
                    self._keep(word, taken=taken)
        self._show_words()

    def _take_out(self, word):
        """What `word_lists.take_out` took, or None after saying why it could not."""
        out = []
        return out[0] if self._store(lambda: out.append(word_lists.take_out(word))) else None

    def _keep(self, word, taken=None, new=None, scope=None):
        """A word the model is no longer told stays in the dictionary: one that only the hotwords
        named would be gone with the next look at the sources. The rest says how to take the switching
        off back when that cannot be stored (see `Keep`)."""
        entry = next((e for e in self.answer.entries if pd.key_of(e.text) == pd.key_of(word)), None)
        old = self.answer.number != self._asked     # then only the worker knows (#447)
        if old or entry is not None and (entry.origins == (pd.SETTINGS,) or entry.outlived):
            word = entry.text if entry is not None else word
            self.refresh(Change('keep', word, None, None))
            self._keeps[self._asked] = Keep(word, taken, new, scope, self._mark(word),
                                            new and self._mark(new))

    def _keep_failed(self, keep, reason):
        """The model is no longer told `keep.word` and the dictionary did not take it: tell it again,
        so that nothing has happened. Never over something the user did since."""
        key = pd.key_of(keep.word)
        if word_lists.told(keep.word) or any(pd.key_of(k.word) == key for k in self._keeps.values()):
            return          # told again, or a later switching off has its own answer to come
        if self._mark(keep.word) == keep.mark and self._take_back(keep):
            self.refresh()
            self._show_words()
            self._say(tr(PROBLEMS[reason]))
        else:
            self._lost.append(keep.word)
            self._show_words()
            self._say(tr(NOT_KEPT).format(word=tr(BETWEEN).join(self._lost)))

    def _take_back(self, keep):
        """False when the configuration could not be written."""
        if keep.scope is not None:
            return self._undo_scope(*keep.scope)
        if keep.new is not None and self._mark(keep.new) == keep.new_mark \
                and not self._undo_tell(keep.new):
            return False
        return self._undo_quiet(keep.taken)

    def _touch(self, *words):
        """The user changed what the model is told of these words."""
        self._lost = []
        self._touched.update(pd.key_of(w) for w in words)

    def _mark(self, word):
        return self._scoped, self._touched[pd.key_of(word)]

    def _undo_tell(self, word):
        return self._take_out(word) is not None

    def _undo_quiet(self, taken):
        return self._store(functools.partial(word_lists.put_back, taken))

    def _undo_switched_off(self, taken):
        """「復原」 of a switching off: the words are told again, and none of them stays excluded."""
        if not self._undo_quiet(taken):
            return False
        for _index, word in taken.items:
            self._include_if_excluded(word)
        return True

    # -- no room: another word instead ---------------------------------------------------------------
    def _no_room(self, word):
        """Offer to switch off the words that are used least and whose room is enough."""
        weights = {pd.key_of(e.text): (e.uses + e.corrections, e.weight) for e in self.answer.entries}
        words = self._sent(hotwords())
        offers = []
        for old in sorted(words, key=lambda w: weights.get(pd.key_of(w), (0, 0.0))):
            rest = [w for w in words if w != old] + [word]
            if self._count(config_models.items_text(rest)) <= self._limit_of_words().cap:
                offers.append(old)
            if len(offers) == SWAPS:
                break
        self._swap = word
        for button, old in zip(self.swap_buttons, offers):
            button.setText(old)
        self._say(tr(NO_ROOM if offers else NO_ROOM_AT_ALL).format(word=word),
                  *(f'swap{i}' for i in range(len(offers))))

    def _swap_clicked(self):
        old, word = self.sender().text(), self._swap
        taken = self._take_out(old)
        if taken is None:
            return
        try:
            stored = self._store(functools.partial(word_lists.tell, word, self._counter(word),
                                                   self._limit_of_words().cap))
        except word_lists.NoRoomError:      # the list grew meanwhile
            stored = False
            self._no_room(word)
        if stored:
            self._touch(old, word)
            if self._excluded(word):
                self._include_told(word, taken)
            else:
                took = self._include_if_excluded(word, taken)
                self._undo = functools.partial(self._undo_swap, word, taken, took)
                self._say_told(tr(SWAPPED).format(word=word, old=old), word)
            self._keep(old, taken=taken, new=word)
        else:
            self._undo_quiet(taken)
        self._show_words()

    def _undo_swap(self, word, taken, took):
        return self._undo_told(word, True, took) and self._undo_switched_off(taken)

    # -- the list of one model -----------------------------------------------------------------------
    def _scope_toggled(self, on):
        if self._showing:
            return
        before = hotwords()
        _source, model, _profile = ConfigManager.get_scope(word_lists.HOTWORDS)
        profile = ConfigManager.profile_setting(word_lists.HOTWORDS)
        if profile:
            self._say(tr(PROFILE_WORDS).format(profile=profile))
        elif model is None:
            self._say(tr(NO_MODEL))
        elif self._store(functools.partial(self._set_scope, 'model' if on else 'global')):
            self._scoped, self._lost = self._scoped + 1, []
            self._undo = functools.partial(self._undo_scope, on, model.family, before)
            self._say(tr(SCOPE_ON if on else SCOPE_OFF), 'undo')
            for word in before:
                if not word_lists.told(word):
                    self._keep(word, scope=(on, model.family, before))
            self._check_list_brought_in()
        self._show_words()

    @staticmethod
    def _set_scope(scope):
        with ConfigManager.saved_change():
            ConfigManager.set_scope(word_lists.HOTWORDS, scope)

    def _undo_scope(self, was_on, model, words):
        def back():
            with ConfigManager.saved_change():
                if was_on:
                    ConfigManager.reset_to_global(word_lists.HOTWORDS)
                else:
                    ConfigManager.set_model_override(model, word_lists.HOTWORDS, words)
        if not self._store(back):
            return False
        self._check_list_brought_in()
        return True

    # The other list was made earlier, so an exclusion is newer than it (#447): what the user decided last
    # wins. A word that was told after it was excluded is not excluded any more. When the order cannot be
    # known (a list edited by hand), the exclusion wins.
    def _check_list_brought_in(self):
        """Ask the worker which words of the list in use now are excluded."""
        if callable(self._dictionary):
            self._dictionary = self._dictionary()
        try:
            self._executor.submit(self._excluded_job, self._dictionary, hotwords(), Counter(self._touched),
                                  self._list_relay)
        except RuntimeError:        # shut down with the page
            pass

    @staticmethod
    def _excluded_job(dictionary, words, touched, relay):
        """On the worker thread. `touched`: `_touched` when it was asked."""
        try:
            keys = {pd.key_of(h.text) for h in dictionary.hands.read() if h.state == pd.BLOCKED}
        except pd.HandFileError:
            return                  # a file that cannot be read excludes nothing
        except Exception as error:
            log.error('the dictionary could not be read: %s', type(error).__name__)
            return
        excluded = [w for w in words if pd.key_of(w) in keys]
        if excluded:
            relay.deliver((excluded, touched))

    def _leave_out_excluded(self, result):
        words, touched = result
        gone = False
        for word in words:
            key = pd.key_of(word)
            # one that the user has switched meanwhile is left alone: that is newer
            if self._touched[key] == touched[key] and word_lists.told(word):
                gone = self._take_out(word) is not None or gone
        if gone:
            self.refresh()
            self._show_words()

    # -- changes of the dictionary --------------------------------------------------------------------
    def _exclude(self):
        self._change_chosen('block')

    def _include(self):
        self._change_chosen('restore')

    def _change_chosen(self, what):
        entry = self.chosen()
        if entry is None:
            self._idle()
            return
        if (what, pd.key_of(entry.text), self._mark(entry.text)) in self._changes.values():
            return                  # it is on its way: a second one would have nothing to take back
        taken = None
        if what != 'restore' and word_lists.told(entry.text):
            if self._locked(entry.text):    # the model would go on being told
                return
            taken = self._take_out(entry.text)
            if taken is None:
                return
        self._touch(entry.text)
        self._including.pop(pd.key_of(entry.text), None)
        self.refresh(Change(what, entry.text, None, taken))
        if self._typed_key == pd.key_of(entry.text):
            self._to_reveal = self._typed_key
            self.word_box.setText('')       # done with the word that was typed: the whole list again

    def _respell(self, word):
        """A new spelling of a word the model is told: the hotword first, then the dictionary."""
        if self._locked(word):
            return
        taken = []
        try:
            stored = self._store(lambda: taken.append(
                word_lists.respell(word, self._counter(word), self._limit_of_words().cap)))
        except word_lists.NoRoomError:     # no swaps: the word itself would be among them
            self._say(tr(NO_ROOM_AT_ALL).format(word=word))
            return
        if stored:
            self._touch(word)
            self.refresh(Change('respell', word, None, taken[0]))
            self._pending[self._asked] = self._mark(word)
            self.word_box.setText('')

    def _hotword_failed(self, change, reason, mark):
        """The configuration was written for a new spelling or for a word that was excluded, and the
        dictionary did not take it: the configuration goes back, unless the user did something with
        the word since."""
        if change.word not in hotwords() or self._mark(change.word) != mark:
            return
        respelled = change.what == 'respell'
        if self._unhear(change):
            self.refresh()
            self._show_words()
            self._say(tr(PROBLEMS[reason]))
        else:
            self._show_words()
            self._say(tr(SPELLED_ONLY_MODEL if respelled else TOLD_ONLY_MODEL).format(
                word=change.word))

    def _unhear(self, change):
        """Take the change of the hotwords behind a 'respell' or a 'tell' back; False when the
        configuration could not be written."""
        if change.what == 'respell':
            return self._store(functools.partial(word_lists.unspell, change.word, change.taken))
        return (change.stored or self._undo_tell(change.word)) and (change.taken is None
                                                                    or self._undo_quiet(change.taken))

    def _undo_change(self, change):
        if change.what in ('respell', 'tell'):
            if not self._unhear(change):
                return False
        elif change.taken is not None and not self._undo_quiet(change.taken):
            return False
        if change.what == 'tell':
            self.refresh(Change('untell', change.word, change.before, None))
        else:
            self.refresh(Change('undo', change.word, change.before,
                                change.taken if change.what == 'block' else None))
        return True

    def add(self):
        """The button and Enter. A word that is there already is not added: the strip says so (#481)."""
        word = self._typed()
        if not word:
            self._say(tr(TYPE_FIRST))
            self.word_box.field.setFocus()
        elif self._known(word) is not None:
            self._key = self._typed_key     # Enter is newer than a clicked row
            self._mark_chosen()
            self._idle()
        else:
            self._store_word(word)

    def _store_word(self, word):
        """Add `word`, or give the word that is there this spelling."""
        problem = validate_comma_item((word,))      # the hotwords are joined with commas
        if problem:
            self._say(problem)
        elif any(pd.key_of(w) == pd.key_of(word) and w != word for w in hotwords()):
            self._respell(word)
        else:                       # a new word, or a new spelling of a known one
            self.refresh(Change('add', word, None, None))
            self.word_box.setText('')

    def undo(self):
        """Take back the last change, once."""
        if self._drop_stale_undo():
            self._show_words()
            return
        change, self._undo = self._undo, None
        if change is not None and change():
            self._say(tr(UNDONE))
        self._show_words()
        self._show_rules()

    # -- suggestions ------------------------------------------------------------------------------------
    def _show_suggestions(self):
        if self.answer is None:
            return
        words = []
        if self.answer.room is not None and self._can_count() \
                and not ConfigManager.profile_setting(word_lists.HOTWORDS):
            words = [e.text for e in pd.suggest_vocabulary(
                self.answer.entries, self._sent(hotwords()), self._count, self._limit_of_words().cap,
                SUGGESTED).entries]
        self._suggested = words
        for button, word in zip(self.suggestion_buttons, self._suggested):
            button.setText(word)
        self._lay_suggestions()

    def _lay_suggestions(self):
        """In a narrow page one row of them with a button for the rest: the table must stay in view."""
        count = total = len(self._suggested)
        if total and not self._all_suggested \
                and self.area.width() < theme.px(NARROW_EM, self._base):
            self.more_suggestions.setText(tr(MORE_WORDS).format(count=total))
            widths = [b.sizeHint().width() + self._gap for b in self.suggestion_buttons[:total]]
            room = self._room() + self._gap
            if sum(widths) > room:
                room -= self.more_suggestions.sizeHint().width() + self._gap
                while count > 1 and sum(widths[:count]) > room:
                    count -= 1
        for index, button in enumerate(self.suggestion_buttons):
            button.setVisible(index < count)
        self.more_suggestions.setText(tr(MORE_WORDS).format(count=total - count))
        self.more_suggestions.setVisible(total > count)
        self.suggestions.setVisible(total > 0)

    def _show_all_suggestions(self):
        first = next(b for b in self.suggestion_buttons if b.isHidden())
        self._all_suggested = True
        self._lay_suggestions()
        first.setFocus()            # the button that had the focus is gone

    def _suggestion_clicked(self):
        self._tell(self.sender().text())

    # -- the replacements ------------------------------------------------------------------------------
    def _show_rules(self):
        """The stored rules in the editor, unless it shows them already."""
        rules = replacements()
        profile = ConfigManager.profile_setting(word_lists.REPLACEMENTS)
        self.profile_rules.setText(tr(PROFILE_RULES).format(profile=profile) if profile else '')
        self.profile_rules.setVisible(bool(profile))
        self.rules.setEnabled(not profile)
        if rules != self._rules:        # a rule being typed is not taken away by a visit
            self._rules = rules
            self.rules.set_value(list(rules))

    def _rules_changed(self):
        wanted = config_models.list_items(self.rules.value())
        if wanted == self._rules:
            return
        if not self.rules.is_valid():
            self._say(tr(RULE_BAD).format(problem=self.rules.error()))
            return
        shown = self._rules
        self._rules = wanted
        if self._store(functools.partial(self._save_rules, shown, wanted)):
            self._undo = functools.partial(self._store, functools.partial(
                self._save_rules, wanted, shown))
            self._say(tr(RULE_SAVED), 'undo')
            self._undo_list = None      # the replacements are not a model's
        self._show_rules()          # as stored: not at all, or with what someone else added

    @staticmethod
    def _save_rules(shown, wanted):
        word_lists.change_rules(shown, wanted)
