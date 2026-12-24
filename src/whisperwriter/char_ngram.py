# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
A reader of our own for a character n-gram with back-off (#275, design section (e)). The file is
made by tools/build_char_ngram.py from an ARPA file. No numpy: the file is mapped into memory and
searched with `bisect` on memoryviews.

**The file**, little-endian:

    0   8 bytes  magic `WNCHNGRM`
    8   u32      version (1)
    12  u32      length H of the head
    16  u32      CRC-32 of the head
    20  H bytes  head: JSON (UTF-8)
    then zeros up to a multiple of 8, then the data. Offsets count from there; each block begins at a
    multiple of 8.

The head: `order`, `bits` (8: the values are numbers in a table of 256; 32: they are float32),
`counts` (groups per level), `size` (bytes of the data), `blocks` (name: [offset, length, CRC-32]),
`errors` (largest rounding error of each table, log10), `source` and `licence`.

**The tree.** Level n holds every group of n units, sorted by its first n - 1 units and then by the
last one. A unit is a u16 number; level 1 is indexed by it.

    units     the units in the order of their numbers, UTF-8, one per line
    word{n}   u16, the last unit (levels 2..order)
    prob{n}   the log10 probability: float32 on level 1, else a u8 into table_prob{n}
    back{n}   the log10 back-off weight, in the same way (not on the last level)
    count{n}  u16, how many groups of level n + 1 continue this one (not on the last level)
    base{n}   u32, the number of continuations before entry 0, 64, 128, ..., and one more at the
              end with all of them (not on the last level)

So the continuations of entry i begin at base[i // 64] plus the counts since the last multiple of 64.

**The back-off arithmetic.** For a unit after a context: the longest end of the context for which the
group with the unit exists gives the probability; the back-off weights of all longer ends of the
context that exist are added. A state is the list of the nodes of those ends, so one unit costs one
search per level.

**Threads.** A reader does not change after it is made: any number of threads may call `step`,
`begin` and `nothing` at once, and a state (a tuple) may be used any number of times. `close` must
not run while another thread is in `step` or `verify`.
"""
import bisect
import json
import mmap
import struct
import sys
import zlib

MAGIC = b'WNCHNGRM'
VERSION = 1
PREFIX = struct.Struct('<8sIII')        # magic, version, head length, head CRC-32
ALIGN = 8
BLOCK = 64                              # entries per u32 of `base`
TABLE = 256
UNKNOWN, BEGIN, END = '<unk>', '<s>', '</s>'


class ModelError(Exception):
    """The file cannot be used: not ours, cut, of another version, or damaged."""


def aligned(n):
    return (n + ALIGN - 1) // ALIGN * ALIGN


def is_char_ngram(path):
    """Whether the file says it is of this format. Raises OSError when it cannot be read."""
    with open(path, 'rb') as f:
        return f.read(len(MAGIC)) == MAGIC


def block_shapes(order, bits, counts):
    """{block name: (memoryview format, number of items)}: every block but `units`."""
    value = ('B', 1) if bits == 8 else ('f', 4)
    shapes = {}
    for n in range(1, order + 1):
        entries = counts[n - 1]
        kind = 'f' if n == 1 else value[0]
        if n > 1:
            shapes[f'word{n}'] = ('H', entries)
        shapes[f'prob{n}'] = (kind, entries)
        if n > 1 and bits == 8:
            shapes[f'table_prob{n}'] = ('f', TABLE)
        if n < order:
            shapes[f'back{n}'] = (kind, entries)
            if n > 1 and bits == 8:
                shapes[f'table_back{n}'] = ('f', TABLE)
            shapes[f'count{n}'] = ('H', entries)
            shapes[f'base{n}'] = ('I', (entries + BLOCK - 1) // BLOCK + 1)
    return shapes


class CharNgram:
    """`order`, `begin()`, `nothing()`, `step(state, unit)`, `close()`, `verify()`; `head` is the
    head of the file. Raises OSError when the file cannot be opened, ModelError when it cannot be
    used."""

    def __init__(self, path):
        self._views = []
        self._map = None
        try:
            self._open(path)
        except ModelError:
            self.close()
            raise
        except OSError:
            self.close()
            raise
        except Exception as error:      # any surprise in a damaged head
            self.close()
            raise ModelError(f'{path}: the head of the model file is damaged ({error!r})') from None

    def _open(self, path):
        with open(path, 'rb') as f:
            if not f.read(1):
                raise ModelError(f'{path}: not a model file, or cut: it is empty')
            self._map = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        length = len(self._map)
        if length < PREFIX.size or self._map[:len(MAGIC)] != MAGIC:
            raise ModelError(f'{path}: not a model file of this kind, or cut')
        _, version, head_length, crc = PREFIX.unpack(self._map[:PREFIX.size])
        if version != VERSION:
            raise ModelError(f'{path}: model file version {version}, this program reads {VERSION}')
        if PREFIX.size + head_length > length:
            raise ModelError(f'{path}: the model file is cut')
        text = self._map[PREFIX.size:PREFIX.size + head_length]
        if zlib.crc32(text) != crc:
            raise ModelError(f'{path}: the head of the model file is damaged')
        head = self.head = json.loads(text.decode('utf-8'))
        start = aligned(PREFIX.size + head_length)
        if start + head['size'] != length:
            raise ModelError(f'{path}: the model file is cut or longer than its head says')
        if sys.byteorder != 'little':
            raise ModelError('model files can be read on little-endian computers only')
        order, bits, counts = head['order'], head['bits'], head['counts']
        if order < 1 or bits not in (8, 32) or len(counts) != order:
            raise ModelError(f'{path}: the head of the model file is damaged')
        shapes = block_shapes(order, bits, counts)
        if set(head['blocks']) != set(shapes) | {'units'}:
            raise ModelError(f'{path}: the head of the model file is damaged (its blocks)')
        self.order = order
        self._path = path
        data = self._view(memoryview(self._map))
        self._raw, views = {}, {}
        for name, (offset, size, _) in head['blocks'].items():
            form, items = shapes.get(name, ('B', size))
            if offset < 0 or size != items * struct.calcsize(form) or offset + size > head['size']:
                raise ModelError(f'{path}: the head of the model file is damaged (block {name})')
            raw = self._raw[name] = self._view(data[start + offset:start + offset + size])
            views[name] = self._view(raw.cast(form))

        units = bytes(views['units']).decode('utf-8').split('\n')
        self._ids = {unit: n for n, unit in enumerate(units)}
        if len(units) != counts[0] or len(self._ids) != len(units):
            raise ModelError(f'{path}: the list of units in the model file is damaged')
        self._unknown = self._ids[UNKNOWN]
        self._begin = self._ids[BEGIN]
        self._ids[END]

        # by level, from 1; index 0 is not used
        levels = range(order + 1)
        self._word = [views.get(f'word{n}') for n in levels]
        self._prob = [views.get(f'prob{n}') for n in levels]
        self._back = [views.get(f'back{n}') for n in levels]
        self._count = [views.get(f'count{n}') for n in levels]
        self._base = [views.get(f'base{n}') for n in levels]
        # tables as lists: indexing one is quicker than a memoryview of floats
        self._table_prob = [views[f'table_prob{n}'].tolist() if f'table_prob{n}' in views else None
                            for n in levels]
        self._table_back = [views[f'table_back{n}'].tolist() if f'table_back{n}' in views else None
                            for n in levels]
        for n in range(1, order):
            if self._base[n][-1] != counts[n]:
                raise ModelError(f'{path}: the model file is damaged (level {n + 1})')

    def _view(self, view):
        self._views.append(view)
        return view

    def verify(self):
        """Raises ModelError unless every block has the CRC-32 of the head. Reads the whole file:
        for after a download, not for every start."""
        for name, (_, _, crc) in self.head['blocks'].items():
            if zlib.crc32(self._raw[name]) != crc:
                raise ModelError(f'{self._path}: the model file is damaged (block {name})')

    def close(self):
        """Releases every view and the map; Windows cannot delete a file that is mapped."""
        while self._views:
            self._views.pop().release()
        if self._map is not None:
            self._map.close()

    def begin(self):
        """The state at the start of a sentence."""
        return ((self._begin,) + (None,) * (self.order - 2))[:self.order - 1]

    def nothing(self):
        """The state with no context."""
        return (None,) * (self.order - 1)

    def _children(self, level, node):
        """[low, high) on level + 1 of the groups that continue `node` of `level`."""
        counts, base = self._count[level], self._base[level]
        block = node // BLOCK
        first = block * BLOCK
        if node - first <= BLOCK // 2:
            low = base[block] + sum(counts[first:node])
        else:               # from the nearer end; a slice stops at the end of the level
            low = base[block + 1] - sum(counts[node:first + BLOCK])
        return low, low + counts[node]

    def step(self, state, unit):
        """(log10 probability of `unit` after `state`, the state after it)."""
        word = self._ids.get(unit, self._unknown)
        found = [word]                  # found[n]: the node of the last n units and `word`
        longest = 0
        for level, node in enumerate(state, 1):
            child = None
            if node is not None:
                low, high = self._children(level, node)
                words = self._word[level + 1]
                at = bisect.bisect_left(words, word, low, high)
                if at < high and words[at] == word:
                    child, longest = at, level
            found.append(child)
        value = self._prob[longest + 1][found[longest]]
        table = self._table_prob[longest + 1]
        total = value if table is None else table[value]
        for level in range(longest + 1, self.order):        # the contexts longer than the one used
            node = state[level - 1]
            if node is not None:
                value = self._back[level][node]
                table = self._table_back[level]
                total += value if table is None else table[value]
        return total, tuple(found[:self.order - 1])
