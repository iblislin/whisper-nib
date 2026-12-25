# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Replacement candidates for a span of a dictation (#242, dev mode only): select a wrong word in the
correction box, pick a word that SOUNDS like it instead of typing.

Nothing here touches Qt; the correction panel calls `CandidateEngine.suggest` on a worker thread.

**Where candidates come from.**
- A pronunciation dictionary (CC-CEDICT, CC BY-SA 4.0, read as it is published: `load_cedict`). A
  word is a candidate for a span when one of its readings has the same toneless syllables as one of
  the span's readings under the Taiwan-accent mergers of #62 (zh/z, ch/c, sh/s, -ing/-in, -eng/-en;
  `accent_key`). #229 decided that the length may change by one syllable for two syllables run
  together, never free insertion: one character becomes a two-character word whose FUSED reading
  (first syllable's initial + second syllable's final, `fuse`) is the character's, and two
  characters become one character with their fused reading. So 「醬」 can become 「這樣」.
- What the user replaced the same text with before (learned_corrections.py). Such a replacement
  need not sound alike or be Han: it is how a Latin name written in Han characters gets fixed.

**What one list replaces.** All candidates of a list replace ONE span, which holds what the box shows
as selected (`CandidateEngine.suggest`). A double click selects the word, as in a browser: the
sentence is cut into dictionary words (`dictionary_word`; Qt's own takes the whole run of Han
characters). The list replaces more than that word when an error has cut a word in two
(`CandidateEngine.word_at`).

**The order.** score = what the ranker gives the sentence with the candidate in it, over the
sentence as it is + the prior (`PRIOR*`) + the user's own word use and corrections
(`Learned.used`, `Learned.bonuses`; the weights are in learned_corrections.py).

