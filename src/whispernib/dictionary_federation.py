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

**Then fixed places** (`arrange`): row 1 is always everybody's best word, also when it is an own word too, for the highlight
begins there and Enter picks it. Row 0 is the best of the other own words, and from row 2 on come further ones, so many
that `own_first` own words stand on the first page, rows 0 and 1 counted. The rest of everybody's fill that page. The own
words beyond that begin the next one. "Everybody's best" is judged without what the person's corrections and words add to
the score (`CandidateEngine._joined`): a word that is first only through them is an own word.

**A source that fails or is slow is left out** and the others answer (`Federation.refresh`). The words that it gave
before stay in use. The log gets one line with the class of the error, never a word.

No Qt, no file access: a source reads its own files.
"""
import collections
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
    """One source of own words. `refresh` may read files and runs on another thread; `words` only looks up."""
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
        for new, (weight, last, _) in (known.replaced(span, now) if known is not None else {}).items():
            # a word and its neighbour are no word, unless the person has selected just that or a dictionary has it
            sure = chosen or new in lexicon or not known.only_widened(span, new)
            yield Word(new, fit_of(lexicon, span, new) if sure and all(map(is_han, new)) else None, weight, last)


class _Reading:
    """The refreshes of one source, one at a time, never on the thread that waits for them."""

    def __init__(self, source):
        self.source = source
        self.answered = False       # it has answered once
        self._ended = None          # the Event of the last refresh
        self._late = False          # a list has waited for it in vain
        self._said = {}             # the faults that are in the log already: {where: the class}

    def free(self):
        """Whether it can be asked anew: its last refresh is over. It is marked as asked."""
        if self._ended is not None and not self._ended.is_set():
            return False
        self._late, self._ended = False, threading.Event()
        return True

    def ask(self, lexicon):
        try:
            self.source.refresh(lexicon)
        except Exception as error:      # any: no fault of one source may cost the list
            self.give_up(error)
        else:
            self._said.pop('reading', None)
            self.answered = True
            self._ended.set()

    def give_up(self, error):
        self.fault('reading', error)
        self._ended.set()

    def wait(self, seconds, for_a_list):
        """Whether it has answered in time."""
        if self._late:
            return False
        if self._ended.wait(seconds):
            self._said.pop('time', None)
            return True
        if for_a_list:
            self._late = True
            self.fault('time', TimeoutError())
        return False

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
        """Ask every source for what it has now, one after the other on one thread: a thread for each costs more than
        they need. One that does not answer keeps its thread, and the ones behind it get another. `for_a_list` False:
        somebody only gets ready, so a wait in vain is no fault yet."""
        waiting = collections.deque(reading for reading in self._readings if reading.free())
        self._go_through(waiting, lexicon)
        for reading in self._readings:
            first = getattr(reading.source, 'excludes', False) and not reading.answered
            if not reading.wait(FIRST_S if first else SLOW_S, for_a_list):
                self._go_through(waiting, lexicon)

    @staticmethod
    def _go_through(waiting, lexicon):
        """Ask the `_Reading`s of a deque, each taken out by one thread, on a new thread."""
        rests = lock_rests.handed_on()

        def work():
            with rests(), contextlib.suppress(IndexError):
                while True:
                    waiting.popleft().ask(lexicon)
        if waiting:
            try:
                threading.Thread(target=work, daemon=True, name='own-words').start()
            except RuntimeError as error:       # no more threads, or the program ends
                while waiting:
                    waiting.popleft().give_up(error)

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


def arrange(best, best_is_own, own, others, own_first, page=FIRST_PAGE):
    """(row 0 or None, the rows from 1 on). `best`: everybody's best word, or None; `best_is_own`: the person has it
    too. `own`: the other own words, `others`: the other words of everybody, each the best first; no word twice.
    `own_first`: how many own words may stand on the first page, rows 0 and 1 included."""
    own_first -= best_is_own
    rows = ([best] if best is not None else []) + own[1:own_first]
    room = max(0, page - len(rows))
    return own[0] if own else None, rows + others[:room] + own[max(1, own_first):] + others[room:]
