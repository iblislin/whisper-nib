# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The token counters of the settings window (rc.6 item 5): under the initial prompt and the
hotwords, "N / 223 tokens used, M left", counted with the tokenizer of the configured model
(`prompt_budget`, the one counting function the vocabulary tool shares), and one line for the
two together under the last of them.

A field gets a counter by declaring `ui(token_budget='prompt' | 'word_list')` in the config models:
the member of model_details.ModelDetails that says how much of the text the model takes, in which
unit and which end of a longer one it keeps, or that it does not take it (#383). A model that does
not say is held to be one of Whisper's (`prompt_budget.room_for`). The window never names a setting.
"""
import os
import threading
import time

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal

from whisperwriter import config_models
from whisperwriter import prompt_budget
from whisperwriter import server_details
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.ui.widgets.colour import set_note
from whisperwriter.ui.widgets.worker_relay import WorkerRelay, reemit

COUNT_DEBOUNCE_MS = 250       # how long after the last keystroke the counters are recomputed
START_PROMPT = 'start_prompt'       # the feature of whisper-server that reads the initial prompt (#315)

TOKENS_USED = QT_TRANSLATE_NOOP('token_budget', '{used} / {cap} tokens used, {left} left')
TOKENS_NEARLY_FULL = QT_TRANSLATE_NOOP(
    'token_budget', '{used} / {cap} tokens used, {left} left: almost full')
TOKENS_OVER_END_KEPT = QT_TRANSLATE_NOOP(
    'token_budget',
    '{used} / {cap} tokens used, {over} over: the start is dropped, only the last {cap} tokens '
    'are kept')
TOKENS_OVER_START_KEPT = QT_TRANSLATE_NOOP(
    'token_budget',
    '{used} / {cap} tokens used, {over} over: the words at the end are dropped, only the first '
    '{cap} tokens are kept; put the important words first')
TOKENS_OVER_SERVER_KEPT = QT_TRANSLATE_NOOP(
    'token_budget', 'Over {cap} tokens: which part the server keeps depends on its engine.')
TOKENS_NO_ROOM = QT_TRANSLATE_NOOP(
    'token_budget', 'The words of the Dictionary fill the prompt: no token is left for this text.')
TOKENS_CANNOT_COUNT = QT_TRANSLATE_NOOP('token_budget', 'Cannot count: {reason}')
CHARACTERS_USED = QT_TRANSLATE_NOOP('token_budget', '{used} / {cap} characters used, {left} left')
CHARACTERS_NEARLY_FULL = QT_TRANSLATE_NOOP(
    'token_budget', '{used} / {cap} characters used, {left} left: almost full')
CHARACTERS_OVER_END_KEPT = QT_TRANSLATE_NOOP(
    'token_budget',
    '{used} / {cap} characters used, {over} over: the start is dropped, only the last {cap} '
    'characters are kept')
CHARACTERS_OVER_START_KEPT = QT_TRANSLATE_NOOP(
    'token_budget',
    '{used} / {cap} characters used, {over} over: the words at the end are dropped, only the first '
    '{cap} characters are kept; put the important words first')
CHARACTERS_OVER_SERVER_KEPT = QT_TRANSLATE_NOOP(
    'token_budget', 'Over {cap} characters: which part the server keeps depends on its engine.')
NOT_TAKEN = QT_TRANSLATE_NOOP(
    'token_budget', 'The model in use does not read this text, so it has no effect.')
NOT_WITH_THIS_SERVER = QT_TRANSLATE_NOOP(
    'token_budget', 'This whisper-server does not read this text. The one that comes with WhisperNib does.')
TOKENS_TOGETHER = QT_TRANSLATE_NOOP(
    'token_budget',
    'Together {total} tokens. Staying within about {recommended} is recommended: the same '
    '{window}-token window also holds the text the model writes.')
TOKENS_TOGETHER_OVER = QT_TRANSLATE_NOOP(
    'token_budget',
    'Together {total} tokens, over the recommended {recommended}: the same {window}-token window '
    'also holds the text the model writes.')
TOKENS_TOGETHER_FAR_OVER = QT_TRANSLATE_NOOP(
    'token_budget',
    'Together {total} tokens, far over the recommended {recommended}: the same {window}-token '
    'window also holds the text the model writes. Shorten the prompt, or switch off a few words in '
    'the Dictionary.')
TOGETHER = {'normal': TOKENS_TOGETHER, 'warning': TOKENS_TOGETHER_OVER,
            'error': TOKENS_TOGETHER_FAR_OVER}


# By whether the unit is characters: the line, the one of a text that nearly fills its room, and of one
# that is too long by the end that is kept.
USED_SOURCES = {False: TOKENS_USED, True: CHARACTERS_USED}
NEARLY_FULL_SOURCES = {False: TOKENS_NEARLY_FULL, True: CHARACTERS_NEARLY_FULL}
OVER_SOURCES = {
    False: {'end': TOKENS_OVER_END_KEPT, 'start': TOKENS_OVER_START_KEPT,
            prompt_budget.KEPT_BY_SERVER: TOKENS_OVER_SERVER_KEPT},
    True: {'end': CHARACTERS_OVER_END_KEPT, 'start': CHARACTERS_OVER_START_KEPT,
           prompt_budget.KEPT_BY_SERVER: CHARACTERS_OVER_SERVER_KEPT},
}


def token_note(used, kept, cap=prompt_budget.PROMPT_CAP, characters=False):
    """(text, level) of one field's counter line; `kept` and `characters` as in prompt_budget.Room.
    `cap` is what this text can have: less than the model's limit when another text comes first
    (#315)."""
    if not cap:
        return translate('token_budget', TOKENS_NO_ROOM), 'error' if used else 'normal'
    level = prompt_budget.level(used, cap)
    facts = {'used': used, 'cap': cap, 'left': max(cap - used, 0), 'over': max(used - cap, 0)}
    if used > cap:
        source = OVER_SOURCES[characters][kept]
    elif level == 'error':
        source = NEARLY_FULL_SOURCES[characters]
    else:
        source = USED_SOURCES[characters]
    return translate('token_budget', source).format(**facts), level


def token_total_note(total, cap=prompt_budget.PROMPT_CAP):
    """(text, level) of the line for the two together, in tokens; the model's window is twice the room
    for a prompt and two more, for every Whisper model."""
    level = prompt_budget.level(total, cap)
    return translate('token_budget', TOGETHER[level]).format(
        total=total, recommended=cap * prompt_budget.ORANGE_ABOVE // 100,
        window=2 * (cap + 1)), level


class TokenBudget(QObject):
    """Live token counters for the settings that declare `token_budget`.

    A change of a counted text, or of what decides the model (`prompt_budget.CONTEXT_SETTINGS`, the
    answer of a server, another engine), restarts a debounce timer; when it fires the count
    runs on a worker thread (loading the tokenizer file can take a moment) and its result is
    applied on the GUI thread, unless a later edit has superseded it. Without a tokenizer the
    line says why instead of showing a number.
    """

    computed = Signal(int, object)    # (sequence, result) of a count, emitted on the GUI thread
    serverAnswered = Signal()         # server_details.tell

    def __init__(self, window, parent=None):
        super().__init__(parent or window)
        self.window = window
        self.items = [s for s in window.settings.values() if s.meta.get('token_budget')]
        # texts of the same prompt that another page edits (`edited_in`, #224: the hotwords): no
        # counter of their own here, but part of the sum
        self.elsewhere = {path: config_models.field_meta(path.split('.'))
                          for path in getattr(window, 'links', ())
                          if config_models.field_meta(path.split('.')).get('token_budget')}
        self.notes = {s.path: s.field.add_note() for s in self.items}
        for setting in self.items:
            self.notes[setting.path].setObjectName(f'{setting.prefix}_token_note')
        self.total_note = self.items[-1].field.add_note() if self.items else None
        if self.total_note is not None:
            self.total_note.setObjectName('token_total_note')
            self.total_note.hide()      # until there is something to add up
        self.sequence = 0
        self.applied = 0
        self.worker = None                # the thread of the last count (`thread()` is QObject's)
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(COUNT_DEBOUNCE_MS)
        self.timer.timeout.connect(self.count_if_shown)
        self.pending = False              # a count the hidden window waits to show (#3)
        self.computed.connect(self.apply)
        self._relay = WorkerRelay()       # no parent; the worker sends on it, not on us (#134)
        self._relay.ready.connect(self._from_worker)
        self.serverAnswered.connect(self.schedule)
        server_details.tell(self._relay)
        self.features = None              # what the running whisper-server adds; None: not known
        watched = list(self.items) + [
            window.settings[path] for path in prompt_budget.CONTEXT_SETTINGS.values()
            if path in window.settings]
        for setting in watched:
            for signal in setting.changed_signals():
                signal.connect(self.schedule)
        self.schedule()

    def schedule(self, *_):
        self.timer.start()

    def set_engine(self, engine):
        """Another engine is running, or none (None)."""
        features = getattr(engine, 'features', None)
        if features != self.features:
            self.features = features
            self.schedule()

    def snapshot(self):
        """What the worker needs, read on the GUI thread."""
        shown = self.window.shown_value
        paths = prompt_budget.CONTEXT_SETTINGS
        use_api, model_path = bool(shown(paths['use_api'])), shown(paths['whispercpp_model_path'])
        metas = {**{s.path: s.meta for s in self.items}, **self.elsewhere}
        return {
            # a list setting (the hotwords) is counted as the string the model is given
            'texts': {path: (config_models.items_text(shown(path)) if meta.get('list')
                             else shown(path)) for path, meta in metas.items()},
            'members': {path: meta['token_budget'] for path, meta in metas.items()},
            'after': {path: meta['budget_after'] for path, meta in metas.items()
                      if meta.get('budget_after')},
            'model': {'use_api': use_api, 'base_url': shown(paths['base_url']),
                      'api_model': shown(paths['api_model']), 'model_path': model_path},
            'features': None if use_api else self.features,
            'model_dir': os.path.dirname(model_path) if model_path else None,
            'model_name': None,
            'leading_space': prompt_budget.leading_space(use_api, shown(paths['backend'])),
        }

    def count_if_shown(self):
        """The debounce ended: count now if the window is shown, else when it is (#3).

        Reading the tokenizer is a tenth of a second of work. The window is built at start-up into the
        tray, where nobody sees the counters; until #381 that read also kept every other thread from
        running, and stalled the GUI thread and the audio callback (input overflows during the first
        dictation)."""
        if not self.window.isVisible():
            self.pending = True
            return
        self.start_count()

    def window_shown(self):
        """The window was shown: run the count that waited for it, if any."""
        if self.pending:
            self.start_count()

    def start_count(self):
        self.timer.stop()
        self.pending = False
        self.sequence += 1
        self.worker = threading.Thread(
            target=self.work, args=(self.sequence, self.snapshot(), self._relay), daemon=True)
        self.worker.start()

    @staticmethod
    def work(sequence, snapshot, relay):
        """On the worker thread: what the model takes, and the length of every shown text in its unit.
        Static on purpose: it holds neither this object nor the window (#131, #134)."""
        use_api = snapshot['model']['use_api']
        details = prompt_budget.details_for(**snapshot['model'])
        rooms = {path: prompt_budget.room_for(member, details, use_api)
                 for path, member in snapshot['members'].items()}
        # path -> why the model does not get the text
        unread = {path: NOT_TAKEN for path, room in rooms.items() if room is None}
        if snapshot['features'] is not None and START_PROMPT not in snapshot['features']:
            unread.update({path: NOT_WITH_THIS_SERVER
                           for path, member in snapshot['members'].items() if member == 'prompt'})
        after = {path: first for path, first in snapshot['after'].items()
                 if first not in unread and prompt_budget.in_one_prompt(details, use_api)}
        result = {'rooms': rooms, 'unread': unread, 'after': after, 'counts': {}, 'reason': None}
        try:
            tokenizer = None
            for path, text in snapshot['texts'].items():
                if path in unread:
                    continue
                # a text behind another one gets a space from every engine; one whose limit is said is
                # counted as it is sent
                space = path in after or (snapshot['leading_space'] and not rooms[path].said)
                if rooms[path].characters:
                    text = (text or '').strip()
                    result['counts'][path] = len(text) + (1 if text and space else 0)
                    continue
                if tokenizer is None:
                    tokenizer = prompt_budget.tokenizer_for(snapshot['model_dir'], snapshot['model_name'])
                result['counts'][path] = prompt_budget.count_tokens(text, tokenizer, space)
        except prompt_budget.TokenizerUnavailable as problem:
            result['reason'] = problem.reason
        relay.send('computed', sequence, result)

    def _from_worker(self, message):
        reemit(self, message)

    def apply(self, sequence, result):
        """Show a result, unless a later edit has already started a newer count."""
        if sequence != self.sequence:
            return
        self.applied = sequence
        unread = result.get('unread', {})
        reason = result.get('reason')
        counts = result.get('counts', {})
        rooms = result.get('rooms', {})
        after = result.get('after', {})

        def left_for(path):
            first = counts.get(after[path], 0) if path in after else 0
            return max(rooms[path].cap - first, 0)
        for setting in self.items:
            path, note = setting.path, self.notes[setting.path]
            if path in unread:
                set_note(note, translate('token_budget', unread[path]))
            elif path in counts:
                set_note(note, *token_note(counts[path], rooms[path].kept, left_for(path),
                                           rooms[path].characters))
            elif reason:
                set_note(note, translate('token_budget', TOKENS_CANNOT_COUNT).format(
                    reason=translate('prompt_budget', reason)))
        if self.total_note is not None:
            # the advice is about the window of a Whisper model, so it is given in tokens only
            shown = bool(counts) and not reason and not any(rooms[path].characters for path in counts)
            self.total_note.setVisible(shown)
            if shown:
                # what the model really reads: a text over its cap is cut to it
                set_note(self.total_note, *token_total_note(
                    sum(min(count, left_for(path)) for path, count in counts.items()),
                    min(rooms[path].cap for path in counts)))

    def flush(self):
        """Count now and wait for the result (tests, and a window that is about to be shown)."""
        self.start_count()
        self.worker.join()
        deadline = time.monotonic() + 5
        while self.applied != self.sequence and time.monotonic() < deadline:
            QCoreApplication.processEvents()
