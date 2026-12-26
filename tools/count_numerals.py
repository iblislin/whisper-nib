#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Count the Chinese numerals of texts and what numerals.py does with each (#319).

It prints NUMBERS ONLY: never a text, a numeral, its context or a file name. So it can run on texts
that nobody else may read.

    python tools/count_numerals.py FILE_OR_FOLDER ...

Counted: each run of numeral characters that is two or more characters long, or is 10 or more
(十). Read: .json and .jsonl (every string under `text`, `content` or `edited`; a non-empty
`edited` stands for the `text` beside it), and .txt and .tsv line by line.
"""
import argparse
import collections
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from whisperwriter import numerals  # noqa: E402

SUFFIXES = ('.json', '.jsonl', '.txt', '.tsv')


def json_texts(value):
    """The strings of a decoded JSON value that are a text."""
    if isinstance(value, dict):
        edited = value.get('edited')
        if isinstance(edited, str) and edited:
            yield edited
        else:
            yield from (value[key] for key in ('text', 'content') if isinstance(value.get(key), str))
        for child in value.values():
            if isinstance(child, (dict, list)):
                yield from json_texts(child)
    elif isinstance(value, list):
        for child in value:
            yield from json_texts(child)


def file_texts(path):
    with open(path, encoding='utf-8') as handle:
        if path.endswith('.json'):
            yield from json_texts(json.load(handle))
        elif path.endswith('.jsonl'):
            for line in handle:
                if line.strip():
                    yield from json_texts(json.loads(line))
        else:
            yield from handle


def files(arguments):
    for argument in arguments:
        if os.path.isdir(argument):
            for folder, _folders, names in os.walk(argument):
                yield from (os.path.join(folder, n) for n in sorted(names) if n.endswith(SUFFIXES))
        else:
            yield argument


def kinds(text):
    """What happens to each counted numeral of one text, a kind for each."""
    changes = numerals.numeral_changes(text)
    fixed = numerals._fixed_mask(text)
    standing = numerals._mask(numerals._STANDING_WORD, text)
    at = 0
    for match in numerals._NUMERAL_RUN.finditer(text):
        run, start, end = match.group(0), match.start(), match.end()
        value = numerals.parse_chinese_numeral(run)
        if len(run) < 2 and (value or 0) < 10:
            continue
        while at < len(changes) and changes[at][1] <= start:
            at += 1
        if at < len(changes) and changes[at][0] < end:
            rule = changes[at][3]
            yield f'changed: {rule}'
        elif any(fixed[start:end]):
            yield 'stays: fixed word of rules 1-8'
        elif numerals._approximate_or_range(text, start, end):
            yield 'stays: approximation or range'
        elif text[start - 1:start] in numerals._WEEKDAY_BEFORE:
            yield 'stays: weekday'
        elif numerals._decimal_or_fraction(text, start, end):
            yield 'stays: decimal or fraction'
        elif text[start - 1:start] == '第':
            yield 'stays: ordinal'
        elif numerals._measure_after(text, end)[0]:
            yield 'stays: beside a measure word or unit'
        elif text.endswith('井字號', 0, start):
            yield 'stays: behind 井字號 but not a ticket number'
        elif value is None:
            yield 'alone, stays: not one number (萬一, 千萬 and the like)'
        elif value < 10:
            yield 'alone, stays: below 10'
        else:
            why = numerals._standing_hold(text, start, end, value, standing)
            yield f'alone, stays: {why or "another number of the clause stays"}'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('paths', nargs='+', help='files or folders')
    args = parser.parse_args(argv)
    counts, read, failed, texts, characters = collections.Counter(), 0, 0, 0, 0
    for path in files(args.paths):
        try:
            found = list(file_texts(path))
        except (OSError, ValueError, RecursionError):
            failed += 1             # not named: a file name can be a text
            continue
        read += 1
        for text in found:
            texts += 1
            characters += len(text)
            counts.update(kinds(text))
    print(f'files read {read}, not readable {failed}, texts {texts}, characters {characters}')
    print(f'numerals counted {sum(counts.values())}')
    for kind, number in sorted(counts.items()):
        print(f'  {number:8d}  {kind}')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
