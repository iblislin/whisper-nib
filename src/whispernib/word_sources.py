# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The words that the list of candidates has beside its dictionary (#553, #556). They are everybody's words, not a person's:

- `TERMS`, terms-1.bin: computer terms of the National Academy for Educational Research (國家教育研究院), the open data sets
  電子計算機學術名詞 and 資訊名詞-高中含以下資訊學術名詞. tools/build_terms.py makes the file. The sounds are ours, from the
  characters: the data have none.
- `EXTRA`, extra-words.txt: a short list by hand of words that no open source has.

`with_sources` puts them behind the dictionary (lexicon.JoinedWords). One that cannot be read is left out, and the
list is made without it: it is no fault that a person could repair.

No Qt.
"""
import os

from whispernib.lexicon import CompactLexicon, JoinedWords, Lexicon

HERE = os.path.dirname(os.path.abspath(__file__))
TERMS_FILE, EXTRA_FILE = 'terms-1.bin', 'extra-words.txt'
TERMS = 'terms of the National Academy for Educational Research'
EXTRA = 'extra words'

# The data sets, their bytes on 2026-12-30, and the file that tools/build_terms.py makes of them
DATA_SETS = (
    ('15416', '國家教育研究院-電子計算機學術名詞', 'ed9a713cdbdbd67915796125a13c49875cf225b8f88c5a38ac7d58e2ca9a8360'),
    ('15407', '國家教育研究院-資訊名詞-高中含以下資訊學術名詞', '9931846343405436c5487a1c491a75c7522d93436d75722816cf2e23a6dc10fc'),
)
TERMS_SHA256 = '19c856441ceaf37d0377dd5634bf0da56890007a8320ce536325b800c5736eba'
# The words that the Open Government Data License asks for (its annex)
ATTRIBUTION = ('國家教育研究院 2026 電子計算機學術名詞、資訊名詞-高中含以下資訊學術名詞。此開放資料依政府資料開放授權條款 (Open Government Data '
               'License) 進行公眾釋出，使用者於遵守本條款各項規定之前提下，得利用之。政府資料開放授權條款：https://data.gov.tw/license')
NOTICE = (ATTRIBUTION + ' Changed: only terms of 2 to 4 Han characters that CC-CEDICT does not have, without the English. '
          'The sounds are made from CC-CEDICT, (c) its contributors, published by MDBG, https://cc-cedict.org, licensed '
          'under CC BY-SA 4.0, https://creativecommons.org/licenses/by-sa/4.0/. This file has the licence CC BY-SA 4.0.')


def zhuyin_reading(text):
    """The numbered pinyin syllables of a Zhuyin reading with a space between two syllables, None for one that is no
    syllable. The first tone has no mark, and the mark of the neutral tone stands in front."""
    from whispernib.bopomofo_taught import EMPTY, INITIAL_OF, TONE_OF, pinyin_of
    out = []
    for one in text.split():
        tone = '˙' if one[0] == '˙' else one[-1] if one[-1] in TONE_OF else 'ˉ'
        rest = one.strip(''.join(TONE_OF))
        initial = rest[0] if rest[:1] and rest[0] in INITIAL_OF else EMPTY
        rest = rest.removeprefix(initial)
        medial = rest[0] if rest[:1] and rest[0] in 'ㄧㄨㄩ' else EMPTY
        final = rest.removeprefix(medial) or EMPTY
        out.append(pinyin_of((initial, medial, final, tone)) if len(final) == 1 else None)
    return out


def extra_words(path=None):
    """[(word, its numbered syllables, why it is there)] of the list by hand."""
    with open(path or os.path.join(HERE, EXTRA_FILE), encoding='utf-8') as f:
        rows = [line.rstrip('\n').split('\t') for line in f if line.strip() and not line.startswith('#')]
    return [(word, zhuyin_reading(zhuyin), why) for word, zhuyin, why in rows]


def _terms():
    terms = CompactLexicon(os.path.join(HERE, TERMS_FILE))
    try:
        terms.verify()
    except OSError:
        terms.close()
        raise
    return terms


def _extra():
    return Lexicon((word, syllables) for word, syllables, _ in extra_words())


def with_sources(lexicon):
    """The dictionary `lexicon` with the words of each source that can be read behind it."""
    found = {}
    for name, load in ((TERMS, _terms), (EXTRA, _extra)):
        try:
            found[name] = load()
        except (OSError, ValueError, TypeError) as error:
            print(f'candidates: the {name} are left out ({type(error).__name__})')
    return JoinedWords(lexicon, found)
