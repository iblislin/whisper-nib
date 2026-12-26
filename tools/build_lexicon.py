#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Make and check the compact dictionary of the list of candidates (#275, whisperwriter/lexicon.py).

    count  TEXT OUT.tsv --cedict FILE --name NAME [--jobs N]
    pool   COUNTS.tsv OUT.tsv
    mix    FIRST.tsv SECOND.tsv OUT.tsv --share S
    build  CEDICT OUT.bin [--counts COUNTS.tsv]
    check  CEDICT LEXICON.bin

`count` counts the words of a text for the frequencies: every row of Han characters is cut as a double
click cuts it (`segment`), and the words of the dictionary are counted. TEXT is the file of
tools/build_candidate_lm.py, one sentence per line with a space between two units, or any text. NAME says what the
text is, with its licence: it goes into the head of the dictionary.

`pool` gives every spelling of a word of two characters and more the count of all its spellings (台灣 and 臺灣,
污染 and 汙染: the same Simplified form; needs `opencc`). A converted text has only one of them, and people write
the other. Not for single characters: 后 and 後 are two words. The text itself must be converted with `s2tw`, never
`s2twp`: that one also exchanges words (支持 becomes 支援, 項目 becomes 專案), and what people say is then rare.

`mix` joins the counts of two texts, the second one as heavy as if it were the share S of the whole. A small text of
the kind that people say can so stand beside a large one that they only write.

`build` writes the file; without `--counts` it has no frequencies. The same input gives the same bytes.

`check` asks the file and CC-CEDICT itself about every word, reading and sound, and ends with status 1
when one answer differs. It also says how long both take. The file is a derivative of CC-CEDICT (and of
the counted text): CC BY-SA 4.0. The one that ships is src/whisperwriter/lexicon-1.bin; `build` made it from
the CC-CEDICT of lexicon.SHIPPED and the counts that its head names. After a new one: the line SHIPPED,
`check`, NOTICE, LICENSING.md and packaging/windows/notices.py.
"""
import argparse
import collections
import hashlib
import multiprocessing
import os
import random
import re
import sys
import time

import kept_out

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from whisperwriter import homophone_candidates as hc  # noqa: E402
from whisperwriter import lexicon as lx  # noqa: E402

CHUNK = 8 << 20
_WORKER = {}


def count_words(lexicon, text):
    """Counter of the dictionary's words in `text`. Spaces between two Han characters are no border."""
    counts = collections.Counter()
    text = re.sub(r'(?<=\S) (?=\S)', '', text)
    row, rows = '', []
    for ch in text + '\n':
        if lx.is_han(ch):
            row += ch
        elif row:
            rows.append(row)
            row = ''
    for row in rows:
        at = 0
        for length in hc.segment(lexicon, row):
            word = row[at:at + length]
            at += length
            if word in lexicon:
                counts[word] += 1
    return counts


def _start(cedict):
    _WORKER['lexicon'] = lx.load_cedict(cedict)


def _count_part(part):
    path, start, end = part
    with open(path, 'rb') as f:
        f.seek(start)
        return count_words(_WORKER['lexicon'], f.read(end - start).decode('utf-8'))


def parts_of(path, chunk=CHUNK):
    """[(path, start, end)]: pieces of about `chunk` bytes that end with a line."""
    out, start, size = [], 0, os.path.getsize(path)
    with open(path, 'rb') as f:
        while start < size:
            f.seek(min(start + chunk, size))
            f.readline()
            out.append((path, start, f.tell()))
            start = f.tell()
    return out


def count(text, out, cedict, name, jobs):
    total = collections.Counter()
    with multiprocessing.Pool(jobs, _start, (cedict,)) as pool:
        for part in pool.imap_unordered(_count_part, parts_of(text)):
            total.update(part)
    write_counts(total, name, out)


def write_counts(counts, name, out):
    with open(out, 'w', encoding='utf-8', newline='\n') as f:
        f.write(f'# {name}\n')
        for word, n in sorted(counts.items(), key=lambda x: (-x[1], x[0])):
            f.write(f'{word}\t{n}\n')
    print(f'{len(counts)} words, {sum(counts.values())} times')


