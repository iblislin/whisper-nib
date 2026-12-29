# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
"""
Records the user took out of training (#186): the ONE place that says whether a dictation may
become a label.

The correction window's right-click item 「不要用於訓練」 ("Exclude from training") puts a record
here; 「用於訓練」 takes it out again. An excluded record stays in the history and keeps its audio,
but no tool may turn it into a label of any kind, strong, weak or silence:

- the correction view records no label for it (`ui.correction_panel.CorrectionState.record`,
  `mark_no_speech`) and shows it as excluded (`label_statuses`), so the label statistics leave
  it out;
- `tools/build_r4_user_set.py` (the training set) leaves it out, and drops the previous-segment
  context of a later segment of its continuous session, since that context may be its text;
- `tools/normalize_labels.py` leaves its rows alone and never prints their text;
- the eval-set tools (`evalset.store`) never offer it for labelling and leave out a saved clip
  cut from it;
- the review tools (`bin/whisper-review`, `bin/whisper-review-web`) never offer it;
- the personal fine-tuning skill's data check (#68) leaves it out and says how many.

Storage: `<recordings>/training-exclusions.jsonl`, append-only, one JSON object per line,
``{"wav": "<record>.wav", "excluded": true|false, "ts": "<UTC ISO time>"}``. The record's id is
its wav name, the key every other recordings file uses (index.tsv, corrections*.jsonl,
sessions.tsv, decode.jsonl), so records made before this file existed need nothing: a record
that is not named here is not excluded. The LAST line for a wav wins, so excluding and
un-excluding never rewrite anything, and un-excluding brings back every label the record had,
untouched. The file holds names only, never text. A missing file, an unreadable line or a line
that is not an object with a bare wav name and a boolean `excluded` is ignored.

Standard library only, and no import from the rest of the package at the top, so a tool or a skill
script can load this file by path (`importlib.util.spec_from_file_location`) and read the list when
the package is not on its path. Only the writer, `set_excluded`, imports `line_files`.
"""
import json
import os
import threading
from datetime import datetime, timezone

EXCLUSIONS_FILE = 'training-exclusions.jsonl'

# One writer at a time within this process (the two views of the correction UI share it).
_LOCK = threading.Lock()


def exclusions_path(rec_dir):
    return os.path.join(rec_dir, EXCLUSIONS_FILE)


def _is_bare_wav(name):
    return isinstance(name, str) and bool(name) and os.path.basename(name) == name \
        and name not in ('.', '..')


def excluded_wavs(rec_dir, among=None):
    """The set of wav names currently excluded from training in the recordings folder
    `rec_dir`. Read fresh on every call (a few dozen bytes per exclusion). `among`: only these names
    are asked about. When the file names none of them, which is nearly always, no line of it is parsed:
    a label is written on a worker, and Python code there stops the window too (#373)."""
    state = {}
    try:
        f = open(exclusions_path(rec_dir), encoding='utf-8', errors='replace')
    except OSError:
        return set()
    with f:
        lines = f
        if among is not None:
            text = f.read()
            # (a name written with JSON's escapes is not found as it is)
            lines = text.split('\n') if '\\' in text or any(wav in text for wav in among) else ()
        for line in lines:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if not isinstance(row, dict):
                continue
            wav, flag = row.get('wav'), row.get('excluded')
            if _is_bare_wav(wav) and isinstance(flag, bool):
                state[wav] = flag
    return {wav for wav, flag in state.items() if flag and (among is None or wav in among)}


def is_excluded(rec_dir, wav):
    """Whether the record `wav` of `rec_dir` is excluded from training."""
    return wav in excluded_wavs(rec_dir, (wav,))


def set_excluded(rec_dir, wav, excluded=True):
    """Exclude the record `wav` from training (or, with `excluded=False`, include it again) by
    appending one line. Raises ValueError for a name that is not a bare wav name, OSError when
    the file cannot be written."""
    if not _is_bare_wav(wav):
        raise ValueError(f'not a record name: {wav!r}')
    row = {'wav': wav, 'excluded': bool(excluded),
           'ts': datetime.now(timezone.utc).isoformat(timespec='seconds')}
    from whispernib import line_files
    with _LOCK:
        os.makedirs(rec_dir, exist_ok=True)
        line_files.append(exclusions_path(rec_dir), json.dumps(row, ensure_ascii=False) + '\n')


def drop_excluded(items, rec_dir, key=lambda item: item):
    """(kept items as a list, how many were left out): `items` without those whose record
    `key(item)` names is excluded. The one call a label exporter needs to filter and report."""
    excluded = excluded_wavs(rec_dir)
    items = list(items)
    kept = [item for item in items if key(item) not in excluded]
    return kept, len(items) - len(kept)


def context_may_hold_excluded_text(session_of, wav, excluded):
    """Whether the previous-segment context stored for `wav` (sessions.tsv) may be the text of
    an excluded record: true when an EARLIER segment of the same continuous session is
    excluded. The context is the last non-empty text before the segment, which can be any
    earlier one, so every earlier one counts. `session_of` maps a wav to a tuple whose first two
    items are (session id, segment number); a wav outside a session has no context."""
    info = session_of.get(wav)
    if info is None:
        return False
    session_id, number = info[0], info[1]
    for other in excluded:
        theirs = session_of.get(other)
        if theirs is not None and theirs[0] == session_id and theirs[1] < number:
            return True
    return False
