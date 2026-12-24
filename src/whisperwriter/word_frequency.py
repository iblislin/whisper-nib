# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The order of the list of candidates for a user who has not downloaded a language model (#275; decided by
the maintainer on 2026-12-24): by how common the words are. The frequencies are in the compact dictionary,
one byte for a word (lexicon.py), so there is nothing to download.

A candidate is worth the most probable way to cut it into dictionary words, together with the REACH
characters on either side of it: a character that makes a common word with its neighbour is likelier than
one that stands alone. A word's probability is its share of the counted text; that is a unigram model of
words, not a language model. It knows little of the sentence, so it counts only WEIGHT against what the
engine knows of the sound and of the user.

REACH and WEIGHT were chosen on the development part of tools/candidate_measure.py on 2026-12-24.
"""
import math

from whisperwriter.homophone_candidates import Ranker
from whisperwriter.word_cutting import is_han


class FrequencyRanker(Ranker):
    """Raises ValueError for a dictionary without frequencies."""

    name = 'frequency'
    # What reaches past the word of a click is worth it for a model that reads the sentence. Common
    # words alone take in a neighbour far too often.
    widens = False
    REACH = 3
    WEIGHT = 0.4

    def __init__(self, lexicon, reach=REACH, weight=WEIGHT):
        if lexicon.frequency('') is None:
            raise ValueError('the dictionary has no word frequencies')
        self.lexicon, self.reach, self.weight = lexicon, reach, weight
        counted = lexicon.head['frequency']
        self._top = math.log(counted['top'] / counted['total'])
        # a word or a sign that was never counted: half a time
        self._unseen = math.log(0.5 / counted['total'])
        self._known = {}

    def _worth(self, word):
        """ln of the word's share of the counted text; None for characters that are no word."""
        if word not in self._known:
            if word in self.lexicon:
                self._known[word] = self._top + self.lexicon.frequency(word)
            else:
                self._known[word] = self._unseen if len(word) == 1 else None
        return self._known[word]

    def _best(self, text):
        """The worth of the most probable cut of `text`. A row of other signs is one unknown word."""
        best = [0.0]
        for end in range(1, len(text) + 1):
            if not is_han(text[end - 1]):
                begins = end == 1 or is_han(text[end - 2])
                best.append(best[-1] + (self._unseen if begins else 0.0))
                continue
            ways = []
            for length in range(1, min(self.lexicon.MAX_LENGTH, end) + 1):
                worth = self._worth(text[end - length:end])
                if worth is not None:
                    ways.append(best[end - length] + worth)
            best.append(max(ways))
        return best[-1]

    def rank(self, left, right, candidates, earlier=''):
        self._known.clear()         # of one list only: a word is asked for again and again within it
        near = max(0, len(left) - self.reach)
        return [self.weight * self._best(left[near:] + c + right[:self.reach]) for c in candidates]

    def score(self, texts):
        return self.rank('', '', texts)
