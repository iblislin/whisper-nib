# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The pronunciation dictionary of the list of candidates (#275): the words of CC-CEDICT (CC BY-SA 4.0,
MDBG) with their readings, found by the word and by the sound.

Two classes give the same answers (`Words` is what a reader may use):

- `Lexicon` is made from CC-CEDICT's own lines and holds everything in Python objects: 87 MB and two
  seconds for 117,000 words. It is what `build` reads from, and the reference of `check`.
- `CompactLexicon` reads one file of about 2.5 MB through a memory map. Only the pages that are asked
  for are read; nothing is loaded for the word cutting but the sorted words and their flags.

**The file** (`build`, version 1; every number little-endian, each block at a multiple of 8):

    0    8 bytes  the magic WNLEXICN
    8    u32      the version
    12   u32      the length H of the head
    16   u32      the CRC-32 of everything from byte 24 on
    20   4 bytes  zero
    24   H bytes  the head: UTF-8 JSON, filled up with spaces

The head has `size` (of the whole file), `source`, `frequency`, `notice`, `syllables` (a list of [toneless syllable, tone]), `keys` (the merged keys,
`accent_key`), `merged` (per syllable the number of its key), `fused` (per fused key the place of its
words in the block `fused`), `words` (per length the number of its words) and `blocks` (name ->
[offset, bytes]). The blocks, one for each length N of a word:

    wordN     the words, sorted, each as one number: 16 bits for a character, the first one highest;
              u16 for one character, u32 for two, u64 for three and four
    extraN    u16 for a word: how many readings the words before it have beyond one each. So the
              first reading of word i is the reading number i + extra[i]
    readN     N u16 for a reading: the numbers of its syllables
    flagN     u8 for a word: 128 when it is offered, and its number of dictionary lines (at most 127)
    freqN     u8 for a word (only when the file was made with counts): how much rarer it is than the
              most common word, in steps of 1/8 nat; at most 255
    soundN    u32 for a word and a merged key it has, sorted by the numbers of the key: the word in
              the lower 24 bits, above them which of its readings has that key
    fused     u32 the same for the words of two characters, by the key their syllables run together
              into

A file of another version, or whose lengths do not fit, is refused (`LexiconError`). The contents are
checked once, when the file was made or fetched (`CompactLexicon.verify`).
"""
import bisect
import functools
import gzip
import hashlib
import itertools
import json
import math
import mmap
import os
import re
import struct
import sys
import zlib
from collections import defaultdict, namedtuple

from whispernib.shared_file import open_shared
from whispernib.word_cutting import is_han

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


class Words:
    """What a reader of the dictionary asks. The classes below answer it."""

    MAX_LENGTH = 4

    @property
    def base(self):
        """The dictionary itself, without the words of other sources (`JoinedWords`)."""
        return self

    def is_new(self, word):
        """Whether only another source has the word, not the dictionary."""
        return False

    def __contains__(self, word):
        raise NotImplementedError

    def lines(self, word):
        """How many dictionary lines the word has (a weak stand-in for how common it is); 0 for one
        that is not in the dictionary."""
        raise NotImplementedError

    def readings_of(self, word):
        """The `Reading`s of the word, in the order of the dictionary; [] for one that is not in it."""
        raise NotImplementedError

    def is_offered(self, word):
        """Whether the word may be suggested: it is in the dictionary, and not only an obsolete form."""
        raise NotImplementedError

    def words_of(self, key):
        """The offered words with a reading of the merged key `key` (a tuple, one entry for each
        syllable: `word_key`)."""
        raise NotImplementedError

    def fused_words(self, key):
        """The offered two-character words whose syllables run together into the merged key `key` (one
        string: `fuse`)."""
        raise NotImplementedError

    def frequency(self, word):
        """How common the word is, in nats below the most common one; None when it is not known for
        any word."""
        return None

    def span_readings(self, span, cap=16):
        """The readings of `span`: its own when the dictionary lists it, else every combination of
        its characters' readings (at most `cap`). Empty when a character has no reading."""
        own = self.readings_of(span)
        if own:
            return own
        per = [self.readings_of(ch)[:4] for ch in span]
        if not all(per):
            return []
        out = []
        for combo in itertools.islice(itertools.product(*per), cap):
            out.append(Reading(tuple(r.syllables[0] for r in combo),
                               tuple(r.tones[0] for r in combo)))
        return out


