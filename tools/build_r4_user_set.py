#!/bin/sh
# Copyright 2026 Iblis Lin <iblis@apache.org>
# SPDX-License-Identifier: Apache-2.0
# Launcher and program in one file: sh runs the next line, which replaces it with the venv's
# Python ($WHISPERWRITER_PYTHON, else $WHISPERNIB_VENV; docs/dev-setup.md); to Python that line
# is a string that does nothing. So the module docstring is assigned to __doc__ below.
"exec" "${WHISPERWRITER_PYTHON:-${WHISPERNIB_VENV:-$HOME/venv/whisper-nib-314}/bin/python}" "$0" "$@"
__doc__ = """Build the round-4 user training set: the user's own labelled clips as a manifest.

Reads recordings/corrections.jsonl (the LAST row with an action per wav, the same rule
as src/whisperwriter/ui/correction_popup.py), keeps rows whose action is ``accept`` or ``edit``, takes
the reference from ``corrected_normalized`` when the row has it (tools/normalize_labels.py) and
from ``corrected`` otherwise (never ``draft``: the draft is the old model's output),
normalises it exactly like rounds 3.1/3.2 did on the remote GPU machine, and writes one JSONL row per clip:

    {"audio": "<wav name>", "duration": <seconds from the wav header>, "text": "<label>"}

A clip that was recorded in a continuous session (named in recordings/sessions.tsv, rc.5
item 26) also carries ``"session"`` (the session id, its start time), ``"segment"`` (its
1-based number in the session) and ``"context"`` (the previous segment's text exactly as it
was sent to the model, '' when none), so a trainer can rebuild the prompt the model had.
Other clips keep exactly the three keys above; a missing or broken sidecar changes nothing.
Labels stay per segment: each text matches only its own audio.

The key names match the remote machine's manifests (``audio``/``text``/``duration``), so
``train/build_train_mix_r4.py --user-manifest`` can read the file unchanged with the
directory holding the wavs as ``--user-audio-root``.

A clip labelled 「這段沒有說話」 (action ``silence``, #186) is an empty-target example: the same
three keys with ``"text": ""``, written to ``user_silence.jsonl`` next to the manifest (always
written, possibly empty), never into ``user_set.jsonl``, whose readers reject an empty text.

Excluded, each counted:
  * clips the user excluded from training in the correction window (#186,
    whisperwriter.training_exclusion), whatever their label (``excluded_by_user``); a kept
    clip of a continuous session whose context may be such a clip's text gets ``"context": ""``
    (``context_dropped_for_exclusion``);
  * clips in the eval set (whisperwriter.evalset.store.eval_wavs(rec_dir, strict=True)); the
    written set is then asserted disjoint from it;
  * clips whose wav is missing from recordings/labeled/ or whose header cannot be read;
  * clips longer than --max-seconds (Whisper sees 30 s; a longer clip would be trained
    on truncated audio with the full label);
  * labels that are empty after normalisation.

Privacy: this script prints counts and minutes only. The manifest holds the user's text,
so it goes to ~/.local/share/whisper-r4/ (directory 700, file 600), never into a repo.

Eval set: strict=True raises while the eval set is missing or empty. That is an error
unless --dry-run is given, in which case a loud warning is printed and the manifest goes
to <out-dir>/dry/, a path the remote launch script refuses to train from.

--evalset-dir DIR (repeatable) names an eval set recorded somewhere else, e.g. on another
machine (2026-12-11: the r4 eval set was recorded on Windows, so recordings/ here has no
evalset/). DIR is either a recordings-style folder holding evalset/evalset.jsonl or that
evalset/ folder itself. Each such eval set is read strictly (missing or empty is an error,
--dry-run or not) and must hold at least one .wav; the local recordings/evalset/ is then
read leniently and added if present. Clips are excluded by name as before, and because two
machines name their files independently, the builder ALSO hashes (sha256) the sound of every
clip in every eval folder and of every kept training clip, both as the 16 kHz mono sound a
model gets, and refuses to write the manifest if any training clip has the same sound as an
eval clip (a FLAC in its original quality and its 16 kHz WAV copy are the same sound, #247). The counts eval_audio_hashed and
train_audio_hashed say how many files that check covered.

Label normalisation is ported verbatim from gpu-host:~/gpu-train/train/clean_labels.py
(sha256 e918460e...) and label_norm_r31.py (sha256 84ecbde6...), applied in the same
order as build_train_mix_r31.py: CJK-space cleaning, then normalise_label. Outer
whitespace is stripped first (a label typed in an editor can end with a newline).
"""
import argparse
import hashlib
import json
import os
import re
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'src'))
from whisperwriter import audio_clip  # noqa: E402
from whisperwriter import label_rules  # noqa: E402
from whisperwriter import training_exclusion  # noqa: E402
from whisperwriter.evalset import store  # noqa: E402