**A new language model** (#229) is a `Ranker`; its docstring is the contract: what it gets, what it
returns, and the time it has. A KenLM file over the `ngram_tokens` units needs no code: name it in
WHISPERNIB_CANDIDATE_LM (`default_ranker`). Without a model `PriorRanker` orders by the prior, the
user's corrections and the number of dictionary entries.
"""
import contextlib
import functools
import gzip
import io
import itertools
import math
import os
import re
import threading
import time
from collections import defaultdict, namedtuple
from collections.abc import Mapping

# -- readings and the Taiwan-accent mergers ---------------------------------------------------

# Initials, longest first so that zh is not read as z + h. y and w are not initials: they are
# written glides, expanded into the final by `split_syllable`.
INITIALS = ('zh', 'ch', 'sh', 'b', 'p', 'm', 'f', 'd', 't', 'n', 'l', 'g', 'k', 'h', 'j', 'q',
            'x', 'r', 'z', 'c', 's')
_FLAT = {'zh': 'z', 'ch': 'c', 'sh': 's'}
# The pinyin spellings that abbreviate a final (iou -> iu, uei -> ui, uen -> un)
_ABBREVIATED = {'iu': 'iou', 'ui': 'uei', 'un': 'uen'}
# A non-palatal initial before i/ü becomes the palatal one in a fused syllable (z + iang = jiang)
_PALATAL = {'z': 'j', 'g': 'j', 'c': 'q', 'k': 'q', 's': 'x', 'h': 'x'}

Reading = namedtuple('Reading', 'syllables tones')


def is_han(ch):
    code = ord(ch)
    return 0x4e00 <= code <= 0x9fff or 0x3400 <= code <= 0x4dbf or 0xf900 <= code <= 0xfaff


# The functions of one or two syllables are cached: there are about 1,300 syllables, and reading
# the dictionary asks for each of them hundreds of times.

@functools.lru_cache(maxsize=None)
def split_tone(syllable):
    """(toneless lower-case syllable with ü as v, tone) of a numbered one; no number is tone 5."""
    tone = int(syllable[-1]) if syllable and syllable[-1] in '12345' else 5
    return re.sub(r'[1-5]$', '', syllable).lower().replace('u:', 'v'), tone


def split_syllable(syllable):
    """(initial, final) of a toneless pinyin syllable, the final written in full: the y / w glides
    expanded (yang -> iang, wo -> uo, yu -> vu written v), ju / qu / xu read as jv / qv / xv, and
    iu / ui / un as iou / uei / uen. ü may be written v or u:."""
    s = syllable.lower().replace('ü', 'v').replace('u:', 'v')
    s = re.sub(r'[1-5]$', '', s)
    if s.startswith('y'):
        rest = s[1:]
        if rest.startswith('u'):
            return '', 'v' + rest[1:]
        return '', rest if rest.startswith('i') else 'i' + rest
    if s.startswith('w'):
        rest = s[1:]
        return '', 'u' if rest == 'u' else 'u' + rest
    for initial in INITIALS:
        if s.startswith(initial):
            final = s[len(initial):]
            break
    else:
        initial, final = '', s
    if initial in ('j', 'q', 'x') and final.startswith('u'):
        final = 'v' + final[1:]
    return initial, _ABBREVIATED.get(final, final)


@functools.lru_cache(maxsize=None)
def accent_key(syllable, merge=True):
    """A syllable's key: 'initial|final'. With `merge` (the default) the Taiwan-accent strong
    mergers fold zh/ch/sh into z/c/s and -ing/-eng into -in/-en, so syllables that differ only by
    them share a key; without it the key is the exact toneless syllable."""
    initial, final = split_syllable(syllable)
    if merge:
        initial = _FLAT.get(initial, initial)
        if final.endswith('ng') and final[:-2] in ('i', 'e'):
            final = final[:-1]
    return f'{initial}|{final}'


@functools.lru_cache(maxsize=None)
def fuse(first, second):
    """The one syllable two syllables run together into (#229): the first one's initial and the
    second one's final, the initial made palatal before i / ü (zhe + yang -> jiang). Returns
    its merged key."""
    initial = _FLAT.get(split_syllable(first)[0], split_syllable(first)[0])
    final = split_syllable(second)[1]
    if final.endswith('ng') and final[:-2] in ('i', 'e'):
        final = final[:-1]
    if (final.startswith('v') or (final.startswith('i') and final != 'i')) and initial in _PALATAL:
        initial = _PALATAL[initial]
    return f'{initial}|{final}'


@functools.lru_cache(maxsize=None)
def fusable(first, second):
    """Whether two syllables run together into one: only behind a consonant (這樣 -> 醬,
    知道 -> 造); a vowel-initial first syllable has no initial to keep."""
    return split_syllable(first)[0] != ''


def word_key(syllables, merge=True):
    return tuple(accent_key(s, merge) for s in syllables)


# -- the dictionary ---------------------------------------------------------------------------

CEDICT_LINE = re.compile(r'^(\S+) (\S+) \[([^\]]+)\] /(.*)/\s*$')
# An entry none of whose senses is more than one of these is a form nobody dictates today
# (「夅」 "old variant of 降"): it would only crowd the nine places of the popup.
OBSOLETE_SENSE = re.compile(
    r'^(?:old |archaic |ancient |Japanese |obscure |erroneous |\(old\) |\(archaic\) )*'
    r'(?:variant of|used in|surname|see )', re.I)


# -- reading it beside a window (#373) --
# The reading is Python from end to end and keeps the interpreter lock. A GUI thread needs that lock anew
# for every event, and waited 5 ms and more each time: the first opening of 「修正」 stood still for 1.3 to
# 1.5 s, and longer on Windows. So a worker works for WORK_S, then sleeps, and the lock is free meanwhile.
# Measured with 500 events beside it: 1000 to 1400 ms of waiting without rests, 70 with the calm pace, 120
# to 200 with the urgent one; the reading takes 2 times as long, and 1.3 times.
CALM = 0.001, 0.002         # (work, rest) in seconds: nobody waits for the dictionary yet
URGENT = 0.002, 0.001       # somebody does, and still uses the window

_here = threading.local()   # .rests: the _Rests of this thread, while it reads beside a window


class _Rests:
    def __init__(self, urgent):
        self._urgent = urgent
        self._since = time.perf_counter()

    def look(self):
        work, rest = URGENT if self._urgent() else CALM
        if time.perf_counter() - self._since >= work:
            time.sleep(rest)
            self._since = time.perf_counter()


@contextlib.contextmanager
def beside_a_window(urgent):
    """Inside it, `with_rests` on this thread rests. `urgent()`: whether somebody waits for the result."""
    _here.rests = _Rests(urgent)
    try:
        yield
    finally:
        _here.rests = None


def with_rests(items, every=16):
    """`items`, with a rest now and then inside `beside_a_window`; as they are for a tool or a test."""
    rests = getattr(_here, 'rests', None)
    if rests is None:
        return items
    return _resting(items, rests, every)


def _resting(items, rests, every):
    for n, item in enumerate(items):
        if n % every == 0:
            rests.look()
        yield item


class _Lists(Mapping):
    """{key: [item, ...]}, each list kept as one string. The cycle collector walks through every list and
    tuple there is: with 300,000 of them for the dictionary each full collection took 120 ms instead of
    6, on whichever thread it fell, as long as the program ran (#373). It does not look into strings."""

    def __init__(self):
        self._texts = {}

    def add(self, key, item):
        key, item = self._key(key), self._pack(item)
        have = self._texts.get(key)
        if have is None:
            self._texts[key] = item
        elif item not in have.split('/'):
            self._texts[key] = f'{have}/{item}'

    def __getitem__(self, key):
        return [self._unpack(item) for item in self._texts[self._key(key)].split('/')]

    def __contains__(self, key):
        return self._key(key) in self._texts

    def __iter__(self):
        return map(self._unkey, self._texts)

    def __len__(self):
        return len(self._texts)


class _Readings(_Lists):
    """word -> its `Reading`s, 'wen4 ti2'."""
    _key = _unkey = staticmethod(lambda word: word)

    @staticmethod
    def _pack(reading):
        return ' '.join(f'{syllable}{tone}' for syllable, tone in zip(*reading))

    @staticmethod
    def _unpack(text):
        return Reading(*zip(*map(split_tone, text.split(' '))))


class _Sounds(_Lists):
    """word_key -> the words that sound so."""
    _key = staticmethod(' '.join)
    _pack = _unpack = staticmethod(lambda word: word)

    @staticmethod
    def _unkey(text):
        return tuple(text.split(' '))


class Lexicon:
    """Words with their readings, indexed by sound.

    `readings[word]` lists the word's `Reading`s; `index[key]` the words whose reading has that
    merged key (a tuple, one entry per syllable); `fused1[key]` the two-character words whose fused
    reading is that one-syllable key; `senses[word]` how many dictionary lines the word has (a weak
    stand-in for how common it is)."""

    MAX_LENGTH = 4

    def __init__(self, entries=()):
        self.readings = _Readings()
        self.senses = {}
        self.obsolete = set()       # the few, not the many: the collector walks through a set as well
        for entry in entries:
            self.add(*entry)
        self._build()

    def add(self, word, syllables, offered=True):
        """One dictionary line. A word every line of which is `offered=False` (an obsolete form)
        still gives its reading to the spans it is part of, but is never suggested."""
        if offered:
            self.obsolete.discard(word)
        elif word not in self.senses:
            self.obsolete.add(word)
        self.senses[word] = self.senses.get(word, 0) + 1
        self.readings.add(word, Reading(*zip(*map(split_tone, syllables))))

    def _build(self):
        self.index = _Sounds()
        self.fused1 = _Sounds()
        for word, readings in with_rests(self.readings.items()):
            if word in self.obsolete:
                continue
            for reading in readings:
                self.index.add(word_key(reading.syllables), word)
                if len(word) == 2 and fusable(*reading.syllables):
                    self.fused1.add((fuse(*reading.syllables),), word)

    def char_readings(self, ch):
        return self.readings.get(ch, [])

    def span_readings(self, span, cap=16):
        """The readings of `span`: its own when the dictionary lists it, else every combination of
        its characters' readings (at most `cap`). Empty when a character has no reading."""
        if span in self.readings:
            return list(self.readings[span])
        per = [self.char_readings(ch)[:4] for ch in span]
        if not all(per):
            return []
        out = []
        for combo in itertools.islice(itertools.product(*per), cap):
            out.append(Reading(tuple(r.syllables[0] for r in combo),
                               tuple(r.tones[0] for r in combo)))
        return out


def parse_cedict(lines):
    """(traditional word, [numbered syllables], offered) per CC-CEDICT line: Han-only words of 1
    to 4 characters whose reading has one syllable per character. `offered` is False when every
    sense of the line is an obsolete form (OBSOLETE_SENSE)."""
    for line in with_rests(lines):
        if line.startswith('#'):
            continue
        m = CEDICT_LINE.match(line)
        if not m:
            continue
        word, syllables = m.group(1), m.group(3).split()
        if (1 <= len(word) <= Lexicon.MAX_LENGTH and len(syllables) == len(word)
                and all(is_han(c) for c in word)):
            senses = [x.strip() for x in m.group(4).split('/') if x.strip()]
            yield word, syllables, not all(OBSOLETE_SENSE.match(x) for x in senses)


def load_cedict(path):
    """A Lexicon from a CC-CEDICT file (plain or .gz), as MDBG publishes it."""
    with open(path, 'rb') as f:
        data = f.read()
    if path.endswith('.gz'):
        # All at once, never line by line through gzip.open: that gives the interpreter lock away
        # at each of its thousands of small reads, and beside a busy GUI thread it waited 5 ms to
        # get it back every time (measured: 11 s instead of 2.6 s).
        data = gzip.decompress(data)
    # the lines one after the other: 9 MB decoded and split at once hold the lock in one piece (#373)
    return Lexicon(parse_cedict(io.TextIOWrapper(io.BytesIO(data), encoding='utf-8')))


# -- spans --------------------------------------------------------------------------------------

MAX_SELECTION = 12      # characters: a longer selection is being deleted or copied, not corrected
LATIN = re.compile(r'[A-Za-z0-9]')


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


def unit_at(text, position):
    """What a double click at `position` points at: the Han character there, or the whole run of
    Latin letters and digits; the one before the position when nothing is after it; else None."""
    for at in (position, position - 1):
        if 0 <= at < len(text):
            if is_han(text[at]):
                return at, at + 1
            if LATIN.match(text[at]):
                start = end = at
                while start > 0 and LATIN.match(text[start - 1]):
                    start -= 1
                while end < len(text) and LATIN.match(text[end]):
                    end += 1
                return start, end
    return None


# A number or 這 / 那 / 每 with its measure word is one word, as for ICU (兩個, 這次, 每天)
MEASURED = re.compile('[一二兩三四五六七八九十百千萬幾這那每][個位名次種條張件台臺輛本隻頭份場段年天日月週歲點'
                      '分秒元塊頁行篇句首則項組批層家間座棟把支枝顆粒片杯碗瓶盒箱包袋套雙對副部章節'
                      '回遍趟倍人字步邊區筆樣]')


def segment(lexicon, text):
    """The lengths of the words `text` (Han characters only) is cut into, in order: the fewest
    dictionary words (or MEASURED); then the most even ones; then the ones with the most dictionary
    lines. A character is always a word.

    No language model takes part, so a click selects the same word whichever one is installed. On
    3,000 Wikipedia sentences the word was the one of ICU, which browsers use, for 83.3 % of the
    characters, and for 83.9 % with the character n-gram as the cost (both without MEASURED)."""
    best = [((0, 0, 0.0), 0)]       # of text[:end]: (words, squared lengths, -log lines), last length
    for end in range(1, len(text) + 1):
        ways = []
        for length in range(1, min(Lexicon.MAX_LENGTH, end) + 1):
            word = text[end - length:end]
            if length == 1 or word in lexicon.readings or MEASURED.fullmatch(word):
                words, squares, rare = best[end - length][0]
                ways.append(((words + 1, squares + length * length,
                              rare - math.log(lexicon.senses.get(word) or 1)), length))
        best.append(min(ways))
    lengths, end = [], len(text)
    while end:
        lengths.append(best[end][1])
        end -= lengths[-1]
    return lengths[::-1]


def dictionary_word(lexicon, text, position):
    """[start, end) of the word a double click at `position` selects in a correct text: the word of
    `segment` there, or the run of Latin letters and digits. Without a dictionary (`lexicon` None)
    the character itself. None where there is no word. Fast enough for the GUI thread: it looks at
    CONTEXT_REACH characters on either side."""
    unit = unit_at(text, position)
    if unit is None or lexicon is None or not is_han(text[unit[0]]):
        return unit
    start = end = unit[0]
    while start > 0 and unit[0] - start < CONTEXT_REACH and is_han(text[start - 1]):
        start -= 1
    while end < len(text) and end - unit[0] <= CONTEXT_REACH and is_han(text[end]):
        end += 1
    for length in segment(lexicon, text[start:end]):
        if start + length > unit[0]:
            return start, start + length
        start += length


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
# which need not sound alike). kind: 'same', 'merge' (2 -> 1), 'split' (1 -> 2), 'other'.


def _sound(lexicon, word, readings):
    exact = {tuple(accent_key(s, merge=False) for s in r.syllables) for r in readings}
    for r in lexicon.readings.get(word, ()):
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
        for word in lexicon.index.get(word_key(reading.syllables), ()):
            if word != span and len(word) == len(span):
                out.setdefault(word, Candidate(start, end, word, _sound(lexicon, word, readings),
                                               'same'))
        if len(span) == 1:
            for word in lexicon.fused1.get(word_key(reading.syllables), ()):
                out.setdefault(word, Candidate(start, end, word, 'fused', 'split'))
        elif len(span) == 2 and merges and fusable(*reading.syllables):
            for word in lexicon.index.get((fuse(*reading.syllables),), ()):
                if word != span:
                    out.setdefault(word, Candidate(start, end, word, 'fused', 'merge'))
    return list(out.values())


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
        if any(r.tones in tones for r in lexicon.readings.get(candidate.text, ())):
            p += PRIOR_SAME_TONES
    return p


CONTEXT_REACH = 40      # characters on either side of the span
MAX_CANDIDATES = 400    # replacements in one call of a ranker (and the text as it is)
LIST_BUDGET_MS = 100    # everything between the selection and its list, on an old 4-core CPU


class Ranker:
    """Orders the candidates of one list. This is the whole contract for a new model (#229).

    `rank(left, right, candidates)` gets

    - `left`, `right`: the sentence before and after the replaced span, at most CONTEXT_REACH
      characters each, as written (punctuation, Latin words, digits), never past a sentence end or
      a line end. Either may be ''.
    - `candidates`: strings that could stand between them. The first is the text as it stands now;
      at most MAX_CANDIDATES replacements follow. They may differ in length by one character, or
      by more for a replacement the user made before (which may be Latin).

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

    def rank(self, left, right, candidates):
        return self.score([left + c + right for c in candidates])

    def score(self, texts):
        return [0.0] * len(texts)


class PriorRanker(Ranker):
    """No language model: the prior, the user's own corrections and words, and then the number of
    dictionary entries decide."""
    name = 'prior'
    uses_context = False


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


class KenLMRanker(Ranker):
    """A KenLM n-gram of any order over `ngram_tokens` units (the `kenlm` module and a model file,
    binary or ARPA; neither is a dependency of the app). `rank` scores only what the candidate can
    change: its own tokens and the `order - 1` after it, in the context of the `order - 1` before."""
    name = 'kenlm'

    def __init__(self, path):
        import kenlm
        self._kenlm = kenlm
        self.model = kenlm.Model(path)

    def _feed(self, state, tokens):
        total = 0.0
        for token in tokens:
            after = self._kenlm.State()
            total += self.model.BaseScore(state, token, after)
            state = after
        return total, state

    def rank(self, left, right, candidates):
        reach = self.model.order - 1
        before, after = ngram_tokens(left), ngram_tokens(right)
        state = self._kenlm.State()
        if len(before) < reach:
            self.model.BeginSentenceWrite(state)
        else:
            self.model.NullContextWrite(state)
            before = before[len(before) - reach:]
        _, state = self._feed(state, before)
        tail = after[:reach] if len(after) >= reach else after + ['</s>']
        return [self._feed(state, ngram_tokens(c) + tail)[0] * math.log(10) for c in candidates]

    def score(self, texts):
        return [self.model.score(' '.join(ngram_tokens(t)), bos=True, eos=True) * math.log(10)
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

Suggestion = namedtuple('Suggestion', 'start end text rank sound kind score learned')
# text replaces [start, end). `sound` / `kind` describe the part of it that changes (Candidate);
# `learned`: the user made this replacement before.

Option = namedtuple('Option', 'text nats candidate learned')


class CandidateEngine:
    """Loads the lexicon and the ranker once, on first use, and suggests replacements.

    `lexicon_loader()` returns a Lexicon (or raises OSError); `ranker_loader()` a Ranker;
    `learned()` the current learned_corrections.Learned (None: nothing to learn from).
    `can_warm()` says whether `warm` may load the dictionary: opening a window must not start a
    download. For a worker thread; one lock keeps two first calls from loading twice. The loading rests
    now and then, for the window (`beside_a_window`); `hurry`, from any thread, makes the rests shorter."""

    RETRY_S = 60.0      # a dictionary that could not be had is asked for again after this

    def __init__(self, lexicon_loader, ranker_loader=PriorRanker, learned=None,
                 can_warm=lambda: True):
        self._lexicon_loader = lexicon_loader
        self._ranker_loader = ranker_loader
        self._learned = learned
        self._can_warm = can_warm
        self._lock = threading.Lock()
        self._failed = None         # (when, the message) of the last failed load
        self._wanted = threading.Event()
        self.lexicon = None
        self.ranker = None

    def hurry(self):
        """Somebody waits for a list now. Returns at once."""
        self._wanted.set()

    def wanted(self):
        return self._wanted.is_set()

    def ready(self):
        with self._lock, beside_a_window(self.wanted):
            if self.lexicon is None:
                if self._failed and time.monotonic() - self._failed[0] < self.RETRY_S:
                    raise OSError(self._failed[1])
                try:
                    self.lexicon = self._lexicon_loader()
                except (OSError, EOFError) as error:
                    self._failed = (time.monotonic(), str(error))
                    raise
            if self.ranker is None:
                try:
                    self.ranker = self._ranker_loader()
                except Exception as error:     # no kenlm, an unreadable model: fall back
                    print(f'candidates: no language model ({error}); ranking by sound only')
                    self.ranker = PriorRanker()
        return self.lexicon, self.ranker

    def warm(self):
        """Load everything before the first list is asked for, when that needs no download."""
        if self._can_warm():
            self.ready()
            self._corrections()

    def _corrections(self):
        if self._learned is None:
            return None
        with beside_a_window(self.wanted):
            return self._learned()

    @property
    def source(self):
        return 'cedict+' + (self.ranker.name if self.ranker is not None else 'none')

    def _options(self, text, start, end, merges, learned, now):
        """The Options for exactly text[start:end]: every prior is in `nats`, the ranker's score
        is not."""
        span = text[start:end]
        out = {}
        if len(span) <= Lexicon.MAX_LENGTH and all(is_han(c) for c in span):
            readings = self.lexicon.span_readings(span)
            for c in span_candidates(self.lexicon, text, start, end, merges):
                nats = prior(self.lexicon, c, readings)
                if learned is not None:
                    nats += PRIOR_USED * math.log2(1 + learned.used(c.text))
                out[c.text] = Option(c.text, nats, c, False)
        if learned is not None:
            for new, bonus in learned.bonuses(span, now).items():
                if new in out:
                    out[new] = out[new]._replace(nats=out[new].nats + bonus, learned=True)
                elif new in self.lexicon.readings or not learned.only_widened(span, new):
                    out[new] = Option(new, bonus, Candidate(start, end, new, 'learned', 'other'),
                                      True)
        return list(out.values())

    def _gains(self, text, start, end, options):
        """[(nats over the text as it is, Option)]: each Option's text put in place of
        text[start:end]."""
        a, b = sentence_window(text, start, end)
        if len(options) > MAX_CANDIDATES:
            # by the text too: the options come out of sets, whose order differs from run to run
            options = sorted(options, key=lambda o: (-o.nats, o.text))[:MAX_CANDIDATES]
        as_it_is, *scores = self.ranker.rank(text[a:start], text[end:b],
                                             [text[start:end]] + [o.text for o in options])
        out = []
        for option, score in zip(options, scores):
            gain = score - as_it_is
            if option.learned:
                # The user has said it can be right, so a model only adds to that: an n-gram
                # cannot judge a Latin word in the place of Han characters at all.
                gain = max(gain, 0.0)
            if not self.ranker.uses_context:
                gain += PRIOR_LENGTH * (option.candidate.end - option.candidate.start - 1)
            out.append((gain + option.nats, option))
        return out

    def word_at(self, text, position, now=None):
        """The span a double click at `position` means: the `dictionary_word` there, never less.
        It becomes longer when a span around the character that reaches past the word has the better
        replacement by a clear margin (SURE_NATS, EXTEND_NATS): then an error has cut the word in
        two (「問提」 is no word, 「問題」 is), and the span is both together. None where there is no
        word."""
        unit = unit_at(text, position)
        if unit is None:
            return None
        self.ready()
        word = dictionary_word(self.lexicon, text, position)
        learned = self._corrections()
        inside, longer = 0.0, []
        for start, end in windows_around(text, *unit):
            options = self._options(text, start, end, False, learned, now)
            if options:
                gain = max(g for g, _ in self._gains(text, start, end, options))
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

    def suggest(self, text, start, end, limit=9, now=None):
        """At most `limit` Suggestions, best first, for the selection [start, end) of `text`, or
        for the word at `start` when start == end (`word_at`). All of them replace ONE span: that
        word, or the selection without the marks at its ends. A replacement of a part of the span
        is offered as the whole span with that part changed, so a selection that took in a correct
        character never costs the user that character. [] when there is nothing to offer. `now`
        (seconds since the epoch) is for replays."""
        chosen = start != end
        span = snap_span(text, start, end) if chosen else self.word_at(text, start, now)
        if span is None:
            return []
        self.ready()
        learned = self._corrections()
        start, end = span
        options = {}
        for a, b in itertools.combinations(range(start, end + 1), 2):
            if cuts_a_word(text, a, b):
                continue
            for option in self._options(text, a, b, chosen and (a, b) == span, learned, now):
                new = text[start:a] + option.text + text[b:end]
                if new not in options or option.nats > options[new].nats:
                    options[new] = option._replace(text=new)
        options.pop(text[start:end], None)
        if not options:
            return []
        ranked = sorted(self._gains(text, start, end, list(options.values())),
                        key=lambda x: (-x[0], -self.lexicon.senses.get(x[1].candidate.text, 0),
                                       x[1].text))
        return [Suggestion(start, end, o.text, rank, o.candidate.sound, o.candidate.kind,
                           round(gain, 3), o.learned)
                for rank, (gain, o) in enumerate(ranked[:limit], 1)]


def timed_suggest(engine, text, start, end, limit=9, now=None):
    """(suggestions, milliseconds) of one `suggest` (the measurement of #242)."""
    t0 = time.perf_counter()
    out = engine.suggest(text, start, end, limit, now)
    return out, (time.perf_counter() - t0) * 1000.0


# -- where the dictionary and the model live ------------------------------------------------

CEDICT_URL = 'https://www.mdbg.net/chinese/export/cedict/cedict_1_0_ts_utf-8_mdbg.txt.gz'
CEDICT_FILE = 'cedict_1_0_ts_utf-8_mdbg.txt.gz'
LM_ENV = 'WHISPERNIB_CANDIDATE_LM'      # a KenLM model file; unset means no n-gram


def dictionary_dir():
    from whisperwriter import app_paths
    return os.path.join(app_paths.user_data_dir(), 'dictionaries')


def ensure_cedict(directory=None, url=CEDICT_URL, timeout=30):
    """The CC-CEDICT file in the app's data folder, downloaded unmodified the first time
    (CC BY-SA 4.0, MDBG; not shipped with the app). Raises OSError when it cannot be had."""
    import urllib.request
    directory = directory or dictionary_dir()
    path = os.path.join(directory, CEDICT_FILE)
    if os.path.exists(path):
        return path
    os.makedirs(directory, exist_ok=True)
    part = path + '.part'
    with urllib.request.urlopen(url, timeout=timeout) as response, open(part, 'wb') as out:
        while True:
            chunk = response.read(1 << 16)
            if not chunk:
                break
            out.write(chunk)
    with gzip.open(part, 'rt', encoding='utf-8') as f:     # a truncated file fails here
        if not any(CEDICT_LINE.match(line) for line in itertools.islice(f, 200)):
            raise OSError('the downloaded CC-CEDICT file has no entries')
        for _ in f:
            pass
    os.replace(part, path)
    return path


def default_ranker():
    path = os.environ.get(LM_ENV)
    if path and os.path.exists(path):
        return KenLMRanker(path)
    return PriorRanker()


def default_engine():
    """The app's engine: the downloaded dictionary, the model of WHISPERNIB_CANDIDATE_LM, and the
    corrections in the recordings folder."""
    from whisperwriter import app_paths, learned_corrections
    return CandidateEngine(
        lambda: load_cedict(ensure_cedict()), default_ranker,
        learned_corrections.LearnedFile(app_paths.recordings_dir).get,
        can_warm=lambda: os.path.exists(os.path.join(dictionary_dir(), CEDICT_FILE)))