class Lexicon(Words):
    """Words with their readings, indexed by sound.

    `readings[word]` lists the word's `Reading`s; `index[key]` the words whose reading has that
    merged key (a tuple, one entry per syllable); `fused1[key]` the two-character words whose fused
    reading is that one-syllable key; `senses[word]` how many dictionary lines the word has (a weak
    stand-in for how common it is)."""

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
        reading = Reading(*zip(*map(split_tone, syllables)))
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

    def __contains__(self, word):
        return word in self.readings

    def lines(self, word):
        return self.senses.get(word, 0)

    def readings_of(self, word):
        return list(self.readings.get(word, ()))

    def is_offered(self, word):
        return word in self.offered

    def words_of(self, key):
        return self.index.get(tuple(key), ())

    def fused_words(self, key):
        return self.fused1.get((key,), ())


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
    with open(path, 'rb') as f:
        data = f.read()
    if path.endswith('.gz'):
        # All at once, never line by line through gzip.open: that gives the interpreter lock away
        # at each of its thousands of small reads, and beside a busy GUI thread it waited 5 ms to
        # get it back every time (measured: 11 s instead of 2.6 s).
        data = gzip.decompress(data)
    return Lexicon(parse_cedict(data.decode('utf-8').splitlines()))


# -- the compact form -------------------------------------------------------------------------

MAGIC = b'WNLEXICN'
VERSION = 1
_FIXED = struct.Struct('<8sIII4x')
_WORD_TYPES = {1: 'H', 2: 'I', 3: 'Q', 4: 'Q'}      # memoryview formats of the blocks wordN
OFFERED = 128
FREQUENCY_STEPS = 8         # of the block freqN in one nat
NOTICE = ('Made from CC-CEDICT, (c) its contributors, published by MDBG, https://cc-cedict.org, '
          'licensed under CC BY-SA 4.0, https://creativecommons.org/licenses/by-sa/4.0/. Changed: '
          'only words of 1 to 4 Han characters, their readings and their number of lines are kept, '
          'without the English. This file has the same licence.')


# The file that comes with the program, lexicon-1.bin beside this module (#373), and the dictionary it was made
# from: tools/build_lexicon.py makes the same bytes from that CC-CEDICT and the counts that the head names. A
# new file is a new line here (tests/test_lexicon_file.py).
SHIPPED = {'sha256': '10217568303ede674955d8bbd147e19f51358405d0c6c1cc94eb26a2dc94be73',
           'cedict': '9a7e32a38cfcaab5fd0314980eaada0914fea00f088c18f30efecd331e3184e3', 'date': '2026-12-21'}


class LexiconError(OSError):
    """The file is no dictionary that this version can read."""


def _number(word):
    """A word as one number, whose order among words of its length is that of the words; None for one
    that cannot be in the file."""
    out = 0
    for ch in word:
        code = ord(ch)
        if code > 0xffff:
            return None
        out = out << 16 | code
    return out


