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

A list has one of two forms: "terms", as the maintainer's real one, about 50 items, nearly all Latin; or "names", Chinese
names and rare nouns with a few Latin words. Only a name, a term or a noun that is rare in the encyclopaedia and in our own
sentences stands on a list; no Common Voice label has a Latin word, so there a "terms" list never helps, as in use.
Said words and decoys of one form are drawn from the same words. The length of a text does not depend on its kind. Every
use (row, pass) has its own draw, so the copies of one clip differ, and so does its time-stamp mode. All tokens are
the tokenizer's own, as our engine's are since #294. Half of the prompts begin as whisper.cpp's do, without a space,
half as faster-whisper's. No text holds a judged sentence.

A line of the side file: {"row", "use", "check", "ts", "kind", "list", "list_kind", "list_form", "near", "said",
"text", "text_kind", "style", "ids"}. It holds the user's words: mode 600. `RowPrompts` reads it for the trainer. Prints counts only.
"""
import argparse
import bisect
import collections
import functools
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
from list_words import is_name, read_kinds, terms_in  # noqa: E402
from one_form import names_right, one_form  # noqa: E402

MAX_TOKENS = 223                  # of a prompt, both engines
MAX_CHARS = 200                   # of the text before (transcription.CONTEXT_MAX_CHARS)
LIST_TOKENS = 200                 # a longer list leaves the text no room worth having
#                none, list, text, both
KINDS = {"public": (0.50, 0.22, 0.16, 0.12), "near": (0.25, 0.15, 0.30, 0.30)}    # near: rows that can have a real text
# "mixed": some help and most do not. "helping": only a list with a said word, only a text that came before or shares one. "none": no such prompt.
# Useless prompts in half of the rows took the use of a list from r3.2: r3.1, the same training without any prompt, kept it (#292, 2026-12-24).
KEEP_PROMPTS = ("mixed", "helping", "none")
# "idle", for lists only: the helping ones and, by lot, IDLE of them more that hold no said word, in every voice alike: two of three lists help. Else a
# list always says "a word of me is spoken" (reader 5, #292). Few, for useless lists take the use of a list away. Where nobody speaks: IDLE_SILENT of them.
KEEP_LISTS = (*KEEP_PROMPTS, "idle")
IDLE, IDLE_SILENT = 0.5, 0.1
SAID_LISTS = 0.16           # of the lists of a voice hold a said word, at most: a voice whose rows seldom have a listable word has fewer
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
WHOLE = 0.02                     # of its uses a row that is a name and nothing else (「成功路」) finds it on a list; more would teach to copy the list
HELP_MOST = 0.6                  # of the lists of a row that has a listable word hold it, at most: else such a row never sees a useless list
LISTS_MOST = 0.75                # of the uses of such a row have a list, at most
OFTEN = 3                        # a noun in more of our own sentences is no rare one, whatever the encyclopaedia says: 「衛生紙」
SAID_NEVER_OVER = 0.33           # with fewer lists a larger share of them helps, but always a minority: else a list means "write me"
LISTED = ("name", "rare")      # classes of list_words.py that may stand on a list
_TAIL = "(?:[東西南北中新]?[一二三四五六七八九十]?(?:路|街|大道)|大橋|橋|車站|站|支線|線|港|山|寺|國小|國中|大學|交流道|隧道|工業區|公園)*"
NAME_TAIL, NAME_TAIL_UNIT = re.compile(_TAIL), re.compile("(?:[區里村鄉鎮市縣](?![區里村鄉鎮市縣立民]))?" + _TAIL)
GOES_ON = re.compile("人|語|文|數字|式|裔|族|法|化|學|院|區|市|縣|鄉|鎮|館|瓦|省|道|線|站|號|美術|博物")      # 「阿拉伯」 of 「阿拉伯數字」, 「人民團體」 of 「人民團體法」
PART_BEFORE = re.compile("(?:臺灣|台灣|國立|市立|縣立|公園)$")               # 「師範大學」 of 「國立臺灣師範大學」
BEFORE_NAME = set("在去到從往於是和與的了回過經向離為給讓被把對跟及或將由至住來自像叫名")
# Two forms of list. "terms" is the maintainer's real one: nearly all Latin, about 50 items. "names" is Chinese with a few Latin words.
TERMS = {"cv": 0.5, "nonspeech": 0.5, "ntuml": 0.6, "user": 0.6}      # of the lists that help nobody; one that helps has the form of its word
LATIN_SHARE = {"terms": 0.95, "names": 0.08}
SIZES = {"terms": (30, 60), "names": (5, 60)}
SAME_WORD = 5                    # a word is a decoy from so many labels at most
NEAR_OVER_MEAN = 1.2            # and one that sounds nearly like something said comes at most so much more often than the mean of them
COPY = 6                         # characters or Latin words in a row that a made text may not have in common with the label, but for the shared word
# Rows with a said Latin term that stand in the list once more (more_rows.py), each time with a list. Not all of these lists help:
# a row that always finds its word would teach to write the list.
AGAIN_HELPS = 0.33
SPEECH_OVER, SPEECH = 60, 0.75   # an unrelated text of more characters is continuous speech in this share; the others are sentences side by side
STOP = set("the and you for are this that with not but can have has was from one two three all your our out how what why who when "
           "then than okay yes just very more most some any use used let get set new old good too also its into only same other "
           "each here there well like".split())
LATIN = re.compile(r"[A-Za-z][A-Za-z0-9'\-]{2,}")
HAN = "\u3400-\u9fff"


def letters(text):
    return re.sub(r"[\W_]", "", unicodedata.normalize("NFKC", text)).lower()


def in_a_row(text, n=COPY):
    """Every n characters or Latin words of a text that stand in a row, marks left out."""
    u = re.findall(f"[A-Za-z0-9][A-Za-z0-9'\\-]*|[{HAN}]", text.lower())
    return {tuple(u[i:i + n]) for i in range(len(u) - n + 1)}


def copies(label, text, word=""):
    """Could the text be copied instead of listening? The shared word itself, 「烏日文心北屯線」, may stand in both."""
    return bool((in_a_row(label) & in_a_row(text)) - in_a_row(word))


def bare_label(text):
    return text.strip("。，、？！ ")


def said(word, text):
    """Is `word` in `text`? A Latin word as a word of its own, without regard to case; Chinese as it stands."""
    if re.search(f"[{HAN}]", word):
        return word in text
    return re.search(r"(?<![A-Za-z0-9])" + re.escape(word) + r"(?![A-Za-z0-9])", text, re.I) is not None


@functools.lru_cache(maxsize=1)
def _one_script():
    from opencc import OpenCC
    return OpenCC("t2s").convert


@functools.lru_cache(maxsize=200000)
def fold(text):
    """One spelling for the variants of a character: 台 and 臺, 老板 and 老闆. For comparing only."""
    return _one_script()(text)


def said_somehow(word, text):
    """Is `word` in `text`, perhaps in another spelling: 「台北市」 for 「臺北市」, "soft-max" for "softmax"? Such a word is no decoy:
    it would teach that the spelling of the list need not be followed."""
    if re.search(f"[{HAN}]", word):
        return fold(word) in fold(text)
    squeeze = [re.sub(r"[^a-z0-9]", "", w) for w in re.findall(r"[a-z0-9'\-]+", text.lower())]
    want = re.sub(r"[^a-z0-9]", "", word.lower())
    runs = {"".join(squeeze[i:j]) for i in range(len(squeeze)) for j in range(i + 1, min(i + 4, len(squeeze)) + 1)}
    return said(word, text) or bool({want, want + "s", want.removesuffix("s")} & runs)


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
        self.alike, self.equal = {}, {}
        self.cache, self.listed, self.everyday, self.often, self.spelling, self.near_taken = {}, {}, set(), set(), {}, {}

    def learn(self, texts):
        """From the public labels: which words are everyday ones in speech (an encyclopaedia seldom has 「毛巾」), which labels
        are a name, and the listable words that sound alike. A decoy is a word of these labels: an obscure word of the
        dictionary is none, for nobody lists it."""
        texts = sorted(set(texts))
        count = collections.Counter(w for t in texts for w, _ in self.of(t))
        self.everyday = {w for w, n in count.items() if n > EVERYDAY and re.search(f"[{HAN}]", w)}
        self.often = {w for w, n in count.items() if n > OFTEN}
        self.names = {w for w in map(bare_label, texts) if is_name(w) and w not in self.rank and self.allowed(w)}
        self.longest = max(map(len, self.names), default=0)
        self.cache, self.listed, self.spelling = {}, {}, {}
        # one spelling for a Latin word, that of most labels, else the one with capitals: in two spellings the list would tell which one is spoken
        forms = collections.Counter(w for t in texts for w, k in self.listable(t) if k == "Latin")
        self.spelling, self.listed = {w.lower(): w for w, _ in sorted(forms.items(), key=lambda x: (x[1], sum(map(str.isupper, x[0])), x[0]))}, {}
        self.alike, self.equal = collections.defaultdict(list), collections.defaultdict(set)
        for w in sorted({w for t in texts for w, k in self.listable(t) if k != "Latin" and w in self.rank and len(w) <= 4}):
            for reading in self.lexicon.readings.get(w, ()):
                self.equal[tuple(reading.syllables), tuple(reading.tones)].add(w)
                for key in self._keys(reading.syllables):
                    self.alike[key].append(w)
        self.near_taken = self._even(collections.Counter(f for t in texts for w, _ in self.of(t) if (f := tuple(self._fit(w, t)))))

    @staticmethod
    def _even(groups):
        """{word: the chance that it is taken when its turn comes}, so that none is drawn much more often than the mean of them: 「中東」 sounds like
        many words of ours. groups: {the words that fit in one place: how many such places}. In a place the words come in random order and the
        first that is taken is the one: word i with the chance of the integral over s from 0 to 1 of p_i times the product of (1 - p_j s) of the others."""
        taken = {w: 1.0 for g in groups for w in g}
        for _ in range(40):
            often = collections.Counter()
            for g, n in groups.items():
                for s, weight in ((.0694, .1739), (.33, .3261), (.67, .3261), (.9306, .1739)):         # Gauss, four points
                    rest = 1.0
                    for w in g:
                        rest *= 1 - taken[w] * s
                    for w in g:
                        often[w] += n * weight * taken[w] * rest / (1 - taken[w] * s)
            most = NEAR_OVER_MEAN * sum(often.values()) / max(1, len(often))
            taken = {w: min(1.0, p * most / often[w]) for w, p in taken.items()}
        return taken

    def _alike(self, word):
        found = {w for r in self.lexicon.readings.get(word, ()) for key in self._keys(r.syllables) for w in self.alike.get(key, ())}
        return sorted(w for w in found if w != word and len(w) == len(word))

    def allowed(self, word):
        return not any(f in word or word in f for f in self.forbidden)

    def _keys(self, syllables):
        """The word's syllables, and each way to leave out one beginning or one end: two words that share a key differ in one part
        at most, 重點 and 終點. 梅子 and 孟子 differ in two."""
        key = tuple(self.hc.split_syllable(s) for s in syllables)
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
                        if self.rank[other] > self.rank[w] and not said_somehow(other, text)})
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
        """[(word, "Latin", "name" or "rare")] of a text: those of its words that a person would write into a list. A name is
        taken whole, 「長安西路」 and not 「長安」, and what is a piece of something else is none: 「和政」 of 「和政府」."""
        if text not in self.listed:
            # a term is taken whole, "learning rate" and not "learning"
            out = {w: "Latin" for m in lecture_case.PHRASE.finditer(text) for w in terms_in(m[0])
                   if (" " in w or LATIN.fullmatch(w) and w.lower() not in STOP) and self.spelling.get(w.lower(), w) == w}
            i = free = 0                                        # free: where the last word that was cut ends
            while i < len(text):
                most = min(max(8, self.longest), len(text) - i)
                end = next((i + k for k in range(most, 1, -1) if text[i:i + k] in self.names or text[i:i + k] in self.rank), 0)
                if not end:
                    i += 1
                    continue
                kind = "name" if text[i:end] in self.names else self.kinds.get(text[i:end])
                if kind == "name":
                    end = (NAME_TAIL if text[end - 1] in "區里村鄉鎮市縣" else NAME_TAIL_UNIT).match(text, end).end()
                word = text[i:end]
                if kind in LISTED and not (kind == "rare" and (word in self.often or word in self.everyday)) and len(word) <= 10 and self.allowed(word) \
                        and not self._goes_on(text, i, end) and not GOES_ON.match(text, end) and not PART_BEFORE.search(text[:i]) \
                        and not (kind == "name" and len(word) == 2 and self._begins_before(text, i, free)):
                    out[word] = kind
                i = free = end
            self.listed[text] = [(w, k) for w, k in out.items() if self.allowed(w)]
        return self.listed[text]

    def _goes_on(self, text, start, end):
        """Does a word of the dictionary begin inside text[start:end] and end behind it? 「新北」 in 「新北投」: 「北投」."""
        return any(text[i:j] in self.rank for i in range(start + 1, end) for j in range(end + 1, min(i + 8, len(text)) + 1))

    @staticmethod
    def _begins_before(text, start, free):
        """Is there a character before a short name that no word took and that is none of the usual ones? 「伯」 of 「伯克萊」."""
        return start > free and re.match(f"[{HAN}]", text[start - 1]) is not None and text[start - 1] not in BEFORE_NAME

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
        found = self._fit(word, text)
        rng.shuffle(found)
        return next((w for w in found if rng.random() < self.near_taken.get(w, 1)), None)

    def _fit(self, word, text):
        return [w for w in self._alike(word) if not said_somehow(w, text) and not self.sounds_said(w, text)]


# -- the draws ------------------------------------------------------------------------------------

def draw(rng, choices):
    return rng.choices([c for c, _ in choices], [w for _, w in choices])[0]


class Builder:
    def __init__(self, pool_rows, words, tokens, lectures, vocabulary, live, seed=0, judged=(), corpus=(), had_terms=lambda row: True, fewer=1, form=one_form,
                 lists="mixed", texts="mixed"):
        """pool_rows: the training mix. lectures: {lecture: {number: label text}} of the whole public split.
        fewer: 1, or by what factor there are fewer lists in every source, and fewer texts where no real one exists.
        had_terms(row): may the user's own words (vocabulary, live) stand on a list of this row, as they did in r8?
        judged: texts of the judging sets, which no prompt may hold. corpus: texts kept for judging, not even in parts."""
        self.words, self.tokens, self.lectures, self.vocabulary, self.live, self.form = words, tokens, lectures, vocabulary, live, form
        self.seed, self.judged = seed, {letters(t) for t in judged if len(letters(t)) >= JUDGED}
        self.judged_start = collections.defaultdict(list)
        for t in sorted(self.judged):
            self.judged_start[t[:JUDGED]].append(t)
        self.judged_runs = {n: {t[i:i + n] for t in map(letters, texts) for i in range(len(t) - n + 1)}
                            for n, texts in ((JUDGED_RUN, judged), (CORPUS_RUN, corpus)) if texts}
        single = [r for r in pool_rows if r["src"] in ("cv17", "cv25", "ntuml", "user") and r["text"].strip() and not r.get("again")]
        self.pool = {"cv": [r["text"] for r in single if r["src"] in ("cv17", "cv25")],
                     "ntuml": [r["text"] for r in single if r["src"] == "ntuml"]}
        self.pool["public"] = self.pool["cv"] + self.pool["ntuml"]
        self.words.learn(self.pool["public"])
        self.own = sorted({(self._time(r["audio"]), r["text"]) for r in single if r["src"] == "user"})
        self.own = [x for x in self.own if x[0] is not None]
        self.pool["user"] = [t for _, t in self.own] or self.pool["public"]
        self.holders = collections.defaultdict(set)
        for text in set(self.pool["public"]):
            for w, _ in self.words.listable(text):
                self.holders[w].add(text)
        self.had_terms, self.fewer, self.lists, self.texts = had_terms, fewer, lists, texts
        assert lists in KEEP_LISTS and texts in KEEP_PROMPTS, (lists, texts)
        # the user's words that our public labels write in another way: on the lists of the user's own rows only
        spelled = collections.defaultdict(set)
        for u in (u for t in self.pool["public"] for u in LATIN.findall(t)):
            spelled[u.lower()].add(u)
        fits = lambda w: all(u in spelled.get(u.lower(), (u,)) for u in LATIN.findall(w))  # noqa: E731
        self.shared_vocabulary, self.shared_live = [w for w in vocabulary if fits(w)], [w for w in live if fits(w)]
        # what a decoy is drawn from: the words of a label, a label at a time; Latin ones also from the lectures' other clips
        sources = {"public": self.pool["public"] + [t for clips in lectures.values() for t in clips.values()],
                   "user": [t for _, t in self.own]}
        self.decoys = {(who, latin): self._decoys(texts, latin) for who, texts in sources.items() for latin in (True, False)}
        self.alone = [bare_label(t) for t in self.pool["public"] if self.words.listable(t) and not self._parts(t)]
        self.holders = {w: sorted(v) for w, v in self.holders.items() if len(v) > 1}
        self.names = sorted(self.lectures)
        rows, listable = collections.Counter(), collections.Counter()
        for r in pool_rows:
            if r["text"].strip():
                if r.get("again"):
                    continue
                rows[self.voice(r)] += 1
                listable[self.voice(r)] += self.chance(r["text"])
        self.listable = {v: listable[v] / n for v, n in rows.items()}

    def _decoys(self, texts, latin):
        """[[the words of a label]], and no word of more than SAME_WORD labels: else every other list has 「中華民國」 and "loss"."""
        out, seen = [], collections.Counter()
        for t in random.Random(self.seed).sample(texts, len(texts)):
            found = [w for w, k in self.words.listable(t) if (k == "Latin") == latin and w != bare_label(t) and seen[w.lower()] < SAME_WORD]
            seen.update({w.lower() for w in found})
            if found:
                out.append(found)
        return out

    def keeps_idle(self, row, key):
        """By lot, and by a lot of its own so that nothing else is drawn otherwise: does a list without a said word stay? Of a voice in whose
        lists the share h holds a said word, IDLE * h / (1 - h) of the others stay: IDLE of them for each one that helps."""
        if not row["text"].strip():
            stays = IDLE_SILENT
        else:
            near = self.group(row) in ("ntuml", "user")
            lists = sum(KINDS["near" if near else "public"][i] for i in (1, 3)) / self.fewer
            h = min(SAID_LISTS * self.fewer, SAID_NEVER_OVER, self.listable.get(self.voice(row), 1) * LISTS_MOST * HELP_MOST / lists)
            stays = IDLE * h / (1 - h)
        return random.Random(int(hashlib.md5(f"idle|{key}".encode("utf-8")).hexdigest()[:16], 16)).random() < stays

    def shares(self, row, own):
        """(shares of none, list, text, both; the share of its lists that hold a said word) for a row whose listable words are `own`.
        Most rows have no such word. Their lists cannot help, so the others get more lists, up to LISTS_MOST of their uses, and more
        lists that help, up to HELP_MOST. Over a voice the shares are those of KINDS, and SAID_LISTS or what its rows allow."""
        near = self.group(row) in ("ntuml", "user")
        none, listed, text, both = KINDS["near" if near else "public"]
        if self.fewer > 1:
            # fewer lists by one factor in every source: were they missing only where they cannot help, a list would say "a word of me is
            # said". And fewer texts where there is no real one.
            listed, text, both = listed / self.fewer, text + both * (1 - 1 / self.fewer), both / self.fewer
            if not near:
                text, both, listed = text / self.fewer, both / self.fewer, listed + both * (1 - 1 / self.fewer)
            none = 1 - listed - text - both
        lists, has = listed + both, self.listable.get(self.voice(row), 1)
        if not has or not row["text"].strip():
            return (none, listed, text, both), 0
        said_lists = min(SAID_LISTS * self.fewer, SAID_NEVER_OVER, has * LISTS_MOST * HELP_MOST / lists)
        helps = min(HELP_MOST, max(said_lists, said_lists / has))
        mine = said_lists * lists / (has * helps)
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
        """Rows for which the share of lists that help is counted: a source, its joined rows apart."""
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
        """Another subject. Long texts are mostly speech that goes on, passages of the lectures; short ones are one to three whole sentences."""
        own, keep_out = self.group(row) == "user", letters(row["text"])
        for _ in range(20):
            u = rng.random()
            if chars <= SPEECH_OVER:
                few = self._sentences(self.pool["user" if own and u < 0.8 else "public"], 1, rng, keep_out)
                for _ in range(rng.randint(0, 2)):
                    more = self._sentences(self.pool["public"], 1, rng, keep_out)
                    if len("".join(few + more)) <= SPEECH_OVER:
                        few += more
                text = "".join(join_parts(few, spaced=True))
                if len(text) <= MAX_CHARS:
                    return text
                continue
            if rng.random() < SPEECH and self.names:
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
        """(text, word): other sentences, one of which has a name, a term or a rare noun of the row; ('', None) when there is none."""
        keep_out = letters(row["text"])
        words = [w for w, _ in self.words.listable(row["text"]) if w in self.holders]
        if not words:
            return "", None
        word = rng.choice(words)
        others = [t for t in self.holders[word] if letters(t) != keep_out and keep_out not in letters(t) and self.words.allowed(t) and not copies(row["text"], t, word)]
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
        """(text, its kind, the word that a "shared" one shares with the row)."""
        chars = rng.randint(*LONG_CHARS) if seconds < SHORT_S and rng.random() < LONG else \
            rng.randint(8, LONG_CHARS[0] if seconds < SHORT_S else MAX_CHARS)
        text = self.real_text(row, chars)[-chars:]
        while text and self.holds_judged(text):         # what came after it is still the real text
            text = text[max(1, len(text) // 8):]
        if len(text) >= 8 and rng.random() < REAL:
            return text, "real", None
        if self.group(row) == "cv" and rng.random() < SHARED:
            text, word = self.shared_text(row, chars, rng)
            if word and not self.holds_judged(text) and not copies(row["text"], text, word):
                return text, "shared", word
        for _ in range(20):
            text = self.other_text(row, chars, rng)
            if not self.holds_judged(text) and not copies(row["text"], text):
                return text, "other", None
        return "", "other", None

    def _parts(self, text):
        """The listable words of a label that are not the whole label."""
        return [(w, k) for w, k in self.words.listable(text) if w != bare_label(text)]

    def words_of_use(self, text, rng):
        """The listable words of a label for one use. A label that has another word never gives itself away; one that is a name
        and nothing else does so seldom."""
        whole = rng.random() < WHOLE
        return self._parts(text) or (self.words.listable(text) if whole else [])

    def chance(self, text):
        """The chance that words_of_use finds one."""
        return 1 if self._parts(text) else WHOLE if self.words.listable(text) else 0

    # lists ----------------------------------------------------------------------------------------
    def decoy(self, form, group, own_terms, rng):
        """A word for a list of this form, drawn like a spoken word is: a label, then a word of it."""
        latin = rng.random() < LATIN_SHARE[form]
        if latin and own_terms and rng.random() < 0.5:
            return rng.choice(self.vocabulary if group == "user" else self.shared_vocabulary)
        who = "user" if group == "user" and self.decoys["user", latin] and rng.random() < 0.5 else "public"
        labels = self.decoys[who, latin]
        if not latin and rng.random() < WHOLE * len(self.alone) / max(1, WHOLE * len(self.alone) + len(self.decoys["public", False])):
            return rng.choice(self.alone)                       # a whole label is as seldom a decoy as it is a said word
        return rng.choice(rng.choice(labels)) if labels else None

    def list_for(self, row, rng, own, helps):
        """([words], kind, [the ones that sound alike], form). own: [(listable word of the row, class)]; helps: the share of lists
        with one. The said words of a list are of the kind that its form has: Latin in "terms", Chinese in "names"."""
        text, group = row["text"], self.group(row)
        live = self.live if group == "user" else self.shared_live
        own_terms = bool(self.vocabulary if group == "user" else self.shared_vocabulary) and self.had_terms(row)
        kind = "spoken" if own and rng.random() < helps else draw(rng, LISTS)
        picked, form = [], "terms" if rng.random() < TERMS["cv" if group == "cv" else "nonspeech" if not text.strip() else group] else "names"
        if kind == "none" and form == "terms" and own_terms and live and rng.random() < (0.4 if group == "user" else 0.1) \
                and not any(said(w, text) and w not in text for w in live):      # a label that writes it otherwise
            return list(live), "live", [], form
        if kind == "spoken":
            first = rng.choice(own)
            form = "terms" if first[1] == "Latin" else "names"
            others = [w for w, k in own if (k == "Latin") == (form == "terms") and w != first[0]]
            picked = [first[0], *rng.sample(others, min(len(others), rng.choice((0, 0, 1, 2))))]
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
        if kind in ("near", "same"):
            picked = [self.form(w) for w in picked]
        near = picked[:] if kind in ("near", "same") else []
        form = "names" if near else form                        # these words are Chinese
        size, seen = rng.randint(*SIZES[form]), {w.lower() for w in picked}
        for _ in range(20 * size):
            if len(picked) >= size:
                break
            w = self.decoy(form, group, own_terms, rng)
            w = w and self.form(w)
            w = w and self.words.spelling.get(w.lower(), w)
            if not w or w.lower() in seen or said_somehow(w, text) or self.words.sounds_said(w, text):
                continue
            seen.add(w.lower())
            picked.append(w)
        first = picked[:3]
        while len(picked) > 5 and len(self.tokens.encode(", ".join(picked))) > LIST_TOKENS:
            picked.pop()
        rng.shuffle(picked)
        assert all(w in picked for w in first)
        return picked, kind, near, form

    # one use --------------------------------------------------------------------------------------
    def use(self, index, row, use, force=None):
        """The line of the side file for one use of one row. force: 'none' or 'some' (a development set)."""
        key = hashlib.md5(f"r81|{self.seed}|{index}|{use}|{row['audio']}".encode("utf-8")).hexdigest()
        rng = random.Random(int(key[:16], 16))
        joined = row["src"] == "joined"
        out = {"row": index, "use": use, "check": check_of(row),
               "ts": rng.random() < (TIMESTAMPS_JOINED if joined else TIMESTAMPS)}
        own = self.words_of_use(row["text"], rng)
        shares, helps = self.shares(row, own)
        if row.get("again"):
            own, shares, helps = [x for x in own if x[1] == "Latin"], (0, 0.5, 0, 0.5), AGAIN_HELPS
            assert own, "a row that stands there again has no Latin term"
        kinds = list(zip(("none", "list", "text", "both"), shares))
        kind = "none" if force == "none" else draw(rng, kinds[1:] if force else kinds)
        listed, text = [], ""
        if kind in ("list", "both"):
            listed, out["list_kind"], near, out["list_form"] = self.list_for(row, rng, own, helps)
            if near:
                out["near"] = near
        if kind in ("text", "both"):
            text, out["text_kind"], word = self.text_for(row, rng, float(row["duration"]))
            shown = self.form(text)                            # as the program would send it
            text = shown if word is None or said(word, shown) else text
        # the same draw as for a mixed list, and only what it leaves is taken out: so two variants differ in that alone
        useless = not any(said(w, row["text"]) for w in listed)
        if self.lists == "none" or useless and (self.lists == "helping" or self.lists == "idle" and not (listed and self.keeps_idle(row, key))):
            listed = []
            for name in ("list_kind", "list_form", "near"):
                out.pop(name, None)
        if self.texts == "none" or self.texts == "helping" and out.get("text_kind") == "other":
            text = ""
        style = rng.choice(("whisper.cpp", "faster-whisper"))
        ids, text = self.tokens.fit(", ".join(listed), text, style) if listed or text else ([], "")
        if not text:
            out.pop("text_kind", None)
        elif out["text_kind"] == "shared" and not said(word, text):
            out["text_kind"], whole = "other", text             # the list took the room, and the word went with the old end
            while copies(row["text"], text):                    # half of a long word may still stand there
                text = text[1:]
            if self.texts == "helping":                         # and then it helps nobody
                text = ""
                out.pop("text_kind")
            if text != whole:
                ids, text = self.tokens.fit(", ".join(listed), text, style)
        assert out.get("text_kind") != "shared" or said(word, text) and said(word, row["text"])
        out["kind"] = "both" if listed and text else "list" if listed else "text" if text else "none"
        if listed:
            out.update(list=listed, said=[w for w in listed if said(w, row["text"])])
        if text:
            out["text"] = text
            if out["text_kind"] == "shared":
                out["shared"] = word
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
        text = tables.write(clean_cjk_spacing(r["text"].strip()), clip, letters=letters_too)
        out[clip[0]][clip[1]] = text if tables is AsTheyAre else names_right(text)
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


def make_words(a):
    from whisperwriter import homophone_candidates
    return Words(a.word_counts, homophone_candidates.load_cedict(a.cedict), names_kept_out(a.forbidden), read_kinds(a.list_words))


class AsTheyAre:
    """For a list whose labels were not repaired (the probes of #292): were only the prompts written 臺 or "BERT", then a listed
    「台北」 or "bert" would say by its spelling that it is spoken."""

    @staticmethod
    def write(text, clip=None, letters=True):
        return text


def make_builder(a, mix):
    from transformers import WhisperTokenizerFast
    from train_lora_r32 import load_term_vocab, prompt_kind
    words = make_words(a)
    vocabulary = load_term_vocab(a.hotwords_file, a.terms_file)
    with open(a.hotwords_file, encoding="utf-8") as f:
        live = [t.strip() for t in f.read().replace("\n", " ").split(",") if t.strip()]
    tables, form = (AsTheyAre, AsTheyAre.write) if a.labels_as_they_are else (lecture_case.Tables(a.by_sentence, a.table), one_form)
    return Builder(mix, words, Tokens(WhisperTokenizerFast.from_pretrained(a.base_model)),
                   read_lectures(a.lectures, tables), [w for w in vocabulary if words.allowed(w)], live, a.seed,
                   judged_texts(a.judged), judged_texts(a.corpus),
                   # r8's own rule for its lists: the user's words stand in no row where they did not stand before
                   lambda row: prompt_kind(row.get("first_audio", row["audio"]), 0.5, 0) == "terms", a.fewer_lists, form, a.lists, a.texts)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mix", required=True, help="the finished training list: the pool of words and sentences")
    ap.add_argument("--rows", help="the list to write prompts for (default: --mix); a row's `prompt`, none or some, is obeyed")
    ap.add_argument("--uses", type=int, default=2, help="passes over the data, rounded up")
    ap.add_argument("--lectures", required=True, help="manifest of NTUML2021's whole training split")
    ap.add_argument("--by-sentence")
    ap.add_argument("--table")
    ap.add_argument("--labels-as-they-are", action="store_true", help="the list has the old labels: no capitals and no one form in the prompts either")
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
    ap.add_argument("--fewer-lists", type=float, default=1, help="by what factor; 1: the shares of KINDS")
    ap.add_argument("--lists", choices=KEEP_LISTS, default="mixed", help="which of the lists drawn stay")
    ap.add_argument("--texts", choices=KEEP_PROMPTS, default="mixed", help="which of the texts before stay")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.labels_as_they_are == bool(a.by_sentence or a.table) or bool(a.by_sentence) != bool(a.table):
        ap.error("give --by-sentence and --table, or --labels-as-they-are")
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
