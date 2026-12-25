# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
The sign of a kept recording that has no text yet (#296): a small file `.transcribing-<wav>.open` beside it.

transcription.py writes it before the sound gets its name and removes it after the line in index.tsv is
written, an empty text included. So whatever ends the program, Exit, a crash or a power cut, a whole sound
without a line has a sign; a recognition that failed leaves it too. A sound with neither is of an earlier
version, or somebody else put it there, or the disk refused the sign.

In it is the place in a continuous recording, `{"session": id, "number": n}`, because the line in
sessions.tsv is written only with the text; `{}` for a single dictation. One that cannot be read is a single
dictation. The name does not end in .wav: it would count as a recording.

Standard library only.
"""
import json
import os

PREFIX, SUFFIX = '.transcribing-', '.open'


def path(folder, wav):
    return os.path.join(folder, PREFIX + wav + SUFFIX)


def write(folder, wav, session=None):
    """`session`: a SessionSegment or None. A disk that refuses it does not stop the dictation; that one is
    then not listed if it is cut off."""
    place = {} if session is None else {'session': session.session_id, 'number': session.number}
    try:
        with open(path(folder, wav), 'w', encoding='utf-8') as f:
            json.dump(place, f)
    except OSError:
        pass


def remove(folder, wav):
    """A sign that stays although its line is written does no harm: the look at the start removes it."""
    try:
        os.remove(path(folder, wav))
    except OSError:
        pass


def read(folder, wav):
    """{'session': id, 'number': n}, or {} for a single dictation."""
    try:
        with open(path(folder, wav), encoding='utf-8') as f:
            place = json.load(f)
    except (OSError, ValueError):
        return {}
    if isinstance(place, dict) and isinstance(place.get('session'), str) and isinstance(place.get('number'), int):
        return {'session': place['session'], 'number': place['number']}
    return {}


def signs(folder):
    """The names of the recordings that have one, the oldest first."""
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    return sorted(name[len(PREFIX):-len(SUFFIX)] for name in names
                  if name.startswith(PREFIX) and name.endswith(SUFFIX) and len(name) > len(PREFIX + SUFFIX))
