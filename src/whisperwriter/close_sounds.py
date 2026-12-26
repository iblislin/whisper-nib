# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Sounds that are close, not the same (#406): spoken 輕 (qing), written 新 (xin).

A syllable, as the merged key of `lexicon.accent_key`, has three parts: the initial, the medial (i, u, or v
for ü) and the rime. A close sound differs in ONE of them.

Which exchanges are close was counted, not guessed: tools/sound_exchanges.py compares what r7.1 and r8.1
wrote with what was read in public Taiwanese speech, and its docstring has the rule.
"""
import functools

PARTS = ('initial', 'medial', 'rime')

# {(part, what was said, what was written): nats}. One direction does not bring in the other. The price says how
# much rarer the exchange is than an error of the same sound. Counted on 2026-12-26: 72,646 syllables of
# Common Voice zh-TW, FormosaSpeech and NTUML2021. The initials are the merged ones: c is also ch, s also sh.
# NOT in it, because the count did not find it: z / c (卡住 written 卡出), 1 case in 6,723 for either model.
PRICES = {
    ('initial', 'q', 'x'): -1.36,
    ('rime', 'ong', 'ou'): -1.40,
    ('initial', 'c', 's'): -1.70,
    ('initial', 'l', 'r'): -2.03,
    ('rime', 'an', 'en'): -2.36,
    ('initial', 's', 'c'): -2.65,
}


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
