#!/usr/bin/env python3
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""Why the candidate list does not offer a word (#543), asked of the program's own engine.

    why_not_offered.py WRONG RIGHT [SENTENCE]   WRONG was written, RIGHT was meant; SENTENCE holds WRONG once.
                                                Without a sentence the model sees the bare word.
    why_not_offered.py --sweep                  every pair of sounds, both ways: how often the right word is offered
    why_not_offered.py ... --model FILE         the language model, when it is not in this checkout
                                                (tools/fetch_candidate_model.py brings it)
    why_not_offered.py ... --mine               with your own dictionary, corrections and settings. Without it nothing
                                                of yours is read: the answer is that of a new installation.
Answers: the row and the page; or each reason, all of them: not in the word list, the sounds are not exchanged (which
part of which syllable), hidden by a limit (its value, and the value that the word would need).
Exit status: 0 offered, or the sweep is good; 1 not offered; 2 the sweep is VOID, or it could not be asked.

The sweep. Common words of two characters, drawn by --seed. One syllable is written with the other sound: the most
common character with that sound and no other, with the same tone if there is one. `no word`: the result is no word. `a word`: the most
common word with that sound. No sentence, so the figures are for the bare word. The control exchanges nothing but the
character; when the right word is offered in fewer than CONTROL_LEAST of its cases, the whole run is VOID.
**The order of the pairs is that of real errors** (`COUNTED`), not that of the sweep: a pair that is seldom offered matters
only when somebody makes the error.
"""
import argparse
import collections
import contextlib
import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'src'))

from whispernib import close_sounds as cs  # noqa: E402
from whispernib import homophone_candidates as hc  # noqa: E402
from whispernib import word_sources  # noqa: E402
from whispernib.dictionary_federation import FIRST_PAGE  # noqa: E402

# Runs in which one syllable differs in one part, by (part, meant, written): written by r7.1, by r8.1, and how many of them
# chance would give. tools/sound_exchanges.py on public Taiwanese speech, 72,646 syllables, 2026-12-26. What is not
# here was not counted.
COUNTED = {
    ('initial', 's', 'c'): (8, 5, 0.6), ('initial', 'c', 's'): (6, 5, 0.5),
    ('initial', 'q', 'x'): (5, 6, 0.2), ('initial', 'x', 'q'): (4, 2, 0.2),
    ('initial', 'l', 'r'): (5, 7, 0.1), ('initial', 'r', 'l'): (3, 5, 0.0),
    ('initial', 'j', 'q'): (5, 4, 0.4), ('initial', 'q', 'j'): (3, 2, 0.4),
    ('initial', 'z', 'c'): (1, 1, 0.4), ('initial', 'c', 'z'): (2, 1, 0.4),
    ('initial', 'b', 'p'): (2, 1, 0.0), ('initial', 'p', 'b'): (1, 2, 0.1),
    ('initial', 'd', 't'): (1, 1, 0.1), ('initial', 't', 'd'): (1, 1, 0.1),
    ('initial', 'g', 'k'): (2, 2, 0.1), ('initial', 'k', 'g'): (0, 0, 0.0),
    ('initial', 'l', 'n'): (3, 5, 0.2), ('initial', 'n', 'l'): (4, 2, 0.1),
    ('initial', 'j', 'x'): (5, 5, 0.8), ('initial', 'x', 'j'): (1, 2, 0.6),
    ('initial', 's', 'z'): (1, 3, 1.5), ('initial', 'z', 's'): (3, 1, 1.4),
    ('initial', 'f', 'h'): (0, 0, 0.0), ('initial', 'h', 'f'): (2, 1, 0.1),
    ('initial', 'h', 'k'): (0, 2, 0.1), ('initial', 'k', 'h'): (2, 1, 0.1),
    ('initial', 'b', 'm'): (0, 0, 0.0), ('initial', 'm', 'b'): (0, 0, 0.0),
    ('initial', 'm', 'n'): (2, 1, 0.1), ('initial', 'n', 'm'): (1, 1, 0.1),
    ('initial', '', 'l'): (4, 8, 0.5), ('initial', 'l', ''): (5, 4, 0.5),
    ('rime', 'an', 'en'): (8, 8, 0.9), ('rime', 'en', 'an'): (5, 6, 0.8),
    ('rime', 'ong', 'ou'): (5, 7, 0.1), ('rime', 'ou', 'ong'): (5, 4, 0.1),
    ('rime', 'an', 'ang'): (1, 1, 0.3), ('rime', 'ang', 'an'): (1, 4, 0.2),
    ('rime', 'en', 'ong'): (1, 1, 0.2), ('rime', 'ong', 'en'): (4, 2, 0.3),
    ('rime', 'ai', 'ei'): (0, 0, 0.0), ('rime', 'ei', 'ai'): (1, 1, 0.0),
    ('rime', 'o', 'ou'): (0, 0, 0.0), ('rime', 'ou', 'o'): (0, 0, 0.0),
    ('rime', 'e', 'o'): (0, 0, 0.0), ('rime', 'o', 'e'): (0, 0, 0.0),
    ('rime', '', 'en'): (4, 6, 1.2), ('rime', 'en', ''): (3, 5, 1.3),
    ('rime', '', 'o'): (5, 3, 0.2), ('rime', 'o', ''): (2, 3, 0.2),
    ('rime', 'an', 'eh'): (2, 3, 0.2), ('rime', 'eh', 'an'): (3, 2, 0.2),
    ('medial', 'i', 'v'): (4, 5, 0.6), ('medial', 'v', 'i'): (3, 2, 0.7),
}
CONTROL = 'control', 'same', 'same'
CONTROL_LEAST = 0.8
AMONG = 12000               # the sweep draws from so many of the most common words

ZHUYIN = {
    'initial': dict(b='ㄅ', p='ㄆ', m='ㄇ', f='ㄈ', d='ㄉ', t='ㄊ', n='ㄋ', l='ㄌ', g='ㄍ', k='ㄎ', h='ㄏ', j='ㄐ', q='ㄑ', x='ㄒ',
                    z='ㄓㄗ', c='ㄔㄘ', s='ㄕㄙ', r='ㄖ'),
    'medial': dict(i='ㄧ', u='ㄨ', v='ㄩ'),
    'rime': dict(a='ㄚ', o='ㄛ', e='ㄜ', eh='ㄝ', ai='ㄞ', ei='ㄟ', ao='ㄠ', ou='ㄡ', an='ㄢ', en='ㄣㄥ', ang='ㄤ', ong='ㄨㄥ',
                 er='ㄦ')}

# Each of them can keep a word out of the list: module constants of homophone_candidates, which are read at each list
LIMITS = 'MAX_CANDIDATES', 'MAX_CLOSE', 'LAST_ROWS', 'MOST_ROWS'
LIFTED = 1_000_000

Reason = collections.namedtuple('Reason', 'kind text')
# kind: 'offered', or why not: 'length', 'blocked', 'not a word', 'not offered', 'no sound', 'sounds', 'only for no word', 'limit',
# 'unknown'


def sound(part, letters):
    return ZHUYIN[part].get(letters, letters) or f'no {part}'


def place(rank):
    """Where the row with this rank is, for a person."""
    if rank == hc.CLOSE_RANK:
        return 'row 0, on each page'
    return f'row {rank}: page {(rank - 1) // FIRST_PAGE + 1}, key {(rank - 1) % FIRST_PAGE + 1}'


def ask(engine, text, start, end, right, limits=None):
    """The Suggestion that puts `right` there, or None; `limits`: {name of LIMITS: another value}."""
    with contextlib.ExitStack() as after:
        for name, value in (limits or {}).items():
            after.callback(setattr, hc, name, getattr(hc, name))
            setattr(hc, name, value)
        rows = engine.suggest(text, start, end, limit=hc.MOST_ROWS)
    want = text[:start] + right + text[end:]
    return next((s for s in rows if text[:s.start] + s.text + text[s.end:] == want), None)


def _needed(asked, name, others):
    """The least value of the limit `name` with which the word is there; `others`: the other changed limits."""
    low, high = getattr(hc, name), LIFTED
    while high - low > 1:
        middle = (low + high) // 2
        if asked({**others, name: middle}):
            high = middle
        else:
            low = middle
    return high


def hidden(engine, text, start, end, right):
    """The Reasons 'limit' for a word that was found and is not in the list. [] when no limit hides it."""
    def asked(limits):
        return ask(engine, text, start, end, right, limits)

    def reason(name, others, more):
        now = asked({**others, name: LIFTED})
        return Reason('limit', f'hidden by {name} = {getattr(hc, name)}: it needs {_needed(asked, name, others)}{more} '
                               f'(its gain in this sentence: {now.score:+.1f} nats)')
    alone = [name for name in LIMITS if asked({name: LIFTED})]
    if alone:
        return [reason(name, {}, ', and that alone is enough' if len(alone) > 1 else '') for name in alone]
    every = dict.fromkeys(LIMITS, LIFTED)
    if not asked(every):
        return []
    out = []
    for name in LIMITS:
        others = {n: v for n, v in every.items() if n != name}
        if not asked(others):
            out.append(reason(name, others, ' when the other limits are lifted'))
    return out or [Reason('limit', f'hidden by several limits together: {", ".join(LIMITS)}')]


def exchanged(engine, wrong, right):
    """None when the engine leads from the sound of `wrong` to that of `right`, else the Reason."""
    lexicon = engine.lexicon
    written, meant = ({hc.word_key(r.syllables) for r in lexicon.span_readings(w)} for w in (wrong, right))
    for word, keys in ((wrong, written), (right, meant)):
        if not keys:
            return Reason('no sound', f'the sound of 「{word}」 is not known')
    if len(wrong) != len(right):
        if any(c.text == right for c in hc.span_candidates(lexicon, wrong, 0, len(wrong))):
            return None
        return Reason('sounds', 'another number of characters, and it is not two syllables run together into one')
    always, no_word = engine.always | engine.close, engine._no_word(wrong)
    ways = []
    for a in sorted(written):
        for b in sorted(meant):
            differ = [(at, (part, y, x)) for at, pair in enumerate(zip(a, b), 1)
                      for part, x, y in zip(cs.PARTS, *map(cs.parts, pair)) if x != y]
            one = differ[0][1] if len(differ) == 1 else None
            if not differ or one in always or (one in engine.narrow and no_word):
                return None
            ways.append((len(differ), one not in engine.narrow, differ))
    _, unknown, differ = min(ways)
    said = '; '.join(f'syllable {at}, {part}: {sound(part, x)} is written, {sound(part, y)} was meant'
                     for at, (part, y, x) in differ)
    if len(differ) > 1:
        return Reason('sounds', f'the sounds differ in {len(differ)} parts, and only one is ever exchanged: {said}')
    if unknown:
        return Reason('sounds', f'these sounds are not exchanged: {said}')
    return Reason('only for no word', f'these sounds are exchanged only when the selected text is no word, and 「{wrong}」 is '
                                      f'one: {said}')


def reasons(engine, wrong, right, sentence=None):
    """[Reason]: one 'offered', or every reason why `right` is not in the list for `wrong`."""
    text = sentence or wrong
    if text.count(wrong) != 1 or wrong == right:
        raise ValueError('the sentence has to hold the wrong text once, and the two words have to differ')
    engine.ready()
    start = text.index(wrong)
    end = start + len(wrong)
    found = ask(engine, text, start, end, right)
    if found is not None:
        return [Reason('offered', f'{place(found.rank)} ({found.sound}, {found.score:+.1f} nats)')]
    lexicon, out = engine.lexicon, []
    if hc.snap_span(text, start, end) != (start, end) or len(wrong) > hc.Lexicon.MAX_LENGTH:
        out.append(Reason('length', f'the list looks up 1 to {hc.Lexicon.MAX_LENGTH} characters, without marks at the ends'))
    if right.casefold() in engine._never:
        out.append(Reason('blocked', 'you have excluded this word (不收錄)'))
    if right not in lexicon:
        if right not in engine._federation:
            asked = ['the built-in word list (CC-CEDICT)', *getattr(lexicon, 'sources', ()),
                     *(s.name for s in engine._federation.sources if not s.idle and not s.corrections)]
            out.append(Reason('not a word', f'「{right}」 is in no source of words: {", ".join(asked)}'))
    elif not lexicon.is_offered(right):
        out.append(Reason('not offered', f'the built-in word list has 「{right}」 only as an obsolete form'))
    sounds = exchanged(engine, wrong, right)
    out += [sounds] if sounds is not None else []
    out += hidden(engine, text, start, end, right)
    return out or [Reason('unknown', 'no reason found: this tool does not know the case')]


# -- the sweep ------------------------------------------------------------------------------------

def exchanges():
    """Every (part, meant, written) of the table: what the engine knows, and what was counted."""
    return list(dict.fromkeys([*cs.ALWAYS, *cs.NARROW, *COUNTED]))


def order(exchange):
    """The pairs with more real errors first, both ways of a pair together, those that were not counted last."""
    part, a, b = exchange
    both = [COUNTED[e] for e in ((part, a, b), (part, b, a)) if e in COUNTED]
    errors = sum((x + y) / 2 - chance for x, y, chance in both)
    return not both, -errors, part, sorted((a, b)), -sum(COUNTED.get(exchange, (0,))[:2])


class Material:
    """Common words and characters of a dictionary, in an order drawn by `seed`. A word of another source is not drawn:
    nobody has counted how common it is. It is a word all the same."""

    def __init__(self, lexicon, seed):
        self.lexicon = lexicon

        def common(word):
            return -(lexicon.frequency(word) or 0.0), word
        words = sorted((w for w in lexicon.base.words() if len(w) < 3 and lexicon.is_offered(w)), key=common)
        self.common = [w for w in words if len(w) == 2][:AMONG]
        self.characters = collections.defaultdict(list)     # the most common first
        for w in words:
            if len(w) == 1 and self._has_one_sound(w):
                r = lexicon.readings_of(w)[0]
                self.characters[hc.word_key(r.syllables)[0]].append((w, r.tones[0]))
        self.drawn = self.common[:]
        random.Random(seed).shuffle(self.drawn)
        self.common = set(self.common)

    def _has_one_sound(self, word):
        """A second one can be the sound that was meant, and then nothing is exchanged: 末 is also read like 麼."""
        return len({hc.word_key(r.syllables) for r in self.lexicon.readings_of(word)}) == 1

    def _written(self, key, exchange):
        part, meant, written = exchange
        if exchange == CONTROL:
            return key
        have = dict(zip(cs.PARTS, cs.parts(key)))
        return cs.joined(**{**have, part: written}) if have[part] == meant else None

    def cases(self, exchange, a_word, most):
        """At most `most` (what is written, what was meant)."""
        out = []
        for right in self.drawn:
            readings = self.lexicon.readings_of(right)
            if len(out) == most:
                break
            if len(readings) != 1 or len(readings[0].syllables) != len(right):
                continue
            key = hc.word_key(readings[0].syllables)
            for at, one in enumerate(key):
                other = self._written(one, exchange)
                wrong = self._wrong(right, key, at, other, readings[0].tones[at], a_word) if other else None
                if wrong:
                    out.append((wrong, right))
                    break
        return out

    def _wrong(self, right, key, at, other, tone, a_word):
        if a_word:
            same = [w for w in self.lexicon.words_of(key[:at] + (other,) + key[at + 1:]) if w in self.common and w != right
                    and self._has_one_sound(w)]
            return min(same, key=lambda w: (-(self.lexicon.frequency(w) or 0.0), w), default=None)
        able = [x for x in self.characters.get(other, ()) if x[0] != right[at]]
        one = next((c for c, t in able if t == tone), able[0][0] if able else None)
        wrong = right[:at] + one + right[at + 1:] if one else None
        return None if wrong is None or wrong in self.lexicon else wrong


Share = collections.namedtuple('Share', 'cases offered first_page')


def sweep(engine, seed=1, most=100, which=None):
    """{exchange: (its Share when the written text is no word, when it is a word)}, the control first, then by `order`.
    `which`: these exchanges only."""
    engine.ready()
    material = Material(engine.lexicon, seed)

    def share(cases):
        found = [ask(engine, wrong, 0, len(wrong), right) for wrong, right in cases]
        ranks = [s.rank for s in found if s is not None]
        return Share(len(cases), len(ranks), sum(r <= FIRST_PAGE for r in ranks))
    return {e: tuple(share(material.cases(e, a_word, most)) for a_word in (False, True))
            for e in [CONTROL, *sorted(exchanges() if which is None else which, key=order)]}


def is_void(table):
    control = table[CONTROL][0]
    return control.offered < CONTROL_LEAST * max(1, control.cases)


def lines(table):
    """The table as text, a line for each exchange."""
    def share(s, n):
        return f'{100 * n / s.cases:4.0f} %' if s.cases else '     -'
    yield f'{"meant > written":16} {"exchanged":10} {"real errors":>17} | {"no word: offered":>16} {"page 1":>6} {"cases":>5} | ' \
          f'{"a word: offered":>15} {"page 1":>6} {"cases":>5}'
    for e, shares in table.items():
        part, meant, written = e
        name = 'CONTROL same' if e == CONTROL else f'{sound(part, meant)} > {sound(part, written)}'
        knows = '' if e == CONTROL else 'always' if e in cs.ALWAYS else 'no word' if e in cs.NARROW else 'no'
        counted = '' if e == CONTROL else '{} and {} ({})'.format(*COUNTED[e]) if e in COUNTED else 'not counted'
        a, b = shares
        yield f'{name:16} {knows:10} {counted:>17} | {share(a, a.offered):>16} {share(a, a.first_page):>6} {a.cases:5} | ' \
              f'{share(b, b.offered):>15} {share(b, b.first_page):>6} {b.cases:5}'
    yield 'exchanged: always; only when the selected text is no word; no. real errors: written by r7.1 and by r8.1 (by chance).'


# -- the engine --------------------------------------------------------------------------------------

def new_installation(model=None):
    """The engine as in a new installation: the files of the program and nothing of a person. SystemExit without a
    language model: the list then has another order and no exchanged sounds."""
    path = model or os.environ.get(hc.LM_ENV) or hc.model_path()
    if not os.path.exists(path):
        raise SystemExit(f'no language model at {path}: run tools/fetch_candidate_model.py, or give --model')
    return hc.CandidateEngine(lambda: hc.open_lexicon(hc.shipped_lexicon_path()), lambda: hc.load_ranker(path),
                              join=word_sources.with_sources)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('words', nargs='*', metavar='WRONG RIGHT [SENTENCE]')
    parser.add_argument('--sweep', action='store_true')
    parser.add_argument('--model')
    parser.add_argument('--mine', action='store_true')
    parser.add_argument('--seed', type=int, default=1)
    parser.add_argument('--cases', type=int, default=100, help='at most so many for each share (100)')
    a = parser.parse_args(argv)
    if a.sweep == bool(a.words) or (a.words and len(a.words) not in (2, 3)):
        parser.error('give WRONG RIGHT [SENTENCE], or --sweep')
    if a.mine and (a.model or a.sweep):
        parser.error('--mine goes with WRONG RIGHT only, and uses the model of your installation')
    engine = hc.default_engine() if a.mine else new_installation(a.model)
    if a.sweep:
        table = sweep(engine, a.seed, a.cases)
        for line in lines(table):
            print(line)
        if is_void(table):
            print(f'VOID: the control has to be offered in at least {CONTROL_LEAST:.0%} of its cases. Use no figure of this run.')
            return 2
        return 0
    try:
        found = reasons(engine, *a.words)
    except ValueError as error:
        parser.error(str(error))
    for reason in found:
        print(('offered: ' if reason.kind == 'offered' else 'not offered: ') + reason.text)
    return 0 if found[0].kind == 'offered' else 1


if __name__ == '__main__':
    sys.exit(main())
