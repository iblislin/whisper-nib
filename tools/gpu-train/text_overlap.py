# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Does a judged sentence stand in a training text? The one place that says when it does (#261, #293).

Used by check_eval_against_mix.py and by the check before a training that the maintainer's private records hold, so that the two
cannot disagree. Texts are compared as `plain()` gives them. A judged sentence stands in a text when

  - both are the same, however short;
  - it has SENTENCE (6) characters or more and is a part of the text;
  - it shares RUN (20) characters in a row with the text.

Needs opencc: without it one sentence in two scripts would look like two, so `plain` raises ImportError.
"""
import functools
import unicodedata

SENTENCE = 6
RUN = 20


@functools.lru_cache(maxsize=1)
def _one_script():
    from opencc import OpenCC
    return OpenCC('t2s').convert


@functools.lru_cache(maxsize=None)
def plain(text):
    """NFKC, one script (Simplified, for comparing only), lower case; letters and digits, nothing else."""
    folded = _one_script()(unicodedata.normalize('NFKC', text or '')).lower()
    return ''.join(ch for ch in folded if unicodedata.category(ch)[0] in 'LN')


def runs(text, n):
    """Every n characters in a row of `text`."""
    return {text[i:i + n] for i in range(len(text) - n + 1)}


class Texts:
    """Many plain texts, ready to be asked."""

    def __init__(self, texts):
        self.all = {t for t in texts if t}
        self._by_run = {}

    def _index(self, n):
        if n not in self._by_run:
            index = self._by_run[n] = {}
            for t in self.all:
                for piece in runs(t, n):
                    index.setdefault(piece, []).append(t)
        return self._by_run[n]

    def sharing(self, sentence, n):
        """The texts that share n characters in a row with `sentence`."""
        index = self._index(n)
        return {t for piece in runs(sentence, n) for t in index.get(piece, ())}

    def holding(self, sentence):
        """The texts in which `sentence` (plain) stands, by the rule above."""
        found = {sentence} & self.all
        if len(sentence) >= SENTENCE:
            found |= {t for t in self._index(SENTENCE).get(sentence[:SENTENCE], ()) if sentence in t}
            found |= self.sharing(sentence, RUN)
        return found
