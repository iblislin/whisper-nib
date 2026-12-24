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
  of Taiwan (level 1 of Big5, which Python's codec knows);
- traditional_only: characters of TSCharacters whose Simplified forms do not include the
  character itself, without those of simplified_only;
- both: the other characters of STCharacters with several Traditional forms, one of them the
  character itself (里, 后, 只): they say nothing about the script, and the conversion may change
  them;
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
                  and not (char in forms and is_common_in_taiwan(char))}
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
                               if char in forms and len(forms) > 1 and char not in simplified)),
        'taiwan_variants': dict(sorted(variants.items())),
        'taiwan_variant_phrases': first['TWVariantsPhrases'],
        'taiwan_phrases': first['TWPhrases'],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--check', action='store_true', help='write nothing; exit 1 if it differs')
    args = parser.parse_args()
    text = json.dumps(build(), ensure_ascii=False, indent=1) + '\n'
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