DEFAULT_OUT_DIR = os.path.expanduser('~/.local/share/whisper-r4')
MANIFEST_NAME = 'user_set.jsonl'
# 「這段沒有說話」 clips (#186): the same keys with an empty text, in a file of their own so a
# trainer that rejects an empty text (build_train_mix_r4.read_user_rows) is not broken by them;
# one that trains on silence examples (#177 step 4) reads this file as well.
SILENCE_MANIFEST_NAME = 'user_silence.jsonl'
KEEP_ACTIONS = ('accept', 'edit')
SILENCE_ACTION = 'silence'
MAX_SECONDS = 30.0

# --- ported from the remote machine's train/clean_labels.py -------------------------------------------
_CJK_CHAR = '㐀-䶿一-鿿豈-﫿々〆〡-〩'
_CJK_PUNCT = '　-〿＀-￯‘’“”…—\xb7'
_CJK_ADJACENT = _CJK_CHAR + _CJK_PUNCT
_CJK_SPACE_CJK_RE = re.compile(f'(?<=[{_CJK_ADJACENT}])\\s+(?=[{_CJK_ADJACENT}])')


def clean_cjk_spacing(text):
    """Remove whitespace with a CJK character or CJK punctuation on BOTH sides."""
    if text is None:
        return text
    return _CJK_SPACE_CJK_RE.sub('', text)


# --- ported from the remote machine's train/label_norm_r31.py -----------------------------------------
FFFD = '�'
MARKS = '，。：；！？、,:;!?'
MARK_RUN_RE = re.compile('[' + re.escape(MARKS) + ']{2,}')


def normalise_label(text):
    """Full-width ! -> ideographic full stop, ASCII ! -> '.', drop U+FFFD, collapse a run
    of >= 2 marks to its last mark."""
    if text is None:
        return text
    text = text.replace('！', '。').replace('!', '.')
    text = text.replace(FFFD, '')
    text = MARK_RUN_RE.sub(lambda m: m.group(0)[-1], text)
    return text
# ---------------------------------------------------------------------------------------


def normalise(text):
    """The full r4 label pipeline for one user label."""
    return normalise_label(clean_cjk_spacing(text.strip()))


def last_rows_by_wav(path):
    """wav -> the LAST row carrying both a wav and an action (correction_popup's rule).

    Returns (rows, n_lines, n_malformed). A missing file is an error: there is nothing
    to build from.
    """
    rows = {}
    n_lines = n_malformed = 0
    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            n_lines += 1
            try:
                row = json.loads(line)
            except ValueError:
                n_malformed += 1
                continue
            if not isinstance(row, dict):
                n_malformed += 1
                continue
            wav = row.get('wav')
            if isinstance(wav, str) and wav and row.get('action'):
                rows[wav] = row
    return rows, n_lines, n_malformed


class EvalSetUnavailable(Exception):
    """The strict eval-set read failed and --dry-run was not given."""


