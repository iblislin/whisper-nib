# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The word-level diff between the recognised text and the correction (#106), the way GitHub and
GitLab mark what changed inside a line.

Pure text, no Qt: the correction panel paints the ranges this returns. A text is cut into tokens
-- each Han character one token, a run of Latin letters and digits one token, every other
character (whitespace, punctuation) one token of its own -- and `difflib.SequenceMatcher` compares
the two token lists. A range is `(start, end)` in characters of the text it belongs to, end
excluded; whitespace-only differences yield none.

The matcher's time grows with the square of the length, and the panel compares on the window's thread
at each choice of a record: a very long text is compared in another way (`_in_parts`, #508).
"""
import bisect
import collections
import difflib
import re


def _char_class(*ranges):
    """A regex character class from `(first, last)` code points: the source then holds numbers,
    not the characters (a test keeps zh-TW text out of the code)."""
    return '[' + ''.join(f'{chr(first)}-{chr(last)}' for first, last in ranges) + ']'


# CJK extension A, the CJK unified ideographs, the compatibility ideographs and extensions B+.
_HAN = _char_class((0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF),
                   (0x20000, 0x2FFFF), (0x30000, 0x3FFFF))
# A word: Latin letters and digits, with the accented Latin letters (U+00C0 to U+024F, minus the
# multiplication and division signs) so that an accented word is one token.
_WORD = _char_class((0x30, 0x39), (0x41, 0x5A), (0x61, 0x7A), (0xC0, 0xD6), (0xD8, 0xF6),
                    (0xF8, 0x24F)) + '+'
_TOKEN = re.compile(f'{_HAN}|{_WORD}|.', re.DOTALL)

# How many pairs of equal words the matcher may walk over: some 4,000 characters of speech. 5,000 took 0.3 s
# and 19,000 took 5 s on a slow computer (#508).
WORK_LIMIT = 200_000
# And how many words. It walks over what is left for each run that it finds: 40,000 words for 3,400 characters of
# speech with many corrections, 14 million for a list of 3,800 different words with another mark between them.
SCAN_LIMIT = 100_000
# How many words `_in_parts` may look at for a longer text. An hour of speech with every twentieth character
# changed needs an eighth of it; all of it is about 0.1 s of that computer.
PARTS_LIMIT = 100_000
ANCHOR = 4          # words in a row. Fewer come more than once; more are rarer between many changes
LONG_PART = 400     # words of both texts: a part that has more is divided once more, at single words
STEP = 5_000        # of PARTS_LIMIT, for one step through a part that is too much as a whole


def tokenise(text):
    """`text` as a list of `(start, end)` character ranges, one per token."""
    return [match.span() for match in _TOKEN.finditer(text)]


def _trimmed(text, tokens):
    """The range of `tokens` without the whitespace tokens at its two ends; None when nothing
    but whitespace is left."""
    solid = [span for span in tokens if not text[span[0]:span[1]].isspace()]
    if not solid:
        return None
    return solid[0][0], solid[-1][1]


class _TooMuch(Exception):
    pass


class _Matcher(difflib.SequenceMatcher):
    scanned = 0

    def find_longest_match(self, alo=0, ahi=None, blo=0, bhi=None):
        self.scanned += (len(self.a) if ahi is None else ahi) - alo
        if self.scanned > SCAN_LIMIT:
            raise _TooMuch
        return super().find_longest_match(alo, ahi, blo, bhi)


def _changes(old, new):
    """The changed runs of two lists of words, as `(i1, i2, j1, j2)`."""
    counts = collections.Counter(new)
    if sum(counts[word] for word in old) <= WORK_LIMIT:
        try:
            matcher = _Matcher(None, old, new, autojunk=False)
            return [run for tag, *run in matcher.get_opcodes() if tag != 'equal']
        except _TooMuch:
            pass
    # what is the same at both ends goes first: mostly that is all but one place
    i1, i2, j1, j2 = _without_equal_ends(old, new, 0, len(old), 0, len(new))
    return [(i1 + a, i1 + b, j1 + c, j1 + d) for a, b, c, d in _in_parts(old[i1:i2], new[j1:j2])]


def _without_equal_ends(old, new, i1, i2, j1, j2):
    while i1 < i2 and j1 < j2 and old[i1] == new[j1]:
        i1, j1 = i1 + 1, j1 + 1
    while i1 < i2 and j1 < j2 and old[i2 - 1] == new[j2 - 1]:
        i2, j2 = i2 - 1, j2 - 1
    return i1, i2, j1, j2


def _in_parts(old, new):
    """The changed runs of two long lists: what lies between the anchors is compared part by part, the small
    parts first, until PARTS_LIMIT is used up. What is left of a part then is one run."""
    def size(part):
        return part[1] - part[0] + part[3] - part[2]
    found, work, parts = [], PARTS_LIMIT, []
    for part in _between_anchors(old, new, ANCHOR, 0, len(old), 0, len(new)):
        parts += _between_anchors(old, new, 1, *part) if size(part) > LONG_PART else [part]
    for i1, i2, j1, j2 in sorted(parts, key=size):
        go = work // 2          # enough for most parts as a whole; a part that needs more is followed in steps
        while i1 < i2 and j1 < j2 and work > 0:
            runs, i, j, used = _few_changes(old[i1:i2], new[j1:j2], min(go, work))
            found += [(i1 + a, i1 + b, j1 + c, j1 + d) for a, b, c, d in runs]
            i1, j1, work, go = i1 + i, j1 + j, work - used, STEP
        if i1 < i2 or j1 < j2:
            found.append((i1, i2, j1, j2))
    joined = []
    for run in sorted(found):
        if joined and joined[-1][1] == run[0] and joined[-1][3] == run[2]:
            joined[-1] = (joined[-1][0], run[1], joined[-1][2], run[3])
        else:
            joined.append(run)
    return joined


def _between_anchors(old, new, length, i, i2, j, j2):
    """What lies between the anchors of `old[i:i2]` and `new[j:j2]`, as such places, without equal words at the
    ends. An anchor is a row of `length` words that each of the two has exactly once; anchors come in the same
    order in both."""
    here, there = _once(old[i:i2], length), _once(new[j:j2], length)
    pairs = [(i + a, j + there[row]) for row, a in here.items() if row in there]
    for a, b in [*_in_order(pairs), (i2, j2)]:
        if a >= i and b >= j:
            if a > i or b > j:
                yield _without_equal_ends(old, new, i, a, j, b)
            i, j = a + length, b + length


def _once(words, length):
    """Where the rows of `length` words are that come only once."""
    rows = list(zip(*(words[n:] for n in range(length))))
    places = {row: place for place, row in enumerate(rows)}
    counts = collections.Counter(rows)
    return {row: place for row, place in places.items() if counts[row] == 1}


def _in_order(pairs):
    """The most of `pairs` whose order is the same in both lists (the longest increasing subsequence)."""
    pairs.sort()
    if all(one[1] < two[1] for one, two in zip(pairs, pairs[1:])):
        return pairs
    ends, last, before = [], [], []         # for each length: the smallest end, and the pair it is of
    for number, (_i, j) in enumerate(pairs):
        length = bisect.bisect_left(ends, j)
        before.append(last[length - 1] if length else None)
        ends[length:length + 1], last[length:length + 1] = [j], [number]
    chain, number = [], last[-1]
    while number is not None:
        chain.append(pairs[number])
        number = before[number]
    return chain[::-1]


def _few_changes(old, new, limit):
    """`(runs, i, j, work)`: the changed runs by Myers' algorithm (An O(ND) Difference Algorithm, 1986). Its
    work grows with the number of the changes, not with the square of the length. The runs go up to the places
    `i` and `j`: the ends, or how far it came when the work passed `limit`.

    `reached[k]` is how far into `old` one gets on the diagonal k (place in `old` minus place in `new`) with as
    many words taken out or put in as there were rounds."""
    work, reached, rounds = 0, {1: 0}, []
    while True:
        rounds.append(dict(reached))
        for k in range(1 - len(rounds), len(rounds), 2):
            if k == 1 - len(rounds) or k != len(rounds) - 1 and reached[k - 1] < reached[k + 1]:
                i = reached[k + 1]              # a word of `new` was put in
            else:
                i = reached[k - 1] + 1          # a word of `old` was taken out
            begin = i
            while i < len(old) and i - k < len(new) and old[i] == new[i - k]:
                i += 1
            reached[k] = i
            work += 1 + i - begin
            if i >= len(old) and i - k >= len(new):
                return _runs(rounds, len(old), len(new)), len(old), len(new), work
        work += len(reached)                    # (the copy for the way back)
        if work > limit and len(rounds) > 1:
            ends = [(2 * i - k, i, i - k) for k, i in reached.items()
                    if (k - len(rounds)) % 2 and i <= len(old) and i - k <= len(new)]   # (of this round, inside)
            if ends:
                _far, i, j = max(ends)
                return _runs(rounds, i, j), i, j, work


def _runs(rounds, i, j):
    """The way back through the `rounds` of `_few_changes` from the end, as changed runs."""
    runs = []
    for count in range(len(rounds) - 1, 0, -1):
        reached, k = rounds[count], i - j
        put_in = k == -count or k != count and reached[k - 1] < reached[k + 1]
        before = reached[k + 1] if put_in else reached[k - 1]           # the place before this one change
        i, j = before, before - (k + 1 if put_in else k - 1)
        after = (i, j + 1) if put_in else (i + 1, j)
        if runs and runs[-1][0] == after[0] and runs[-1][2] == after[1]:
            runs[-1] = (i, runs[-1][1], j, runs[-1][3])
        else:
            runs.append((i, after[0], j, after[1]))
    return runs[::-1]


def diff_ranges(old, new):
    """`(old_ranges, new_ranges)`: what `old` loses (deleted or replaced) and what `new` gains
    (inserted or replaced), each a list of `(start, end)` in order and without overlap.

    A changed run is one range, whitespace inside it included and the whitespace at its edges
    left out, so "say hello now" against "say  goodbye  now" marks `hello` and `goodbye`.
    """
    if old == new:
        return [], []
    old_tokens, new_tokens = tokenise(old), tokenise(new)
    old_ranges, new_ranges = [], []
    for i1, i2, j1, j2 in _changes([old[a:b] for a, b in old_tokens], [new[a:b] for a, b in new_tokens]):
        lost = _trimmed(old, old_tokens[i1:i2])
        gained = _trimmed(new, new_tokens[j1:j2])
        if lost is not None:
            old_ranges.append(lost)
        if gained is not None:
            new_ranges.append(gained)
    return _joined(old, old_ranges), _joined(new, new_ranges)


def _joined(text, ranges):
    """`ranges` with two neighbours made one when only whitespace lies between them: the
    matcher pairs the space between two changed words as "equal", but the eye reads the two
    words as one change."""
    joined = []
    for start, end in ranges:
        if joined and not text[joined[-1][1]:start].strip():
            joined[-1] = (joined[-1][0], end)
        else:
            joined.append((start, end))
    return joined
