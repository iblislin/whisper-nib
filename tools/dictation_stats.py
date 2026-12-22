#!/bin/sh
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Launcher and program in one file: sh runs the next line, which replaces it with the venv's
# Python ($WHISPERWRITER_PYTHON, else $WHISPERNIB_VENV; docs/dev-setup.md); to Python that line
# is a string that does nothing. So the module docstring is assigned to __doc__ below.
"exec" "${WHISPERWRITER_PYTHON:-${WHISPERNIB_VENV:-$HOME/venv/whisper-nib-314}/bin/python}" "$0" "$@"
__doc__ = """Keep a per-day tally of how much the user dictated, outliving the journal.

Reads every "Post-processed line:" whispernib.service (whisperwriter.service before the
0.2.2 rename, #44) has logged and merges
per-day counts into STATS_TSV. The journal rotates (on 2026-10-07 it reached back
only to 2026-09-14), so the TSV is the durable record and this script is meant to
run daily from whisper-dictation-stats.timer.

Only counts are written, never text: the dictation itself is private.

Tokens are counted with Whisper's own tokenizer (the r3 model's tokenizer.json), a
real measurement rather than an estimate. Claude's tokenizer is not available
offline, so no Claude token figure is produced.

Merge rule: a day is overwritten only when the journal now shows at least as many
utterances as the TSV holds, so a day whose early lines have rotated away is never
replaced by a smaller, partial count.
"""
import collections
import csv
import os
import re
import subprocess
import sys

from tokenizers import Tokenizer

STATS_TSV = os.environ.get('WHISPER_STATS_TSV') or os.path.expanduser(
    '~/.local/share/whisperwriter/dictation-stats.tsv')
TOKENIZER = os.environ.get('WHISPER_STATS_TOKENIZER') or os.path.expanduser(
    '~/.local/share/whisper-models/breeze-turbo-r3/tokenizer.json')
# Test hook: read journal text from this file instead of calling journalctl.
JOURNAL_FIXTURE = os.environ.get('WHISPER_STATS_JOURNAL_FIXTURE')

FIELDS = ['date', 'utterances', 'han_chars', 'latin_words', 'total_chars', 'whisper_tokens']
MARKER = 'Post-processed line: '
HAN = re.compile('[㐀-䶿一-鿿豈-﫿]')
LATIN_WORD = re.compile('[A-Za-z]+')
# short-iso lines start with a local timestamp such as 2026-10-07T14:03:11+08:00.
DATE = re.compile(r'^(\d{4}-\d{2}-\d{2})T')


def journal_lines():
    if JOURNAL_FIXTURE:
        with open(JOURNAL_FIXTURE, encoding='utf-8') as f:
            return f.read().splitlines()
    out = subprocess.run(
        ['journalctl', '--user', '-u', 'whispernib.service', '-u', 'whisperwriter.service',
         '--output=short-iso', '--no-pager'],
        capture_output=True, text=True, check=True).stdout
    return out.splitlines()


def tally(lines, tokenizer):
    days = collections.defaultdict(lambda: dict.fromkeys(FIELDS[1:], 0))
    for line in lines:
        if MARKER not in line:
            continue
        m = DATE.match(line)
        if not m:
            continue
        text = line.split(MARKER, 1)[1].strip()
        row = days[m.group(1)]
        row['utterances'] += 1
        row['han_chars'] += len(HAN.findall(text))
        row['latin_words'] += len(LATIN_WORD.findall(text))
        row['total_chars'] += len(text)
        row['whisper_tokens'] += len(tokenizer.encode(text, add_special_tokens=False).ids)
    return days


def load(path):
    if not os.path.exists(path):
        return {}
    with open(path, encoding='utf-8', newline='') as f:
        return {r['date']: {k: int(r[k]) for k in FIELDS[1:]} for r in csv.DictReader(f, delimiter='\t')}


def save(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8', newline='') as f:
        w = csv.writer(f, delimiter='\t', lineterminator='\n')
        w.writerow(FIELDS)
        for day in sorted(rows):
            w.writerow([day] + [rows[day][k] for k in FIELDS[1:]])
    os.replace(tmp, path)


def main():
    tokenizer = Tokenizer.from_file(TOKENIZER)
    stored = load(STATS_TSV)
    fresh = tally(journal_lines(), tokenizer)
    updated = 0
    for day, row in fresh.items():
        if day not in stored or row['utterances'] >= stored[day]['utterances']:
            if stored.get(day) != row:
                updated += 1
            stored[day] = row
    save(STATS_TSV, stored)
    print(f'{len(stored)} days in {STATS_TSV}; {updated} updated from the journal')
    return 0


if __name__ == '__main__':
    sys.exit(main())
