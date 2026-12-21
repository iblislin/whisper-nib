# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Replacement candidates for a span of a dictation (#242, prototype): select a span in the
correction box, pick a word that SOUNDS like it instead of typing.

Nothing here touches Qt; the correction panel calls `CandidateEngine.suggest` on a worker thread.

Candidates come from a pronunciation dictionary (CC-CEDICT, CC BY-SA 4.0, read as it is published:
`load_cedict`). A word is a candidate for a span when one of its readings has the same toneless
syllables as one of the span's readings under the Taiwan-accent mergers of #62 (zh/z, ch/c, sh/s,
-ing/-in, -eng/-en; `accent_key`). #229 decided that the length may change by one syllable for
two syllables run together, never free insertion: one character becomes a two-character word whose
FUSED reading (first syllable's initial + second syllable's final, `fuse`) is the character's, and
two characters become one character with their fused reading. So a click on 「醬」 can offer 「這樣」.

Candidates are ranked by a `Ranker` that scores the whole sentence with the candidate in it (an
n-gram model when one is configured, `KenLMRanker`), plus a small prior that prefers same-sound and
same-length words (`PRIOR_*`). `PriorRanker` is the fallback with no language model: it ranks by
the prior and then by how many dictionary entries the word has. Later rankers (#229: GRU, small
Transformer, BERT-style) only have to implement `Ranker.score`.
"""
import gzip
import itertools
import math
import os
import re
import threading
import time
from collections import defaultdict, namedtuple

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
    return '\u4e00' <= ch <= '\u9fff' or '\u3400' <= ch <= '\u4dbf' or '\uf900' <= ch <= '\ufaff'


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


class Lexicon:
    """Words with their readings, indexed by sound.

    `readings[word]` lists the word's `Reading`s; `index[key]` the words whose reading has that
    merged key (a tuple, one entry per syllable); `fused1[key]` the two-character words whose fused
    reading is that one-syllable key; `senses[word]` how many dictionary lines the word has (a weak
    stand-in for how common it is)."""

    MAX_LENGTH = 4

    def __init__(self, entries=()):
        self.readings = defaultdict(list)
        self.senses = defaultdict(int)
        self.offered = set()
        for entry in entries:
            self.add(*entry)
        self._build()

    def add(self, word, syllables, offered=True):
        """One dictionary line. A word every line of which is `offered=False` (an obsolete form)
        still gives its reading to the spans it is part of, but is never suggested."""
        tones = tuple(int(s[-1]) if s and s[-1] in '12345' else 5 for s in syllables)
        bare = tuple(re.sub(r'[1-5]$', '', s).lower().replace('u:', 'v') for s in syllables)
        reading = Reading(bare, tones)
        self.senses[word] += 1
        if offered:
            self.offered.add(word)
        if reading not in self.readings[word]:
            self.readings[word].append(reading)

    def _build(self):
        self.index = defaultdict(set)
        self.fused1 = defaultdict(set)
        for word, readings in self.readings.items():
            if word not in self.offered:
                continue
            for reading in readings:
                self.index[word_key(reading.syllables)].add(word)
                if len(word) == 2 and fusable(*reading.syllables):
                    self.fused1[(fuse(*reading.syllables),)].add(word)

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
    for line in lines:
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
    opener = gzip.open if path.endswith('.gz') else open
    with opener(path, 'rt', encoding='utf-8') as f:
        return Lexicon(parse_cedict(f))


# -- candidate spans ----------------------------------------------------------------------------

Candidate = namedtuple('Candidate', 'start end text sound kind')
# sound: 'homophone' (same toneless syllables), 'tw-near' (same under the accent mergers only),
# 'fused' (a length change by run-together syllables). kind: 'same', 'merge' (2 -> 1), 'split'
# (1 -> 2).


def snap_span(text, start, end):
    """The Han-only span to look up for a selection [start, end) (trimmed of anything else at its
    ends), or for a click (start == end): the character after the cursor, else the one before.
    None when there is no Han character there or the selection is longer than the dictionary's
    longest word."""
    if start > end:
        start, end = end, start
    if start == end:
        if start < len(text) and is_han(text[start]):
            return start, start + 1
        if start > 0 and is_han(text[start - 1]):
            return start - 1, start
        return None
    while start < end and not is_han(text[start]):
        start += 1
    while end > start and not is_han(text[end - 1]):
        end -= 1
    if start == end or end - start > Lexicon.MAX_LENGTH:
        return None
    if not all(is_han(c) for c in text[start:end]):
        return None
    return start, end


def click_spans(text, start, end):
    """The spans a click on the character [start, end) looks at: the character, and the
    two-character windows it is part of (#62: two thirds of the homophone errors are a whole word
    chosen wrong). A selection is looked at as it is, without this."""
    spans = [(start, end)]
    if start > 0 and is_han(text[start - 1]):
        spans.append((start - 1, end))
    if end < len(text) and is_han(text[end]):
        spans.append((start, end + 1))
    return spans


def _sound(lexicon, word, readings):
    exact = {tuple(accent_key(s, merge=False) for s in r.syllables) for r in readings}
    for r in lexicon.readings.get(word, ()):
        if tuple(accent_key(s, merge=False) for s in r.syllables) in exact:
            return 'homophone'
    return 'tw-near'


def span_candidates(lexicon, text, start, end, merges=True):
    """Every candidate for text[start:end]: same-length words of the same merged sound, and the
    one-syllable length changes of #229. `merges` False leaves out two characters becoming one:
    a click looks at the two-character windows around it, and there a merge mostly offers a
    shorter sentence the n-gram likes for being short (「再家」 -> 「家」)."""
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
PRIOR_TW_NEAR = -1.0
PRIOR_FUSED = -2.0
PRIOR_SAME_TONES = 0.5


def prior(lexicon, candidate, span_readings):
    p = {'homophone': 0.0, 'tw-near': PRIOR_TW_NEAR, 'fused': PRIOR_FUSED}[candidate.sound]
    if candidate.kind == 'same':
        tones = {r.tones for r in span_readings}
        if any(r.tones in tones for r in lexicon.readings.get(candidate.text, ())):
            p += PRIOR_SAME_TONES
    return p


class Ranker:
    """Scores texts (higher is better, in nats); `name` goes into the correction record."""
    name = 'none'

    def score(self, texts):
        return [0.0] * len(texts)


class PriorRanker(Ranker):
    """No language model: every text scores the same, so the prior and then the number of
    dictionary entries decide (`CandidateEngine.suggest`)."""
    name = 'prior'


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
    """A KenLM character n-gram (the `kenlm` module and a model file; neither is a dependency of
    the app). Scores each text as one sentence, natural log."""
    name = 'kenlm'

    def __init__(self, path):
        import kenlm
        self.model = kenlm.Model(path)

    def score(self, texts):
        ln10 = math.log(10)
        return [self.model.score(' '.join(ngram_tokens(t)), bos=True, eos=True) * ln10
                for t in texts]


def sentence_window(text, start, end, reach=40):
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


Suggestion = namedtuple('Suggestion', 'start end text rank sound kind score')


class CandidateEngine:
    """Loads the lexicon and the ranker once, on first use, and suggests replacements.

    `lexicon_loader()` returns a Lexicon (or raises OSError); `ranker_loader()` a Ranker. Safe to
    call from a worker thread; one lock keeps two first calls from loading twice."""

    def __init__(self, lexicon_loader, ranker_loader=PriorRanker):
        self._lexicon_loader = lexicon_loader
        self._ranker_loader = ranker_loader
        self._lock = threading.Lock()
        self.lexicon = None
        self.ranker = None

    def ready(self):
        with self._lock:
            if self.lexicon is None:
                self.lexicon = self._lexicon_loader()
            if self.ranker is None:
                try:
                    self.ranker = self._ranker_loader()
                except Exception as error:     # no kenlm, an unreadable model: fall back
                    print(f'candidates: no language model ({error}); ranking by sound only')
                    self.ranker = PriorRanker()
        return self.lexicon, self.ranker

    @property
    def source(self):
        return 'cedict+' + (self.ranker.name if self.ranker is not None else 'none')

    def suggest(self, text, start, end, limit=9):
        """At most `limit` Suggestions for a selection [start, end) of `text` (a click when equal),
        best first; [] when there is nothing to look up."""
        lexicon, ranker = self.ready()
        snapped = snap_span(text, start, end)
        if snapped is None:
            return []
        cands = []
        for s, e in click_spans(text, *snapped) if start == end else [snapped]:
            readings = lexicon.span_readings(text[s:e])
            cands += [(c, prior(lexicon, c, readings))
                      for c in span_candidates(lexicon, text, s, e, merges=start != end)]
        if not cands:
            return []
        a, b = sentence_window(text, *snapped)
        variants = [text[a:c.start] + c.text + text[c.end:b] for c, _ in cands]
        scores = ranker.score(variants)
        ranked = sorted(
            zip(cands, scores, variants),
            key=lambda x: (-(x[1] + x[0][1]), -lexicon.senses.get(x[0][0].text, 0), x[0][0].text))
        out, seen = [], set()
        for (c, p), score, variant in ranked:
            if variant in seen:
                continue
            seen.add(variant)
            out.append(Suggestion(c.start, c.end, c.text, len(out) + 1, c.sound, c.kind,
                                  round(score + p, 3)))
            if len(out) >= limit:
                break
        return out


def timed_suggest(engine, text, start, end, limit=9):
    """(suggestions, milliseconds) of one `suggest` (the measurement of #242)."""
    t0 = time.perf_counter()
    out = engine.suggest(text, start, end, limit)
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
    return CandidateEngine(lambda: load_cedict(ensure_cedict()), default_ranker)
