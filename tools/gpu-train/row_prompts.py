#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""r8.1 (#292, #293): what stands in the prompt of every use of every training row, written ONCE to a side file.

Up to r8 the trainer drew the prompt itself: the text before was always another row's, and of 789,791 listed
words 48 were spoken, so both taught the model not to look. Here a prompt can help, and often does not:

  list   spoken   one to three of the words are in the row's own text (rare words first), among decoys
         none     nothing on the list is said (some of these are the user's real list)
         near     nothing is said, but one to three words sound NEARLY like something said (another tone, or one
                  other syllable)
         same     nothing is said, but one word sounds EXACTLY like a commoner word that is, and the label keeps the
                  common word. A small share: for the user who lists a name, the list is the only thing that can
                  decide between equal sounds. No other list holds a word with the very sound of something else said
  text   real     the lecture's clips before this one, or the user's recording before it (begun at most 2 minutes earlier)
         shared   other sentences, one of which has a rare word that this row says too
         other    sentences that have nothing to do with the row
  both   list, then text, as the program sends them; the text is cut at its old end to what the list leaves

All words come from one pool and the length of a text does not depend on its kind, so neither tells the kind. Every
use (row, pass) has its own draw, so the copies of one clip differ, and so does its time-stamp mode. All tokens are
the tokenizer's own, as our engine's are since #294. Half of the prompts begin as whisper.cpp's do, without a space,
half as faster-whisper's. No text holds a judged sentence.

A line of the side file: {"row", "use", "check", "ts", "kind", "list", "list_kind", "near", "said", "text",
"text_kind", "style", "ids"}. It holds the user's words: mode 600. `RowPrompts` reads it for the trainer. Prints counts only.
"""
import argparse
import bisect
import collections
import hashlib
import json
import os
import random
import re
import sys
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "..", "src")]
import lecture_case  # noqa: E402
from build_joined_rows import join_parts  # noqa: E402
from build_train_mix_r4 import read_jsonl  # noqa: E402
from clean_labels import clean_cjk_spacing  # noqa: E402
from list_words import is_name, is_term, read_kinds  # noqa: E402

MAX_TOKENS = 223                  # of a prompt, both engines
MAX_CHARS = 200                   # of the text before (transcription.CONTEXT_MAX_CHARS)
LIST_TOKENS = 200                 # a longer list leaves the text no room worth having
#                none, list, text, both
KINDS = {"public": (0.50, 0.22, 0.16, 0.12), "near": (0.25, 0.15, 0.30, 0.30)}    # near: rows that can have a real text
SAID_LISTS = 0.22               # of the lists of EVERY voice hold a said word; else the voice would tell what a list is worth
LISTS = (("none", 0.42), ("near", 0.36), ("same", 0.22))     # the others; same: fewer than half find a word
JUDGED, JUDGED_RUN = 6, 20        # letters: a whole judged sentence of at least so many, or a run of one, is in no text
CORPUS_RUN = 12                   # letters in a row of a corpus that is kept for judging
REAL = 0.65                       # of the texts of a row that has a real one
SHARED = 0.40                     # of the texts of a row that has a less common word in common with another sentence
LONG = 0.70                       # of the texts of a clip under SHORT_S are drawn at LONG_CHARS; a list may cut them
SHORT_S, LONG_CHARS = 5.0, (150, MAX_CHARS)
TIMESTAMPS, TIMESTAMPS_JOINED = 0.5, 0.8
NEAR_S = 120.0                    # the user's recording before began at most this long ago
COMMON, RARE = 3000, 10000        # ranks in the word counts: below COMMON a word is no list word
EVERYDAY = 10                     # nor is a Chinese word that is in more different sentences of ours than this
WHOLE = 0.08                     # of its uses a row may find its WHOLE label on the list (「成功路」); more would teach to copy the list
SELDOM = {"short": 0.75, "common": 0.3}     # in how many of its uses a label gives such words (classes of list_words.py) to a list, its own or another's
HELP_MOST = 0.6                  # of the lists of a row that has a listable word hold it, at most: else such a row never sees a useless list
STOP = set("the and you for are this that with not but can have has was from one two three all your our out how what why who when "
           "then than okay yes just very more most some any use used let get set new old good too also its into only same other "
           "each here there well like".split())
LATIN = re.compile(r"[A-Za-z][A-Za-z0-9'\-]{2,}")
HAN = "\u3400-\u9fff"


def letters(text):
    return re.sub(r"[\W_]", "", unicodedata.normalize("NFKC", text)).lower()


def bare_label(text):
    return text.strip("。，、？！ ")


def said(word, text):
    """Is `word` in `text`? A Latin word as a word of its own, without regard to case; Chinese as it stands."""
    if re.search(f"[{HAN}]", word):
        return word in text
    return re.search(r"(?<![A-Za-z0-9])" + re.escape(word) + r"(?![A-Za-z0-9])", text, re.I) is not None


# -- tokens ---------------------------------------------------------------------------------------

class Tokens:
    """Prompt tokens, begun as each engine begins a prompt."""

    def __init__(self, tokenizer):
        self.encode = lambda t: tokenizer.encode(t, add_special_tokens=False)

    def prompt(self, listed, text, style):
        if style == "whisper.cpp":
            return self.encode(f"{listed} {text}" if listed and text else listed or text)
        return [i for part in (listed, text) if part for i in self.encode(" " + part.strip())]

    def fit(self, listed, text, style):
        """(ids, the end of `text` that fits behind the list), as transcription.context_to_send cuts it."""
        ids = self.prompt(listed, text, style)
        if len(ids) <= MAX_TOKENS:
            return ids, text
        fits, too_long = 0, len(text)
        while too_long - fits > 1:
            middle = (fits + too_long) // 2
            if len(self.prompt(listed, text[-middle:], style)) <= MAX_TOKENS:
                fits = middle
            else:
                too_long = middle
        text = text[len(text) - fits:]
        return self.prompt(listed, text, style), text


# -- words and their sound ------------------------------------------------------------------------

class Words:
    """The less common words of a text, which of them could stand on a list, and which sound nearly alike."""

    def __init__(self, counts_file, lexicon, forbidden=(), kinds=None):
        """kinds: {dictionary word that a person would list: its class} (list_words.py); None: every one, as a rare noun."""
        from whisperwriter import homophone_candidates as hc
        self.hc, self.lexicon, self.forbidden = hc, lexicon, tuple(forbidden)
        count = {}
        with open(counts_file, encoding="utf-8") as f:
            for line in f:
                part = line.rstrip("\n").split("\t")
                if line[0] != "#" and len(part) >= 2 and re.fullmatch(f"[{HAN}]{{2,8}}", part[0]):
                    count[part[0]] = int(part[1])
        self.rank = {w: i for i, w in enumerate(sorted(count, key=lambda w: (-count[w], w)))}
        self.kinds, self.names, self.longest = dict.fromkeys(self.rank, "rare") if kinds is None else kinds, set(), 0
        self.alike, self.equal = collections.defaultdict(list), collections.defaultdict(set)
        for w, rank in self.rank.items():
            if rank >= COMMON and 2 <= len(w) <= 4 and self.kinds.get(w, "common") != "common" and self.allowed(w):
                for reading in lexicon.readings.get(w, ()):
                    self.equal[tuple(reading.syllables), tuple(reading.tones)].add(w)
                    for key in self._keys(reading.syllables):
                        self.alike[key].append(w)
        self.cache, self.listed, self.everyday = {}, {}, set()

    def learn(self, texts):
        """The word counts are an encyclopaedia's, where 「可是」 is rare. Chinese words in more than EVERYDAY different
        sentences of our own are no list words either; nobody puts them on a list. And the labels that are a name."""
        count = collections.Counter(w for t in set(texts) for w, _ in self.of(t))
        self.everyday = {w for w, n in count.items() if n > EVERYDAY and re.search(f"[{HAN}]", w)}
        self.names = {w for w in map(bare_label, set(texts)) if is_name(w) and w not in self.rank and self.allowed(w)}
        self.longest = max(map(len, self.names), default=0)
        self.cache, self.listed = {}, {}

    def allowed(self, word):
        return not any(f in word or word in f for f in self.forbidden)

    def _keys(self, syllables):
        key = self.hc.word_key(syllables)
        yield key
        for i in range(len(key)):
            initial, final = self.hc.split_syllable(syllables[i])
            for part in (("initial", initial), ("final", final)):
                if part[1]:
                    yield key[:i] + (part,) + key[i + 1:]

    def cut(self, text):
        """The dictionary's words of a text, the longest first at each place."""
        i = 0
        while i < len(text):
            k = next((k for k in range(min(8, len(text) - i), 1, -1) if text[i:i + k] in self.rank), 0)
            if k:
                yield text[i:i + k]
            i += k or 1

    def same(self, text, rng):
        """A listable word with the very sound, tones too, of a commoner word of `text`, or None."""
        found = sorted({(w, other) for w in set(self.cut(text)) for r in self.lexicon.readings.get(w, ())
                        for other in self.equal.get((tuple(r.syllables), tuple(r.tones)), ())
                        if self.rank[other] > self.rank[w] and other not in self.everyday and not said(other, text)})
        found = [other for _, other in found if self.sounds_said(other, text)]      # by its characters too, as everywhere else
        return rng.choice(found) if found else None

    def of(self, text):
        """[(word, weight)] of a text: Latin words and the dictionary's less common words."""
        if text not in self.cache:
            out = {w: 2 for w in LATIN.findall(text) if w.lower() not in STOP}
            for w in self.cut(text):
                if self.rank[w] >= COMMON:
                    out[w] = 1 + (self.rank[w] >= RARE) + (self.rank[w] >= 2 * RARE)
            self.cache[text] = [(w, n) for w, n in out.items() if self.allowed(w) and w not in self.everyday]
        return self.cache[text]

    def listable(self, text):
        """[(word, class)] of a text: those of its words that a person would put into a list, and the names in it. The classes
        are those of list_words.py, "Latin" and, for the names that are in no dictionary, "name"."""
        if text not in self.listed:
            out = {w: "Latin" for w in LATIN.findall(text) if w.lower() not in STOP and is_term(w)}
            out.update((w, self.kinds[w]) for w in self.cut(text) if w in self.kinds)
            out = {w: k for w, k in out.items() if self.allowed(w)}
            for i in range(len(text) if self.names else 0):
                name = next((text[i:i + k] for k in range(self.longest, 2, -1) if text[i:i + k] in self.names), None)
                if name and not any(name in other for other in out):
                    out[name] = "name"
            self.listed[text] = list(out.items())
        return self.listed[text]

    def _sound(self, word):
        return self.lexicon.span_readings(word)

    def sounds_said(self, word, text):
        """True when `word` sounds exactly (tone too) like characters of `text` that are written otherwise."""
        if not re.fullmatch(f"[{HAN}]+", word) or len(word) > 4:
            return False
        for reading in self._sound(word):
            want = list(zip(reading.syllables, reading.tones))
            for i in range(len(text) - len(word) + 1):
                if text[i:i + len(word)] != word and all(
                        any((r.syllables[0], r.tones[0]) == s for r in self.lexicon.char_readings(c))
                        for s, c in zip(want, text[i:i + len(word)])):
                    return True
        return False

    def near(self, word, text, rng):
        """A word that sounds nearly like `word` (of `text`), or None."""
        found = {w for r in self.lexicon.readings.get(word, ()) for key in self._keys(r.syllables) for w in self.alike[key]}
        found = sorted(w for w in found if w != word and len(w) == len(word) and w not in self.everyday and not said(w, text))
        rng.shuffle(found)
        return next((w for w in found[:20] if not self.sounds_said(w, text)), None)


# -- the draws ------------------------------------------------------------------------------------

def draw(rng, choices):
    return rng.choices([c for c, _ in choices], [w for _, w in choices])[0]


class Builder:
    def __init__(self, pool_rows, words, tokens, lectures, vocabulary, live, seed=0, judged=(), corpus=()):
        """pool_rows: the training mix. lectures: {lecture: {number: label text}} of the whole public split.
        judged: texts of the judging sets, which no prompt may hold. corpus: texts kept for judging, not even in parts."""
        self.words, self.tokens, self.lectures, self.vocabulary, self.live = words, tokens, lectures, vocabulary, live
        self.seed, self.judged = seed, {letters(t) for t in judged if len(letters(t)) >= JUDGED}
        self.judged_start = collections.defaultdict(list)
        for t in sorted(self.judged):
            self.judged_start[t[:JUDGED]].append(t)
        self.judged_runs = {n: {t[i:i + n] for t in map(letters, texts) for i in range(len(t) - n + 1)}
                            for n, texts in ((JUDGED_RUN, judged), (CORPUS_RUN, corpus)) if texts}
        single = [r for r in pool_rows if r["src"] in ("cv17", "cv25", "ntuml", "user") and r["text"].strip()]
        self.pool = {"cv": [r["text"] for r in single if r["src"] in ("cv17", "cv25")],
                     "ntuml": [r["text"] for r in single if r["src"] == "ntuml"]}
        self.pool["public"] = self.pool["cv"] + self.pool["ntuml"]
        self.words.learn(self.pool["public"])
        self.own = sorted({(self._time(r["audio"]), r["text"]) for r in single if r["src"] == "user"})
        self.own = [x for x in self.own if x[0] is not None]
        self.pool["user"] = [t for _, t in self.own] or self.pool["public"]
        self.holders = collections.defaultdict(set)
        for text in set(self.pool["public"]):
            for w, _ in self.words.of(text):
                self.holders[w].add(text)
        self.holders = {w: sorted(v) for w, v in self.holders.items() if len(v) > 1}
        self.names = sorted(self.lectures)
        rows, listable = collections.Counter(), collections.Counter()
        for r in pool_rows:
            if r["text"].strip():
                rows[self.voice(r)] += 1
                listable[self.voice(r)] += self.chance(r["text"])
        self.listable = {v: listable[v] / n for v, n in rows.items()}

    def shares(self, row, own):
        """(shares of none, list, text, both; the share of its lists that hold a said word) for a row whose listable words are `own`.
        Half the rows or more have no such word. Their lists cannot help, so the others get more lists and, up to HELP_MOST, lists
        that help. Over a voice the shares are those of KINDS and SAID_LISTS."""
        none, listed, text, both = KINDS["near" if self.group(row) in ("ntuml", "user") else "public"]
        lists, has = listed + both, self.listable.get(self.voice(row), 1)
        if not has or not row["text"].strip():
            return (none, listed, text, both), 0
        helps = min(HELP_MOST, max(SAID_LISTS, SAID_LISTS / has))
        mine = SAID_LISTS * lists / (has * helps)
        if mine > 0.9:
            raise SystemExit(f"too few rows of {self.voice(row)} have a listable word: {has:.3f}")
        now = mine if own else (lists - has * mine) / (1 - has) if has < 1 else lists
        return (none * (1 - now) / (1 - lists), listed * now / lists, text * (1 - now) / (1 - lists), both * now / lists), helps if own else 0

    @staticmethod
    def _time(audio):
        """Seconds of the user's recording, from its name (20261201-134502-123.wav); None for another name."""
        found = re.match(r"(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)(\d\d)-(\d{3})", os.path.basename(audio))
        if not found:
            return None
        import datetime
        y, mo, d, h, mi, s, ms = map(int, found.groups())
        return datetime.datetime(y, mo, d, h, mi, s).timestamp() + ms / 1000

    @staticmethod
    def group(row):
        src = row.get("joined_from") or row["src"]
        return "cv" if src in ("cv17", "cv25") else src

    @staticmethod
    def voice(row):
        """Rows that must not differ in how often a list helps: a source, its joined rows apart."""
        return row.get("joined_from") or row["src"], row["src"] == "joined"

    # texts ----------------------------------------------------------------------------------------
    def _passage(self, lecture, number, chars):
        """The clips that end with `number`, at least `chars` characters if there are; it stops before a judged sentence."""
        clips, parts, size = self.lectures.get(lecture, {}), [], 0
        while number in clips and size < chars and letters(clips[number]) not in self.judged:
            parts.append(clips[number])
            size += len(clips[number])
            number -= 1
        return "".join(join_parts([p for p in parts[::-1] if p.strip()], spaced=True))

    def real_text(self, row, chars):
        """The text that really came before the row, '' for none."""
        audio = row.get("first_audio", row["audio"])
        if self.group(row) == "ntuml":
            lecture, number = lecture_case.clip_of(audio)
            return self._passage(lecture, number - 1, chars)
        if self.group(row) == "user" and self._time(audio) is not None:
            parts, at = [], self._time(audio)
            i = bisect.bisect_left(self.own, (at,)) - 1
            while i >= 0 and at - self.own[i][0] <= NEAR_S and sum(map(len, parts)) < chars:
                parts.append(self.own[i][1])
                at, i = self.own[i][0], i - 1
            return "".join(join_parts(parts[::-1], spaced=True))
        return ""

    def _sentences(self, pool, chars, rng, keep_out):
        parts = []
        while sum(map(len, parts)) < chars:
            t = rng.choice(pool)
            if not (len(keep_out) >= 3 and keep_out in letters(t)) and self.words.allowed(t):
                parts.append(t)
        return parts

    def other_text(self, row, chars, rng):
        own, keep_out = self.group(row) == "user", letters(row["text"])
        for _ in range(20):
            u = rng.random()
            if u < (0.2 if own else 0.5) and self.names:
                lecture = rng.choice(self.names)
                text = self._passage(lecture, rng.choice(sorted(self.lectures[lecture])), chars)
                if self.group(row) == "ntuml" and lecture == lecture_case.clip_of(row.get("first_audio", row["audio"]))[0]:
                    continue
            else:
                pool = self.pool["user" if own and u < 0.8 else "public"]
                text = "".join(join_parts(self._sentences(pool, chars, rng, keep_out), spaced=True))
            text = text[-chars:]
            if len(text) >= min(chars, 8) and not (len(keep_out) >= 3 and keep_out in letters(text)):
                return text
        return ""

    def shared_text(self, row, chars, rng):
        """(text, word): other sentences, one of which has a rare word of the row; ('', None) when there is none."""
        keep_out = letters(row["text"])
        words = [(w, n) for w, n in self.words.of(row["text"]) if w in self.holders]
        if not words:
            return "", None
        word = draw(rng, words)
        others = [t for t in self.holders[word] if letters(t) != keep_out and keep_out not in letters(t) and self.words.allowed(t)]
        if not others:
            return "", None
        holder = rng.choice(others)
        parts = self._sentences(self.pool["public"], max(0, chars - len(holder)), rng, keep_out)
        parts.insert(rng.randint(0, len(parts)), holder)
        text = "".join(join_parts(parts, spaced=True))[-max(chars, len(holder)):]
        if not said(word, text):
            text = ("".join(join_parts([*parts, holder], spaced=True)))[-max(chars, len(holder)):]
        return text[-MAX_CHARS:], word

    def holds_judged(self, text):
        """A judged sentence can also lie across two clips or inside a longer one; so can a name, by chance."""
        plain = letters(text)
        return any(letters(w) in plain for w in self.words.forbidden) or any(plain.startswith(t, i) for i in range(len(plain) - JUDGED + 1) for t in self.judged_start.get(plain[i:i + JUDGED], ())) \
            or any(plain[i:i + n] in runs for n, runs in self.judged_runs.items() for i in range(len(plain) - n + 1))

    def text_for(self, row, rng, seconds):
        chars = rng.randint(*LONG_CHARS) if seconds < SHORT_S and rng.random() < LONG else \
            rng.randint(8, LONG_CHARS[0] if seconds < SHORT_S else MAX_CHARS)
        text = self.real_text(row, chars)[-chars:]
        while text and self.holds_judged(text):         # what came after it is still the real text
            text = text[max(1, len(text) // 8):]
        if len(text) >= 8 and rng.random() < REAL:
            return text, "real"
        if self.group(row) == "cv" and rng.random() < SHARED:
            text, word = self.shared_text(row, chars, rng)
            if word and not self.holds_judged(text):
                return text, "shared"
        for _ in range(20):
            text = self.other_text(row, chars, rng)
            if not self.holds_judged(text):
                return text, "other"
        return "", "other"

    def words_of_use(self, text, rng):
        """The listable words of a label for one use. A word that is the WHOLE label comes seldom, for the row itself and as a
        decoy alike: were only the first seldom, the road names on a list would be said six times less often than other words."""
        whole, may = rng.random() < WHOLE, {k: rng.random() < p for k, p in SELDOM.items()}
        words, bare = self.words.listable(text), bare_label(text)
        part = [(w, k) for w, k in words if w != bare]          # a label with another word never gives itself away
        return [(w, 1 if k in SELDOM else 3) for w, k in (part or (words if whole else ())) if may.get(k, True)]

    def chance(self, text):
        """The chance that words_of_use finds one."""
        words = self.words.listable(text)
        part = {k for w, k in words if w != bare_label(text)}
        none = 1.0
        for k in part or {k for w, k in words}:
            none *= 1 - SELDOM.get(k, 1)
        return (1 - none) * (1 if part else WHOLE)

    # lists ----------------------------------------------------------------------------------------
    def list_for(self, row, rng, own, helps):
        """([words], kind, [the ones that sound alike]). own: {listable word of the row: weight}; helps: the share of lists with one.
        Every decoy is drawn like a spoken word is: a row, then a word of it."""
        text, group, own = row["text"], self.group(row), dict(own)
        kind = "spoken" if own and rng.random() < helps else draw(rng, LISTS)
        if kind == "none" and rng.random() < (0.25 if group == "user" else 0.05):
            return list(self.live), "live", []
        picked = []
        if kind == "spoken":
            for _ in range(min(len(own), rng.choice((1, 1, 2, 3)))):
                picked.append(draw(rng, list(own.items())))
                own.pop(picked[-1])
        elif kind == "near":
            for w in rng.sample(some := sorted(w for w, _ in self.words.of(text)), len(some)):
                other = self.words.near(w, text, rng)
                if other and other not in picked:
                    picked.append(other)
                if len(picked) == 3:
                    break
        elif kind == "same":
            picked = [w for w in [self.words.same(text, rng)] if w]
        if not picked:
            kind = "none"
        near = picked[:] if kind in ("near", "same") else []
        size, seen = rng.randint(5, 60), {w.lower() for w in picked}
        same = self.pool.get(group, self.pool["public"])
        for _ in range(20 * size):
            if len(picked) >= size:
                break
            u, found = rng.random(), []
            if u < 0.10 and self.vocabulary:
                w = rng.choice(self.vocabulary)
            else:
                for _ in range(200):                            # most labels have none, and the tenth above is to stay a tenth
                    found = self.words_of_use(rng.choice(same if u < 0.55 else self.pool["public"]), rng)
                    if found:
                        break
                else:
                    continue
                w = draw(rng, found)
            if w.lower() in seen or said(w, text) or self.words.sounds_said(w, text):
                continue
            seen.add(w.lower())
            picked.append(w)
        first = picked[:3]
        while len(picked) > 5 and len(self.tokens.encode(", ".join(picked))) > LIST_TOKENS:
            picked.pop()
        rng.shuffle(picked)
        assert all(w in picked for w in first)
        return picked, kind, near

    # one use --------------------------------------------------------------------------------------
    def use(self, index, row, use, force=None):
        """The line of the side file for one use of one row. force: 'none' or 'some' (a development set)."""
        key = hashlib.md5(f"r81|{self.seed}|{index}|{use}|{row['audio']}".encode("utf-8")).hexdigest()
        rng = random.Random(int(key[:16], 16))
        joined = row["src"] == "joined"
        out = {"row": index, "use": use, "check": check_of(row),
               "ts": rng.random() < (TIMESTAMPS_JOINED if joined else TIMESTAMPS)}
        own = dict(self.words_of_use(row["text"], rng))
        shares, helps = self.shares(row, own)
        kinds = list(zip(("none", "list", "text", "both"), shares))
        kind = "none" if force == "none" else draw(rng, kinds[1:] if force else kinds)
        listed, text = [], ""
        if kind in ("list", "both"):
            listed, out["list_kind"], near = self.list_for(row, rng, own, helps)
            if near:
                out["near"] = near
        if kind in ("text", "both"):
            text, out["text_kind"] = self.text_for(row, rng, float(row["duration"]))
        style = rng.choice(("whisper.cpp", "faster-whisper"))
        ids, text = self.tokens.fit(", ".join(listed), text, style) if listed or text else ([], "")
        if not text:
            out.pop("text_kind", None)
        out["kind"] = "both" if listed and text else "list" if listed else "text" if text else "none"
        if listed:
            out.update(list=listed, said=[w for w in listed if said(w, row["text"])])
        if text:
            out["text"] = text
        if ids:
            out.update(style=style, ids=ids)
        return out


def check_of(row):
    """Ties a line to its row: a side file of another list is refused."""
    return hashlib.md5(f"{row['audio']}|{row['text']}".encode("utf-8")).hexdigest()[:12]


class RowPrompts:
    """The side file for the trainer: (row index, pass) -> (use time stamps, prompt ids)."""

    def __init__(self, path, rows):
        self.table, self.kinds, self.path = {}, collections.Counter(), path
        with open(path, encoding="utf-8") as f:
            for line in f:
                x = json.loads(line)
                if x["row"] >= len(rows) or x["check"] != check_of(rows[x["row"]]):
                    raise SystemExit(f"{path}: line for row {x['row']} was made for another list")
                if len(x.get("ids", ())) > MAX_TOKENS:
                    raise SystemExit(f"{path}: a prompt has more than {MAX_TOKENS} tokens")
                self.table[x["row"], x["use"]] = (bool(x["ts"]), tuple(x.get("ids", ())))
                self.kinds[x["kind"]] += 1
        self.uses = 1 + max((u for _, u in self.table), default=-1)
        if not self.uses or len(self.table) != self.uses * len(rows):
            raise SystemExit(f"{path}: {len(self.table)} lines for {len(rows)} rows")

    def get(self, row, epoch):
        return self.table[row, epoch % self.uses]


def read_lectures(manifest, tables, letters_too=True):
    """{lecture: {number: text}} of the public split, written as the labels are (spaces out, true capitals)."""
    out = collections.defaultdict(dict)
    for r in read_jsonl(manifest):
        clip = lecture_case.clip_of(r["audio"])
        out[clip[0]][clip[1]] = tables.write(clean_cjk_spacing(r["text"].strip()), clip, letters=letters_too)
    return dict(out)


def judged_texts(paths):
    """The texts of the judging sets; a list without any is a mistake, not a clean one."""
    out = []
    for path in paths:
        found = [r["text"] for r in read_jsonl(path) if r.get("text")]
        if not found:
            raise SystemExit(f"{path}: no texts")
        out += found
    return out


def names_kept_out(paths):
    """The names that judge the model, those of its lists that nobody says too."""
    out = set()
    for path in paths:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        out |= {*data["said"], *data["decoy"]}
    return sorted(out)


def make_builder(a, mix):
    from transformers import WhisperTokenizerFast
    from whisperwriter import homophone_candidates
    from train_lora_r32 import load_term_vocab
    words = Words(a.word_counts, homophone_candidates.load_cedict(a.cedict), names_kept_out(a.forbidden), read_kinds(a.list_words))
    vocabulary = load_term_vocab(a.hotwords_file, a.terms_file)
    with open(a.hotwords_file, encoding="utf-8") as f:
        live = [t.strip() for t in f.read().replace("\n", " ").split(",") if t.strip()]
    tables = lecture_case.Tables(a.by_sentence, a.table)
    return Builder(mix, words, Tokens(WhisperTokenizerFast.from_pretrained(a.base_model)),
                   read_lectures(a.lectures, tables), [w for w in vocabulary if words.allowed(w)], live, a.seed,
                   judged_texts(a.judged), judged_texts(a.corpus))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mix", required=True, help="the finished training list: the pool of words and sentences")
    ap.add_argument("--rows", help="the list to write prompts for (default: --mix); a row's `prompt`, none or some, is obeyed")
    ap.add_argument("--uses", type=int, default=2, help="passes over the data, rounded up")
    ap.add_argument("--lectures", required=True, help="manifest of NTUML2021's whole training split")
    ap.add_argument("--by-sentence", required=True)
    ap.add_argument("--table", required=True)
    ap.add_argument("--judged", required=True, nargs="+", help="manifests of the judging sets: none of their sentences may be in a text")
    ap.add_argument("--corpus", nargs="*", default=[], help=f"texts of a corpus kept for judging: no {CORPUS_RUN} letters of it in a row")
    ap.add_argument("--forbidden", nargs="*", default=[], help="JSON with `said` and `decoy`: names that judge the model")
    ap.add_argument("--word-counts", required=True, help="TSV: word, count, commonest first or not")
    ap.add_argument("--list-words", required=True, help="the dictionary words that a person would list (list_words.py)")
    ap.add_argument("--cedict", required=True)
    ap.add_argument("--hotwords-file", required=True)
    ap.add_argument("--terms-file", required=True)
    ap.add_argument("--base-model", default="openai/whisper-large-v3-turbo")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    mix = read_jsonl(a.mix)
    rows = read_jsonl(a.rows) if a.rows else mix
    builder, counts = make_builder(a, mix), collections.Counter()
    fd = os.open(a.out + ".part", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        for use in range(a.uses):
            for i, row in enumerate(rows):
                x = builder.use(i, row, use, row.get("prompt"))
                counts[x["kind"], x.get("list_kind"), x.get("text_kind")] += 1
                f.write(json.dumps(x, ensure_ascii=False) + "\n")
    os.replace(a.out + ".part", a.out)
    for k, n in sorted(counts.items(), key=str):
        print(n, *k)
    return 0


if __name__ == "__main__":
    sys.exit(main())
