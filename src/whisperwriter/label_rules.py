# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The formatting rules that bring a human label (the `corrected` text of corrections.jsonl, the
`ref` of evalset.jsonl) in line with what the post-processing pipeline writes, so the labels
and the model's output follow the same conventions when they are compared or trained on.

Used by tools/normalize_labels.py, which writes the result NEXT TO the human text
(`corrected_normalized`, `normalized_rules`) and never over it, and by the readers that prefer
the normalised text when it exists (`label_text`).

Only FORMATTING is touched: the post-processing steps that move punctuation and spaces
(full-width comma, exclamation to period, collapse, CJK-Latin spacing) and one word-level
repair that undoes a known machine error (below). OpenCC conversion and the user's
replacements are NOT applied: they change words and could overrule a fix the human made.

keep_list_repair: the built-in OpenCC keep list (opencc_builtin_keep.json) knows, for each of
its words, what OpenCC turns it into (`opencc_makes`). The pipeline of the old drafts did that
damage and the human often left it uncorrected (隻有 for 只有), so the label repairs it: the
damaged spelling becomes the listed word. A 隻 that is a measure word must stay: it is skipped
when the character before it is a numeral or a demonstrative (一隻有毛的貓, 這隻有點大).

No module of the application is imported but postprocess (pure): the tool runs without Qt.
"""
import difflib
import json
import re

from whisperwriter import postprocess

# Bump when a rule is added, removed or changes what it does; rows normalised under another
# version are redone by the next run.
RULES_VERSION = 'v2'        # v2: cjk_latin_spacing puts a space behind a percentage (#319)
RULE_NAMES = ('keep_list_repair', 'fullwidth_comma', 'exclamation_to_period',
              'collapse_punctuation', 'cjk_latin_spacing')
NORMALIZED_RULES = f'{RULES_VERSION}:' + ','.join(RULE_NAMES)

# A 隻 right after one of these is a measure word (一隻, 這隻, 3隻), not the adverb 只.
MEASURE_WORD_BEFORE = frozenset('一二兩三四五六七八九十百千萬幾這那每某哪另0123456789')


def _load_damage():
    """[(damaged spelling, listed word)] from the built-in keep list, longest damaged first."""
    with open(postprocess.OPENCC_BUILTIN_KEEP_FILE, encoding='utf-8') as f:
        items = json.load(f)['words']
    pairs = []
    for item in items:
        word, in_text, makes = item['word'], item['in_text'], item['opencc_makes']
        if not in_text.endswith(word) or len(makes) != len(in_text):
            raise ValueError(f'keep-list entry {word!r} does not carry a usable example')
        damaged = makes[len(makes) - len(word):]
        if damaged != word:
            pairs.append((damaged, word))
    pairs.sort(key=lambda pair: -len(pair[0]))
    return pairs


DAMAGE = _load_damage()
_DAMAGE_WORD = dict(DAMAGE)
_DAMAGE_RE = re.compile('|'.join(re.escape(damaged) for damaged, _ in DAMAGE))


def keep_list_repairs(text):
    """The repairs keep_list_repair would make: [(start, damaged, word)], measure words skipped."""
    out = []
    for match in _DAMAGE_RE.finditer(text):
        damaged = match.group(0)
        before = text[match.start() - 1] if match.start() else ''
        if damaged.startswith('隻') and before in MEASURE_WORD_BEFORE:
            continue
        out.append((match.start(), damaged, _DAMAGE_WORD[damaged]))
    return out


def keep_list_repair(text):
    """text with the built-in keep list's OpenCC damage undone, measure words left alone."""
    pieces, last = [], 0
    for start, damaged, word in keep_list_repairs(text):
        pieces += [text[last:start], word]
        last = start + len(damaged)
    return ''.join(pieces) + text[last:] if pieces else text


_RULES = (
    ('keep_list_repair', keep_list_repair),
    ('fullwidth_comma', postprocess.fullwidth_comma),
    ('exclamation_to_period', postprocess.exclamation_to_period),
    ('collapse_punctuation', postprocess.collapse_punctuation),
    ('cjk_latin_spacing', postprocess.cjk_latin_spacing),
)
assert tuple(name for name, _ in _RULES) == RULE_NAMES


def spans(before, after, context=3):
    """[(before span, after span)] of the places two texts differ, each with a few
    characters of context: short enough to show without printing a sentence."""
    matcher = difflib.SequenceMatcher(None, before, after, autojunk=False)
    out = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != 'equal':
            out.append((before[max(0, i1 - context):i2 + context],
                        after[max(0, j1 - context):j2 + context]))
    return out


def normalize(text):
    """(normalised text, {rule name: [(before span, after span), ...]} for the rules that
    changed it). Rules run in the pipeline's order, each on the previous one's output."""
    changes = {}
    for name, rule in _RULES:
        after = rule(text)
        if after != text:
            changes[name] = spans(text, after)
            text = after
    return text, changes


def label_text(row, field='corrected'):
    """The text to use as a label from a corrections.jsonl row (or an evalset.jsonl line, with
    field='ref'): the normalised text when the row has it, else the human text."""
    normalized = row.get(field + '_normalized')
    if isinstance(normalized, str) and normalized:
        return normalized
    return row.get(field)
