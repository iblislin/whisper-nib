#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""How many words of a word list get the notice "sounds like a very common word" (#570), for some limits.

    python tools/same_sound_count.py [--dictionary lexicon-1.bin] [--limits=-5,-6,-7] [--seed 570]

The rule and its limit are in src/whispernib/same_sound.py. Three draws of 1,000, the same for each limit:

  ordinary  from the 20,000 most common dictionary words of 2 to 4 characters;
  names     INVENTED personal names: a surname and two given-name characters, 1 in 10 with only one. Each
            character of the two lists below has the same chance, so this is no picture of how often a name
            is. A real person may have such a name by chance;
  given     the given names of two characters alone, as somebody might put them on the list.

The last column says which of 友人 (like 有人) and 舊事 (like 就是) get it. Only counts are printed, and with
--show N the first N words of each draw that get the notice at the limit of the program.
"""
import argparse
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), 'src'))

from whispernib import same_sound  # noqa: E402
from whispernib.homophone_candidates import open_lexicon, shipped_lexicon_path  # noqa: E402

DRAWN = 1000
ORDINARY = 20000
LIMITS = (-5.0, -5.5, -6.0, -6.5, -7.0, -7.5, -8.0)
EXAMPLES = '友人', '舊事'
SURNAMES = ('陳林黃張李王吳劉蔡楊許鄭謝洪郭邱曾廖賴徐周葉蘇莊呂江何蕭羅高潘簡朱鍾彭游詹胡施沈余盧梁趙顏柯翁魏孫戴'
            '范方宋鄧杜傅侯曹薛丁卓馬董溫唐藍石蔣田康鄒白涂尤巫韓龔嚴袁')
GIVEN = ('志明家豪俊傑建宏冠宇承恩柏翰宗翰彥廷信宏文雄淑芬美玲雅婷怡君佳穎詩涵欣怡惠雯靜宜雅雯郁婷宜蓁思妤子晴品妍'
         '心怡佩珊麗華秀英秋月春嬌金龍國榮正義永昌義雄偉哲育誠政霖昱翔睿哲奕辰宥安語彤芷若筱涵曉萍慧君麗卿素貞玉珍'
         '嘉銘振華東賢啟仁哲瑋世杰仲凱孟庭立群凱文士賢維倫佑祥景輝茂林清福水木添財阿雪如珮瑜琪瑄蓉薇')


def names(chance):
    """1,000 (surname, given name): the same for the same `random.Random`."""
    given = sorted(set(GIVEN))
    return [(chance.choice(SURNAMES), ''.join(chance.sample(given, 1 if chance.random() < 0.1 else 2)))
            for _ in range(DRAWN)]


def draws(lexicon, seed):
    """{the name of a draw: its words}."""
    words = [w for w in lexicon.words() if len(w) in same_sound.LENGTHS and lexicon.is_offered(w)]
    words.sort(key=lambda w: (-lexicon.frequency(w), w))
    chance = random.Random(seed)
    ordinary = chance.sample(words[:ORDINARY], DRAWN)
    people = names(chance)
    given = [''.join(chance.sample(sorted(set(GIVEN)), 2)) for _ in range(DRAWN)]
    return {'ordinary': ordinary, 'names': [a + b for a, b in people], 'given': given}


def noticed(words, lexicon, limit):
    return [w for w in words if same_sound.common_twin(w, lexicon, limit)]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--dictionary', default=shipped_lexicon_path())
    parser.add_argument('--limits', default=LIMITS, type=lambda text: [float(x) for x in text.split(',')])
    parser.add_argument('--seed', default=570, type=int)
    parser.add_argument('--show', default=0, type=int, metavar='N')
    args = parser.parse_args(argv)
    lexicon = open_lexicon(args.dictionary)
    if lexicon.frequency('') is None:
        parser.error('this dictionary was made without counts')
    drawn = draws(lexicon, args.seed)
    print(f'of {DRAWN:,} each, seed {args.seed}; the limit of the program: {same_sound.LIMIT}')
    print('  limit' + ''.join(f'{name:>10}' for name in drawn) + '  examples')
    for limit in args.limits:
        counts = ''.join(f'{len(noticed(words, lexicon, limit)):>10}' for words in drawn.values())
        print(f'{limit:>7}{counts}  {" ".join(noticed(EXAMPLES, lexicon, limit)) or "-"}')
    for name, words in drawn.items() if args.show else ():
        found = noticed(words, lexicon, same_sound.LIMIT)[:args.show]
        print(f'{name}: ' + ', '.join(f'{w} {same_sound.common_twin(w, lexicon)}' for w in found))


if __name__ == '__main__':
    main()
