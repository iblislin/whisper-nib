# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The words of the person's own list, looked up by their sound after the recognition (#568).

A place of the text is exchanged for a listed word when all of this holds:
- it has as many syllables, each with the same sound (Taiwan-accent mergers of #62) AND the same tone, and it
  is written otherwise;
- the lowest probability among the tokens that touch it is at most `LIMIT`. No probability, no exchange;
- the listed word has no very common twin (`same_sound.common_twin`), which is always asked;
- no other listed word fits the same place, and no listed word that stands in the text overlaps it.
Of two places that overlap, the one with the lower probability is taken.

This is the program that was measured for #568 (the arm "same sound, probability at most p"), and it must
stay that: the gain and the damage of it are known, those of a wider or narrower rule are not. The sound rule
is therefore NOT `own_terms.fit_of`, which ignores the tone for a pair that needs the accent mergers; and a
character is read from every dictionary word around it in the text, not from the place alone.

Positions are Python string indices (code points). An exchange writes one character for one, so the positions
of all others stay. Punctuation and spaces are looked over: a place can go across them, and they are kept.

No Qt, no ConfigManager. Not for the GUI thread: making a `Lookup` reads the dictionary.
"""
import unicodedata
from collections import namedtuple

from whispernib import postprocess
from whispernib.evalset.mixed_errors import is_han, mer_tokens
from whispernib.lexicon import accent_key
from whispernib.lock_rests import with_rests
from whispernib.same_sound import common_twin

LIMIT = 0.5

# start: positions[0]. old, new: the characters at `positions` before and after. probability: the lowest one
Exchange = namedtuple('Exchange', 'start old new probability positions')


def _s2tw(text):
    return postprocess._opencc_converter('s2tw').convert(text)


def _sounds(lexicon, run):
    """For each character of a row of Han characters its (merged key, tone)s: from every dictionary word of
    the row that covers it, and its own readings when none does."""
    out = [set() for _ in run]
    covered = [False] * len(run)
    for n in range(2, lexicon.MAX_LENGTH + 1):
        for i in range(len(run) - n + 1):
            for reading in lexicon.readings_of(run[i:i + n]):
                if len(reading.syllables) == n:
                    for j in range(n):
                        out[i + j].add((accent_key(reading.syllables[j]), reading.tones[j]))
                        covered[i + j] = True
    for i, ch in enumerate(run):
        if not covered[i]:
            for reading in lexicon.readings_of(ch):
                if len(reading.syllables) == 1:
                    out[i].add((accent_key(reading.syllables[0]), reading.tones[0]))
    return out


def _units(text):
    """The text as the look-up reads it: [(character after s2tw, its position in `text`)] for the Han
    characters, and None for each letter or digit of another kind, which ends a row. Everything else is left
    out."""
    converted = _s2tw(text)
    if len(converted) != len(text):         # the positions would not hold
        return []
    out = []
    for at, ch in enumerate(converted):
        plain = unicodedata.normalize('NFKC', ch).lower()
        if is_han(plain) and is_han(text[at]):
            out.append((plain, at))
        elif any(unicodedata.category(c)[0] in 'LN' for c in plain):
            out.append(None)
    return out


def _rows(units):
    """(first index, characters) of each unbroken row of Han characters."""
    start = 0
    for i in range(len(units) + 1):
        if i == len(units) or units[i] is None:
            if i > start:
                yield start, ''.join(unit[0] for unit in units[start:i])
            start = i + 1


class Lookup:
    """One list of words, made ready once. `lexicon`: a `lexicon.Words`; only the dictionary itself is read."""

    def __init__(self, words, lexicon):
        self._lexicon = lexicon.base
        self._written = {}          # the word after s2tw -> what is written into the text
        self._sound = {}            # the word after s2tw -> the sounds of its characters
        self._index = {}            # (length, merged key or character of the first place) -> words
        for word in with_rests(words):
            norm = ''.join(mer_tokens(word, _s2tw))
            if not norm or norm in self._written or not all(map(is_han, norm)):
                continue
            if common_twin(word, lexicon) is not None:
                continue
            # the person's own spelling (台, not 臺); not when it has marks or spaces inside
            self._written[norm] = word if len(word) == len(norm) and all(map(is_han, word)) else norm
            sound = self._sound[norm] = _sounds(self._lexicon, norm)
            for key in {k for k, _ in sound[0]} | {norm[0]}:
                self._index.setdefault((len(norm), key), set()).add(norm)
        self._lengths = sorted({len(norm) for norm in self._written})

    def _fits(self, run, run_sounds, word):
        return all(run[i] == ch or run_sounds[i] & self._sound[word][i] for i, ch in enumerate(word))

    def _places(self, units):
        """[(first index, word)]: where exactly one listed word sounds right and is written otherwise, clear
        of the listed words that stand there."""
        places, stands = [], set()
        for first, row in _rows(units):
            sounds = _sounds(self._lexicon, row)
            for n in self._lengths:
                for i in range(len(row) - n + 1):
                    run, part = row[i:i + n], sounds[i:i + n]
                    if run in self._written:
                        stands.update(range(first + i, first + i + n))
                        continue
                    near = set()
                    for key in {k for k, _ in part[0]} | {run[0]}:
                        near |= self._index.get((n, key), set())
                    got = [word for word in near if self._fits(run, part, word)]
                    if len(got) == 1:
                        places.append((first + i, got[0]))
        return [(i, word) for i, word in places if stands.isdisjoint(range(i, i + len(word)))]

    def apply(self, text, stretches, limit=LIMIT):
        """(the new text, [Exchange] in the order of the text). `stretches`: (start, end, p) for the parts of
        `text`, p the lowest token probability there or None. They may overlap and leave gaps."""
        if not self._written:
            return text, []
        units = _units(text)
        places = self._places(units)
        if not places:
            return text, []
        lowest = {}
        for start, end, p in stretches:
            if p is not None:
                for at in range(max(start, 0), min(end, len(text))):
                    lowest[at] = min(p, lowest.get(at, p))
        passing = []
        for i, word in places:
            p = min((lowest[at] for _, at in units[i:i + len(word)] if at in lowest), default=None)
            if p is not None and p <= limit:
                passing.append((p, i, -len(word), word))
        new, taken, done = list(text), set(), []
        for p, i, _, word in sorted(passing):
            span = range(i, i + len(word))
            if not taken.isdisjoint(span):
                continue
            taken.update(span)
            positions = tuple(at for _, at in units[i:i + len(word)])
            for (unit, at), wanted, written in zip(units[i:i + len(word)], word, self._written[word]):
                if unit != wanted:
                    new[at] = written
            done.append(Exchange(positions[0], ''.join(text[at] for at in positions),
                                 ''.join(new[at] for at in positions), p, positions))
        return ''.join(new), sorted(done)


def put_back(text, exchanges, exchange):
    """(the text with `exchange` undone, the other exchanges). Their positions stay right. ValueError when the
    text no longer has the new word there."""
    if ''.join(text[at:at + 1] for at in exchange.positions) != exchange.new:
        raise ValueError('the exchange is not in this text')
    out = list(text)
    for at, ch in zip(exchange.positions, exchange.old):
        out[at] = ch
    return ''.join(out), [other for other in exchanges if other != exchange]
