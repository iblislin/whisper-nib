# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Replacement candidates for a span of a dictation (#242): select a wrong word in the
correction box, pick a word that SOUNDS like it instead of typing.

Nothing here touches Qt; the correction panel calls `CandidateEngine.suggest` on a worker thread.

**Where candidates come from.**
- A pronunciation dictionary (CC-CEDICT, CC BY-SA 4.0, in the compact form of lexicon.py). A
  word is a candidate for a span when one of its readings has the same toneless syllables as one of
  the span's readings under the Taiwan-accent mergers of #62 (zh/z, ch/c, sh/s, -ing/-in, -eng/-en;
  `accent_key`). #229 decided that the length may change by one syllable for two syllables run
  together, never free insertion: one character becomes a two-character word whose FUSED reading
  (first syllable's initial + second syllable's final, `fuse`) is the character's, and two
  characters become one character with their fused reading. So 「醬」 can become 「這樣」.
- Words that the dictionary does not have, from the sources of word_sources.py (#553, #556): they are ordered like the
  dictionary's. One with the sound of the whole selection that the order leaves behind the first page is treated like a
  close word (below), and goes before those. What a click selects is cut with the dictionary alone.
- What the user replaced the same text with before (learned_corrections.py). Such a replacement
  need not sound alike or be Han: it is how a Latin name written in Han characters gets fixed.
- The person's own words, by their sound (dictionary_federation.py, own_terms.py): names that the dictionary does
  not have.
- Words whose sound is only close: one syllable differs in one part (close_sounds.py). When the selected text is no word,
  aspiration counts too (`NARROW`), ONE of them is in row 0 (`CLOSE_RANK`, #406) if no word of the person has the sound,
  and up to CLOSE_ROWS more are the last ones of everybody's first nine, in the place of fused words (#543;
  `_with_close_rows`). For every selection up to LAST_ROWS more are the last rows of the list, behind all words of the
  same sound (`_with_last_rows`).

**What one list replaces.** All candidates of a list replace ONE span, which holds what the box shows
as selected (`CandidateEngine.suggest`); only a word of the person may replace another one. A
double click selects the word, as in a browser: the
sentence is cut into dictionary words (word_cutting.py; Qt's own takes the whole run of Han
characters). The list replaces more than that word when an error has cut a word in two
(`CandidateEngine.word_at`).

**The order.** score = what the ranker gives the sentence with the candidate in it, over the
sentence as it is + the prior (`PRIOR*`) + the user's own word use and corrections
(`Learned.used`, `Learned.bonuses`; the weights are in learned_corrections.py).

**The person's own words** (#537; the maintainer, 2026-12-29) have an order and places of their own: the best one is
row 0, further ones follow from row 2 on (dictionary_federation.py). Everybody's best word is always row 1, also when it is
an own word too; it is judged without the last two parts of the score. The score above orders
everybody's words. A language model that has never seen a name puts it behind a hundred others, so it cannot judge it
(#440). What keeps own words rare is that the whole piece of text has to have their sound.

**A close word in row 0** (#406; the maintainer, 2026-12-26). A close word pushes no row off the first page: among the rows
such words had cost right ones. Only a fused word gives way there, and only when the selection is no word (#543). It is in row 0 only when it is
clearly better than the text as it is, by more than CLOSE_MARGIN nats, so that it is no noise under lists that need none.

**A new language model** (#229) is a `Ranker`; its docstring is the contract: what it gets, what it
returns, and the time it has. A KenLM file over the `ngram_tokens` units needs no code: name it in
WHISPERNIB_CANDIDATE_LM (`default_ranker`). Without a model the list is ordered by how common the
words are (word_frequency.py), or, when the dictionary file does not say that, by the prior, the user's
corrections and the number of dictionary entries (`PriorRanker`).
"""
import contextlib
import gzip
import itertools
import math
import os
import re
import threading
import time
import zlib
from collections import namedtuple

from whispernib import candidate_files, close_sounds, dictionary_federation
from whispernib.candidate_files import DICTIONARY, MODEL, NoGoodFile
from whispernib.lexicon import (  # noqa: F401  (some only for the tools and the tests)
    CEDICT_LINE, CompactLexicon, Lexicon, LexiconError, Reading, accent_key, build, fusable, fuse,
    load_cedict, parse_cedict, split_syllable, split_tone, word_key, write_lexicon)
from whispernib.word_cutting import (  # noqa: F401
    CONTEXT_REACH, LATIN, MEASURED, dictionary_word, is_han, segment, unit_at)

# -- spans --------------------------------------------------------------------------------------

MAX_SELECTION = 12      # characters: a longer selection is being deleted or copied, not corrected


def snap_span(text, start, end):
    """The selection [start, end) without the spaces and marks at its ends; None when nothing is
    left, it is longer than MAX_SELECTION, or it runs over a line end."""
    if start > end:
        start, end = end, start

    def outside(ch):
        return not (is_han(ch) or LATIN.match(ch))
    while start < end and outside(text[start]):
        start += 1
    while end > start and outside(text[end - 1]):
        end -= 1
    if start == end or end - start > MAX_SELECTION or '\n' in text[start:end]:
        return None
    return start, end


def is_whole_sentence(text, start, end):
    """Whether the selection [start, end) is everything of its sentence but the marks."""
    span = snap_span(text, start, end)
    return span is not None and snap_span(text, *sentence_window(text, *span)) == span


def cuts_a_word(text, start, end):
    """Whether [start, end) begins or ends inside a run of Latin letters and digits."""
    return any(0 < at < len(text) and LATIN.match(text[at - 1]) and LATIN.match(text[at])
               for at in (start, end))


def windows_around(text, start, end, longest=MAX_SELECTION):
    """Every span of at most `longest` characters that holds [start, end), stays on its line and
    begins and ends with a character of a word, the shortest first."""
    out = []
    for length in range(end - start, longest + 1):
        for a in range(max(0, end - length), min(start, len(text) - length) + 1):
            if snap_span(text, a, a + length) == (a, a + length) \
                    and not cuts_a_word(text, a, a + length):
                out.append((a, a + length))
    return out


# -- candidates ---------------------------------------------------------------------------------

Candidate = namedtuple('Candidate', 'start end text sound kind')
# sound: 'homophone' (same toneless syllables), 'tw-near' (same under the accent mergers only),
# 'fused' (a length change by run-together syllables), 'learned' (only the user's own replacement,
# which need not sound alike), 'close' (one part of one syllable differs, #406). kind: 'same', 'merge' (2 -> 1), 'split' (1 -> 2), 'other'.


def _sound(lexicon, word, readings):
    exact = {tuple(accent_key(s, merge=False) for s in r.syllables) for r in readings}
    for r in lexicon.readings_of(word):
        if tuple(accent_key(s, merge=False) for s in r.syllables) in exact:
            return 'homophone'
    return 'tw-near'


def span_candidates(lexicon, text, start, end, merges=True):
    """Every candidate for text[start:end]: same-length words of the same merged sound, and the
    one-syllable length changes of #229. `merges` False leaves out two characters becoming one:
    where the user did not choose the span, a merge mostly offers a shorter sentence the n-gram
    likes for being short (「再家」 -> 「家」)."""
    span = text[start:end]
    readings = lexicon.span_readings(span)
    out = {}
    for reading in readings:
        for word in lexicon.words_of(word_key(reading.syllables)):
            if word != span and len(word) == len(span):
                out.setdefault(word, Candidate(start, end, word, _sound(lexicon, word, readings),
                                               'same'))
        if len(span) == 1:
            for word in lexicon.fused_words(*word_key(reading.syllables)):
                out.setdefault(word, Candidate(start, end, word, 'fused', 'split'))
        elif len(span) == 2 and merges and fusable(*reading.syllables):
            for word in lexicon.words_of((fuse(*reading.syllables),)):
                if word != span:
                    out.setdefault(word, Candidate(start, end, word, 'fused', 'merge'))
    return list(out.values())


def close_candidates(lexicon, text, start, end, prices):
    """{word: (Candidate, price)}: the words of the same length for text[start:end] with one part of one
    syllable exchanged as in `prices` (close_sounds.PRICES). It does not leave out the words that sound the
    same by another reading: the caller knows them."""
    span, out = text[start:end], {}
    for key in {word_key(r.syllables) for r in lexicon.span_readings(span)}:
        for at, written in enumerate(key):
            for said, price in close_sounds.near(written, prices):
                for word in lexicon.words_of(key[:at] + (said,) + key[at + 1:]):
                    if word != span and len(word) == len(span) \
                            and (word not in out or price > out[word][1]):
                        out[word] = Candidate(start, end, word, 'close', 'same'), price
    return out


# -- ranking ------------------------------------------------------------------------------------

# The prior, in nats, added to a ranker's score: a same-sound word and a same-length one are the
# likelier fix.
PRIOR = {'homophone': 0.0, 'tw-near': -1.0, 'fused': -2.0}
PRIOR_SAME_TONES = 0.5
# Per doubling of (1 + how often the user's confirmed texts hold the word)
PRIOR_USED = 0.3
# With no language model a longer dictionary word is the better guess for what was meant: two
# characters rarely sound like a word by chance.
PRIOR_LENGTH = 2.0
# When a double click selects more than the dictionary word (an error can cut a word in two): the
# best replacement that reaches past the word gains at least as much as any inside it, and either
# SURE_NATS over the text as it is (「問提」 with 「提」 replaced and with all of it replaced are the
# same sentence) or EXTEND_NATS more than the ones inside. EXTEND_NATS is below PRIOR_LENGTH, so that
# without a model two characters that sound like one word are that word.
SURE_NATS = 3.0
EXTEND_NATS = 1.9


def prior(lexicon, candidate, span_readings):
    p = PRIOR[candidate.sound]
    if candidate.kind == 'same':
        tones = {r.tones for r in span_readings}
        if any(r.tones in tones for r in lexicon.readings_of(candidate.text)):
            p += PRIOR_SAME_TONES
    return p


# A ranker sees CONTEXT_REACH characters on either side of the span
EARLIER_REACH = 500     # and at most this many of what came before that
MAX_CANDIDATES = 400    # replacements in one call of a ranker (and the text as it is)
MAX_CLOSE = 200         # and beside them words of a close sound, the most common ones. Places of their own:
#                         a click often has 400 replacements of the same sound already
LIST_BUDGET_MS = 100    # everything between the selection and its list, on an old 4-core CPU
# "Clearly better than the selected text": so many nats, the price of the sound included. Not tuned: written down
# before the row was measured (2026-12-26).
CLOSE_MARGIN = 2.0
CLOSE_RANK = 0          # the rank of row 0, which stands beside the ranks 1, 2, ... and has the key 0 on each page: the
#                         best word of the person, else the one close word. In records from before 2026-12-29 it is 10
CLOSE_ROWS = 3          # and at most so many close words among the rows, in the place of fused ones (#543)
LAST_ROWS = 3           # and so many more as the last rows of the list, whatever is selected (#543)
MOST_ROWS = 27          # beside row 0: three pages of nine (#537). The count of 29 December missed one limit (3 of 65
#                         right words lie beyond row 27), accepted by the maintainer on 2026-12-29
OWN_ON_FIRST_PAGE = 3   # own words on the first page, row 0 among them (K of the trial of #537)


class Ranker:
    """Orders the candidates of one list. This is the whole contract for a new model (#229).

    `rank(left, right, candidates, earlier)` gets

    - `left`, `right`: the sentence before and after the replaced span, at most CONTEXT_REACH
      characters each, as written (punctuation, Latin words, digits), never past a sentence end or
      a line end. Either may be ''.
    - `candidates`: strings that could stand between them. The first is the text as it stands now;
      at most MAX_CANDIDATES + MAX_CLOSE replacements follow. They may differ in length by one character, or
      by more for a replacement the user made before or an own term (which may be Latin).
    - `earlier`: the text before `left`, its last EARLIER_REACH characters: the earlier segments, one
      on a line, and then what stands before `left` in this one. '' when there is none, or when the
      caller does not know it. It is as recognised and may hold errors. A ranker may ignore it.

    and returns one float per candidate, in the same order: the natural logarithm of how likely
    left + candidate + right is; higher is better. Any one constant may be added to all scores of a
    call, since only the difference to the first is used. The scale matters: the engine adds its
    priors, which are in nats. A score must be finite, for characters the model has never seen too.

    A model that scores whole sentences implements only `score(texts)`; the default `rank` builds
    the sentences.

    Time: LIST_BUDGET_MS for ALL the calls of one list on ONE core of an old 4-core CPU, with the
    model loaded. A selection makes one call (typically 10 to 150 candidates); a double click makes
    one more, short, for each span around the character that has candidates (typically 2 to 5).
    A slower model still works, because the calls run on a worker thread and a late answer is dropped
    when the text or the selection has changed; the user just waits for the list. #229 set no limit
    for the accuracy measurements.

    The constructor loads the model, once, on the same worker thread; an exception there means "no
    model" and `PriorRanker` takes over. `name` goes into the correction records (`source`), so it
    says which model ordered the list.
    """
    name = 'none'
    uses_context = True     # False: every candidate scores the same and the engine's priors decide
    widens = True           # False: a double click never replaces more than its word (`word_at`)

    def rank(self, left, right, candidates, earlier=''):
        return self.score([left + c + right for c in candidates])

    def score(self, texts):
        return [0.0] * len(texts)


class PriorRanker(Ranker):
    """No language model and no word frequencies: the prior, the user's own corrections and words, and
    then the number of dictionary entries decide."""
    name = 'prior'
    uses_context = False
    widens = False          # it took in a neighbour of a right word at one click in seven


SENTENCE_END = re.compile(r'[。！？!?\n]')


def ngram_tokens(text):
    """Tokens of the character n-gram (#62's `ngram_tokens`, so a model built by
    tools/build_candidate_lm.py reads the same units): each Han character, each run of ASCII
    letters (lower case), '<num>' for a run of digits, ',' for a pause mark."""
    out = []
    for m in re.finditer(r'[A-Za-z]+|[0-9]+|[，、；：,;:]|.', text):
        t = m.group()
        if len(t) == 1 and is_han(t):
            out.append(t)
        elif t[0].isascii() and t[0].isalpha():
            out.append(t.lower())
        elif t[0].isdigit():
            out.append('<num>')
        elif t in '，、；：,;:':
            if out and out[-1] != ',':
                out.append(',')
    return out


class _UnitRanker(Ranker):
    """An n-gram over `ngram_tokens` units. A subclass has `order`, `_start(sentence_start)` and
    `_step(state, unit)` -> (log10 probability, state). `rank` scores only what the candidate can
    change: its own tokens and the `order - 1` after it, in the context of the `order - 1` before."""

    def _feed(self, state, tokens):
        total = 0.0
        for token in tokens:
            score, state = self._step(state, token)
            total += score
        return total, state

    def rank(self, left, right, candidates, earlier=''):
        reach = self.order - 1
        before, after = ngram_tokens(left), ngram_tokens(right)
        state = self._start(len(before) < reach)
        if len(before) >= reach:
            before = before[len(before) - reach:]
        _, state = self._feed(state, before)
        tail = after[:reach] if len(after) >= reach else after + ['</s>']
        return [self._feed(state, ngram_tokens(c) + tail)[0] * math.log(10) for c in candidates]


class KenLMRanker(_UnitRanker):
    """A KenLM n-gram of any order (the `kenlm` module and a model file, binary or ARPA; neither is
    a dependency of the app)."""
    name = 'kenlm'

    def __init__(self, path):
        import kenlm
        self._kenlm = kenlm
        self.model = kenlm.Model(path)
        self.order = self.model.order

    def _start(self, sentence_start):
        state = self._kenlm.State()
        if sentence_start:
            self.model.BeginSentenceWrite(state)
        else:
            self.model.NullContextWrite(state)
        return state

    def _step(self, state, unit):
        after = self._kenlm.State()
        return self.model.BaseScore(state, unit, after), after

    def score(self, texts):
        return [self.model.score(' '.join(ngram_tokens(t)), bos=True, eos=True) * math.log(10)
                for t in texts]


class DamagedModel(Exception):
    """A language model whose head is right and whose numbers are not. Checking all 50 MB at each opening costs
    too much, so it is met only by a list that comes to the damaged place."""


class NgramRanker(_UnitRanker):
    """An n-gram file of our own format (char_ngram.py, made by tools/build_char_ngram.py), read
    without KenLM."""
    name = 'char-ngram'

    def __init__(self, path):
        from whispernib import char_ngram
        self.model = char_ngram.CharNgram(path)
        self.order = self.model.order

    def _start(self, sentence_start):
        return self.model.begin() if sentence_start else self.model.nothing()

    def _step(self, state, unit):
        try:
            return self.model.step(state, unit)
        except (IndexError, ValueError, OverflowError) as error:    # a number that points outside its block
            raise DamagedModel(f'the model file is damaged ({type(error).__name__})') from error

    def score(self, texts):
        return [self._feed(self.model.begin(), ngram_tokens(t) + ['</s>'])[0] * math.log(10)
                for t in texts]


def sentence_window(text, start, end, reach=CONTEXT_REACH):
    """[a, b) around the span: from the sentence end before it to the one after it, at most
    `reach` characters on either side."""
    a = max(0, start - reach)
    for m in SENTENCE_END.finditer(text, a, start):
        a = m.end()
    b = min(len(text), end + reach)
    m = SENTENCE_END.search(text, end, b)
    if m:
        b = m.start()
    return a, b


# -- the engine ---------------------------------------------------------------------------------

Suggestion = namedtuple('Suggestion', 'start end text rank sound kind score learned first', defaults=(False,))
# text replaces [start, end). `sound` / `kind` describe the part of it that changes (Candidate);
# `learned`: the user made this replacement before. `first`: the highlight begins on row 0 and not on row 1. The row of a word of the person that has the sound of the whole text
# to replace has the sound 'taught' and the score 0: nothing scored it.

TAUGHT_LENGTHS = 2, 3, 4    # Han characters of a piece around a clicked one that such a word may replace

Option = namedtuple('Option', 'text nats candidate learned fair', defaults=(None,))
# nats: all priors. fair: only that of the sound, without what the person's corrections and words add; None: it is no
# word of everybody's dictionary


class CandidateEngine:
    """Loads the lexicon and the ranker once, on first use, and suggests replacements.

    `lexicon_loader()` returns a lexicon.Words (or raises OSError); `ranker_loader()` a Ranker;
    `learned()` the current learned_corrections.Learned (None: nothing to learn from).
    `own` is a terms.TermSource (None: none), 「詞庫」: its terms are candidates by their sound, its weights
    count, and its blocked words are never offered, whatever source has them.
    `taught` is another one, for words the user taught to an input method by hand (#439); `by_itself` one for those
    that an input method learned by itself (#527, nothing yet). With `learned` they are the sources of the
    person's own words (dictionary_federation.py).
    `always`: the exchanges of sounds that give the last rows for each selection. When the text to replace is no word
    (`_no_word`) those of `narrow` count too, and both may give row 0 and rows of the first page. `close`: the ones
    that may give row 0 for each selection, also for a part of it. None of those in the program: they did not pass
    (close_sounds.PRICES); a measurement gives them.
    `files`: {DICTIONARY, MODEL: the candidate_files.ListFile that the two loaders open} (#534), None: no such
    files. `installed`: they come with the program, so one that is missing or damaged is a fault (`faults`).
    `join(lexicon)` puts the words of other sources behind the dictionary (word_sources.with_sources); None: no such.
    `can_warm()` says whether `warm` may load the dictionary: opening a window must not start a
    download. For a worker thread; one lock keeps two first calls from loading twice."""

    RETRY_S = 60.0      # a dictionary or a model that could not be had is asked for again after this

    def __init__(self, lexicon_loader, ranker_loader=PriorRanker, learned=None,
                 can_warm=lambda: True, own=None, close=None, narrow=close_sounds.NARROW,
                 taught=None, files=None, installed=False, by_itself=None, always=close_sounds.ALWAYS,
                 join=None):
        self._join = join
        self._files, self.installed = files or {}, installed
        self._model_failed = None   # when the last load of the model failed; None: it did not
        self._model_said = None     # what the log says of it already
        self._checked = None        # the model whose every byte was looked at (`check`)
        self.close, self.narrow, self.always = close or {}, narrow, always
        self._lexicon_loader = lexicon_loader
        self._ranker_loader = ranker_loader
        self._corrected = dictionary_federation.Corrections(learned)
        self._dictionary = dictionary_federation.Terms('custom dictionary', own, excludes=True)
        self._federation = dictionary_federation.Federation((       # the order is the priority
            self._corrected, self._dictionary, dictionary_federation.Terms('taught by hand', taught),
            dictionary_federation.Terms('learned by itself', by_itself)))
        self._never = frozenset()   # the blocked words
        self._can_warm = can_warm
        self._lock = threading.Lock()
        self._failed = None         # (when, the class, the message) of the last failed load
        self.lexicon = None
        self.ranker = None

    @property
    def faults(self):
        """DICTIONARY, MODEL: the files of the installation that are missing or damaged, with no good one in the
        person's data folder, as far as the worker has met it. No file is looked at; for any thread."""
        return frozenset(name for name, file in self._files.items() if self.installed and file.fault)

    def ready(self):
        with self._lock:
            try:
                self._load_lexicon()
            finally:                    # both files are looked at, also when the first one fails
                if self.lexicon is not None or self._files:
                    self._load_ranker()
        return self.lexicon, self.ranker

    def _load_lexicon(self):
        if self.lexicon is not None:
            return
        if self._failed and time.monotonic() - self._failed[0] < self.RETRY_S:
            raise self._failed[1](self._failed[2])
        try:
            lexicon = self._lexicon_loader()
            self.lexicon = lexicon if self._join is None else self._join(lexicon)
        except (OSError, EOFError) as error:
            kind = next((k for k in (DownloadFailed, NoGoodFile) if isinstance(error, k)), OSError)
            self._failed = (time.monotonic(), kind, str(error))
            raise

    def _load_ranker(self):
        """The model, asked for again RETRY_S after it could not be had; meanwhile the order without one."""
        why = None
        if (self.ranker is None if self._model_failed is None
                else time.monotonic() - self._model_failed >= self.RETRY_S):
            try:
                self.ranker, self._model_failed = self._ranker_loader(), None
            except Exception as error:     # no kenlm, a missing or unreadable model: fall back
                self._model_failed, why = time.monotonic(), str(error) or type(error).__name__
        if self.ranker is None and self.lexicon is not None:
            self.ranker = without_model(self.lexicon.base)
        if why is not None and why != self._model_said:
            self._model_said = why
            print(f'candidates: no language model ({why}); order: {getattr(self.ranker, "name", "none")}')

    def _leave_model(self, error):
        """The model in use turned out to be damaged. The good one of the person's data folder takes its place, else
        the order without a model. One that is no ListFile is left for the rest of the run."""
        with self._lock:
            left, self.ranker = self.ranker, None
            ours = MODEL in self._files and self._files[MODEL].refuse()
            if ours:
                with contextlib.suppress(BufferError):  # let go of it: Windows replaces no file that is mapped
                    left.model.close()
                self._model_failed = None
                self._load_ranker()
            else:
                self.ranker = without_model(self.lexicon.base)
        print(f'candidates: {error}; order from now on: {getattr(self.ranker, "name", "none")}')

    def check(self):
        """Look at every byte of the model, once: a damaged place in the middle gives a wrong order and no error.
        It reads the whole file, so it comes after `warm`."""
        from whispernib.char_ngram import ModelError
        while MODEL in self._files and self._files[MODEL].in_use:
            model = getattr(self.ranker, 'model', None)
            if model is None or model is self._checked:
                return
            self._checked = model
            try:
                model.verify()
            except ModelError as error:
                self._leave_model(error)        # and the one that takes its place is looked at too

    def reload(self):
        """A file has come: ask for what is not there now, not after RETRY_S."""
        with self._lock:
            self._failed = None
            if self._model_failed is not None:
                self._model_failed = -math.inf
        try:
            self.ready()
        finally:
            self.check()

    @property
    def download_failed(self):
        """Whether there is no dictionary because it could not be downloaded, so that a network helps."""
        return self.lexicon is None and self._failed is not None and self._failed[1] is DownloadFailed

    def warm(self):
        """Load everything before the first list is asked for, when that needs no download."""
        if self._can_warm():
            self.ready()
            self._corrections(for_a_list=False)

    def _corrections(self, for_a_list=True):
        """Ask the sources of the person's words for what they have now. Returns the Learned, or None."""
        self._federation.refresh(self.lexicon, for_a_list)
        self._never = self._federation.blocked()
        return self._corrected.learned

    @property
    def _own(self):
        """The OwnTerms of 「詞庫」, or None: they count among everybody's words too, as a part of the text."""
        return self._dictionary.index

    @property
    def source(self):
        return 'cedict+' + (self.ranker.name if self.ranker is not None else 'none')

    def _options(self, text, start, end, merges, learned, now):
        """The Options for exactly text[start:end]: every prior is in `nats`, the ranker's score
        is not."""
        span = text[start:end]
        found = {}                  # the text: (its Candidate, the nats of its sound)
        theirs = set()              # those that everybody's dictionary does not give
        if all(is_han(c) for c in span):
            if len(span) <= Lexicon.MAX_LENGTH:
                readings = self.lexicon.span_readings(span)
                for c in span_candidates(self.lexicon, text, start, end, merges):
                    found[c.text] = c, prior(self.lexicon, c, readings)
            for own in self._own.sounding_like(self.lexicon, span) if self._own else ():
                if own.text not in found:
                    kind = 'same' if len(own.text) == len(span) else 'other'
                    c = Candidate(start, end, own.text,
                                  'homophone' if own.same_sound else 'tw-near', kind)
                    found[own.text] = c, PRIOR[c.sound] + PRIOR_SAME_TONES * own.same_tones
                    theirs.add(own.text)
        bonuses = learned.bonuses(span, now) if learned is not None else {}
        for new in bonuses:
            if new not in found and (new in self.lexicon or not learned.only_widened(span, new)):
                found[new] = Candidate(start, end, new, 'learned', 'other'), 0.0
                theirs.add(new)
        out = []
        for new, (candidate, nats) in found.items():
            if new.casefold() in self._never:
                continue
            said = bonuses.get(new, 0.0)
            if candidate.sound != 'learned':
                said += self._used(new, learned)
            # The weight of a term comes from the same texts and corrections, so they do not add up
            if self._own:
                said = max(said, self._own.weight(new))
            out.append(Option(new, nats + said, candidate, new in bonuses, None if new in theirs else nats))
        return out

    @staticmethod
    def _used(word, learned):
        return PRIOR_USED * math.log2(1 + learned.used(word)) if learned is not None else 0.0

    def _no_word(self, span):
        """Whether `span`, all of what the list replaces, may ask for the narrow case (close_sounds.NARROW): two or
        more Han characters that are no word, neither of the dictionary nor of the user. Parts of it are not looked
        at: nearly every two characters side by side are no word."""
        return (2 <= len(span) <= Lexicon.MAX_LENGTH and all(is_han(c) for c in span)
                and span not in self.lexicon and not MEASURED.fullmatch(span)
                and not (self._own and span in self._own))

    def _close_options(self, text, start, end, known, learned):
        """(the Options of `always`, and of `narrow` where it counts; those of `close`) for text[start:end]: whole texts
        for the span, without those in `known`; at most MAX_CLOSE together."""
        def options(a, b, prices):
            span = text[a:b]
            if len(span) > Lexicon.MAX_LENGTH or not all(is_han(c) for c in span):
                return
            for word, (candidate, price) in close_candidates(self.lexicon, text, a, b, prices).items():
                new = text[start:a] + word + text[b:end]
                if new != text[start:end] and new not in known \
                        and word.casefold() not in self._never and new.casefold() not in self._never:
                    yield Option(new, price + self._used(word, learned), candidate, False)

        def best(found, most):
            out = {}
            for option in sorted(found, key=lambda o: (
                    -o.nats - (self.lexicon.frequency(o.candidate.text) or 0.0), o.text)):
                out.setdefault(option.text, option)
            return list(out.values())[:most]
        exchanges = {**self.narrow, **self.always} if self._no_word(text[start:end]) else self.always
        whole = best(options(start, end, exchanges), MAX_CLOSE)
        if not self.close:
            return whole, []
        first = {o.text for o in whole}
        return whole, best((o for a, b in itertools.combinations(range(start, end + 1), 2)
                            for o in options(a, b, self.close) if o.text not in first), MAX_CLOSE - len(whole))

    @staticmethod
    def _close_row(ranked, narrow):
        """The one of `ranked` (`_ranked`), best first, for the row of its own, or None. The narrow case goes
        before a counted exchange, whatever their gains: what is selected is no word."""
        clear = [x for x in ranked if x[1].candidate.sound == 'close' and x[0] > CLOSE_MARGIN]
        return next((x for x in clear if x[1].text in narrow), clear[0] if clear else None)

    def _gives_way(self, option):
        """Whether a row may be taken for a close word: two syllables run together, and nothing that the person
        wrote, taught or chose before."""
        return option.candidate.sound == 'fused' and not option.learned and not any(
            text in self._federation for text in (option.text, option.candidate.text))

    def _new_words(self, rows, span):
        """Those of `rows` that are a word which only another source has, with the sound of all of `span`."""
        keys = {word_key(r.syllables) for r in self.lexicon.span_readings(span)} if len(span) <= Lexicon.MAX_LENGTH else ()
        new = {word for key in keys for word in self.lexicon.words_of(key) if self.lexicon.is_new(word)}
        return [x for x in rows if x[1].text in new] if new else []

    def _with_close_rows(self, rows, new, close, page):
        """`rows` of `_ranked`, best first, the first `page` of them ending with up to CLOSE_ROWS others, each in the place
        of a fused row, the last one first (#543): those of `new` (`_new_words`) that stand behind that page, then the
        rows `close`. When there are later pages, the fused rows go behind all others: nothing else moves. Else they go
        away. A tone that differs too costs nothing: a price for it put no right word among the first three (2026-12-29,
        86 sentences, 0.75 to 3 nats)."""
        first, later = rows[:page], rows[page:]
        weak = [i for i, x in enumerate(first) if self._gives_way(x[1])][-CLOSE_ROWS:]
        able = {x[1].text for x in new}
        taken = [*(x for x in later if x[1].text in able), *close][:len(weak)]
        gone = weak[len(weak) - len(taken):]
        given = {x[1].text for x in taken}
        return [*(x for i, x in enumerate(first) if i not in gone), *taken,
                *(x for x in later if x[1].text not in given), *(first[i] for i in gone if later)]

    def _with_last_rows(self, rows, zero, close, whole, limit):
        """The first `limit` of `rows`, the last ones of them up to LAST_ROWS of the rows `close`, best first, that stand
        nowhere else; `whole(row)` is the text that a row makes. No row of the first page gives way, no word of the
        person and no close word: fused rows go first, the last one first, then the last rows (#543)."""
        rows = rows[:limit]
        shown = {whole(x) for x in (*rows, zero) if x is not None}
        close = [x for x in close if whole(x) not in shown][:LAST_ROWS]
        for _ in range(len(rows) + len(close) - limit):
            able = [i for i, x in enumerate(rows) if i >= dictionary_federation.FIRST_PAGE
                    and not isinstance(x, Suggestion) and x[1].candidate.sound != 'close']
            if not able:
                break
            del rows[next((i for i in reversed(able) if self._gives_way(rows[i][1])), able[-1])]
        return rows + close[:limit - len(rows)]

    def _taught_pieces(self, text, start, end):
        """The pieces of `text` that a word of the person may replace: all of the selection [start, end), or
        for a click (start == end) every row of TAUGHT_LENGTHS Han characters with the character there. A
        longer selection is no piece here: `_own_rows` adds what everybody's words replace."""
        if start != end:
            spans = [snap_span(text, start, end)]
        else:
            unit = unit_at(text, start)
            spans = [(a, a + n) for n in TAUGHT_LENGTHS
                     for a in range(max(0, unit[1] - n), min(unit[0], len(text) - n) + 1)] if unit else []
        return [span for span in spans if span is not None and span[1] - span[0] in TAUGHT_LENGTHS
                and all(is_han(c) for c in text[slice(*span)])]

    def _own_rows(self, text, start, end, span, now):
        """The Suggestions for the person's own words, the best first (#537): each has the sound of a whole piece of
        the text (`_taught_pieces`; `span`, what everybody's words replace, is one too), which it replaces. The word
        for a longer piece goes first (#440), then by `dictionary_federation.order`."""
        found = {}              # the whole text: (its key, its Suggestion)
        for a, b in dict.fromkeys([span, *self._taught_pieces(text, start, end)]):
            piece = text[a:b]
            if not all(is_han(c) for c in piece):
                continue
            for own in self._federation.words(self.lexicon, piece, now, chosen=(a, b) == span):
                key = (a - b, *dictionary_federation.order(own), a)
                new = text[:a] + own.text + text[b:]
                if new not in found or key < found[new][0]:
                    found[new] = key, Suggestion(a, b, own.text, 0, 'taught', 'same' if len(own.text) == b - a
                                                 else 'other', 0.0, own.corrected)
        return [row for _, row in sorted(found.values())]

    def _gains(self, text, start, end, options, earlier='', close=()):
        """[(nats over the text as it is, Option, what the ranker alone gives)]: each Option's text put in place of
        text[start:end]. `close`: the Options of a close sound, at most MAX_CLOSE."""
        a, b = sentence_window(text, start, end)
        if len(options) > MAX_CANDIDATES:
            # by the text too: the options come out of sets, whose order differs from run to run
            options = sorted(options, key=lambda o: (-o.nats, o.text))[:MAX_CANDIDATES]
        options = [*options, *close]
        before = (earlier + '\n' if earlier else '') + text[:a]
        as_it_is, *scores = self.ranker.rank(text[a:start], text[end:b],
                                             [text[start:end]] + [o.text for o in options],
                                             before[-EARLIER_REACH:])
        out = []
        for option, score in zip(options, scores):
            gain = said = score - as_it_is
            if option.learned or option.candidate.kind == 'other':
                # The user has said it can be right, by a correction or by a reading, so a model only
                # adds to that: an n-gram cannot judge a Latin word in the place of Han characters.
                gain = max(gain, 0.0)
            if not self.ranker.uses_context:
                gain += PRIOR_LENGTH * (option.candidate.end - option.candidate.start - 1)
            out.append((gain + option.nats, option, said))
        return out

    def word_at(self, text, position, now=None, earlier=''):
        """The span a double click at `position` means: the `dictionary_word` there, never less.
        It becomes longer when a span around the character that reaches past the word has the better
        replacement by a clear margin (SURE_NATS, EXTEND_NATS): then an error has cut the word in
        two (「問提」 is no word, 「問題」 is), and the span is both together. Not with a ranker that does
        not widen (`Ranker.widens`). None where there is no word."""
        unit = unit_at(text, position)
        if unit is None:
            return None
        self.ready()
        return self._word_at(text, position, unit, self._corrections(), now, earlier)

    def _word_at(self, text, position, unit, learned, now, earlier):
        word = dictionary_word(self.lexicon.base, text, position)
        if not self.ranker.widens:
            return word
        inside, longer = 0.0, []
        for start, end in windows_around(text, *unit):
            options = self._options(text, start, end, False, learned, now)
            if options:
                gain = max(g for g, *_ in self._gains(text, start, end, options, earlier))
                if word[0] <= start and end <= word[1]:
                    inside = max(inside, gain)
                else:
                    longer.append((gain, start, end))
        if not longer:
            return word
        gain, _, start, end = max((g, b - a, a, b) for g, a, b in longer)
        if gain > inside + EXTEND_NATS or (gain >= inside and gain > SURE_NATS):
            return min(start, word[0]), max(end, word[1])
        return word

    def suggest(self, text, start, end, limit=MOST_ROWS, now=None, earlier=''):
        """At most `limit` Suggestions with the ranks 1, 2, ..., and behind them at most one with the rank CLOSE_RANK
        (row 0), whatever `limit` is: the best word of the person, else one of a close sound; for the selection
        [start, end) of `text`, or for the word at `start` when start == end (`word_at`). Nine ranks are one page
        (dictionary_federation.FIRST_PAGE). All of them but the words of the person, each of which has a span
        of its own, replace ONE span: that
        word, or the selection without the marks at its ends. A replacement of a part of the span
        is offered as the whole span with that part changed, so a selection that took in a correct
        character never costs the user that character. [] when there is nothing to offer. `now`
        (seconds since the epoch) is for replays. `earlier`: the text of the segments before this one,
        one on a line; only the ranker sees it (`Ranker`). A model that turns out to be damaged is left
        (`_leave_model`), and the list is made without it."""
        while True:
            try:
                return self._suggest(text, start, end, limit, now, earlier)
            except DamagedModel as error:
                self._leave_model(error)

    def _suggest(self, text, start, end, limit, now, earlier):
        chosen = start != end
        unit = None if chosen else unit_at(text, start)
        span = snap_span(text, start, end) if chosen else unit
        if span is None:
            return []
        self.ready()
        learned = self._corrections()
        if not chosen:
            span = self._word_at(text, start, unit, learned, now, earlier)
        own = self._own_rows(text, start, end, span, now)
        fair = {} if own else None
        ranked, near = self._ranked(text, *span, chosen, learned, now, earlier, fair)
        everybodys = [x for x in ranked if x[1].candidate.sound != 'close']
        new = self._new_words(everybodys, text[slice(*span)])
        last = new + [x for x in ranked if x[1].text in near]
        if self._no_word(text[slice(*span)]):
            narrow = near
        else:                   # a word: they are for the last rows only
            narrow, new, ranked = frozenset(), [], [x for x in ranked if x[1].text not in near]
        page = min(limit, dictionary_federation.FIRST_PAGE)
        if own:
            zero, rows = self._joined(text, *span, own, ranked, narrow, everybodys, new, fair, page, learned, now)
        else:
            zero = self._close_row(ranked, narrow)
            close = [x for x in ranked if x[1].text in narrow and x is not zero]        # not twice
            rows = self._with_close_rows(everybodys, new, close, page)

        def whole(row):
            a, b, new = (row.start, row.end, row.text) if isinstance(row, Suggestion) else (*span, row[1].text)
            return text[:a] + new + text[b:]
        rows = self._with_last_rows(rows, zero, last, whole, limit)
        numbered = [*enumerate(rows, 1), *([(CLOSE_RANK, zero)] if zero is not None else [])]
        return [row._replace(rank=rank) if isinstance(row, Suggestion) else
                Suggestion(*span, row[1].text, rank, row[1].candidate.sound, row[1].candidate.kind, round(row[0], 3),
                           row[1].learned) for rank, row in numbered]

    def _joined(self, text, start, end, own, ranked, narrow, everybodys, new, fair, page, learned, now):
        """(row 0 or None, the other rows): own words and everybody's in one list (`dictionary_federation.arrange`).
        Everybody's best word is the first one of the same scores without the person's part: `fair`, see `_ranked`.
        The model is not asked again for it. `everybodys`: `ranked` without the close words, which come in here as in a
        list without own words, before the own words do."""
        def whole(option):
            return text[:start] + option.text + text[end:]
        scored = [(x[2] + fair[x[1].text], x) for x in everybodys if x[1].text in fair]
        top = max((score for score, _ in scored), default=0.0)
        best = min((x for score, x in scored if score == top), default=None, key=lambda x: (    # as `_ranked` orders
            -self.lexicon.lines(x[1].candidate.text), x[1].text))
        places = {text[:row.start] + row.text + text[row.end:]: n for n, row in enumerate(own)}
        at = places.get(whole(best[1])) if best is not None else None
        twin = own.pop(at) if at is not None else None
        zero = None if own else self._close_row(ranked, narrow)
        given = {x[1].text for x in ranked if x is zero or whole(x[1]) in places}
        close = [x for x in ranked if x[1].text in narrow - given]
        others = [x for x in self._with_close_rows(everybodys, new, close, page)
                  if x is not best and x[1].text not in given]
        if twin is not None:
            best = best[0], best[1]._replace(learned=best[1].learned or twin.learned), best[2]
        if own and own[0].learned:
            # Enter repeats the correction. Was the same text corrected to both words: the one it was corrected to more
            # often, and row 0 when that is equal
            times = learned.replaced(text[start:end], now) if (own[0].start, own[0].end) == (start, end) else {}
            theirs, one = (times[word].times if word in times else 0
                           for word in (own[0].text, best[1].text if best is not None else None))
            own[0] = own[0]._replace(first=theirs >= one)
        first, rows = dictionary_federation.arrange(best, twin is not None, own, others, OWN_ON_FIRST_PAGE)
        return first if first is not None else zero, rows

    def _ranked(self, text, start, end, chosen, learned, now, earlier, fair):
        """([(gain, Option, the ranker's part of the gain)], the best first, for text[start:end]; the texts of
        `always` and `narrow` among them). `fair`: None, or a dict to be filled: {text: the nats of its sound} for what everybody's
        dictionary gives, without what the person's words and corrections add. Only a list with own words needs it."""
        span = start, end
        found = {}
        length = 0.0 if self.ranker.uses_context else PRIOR_LENGTH
        for a, b in itertools.combinations(range(start, end + 1), 2):
            if cuts_a_word(text, a, b):
                continue
            for option in self._options(text, a, b, chosen and (a, b) == span, learned, now):
                new = text[start:a] + option.text + text[b:end]
                if fair is not None and option.fair is not None:
                    fair[new] = max(fair.get(new, -math.inf), option.fair + length * (b - a - 1))
                if new not in found or option.nats > found[new].nats:
                    found[new] = option._replace(text=new)
        options = [option for new, option in found.items()
                   if new != text[start:end] and new.casefold() not in self._never]
        # without a model or frequencies nothing can say that a word is clearly better
        narrow, counted = self._close_options(text, start, end, found, learned) \
            if self.ranker.uses_context else ([], [])
        if not options and not narrow and not counted:
            return [], frozenset()
        ranked = sorted(self._gains(text, start, end, options, earlier, narrow + counted),
                        key=lambda x: (-x[0], -self.lexicon.lines(x[1].candidate.text),
                                       x[1].text))
        return ranked, frozenset(o.text for o in narrow)


def timed_suggest(engine, text, start, end, limit=MOST_ROWS, now=None, earlier=''):
    """(suggestions, milliseconds) of one `suggest` (the measurement of #242)."""
    t0 = time.perf_counter()
    out = engine.suggest(text, start, end, limit, now, earlier)
    return out, (time.perf_counter() - t0) * 1000.0


# -- where the dictionary and the model live ------------------------------------------------

CEDICT_URL = 'https://www.mdbg.net/chinese/export/cedict/cedict_1_0_ts_utf-8_mdbg.txt.gz'
CEDICT_FILE = 'cedict_1_0_ts_utf-8_mdbg.txt.gz'
LM_ENV = 'WHISPERNIB_CANDIDATE_LM'      # an n-gram file (ours or KenLM's) in the place of the program's own


def dictionary_dir():
    from whispernib import app_paths
    return os.path.join(app_paths.user_data_dir(), 'dictionaries')


class DownloadFailed(OSError):
    """The dictionary is not here and the network did not give it: another try later can help. Any other OSError
    is about this computer: a folder or a file."""


def _from_the_net(ask, *args, **options):
    import http.client
    try:
        return ask(*args, **options)
    except (OSError, http.client.HTTPException) as error:
        raise DownloadFailed(str(error) or type(error).__name__) from error


def ensure_cedict(directory=None, url=CEDICT_URL, timeout=30):
    """The CC-CEDICT file in the app's data folder, downloaded unmodified when the dictionary of the program
    is missing or damaged (CC BY-SA 4.0, MDBG). Raises DownloadFailed, or another OSError when it cannot be
    written."""
    import urllib.request
    directory = directory or dictionary_dir()
    path = os.path.join(directory, CEDICT_FILE)
    if os.path.exists(path):
        return path
    os.makedirs(directory, exist_ok=True)
    part = path + '.part'
    with _from_the_net(urllib.request.urlopen, url, timeout=timeout) as response, open(part, 'wb') as out:
        while chunk := _from_the_net(response.read, 1 << 16):
            out.write(chunk)
    try:
        with gzip.open(part, 'rt', encoding='utf-8') as f:     # a truncated file fails here
            if not any(CEDICT_LINE.match(line) for line in itertools.islice(f, 200)):
                raise DownloadFailed('the downloaded CC-CEDICT file has no entries')
            for _ in f:
                pass
    except (gzip.BadGzipFile, EOFError, UnicodeDecodeError, zlib.error) as error:   # a sign-in page of a network, a cut
        raise DownloadFailed(f'the downloaded CC-CEDICT file is damaged ({type(error).__name__})') from error
    os.replace(part, path)
    return path


LEXICON_FILE = 'lexicon-1.bin'          # lexicon.VERSION: a new version is a new file


def shipped_lexicon_path():
    """The file that comes with the program (lexicon.SHIPPED)."""
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), LEXICON_FILE)


def lexicon_path():
    """Where the compact dictionary lies: the one place that says so. It comes with the program; without
    it, the one that `load_lexicon` made on this computer."""
    shipped = shipped_lexicon_path()
    return shipped if os.path.exists(shipped) else os.path.join(dictionary_dir(), LEXICON_FILE)


def lexicon_places():
    """Where a good one may lie, the best first: the program's own; the one in the person's data folder, which was
    downloaded (candidate_files.py) or made there."""
    return shipped_lexicon_path(), os.path.join(dictionary_dir(), LEXICON_FILE)


def open_lexicon(source):
    """The CompactLexicon of a file, or of its bytes, with every byte checked (1.2 ms): a damaged one would give
    wrong words, or an error in the middle of a list. For a worker thread. Raises LexiconError."""
    lexicon = CompactLexicon(source)
    try:
        lexicon.verify()
    except LexiconError:
        lexicon.close()
        raise
    return lexicon


def load_lexicon(path=None, cedict=ensure_cedict):
    """For a run from source; an installed program downloads nothing by itself (`default_engine`).
    The CompactLexicon at `path`; None: the one that comes with the program, and the user's own folder
    when that is missing or damaged. A file there that is missing or cannot be read is made first, from the
    one that `cedict()` names, which may be downloaded. When the made file cannot be written, this run uses
    it from memory."""
    if path is None:
        try:
            return open_lexicon(shipped_lexicon_path())
        except OSError as error:
            print(f'candidates: the dictionary of the program cannot be read ({error})')
        path = os.path.join(dictionary_dir(), LEXICON_FILE)
    try:
        return open_lexicon(path)
    except FileNotFoundError:
        pass
    except LexiconError as error:
        print(f'candidates: {error}; it is made again')
    data = build(cedict())
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        write_lexicon(data, path)
        return CompactLexicon(path)
    except OSError as error:
        print(f'candidates: the dictionary file was not written ({type(error).__name__})')
        return CompactLexicon(data)


class InstalledLexicon:
    """The compact dictionary when it is on this computer, for a reader that can do without: it is never
    made or downloaded here. `get()` gives the same object until a file changed, or None. `path()`: the only
    place to look at; None: `lexicon_places`."""

    def __init__(self, path=None):
        self._places = lexicon_places if path is None else lambda: (path(),)
        self._stamps, self._lexicon = [], None

    def get(self):
        stamps = [(path, seen) for path in self._places() if (seen := candidate_files.stamp(path)) is not None]
        if stamps != self._stamps:
            self._stamps, self._lexicon = stamps, None
            for path, _ in stamps:
                try:
                    self._lexicon = open_lexicon(path)
                    break
                except OSError as error:
                    print(f'the pronunciation dictionary is not used ({type(error).__name__})')
        return self._lexicon


def without_model(lexicon):
    """The ranker for a user who has no language model (the maintainer, 2026-12-24): by how common the
    words are, when the dictionary file says it; else by the sound."""
    if lexicon.frequency('') is None:
        return PriorRanker()
    from whispernib.word_frequency import FrequencyRanker
    return FrequencyRanker(lexicon)


def load_ranker(path):
    """The ranker for a model file: a file of our format says so in its first bytes, any other one
    is KenLM's."""
    from whispernib import char_ngram
    return NgramRanker(path) if char_ngram.is_char_ngram(path) else KenLMRanker(path)


MODEL_FILE = 'zhwiki-20261201-s2tw-3gram.ngram'


def model_path():
    """The language model that comes with the program (#275; the maintainer, 2026-12-24): a character trigram of
    Chinese Wikipedia, CC BY-SA 4.0. Both packages have it; it is too large for git, so a source checkout gets
    it with tools/fetch_candidate_model.py. The pin of its bytes is in packaging/linux/pins.env."""
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), MODEL_FILE)


def model_places():
    """Where a good one may lie: the program's own, then the one that the person downloaded (candidate_files.py)."""
    return model_path(), os.path.join(dictionary_dir(), MODEL_FILE)


def list_files():
    """{DICTIONARY, MODEL: its candidate_files.ListFile}: which file is used, and whether there is a good one."""
    from whispernib.char_ngram import ModelError
    return {DICTIONARY: candidate_files.ListFile('dictionary', lexicon_places, open_lexicon, LexiconError),
            MODEL: candidate_files.ListFile('language model', model_places, NgramRanker, ModelError)}


def default_ranker(model=None):
    """The model that LM_ENV names, else that of `model`, its ListFile. Raises when there is none that can be used;
    the engine then goes on without one (`CandidateEngine.ready`)."""
    named = os.environ.get(LM_ENV)
    if named and os.path.exists(named):
        return load_ranker(named)
    return (model or list_files()[MODEL]).open()


def default_engine():
    """The app's engine: the compact dictionary and the trigram of the program, the
    corrections in the recordings folder, the personal dictionary, and the words taught to an input
    method while the settings for them say so. An installed program asks the network for nothing here (#534)."""
    from whispernib import (
        app_paths, bopomofo_taught, input_method_words, learned_corrections, personal_dictionary, word_sources)
    files, installed = list_files(), app_paths.is_frozen()
    return CandidateEngine(
        files[DICTIONARY].open if installed else lambda: load_lexicon(), lambda: default_ranker(files[MODEL]),
        learned_corrections.LearnedFile(app_paths.recordings_dir).get,
        can_warm=lambda: installed or os.path.exists(lexicon_path())
        or os.path.exists(os.path.join(dictionary_dir(), CEDICT_FILE)),
        own=personal_dictionary.default_dictionary(),
        taught=input_method_words.TaughtWords(input_method_words.default_words(), bopomofo_taught.default_words()),
        files=files, installed=installed, join=word_sources.with_sources)
