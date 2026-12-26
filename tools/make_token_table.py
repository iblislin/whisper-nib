#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Make assets/whisper-tokens.bin of assets/whisper-tokenizer.json (src/whisperwriter/token_table.py, #381).

    python tools/make_token_table.py            # write it
    python tools/make_token_table.py --check    # exit 1 when the file is not what would be written

Run it after a change of the tokenizer or of the table's form. The same input gives the same bytes.
"""
import argparse
import json
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))

from whisperwriter import token_table  # noqa: E402
from whisperwriter.whispercpp_tokens import _BYTE_OF  # noqa: E402

SOURCE = os.path.join(REPO, 'assets', 'whisper-tokenizer.json')
TARGET = os.path.join(REPO, 'assets', token_table.FILE)


def tokens_of(tokenizer):
    """The tokens' bytes in the order of their numbers, of the bytes of a tokenizer.json."""
    numbers = json.loads(tokenizer)['model']['vocab']
    tokens = [None] * len(numbers)
    for text, number in numbers.items():
        tokens[number] = bytes(_BYTE_OF[char] for char in text)
    return tokens


def make():
    with open(SOURCE, 'rb') as f:
        tokenizer = f.read()
    return token_table.build(tokens_of(tokenizer), tokenizer)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args(argv)
    wanted = make()
    if args.check:
        try:
            with open(TARGET, 'rb') as f:
                same = f.read() == wanted
        except OSError:
            same = False
        print('up to date' if same else f'{os.path.relpath(TARGET, REPO)} is not of this tokenizer: run '
                                        'tools/make_token_table.py')
        return 0 if same else 1
    with open(TARGET, 'wb') as f:
        f.write(wanted)
    print(f'{os.path.relpath(TARGET, REPO)}: {len(wanted):,} bytes')
    return 0


if __name__ == '__main__':
    sys.exit(main())
