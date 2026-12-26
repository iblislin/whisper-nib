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
dictation. A line `failed` behind it says that the recognition failed, `failed too-long` that the recording is
longer than the server takes; the last one counts. The name does not end in .wav: it would count as a
recording.

No Qt: transcription.py, record_delete.py and the start use it.
"""
import json
import os

from whisperwriter import audio_clip

PREFIX, SUFFIX = '.transcribing-', '.open'
FAILED_LINE = '\nfailed'
TOO_LONG = 'too-long'       # a reason of a failure (`reason_of`)
# So many of the newest recordings with a sign do not count for the limit of kept recordings
# (transcription._prune). Older ones count like all others: with a server that is away for a day every
# dictation leaves one, and a small limit would mean nothing.
PROTECTED = 50

listener = None         # callable(folder, wav, place or None), on any thread: main.py shows it
program_ends = False    # main.cleanup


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


def reason_of(error):
    """What the list tells of the failure besides that it failed: TOO_LONG, or None."""
    return TOO_LONG if getattr(error, 'recording_too_long', False) else None


def mark_failed(folder, wav, window=None, reason=None):
    """The recognition of the recording failed, which is another thing to tell the user than that the program
    ended. A line of its own behind the first: one that is cut off takes nothing away. Nothing while the
    program ends: the engine is stopped under the last dictation then, and that is no failure of it. The
    same failure is written once: the button can be pressed again and again.

    `window`: the one it was dictated in. It is only told, as 'window' in the place, never written: after the
    next start the number may be that of another window."""
    if program_ends or not has(folder, wav):
        return
    known = read(folder, wav)
    if not known.get('failed') or known.get('reason') != reason:
        try:
            with open(path(folder, wav), 'a', encoding='utf-8') as f:
                f.write(FAILED_LINE + (f' {reason}' if reason else ''))
        except OSError:
            pass
    place = dict(read(folder, wav), failed=True)
    if window is not None:
        place['window'] = window
    tell(folder, wav, place)


def tell(folder, wav, place):
    """The list hears that `wav` waits for its text (`place`: what `read` gives, with the window of mark_failed
    when it is known), or None: that it is gone."""
    if listener is not None:
        listener(folder, wav, place)


def remove(folder, wav):
    """A sign that stays although its line is written does no harm: the look at the start removes it."""
    try:
        os.remove(path(folder, wav))
    except OSError:
        pass


def read(folder, wav):
    """{'session': id, 'number': n}, or {} for a single dictation; with 'failed': True when the recognition
    failed (mark_failed), and its 'reason' when it is TOO_LONG."""
    try:
        with open(path(folder, wav), encoding='utf-8') as f:
            first, _, rest = f.read().partition('\n')
    except (OSError, ValueError):
        return {}
    found = {'failed': True} if rest.startswith(FAILED_LINE.strip()) else {}
    if found and rest.split('\n')[-1] == f'{FAILED_LINE.strip()} {TOO_LONG}':
        found['reason'] = TOO_LONG
    try:
        place = json.loads(first)
    except ValueError:
        return found
    if isinstance(place, dict) and isinstance(place.get('session'), str) and isinstance(place.get('number'), int):
        found.update(session=place['session'], number=place['number'])
    return found


def has(folder, wav):
    return os.path.isfile(path(folder, wav))


def look(folder):
    """At the start of the program, after the open deletions: {name: `read`} of the recordings that an earlier
    run left without a text, the oldest first. A sign whose recording has its line, or is gone, is removed.
    One of this run belongs to a dictation that is being worked on; one with an open deletion that could not
    be finished waits for that. OSError when index.tsv cannot be read: then nothing is known, and all stays."""
    from whisperwriter import record_delete     # not at the top: it asks `has`
    left = [wav for wav in signs(folder)
            if audio_clip.is_clip_name(wav) and record_delete._is_left_over(path(folder, wav))]
    if not left:
        return {}
    try:
        with open(os.path.join(folder, record_delete.INDEX_FILE), 'rb') as f:
            listed = {line.split(b'\t', 1)[0] for line in f}
    except FileNotFoundError:
        listed = set()
    waiting = {}
    for wav in left:
        if wav.encode('utf-8') in listed or not os.path.exists(os.path.join(folder, wav)):
            remove(folder, wav)
        elif not os.path.exists(os.path.join(folder, record_delete._note_name(wav))):
            waiting[wav] = read(folder, wav)
    return waiting


def signs(folder):
    """The names of the recordings that have one, the oldest first."""
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    return sorted(name[len(PREFIX):-len(SUFFIX)] for name in names
                  if name.startswith(PREFIX) and name.endswith(SUFFIX) and len(name) > len(PREFIX + SUFFIX))
