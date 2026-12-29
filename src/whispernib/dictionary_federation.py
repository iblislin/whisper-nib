# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The dictionary federation (#537): it asks all sources of the person's own words for a sound, and puts their
answers together with the words of everybody's dictionary to one list of candidates.

The sources of own words are together the *custom dictionary* (the page keeps the name 「詞庫」). Which one goes
first is their order in `Federation(sources)`; the engine (homophone_candidates.py) names them:

    1. corrected from exactly this text before    2. 「詞庫」
    3. taught to an input method by hand           4. learned by the input method itself (#527: nothing yet)

**Two lists, each in an order of its own** (the maintainer, 2026-12-29). The n-gram has never seen most names, so its
likelihood says nothing about them, and the two cannot be one list with one number.
- Own words: the fit of the sound, the source, how much and how lately the word is used.
- Everybody's words: as the engine ranks them, by the sound and the likelihood in the sentence.

**Then fixed places** (`arrange`): row 0 the best own word, row 1 always everybody's best one, and from row 2 on
further own words, so many that `own_first` stand on the first page with row 0. The rest of everybody's fill that page.
The own words beyond that begin the next one.

**A source that fails or is slow is left out** and the others answer (`Federation.refresh`). The words that it gave
before stay in use. The log gets one line with the class of the error, never a word.

No Qt, no file access: a source reads its own files.
"""
import contextlib
import math
import threading
from collections import namedtuple

from whispernib import lock_rests
from whispernib.own_terms import OwnTerms, fit_of
from whispernib.word_cutting import is_han

FIRST_PAGE = 9          # rows with the digits 1 to 9; row 0 stands beside them on each page
SLOW_S = 1.0            # a list waits so long for one source. 「詞庫」 needs about 0.7 s after a save (#373)
FIRST_S = 5.0           # and so long for the first answer of the source that knows the excluded words

Word = namedtuple('Word', 'text fit weight used')
# fit: own_terms.SAME_TONES, SAME_SOUND or MERGED; None: the source does not know that it sounds like the text.
# weight: how much the word is used, older use counting less; compared within one source only. used: when last, seconds
# since the epoch, or None
Own = namedtuple('Own', 'text fit source weight used corrected')
# source: the number of its best source, 0 the first. corrected: that one is the corrections


class Source:
    """One source of own words. `refresh` may read files and runs on a thread of its own; `words` only looks up."""
    name = ''
    corrections = False     # whether its words were corrected from exactly the text that is asked about
    idle = False            # there is nothing behind it: it is not asked

    def refresh(self, lexicon):
        """Read what is there now."""

    def words(self, lexicon, span, now=None, chosen=True):
        """The `Word`s for a row of Han characters. `chosen`: it is what the list replaces, not only a piece around
        a clicked character."""
        return ()

    def blocked(self):
        """The casefolded words that no source may offer; None: this source knows of none."""
        return None


class Terms(Source):
    """The words of a terms.TermSource by their sound (own_terms.py). `excludes`: its blocked words count."""

    def __init__(self, name, source, excludes=False):
        self.name, self.source, self.excludes = name, source, excludes
        self.idle = source is None
        self.index = None           # the OwnTerms of the last answer
        self._never = None

    def refresh(self, lexicon):
        terms = self.source.terms()
        if self.excludes:
            self._never = self.source.blocked()     # it can change while the terms stay the same
        if self.index is None or self.index.terms is not terms:
            self.index = OwnTerms(lexicon, terms)

    def words(self, lexicon, span, now=None, chosen=True):
        index = self.index
        return [Word(own.text, own.fit, index.weight(own.text), index.used(own.text))
                for own in index.sounding_like(lexicon, span)] if index is not None else ()

    def blocked(self):
        return self._never


class Corrections(Source):
    """What the person replaced exactly this text with before (learned_corrections.Learned)."""
    name, corrections = 'corrections', True

    def __init__(self, learned):
        self._learned = learned
        self.idle = learned is None
        self.learned = None         # the last answer

    def refresh(self, lexicon):
        self.learned = self._learned()

    def words(self, lexicon, span, now=None, chosen=True):
        known = self.learned
        for new, (weight, last) in (known.replaced(span, now) if known is not None else {}).items():
            # a word and its neighbour are no word, unless the person has selected just that or a dictionary has it
            sure = chosen or new in lexicon or not known.only_widened(span, new)
            yield Word(new, fit_of(lexicon, span, new) if sure and all(map(is_han, new)) else None, weight, last)


class _Reading:
    """The refreshes of one source: on a thread of its own, one at a time, so that one that hangs holds nobody."""

    def __init__(self, source):
        self.source = source
        self.answered = False       # it has answered once
        self._ended = None          # the Event of the refresh that runs
        self._late = False          # a list has waited for it in vain
        self._said = {}             # the faults that are in the log already: {where: the class}

    def start(self, lexicon):
        if self._ended is not None and not self._ended.is_set():
            return
        self._late = False
        ended = self._ended = threading.Event()
        try:
            threading.Thread(target=self._work, args=(lexicon, ended, lock_rests.handed_on()), daemon=True,
                             name='own-words').start()
        except RuntimeError as error:       # no more threads, or the program ends
            self.fault('reading', error)
            ended.set()

    def _work(self, lexicon, ended, rests):
        try:
            with rests():
                self.source.refresh(lexicon)
        except Exception as error:      # any: no fault of one source may cost the list
            self.fault('reading', error)
        else:
            self._said.pop('reading', None)
            self.answered = True
        finally:
            ended.set()

    def wait(self, seconds, for_a_list):
        if self._late:
            return
        if self._ended.wait(seconds):
            self._said.pop('time', None)
        elif for_a_list:
            self._late = True
            self.fault('time', TimeoutError())

    def fault(self, where, error):
        fault = type(error).__name__        # never its text, which can hold a word or a path
        if fault != self._said.get(where):
            print(f'candidates: the own words of "{self.source.name}" are left out ({fault})')
        self._said[where] = fault


class Federation:
    """`sources`: the `Source`s, the one that goes first at the front. For one worker thread."""

    def __init__(self, sources):
        self.sources = tuple(sources)
        self._readings = [_Reading(source) for source in self.sources if not source.idle]

    def refresh(self, lexicon, for_a_list=True):
        """Ask every source for what it has now. `for_a_list` False: somebody only gets ready, so a wait in vain is
        no fault yet."""
        for reading in self._readings:
            reading.start(lexicon)
        for reading in self._readings:
            first = getattr(reading.source, 'excludes', False) and not reading.answered
            reading.wait(FIRST_S if first else SLOW_S, for_a_list)

    def blocked(self):
        """The casefolded words never to offer, whatever source has them."""
        return frozenset().union(*(source.blocked() or () for source in self.sources))

    def words(self, lexicon, span, now=None, chosen=True):
        """The `Own`s that fit the sound of a row of Han characters, the best first, without the blocked ones and
        without `span`. A word of several sources is there once, for its best source, with the best fit. `chosen`: see
        `Source.words`."""
        found, never = {}, self.blocked()
        for number, source in enumerate(self.sources):
            with self._left_out(source):
                for word in source.words(lexicon, span, now, chosen):
                    if word.text == span or word.text.casefold() in never:
                        continue
                    before = found.get(word.text)
                    if before is None:
                        found[word.text] = Own(word.text, word.fit, number, word.weight, word.used,
                                               source.corrections)
                    elif word.fit is not None and (before.fit is None or word.fit < before.fit):
                        found[word.text] = before._replace(fit=word.fit)
        return sorted((own for own in found.values() if own.fit is not None), key=order)

    @contextlib.contextmanager
    def _left_out(self, source):
        try:
            yield
        except Exception as error:
            reading = next((r for r in self._readings if r.source is source), None)
            if reading is not None:
                reading.fault('words', error)

    def __contains__(self, text):
        """Whether `text` is a word of one of the term sources."""
        return any(text in source.index for source in self.sources if getattr(source, 'index', None) is not None)


def order(own):
    """The composite key of an own word: compared part by part, never added up."""
    return own.fit, own.source, -own.weight, -(-math.inf if own.used is None else own.used), own.text


def arrange(own, others, own_first, not_everybodys=lambda row: False, page=FIRST_PAGE):
    """(row 0, the rows from 1 on) of the own words `own`, at least one, and everybody's words `others`, each the
    best first and no word in both. `own_first`: how many own words may stand on the first page, row 0 included.
    `not_everybodys(row)`: one of `others` that a word of the person made; it never gets row 1."""
    others = list(others)
    best = next((row for row in others if not not_everybodys(row)), None)
    if best is not None:
        others.remove(best)
    rows = ([best] if best is not None else []) + list(own[1:own_first])
    room = max(0, page - len(rows))
    return own[0], rows + others[:room] + list(own[own_first:]) + others[room:]
