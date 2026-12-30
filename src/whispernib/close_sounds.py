# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Sounds that are close, not the same (#406): spoken 輕 (qing), written 新 (xin).

A syllable, as the merged key of `lexicon.accent_key`, has three parts: the initial, the medial (i, u, or v
for ü) and the rime. A close sound differs in ONE of them.

Which exchanges are close was counted, not guessed (but for `NARROW`): tools/sound_exchanges.py compares what r7.1 and r8.1
wrote with what was read in public Taiwanese speech, and its docstring has the rule.
"""
import functools

PARTS = ('initial', 'medial', 'rime')

# {(part, what was said, what was written): nats}. One direction does not bring in the other. The price says how
# much rarer the exchange is than an error of the same sound. Counted on 2026-12-26: 72,646 syllables of
# Common Voice zh-TW, FormosaSpeech and NTUML2021. The initials are the merged ones: c is also ch, s also sh.
# NOT in it, because the count did not find it: z / c (卡住 written 卡出), 1 case in 6,723 for either model.
# Judged once for row 0 on 200 new recordings (2026-12-26) they put no wrong word right. So for a selection that is a
# word they stand behind everybody's words only: `ALWAYS`.
PRICES = {
    ('initial', 'q', 'x'): -1.36,
    ('rime', 'ong', 'ou'): -1.40,
    ('initial', 'c', 's'): -1.70,
    ('initial', 'l', 'r'): -2.03,
    ('rime', 'an', 'en'): -2.36,
    ('initial', 's', 'c'): -2.65,
}

# What the program offers for each selection (#543): the counted exchanges, both ways. 實例 written 持例 is said s, written
# c. A direction that was not counted has the lowest price.
ALWAYS = {(part, written, said): min(PRICES.values()) for part, said, written in PRICES} | PRICES

# The NARROW case (the maintainer, 2026-12-26): what is selected is no word (卡出), and a word that differs only in
# aspiration is one (卡住). Its reason is a report from daily use, NOT the count, which found these pairs no more
# often than chance or too seldom. So they count only there (`CandidateEngine._no_word`), both ways, at the
# highest price of the counted ones. z and c are also zh and ch.
NARROW = {('initial', said, written): min(PRICES.values())
          for pair in ('zc', 'jq', 'bp', 'dt', 'gk') for said, written in (pair, pair[::-1])}


@functools.lru_cache(maxsize=None)
def parts(key):
    """(initial, medial, rime) of a merged key. -in, -un and -ün have the rime `en`, and the e of -ie and
    -üe is `eh`, as in Zhuyin: the letters of pinyin hide that they are the same or not."""
    initial, final = key.split('|')
    if final[:1] not in ('i', 'u', 'v'):
        return initial, '', final
    medial, rime = final[0], final[1:]
    if medial != 'u':
        rime = {'n': 'en', 'e': 'eh'}.get(rime, rime)
    return initial, medial, rime


def joined(initial, medial, rime):
    """The merged key of the three parts: the inverse of `parts`."""
    if medial in ('i', 'v'):
        rime = {'en': 'n', 'eh': 'e'}.get(rime, rime)
    return f'{initial}|{medial}{rime}'


def near(key, prices):
    """[(a key that may have been said where `key` was written, its price)]. The key need not be a syllable
    that exists: the dictionary has no word for one that does not."""
    written = dict(zip(PARTS, parts(key)))
    return [(joined(**{**written, part: said}), price)
            for (part, said, wrote), price in prices.items() if written[part] == wrote]
