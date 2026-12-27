# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The user's own terms (terms.TermSource) by their sound, for the list of candidates (#275): a name that
the pronunciation dictionary does not have is offered when it sounds like the wrong text.

A Han term sounds like its characters (`Words.span_readings`). A reading that the user typed, numbered
or toneless pinyin with spaces (`ke4 lao2 de2`, `ke lao de`), counts as well, and it is the only one a
term with Latin letters has. A typed reading that is no pinyin is not used.
The sound that was taught with a word (`Term.sounds_only_so`) stands alone.

No Qt, no file access.
"""
import re
from collections import defaultdict, namedtuple

from whispernib.lexicon import INITIALS, Reading, split_syllable, split_tone, word_key
from whispernib.lock_rests import with_rests
from whispernib.word_cutting import is_han

MOST_CHARACTERS = 12        # a longer term is not looked for; a selection is no longer either
SYLLABLE = re.compile(r'[a-zü:]{1,7}[1-5]?$', re.I)

Own = namedtuple('Own', 'text same_sound same_tones')
# text: a term with the sound of the span; same_sound: without the accent mergers too


def typed_reading(reading):
    """The `Reading` of what the user typed, or None."""
    parts = reading.split()
    if not parts or not all(SYLLABLE.match(p) for p in parts):
        return None
    syllables, tones = zip(*map(split_tone, (p.replace('ü', 'v') for p in parts)))
    if any(s in INITIALS or not split_syllable(s)[1] for s in syllables):
        return None
    return Reading(syllables, tones)


class OwnTerms:
    """The terms of one `TermSource.terms()`; made again when that gives another object."""

    def __init__(self, lexicon, terms):
        self.terms = terms
        self._weights = {}
        self._used = {}
        self._index = defaultdict(list)
        for term in with_rests(terms):
            self._weights[term.text.casefold()] = term.weight
            self._used[term.text.casefold()] = term.used
            readings = [r for r in map(typed_reading, term.readings) if r is not None]
            if 2 <= len(term.text) <= MOST_CHARACTERS and all(map(is_han, term.text)) \
                    and not (readings and term.sounds_only_so):
                readings += lexicon.span_readings(term.text)
            for reading in readings:
                self._index[word_key(reading.syllables)].append((term.text, reading))
        self._lengths = {len(key) for key in self._index}

    def __contains__(self, text):
        return text.casefold() in self._weights

    def weight(self, text):
        """The term's weight in nats, 0 for what is no term."""
        return self._weights.get(text.casefold(), 0.0)

    def used(self, text):
        """When the term was last used (terms.Term); None also for what is no term."""
        return self._used.get(text.casefold())

    def sounding_like(self, lexicon, span):
        """The `Own`s for a row of Han characters, without the span itself."""
        if len(span) not in self._lengths:
            return []
        out = {}
        for reading in lexicon.span_readings(span):
            for text, own in self._index.get(word_key(reading.syllables), ()):
                if text == span:
                    continue
                exact = word_key(own.syllables, False) == word_key(reading.syllables, False)
                before = out.get(text, Own(text, False, False))
                out[text] = Own(text, before.same_sound or exact,
                                before.same_tones or own.tones == reading.tones)
        return list(out.values())
