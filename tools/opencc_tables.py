#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Write src/whisperwriter/opencc_tables.json: what postprocess.py needs from OpenCC's own tables to
leave Traditional text alone (#303).

    tools/opencc_tables.py            write the file from the installed opencc package
    tools/opencc_tables.py --check    say whether the file is up to date (exit code 1 if not)

Run it after an upgrade of the opencc package, with the Python that has it. The dictionaries are
binary (.ocd2); the package's own `opencc_dict` program turns them into text. The file holds

- simplified_only: characters of STCharacters whose Traditional forms do not include the character
  itself, without those that Taiwan writes that way (床, 峰, 群: OpenCC's standard form is another).
  To OpenCC 万, 种, 确 and 厂 are Traditional too, as rare characters of their own (万俟). They count
  as Simplified here: OpenCC's first form is another, and they are not among the common characters
  of Taiwan (level 1 of Big5, which Python's codec knows; NOT_TAIWANESE has four exceptions);
- traditional_only: characters of TSCharacters whose Simplified forms do not include the
  character itself, without those of simplified_only;
- both: the other characters of STCharacters with several Traditional forms, one of them the
  character itself (里, 后, 只): they say nothing about the script, and the conversion may change
  them;
- words: phrases of STPhrases made of characters that say nothing about the script, whose Traditional
  form is another one (里面: 裡面). They are the only evidence in a text without a character of one
  script only. The same table has the phrases that keep their form where they overlap such a word
  (公里), because the longest phrase wins, as in OpenCC. See _changed() for what is left out;
- taiwan_phrases, taiwan_variant_phrases, taiwan_variants: the last step of OpenCC's s2twp, which
  exchanges words (TWPhrases) and characters (TWVariantsPhrases, TWVariants) for Taiwan. Only the
  first form of each entry, which is the one OpenCC writes.

The sets of one script leave out the rare characters above U+FFFF: with them, Python's `re` cannot
turn the set into its fast table, and one search in 2,000 characters takes 880 us instead of 4.
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILE = os.path.join(REPO, 'src', 'whisperwriter', 'opencc_tables.json')


# Common characters by Big5 that Taiwan writes otherwise all the same: 願, 薦, 蟲, 掛.
NOT_TAIWANESE = '愿荐虫挂'
# Characters that Taiwan writes in these words too (了解, 宣布, 占有, 周末, 念書, 娘家, 吧台), and what OpenCC
# would make of them. Such a word does not show that a text is Simplified.
ALSO_TAIWANESE = {
    '了': '瞭', '布': '佈', '占': '佔', '周': '週', '念': '唸', '娘': '孃', '托': '託', '伙': '夥',
    '岩': '巖', '酸': '痠', '彩': '綵', '杯': '盃', '扎': '紮', '升': '昇', '欲': '慾', '凶': '兇', '巨': '鉅',
    '克': '剋', '奸': '姦', '幸': '倖', '戚': '慼', '弦': '絃', '咽': '嚥', '挨': '捱', '哄': '鬨', '暗': '闇',
    '污': '汙', '泄': '洩', '局': '侷', '恤': '卹', '昆': '崑', '愈': '癒', '拐': '柺', '雇': '僱', '背': '揹',
    '扣': '釦', '表': '錶', '家': '傢', '具': '俱', '溪': '谿', '沾': '霑', '合': '閤', '朱': '硃', '蒙': '濛矇懞',
    '修': '脩', '曲': '麴', '席': '蓆', '搜': '蒐', '向': '曏', '台': '檯臺', '出': '齣', '凌': '淩', '夫': '伕',
    '胡': '衚', '同': '衕',
}
# Right as they are: places (水里, 甲后路, and 后里 after a word that would take its 后), what is a surname
# with the beginning of a name as often as a word (余光, 于美人; OpenCC itself keeps 余光中 and many other
# whole names), and the words with 回 that Taiwan does not write with 迴.
KEPT = frozenset((
    '水里', '山里', '里里', '甲后路', '去后里', '在后里', '往后里', '向后里',
    '于家', '于心', '于征', '于杰', '于民', '于美', '于美人', '余光', '余子', '余威', '余安', '余思', '余映',
    '余明', '余江', '余波', '余珍', '余霞', '余音', '余香', '岳云', '范文', '范金',
    '回音', '回流', '回天', '回心', '回文', '回向'))


def _opencc_dict():
    """(the opencc_dict program, the folder of the dictionaries) of the installed package."""
    import opencc
    clib = os.path.join(os.path.dirname(os.path.abspath(opencc.__file__)), 'clib')
    program = os.path.join(clib, 'bin', 'opencc_dict' + ('.exe' if os.name == 'nt' else ''))
    if not os.path.isfile(program):
        raise FileNotFoundError(program)
    return program, os.path.join(clib, 'share', 'opencc')


def read_dictionary(name):
    """{key: [forms]} of one of the installed package's .ocd2 dictionaries."""
    program, share = _opencc_dict()
    with tempfile.TemporaryDirectory() as folder:
        out = os.path.join(folder, name + '.txt')
        subprocess.run([program, '-i', os.path.join(share, name + '.ocd2'), '-o', out,
                        '-f', 'ocd2', '-t', 'text'], check=True, capture_output=True)
        with open(out, encoding='utf-8') as f:
            rows = [line.rstrip('\r\n').split('\t') for line in f if '\t' in line]
    return {key: forms.split(' ') for key, forms in rows}


def is_common_in_taiwan(char):
    """Whether char is one of the 5401 characters of Big5's level 1."""
    try:
        return char.encode('big5')[0] <= 0xC6
    except UnicodeEncodeError:
        return False


def _changed(phrase, form):
    """What a phrase that shows Simplified becomes; the phrase itself if it does not show it."""
    return ''.join(old if new in ALSO_TAIWANESE.get(old, '') else new
                   for old, new in zip(phrase, form))


def _words(variants, one_script):
    """The `words` table: {phrase: its Traditional form of Taiwan}."""
    words = {}
    for name in ('STPhrases_GeneratedFromRegionalPhrases', 'STPhrases'):
        for phrase, forms in read_dictionary(name).items():
            if max(phrase) <= '\uffff' and one_script.isdisjoint(phrase):
                forms = [''.join(variants.get(char, char) for char in form) for form in forms]
                words[phrase] = phrase if phrase in forms else _changed(phrase, forms[0])
    words.update({word: word for word in KEPT})
    changed = {phrase for phrase, form in words.items() if form != phrase}
    # the beginnings of a changed phrase that hold a character it changes
    begins = {phrase[:n] for phrase in changed for n in range(1, len(phrase) + 1)
              if words[phrase][:n] != phrase[:n]}

    def vouches(phrase):
        """Whether phrase keeps a character that a changed phrase inside it, or over its end, changes."""
        return any(phrase[at:] in begins
                   or any(phrase[at:end] in changed for end in range(at + 1, len(phrase) + 1))
                   for at in range(len(phrase)))
    return {phrase: form for phrase, form in sorted(words.items())
            if phrase in changed or vouches(phrase)}


def build():
    import opencc
    to_traditional = read_dictionary('STCharacters')
    to_simplified = read_dictionary('TSCharacters')
    variants = {key: forms[0] for key, forms in read_dictionary('TWVariants').items()}

    def taiwan(char):
        standard = to_traditional[char][0]
        return variants.get(standard, standard)

    simplified = {char for char, forms in to_traditional.items()
                  if char <= '\uffff' and taiwan(char) != char
                  and not (char in forms and is_common_in_taiwan(char) and char not in NOT_TAIWANESE)}
    traditional = {char for char, forms in to_simplified.items()
                   if char <= '\uffff' and char not in forms} - simplified
    first = {name: {key: forms[0] for key, forms in sorted(read_dictionary(name).items())}
             for name in ('TWPhrases', 'TWVariantsPhrases')}
    return {
        'description': 'Made by tools/opencc_tables.py from the dictionaries of OpenCC '
                       '(https://github.com/BYVoid/OpenCC, Apache-2.0). Do not edit.',
        'opencc_version': opencc.__version__,
        'simplified_only': ''.join(sorted(simplified)),
        'traditional_only': ''.join(sorted(traditional)),
        'both': ''.join(sorted(char for char, forms in to_traditional.items()
                               if char in forms and char not in simplified
                               and any(variants.get(form, form) != char for form in forms))),
        'words': _words(variants, simplified | traditional),
        'taiwan_variants': dict(sorted(variants.items())),
        'taiwan_variant_phrases': first['TWVariantsPhrases'],
        'taiwan_phrases': first['TWPhrases'],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--check', action='store_true', help='write nothing; exit 1 if it differs')
    args = parser.parse_args()
    # one line for each table: with one for each entry the file has 7,600
    text = '{\n' + ',\n'.join(
        f'{json.dumps(name)}: {json.dumps(table, ensure_ascii=False, separators=(",", ":"))}'
        for name, table in build().items()) + '\n}\n'
    if args.check:
        with open(FILE, encoding='utf-8') as f:
            same = f.read() == text
        print('up to date' if same else f'{FILE} differs: run tools/opencc_tables.py')
        return 0 if same else 1
    with open(FILE, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)
    print(f'wrote {FILE}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
