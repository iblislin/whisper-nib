#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Build assets/fonts/WhisperNibLabel-Light.ttf (issues #71, #89): the Iansui-derived Light font,
named so it is not confused with the original. It ships WHOLE (#89, maintainer 2026-12-12: the
transcript box shows whatever was said, so a cut-down font would drop characters); the cut-down
form of #71 (only the characters the floating label can show, 218 KB) stays available as a mode.

    ~/venv/whisper-nib-314/bin/python tools/subset_label_font.py <IansuiDTTO-Light.ttf> [--out PATH]
    ~/venv/whisper-nib-314/bin/python tools/subset_label_font.py <IansuiDTTO-Light.ttf> --subset
    ~/venv/whisper-nib-314/bin/python tools/subset_label_font.py --list     # the label's characters only

The source font is SIL OFL 1.1 without a Reserved Font Name, so a Modified Version may be made
and shipped under any name that is not the original's; this one is named `WhisperNib Label`. The
OFL asks that every existing notice stays: nameID 0 (copyright), 9, 10 (the description of the
earlier modification), 13 and 14 (the licence) are kept, a sentence about this renaming (or, with
`--subset`, this subset) is appended to nameID 10, and assets/fonts/OFL.txt (the upstream licence
file, verbatim, plus one line for this renaming) ships next to the font.

