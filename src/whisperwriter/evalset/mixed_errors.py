# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Mixed error rate (MER), per-script error breakdown, term-level metrics and paired bootstrap
intervals for Chinese-English code-switched speech (#176).

Pure stdlib apart from two lazy imports: ``numpy`` (the bootstrap) and ``opencc`` (the optional
Simplified-to-Traditional conversion). Every function takes plain strings or lists and does no
I/O except ``load_terms``, which reads the term files it is given.

Why a second metric next to CER (``metrics.cer`` and the scorers under ``tools/``): CER counts every
Chinese character AND every Latin letter as one unit, so a misheard ten-letter term costs up to ten
errors and a Chinese homophone costs one. MER counts a Chinese character as one unit and a run of
Latin letters and digits as one unit (a word), so both kinds of mistake cost about one.

Normalisation of the MER units (``mer_tokens``), in this order:

1. optional conversion (``to_traditional``: OpenCC ``s2twp``, as the existing scorers do). White space
   between two Han characters goes first (``join_han``): NTUML2021's references are written with a space
   between the characters, where OpenCC finds no word, so only the output got the other word and a right
   word counted as wrong (rates about 0.3 points too high there, until 2026-12-24);
2. NFKC (full-width Latin and digits become ASCII, compatibility forms are folded);
3. lower case (``Git`` and ``git`` are the same word);
4. a Han character (CJK Unified Ideographs, their extensions and the compatibility block) is one
   unit on its own;
5. a run of letters and digits that are not Han is one word; accents stay attached;
6. everything else (spaces, punctuation, symbols) ends a word and is dropped, with three joiners
   that do not end a word: an apostrophe between two letters (``don't`` is ``dont``), and a
   ``.`` or ``,`` between two digits (``3.5`` and ``1,000`` are one number each).

So spacing BETWEEN scripts is ignored (``用GitHub來`` and ``用 GitHub 來`` give the same units),
while spacing WITHIN English matters (``git hub`` is two words, ``github`` one), because MER is a
word-level metric. Symbols are dropped (``C++`` is ``c``), like the letters-and-digits keys of
``tools/streaming-c`` and ``tools/streaming-d``; ``metrics.normalise`` keeps them, which is one
reason MER is not CER with different units.

Alignment: a plain Levenshtein alignment over the units. Where several alignments have the same
cost the backtrace prefers a match or substitution over a deletion, and a deletion over an
insertion, so the split of the errors by script can depend on that rule but the total never does
(it is the Levenshtein distance, tested). Per script: a substitution or deletion belongs to the
script of the REFERENCE unit, an insertion to the script of the inserted unit. A script's error
rate is its errors over its reference units, so insertions can push it up; the two scripts' errors
always add up to the total.

Terms: a term is tokenised like any text and matched as a contiguous run of units. Alignment based:
a reference occurrence is a HIT when every one of its units is aligned to an identical hypothesis
unit and those hypothesis units follow each other (an inserted word inside the term breaks it).
Recall = hits / reference occurrences. Precision = hits / occurrences of the term in the hypothesis.
"""
import functools
import re
import unicodedata

# --- units ---------------------------------------------------------------------------------

# code point ranges, not a character class: a Han literal in the code is a translation finding
# (tests/test_i18n_coverage.py), and this is not text to translate
_HAN_RANGES = ((0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF), (0x20000, 0x3134F))
_HAN = '[' + ''.join(f'{chr(lo)}-{chr(hi)}' for lo, hi in _HAN_RANGES) + ']'
_HAN_SPACE = re.compile(rf'(?<={_HAN})\s+(?={_HAN})')
_APOSTROPHES = "'\u2019\u02bc"
_DIGIT_JOINERS = '.,'

ZH = 'zh'
EN = 'en'
SCRIPTS = (ZH, EN)


def is_han(ch: str) -> bool:
    """True for one Han (CJK ideograph) character."""
    if len(ch) != 1:
        return False
    cp = ord(ch)
    return any(lo <= cp <= hi for lo, hi in _HAN_RANGES)


def script_of(unit: str) -> str:
    """'zh' for a unit that starts with a Han character, else 'en' (a Latin word, a digit run or a
    single non-Han character of a character-level comparison)."""
    return ZH if is_han(unit[:1]) else EN


@functools.lru_cache(maxsize=4)
def _converter(config):
    from opencc import OpenCC
    return OpenCC(config).convert


def join_han(text: str) -> str:
    """``text`` without white space (full-width spaces, tabs and line ends too) between two Han characters.
    Every scorer calls this before a conversion: a word of spaced characters is not in OpenCC's dictionaries.
    A space beside a Latin word, a digit or a punctuation mark stays."""
    return _HAN_SPACE.sub('', text or '')


def to_traditional(text: str) -> str:
    """OpenCC ``s2twp``: the conversion the scorers apply before comparing (optional here)."""
    return _converter('s2twp')(join_han(text))


def _is_word_char(ch, in_word):
    """A letter or digit; a combining mark only when it follows a word (a mark on its own, or after a
    Han character, is not a unit: a degenerate hypothesis made of marks would otherwise count as English
    words, while the CER keys of the scorers, letters and digits only, ignore them)."""
    cat = unicodedata.category(ch)
    return cat[0] in 'LN' or (cat[0] == 'M' and in_word)


def mer_tokens(text: str, convert=None) -> list:
    """The MER units of ``text`` (see the module docstring for the rules).

    ``convert`` is an optional ``str -> str`` applied first, e.g. ``to_traditional``; it gets the text
    after ``join_han``.
    """
    if convert is not None:
        text = convert(join_han(text))
    text = unicodedata.normalize('NFKC', text or '').lower()
    out, word = [], []
    n = len(text)

    def flush():
        if word:
            out.append(''.join(word))
            word.clear()

    for i, ch in enumerate(text):
        if is_han(ch):
            flush()
            out.append(ch)
        elif _is_word_char(ch, bool(word)):
            word.append(ch)
        elif word and i + 1 < n and (
                (ch in _APOSTROPHES and text[i + 1].isalpha() and word[-1].isalpha())
                or (ch in _DIGIT_JOINERS and text[i + 1].isdigit() and word[-1].isdigit())):
            # a joiner inside a word: an apostrophe is dropped, a decimal point or a thousands
            # comma stays in the unit, so '3.5' and '1,000' are one unit each
            if ch in _DIGIT_JOINERS:
                word.append(ch)
        else:
            flush()
    flush()
    return out


# --- alignment -----------------------------------------------------------------------------

MATCH, SUB, DEL, INS = 'M', 'S', 'D', 'I'


def align(ref, hyp):
    """Levenshtein alignment of two unit sequences.

    Returns a list of ``(op, i, j)``: ``('M', i, j)`` the reference unit i equals the hypothesis
    unit j, ``('S', i, j)`` it was replaced by j, ``('D', i, None)`` it was dropped, ``('I', None,
    j)`` the hypothesis unit j was inserted. In reference order.
    """
    n, m = len(ref), len(hyp)
    rows = [list(range(m + 1))]
    for i in range(1, n + 1):
        prev, cur = rows[-1], [i] + [0] * m
        ri = ref[i - 1]
        for j in range(1, m + 1):
            cur[j] = min(prev[j - 1] + (ri != hyp[j - 1]), prev[j] + 1, cur[j - 1] + 1)
        rows.append(cur)
    ops, i, j = [], n, m
    while i > 0 or j > 0:
        here = rows[i][j]
        if i > 0 and j > 0 and here == rows[i - 1][j - 1] + (ref[i - 1] != hyp[j - 1]):
            ops.append((MATCH if ref[i - 1] == hyp[j - 1] else SUB, i - 1, j - 1))
            i, j = i - 1, j - 1
        elif i > 0 and here == rows[i - 1][j] + 1:
            ops.append((DEL, i - 1, None))
            i -= 1
        else:
            ops.append((INS, None, j - 1))
            j -= 1
    ops.reverse()
    return ops


def _zero():
    return {'ref': 0, 'sub': 0, 'del': 0, 'ins': 0, 'cross': 0}


def breakdown(ref, hyp, ops=None):
    """Error counts of one comparison, in total and per script.

    ``ref`` and ``hyp`` are unit sequences (MER: ``mer_tokens``; CER: ``list`` of the already
    normalised string, the one the scorer's own CER compares). Returns
    ``{'errors', 'ref', 'zh': {...}, 'en': {...}}``; each script has ``ref`` (reference units of
    it), ``sub``, ``del``, ``ins`` and ``cross`` (substitutions whose hypothesis unit is of the other
    script; they are also counted in ``sub``). ``errors == sum of sub + del + ins over both scripts
    == the Levenshtein distance``.
    """
    ops = align(ref, hyp) if ops is None else ops
    by = {ZH: _zero(), EN: _zero()}
    for unit in ref:
        by[script_of(unit)]['ref'] += 1
    for op, i, j in ops:
        if op == SUB:
            s = by[script_of(ref[i])]
            s['sub'] += 1
            s['cross'] += script_of(hyp[j]) != script_of(ref[i])
        elif op == DEL:
            by[script_of(ref[i])]['del'] += 1
        elif op == INS:
            by[script_of(hyp[j])]['ins'] += 1
    errors = sum(s['sub'] + s['del'] + s['ins'] for s in by.values())
    return {'errors': errors, 'ref': len(ref), ZH: by[ZH], EN: by[EN]}


def script_errors(counts, script):
    """sub + del + ins of one script in a ``breakdown`` result."""
    c = counts[script]
    return c['sub'] + c['del'] + c['ins']


def char_breakdown(ref_key: str, hyp_key: str):
    """``breakdown`` over characters, for strings a scorer already normalised for its CER.

    Pass exactly the two strings whose edit distance the scorer reports; the ``errors`` of the
    result then equals that distance (tested), so the per-script split adds up to the CER's numerator.
    """
    return breakdown(list(ref_key), list(hyp_key))


def merge(a, b):
    """Sum two ``breakdown`` results (or None for nothing yet)."""
    if a is None:
        return b
    out = {'errors': a['errors'] + b['errors'], 'ref': a['ref'] + b['ref']}
    for s in SCRIPTS:
        out[s] = {k: a[s][k] + b[s][k] for k in a[s]}
    return out


def rate(errors, ref):
    """errors / ref, or None when there is no reference."""
    return errors / ref if ref else None


# --- terms ---------------------------------------------------------------------------------

def _split_hotwords(value):
    if isinstance(value, (list, tuple)):
        return [t.strip() for t in value if isinstance(t, str) and t.strip()]
    return [t.strip() for t in (value or '').replace('\uff0c', ',').split(',') if t.strip()]


def load_terms(config_files=(), extra_files=()):
    """The term list: ``model_options.common.hotwords`` of each YAML config file (the shipped
    templates ``config.zh-TW.yaml`` and ``config.zh-TW.windows.yaml``, a profile) plus each line of
    each extra file (one term per line, blank lines and ``#`` lines skipped), without duplicates
    (case-insensitive, first spelling kept). A file that cannot be read adds nothing."""
    import yaml
    terms = []
    for path in config_files:
        try:
            with open(path, encoding='utf-8-sig') as f:
                cfg = yaml.safe_load(f)
        except (OSError, yaml.YAMLError):
            continue
        node = cfg.get('model_options') if isinstance(cfg, dict) else None
        node = node.get('common') if isinstance(node, dict) else None
        if isinstance(node, dict):
            terms += _split_hotwords(node.get('hotwords'))
    for path in extra_files:
        try:
            with open(path, encoding='utf-8-sig') as f:
                terms += [t.strip() for t in f if t.strip() and not t.lstrip().startswith('#')]
        except OSError:
            continue
    seen, out = set(), []
    for term in terms:
        key = term.casefold()
        if key not in seen:
            seen.add(key)
            out.append(term)
    return out


def terms_from_references(texts, convert=None, min_len=2):
    """The Latin words (and digit runs) of the reference texts, longest-first de-duplicated, as a
    term list for a set whose own vocabulary is not known beforehand. Words shorter than
    ``min_len`` characters are left out (single letters)."""
    seen = {}
    for text in texts:
        for tok in mer_tokens(text, convert):
            if script_of(tok) == EN and len(tok) >= min_len:
                seen.setdefault(tok, tok)
    return sorted(seen)


def term_patterns(terms, convert=None):
    """``{term: unit tuple}`` for the terms that have at least one unit (a term made only of
    punctuation has none and is dropped); two spellings of one term keep the first."""
    out = {}
    for term in terms:
        units = tuple(mer_tokens(term, convert))
        if units and units not in out.values():
            out[term] = units
    return out


def find_runs(units, pattern):
    """Start indexes of the non-overlapping occurrences of ``pattern`` in ``units`` (leftmost first)."""
    k, n, found, i = len(pattern), len(units), [], 0
    pattern = list(pattern)
    while i + k <= n:
        if units[i:i + k] == pattern:
            found.append(i)
            i += k
        else:
            i += 1
    return found


def term_counts(ref, hyp, patterns, ops=None):
    """Term numbers of one clip.

    Returns ``{'terms': {term: {'ref', 'hyp', 'hit'}}, 'term_units', 'term_errors', 'errors',
    'ref'}``. ``ref`` / ``hyp`` of a term are its occurrences in the reference and in the
    hypothesis, ``hit`` the reference occurrences whose units are all aligned to identical,
    consecutive hypothesis units. ``term_units`` is the number of reference units inside any term
    occurrence (counted once however many terms cover it); ``term_errors`` the substitutions and
    deletions on those units (an insertion has no reference unit, so it is nobody's term error);
    ``errors`` and ``ref`` are the clip's totals.
    """
    ops = align(ref, hyp) if ops is None else ops
    matched_to = {}      # reference index -> hypothesis index, matches only
    wrong = set()        # reference indexes that are substituted or deleted
    for op, i, j in ops:
        if op == MATCH:
            matched_to[i] = j
        elif op in (SUB, DEL):
            wrong.add(i)
    covered, per_term = set(), {}
    for term, pattern in patterns.items():
        runs = find_runs(ref, pattern)
        hit = 0
        for start in runs:
            idx = range(start, start + len(pattern))
            covered.update(idx)
            if all(i in matched_to for i in idx) and all(
                    matched_to[a] + 1 == matched_to[b] for a, b in zip(idx, idx[1:])):
                hit += 1
        per_term[term] = {'ref': len(runs), 'hyp': len(find_runs(hyp, pattern)), 'hit': hit}
    errors = sum(1 for op, _, _ in ops if op != MATCH)
    return {'terms': per_term, 'term_units': len(covered), 'term_errors': len(covered & wrong),
            'errors': errors, 'ref': len(ref)}


def merge_terms(a, b):
    """Sum two ``term_counts`` results (or None for nothing yet)."""
    if a is None:
        return b
    terms = {t: {k: a['terms'][t][k] + b['terms'][t][k] for k in a['terms'][t]} for t in a['terms']}
    return {'terms': terms, **{k: a[k] + b[k] for k in ('term_units', 'term_errors', 'errors', 'ref')}}


def term_summary(counts):
    """Per-term recall and precision and the error share, from merged ``term_counts``.

    ``terms``: ``{term: {'ref', 'hyp', 'hit', 'recall', 'precision'}}`` for the terms that occur in
    a reference or a hypothesis (recall is None without a reference occurrence, precision None
    without a hypothesis occurrence). ``all``: the same summed over the terms (a unit inside two
    terms counts for both, so use ``term_units`` for the unit share). ``unit_share``: reference units
    inside a term over all reference units; ``error_share``: errors on term units over all errors
    (None when there are no errors); ``term_rate`` / ``other_rate``: errors per term unit and per other
    reference unit.
    """
    per, tot = {}, {'ref': 0, 'hyp': 0, 'hit': 0}
    for term, c in counts['terms'].items():
        if not c['ref'] and not c['hyp']:
            continue
        per[term] = dict(c, recall=rate(c['hit'], c['ref']), precision=rate(c['hit'], c['hyp']))
        for k in tot:
            tot[k] += c[k]
    other_units = counts['ref'] - counts['term_units']
    other_errors = counts['errors'] - counts['term_errors']
    return {
        'terms': per,
        'all': dict(tot, recall=rate(tot['hit'], tot['ref']), precision=rate(tot['hit'], tot['hyp'])),
        'term_units': counts['term_units'],
        'unit_share': rate(counts['term_units'], counts['ref']),
        'term_errors': counts['term_errors'],
        'error_share': rate(counts['term_errors'], counts['errors']),
        'term_rate': rate(counts['term_errors'], counts['term_units']),
        'other_rate': rate(other_errors, other_units),
    }


# --- one clip, many clips ------------------------------------------------------------------

def score_pair(ref_text, hyp_text, patterns=None, convert=None):
    """MER numbers of one clip: ``{'mer': breakdown, 'terms': term_counts or None}``."""
    ref, hyp = mer_tokens(ref_text, convert), mer_tokens(hyp_text, convert)
    ops = align(ref, hyp)
    return {'mer': breakdown(ref, hyp, ops),
            'terms': term_counts(ref, hyp, patterns, ops) if patterns else None}


def score_many(pairs, terms=(), convert=None):
    """MER numbers of many ``(ref_text, hyp_text)`` pairs, in total.

    Returns ``{'clips', 'mer': merged breakdown, 'per_clip': [(errors, ref units)], 'terms':
    term_summary or None}``. ``per_clip`` is in input order, for ``paired_bootstrap``.
    """
    patterns = term_patterns(terms, convert) if terms else None
    mer = tc = None
    per_clip = []
    for ref_text, hyp_text in pairs:
        r = score_pair(ref_text, hyp_text, patterns, convert)
        mer = merge(mer, r['mer'])
        if r['terms'] is not None:
            tc = merge_terms(tc, r['terms'])
        per_clip.append((r['mer']['errors'], r['mer']['ref']))
    return {'clips': len(per_clip), 'mer': mer, 'per_clip': per_clip,
            'terms': term_summary(tc) if tc is not None else None}


# --- paired bootstrap ----------------------------------------------------------------------

def paired_bootstrap(run, base, boot=10000, seed=0):
    """Paired bootstrap of an error-rate difference over clips.

    ``run`` and ``base`` are lists of ``(errors, reference units)`` per clip, the same clips in the
    same order. Clips are resampled with replacement (the same draws for both, ``numpy``'s
    ``default_rng(seed)``, ``boot`` times, as ``tools/streaming-c/onnx/score.py`` does for CER).
    Returns the rates and their difference in percentage points, run minus base, with the 2.5 and
    97.5 percentiles of the difference, and the number of clips whose error count differs.
    """
    import numpy as np
    if len(run) != len(base):
        raise ValueError(f'{len(run)} clips against {len(base)}')
    e = np.array([x[0] for x in run], float)
    eb = np.array([x[0] for x in base], float)
    n = np.array([x[1] for x in run], float)
    if not np.array_equal(n, np.array([x[1] for x in base], float)):
        raise ValueError('the two runs do not share their reference lengths')
    total = n.sum()
    if not len(e) or not total:
        raise ValueError('no reference units')
    idx = np.random.default_rng(seed).integers(0, len(e), (boot, len(e)))
    denom = n[idx].sum(1)
    diff = (e[idx].sum(1) - eb[idx].sum(1)) / np.where(denom == 0, np.nan, denom) * 100
    lo, hi = np.nanpercentile(diff, [2.5, 97.5])
    return {'clips': len(e), 'rate': 100 * e.sum() / total, 'base_rate': 100 * eb.sum() / total,
            'diff': 100 * (e.sum() - eb.sum()) / total, 'lo': float(lo), 'hi': float(hi),
            'differing': int((e != eb).sum())}


def rate_interval(per_clip, boot=10000, seed=0):
    """Bootstrap 95 % interval (percent) of one run's error rate, clips resampled with replacement."""
    import numpy as np
    e = np.array([x[0] for x in per_clip], float)
    n = np.array([x[1] for x in per_clip], float)
    idx = np.random.default_rng(seed).integers(0, len(e), (boot, len(e)))
    denom = n[idx].sum(1)
    r = e[idx].sum(1) / np.where(denom == 0, np.nan, denom) * 100
    lo, hi = np.nanpercentile(r, [2.5, 97.5])
    return float(lo), float(hi)


# --- one call for a scorer -----------------------------------------------------------------

def side_rates(counts):
    """Rates of a merged ``breakdown``: total, per script, and each script's share of the errors."""
    total = counts['errors']
    out = {'errors': total, 'ref': counts['ref'], 'rate': rate(total, counts['ref'])}
    for s in SCRIPTS:
        e = script_errors(counts, s)
        out[s] = {'ref': counts[s]['ref'], 'errors': e, 'rate': rate(e, counts[s]['ref']),
                  'share': rate(e, total), 'sub': counts[s]['sub'], 'del': counts[s]['del'],
                  'ins': counts[s]['ins'], 'cross': counts[s]['cross']}
    # errors that touch an English unit on EITHER side: the English errors plus the Chinese units
    # replaced by an English one (an English unit replaced by a Chinese one is already English)
    involved = out[EN]['errors'] + counts[ZH]['cross']
    out['involved_en'] = {'errors': involved, 'share': rate(involved, total)}
    return out


def report(pairs, cer_key, terms=(), convert=None):
    """Everything #176 asks of one run over ``(ref_text, hyp_text)`` pairs.

    ``cer_key`` is the scorer's own text normaliser for its CER (``metrics.normalise``, the lower-case
    letters-and-digits key of ``tools/streaming-c``, ``ctc_common.score_key``); the CER side aligns
    exactly the strings that normaliser returns, so its ``errors`` is the scorer's uncapped edit
    distance and ``ref`` its reference length. The MER side uses ``mer_tokens``.
    Returns ``{'clips', 'mer', 'cer', 'terms', 'per_clip_mer', 'per_clip_cer'}``; ``mer`` and ``cer``
    are ``side_rates`` dicts, ``terms`` a ``term_summary`` or None, the per-clip lists feed
    ``paired_bootstrap``.
    """
    pairs = list(pairs)
    res = score_many(pairs, terms, convert)
    cer = None
    per_cer = []
    for ref_text, hyp_text in pairs:
        b = char_breakdown(cer_key(ref_text), cer_key(hyp_text))
        cer = merge(cer, b)
        per_cer.append((b['errors'], b['ref']))
    empty = breakdown([], [])
    return {'clips': res['clips'], 'mer': side_rates(res['mer'] or empty), 'cer': side_rates(cer or empty),
            'terms': res['terms'], 'per_clip_mer': res['per_clip'], 'per_clip_cer': per_cer}


def pct(value, digits=2):
    """A fraction as a percentage string, 'n/a' for None."""
    return 'n/a' if value is None else f'{100 * value:.{digits}f}%'


def describe(rep, base=None, boot=10000):
    """Numbers-only lines for ``report`` results (``base`` another report, for the paired
    difference). Used by the scorers' ``--mer`` option."""
    mer, cer = rep['mer'], rep['cer']
    lo, hi = rate_interval(rep['per_clip_mer'], boot) if mer['ref'] else (float('nan'),) * 2
    lines = [f"MER {pct(mer['rate'])} [{lo:.2f}, {hi:.2f}] over {mer['ref']} units "
             f"(zh {pct(mer[ZH]['rate'])} of {mer[ZH]['ref']}, en {pct(mer[EN]['rate'])} of {mer[EN]['ref']}); "
             f"English words carry {pct(mer[EN]['share'], 1)} of the MER errors "
             f"({pct(mer['involved_en']['share'], 1)} touch an English word on either side)"]
    lines.append(f"CER by script: zh {pct(cer[ZH]['rate'])} of {cer[ZH]['ref']} chars, "
                 f"en {pct(cer[EN]['rate'])} of {cer[EN]['ref']} chars; "
                 f"Latin letters and digits carry {pct(cer[EN]['share'], 1)} of the CER errors "
                 f"({pct(cer['involved_en']['share'], 1)} touch a Latin character on either side)")
    if base is not None and mer['ref']:
        d = paired_bootstrap(rep['per_clip_mer'], base['per_clip_mer'], boot)
        lines.append(f"MER minus base {d['diff']:+.2f} [{d['lo']:+.2f}, {d['hi']:+.2f}], "
                     f"clips with other MER errors than base {d['differing']}")
        c = paired_bootstrap(rep['per_clip_cer'], base['per_clip_cer'], boot)
        lines.append(f"CER minus base {c['diff']:+.2f} [{c['lo']:+.2f}, {c['hi']:+.2f}] (same clips, same draws, "
                     f"uncapped edit distance)")
    t = rep['terms']
    if t is not None:
        a = t['all']
        lines.append(f"terms: {len(t['terms'])} present, aligned recall {pct(a['recall'])} "
                     f"({a['hit']}/{a['ref']}), precision {pct(a['precision'])} ({a['hit']}/{a['hyp']}); "
                     f"term units {pct(t['unit_share'], 1)} of reference units carry "
                     f"{pct(t['error_share'], 1)} of the MER errors "
                     f"(error rate {pct(t['term_rate'])} on terms, {pct(t['other_rate'])} elsewhere)")
    return lines
