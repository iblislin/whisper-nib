# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
What the tooltip of 「執行緒數」 says about this computer (#435): its cores, what automatic picks and
why, the most that the field takes, and a stored number that is over it. One sentence a line, only
what is known. No Qt widgets, so that a test gives it facts.
"""
from whisperwriter import cpu_threads
from whisperwriter.i18n import translate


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
    if hybrid or not read:
        lines.append(translate('settings_window',
                               'More threads than fast cores are usually not faster.'))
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
    if n < cpu_threads.count(facts._replace(usable=None, quota=None)):
        text = translate('settings_window',
                         'The system limits this program. Automatic uses {n}.')
    elif (facts.fast or facts.physical) > cpu_threads.MOST and n == cpu_threads.MOST:
        text = translate('settings_window', 'Automatic uses at most {most}.')
    elif (facts.fast or facts.physical) > cpu_threads.MOST:
        text = translate('settings_window',
                         'Automatic counts at most {most} and leaves {left} for other programs: '
                         'it uses {n}.')
    elif facts.fast and n == facts.fast - cpu_threads.LEFT_FOR_DESKTOP:
        text = translate('settings_window',
                         'Automatic uses {n} and leaves {left} for other programs.')
    else:
        text = translate('settings_window', 'Automatic uses {n}.')
    return text.format(n=n, most=cpu_threads.MOST, left=cpu_threads.LEFT_FOR_DESKTOP)