With `--subset`, which characters: EVERY character the label can show, read from the sources of
truth rather than typed in here --
  - the status texts of rec_indicator.STYLES ('REC', and the source texts of Transcribing and
    Error) and their translations in translations/*.ts (context `rec_indicator`),
  - the playful phrases of ui/status_phrases.py, both languages,
  - the notices the label flashes: the `correction_paste` context of the catalogues and the
    model-loading message of `main`,
plus the digits, the whole printable ASCII range (a notice carries a free-text reason from
last_paste.py) and a few marks (· % :). tests/test_label_font.py reads the
resulting cmap and fails when a string of the label has a character the font lacks.

fontTools is a dev dependency (the `test` group of pyproject.toml), not part of the app.
"""
import argparse
import os
import sys
import xml.etree.ElementTree as ET

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_OUT = os.path.join(REPO, 'assets', 'fonts', 'WhisperNibLabel-Light.ttf')
TRANSLATIONS = os.path.join(REPO, 'translations')

FAMILY = 'WhisperNib Label'
STYLE = 'Light'
FULL_NAME = f'{FAMILY} {STYLE}'
POSTSCRIPT = 'WhisperNibLabel-Light'
VERSION_STRING = 'Version 1.012;WhisperNib label 2'
SUBSET_VERSION_STRING = 'Version 1.012;WhisperNib subset 1'
UNIQUE_ID = '1.012;WhisperNib;WhisperNibLabel-Light'
FULL_NOTE = (' Renamed WhisperNib Label for the WhisperNib floating label and transcript box, 2026: '
             'every glyph is kept. Not endorsed by the original authors.')
SUBSET_NOTE = (' Subset for the WhisperNib floating label, 2026: only the glyphs the label can '
               'show are kept, renamed WhisperNib Label. Not endorsed by the original authors.')

# Catalogue contexts whose every message can appear in the label, and single messages of others.
LABEL_CONTEXTS = ('rec_indicator', 'correction_paste')
LABEL_MESSAGES = (('main', 'The model is loading; please wait.'),)
# Marks the lists and messages use, beyond what the sources contribute by themselves.
EXTRA_CHARACTERS = '·%:'      # no ellipsis: the label never shows one (user, 2026-12-08)

# nameIDs that carry the font's identity; rewritten for the subset.
NAME_ID_COPYRIGHT, NAME_ID_FAMILY, NAME_ID_STYLE, NAME_ID_UNIQUE = 0, 1, 2, 3
NAME_ID_FULL, NAME_ID_VERSION, NAME_ID_POSTSCRIPT, NAME_ID_DESCRIPTION = 4, 5, 6, 10
NAME_ID_TYPO_FAMILY, NAME_ID_TYPO_STYLE, NAME_ID_SAMPLE = 16, 17, 19


def catalogue_strings(directory=TRANSLATIONS):
    """Every source text and translation of the label's catalogue messages, as a list of str."""
    found = []
    for name in sorted(os.listdir(directory)):
        if not (name.startswith('whisperwriter_') and name.endswith('.ts')):
            continue
        for context in ET.parse(os.path.join(directory, name)).getroot().iter('context'):
            context_name = context.findtext('name')
            for message in context.iter('message'):
                source = message.findtext('source') or ''
                wanted = (context_name in LABEL_CONTEXTS
                          or (context_name, source) in LABEL_MESSAGES)
                if not wanted:
                    continue
                found.append(source)
                for translation in message.iter('translation'):
                    text = ''.join(translation.itertext())
                    if text:
                        found.append(text)
    return found


def label_strings():
    """The strings the floating label can show (see the module docstring), as a list of str."""
    sys.path.insert(0, os.path.join(REPO, 'src'))
    from whisperwriter.ui import status_phrases
    from whisperwriter.ui.rec_indicator import STYLES
    strings = [style[0] for style in STYLES.values()]
    strings += list(status_phrases.ZH_TW) + list(status_phrases.EN)
    strings += catalogue_strings()
    return strings


def label_characters():
    """The sorted set of characters the subset must hold."""
    characters = set(EXTRA_CHARACTERS)
    characters.update(chr(c) for c in range(0x20, 0x7F))     # printable ASCII: digits, letters, marks
    for text in label_strings():
        characters.update(text)
    characters.discard('\n')
    return sorted(characters)


def _set_name(table, name_id, text):
    """Set a name record on every platform record the table already has for `name_id`; add the
    Windows English one when the table had none."""
    records = [r for r in table.names if r.nameID == name_id]
    for record in records:
        record.string = text
    if not any(r.platformID == 3 for r in records):
        table.setName(text, name_id, 3, 1, 0x409)


def rename(font, subset=False):
    """Give the font its own identity (nameID 1/2/3/4/5/6/16/17), keep the notices (0, 9, 10
    with a sentence added, 13, 14) and drop the sample text (19), which belongs to the original.
    `subset` picks the sentence and version string of the cut-down font."""
    table = font['name']
    description = table.getDebugName(NAME_ID_DESCRIPTION) or ''
    note = SUBSET_NOTE if subset else FULL_NOTE
    table.names = [r for r in table.names if r.nameID != NAME_ID_SAMPLE]
    # One family name for every platform: ID 1 is the name Windows and older Qt look up, ID 16 the
    # typographic family a newer reader prefers; both say `WhisperNib Label`, the weight is the
    # style (ID 17) and the OS/2 weight class (300).
    _set_name(table, NAME_ID_FAMILY, FAMILY)
    _set_name(table, NAME_ID_STYLE, 'Regular')
    _set_name(table, NAME_ID_UNIQUE, UNIQUE_ID)
    _set_name(table, NAME_ID_FULL, FULL_NAME)
    _set_name(table, NAME_ID_VERSION, SUBSET_VERSION_STRING if subset else VERSION_STRING)
    _set_name(table, NAME_ID_POSTSCRIPT, POSTSCRIPT)
    _set_name(table, NAME_ID_TYPO_FAMILY, FAMILY)
    _set_name(table, NAME_ID_TYPO_STYLE, STYLE)
    if note.strip() not in description:
        _set_name(table, NAME_ID_DESCRIPTION, description + note)


def build(source, out, subset=False):
    """Rename `source` and write it to `out`: with every glyph (the shipped font) or, with
    `subset`, only label_characters(). Returns (bytes, character count)."""
    from fontTools import subset as font_subset
    from fontTools.ttLib import TTFont

    font = TTFont(source)
    if subset:
        characters = label_characters()
        options = font_subset.Options()
        options.name_IDs = ['*']            # keep every name record: the notices must survive
        options.name_languages = ['*']
        options.notdef_outline = True
        options.glyph_names = False
        options.hinting = True
        options.drop_tables += ['BASE', 'vhea', 'vmtx']     # no vertical text in a one-line label
        subsetter = font_subset.Subsetter(options)
        subsetter.populate(unicodes=[ord(c) for c in characters])
        subsetter.subset(font)
    rename(font, subset)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    font.save(out)
    return os.path.getsize(out), len(font.getBestCmap())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('source', nargs='?', help='IansuiDTTO-Light.ttf (the full Light font)')
    parser.add_argument('--out', default=DEFAULT_OUT, help='default: assets/fonts/WhisperNibLabel-Light.ttf')
    parser.add_argument('--subset', action='store_true',
                        help='keep only the characters the label can show (default: every glyph)')
    parser.add_argument('--list', action='store_true', help='print the characters and exit')
    args = parser.parse_args(argv)
    if args.list:
        print(''.join(label_characters()))
        return 0
    if not args.source:
        parser.error('the source font is required')
    size, count = build(args.source, args.out, subset=args.subset)
    print(f'{args.out}: {size} bytes, {count} characters')
    return 0


if __name__ == '__main__':
    sys.exit(main())