class CompactLexicon(Words):
    """The dictionary read from `source`: the path of a file of `build`, or its bytes. Raises OSError
    (LexiconError for a file that is not one)."""

    def __init__(self, source):
        self._sounds = None         # what only the readings need: made when they are first asked for
        self._map = None
        self._words, self._flags, self._frequency = {}, {}, {}
        if isinstance(source, bytes):
            data = source
        else:
            with open_shared(source) as f:      # the map keeps what `open` asked for (#533)
                try:
                    data = self._map = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
                except ValueError:          # an empty file cannot be mapped
                    data = b''
        self._data = memoryview(data)
        try:
            self._read_head()
        except LexiconError:
            self.close()
            raise

    def _read_head(self):
        if sys.byteorder != 'little':
            raise LexiconError('the dictionary file needs a little-endian computer')
        data, size = self._data, len(self._data)
        if size < _FIXED.size:
            raise LexiconError('the dictionary file is cut off')
        magic, version, length, self._crc32 = _FIXED.unpack_from(data)
        if magic != MAGIC:
            raise LexiconError('not a dictionary file')
        if version != VERSION:
            raise LexiconError(f'the dictionary file has version {version}, not {VERSION}')
        if _FIXED.size + length > size:
            raise LexiconError('the dictionary file is cut off')
        try:
            self.head = json.loads(bytes(data[_FIXED.size:_FIXED.size + length]).decode('utf-8'))
            if self.head['size'] != size:
                raise LexiconError('the dictionary file does not have its full length')
            self._count = {n: self.head['words'][n - 1] for n in _WORD_TYPES}
            for n, form in _WORD_TYPES.items():
                self._words[n] = self._block(f'word{n}', form, self._count[n])
                self._flags[n] = self._block(f'flag{n}', 'B', self._count[n])
                if self.head['frequency']:
                    self._frequency[n] = self._block(f'freq{n}', 'B', self._count[n])
        except (ValueError, KeyError, IndexError, TypeError) as error:
            raise LexiconError(f'the dictionary file has a damaged head ({error!r})') from error

    def _block(self, name, form, count=None):
        """The block as a memoryview of numbers of the format `form`, `count` of them."""
        offset, size = self.head['blocks'][name]
        if offset < _FIXED.size or size < 0 or offset + size > len(self._data) \
                or size % struct.calcsize(form) \
                or (count is not None and size != count * struct.calcsize(form)):
            raise LexiconError(f'the dictionary file has a wrong length of its part {name}')
        return self._data[offset:offset + size].cast(form)

    def verify(self):
        """Raise LexiconError unless every byte of the head and the blocks is as it was written."""
        if zlib.crc32(self._data[_FIXED.size:]) != self._crc32:
            raise LexiconError('the dictionary file is damaged')

    def close(self):
        """Let go of the file: Windows neither deletes nor replaces one that is mapped. The object
        answers nothing after that."""
        views = [*self._words.values(), *self._flags.values(), *self._frequency.values()]
        if self._sounds is not None:
            views += self._sounds.views()
        for view in views + [self._data]:
            view.release()
        if self._map is not None:
            self._map.close()
            self._map = None

    # -- by the word: this alone is what the word cutting asks

    def __len__(self):
        return sum(self._count.values())

    def words(self):
        """Every word, by length and then in order."""
        for n, view in self._words.items():
            for number in view:
                yield self._text(number, n)

    @staticmethod
    def _text(number, n):
        return ''.join(chr(number >> 16 * i & 0xffff) for i in range(n - 1, -1, -1))

    def _find(self, word):
        """The place of the word among those of its length, or None."""
        view = self._words.get(len(word))
        number = _number(word) if view is not None else None
        if number is None:
            return None
        at = bisect.bisect_left(view, number)
        return at if at < len(view) and view[at] == number else None

    def __contains__(self, word):
        return self._find(word) is not None

    def lines(self, word):
        at = self._find(word)
        return 0 if at is None else self._flags[len(word)][at] & ~OFFERED

    def is_offered(self, word):
        at = self._find(word)
        return at is not None and self._flags[len(word)][at] >= OFFERED

    def frequency(self, word):
        """How common the word is, in nats below the most common word (0.0); the least there is for a
        word that is not in the dictionary. None when the file was made without counts."""
        if not self._frequency:
            return None
        at = self._find(word)
        return -(255 if at is None else self._frequency[len(word)][at]) / FREQUENCY_STEPS

    # -- by the sound

    def _ready(self):
        if self._sounds is None:
            self._sounds = _Sounds(self)
        return self._sounds

    def readings_of(self, word):
        at = self._find(word)
        return [] if at is None else self._ready().readings_of(len(word), at)

    def words_of(self, key):
        return self._ready().words_of(tuple(key))

    def fused_words(self, key):
        return self._ready().fused_words(key)


