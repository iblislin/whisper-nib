#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""The character n-gram file of the candidate list (#275; the layout: whisperwriter/char_ngram.py).

    python tools/build_char_ngram.py build lm.arpa model.ngram --dump YYYYMMDD [--bits 32]
    python tools/build_char_ngram.py check lm.arpa model.ngram --text corpus.txt [--units 1000000]

`build` makes the file from the ARPA file of `lmplz` (the recipe of the text:
tools/build_candidate_lm.py). It reads the ARPA file line by line and keeps numbers only: about 60
bytes of memory per group of the largest level (measured: 1.9 GB for a 4-gram with 32 million groups
of four). The 65,535 most frequent units are kept, the others are `<unk>`, and groups that hold one
of them are left out. The same input gives the same bytes.
`--bits 32` writes the values as they are, for the check of the arithmetic.

`check` compares the reader with KenLM (the `kenlm` module, LGPL: the reference on a developer's
computer only, no part of it goes into the program) on lines of `--text` (units separated by
spaces), every second line shuffled so that much backing off happens. The reference has to be the
ARPA file itself, or a model of it that is not quantised. A unit that our file does not have is
given to both as `<unk>`. Without quantisation no difference may be above 0.00001; with it none above
the errors that the head records.

Needs numpy.
"""
import argparse
import array
import hashlib
import json
import os
import random
import sys
import time
import zlib

import kept_out

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from whisperwriter import char_ngram as fmt  # noqa: E402

MOST_UNITS = 65535
TOLERANCE = 1e-5
LICENCE = ('Character n-gram of Chinese Wikipedia, by the Chinese Wikipedia contributors, dump of '
           '{date} (https://dumps.wikimedia.org/zhwiki/{dump}/). Licence: CC BY-SA 4.0 '
           '(https://creativecommons.org/licenses/by-sa/4.0/). Changed: the text was extracted, '
           'parenthesised parts were dropped, it was converted with OpenCC s2tw and counted as '
           'character n-grams; rare units and groups were left out{rounded}.')


# -- reading ARPA ------------------------------------------------------------------------------

class Arpa:
    """The lines of an ARPA file, hashed as they are read."""

    def __init__(self, f):
        self.f = f
        self.sha256 = hashlib.sha256()

    def line(self):
        line = self.f.readline()
        if not line:
            raise ValueError('the ARPA file is cut: it has no \\end\\ line')
        self.sha256.update(line)
        return line.rstrip(b'\r\n')

    def counts(self):
        while self.line() != b'\\data\\':
            pass
        counts = []
        while True:
            line = self.line()
            if line.startswith(b'ngram '):
                order, count = line[6:].split(b'=')
                if int(order) != len(counts) + 1:
                    raise ValueError('the counts of the ARPA file are not in order')
                counts.append(int(count))
            elif line and counts:
                raise ValueError('a line that does not belong in the counts of the ARPA file')
            elif counts:
                return counts

    def section(self, order, count):
        """The fields of each line of the section of `order`, which must have `count` lines."""
        header = b'\\%d-grams:' % order
        line = self.line()
        while not line:
            line = self.line()
        if line != header:
            raise ValueError(f'the ARPA file is cut or its count is wrong: no {header.decode()}')
        for _ in range(count):
            fields = self.line().split(b'\t')
            if len(fields) < 2:
                raise ValueError(f'the ARPA file has fewer groups of {order} than its count says')
            yield fields
        if self.line():
            raise ValueError(f'the ARPA file has more groups of {order} than its count says')

    def end(self):
        line = self.line()
        while not line:
            line = self.line()
        if line != b'\\end\\':
            raise ValueError('the ARPA file is cut or its count is wrong: no \\end\\')
        while True:
            rest = self.f.read(1 << 20)
            if not rest:
                return
            self.sha256.update(rest)


def read_units(arpa, count, most):
    """(units, probabilities, back-off weights) of the units that are kept, the marks first and
    then by falling probability."""
    import numpy as np
    words, prob, back = [], array.array('f'), array.array('f')
    for fields in arpa.section(1, count):
        words.append(fields[1])
        prob.append(float(fields[0]))
        back.append(float(fields[2]) if len(fields) > 2 else 0.0)
    marks = [m.encode() for m in (fmt.UNKNOWN, fmt.BEGIN, fmt.END)]
    at = {w: i for i, w in enumerate(words)}
    if len(at) != len(words):
        raise ValueError('a unit is there twice')
    missing = [m.decode() for m in marks if m not in at]
    if missing:
        raise ValueError(f'the ARPA file has no {" ".join(missing)}')
    first = [at[m] for m in marks]
    order = np.argsort(-np.frombuffer(prob, np.float32), kind='stable').tolist()
    taken = set(first)
    kept = (first + [i for i in order if i not in taken])[:most]
    return ([words[i] for i in kept], np.frombuffer(prob, np.float32)[kept],
            np.frombuffer(back, np.float32)[kept])


def read_level(arpa, order, count, ids, last):
    """(units of each group as `order` u16 arrays, probabilities, back-off weights); groups with a
    unit that is not kept are left out."""
    words = [array.array('H') for _ in range(order)]
    prob, back = array.array('f'), array.array('f')
    get = ids.get
    for fields in arpa.section(order, count):
        numbers = [get(w) for w in fields[1].split(b' ')]
        if len(numbers) != order:
            raise ValueError(f'a group of {order} with {len(numbers)} units')
        if None in numbers:
            continue
        for column, number in zip(words, numbers):
            column.append(number)
        prob.append(float(fields[0]))
        if not last:
            back.append(float(fields[2]) if len(fields) > 2 else 0.0)
    return words, prob, back


# -- the tree and the values -------------------------------------------------------------------

def place(words, keys):
    """(order of the sort, sorted keys, parent of each sorted group) for one level. `keys[m]` are
    the sorted keys of level m + 2: parent node << 16 | last unit."""
    import numpy as np
    node = np.frombuffer(words[0], np.uint16).astype(np.int64)
    for depth, level_keys in enumerate(keys[:len(words) - 2], 1):
        key = (node << 16) | np.frombuffer(words[depth], np.uint16)
        node = np.searchsorted(level_keys, key)
        if len(key) and (not len(level_keys) or (level_keys[np.minimum(
                node, len(level_keys) - 1)] != key).any()):
            raise ValueError(f'a group of {len(words)} whose beginning is not there')
    key = (node << 16) | np.frombuffer(words[-1], np.uint16)
    del node
    order = np.argsort(key, kind='stable')
    key = key[order]
    if (key[1:] == key[:-1]).any():
        raise ValueError(f'a group of {len(words)} is there twice')
    return order, key


def child_counts(parents, entries):
    """(count of each entry as u16, base as u32) from the parent of every group below."""
    import numpy as np
    count = np.bincount(parents, minlength=entries)
    if len(count) and count.max() > MOST_UNITS:
        raise ValueError('a group with more continuations than there are units')
    before = np.concatenate(([0], np.cumsum(count, dtype=np.int64)))
    starts = before[np.append(np.arange(0, entries, fmt.BLOCK), entries)]
    return count.astype('<u2'), starts.astype('<u4')


def quantise(values, keep_zero):
    """(number of each value, table of 256 float32, largest error). Bins of equal count, as KenLM
    makes them; with `keep_zero`, 0 stays 0 (the back-off weight of most groups)."""
    import numpy as np
    distinct = np.unique(values)
    if len(distinct) <= fmt.TABLE:
        table = distinct
    else:
        rest = values[values != 0] if keep_zero else values
        ordered = np.sort(rest)
        bins = fmt.TABLE - (1 if keep_zero else 0)
        means = [part.mean(dtype=np.float64) for part in np.array_split(ordered, bins) if len(part)]
        table = np.unique(np.array(means + ([0.0] if keep_zero else []), np.float32))
    table = np.asarray(table, np.float32)
    if not len(table):
        table = np.zeros(1, np.float32)
    middle = (table[1:].astype(np.float64) + table[:-1]) / 2
    numbers = np.searchsorted(middle, values).astype(np.uint8)
    error = float(np.abs(table[numbers].astype(np.float64) - values).max()) if len(values) else 0.0
    return numbers, np.pad(table, (0, fmt.TABLE - len(table)), mode='edge'), error


# -- writing -----------------------------------------------------------------------------------

def build(arpa_path, out, dump, name=None, bits=8, units=MOST_UNITS, say=print):
    """Writes `out` from the ARPA file. `dump` is the date of the Wikipedia dump, YYYYMMDD.
    Raises ValueError for an ARPA file that cannot be used; `out` is then not written."""
    import numpy as np
    if len(dump) != 8 or not dump.isdigit():
        raise ValueError('the date of the dump is YYYYMMDD')
    if not 3 <= units <= MOST_UNITS:
        raise ValueError(f'between 3 and {MOST_UNITS} units')
    started = time.monotonic()
    blocks, errors, counts, keys = {}, {}, [], []

    def values(kind, level, data):
        if level == 1 or bits == 32:
            blocks[f'{kind}{level}'] = data.astype('<f4')
        else:
            numbers, table, error = quantise(data, kind == 'back')
            blocks[f'{kind}{level}'] = numbers
            blocks[f'table_{kind}{level}'] = table.astype('<f4')
            errors[f'{kind}{level}'] = error

    with open(arpa_path, 'rb') as f:
        arpa = Arpa(f)
        declared = arpa.counts()
        order = len(declared)
        unit_names, prob, back = read_units(arpa, declared[0], units)
        ids = {w: i for i, w in enumerate(unit_names)}
        counts.append(len(unit_names))
        blocks['units'] = np.frombuffer(b'\n'.join(unit_names), np.uint8)
        values('prob', 1, prob)
        if order > 1:
            values('back', 1, back)
        say(f'units: {len(unit_names)} of {declared[0]} ({time.monotonic() - started:.0f} s)')
        for n in range(2, order + 1):
            words, prob, back = read_level(arpa, n, declared[n - 1], ids, n == order)
            sort, key = place(words, keys)
            entries = len(key)
            counts.append(entries)
            blocks[f'word{n}'] = (key & 0xFFFF).astype('<u2')
            del words
            blocks[f'count{n - 1}'], blocks[f'base{n - 1}'] = child_counts(key >> 16, counts[n - 2])
            values('prob', n, np.frombuffer(prob, np.float32)[sort])
            if n < order:
                values('back', n, np.frombuffer(back, np.float32)[sort])
                keys.append(key)
            del prob, back, sort, key
            say(f'order {n}: {entries} of {declared[n - 1]} ({time.monotonic() - started:.0f} s)')
        arpa.end()
        digest = arpa.sha256.hexdigest()

    table, offset = {}, 0
    for block in sorted(blocks):
        size = blocks[block].nbytes
        table[block] = [offset, size, zlib.crc32(blocks[block])]
        offset = fmt.aligned(offset + size)
    licence = LICENCE.format(date=f'{dump[:4]}-{dump[4:6]}-{dump[6:]}', dump=dump,
                             rounded=', values were rounded' if bits == 8 else '')
    head = json.dumps({
        'order': order, 'bits': bits, 'counts': counts, 'size': offset, 'blocks': table,
        'errors': errors, 'licence': licence,
        'source': {'name': name or os.path.basename(arpa_path), 'sha256': digest},
    }, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode('utf-8')

    part = out + '.part'
    with open(part, 'wb') as f:
        prefix = fmt.PREFIX.pack(fmt.MAGIC, fmt.VERSION, len(head), zlib.crc32(head))
        f.write(prefix + head)
        f.write(bytes(fmt.aligned(f.tell()) - f.tell()))
        start = f.tell()
        for block in sorted(blocks):
            f.write(bytes(start + table[block][0] - f.tell()))
            f.write(blocks[block])
        f.write(bytes(start + offset - f.tell()))
    os.replace(part, out)
    say(f'{out}: {os.path.getsize(out)} bytes, errors (log10) '
        + ' '.join(f'{k} {v:.4f}' for k, v in sorted(errors.items())))


# -- the check against KenLM -------------------------------------------------------------------

def sample_lines(path, seed):
    """Lines of the file from random places, for ever."""
    rnd = random.Random(seed)
    with open(path, 'rb') as f:
        end = f.seek(0, os.SEEK_END)
        while True:
            f.seek(rnd.randrange(end))
            f.readline()
            line = f.readline()
            if line.strip():
                yield line.decode('utf-8').split()


def check(reference, ours, text, units=1_000_000, seed=275, say=print):
    """True when no unit differs from KenLM by more than the bound."""
    import kenlm
    model = fmt.CharNgram(ours)
    model.verify()
    theirs = kenlm.Model(reference)
    if theirs.order != model.order:
        raise ValueError(f'orders differ: {theirs.order} and {model.order}')
    errors = model.head['errors']
    bound = (max((v for k, v in errors.items() if k.startswith('prob')), default=0.0)
             + sum(v for k, v in errors.items() if k.startswith('back'))) + TOLERANCE
    shuffle = random.Random(seed)
    count = shuffled = unknown = without = above = over = 0
    total = worst = 0.0
    for number, line in enumerate(sample_lines(text, seed)):
        if number % 2:
            shuffle.shuffle(line)
        words = [w if model._ids.number(w) is not None else fmt.UNKNOWN for w in line]
        unknown += sum(w == fmt.UNKNOWN for w in words)
        state, before, after = model.begin(), kenlm.State(), kenlm.State()
        if number % 10 >= 8:        # one line in five with no context
            state = model.nothing()
            theirs.NullContextWrite(before)
            without += 1
        else:
            theirs.BeginSentenceWrite(before)
        for word in words + [fmt.END]:
            p, state = model.step(state, word)
            difference = abs(p - theirs.BaseScore(before, word, after))
            before, after = after, before
            total += difference
            worst = max(worst, difference)
            above += difference > TOLERANCE
            over += difference > bound
        count += len(words) + 1
        shuffled += (len(words) + 1) * (number % 2)
        if count >= units:
            break
    say(f'{model.head["bits"]}-bit file, order {model.order}: {count} units, {shuffled} of them in '
        f'shuffled sentences, {unknown} unknown, {without} sentences without context')
    say(f'largest difference {worst:.7f}, mean {total / count:.7f} (log10); above {TOLERANCE}: '
        f'{above}; bound {bound:.7f}, above it: {over}')
    model.close()
    return over == 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    sub = parser.add_subparsers(dest='cmd', required=True)
    b = sub.add_parser('build')
    b.add_argument('arpa')
    b.add_argument('out')
    b.add_argument('--dump', required=True, help='date of the Wikipedia dump, YYYYMMDD')
    b.add_argument('--name', help='name of the source; default: of the ARPA file')
    b.add_argument('--bits', type=int, choices=(8, 32), default=8)
    b.add_argument('--units', type=int, default=MOST_UNITS)
    c = sub.add_parser('check')
    c.add_argument('reference', help='the ARPA file, or an unquantised KenLM model of it')
    c.add_argument('model')
    c.add_argument('--text', required=True, help='lines of units separated by spaces')
    c.add_argument('--units', type=int, default=1_000_000)
    c.add_argument('--seed', type=int, default=275)
    a = parser.parse_args(argv)
    kept_out.check(a)
    if a.cmd == 'build':
        build(a.arpa, a.out, a.dump, a.name, a.bits, a.units)
        return 0
    return 0 if check(a.reference, a.model, a.text, a.units, a.seed) else 1


if __name__ == '__main__':
    sys.exit(main())
