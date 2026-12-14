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
"""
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


def diff_ranges(old, new):
    """`(old_ranges, new_ranges)`: what `old` loses (deleted or replaced) and what `new` gains
    (inserted or replaced), each a list of `(start, end)` in order and without overlap.

    A changed run is one range, whitespace inside it included and the whitespace at its edges
    left out, so "say hello now" against "say  goodbye  now" marks `hello` and `goodbye`.
    """
    old_tokens, new_tokens = tokenise(old), tokenise(new)
    matcher = difflib.SequenceMatcher(
        None, [old[a:b] for a, b in old_tokens], [new[a:b] for a, b in new_tokens],
        autojunk=False)
    old_ranges, new_ranges = [], []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == 'equal':
            continue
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
