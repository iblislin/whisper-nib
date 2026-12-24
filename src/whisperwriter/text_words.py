# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The Chinese words of a user's confirmed texts, for the personal dictionary (#275 step 3; docs/
personal-dictionary-design.md, "Chinese words").

- `WordCutter` cuts texts into the words of the pronunciation dictionary (word_cutting.py) and keeps the
  result for as long as the text is there, so a changed source costs only its new texts.
- `whole_words` widens a corrected span to the words it stands in.
- `unusual` tells a word of this user from a common word of the language.

Pure functions of texts and a `lexicon.Words`; nothing here is stored or logged.
"""
import math
from collections import Counter, namedtuple

from whisperwriter.word_cutting import is_han, segment

MAX_LENGTH = 4              # characters of a word, and of a row of characters that may be a name
# How many times more often than the language a word must be used, at the least, to be one of the user's
# own (`unusual`). None: no word enters because it is frequent. The rule that was to choose the number, on
# public speeches (2026-12-24), found none that lets in few enough common words; see the design.
UNUSUAL = None
# The share of the language from which on a word is everybody's: the 5,000 most common words, single
# characters counted too. A first choice, not measured on a user.
COMMON = 30e-6

Cut = namedtuple('Cut', 'words rows pieces')
# words: the dictionary's words of two characters and more in one text, each once. rows: the rows of two to
# MAX_LENGTH characters that stand side by side and belong to no such word, each once: a name is one.
# pieces: into how many pieces the text was cut, the measure of its length.


def han_runs(text):
    """[(start, end)] of the rows of Han characters."""
    out, start = [], None
    for i, ch in enumerate(text + '\n'):
        if is_han(ch):
            start = i if start is None else start
        elif start is not None:
            out.append((start, i))
            start = None
    return out


class WordCutter:
    """For one thread at a time, with a dictionary that has word frequencies. It remembers the pieces of every text it was asked about until
    `keep_only`."""

    def __init__(self, lexicon):
        self.lexicon, self.commonness = lexicon, Commonness(lexicon)
        self._known = {}        # text -> [(start, end)] of the pieces of each row of Han characters

    def keep_only(self, texts):
        """Forget the texts that are not among `texts`: a deleted record leaves nothing here either."""
        self._known = {text: self._known[text] for text in texts if text in self._known}

    def _rows(self, text):
        if text not in self._known:
            rows = []
            for start, end in han_runs(text):
                pieces = []
                for length in segment(self.lexicon, text[start:end]):
                    pieces.append((start, start + length))
                    start += length
                rows.append(pieces)
            self._known[text] = rows
        return self._known[text]

    def cut(self, text):
        """The `Cut` of the text."""
        words, rows, pieces = {}, {}, 0
        for cut in self._rows(text):
            alone = ''
            pieces += len(cut)
            end = cut[-1][1]
            for a, b in cut + [(end, end)]:
                if b - a == 1:
                    alone += text[a]
                    continue
                for i in range(len(alone)):
                    for size in range(2, min(MAX_LENGTH, len(alone) - i) + 1):
                        rows[alone[i:i + size]] = True
                alone = ''
                if b > a and text[a:b] in self.lexicon:
                    words[text[a:b]] = True
        return Cut(tuple(words), tuple(rows), pieces)

    def whole_words(self, text, start, end):
        """(words, whole) of the changed characters text[start:end], all of them Han. `whole` is a longer
        thing around `words` or None; which of the two it is, the other texts tell (`build`).

        - The changed characters are a word: that word; `whole` is the longer word they are a part of
          (演算 in 演算法).
        - Else the words of two characters and more that hold one of them, without the words that
          everybody uses (COMMON): the user corrected one character of 我們, and that is nothing to
          remember. `whole` is the place from the first piece to the last, when a character that
          belongs to no word is among them (it can be a surname, or only a 的) and it has at most
          MAX_LENGTH characters.
        - Without any such word the changed characters, when they are two to MAX_LENGTH."""
        itself = ((text[start:end],), None) if 2 <= end - start <= MAX_LENGTH else ((), None)
        touched = [(a, b) for row in self._rows(text) for a, b in row if a < end and start < b]
        if itself[0] and text[start:end] in self.lexicon:
            longer = next((text[a:b] for a, b in touched if a <= start and end <= b
                           and b - a > end - start), None)
            return itself[0], longer
        words = tuple(dict.fromkeys(
            text[a:b] for a, b in touched if b - a > 1 and text[a:b] in self.lexicon
            and not self.commonness.common(text[a:b])))
        if not words:
            return itself
        first, last = touched[0][0], touched[-1][1]
        loose = any(b - a == 1 or text[a:b] not in self.lexicon for a, b in touched)
        return words, text[first:last] if loose and last - first <= MAX_LENGTH else None


def fewest(count):
    """The lower end of the one-sided 95 % interval of a Poisson mean of which `count` were seen
    (Wilson and Hilferty's approximation, within 0.01 from 3 on)."""
    if count < 1:
        return 0.0
    return count * max(0.0, 1 - 1 / (9 * count) - 1.645 / (3 * math.sqrt(count))) ** 3


class Commonness:
    """The share of a word in the language, from the frequencies of the dictionary file."""

    def __init__(self, lexicon):
        self.known = lexicon.frequency('') is not None
        self._lexicon = lexicon
        if self.known:
            counted = lexicon.head['frequency']
            self._top = counted['top'] / counted['total']
            self._unseen = 0.5 / counted['total']

    def is_word(self, word):
        return word in self._lexicon

    def common(self, word):
        """Whether everybody uses the word. False when the frequencies are not known."""
        return self.known and self.of(word) > COMMON

    def of(self, word):
        """The share of a word; of a row of characters that is no word the share of its rarest
        character, which it cannot exceed."""
        if word in self._lexicon:
            return self._top * math.exp(self._lexicon.frequency(word))
        return min((self.of(ch) for ch in word), default=0.0) if len(word) > 1 else self._unseen


def unusual(texts_with, cuts, commonness, factor):
    """The words and rows of `texts_with` ({word: in how many texts it stands}) that this user uses at
    least `factor` times as often as the language does, by the lower end of what the count allows. A row
    inside a longer one with the same count is only a piece of it."""
    if not commonness.known:
        return set()
    pieces = sum(cut.pieces for cut in cuts)
    out = {word for word, n in texts_with.items()
           if fewest(n) > factor * pieces * commonness.of(word)}
    inner = Counter()
    for word in out:
        for size in range(2, len(word)):
            for i in range(len(word) - size + 1):
                part = word[i:i + size]
                inner[part] = max(inner[part], texts_with[word])
    return {word for word in out if commonness.is_word(word) or inner[word] < texts_with[word]}