def load_eval_set(rec_dir, dry_run, external=()):
    """The eval wavs, strictly. Returns (eval_set, problem); problem is None unless the
    strict read failed and --dry-run tolerated it.

    With ``external`` (recordings-style folders from --evalset-dir) each of those is read
    strictly with no --dry-run escape, and the local one leniently on top."""
    if external:
        out = set()
        for ext in external:
            try:
                out |= store.eval_wavs(ext, strict=True)
            except (FileNotFoundError, ValueError) as e:
                raise EvalSetUnavailable(f'--evalset-dir: {type(e).__name__}: {e}') from e
            if not eval_audio_hashes(ext):
                raise EvalSetUnavailable(f'--evalset-dir: no .wav in {os.path.join(ext, "evalset")}'
                                         ' to check training audio against')
        return out | store.eval_wavs(rec_dir, strict=False), None
    try:
        return store.eval_wavs(rec_dir, strict=True), None
    except (FileNotFoundError, ValueError) as e:
        problem = f'{type(e).__name__}: {e}'
        if not dry_run:
            raise EvalSetUnavailable(problem) from e
        return set(), problem


def assert_disjoint(train_wavs, eval_set):
    """Hard check that no training wav is an eval wav. Raised explicitly (not `assert`)
    so that `python -O` cannot strip it."""
    overlap = set(train_wavs) & set(eval_set)
    if overlap:
        raise AssertionError(f'{len(overlap)} training clip(s) are in the eval set')


def external_rec_dir(path):
    """The recordings-style folder for an --evalset-dir value: the value itself when it holds
    evalset/evalset.jsonl, its parent when it IS the evalset/ folder (holds evalset.jsonl)."""
    if not os.path.isfile(os.path.join(path, 'evalset', 'evalset.jsonl')) \
            and os.path.isfile(os.path.join(path, 'evalset.jsonl')):
        return os.path.dirname(os.path.abspath(path))
    return path


def audio_sha256(path):
    """sha256 of the clip's sound as a model gets it; of the file's bytes when it cannot be read."""
    try:
        return hashlib.sha256(audio_clip.read_model(path).tobytes()).hexdigest()
    except audio_clip.ClipError:
        with open(path, 'rb') as f:
            return hashlib.sha256(f.read()).hexdigest()


def eval_audio_hashes(rec_dir):
    """audio_sha256 of every WAV and FLAC in <rec_dir>/evalset/ (withdrawn clips included: their audio
    stays on disk and must stay out of training too). Missing folder: empty."""
    folder = os.path.join(rec_dir, 'evalset')
    try:
        names = sorted(n for n in os.listdir(folder) if audio_clip.is_clip_name(n))
    except OSError:
        return set()
    return {audio_sha256(os.path.join(folder, n)) for n in names
            if os.path.isfile(os.path.join(folder, n))}


def assert_audio_disjoint(train_paths, eval_hashes):
    """Hard check, by content, that no training wav is an eval wav; returns how many training
    files were hashed. Raised explicitly (not `assert`) so `python -O` cannot strip it."""
    n = 0
    same = 0
    for path in train_paths:
        n += 1
        if audio_sha256(path) in eval_hashes:
            same += 1
    if same:
        raise AssertionError(f'{same} training clip(s) have the same audio as an eval clip')
    return n


def read_sessions(rec_dir):
    """wav -> (session id, segment number, context) from recordings/sessions.tsv.

    Lines are '<wav>\\t<session id>\\t<number>\\t<context>'; the LAST line for a wav wins.
    A line that does not parse is skipped, and a missing or unreadable file is {} (older
    recordings, or none were made in a continuous session): never an error.
    """
    found = {}
    try:
        with open(os.path.join(rec_dir, 'sessions.tsv'), encoding='utf-8', errors='replace',
                  newline='') as f:
            for line in f:
                parts = line.rstrip('\n').rstrip('\r').split('\t', 3)
                if len(parts) < 3:
                    continue
                wav, session_id, number = parts[0], parts[1], parts[2]
                if not audio_clip.is_clip_name(wav) or not session_id or not number.isdigit() \
                        or int(number) < 1:
                    continue
                found[wav] = (session_id, int(number), parts[3] if len(parts) > 3 else '')
    except OSError:
        return {}
    return found


