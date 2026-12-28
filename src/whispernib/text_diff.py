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
at each choice of a record: a very long text is compared in another way (`_few_changes`, #508).
"""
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

# How many pairs of equal words the matcher may walk over, and how many words `_few_changes` may look at. It is
# some 4,000 characters of speech; 5,000 took 0.3 s and 19,000 took 5 s on a slow computer (#508).
WORK_LIMIT = 200_000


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


def _changes(old, new):
    """The changed runs of two lists of words, as `(i1, i2, j1, j2)`."""
    counts = collections.Counter(new)
    if sum(counts[word] for word in old) <= WORK_LIMIT:
        matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
        return [run for tag, *run in matcher.get_opcodes() if tag != 'equal']
    # what is the same at both ends goes first: mostly that is all but one place
    shorter = min(len(old), len(new))
    head = next((n for n in range(shorter) if old[n] != new[n]), shorter)
    tail = next((n for n in range(shorter - head) if old[-1 - n] != new[-1 - n]), shorter - head)
    old, new = old[head:len(old) - tail], new[head:len(new) - tail]
    return [(head + i1, head + i2, head + j1, head + j2) for i1, i2, j1, j2 in _few_changes(old, new)]


def _few_changes(old, new):
    """The changed runs by Myers' algorithm (An O(ND) Difference Algorithm, 1986): its work grows with the
    number of the changes, not with the square of the length. Two texts that differ too much for WORK_LIMIT
    are one changed run.

    `reached[k]` is how far into `old` one gets on the diagonal k (place in `old` minus place in `new`) with as
    many words taken out or put in as there were rounds."""
    whole, work = [(0, len(old), 0, len(new))], 0
    reached, rounds = {1: 0}, []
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
                return _runs(rounds, len(old), len(new))
        work += len(reached)                    # (the copy for the way back)
        if work > WORK_LIMIT:
            return whole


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