def pooled(counts, words, form):
    """`counts` for all `words`, where the words of two characters and more that have the same `form(word)`
    get their sum."""
    total = collections.Counter()
    for word in words:
        if len(word) > 1:
            total[form(word)] += counts.get(word, 0)
    out = {word: total[form(word)] if len(word) > 1 else counts.get(word, 0) for word in words}
    return {word: n for word, n in out.items() if n}


def pool(counts, out, cedict):
    import opencc
    numbers, name = lx.read_counts(counts)
    write_counts(pooled(numbers, lx.load_cedict(cedict).readings, opencc.OpenCC('t2s').convert),
                 f'{name}; the spellings of a word counted together', out)


def mix(first, second, out, share):
    (one, name), (two, other) = lx.read_counts(first), lx.read_counts(second)
    heavier = share / (1 - share) * sum(one.values()) / sum(two.values())
    total = collections.Counter(one)
    total.update({word: round(n * heavier) for word, n in two.items()})
    write_counts(total, f'{1 - share:g} {name}; {share:g} {other}', out)


def timing(name, lexicon, words, keys):
    """One line: microseconds for one question of each kind."""
    row = [name]
    for ask, about in ((lexicon.__contains__, words), (lexicon.readings_of, words),
                       (lexicon.words_of, keys)):
        start = time.perf_counter()
        for x in about:
            ask(x)
        row.append(f'{(time.perf_counter() - start) / len(about) * 1e6:.2f}')
    print('\t'.join(row))


def check(cedict, path):
    start = time.perf_counter()
    compact = lx.CompactLexicon(path)
    opened = time.perf_counter() - start
    compact.verify()
    start = time.perf_counter()
    reference = lx.load_cedict(cedict)
    print(f'{len(compact)} words, {os.path.getsize(path)} bytes; opened in {opened * 1000:.1f} ms, '
          f'CC-CEDICT read in {time.perf_counter() - start:.1f} s')
    wrong = lx.check(compact, reference)
    draw = random.Random(275)
    words = draw.sample(sorted(reference.readings), min(20_000, len(reference.readings)))
    keys = draw.sample(sorted(reference.index), min(5_000, len(reference.index)))
    print('us per question\tin\treadings\tsound')
    timing('compact', compact, words, keys)
    timing('reference', reference, words, keys)
    print(f'{len(wrong)} answers differ' + ''.join(f'\n  {q}: {about}' for q, about in wrong[:20]))
    return not wrong


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    sub = parser.add_subparsers(dest='cmd', required=True)
    c = sub.add_parser('count')
    c.add_argument('text')
    c.add_argument('out')
    c.add_argument('--cedict', required=True)
    c.add_argument('--name', required=True)
    c.add_argument('--jobs', type=int, default=4)
    p = sub.add_parser('pool')
    p.add_argument('counts')
    p.add_argument('out')
    p.add_argument('--cedict', required=True)
    m = sub.add_parser('mix')
    m.add_argument('first')
    m.add_argument('second')
    m.add_argument('out')
    m.add_argument('--share', type=float, required=True)
    b = sub.add_parser('build')
    b.add_argument('cedict')
    b.add_argument('out')
    b.add_argument('--counts')
    k = sub.add_parser('check')
    k.add_argument('cedict')
    k.add_argument('lexicon')
    a = parser.parse_args(argv)
    kept_out.check(a)
    if a.cmd == 'count':
        count(a.text, a.out, a.cedict, a.name, a.jobs)
    elif a.cmd == 'pool':
        pool(a.counts, a.out, a.cedict)
    elif a.cmd == 'mix':
        if not 0 < a.share < 1:
            parser.error('--share is between 0 and 1')
        mix(a.first, a.second, a.out, a.share)
    elif a.cmd == 'build':
        data = lx.build(a.cedict, a.counts)
        lx.write_lexicon(data, a.out)
        print(f'{len(data)} bytes, SHA-256 {hashlib.sha256(data).hexdigest()}')
    elif not check(a.cedict, a.lexicon):
        sys.exit(1)


if __name__ == '__main__':
    main()
