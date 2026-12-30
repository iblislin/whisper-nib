# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Into the Traditional characters of Taiwan without harm to text that is Traditional already (#303).

OpenCC's s2tw and s2twp take their input for Simplified. But some Traditional characters are, to
OpenCC, the Simplified form of another one, so a model that wrote 里長, 岳飛 and 游先生 got 裡長, 嶽飛
and 遊先生. Here the step from Simplified runs only where the text IS Simplified, and the characters
of the text say where that is: OpenCC's own tables know the ones that exist in one script only.

| the text has | what happens |
|---|---|
| characters of Simplified only, none of Traditional only | OpenCC converts it whole, as ever |
| of Traditional only, none of Simplified only | only OpenCC's last step: the characters of Taiwan (裏 -> 裡) and, for s2twp, its words (軟件 -> 軟體) |
| both | the same, after the Simplified parts were converted (_convert_simplified_parts) |
| neither (后天去里面看看) | the same, after the words that cannot be Traditional were converted (后天, 里面) |

里, 后, 干, 台, 岳, 游, 丑, 余, 范, 于 are characters of both and never start the conversion by
themselves. Words do, but only in a text that shows neither script: 鄰里面對 holds 里面 too.

The words of s2twp know no border between words either: 在線上 holds 在線, 士兵 behind 的 makes 的士. The phrases
where such a word is not meant stay as they are (#567). A text that OpenCC converts whole does not get them.

The tables are opencc_tables.json, which tools/opencc_tables.py makes from the installed OpenCC. The last
step is done here, not by OpenCC: no stock configuration has the words of s2twp without its step from
Simplified. Pure functions; postprocess.convert_keeping is the caller, and the gateway image has this
file too. Specification: docs/rewrite-specs/transcription.md 5.3.
"""
import bisect
import functools
import json
import os
import re
import unicodedata

CONFIGS = ('s2tw', 's2twp')

# True writes 臺 for 台, as OpenCC does, except in _STAYS (the maintainer's decision, 2026-12-24);
# False would leave 台 as the model wrote it.
TAI_IN_FULL = True

# How many characters the live preview waits for one that shows the script. In 1,742 texts of ten public
# sentences, in each script, 2 (Traditional) and 3 (Simplified) needed more; the longest was 18.
WAIT = 16

# Characters OpenCC counts as Simplified only, but which Taiwan writes too: 南庄, 佳肴, 發霉, 虱目魚,
# 苧麻, 煙熏, 棱角, 晒. They start the conversion only in a text without any character of Traditional only.
_ALSO_TAIWANESE = frozenset('庄肴霉虱苧熏棱晒')

# Where 台 is right by itself, in either script, and 老么. The sources:
# - the Ministry of Education's dictionary (https://dict.revised.moe.edu.tw/, read 2026-12-24 through
#   moedict.tw) has 天台山, 天台宗, 天台縣, 台州 (under 台) and 老么. It writes 兄臺, 臺端, 臺甫, 臺啟,
#   臺鑒 and 天臺 (a roof), so those are NOT here;
# - OpenCC's own phrases (STPhrases, TWPhrases) keep 仙台, 控制台, 龍應台, 郭台銘, 郭台成 and 台積電.
# There is no rule for names in general: 台 next to a surname takes in 高台, 金色台燈 and 連兩台 too.
_STAYS = re.compile(
    '台(?:'
    '(?<=仙台)(?![灣湾北中南東东])'
    '|(?<=控制台)'
    '|(?<=[龍龙][應应]台)'
    '|(?<=郭台)(?=[銘铭強强成])'
    '|(?<=天台)(?=[山宗縣县])'
    '|(?=州)'
    '|(?=[積积][電电])'
    ')|(?<=老)么')
# Their placeholders, above those of the built-in keep list (postprocess.py, U+F000 and up).
_STAYING = {'台': '\uf7fe', '么': '\uf7ff'}

# Loaded at import, like the keep list: a missing or damaged file fails at start-up, where CI sees it.
TABLES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'opencc_tables.json')


def _load(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


_TABLES = _load(TABLES_FILE)
SIMPLIFIED = frozenset(_TABLES['simplified_only'])
TRADITIONAL = frozenset(_TABLES['traditional_only'])
_SAYS_NOTHING = frozenset(_TABLES['both']) | _ALSO_TAIWANESE


def _any_of(characters):
    return re.compile('[' + re.escape(''.join(sorted(characters))) + ']')


# A search with one of these takes 4 us in 2,000 characters, set.isdisjoint 55 us. That holds only
# without characters above U+FFFF, which is why tools/opencc_tables.py leaves them out.
_A_SIMPLIFIED = _any_of(SIMPLIFIED)
_A_TRADITIONAL = _any_of(TRADITIONAL)
_EVIDENCE = _any_of((SIMPLIFIED | TRADITIONAL) - _ALSO_TAIWANESE)
_CLAUSE_END = re.compile('[，。：；！？、,:;!?\n]')
_COMPATIBILITY_FORM = re.compile('[\uf900-\ufaff]')

# In a text that shows neither script, after its words: what is Simplified by its place. 后 behind two
# characters or more at the end of a clause or before 的 (晚餐后, 重建后的), but not a queen (影后); 于 before
# 台北 and the like; 丰 but for 丰采, 丰姿 and 張三丰.
_LONE = re.compile(
    '(?<=[一-鿿]{2})(?<![皇太王天影歌母武立封])后(?=的|$|[，。：；！？、,:;!?\n])'
    '|于(?=台[北中南東东灣湾])'
    '|(?<!三)丰(?![采姿神韻韵度])')
_LONE_FORMS = {'后': '後', '于': '於', '丰': '豐'}


def undecided(text):
    """Where the live preview must wait: the first character of text that the conversion may still
    change because nothing in the text says yet which script it is. len(text) if there is none.
    It waits for WAIT characters at most."""
    if _A_SIMPLIFIED.search(text) or _A_TRADITIONAL.search(text):
        return len(text)
    return next((at for at, ch in enumerate(text)
                 if ch in _SAYS_NOTHING and len(text) - at <= WAIT), len(text))


def to_taiwan(text, opencc_config, as_written, convert):
    """text in the Traditional characters of Taiwan (s2tw), and in its words (s2twp).

    as_written: the text before the kept words were taken out of it; they say which script it is too.
    convert(text, opencc_config) runs OpenCC.
    """
    simplified = _A_SIMPLIFIED.search(as_written)
    text = _STAYS.sub(lambda match: _STAYING[match.group()], text)
    if simplified and not _A_TRADITIONAL.search(text):
        text = convert(text, opencc_config)
        if not TAI_IN_FULL:
            text = text.replace('臺', '台')     # the text had none: 臺 is Traditional only
    else:
        if simplified:
            text = _convert_simplified_parts(text, convert)
        elif not _A_TRADITIONAL.search(as_written):
            text = _replace(text, _simplified_words())
            text = _LONE.sub(lambda match: _LONE_FORMS[match.group()], text)
        if TAI_IN_FULL:
            text = text.replace('台', '臺')
        if _COMPATIBILITY_FORM.search(text):    # OpenCC does this first in every conversion
            text = _COMPATIBILITY_FORM.sub(lambda m: unicodedata.normalize('NFC', m.group()), text)
        text = _replace(text, _taiwan_step(opencc_config))
    for char, placeholder in _STAYING.items():
        text = text.replace(placeholder, char)
    return text


def _convert_simplified_parts(text, convert):
    """The Simplified parts of a text that mixes the scripts, in Traditional characters.

    A character of Simplified only is always converted. One that says nothing about the script (里, 后,
    干) is converted if the nearest character that does is Simplified: the nearest in its clause, or,
    where the clause has none, in the text. At equal distance Simplified wins inside the clause
    (他們后来), and the one before wins outside of it.
    """
    evidence = [match.start() for match in _EVIDENCE.finditer(text)]
    if not any(text[at] in SIMPLIFIED for at in evidence):
        return text
    converted = convert(text, 's2tw')
    if len(converted) != len(text):     # never seen: every entry of these tables keeps the length
        return converted
    out = list(text)
    ends = [match.start() for match in _CLAUSE_END.finditer(text)]
    for at in [at for at, (old, new) in enumerate(zip(text, converted)) if old != new]:
        if text[at] not in SIMPLIFIED or text[at] in _ALSO_TAIWANESE:
            after = bisect.bisect(evidence, at)
            sides = evidence[max(after - 1, 0):after + 1]       # the one before and the one after
            clause = bisect.bisect(ends, at)
            inside = [side for side in sides if bisect.bisect(ends, side) == clause]
            nearest = min(inside or sides, key=lambda side: (
                abs(side - at), bool(inside) and text[side] not in SIMPLIFIED))
            if text[nearest] not in SIMPLIFIED:
                continue
        if (text[at], converted[at]) != ('台', '臺'):    # to_taiwan() decides that one (not 台 -> 颱)
            out[at] = converted[at]
    return ''.join(out)


def _index(*tables):
    """The {entry: form} tables for _replace(): (pattern of the places where an entry may begin,
    {the first two characters, or the only one: [(entry, form)]}), first table first and in it the longest
    entry first. Under two characters stands also the entry that is the first of them alone."""
    order = [(entry, table[entry]) for table in tables for entry in sorted(table, key=len, reverse=True)]
    entries = {}
    for entry, form in order:       # by two characters: some first ones (不, 在) begin twenty entries
        entries.setdefault(entry[:2], []).append((entry, form))
    singles = {start for start in entries if len(start) == 1}
    firsts = {start[0] for start in entries}
    seconds = {start[1] for start in entries if len(start) > 1}
    for start in entries:
        if len(start) > 1 and start[0] in singles:
            entries[start] = [(entry, form) for entry, form in order
                              if entry == start[0] or entry.startswith(start)]
    place = f'(?={_any_of(seconds).pattern})'
    if singles:
        place = f'(?:(?<={_any_of(singles).pattern})|{place})'
    return re.compile(_any_of(firsts).pattern + place), entries


@functools.lru_cache(maxsize=None)
def _taiwan_step(opencc_config):
    """The last step of an OpenCC config that writes for Taiwan: words (s2twp only), then names that
    keep a character, then single characters. Among the words are our own phrases in which one of them
    is not that word (在線 in 在線上, #567): the longest phrase wins, so they stay."""
    words = {**_TABLES['taiwan_phrases'], **_TABLES['taiwan_kept']} if opencc_config == 's2twp' else {}
    # 台 may still stand there (TAI_IN_FULL)
    words.update({word.replace('臺', '台'): form for word, form in words.items()})
    return _index(words, _TABLES['taiwan_variant_phrases'], _TABLES['taiwan_variants'])


@functools.lru_cache(maxsize=None)
def _simplified_words():
    return _index(_TABLES['words'])


def _replace(text, index):
    """text with the entries of an _index() in their other form. As in OpenCC, from left to right,
    and at each place the longest entry of the first table that has one."""
    places, entries = index
    out = []
    done = 0
    for place in places.finditer(text):
        at = place.start()
        if at < done:
            continue
        for entry, form in entries.get(text[at:at + 2]) or entries.get(text[at], ()):
            if text.startswith(entry, at):
                out += (text[done:at], form)
                done = at + len(entry)
                break
    return ''.join(out) + text[done:]
