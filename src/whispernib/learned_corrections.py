# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What the user's own corrections say about the next one (#242): which replacement they made for a
wrong word before, and which words they use.

`Learned` is built from the rows of corrections.jsonl and held in memory only; nothing is written
and no text is logged. The last strong row of a recording counts; a record excluded from training
(#186) and a cleared or silent one do not.

**A wrong pair made once must not dominate for ever.** A pair old -> new has

    w     = the sum over its corrections of 0.5 ** (age / HALF_LIFE_DAYS)
    p     = w / (the same sum over every correction of `old` + kept + 1)
    bonus = log(1 + w * p / LEARNED_SCALE)          (nats, `Learned.bonuses`)

where `kept` is how often `old` stands in a text the user confirmed. So a pair made once is worth
about 3 nats when it is new: it leads the candidates the language model finds equally likely, and a
clearly better one still beats it. Repeating it makes it stronger; making another correction of the
same word, leaving the word as it is in later texts, and time all make it weaker.

A replacement is read off the alignment of the recognised text with the correction, in units (a Han
character, a run of Latin letters and digits, any other character). It is stored as it is, and
also with the Han character before or after it, because the user selects words and the difference is
often one character of a word (`Pair.widened`).
"""
import difflib
import itertools
import json
import math
import os
import re
import threading
import time
from collections import defaultdict, namedtuple
from datetime import datetime

from whispernib import line_files, training_exclusion
from whispernib.lock_rests import with_rests
from whispernib.word_cutting import is_han

HALF_LIFE_DAYS = 180.0
LEARNED_SCALE = 0.02
MAX_OLD = 12        # characters: a longer replacement is a rewrite, not a misheard word
MAX_NEW = 24
DAY_S = 86400.0

UNIT = re.compile(r"[A-Za-z0-9]+(?:[.+#_'-]+[A-Za-z0-9]+)*|.", re.S)

Pair = namedtuple('Pair', 'old new widened')
Replaced = namedtuple('Replaced', 'weight last times')      # weight: `times`, older ones counting less. last: a time


def _replaced(a, b):
    """(i1, i2, j1, j2) of every replaced span of the units `a` and `b` that is a correction."""
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag != 'replace':
            continue
        old, new = ''.join(a[i1:i2]), ''.join(b[j1:j2])
        if old.strip() and new.strip() and len(old) <= MAX_OLD and len(new) <= MAX_NEW:
            yield i1, i2, j1, j2


def changed_spans(draft, corrected):
    """[start, end) in `corrected` of every replaced span of `pairs_of`, without the widened ones."""
    b = UNIT.findall(corrected)
    ends = [0]
    for unit in b:
        ends.append(ends[-1] + len(unit))
    return [(ends[j1], ends[j2]) for _, _, j1, j2 in _replaced(UNIT.findall(draft), b)]


def pairs_of(draft, corrected):
    """The `Pair`s of one correction: every replaced span, and each one widened by the Han
    character on either side when the span and its replacement are Han."""
    a, b = UNIT.findall(draft), UNIT.findall(corrected)
    out = []
    for i1, i2, j1, j2 in _replaced(a, b):
        old, new = ''.join(a[i1:i2]), ''.join(b[j1:j2])
        out.append(Pair(old, new, False))
        if all(is_han(c) for c in old + new):
            if i1 > 0 and is_han(a[i1 - 1]):
                out.append(Pair(a[i1 - 1] + old, a[i1 - 1] + new, True))
            if i2 < len(a) and is_han(a[i2]):
                out.append(Pair(old + a[i2], new + a[i2], True))
    return out


def timestamp(value):
    """Seconds since the epoch of a row's `ts` (ISO 8601); 0.0 (long ago) when it has none."""
    try:
        return datetime.fromisoformat(value).timestamp()
    except (TypeError, ValueError, OverflowError, OSError):      # OSError: Windows, for a time before 1970
        return 0.0


class Learned:
    """The pairs and the word use of the rows added with `add`."""

    def __init__(self, rows=()):
        self._pairs = defaultdict(lambda: defaultdict(list))    # old -> new -> [time, ...]
        self._raw = set()                   # (old, new) seen as a replacement, not only widened
        self._used = defaultdict(int)       # one and two Han characters -> count
        self._texts = []
        self._edits = defaultdict(list)     # old, as it was replaced -> [(number, time, draft, corrected), ...]
        self._opcodes = {}                  # (draft, corrected) -> `_aligned`, for what `replaced` has looked at
        for row in with_rests(rows, every=1):
            self.add(row)

    def add(self, row):
        """One strong label: an 'edit' (its replacements) or an 'accept'. The confirmed text of
        either says which words the user uses."""
        text = row.get('corrected') or ''
        if row.get('action') not in ('edit', 'accept') or not text:
            return
        if row['action'] == 'edit':
            when = timestamp(row.get('ts'))
            draft = (row.get('draft') or '').strip()
            for pair in pairs_of(draft, text.strip()):
                self._pairs[pair.old][pair.new].append(when)
                if not pair.widened:
                    self._raw.add((pair.old, pair.new))
                    self._edits[pair.old].append((len(self._texts), when, draft, text.strip()))
        self._texts.append(text)
        for i, ch in enumerate(text):
            if is_han(ch):
                self._used[ch] += 1
                if i + 1 < len(text) and is_han(text[i + 1]):
                    self._used[text[i:i + 2]] += 1

    def used(self, word):
        """How often `word` stands in the texts the user confirmed."""
        if len(word) <= 2 and all(is_han(c) for c in word):
            return self._used.get(word, 0)
        return sum(text.count(word) for text in self._texts)

    def only_widened(self, old, new):
        """Whether the pair is only a replacement with a neighbour added (`pairs_of`), so that it
        is a sensible word only if a dictionary says so."""
        return (old, new) not in self._raw

    def bonuses(self, old, now=None):
        """{new: nats} for what the user replaced `old` with before (see the module docstring)."""
        fixes = self._pairs.get(old)
        if not fixes:
            return {}
        now = time.time() if now is None else now
        weights = {new: sum(0.5 ** (max(0.0, now - t) / DAY_S / HALF_LIFE_DAYS) for t in times)
                   for new, times in fixes.items()}
        total = sum(weights.values()) + self.used(old) + 1.0
        return {new: math.log1p(w * (w / total) / LEARNED_SCALE) for new, w in weights.items()}

    def replaced(self, span, now=None):
        """{new: Replaced} for what stood in the place of exactly `span` after a correction, of a part of it too:
        林 -> 玲 in 雨林 makes 雨林 -> 雨玲 (#537)."""
        now = time.time() if now is None else now
        edits = {edit for a in range(len(span)) for b in range(a + 1, len(span) + 1)
                 for edit in self._edits.get(span[a:b], ()) if span in edit[2]}
        out = {}
        for _, when, draft, corrected in edits:
            if (draft, corrected) not in self._opcodes:
                self._opcodes[draft, corrected] = _aligned(draft, corrected)
            opcodes = self._opcodes[draft, corrected]
            for new in {_counterpart(opcodes, corrected, m.start(), m.start() + len(span))
                        for m in re.finditer(f'(?={re.escape(span)})', draft)} - {None, '', span}:
                weight, last, times = out.get(new, (0.0, when, 0))
                out[new] = Replaced(weight + 0.5 ** (max(0.0, now - when) / DAY_S / HALF_LIFE_DAYS), max(last, when),
                                    times + 1)
        return out


def _aligned(draft, corrected):
    """The opcodes from `draft` to `corrected`, in characters."""
    a, b = UNIT.findall(draft), UNIT.findall(corrected)
    at, to = ([0, *itertools.accumulate(map(len, units))] for units in (a, b))
    return [(tag, at[i1], at[i2], to[j1], to[j2]) for tag, i1, i2, j1, j2
            in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes()]


def _counterpart(opcodes, corrected, start, end):
    """What stands in `corrected` for [start, end) of the draft; None when one of its ends is inside a change."""
    first = next((j1 + (start - i1 if tag == 'equal' else 0) for tag, i1, i2, j1, j2 in opcodes
                  if i1 <= start < i2 and (tag == 'equal' or start == i1)), None)
    last = next((j2 - (i2 - end if tag == 'equal' else 0) for tag, i1, i2, j1, j2 in opcodes
                 if i1 < end <= i2 and (tag == 'equal' or end == i2)), None)
    return corrected[first:last] if first is not None and last is not None else None


def read_rows(recordings):
    """The last strong row of each recording in corrections.jsonl, oldest first, without the
    excluded records. A line that is broken, or has something else than a text where a text belongs, is left out."""
    last = {}
    try:
        with line_files.reading(), open(os.path.join(recordings, 'corrections.jsonl'), encoding='utf-8',
                                        errors='replace') as f:
            for line in with_rests(f):
                try:
                    row = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if isinstance(row, dict) and row.get('wav') and row.get('action') and all(
                        isinstance(row.get(key, ''), (str, type(None))) for key in ('wav', 'action', 'draft', 'corrected')):
                    last[row['wav']] = row
    except OSError:
        return []
    excluded = training_exclusion.excluded_wavs(recordings)
    rows = [row for wav, row in last.items() if wav not in excluded]
    return sorted(rows, key=lambda row: timestamp(row.get('ts')))


class LearnedFile:
    """The current `Learned` of a recordings folder: `get()` reads the files again only when one of
    them changed, so a submission counts from the next list on and a deleted record is forgotten.
    `folder` is a callable (the setting can change). Thread-safe; meant for a worker thread."""

    def __init__(self, folder):
        self._folder = folder
        self._lock = threading.Lock()
        self._stamp = None
        self._learned = Learned()

    @staticmethod
    def _stamp_of(folder):
        stamp = [folder]
        for name in ('corrections.jsonl', training_exclusion.EXCLUSIONS_FILE):
            try:
                info = os.stat(os.path.join(folder, name))
                stamp.append((info.st_mtime_ns, info.st_size, info.st_ino))
            except OSError:
                stamp.append(None)
        return stamp

    def get(self):
        with self._lock:
            folder = self._folder()
            stamp = self._stamp_of(folder)
            if stamp != self._stamp:
                self._learned = Learned(read_rows(folder))
                self._stamp = stamp
            return self._learned
