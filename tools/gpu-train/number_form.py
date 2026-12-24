# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Error rate with numbers in one form (#293): what stands in Arabic digits is read out in Chinese characters, on both sides.

The stock model mostly writes digits and ours mostly Chinese numerals, so a plain comparison of error rates also counts this
difference in writing. The direction matters: from Chinese to digits one must decide which characters are numbers (一個, 萬一,
三重, 星期一), and every rule for that has holes. From digits to Chinese nothing that stands in Chinese characters is touched.

- A number that belongs to a Latin term stays: GPT-3, ResNet50, 5G, MP3, layer 3.
- Many numbers can be read in more than one right way (2018: 二零一八, 兩千零一十八; 200: 二百, 兩百). The reading nearest to
  the other text counts, for every model alike. The value has to be the same: a wrong number stays wrong.
- The errors are divided by the length of the reference in its likeliest reading, which is the same for every model.

Known limits: "10/31" is also read as a fraction; 比 in "53:42" and 度 in "20℃" count as one error each.

    count(reference, said) -> (errors, units of the reference)
"""
import os
import re
import sys
import unicodedata

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'src'))
from whisperwriter.evalset import mixed_errors as me  # noqa: E402

DIGITS = '零一二三四五六七八九'
NUMBER = re.compile(r'(?<![0-9])(?:(?P<hour>[0-2]?[0-9])[:：](?P<minute>[0-5][0-9])(?![0-9:：])'
                    r'|(?P<whole>[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(?:\.(?P<decimals>[0-9]+))?(?:/(?P<below>[0-9]+)(?![0-9/]))?(?P<percent> ?[%％])?)')
# before one of these a lone 2 is 兩
MEASURE = frozenset('個次份條種位人名張台臺支隻本件筆床項步句段篇行列欄章節題組套輪層塊元倍歲度間家所座棟樓片顆根包箱瓶杯碗盒封則款類部集首場局回趟遍聲批群對雙排格級'
                    '天週周年秒頁公分小點把道門輛架艘千萬億下')
LATIN = re.compile('[A-Za-zÀ-ɏ]')
# a Chinese numeral that touches a single Latin letter is part of the term: 三D is 3D, A一 is A1
BEFORE_LETTER = re.compile('(?<![零〇一二兩三四五六七八九十百千萬億第這那哪每同某另])[二兩三四五六七八九](?=[A-Za-z](?![A-Za-z]))')
AFTER_LETTER = re.compile('((?<![A-Za-z])[A-Za-z])([一二三四五六七八九])(?![零〇一二兩三四五六七八九十百千萬億個次種樣些定起直般邊下])')
SLOT = '\u9f98'          # a rare character that stands for a number while the text is cut into units
NEAR = 12                # units beside a number in which its neighbours are looked for


def _section(value, leading):
    """0 to 9999 by place. `leading`: nothing stands before it, so no 零 at its beginning."""
    out, zero = '', False
    for unit, name in ((1000, '千'), (100, '百'), (10, '十'), (1, '')):
        digit = value // unit % 10
        if digit == 0:
            zero = zero or bool(out) or not leading
            continue
        out += ('零' if zero else '') + DIGITS[digit] + name
        zero = False
    return out


def _by_place(value):
    if value == 0:
        return '零'
    out = ''
    for unit, name in ((10 ** 12, '兆'), (10 ** 8, '億'), (10 ** 4, '萬'), (1, '')):
        part = value // unit % 10000 if unit < 10 ** 12 else value // unit
        if part:
            out += (_section(part, True) if not out or part >= 1000 else '零' + _section(part, True)) + name
    return out


def _with_liang(text):
    """The ways with 兩 for 二 before 百, 千, 萬, 億."""
    high = re.sub('二(?=[千萬億兆])', '兩', text)
    return [text, high, re.sub('二(?=百)', '兩', high), re.sub('二(?=百)', '兩', text)]


def _integer(digits, after, alone=True):
    """The readings of a whole number, the likeliest first."""
    plain = digits.replace(',', '')
    value, one_by_one = int(plain), ''.join(DIGITS[int(c)] for c in plain)
    if len(plain) > 13:
        return [one_by_one]
    place = _by_place(value)
    ways = _with_liang(place)
    if place.startswith('一十'):
        ways = [w[1:] for w in ways] + ways
    if re.search('[百千萬][一二三四五六七八九]十$', place) and place[-3] == '百':
        ways += [w[:-1] for w in ways]                                  # 一百二
    if re.search('[千萬][一二三四五六七八九][百千]$', place):
        ways += [w[:-1] for w in ways if w[-1] in '百千']               # 兩千五, 三萬五
    if value == 2:
        ways = ['兩', '二'] if after[:1] in MEASURE and alone else ['二', '兩']
    if len(plain) == 1:
        return ways
    if ',' in digits:
        return list(dict.fromkeys(ways))
    digits_first = plain[0] == '0' or (len(plain) == 4 and after[:1] == '年') or (len(plain) > 4 and not plain.endswith('00'))
    out = [one_by_one, *ways] if digits_first else [*ways, one_by_one]
    if '一' in one_by_one:
        out.append(one_by_one.replace('一', '么'))
    return list(dict.fromkeys(out))


def _clock(hour, minute):
    hours = ['兩' if h == '二' else h for h in _integer(str(int(hour)), '點')]
    minute = int(minute)
    if minute == 0:
        return [h + end for h in hours for end in ('點', '點整', '點鐘')]
    minutes = (['零' + DIGITS[minute]] if minute < 10 else []) + _integer(str(minute), '分')
    return ([f'{h}點{m}{end}' for h in hours for m in minutes for end in ('分', '')]
            + ([h + '點半' for h in hours] if minute == 30 else [])
            + [h + m for h in hours for m in minutes])                  # a score, or a clock without its words


def _readings(m, after):
    if m['hour']:
        return _clock(m['hour'], m['minute'])
    out = _integer(m['whole'], after, alone=not (m['decimals'] or m['below'] or m['percent']))
    if m['decimals']:
        spoken = ''.join(DIGITS[int(c)] for c in m['decimals'])
        as_number = len(m['decimals']) > 1 and m['decimals'][0] != '0'
        out = [f'{w}點{spoken}' for w in out] + ([_integer(m['whole'], '')[0] + '點' + _integer(m['decimals'], '')[0]] if as_number else [])
    if m['below']:
        below = _integer(m['below'], '')
        out = ([f'{b}分之{w}' for b in below for w in out] + [w + b for w in out for b in below]
               + [f'{w}月{b}{day}' for w in out for b in below for day in ('日', '號')])
    if m['percent']:
        out = ['百分之' + w for w in out] + [w + '趴' for w in out] + (['百分之百', '百分之一百'] if m['whole'] == '100' else [])
    return list(dict.fromkeys(out))


def _digit(char):
    return '2' if char == '兩' else str(DIGITS.index(char))


def split(text):
    """The text in pieces: strings, and for each number in digits the list of its readings."""
    text = BEFORE_LETTER.sub(lambda m: _digit(m[0]), text)
    text = AFTER_LETTER.sub(lambda m: m[1] + _digit(m[2]), text)
    text = ''.join(unicodedata.normalize('NFKC', c) if '０' <= c <= '９' else c for c in text)
    out, last = [], 0
    for m in NUMBER.finditer(text):
        before, after = text[:m.start()], text[m.end():]
        near = before[-1:] if before[-1:] not in ('-', '_', '.') else before[-2:-1]
        if LATIN.match(near) or LATIN.match(after) or (after[:1] in ('-', '_') and LATIN.match(after[1:])):
            continue                                                    # GPT-3, 5G, 3-gram
        if re.search('[A-Za-z] +$', before) and after.lstrip(' ')[:1] not in MEASURE and not m['percent']:
            continue                                                    # layer 3
        out += [text[last:m.start()], _readings(m, after.lstrip(' '))]
        last = m.end()
    return [*out, text[last:]]


def _units(text):
    """The units of the scorer; a number is the list of its readings, each a list of units."""
    pieces = split(me.join_han(text))
    numbers = iter([p for p in pieces if not isinstance(p, str)])
    marked = ''.join(p.replace(SLOT, ' ') if isinstance(p, str) else SLOT for p in pieces)
    return [[list(way) for way in next(numbers)] if u == SLOT else u for u in me.mer_tokens(marked, me.to_traditional)]


def _flat(units, picked=None):
    """(plain units, [(first, end) of each number]) with the reading `picked` for each number, else the likeliest."""
    out, places = [], []
    for u in units:
        if isinstance(u, str):
            out.append(u)
        else:
            way = u[picked[len(places)] if picked else 0]
            places.append((len(out), len(out) + len(way)))
            out += way
    return out, places


def _errors(a, b):
    return sum(op != me.MATCH for op, *_ in me.align(a, b))


def _nearest(units, other):
    """For each number of `units` the reading with the fewest errors against the plain units `other`, between the nearest
    units on both sides that are the same in both texts."""
    flat, places = _flat(units)
    if not places:
        return []
    same = {i: j for op, i, j in me.align(flat, other) if op == me.MATCH}
    inside = {i for first, end in places for i in range(first, end)}
    ways, picked = [u for u in units if not isinstance(u, str)], []
    for (first, end), choice in zip(places, ways):
        left = next((i for i in range(first - 1, max(-1, first - NEAR), -1) if i in same and i not in inside), None)
        right = next((i for i in range(end, min(len(flat), end + NEAR)) if i in same and i not in inside), None)
        low = same[left] + 1 if left is not None else 0 if first < NEAR else max(0, (same[right] if right is not None else 0) - 20)
        high = same[right] if right is not None else len(other) if end > len(flat) - NEAR else min(len(other), low + 20)
        before = flat[left + 1 if left is not None else max(0, first - NEAR + 1):first]
        after = flat[end:right if right is not None else min(len(flat), end + NEAR - 1)]
        costs = [_errors(before + way + after, other[low:high]) for way in choice]
        picked.append(costs.index(min(costs)))
    return picked


def count(reference, said):
    """(errors, units of the reference in its likeliest reading)"""
    a, b = _units(reference), _units(said)
    length, plain = len(_flat(a)[0]), _flat(b)[0]
    ref = _flat(a, _nearest(a, plain))[0]
    plain = _flat(b, _nearest(b, ref))[0]
    ref = _flat(a, _nearest(a, plain))[0]
    return _errors(ref, plain), length
