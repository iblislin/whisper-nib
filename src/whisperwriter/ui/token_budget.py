# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The token counters of the settings window (rc.6 item 5): under the initial prompt and the
hotwords, "N / 223 tokens used, M left", counted with the tokenizer of the configured model
(`prompt_budget`, the one counting function the vocabulary tool shares), and one line for the
two together under the last of them.

A field gets a counter by declaring `ui(token_budget='end' | 'start')` in the config models
(the end of an over-long text the model keeps; a mapping {backend: end} where the backends
differ, resolved by `prompt_budget.kept_end` against the backend shown in the window, and to no
named end in API mode, #73); `openai_unsupported=True` marks a field whose
text api.openai.com does not receive. The window never names a setting.
"""
import os
import threading
import time

from PySide6.QtCore import QCoreApplication, QObject, QTimer, Signal

from whisperwriter import config_models
from whisperwriter import prompt_budget
from whisperwriter.i18n import QT_TRANSLATE_NOOP, translate
from whisperwriter.ui.widgets.colour import set_note
from whisperwriter.ui.widgets.worker_relay import WorkerRelay, reemit

COUNT_DEBOUNCE_MS = 250       # how long after the last keystroke the counters are recomputed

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
TOKENS_CANNOT_COUNT =QT_TRANSLATE_NOOP('token_budget', 'Cannot count: {reason}')
TOKENS_NOT_SENT = QT_TRANSLATE_NOOP(
    'token_budget', 'Hotwords are not sent to api.openai.com: its API has no such field')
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


OVER_SOURCES = {
    'end': TOKENS_OVER_END_KEPT,
    'start': TOKENS_OVER_START_KEPT,
    prompt_budget.KEPT_BY_SERVER: TOKENS_OVER_SERVER_KEPT,
}


def token_note(used, kept, cap=prompt_budget.PROMPT_CAP):
    """(text, level) of one field's counter line; `kept` is the end the model keeps ('end' or
    'start', `prompt_budget.kept_end`; 'server' when the server's engine decides). `cap` is what
    this text can have: less than the model's 223 when another text comes first (#315)."""
    if not cap:
        return translate('token_budget', TOKENS_NO_ROOM), 'error' if used else 'normal'
    level = prompt_budget.level(used, cap)
    facts = {'used': used, 'cap': cap, 'left': max(cap - used, 0), 'over': max(used - cap, 0)}
    if used > cap:
        source = OVER_SOURCES[kept]
    elif level == 'error':
        source = TOKENS_NEARLY_FULL
    else:
        source = TOKENS_USED
    return translate('token_budget', source).format(**facts), level


def token_total_note(total):
    """(text, level) of the line for the two together."""
    level = prompt_budget.level(total)
    return translate('token_budget', TOGETHER[level]).format(
        total=total, recommended=prompt_budget.RECOMMENDED_TOTAL,
        window=prompt_budget.MAX_LENGTH), level


class TokenBudget(QObject):
    """Live token counters for the settings that declare `token_budget`.

    A change of a counted text, or of what decides the tokenizer or whether the hotwords are
    sent (`prompt_budget.CONTEXT_SETTINGS`), restarts a debounce timer; when it fires the count
    runs on a worker thread (loading the tokenizer file can take a moment) and its result is
    applied on the GUI thread, unless a later edit has superseded it. Without a tokenizer the
    line says why instead of showing a number.
    """

    computed = Signal(int, object)    # (sequence, result) of a count, emitted on the GUI thread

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
        watched = list(self.items) + [
            window.settings[path] for path in prompt_budget.CONTEXT_SETTINGS.values()
            if path in window.settings]
        for setting in watched:
            for signal in setting.changed_signals():
                signal.connect(self.schedule)
        self.schedule()

    def schedule(self, *_):
        self.timer.start()

    def snapshot(self):
        """What the worker needs, read on the GUI thread."""
        shown = self.window.shown_value
        paths = prompt_budget.CONTEXT_SETTINGS
        use_api = bool(shown(paths['use_api']))
        sends = prompt_budget.hotwords_sent(use_api, shown(paths['base_url']))
        backend = shown(paths['backend'])
        if backend == 'whispercpp':
            model_path, model_name = shown(paths['whispercpp_model_path']), None
            model_dir = os.path.dirname(model_path) if model_path else None
        else:
            model_path, model_name = shown(paths['model_path']), shown(paths['model'])
            model_dir = prompt_budget.ctranslate2_model_dir(model_path)
        metas = {**{s.path: s.meta for s in self.items}, **self.elsewhere}
        return {
            # a list setting (the hotwords) is counted as the string the model is given
            'texts': {path: (config_models.items_text(shown(path)) if meta.get('list')
                             else shown(path)) for path, meta in metas.items()},
            'unsent': {path for path, meta in metas.items() if meta.get('openai_unsupported')
                       and not sends},
            # the end each counted text keeps, for the backend shown now (#73)
            'kept': {path: prompt_budget.kept_end(meta['token_budget'], backend, use_api)
                     for path, meta in metas.items()},
            # the text that comes first in the same prompt (#315). A server's engine is not known:
            # there each text is held against the whole cap
            'after': {} if use_api else {path: meta['budget_after'] for path, meta in metas.items()
                                         if meta.get('budget_after')},
            'model_dir': model_dir,
            'model_name': model_name,
            'leading_space': prompt_budget.leading_space(use_api, backend),
        }

    def count_if_shown(self):
        """The debounce ended: count now if the window is shown, else when it is (#3).

        Loading the tokenizer (`tokenizers.Tokenizer.from_file`) holds the GIL for 0.1-0.35 s
        on the worker thread. The window is built at start-up into the tray, where nobody sees
        the counters, and that load stalled the GUI thread and the audio callback (input
        overflows during the first dictation)."""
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
        """On the worker thread: count every shown text with the model's tokenizer. Static on
        purpose: it holds neither this object nor the window (#131, #134)."""
        result = {'unsent': snapshot['unsent'], 'kept': snapshot['kept'],
                  'after': snapshot['after'], 'counts': {}, 'reason': None}
        try:
            tokenizer = prompt_budget.tokenizer_for(snapshot['model_dir'], snapshot['model_name'])
            for path, text in snapshot['texts'].items():
                if path not in snapshot['unsent']:
                    result['counts'][path] = prompt_budget.count_tokens(
                        text, tokenizer,
                        # a text behind another one gets a space from every engine
                        snapshot['leading_space'] or path in snapshot['after'])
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
        unsent = result.get('unsent', set())
        reason = result.get('reason')
        counts = result.get('counts', {})
        kept = result.get('kept', {})
        after = result.get('after', {})

        def room(path):
            first = counts.get(after[path], 0) if path in after else 0
            return max(prompt_budget.PROMPT_CAP - first, 0)
        for setting in self.items:
            note = self.notes[setting.path]
            if setting.path in unsent:
                set_note(note, translate('token_budget', TOKENS_NOT_SENT))
            elif reason:
                set_note(note, translate('token_budget', TOKENS_CANNOT_COUNT).format(
                    reason=translate('prompt_budget', reason)))
            elif setting.path in counts:
                set_note(note, *token_note(counts[setting.path], kept[setting.path],
                                           room(setting.path)))
        if self.total_note is not None:
            shown = bool(counts) and not reason
            self.total_note.setVisible(shown)
            if shown:
                # what the model really reads: a text over its cap is cut to it
                set_note(self.total_note, *token_total_note(
                    sum(min(count, room(path)) for path, count in counts.items())))

    def flush(self):
        """Count now and wait for the result (tests, and a window that is about to be shown)."""
        self.start_count()
        self.worker.join()
        deadline = time.monotonic() + 5
        while self.applied != self.sequence and time.monotonic() < deadline:
            QCoreApplication.processEvents()
