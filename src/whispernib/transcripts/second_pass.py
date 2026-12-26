# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The second pass over a transcript (#218, design 8.2): several sentences go to the engine together,
so that the model hears what came before and after, and the better words go back to the lines that
the first pass made. The lines and their times never change; only their words do.

No thread, no Qt and no engine here: live_job sends the requests, the store keeps the result.
"""
import re
import unicodedata
from typing import NamedTuple

import numpy as np

WINDOW_MARGIN_S = 0.5       # kept free, so that the engine does not cut off the last sound
IDLE_FLUSH_S = 10.0         # speech that stopped this long ago does not wait for a full window
# provisional: maintainer's choice. A window that differs by more than this keeps the first pass.
DIFFERENT_LIMIT = 0.5


class Sentence(NamedTuple):
    """One sentence of the first pass: its sound in seconds, its lines as [first_cue, end_cue)."""
    start: float
    end: float
    first_cue: int
    end_cue: int


class SecondPass:
    """
    The sentences that wait for the second pass, and which of them go together.

    The windows depend only on the sentences, not on when somebody asks. So a job that starts
    again with the sentences that were not ``done`` makes the same windows.

    Args:
        window_s (float): the time window of the model (context_window.context_window_s).
        pending: the sentences left from an earlier run, oldest first; Sentence or
            ``[start, end, first_cue, end_cue]`` as the store keeps them.
    """

    def __init__(self, window_s, pending=()):
        self._limit = window_s - WINDOW_MARGIN_S
        self._pending = [Sentence(*s) for s in pending]

    def add(self, sentence: Sentence) -> None:
        """The first pass finished one more sentence."""
        self._pending.append(sentence)

    def next_window(self, now_s, ended) -> list[Sentence] | None:
        """
        The oldest window that is ready, or None. It stays the next one until ``done``.

        A window of one sentence needs no request, because it is the sound that the first pass
        already sent: the caller only calls ``done`` with it.

        Args:
            now_s (float): no later sentence starts before this moment (LiveSegmenter.settled).
                Not the end of the recorded sound: a sentence can be in progress there.
            ended (bool): the recording ended and its last sentence was added.
        """
        if not self._pending:
            return None
        window = [self._pending[0]]
        for s in self._pending[1:]:
            if s.end - window[0].start > self._limit or s.start - window[-1].end >= IDLE_FLUSH_S:
                return window
            window.append(s)
        return window if ended or now_s - window[-1].end >= IDLE_FLUSH_S else None

    def done(self, window) -> float:
        """Forget a window that was reviewed (or needed no request); returns the new reviewed_s."""
        reviewed_s = window[-1].end
        self._pending = [s for s in self._pending if s.end > reviewed_s]
        return reviewed_s


# --- the words back on the lines ------------------------------------------------------------

# Scripts without spaces between words: one character is one unit (Thai to Myanmar, Khmer, kana,
# bopomofo, Han, half-width kana). Raw strings: `re` reads the escapes.
_ONE = (r'\u0e00-\u109f\u1780-\u17ff\u3040-\u312f\u31a0-\u31bf\u31f0-\u31ff\u3400-\u4dbf'
        r'\u4e00-\u9fff\uf900-\ufaff\uff66-\uff9f\U00020000-\U0003ffff')
_LETTER = rf'(?:(?![{_ONE}])[^\W_])'
# A unit: one such character, or a whole word; an apostrophe in a word and the point or comma of a
# number belong to it, as in evalset/mixed_errors.mer_tokens, which counts the errors.
_UNIT = re.compile(rf"(?:(?=[^\W_])[{_ONE}])|{_LETTER}(?:{_LETTER}|[\u0300-\u036f]"
                   rf"|['\u2019](?={_LETTER})|(?<=\d)[.,](?=\d))*")
# After this a new line starts well: a mark of a pause (ASCII ones only before a space).
_PAUSE = re.compile(r'[\u3001\u3002\uff01\uff0c\uff1a\uff1b\uff1f\u2026]|[,.!?:;](?=\s|$)')
_OPENING = ('Ps', 'Pi', 'Sc')       # Unicode categories: brackets, quotes, currency signs

# What it costs to start a line at a place, when the edits alone do not decide.
_AT_PAUSE, _AT_SPACE, _ANYWHERE = 0, 1, 2


def align(first_texts: list[str], second_text: str) -> list[str]:
    """
    Put the text of the second pass on the lines of the first: one text for each line.

    The cuts are those with the fewest edits between each line and its new text, counted in
    characters, with a Latin word or a number as one. Where several are equal, a line rather
    starts after a mark of a pause, then after a space. Joined, the lines are ``second_text``
    again, whitespace aside. A line can become empty: see ``accept``.
    """
    if not first_texts:
        return []
    units = list(_UNIT.finditer(second_text))
    keys = [_key(u.group()) for u in units]
    places = [_place(second_text, a.end(), b.start()) for a, b in zip(units, units[1:])]
    # where a line can start: before unit 0, 1, ... and behind the last one
    at = [0] + [p for p, _ in places] + [len(second_text)] * bool(units)
    price = [_ANYWHERE] + [c for _, c in places] + [_ANYWHERE] * bool(units)
    cuts = [0] + [at[j] for j in _cut(list(map(_units, first_texts)), keys, price)]
    return [second_text[a:b].strip() for a, b in zip(cuts, cuts[1:] + [len(second_text)])]


def accept(first_texts, aligned) -> dict[int, str]:
    """
    The new texts that can be trusted, as ``{place in first_texts: text}``, only where the text
    changes. Empty: keep the first pass.

    A line that would lose all its words keeps its text. When more than DIFFERENT_LIMIT of the
    whole window differs, every line keeps its text: the engine repeated itself or left
    something out.
    """
    before = [_units(t) for t in first_texts]
    after = [_units(t) for t in aligned]
    old, new = sum(before, []), sum(after, [])
    if _distance(old, new) > DIFFERENT_LIMIT * max(len(old), len(new)):
        return {}
    return {i: text for i, (text, words, was) in enumerate(zip(aligned, after, first_texts, strict=True))
            if words and text != was}


def _key(unit):
    """What is compared: case, width and the form of an apostrophe are no difference."""
    return re.sub("['\u2019]", '', unicodedata.normalize('NFKC', unit).lower())


def _units(text):
    return [_key(u) for u in _UNIT.findall(text)]


def _place(text, start, end):
    """(where the next line starts, what that costs) between two units, text[start:end]."""
    gap = text[start:end]
    space = max((i for i, c in enumerate(gap) if c.isspace()), default=None)
    if space is not None:
        cut = space + 1
    else:
        cut = next((i for i, c in enumerate(gap) if unicodedata.category(c) in _OPENING), len(gap))
    if _PAUSE.search(gap[:cut]):
        return start + cut, _AT_PAUSE
    return start + cut, _ANYWHERE if space is None else _AT_SPACE


def _cut(lines, new, price):
    """
    For each line but the first: the index in ``new`` where it starts.

    One Levenshtein table over all lines. Between two lines it has one more row, the step into
    the next line at column j, which costs ``price[j]``. An edit costs more than all these steps
    together, so they only choose between cuts with equally few edits.
    """
    edit = _ANYWHERE * len(lines) + 1
    steps = []                      # a unit of the first pass, or None: into the next line
    for i, line in enumerate(lines):
        steps += [None] * (i > 0) + line
    rows = _table(steps, new, edit, price)
    cuts, j = [], len(new)
    for s in range(len(steps), 0, -1):
        unit, here, above = steps[s - 1], rows[s], rows[s - 1]
        while True:
            if unit is None:
                if here[j] == above[j] + price[j]:
                    cuts.append(j)
                    break
            elif j and here[j] == above[j - 1] + edit * (unit != new[j - 1]):
                j -= 1
                break
            elif here[j] == above[j] + edit:
                break
            j -= 1                  # new[j] is an insertion: it stays on the line it follows
    return cuts[::-1]


def _distance(old, new):
    return int(_table(old, new, 1, ())[-1][-1])


def _table(steps, new, edit, price):
    """The rows of the Levenshtein table, one numpy operation for each row."""
    numbers = {}
    ids = np.array([numbers.setdefault(u, len(numbers)) for u in new], dtype=np.int64)
    along = np.arange(len(new) + 1, dtype=np.int64) * edit      # only insertions
    price = np.array(price, dtype=np.int64)
    rows = [along]
    for unit in steps:
        above = rows[-1]
        if unit is None:
            row = above + price
        else:
            row = above + edit
            np.minimum(row[1:], above[:-1] + edit * (ids != numbers.get(unit, -1)), out=row[1:])
        rows.append(np.minimum.accumulate(row - along) + along)
    return rows