class _Sounds:
    """The parts of a CompactLexicon that hold the readings."""

    def __init__(self, lexicon):
        self.words, self.text = lexicon._words, lexicon._text
        head, block = lexicon.head, lexicon._block
        try:
            self.syllables = [(text, tone) for text, tone in head['syllables']]
            self.merged = head['merged']
            self.keys = {key: number for number, key in enumerate(head['keys'])}
            self.fused_places = head['fused']
            self.extra = {n: block(f'extra{n}', 'H', len(self.words[n])) for n in _WORD_TYPES}
            self.read = {n: block(f'read{n}', 'H') for n in _WORD_TYPES}
            self.sound = {n: block(f'sound{n}', 'I') for n in _WORD_TYPES}
            self.fused = block('fused', 'I')
        except (ValueError, KeyError, TypeError) as error:
            raise LexiconError(f'the dictionary file has a damaged head ({error!r})') from error

    def views(self):
        return [*self.extra.values(), *self.read.values(), *self.sound.values(), self.fused]

    def _syllables(self, n, reading):
        """The numbers of the syllables of the reading `reading` of the words of the length `n`."""
        return self.read[n][reading * n:reading * n + n].tolist()

    def readings_of(self, n, at):
        extra = self.extra[n]
        first = at + extra[at]
        end = at + 1 + extra[at + 1] if at + 1 < len(extra) else len(self.read[n]) // n
        return [Reading(*zip(*(self.syllables[i] for i in self._syllables(n, reading))))
                for reading in range(first, end)]

    def _key(self, n, entry):
        """The merged key, as numbers, of an entry of the block soundN."""
        word = entry & 0xffffff
        reading = word + self.extra[n][word] + (entry >> 24)
        return [self.merged[i] for i in self._syllables(n, reading)]

    def _word(self, n, entry):
        return self.text(self.words[n][entry & 0xffffff], n)

    def words_of(self, key):
        n = len(key)
        wanted = [self.keys.get(part) for part in key]
        if n not in self.sound or None in wanted:
            return []
        entries = self.sound[n]
        out, at = [], bisect.bisect_left(entries, wanted, key=lambda entry: self._key(n, entry))
        while at < len(entries) and self._key(n, entries[at]) == wanted:
            out.append(self._word(n, entries[at]))
            at += 1
        return out

    def fused_words(self, key):
        first, count = self.fused_places.get(key, (0, 0))
        return [self._word(2, entry) for entry in self.fused[first:first + count].tolist()]


class JoinedWords(Words):
    """The dictionary `base` and, behind it, the words of `sources` ({name: Words}; word_sources.py). How common a word is
    and which two syllables run together into one says the dictionary alone: a word that only a source has is as rare as
    one that nobody has."""

    base = None         # an attribute here, not the property of `Words`

    def __init__(self, base, sources):
        self.base, self.sources = base, sources
        self._more = tuple(sources.values())

    # A list asks for some hundred words, most of them the dictionary's: it is asked first, and once.

    def __contains__(self, word):
        return word in self.base or any(word in words for words in self._more)

    def is_new(self, word):
        return any(word in words for words in self._more) and word not in self.base

    def lines(self, word):
        return self.base.lines(word) or next(filter(None, (words.lines(word) for words in self._more)), 0)

    def readings_of(self, word):
        return self.base.readings_of(word) or next(
            filter(None, (words.readings_of(word) for words in self._more)), [])

    def is_offered(self, word):
        return self.base.is_offered(word) or (
            word not in self.base and any(words.is_offered(word) for words in self._more))

    def words_of(self, key):
        found = self.base.words_of(key)
        more = [word for words in self._more for word in words.words_of(key)]
        return list(dict.fromkeys([*found, *more])) if more else found

    def fused_words(self, key):
        return self.base.fused_words(key)

    def frequency(self, word):
        return self.base.frequency(word)

    def close(self):
        """Let go of the files of all of them (CompactLexicon.close)."""
        for words in (self.base, *self._more):
            if isinstance(words, CompactLexicon):
                words.close()