def wav_duration(path):
    try:
        return audio_clip.info(path).duration
    except audio_clip.ClipError:
        return None


def select(rows, rec_dir, eval_set, max_seconds=MAX_SECONDS, sessions=None, excluded=frozenset()):
    """Filter the last-row-per-wav labels down to training entries.

    Returns (entries, counts); entries are dicts with audio/duration/text, plus
    session/segment/context for a clip named in `sessions` (read_sessions' result). A clip
    labelled 「這段沒有說話」 (action ``silence``, #186) is an entry with an empty text and
    ``"silence": true``; build() writes those to their own manifest. A clip in `excluded`
    (training_exclusion.excluded_wavs, #186) is left out whatever its label, and a kept clip
    whose stored context may be the text of an excluded earlier segment gets an empty context.
    """
    sessions = sessions or {}
    labeled_dir = os.path.join(rec_dir, 'labeled')
    counts = {
        'wavs_with_action': len(rows), 'excluded_by_user': 0, 'accept': 0, 'edit': 0,
        'silence': 0, 'other_action': 0,
        'in_eval_set': 0, 'missing_wav': 0, 'bad_header': 0, 'too_long': 0,
        'empty_label': 0, 'kept': 0, 'kept_silence': 0, 'in_session': 0,
        'context_dropped_for_exclusion': 0,
    }
    entries = []
    for wav in sorted(rows):
        row = rows[wav]
        if wav in excluded:
            counts['excluded_by_user'] += 1
            continue
        action = row.get('action')
        if action not in KEEP_ACTIONS + (SILENCE_ACTION,):
            counts['other_action'] += 1
            continue
        counts[action] += 1
        if wav in eval_set:
            counts['in_eval_set'] += 1
            continue
        if os.path.basename(wav) != wav:
            counts['missing_wav'] += 1
            continue
        path = os.path.join(labeled_dir, wav)
        if not os.path.isfile(path):
            counts['missing_wav'] += 1
            continue
        dur = wav_duration(path)
        if dur is None or dur <= 0:
            counts['bad_header'] += 1
            continue
        if dur > max_seconds:
            counts['too_long'] += 1
            continue
        if action == SILENCE_ACTION:
            label = ''      # the right text is nothing (#186): an empty-target example
        else:
            # corrected_normalized (tools/normalize_labels.py) when the row has it, else corrected
            corrected = label_rules.label_text(row)
            label = normalise(corrected) if isinstance(corrected, str) else ''
            if not label.strip():
                counts['empty_label'] += 1
                continue
        entry = {'audio': wav, 'duration': round(dur, 3), 'text': label}
        if action == SILENCE_ACTION:
            entry['silence'] = True
        if wav in sessions:
            entry['session'], entry['segment'], entry['context'] = sessions[wav]
            if entry['context'] and training_exclusion.context_may_hold_excluded_text(
                    sessions, wav, excluded):
                entry['context'] = ''
                counts['context_dropped_for_exclusion'] += 1
            counts['in_session'] += 1
        entries.append(entry)
    counts['kept_silence'] = sum(1 for e in entries if e.get('silence'))
    counts['kept'] = len(entries) - counts['kept_silence']
    return entries, counts


def _private_dir(path):
    os.makedirs(path, mode=0o700, exist_ok=True)
    os.chmod(path, 0o700)


def write_manifest(path, entries):
    """Write atomically with mode 600 inside a mode-700 directory."""
    _private_dir(os.path.dirname(path))
    tmp = path + '.tmp'
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
        for e in entries:
            f.write(json.dumps(e, ensure_ascii=False) + '\n')
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def manifest_path(out_dir, dry_run):
    return os.path.join(out_dir, 'dry', MANIFEST_NAME) if dry_run else os.path.join(out_dir, MANIFEST_NAME)


def _inside(path, root):
    path, root = os.path.realpath(path), os.path.realpath(root)
    return path == root or path.startswith(root + os.sep)


