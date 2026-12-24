#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""The training text of the character n-gram that ranks correction candidates (#242).

Same recipe as #62 (docs/research/homophone-context.md §9.6, branch cp-62-phase2): the zhwiki
pages-articles dump (CC BY-SA 4.0) through WikiExtractor (`--json`), converted with OpenCC s2tw,
one sentence per line in `homophone_candidates.ngram_tokens` units. The model itself is built
with KenLM's own tools, which are not part of the app:

    python tools/build_candidate_lm.py EXTRACTED_DIR... OUT.txt
    lmplz -o 4 --prune 0 0 1 1 -S 40% -T /tmp < OUT.txt > lm.arpa
    build_binary -q 8 trie lm.arpa lm.klm

The app uses it only when WHISPERNIB_CANDIDATE_LM names the .klm file and the `kenlm` module is
installed (`homophone_candidates.default_ranker`). The model is a derivative of Wikipedia text:
keep it outside the repository, and give it the CC BY-SA 4.0 notice if it is ever shared.

Needs the `opencc` package.
"""
import argparse
import json
import os
import re
import sys

import kept_out

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from whisperwriter.homophone_candidates import is_han, ngram_tokens  # noqa: E402

SENTENCE = re.compile(r'(?<=[。！？!?；])')
MIN_HAN = 4


def clean(text):
    """Drop parenthesised glosses (mostly other scripts and dates)."""
    return re.sub(r'\([^()]*\)|（[^（）]*）', '', text)


def sentences(paragraph):
    return [s.strip() for s in SENTENCE.split(paragraph) if s.strip()]


def lines_of(paragraph, convert):
    """The token lines of one paragraph: sentences with at least MIN_HAN Han characters."""
    for s in sentences(convert(clean(paragraph))):
        tokens = ngram_tokens(s)
        if sum(1 for t in tokens if len(t) == 1 and is_han(t)) >= MIN_HAN:
            yield ' '.join(tokens)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('extracted', nargs='+', help='WikiExtractor --json output folders')
    parser.add_argument('out')
    # Not s2twp, as until 2026-12-24 (#275): it also exchanges words, so 支持, 項目, 設備 and 消息
    # hardly stood in the text any more (支援, 專案, 裝置, 訊息), and a model of it ranks them last. The
    # program's recommended configuration writes s2tw.
    parser.add_argument('--opencc', default='s2tw')
    a = parser.parse_args(argv)
    kept_out.check(a)
    import opencc
    convert = opencc.OpenCC(a.opencc).convert
    count = 0
    with open(a.out, 'w', encoding='utf-8') as out:
        for directory in a.extracted:
            for root, _dirs, files in os.walk(directory):
                for name in sorted(files):
                    with open(os.path.join(root, name), encoding='utf-8') as f:
                        for line in f:
                            for paragraph in json.loads(line).get('text', '').split('\n'):
                                if len(paragraph) >= 8:
                                    for tokens in lines_of(paragraph, convert):
                                        out.write(tokens + '\n')
                                        count += 1
    print(f'{count} sentences', file=sys.stderr)


if __name__ == '__main__':
    main()