# -- making the file ----------------------------------------------------------------------------

def read_counts(path):
    """({word: how often it stands in a text}, the text's name) from a file of
    `tools/build_lexicon.py count`: `<word><tab><count>` lines, the first line `# <the name>`."""
    counts, name = {}, ''
    with open(path, encoding='utf-8') as f:
        for line in f:
            if line.startswith('#'):
                name = name or line[1:].strip()
                continue
            word, count = line.rstrip('\n').split('\t')
            counts[word] = int(count)
    return counts, name


def _frequency_bytes(words, counts, top):
    """The block freqN. A word that was never seen counts as seen half a time."""
    return bytes(min(255, round(FREQUENCY_STEPS * math.log(top / max(counts.get(w, 0), 0.5))))
                 for w in words)


def _pack(form, numbers):
    numbers = list(numbers)
    return struct.pack(f'<{len(numbers)}{form}', *numbers)


def pack(lexicon, source, counts=None, counted='', notice=NOTICE):
    """The bytes of the file for a `Lexicon`. `source` and `notice` are what the head says of the dictionary;
    `counts` ({word: count}) and `counted` (the text's name) give the frequencies. The same arguments
    give the same bytes. Raises ValueError for a dictionary that the format cannot hold."""
    syllables = sorted({pair for readings in lexicon.readings.values() for r in readings
                        for pair in zip(r.syllables, r.tones)})
    number = {pair: i for i, pair in enumerate(syllables)}
    keys = sorted({accent_key(text) for text, _ in syllables})
    merged = [keys.index(accent_key(text)) for text, _ in syllables]
    top = max((counts.get(w, 0) for w in lexicon.readings), default=0) if counts else 0
    if counts and not top:
        raise ValueError('the counts hold no word of the dictionary')
    blocks, sizes, fused = {}, [], defaultdict(list)
    for n, form in _WORD_TYPES.items():
        words = sorted(w for w in lexicon.readings if len(w) == n)
        extra, read, sound, beyond = [], [], {}, 0
        for at, word in enumerate(words):
            readings = lexicon.readings[word]
            extra.append(beyond)
            beyond += len(readings) - 1
            for which, reading in enumerate(readings):
                row = [number[pair] for pair in zip(reading.syllables, reading.tones)]
                read += row
                if word not in lexicon.offered:
                    continue
                entry = which << 24 | at
                sound.setdefault((tuple(merged[i] for i in row), at), entry)
                if n == 2 and fusable(*reading.syllables):
                    same = fused[fuse(*reading.syllables)]
                    if not same or same[-1] & 0xffffff != at:
                        same.append(entry)
        if len(words) >= 1 << 24 or beyond > 0xffff or len(syllables) > 0xffff \
                or any(len(lexicon.readings[w]) > 0xff for w in words):
            raise ValueError('the dictionary is too large for this format')
        sizes.append(len(words))
        blocks[f'word{n}'] = _pack(form, map(_number, words))
        blocks[f'extra{n}'] = _pack('H', extra)
        blocks[f'read{n}'] = _pack('H', read)
        blocks[f'flag{n}'] = bytes(min(lexicon.senses[w], OFFERED - 1)
                                   | (OFFERED if w in lexicon.offered else 0) for w in words)
        if counts:
            blocks[f'freq{n}'] = _frequency_bytes(words, counts, top)
        blocks[f'sound{n}'] = _pack('I', (sound[place] for place in sorted(sound)))
    places, entries = {}, []
    for key in sorted(fused):
        places[key] = [len(entries), len(fused[key])]
        entries += fused[key]
    blocks['fused'] = _pack('I', entries)
    return _with_head({
        'source': source, 'notice': notice, 'syllables': syllables, 'keys': keys, 'merged': merged,
        'fused': places, 'words': sizes,
        'frequency': {'source': counted, 'top': top, 'total': sum(counts.values())} if counts
        else None}, blocks)


