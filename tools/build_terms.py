#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Make src/whispernib/terms-1.bin, the computer terms behind the dictionary of the list of candidates (#556).

    fetch DIR           download the two data sets into DIR; their SHA-256 has to be the one of word_sources.DATA_SETS
    build DIR OUT.bin   make the file from them and from the program's dictionary; the same input gives the same bytes
    show DIR            what is left out and why, and how the sounds were made

The data: open data of the National Academy for Educational Research (國家教育研究院), Open Government Data License,
version 1.0, as each of the two pages says (https://data.gov.tw/dataset/15416 and /15407, read on 2026-12-30).

What becomes a word. A row can hold several terms: it is cut at 「；」 and 「／」. A note in brackets at either end goes away.
What is left counts when it is 2 to 4 Han characters, the dictionary does not have it, and it has none of the
characters of JOINING, which stand in phrases.

Its sound. The data have none. Characters with one reading need no choice. Else the longest words of the dictionary
inside the term that have one reading say it. Else the usual readings of the character (`usual`), in at most FORMS
forms: the list then finds the term by each of them.

After a change of the data, the dictionary or this program: `build`, then the three SHA-256 in word_sources.py.
The bytes hold the notice and the SHA-256 of the dictionary, so a new dictionary needs a new file here too.
"""
import argparse
import collections
import csv
import hashlib
import html
import itertools
import math
import os
import re
import sys
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from whispernib import homophone_candidates as hc  # noqa: E402
from whispernib import lexicon as lx  # noqa: E402
from whispernib import word_sources as ws  # noqa: E402

URL = 'https://opendata.naer.edu.tw/學術名詞/{}.csv'
COLUMN = '中文名稱'
HAN = re.compile('[\u4e00-\u9fff]{2,4}')
JOINING = re.compile('[的了與及或之被]')
NOTE = r'(?:（[^（）]*）|\([^()]*\))'
FORMS = 4
RARE, ENOUGH = 0.05, 10     # a reading that a character has in fewer of its words is not usual, when it has so many


def path_of(folder, number):
    return os.path.join(folder, f'{number}.csv')


def pieces(text):
    """The terms of one cell, without their notes."""
    for piece in re.split('[；;／/]', html.unescape(text)):
        yield re.sub(rf'^{NOTE}\s*|\s*{NOTE}$', '', piece.strip()).strip()


def terms_of(cells, lexicon):
    """(the set of new words in the cells, Counter of why the other terms are left out)."""
    found, left = set(), collections.Counter()
    for cell in cells:
        for term in filter(None, pieces(cell)):
            if not HAN.fullmatch(term):
                left['another length, or a sign in it'] += 1
            elif term in lexicon:
                left['in the dictionary'] += 1
            elif JOINING.search(term):
                left['a phrase'] += 1
            else:
                found.add(term)
    return found, left


class Sounds:
    """The readings of a new word from those of a dictionary."""

    def __init__(self, lexicon):
        self.lexicon = lexicon
        self.often = collections.defaultdict(collections.Counter)   # {character: {its reading: in how many words}}
        for word in lexicon.words():
            if len(word) > 1:
                for char, one in {(c, one) for r in lexicon.readings_of(word)
                                  for c, *one in zip(word, r.syllables, r.tones) for one in [tuple(one)]}:
                    self.often[char][one] += 1

    def usual(self, char):
        """[(syllable, tone)] of a character, without those that it has in few words."""
        readings = [(r.syllables[0], r.tones[0]) for r in self.lexicon.readings_of(char)]
        total = sum(self.often[char].values())
        return [r for r in readings if total < ENOUGH or self.often[char][r] >= RARE * total] or readings

    def of(self, term):
        """[[numbered syllable, ...]], the usual form first; [] when a character has no sound."""
        known = [None] * len(term)
        inside = sorted(((a, b) for a, b in itertools.combinations(range(len(term) + 1), 2) if b - a > 1
                         and term[a:b] in self.lexicon), key=lambda x: (x[0] - x[1], x[0]))
        for a, b in inside:
            readings = self.lexicon.readings_of(term[a:b])
            if len(readings) == 1 and not any(known[a:b]):
                known[a:b] = [[one] for one in zip(readings[0].syllables, readings[0].tones)]
        known = [one or self.usual(char) for one, char in zip(known, term)]
        if not all(known):
            return []
        forms = sorted(itertools.product(*known), key=lambda form: (
            -math.prod(self.often[c][one] + 0.5 for c, one in zip(term, form)), form))
        return [[f'{syllable}{tone}' for syllable, tone in form] for form in forms[:FORMS]]


def read(folder, check=True):
    """Every cell with Chinese terms of the two files."""
    out = []
    for number, name, sha256 in ws.DATA_SETS:
        with open(path_of(folder, number), 'rb') as f:
            data = f.read()
        if check and hashlib.sha256(data).hexdigest() != sha256:
            raise SystemExit(f'{number}.csv ({name}) is another file than the one of word_sources.DATA_SETS')
        out += [row[COLUMN] for row in csv.DictReader(data.decode('utf-8-sig').splitlines())]
    return out


def build(cells, lexicon):
    """The bytes of the file."""
    sounds = Sounds(lexicon)
    found, _ = terms_of(cells, lexicon)
    entries = [(term, form) for term in sorted(found) for form in sounds.of(term)]
    source = {'name': '; '.join(name for _, name, _ in ws.DATA_SETS), 'sha256': [sha for *_, sha in ws.DATA_SETS],
              'dictionary': lx.SHIPPED['sha256']}
    return lx.pack(lx.Lexicon(entries), source, notice=ws.NOTICE)


def fetch(folder):
    os.makedirs(folder, exist_ok=True)
    for number, name, sha256 in ws.DATA_SETS:
        with urllib.request.urlopen(urllib.parse.quote(URL.format(name), safe=':/'), timeout=60) as reply:
            data = reply.read()
        seen = hashlib.sha256(data).hexdigest()
        with open(path_of(folder, number), 'wb') as f:
            f.write(data)
        print(number, name, len(data), 'bytes', 'as pinned' if seen == sha256 else f'CHANGED: {seen}')


def show(cells, lexicon):
    sounds = Sounds(lexicon)
    found, left = terms_of(cells, lexicon)
    forms = collections.Counter(len(sounds.of(term)) for term in found)
    print(f'{len(found)} new words; by length {dict(sorted(collections.Counter(map(len, found)).items()))}')
    print('left out:', dict(left))
    print('by the number of their forms:', dict(sorted(forms.items())))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('cmd', choices=('fetch', 'build', 'show'))
    parser.add_argument('folder')
    parser.add_argument('out', nargs='?')
    a = parser.parse_args(argv)
    if (a.out is not None) != (a.cmd == 'build'):
        parser.error('OUT.bin goes with build')
    if a.cmd == 'fetch':
        fetch(a.folder)
        return
    lexicon = hc.open_lexicon(hc.shipped_lexicon_path())
    if a.cmd == 'show':
        show(read(a.folder), lexicon)
        return
    data = build(read(a.folder), lexicon)
    lx.write_lexicon(data, a.out)
    print(f'{len(data)} bytes, SHA-256 {hashlib.sha256(data).hexdigest()}')


if __name__ == '__main__':
    main()