def build(rec_dir, out_dir, dry_run=False, max_seconds=MAX_SECONDS, err=None, evalset_dirs=()):
    """Run the whole build; returns (manifest path, counts, total minutes)."""
    err = err if err is not None else sys.stderr
    if _inside(out_dir, REPO):
        raise SystemExit(f'refusing: --out-dir {out_dir} is inside the repo {REPO}')
    external = [external_rec_dir(d) for d in evalset_dirs]
    eval_set, problem = load_eval_set(rec_dir, dry_run, external)
    if problem is not None:
        bar = '!' * 78
        print(bar, file=err)
        print('!! WARNING --dry-run: the eval set could not be read strictly', file=err)
        print(f'!!   ({problem})', file=err)
        print('!! so NO clip was excluded as an eval clip. This manifest is NOT trainable:', file=err)
        print('!! it goes under dry/, and the remote launch_r4.sh refuses any manifest there.', file=err)
        print(bar, file=err)
    rows, n_lines, n_malformed = last_rows_by_wav(os.path.join(rec_dir, 'corrections.jsonl'))
    entries, counts = select(rows, rec_dir, eval_set, max_seconds, read_sessions(rec_dir),
                             excluded=training_exclusion.excluded_wavs(rec_dir))
    silence = [{k: v for k, v in e.items() if k != 'silence'} for e in entries if e.get('silence')]
    entries = [e for e in entries if not e.get('silence')]
    assert_disjoint((e['audio'] for e in entries + silence), eval_set)
    eval_hashes = set()
    for d in [rec_dir, *external]:
        eval_hashes |= eval_audio_hashes(d)
    n_train_hashed = assert_audio_disjoint(
        (os.path.join(rec_dir, 'labeled', e['audio']) for e in entries + silence), eval_hashes)
    counts = {'jsonl_lines': n_lines, 'malformed_lines': n_malformed,
              'eval_set_size': len(eval_set), **counts,
              'eval_audio_hashed': len(eval_hashes), 'train_audio_hashed': n_train_hashed}
    out = manifest_path(out_dir, dry_run)
    _private_dir(out_dir)   # the top dir too, not only dry/
    write_manifest(out, entries)
    # always written, empty or not, so an older file never outlives a record taken back
    write_manifest(os.path.join(os.path.dirname(out), SILENCE_MANIFEST_NAME), silence)
    minutes = sum(e['duration'] for e in entries) / 60.0
    return out, counts, minutes


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--recordings', default=os.environ.get('WHISPER_RECORDINGS_DIR')
                    or os.path.join(REPO, 'recordings'))
    ap.add_argument('--out-dir', default=DEFAULT_OUT_DIR)
    ap.add_argument('--max-seconds', type=float, default=MAX_SECONDS)
    ap.add_argument('--dry-run', action='store_true',
                    help='tolerate a missing/empty eval set (loud warning); write under dry/')
    ap.add_argument('--evalset-dir', action='append', default=[], metavar='DIR',
                    help='an eval set recorded elsewhere (a folder holding evalset/evalset.jsonl, '
                         'or that evalset/ folder); excluded by name and asserted disjoint by '
                         'audio sha256; repeatable')
    args = ap.parse_args(argv)
    try:
        out, counts, minutes = build(args.recordings, args.out_dir, args.dry_run, args.max_seconds,
                                     evalset_dirs=args.evalset_dir)
    except EvalSetUnavailable as e:
        print(f'ERROR: the eval set is required to prove the training set excludes it '
              f'({e}). Record the eval set first, or pass --dry-run for a non-trainable '
              f'manifest.', file=sys.stderr)
        return 2
    except AssertionError as e:
        print(f'ERROR: no manifest written: {e}', file=sys.stderr)
        return 3
    for k, v in counts.items():
        print(f'{k}: {v}')
    print(f'total_minutes: {minutes:.2f}')
    print(f'manifest: {out}{"  (DRY RUN, not trainable)" if args.dry_run else ""}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
