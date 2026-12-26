#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
List the sentences and paragraphs of a Markdown page that are too long (#312).

The limits: 40 characters in a Chinese sentence; 25 words in an English one, 20 in a numbered step; three
sentences in a paragraph. A page with more Latin words than Chinese characters is an English one. A list
item and a table cell count as a paragraph each. Not counted: code, names of files, links and web addresses, HTML tags,
white space, and the separators of a table. Standard library only.

    python3 tools/check_short_sentences.py README.md docs/guide-*.md

Prints `file:line: message` for each find. Exit status 1 when there is one, 2 without a file.
"""
import re
import sys

MAX_CHARACTERS = 40
MAX_WORDS = 25
MAX_WORDS_IN_STEP = 20
MAX_SENTENCES = 3

FENCE = re.compile(r'\s*(```|~~~)')
NEW_BLOCK = re.compile(r'\s*(#{1,6}\s+|[-*+]\s+(\[[ xX]\]\s+)?|\d+[.)]\s+|>\s?)')
STEP = re.compile(r'\s*\d+[.)]\s')
HAN = re.compile(r'[\u4e00-\u9fff]')
WORD = re.compile(r'[A-Za-z][\w\'’-]*')
TABLE_RULE = re.compile(r'[\s|:-]+')
NOT_COUNTED = (
    re.compile(r'(`+).+?\1'),                                   # code
    re.compile(r'!?\[(?:[^\[\]]|\[[^\]]*\])*\]\([^)]*\)'),      # a link or a picture
    re.compile(r'<?https?://[^\s>）」]+>?'),
    re.compile(r'<[^>]*>'),
    re.compile(r'[\w./\\%~-]+\.(?:md|ya?ml|json|log|tsv|txt|zip|msi|exe|AppImage)\b', re.ASCII),
    re.compile(r'\*\*'),
)
# A full stop ends a sentence in 「3.5」 and 「e.g.」 only when a space or nothing follows.
SENTENCE_END = re.compile(r'[。！？]+[」』）]*|[.!?]+(?=\s|$)|<br\s*/?>')


def blocks(text):
    """[(line number, text, whether it is a numbered step)] of every paragraph, heading, list item and
    table cell."""
    text = re.sub(r'<!--.*?-->', lambda found: '\n' * found.group().count('\n'), text, flags=re.S)
    found, open_block, fence = [], None, None
    for number, line in enumerate(text.splitlines(), 1):
        mark = FENCE.match(line)
        if mark and fence in (None, mark.group(1)):
            fence, open_block = (None if fence else mark.group(1)), None
        elif fence or not line.strip():
            open_block = None
        elif line.lstrip().startswith('|'):
            open_block = None
            if not TABLE_RULE.fullmatch(line):
                found += [[number, cell, False] for cell in re.split(r'(?<!\\)\|', line) if cell.strip()]
        else:
            start = NEW_BLOCK.match(line)
            if start or open_block is None:
                open_block = [number, line[start.end():] if start else line, bool(STEP.match(line))]
                found.append(open_block)
                if line.startswith('#'):
                    open_block = None
            else:
                open_block[1] += '\n' + line
    return found


def sentences(block):
    """The sentences of a block without what is not counted."""
    for pattern in NOT_COUNTED[:3]:
        block = pattern.sub('', block)
    parts = SENTENCE_END.split(block)
    for pattern in NOT_COUNTED[3:]:
        parts = [pattern.sub('', part) for part in parts]
    return [' '.join(part.split()) for part in parts if re.search(r'\w', part)]


def problems(text):
    """[(line number, message)] of a page."""
    found, pieces = [], blocks(text)
    prose = ' '.join(part for _number, block, _step in pieces for part in sentences(block))
    english = len(WORD.findall(prose)) > len(HAN.findall(prose))
    for number, block, step in pieces:
        parts = sentences(block)
        for part in parts:
            size = len(part.split()) if english else len(part.replace(' ', ''))
            most = (MAX_WORDS_IN_STEP if step else MAX_WORDS) if english else MAX_CHARACTERS
            if size > most:
                unit = 'words' if english else 'characters'
                found.append((number, f'{size} {unit} in a sentence (at most {most}): {part}'))
        if len(parts) > MAX_SENTENCES:
            found.append((number, f'{len(parts)} sentences in a paragraph (at most {MAX_SENTENCES}): '
                                  f'{parts[0]}…'))
    return found


def main(paths):
    if not paths:
        print(__doc__, file=sys.stderr)
        return 2
    count = 0
    for path in paths:
        with open(path, encoding='utf-8') as f:
            for number, message in problems(f.read()):
                print(f'{path}:{number}: {message}')
                count += 1
    print(f'{len(paths)} files, {count} found')
    return 1 if count else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
