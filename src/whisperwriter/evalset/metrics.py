# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Text metrics for the unbiased eval set.

Pure stdlib (unicodedata, re). Every function takes plain strings and does no
I/O. The scorer task consumes these signatures as a contract, so keep them
stable.
"""
import re
import unicodedata

_FFFD = '�'

# A substring of 4+ characters repeated 4+ times back to back. re.S lets '.'
# match newlines as well.
_LOOP_RE = re.compile(r'(.{4,}?)\1{3,}', re.S)


def normalise(text: str) -> str:
    """Return text NFKC-folded and lowercased, with punctuation and whitespace removed.

    Only Unicode punctuation (category P*) and whitespace are dropped. Digits
    and symbols (category S*) are kept.
    """
    folded = unicodedata.normalize('NFKC', text).lower()
    return ''.join(
        ch for ch in folded
        if not ch.isspace() and not unicodedata.category(ch).startswith('P')
    )


def _levenshtein(a: str, b: str) -> int:
    """Return the unit-cost edit distance between a and b (two-row DP)."""
    if len(a) < len(b):
        a, b = b, a
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + cost))
        previous = current
    return previous[-1]


def cer(ref: str, hyp: str) -> tuple[int, int]:
    """Return (edit distance, len(normalise(ref))) computed on the normalised strings.

    If ref normalises to the empty string, return (len(normalise(hyp)), 0) so
    the caller can see there is no reference length to divide by.
    """
    ref_n = normalise(ref)
    hyp_n = normalise(hyp)
    if not ref_n:
        return len(hyp_n), 0
    return _levenshtein(ref_n, hyp_n), len(ref_n)


def term_hits(ref: str, hyp: str, terms: list[str]) -> tuple[int, int]:
    """Return (hit, total) over the terms that occur in ref.

    Terms and texts are compared after normalise(), so 'glab snippet' matches
    'glabsnippet'. Counts are non-overlapping str.count. For each term present
    in ref: total += its count in ref, and hit += min(count in ref, count in
    hyp). Terms absent from ref contribute nothing. So does a term that
    normalises to the empty string, because an empty needle has no meaningful
    count.
    """
    ref_n = normalise(ref)
    hyp_n = normalise(hyp)
    hit = total = 0
    for term in terms:
        needle = normalise(term)
        if not needle:
            continue
        in_ref = ref_n.count(needle)
        if not in_ref:
            continue
        total += in_ref
        hit += min(in_ref, hyp_n.count(needle))
    return hit, total


def defects(hyp: str) -> dict:
    """Return {'fffd': count of U+FFFD, 'loop': 1 or 0} for the raw hypothesis.

    'loop' is 1 when a substring of 4+ characters repeats 4+ times back to back.
    """
    return {
        'fffd': hyp.count(_FFFD),
        'loop': 1 if _LOOP_RE.search(hyp) else 0,
    }
