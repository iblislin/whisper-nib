# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What the tooltip of 「執行緒數」 says about this computer (#435): its cores, what automatic picks and
why, the most that the field takes, and a stored number that is over it. One sentence a line, only
what is known. No Qt widgets, so that a test gives it facts.
"""
from whispernib import cpu_threads
from whispernib.i18n import translate


def sentences(facts, limit, stored=None):
    """The lines for `facts` (cpu_threads.Facts, or None where they cannot be read), `limit`
    (None where it is not known) and the `stored` number of threads."""
    lines = []
    read = bool(facts and facts.physical)
    hybrid = read and bool(facts.fast)
    if not read:
        lines.append(translate(
            'settings_window',
            'The cores of this computer cannot be read. Automatic uses {n}.').format(
                n=cpu_threads.FALLBACK))
    else:
        if hybrid:
            lines.append(translate(
                'settings_window', 'This computer: {fast} fast cores, {slow} power-saving cores.'
            ).format(fast=facts.fast, slow=facts.physical - facts.fast))
        else:
            lines.append(translate('settings_window', 'This computer: {cores} cores.').format(
                cores=facts.physical))
        lines.append(_automatic(facts))
    if hybrid:
        lines.append(translate(
            'settings_window',
            'More threads than fast cores can be much slower while other programs are busy.'))
    else:
        lines.append(translate('settings_window',
                               'More threads than cores are usually not faster.'))
    if limit is not None:
        lines.append(translate('settings_window', 'The most on this computer is {limit}.').format(
            limit=limit))
        if stored is not None and stored > limit:
            lines.append(translate(
                'settings_window',
                'The settings file says {stored}. This computer takes at most {limit}, so {limit} '
                'is used.').format(stored=stored, limit=limit))
    return '\n'.join(lines)


def _automatic(facts):
    """The sentence about automatic, naming the rule that decided (cpu_threads.count)."""
    n = cpu_threads.count(facts)
    by_quota = n < cpu_threads.count(facts._replace(quota=None))
    # (a computer with fewer than FALLBACK processors has a small number without any limit)
    by_mask = (facts.usable or n) < facts.physical and n < cpu_threads.count(facts._replace(usable=None))
    if by_quota or by_mask:
        text = translate('settings_window',
                         'The system limits this program. Automatic uses {n}.')
    elif (facts.fast or facts.physical) > cpu_threads.MOST:
        text = translate('settings_window', 'Automatic uses at most {most}.')
    else:
        text = translate('settings_window', 'Automatic uses {n}.')
    return text.format(n=n, most=cpu_threads.MOST)
