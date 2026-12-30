# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The personal dictionary (#224; docs/personal-dictionary-design.md): the words this user says, built
on the user's own computer from the vocabulary in the settings, the corrections and the transcript
lines the user edited, plus the words added by hand.

Only what the user decided by hand is stored (`HandFile`: added, or blocked, which the page calls
「不收錄」 / excluded; 0.4.0-rc.1 also wrote `removed`, which reads as blocked). Every other
entry is computed by `build`, a pure function of its arguments, whenever a source changed: a
rebuild gives the same entries, and a deleted or excluded record is forgotten with its row.

learned_corrections.py stays the one learner of "A was changed to B"; this module takes its rows
and its diff, and holds words, never pairs.

No word of the user goes into a log or an error text. No widget here; reading the sources is for a
worker thread.
"""
import json
import logging
import math
import os
import re
import tempfile
import threading
import time
from collections import Counter, defaultdict, namedtuple
from datetime import datetime, timezone

from whispernib import text_words
from whispernib.learned_corrections import (
    DAY_S, HALF_LIFE_DAYS, MAX_NEW, LearnedFile, changed_spans, pairs_of, read_rows, timestamp)
from whispernib.lock_rests import with_rests
from whispernib.terms import Term, TermSource
from whispernib.word_cutting import is_han

log = logging.getLogger('personal_dictionary')

FORMAT = 1
ADDED, REMOVED, BLOCKED = STATES = ('added', 'removed', 'blocked')
USER, SETTINGS, CORRECTION, TEXT = ORIGINS = ('user', 'settings', 'correction', 'text')

# First choices, not measured (the design says how a replay can test them).
MIN_TEXTS = 3               # a word that is only frequent: in this many confirmed texts,
MIN_SPREAD_S = DAY_S        # the first and the last at least this far apart
MIN_HAN_TEXTS = 2           # a Han span of a correction may be a piece of a word: seen again?
MAX_HAN = 4
CORRECTION_FACTOR = 3.0     # one correction to a word says as much as this many uses
NAMED_EVIDENCE = 5.0        # what the settings or the user's own hand say, without age
MAX_COMPUTED = 2000

# A Latin term: letters and digits, joined by the marks names use (Node.js, x86-64, C++, C#).
LATIN_TERM = re.compile(r"[A-Za-z0-9]+(?:[.+_'’-]+[A-Za-z0-9]+)*(?:\+\+|#)?")
_PHRASE = re.compile(rf'{LATIN_TERM.pattern}(?: {LATIN_TERM.pattern}){{1,2}}')
# Function words stand in any English phrase: no vocabulary of a person.
FUNCTION_WORDS = frozenset(
    'a an the this that these those it its he she we you they i me my your our his her their him us '
    'them is are was were be been am do does did has have had can could will would shall should may '
    'might must not no yes ok okay and or but if then than so as at by for from in into of off on '
    'out to up with about over under again here there when where why how what which who all any '
    'both each more most other some such only own same too very just now also'.split())

Text = namedtuple('Text', 'when draft text')
# One confirmed text; `draft` is what the recogniser wrote when the user changed it, else None.

Hand = namedtuple('Hand', 'text state readings at')

Entry = namedtuple('Entry', 'text origins uses corrections last_use weight readings blocked outlived',
                   defaults=(False,))
# origins: a subset of ORIGINS in that order, the strongest first; empty for a word that is only
# blocked. uses: confirmed texts with the word. last_use: seconds since the epoch, None for never.
# outlived: a `removed` line that the vocabulary overrides; without the word there it is excluded.


def key_of(text):
    """What makes two spellings one word: capitals do not count."""
    return text.strip().casefold()


def is_term(token):
    """Whether a run of Latin letters and digits can be an entry on its own evidence."""
    return (2 <= len(token) <= MAX_NEW and any(c.isalpha() for c in token)
            and "'" not in token and '’' not in token
            and token.casefold() not in FUNCTION_WORDS)


def latin_terms(text):
    return [t for t in LATIN_TERM.findall(text) if is_term(t)]


def corrected_words(draft, text, han=True):
    """The words an edit changed something to: whole Latin terms (also where only a part of one was
    replaced), a phrase of up to three of them, and Han spans of 2 to MAX_HAN characters (not with
    `han` False: then `corrected_han_words` finds them)."""
    news = [pair.new.strip() for pair in pairs_of(draft, text) if not pair.widened]
    parts = {p.casefold() for new in news for p in re.findall(r'[A-Za-z0-9]+', new)}
    had = {t.casefold() for t in LATIN_TERM.findall(draft)}
    out = [t for t in dict.fromkeys(latin_terms(text)) if t.casefold() not in had
           and any(p.casefold() in parts for p in re.findall(r'[A-Za-z0-9]+', t))]
    for new in dict.fromkeys(news):
        if 2 <= len(new) <= MAX_HAN and all(is_han(c) for c in new):
            if han:
                out.append(new)
        elif _PHRASE.fullmatch(new) and all(is_term(t) for t in new.split()):
            out.append(new)
    return out


def corrected_han_words(cutter, draft, text):
    """[(words, whole)] of `text_words.WordCutter.whole_words`, for each changed span that is Han."""
    out = [cutter.whole_words(text, start, end) for start, end in changed_spans(draft, text)
           if all(is_han(c) for c in text[start:end])]
    return [found for found in dict.fromkeys(out) if found != ((), None)]


def _finder(word):
    """A test for `word` in a casefolded text: a Latin letter or digit at an end of the word is the
    end of a word there too."""
    key = key_of(word)
    if not re.search(r'[a-z0-9]', key):
        return lambda text: key in text
    before = r'(?<![a-z0-9])' if re.match(r'[a-z0-9]', key) else ''
    after = r'(?![a-z0-9])' if re.search(r'[a-z0-9]$', key) else ''
    pattern = re.compile(before + re.escape(key) + after)
    # `in` first: it is several times faster and rules out nearly every text
    return lambda text: key in text and pattern.search(text) is not None


def build(texts, vocabulary=(), hands=(), now=None, cutter=None, factor=text_words.UNUSUAL):
    """The dictionary's Entries, the heaviest first, from `Text`s, the words of the settings and the
    user's `Hand` decisions. The same arguments give the same result; `now` is for replays.

    With a `cutter` (text_words.WordCutter) a corrected Han span becomes whole words. With a `factor`
    too, a Chinese word can enter because it is frequent (`text_words.unusual`). Without a cutter, on
    a computer that has no pronunciation dictionary, neither happens."""
    now = time.time() if now is None else now
    texts = sorted(texts, key=lambda t: t.when)
    settings = {}
    for word in vocabulary:
        if key_of(word):
            settings.setdefault(key_of(word), word.strip())
    # A `removed` line of 0.4.0-rc.1: the word stays out, unless the user put it into the vocabulary
    # again, which is the later of the two decisions
    decided, outlived = {}, set()
    for hand in hands:
        key = key_of(hand.text)
        if hand.state != REMOVED:
            decided[key] = hand
        elif key in settings:
            outlived.add(key)
        else:
            decided[key] = hand._replace(state=BLOCKED)
    hands = decided

    used = defaultdict(list)            # key -> times of the texts with it
    fixed = defaultdict(list)           # key -> times of the corrections to it
    spelled = defaultdict(Counter)      # key -> Counter of spellings in the texts
    chosen = defaultdict(Counter)       # key -> Counter of spellings the user corrected to
    spans = defaultdict(list)           # (words, whole) of a corrected Han span -> their times
    for when, draft, text in with_rests(texts, every=1):
        seen = set()
        for token in latin_terms(text):
            key = token.casefold()
            spelled[key][token] += 1
            if key not in seen:
                seen.add(key)
                used[key].append(when)
        if draft is not None:
            for word in corrected_words(draft, text, han=cutter is None):
                key = key_of(word)
                fixed[key].append(when)
                chosen[key][word] += 1
            for found in corrected_han_words(cutter, draft, text) if cutter is not None else ():
                spans[found].append(when)

    # Words that are not one Latin token are looked for in the texts themselves
    folded = None
    corrected = {word for words, whole in spans for word in (*words, whole) if word}
    for key in with_rests({*settings, *fixed, *hands, *corrected} - used.keys(), every=1):
        if LATIN_TERM.fullmatch(key) and is_term(key):
            continue                    # it would have been found as a token
        if folded is None:
            folded = [(t.when, t.text.casefold()) for t in texts]
        found = _finder(key)
        used[key] = [when for when, text in folded if found(text)]
    for (words, whole), times in spans.items():
        # A word that never stands without the characters beside it is a piece of a longer one: 小明
        # in 王小明 and 演算 in 演算法, but not 部署 in 的部署.
        if whole and all(len(used[word]) <= len(used[whole]) for word in words):
            words = (whole,)
        for word in words:
            fixed[word] += times
            chosen[word][word] += len(times)

    frequent = {}                       # Chinese words: like `used`, only those with enough of them
    if cutter is not None and factor is not None:
        cuts = [cutter.cut(t.text) for t in with_rests(texts, every=1)]
        found = defaultdict(list)
        for (when, _, _), cut in zip(texts, cuts):
            for word in cut.words + cut.rows:
                found[word].append(when)
        found = {word: times for word, times in found.items()
                 if len(times) >= MIN_TEXTS and times[-1] - times[0] >= MIN_SPREAD_S}
        own = text_words.unusual({word: len(times) for word, times in found.items()}, cuts,
                                 cutter.commonness, factor)
        frequent = {word: found[word] for word in own}
    if cutter is not None:
        cutter.keep_only([t.text for t in texts])

    def aged(times):
        return sum(0.5 ** (max(0.0, now - t) / DAY_S / HALF_LIFE_DAYS) for t in times)

    named, computed = [], []
    for key in with_rests({*settings, *fixed, *used, *hands, *frequent}):
        times, fixes, hand = used.get(key, frequent.get(key, ())), fixed.get(key, ()), hands.get(key)
        added = hand is not None and hand.state == ADDED
        blocked = hand is not None and hand.state == BLOCKED
        by_fix = bool(fixes) and (not all(is_han(c) for c in key) or len(times) >= MIN_HAN_TEXTS)
        by_text = key in frequent or len(times) >= MIN_TEXTS \
            and times[-1] - times[0] >= MIN_SPREAD_S and LATIN_TERM.fullmatch(key) is not None
        origins = tuple(name for name, has in zip(ORIGINS, (added, key in settings, by_fix,
                                                            by_text)) if has)
        if not origins and not blocked:
            continue
        if added or blocked:
            text = hand.text
        elif key in settings:
            text = settings[key]
        else:
            spellings = chosen.get(key) or spelled.get(key) or {key: 1}
            text = max(spellings, key=lambda s: (spellings[s], s))
        evidence = aged(times) + CORRECTION_FACTOR * aged(fixes)
        if added or key in settings:
            evidence += NAMED_EVIDENCE
        entry = Entry(text, origins, len(times), len(fixes), times[-1] if times else None,
                      math.log1p(evidence), hand.readings if hand is not None else (), blocked,
                      key in outlived)
        (named if added or blocked or key in settings else computed).append(entry)

    def order(entry):
        return -entry.weight, entry.text
    return tuple(sorted(named + sorted(computed, key=order)[:MAX_COMPUTED], key=order))


LAST_DATE_S = 32503680000.0     # the year 3000: Windows makes no date of a later one


def _shown(when):
    """A time out of a file, as one that can be shown and written as a date; else 0.0 (long ago)."""
    return when if 0 <= when <= LAST_DATE_S else 0.0


def _is_text(value):
    """Whether `value` is a text that can be written: JSON can hold half a character."""
    try:
        return isinstance(value, str) and value.encode('utf-8') is not None
    except UnicodeError:
        return False


# -- what the user decided by hand ------------------------------------------------------------

class HandFileError(Exception):
    """The file of hand-made decisions cannot be used or changed. `reason`: 'newer' (written by a
    newer version), 'busy' (another program holds the lock) or 'io'."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class HandFile:
    """The user's added and excluded words in one small JSON file.

    `change` is safe against a second program (a lock file beside it: read, change one word, replace
    the file) and against a crash (a temporary file, fsync, one rename)."""

    LOCK_MS = 3000

    def __init__(self, path):
        self._path = path       # a string or a callable
        self._lock = threading.Lock()

    @property
    def path(self):
        return self._path() if callable(self._path) else self._path

    def read(self):
        """The `Hand`s of the file, () when there is none. A file that is not JSON of this kind is
        put aside as `.unreadable` by the next `change`; until then it counts as empty. Raises
        HandFileError('newer') for a newer format, ('io') when it is there but cannot be read."""
        return self._load()[0]

    def _load(self):
        try:
            with open(self.path, encoding='utf-8') as f:
                data = json.load(f)
        except FileNotFoundError:
            return (), True
        except (ValueError, RecursionError):        # not JSON, or not UTF-8
            return (), False
        except OSError:
            raise HandFileError('io') from None
        if not isinstance(data, dict) or not isinstance(data.get('format'), int):
            return (), False
        if data['format'] > FORMAT:
            raise HandFileError('newer')
        words = data.get('words')
        if not isinstance(words, list):
            return (), False
        out = {}
        for row in words:
            if not isinstance(row, dict) or row.get('state') not in STATES \
                    or not _is_text(row.get('text')) or not key_of(row['text']):
                continue
            readings = row.get('readings')
            readings = tuple(filter(_is_text, readings)) if isinstance(readings, list) else ()
            out[key_of(row['text'])] = Hand(row['text'].strip(), row['state'], readings, _shown(timestamp(row.get('at'))))
        return tuple(out.values()), True

    def change(self, text, state, readings=(), now=None):
        """Store the decision `state` for the word `text`, in place of an earlier one; None takes
        the decision back and leaves no trace of the word. Returns the earlier `Hand`, None when
        there was none. Raises HandFileError."""
        from PySide6.QtCore import QLockFile
        if state is not None and state not in STATES:
            raise ValueError(f'unknown state {state!r}')
        text = text.strip()
        if not text:
            raise ValueError('an empty word')
        path = self.path
        with self._lock:
            try:
                os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
            except OSError:
                raise HandFileError('io') from None
            lock = QLockFile(path + '.lock')
            if not lock.tryLock(self.LOCK_MS):
                busy = lock.error() == QLockFile.LockError.LockFailedError
                raise HandFileError('busy' if busy else 'io')
            try:
                hands, readable = self._load()
                hands = {key_of(h.text): h for h in hands}
                before = hands.pop(key_of(text), None)
                if state is not None:
                    hands[key_of(text)] = Hand(text, state, tuple(readings),
                                               time.time() if now is None else now)
                self._write(path, hands.values(), keep_old=not readable)
                return before
            finally:
                lock.unlock()

    @staticmethod
    def _write(path, hands, keep_old):
        rows = [{'text': h.text, 'state': h.state, 'readings': list(h.readings),
                 'at': datetime.fromtimestamp(h.at, timezone.utc).isoformat()} for h in hands]
        tmp = None              # it holds words of the user: gone in every case
        try:
            fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + '.', suffix='.tmp',
                                       dir=os.path.dirname(path) or '.')
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump({'format': FORMAT, 'words': rows}, f, indent=1, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            if keep_old:
                os.replace(path, path + '.unreadable')
            os.replace(tmp, path)
            tmp = None
        except (OSError, UnicodeError):     # (half a character cannot be written)
            raise HandFileError('io') from None
        finally:
            if tmp is not None:
                try:
                    os.remove(tmp)
                except OSError:
                    pass


class ExcludedKeys:
    """`key_of` every word the user excluded, for the engines (#507). The file is read again only when it
    changed, and the dictionary is not built for it. A file that cannot be read excludes nothing, is
    logged, and never raises. Thread-safe: `_known` is replaced in one step."""

    def __init__(self, path):
        self._hands = HandFile(path)
        self._known = None, frozenset()     # (stamp of the file, keys)

    def __call__(self):
        try:
            path = self._hands.path
            stamp = path, file_stamp(path)      # taken before the read: a later change is seen next time
            known = self._known
            if stamp == known[0]:
                return known[1]
            hands, readable = self._hands._load()
        except Exception as error:      # not remembered: the next call tries again
            log.warning('the dictionary file cannot be read (%s): no excluded word is left out',
                        getattr(error, 'reason', type(error).__name__))
            return frozenset()
        if not readable:
            log.warning('the dictionary file is damaged: no excluded word is left out')
        keys = frozenset(key_of(h.text) for h in hands if h.state == BLOCKED)
        self._known = stamp, keys
        return keys


# -- the sources ------------------------------------------------------------------------------

def correction_texts(recordings):
    """The confirmed texts of corrections.jsonl: the last strong label of each record, without the
    records excluded from training."""
    out = []
    for row in read_rows(recordings):
        text = (row.get('corrected') or '').strip()
        if text and row['action'] in ('edit', 'accept'):
            draft = (row.get('draft') or '').strip() if row['action'] == 'edit' else None
            out.append(Text(_shown(timestamp(row.get('ts'))), draft, text))
    return out


class EditedTranscripts:
    """The transcript lines the user edited, under the folder `root` (a callable). A transcript is
    read again only when its file changed."""

    def __init__(self, root):
        self._root = root
        self._read = {}         # path -> (stamp, [Text])

    def files(self):
        """{path: stamp} of the transcripts there are."""
        out = {}
        try:
            folders = [e.path for e in os.scandir(self._root()) if e.is_dir()]
        except OSError:
            return out
        for folder in sorted(folders):
            path = os.path.join(folder, 'transcript.json')
            stamp = file_stamp(path)
            if stamp is not None:
                out[path] = stamp
        return out

    def texts(self, files):
        read = {path: self._read[path] if self._read.get(path, (None,))[0] == stamp
                else (stamp, self._edited(path)) for path, stamp in files.items()}
        self._read = read
        return [text for _, texts in read.values() for text in texts]

    @staticmethod
    def _edited(path):
        """A line that is broken is left out, and so is a file that cannot be read."""
        try:
            with open(path, encoding='utf-8') as f:
                data = json.load(f)
            cues = [cue for cue in data['cues'] if isinstance(cue, dict)]
        except (OSError, ValueError, RecursionError, KeyError, TypeError):
            return []
        try:
            when = _shown(float(data.get('created')))
        except (ValueError, TypeError, OverflowError):
            when = 0.0
        return [Text(when, str(cue.get('recognized') or '').strip(), cue['edited'].strip())
                for cue in cues if isinstance(cue.get('edited'), str) and cue['edited'].strip()]


def file_stamp(path):
    try:
        info = os.stat(path)
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size, info.st_ino


class PersonalDictionary(TermSource):
    """The current dictionary: `entries()` reads the sources again only when one of them changed,
    and returns the same tuple until then. Thread-safe; for a worker thread.

    `recordings`, `transcripts` and `vocabulary` are callables (the settings can change); `path` is
    where the hand-made decisions are. `lexicon` gives the pronunciation dictionary (lexicon.Words),
    the same object until it changed, or None. Without one that has word frequencies Chinese words are
    not cut (`build` without a cutter)."""

    def __init__(self, path, recordings, transcripts=None, vocabulary=tuple, lexicon=lambda: None):
        self.hands = HandFile(path)
        self._recordings = recordings
        self._transcripts = EditedTranscripts(transcripts) if transcripts is not None else None
        self._vocabulary = vocabulary
        self._lexicon = lexicon
        self._cutter = None         # keeps the words of each text until the text or the lexicon changes
        self._lock = threading.Lock()
        self._stamp = None
        self._entries = self._terms = ()
        self._blocked = frozenset()
        self.problem = None         # why the hand-made decisions could not be read, or None

    def entries(self):
        with self._lock:
            folder = self._recordings()
            vocabulary = tuple(self._vocabulary() or ())
            files = self._transcripts.files() if self._transcripts is not None else {}
            lexicon = self._lexicon()
            if lexicon is not None and lexicon.frequency('') is None:
                lexicon = None      # it cannot tell 我們 from a word of this user: better not at all
            if lexicon is not (self._cutter.lexicon if self._cutter is not None else None):
                self._cutter = text_words.WordCutter(lexicon) if lexicon is not None else None
                self._stamp = None
            # taken before the files are read: a change in between is seen by the next call
            stamp = (LearnedFile._stamp_of(folder), file_stamp(self.hands.path), vocabulary, files)
            if stamp != self._stamp:
                try:
                    hands, self.problem = self.hands.read(), None
                except HandFileError as error:
                    hands, self.problem = (), error.reason
                texts = correction_texts(folder)
                if files:
                    texts += self._transcripts.texts(files)
                self._entries = build(texts, vocabulary, hands, cutter=self._cutter)
                self._terms = tuple(Term(e.text, e.weight, e.readings, e.origins[0], e.last_use)
                                    for e in self._entries if not e.blocked)
                self._blocked = frozenset(key_of(e.text) for e in self._entries if e.blocked)
                self._stamp = stamp
            return self._entries

    def terms(self):
        self.entries()
        return self._terms

    def blocked(self):
        self.entries()
        return self._blocked

    # -- the user's own hand ------------------------------------------------------------------
    # Each returns the earlier `Hand` of the word or None, for `undo`, and raises HandFileError.

    def add(self, text, readings=()):
        """Also the way to include an excluded word again, under this spelling."""
        return self.hands.change(text, ADDED, readings or self._readings(text))

    def include_excluded(self, text):
        """For a word that the model has just been told: include it again when the file NOW says that it
        is excluded, so that no word is both (#447). Returns the earlier `Hand` for `undo`, None when
        there was nothing to do. A file that cannot be read excludes nothing."""
        key = key_of(text)
        try:
            hands = self.hands.read()
        except HandFileError:
            return None
        if not any(key_of(h.text) == key and h.state in (BLOCKED, REMOVED) for h in hands):
            return None
        return self.add(text)

    def block(self, text):
        """Exclude the word: no reader gets it, and no source brings it back."""
        return self.hands.change(text, BLOCKED, self._readings(text))     # for the way back

    def _readings(self, text):
        key = key_of(text)
        return next((h.readings for h in self.hands.read() if key_of(h.text) == key), ())

    def restore(self, text):
        """Take the user's decision about the word back: only the sources speak again. A blocked word
        that no source names would then be in no view, so it stays as one the user added. "Named" is
        the entry's `origins`, not its uses: a word seen in fewer texts than MIN_TEXTS has uses and
        no origin, and would be lost with its line."""
        key = key_of(text)
        entry = next((e for e in self.entries() if key_of(e.text) == key), None)
        if entry is not None and entry.blocked and not entry.origins:
            return self.hands.change(entry.text, ADDED, entry.readings)
        return self.hands.change(text, None)

    def include(self, text):
        """「Include again」 on a row that can be old (#447): `restore` a word that is excluded NOW. One
        that is not any more is left as it is: nothing newer is taken back."""
        key = key_of(text)
        hand = next((h for h in self.hands.read() if key_of(h.text) == key), None)
        if hand is None or hand.state not in (BLOCKED, REMOVED):
            return hand             # `undo` of this writes it as it is
        return self.restore(text)

    def _named(self, text):
        """Whether anything but the user's own line and the hotwords names the word."""
        entry = next((e for e in self.entries() if key_of(e.text) == key_of(text)), None)
        return entry is not None and bool(set(entry.origins) - {USER, SETTINGS})

    def keep(self, text):
        """For a word that the model is no longer told: one that only the hotwords named would be gone, so
        it becomes one that the user added. Decided by what is stored NOW (#447): an exclusion stays."""
        hand = next((h for h in self.hands.read() if key_of(h.text) == key_of(text)), None)
        if hand is not None and hand.state != REMOVED or hand is None and self._named(text):
            return hand
        return self.add(text)       # a `removed` line would exclude the word, now that it is not told

    def undo(self, text, before, keep=False):
        """Put back what a change of `text` returned. A `removed` line of 0.4.0-rc.1 is not written
        again: the word goes back as what that line meant. `keep`: the word was in the list before the
        change, so without an earlier line and without a source its line stays, or it would be lost."""
        if before is None and keep and not self._named(text):
            return self.keep(text)
        if before is None:
            return self.hands.change(text, None)
        state = before.state
        if state == REMOVED:
            told = key_of(text) in {key_of(w) for w in self._vocabulary() or ()}
            state = ADDED if told else BLOCKED
        return self.hands.change(before.text, state, before.readings, before.at)


_DEFAULT = []


def default_dictionary():
    """The app's one dictionary: every reader and the page share it."""
    if not _DEFAULT:
        from whispernib import app_paths
        from whispernib.homophone_candidates import InstalledLexicon
        from whispernib.transcripts.store import transcripts_dir
        from whispernib.utils import ConfigManager
        _DEFAULT.append(PersonalDictionary(
            app_paths.personal_dictionary_path, app_paths.recordings_dir, transcripts_dir,
            lambda: ConfigManager.get_config_value('model_options', 'common', 'hotwords'),
            InstalledLexicon().get))
    return _DEFAULT[0]


def _hand_path():
    from whispernib import app_paths
    return app_paths.personal_dictionary_path()


excluded_keys = ExcludedKeys(_hand_path)


# -- words for the recogniser's vocabulary -----------------------------------------------------

MIN_FIXES = 2               # corrected to this often, or once and seen in MIN_TEXTS texts

Suggestions = namedtuple('Suggestions', 'entries tokens cap')
# entries: what may be added, the most useful first; tokens: what the setting's words take now


def suggest_vocabulary(entries, vocabulary, count, cap, wanted=None):
    """The words worth adding to the recogniser's vocabulary: the ones the user had to correct to,
    which it does not have. `count(text)` gives the tokens of the words joined as the engines get
    them; together with the words of the setting the suggestions stay within `cap`. `wanted`: how many
    are enough; None: all of them.

    A count of the whole list costs as much as the list is long, so a candidate is first weighed alone
    (#489): what `count(', ' + word)` says beyond `count(',')` is what the word adds behind the comma,
    because the engines' tokenizers cut a text into words before they count and a word begins with its
    space. Only a word that fits by this weight is counted with the whole list, which has the last say."""
    words = list(vocabulary)
    have = {key_of(w) for w in words}
    now = tokens = count(', '.join(words))
    out = []
    comma = base = None             # count(','), and count of the words as they are now with one after them
    for entry in sorted(entries, key=lambda e: (-e.corrections, -e.weight, e.text)):
        if wanted is not None and len(out) >= wanted:
            break
        if entry.blocked or key_of(entry.text) in have:
            continue
        if entry.corrections < MIN_FIXES and not (entry.corrections and entry.uses >= MIN_TEXTS):
            continue
        if words:
            if base is None:
                comma, base = count(','), count(', '.join(words) + ',')
            if base >= cap:
                break               # no word adds less than one
            if base + count(', ' + entry.text) - comma > cap:
                continue
        longer = count(', '.join(words + [entry.text]))
        if longer <= cap:
            words.append(entry.text)
            tokens, base = longer, None
            out.append(entry)
    assert not out or tokens <= cap
    return Suggestions(tuple(out), now, cap)
