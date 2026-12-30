# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Which word of the word list sounds exactly like a very common one (#570): 「友人」 like 「有人」. The model is
told 「友人」 and then may write it where 「有人」 was said, so the 「詞庫」 page says so beside the word.

The rule: a word of 2 to 4 Han characters, and another word of the built-in dictionary that has the same
syllables and the same tones in one of its readings, is very common (`LIMIT`) and more common than the word.
Any reading of either word counts. A word that the dictionary does not have gets the readings of its
characters. The most common such word is named. Nothing is refused or changed by it.

No Qt here. For a worker thread: the first look-ups read the dictionary file.
"""
from whispernib.lexicon import LexiconError, word_key
from whispernib.lock_rests import with_rests
from whispernib.word_cutting import is_han

LENGTHS = range(2, 5)
# How common "very common" is, in nats below the most common word (`Words.frequency`). -6 is one word in about
# 8,800 of the counted text: what somebody says about once in an hour of speech. tools/same_sound_count.py
# counts who gets the notice at this limit and at others.
LIMIT = -6.0


def common_twin(word, lexicon, limit=LIMIT):
    """The most common word of the dictionary that sounds like `word` and is mistaken for it, or None."""
    if len(word) not in LENGTHS or not all(map(is_han, word)):
        return None
    lexicon = lexicon.base              # the dictionary alone says what is common
    own = lexicon.frequency(word)
    if own is None:                     # a file without counts
        return None
    found = {}
    for reading in lexicon.span_readings(word):
        for other in lexicon.words_of(word_key(reading.syllables)):
            # `words_of` puts zh and z, -ing and -in, and every tone together
            if other != word and other not in found and reading in lexicon.readings_of(other):
                found[other] = lexicon.frequency(other)
    common = [other for other, frequency in found.items() if frequency >= limit and frequency > own]
    return max(common, key=lambda other: (found[other], other), default=None)


class SameSound:
    """`common_twin` for the words of a list, each looked up once for one dictionary. `lexicon()`: a `Words`,
    or None when there is none on this computer; without it the dictionary that comes with the program is
    used, and nothing is made or downloaded. For one thread."""

    def __init__(self, lexicon=None):
        self._lexicon = lexicon
        self._of, self._known = None, {}

    def twins(self, words):
        """{word: the common word it sounds like} of those that have one; empty without a dictionary."""
        if self._lexicon is None:           # here and not before: this import is for the worker
            from whispernib.homophone_candidates import InstalledLexicon
            self._lexicon = InstalledLexicon().get
        try:
            lexicon = self._lexicon()
            if lexicon is None:
                return {}
            if lexicon is not self._of:
                self._of, self._known = lexicon, {}
            for word in with_rests(words):
                if word not in self._known:
                    self._known[word] = common_twin(word, lexicon)
        except LexiconError:            # a damaged file
            return {}
        return {word: self._known[word] for word in words if self._known[word] is not None}
