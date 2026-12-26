# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Cutting a Chinese text into words with the dictionary (#275): which word a double click selects in the
correction box (#242), and, later, what a word is for the personal dictionary.

Of the dictionary (`lexicon.Words`) only two things are asked: whether a word is in it, and how many lines
it has (`lines`). So the readings are never read from the disk for this. No Qt, no file access.
"""
import math
import re

CONTEXT_REACH = 40      # characters on either side of a place that are looked at
LATIN = re.compile(r'[A-Za-z0-9]')


def is_han(ch):
    code = ord(ch)
    return 0x4e00 <= code <= 0x9fff or 0x3400 <= code <= 0x4dbf or 0xf900 <= code <= 0xfaff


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
        for length in range(1, min(lexicon.MAX_LENGTH, end) + 1):
            word = text[end - length:end]
            lines = lexicon.lines(word)
            if length == 1 or lines or MEASURED.fullmatch(word):
                words, squares, rare = best[end - length][0]
                ways.append(((words + 1, squares + length * length,
                              rare - math.log(lines or 1)), length))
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