def _with_head(head, blocks):
    """The whole file. The head names the places of the blocks behind it, so it gets a fixed room and
    is filled up with spaces."""
    def text(head):
        return json.dumps(head, ensure_ascii=False, sort_keys=True).encode('utf-8')
    room = len(text(head)) + 60 * len(blocks) + 100
    room += -(_FIXED.size + room) % 8
    start = _FIXED.size + room
    body, places = bytearray(), {}
    for name, data in blocks.items():
        places[name] = [start + len(body), len(data)]
        body += data + bytes(-len(data) % 8)
    full = text(dict(head, blocks=places, size=start + len(body)))
    if len(full) > room:
        raise ValueError('the head of the dictionary file does not fit its room')
    behind = full.ljust(room) + bytes(body)
    return _FIXED.pack(MAGIC, VERSION, room, zlib.crc32(behind)) + behind


def build(cedict, counts=None):
    """The bytes of the compact file for the CC-CEDICT file `cedict` (plain or .gz); `counts`: the
    path of a file for `read_counts`."""
    with open(cedict, 'rb') as f:
        data = f.read()
    text = gzip.decompress(data) if cedict.endswith('.gz') else data
    date = re.search(rb'^#! date=(\S+)', text, re.M)
    source = {'name': 'CC-CEDICT', 'date': date.group(1).decode('ascii') if date else '',
              'sha256': hashlib.sha256(text).hexdigest()}
    words, name = read_counts(counts) if counts else (None, '')
    return pack(load_cedict(cedict), source, words, name)


def write_lexicon(data, path):
    """Put the bytes of `build` at `path`, whole or not at all."""
    CompactLexicon(data).verify()
    part = f'{path}.{os.getpid()}.part'
    try:
        with open(part, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(part, path)
    except OSError:
        if os.path.exists(part):
            os.remove(part)
        raise


def check(compact, reference):
    """What `compact` answers otherwise than the `Lexicon` `reference`: a list of (question, word or
    key), empty when both are the same dictionary. Asked are every word and one neighbour of it that is
    mostly in neither; every key of both sound indexes, and every pair of merged syllables."""
    wrong = []

    def same(question, about, ours, theirs):
        if ours != theirs:
            wrong.append((question, about))
    same('words', '', sorted(compact.words()), sorted(reference.readings))
    chars = sorted({c for w in reference.readings for c in w})
    after = dict(zip(chars, chars[1:] + chars[:1]))
    for word in reference.readings:
        for asked in (word, word[:-1] + after[word[-1]]):
            same('in', asked, asked in compact, asked in reference)
            same('lines', asked, compact.lines(asked), min(reference.lines(asked), OFFERED - 1))
            same('readings', asked, compact.readings_of(asked), reference.readings_of(asked))
            same('offered', asked, compact.is_offered(asked), reference.is_offered(asked))
    single = [key for key in reference.index if len(key) == 1]
    for key in {*reference.index, *(a + b for a, b in itertools.product(single, repeat=2))}:
        found = compact.words_of(key)
        same('sound', key, sorted(found), sorted(reference.words_of(key)))
    for (key,) in {*reference.fused1, *single}:
        same('fused', key, sorted(compact.fused_words(key)), sorted(reference.fused_words(key)))
    return wrong
