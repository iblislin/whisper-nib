# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The live preview's text, post-processed like the text that will be pasted (#238).

A preview engine gives the raw text of the take so far: a COMMITTED part, which only grows, and a
PROVISIONAL part after it. `PreviewText.update()` runs `transcription.post_process_transcription`'s
steps on it and gives back the two parts to show, where

- the two together are what the whole pipeline makes of the raw text, and
- the first part (drawn as settled text) only ever grows: a character shown in it stays.

A character moves into the first part only when nothing that comes later can change it any more.
So the end of the engine's committed text can stay in the provisional (grey) part a little longer.
Which step makes it wait, and for what:

| step | committed | provisional | what waits, in grey |
|---|---|---|---|
| drop U+FFFD, strip | yes | yes | spaces at the end |
| OpenCC with the keep list | yes | yes | the last SCRIPT_REACH Han characters since the last mark: a phrase may go on; an unfinished kept word; 后, 里 and the like until a character says which script it is (#303) |
| numerals to digits | yes | yes | a numeral until NUMERAL_REACH characters or a mark follow it: its measure word or its range may follow |
| replacements | yes | yes | an end that is the beginning of a rule's left side |
| full-width comma, exclamation to period, collapse | yes | yes | marks at the end: the next mark, or a removed word, may change them |
| CJK-Latin spacing | yes | yes | a # behind a Han character: a digit after it puts a space before it (#319); else nothing: a space is added in front of the next character |
| remove the trailing period | no | yes | the period at the end, which is a mark: it is left out while it is the last character |
| add a trailing space | no | no | nobody sees it; the box collapses spaces |
| lower case | yes | yes | nothing |
| drop a result of only punctuation (#231) | - | - | nothing is shown until there is a word |

A rare dependency is longer than that (a phrase of the OpenCC dictionary with a look-ahead of more
than SCRIPT_REACH: 0.3 % of them, long names mostly). Then what was shown wins: the text goes on
after it, and only the final text corrects it.

Cost: the pipeline runs a few times per update on a window of the raw text, not on the whole take.
The front of a window longer than WINDOW is dropped, and its text kept, where the text made from
the two halves is the text made from the whole. OpenCC runs in this process
(`postprocess.for_preview`): the command line tool takes 0.1 to 0.3 s a call. Everything here runs
on the preview worker's thread, never on the GUI thread. Nothing here logs.

The partials of #66 (streaming_partials) have no committed part; the label shows their last few
characters. `PreviewText.partial()` runs the same steps on the end of their text.
"""
import os
import re

from whisperwriter import numerals
from whisperwriter import postprocess
from whisperwriter import taiwan_script
from whisperwriter import transcription

SCRIPT_REACH = 4        # OpenCC: characters after a character that can still change it (measured, #238)
NUMERAL_REACH = 8       # the same after a Chinese numeral (三點 -> 三點到三點半)
WINDOW = 64             # settled raw characters in the window before its front is dropped
CONTEXT = 16            # settled raw characters that stay in it
WINDOW_WITH_PAREN = 256  # up to here a window waits for the '）' of a '（' in its front
TRIES = 6               # attempts to find the raw text of the settled part, per update
PARTIAL_TAIL = 64       # raw characters of a partial that are processed; the label shows 16

_HAN_TAIL = re.compile(f'[{postprocess._HAN}·]{{1,{SCRIPT_REACH}}}$')
_NUMERAL = re.compile(f'[{numerals.RAW_NUMERAL_CHARS}]+')
_CLAUSE_MARK = re.compile('[，。；：！？,;:!?\n]')
_MARKS = ' \t\n，。：；！？、,:;!?.）�'


def _plain(text):
    """text as the replacement rules are compared here: no spaces, no case."""
    return ''.join(text.split()).lower()


class PreviewText:
    """One take's preview. `options_source()` gives the post_processing settings; it is called once,
    at the first text. Not thread-safe: one worker's thread uses it."""

    def __init__(self, options_source):
        self._source = options_source
        self._options = None
        self._begin()

    def _begin(self):
        self._raw = ''          # the engine's committed text at the last update
        self._start = 0         # the window starts here in it
        self._front = ''        # the text of everything before the window
        self._settled = ''      # the window's settled text
        self._at = 0            # the raw characters of the window it was made from
        self._shown = ('', '')

    def _load(self):
        """The options, and every beginning of a rule's left side or of a kept word."""
        self._options = dict(self._source() or {})
        self._typing = {'add_trailing_space': False,
                        'remove_trailing_period': bool(self._options.get('remove_trailing_period')),
                        'remove_capitalization': bool(self._options.get('remove_capitalization'))}
        self._script = (self._options.get('opencc_config') or 'off') != 'off'
        self._openings = set()
        rules, _problems = postprocess.parse_replacement_rules(self._options.get('replacements'))
        for wrong, _right, _loose in rules:
            word = _plain(wrong)
            # a Latin rule needs a word's end after it, so its whole left side is undecided too
            self._openings.update(word[:n] for n in range(1, len(word) + wrong.isascii()))
        if self._script:
            for kept in postprocess.keep_forms(self._options.get('opencc_keep')):
                word = _plain(kept)
                self._openings.update(word[:n] for n in range(1, len(word)))
        self._longest_opening = max(map(len, self._openings), default=0)

    # -- the previews with a committed part -----------------------------------------------------

    def update(self, committed, provisional):
        """(settled, provisional) to show for the engine's (committed, provisional), or None when
        the screen stays as it is. Two empty texts are the end of an utterance and go through."""
        with postprocess.for_preview():
            shown = self._update(committed or '', provisional or '')
        if shown is None or shown == self._shown:
            return None
        self._shown = shown
        return shown

    def _update(self, committed, provisional):
        if not committed and not provisional:
            shown = self._shown
            self._begin()
            self._shown = shown
            return ('', '')
        if self._options is None:
            self._load()
        if not committed.startswith(self._raw):     # another utterance: the empty one was not sent
            self._begin()
        self._raw = committed
        window = committed[self._start:]
        whole = self._content(window + provisional)
        if not whole.startswith(self._settled):     # a longer dependency: what was shown wins
            self._drop_front(self._at, self._settled)
            window = committed[self._start:]
            whole = self._content(window + provisional)
        self._settle(window, whole)
        settled = self._front + self._settled
        text = transcription.typing_steps(self._front + whole, self._typing)
        if self._at > WINDOW:
            self._shorten(window, provisional, whole)
        if not text or transcription.is_only_punctuation(text):
            return None
        return text[:len(settled)], text[len(settled):]

    def _content(self, raw):
        return postprocess.content_steps(raw, self._options)

    def _settle(self, window, whole):
        """Move the settled part forward to what later sound cannot change."""
        made = self._content(window)
        limit = len(made[:self._opening(made)].rstrip(_MARKS))
        at = self._decided(window)
        for _ in range(TRIES):
            at = len(window[:at].rstrip(_MARKS))
            if at <= self._at:
                return
            text = self._content(window[:at])
            fits = min(limit, len(os.path.commonprefix((text, whole))))
            if len(text) <= fits:
                if len(text) >= len(self._settled):
                    self._settled, self._at = text, at
                return
            at -= len(text) - fits

    def _decided(self, window):
        """How many characters of the raw window no later character can change."""
        end = len(window)
        ends = [end, self._opening(window)]
        if self._script:
            tail = _HAN_TAIL.search(window)
            if tail:
                ends.append(tail.start())
            if self._options.get('opencc_config') in taiwan_script.CONFIGS:
                ends.append(taiwan_script.undecided(window))
        if self._options.get('numerals_to_digits'):
            for run in _NUMERAL.finditer(window, max(0, end - 4 * NUMERAL_REACH)):
                if end - run.end() < NUMERAL_REACH and not _CLAUSE_MARK.search(window, run.end()):
                    ends.append(run.start())
                    break
            # 井字號 and its number become '#420' (#319): the word waits for what follows it
            sign = numerals.SIGN_AT_THE_END.search(window, max(0, min(ends) - 12), min(ends))
            if sign:
                ends.append(sign.start())
        if self._options.get('cjk_latin_spacing'):
            # 看# becomes 看 #4 when a digit comes (#319)
            at = min(ends)
            sign = postprocess.HAN_AND_SIGN_AT_THE_END.search(window, max(0, at - 1), at)
            if sign:
                ends.append(sign.start())
        return min(ends)

    def _opening(self, text):
        """Where the end of text that may be the beginning of a rule's left side starts."""
        # twice the length: the rule's own spaces, and the text's
        for start in range(max(0, len(text) - 2 * self._longest_opening), len(text)):
            if not text[start].isspace() and _plain(text[start:]) in self._openings:
                return start
        return len(text)

    def _drop_front(self, raw_length, text):
        self._start += raw_length
        self._front += text
        self._settled = self._settled[len(text):]
        self._at -= raw_length

    def _shorten(self, window, provisional, whole):
        """Drop the window's front where the two halves make the same text as the whole."""
        last = self._at - CONTEXT
        marks = [mark.end() for mark in _CLAUSE_MARK.finditer(window, 0, last)]
        for at in marks[-1:] + [last]:
            text = self._content(window[:at])
            if (len(text) <= len(self._settled)
                    and text + self._content(window[at:] + provisional) == whole
                    and (text.count('（') <= text.count('）') or self._at > WINDOW_WITH_PAREN)):
                self._drop_front(at, text)
                return

    # -- the partials, without one --------------------------------------------------------------

    def partial(self, text):
        """The text to show for a partial: the end of it, post-processed."""
        text = (text or '')[-PARTIAL_TAIL:]
        if not text.strip():
            return ''
        with postprocess.for_preview():
            if self._options is None:
                self._load()
            text = transcription.typing_steps(self._content(text), self._typing)
        return '' if transcription.is_only_punctuation(text) else text
